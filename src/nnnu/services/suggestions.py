"""首页起步建议（§7.21 首页推荐；算法对照上游 DeepTutor 的 starter suggestions 自研实现）。

首页输入框下面的三条「接下来值得探索什么」。值得展示的是一条**跃迁**而不是复述：
从学习者最近的痕迹（对话、错题、笔记、知识库、书、文档、伴侣会话）里看出学科内容，
再点出关于它一个具体、值得搞懂的概念、区别、机制或问题；`prompt` 是用户点击后
当作本人消息直接发出去的第一人称完整提问。

素材两半（`_collect_material`）：
- **L3 长期记忆**：preferences → scope → profile → recent 四篇，总预算 6000 字符，
  每篇均分、用不完的额度顺延给下一篇；STALE 条目不进提示词。
- **最近活动痕迹**：各工作区存储的快照（不读正文，只要标题/题干/名字与时间），
  回看 30 天，合并成一张扁平列表**只按时间倒序**，过滤短于 3 字的标签与占位标题
  （新对话/未命名等），忽略大小写去重，截到 `trace_count` 条（设置区 starters，
  默认 20，范围 3–100）。本仓库没有上游那种知识库检索 trace 的 `query` 事件，
  所以只有快照这一路。

生成：调用当前默认模型（temperature 0.8、max_tokens 1500、超时 25 秒），要求只回
一个 3 元素的 JSON 数组 `{label, prompt}`；解析后按语言卡长度（zh 40/160、en 95/400）、
去重，**凑不满 3 条就整批丢弃**（不显示半截、也不给通用兜底文案）。

缓存与刷新（stale-while-revalidate）：
- 缓存文件 `data/user/suggestions/starters.json`，TTL 6 小时；
- 指纹 = sha1(输出语言 + L3 文本 + 每条痕迹的 `surface:label`)；
- 读接口永远立即返回缓存（`stale` 表示是否过期），后台在「指纹变了或超时」时重新生成，
  每用户 60 秒最多探一次、同一时刻只有一个在途任务；
- 手动换一批走 `refresh_suggestions`，同步生成、绕过 TTL；
- 「有素材却生成出空结果」是失败，不写缓存（否则会被锁死整个 TTL）；「确实没素材」
  才缓存空结果。
- 输出语言跟随外观设置的 `output_language`，切语言后旧缓存立即作废。
- 测试 / E2E 隔离开关：环境变量 `NNNU_SUGGESTIONS_DISABLED=1` 时直接回空、不调 LLM
  （scripted 测试的步骤按调用序消费，后台偷吃一次会让后续场景错位）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from nnnu.runtime import home
from nnnu.services.memory import paths as memory_paths
from nnnu.services.memory.store import MemoryStore
from nnnu.services.settings.atomic import atomic_write_json
from nnnu.services.settings.service import get_settings_service

logger = logging.getLogger(__name__)

# 首页给几条：一行一条，少于三条像残次品，多于三条把空屏变成菜单。
_COUNT = 3
# 同一个人的推荐不必一下午反复重写；也别隔了一整天的学习还不换。
_TTL_SECONDS = 6 * 3600
# 同一用户两次后台素材探测的最小间隔：页面加载会连发，素材不会这么快变。
_PROBE_INTERVAL_SECONDS = 60.0
_LLM_TIMEOUT = 25.0
# 三条中文建议的 JSON 通常 400+ 字、够 600–900 token：上游的 500 会把回复从半截截断
# （JSON 解析失败 → 整批丢弃），中文场景必须留足余量。
_LLM_MAX_TOKENS = 1500
# 「最近在忙什么」的回看窗口：30 天且有去重与条数截断，窗口长意味着有深度而不是更长。
_LOOKBACK_DAYS = 30
# L3 给提示词的字符预算：它是对学习者最凝练的一手材料，但增长没有上限，必须有界。
_MAX_PROFILE_CHARS = 6000
# 短于这个字数没有可展开的学科内容（名为 q 的库、搜 q2、没起名的草稿）。
_MIN_TOPIC_CHARS = 3
# 各入口在用户起名之前给的占位标题，不能当素材（过滤后再截断，避免占位吃掉名额）。
_PLACEHOLDER_LABELS = frozenset(
    {
        "new conversation",
        "new chat",
        "新对话",
        "未命名会话",
        "untitled",
        "untitled draft",
        "无标题",
        "未命名记录",
    }
)
# 一行建议与背后的消息的长度上限按语言分别卡：中文 20 字与英文 72 字符是同一行宽。
_MAX_LABEL_CHARS = {"zh": 40, "en": 95}
_MAX_PROMPT_CHARS = {"zh": 160, "en": 400}

# 每个用户同一时刻只跑一个后台探测；节流表同理（进程内，重启后多探一次无妨）。
_inflight: dict[str, asyncio.Task[Any]] = {}
_last_probe: dict[str, float] = {}

_DISABLED = ("1", "true", "yes", "on")


@dataclass(frozen=True, slots=True)
class Suggestion:
    """一条起步建议：显示的一行字 + 点击后作为本人消息发出的完整提问。"""

    label: str
    prompt: str

    def to_dict(self) -> dict[str, str]:
        return {"label": self.label, "prompt": self.prompt}


@dataclass(frozen=True, slots=True)
class SuggestionSet:
    """当前展示的一组建议，连同素材指纹与语言（判断何时该重生成）。"""

    suggestions: tuple[Suggestion, ...]
    language: str
    generated_at: float
    fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "suggestions": [item.to_dict() for item in self.suggestions],
            "language": self.language,
            "generated_at": self.generated_at,
            "fingerprint": self.fingerprint,
        }


def _disabled() -> bool:
    return os.environ.get("NNNU_SUGGESTIONS_DISABLED", "").strip().lower() in _DISABLED


# ── 缓存 ─────────────────────────────────────────────────────────────────


def _cache_path() -> Path:
    return home.get_data_root() / "user" / "suggestions" / "starters.json"


def _load() -> SuggestionSet | None:
    try:
        path = _cache_path()
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = tuple(
            Suggestion(label=str(item["label"]), prompt=str(item["prompt"]))
            for item in (raw.get("suggestions") or [])
            if isinstance(item, dict) and item.get("label") and item.get("prompt")
        )
        return SuggestionSet(
            suggestions=items,
            language=str(raw.get("language") or "zh"),
            generated_at=float(raw.get("generated_at") or 0.0),
            fingerprint=str(raw.get("fingerprint") or ""),
        )
    except Exception:
        logger.debug("起步建议缓存不可读", exc_info=True)
        return None


def _save(value: SuggestionSet) -> None:
    try:
        atomic_write_json(_cache_path(), value.to_dict())
    except Exception:
        logger.debug("起步建议缓存写失败", exc_info=True)


def _is_fresh(cached: SuggestionSet | None, language: str, *, now: float) -> bool:
    return (
        cached is not None
        and cached.language == language
        and now - cached.generated_at <= _TTL_SECONDS
    )


# ── 设置 ─────────────────────────────────────────────────────────────────


def _output_language() -> str:
    """建议的书写语言跟外观设置的「模型输出语言」走（与聊天回答一致）。"""
    try:
        value = str(get_settings_service().load_area("appearance").get("output_language") or "zh")
    except Exception:
        logger.debug("起步建议：输出语言读取失败", exc_info=True)
        return "zh"
    return value if value in ("zh", "en") else "zh"


def _trace_count() -> int:
    """给模型看最近多少条活动（设置区 starters，3–100，默认 20）。"""
    try:
        value = int(get_settings_service().load_area("starters").get("trace_count") or 20)
    except Exception:
        logger.debug("起步建议：设置区 starters 不可读", exc_info=True)
        return 20
    return max(3, min(100, value))


# ── 素材 ─────────────────────────────────────────────────────────────────

_SURFACE_LABELS_EN: dict[str, str] = {
    "chat": "conversation",
    "quiz": "practice question",
    "notebook": "note",
    "kb": "knowledge base",
    "book": "book",
    "cowriter": "document",
    "partner": "conversation",
}
_SURFACE_LABELS_ZH: dict[str, str] = {
    "chat": "对话",
    "quiz": "错题",
    "notebook": "笔记",
    "kb": "知识库",
    "book": "书",
    "cowriter": "文档",
    "partner": "对话",
}

# L3 四篇，越有用越靠前：排序决定超预算时谁先被砍。preferences 短而绝对，scope 带
# 「熟悉/在练/不确定」的划分（正是「接下来学什么」最想知道的），recent 放最后——
# 下面的痕迹列表已经把最近发生了什么说得更细。
_L3_ORDER = ("preferences", "scope", "profile", "recent")


def _is_zh(language: str) -> bool:
    return str(language or "zh").lower().startswith("zh")


@dataclass(frozen=True, slots=True)
class _RawHit:
    """某个工作区入口的一条快照：标签 + 时间（epoch 秒）。"""

    surface: str
    label: str
    ts: float


@dataclass(frozen=True, slots=True)
class _Topic:
    surface: str
    label: str
    ts: float


@dataclass(frozen=True, slots=True)
class _Material:
    """给模型的全部素材：学习者是谁（L3）+ 最近做了什么（痕迹列表）。"""

    profile: str
    topics: list[_Topic]

    def __bool__(self) -> bool:
        return bool(self.profile or self.topics)


def _render_l3(store: MemoryStore, cap: int) -> str:
    """L3 四篇渲染成「## 标题 + 条目」的纯文本；预算均分、余额顺延，跳过 STALE。"""
    per_slot = max(1, cap // len(_L3_ORDER))
    carry = 0
    blocks: list[str] = []
    for slot in _L3_ORDER:
        try:
            doc = store.load("l3", slot)
        except Exception:
            logger.debug("起步建议：L3 %s 读取失败", slot, exc_info=True)
            continue
        budget = per_slot + carry
        title = memory_paths.L3_TITLES.get(slot, slot)
        head = f"## {title}"
        lines: list[str] = []
        used = 0
        if len(head) <= budget:
            lines.append(head)
            used += len(head)
        for entry in doc.entries:
            if entry.stale:
                continue
            text = " ".join(entry.text.split())
            if not text:
                continue
            bullet = f"- {text}"
            if used + len(bullet) > budget:
                break
            lines.append(bullet)
            used += len(bullet)
        carry = budget - used
        if len(lines) > 1:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


async def _collect_session_hits(
    state: Any, push: Callable[[str, str, float | None], None], limit: int
) -> None:
    runtime = getattr(state, "runtime", None)
    manager = getattr(runtime, "_sessions", None)
    if manager is None:
        return
    for session in await manager.list_sessions(limit=limit, offset=0):
        push("chat", session.title, session.updated_at)


async def _collect_partner_hits(
    state: Any, push: Callable[[str, str, float | None], None], limit: int
) -> None:
    runtime = getattr(state, "runtime", None)
    manager = getattr(runtime, "_sessions", None)
    partners = getattr(state, "partners", None)
    if manager is None or partners is None:
        return
    for partner in partners.list():
        sessions = await manager.list_partner_sessions(partner.id, limit=limit, offset=0)
        for session in sessions:
            label = session.title or session.partner_conversation or session.id
            if partner.name:
                label = f"{label} · {partner.name}"
            push("partner", label, session.updated_at)


async def _collect_question_hits(
    state: Any, push: Callable[[str, str, float | None], None], limit: int
) -> None:
    service = getattr(state, "questions", None)
    if service is None:
        return
    for question in await service.list_questions(limit=min(limit, 200), offset=0):
        push("quiz", question.stem[:80], question.last_attempt_at or question.created_at)


async def _collect_notebook_hits(
    state: Any, push: Callable[[str, str, float | None], None], _limit: int
) -> None:
    service = getattr(state, "notebooks", None)
    if service is None:
        return
    for notebook in await service.list_notebooks():
        for record in await service.list_records(notebook.id):
            label = (
                f"{record.title} · {notebook.name}"
                if record.title
                else f"({record.id}) · {notebook.name}"
            )
            push("notebook", label, record.created_at)


async def _collect_kb_hits(
    state: Any, push: Callable[[str, str, float | None], None], _limit: int
) -> None:
    service = getattr(state, "kb", None)
    if service is None:
        return
    for manifest in service.list_kbs():
        push("kb", manifest.name, manifest.updated_at)


async def _collect_book_hits(
    state: Any, push: Callable[[str, str, float | None], None], _limit: int
) -> None:
    service = getattr(state, "book", None)
    if service is None:
        return
    for book in await service.list_books():
        push(
            "book",
            str(book.get("title") or book.get("id") or ""),
            book.get("updated_at") or book.get("created_at"),
        )


async def _collect_cowriter_hits(
    state: Any, push: Callable[[str, str, float | None], None], _limit: int
) -> None:
    service = getattr(state, "co_writer", None)
    if service is None:
        return
    for doc in await service.list_docs():
        push(
            "cowriter",
            str(doc.get("title") or doc.get("id") or ""),
            doc.get("updated_at") or doc.get("created_at"),
        )


_COLLECTORS: tuple[Callable[..., Any], ...] = (
    _collect_session_hits,
    _collect_partner_hits,
    _collect_question_hits,
    _collect_notebook_hits,
    _collect_kb_hits,
    _collect_book_hits,
    _collect_cowriter_hits,
)


def _select_topics(
    hits: list[_RawHit], trace_count: int, *, now: float | None = None
) -> list[_Topic]:
    """统一排序 + 过滤 + 去重 + 截断。纯函数：顺序只按时间，入口只是标签。"""
    moment = time.time() if now is None else now
    cutoff = moment - _LOOKBACK_DAYS * 86400
    ordered = [hit for hit in hits if hit.ts > 0 and hit.ts >= cutoff]
    ordered.sort(key=lambda hit: hit.ts, reverse=True)
    seen: set[str] = set()
    topics: list[_Topic] = []
    for hit in ordered:
        if len(topics) >= trace_count:
            break
        label = " ".join(hit.label.split())
        if len(label) < _MIN_TOPIC_CHARS or label.casefold() in _PLACEHOLDER_LABELS:
            continue
        if label.casefold() in seen:
            continue
        seen.add(label.casefold())
        topics.append(_Topic(surface=hit.surface, label=label, ts=hit.ts))
    return topics


async def _recent_topics(state: Any, trace_count: int, *, now: float | None = None) -> list[_Topic]:
    moment = time.time() if now is None else now
    limit = max(trace_count * 3, 60)
    hits: list[_RawHit] = []

    def push(surface: str, label: Any, ts: Any) -> None:
        try:
            stamp = float(ts) if ts else 0.0
        except (TypeError, ValueError):
            return
        text = str(label or "")
        if text:
            hits.append(_RawHit(surface=surface, label=text, ts=stamp))

    for collector in _COLLECTORS:
        if state is None:
            break
        try:
            await collector(state, push, limit)
        except Exception:
            logger.debug("起步建议：%s 采集失败", collector.__name__, exc_info=True)
    return _select_topics(hits, trace_count, now=moment)


async def _collect_material(trace_count: int, state: Any | None) -> _Material:
    profile = _render_l3(MemoryStore(home.get_data_root()), _MAX_PROFILE_CHARS)
    topics = await _recent_topics(state, trace_count)
    return _Material(profile=profile, topics=topics)


def _fingerprint(material: _Material, language: str) -> str:
    digest = hashlib.sha1(usedforsecurity=False)
    digest.update(language.encode("utf-8"))
    digest.update(material.profile.encode("utf-8"))
    for topic in material.topics:
        digest.update(b"\0")
        digest.update(f"{topic.surface}:{topic.label}".encode("utf-8"))
    return digest.hexdigest()[:16]


def _days_ago(ts: float, now: float) -> int | None:
    if ts <= 0:
        return None
    return max(0, int((now - ts) // 86400))


# ── 提示词与生成 ─────────────────────────────────────────────────────────

_SYSTEM_ZH = """你要为一名学习者提出三个「接下来值得探索什么」，每一条都是一行字，点一下就能开始。

你会看到这个学习者最近留下的痕迹——对话、错题、笔记、知识库、书、文档。你要做的是：看出这些痕迹背后的学科内容，再点出一个关于它的、具体且值得搞懂的概念、区别、机制或问题。

每一条是一个对象，包含两个字段：
- "label"：学习者看到的那行字。8 到 20 个字，结尾不加标点。它必须点出一个具体的概念、区别、机制或问题，而不是一类活动。
- "prompt"：学习者点击后，以自己口吻发出的那条消息。第一人称、完整、问得足够到位，好的回答能让他真正学到东西。

关键是一次跃迁，看这个例子：
  痕迹：[对话，2 天前] Agentic RAG 的检索流程
  好："Agentic RAG 和 naive RAG 的检索差在哪"
  差："接着讲 Agentic RAG 的检索流程"  <- 只是复述痕迹，没提出要搞懂的东西
  差："探索一下检索"                    <- 只说了领域，不是一个问题

其他好的形态："为什么链式法则是反向传播的基础" / "自注意力比 RNN 强在哪一步" / "特征值到底在度量什么" / "什么时候 BM25 反而比向量检索准"

规则：
- 只回复一个 JSON 数组，正好 3 个这样的对象。不要解释文字，不要 markdown 代码块。
- 每一条都必须能追溯到下面的素材。比素材字面多走一步正是要点——但绝不能引入素材里毫无根据的话题。
- 素材是原始活动记录，其中有噪音：随手建的文件、一个词的检索、没聊起来的对话。跳过它们，只在真正有内容的痕迹上做文章。宁可三条都从两条好素材里长出来，也不要有一条是关于 "hello" 的。
- 三条之间要有区别：取素材里不同的内容，也问不同类型的问题（一个区别、一个机制、一个为什么、一个边界情况）。
- 不要问候语、不要 emoji、字段文本里不要加引号。"""

_SYSTEM_EN = """You propose three things a learner should explore next. Each is one line they click to begin.

You are given traces of what they have been working on — conversations, practice questions, notes, knowledge bases, books, documents. Your job is to see the subject behind those traces and name something specific about it that is worth understanding.

Each proposal is an object with two fields:
- "label": the line they read. 4 to 10 words, no ending punctuation. It names a specific idea, distinction, mechanism or question — never an activity.
- "prompt": the message sent as the learner's own words when they click. First person, complete, and pointed enough that a good answer teaches them something.

The move you are making, in one example:
  Trace: [conversation, 2d ago] Agentic RAG retrieval flow
  GOOD: "How agentic RAG differs from naive RAG"
  BAD:  "Continue the Agentic RAG conversation"  <- restates the trace; proposes nothing to understand
  BAD:  "Explore retrieval"                      <- names a field, not a question

Other good shapes: "Why the chain rule underlies backpropagation" / "Where self-attention beats a plain RNN" / "What an eigenvalue actually measures" / "When BM25 still beats embeddings"

Rules:
- Reply with ONLY a JSON array of exactly 3 such objects. No prose, no markdown fence.
- Every proposal must be traceable to the material below. Going one step beyond what it literally says is the point — but never introduce a subject with no root in it.
- The material is raw activity and some of it is noise: a scratch file, a one-word search, a conversation that went nowhere. Skip those and build on the traces that carry a real subject. Three proposals from two good traces beat three that include one about "hello".
- Make the three differ: different subjects from the material, and different kinds of question (a distinction, a mechanism, a why, a boundary case).
- No greetings, no emoji, no quotes around the fields' text."""


def _render_topics(topics: list[_Topic], zh: bool, now: float) -> str:
    labels = _SURFACE_LABELS_ZH if zh else _SURFACE_LABELS_EN
    lines: list[str] = []
    for topic in topics:
        kind = labels.get(topic.surface, topic.surface)
        days = _days_ago(topic.ts, now)
        if days is None:
            when = ""
        elif zh:
            when = "，今天" if days == 0 else f"，{days} 天前"
        else:
            when = ", today" if days == 0 else f", {days}d ago"
        lines.append(f"- [{kind}{when}] {topic.label}")
    return "\n".join(lines)


def _bound(table: dict[str, int], language: str) -> int:
    return table["zh"] if _is_zh(language) else table["en"]


def _sanitize(raw: str, language: str = "zh") -> tuple[Suggestion, ...]:
    """解析成恰好 3 条可用建议，或一条都不要（半截比空着更像渲染出错）。"""
    from nnnu.services.llm.json_reply import parse_json_reply

    decoded = parse_json_reply(raw)
    if not isinstance(decoded, list):
        return ()
    max_label = _bound(_MAX_LABEL_CHARS, language)
    max_prompt = _bound(_MAX_PROMPT_CHARS, language)
    items: list[Suggestion] = []
    seen: set[str] = set()
    for entry in decoded:
        if not isinstance(entry, dict):
            continue
        label = " ".join(str(entry.get("label") or "").split()).strip("\"'“”‘’ ")
        prompt = " ".join(str(entry.get("prompt") or "").split()).strip("\"'“”‘’ ")
        if not label or not prompt:
            continue
        if len(label) > max_label or len(prompt) > max_prompt:
            continue
        if label.casefold() in seen:
            continue
        seen.add(label.casefold())
        items.append(Suggestion(label=label, prompt=prompt))
    return tuple(items[:_COUNT]) if len(items) >= _COUNT else ()


async def _complete(system_prompt: str, user_prompt: str) -> str:
    """用默认模型做一次非流式调用（建议不是事实，温度给高一点）。"""
    from nnnu.services.llm.factory import create_client, resolve_model_config
    from nnnu.services.llm.protocol import LLMRequest

    model_config = resolve_model_config()
    client = create_client(
        model_config.model,
        provider_id=model_config.provider_id,
        base_url=model_config.base_url,
        api_key=model_config.api_key,
    )
    response = await client.complete(
        LLMRequest(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            model=model_config.model,
            temperature=0.8,  # 建议可以有些变化，它们不是事实
            max_tokens=_LLM_MAX_TOKENS,
        )
    )
    return response.text or ""


async def _generate(language: str, material: _Material) -> SuggestionSet:
    """从素材生成一组新建议；失败或无素材时返回空集合，绝不抛错。"""
    fingerprint = _fingerprint(material, language)
    now = time.time()
    empty = SuggestionSet(
        suggestions=(), language=language, generated_at=now, fingerprint=fingerprint
    )
    if not material:
        # 没有可依据的素材：宁可不给，也不让模型凭空编造学习历史。
        return empty

    zh = _is_zh(language)
    sections: list[str] = []
    if material.profile:
        sections.append(
            ("# 关于这个学习者（长期记忆）\n" if zh else "# What is known about this learner\n")
            + material.profile
        )
    if material.topics:
        sections.append(
            ("# 最近的活动痕迹\n" if zh else "# Recent activity\n")
            + _render_topics(material.topics, zh, now)
        )
    closing = (
        "\n请提出那三个探索方向。" if zh else "\nPropose the three things worth exploring next."
    )
    user_prompt = "\n\n".join(sections) + "\n" + closing
    try:
        raw = await asyncio.wait_for(
            _complete(_SYSTEM_ZH if zh else _SYSTEM_EN, user_prompt),
            timeout=_LLM_TIMEOUT,
        )
    except Exception:
        logger.debug("起步建议：LLM 调用失败或超时", exc_info=True)
        return empty
    sanitized = _sanitize(raw, language)
    if not sanitized:
        logger.warning("起步建议：模型回复未通过校验（%d 字符，可能被截断）", len(raw))
    return SuggestionSet(
        suggestions=sanitized,
        language=language,
        generated_at=now,
        fingerprint=fingerprint,
    )


async def _generate_and_cache(language: str, material: _Material) -> SuggestionSet:
    """生成并写缓存；「有素材却空结果」视为失败不落盘，下次访问会再试。"""
    value = await _generate(language, material)
    if value.suggestions or not material:
        _save(value)
    return value


# ── 公共入口 ─────────────────────────────────────────────────────────────


async def refresh_suggestions(state: Any = None) -> SuggestionSet:
    """立即生成一组新建议（手动「换一批」）。"""
    language = _output_language()
    if _disabled():
        return SuggestionSet(
            suggestions=(), language=language, generated_at=time.time(), fingerprint=""
        )
    material = await _collect_material(_trace_count(), state)
    return await _generate_and_cache(language, material)


async def _regenerate_if_due(state: Any) -> None:
    """后台是否该重生成：指纹变了或缓存过期才花一次 LLM 调用。"""
    if _disabled():
        return
    language = _output_language()
    material = await _collect_material(_trace_count(), state)
    fingerprint = _fingerprint(material, language)
    cached = _load()
    if (
        cached is not None
        and _is_fresh(cached, language, now=time.time())
        and cached.fingerprint == fingerprint
    ):
        return
    await _generate_and_cache(language, material)


def _schedule_probe(state: Any = None, *, force: bool = False) -> None:
    """后台探测：按用户去重、按间隔节流；force 只跳过间隔不跳过在途保护。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    key = str(_cache_path())
    now = time.monotonic()
    pending = _inflight.get(key)
    if pending is not None and not pending.done():
        return
    if not force and now - _last_probe.get(key, 0.0) < _PROBE_INTERVAL_SECONDS:
        return
    _last_probe[key] = now

    async def _go() -> None:
        try:
            await _regenerate_if_due(state)
        except Exception:
            logger.debug("起步建议后台刷新失败", exc_info=True)
        finally:
            if _inflight.get(key) is task:
                _inflight.pop(key, None)

    task = loop.create_task(_go())
    _inflight[key] = task


async def get_suggestions(state: Any = None) -> dict[str, Any]:
    """读接口：只同步读一个小 JSON 文件，永远立即返回；过期或素材变化交给后台重生成。"""
    language = _output_language()
    if _disabled():
        return {
            "suggestions": [],
            "language": language,
            "generated_at": 0.0,
            "fingerprint": "",
            "stale": False,
        }
    cached = _load()
    fresh = _is_fresh(cached, language, now=time.time())
    # 换成别的语言的缓存不是过期，是不能用：刚改了设置，此刻就该安排重生成。
    _schedule_probe(state, force=cached is not None and cached.language != language)

    if cached is not None and cached.language == language:
        return {**cached.to_dict(), "stale": not fresh}
    return {
        "suggestions": [],
        "language": language,
        "generated_at": 0.0,
        "fingerprint": "",
        "stale": True,
    }


__all__ = [
    "Suggestion",
    "SuggestionSet",
    "get_suggestions",
    "refresh_suggestions",
]
