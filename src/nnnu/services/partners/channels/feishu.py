"""飞书渠道（§7.11 P13）：webhook 入站 + 卡片出站。

本版本走 **webhook**：飞书后台把事件 POST 到
`/api/v1/partners/{partner_id}/channels/feishu/events`。长连接要 lark-oapi，
当前依赖里没有，schema 里如实标着「暂未接入」，不假装能选。

入站三步：
1. 验证 token（配置了 verification_token 才校验；没配就只靠 URL 保密）；
2. URL 验证的 challenge 原样回；
3. `im.message.receive_v1` 取文本 → 标准化成 `InboundMessage` → 交给
   PartnerRuntime（**立即 ACK**，回合在后台跑，飞书 3 秒超时不会打断回复）。

事件加密（Encrypt Key）本版本不支持：收到 `encrypt` 直接报可操作的错，
让用户去飞书后台关掉，而不是悄悄收不到消息。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

import httpx

from nnnu.services.partners.runtime import InboundMessage, PartnerRuntime
from nnnu.services.partners.service import PartnerInvalid, PartnerNotFound, PartnerService
from nnnu.services.partners.spec import Partner
from nnnu.services.secrets.store import SecretsStore, get_secrets_store

logger = logging.getLogger(__name__)

FEISHU_API = "https://open.feishu.cn/open-apis"
TOKEN_SAFETY_SECONDS = 60
CARD_CHUNK_CHARS = 3500
_MENTION_RE = re.compile(r"@_user_\d+")


class FeishuError(RuntimeError):
    """飞书接口调用失败（消息直接给用户/日志看）。"""


class FeishuWebhookError(ValueError):
    """webhook 请求不成立（token 不对 / 加密事件不支持）。"""

    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class FeishuAdapter:
    """飞书 webhook 解析 + 出站发送。"""

    kind = "feishu"

    def __init__(
        self,
        *,
        runtime: PartnerRuntime,
        partners: PartnerService,
        secrets: SecretsStore | None = None,
        client: httpx.AsyncClient | None = None,
        api_base: str = FEISHU_API,
    ) -> None:
        self._runtime = runtime
        self._partners = partners
        self._secrets = secrets or get_secrets_store()
        self._client = client
        self._owns_client = client is None
        self._api_base = api_base.rstrip("/")
        self._tokens: dict[str, tuple[str, float]] = {}
        self._tasks: set[asyncio.Task] = set()

    # ---- 入站 ----

    async def handle_webhook(self, partner_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """处理一次事件回调：challenge 直接回；消息 ACK 后丢给运行时。"""
        try:
            partner = self._partners.get(partner_id)
        except PartnerNotFound as exc:
            raise FeishuWebhookError(str(exc), status=404) from exc
        except PartnerInvalid as exc:
            raise FeishuWebhookError(str(exc), status=400) from exc

        channel = partner.channel("feishu")
        if channel is None or not channel.enabled:
            raise FeishuWebhookError("这个伴侣没有启用飞书渠道", status=404)

        self._verify_token(partner, body)
        if "encrypt" in body:
            raise FeishuWebhookError(
                "本版本暂不支持飞书事件加密：请在飞书后台关闭 Encrypt Key，或改用长连接（暂未接入）"
            )

        challenge = body.get("challenge")
        if isinstance(challenge, str) and challenge:
            return {"challenge": challenge}

        inbound = self.parse_message(partner, body)
        if inbound is not None:
            # 飞书要求 3 秒内回 200：回合在后台跑，不等它
            task = asyncio.create_task(self._runtime.handle_inbound(inbound))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return {"code": 0}

    def _verify_token(self, partner: Partner, body: dict[str, Any]) -> None:
        expected = self._secrets.get(f"partners-{partner.id}", "feishu.verification_token")
        if not expected:
            return
        header = _as_dict(body.get("header"))
        actual = str(header.get("token") or body.get("token") or "")
        if actual != expected:
            raise FeishuWebhookError("飞书事件的 verification token 不对", status=403)

    def parse_message(self, partner: Partner, body: dict[str, Any]) -> InboundMessage | None:
        """把 v2 事件转成标准入站消息；非消息事件返回 None。"""
        header = _as_dict(body.get("header"))
        event = _as_dict(body.get("event"))
        event_type = str(header.get("event_type") or body.get("type") or "")
        if event_type != "im.message.receive_v1":
            return None

        sender = _as_dict(event.get("sender"))
        if str(sender.get("sender_type") or "user") != "user":
            return None  # 机器人自己的消息不回流
        sender_id = _as_dict(sender.get("sender_id"))
        open_id = str(sender_id.get("open_id") or sender_id.get("user_id") or "")
        if not open_id:
            return None

        message = _as_dict(event.get("message"))
        chat_id = str(message.get("chat_id") or "")
        if not chat_id:
            return None
        message_id = str(message.get("message_id") or "")
        chat_type = str(message.get("chat_type") or "p2p")
        message_type = str(message.get("message_type") or "")
        mentions = message.get("mentions") if isinstance(message.get("mentions"), list) else []
        text = self._extract_text(message_type, message.get("content"))
        return InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation=chat_id,
            sender_id=open_id,
            text=text,
            message_id=message_id,
            is_group=chat_type != "p2p",
            mentioned=chat_type == "p2p" or bool(mentions),
            attachments=[{"type": message_type}] if message_type and message_type != "text" else [],
        )

    @staticmethod
    def _extract_text(message_type: str, content: Any) -> str:
        try:
            payload = json.loads(content) if isinstance(content, str) else content
        except (TypeError, ValueError):
            payload = None
        if message_type == "text" and isinstance(payload, dict):
            return _MENTION_RE.sub("", str(payload.get("text") or "")).strip()
        if message_type == "post" and isinstance(payload, dict):
            texts: list[str] = []
            for locale in payload.values():
                if not isinstance(locale, dict):
                    continue
                if locale.get("title"):
                    texts.append(str(locale["title"]))
                for line in locale.get("content") or []:
                    if not isinstance(line, list):
                        continue
                    texts.extend(
                        str(part.get("text") or "")
                        for part in line
                        if isinstance(part, dict) and part.get("tag") == "text"
                    )
            return "\n".join(item for item in texts if item).strip()
        # 图片/语音等先如实告诉模型「这里有一条读不了的消息」，别装作没看见
        return f"[暂不支持的消息类型：{message_type or 'unknown'}]"

    # ---- 出站 ----

    async def send(self, partner: Partner, message) -> None:
        channel = partner.channel("feishu")
        if channel is None:
            raise FeishuError("伴侣没有配置飞书渠道")
        app_id = str(channel.config.get("app_id") or "").strip()
        app_secret = self._secrets.get(f"partners-{partner.id}", "feishu.app_secret")
        if not app_id or not app_secret:
            raise FeishuError("飞书渠道缺少 App ID / App Secret")
        token = await self._tenant_token(app_id, app_secret)
        for chunk in _chunks(message.text, CARD_CHUNK_CHARS):
            await self._send_card(token, message.conversation, chunk)

    async def _tenant_token(self, app_id: str, app_secret: str) -> str:
        cached = self._tokens.get(app_id)
        if cached is not None and cached[1] > time.monotonic():
            return cached[0]
        response = await self._http().post(
            f"{self._api_base}/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
        )
        data = _json_or_error(response, "获取 tenant_access_token 失败")
        token = str(data.get("tenant_access_token") or "")
        if not token:
            raise FeishuError(f"飞书没有返回 tenant_access_token：{data}")
        expire = int(data.get("expire") or 7200)
        self._tokens[app_id] = (token, time.monotonic() + max(expire - TOKEN_SAFETY_SECONDS, 60))
        return token

    async def _send_card(self, token: str, chat_id: str, text: str) -> None:
        card = {
            "config": {"wide_screen_mode": True},
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": text}}],
        }
        response = await self._http().post(
            f"{self._api_base}/im/v1/messages",
            params={"receive_id_type": "chat_id"},
            headers={"Authorization": f"Bearer {token}"},
            json={
                "receive_id": chat_id,
                "msg_type": "interactive",
                "content": json.dumps(card, ensure_ascii=False),
            },
        )
        _json_or_error(response, "飞书发消息失败")

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=15.0)
        return self._client

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None


def _as_dict(value: Any) -> dict[str, Any]:
    """事件字段可能是 None/非对象：统一收成字典，调用处不必层层判类型。"""
    return value if isinstance(value, dict) else {}


def _chunks(text: str, size: int) -> list[str]:
    """飞书单条消息有上限：按段落/硬切分成多张卡片，不丢内容。"""
    raw = text.strip()
    if not raw:
        return ["（空回复）"]
    chunks: list[str] = []
    while len(raw) > size:
        cut = raw.rfind("\n", 0, size)
        if cut < size // 2:
            cut = size
        chunks.append(raw[:cut].strip())
        raw = raw[cut:].strip()
    if raw:
        chunks.append(raw)
    return chunks


def _json_or_error(response: httpx.Response, label: str) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise FeishuError(f"{label}：HTTP {response.status_code}，响应不是 JSON") from exc
    if response.status_code >= 400 or (isinstance(data, dict) and data.get("code")):
        detail = data.get("msg") if isinstance(data, dict) else ""
        raise FeishuError(f"{label}：HTTP {response.status_code} {detail}".strip())
    return data if isinstance(data, dict) else {}


__all__ = ["FeishuAdapter", "FeishuError", "FeishuWebhookError"]
