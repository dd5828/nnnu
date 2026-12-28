"use client";

/** 学情分析读写：GET 统计（零 LLM）+ POST 生成 AI 诊断。 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import type { AnalyticsDiagnosis, LearningAnalyticsReport } from "@/types/api";

/** 诊断是一次完整的模型调用：比默认 30s 放宽。 */
export const DIAGNOSIS_TIMEOUT_MS = 120_000;

export const ANALYTICS_KEY = ["learning-analytics"] as const;

export function useLearningAnalytics() {
  return useQuery({
    queryKey: ANALYTICS_KEY,
    queryFn: () => apiFetch<LearningAnalyticsReport>("/api/v1/analytics/learning"),
  });
}

export function useGenerateDiagnosis() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiFetch<AnalyticsDiagnosis>("/api/v1/analytics/learning/diagnosis", {
        method: "POST",
        signal: AbortSignal.timeout(DIAGNOSIS_TIMEOUT_MS),
      }),
    onSuccess: (diagnosis) => {
      queryClient.setQueryData<LearningAnalyticsReport>(ANALYTICS_KEY, (prev) =>
        prev ? { ...prev, diagnosis, diagnosis_stale: false } : prev
      );
    },
  });
}
