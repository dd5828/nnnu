"use client";

/** 页头：窄屏汉堡（开侧栏抽屉）+ 聊天页的会话标题与连接状态 + 后端健康状态。 */

import { usePathname } from "next/navigation";
import { Menu } from "lucide-react";
import { useChatStore } from "@/hooks/useChat";
import { useI18n } from "@/hooks/useI18n";
import HealthDot from "@/components/health/HealthDot";

export default function Header({ onMenu, navOpen }: { onMenu?: () => void; navOpen?: boolean }) {
  const { t } = useI18n();
  const pathname = usePathname();
  const onChat = pathname === "/";
  const sessionId = useChatStore((s) => s.sessionId);
  const sessions = useChatStore((s) => s.sessions);
  const socketStatus = useChatStore((s) => s.socketStatus);
  const title = onChat ? sessions.find((s) => s.id === sessionId)?.title ?? "" : "";

  return (
    <header className="flex h-12 items-center justify-between gap-2 border-b border-border px-6">
      <div className="flex min-w-0 items-center gap-2">
        <button
          type="button"
          data-testid="nav-menu"
          onClick={onMenu}
          className="-ml-2 shrink-0 rounded-lg p-1.5 text-muted transition-colors hover:bg-accent hover:text-foreground md:hidden"
          aria-label={t("common.menu")}
          aria-expanded={navOpen}
          aria-controls="app-sidebar"
          title={t("common.menu")}
        >
          <Menu className="h-4 w-4" />
        </button>
        {title && (
          <span data-testid="chat-title" className="truncate text-sm font-medium">
            {title}
          </span>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-3">
        {onChat && (
          <span
            role="status"
            data-testid="chat-socket-status"
            className="inline-flex items-center gap-1.5 text-xs text-muted"
          >
            <span
              className={`inline-block h-2 w-2 rounded-full ${
                socketStatus === "open"
                  ? "bg-success"
                  : socketStatus === "closed"
                    ? "bg-muted"
                    : "animate-pulse bg-yellow-500"
              }`}
            />
            {socketStatus === "open"
              ? t("chat.connected")
              : socketStatus === "closed"
                ? t("chat.closed")
                : t("chat.reconnecting")}
          </span>
        )}
        <HealthDot />
      </div>
    </header>
  );
}
