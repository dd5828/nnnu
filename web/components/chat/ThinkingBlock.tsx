"use client";

/** 思考块（§6.1 thinking_delta/done）：可折叠面板，默认收起——只有用户点开才展示思考过程。
 *  流式时不自动展开（避免每次问答都被大段思考过程占满聊天区），只保留标题行的脉动提示。 */

import { memo, useState } from "react";
import { Brain, ChevronDown } from "lucide-react";
import { useI18n } from "@/hooks/useI18n";

function ThinkingBlock({ text, streaming }: { text: string; streaming: boolean }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  if (!text) {
    return null;
  }
  return (
    <div
      data-testid="thinking-block"
      data-open={open ? "true" : "false"}
      className="mb-2 overflow-hidden rounded-lg border border-border/70 bg-accent/40 text-sm"
    >
      <button
        type="button"
        data-testid="thinking-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-3 py-1.5 text-muted transition-colors hover:bg-accent/60"
      >
        <Brain className="h-3.5 w-3.5" />
        <span className="font-medium">{t("chat.thinking")}</span>
        {streaming && <span className="animate-pulse text-xs">…</span>}
        <ChevronDown
          className={`ml-auto h-3.5 w-3.5 transition-transform ${open ? "" : "-rotate-90"}`}
        />
      </button>
      {open && (
        <div
          data-testid="thinking-content"
          className="max-h-64 overflow-y-auto whitespace-pre-wrap px-3 pb-2 text-muted"
        >
          {text}
        </div>
      )}
    </div>
  );
}

// 调用方的 text 已经过流式节流：节流窗口内引用不变，整块跳过重渲
export default memo(ThinkingBlock);
