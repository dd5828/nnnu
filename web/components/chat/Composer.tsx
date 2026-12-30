"use client";

/** 输入区（§7.21）：textarea（Enter 发送 / Shift+Enter 换行，中文输入法守卫）
 *  + 能力选择（§6.4）+ 知识库选择（§7.9）+ 模型选择（§6.10）+ 附件上传 + 发送/停止。 */

import { useEffect, useRef, useState } from "react";
import { CircleStop, Paperclip, Send, X } from "lucide-react";
import CapabilitySelector from "@/components/chat/CapabilitySelector";
import ImageLightbox from "@/components/chat/ImageLightbox";
import KnowledgeSelector from "@/components/chat/KnowledgeSelector";
import MathAnimatorSettings from "@/components/chat/MathAnimatorSettings";
import ModelSelector from "@/components/chat/ModelSelector";
import PersonaSelector from "@/components/chat/PersonaSelector";
import AgentSelector from "@/components/chat/AgentSelector";
import RefChips from "@/components/chat/RefChips";
import ReferenceMenu from "@/components/chat/ReferenceMenu";
import ResearchSettings from "@/components/chat/ResearchSettings";
import VisualizeSettings from "@/components/chat/VisualizeSettings";
import { useChatStore, type AttachmentRef } from "@/hooks/useChat";
import { useI18n } from "@/hooks/useI18n";
import { apiFetch } from "@/lib/api";
import { errorText } from "@/lib/errors";
import { CAPABILITY_MASTERY } from "@/lib/capabilities";

const MAX_FILES = 5;

/** 输入区待发附件：在服务端记录之外带一份本地预览 URL（仅图片附件有）。 */
interface PendingAttachment extends AttachmentRef {
  previewUrl?: string;
}

export default function Composer() {
  const { t } = useI18n();
  const send = useChatStore((s) => s.send);
  const stop = useChatStore((s) => s.stop);
  // 只订「是否忙碌」布尔：流式 delta 不重渲输入区
  const busy = useChatStore((s) => s.active !== null);
  const ensureSession = useChatStore((s) => s.ensureSession);
  const capability = useChatStore((s) => s.capability);
  // 只订条数：发送按钮的可用性与 chips 行要不要占位看它；条目内容由子组件自己订
  const pendingRefCount = useChatStore((s) => s.pendingRefs.length);
  const [text, setText] = useState("");
  const [attachments, setAttachments] = useState<PendingAttachment[]>([]);
  const [previewImage, setPreviewImage] = useState<{ src: string; name: string } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const composingRef = useRef(false);
  const attachmentsRef = useRef<PendingAttachment[]>([]);

  // 卸载时回收还没用掉的图片预览 URL（object URL 不回收会一直占内存）
  useEffect(() => {
    attachmentsRef.current = attachments;
  }, [attachments]);
  useEffect(
    () => () => {
      for (const item of attachmentsRef.current) {
        if (item.previewUrl) {
          URL.revokeObjectURL(item.previewUrl);
        }
      }
    },
    []
  );

  // 学习路径的聊天里空输入框是常态（第一句不再由服务端代打），给一句提示说清怎么起头
  const placeholderKey =
    capability === CAPABILITY_MASTERY ? "chat.placeholderMastery" : "chat.placeholder";

  // 高度跟着内容长（上限交给 max-h-40），多行写作才不会卡在 36px 里滚动
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) {
      return;
    }
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  const handleUpload = async (files: FileList | null) => {
    if (!files || files.length === 0) {
      return;
    }
    setUploadError(null);
    setUploading(true);
    try {
      const sessionId = await ensureSession();
      for (const file of Array.from(files).slice(0, MAX_FILES - attachments.length)) {
        const form = new FormData();
        form.append("file", file);
        form.append("session_id", sessionId);
        const record = await apiFetch<AttachmentRef>("/api/v1/attachments", {
          method: "POST",
          body: form,
        });
        const isImage = (record.mime ?? "").startsWith("image/") || file.type.startsWith("image/");
        setAttachments((prev) => [
          ...prev,
          {
            id: record.id,
            name: record.name,
            mime: record.mime,
            previewUrl: isImage ? URL.createObjectURL(file) : undefined,
          },
        ]);
      }
    } catch (error) {
      setUploadError(t("chat.uploadFailed", { msg: errorText(error, t("common.requestFailed")) }));
    } finally {
      setUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const removeAttachment = async (attachment: PendingAttachment) => {
    if (attachment.previewUrl) {
      URL.revokeObjectURL(attachment.previewUrl);
    }
    setAttachments((prev) => prev.filter((a) => a.id !== attachment.id));
    void apiFetch(`/api/v1/attachments/${attachment.id}`, { method: "DELETE" }).catch(
      () => undefined
    );
  };

  const handleSubmit = async () => {
    // 引用也算内容：只带一条引用提问是合法的一条消息（「看看这条记录」）
    if (!text.trim() && attachments.length === 0 && pendingRefCount === 0) {
      return;
    }
    const message = text;
    const refs = attachments;
    for (const item of refs) {
      if (item.previewUrl) {
        URL.revokeObjectURL(item.previewUrl);
      }
    }
    setText("");
    setAttachments([]);
    await send(message, refs);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !composingRef.current) {
      event.preventDefault();
      void handleSubmit();
    }
  };

  // 剪贴板里带文件（截图 / 复制的图片）就按附件上传：浏览器默认对文件不作声，
  // 这里接住 Ctrl+V，效果和点回形针一致；纯文本粘贴没有文件，放行走默认行为。
  const handlePaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const files = Array.from(event.clipboardData.items)
      .filter((item) => item.kind === "file")
      .map((item) => item.getAsFile())
      .filter((file): file is File => file !== null);
    if (files.length === 0) {
      return;
    }
    event.preventDefault();
    const transfer = new DataTransfer();
    for (const file of files) {
      transfer.items.add(file);
    }
    void handleUpload(transfer.files);
  };

  const canSend = text.trim().length > 0 || attachments.length > 0 || pendingRefCount > 0;

  return (
    <div className="border-t border-border/50 px-4 pb-4 pt-3">
      <div className="mx-auto w-full max-w-5xl">
        {(attachments.length > 0 || pendingRefCount > 0 || uploading) && (
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <RefChips />
            {attachments.map((attachment) => {
              const previewUrl = attachment.previewUrl;
              return (
                <span
                  key={attachment.id}
                  className={
                    previewUrl
                      ? "inline-flex max-w-64 items-center gap-1.5 rounded-2xl border border-border/60 bg-accent/40 py-1 pl-1 pr-2.5 text-xs"
                      : "inline-flex max-w-60 items-center gap-1 rounded-full bg-accent/60 px-2.5 py-1 text-xs"
                  }
                >
                  {previewUrl && (
                    <button
                      type="button"
                      onClick={() => setPreviewImage({ src: previewUrl, name: attachment.name })}
                      title={attachment.name}
                      data-testid="attachment-preview-btn"
                      className="shrink-0 cursor-zoom-in overflow-hidden rounded-xl"
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element -- 本地 blob URL 预览，next/image 优化器够不着 */}
                      <img
                        src={previewUrl}
                        alt={attachment.name}
                        data-testid="attachment-preview"
                        className="h-10 w-10 object-cover"
                      />
                    </button>
                  )}
                  <span className="truncate">{attachment.name}</span>
                  <button
                    type="button"
                    onClick={() => void removeAttachment(attachment)}
                    className="text-muted transition-colors hover:text-danger"
                    aria-label={t("chat.removeAttachment")}
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              );
            })}
            {uploading && <span className="text-xs text-muted">{t("chat.uploading")}</span>}
          </div>
        )}
        {uploadError && <div className="mb-2 text-xs text-danger">{uploadError}</div>}
        <div className="composer-shell rounded-3xl border border-border/80 bg-surface px-3 pb-2 pt-0.5">
          {/* 文字独占整行，工具条在下面一行：左边会话级选择（知识库/模型）+ 附件，右边发送 */}
          <textarea
            ref={textareaRef}
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            onCompositionStart={() => {
              composingRef.current = true;
            }}
            onCompositionEnd={() => {
              composingRef.current = false;
            }}
            placeholder={t(placeholderKey)}
            rows={1}
            className="block max-h-48 min-h-[3rem] w-full resize-none bg-transparent px-2 pb-1 pt-3 text-[15px] leading-6 outline-none placeholder:text-muted/80"
          />
          <div className="mt-0.5 flex flex-wrap items-center gap-0.5 border-t border-border/40 pt-1.5">
            <CapabilitySelector />
            <PersonaSelector />
            <ResearchSettings />
            <VisualizeSettings />
            <MathAnimatorSettings />
            <KnowledgeSelector />
            <ModelSelector />
            <AgentSelector />
            <ReferenceMenu />
            <button
              type="button"
              data-testid="attach-btn"
              data-count={attachments.length}
              onClick={() => fileInputRef.current?.click()}
              className="relative flex h-8 w-8 items-center justify-center rounded-full text-muted transition-colors hover:bg-accent hover:text-foreground"
              title={t("chat.attachHint")}
              aria-label={t("chat.attach")}
            >
              <Paperclip className="h-4 w-4" />
              {attachments.length > 0 && (
                <span
                  data-testid="attach-count"
                  className="absolute -right-0.5 -top-0.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-primary px-0.5 text-[9px] leading-none text-primary-foreground"
                >
                  {attachments.length}
                </span>
              )}
            </button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              onChange={(event) => void handleUpload(event.target.files)}
            />
            {busy ? (
              <button
                type="button"
                onClick={stop}
                className="ml-auto flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-danger/10 text-danger transition-colors hover:bg-danger/20"
                aria-label={t("chat.stop")}
              >
                <CircleStop className="h-4 w-4" />
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void handleSubmit()}
                disabled={!canSend}
                className="ml-auto flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-sm transition-all hover:opacity-90 active:scale-95 disabled:cursor-not-allowed disabled:bg-accent disabled:text-muted disabled:opacity-100 disabled:shadow-none"
                aria-label={t("chat.send")}
              >
                <Send className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
      </div>
      {previewImage && (
        <ImageLightbox
          src={previewImage.src}
          alt={previewImage.name}
          onClose={() => setPreviewImage(null)}
        />
      )}
    </div>
  );
}
