"use client";

/** 问答风格（§7.1）：内置风格的提示词要求可在前端改写（中英两份），保存后立即作用于
 *  聊天与掌握路径的后续回合；恢复默认即清掉覆盖、回到 prompts YAML 的原始文本。 */

import { useState } from "react";
import { Loader2, Pencil } from "lucide-react";
import {
  usePersonaPresets,
  useResetPersonaPrompt,
  useUpdatePersonaPrompt,
} from "@/hooks/usePersonas";
import { useI18n } from "@/hooks/useI18n";
import { confirmDialog } from "@/hooks/useConfirm";
import { errorText } from "@/lib/errors";
import { PERSONA_OPTIONS, personaLabelKey } from "@/lib/personas";
import type { PersonaPresetInfo } from "@/types/api";

export default function PersonaSettings() {
  const { t } = useI18n();
  const { data, isLoading, error } = usePersonaPresets();
  const update = useUpdatePersonaPrompt();
  const reset = useResetPersonaPrompt();
  const [editing, setEditing] = useState<string | null>(null);
  const [zh, setZh] = useState("");
  const [en, setEn] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const openEdit = (preset: PersonaPresetInfo) => {
    if (editing === preset.id) {
      setEditing(null);
      return;
    }
    setEditing(preset.id);
    setZh(preset.text_zh);
    setEn(preset.text_en);
    setActionError(null);
  };

  const handleSave = async (preset: PersonaPresetInfo) => {
    setActionError(null);
    try {
      await update.mutateAsync({ id: preset.id, textZh: zh, textEn: en });
      setEditing(null);
    } catch (err) {
      setActionError(errorText(err, t("common.requestFailed")));
    }
  };

  const handleReset = async (preset: PersonaPresetInfo) => {
    const ok = await confirmDialog({
      message: t("settings.personaResetConfirm", { name: t(personaLabelKey(preset.id)) }),
      danger: true,
    });
    if (!ok) {
      return;
    }
    setActionError(null);
    try {
      await reset.mutateAsync(preset.id);
    } catch (err) {
      setActionError(errorText(err, t("common.requestFailed")));
    }
  };

  return (
    <section
      id="persona-settings"
      data-testid="persona-settings"
      className="rounded-xl border border-border bg-surface p-5"
    >
      <div className="mb-3">
        <h2 className="text-base font-semibold">{t("settings.personaTitle")}</h2>
        <p className="mt-0.5 text-xs text-muted">{t("settings.personaDesc")}</p>
      </div>

      {error ? (
        <p className="text-xs text-danger">{errorText(error, t("settings.personaLoadFailed"))}</p>
      ) : isLoading || !data ? (
        <Loader2 className="h-4 w-4 animate-spin text-muted" />
      ) : (
        <>
          {actionError && <p className="mb-2 text-xs text-danger">{actionError}</p>}
          <ul className="divide-y divide-border/60">
            {data.personas.map((preset) => {
              const opening = editing === preset.id;
              const option = PERSONA_OPTIONS.find((item) => item.value === preset.id);
              return (
                <li
                  key={preset.id}
                  data-testid="persona-preset"
                  data-id={preset.id}
                  className="py-3"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">{t(personaLabelKey(preset.id))}</span>
                    {preset.overridden && (
                      <span
                        data-testid="persona-overridden"
                        className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary"
                      >
                        {t("settings.personaOverridden")}
                      </span>
                    )}
                    <div className="ml-auto flex items-center gap-1.5">
                      {preset.overridden && !opening && (
                        <button
                          type="button"
                          data-testid="persona-reset"
                          onClick={() => void handleReset(preset)}
                          disabled={reset.isPending || update.isPending}
                          className="rounded-lg border border-border px-2.5 py-1 text-xs text-muted transition-colors hover:bg-accent disabled:opacity-50"
                        >
                          {t("settings.personaReset")}
                        </button>
                      )}
                      <button
                        type="button"
                        data-testid="persona-edit"
                        onClick={() => openEdit(preset)}
                        className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-xs transition-colors hover:bg-accent"
                      >
                        <Pencil className="h-3 w-3" />
                        {opening ? t("common.cancel") : t("settings.personaEdit")}
                      </button>
                    </div>
                  </div>
                  {option && <p className="mt-0.5 text-xs text-muted">{t(option.hintKey)}</p>}

                  {opening && (
                    <div className="mt-2 space-y-2">
                      <label className="block text-xs">
                        <span className="text-muted">{t("settings.personaTextZh")}</span>
                        <textarea
                          data-testid="persona-text-zh"
                          value={zh}
                          onChange={(event) => setZh(event.target.value)}
                          rows={4}
                          className="mt-1 w-full resize-y rounded-lg border border-border bg-transparent p-2 text-xs leading-relaxed outline-none focus:border-primary"
                        />
                      </label>
                      <label className="block text-xs">
                        <span className="text-muted">{t("settings.personaTextEn")}</span>
                        <textarea
                          data-testid="persona-text-en"
                          value={en}
                          onChange={(event) => setEn(event.target.value)}
                          rows={4}
                          className="mt-1 w-full resize-y rounded-lg border border-border bg-transparent p-2 text-xs leading-relaxed outline-none focus:border-primary"
                        />
                      </label>
                      <div className="flex justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => setEditing(null)}
                          className="rounded-lg px-2.5 py-1 text-xs text-muted transition-colors hover:bg-accent hover:text-foreground"
                        >
                          {t("common.cancel")}
                        </button>
                        <button
                          type="button"
                          data-testid="persona-save"
                          onClick={() => void handleSave(preset)}
                          disabled={update.isPending || !zh.trim() || !en.trim()}
                          className="rounded-lg bg-primary px-2.5 py-1 text-xs text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {update.isPending
                            ? t("settings.personaSaving")
                            : t("settings.personaSave")}
                        </button>
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}
