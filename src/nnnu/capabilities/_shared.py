"""能力之间的公共装配件：挂载工具、拼历史、注入附件。

chat 与 solve 两处都要这几件事，抽出来放这里，别再各写一份（附件注入尤其
不能抄两遍：解析缓存的路径、截断上限、视觉降级提示都得是同一套）。

历史与会话历史的细节见 chat 能力原先的注释（原样搬过来）：
- 会话历史只回放纯文本，**不回放 tool_calls**（落库的那份是给界面看的轨迹，
  形状不是线格式；OpenAI 契约里带 tool_calls 的 assistant 后面必须紧跟
  role="tool" 应答，照原样回放会被上游 422）；
- 附件解析缓存缺失/失败一律 warning 跳过，不阻断回合（§7.1）。
"""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Collection

from nnnu.core.agent_loop import ToolSet
from nnnu.core.events import StreamEvent
from nnnu.core.stream_bus import StreamBus
from nnnu.runtime import home
from nnnu.services.i18n.prompts import get_prompt_manager
from nnnu.services.llm.factory import ModelConfig
from nnnu.services.llm.protocol import LLMClient, LLMRequest
from nnnu.services.llm.provider_registry import build_registry, find_by_id, find_model
from nnnu.services.sessions.models import Message

if TYPE_CHECKING:
    from nnnu.core.context import UnifiedContext

logger = logging.getLogger(__name__)

# 附件注入上限（§7.1：注入是给模型直读的摘要，全量检索走 attachment_search）
PAGE_INJECT_MAX_CHARS = 2000  # 每页注入上限
ATTACHMENT_INJECT_MAX_CHARS = 12000  # 每附件注入总上限
HISTORY_REF_INJECT_MAX_CHARS = 6000  # 每个引用会话的转录注入上限
HISTORY_REF_MESSAGE_MAX_CHARS = 2000  # 引用会话中单条消息上限
# 笔记本记录/题目引用注入上限（§7.1 P9；两者共用一个总预算，超出合并省略行）
NOTEBOOK_REF_ITEM_MAX_CHARS = 4000  # 单条记录正文上限
QUESTION_REF_ITEM_MAX_CHARS = 2000  # 单条题目（题干+选项+答案+解析）上限
REF_INJECT_TOTAL_MAX_CHARS = 12000  # 笔记本+题目引用合计上限


@dataclass(slots=True)
class MountedTools:
    """本回合实际挂上的工具及其配套（描述文案、知识库名与映射）。"""

    tools: dict[str, Any] = field(default_factory=dict)
    descriptions: dict[str, str] = field(default_factory=dict)
    kb_names: list[str] = field(default_factory=list)
    rag_kbs: dict[str, str] = field(default_factory=dict)
    # 启用技能清单（§7.16）：非空 = 本回合挂了 read_skill，调用方把它接在系统提示尾部
    skills_note: str = ""

    def tool_lines(self) -> str:
        """给系统提示词用的「名字（说明）」清单。"""
        return ", ".join(f"{name}（{desc}）" for name, desc in self.descriptions.items()) or "无"

    def filtered(self, allowlist: Collection[str]) -> "MountedTools":
        """只留白名单里的工具（阶段能力分阶段收窄用；描述与库名照搬，不重新解析）。"""
        allowed = set(allowlist)
        return MountedTools(
            tools={name: tool for name, tool in self.tools.items() if name in allowed},
            descriptions={
                name: desc for name, desc in self.descriptions.items() if name in allowed
            },
            kb_names=self.kb_names,
            rag_kbs=self.rag_kbs,
            skills_note=self.skills_note,
        )

    def tool_set(self) -> ToolSet:
        """循环用的工具视图：rag 的 kb_name 收口成本回合挂载的库名（模型没得猜）。"""
        return ToolSet(
            self.tools,
            self.descriptions,
            parameter_overrides={"rag": {"properties": {"kb_name": {"enum": self.kb_names}}}},
        )


async def mount_tools(
    ctx: UnifiedContext, *, allowlist: Collection[str] | None = None
) -> MountedTools:
    """按工具开关挂载工具（§6.3），可选白名单收窄（阶段能力按阶段取子集，见 filtered）。

    工具描述文案取 `prompts/{lang}/chat.yaml:tool_descriptions.<name>`——工具目录
    是全站共用的那一份，solve 不另抄一套（与提示词 YAML 的 `system` 各管各的）。

    这里是异步的：启用技能清单要查库（skills_meta）。有启用技能就把 read_skill/
    load_tools 两个上下文条件标成命中（它们都是 CONTEXT_GATED——context 集合存的是
    工具名，见 orchestrator 的 context_flags），并把清单渲染进 MountedTools.skills_note；
    技能服务没装配或查询失败一律当没有技能（fail-closed）。
    """
    from nnnu.runtime.registry.tool_registry import get_tool_registry

    # 伴侣回合只列它挂载的技能（config 里带 skill_names，空列表 = 一个都不挂）；
    # 普通聊天没有这个键 → None → 沿用全部启用技能
    selected_skills = ctx.config.get("skill_names")
    skill_lines = await _skill_note_lines(
        [str(name) for name in selected_skills] if isinstance(selected_skills, list) else None
    )
    if skill_lines:
        ctx.tool_flags.context.update(SKILL_TOOL_NAMES)
    if await _cli_app_gate():
        ctx.tool_flags.context.update(CLI_APP_TOOL_NAMES)
    if _agent_gate():
        ctx.tool_flags.context.update(AGENT_TOOL_NAMES)
    if _obsidian_gate():
        ctx.tool_flags.context.update(OBSIDIAN_TOOL_NAMES)
    if _ima_gate():
        ctx.tool_flags.context.update(IMA_TOOL_NAMES)
    if _marginnote_gate():
        ctx.tool_flags.context.update(MARGINNOTE_TOOL_NAMES)
    mounted = get_tool_registry().mounted(ctx.tool_flags)
    if allowlist is not None:
        allowed = set(allowlist)
        mounted = {name: tool for name, tool in mounted.items() if name in allowed}
    # 本回合模型真能调的工具名：read_skill 输出末尾要如实附上（剧本点名了没挂的工具时用它兜底）
    ctx.metadata["mounted_tool_names"] = sorted(mounted)
    prompts = get_prompt_manager()

    def _describe(name: str, fallback: str) -> str:
        # 先问键在不在再渲染：MCP 工具的描述来自服务器、chat.yaml 里没有对应键，
        # 闷头 render 会每回合每个工具刷一行「提示词键缺失」告警
        key = f"tool_descriptions.{name}"
        text = (
            prompts.render("chat", ctx.language, key)
            if prompts.has_key("chat", ctx.language, key)
            else ""
        )
        return text or fallback

    descriptions = {
        name: _describe(name, tool.definition.description) for name, tool in mounted.items()
    }
    kb_names, rag_kbs = resolve_kb_names(ctx)
    skills_note = ""
    if skill_lines and "read_skill" in mounted:
        skills_note = (
            prompts.render(
                "skills",
                ctx.language,
                "note",
                skills="\n".join(skill_lines),
                tools=", ".join(sorted(mounted)),
            )
            or "\n".join(skill_lines)  # 提示词文件缺失也别把清单吞了
        )
    return MountedTools(
        tools=mounted,
        descriptions=descriptions,
        kb_names=kb_names,
        rag_kbs=rag_kbs,
        skills_note=skills_note,
    )


SKILL_TOOL_NAMES = ("read_skill", "load_tools")  # 技能两件的上下文条件（等于工具名）
CLI_APP_TOOL_NAMES = ("list_cli_apps", "run_cli_app")  # 命令行应用两件（§7.18）
AGENT_TOOL_NAMES = ("consult_subagent",)  # 子代理咨询（§7.12）
# 外部库三组（§7.9 P14）：挂载/连好/配对才开对应的门
OBSIDIAN_TOOL_NAMES = ("obsidian_list", "obsidian_read", "obsidian_write")
IMA_TOOL_NAMES = ("ima_browse", "ima_search", "ima_read", "ima_write_note")
MARGINNOTE_TOOL_NAMES = (
    "marginnote_search",
    "marginnote_list",
    "marginnote_read",
    "marginnote_links",
)


def _agent_gate() -> bool:
    """配了至少一条子代理连接才开这门（§7.12）；没装配/读配置失败一律当没配（fail-closed）。

    门只保证「有东西可调」，不等于用户同意：真要关，走设置里的工具禁用线
    （consult_subagent 是普通上下文门控工具，suppressed 优先）。
    """
    try:
        from nnnu.services.agents.service import get_agent_service

        return get_agent_service().count() > 0
    except Exception:
        logger.warning("子代理连接配置读取失败，本回合不开这门", exc_info=True)
        return False


async def _cli_app_gate() -> bool:
    """装了至少一件命令行应用才开这门（§7.18）；任何失败都当没装（fail-closed）。

    条件是「目录里至少有一件程序真的找得到」而不是「apps.json 里有记录」——理由同
    install.is_installed：用户本机 PATH 上本来就有 ffmpeg 时，界面显示「已装」，
    模型这边却拿不到 run_cli_app，是最难解释的一种不一致。
    """
    try:
        from nnnu.services.cli_apps.service import get_cli_app_service

        return bool(get_cli_app_service().installed_ids())
    except Exception:
        logger.warning("命令行应用清单读取失败，本回合不开这门", exc_info=True)
        return False


def _obsidian_gate() -> bool:
    """挂了至少一个 Obsidian vault 才开这门；服务未装配/读盘失败一律不开。"""
    try:
        from nnnu.services.external_libs.obsidian import get_obsidian_service

        return bool(get_obsidian_service().list_vaults())
    except Exception:
        logger.warning("Obsidian 库清单读取失败，本回合不开这门", exc_info=True)
        return False


def _ima_gate() -> bool:
    """IMA 三项配置齐了才开这门（凭证错在调用时由工具自己报，不在这里探测）。"""
    try:
        from nnnu.services.external_libs.ima import is_ima_configured

        return is_ima_configured()
    except Exception:
        logger.warning("IMA 配置读取失败，本回合不开这门", exc_info=True)
        return False


def _marginnote_gate() -> bool:
    """至少配对过一台 MarginNote 设备才开这门。"""
    try:
        from nnnu.services.external_libs.marginnote import get_marginnote_service

        return get_marginnote_service().is_active()
    except Exception:
        logger.warning("MarginNote 设备清单读取失败，本回合不开这门", exc_info=True)
        return False


async def _skill_note_lines(selected: list[str] | None = None) -> list[str]:
    """启用技能的单行清单（note_line 式样）；任何失败都返回空 = 不开技能门。

    `selected=None` = 全部启用技能（普通聊天）；给了列表就只留名单里的那些，
    空列表自然得到空清单 → 技能门不开（伴侣没挂技能）。
    """
    try:
        from nnnu.services.skills.service import get_skill_service
        from nnnu.services.skills.spec import SkillFrontmatter, note_line

        payload = await get_skill_service().note_payload()
    except RuntimeError:
        return []  # 服务未装配（测试直跑等）：不当成错误
    except Exception:
        logger.warning("技能清单读取失败，本回合不开技能门", exc_info=True)
        return []
    if selected is not None:
        wanted = set(selected)
        payload = [item for item in payload if str(item["name"]) in wanted]
    return [
        note_line(
            SkillFrontmatter(
                name=str(item["name"]),
                description=str(item["description"]),
                when_to_use=str(item.get("when_to_use") or ""),
            )
        )
        for item in payload
    ]


def resolve_kb_names(ctx: UnifiedContext) -> tuple[list[str], dict[str, str]]:
    """会话选中的知识库 →（库名列表，保持选择顺序；库名 → kb_id 映射）。

    只认 ready 且有活跃版本的库（删了/没建完的一律当没选，fail-closed）；
    重名时后选中的覆盖前者，列表里只留一个。
    """
    from nnnu.services.knowledge.service import get_kb_service
    from nnnu.services.knowledge.types import KB_READY

    if not ctx.kb_refs:
        return [], {}
    try:
        service = get_kb_service()
    except RuntimeError:
        return [], {}
    names: list[str] = []
    mapping: dict[str, str] = {}
    for ref in ctx.kb_refs:
        try:
            manifest = service.get_kb(ref.kb_id)
        except Exception:
            logger.warning("知识库 %s 解析失败，按未挂载处理", ref.kb_id, exc_info=True)
            continue
        if manifest is None or manifest.status != KB_READY or manifest.active_version <= 0:
            continue
        if manifest.name not in mapping:
            names.append(manifest.name)
        mapping[manifest.name] = ref.kb_id
    return names, mapping


def session_history(ctx: UnifiedContext) -> list[dict]:
    """会话历史 → OpenAI 消息格式（§6.8；只回放纯文本，不回放工具轨迹）。

    当前消息按 id 过滤（编排器可能已落库），由调用方经 build_user_message 追加。
    """
    history: list[dict] = []
    messages: list[Message] = ctx.metadata.get("session_messages", [])
    for message in messages:
        if message.id == ctx.message.id:
            continue
        if message.role == "user":
            history.append({"role": "user", "content": message.content})
        elif message.role == "assistant" and message.content:
            # 纯工具回合的 assistant 没有正文，回放空 content 会被上游判非法
            history.append({"role": "assistant", "content": message.content})
    return history


MEMORY_INJECT_META_KEY = "memory_inject_note"


def memory_injection_note(ctx: UnifiedContext) -> str:
    """首回合注入：L3 画像摘录（§7.10 补做）。

    只在会话第一个用户回合生效（判定同 session_history：历史里只剩当前消息）；
    未装配记忆服务 / 用户关掉开关 / 空记忆 / 任何异常 → 返回 ""，绝不阻断回合。
    结果（含空串）memo 进 ctx.metadata：研究能力同回合会调两次 build_user_message，
    不 memo 会重复读盘、也防止未来调用方各自判定首回合。
    """
    if MEMORY_INJECT_META_KEY in ctx.metadata:
        return str(ctx.metadata[MEMORY_INJECT_META_KEY])
    note = ""
    try:
        if not session_history(ctx):
            from nnnu.services.memory.inject import build_injection
            from nnnu.services.memory.service import get_memory_service

            service = get_memory_service()
            if service is not None and service.config().inject_enabled:
                note = build_injection(service.store, ctx.language)
    except Exception:  # 注入是锦上添花，任何失败都不许拖挂回合
        logger.warning("记忆注入失败，按无注入处理", exc_info=True)
    ctx.metadata[MEMORY_INJECT_META_KEY] = note
    return note


async def build_user_message(
    ctx: UnifiedContext, bus: StreamBus, provider_id: str | None, model: str
) -> dict:
    """当前用户消息：文本附件带页码标记注入正文，图片走视觉模型（多模态 parts）。

    同时把解析页装进 ctx.metadata["attachment_index"] 供 attachment_search 检索。
    附件解析缓存缺失/失败 → warning 跳过，不阻断回合（§7.1 解析缓存有清理入口）。
    """
    attachment_texts: list[str] = []
    image_parts: list[dict] = []
    index_entries: list[dict[str, Any]] = []
    for attachment in ctx.attachments:
        directory = home.get_data_root() / "user" / "uploads" / ctx.session.id / attachment.id
        parsed_path = directory / "parsed.json"
        if not parsed_path.is_file():
            await bus.emit_warning(message=f"附件《{attachment.name}》解析缓存缺失，已忽略")
            continue
        try:
            parsed: dict[str, Any] = json.loads(parsed_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            await bus.emit_warning(message=f"附件《{attachment.name}》解析缓存损坏，已忽略")
            continue
        if parsed.get("kind") == "image":
            await _inject_image(ctx, bus, attachment, directory, image_parts, provider_id, model)
        elif not parsed.get("ok"):
            await bus.emit_warning(
                message=f"附件《{attachment.name}》解析失败（{parsed.get('error', '未知')}），已忽略"
            )
        else:
            pages = parsed.get("pages") or []
            if pages:
                index_entries.append({"id": attachment.id, "name": attachment.name, "pages": pages})
                attachment_texts.append(
                    format_paged_attachment(attachment.name, pages, ctx.language)
                )
            elif parsed.get("text"):
                text = str(parsed["text"])[:ATTACHMENT_INJECT_MAX_CHARS]
                attachment_texts.append(f"【附件《{attachment.name}》】\n{text}")
    if index_entries:
        ctx.metadata["attachment_index"] = index_entries

    content_text = ctx.message.content
    # 首回合记忆摘录在最前（背景），附件与引用转录随后（本次请求的载荷）
    memory_note = memory_injection_note(ctx)
    # 一次性引用：历史会话转录 + 导入的 CLI 历史会话（§7.12）+ 笔记本记录/题目
    # （§7.1；笔记本与题目共用一个总预算，两类转录各自逐条封顶）
    ref_texts = [
        format_history_ref(ref, ctx.language)
        for ref in ctx.metadata.get("history_ref_transcripts", [])
    ] + [
        format_agent_session_ref(ref, ctx.language)
        for ref in ctx.metadata.get("agent_session_transcripts", [])
    ]
    entity_texts = [
        format_notebook_ref(payload, ctx.language)
        for payload in ctx.metadata.get("notebook_ref_payloads", [])
    ] + [
        format_question_ref(payload, ctx.language)
        for payload in ctx.metadata.get("question_ref_payloads", [])
    ]
    ref_texts.extend(_cap_ref_texts(entity_texts, ctx.language))
    injected = ([memory_note] if memory_note else []) + [*attachment_texts, *ref_texts]
    if injected:
        content_text += "\n\n" + "\n\n".join(injected)
    if image_parts:
        # 多模态 parts：文本在前、图片在后（OpenAI 兼容格式）
        return {
            "role": "user",
            "content": [{"type": "text", "text": content_text}, *image_parts],
        }
    return {"role": "user", "content": content_text}


async def complete_with_cost(
    ctx: UnifiedContext,
    client: LLMClient,
    model_config: ModelConfig,
    *,
    messages: list[dict[str, Any]],
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> str:
    """阶段能力内部的一次非流式调用（如出题的审校轮），用量并进本回合成本。

    用能力自己那个 client——重开一个会丢掉脚本化测试的步进；成本记进 `ctx.cost`，
    不是 `ctx.metadata["cost_tracker"]`（那是给工具用的，见 agent_loop 的 ToolContext）。
    """
    response = await client.complete(
        LLMRequest(
            messages=messages,
            model=model_config.model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
    )
    if response.usage:
        ctx.cost.add_usage(
            provider=model_config.provider_id or "",
            model=model_config.model,
            input_tokens=int(
                response.usage.get("prompt_tokens") or response.usage.get("input_tokens") or 0
            ),
            output_tokens=int(
                response.usage.get("completion_tokens") or response.usage.get("output_tokens") or 0
            ),
        )
    return response.text or ""


def strip_label_prefix(option: str, position: int) -> str:
    """剥掉模型爱写的选项前缀（"A. 文本" / "A、文本" / "(A) 文本"）。

    mastery_path 用：不剥的话界面上会显示成「A. A. 4」。
    """
    labels = "ABCDEFGH"
    text = option.strip()
    for prefix in (
        f"{labels[position]}.",
        f"{labels[position]}、",
        f"{labels[position]})",
        f"({labels[position]})",
    ):
        if text.startswith(prefix):
            return text[len(prefix) :].strip()
    return text


def append_user_text(message: dict, extra: str) -> dict:
    """在用户消息后面接一段文本（阶段能力用它带上前一阶段产出与阶段指令）。

    多模态 parts 的情况接在首个 text part 上，图片 part 原样保留。
    """
    if not extra:
        return message
    content = message.get("content")
    if isinstance(content, list):
        parts = [dict(part) for part in content]
        for part in parts:
            if part.get("type") == "text":
                part["text"] = f"{part.get('text', '')}\n\n{extra}"
                break
        else:
            parts.insert(0, {"type": "text", "text": extra})
        return {**message, "content": parts}
    return {**message, "content": f"{content or ''}\n\n{extra}"}


async def _inject_image(
    ctx: UnifiedContext,
    bus: StreamBus,
    attachment: Any,
    directory: Path,
    image_parts: list[dict],
    provider_id: str | None,
    model: str,
) -> None:
    """图片附件 → base64 data URI 多模态 part；模型不支持视觉时 warning 跳过。"""
    if not supports_vision(provider_id, model):
        await bus.emit_warning(
            message=f"图片附件《{attachment.name}》已忽略：当前模型不支持视觉输入"
        )
        return
    originals = sorted(directory.glob("original.*"))
    if not originals:
        await bus.emit_warning(message=f"图片附件《{attachment.name}》文件缺失，已忽略")
        return
    raw = originals[0].read_bytes()
    mime = attachment.mime or "image/png"
    image_parts.append(
        {
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"},
        }
    )


def supports_vision(provider_id: str | None, model: str) -> bool:
    spec = find_by_id(build_registry(), provider_id) if provider_id else None
    info = find_model(spec, model) if spec else None
    return info is not None and "vision" in info.capabilities


def format_notebook_ref(ref: dict[str, Any], lang: str) -> str:
    """引用笔记本记录：标题给模型认出处，正文按单条上限截断（双语头，同历史会话）。"""
    label = ref.get("title") or ref.get("record_id")
    notebook = ref.get("notebook_name") or ""
    if lang == "zh":
        suffix = f"（笔记本「{notebook}」）" if notebook else ""
        header = f"【引用笔记本记录《{label}》{suffix}】"
    else:
        suffix = f' (notebook "{notebook}")' if notebook else ""
        header = f'[Referenced notebook record "{label}"{suffix}]'
    content = str(ref.get("content_md", ""))[:NOTEBOOK_REF_ITEM_MAX_CHARS]
    return f"{header}\n{content}"


def format_question_ref(ref: dict[str, Any], lang: str) -> str:
    """引用题库题目：题干/选项/答案/解析整块给模型（用户可能问「为什么选这个」）。"""
    labels = "ABCDEFGH"
    options = [str(option) for option in ref.get("options") or []]
    option_lines = [
        f"{labels[index]}. {option}" for index, option in enumerate(options[: len(labels)])
    ]
    if lang == "zh":
        lines = [f"【引用题目 id={ref.get('question_id')}】", f"题干：{ref.get('stem', '')}"]
        if option_lines:
            lines.append("选项：" + " ".join(option_lines))
        lines.append(f"参考答案：{ref.get('answer', '')}")
        if ref.get("explanation"):
            lines.append(f"解析：{ref['explanation']}")
    else:
        lines = [
            f"[Referenced question id={ref.get('question_id')}]",
            f"Stem: {ref.get('stem', '')}",
        ]
        if option_lines:
            lines.append("Options: " + " ".join(option_lines))
        lines.append(f"Reference answer: {ref.get('answer', '')}")
        if ref.get("explanation"):
            lines.append(f"Explanation: {ref['explanation']}")
    return "\n".join(lines)[:QUESTION_REF_ITEM_MAX_CHARS]


def _cap_ref_texts(texts: list[str], lang: str) -> list[str]:
    """笔记本/题目引用共用总预算：超限的合并成一条省略行（不逐条留半个）。"""
    budget = REF_INJECT_TOTAL_MAX_CHARS
    capped: list[str] = []
    for index, text in enumerate(texts):
        if budget <= 0:
            omitted = len(texts) - index
            capped.append(
                f"（另有 {omitted} 条引用因总长超限已省略）"
                if lang == "zh"
                else f"({omitted} more reference(s) omitted: total length limit reached)"
            )
            break
        capped.append(text[:budget])
        budget -= len(text)
    return capped


def format_history_ref(ref: dict[str, Any], lang: str) -> str:
    """引用会话转录（截断，仅 user/assistant 消息，思考与工具轨迹省略）。"""
    header = (
        f"【引用历史会话《{ref.get('title') or ref.get('id')}》】"
        if lang == "zh"
        else f'[Referenced history session "{ref.get("title") or ref.get("id")}"]'
    )
    role_labels = (
        {"user": "用户", "assistant": "助手"}
        if lang == "zh"
        else {
            "user": "User",
            "assistant": "Assistant",
        }
    )
    lines: list[str] = [header]
    budget = HISTORY_REF_INJECT_MAX_CHARS
    for message in ref.get("messages", []):
        role = message.get("role")
        if role not in role_labels or not message.get("content"):
            continue
        if budget <= 0:
            lines.append("…" if lang == "zh" else "...")
            break
        line = f"{role_labels[role]}：{str(message['content'])[:HISTORY_REF_MESSAGE_MAX_CHARS]}"
        lines.append(line[:budget])
        budget -= len(line)
    return "\n".join(lines)


def format_agent_session_ref(ref: dict[str, Any], lang: str) -> str:
    """引用**导入的**第三方 CLI 历史会话（§7.12）：与历史会话引用共用同一组额度。

    额度必须复用（`HISTORY_REF_INJECT_MAX_CHARS` / `HISTORY_REF_MESSAGE_MAX_CHARS`）：
    导入的转录动辄几千条，另发明一套上限就是给「一条引用吃穿 32K 预算」留门。
    正文形状与 `format_history_ref` 不同（落盘的是 `{role, text}` 一行条，不是会话
    消息的 `content`），所以是另一个函数而不是给它加开关。
    """
    from nnnu.services.agents.imports import SOURCE_LABELS

    source = SOURCE_LABELS.get(str(ref.get("source") or ""), str(ref.get("source") or ""))
    title = ref.get("title") or ref.get("id")
    header = (
        f"【引用 {source} 历史会话《{title}》】"
        if lang == "zh"
        else f'[Referenced {source} history session "{title}"]'
    )
    role_labels = (
        {"user": "用户", "assistant": "助手"}
        if lang == "zh"
        else {"user": "User", "assistant": "Assistant"}
    )
    lines: list[str] = [header]
    budget = HISTORY_REF_INJECT_MAX_CHARS
    for message in ref.get("messages", []):
        role = message.get("role")
        if role not in role_labels or not message.get("text"):
            continue
        if budget <= 0:
            lines.append("…" if lang == "zh" else "...")
            break
        line = f"{role_labels[role]}：{str(message['text'])[:HISTORY_REF_MESSAGE_MAX_CHARS]}"
        lines.append(line[:budget])
        budget -= len(line)
    return "\n".join(lines)


class SilentBus:
    """子循环用的 bus 壳：正文可选吞掉、error 可选降级成 warning（原 research._QuietBus）。

    不继承 `StreamBus`——继承会自带一份 `terminal_emitted`/`_history`，收尾判断就与真实
    bus 分叉了（solve 的 `_StageBus` 与 mastery 的 `_TurnTranscriptBus` 都踩过这条）。
    `__getattr__` 把其余方法原样转发。

    两个消费方：
    - deep_research 的并发子问题：吞正文（JSON、提炼、证据摘要都不该进聊天正文）、
      error 降级（一个子问题失败不能吃掉整个回合的信封）、吞思考（多条思考流交错
      会拼成碎卡）；
    - visualize 的三个阶段：原始产出（简报 JSON、代码、复查 JSON）由能力解析后
      自己拼最终正文，原文流出去只会让正文乱跳、还把契约围栏拆碎。
    """

    def __init__(
        self,
        bus: StreamBus,
        *,
        silent: bool = True,
        silent_thinking: bool = False,
        soften_errors: bool = False,
    ) -> None:
        self._bus = bus
        self._silent = silent
        self._silent_thinking = silent_thinking
        self._soften_errors = soften_errors

    def __getattr__(self, name: str) -> Any:
        return getattr(self._bus, name)

    async def emit_content_delta(self, *, text: str) -> StreamEvent | None:
        if self._silent:
            return None
        return await self._bus.emit_content_delta(text=text)

    async def emit_content_done(self, *, full_text: str) -> StreamEvent | None:
        if self._silent:
            return None
        return await self._bus.emit_content_done(full_text=full_text)

    async def emit_thinking_delta(self, *, text: str) -> StreamEvent | None:
        if self._silent_thinking:
            return None
        return await self._bus.emit_thinking_delta(text=text)

    async def emit_thinking_done(self, *, text: str) -> StreamEvent | None:
        if self._silent_thinking:
            return None
        return await self._bus.emit_thinking_done(text=text)

    async def emit_error(self, *, message: str, recoverable: bool = False) -> StreamEvent:
        if not self._soften_errors:
            return await self._bus.emit_error(message=message, recoverable=recoverable)
        return await self._bus.emit_warning(message=message)

    async def emit_stopped(self) -> StreamEvent | None:
        """子循环不掌回合格：stopped 由 TurnRuntime 兜底（`turn_runtime.py` 取消分支）。

        并发子问题下一个兄弟炸了要连带取消其余的，若被取消的循环各自 emit_stopped，
        `StreamBus` 的终局防双发会把信封提前封成 stopped——真正要报的异常反而发不出去。
        """
        if self._soften_errors:
            return None
        return await self._bus.emit_stopped()


def format_paged_attachment(name: str, pages: list[dict[str, Any]], lang: str) -> str:
    """PDF 附件按页注入（带页码标记，模型可引用页码；超限截断并提示走检索）。"""
    page_label = "第{n}页" if lang == "zh" else "Page {n}"
    header = (
        f"【附件《{name}》内容，共 {len(pages)} 页（引用时请标注页码）】"
        if lang == "zh"
        else f'[Attachment "{name}", {len(pages)} pages (cite the page number when referencing)]'
    )
    truncation_note = (
        "（内容过长已截断，可用 attachment_search 检索更多段落）"
        if lang == "zh"
        else "(content truncated; use attachment_search for more passages)"
    )
    lines = [header]
    budget = ATTACHMENT_INJECT_MAX_CHARS
    truncated = False
    for page in pages:
        text = str(page.get("text", "")).strip()
        if not text:
            continue
        if budget <= 0:
            truncated = True
            break
        chunk = f"[{page_label.format(n=page.get('page'))}]\n{text[:PAGE_INJECT_MAX_CHARS]}"
        lines.append(chunk[:budget])
        budget -= len(chunk)
    if truncated or budget <= 0:
        lines.append(truncation_note)
    return "\n\n".join(lines)
