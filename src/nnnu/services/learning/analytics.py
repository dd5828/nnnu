"""学情分析（跨路径总览 + 路径进度 + 知识点/题型/难度维度 + 薄弱点排行 + 错因分布 + AI 诊断）。

**只读、确定性统计，不改 schema**：
- 学习概览：路径/节点进度（已过门 / 学习中 / 未开始，口径与看板 `PathStats` 一致）、
  到期复习节点数、累计作答次数/答对数/正确率、近 14 天活跃天数。
- 路径进度：每条路径的节点统计 + 已过门比例（按路径最近更新顺序，与列表页同序）。
- 知识点/题型/难度维度：按 `questions.knowledge_point` / `type` / `difficulty` 聚合
  题目数、作答过题数、作答次数、正确率、平均题级掌握度与错过的题数。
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

时区：活跃天数按服务器本地日期分桶（不含时刻），其余数字都直接来自库里的当前状态与作答时间戳。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from nnnu.runtime import home
from nnnu.services.learning import policy
from nnnu.services.learning.mastery import CORRECT_AT
from nnnu.services.learning.models import (
    PATH_MODES,
    LearningNode,
    LearningPath,
)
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
# 送进提示词的知识点最多这么多条（按作答次数排，空白知识点排在后面）
_PROMPT_DIM_LIMIT = 15
# 活跃天数看多少天（含今天）
_ACTIVITY_WINDOW_DAYS = 14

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


class OverviewStats(BaseModel):
    """跨路径总览：节点进度（与看板 PathStats 同口径）+ 作答汇总 + 近 14 天活跃。"""

    paths: int = 0
    total_nodes: int = 0
    mastered: int = 0  # 已过门
    learning: int = 0  # 碰过但没过门
    not_started: int = 0
    due_reviews: int = 0  # 已过门且到期（含逾期）
    total_attempts: int = 0
    correct_attempts: int = 0  # score >= CORRECT_AT
    accuracy: float = 0.0  # 0–1；没有作答记 0
    active_days: int = 0  # 近 14 天里有作答的天数


class PathProgress(BaseModel):
    """一条学习路径的进度汇总（与看板 PathStats 同口径，另带标题与模式）。"""

    path_id: str
    title: str
    mode: str = "learn"
    total: int = 0
    mastered: int = 0
    learning: int = 0
    not_started: int = 0
    due: int = 0  # 已过门且到期（含逾期）
    weak: int = 0  # 作答过但没过门的节点数
    progress: float = 0.0  # 0–1：已过门节点 / 总节点


class DimensionStat(BaseModel):
    """按知识点 / 题型 / 难度聚合的一行（题级掌握度是 0–1，与 questions.mastery 同口径）。"""

    key: str
    questions: int = 0  # 该组题目数
    attempted: int = 0  # 作答过的题数
    attempts: int = 0  # 作答次数
    correct: int = 0  # 答对次数（score >= CORRECT_AT）
    accuracy: float = 0.0  # 0–1，按作答次数
    mastery: float = 0.0  # 0–1，已作答题目的平均题级掌握度
    wrong_questions: int = 0  # 错过的题数（wrong_count > 0）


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
    overview: OverviewStats = Field(default_factory=OverviewStats)
    paths: list[PathProgress] = Field(default_factory=list)
    knowledge_points: list[DimensionStat] = Field(default_factory=list)
    question_types: list[DimensionStat] = Field(default_factory=list)
    difficulties: list[DimensionStat] = Field(default_factory=list)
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


def _row_to_path(row: dict[str, Any]) -> LearningPath:
    return LearningPath(
        id=str(row["id"]),
        topic=str(row["topic"] or ""),
        title=str(row["title"] or ""),
        summary=row["summary"],
        mode=row["mode"] if row["mode"] in PATH_MODES else "learn",
        session_id=row["session_id"],
        created_at=float(row["created_at"] or 0.0),
        updated_at=float(row["updated_at"] or 0.0),
    )


def _row_to_node(row: dict[str, Any]) -> LearningNode:
    return LearningNode(
        id=str(row["id"]),
        path_id=str(row["path_id"]),
        parent_id=row["parent_id"],
        title=str(row["title"] or ""),
        node_type=policy.normalize_type(str(row["node_type"] or "")),  # type: ignore[arg-type]
        description=str(row["description"] or ""),
        depth=int(row["depth"] or 0),
        sort_order=int(row["sort_order"] or 0),
        mastery=float(row["mastery"] or 0.0),
        state=str(row["state"] or "not_started"),  # type: ignore[arg-type]
        review_stage=int(row["review_stage"] or 0),
        next_review_at=row["next_review_at"],
        last_practiced_at=row["last_practiced_at"],
        assess_passed=bool(row["assess_passed"]),
        assessed_at=row["assessed_at"],
        created_at=float(row["created_at"] or 0.0),
        updated_at=float(row["updated_at"] or 0.0),
    )


def _aggregate(
    paths: Sequence[LearningPath],
    nodes: Sequence[LearningNode],
    attempt_stats: dict[str, dict[str, Any]],
    now: float,
) -> tuple[OverviewStats, list[PathProgress]]:
    """节点视图汇总：总览节点计数（与看板 PathStats 同口径）+ 每条路径进度。"""
    by_path: dict[str, list[LearningNode]] = defaultdict(list)
    for node in nodes:
        by_path[node.path_id].append(node)
    overview = OverviewStats(paths=len(paths))
    progress_list: list[PathProgress] = []
    for path in paths:
        mastered = learning = not_started = due = weak = 0
        path_nodes = by_path.get(path.id, [])
        for node in path_nodes:
            cleared = policy.is_cleared(node)
            if cleared:
                mastered += 1
                if node.next_review_at is not None and node.next_review_at <= now:
                    due += 1
            elif node.last_practiced_at is None:
                not_started += 1
            else:
                learning += 1
            stats = attempt_stats.get(node.id)
            if stats and stats["attempted"] > 0 and not cleared:
                weak += 1
        total = len(path_nodes)
        progress_list.append(
            PathProgress(
                path_id=path.id,
                title=path.title,
                mode=path.mode,
                total=total,
                mastered=mastered,
                learning=learning,
                not_started=not_started,
                due=due,
                weak=weak,
                progress=round(mastered / total, 4) if total else 0.0,
            )
        )
        overview.total_nodes += total
        overview.mastered += mastered
        overview.learning += learning
        overview.not_started += not_started
        overview.due_reviews += due
    return overview, progress_list


async def _attempt_summary(db: Database, now: float) -> tuple[int, int, int]:
    """作答总计（全时段）+ 近 14 天活跃天数（按本地日期去重）。"""
    totals = await db.fetch_one(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(CASE WHEN score >= ? THEN 1 ELSE 0 END), 0) AS correct "
        "FROM question_attempts",
        (CORRECT_AT,),
    )
    total_attempts = int(totals["total"] or 0) if totals else 0
    correct_attempts = int(totals["correct"] or 0) if totals else 0
    today = datetime.fromtimestamp(now).date()
    allowed = {
        (today - timedelta(days=offset)).isoformat() for offset in range(_ACTIVITY_WINDOW_DAYS)
    }
    start = datetime.combine(
        today - timedelta(days=_ACTIVITY_WINDOW_DAYS - 1), dt_time.min
    ).timestamp()
    rows = await db.fetch_all(
        "SELECT created_at FROM question_attempts WHERE created_at >= ?", (start,)
    )
    active = {
        datetime.fromtimestamp(float(row["created_at"])).strftime("%Y-%m-%d")
        for row in rows
        if row["created_at"] is not None
    }
    return total_attempts, correct_attempts, len(active & allowed)


async def _dimension_stats(
    db: Database,
) -> tuple[list[DimensionStat], list[DimensionStat], list[DimensionStat]]:
    """按知识点 / 题型 / 难度聚合题目统计（每道题一行，一次扫表，个人规模足够）。"""
    rows = await db.fetch_all(
        "SELECT q.knowledge_point AS knowledge_point, q.type AS type, "
        "q.difficulty AS difficulty, q.mastery AS mastery, q.wrong_count AS wrong_count, "
        "q.last_attempt_at AS last_attempt_at, COUNT(a.id) AS attempts, "
        "COALESCE(SUM(CASE WHEN a.score >= ? THEN 1 ELSE 0 END), 0) AS correct "
        "FROM questions q LEFT JOIN question_attempts a ON a.question_id = q.id "
        "GROUP BY q.id",
        (CORRECT_AT,),
    )
    # 每个桶：[题目数, 作答过题数, 作答次数, 答对次数, 已作答掌握度之和, 错过的题数]
    buckets: dict[str, dict[str, list[float]]] = {
        "knowledge_point": {},
        "type": {},
        "difficulty": {},
    }
    for row in rows:
        attempts = int(row["attempts"] or 0)
        correct = int(row["correct"] or 0)
        mastery = float(row["mastery"] or 0.0)
        has_attempt = attempts > 0 or row["last_attempt_at"] is not None
        wrong = 1 if int(row["wrong_count"] or 0) > 0 else 0
        groups = (
            ("knowledge_point", str(row["knowledge_point"] or "").strip()),
            ("type", str(row["type"] or "single")),
            ("difficulty", str(row["difficulty"] or "medium")),
        )
        for dimension, key in groups:
            bucket = buckets[dimension].setdefault(key, [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
            bucket[0] += 1
            bucket[1] += 1 if has_attempt else 0
            bucket[2] += attempts
            bucket[3] += correct
            bucket[4] += mastery if has_attempt else 0.0
            bucket[5] += wrong

    def build(dimension: str) -> list[DimensionStat]:
        items: list[DimensionStat] = []
        for key, bucket in buckets[dimension].items():
            attempted = int(bucket[1])
            attempts = int(bucket[2])
            correct = int(bucket[3])
            items.append(
                DimensionStat(
                    key=key,
                    questions=int(bucket[0]),
                    attempted=attempted,
                    attempts=attempts,
                    correct=correct,
                    accuracy=round(correct / attempts, 3) if attempts else 0.0,
                    mastery=round(bucket[4] / attempted, 3) if attempted else 0.0,
                    wrong_questions=int(bucket[5]),
                )
            )
        # 作答多的排前（最常练的）；没作答的按题目数；最后按 key 定顺序
        items.sort(key=lambda item: (-item.attempts, -item.questions, item.key))
        return items

    return build("knowledge_point"), build("type"), build("difficulty")


def _weak_points(
    path_titles: dict[str, str],
    nodes: Sequence[LearningNode],
    attempt_stats: dict[str, dict[str, Any]],
    node_causes: dict[str, dict[str, int]],
) -> list[WeakPointRank]:
    """跨路径薄弱点：作答过且没过门的节点，按差距占比排序后编号。"""
    ranked: list[tuple[tuple[Any, ...], WeakPointRank]] = []
    for node in nodes:
        node_id = node.id
        stats = attempt_stats.get(node_id)
        if not stats or stats["attempted"] <= 0 or stats["attempts"] <= 0:
            continue
        node_type = node.node_type
        gate = policy.gate_of(node_type)
        gate_kind = policy.gate_kind_of(node_type)
        mastery = float(node.mastery or 0.0)
        cleared = bool(node.assess_passed) if gate is None else mastery >= gate
        if cleared:
            continue
        ceiling = gate if gate is not None else policy.MASTERY_MAX
        gap = round(max(0.0, ceiling - mastery), 1)
        ratio = gap / ceiling if ceiling else 0.0
        attempts = stats["attempts"]
        wrong = stats["wrong"]
        last_attempt_at = stats["last_attempt_at"] or node.last_practiced_at
        item = WeakPointRank(
            rank=0,
            path_id=node.path_id,
            path_title=path_titles.get(node.path_id, ""),
            node_id=node_id,
            title=node.title,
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


async def build_report(db: Database, *, now: float | None = None) -> AnalyticsReport:
    """当前学情统计（确定性、只读）：总览 + 路径进度 + 题目维度 + 薄弱点 + 错因。"""
    now = time.time() if now is None else now
    attempt_stats = await _node_attempt_stats(db)
    causes_report, node_causes = await _question_cause_stats(db)
    path_rows = await db.fetch_all(
        "SELECT * FROM learning_paths ORDER BY updated_at DESC, rowid DESC"
    )
    node_rows = await db.fetch_all(
        "SELECT * FROM learning_nodes ORDER BY path_id ASC, sort_order ASC, rowid ASC"
    )
    paths = [_row_to_path(row) for row in path_rows]
    nodes = [_row_to_node(row) for row in node_rows]
    overview, path_progress = _aggregate(paths, nodes, attempt_stats, now)
    total_attempts, correct_attempts, active_days = await _attempt_summary(db, now)
    overview.total_attempts = total_attempts
    overview.correct_attempts = correct_attempts
    overview.accuracy = round(correct_attempts / total_attempts, 3) if total_attempts else 0.0
    overview.active_days = active_days
    knowledge_points, question_types, difficulties = await _dimension_stats(db)
    path_titles = {path.id: path.title for path in paths}
    weak_points = _weak_points(path_titles, nodes, attempt_stats, node_causes)
    # 有过作答（哪怕全对、还没挂节点）也算有数据：总览与维度有东西可讲
    has_data = bool(weak_points) or causes_report.wrong_questions > 0 or total_attempts > 0
    return AnalyticsReport(
        generated_at=now,
        has_data=has_data,
        overview=overview,
        paths=path_progress,
        knowledge_points=knowledge_points,
        question_types=question_types,
        difficulties=difficulties,
        weak_points=weak_points,
        error_causes=causes_report,
    )


def _stats_fingerprint(report: AnalyticsReport, language: str) -> str:
    """统计指纹：诊断会引用的全部统计（总览/路径/题目维度/薄弱点/错因 + 语言）。"""
    payload = {
        "language": language,
        "overview": report.overview.model_dump(),
        "paths": [item.model_dump() for item in report.paths],
        "knowledge_points": [item.model_dump() for item in report.knowledge_points],
        "question_types": [item.model_dump() for item in report.question_types],
        "difficulties": [item.model_dump() for item in report.difficulties],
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

_SYSTEM_ZH = """你是 nnnu 的学习数据分析助手。你会收到一份 JSON 学习统计，包含学习概览、学习路径进度、知识点/题型/难度统计、薄弱点排行和错因分布。

请基于这份数据写一份简洁、可执行的学习诊断，用 Markdown 输出，恰好两个小节：
## 诊断结论
- 3 到 5 条，按重要程度排：点出最该优先补的薄弱点、错因或知识点，引用具体数字（掌握度、门槛差距、答题/答错次数、正确率、路径进度、错因占比等）。
## 本周建议
- 2 到 3 条，写清接下来练什么、怎么练（可以点名具体节点、知识点或错因）。

规则：
- 只依据 JSON 里的数据，不要编造任何数字或条目；某个维度没有数据就跳过，不要硬凑。
- 错题归因覆盖率低时，在建议里提醒去题库给错题做错因分类。
- 有到期复习节点时，在建议里提醒先做复习。
- 用自然语言描述数据（例如说「错题归因覆盖率」），不要把 JSON 的键名或变量名原样写进正文。
- 中文输出，直接、具体，不要寒暄，不要 emoji，不要输出代码块。"""

_SYSTEM_EN = """You are nnnu's learning analytics assistant. You will receive a JSON snapshot of learning statistics: an overview, path progress, knowledge-point/type/difficulty breakdowns, a ranked list of weak points, and an error-cause distribution.

Write a concise, actionable learning diagnosis in Markdown with exactly two sections:
## Diagnosis
- 3 to 5 bullets, most important first: name the weak points, error causes or knowledge points to fix first and cite concrete numbers (mastery, gap to gate, attempts/wrong counts, accuracy, path progress, cause shares).
## This week's plan
- 2 to 3 bullets saying what to practice next and how (name specific nodes, knowledge points or causes).

Rules:
- Use only the data in the JSON; never invent numbers or items. Skip dimensions with no data instead of padding.
- If error-cause coverage is low, suggest classifying mistaken questions in the question bank.
- If any reviews are due, remind the learner to do them first in the plan.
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
_PATH_MODE_LABELS_ZH: dict[str, str] = {"learn": "学习新知识", "consolidate": "学习巩固"}
_PATH_MODE_LABELS_EN: dict[str, str] = {
    "learn": "learn new material",
    "consolidate": "consolidation",
}
_QUESTION_TYPE_LABELS_ZH: dict[str, str] = {"single": "单选", "multi": "多选", "short": "简答"}
_QUESTION_TYPE_LABELS_EN: dict[str, str] = {
    "single": "single-choice",
    "multi": "multiple-choice",
    "short": "short-answer",
}
_DIFFICULTY_LABELS_ZH: dict[str, str] = {
    "easy": "简单",
    "medium": "中等",
    "hard": "困难",
    "mixed": "混合",
}
_DIFFICULTY_LABELS_EN: dict[str, str] = {
    "easy": "easy",
    "medium": "medium",
    "hard": "hard",
    "mixed": "mixed",
}


def _cause_label(cause: str, language: str) -> str:
    labels = _CAUSE_LABELS_ZH if language == "zh" else _CAUSE_LABELS_EN
    return labels.get(cause, cause)


def _dimension_rows(
    items: Sequence[DimensionStat], label_key: str, labels: dict[str, str], *, zh: bool
) -> list[dict[str, Any]]:
    """题目维度统计 → 提示词行（键名用自然语言，空知识点标为未分类）。"""
    rows: list[dict[str, Any]] = []
    for item in items[:_PROMPT_DIM_LIMIT]:
        label = (
            labels.get(item.key, item.key) if item.key else ("未分类" if zh else "uncategorized")
        )
        if zh:
            rows.append(
                {
                    label_key: label,
                    "题目数": item.questions,
                    "作答过题数": item.attempted,
                    "作答次数": item.attempts,
                    "正确率": f"{round(item.accuracy * 100)}%",
                    "平均掌握度（0-100）": round(item.mastery * 100, 1),
                    "错过题数": item.wrong_questions,
                }
            )
        else:
            rows.append(
                {
                    label_key: label,
                    "questions": item.questions,
                    "attempted_questions": item.attempted,
                    "attempts": item.attempts,
                    "accuracy_percent": f"{round(item.accuracy * 100)}%",
                    "avg_mastery_0_100": round(item.mastery * 100, 1),
                    "missed_questions": item.wrong_questions,
                }
            )
    return rows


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
    overview = report.overview
    if zh:
        return {
            "学习概览": {
                "学习路径数": overview.paths,
                "节点总数": overview.total_nodes,
                "已过门节点数": overview.mastered,
                "学习中节点数": overview.learning,
                "未开始节点数": overview.not_started,
                "到期复习节点数": overview.due_reviews,
                "累计作答次数": overview.total_attempts,
                "累计答对次数": overview.correct_attempts,
                "总正确率": f"{round(overview.accuracy * 100)}%",
                "近 14 天活跃天数": overview.active_days,
            },
            "学习路径进度": [
                {
                    "路径": item.title,
                    "模式": _PATH_MODE_LABELS_ZH.get(item.mode, item.mode),
                    "节点数": item.total,
                    "已过门": item.mastered,
                    "学习中": item.learning,
                    "未开始": item.not_started,
                    "到期复习": item.due,
                    "薄弱点": item.weak,
                    "进度": f"{round(item.progress * 100)}%",
                }
                for item in report.paths
            ],
            "知识点统计": _dimension_rows(report.knowledge_points, "知识点", {}, zh=True),
            "题型统计": _dimension_rows(
                report.question_types, "题型", _QUESTION_TYPE_LABELS_ZH, zh=True
            ),
            "难度统计": _dimension_rows(
                report.difficulties, "难度", _DIFFICULTY_LABELS_ZH, zh=True
            ),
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
        "overview": {
            "learning_paths": overview.paths,
            "total_nodes": overview.total_nodes,
            "cleared_nodes": overview.mastered,
            "nodes_learning": overview.learning,
            "nodes_not_started": overview.not_started,
            "reviews_due": overview.due_reviews,
            "total_attempts": overview.total_attempts,
            "correct_attempts": overview.correct_attempts,
            "overall_accuracy_percent": f"{round(overview.accuracy * 100)}%",
            "active_days_last_14": overview.active_days,
        },
        "path_progress": [
            {
                "path": item.title,
                "mode": _PATH_MODE_LABELS_EN.get(item.mode, item.mode),
                "nodes": item.total,
                "cleared": item.mastered,
                "learning": item.learning,
                "not_started": item.not_started,
                "reviews_due": item.due,
                "weak_points": item.weak,
                "progress_percent": f"{round(item.progress * 100)}%",
            }
            for item in report.paths
        ],
        "knowledge_point_stats": _dimension_rows(
            report.knowledge_points, "knowledge_point", {}, zh=False
        ),
        "question_type_stats": _dimension_rows(
            report.question_types, "question_type", _QUESTION_TYPE_LABELS_EN, zh=False
        ),
        "difficulty_stats": _dimension_rows(
            report.difficulties, "difficulty", _DIFFICULTY_LABELS_EN, zh=False
        ),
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
    "DimensionStat",
    "ErrorCauseItem",
    "ErrorCauseReport",
    "OverviewStats",
    "PathProgress",
    "WeakPointRank",
    "build_report",
    "generate_diagnosis",
    "get_report",
]
