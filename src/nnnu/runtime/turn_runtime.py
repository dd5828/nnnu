"""TurnRuntime（§7.20 传输层缝合）：回合生命周期与 WS 之间的唯一桥梁。

职责（对照参考仓库 turn_runtime 的设计意图，全部自研）：
- 互斥：同 session 单活动回合（纯内存 _active_by_session，单进程部署）；
- 事件缓冲：per-turn 内存事件带单调 seq（§7.20 事件有序），回合内任意时刻
  可重放（断线重连补发）；回合结束迁入 _finished LRU 供迟来重放；
- 订阅：每订阅者一队列，None 哨兵收尾；resume 三源合流（运行中回放 /
  已结束回放 / 会话快照合成 done）；
- ask_user：注入 ctx.metadata["ask_user_fn"]——emit ask_user、阻塞等待答复，
  无订阅者时 5 分钟超时空答复（§7.20 防挂起），订阅者到达取消计时；
- stop：task.cancel() → 循环 emit stopped → best-effort 持久化已产出内容；
- 信封兜底：bus.terminal_emitted 未置 → cost_summary + done（防能力漏发）；
- 成本落库：回合结束写入 usage_records（§6.9 验收④）。
"""

import asyncio
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from nnnu.capabilities.chat.personas import CUSTOM_PERSONA, is_valid_persona
from nnnu.core.context import (
    AgentSessionRef,
    Attachment,
    NotebookRef,
    QuestionRef,
    SessionRef,
)
from nnnu.core.events import StreamEventType
from nnnu.core.ids import new_id
from nnnu.core.stream_bus import StreamBus
from nnnu.runtime.log_ctx import turn_log_context
from nnnu.runtime.orchestrator import (
    ChatOrchestrator,
    TurnBusyError,
    TurnRejected,
    build_unified_context,
)
from nnnu.services.cost.service import CostService
from nnnu.services.files.service import MAX_ATTACHMENTS_PER_TURN
from nnnu.services.sessions.models import Message
from nnnu.services.sessions.service import SessionManager

logger = logging.getLogger(__name__)

ASK_TIMEOUT_S = 300.0  # §7.20：ask_user 无前端连接 5 分钟超时空答复
FINISHED_LRU_SIZE = 100  # 已结束回合的迟来重放上限


class TurnRefs(BaseModel):
    """一次性引用（§6.7 仅当回合有效）：历史会话（P2）+ 笔记本记录/题库题目（P9）。

    `extra="ignore"` 是坑：wire 上带了新字段但这里没显式声明会被**静默丢弃**，
    加引用类型时必须同时在这加字段（test_refs.py 有防回归用例）。
    """

    model_config = ConfigDict(extra="ignore")

    sessions: list[str] = field(default_factory=list)  # 引用会话 id
    notebooks: list[NotebookRef] = field(default_factory=list)  # 笔记本记录引用
    questions: list[QuestionRef] = field(default_factory=list)  # 题库题目引用
    #: 导入的第三方 CLI 历史会话（§7.12）：id 形如 imp-xxxxxxxx
    agent_sessions: list[str] = field(default_factory=list)


class TurnRequest(BaseModel):
    """WS chat 入站与 REST 兜底的统一请求模型（§7.20；未知字段宽容）。"""

    model_config = ConfigDict(extra="ignore")

    session_id: str | None = None
    capability: str = "chat"
    message: str = ""
    attachments: list[Attachment] = field(default_factory=list)
    kb_ids: list[str] = field(default_factory=list)
    refs: TurnRefs = field(default_factory=TurnRefs)
    config: dict[str, Any] = field(default_factory=dict)
    language: str | None = None
    model: str | None = None
    #: 子代理连接（§7.12 粘性）：null = 取消选择（回到「只有一条连接就自动选」）
    agent_connection: str | None = None
    #: 问答风格（§7.1 粘性）：预设 id / custom / null（清除，回到无预设的默认助手）
    persona: str | None = None
    persona_description: str | None = None
    # 运行时内部标志：regenerate 复用原 user 消息，不重复落库（§6.8）
    persist_user_message: bool = True

    @field_validator("model", mode="before")
    @classmethod
    def _validate_model(cls, value: object) -> str | None:
        """会话级模型选择（§6.10）：null/空串 = 清除（跟随设置默认）；非空必须是
        'provider:model' 且 provider 在册——选择器只可能产出规范串，其余按坏客户端
        fail-fast（与附件数量校验同一条线）。模型名不在注册表快照里则放行：
        快照不是白名单（§6.10），兼容端点上的自有模型照样能用。"""
        # 惰性导入，同 build_unified_context
        from nnnu.services.llm.factory import normalize_model_ref

        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("model 必须是 'provider:model' 字符串（null = 跟随设置默认）")
        text = value.strip()
        if not text:
            return None
        normalized = normalize_model_ref(text)
        if normalized is None:
            from nnnu.services.llm.provider_registry import build_registry

            known = "、".join(f"{spec.id}:…" for spec in build_registry())
            raise ValueError(
                f"未知模型引用 {value!r}：需 'provider:model'，provider 取 {known} 之一"
            )
        return normalized

    @model_validator(mode="after")
    def _validate_attachments(self) -> "TurnRequest":
        if len(self.attachments) > MAX_ATTACHMENTS_PER_TURN:
            raise ValueError(f"单回合附件数量超过上限（{MAX_ATTACHMENTS_PER_TURN} 个）")
        if "persona" in self.model_fields_set and self.persona is not None:
            if not is_valid_persona(self.persona):
                raise ValueError(f"未知 persona: {self.persona}")
            if self.persona == CUSTOM_PERSONA and not (self.persona_description or "").strip():
                raise ValueError("自定义 persona 需要 persona_description")
        return self


@dataclass(slots=True)
class _TurnExecution:
    turn_id: str
    request: TurnRequest
    bus: StreamBus
    task: asyncio.Task | None = None
    session_id: str | None = None
    events: list[dict] = field(default_factory=list)  # wire 事件（含单调 seq）
    #: 子代理活动帧在 events 里的槽位（(call_id, block_id) → 下标），同块只留最新一帧
    subagent_slots: dict[tuple[str, str], int] = field(default_factory=dict)
    next_seq: int = 1
    subscribers: list[asyncio.Queue[dict | None]] = field(default_factory=list)
    awaiting_user_reply: bool = False
    pending_ask_id: str | None = None
    reply_queue: asyncio.Queue[tuple[str, str]] | None = None
    reply_timeout_task: asyncio.Task | None = None


@dataclass(slots=True)
class _ResolvedRefs:
    """一次回合引用解析的产物：注入载荷 + 上下文 refs + 落库快照 + 待发 warning。"""

    notebook_refs: list[NotebookRef] = field(default_factory=list)
    question_refs: list[QuestionRef] = field(default_factory=list)
    history_refs: list[SessionRef] = field(default_factory=list)
    agent_session_refs: list[AgentSessionRef] = field(default_factory=list)
    notebook_payloads: list[dict[str, Any]] = field(default_factory=list)
    question_payloads: list[dict[str, Any]] = field(default_factory=list)
    history_transcripts: list[dict[str, Any]] = field(default_factory=list)
    agent_session_payloads: list[dict[str, Any]] = field(default_factory=list)
    snapshot: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _snapshot_entry(
    kind: str, identifier: str, resolved: bool, *, notebook_id: str = ""
) -> dict[str, Any]:
    """引用快照条目（v12 消息 metadata）：前端 chip 还原 + regenerate 重建用。"""
    if kind == "question":
        return {"kind": kind, "question_id": identifier, "label": "", "resolved": resolved}
    return {
        "kind": kind,
        "notebook_id": notebook_id,
        "record_id": identifier,
        "label": "",
        "resolved": resolved,
    }


def _agent_session_snapshot(identifier: str, label: str, resolved: bool) -> dict[str, Any]:
    """导入会话的引用快照（前端 chip 与 regenerate 重建共用这一种形状）。"""
    return {
        "kind": "agent_session",
        "agent_session_id": identifier,
        "label": label,
        "resolved": resolved,
    }


def _question_label(stem: str) -> str:
    """题目 chip 文案：题干压成单行，截 60 字符。"""
    text = " ".join(stem.split())
    return text[:60]


class TurnRuntimeManager:
    def __init__(
        self,
        *,
        sessions: SessionManager,
        costs: CostService,
        orchestrator: ChatOrchestrator,
    ) -> None:
        self._sessions = sessions
        self._costs = costs
        self._orchestrator = orchestrator
        self._executions: dict[str, _TurnExecution] = {}
        self._active_by_session: dict[str, str] = {}
        self._finished: OrderedDict[str, _TurnExecution] = OrderedDict()

    # ---- 入站 ----

    async def start_turn(self, request: TurnRequest) -> dict:
        """发起回合：互斥检查（同步）→ 注册 execution → 后台任务。"""
        if request.session_id is not None:
            active_turn = self._active_by_session.get(request.session_id)
            if active_turn is not None and active_turn in self._executions:
                raise TurnBusyError(request.session_id)
        turn_id = new_id("turn")
        bus = StreamBus(turn_id)
        execution = _TurnExecution(turn_id=turn_id, request=request, bus=bus)
        self._executions[turn_id] = execution
        execution.task = asyncio.create_task(self._run_turn(execution))
        return {"turn_id": turn_id, "session_id": request.session_id}

    async def stop_turn(self, turn_id: str) -> bool:
        execution = self._executions.get(turn_id)
        if execution is None or execution.task is None or execution.task.done():
            return False
        execution.task.cancel()
        try:
            await execution.task
        except asyncio.CancelledError:
            pass
        return True

    async def submit_user_reply(self, turn_id: str, ask_id: str, answer: str) -> bool:
        """ask_user 答复（§7.20：任意连接可投，不绑定原连接）。"""
        execution = self._executions.get(turn_id)
        if execution is None or not execution.awaiting_user_reply:
            return False
        if execution.pending_ask_id is not None and execution.pending_ask_id != ask_id:
            return False
        if execution.reply_queue is None:
            return False
        execution.reply_queue.put_nowait((ask_id, answer))
        return True

    async def regenerate(self, session_id: str) -> dict:
        """丢弃末轮 assistant 消息，以同一用户消息重跑（§6.8）。"""
        active_turn = self._active_by_session.get(session_id)
        if active_turn is not None and active_turn in self._executions:
            raise TurnBusyError(session_id)
        last_user = await self._sessions.get_last_user_message(session_id)
        if last_user is None:
            raise TurnRejected(f"会话 {session_id} 无用户消息可重新生成")
        await self._sessions.delete_last_assistant(session_id)
        # 能力跟着会话走（§6.4）：不带的话研究/可视化会话点「重新生成」会退回聊天
        request = TurnRequest(
            session_id=session_id,
            message=last_user.content,
            capability=await self.session_capability(session_id),
            persist_user_message=False,
        )
        return await self.start_turn(request)

    async def session_capability(self, session_id: str | None) -> str:
        """会话记住的能力名（cron 等非前端入口用它补上 capability，没会话时回退 chat）。

        已下线能力的历史会话（解题/出题，2026-10-03 删除）一并回落 chat：否则
        「重新生成」会带着注册表里没有的能力名，被编排器以未知能力拒绝。
        """
        if not session_id:
            return "chat"
        session = await self._sessions.get_session(session_id)
        capability = session.capability if session is not None else "chat"
        from nnnu.runtime.registry.capability_registry import get_capability_registry

        names = {manifest.name for manifest in get_capability_registry().manifests()}
        if names and capability not in names:
            logger.info("会话 %s 存的能力 %s 已下线，回落 chat", session_id, capability)
            return "chat"
        return capability

    # ---- 订阅与重放（§7.20 resume 三源合流） ----

    async def subscribe_turn(self, turn_id: str, after_seq: int = 0) -> AsyncIterator[dict]:
        execution = self._executions.get(turn_id) or self._finished.get(turn_id)
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        # 运行中：回放 + 注册实时队列；已结束（LRU 内）：纯回放后即止
        replay = (
            [e for e in execution.events if e["seq"] > after_seq] if execution is not None else []
        )
        if execution is not None and execution.task is not None and not execution.task.done():
            execution.subscribers.append(queue)
            self._cancel_ask_timeout_on_subscribe(execution)
            live = True
        else:
            live = False
        for event in replay:
            yield event
        if live:
            while True:
                item = await queue.get()
                if item is None:
                    return
                yield item

    async def subscribe_session(self, session_id: str, after_seq: int = 0) -> AsyncIterator[dict]:
        """按 session 订阅：活动回合 → 回放+实时；否则从会话快照合成终止序列。"""
        active_turn = self._active_by_session.get(session_id)
        if active_turn is not None and active_turn in self._executions:
            async for event in self.subscribe_turn(active_turn, after_seq):
                yield event
            return
        # 已结束/跨重启：从最后 assistant 消息合成（§7.20 补发缓存事件的降级面）
        last = await self._sessions.get_last_message(session_id)
        if last is None:
            # 空会话：没有可恢复的东西，也**不是错**——「打开一条学习路径的聊天」就是这样，
            # 用户还没开口。回 error 会被前端当成不可恢复的故障弹红条（useChat 的 topError）。
            return
        if last.role != "assistant":
            yield {
                "type": StreamEventType.ERROR.value,
                "session_id": session_id,
                "turn_id": "",
                "seq": 0,
                "payload": {
                    "message": "会话无已完成回合可恢复",
                    "recoverable": False,
                },
                "event_id": new_id("evt"),
                "ts": 0.0,
            }
            return
        wire = [
            {
                "type": StreamEventType.CONTENT_DONE.value,
                "payload": {"full_text": last.content},
                "session_id": session_id,
                "turn_id": "",
                "seq": after_seq + 1,
                "event_id": new_id("evt"),
                "ts": last.created_at,
            },
            {
                "type": StreamEventType.DONE.value,
                "payload": {"response": last.content, "status": "completed", "synthesized": True},
                "session_id": session_id,
                "turn_id": "",
                "seq": after_seq + 2,
                "event_id": new_id("evt"),
                "ts": last.created_at,
            },
        ]
        for event in wire:
            yield event

    def subscriber_count(self, turn_id: str) -> int:
        execution = self._executions.get(turn_id)
        return len(execution.subscribers) if execution else 0

    def active_turn_for(self, session_id: str) -> str | None:
        return self._active_by_session.get(session_id)

    # ---- 回合执行 ----

    async def _apply_kb_selection(self, request: TurnRequest, session) -> None:
        """知识库选择（§7.9，粘性对齐上游）：显式带 kb_ids 的请求全量替换并落库（前端
        每条消息都带当前选择，所以空列表就是"取消选择"）；没带 kb_ids 的请求（regenerate、
        cron 回合、老客户端）沿用会话里的选择，不回写。落库失败不阻断回合。"""
        if "kb_ids" in request.model_fields_set:
            try:
                await self._sessions.set_kb_ids(session.id, list(request.kb_ids))
            except Exception:
                logger.warning("知识库选择持久化失败 session=%s", session.id, exc_info=True)
        else:
            request.kb_ids = list(session.kb_ids)

    async def _apply_model_selection(self, request: TurnRequest, session) -> None:
        """模型选择（§6.10，粘性对齐上游）：显式带 model 的请求全量替换并落库（null/空串 =
        清除，回到设置默认）；没带 model 的请求（regenerate、cron 回合、老客户端）沿用
        会话里的选择。会话里存的旧值若已不可用（provider 不在册/模型为空），告警后丢弃
        回退设置默认——粘性值不该把会话搞死。落库失败不阻断回合（同 _apply_kb_selection）。"""
        from nnnu.services.llm.factory import normalize_model_ref

        if "model" in request.model_fields_set:
            ref = normalize_model_ref(request.model)
            try:
                await self._sessions.set_model(session.id, ref)
            except Exception:
                logger.warning("模型选择持久化失败 session=%s", session.id, exc_info=True)
            request.model = ref
        else:
            ref = normalize_model_ref(session.model)
            if session.model and ref is None:
                logger.warning(
                    "会话 %s 存的模型 %r 已不可用，回退设置默认", session.id, session.model
                )
            request.model = ref

    async def _apply_agent_selection(self, request: TurnRequest, session) -> None:
        """子代理连接选择（§7.12 粘性）：显式带 agent_connection 的请求全量替换并落库
        （null/空串 = 取消选择）；没带的（regenerate、cron 回合、老客户端）沿用会话里存的。

        连接被删掉后这里不做存在性校验：值悬空时工具层会回退到「只有一条连接就自动选」，
        报错也是工具在需要用到它的时候才报——粘性值不该把整条会话搞死（同 _apply_model_selection
        放行未知模型名的理由）。
        """
        if "agent_connection" in request.model_fields_set:
            value = (request.agent_connection or "").strip() or None
            try:
                await self._sessions.set_agent_connection(session.id, value)
            except Exception:
                logger.warning("子代理连接选择持久化失败 session=%s", session.id, exc_info=True)
            request.agent_connection = value
        else:
            request.agent_connection = session.agent_connection

    async def _apply_capability_selection(self, request: TurnRequest, session) -> None:
        """能力选择（§6.4 粘性）：显式带 capability 的请求（前端每条消息都带）落库，切走再
        回来还是它；没带的（老客户端）沿用会话里存的。能力名合法性由编排器兜底——未知能力
        在那里报 error + TurnRejected，这里不做白名单（注册表是快照，不该当白名单用）。"""
        if "capability" in request.model_fields_set:
            try:
                await self._sessions.set_capability(session.id, request.capability)
            except Exception:
                logger.warning("能力选择持久化失败 session=%s", session.id, exc_info=True)
        else:
            request.capability = session.capability

    async def _apply_persona_selection(self, request: TurnRequest, session) -> None:
        """问答风格（§7.1 粘性）：显式带 persona 的请求全量替换并落库（null = 清除，回到
        无预设的默认助手）；没带的（regenerate、cron、伴侣入站、老客户端）沿用会话里存的。
        预设忽略描述、custom 用描述；合法性已在 TurnRequest 校验层拒绝。"""
        if "persona" in request.model_fields_set:
            persona = (request.persona or "").strip() or None
            description = (
                (request.persona_description or "").strip() or None
                if persona == CUSTOM_PERSONA
                else None
            )
            try:
                await self._sessions.set_persona(session.id, persona, description)
            except Exception:
                logger.warning("问答风格持久化失败 session=%s", session.id, exc_info=True)
            request.persona = persona
            request.persona_description = description
        else:
            request.persona = session.persona
            request.persona_description = session.persona_description

    async def _run_turn(self, execution: _TurnExecution) -> None:
        """回合主流程：上下文 → 编排器 → 持久化 → 收尾（单出口收尾，防重复落库）。"""
        request = execution.request
        session = None
        user_message: Message | None = None
        relay = asyncio.create_task(self._relay(execution))
        try:
            with turn_log_context(execution.turn_id, request.session_id):
                session = await self._sessions.ensure_session(
                    request.session_id,
                    capability=request.capability,
                    language=request.language or "zh",
                )
                execution.session_id = session.id
                execution.bus.session_id = session.id  # bus 创建时 session 未知，此处回填
                # 新会话同样注册：resume（按 session 订阅）依赖此映射找到活动回合
                self._active_by_session[session.id] = execution.turn_id
                await self._apply_kb_selection(request, session)
                await self._apply_model_selection(request, session)
                await self._apply_capability_selection(request, session)
                await self._apply_persona_selection(request, session)
                await self._apply_agent_selection(request, session)
                # session 解析后重入日志上下文：后续日志带真实 session_id
                with turn_log_context(execution.turn_id, session.id):
                    await self._run_turn_body(execution, request, session, relay)
                # 正常路径落到 else 分支统一收尾
        except asyncio.CancelledError:
            logger.info("回合被取消 turn=%s", execution.turn_id)
            try:
                await execution.bus.emit_stopped()
            except Exception:
                pass
            await self._finalize_turn(execution, session, user_message, relay, cancelled=True)
            raise
        except Exception:
            logger.exception("回合执行异常 turn=%s", execution.turn_id)
            try:
                await execution.bus.emit_error(message="回合执行异常", recoverable=False)
            except Exception:
                pass
            await self._finalize_turn(execution, session, user_message, relay)
        else:
            await self._finalize_turn(execution, session, user_message, relay)

    async def _run_turn_body(
        self, execution: _TurnExecution, request: TurnRequest, session, relay
    ) -> None:
        """session 解析后的回合主体（异常上抛，收尾全归 _run_turn 单出口）。

        引用解析顺序（§7.1）：先解析（纯查库）→ 快照随用户消息落库 → turn_start →
        warning → 历史会话引用 → 组装上下文。regenerate 不重落库，从末条 user 消息
        的 metadata 重建 TurnRefs 后**活查重解析**——被引记录移动了也能读到新位置。
        """
        user_message: Message | None
        if request.persist_user_message:
            # 引用先解析：快照（含 resolved 与解析时的归属）随消息一起落库，
            # 刷新后引用 chip 由它还原；查不到的项也进快照（resolved=false）
            ref_state = await self._resolve_turn_refs(request.refs)
            metadata: dict[str, Any] = {}
            if ref_state.snapshot:
                metadata["refs"] = ref_state.snapshot
            if request.attachments:
                # 附件快照同理：刷新后消息气泡上仍要能显示发过的文件/图片缩略图
                metadata["attachments"] = [
                    {"id": item.id, "name": item.name, "mime": item.mime}
                    for item in request.attachments
                ]
            user_message = Message.new(
                session_id=session.id,
                role="user",
                content=request.message,
                metadata=metadata,
            )
            # 用户消息落库（ask_user 挂起时对会话列表可见）+ 标题
            await self._sessions.append_message(user_message)
            await self._sessions.set_title_from_first_user(session.id)
        else:
            # regenerate：复用末条 user 消息为快照（§6.8），引用从 metadata 重建
            user_message = await self._sessions.get_last_user_message(session.id)
            if user_message is None:
                raise TurnRejected(f"会话 {session.id} 无用户消息可重新生成")
            # 重建出来的引用要**写回 request**：历史会话引用走的是 request.refs
            # （_resolve_turn_refs 也读它），不回填的话「重新生成」会静默丢掉它们
            request.refs = self._refs_from_metadata(user_message.metadata)
            ref_state = await self._resolve_turn_refs(request.refs)
        session_messages = await self._sessions.list_messages(session.id)

        await execution.bus.emit_turn_start(capability=request.capability, model=request.model)
        for warning in ref_state.warnings:
            await execution.bus.emit_warning(message=warning)
        ctx = build_unified_context(
            request,
            session,
            user_message,
            session_messages,
            language=request.language or session.language,
            history_refs=ref_state.history_refs,
            notebook_refs=ref_state.notebook_refs,
            question_refs=ref_state.question_refs,
            agent_session_refs=ref_state.agent_session_refs,
        )
        ctx.metadata["history_ref_transcripts"] = ref_state.history_transcripts
        ctx.metadata["agent_session_transcripts"] = ref_state.agent_session_payloads
        ctx.metadata["notebook_ref_payloads"] = ref_state.notebook_payloads
        ctx.metadata["question_ref_payloads"] = ref_state.question_payloads
        ctx.metadata["ask_user_fn"] = self._make_ask_user_fn(execution)
        await self._orchestrator.handle(ctx, execution.bus)

    async def _resolve_turn_refs(self, refs: TurnRefs) -> "_ResolvedRefs":
        """四类一次性引用在这里解析一次（regenerate 也走这里，活查重解析）。

        统一在**这一处**解析的理由不止省代码：快照要随用户消息一起落库，而消息在
        引用解析之后立刻写；把某一类留在后面（早先会话引用就是这样）它就进不了快照，
        「重新生成」时也就重建不出来，引用静默消失。
        """
        state = _ResolvedRefs()
        await self._resolve_session_refs(refs.sessions, state)
        await self._resolve_agent_session_refs(refs.agent_sessions, state)
        await self._resolve_notebook_refs(refs.notebooks, state)
        await self._resolve_question_refs(refs.questions, state)
        return state

    async def _resolve_session_refs(self, refs: list[str], state: "_ResolvedRefs") -> None:
        """本应用自己的历史会话（P2）：转录装入 metadata 供能力注入。

        引用的会话不存在 → warning 跳过，不阻断回合（宽容语义）。
        """
        for session_id in refs:
            ref_session = await self._sessions.get_session(session_id)
            if ref_session is None:
                state.warnings.append(f"引用的会话 {session_id} 不存在，已忽略")
                state.snapshot.append(
                    {"kind": "session", "session_id": session_id, "label": "", "resolved": False}
                )
                continue
            messages = await self._sessions.list_messages(session_id)
            state.history_refs.append(SessionRef(id=ref_session.id, title=ref_session.title))
            state.history_transcripts.append(
                {
                    "id": ref_session.id,
                    "title": ref_session.title,
                    "messages": [message.model_dump() for message in messages],
                }
            )
            state.snapshot.append(
                {
                    "kind": "session",
                    "session_id": ref_session.id,
                    "label": ref_session.title,
                    "resolved": True,
                }
            )

    async def _resolve_agent_session_refs(self, refs: list[str], state: "_ResolvedRefs") -> None:
        """导入的第三方 CLI 历史会话（§7.12）：读的是落盘的转录（分页读全量）。

        查不到（被删了、id 形状不对）→ warning + resolved=false，不阻断回合。
        转录读不出来（文件被手删了）同样按查不到处理：库里那行只是索引。
        """
        if not refs:
            return
        try:
            from nnnu.services.agents.imports import (
                MAX_PAGE,
                AgentSessionNotFound,
                get_agent_import_service,
            )

            service = get_agent_import_service()
        except RuntimeError:
            for session_id in refs:
                state.snapshot.append(_agent_session_snapshot(session_id, "", False))
            state.warnings.append("引用的导入会话不可用：子代理导入服务未装配")
            return
        for session_id in refs:
            session = await service.get_session(session_id)
            if session is None:
                state.snapshot.append(_agent_session_snapshot(session_id, "", False))
                state.warnings.append(f"引用的导入会话 {session_id} 不存在，已忽略")
                continue
            title = session.get("title", "")
            try:
                page = await service.read_transcript(session_id, limit=MAX_PAGE, offset=0)
            except AgentSessionNotFound:
                page = {"messages": [], "total": 0}
            if not page.get("total"):
                # 库里那行还在、正文文件没了（手删过 / 导一半中断）：索引不算数
                state.snapshot.append(_agent_session_snapshot(session_id, title, False))
                state.warnings.append(f"引用的导入会话 {session_id} 正文读不到了，已忽略")
                continue
            state.agent_session_refs.append(AgentSessionRef(id=session_id, title=title))
            state.agent_session_payloads.append(
                {
                    "id": session_id,
                    "source": session.get("source", ""),
                    "title": title,
                    "cwd": session.get("cwd", ""),
                    "messages": page.get("messages", []),
                }
            )
            state.snapshot.append(_agent_session_snapshot(session_id, title, True))

    async def _resolve_notebook_refs(self, refs: list[NotebookRef], state: "_ResolvedRefs") -> None:
        """记录按 record_id 全局查（不限定笔记本）——移动只改归属、id 不变，
        引用因此不随移动失效；查不到 → warning + 跳过 + resolved=false（宽容语义）。"""
        if not refs:
            return
        try:
            from nnnu.services.notebooks.service import get_notebook_service

            service = get_notebook_service()
        except RuntimeError:
            for ref in refs:
                state.snapshot.append(
                    _snapshot_entry(
                        "notebook_record", ref.record_id or "", False, notebook_id=ref.notebook_id
                    )
                )
            state.warnings.append("引用的笔记本记录不可用：笔记本服务未装配")
            return
        for ref in refs:
            record = await service.get_record(ref.record_id) if ref.record_id else None
            if record is None:
                state.snapshot.append(
                    _snapshot_entry("notebook_record", ref.record_id or "", False)
                )
                state.warnings.append(
                    f"引用的笔记本记录 {ref.record_id or '(未指定)'} 不存在，已忽略"
                )
                continue
            notebook = await service.get_notebook(record.notebook_id)
            state.notebook_refs.append(
                NotebookRef(notebook_id=record.notebook_id, record_id=record.id)
            )
            state.notebook_payloads.append(
                {
                    "record_id": record.id,
                    "notebook_id": record.notebook_id,
                    "notebook_name": notebook.name if notebook else "",
                    "title": record.title,
                    "content_md": record.content_md,
                }
            )
            state.snapshot.append(
                {
                    "kind": "notebook_record",
                    "notebook_id": record.notebook_id,  # 解析时的实际归属：移动后 chip 指新位置
                    "record_id": record.id,
                    "label": record.title,
                    "resolved": True,
                }
            )

    async def _resolve_question_refs(self, refs: list[QuestionRef], state: "_ResolvedRefs") -> None:
        """题目引用：按 id 查题库；查不到 → warning + 跳过（同历史会话引用的宽容语义）。"""
        if not refs:
            return
        try:
            from nnnu.services.question_bank.service import get_question_bank

            service = get_question_bank()
        except RuntimeError:
            for ref in refs:
                state.snapshot.append(_snapshot_entry("question", ref.question_id, False))
            state.warnings.append("引用的题目不可用：题库服务未装配")
            return
        for ref in refs:
            question = await service.get_question(ref.question_id)
            if question is None:
                state.snapshot.append(_snapshot_entry("question", ref.question_id, False))
                state.warnings.append(f"引用的题目 {ref.question_id} 不存在，已忽略")
                continue
            state.question_refs.append(QuestionRef(question_id=question.id))
            state.question_payloads.append(
                {
                    "question_id": question.id,
                    "stem": question.stem,
                    "options": list(question.options),
                    "answer": question.answer,
                    "explanation": question.explanation or "",
                    "knowledge_point": question.knowledge_point,
                }
            )
            state.snapshot.append(
                {
                    "kind": "question",
                    "question_id": question.id,
                    "label": _question_label(question.stem),
                    "resolved": True,
                }
            )

    @staticmethod
    def _refs_from_metadata(metadata: dict[str, Any]) -> TurnRefs:
        """从 user 消息的引用快照重建 TurnRefs（regenerate 用；坏条目宽容跳过）。

        每种引用类型在这里**必须有分支**：漏一种，那条引用在「重新生成」时就静默
        失效（快照还在消息上、正文没进上下文），排查起来只能靠对着代码数分支。
        """
        refs = TurnRefs()
        for entry in metadata.get("refs", []):
            if not isinstance(entry, dict):
                continue
            kind = entry.get("kind")
            if kind == "notebook_record" and entry.get("record_id"):
                refs.notebooks.append(
                    NotebookRef(
                        notebook_id=str(entry.get("notebook_id") or ""),
                        record_id=str(entry["record_id"]),
                    )
                )
            elif kind == "question" and entry.get("question_id"):
                refs.questions.append(QuestionRef(question_id=str(entry["question_id"])))
            elif kind == "session" and entry.get("session_id"):
                refs.sessions.append(str(entry["session_id"]))
            elif kind == "agent_session" and entry.get("agent_session_id"):
                refs.agent_sessions.append(str(entry["agent_session_id"]))
        return refs

    async def _relay(self, execution: _TurnExecution) -> None:
        """bus → wire（补 seq）→ 缓冲 + 订阅者扇出。"""
        async for event in execution.bus.subscribe():
            wire = event.to_wire(seq=execution.next_seq)
            execution.next_seq += 1
            self._buffer(execution, wire)
            for queue in execution.subscribers:
                queue.put_nowait(wire)

    @staticmethod
    def _buffer(execution: _TurnExecution, wire: dict) -> None:
        """缓冲一帧；子代理活动的同一个块只留最新一帧（§7.12）。

        活动流是「同一块被反复覆盖」的形态：一趟咨询几百上千帧，全留着的话断线重连
        要重放几万个 dict。同一个块**只留最新那一帧**（带着它自己的 seq 占住原位）——
        重连时按 seq 过滤就能拿到最新全文。代价是缓冲里同时活着的新旧帧不再严格
        单调（新帧占了老位置），但块帧本来就是覆盖写、重复投递无害，客户端只认
        「这块现在长什么样」。live 订阅者不受影响：它们各自早就拿到旧帧了。
        """
        if wire.get("type") == StreamEventType.SUBAGENT_EVENT.value:
            payload = wire.get("payload") or {}
            key = (str(payload.get("call_id") or ""), str(payload.get("block_id") or ""))
            if all(key):
                slot = execution.subagent_slots.get(key)
                if slot is not None:
                    execution.events[slot] = wire
                    return
                execution.subagent_slots[key] = len(execution.events)
        execution.events.append(wire)

    async def _finalize_turn(
        self,
        execution: _TurnExecution,
        session,
        user_message: Message | None,
        relay: asyncio.Task | None,
        *,
        cancelled: bool = False,
    ) -> None:
        """统一收尾（每步单独 suppress：收尾状态必须落库，不因单步失败中断）。"""
        bus = execution.bus
        # 1) 信封兜底（§6.5）：cost_summary + done 未发才补
        try:
            if not bus.terminal_emitted:
                await bus.emit_done(response="", status="cancelled" if cancelled else "completed")
        except Exception:
            logger.exception("信封兜底失败 turn=%s", execution.turn_id)
        # 2) 关闭总线并等 relay 排空——缓冲里的终局事件是持久化还原的依据
        try:
            bus.mark_closed()
        except Exception:
            pass
        if relay is not None:
            try:
                await relay
            except Exception:
                pass
        # 3) assistant 消息持久化（best-effort，含 partial）
        try:
            if session is not None:
                await self._persist_assistant(execution, session.id)
        except Exception:
            logger.exception("assistant 消息持久化失败 turn=%s", execution.turn_id)
        # 4) 会话活跃时间
        try:
            if session is not None:
                await self._sessions.touch_session(session.id)
        except Exception:
            logger.exception("会话 touch 失败")
        # 5) 成本落库（验收④）
        try:
            if session is not None:
                cost_event = self._last_event(execution, StreamEventType.COST_SUMMARY)
                if cost_event is not None and cost_event["payload"].get("per_model"):
                    await self._costs.record_turn(
                        session_id=session.id,
                        turn_id=execution.turn_id,
                        summary=cost_event["payload"],
                    )
        except Exception:
            logger.exception("成本落库失败 turn=%s", execution.turn_id)
        # 6) 执行迁入 _finished LRU（迟来重放）
        self._executions.pop(execution.turn_id, None)
        if session is not None:
            self._active_by_session.pop(session.id, None)
        self._finished[execution.turn_id] = execution
        self._finished.move_to_end(execution.turn_id)
        while len(self._finished) > FINISHED_LRU_SIZE:
            self._finished.popitem(last=False)
        # 7) 最后才投订阅者哨兵：订阅方（REST 收集/WS 转发）结束即全量收尾完成
        for queue in execution.subscribers:
            queue.put_nowait(None)
        execution.subscribers.clear()

    async def _persist_assistant(self, execution: _TurnExecution, session_id: str) -> None:
        """从事件缓冲还原 assistant 消息（无终局内容时不落空行）。"""
        done = self._last_event(execution, StreamEventType.DONE)
        response = ""
        tool_calls: list[dict] = []
        citations: list[dict] = []
        if done is not None:
            response = done["payload"].get("response", "")
            tool_calls = done["payload"].get("tool_calls", [])
            citations = done["payload"].get("citations", [])
        if not response:
            content_done = self._last_event(execution, StreamEventType.CONTENT_DONE)
            response = content_done["payload"]["full_text"] if content_done else ""
        thinking_parts = [
            e["payload"]["text"]
            for e in execution.events
            if e["type"] == StreamEventType.THINKING_DONE.value
        ]
        cost = self._last_event(execution, StreamEventType.COST_SUMMARY)
        if not response and not thinking_parts and not tool_calls and not citations:
            return  # 无任何产出（如立刻停止）不落空 assistant 行
        message = Message.new(
            session_id=session_id,
            role="assistant",
            content=response,
            thinking="".join(thinking_parts) or None,
            tool_calls=tool_calls,
            citations=citations,
            cost=cost["payload"] if cost else None,
        )
        await self._sessions.append_message(message)

    @staticmethod
    def _last_event(execution: _TurnExecution, type: StreamEventType) -> dict | None:
        for event in reversed(execution.events):
            if event["type"] == type.value:
                return event
        return None

    # ---- ask_user ----

    def _make_ask_user_fn(self, execution: _TurnExecution):
        """注入循环的暂停函数：emit ask_user → 阻塞等答复（或 5 分钟超时空答复）。"""

        async def ask_user_fn(
            question: str,
            options: list[dict[str, str]],
            ask_id: str,
            *,
            allow_free_text: bool = False,
            context: str = "",
        ) -> str:
            execution.awaiting_user_reply = True
            execution.pending_ask_id = ask_id
            execution.reply_queue = asyncio.Queue()
            await execution.bus.emit_ask_user(
                question=question,
                options=options,
                ask_id=ask_id,
                allow_free_text=allow_free_text,
                context=context,
            )
            timeout_task: asyncio.Task | None = None
            if not execution.subscribers:
                # §7.20：无前端连接时 5 分钟超时自动空答复（防挂起）
                timeout_task = asyncio.create_task(self._ask_timeout(execution, ask_id))
                execution.reply_timeout_task = timeout_task
            try:
                reply_ask_id, answer = await execution.reply_queue.get()
                await execution.bus.emit_ask_user_reply(ask_id=reply_ask_id, answer=answer)
                return answer
            finally:
                if timeout_task is not None and not timeout_task.done():
                    timeout_task.cancel()
                execution.awaiting_user_reply = False
                execution.pending_ask_id = None
                execution.reply_queue = None
                execution.reply_timeout_task = None

        return ask_user_fn

    async def _ask_timeout(self, execution: _TurnExecution, ask_id: str) -> None:
        try:
            await asyncio.sleep(ASK_TIMEOUT_S)
        except asyncio.CancelledError:
            return
        # 超时：空答复解除挂起（若已被真实答复解决则丢弃）
        if execution.awaiting_user_reply and execution.reply_queue is not None:
            logger.warning("ask_user 5 分钟无答复，空答复解除挂起 turn=%s", execution.turn_id)
            execution.reply_queue.put_nowait((ask_id, ""))

    def _cancel_ask_timeout_on_subscribe(self, execution: _TurnExecution) -> None:
        """订阅者到达 → 取消超时计时（用户回来作答了）。"""
        if execution.awaiting_user_reply and execution.reply_timeout_task is not None:
            if not execution.reply_timeout_task.done():
                execution.reply_timeout_task.cancel()
            execution.reply_timeout_task = None
