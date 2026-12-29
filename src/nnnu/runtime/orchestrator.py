"""ChatOrchestrator（§6.5）：所有入口的唯一收敛点（WS、未来 Partner 入站都调它）。

流程（与会话生命周期相关的 ensure/持久化由 TurnRuntime 承担——传输层职责）：
1. 解析请求：能力/工具/配置，非法组合 → error 事件 + TurnRejected；
2. 计算 ToolMountFlags → 从 ToolRegistry 取工具集（能力内部消费）；
3. CapabilityRegistry 取能力 → capability.run(ctx, bus)；
4. 统一信封兜底（§6.1）：bus.terminal_emitted 未置 → cost_summary + done；
5. 记忆 L1 轨迹：L1Sink 接口（P8 实现：begin_turn 在能力开跑前、record_turn 收尾），
   sink 抛异常只记日志——埋点不许拖累回合；
6. 返回 TurnResult（response/cost_summary 供传输层持久化）。

要求：编排器本身不含任何能力逻辑。
"""

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from nnnu.core.context import (
    AgentSessionRef,
    KbRef,
    ModelRef,
    NotebookRef,
    PersonaRef,
    QuestionRef,
    SessionRef,
    UnifiedContext,
)
from nnnu.core.events import StreamEvent, StreamEventType
from nnnu.core.stream_bus import StreamBus
from nnnu.core.tool_protocol import ToolMountFlags

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class TurnResult:
    turn_id: str
    session_id: str
    status: str  # completed | failed | cancelled | rejected
    response: str = ""
    cost_summary: dict[str, Any] = field(default_factory=dict)


class TurnRejected(Exception):
    """请求非法（未知能力/非法组合）：前置校验失败，回合被拒绝。"""


class TurnBusyError(Exception):
    """同 session 已有活动回合（§6.8 并发规则）。"""

    def __init__(self, session_id: str) -> None:
        super().__init__(f"会话 {session_id} 已有活动回合")
        self.session_id = session_id


class L1Sink(Protocol):
    """记忆 L1 轨迹写入（P8：services/memory/service.py）。"""

    async def begin_turn(
        self, turn_id: str, session_id: str | None, surface: str, user_message: str
    ) -> None: ...

    async def record_turn(
        self, turn_id: str, session_id: str | None, events: list[StreamEvent]
    ) -> None: ...


class ChatOrchestrator:
    def __init__(
        self,
        *,
        capabilities=None,  # CapabilityRegistry
        tools=None,  # ToolRegistry
        l1_sink: L1Sink | None = None,
    ) -> None:
        self._capabilities = capabilities
        self._tools = tools
        self._l1_sink = l1_sink

    async def handle(self, ctx: UnifiedContext, bus: StreamBus) -> TurnResult:
        capability = None
        if self._capabilities is not None:
            capability = self._capabilities.get(ctx.capability)
        if capability is None:
            message = f"未知能力 {ctx.capability}"
            await bus.emit_error(message=message, recoverable=False)
            raise TurnRejected(message)

        logger.info(
            "回合开始 capability=%s session=%s turn=%s",
            ctx.capability,
            ctx.session.id,
            bus.turn_id,
        )
        if self._l1_sink is not None:
            # 记忆分面默认跟能力走；伴侣回合由 config 指定自己的 partner 分面（§7.11）
            surface = str(ctx.config.get("memory_surface") or ctx.capability)
            try:  # 埋点失败绝不拖累回合（sink 内也自带一道兜底）
                await self._l1_sink.begin_turn(
                    bus.turn_id, ctx.session.id, surface, ctx.message.content
                )
            except Exception:
                logger.exception("L1 begin_turn 失败（turn=%s）", bus.turn_id)
        try:
            await capability.run(ctx, bus)
        except Exception:
            logger.exception("能力 %s 执行异常", ctx.capability)
            await bus.emit_error(message=f"能力 {ctx.capability} 执行异常", recoverable=False)

        # 统一信封兜底：能力漏发时由编排器补（§6.5 步骤 5）——恰好一次
        summary = ctx.cost.summary()
        if not any(e.type == StreamEventType.COST_SUMMARY for e in bus.history):
            await bus.emit_cost_summary(
                tokens=summary["tokens"], cost=summary["cost"], per_model=summary["per_model"]
            )
        if not bus.terminal_emitted:
            await bus.emit_done(response="", status="completed")

        if self._l1_sink is not None:
            try:
                await self._l1_sink.record_turn(bus.turn_id, ctx.session.id, bus.history)
            except Exception:
                logger.exception("L1 record_turn 失败（turn=%s）", bus.turn_id)

        return TurnResult(
            turn_id=bus.turn_id,
            session_id=ctx.session.id,
            status="completed",
            cost_summary=summary,
        )


def build_unified_context(
    request,  # TurnRequest
    session,  # services.sessions.models.Session
    user_message,  # services.sessions.models.Message
    session_messages: list,  # 会话历史（含当前消息）
    *,
    language: str,
    model_ref: ModelRef | None = None,
    history_refs: list[SessionRef] | None = None,
    notebook_refs: list[NotebookRef] | None = None,
    question_refs: list[QuestionRef] | None = None,
    agent_session_refs: list[AgentSessionRef] | None = None,
) -> UnifiedContext:
    """粘性（模型/persona/kb/语言取会话）vs 一次性（refs 仅当回合）——纯函数。

    附件参数与数量上限已在 TurnRequest 校验层拒绝（传输层 fail-fast）；
    三类引用均由传输层解析（存在性检查在其处完成，查不到的已剔除）。
    """
    from nnnu.services.llm.factory import parse_model_ref

    if model_ref is None and request.model:
        provider_id, model = parse_model_ref(request.model)
        model_ref = ModelRef(provider=provider_id or "", model=model)
    # §6.3 context_gated：有附件 → attachment_search；用户选了知识库 → rag
    # （rag 曾经"存在任意 ready 库就挂"，等于默认搜遍全部库；现改为用户按会话显式选择，
    #  没选就不挂，对齐上游 DeepTutor。cron 曾按"有定时任务"门控，但那是死锁——
    #  任务的唯一入口就是 cron 工具本身，零任务时工具不挂 → 永远建不了第一个任务，
    #  现改为可开关工具默认挂载）
    context_flags: set[str] = set()
    if request.attachments:
        context_flags.add("attachment_search")
    if request.kb_ids:
        context_flags.add("rag")
    # §7.5 学习路径八件只在 mastery_path 能力里挂：普通聊天挂上它们，模型会拿
    # mastery_status 当"开局第一步"，随口问个概念就推销"要不要建学习路径"
    # （2026-10-03 的 bug）。能力门就是一个上下文条件。
    if request.capability == "mastery_path":
        from nnnu.tools.builtin.mastery import MASTERY_TOOL_NAMES

        context_flags.update(MASTERY_TOOL_NAMES)
    # §7.2 工具开关：设置 chat 区与请求级配置合并（请求覆盖更具体，仅做并集/补集）
    from nnnu.services.settings.service import get_settings_service

    chat_settings = get_settings_service().load_area("chat")
    forced = set(request.config.get("forced_tools", [])) | set(
        chat_settings.get("tools_enabled", [])
    )
    suppressed = set(request.config.get("suppressed_tools", [])) | set(
        chat_settings.get("tools_disabled", [])
    )
    # 问答风格（§7.1 粘性）：传输层已把「显式请求值或会话现值」合并到 request 上；
    # 直接调用本函数的单测没带 persona 字段时，回退会话里存的值（保持旧语义）。
    persona_explicit = "persona" in request.model_fields_set or request.persona is not None
    persona_id = request.persona if persona_explicit else session.persona
    persona_description = (
        request.persona_description if persona_explicit else session.persona_description
    )
    return UnifiedContext(
        session=SessionRef(id=session.id, title=session.title),
        capability=request.capability,
        message=user_message,
        attachments=request.attachments,
        history_refs=history_refs or [],
        notebook_refs=notebook_refs or [],
        question_refs=question_refs or [],
        agent_session_refs=agent_session_refs or [],
        kb_refs=[KbRef(kb_id=kb_id) for kb_id in request.kb_ids],
        tool_flags=ToolMountFlags(
            context=context_flags,
            forced=forced,
            suppressed=suppressed,
        ),
        config=dict(request.config),
        persona=(
            PersonaRef(id=persona_id, description=persona_description) if persona_id else None
        ),
        language=language,
        model=model_ref,
        metadata={
            "session_messages": session_messages,
            # §7.12 粘性选中项：显式请求带的已由传输层合并过（request.agent_connection），
            # consult_subagent 从这里取「本会话用哪条连接」（空串 = 没选，工具自己兜底）
            "agent_connection": request.agent_connection or "",
        },
    )
