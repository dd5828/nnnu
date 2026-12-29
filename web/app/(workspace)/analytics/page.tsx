"use client";

/** 学情分析（跨路径）：总览 + 路径进度 + 知识点/题型/难度维度 + 薄弱点排行 + 错因分布 + AI 诊断总结
 *  （GET 统计零 LLM，首次进入无缓存诊断时自动生成一次；数据变了只标 stale，由用户点「重新诊断」）。 */

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  BarChart3,
  CalendarClock,
  Flame,
  Loader2,
  RefreshCw,
  Route,
  Sparkles,
  Target,
} from "lucide-react";
import Markdown from "@/components/chat/Markdown";
import { useGenerateDiagnosis, useLearningAnalytics } from "@/hooks/useAnalytics";
import { useI18n } from "@/hooks/useI18n";
import {
  barPercent,
  causeLabelKey,
  difficultyLabelKey,
  pathModeKey,
  questionTypeLabelKey,
  ratePercent,
} from "@/lib/analytics";
import { errorText } from "@/lib/errors";
import { formatDateTime } from "@/lib/format";
import { masteryPercent, nodeHref, nodeTypeKey, pathHref, weakPointHref } from "@/lib/learning";
import type { AnalyticsDimensionStat, AnalyticsWeakPoint } from "@/types/api";

type DimTab = "knowledge" | "type" | "difficulty";

const DIM_TABS: readonly DimTab[] = ["knowledge", "type", "difficulty"];
const DIM_TAB_LABEL_KEY: Record<DimTab, string> = {
  knowledge: "analytics.dimKnowledge",
  type: "analytics.dimType",
  difficulty: "analytics.dimDifficulty",
};

function gapText(
  point: AnalyticsWeakPoint,
  t: (key: string, vars?: Record<string, string>) => string
) {
  if (point.gate_kind === "quantitative") {
    return t("learning.gapLine", {
      mastery: String(masteryPercent(point.mastery)),
      gate: String(Math.round(point.gate)),
      gap: String(Math.round(point.gap * 10) / 10),
    });
  }
  return `${t("learning.masteryLine", { n: String(masteryPercent(point.mastery)) })} · ${t(
    "learning.gateQualitative"
  )}`;
}

export default function AnalyticsPage() {
  const { t, lang } = useI18n();
  const { data, isLoading, error, refetch, isFetching } = useLearningAnalytics();
  const diagnosis = useGenerateDiagnosis();
  const [dimTab, setDimTab] = useState<DimTab>("knowledge");
  // StrictMode 会跑两遍 effect：只在第一次决定要不要自动生成诊断
  const autoTriedRef = useRef(false);

  // 首次进入：有数据但没有当前语言的诊断 → 自动生成一次（失败留给按钮重试）
  useEffect(() => {
    if (!data || autoTriedRef.current) {
      return;
    }
    if (data.has_data && !data.diagnosis && !diagnosis.isPending) {
      autoTriedRef.current = true;
      diagnosis.mutate();
    }
  }, [data, diagnosis]);

  const maxCause = useMemo(() => {
    const counts = data?.error_causes.distribution.map((item) => item.count) ?? [];
    return counts.reduce((best, count) => Math.max(best, count), 0);
  }, [data]);

  const dimRows: AnalyticsDimensionStat[] = !data
    ? []
    : dimTab === "knowledge"
      ? data.knowledge_points
      : dimTab === "type"
        ? data.question_types
        : data.difficulties;
  const dimCounts: Record<DimTab, number> = data
    ? {
        knowledge: data.knowledge_points.length,
        type: data.question_types.length,
        difficulty: data.difficulties.length,
      }
    : { knowledge: 0, type: 0, difficulty: 0 };
  const dimRowLabel = (key: string): string => {
    if (dimTab === "knowledge") {
      return key || t("analytics.uncategorized");
    }
    if (dimTab === "type") {
      return t(questionTypeLabelKey(key));
    }
    return t(difficultyLabelKey(key));
  };

  const diagContent = diagnosis.data?.content ?? data?.diagnosis?.content ?? "";
  const diagTime = diagnosis.data?.generated_at ?? data?.diagnosis?.generated_at ?? null;
  const stale = Boolean(data?.diagnosis_stale) && !diagnosis.isPending;
  const diagnosing = diagnosis.isPending;

  return (
    <main className="no-scrollbar min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex max-w-4xl flex-col gap-4 px-4 py-6">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold">{t("analytics.title")}</h1>
            <p className="mt-0.5 text-xs text-muted">{t("analytics.desc")}</p>
          </div>
          <button
            type="button"
            data-testid="analytics-refresh"
            onClick={() => void refetch()}
            disabled={isFetching}
            title={t("analytics.refresh")}
            aria-label={t("analytics.refresh")}
            className="shrink-0 rounded-lg p-1.5 text-muted transition-colors hover:bg-accent hover:text-foreground disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} />
          </button>
        </div>

        {isLoading ? (
          <div className="flex justify-center py-16">
            <Loader2 className="h-5 w-5 animate-spin text-muted" />
          </div>
        ) : error || !data ? (
          <p className="text-sm text-danger">{errorText(error, t("analytics.loadFailed"))}</p>
        ) : (
          <>
            {/* 学习概览：路径/节点进度 + 待复习 + 作答正确率 + 近 14 天活跃 */}
            <section
              data-testid="analytics-overview"
              className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5"
            >
              <div
                data-testid="analytics-stat"
                data-stat="paths"
                className="rounded-xl border border-border bg-surface p-3"
              >
                <div className="flex items-center gap-1.5 text-[11px] text-muted">
                  <Route className="h-3.5 w-3.5 text-primary" />
                  {t("analytics.overviewPaths")}
                </div>
                <div className="mt-1 text-xl font-semibold tabular-nums">{data.overview.paths}</div>
                <div className="text-[11px] text-muted">
                  {t("analytics.overviewNodes", { n: String(data.overview.total_nodes) })}
                </div>
              </div>
              <div
                data-testid="analytics-stat"
                data-stat="mastered"
                className="rounded-xl border border-border bg-surface p-3"
              >
                <div className="flex items-center gap-1.5 text-[11px] text-muted">
                  <Target className="h-3.5 w-3.5 text-success" />
                  {t("analytics.overviewMastered")}
                </div>
                <div className="mt-1 text-xl font-semibold tabular-nums">
                  {data.overview.mastered}/{data.overview.total_nodes}
                </div>
                <div className="text-[11px] text-muted">
                  {t("analytics.overviewMasteredSub", {
                    learning: String(data.overview.learning),
                    notStarted: String(data.overview.not_started),
                  })}
                </div>
              </div>
              <div
                data-testid="analytics-stat"
                data-stat="due"
                className="rounded-xl border border-border bg-surface p-3"
              >
                <div className="flex items-center gap-1.5 text-[11px] text-muted">
                  <CalendarClock
                    className={`h-3.5 w-3.5 ${
                      data.overview.due_reviews > 0 ? "text-danger" : "text-muted"
                    }`}
                  />
                  {t("analytics.overviewDue")}
                </div>
                <div className="mt-1 text-xl font-semibold tabular-nums">
                  {data.overview.due_reviews}
                </div>
                <div className="text-[11px] text-muted">
                  {t("analytics.overviewDueSub", { n: String(data.weak_points.length) })}
                </div>
              </div>
              <div
                data-testid="analytics-stat"
                data-stat="accuracy"
                className="rounded-xl border border-border bg-surface p-3"
              >
                <div className="flex items-center gap-1.5 text-[11px] text-muted">
                  <BarChart3 className="h-3.5 w-3.5 text-primary" />
                  {t("analytics.overviewAccuracy")}
                </div>
                <div className="mt-1 text-xl font-semibold tabular-nums">
                  {ratePercent(data.overview.accuracy)}%
                </div>
                <div className="text-[11px] text-muted">
                  {t("analytics.overviewAccuracySub", {
                    total: String(data.overview.total_attempts),
                    correct: String(data.overview.correct_attempts),
                  })}
                </div>
              </div>
              <div
                data-testid="analytics-stat"
                data-stat="active"
                className="rounded-xl border border-border bg-surface p-3"
              >
                <div className="flex items-center gap-1.5 text-[11px] text-muted">
                  <Flame className="h-3.5 w-3.5 text-primary" />
                  {t("analytics.overviewActive")}
                </div>
                <div className="mt-1 text-xl font-semibold tabular-nums">
                  {t("analytics.daysValue", { n: String(data.overview.active_days) })}
                </div>
                <div className="text-[11px] text-muted">{t("analytics.overviewActiveSub")}</div>
              </div>
            </section>

            {/* 学习路径进度：每条路径一个进度条 + 薄弱/待复习/学习中计数 */}
            <section
              data-testid="analytics-paths"
              className="rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex flex-wrap items-center gap-2">
                <Route className="h-4 w-4 text-primary" />
                <h2 className="text-sm font-medium">{t("analytics.pathsTitle")}</h2>
                <span className="text-[11px] text-muted">
                  {t("analytics.pathsCount", { n: String(data.paths.length) })}
                </span>
              </div>
              {data.paths.length === 0 ? (
                <p className="mt-3 text-xs text-muted">{t("analytics.pathsEmpty")}</p>
              ) : (
                <ul className="mt-3 grid gap-3 sm:grid-cols-2">
                  {data.paths.map((path) => (
                    <li
                      key={path.path_id}
                      data-testid="analytics-path"
                      data-path-id={path.path_id}
                      className="rounded-xl border border-border/70 p-3"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <Link
                          href={pathHref(path.path_id)}
                          className="min-w-0 truncate text-sm font-medium transition-colors hover:text-primary"
                        >
                          {path.title}
                        </Link>
                        <span className="shrink-0 rounded bg-accent/60 px-1.5 py-0.5 text-[10px] text-muted">
                          {t(pathModeKey(path.mode))}
                        </span>
                        <span className="ml-auto shrink-0 text-[11px] text-muted">
                          {t("analytics.pathProgress", {
                            mastered: String(path.mastered),
                            total: String(path.total),
                            pct: String(ratePercent(path.progress)),
                          })}
                        </span>
                      </div>
                      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-accent">
                        <div
                          className="h-full rounded-full bg-success/70 transition-[width]"
                          style={{ width: `${ratePercent(path.progress)}%` }}
                        />
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted">
                        <span>{t("analytics.pathLearning", { n: String(path.learning) })}</span>
                        <span className={path.weak > 0 ? "text-danger" : undefined}>
                          {t("analytics.pathWeak", { n: String(path.weak) })}
                        </span>
                        <span className={path.due > 0 ? "text-danger" : undefined}>
                          {t("analytics.pathDue", { n: String(path.due) })}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {/* 知识点/题型/难度维度：三个页签共用一张卡，按作答次数排 */}
            <section
              data-testid="analytics-dimensions"
              className="rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex flex-wrap items-center gap-2">
                <BarChart3 className="h-4 w-4 text-primary" />
                <h2 className="text-sm font-medium">{t("analytics.dimTitle")}</h2>
                <span className="text-[11px] text-muted">{t("analytics.dimHint")}</span>
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5">
                {DIM_TABS.map((key) => (
                  <button
                    key={key}
                    type="button"
                    data-testid="analytics-dim-tab"
                    data-dim={key}
                    aria-pressed={dimTab === key}
                    onClick={() => setDimTab(key)}
                    className={`rounded-lg px-2.5 py-1 text-xs transition-colors ${
                      dimTab === key
                        ? "bg-primary/10 text-primary"
                        : "text-muted hover:bg-accent hover:text-foreground"
                    }`}
                  >
                    {t(DIM_TAB_LABEL_KEY[key])}
                    <span className="ml-1 tabular-nums opacity-70">{dimCounts[key]}</span>
                  </button>
                ))}
              </div>
              {dimRows.length === 0 ? (
                <p className="mt-3 text-xs text-muted">{t("analytics.dimEmpty")}</p>
              ) : (
                <ul className="mt-3 space-y-2">
                  {dimRows.map((row) => (
                    <li
                      key={row.key || "__empty__"}
                      data-testid="analytics-dim-row"
                      data-dim={dimTab}
                      data-key={row.key}
                      className="rounded-xl border border-border/70 p-3"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="min-w-0 truncate text-sm font-medium">
                          {dimRowLabel(row.key)}
                        </span>
                        <span className="ml-auto shrink-0 text-[11px] text-muted">
                          {t("analytics.dimMastery", { n: String(ratePercent(row.mastery)) })}
                        </span>
                      </div>
                      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-accent">
                        <div
                          className="h-full rounded-full bg-primary/70 transition-[width]"
                          style={{ width: `${ratePercent(row.mastery)}%` }}
                        />
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted">
                        <span>
                          {t("analytics.dimAttempted", {
                            attempted: String(row.attempted),
                            questions: String(row.questions),
                          })}
                        </span>
                        <span>
                          {t("analytics.dimAttempts", {
                            attempts: String(row.attempts),
                            rate: String(ratePercent(row.accuracy)),
                          })}
                        </span>
                        <span className={row.wrong_questions > 0 ? "text-danger" : undefined}>
                          {t("analytics.dimWrong", { n: String(row.wrong_questions) })}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {/* 薄弱点排行：跨所有路径，按差距占比排 */}
            <section
              data-testid="analytics-weak"
              className="rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex flex-wrap items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-danger" />
                <h2 className="text-sm font-medium">{t("analytics.weakTitle")}</h2>
                <span className="text-[11px] text-muted">
                  {t("analytics.weakCount", { n: String(data.weak_points.length) })}
                </span>
              </div>

              {data.weak_points.length === 0 ? (
                <p className="mt-3 text-xs text-muted">{t("analytics.weakEmpty")}</p>
              ) : (
                <ol className="mt-3 space-y-2">
                  {data.weak_points.map((point) => (
                    <li
                      key={point.node_id}
                      data-testid="analytics-weak-item"
                      data-node-id={point.node_id}
                      className="rounded-xl border border-border/70 p-3"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded-md bg-danger/10 px-1 text-[11px] font-medium text-danger">
                          {point.rank}
                        </span>
                        <span className="min-w-0 truncate text-sm font-medium">{point.title}</span>
                        <span className="shrink-0 rounded bg-accent/60 px-1.5 py-0.5 text-[10px] text-muted">
                          {t(nodeTypeKey(point.node_type))}
                        </span>
                        <Link
                          href={nodeHref(point.path_id, point.node_id)}
                          className="shrink-0 truncate rounded bg-accent/60 px-1.5 py-0.5 text-[10px] text-muted transition-colors hover:text-primary"
                        >
                          {point.path_title}
                        </Link>
                        <span
                          className="ml-auto shrink-0 text-[11px] text-muted"
                          data-testid="analytics-weak-gap"
                          data-gate-kind={point.gate_kind}
                        >
                          {gapText(point, t)}
                        </span>
                      </div>

                      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-accent">
                        <div
                          className="h-full rounded-full bg-danger/70 transition-[width]"
                          style={{ width: `${masteryPercent(point.mastery)}%` }}
                        />
                      </div>

                      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
                        <span>
                          {t("analytics.weakStats", {
                            attempted: String(point.attempted),
                            attempts: String(point.attempts),
                            wrong: String(point.wrong),
                            rate: String(ratePercent(point.wrong_rate)),
                          })}
                        </span>
                        {point.last_attempt_at ? (
                          <span>
                            {t("analytics.lastAttempt", {
                              time: formatDateTime(point.last_attempt_at, lang),
                            })}
                          </span>
                        ) : null}
                        {point.causes.map((cause) => (
                          <span
                            key={cause}
                            className="rounded bg-danger/10 px-1.5 py-0.5 text-[10px] text-danger"
                          >
                            {t(causeLabelKey(cause))}
                          </span>
                        ))}
                        <Link
                          href={weakPointHref(point.node_id)}
                          className="ml-auto shrink-0 text-xs text-primary transition-colors hover:underline"
                        >
                          {t("analytics.goPractice")}
                        </Link>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </section>

            {/* 错因分布：题库 questions.error_causes 聚合，带覆盖率 */}
            <section
              data-testid="analytics-causes"
              className="rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex flex-wrap items-baseline gap-2">
                <BarChart3 className="h-4 w-4 text-primary" />
                <h2 className="text-sm font-medium">{t("analytics.causesTitle")}</h2>
                <span className="text-[11px] text-muted">
                  {t("analytics.causeCoverage", {
                    wrong: String(data.error_causes.wrong_questions),
                    classified: String(data.error_causes.classified_questions),
                  })}
                </span>
              </div>

              {data.error_causes.distribution.length === 0 ? (
                <p className="mt-3 text-xs text-muted">{t("analytics.causeEmpty")}</p>
              ) : (
                <ul className="mt-4 space-y-2.5">
                  {data.error_causes.distribution.map((item) => (
                    <li
                      key={item.cause}
                      data-testid="analytics-cause-row"
                      data-cause={item.cause}
                      className="grid grid-cols-[5.5rem_minmax(0,1fr)_2.75rem] items-center gap-2.5 text-xs"
                    >
                      <span className="truncate text-muted">{t(causeLabelKey(item.cause))}</span>
                      <div className="h-2.5 overflow-hidden rounded-full bg-accent">
                        <div
                          className="h-full rounded-full bg-primary transition-[width]"
                          style={{ width: `${barPercent(item.count, maxCause)}%` }}
                        />
                      </div>
                      <span className="text-right tabular-nums">{item.count}</span>
                    </li>
                  ))}
                </ul>
              )}

              {data.error_causes.wrong_questions_without_causes > 0 && (
                <p className="mt-3 text-[11px] text-muted">
                  {t("analytics.causeUnclassified", {
                    n: String(data.error_causes.wrong_questions_without_causes),
                  })}
                </p>
              )}
              {data.error_causes.distribution.length > 0 && (
                <p className="mt-1 text-[11px] text-muted">{t("analytics.causeMulti")}</p>
              )}
            </section>

            {/* AI 诊断总结：统计 JSON → 模型写 Markdown，缓存按统计指纹判 stale */}
            <section
              data-testid="analytics-diagnosis"
              className="rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex flex-wrap items-center gap-2">
                <Sparkles className="h-4 w-4 text-primary" />
                <h2 className="text-sm font-medium">{t("analytics.diagnosisTitle")}</h2>
                {stale && (
                  <span className="rounded bg-accent/60 px-1.5 py-0.5 text-[10px] text-muted">
                    {t("analytics.diagnosisStale")}
                  </span>
                )}
                {data.has_data && (
                  <button
                    type="button"
                    data-testid="analytics-diagnose"
                    onClick={() => diagnosis.mutate()}
                    disabled={diagnosing}
                    className="ml-auto inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border px-2.5 py-1 text-xs transition-colors hover:bg-accent disabled:opacity-50"
                  >
                    {diagnosing ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Sparkles className="h-3 w-3" />
                    )}
                    {diagnosing
                      ? t("analytics.diagnosisGenerating")
                      : t("analytics.diagnosisRegenerate")}
                  </button>
                )}
              </div>

              {!data.has_data ? (
                <div className="mt-3 flex flex-col items-start gap-2">
                  <p className="text-xs text-muted">{t("analytics.diagnosisEmpty")}</p>
                  <Link
                    href="/learning"
                    className="text-xs text-primary transition-colors hover:underline"
                  >
                    {t("analytics.openLearning")}
                  </Link>
                </div>
              ) : diagnosing && !diagContent ? (
                <p className="mt-3 inline-flex items-center gap-1.5 text-xs text-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  {t("analytics.diagnosisGenerating")}
                </p>
              ) : diagnosis.isError ? (
                <div className="mt-3 flex flex-col items-start gap-1.5">
                  <p className="text-xs text-danger">
                    {t("analytics.diagnosisFailed")}：
                    {errorText(diagnosis.error, t("common.requestFailed"))}
                  </p>
                  <button
                    type="button"
                    onClick={() => diagnosis.mutate()}
                    className="text-xs text-primary transition-colors hover:underline"
                  >
                    {t("analytics.diagnosisRegenerate")}
                  </button>
                </div>
              ) : diagContent ? (
                <>
                  <div className="markdown-body mt-3 text-sm">
                    <Markdown text={diagContent} />
                  </div>
                  {diagTime ? (
                    <p className="mt-3 text-[11px] text-muted">
                      {t("analytics.diagnosisTime", {
                        time: formatDateTime(diagTime, lang),
                      })}
                    </p>
                  ) : null}
                </>
              ) : (
                <p className="mt-3 text-xs text-muted">{t("analytics.diagnosisGenerating")}</p>
              )}
            </section>
          </>
        )}
      </div>
    </main>
  );
}
