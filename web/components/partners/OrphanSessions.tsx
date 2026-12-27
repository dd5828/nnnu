"use client";

/**
 * 已删除伴侣留下的 IM 会话（§7.11 补做）：删伴侣只删配置和工作区，聊天记录
 * 算用户数据留在库里。这里把「partner_id 已经不存在」的会话单独列出来，
 * 可以看消息、导出 Markdown、或者确认后删掉；没有这类会话时整块不显示。
 */

import { useState } from "react";
import { Download, Loader2, MessageSquare, RefreshCw, Trash2 } from "lucide-react";
import Markdown from "@/components/chat/Markdown";
import { confirmDialog } from "@/hooks/useConfirm";
import { useI18n } from "@/hooks/useI18n";
import {
  useDeleteOrphanSession,
  useOrphanPartnerSessions,
  usePartnerSession,
} from "@/hooks/usePartners";
import { errorText } from "@/lib/errors";
import { conversationParts } from "@/lib/partners";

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

export default function OrphanSessions() {
  const { t, lang } = useI18n();
  const { data, isLoading, error, refetch, isFetching } = useOrphanPartnerSessions();
  const [selected, setSelected] = useState<string | null>(null);
  const [actionError, setActionError] = useState("");
  const detail = usePartnerSession(selected);
  const remove = useDeleteOrphanSession();
  const sessions = data?.sessions ?? [];

  if (isLoading) {
    return null;
  }
  if (error) {
    return (
      <div className="rounded-xl border border-border bg-surface p-3 text-xs text-danger">
        {t("partners.orphans.title")} · {errorText(error, t("common.requestFailed"))}
      </div>
    );
  }
  if (sessions.length === 0) {
    return null;
  }

  const time = (seconds: number) =>
    new Date(seconds * 1000).toLocaleString(lang === "zh" ? "zh-CN" : "en-US");

  const removeSession = async (sessionId: string) => {
    const ok = await confirmDialog({
      message: t("partners.orphans.deleteConfirm", { id: sessionId }),
      danger: true,
      confirmLabel: t("partners.orphans.delete"),
    });
    if (!ok) {
      return;
    }
    setActionError("");
    try {
      await remove.mutateAsync(sessionId);
      if (selected === sessionId) {
        setSelected(null);
      }
    } catch (err) {
      setActionError(errorText(err, t("partners.orphans.deleteFailed")));
    }
  };

  return (
    <section
      data-testid="orphan-sessions"
      className="rounded-xl border border-border bg-surface p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <MessageSquare className="h-3.5 w-3.5 text-muted" />
        <h2 className="text-sm font-medium">{t("partners.orphans.title")}</h2>
        <span className="rounded bg-accent px-1.5 py-0.5 text-[10px] text-muted">
          {t("partners.orphans.count", { n: String(sessions.length) })}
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
      <p className="mt-1 text-[10px] text-muted">{t("partners.orphans.hint")}</p>

      <div className="mt-2 grid gap-2 md:grid-cols-[minmax(0,15rem)_minmax(0,1fr)]">
        <ul className="max-h-64 space-y-1 overflow-y-auto pr-1">
          {sessions.map((session) => (
            <li key={session.id}>
              <button
                type="button"
                data-testid={`orphan-session-${session.id}`}
                onClick={() => {
                  setSelected(session.id);
                  setActionError("");
                }}
                className={`w-full rounded-lg px-2 py-1.5 text-left text-xs transition-colors ${
                  selected === session.id ? "bg-accent font-medium" : "hover:bg-accent/60"
                }`}
              >
                <span className="block truncate">{session.title || session.id}</span>
                <span className="mt-0.5 block truncate text-[10px] text-muted">
                  {conversationLabel(session.partner_conversation, t)} · {time(session.updated_at)}
                </span>
                <span className="mt-0.5 block truncate font-mono text-[10px] text-muted">
                  {session.partner_id}
                </span>
              </button>
            </li>
          ))}
        </ul>

        <div className="min-h-24 rounded-lg border border-border/70 bg-background/40 p-2">
          {selected === null ? (
            <p className="py-6 text-center text-xs text-muted">{t("partners.orphans.pick")}</p>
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
              <div className="flex flex-wrap items-center gap-1.5">
                <a
                  data-testid={`orphan-export-${selected}`}
                  href={`/api/v1/sessions/${encodeURIComponent(selected)}/export`}
                  download
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-[11px] text-muted transition-colors hover:bg-accent"
                >
                  <Download className="h-3 w-3" />
                  {t("partners.orphans.export")}
                </a>
                <button
                  type="button"
                  data-testid={`orphan-delete-${selected}`}
                  disabled={remove.isPending && remove.variables === selected}
                  onClick={() => void removeSession(selected)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-[11px] text-danger transition-colors hover:bg-danger/10 disabled:opacity-50"
                >
                  {remove.isPending && remove.variables === selected ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Trash2 className="h-3 w-3" />
                  )}
                  {t("partners.orphans.delete")}
                </button>
              </div>
              {(detail.data?.messages.length ?? 0) === 0 ? (
                <p className="py-6 text-center text-xs text-muted">
                  {t("partners.sessions.noMessages")}
                </p>
              ) : (
                <div className="mt-2 max-h-64 space-y-2 overflow-y-auto">
                  {detail.data?.messages.map((message) => (
                    <div
                      key={message.id}
                      data-testid={`orphan-message-${message.id}`}
                      className={`rounded-lg px-2 py-1.5 text-xs ${
                        message.role === "user" ? "bg-accent/70" : "bg-surface"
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
            </>
          )}
          {actionError ? <p className="mt-2 text-xs text-danger">{actionError}</p> : null}
        </div>
      </div>
    </section>
  );
}
