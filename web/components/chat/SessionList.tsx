"use client";

/** 会话列表（§7.21）：嵌在左侧导航栏里（记忆下面、实验室上面）的新建/切换/重命名/删除。
 *
 * 原聊天页单独的会话列已并入全局侧栏：在任何页面都能看到并切会话；不在首页时选中会跳回 `/`。
 */

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { useChatStore } from "@/hooks/useChat";
import { confirmDialog } from "@/hooks/useConfirm";
import { useI18n } from "@/hooks/useI18n";

export default function SessionList({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useI18n();
  const router = useRouter();
  const pathname = usePathname() ?? "/";
  const sessions = useChatStore((s) => s.sessions);
  const sessionId = useChatStore((s) => s.sessionId);
  const busy = useChatStore((s) => s.active !== null);
  const newSession = useChatStore((s) => s.newSession);
  const selectSession = useChatStore((s) => s.selectSession);
  const renameSession = useChatStore((s) => s.renameSession);
  const deleteSession = useChatStore((s) => s.deleteSession);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");

  // 侧栏在所有页面常驻：进任何页面时都拉一次会话列表（不连 WS，只读 REST）
  useEffect(() => {
    void useChatStore.getState().refreshSessions();
  }, []);

  const sorted = [...sessions].sort((a, b) => b.updated_at - a.updated_at);

  const startRename = (id: string, title: string) => {
    setEditingId(id);
    setEditingTitle(title);
  };

  const commitRename = (id: string) => {
    const title = editingTitle.trim();
    setEditingId(null);
    if (title) {
      void renameSession(id, title);
    }
  };

  const handleDelete = (id: string) => {
    void confirmDialog({ message: t("chat.deleteConfirm"), danger: true }).then((ok) => {
      if (ok) {
        void deleteSession(id);
      }
    });
  };

  const openSession = async (id: string) => {
    if (!busy && id !== sessionId) {
      await selectSession(id);
      if (pathname !== "/") {
        router.push("/");
      }
    }
    onNavigate?.(); // 窄屏：选中即收起全局抽屉
  };

  const createSession = async () => {
    await newSession();
    if (pathname !== "/") {
      router.push("/");
    }
    onNavigate?.();
  };

  return (
    <div data-testid="sidebar-sessions" className="mt-2 border-t border-border/60 pt-2">
      <div className="flex items-center justify-between px-2.5 pb-1">
        <span className="text-[11px] font-medium tracking-wider text-muted">
          {t("chat.sessionList")}
        </span>
        <button
          type="button"
          data-testid="sidebar-new-session"
          onClick={() => void createSession()}
          className="rounded-md p-1 text-muted transition-colors hover:bg-accent hover:text-foreground"
          aria-label={t("chat.newSession")}
          title={t("chat.newSession")}
        >
          <Plus className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="no-scrollbar max-h-52 space-y-0.5 overflow-y-auto">
        {sorted.map((session) => (
          <div
            key={session.id}
            onClick={() => void openSession(session.id)}
            className={`group flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1.5 text-sm transition-colors ${
              session.id === sessionId ? "bg-accent font-medium" : "hover:bg-accent/50"
            }`}
          >
            {editingId === session.id ? (
              <span
                className="flex min-w-0 flex-1 items-center gap-1"
                onClick={(e) => e.stopPropagation()}
              >
                <input
                  value={editingTitle}
                  onChange={(e) => setEditingTitle(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      commitRename(session.id);
                    } else if (e.key === "Escape") {
                      setEditingId(null);
                    }
                  }}
                  className="w-full rounded border border-border bg-surface px-1.5 py-0.5 text-sm outline-none"
                  autoFocus
                />
                <button
                  type="button"
                  onClick={() => commitRename(session.id)}
                  className="text-success"
                >
                  <Check className="h-3.5 w-3.5" />
                </button>
                <button type="button" onClick={() => setEditingId(null)} className="text-muted">
                  <X className="h-3.5 w-3.5" />
                </button>
              </span>
            ) : (
              <>
                <span className="min-w-0 flex-1 truncate">
                  {session.title || t("chat.untitled")}
                </span>
                <span
                  className="hidden shrink-0 items-center gap-0.5 group-hover:flex"
                  onClick={(e) => e.stopPropagation()}
                >
                  <button
                    type="button"
                    onClick={() => startRename(session.id, session.title)}
                    className="rounded p-1 text-muted hover:text-foreground"
                    aria-label={t("chat.renameSession")}
                  >
                    <Pencil className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(session.id)}
                    className="rounded p-1 text-muted hover:text-danger"
                    aria-label={t("chat.deleteSession")}
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </span>
              </>
            )}
          </div>
        ))}
        {sorted.length === 0 && (
          <p className="px-2 py-2 text-xs text-muted">{t("chat.noSessions")}</p>
        )}
      </div>
    </div>
  );
}
