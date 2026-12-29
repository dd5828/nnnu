"use client";

/** 问答风格预设读写：GET 列表（生效文本/默认文本/是否覆盖）+ PUT 保存覆盖 + DELETE 恢复默认。 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import type { PersonaPresetInfo, PersonaPresetsResponse } from "@/types/api";

export const PERSONAS_KEY = ["personas"] as const;

export function usePersonaPresets() {
  return useQuery({
    queryKey: PERSONAS_KEY,
    queryFn: () => apiFetch<PersonaPresetsResponse>("/api/v1/personas"),
  });
}

export function useUpdatePersonaPrompt() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, textZh, textEn }: { id: string; textZh: string; textEn: string }) =>
      apiFetch<PersonaPresetInfo>(`/api/v1/personas/${encodeURIComponent(id)}`, {
        method: "PUT",
        body: JSON.stringify({ text_zh: textZh, text_en: textEn }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PERSONAS_KEY });
    },
  });
}

export function useResetPersonaPrompt() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      apiFetch<PersonaPresetInfo>(`/api/v1/personas/${encodeURIComponent(id)}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PERSONAS_KEY });
    },
  });
}
