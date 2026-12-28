"use client";

/**
 * L2/L3 条目列表（§7.10 工作台）：查看 / 人工编辑（进保护集）/ 删除 / 交还自动管理。
 *
 * 未纳管（id 为空）的手写条目只读展示——下轮 consolidator 的 audit 会给它补 id，
 * 之后才可编辑（与后端 PATCH 的寻址口径一致）。删除走统一确认弹窗（confirmDialog）。
 */

import { useState } from "react";
import { Check, FileText, Loader2, Pencil, RotateCcw, Trash2, X } from "lucide-react";
import { confirmDialog } from "@/hooks/useConfirm";
import { useI18n } from "@/hooks/useI18n";
import { useDeleteMemoryEntry, usePatchMemoryEntry } from "@/hooks/useMemory";
import { errorText } from "@/lib/errors";
import { originLabelKey, previewText } from "@/lib/memory";
import type { MemoryDocView, MemoryEntryView } from "@/types/api";

interface Props {
  layer: "l2" | "l3";
  doc: MemoryDocView;
}

export default function MemoryEntryList({ layer, doc }: Props) {
  const { t } = useI18n();
  const patch = usePatchMemoryEntry();
  const remove = useDeleteMemoryEntry();
  const [editing, setEditing] = useState<{ id: string; draft: string } | null>(null);
  const [rowError, setRowError] = useState<{ id: string; message: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const handleSave = async (entry: MemoryEntryView) => {
    if (!entry.id || !editing) {
      return;
    }
    setRowError(null);
    setBusyId(entry.id);
    try {
      await patch.mutateAsync({ layer, id: entry.id, text: editing.draft.trim() });
      setEditing(null);
    } catch (err) {
      setRowError({ id: entry.id, message: errorText(err, t("common.requestFailed")) });
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (entry: MemoryEntryView) => {
    if (!entry.id) {
      return;
    }
    const ok = await confirmDialog({
      message: t("memory.deleteConfirm", { text: previewText(entry.text, 40) }),
      danger: true,
    });
    if (!ok) {
      return;
    }
    setRowError(null);
    setBusyId(entry.id);
    try {
      await remove.mutateAsync({ layer, id: entry.id });
    } catch (err) {
      setRowError({ id: entry.id, message: errorText(err, t("common.requestFailed")) });
    } finally {
      setBusyId(null);
    }
  };

  const handleRelease = async (entry: MemoryEntryView) => {
    if (!entry.id) {
      return;
    }
    const ok = await confirmDialog({ message: t("memory.releaseConfirm") });
    if (!ok) {
      return;
    }
    setRowError(null);
    setBusyId(entry.id);
    try {
      await patch.mutateAsync({ layer, id: entry.id, managed: true });
    } catch (err) {
      setRowError({ id: entry.id, message: errorText(err, t("common.requestFailed")) });
    } finally {
      setBusyId(null);
    }
  };

  if (doc.entries.length === 0) {
    return (
      <div className="flex flex-col items-center gap-2 rounded-2xl border border-dashed border-border/70 bg-background/30 px-4 py-10 text-center">
        <FileText className="h-5 w-5 text-muted/70" />
        <p data-testid="memory-empty" className="text-sm text-muted">
          {t("memory.emptyDoc")}
        </p>
      </div>
    );
  }

  return (
    <ul className="space-y-2.5">
      {doc.entries.map((entry) => {
        const busy = entry.id !== null && busyId === entry.id;
        const editingThis = entry.id !== null && editing?.id === entry.id;
        return (
          <li
            key={entry.id ?? `anon-${entry.line}`}
            data-testid="memory-entry"
            data-id={entry.id ?? ""}
            data-layer={entry.layer}
            className="group rounded-2xl border border-border/70 bg-background/30 p-4 transition-colors hover:border-border hover:bg-background/60"
          >
            {editingThis && editing ? (
              <div className="space-y-2.5">
                <textarea
                  data-testid="memory-edit-input"
                  value={editing.draft}
                  onChange={(event) => setEditing({ id: editing.id, draft: event.target.value })}
                  rows={3}
                  className="w-full resize-y rounded-xl border border-border bg-surface px-3 py-2 text-sm leading-relaxed outline-none focus:border-primary"
                />
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setEditing(null)}
                    className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs transition-colors hover:bg-accent"
                  >
                    <X className="size-3.5" />
                    {t("common.cancel")}
                  </button>
                  <button
                    type="button"
                    data-testid="memory-edit-save"
                    disabled={busy || editing.draft.trim().length === 0}
                    onClick={() => void handleSave(entry)}
                    className="inline-flex items-center gap-1 rounded-lg bg-primary px-2.5 py-1.5 text-xs text-primary-foreground transition-colors hover:opacity-90 disabled:opacity-50"
                  >
                    {busy ? (
                      <Loader2 className="size-3.5 animate-spin" />
                    ) : (
                      <Check className="size-3.5" />
                    )}
                    {t("common.save")}
                  </button>
                </div>
              </div>
            ) : (
              <>
                <p className="whitespace-pre-wrap break-words text-[14px] leading-relaxed">
                  {entry.text}
                </p>
                <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
                  <span className="tabular-nums">{entry.date}</span>
                  <span className="rounded-full bg-accent/70 px-2 py-0.5">
                    {t(originLabelKey(entry.origin))}
                  </span>
                  {entry.edited && (
                    <span className="rounded-full bg-primary/10 px-2 py-0.5 text-primary">
                      {t("memory.badgeEdited")}
                    </span>
                  )}
                  {entry.stale && (
                    <span
                      data-testid="memory-stale"
                      title={t("memory.staleHint")}
                      className="rounded-full border border-dashed border-danger px-2 py-0.5 text-danger"
                    >
                      {t("memory.badgeStale")}
                    </span>
                  )}
                  {entry.id === null && (
                    <span
                      title={t("memory.anonymousHint")}
                      className="rounded-full bg-accent/70 px-2 py-0.5"
                    >
                      {t("memory.badgeAnonymous")}
                    </span>
                  )}
                  {entry.refs.length > 0 && (
                    <span title={entry.refs.join("\n")}>
                      {t("memory.refCount", { n: String(entry.refs.length) })}
                    </span>
                  )}
                  <span className="flex-1" />
                  {busy ? (
                    <Loader2 className="size-3.5 animate-spin" />
                  ) : (
                    <span className="flex items-center gap-0.5 opacity-70 transition-opacity group-hover:opacity-100">
                      <button
                        type="button"
                        data-testid="memory-edit"
                        disabled={entry.id === null}
                        title={entry.id === null ? t("memory.anonymousHint") : t("memory.edit")}
                        onClick={() => entry.id && setEditing({ id: entry.id, draft: entry.text })}
                        className="rounded-lg p-1.5 text-muted transition-colors hover:bg-accent hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <Pencil className="size-3.5" />
                      </button>
                      {entry.edited && (
                        <button
                          type="button"
                          data-testid="memory-release"
                          title={t("memory.releaseHint")}
                          onClick={() => void handleRelease(entry)}
                          className="rounded-lg p-1.5 text-muted transition-colors hover:bg-accent hover:text-foreground"
                        >
                          <RotateCcw className="size-3.5" />
                        </button>
                      )}
                      <button
                        type="button"
                        data-testid="memory-delete"
                        disabled={entry.id === null}
                        title={entry.id === null ? t("memory.anonymousHint") : t("memory.delete")}
                        onClick={() => void handleDelete(entry)}
                        className="rounded-lg p-1.5 text-danger transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </span>
                  )}
                </div>
                {rowError?.id === entry.id && (
                  <p className="mt-2 text-xs text-danger">{rowError.message}</p>
                )}
              </>
            )}
          </li>
        );
      })}
    </ul>
  );
}
