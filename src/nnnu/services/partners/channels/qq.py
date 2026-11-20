"""QQ 渠道（§7.11 P13）：NapCat OneBot 11 反向 WebSocket。

NapCat 里新增「WebSocket 客户端（反向 WS）」，地址填后端暴露的
`ws://<后端>/api/v1/partners/<id>/channels/qq/ws`（伴侣页会显示这条地址）。
事件从这条连接进来，回复也从同一条连接按 OneBot 11 action 发回去；不用另开端口，
也不用在 NapCat 里再开一个「WebSocket 服务器」。

出站前把 Markdown 降级成纯文本：QQ 个人号不渲染 Markdown，标记原样发出去更难看。
图片/语音本期只做占位提示，读图和语音转写随后续的消息转写切口一起接。
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from collections import deque
from collections.abc import Collection, Mapping
from typing import Any, Protocol

from nnnu.services.partners.channels.plaintext import chunks as _chunks
from nnnu.services.partners.channels.plaintext import to_plain
from nnnu.services.partners.runtime import InboundMessage, OutboundMessage, PartnerRuntime
from nnnu.services.partners.service import (
    PartnerInvalid,
    PartnerNotFound,
    PartnerService,
    get_partner_service,
)
from nnnu.services.partners.spec import Partner
from nnnu.services.secrets.store import SecretsStore, get_secrets_store

logger = logging.getLogger(__name__)

#: 单条文本字符数上限：中文 UTF-8 三字节，1400 字约 4.2KB，留在 OneBot 常见 4.5KB 内
QQ_TEXT_LIMIT = 1400
ACTION_TIMEOUT = 15.0
#: 记住最近发出去的 message_id，用来认出「群友回复了机器人的哪条消息」
SENT_ID_MEMORY = 200


class QQError(RuntimeError):
    """QQ 渠道发不出去（用户/日志直接看原因）。"""


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _segments(raw: Any) -> list[dict[str, Any]]:
    """OneBot 的 message 可能是段数组（标准）或纯字符串（兼容实现）。"""
    if isinstance(raw, str):
        return [{"type": "text", "data": {"text": raw}}]
    if isinstance(raw, list):
        return [segment for segment in raw if isinstance(segment, dict)]
    return []


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def inbound_from_event(
    partner_id: str,
    event: Mapping[str, Any],
    *,
    sent_ids: Collection[str] = (),
) -> InboundMessage | None:
    """把一条 OneBot 事件转成标准入站消息；非消息事件/机器人自己返回 None。"""
    if event.get("post_type") != "message":
        return None
    message_type = str(event.get("message_type") or "")
    if message_type not in {"group", "private"}:
        return None
    self_id = str(event.get("self_id") or "")
    user_id = str(event.get("user_id") or "")
    if not user_id or user_id == self_id:
        return None
    group_id = str(event.get("group_id") or "")
    if message_type == "group" and not group_id:
        return None

    # 私聊天然是找机器人；群里只有 @ 到机器人或回复机器人的消息才算
    mentioned = message_type == "private"
    texts: list[str] = []
    attachments: list[dict[str, Any]] = []
    for segment in _segments(event.get("message")):
        kind = str(segment.get("type") or "")
        data = _as_dict(segment.get("data"))
        if kind == "text":
            texts.append(str(data.get("text") or ""))
        elif kind == "at":
            qq = str(data.get("qq") or "")
            if qq == self_id:
                mentioned = True
            name = str(data.get("name") or qq)
            if name:
                texts.append(f"@{name}")
        elif kind == "reply":
            if str(data.get("id") or "") in sent_ids:
                mentioned = True
        elif kind == "image":
            attachments.append(
                {
                    "type": "image",
                    "url": str(data.get("url") or ""),
                    "file": str(data.get("file") or ""),
                    "file_size": _as_int(data.get("file_size")),
                }
            )
            texts.append(str(data.get("summary") or "[图片]"))
        elif kind == "face":
            texts.append("[表情]")
        elif kind == "record":
            texts.append("[语音，暂不支持转写]")
        elif kind == "video":
            texts.append("[视频]")
        elif kind == "file":
            texts.append(f"[文件：{data.get('name') or data.get('file') or ''}]")
        elif kind == "forward":
            texts.append("[合并转发消息]")
        elif kind in {"json", "xml"}:
            texts.append("[卡片消息]")
        elif kind == "poke":
            texts.append("[戳一戳]")

    sender = _as_dict(event.get("sender"))
    sender_name = str(sender.get("card") or sender.get("nickname") or user_id)
    text = "".join(texts).strip()
    return InboundMessage(
        partner_id=partner_id,
        channel="qq",
        conversation=f"{message_type}:{group_id if message_type == 'group' else user_id}",
        sender_id=user_id,
        text=text,
        sender_name=sender_name,
        conversation_name=str(event.get("group_name") or (group_id or sender_name)),
        message_id=str(event.get("message_id") or ""),
        is_group=message_type == "group",
        mentioned=mentioned,
        attachments=attachments,
    )


class _WebSocketLike(Protocol):
    """只用到 Starlette WebSocket 的三件套；测试用假连接实现它。"""

    async def receive_text(self) -> str: ...

    async def send_text(self, data: str) -> None: ...

    async def close(self, code: int = 1000, reason: str | None = None) -> None: ...


class _QQConnection:
    """一条 NapCat 反向 WS 连接：收事件、等 action 响应、发消息。"""

    def __init__(self, partner_id: str, websocket: _WebSocketLike) -> None:
        self.partner_id = partner_id
        self._ws = websocket
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._echo = 0
        self._sent_ids: deque[str] = deque(maxlen=SENT_ID_MEMORY)
        self._tasks: set[asyncio.Task] = set()
        self._send_lock = asyncio.Lock()
        self._closed = False

    @property
    def alive(self) -> bool:
        return not self._closed

    async def run(self, runtime: PartnerRuntime) -> None:
        """读连接直到断开；事件处理丢后台，别堵住 action 响应的接收。"""
        try:
            while True:
                raw = await self._ws.receive_text()
                await self._handle_raw(runtime, raw)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 断开方式随实现不同（WebSocketDisconnect/ConnectionClosed）
            logger.info("QQ 伴侣 %s 的 NapCat 连接断开：%s", self.partner_id, exc)
        finally:
            self._closed = True
            self._fail_pending("QQ 连接已断开")

    async def _handle_raw(self, runtime: PartnerRuntime, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            logger.debug("QQ 伴侣 %s 收到非 JSON 帧，忽略", self.partner_id)
            return
        if not isinstance(payload, dict):
            return
        echo = payload.get("echo")
        if echo is not None and ("status" in payload or "retcode" in payload):
            future = self._pending.get(str(echo))
            if future is not None and not future.done():
                future.set_result(payload)
            return

        inbound = inbound_from_event(self.partner_id, payload, sent_ids=tuple(self._sent_ids))
        if inbound is None:
            return
        task = asyncio.create_task(runtime.handle_inbound(inbound))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def call_action(self, action: str, params: Mapping[str, Any]) -> dict[str, Any]:
        """发一个 OneBot action，等对应 echo 的响应（超时/断开都抛 QQError）。"""
        if self._closed:
            raise QQError("QQ 连接已经断开")
        self._echo += 1
        echo = f"nnnu-{self._echo}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[echo] = future
        try:
            await self._send_json({"action": action, "params": dict(params), "echo": echo})
            response = await asyncio.wait_for(future, ACTION_TIMEOUT)
        except TimeoutError as exc:
            raise QQError(f"QQ 接口 {action} 超时（{ACTION_TIMEOUT:.0f} 秒没响应）") from exc
        finally:
            self._pending.pop(echo, None)
        status = str(response.get("status") or "")
        retcode = response.get("retcode")
        if (status and status not in {"ok", "async"}) or (retcode not in (None, 0)):
            detail = response.get("message") or response.get("wording") or retcode
            raise QQError(f"QQ 接口 {action} 失败：{detail}")
        data = response.get("data")
        return data if isinstance(data, dict) else {}

    async def send_message(self, message: OutboundMessage) -> None:
        action, target_key, target_value = self._target(message.conversation)
        for chunk in _chunks(to_plain(message.text), QQ_TEXT_LIMIT):
            data = await self.call_action(
                action,
                {target_key: target_value, "message": [{"type": "text", "data": {"text": chunk}}]},
            )
            message_id = data.get("message_id")
            if message_id is not None:
                self._sent_ids.append(str(message_id))

    @staticmethod
    def _target(conversation: str) -> tuple[str, str, int]:
        kind, _, ident = conversation.partition(":")
        if kind not in {"group", "private"} or not ident.isdigit():
            raise QQError(f"QQ 会话标识不认识：{conversation!r}")
        if kind == "group":
            return "send_group_msg", "group_id", int(ident)
        return "send_private_msg", "user_id", int(ident)

    async def _send_json(self, payload: dict[str, Any]) -> None:
        # 同一连接的并发发送串行化；单帧本身是原子的，但别让两轮回复交叉排队
        async with self._send_lock:
            await self._ws.send_text(json.dumps(payload, ensure_ascii=False))

    def _fail_pending(self, reason: str) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(QQError(reason))
        self._pending.clear()

    async def shutdown(self) -> None:
        """关连接：先停后台回合，再叫醒等 action 的人，最后关 socket（可重复调用）。"""
        self._closed = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._fail_pending("QQ 连接已关闭")
        try:
            await self._ws.close(code=1000)
        except Exception:
            logger.debug("QQ 伴侣 %s 关闭连接时出错（忽略）", self.partner_id, exc_info=True)


class QQAdapter:
    """NapCat 反向 WS 的入口：鉴权、连接登记、出站路由。"""

    kind = "qq"

    def __init__(
        self,
        *,
        runtime: PartnerRuntime,
        partners: PartnerService | None = None,
        secrets: SecretsStore | None = None,
    ) -> None:
        self._runtime = runtime
        self._partners = partners or get_partner_service()
        self._secrets = secrets or get_secrets_store()
        self._connections: dict[str, _QQConnection] = {}

    def expected_token(self, partner_id: str) -> str:
        return self._secrets.get(f"partners-{partner_id}", "qq.access_token") or ""

    def authenticate(
        self, partner_id: str, *, authorization: str = "", query_token: str = ""
    ) -> str | None:
        """None = 放行；返回字符串是给 NapCat 日志看的短原因。"""
        try:
            partner = self._partners.get(partner_id)
        except PartnerNotFound:
            return "partner not found"
        except PartnerInvalid:
            return "partner config invalid"
        channel = partner.channel("qq")
        if channel is None or not channel.enabled:
            return "qq channel disabled"
        expected = self.expected_token(partner_id)
        if not expected:
            return None
        actual = query_token.strip()
        if not actual and authorization.strip():
            value = authorization.strip()
            if value.lower().startswith("bearer "):
                value = value[7:].strip()
            actual = value
        if not actual or not hmac.compare_digest(actual, expected):
            return "invalid access token"
        return None

    def connected(self, partner_id: str) -> bool:
        connection = self._connections.get(partner_id)
        return bool(connection and connection.alive)

    async def serve(self, partner_id: str, websocket: _WebSocketLike) -> None:
        """接管一条已经 accept 的连接；同一伴侣重连时顶掉旧连接。"""
        connection = _QQConnection(partner_id, websocket)
        old = self._connections.get(partner_id)
        self._connections[partner_id] = connection
        if old is not None:
            logger.info("QQ 伴侣 %s 重连，关掉旧连接", partner_id)
            await old.shutdown()
        try:
            await connection.run(self._runtime)
        finally:
            if self._connections.get(partner_id) is connection:
                self._connections.pop(partner_id, None)
            await connection.shutdown()

    async def send(self, partner: Partner, message: OutboundMessage) -> None:
        connection = self._connections.get(partner.id)
        if connection is None or not connection.alive:
            raise QQError("QQ 还没连上：先在 NapCat 里把反向 WebSocket 指到伴侣页显示的地址")
        await connection.send_message(message)

    async def close(self) -> None:
        connections = list(self._connections.values())
        self._connections.clear()
        for connection in connections:
            await connection.shutdown()


__all__ = ["QQAdapter", "QQError", "inbound_from_event", "to_plain"]
