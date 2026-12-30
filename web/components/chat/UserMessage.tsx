"use client";

/** 用户消息气泡（右侧对齐）+ 消息上的附件与引用 chips（§7.1）。
 *
 * `messageId`/`ordinal` 给会话进度条当锚点（ordinal 只有占格的消息才有——空消息
 * 没有刻度，进度条按 `[data-ordinal]` 筛正主）；`flashSeq` 是跳转命中后的闪烁
 * 序号，换个序号就重挂一次 overlay，让 CSS 动画从头播（气泡本身不 remount）。
 *
 * `refs` / `attachments` 是发送时快照（UiMessage.metadata），没有就传共享空数组保住 memo。
 */

import { memo, useState } from "react";
import ImageLightbox from "./ImageLightbox";
import MessageRefs from "./MessageRefs";
import { EMPTY_ATTACHMENTS, EMPTY_REFS, type MessageAttachment, type RefEntry } from "@/lib/refs";

export interface UserMessageProps {
  content: string;
  refs?: RefEntry[];
  attachments?: MessageAttachment[];
  messageId?: string;
  ordinal?: number | null;
  flashSeq?: number | null;
}

function isImageAttachment(attachment: MessageAttachment): boolean {
  return (attachment.mime ?? "").startsWith("image/");
}

/** 消息里的图片缩略图：点击在浮层里放大预览。 */
function MessageImage({ attachment }: { attachment: MessageAttachment }) {
  const [open, setOpen] = useState(false);
  const src = `/api/v1/attachments/${attachment.id}`;
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        title={attachment.name}
        data-testid="message-attachment-image"
        className="block cursor-zoom-in overflow-hidden rounded-xl border border-border/60 transition-opacity hover:opacity-90"
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- 附件接口直出原图，next/image 优化器够不着 */}
        <img src={src} alt={attachment.name} loading="lazy" className="h-28 w-28 object-cover" />
      </button>
      {open && <ImageLightbox src={src} alt={attachment.name} onClose={() => setOpen(false)} />}
    </>
  );
}

function UserMessage({
  content,
  refs = EMPTY_REFS,
  attachments = EMPTY_ATTACHMENTS,
  messageId,
  ordinal = null,
  flashSeq = null,
}: UserMessageProps) {
  return (
    <div
      className="flex flex-col items-end"
      data-testid="user-message"
      data-message-id={messageId}
      data-ordinal={ordinal ?? undefined}
      data-flash={flashSeq !== null ? "true" : undefined}
    >
      {attachments.length > 0 && (
        <div className="mb-1 flex max-w-[85%] flex-wrap justify-end gap-1.5">
          {attachments.map((attachment) =>
            isImageAttachment(attachment) ? (
              <MessageImage key={attachment.id} attachment={attachment} />
            ) : (
              <a
                key={attachment.id}
                href={`/api/v1/attachments/${attachment.id}`}
                target="_blank"
                rel="noreferrer"
                title={attachment.name}
                data-testid="message-attachment-file"
                className="inline-flex max-w-60 items-center rounded-full bg-accent/60 px-2.5 py-1 text-xs"
              >
                <span className="truncate">{attachment.name}</span>
              </a>
            )
          )}
        </div>
      )}
      {content !== "" && (
        <div className="relative max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground">
          {content}
          {flashSeq !== null && (
            <span
              key={flashSeq}
              aria-hidden
              className="rail-flash pointer-events-none absolute -inset-1 rounded-2xl"
            />
          )}
        </div>
      )}
      <MessageRefs refs={refs} />
    </div>
  );
}

// props 全是原始值（refs/attachments 靠共享空数组/合并复用保引用）：没变就不重渲
//（闪烁靠 flashSeq 变化打破 memo，照旧生效）
export default memo(UserMessage);
