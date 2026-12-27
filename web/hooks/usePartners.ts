"use client";

/**
 * IM 伴侣读写（§7.11 P13）：TanStack Query，改动后整体失效 `["partners"]`。
 *
 * 微信扫码是「前端轮询后端状态」而不是 WebSocket：扫码状态本来就是几秒一步，
 * GET 足够；轮询在 `confirmed/expired/...` 终态自动停，不会一直打后端。
 * 密钥只进不出：编辑表单的空密钥字段不提交，后端保留原值；回显只有掩码。
 */

import { useCallback } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { isWeixinPolling } from "@/lib/partners";
import type {
  PartnerChannelSchemaResponse,
  PartnerListResponse,
  PartnerOrphanSessionsResponse,
  PartnerReplyResponse,
  PartnerResponse,
  PartnerSessionDetail,
  PartnerSessionsResponse,
  PartnerWeixinLoginResponse,
  PartnerWeixinStatusResponse,
} from "@/types/api";

export interface PartnerChannelInput {
  enabled: boolean;
  config: Record<string, unknown>;
}

/** 建/改伴侣的入参（PATCH 时字段缺席即不变；soul 传 null 表示不改）。 */
export interface PartnerInput {
  name: string;
  model?: string | null;
  kb_ids?: string[];
  kb_doc_ids?: Record<string, string[]>;
  skill_names?: string[];
  notebook_ids?: string[];
  allowlist?: string[];
  allow_first_sender?: boolean;
  tools_enabled?: string[];
  tools_disabled?: string[];
  soul?: string | null;
  channels?: Record<string, PartnerChannelInput>;
}

export function usePartners() {
  return useQuery({
    queryKey: ["partners"],
    queryFn: () => apiFetch<PartnerListResponse>("/api/v1/partners"),
  });
}

/** 渠道字段 schema 是静态声明；一分钟内不必重取。 */
export function usePartnerChannelSchema() {
  return useQuery({
    queryKey: ["partners", "schema"],
    queryFn: () => apiFetch<PartnerChannelSchemaResponse>("/api/v1/partners/channels/schema"),
    staleTime: 60_000,
  });
}

function useInvalidatePartners() {
  const queryClient = useQueryClient();
  return useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["partners"] });
  }, [queryClient]);
}

export function useCreatePartner() {
  const invalidate = useInvalidatePartners();
  return useMutation({
    mutationFn: async (body: PartnerInput) =>
      (
        await apiFetch<PartnerResponse>("/api/v1/partners", {
          method: "POST",
          body: JSON.stringify(body),
        })
      ).partner,
    onSuccess: () => invalidate(),
  });
}

export function useUpdatePartner() {
  const invalidate = useInvalidatePartners();
  return useMutation({
    mutationFn: async ({ id, body }: { id: string; body: PartnerInput }) =>
      (
        await apiFetch<PartnerResponse>(`/api/v1/partners/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        })
      ).partner,
    onSuccess: () => invalidate(),
  });
}

export function useDeletePartner() {
  const invalidate = useInvalidatePartners();
  return useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/api/v1/partners/${encodeURIComponent(id)}`, { method: "DELETE" }),
    onSuccess: () => invalidate(),
  });
}

export function usePartnerSessions(partnerId: string | null) {
  return useQuery({
    queryKey: ["partners", "sessions", partnerId],
    queryFn: () =>
      apiFetch<PartnerSessionsResponse>(
        `/api/v1/partners/${encodeURIComponent(partnerId ?? "")}/sessions`
      ),
    enabled: Boolean(partnerId),
  });
}

/** 已删除伴侣留下的 IM 会话（配置没了，聊天记录仍在库里）。 */
export function useOrphanPartnerSessions() {
  return useQuery({
    queryKey: ["partners", "orphans"],
    queryFn: () => apiFetch<PartnerOrphanSessionsResponse>("/api/v1/partners/orphan-sessions"),
  });
}

/** 删掉一条孤儿会话（连带消息；只用于已删除伴侣的历史记录清理）。 */
export function useDeleteOrphanSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) =>
      apiFetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" }),
    onSuccess: (_data, sessionId) => {
      void queryClient.invalidateQueries({ queryKey: ["partners", "orphans"] });
      queryClient.removeQueries({ queryKey: ["partners", "session", sessionId] });
    },
  });
}

/** 一条 IM 会话的正文（浏览用；不并进聊天页的状态，免得多开一条 WS）。 */
export function usePartnerSession(sessionId: string | null) {
  return useQuery({
    queryKey: ["partners", "session", sessionId],
    queryFn: () =>
      apiFetch<PartnerSessionDetail>(`/api/v1/sessions/${encodeURIComponent(sessionId ?? "")}`),
    enabled: Boolean(sessionId),
  });
}

/** 代伴侣回一句：原样发到这条会话的 IM 渠道，成功后刷新会话正文和列表。 */
export function useReplyPartnerSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (vars: { partnerId: string; sessionId: string; text: string }) =>
      (
        await apiFetch<PartnerReplyResponse>(
          `/api/v1/partners/${encodeURIComponent(vars.partnerId)}/sessions/${encodeURIComponent(
            vars.sessionId
          )}/reply`,
          { method: "POST", body: JSON.stringify({ text: vars.text }) }
        )
      ).message,
    onSuccess: (_message, vars) => {
      void queryClient.invalidateQueries({
        queryKey: ["partners", "session", vars.sessionId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["partners", "sessions", vars.partnerId],
      });
    },
  });
}

/** 微信登录/轮询状态：伴侣页显示「已连接 / 已退出 / 登录过期」。 */
export function useWeixinStatus(partnerId: string | null, enabled = true) {
  return useQuery({
    queryKey: ["partners", "weixin", "status", partnerId],
    queryFn: () =>
      apiFetch<PartnerWeixinStatusResponse>(
        `/api/v1/partners/${encodeURIComponent(partnerId ?? "")}/channels/weixin/status`
      ),
    enabled: Boolean(partnerId) && enabled,
    retry: false,
  });
}

/**
 * 扫码状态轮询：`started=false` 时不请求；终态自动停。
 * `verifyTick` 让「同一个验证码重试」也能触发一次重新取（key 变则重新查）。
 */
export function useWeixinLogin(
  partnerId: string | null,
  started: boolean,
  verifyCode = "",
  verifyTick = 0
) {
  return useQuery({
    queryKey: ["partners", "weixin", "login", partnerId, verifyCode, verifyTick],
    queryFn: () => {
      const query = verifyCode ? `?verify_code=${encodeURIComponent(verifyCode)}` : "";
      return apiFetch<PartnerWeixinLoginResponse>(
        `/api/v1/partners/${encodeURIComponent(partnerId ?? "")}/channels/weixin/qr${query}`
      );
    },
    enabled: Boolean(partnerId) && started,
    retry: false,
    refetchInterval: (query) => {
      if (query.state.error) {
        return false;
      }
      const status = query.state.data?.login.status;
      return status && isWeixinPolling(status) ? 2000 : false;
    },
  });
}

export function useStartWeixinLogin() {
  return useMutation({
    mutationFn: (partnerId: string) =>
      apiFetch<PartnerWeixinLoginResponse>(
        `/api/v1/partners/${encodeURIComponent(partnerId)}/channels/weixin/qr`,
        { method: "POST" }
      ),
  });
}

export function useLogoutWeixin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (partnerId: string) =>
      apiFetch<PartnerWeixinStatusResponse>(
        `/api/v1/partners/${encodeURIComponent(partnerId)}/channels/weixin/session`,
        { method: "DELETE" }
      ),
    onSuccess: (_data, partnerId) => {
      void queryClient.invalidateQueries({ queryKey: ["partners", "weixin", "login", partnerId] });
      void queryClient.invalidateQueries({ queryKey: ["partners", "weixin", "status", partnerId] });
      void queryClient.invalidateQueries({ queryKey: ["partners"] });
    },
  });
}
