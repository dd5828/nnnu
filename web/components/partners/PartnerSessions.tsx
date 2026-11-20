"use client";

/**
 * 伴侣的 IM 会话（§7.11）：只在伴侣页里看，不混进网页侧栏。
 *
 * 消息详情走既有 `/sessions/{id}`；主人可以在下面代伴侣回一句，这句话原样
 * 发到这条会话的 IM 渠道（走 REST，不经过模型，也不接 WS），成功后记进历史。
 */

import { useState } from "react";
import { Loader2, MessageSquare, RefreshCw, Send } from "lucide-react";
import Markdown from "@/components/chat/Markdown";
import { useI18n } from "@/hooks/useI18n";
import { usePartnerSession, usePartnerSessions, useReplyPartnerSession } from "@/hooks/usePartners";
import { errorText } from "@/lib/errors";
import { conversationParts } from "@/lib/partners";
import type { Partner } from "@/types/api";

const ROLE_KEYS: Record<string, string> = {
  user: "partners.sessions.roleUser",
  assistant: "partners.sessions.roleAssistant",
  tool: "partners.sessions.roleTool",
  system: "partners.sessions.roleSystem",
};

function conversationLabel(
  raw: string | null,
  t: (key: string, vars?: Record<string, string>) => string
): string {
  const parts = conversationParts(raw);
  if (parts.kind === "private") {
    return t("partners.sessions.conversationPrivate", { id: parts.id });
  }
  if (parts.kind === "group") {
    return t("partners.sessions.conversationGroup", { id: parts.id });
  }
  return parts.id || t("partners.sessions.conversationGeneric");
}

export default function PartnerSessions({ partner }: { partner: Partner }) {
  const { t, lang } = useI18n();
  const { data, isLoading, error, refetch, isFetching } = usePartnerSessions(partner.id);
  const [selected, setSelected] = useState<string | null>(null);
  const [replyText, setReplyText] = useState("");
  const [replyError, setReplyError] = useState("");
  const detail = usePartnerSession(selected);
  const reply = useReplyPartnerSession();
  const sessions = data?.sessions ?? [];
  const selectedSession = sessions.find((session) => session.id === selected) ?? null;
  const channelName = selectedSession?.partner_channel
    ? t(`partners.channelName.${selectedSession.partner_channel}`)
    : t("partners.sessions.channelUnknown");

  const time = (seconds: number) =>
    new Date(seconds * 1000).toLocaleString(lang === "zh" ? "zh-CN" : "en-US");

  const pickSession = (sessionId: string) => {
    setSelected(sessionId);
    setReplyText("");
    setReplyError("");
  };

  const submitReply = async () => {
    const text = replyText.trim();
    if (!selected || !text || reply.isPending) {
      return;
    }
    setReplyError("");
    try {
      await reply.mutateAsync({ partnerId: partner.id, sessionId: selected, text });
      setReplyText("");
    } catch (error) {
      setReplyError(errorText(error, t("partners.sessions.replyFailed")));
    }
  };

  return (
    <div
      data-testid={`partner-sessions-${partner.id}`}
      className="mt-3 rounded-xl border border-border bg-background/40 p-3"
    >
      <div className="flex items-center gap-2">
        <MessageSquare className="h-3.5 w-3.5 text-muted" />
        <span className="text-xs font-medium">{t("partners.sessions.title")}</span>
        <span className="rounded bg-accent px-1.5 py-0.5 text-[10px] text-muted">
          {t("partners.sessions.count", { n: String(sessions.length) })}
        </span>
        <button
          type="button"
          onClick={() => void refetch()}
          disabled={isFetching}
          className="ml-auto inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-[11px] text-muted transition-colors hover:bg-accent disabled:opacity-50"
        >
          {isFetching ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <RefreshCw className="h-3 w-3" />
          )}
          {t("partners.sessions.refresh")}
        </button>
      </div>

      {isLoading ? (
        <div className="flex justify-center py-6">
          <Loader2 className="h-4 w-4 animate-spin text-muted" />
        </div>
      ) : error ? (
        <p className="py-3 text-xs text-danger">{errorText(error, t("common.requestFailed"))}</p>
      ) : sessions.length === 0 ? (
        <p className="py-4 text-center text-xs text-muted">{t("partners.sessions.empty")}</p>
      ) : (
        <div className="mt-2 grid gap-2 md:grid-cols-[minmax(0,15rem)_minmax(0,1fr)]">
          <ul className="max-h-64 space-y-1 overflow-y-auto pr-1">
            {sessions.map((session) => (
              <li key={session.id}>
                <button
                  type="button"
                  data-testid={`partner-session-${session.id}`}
                  onClick={() => pickSession(session.id)}
                  className={`w-full rounded-lg px-2 py-1.5 text-left text-xs transition-colors ${
                    selected === session.id ? "bg-accent font-medium" : "hover:bg-accent/60"
                  }`}
                >
                  <span className="block truncate">{session.title || session.id}</span>
                  <span className="mt-0.5 block truncate text-[10px] text-muted">
                    {conversationLabel(session.partner_conversation, t)} ·{" "}
                    {time(session.updated_at)}
                  </span>
                </button>
              </li>
            ))}
          </ul>

          <div className="min-h-24 rounded-lg border border-border/70 bg-surface p-2">
            {selected === null ? (
              <p className="py-6 text-center text-xs text-muted">{t("partners.sessions.pick")}</p>
            ) : detail.isLoading ? (
              <div className="flex justify-center py-6">
                <Loader2 className="h-4 w-4 animate-spin text-muted" />
              </div>
            ) : detail.error ? (
              <p className="py-3 text-xs text-danger">
                {errorText(detail.error, t("common.requestFailed"))}
              </p>
            ) : (
              <>
                {(detail.data?.messages.length ?? 0) === 0 ? (
                  <p className="py-6 text-center text-xs text-muted">
                    {t("partners.sessions.noMessages")}
                  </p>
                ) : (
                  <div className="max-h-64 space-y-2 overflow-y-auto">
                    {detail.data?.messages.map((message) => (
                      <div
                        key={message.id}
                        data-testid={`partner-message-${message.id}`}
                        className={`rounded-lg px-2 py-1.5 text-xs ${
                          message.role === "user" ? "bg-accent/70" : "bg-background/60"
                        }`}
                      >
                        <div className="mb-0.5 text-[10px] text-muted">
                          {t(ROLE_KEYS[message.role] ?? "partners.sessions.roleSystem")} ·{" "}
                          {time(message.created_at)}
                        </div>
                        {message.role === "assistant" ? (
                          <Markdown text={message.content} />
                        ) : (
                          <p className="whitespace-pre-wrap break-words">{message.content}</p>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                <div className="mt-2 border-t border-border/60 pt-2">
                  <div className="flex items-end gap-2">
                    <textarea
                      data-testid={`partner-reply-input-${partner.id}`}
                      value={replyText}
                      onChange={(event) => setReplyText(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                          event.preventDefault();
                          void submitReply();
                        }
                      }}
                      rows={2}
                      placeholder={t("partners.sessions.replyPlaceholder")}
                      className="min-h-0 flex-1 resize-none rounded-lg border border-border bg-background px-2 py-1.5 text-xs outline-none focus:border-accent-strong"
                    />
                    <button
                      type="button"
                      data-testid={`partner-reply-send-${partner.id}`}
                      onClick={() => void submitReply()}
                      disabled={!replyText.trim() || reply.isPending}
                      className="inline-flex items-center gap-1 rounded-lg bg-accent-strong px-2.5 py-1.5 text-[11px] font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50"
                    >
                      {reply.isPending ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Send className="h-3 w-3" />
                      )}
                      {t("partners.sessions.replySend")}
                    </button>
                  </div>
                  <p className="mt-1 text-[10px] text-muted">
                    {t("partners.sessions.replyHint", { channel: channelName })}
                  </p>
                  {replyError ? <p className="mt-1 text-xs text-danger">{replyError}</p> : null}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
