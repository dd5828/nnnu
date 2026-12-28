"""学情分析（新模块：跨路径的薄弱点排行 + 错因分布 + AI 诊断总结）。

**只读、确定性统计，不改 schema**：
- 薄弱点 = 作答过但没过门的节点（与看板同口径），跨所有学习路径汇总；排序按
  「差距占比」`gap / 门槛`（定性节点按 100 算）从高到低，同分先看答错次数、
  再看最近作答时间。每个节点带作答过的题数/作答次数/答错次数/正确率与该节点
  题目上已归因的错因。
- 错因分布 = 聚合题库 `questions.error_causes`（概念不清/审题失误/计算失误/方法不会/
  记忆不牢），连同「错题多少道、已归因多少道、多少道错题还没归因」的覆盖率一起给，
  避免把部分归因误读成全量结论。一道题可含多个错因，各项之和可能大于已归因题数。
- AI 诊断总结：把上面的统计 JSON 交给当前默认模型写一份 Markdown 诊断，缓存到
  `data/user/analytics/diagnosis.json`（按统计指纹 + 输出语言校验是否过期）。
  读接口不调模型，只在缓存过期时标 `diagnosis_stale`；生成由显式 POST 触发。

时区：不做日期分桶，所有数字都直接来自库里的当前状态与作答时间戳。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from nnnu.runtime import home
from nnnu.services.learning import policy
from nnnu.services.learning.mastery import CORRECT_AT
from nnnu.services.question_bank.models import ERROR_CAUSES
from nnnu.services.sessions.db import Database
from nnnu.services.settings.atomic import atomic_write_json
from nnnu.services.settings.service import get_settings_service

logger = logging.getLogger(__name__)

_LLM_TIMEOUT = 30.0
# 中文诊断（两节多条）+ Markdown 排版，留足 token 防截断
_LLM_MAX_TOKENS = 1500
# 送进提示词的薄弱点最多这么多条：再多也只是把同一份建议拆碎
_PROMPT_WEAK_LIMIT = 20

_CAUSE_LABELS_ZH: dict[str, str] = {
    "concept_unclear": "概念不清",
    "misread": "审题失误",
    "calculation": "计算失误",
    "method_missing": "方法不会",
    "memory_weak": "记忆不牢",
}
_CAUSE_LABELS_EN: dict[str, str] = {
    "concept_unclear": "unclear concept",
    "misread": "misread question",
    "calculation": "calculation slip",
    "method_missing": "missing method",
    "memory_weak": "weak recall",
}


class AnalyticsError(ValueError):
    """学情分析的业务错误（路由映射：no_data 422 / llm_output_invalid 502 / 其余 503）。"""

    def __init__(self, message: str, *, code: str = "invalid_request") -> None:
        super().__init__(message)
        self.code = code


class WeakPointRank(BaseModel):
    """跨路径薄弱点排行的一条（字段口径与看板 WeakPoint 对齐，另加跨路径信息）。"""

    rank: int
    path_id: str
    path_title: str
    node_id: str
    title: str
    node_type: str
    gate_kind: str
    mastery: float  # 0–100
    gate: float  # 定量门；定性记 0（看板同口径，靠 gate_kind 区分）
    gap: float  # 距过门还差多少
    attempted: int  # 作答过的题数
    attempts: int  # 作答次数
    wrong: int  # 答错次数（score < CORRECT_AT）
    wrong_rate: float  # 0–1
    last_attempt_at: float | None
    causes: list[str] = Field(default_factory=list)  # 该节点题目上已归因的错因（去重、常用的在前）


class ErrorCauseItem(BaseModel):
    cause: str
    count: int


class ErrorCauseReport(BaseModel):
    total_questions: int
    wrong_questions: int  # 错过的题（wrong_count > 0）
    classified_questions: int  # 有错因标签的题
    wrong_questions_without_causes: int  # 错过但还没归因的题
    distribution: list[ErrorCauseItem] = Field(default_factory=list)


class Diagnosis(BaseModel):
    content: str
    language: str
    generated_at: float
    fingerprint: str


class AnalyticsReport(BaseModel):
    generated_at: float
    has_data: bool
    weak_points: list[WeakPointRank] = Field(default_factory=list)
    error_causes: ErrorCauseReport
    diagnosis: Diagnosis | None = None
    diagnosis_stale: bool = False
    language: str = "zh"


# ── 设置与缓存 ───────────────────────────────────────────────────────────


def _output_language() -> str:
    """诊断语言跟外观设置的模型输出语言走（与首页推荐同口径）。"""
    try:
        value = str(get_settings_service().load_area("appearance").get("output_language") or "zh")
    except Exception:
        logger.debug("学情分析：输出语言读取失败", exc_info=True)
        return "zh"
    return value if value in ("zh", "en") else "zh"


def _cache_path() -> Path:
    return home.get_data_root() / "user" / "analytics" / "diagnosis.json"


def _load_cached() -> Diagnosis | None:
    try:
        path = _cache_path()
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Diagnosis(
            content=str(raw.get("content") or ""),
            language=str(raw.get("language") or "zh"),
            generated_at=float(raw.get("generated_at") or 0.0),
            fingerprint=str(raw.get("fingerprint") or ""),
        )
    except Exception:
        logger.debug("学情诊断缓存不可读", exc_info=True)
        return None


def _save(diagnosis: Diagnosis) -> None:
    try:
        atomic_write_json(_cache_path(), diagnosis.model_dump())
    except Exception:
        logger.debug("学情诊断缓存写失败", exc_info=True)


# ── 统计 ─────────────────────────────────────────────────────────────────


def _parse_causes(raw: Any) -> list[str]:
    """error_causes 列（JSON 文本）→ 合法错因列表（脏数据/未知键丢掉）。"""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw else []
        except json.JSONDecodeError:
            return []
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    causes: list[str] = []
    for item in raw:
        key = str(item)
        if key in ERROR_CAUSES and key not in seen:
            seen.add(key)
            causes.append(key)
    return causes


def _sorted_causes(counts: dict[str, int]) -> list[ErrorCauseItem]:
    order = {cause: index for index, cause in enumerate(ERROR_CAUSES)}
    items = [
        ErrorCauseItem(cause=cause, count=count) for cause, count in counts.items() if count > 0
    ]
    items.sort(key=lambda item: (-item.count, order.get(item.cause, len(ERROR_CAUSES))))
    return items


def _top_causes(counts: dict[str, int], limit: int = 3) -> list[str]:
    return [item.cause for item in _sorted_causes(counts)[:limit]]


async def _node_attempt_stats(db: Database) -> dict[str, dict[str, Any]]:
    """每个节点挂的题：作答过的题数 / 作答次数 / 答错次数 / 最近作答时间。"""
    rows = await db.fetch_all(
        "SELECT q.node_id AS node_id, "
        "COUNT(DISTINCT CASE WHEN a.id IS NOT NULL THEN q.id END) AS attempted, "
        "COUNT(a.id) AS attempts, "
        "COALESCE(SUM(CASE WHEN a.id IS NOT NULL AND a.score < ? THEN 1 ELSE 0 END), 0) "
        "  AS wrong, "
        "MAX(a.created_at) AS last_attempt_at "
        "FROM questions q LEFT JOIN question_attempts a ON a.question_id = q.id "
        "WHERE q.node_id IS NOT NULL GROUP BY q.node_id",
        (CORRECT_AT,),
    )
    stats: dict[str, dict[str, Any]] = {}
    for row in rows:
        node_id = str(row["node_id"])
        stats[node_id] = {
            "attempted": int(row["attempted"] or 0),
            "attempts": int(row["attempts"] or 0),
            "wrong": int(row["wrong"] or 0),
            "last_attempt_at": row["last_attempt_at"],
        }
    return stats


async def _question_cause_stats(
    db: Database,
) -> tuple[ErrorCauseReport, dict[str, dict[str, int]]]:
    """全局错因分布 + 每个节点题目上的错因计数（一次全表扫描，个人规模足够）。"""
    rows = await db.fetch_all("SELECT node_id, wrong_count, error_causes FROM questions")
    total = len(rows)
    wrong_questions = 0
    classified = 0
    wrong_without = 0
    global_counts: dict[str, int] = {}
    node_counts: dict[str, dict[str, int]] = {}
    for row in rows:
        causes = _parse_causes(row["error_causes"])
        wrong = int(row["wrong_count"] or 0) > 0
        if wrong:
            wrong_questions += 1
        if causes:
            classified += 1
            for cause in causes:
                global_counts[cause] = global_counts.get(cause, 0) + 1
            node_id = row["node_id"]
            if node_id:
                bucket = node_counts.setdefault(str(node_id), {})
                for cause in causes:
                    bucket[cause] = bucket.get(cause, 0) + 1
        elif wrong:
            wrong_without += 1
    report = ErrorCauseReport(
        total_questions=total,
        wrong_questions=wrong_questions,
        classified_questions=classified,
        wrong_questions_without_causes=wrong_without,
        distribution=_sorted_causes(global_counts),
    )
    return report, node_counts


async def _weak_points(
    db: Database,
    attempt_stats: dict[str, dict[str, Any]],
    node_causes: dict[str, dict[str, int]],
) -> list[WeakPointRank]:
    """跨路径薄弱点：作答过且没过门的节点，按差距占比排序后编号。"""
    path_rows = await db.fetch_all("SELECT id, title FROM learning_paths")
    path_titles = {str(row["id"]): str(row["title"] or "") for row in path_rows}
    node_rows = await db.fetch_all(
        "SELECT id, path_id, title, node_type, mastery, assess_passed, last_practiced_at "
        "FROM learning_nodes"
    )
    ranked: list[tuple[tuple[Any, ...], WeakPointRank]] = []
    for row in node_rows:
        node_id = str(row["id"])
        stats = attempt_stats.get(node_id)
        if not stats or stats["attempted"] <= 0 or stats["attempts"] <= 0:
            continue
        node_type = policy.normalize_type(str(row["node_type"] or ""))
        gate = policy.gate_of(node_type)
        gate_kind = policy.gate_kind_of(node_type)
        mastery = float(row["mastery"] or 0.0)
        assess_passed = bool(row["assess_passed"])
        cleared = assess_passed if gate is None else mastery >= gate
        if cleared:
            continue
        ceiling = gate if gate is not None else policy.MASTERY_MAX
        gap = round(max(0.0, ceiling - mastery), 1)
        ratio = gap / ceiling if ceiling else 0.0
        attempts = stats["attempts"]
        wrong = stats["wrong"]
        last_attempt_at = stats["last_attempt_at"] or row["last_practiced_at"]
        item = WeakPointRank(
            rank=0,
            path_id=str(row["path_id"]),
            path_title=path_titles.get(str(row["path_id"]), ""),
            node_id=node_id,
            title=str(row["title"] or ""),
            node_type=node_type,
            gate_kind=gate_kind,
            mastery=round(mastery, 1),
            gate=float(gate) if gate is not None else 0.0,
            gap=gap,
            attempted=stats["attempted"],
            attempts=attempts,
            wrong=wrong,
            wrong_rate=round(wrong / attempts, 3) if attempts else 0.0,
            last_attempt_at=float(last_attempt_at) if last_attempt_at else None,
            causes=_top_causes(node_causes.get(node_id, {})),
        )
        # 差距占比优先；同分看答错多、最近错过的排前面；最后用 id 定死顺序
        sort_key = (-ratio, -wrong, -(float(last_attempt_at or 0.0)), node_id)
        ranked.append((sort_key, item))
    ranked.sort(key=lambda pair: pair[0])
    points: list[WeakPointRank] = []
    for index, (_, item) in enumerate(ranked, start=1):
        points.append(item.model_copy(update={"rank": index}))
    return points


async def build_report(db: Database) -> AnalyticsReport:
    """当前学情统计（确定性、只读）：薄弱点排行 + 错因分布。"""
    attempt_stats = await _node_attempt_stats(db)
    causes_report, node_causes = await _question_cause_stats(db)
    weak_points = await _weak_points(db, attempt_stats, node_causes)
    has_data = bool(weak_points) or causes_report.wrong_questions > 0
    return AnalyticsReport(
        generated_at=time.time(),
        has_data=has_data,
        weak_points=weak_points,
        error_causes=causes_report,
    )


def _stats_fingerprint(report: AnalyticsReport, language: str) -> str:
    """统计指纹：只认会被诊断引用的数字（薄弱点 + 错因分布 + 语言）。"""
    payload = {
        "language": language,
        "weak_points": [item.model_dump() for item in report.weak_points],
        "error_causes": report.error_causes.model_dump(),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(encoded.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


async def get_report(db: Database) -> AnalyticsReport:
    """读接口：统计 + 已缓存诊断（语言不同就不可用，指纹不同标 stale）。"""
    report = await build_report(db)
    language = _output_language()
    report.language = language
    cached = _load_cached()
    if cached is not None and cached.language == language and cached.content:
        report.diagnosis = cached
        report.diagnosis_stale = cached.fingerprint != _stats_fingerprint(report, language)
    return report


# ── AI 诊断总结 ──────────────────────────────────────────────────────────

_SYSTEM_ZH = """你是 nnnu 的学习数据分析助手。你会收到一份 JSON 学习统计，包含薄弱点排行和错因分布。

请基于这份数据写一份简洁、可执行的学习诊断，用 Markdown 输出，恰好两个小节：
## 诊断结论
- 3 到 5 条，按重要程度排：点出最该优先补的薄弱点或错因，引用具体数字（掌握度、门槛差距、答题/答错次数、错因占比等）。
## 本周建议
- 2 到 3 条，写清接下来练什么、怎么练（可以点名具体节点或错因）。

规则：
- 只依据 JSON 里的数据，不要编造任何数字或条目；某个维度没有数据就跳过，不要硬凑。
- 错题归因覆盖率低时，在建议里提醒去题库给错题做错因分类。
- 用自然语言描述数据（例如说「错题归因覆盖率」），不要把 JSON 的键名或变量名原样写进正文。
- 中文输出，直接、具体，不要寒暄，不要 emoji，不要输出代码块。"""

_SYSTEM_EN = """You are nnnu's learning analytics assistant. You will receive a JSON snapshot of learning statistics: a ranked list of weak points and an error-cause distribution.

Write a concise, actionable learning diagnosis in Markdown with exactly two sections:
## Diagnosis
- 3 to 5 bullets, most important first: name the weak points or error causes to fix first and cite concrete numbers (mastery, gap to gate, attempts/wrong counts, cause shares).
## This week's plan
- 2 to 3 bullets saying what to practice next and how (name specific nodes or causes).

Rules:
- Use only the data in the JSON; never invent numbers or items. Skip dimensions with no data instead of padding.
- If error-cause coverage is low, suggest classifying mistaken questions in the question bank.
- Describe data in natural language (e.g. "error-cause coverage"); never echo raw JSON keys or variable names.
- Output in English, direct and specific, no greeting, no emoji, no code fences."""


_NODE_TYPE_LABELS_ZH: dict[str, str] = {
    "memory": "记忆",
    "procedure": "流程",
    "concept": "概念",
    "design": "设计",
}
_NODE_TYPE_LABELS_EN: dict[str, str] = {
    "memory": "memory",
    "procedure": "procedure",
    "concept": "concept",
    "design": "design",
}


def _cause_label(cause: str, language: str) -> str:
    labels = _CAUSE_LABELS_ZH if language == "zh" else _CAUSE_LABELS_EN
    return labels.get(cause, cause)


def _prompt_payload(report: AnalyticsReport, language: str, now: float) -> dict[str, Any]:
    """送给模型的统计 JSON：键名用自然语言（中文/英文），避免模型把内部变量名写进正文。"""
    zh = language == "zh"
    type_labels = _NODE_TYPE_LABELS_ZH if zh else _NODE_TYPE_LABELS_EN
    weak: list[dict[str, Any]] = []
    for item in report.weak_points[:_PROMPT_WEAK_LIMIT]:
        last_attempt = item.last_attempt_at
        days_ago = (
            max(0, int((now - last_attempt) // 86400))
            if last_attempt and last_attempt > 0
            else None
        )
        if item.gate_kind == "quantitative":
            gate: Any = item.gate
        else:
            gate = "定性评定（讲一遍过关）" if zh else "qualitative (explain to pass)"
        if zh:
            weak.append(
                {
                    "排名": item.rank,
                    "路径": item.path_title,
                    "节点": item.title,
                    "类型": type_labels.get(item.node_type, item.node_type),
                    "掌握度（0-100）": item.mastery,
                    "门槛": gate,
                    "距门槛差距": item.gap,
                    "作答过的题数": item.attempted,
                    "作答次数": item.attempts,
                    "答错次数": item.wrong,
                    "错误率": f"{round(item.wrong_rate * 100)}%",
                    "距上次作答天数": days_ago,
                    "错因": [_cause_label(cause, language) for cause in item.causes],
                }
            )
        else:
            weak.append(
                {
                    "rank": item.rank,
                    "path": item.path_title,
                    "node": item.title,
                    "type": type_labels.get(item.node_type, item.node_type),
                    "mastery_0_100": item.mastery,
                    "gate": gate,
                    "gap_to_gate": item.gap,
                    "questions_attempted": item.attempted,
                    "attempts": item.attempts,
                    "wrong_attempts": item.wrong,
                    "wrong_rate_percent": f"{round(item.wrong_rate * 100)}%",
                    "days_since_last_attempt": days_ago,
                    "error_causes": [_cause_label(cause, language) for cause in item.causes],
                }
            )
    causes = report.error_causes
    if zh:
        return {
            "薄弱点总数": len(report.weak_points),
            "薄弱点排行": weak,
            "错因分布": {
                "题目总数": causes.total_questions,
                "错题数": causes.wrong_questions,
                "已归因题数": causes.classified_questions,
                "未归因错题数": causes.wrong_questions_without_causes,
                "按错因统计": [
                    {"错因": _cause_label(item.cause, language), "题数": item.count}
                    for item in causes.distribution
                ],
            },
        }
    return {
        "total_weak_points": len(report.weak_points),
        "weak_point_ranking": weak,
        "error_cause_breakdown": {
            "total_questions": causes.total_questions,
            "wrong_questions": causes.wrong_questions,
            "classified_questions": causes.classified_questions,
            "unclassified_wrong_questions": causes.wrong_questions_without_causes,
            "by_cause": [
                {"cause": _cause_label(item.cause, language), "questions": item.count}
                for item in causes.distribution
            ],
        },
    }


async def _complete(system_prompt: str, user_prompt: str) -> str:
    """用当前默认模型生成诊断（低温度，尽量贴着给定数据写）。"""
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
            temperature=0.3,
            max_tokens=_LLM_MAX_TOKENS,
        )
    )
    return response.text or ""


async def generate_diagnosis(db: Database) -> Diagnosis:
    """按当前统计现生成一份 AI 诊断并写缓存；没数据不调模型。"""
    report = await build_report(db)
    if not report.has_data:
        raise AnalyticsError("还没有可分析的学习数据，先去做几道题吧", code="no_data")
    language = _output_language()
    fingerprint = _stats_fingerprint(report, language)
    payload = _prompt_payload(report, language, report.generated_at)
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    if language == "zh":
        system_prompt = _SYSTEM_ZH
        user_prompt = f"# 学习统计\n```json\n{body}\n```\n\n请给出学习诊断。"
    else:
        system_prompt = _SYSTEM_EN
        user_prompt = f"# Learning statistics\n```json\n{body}\n```\n\nWrite the diagnosis."
    try:
        raw = await asyncio.wait_for(_complete(system_prompt, user_prompt), timeout=_LLM_TIMEOUT)
    except asyncio.TimeoutError as exc:
        raise AnalyticsError("模型诊断超时，请稍后重试", code="llm_unavailable") from exc
    except AnalyticsError:
        raise
    except Exception as exc:
        logger.warning("学情诊断：模型调用失败", exc_info=True)
        raise AnalyticsError(f"模型调用失败：{exc}", code="llm_unavailable") from exc
    content = raw.strip()
    if not content:
        raise AnalyticsError("模型没有给出诊断内容，请重试", code="llm_output_invalid")
    diagnosis = Diagnosis(
        content=content,
        language=language,
        generated_at=time.time(),
        fingerprint=fingerprint,
    )
    _save(diagnosis)
    return diagnosis


__all__ = [
    "AnalyticsError",
    "AnalyticsReport",
    "Diagnosis",
    "ErrorCauseItem",
    "ErrorCauseReport",
    "WeakPointRank",
    "build_report",
    "generate_diagnosis",
    "get_report",
]
