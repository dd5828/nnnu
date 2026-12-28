"use client";

/** 学情分析（跨路径）：薄弱点排行 + 错因分布 + AI 诊断总结（GET 统计零 LLM，
 *  首次进入无缓存诊断时自动生成一次；数据变了只标 stale，由用户点「重新诊断」）。 */

import { useEffect, useMemo, useRef } from "react";
import Link from "next/link";
import { AlertTriangle, BarChart3, Loader2, RefreshCw, Sparkles } from "lucide-react";
import Markdown from "@/components/chat/Markdown";
import { useGenerateDiagnosis, useLearningAnalytics } from "@/hooks/useAnalytics";
import { useI18n } from "@/hooks/useI18n";
import { barPercent, causeLabelKey, ratePercent } from "@/lib/analytics";
import { errorText } from "@/lib/errors";
import { formatDateTime } from "@/lib/format";
import { masteryPercent, nodeHref, nodeTypeKey, weakPointHref } from "@/lib/learning";
import type { AnalyticsWeakPoint } from "@/types/api";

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
