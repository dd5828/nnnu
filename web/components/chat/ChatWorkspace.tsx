"use client";

/** Chat 工作台（§7.21 首页）：消息区 + 输入区；会话标题与连接状态在全局页头里。
 *  会话列表已并入左侧全局导航栏（记忆下面、实验室上面），这里不再单独占一列。 */

import { useEffect } from "react";
import { useChatStore } from "@/hooks/useChat";
import { useI18n } from "@/hooks/useI18n";
import Composer from "./Composer";
import MessageList from "./MessageList";
import StarterSuggestions from "./StarterSuggestions";

export default function ChatWorkspace() {
  const { t } = useI18n();
  const init = useChatStore((s) => s.init);
  const messages = useChatStore((s) => s.messages);
  // 只订布尔：流式 delta 换的是 active 整个对象，这里不需要逐帧重渲外壳/输入区/消息列表
  const hasActive = useChatStore((s) => s.active !== null);
  const send = useChatStore((s) => s.send);
  const topError = useChatStore((s) => s.topError);
  const clearTopError = useChatStore((s) => s.clearTopError);
  // 空会话（还没发第一句）才把三条推荐摆在输入框下面；点击后乐观消息一贴出就收起
  const hasMessages = messages.length > 0 || hasActive;

  useEffect(() => {
    init();
  }, [init]);

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      {topError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 border-b border-danger/30 bg-danger/10 px-4 py-2 text-xs text-danger"
        >
          <span className="truncate">{topError}</span>
          <button type="button" onClick={clearTopError} className="shrink-0 underline">
            {t("common.close")}
          </button>
        </div>
      )}
      <MessageList />
      <Composer />
      {!hasMessages && (
        <StarterSuggestions onPick={(prompt) => void send(prompt, [])} disabled={hasActive} />
      )}
    </div>
  );
}
