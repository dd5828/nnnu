"""Partner 入站/出站运行时（§7.11 P13）：把 IM 消息变成普通回合。

一条入站消息走的是和 Web 聊天**同一条**回合链路（TurnRuntime → ChatOrchestrator），
所以工具、引用、成本、记忆埋点都天然一致；本模块只做 Partner 特有的四件事：

1. 归属校验：渠道启用了没有、发信人在不在 allowlist；
2. 会话落点：同一伴侣 + 同一渠道会话复用同一条 session（`partner_id` /
   `partner_conversation` 两个字段）；
3. 人格与策略：SOUL.md 作为 custom persona、伴侣模型/知识库/工具开关显式传给回合；
4. 出站：把 DONE 事件的正文交给渠道适配器，按平台能力降级由适配器负责。

同一会话的消息串行处理（每个 `伴侣+会话键` 一把锁）：用户连发两条时，第二条等
第一条回完再进模型，而不是在会话上撞出 `TurnBusyError`。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from nnnu.capabilities.chat.personas import CUSTOM_PERSONA
from nnnu.core.events import StreamEventType
from nnnu.runtime.orchestrator import TurnBusyError, TurnRejected
from nnnu.runtime.turn_runtime import TurnRequest, TurnRuntimeManager
from nnnu.services.memory import paths as memory_paths
from nnnu.services.partners.service import (
    PartnerInvalid,
    PartnerNotFound,
    PartnerService,
    get_partner_service,
)
from nnnu.services.partners.spec import CHANNEL_KINDS, Partner
from nnnu.services.sessions.models import Message, Session
from nnnu.services.sessions.service import SessionManager

logger = logging.getLogger(__name__)

REJECT_NOT_ALLOWED = "这个学习伴侣还没有把你的账号加入允许名单，先找主人加一下吧。"
REJECT_BUSY = "我还在想上一条消息，稍等一会儿再发。"
REJECT_FAILED = "这条消息没处理成功，再发一次试试；如果一直不行，看看后台日志。"


@dataclass(slots=True)
class InboundMessage:
    """渠道适配器标准化后的入站消息（飞书/微信/QQ 共用这一种形状）。"""

    partner_id: str
    channel: str
    conversation: str
    sender_id: str
    text: str = ""
    sender_name: str = ""
    conversation_name: str = ""
    message_id: str = ""
    is_group: bool = False
    mentioned: bool = False
    #: 图片/语音等附件（转写后把文字补进 text；转写在渠道层做，见 §7.11）
    attachments: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class OutboundMessage:
    """交给渠道适配器的出站消息；适配器负责 Markdown → 平台格式与分段。"""

    channel: str
    conversation: str
    text: str
    reply_to: str = ""
    session_id: str = ""
    status: str = "ok"


@dataclass(slots=True)
class InboundResult:
    """一条入站的处理结果（渠道层用来记日志/回执）。"""

    status: str  # replied | rejected | busy | failed | ignored
    session_id: str = ""
    turn_id: str = ""
    reply: str = ""
    detail: str = ""


class PartnerReplyError(Exception):
    """网页代回复失败：消息是给用户看的。"""


class PartnerReplyRejected(PartnerReplyError):
    """请求本身不成立（空内容 / 会话不归这个伴侣 / 渠道没启用）。"""


class PartnerReplyFailed(PartnerReplyError):
    """渠道发送失败（没登录 / 没连接 / 平台报错），换一下再试可能就好了。"""


class ChannelAdapter(Protocol):
    """出站适配器：真实渠道实现它；测试用记录型适配器。"""

    kind: str

    async def send(self, partner: Partner, message: OutboundMessage) -> None: ...


class PartnerRuntime:
    """Partner 入站收敛点（渠道管理器只负责收消息，处理都在这里）。"""

    def __init__(
        self,
        *,
        runtime: TurnRuntimeManager,
        sessions: SessionManager,
        partners: PartnerService | None = None,
        adapters: Mapping[str, ChannelAdapter] | None = None,
    ) -> None:
        self._runtime = runtime
        self._sessions = sessions
        self._partners = partners or get_partner_service()
        self._adapters: dict[str, ChannelAdapter] = dict(adapters or {})
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def adapters(self) -> Mapping[str, ChannelAdapter]:
        return dict(self._adapters)

    def register_adapter(self, adapter: ChannelAdapter) -> None:
        self._adapters[adapter.kind] = adapter

    # ---- 入站 ----

    async def handle_inbound(self, inbound: InboundMessage) -> InboundResult:
        """收一条消息：校验 → 落会话 → 跑回合并等完成 → 交给渠道发出去。"""
        if not inbound.text.strip() and not inbound.attachments:
            return InboundResult(status="ignored", detail="empty_message")
        try:
            partner = self._partners.get(inbound.partner_id)
        except (PartnerNotFound, PartnerInvalid) as exc:
            return InboundResult(status="rejected", detail=str(exc))

        channel = partner.channel(inbound.channel)
        if channel is None or not channel.enabled:
            return InboundResult(status="rejected", detail=f"渠道 {inbound.channel} 未启用")
        if inbound.channel == "qq" and inbound.is_group:
            # 群里默认只回 @ 与回复，避免机器人对每句闲聊都插嘴
            policy = channel.config.get("group_policy", "mention")
            if policy == "mention" and not inbound.mentioned:
                return InboundResult(status="ignored", detail="group_not_mentioned")

        if not await self._sender_allowed(partner, inbound.sender_id):
            await self._send(partner, inbound, REJECT_NOT_ALLOWED, status="rejected")
            return InboundResult(
                status="rejected", reply=REJECT_NOT_ALLOWED, detail="sender_not_allowed"
            )

        session = await self._sessions.ensure_partner_session(
            partner.id,
            inbound.conversation,
            channel=inbound.channel,
            title=self._session_title(inbound),
            model=partner.model,
            language="zh",
        )
        lock = self._lock_for(partner.id, inbound.conversation)
        async with lock:
            try:
                # SOUL.md 每回合现读：改完人格下一条消息就生效，不用重启渠道
                await self._sessions.set_persona(
                    session.id, CUSTOM_PERSONA, self._partners.get_soul(partner.id)
                )
                started = await self._runtime.start_turn(
                    self._build_request(partner, session, inbound)
                )
            except TurnBusyError:
                await self._send(partner, inbound, REJECT_BUSY, status="busy")
                return InboundResult(status="busy", reply=REJECT_BUSY, detail="session_busy")
            except (TurnRejected, PartnerInvalid) as exc:
                logger.warning("伴侣 %s 的回合被拒：%s", partner.id, exc)
                return InboundResult(status="rejected", detail=str(exc))
            except Exception:
                logger.exception("伴侣 %s 回合启动失败", partner.id)
                await self._send(partner, inbound, REJECT_FAILED, status="failed")
                return InboundResult(status="failed", reply=REJECT_FAILED)

            turn_id = started["turn_id"]
            status, reply, detail = await self._collect_turn(turn_id)
            if not reply:
                # 能力没发 done.response 时退到落库的末条 assistant（仍有内容可发）
                last = await self._sessions.get_last_message(session.id)
                if last is not None and last.role == "assistant":
                    reply = last.content
            if status != "completed" and not reply:
                await self._send(partner, inbound, REJECT_FAILED, status="failed")
                return InboundResult(
                    status="failed", session_id=session.id, turn_id=turn_id, detail=detail
                )
            if reply.strip():
                await self._send(partner, inbound, reply, session_id=session.id)
            return InboundResult(
                status="replied",
                session_id=session.id,
                turn_id=turn_id,
                reply=reply,
                detail=detail,
            )

    # ---- 网页代回复 ----

    async def reply_as_partner(self, partner_id: str, session_id: str, text: str) -> Message:
        """Web 端代回复：主人写的这句话原样以伴侣身份发到 IM，并记进聊天记录。

        不跑模型——主人看到 IM 里的消息想自己回一句，没必要再让伴侣转述一遍。
        发送成功才落库：渠道没发出去时，历史里不能留下一条看起来已发送的假消息。
        不排队等自动回合：代回复是主人的即时动作，排在慢回合后面就失去意义了。
        """
        content = text.strip()
        if not content:
            raise PartnerReplyRejected("回复内容不能为空")
        partner = self._partners.get(partner_id)
        session = await self._sessions.get_session(session_id)
        if session is None or session.partner_id != partner.id:
            raise PartnerReplyRejected("这条会话不属于这个伴侣")
        conversation = (session.partner_conversation or "").strip()
        channel = (session.partner_channel or "").strip()
        if not conversation or not channel:
            raise PartnerReplyRejected("这条会话还没有渠道信息，等对方再发一条消息后再试")
        config = partner.channel(channel)
        if config is None or not config.enabled:
            spec = CHANNEL_KINDS.get(channel)
            name = spec.display_name if spec is not None else channel
            raise PartnerReplyRejected(f"{name}渠道没有启用，先在伴侣页启用再回复")
        adapter = self._adapters.get(channel)
        if adapter is None:
            raise PartnerReplyFailed(f"渠道 {channel} 没有出站适配器")
        outbound = OutboundMessage(
            channel=channel,
            conversation=conversation,
            text=content,
            session_id=session.id,
        )
        try:
            await adapter.send(partner, outbound)
        except Exception as exc:
            logger.warning("伴侣 %s 代回复发送失败：%s", partner.id, exc)
            raise PartnerReplyFailed(str(exc) or "渠道发送失败") from exc
        message = Message.new(
            session_id=session.id,
            role="assistant",
            content=content,
            metadata={"source": "web_manual_reply"},
        )
        await self._sessions.append_message(message)
        await self._sessions.touch_session(session.id)
        return message

    def _build_request(
        self, partner: Partner, session: Session, inbound: InboundMessage
    ) -> TurnRequest:
        """伴侣级策略显式传给回合：模型/知识库/工具开关不靠会话粘性猜。"""
        return TurnRequest(
            session_id=session.id,
            capability="chat",
            message=inbound.text,
            # 显式传（哪怕是空列表/None）：伴侣配置就是这些字段的权威，
            # 会话里残留的上一版选择不能盖过它
            kb_ids=list(partner.kb_ids),
            model=partner.model,
            language=session.language or "zh",
            config={
                "forced_tools": list(partner.tools_enabled),
                # ask_user 是网页聊天的暂停卡（等前端作答）；IM 渠道没有作答入口，模型一调它
                # 回合就永远挂起（真机踩到过：对一条不完整的消息反问一句，QQ 侧永远等不到回复）。
                # IM 回合统一屏蔽：想追问就写在正文里直接问。
                "suppressed_tools": [*partner.tools_disabled, "ask_user"],
                # 文件/沙箱/图像工具按这个根落盘：伴侣写自己的 workspace，
                # 碰不到主人的主工作区（§7.11）
                "workspace_root": str(self._partners.workspace_dir(partner.id)),
                # 记忆分面：L1/L2 写自己的 partner 分面，读主人的 L3 与 chat L2
                "memory_surface": memory_paths.partner_surface(partner.id),
                # 技能/笔记本按伴侣收窄（空列表 = 一个都不挂；KB 走 kb_ids）
                "skill_names": list(partner.skill_names),
                "notebook_ids": list(partner.notebook_ids),
                # KB 文档级裁剪：只检索选定的文档；没列的库不受限
                "kb_doc_ids": {
                    kb_id: list(doc_ids) for kb_id, doc_ids in partner.kb_doc_ids.items() if doc_ids
                },
            },
        )

    async def _collect_turn(self, turn_id: str) -> tuple[str, str, str]:
        """等回合跑完，取 DONE 的正文与状态；ERROR 只记消息，不打断订阅。"""
        response = ""
        status = "failed"
        error = ""
        async for event in self._runtime.subscribe_turn(turn_id):
            event_type = event.get("type")
            payload = event.get("payload") or {}
            if event_type == StreamEventType.ERROR.value:
                error = str(payload.get("message") or "")
            elif event_type == StreamEventType.STOPPED.value:
                status = "cancelled"
            elif event_type == StreamEventType.DONE.value:
                response = str(payload.get("response") or "")
                status = str(payload.get("status") or "completed")
        return status, response, error

    async def _sender_allowed(self, partner: Partner, sender_id: str) -> bool:
        """名单判断收口到服务层：空名单 + allow_first_sender 时由它原子锁定第一个人。"""
        sender = (sender_id or "").strip()
        if not sender:
            return False
        if sender in partner.allowlist:
            return True
        if partner.allowlist:
            return False
        try:
            return await self._partners.permit_sender(partner.id, sender)
        except (PartnerNotFound, PartnerInvalid):
            # 判断期间伴侣被删/配置坏了：按拒绝处理，别让入站任务炸在锁外
            return False

    def _session_title(self, inbound: InboundMessage) -> str:
        spec = CHANNEL_KINDS.get(inbound.channel)
        prefix = spec.display_name if spec is not None else inbound.channel
        label = (
            inbound.conversation_name.strip() or inbound.sender_name.strip() or inbound.conversation
        )
        return f"{prefix} · {label}"

    def _lock_for(self, partner_id: str, conversation: str) -> asyncio.Lock:
        key = f"{partner_id}:{conversation}"
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def _send(
        self,
        partner: Partner,
        inbound: InboundMessage,
        text: str,
        *,
        session_id: str = "",
        status: str = "ok",
    ) -> bool:
        """出站失败只记日志，不影响这一轮已经跑完的回合。"""
        adapter = self._adapters.get(inbound.channel)
        outbound = OutboundMessage(
            channel=inbound.channel,
            conversation=inbound.conversation,
            text=text,
            reply_to=inbound.message_id,
            session_id=session_id,
            status=status,
        )
        if adapter is None:
            logger.warning("渠道 %s 没有出站适配器，回复未发送", inbound.channel)
            return False
        try:
            await adapter.send(partner, outbound)
        except Exception:
            logger.exception("渠道 %s 发送失败", inbound.channel)
            return False
        return True

    async def close(self) -> None:
        """停止时给适配器一个收尾机会（断长连接、取消轮询）。"""
        for adapter in self._adapters.values():
            close = getattr(adapter, "close", None)
            if close is None:
                continue
            try:
                await close()
            except Exception:
                logger.exception("渠道适配器 %s 关闭失败", getattr(adapter, "kind", "?"))


# ---- 单例装配（渠道管理器 / 路由用） ----

_partner_runtime: PartnerRuntime | None = None


def get_partner_runtime() -> PartnerRuntime:
    if _partner_runtime is None:
        raise RuntimeError("伴侣运行时尚未装配（lifespan 未调用 set_partner_runtime）")
    return _partner_runtime


def set_partner_runtime(runtime: PartnerRuntime | None) -> None:
    global _partner_runtime
    _partner_runtime = runtime


__all__ = [
    "ChannelAdapter",
    "InboundMessage",
    "InboundResult",
    "OutboundMessage",
    "PartnerReplyError",
    "PartnerReplyFailed",
    "PartnerReplyRejected",
    "PartnerRuntime",
    "get_partner_runtime",
    "set_partner_runtime",
]
