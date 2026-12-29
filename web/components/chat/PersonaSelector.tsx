"use client";

/** 问答风格选择器（§7.1）：会话级粘性——聊天与学习路径共用的讲解风格。
 *
 * 预设来自后端 persona（application_mentor / teacher / peer / research_assistant），
 * 文本在 prompts/{zh,en}/chat.yaml；custom 由用户写一段风格描述。
 * 与模型/知识库选择同款：随每条消息全量下发给后端落库，切会话时水合回来。
 * 回合进行中禁用：风格决定本回合的 system prompt，跑到一半换掉只会前后不一致。
 */

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  Check,
  GraduationCap,
  HeartHandshake,
  Sparkles,
  UserRound,
  Users,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import { useChatStore } from "@/hooks/useChat";
import { useI18n } from "@/hooks/useI18n";
import {
  CUSTOM_PERSONA,
  PERSONA_OPTIONS,
  personaLabelKey,
  type PersonaOption,
} from "@/lib/personas";

const PERSONA_ICONS: Record<string, LucideIcon> = {
  default: UserRound,
  application_mentor: Wrench,
  teacher: GraduationCap,
  peer: HeartHandshake,
  research_assistant: Users,
};

export default function PersonaSelector() {
  const { t } = useI18n();
  const persona = useChatStore((s) => s.persona);
  const personaDescription = useChatStore((s) => s.personaDescription);
  const setPersona = useChatStore((s) => s.setPersona);
  const busy = useChatStore((s) => s.active !== null);
  const [open, setOpen] = useState(false);
  const [customOpen, setCustomOpen] = useState(false);
  const [customDraft, setCustomDraft] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) {
      return;
    }
    const handler = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
        setCustomOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [open]);

  const CurrentIcon = PERSONA_ICONS[persona ?? "default"] ?? Sparkles;
  const isCustom = persona === CUSTOM_PERSONA;
  const label = isCustom && personaDescription ? personaDescription : t(personaLabelKey(persona));

  const pick = (option: PersonaOption) => {
    setPersona(option.value);
    setOpen(false);
    setCustomOpen(false);
  };

  const toggle = () => {
    if (open) {
      setCustomOpen(false);
    }
    setOpen((prev) => !prev);
  };

  const openCustom = () => {
    setCustomDraft(personaDescription ?? "");
    setCustomOpen(true);
  };

  const applyCustom = () => {
    const text = customDraft.trim();
    if (!text) {
      return;
    }
    setPersona(CUSTOM_PERSONA, text);
    setOpen(false);
    setCustomOpen(false);
  };

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        data-testid="persona-selector"
        data-value={persona ?? "default"}
        onClick={toggle}
        disabled={busy}
        aria-label={t("chat.selectPersona")}
        aria-expanded={open}
        title={busy ? t("chat.personaBusy") : t("chat.personaHint")}
        className={`flex max-w-[10rem] items-center gap-1.5 rounded-lg p-2 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
          persona !== null
            ? "text-primary hover:bg-primary/10"
            : "text-muted hover:bg-accent hover:text-foreground"
        }`}
      >
        <CurrentIcon className="h-4 w-4 shrink-0" />
        <span className="truncate">{label}</span>
      </button>

      {open && (
        <div className="absolute bottom-full left-0 z-50 mb-1.5 max-h-[60vh] w-[min(340px,calc(100vw-32px))] overflow-y-auto rounded-xl border border-border bg-surface py-1 shadow-lg">
          {PERSONA_OPTIONS.map((option) => {
            const Icon = PERSONA_ICONS[option.value ?? "default"] ?? Sparkles;
            const selected = persona === option.value;
            return (
              <button
                key={option.value ?? "default"}
                type="button"
                data-testid="persona-option"
                data-value={option.value ?? "default"}
                onClick={() => pick(option)}
                className={`flex w-full items-start gap-2.5 px-3 py-2 text-left text-xs transition-colors ${
                  selected ? "bg-primary/5" : "hover:bg-accent"
                }`}
              >
                <Icon
                  className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                    selected ? "text-primary" : "text-muted"
                  }`}
                />
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">{t(option.labelKey)}</span>
                  <span className="mt-0.5 block text-[11px] text-muted">{t(option.hintKey)}</span>
                </span>
                {selected && <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />}
              </button>
            );
          })}

          <div className="mt-1 border-t border-border/60 pt-1">
            {customOpen ? (
              <div className="space-y-1.5 px-3 py-2">
                <textarea
                  data-testid="persona-custom-input"
                  value={customDraft}
                  onChange={(event) => setCustomDraft(event.target.value)}
                  rows={3}
                  placeholder={t("chat.personaCustomPlaceholder")}
                  className="w-full resize-none rounded-lg border border-border bg-transparent p-2 text-xs outline-none placeholder:text-muted/80 focus:border-primary"
                />
                <div className="flex justify-end gap-1.5">
                  <button
                    type="button"
                    onClick={() => setCustomOpen(false)}
                    className="rounded-lg px-2.5 py-1 text-xs text-muted transition-colors hover:bg-accent hover:text-foreground"
                  >
                    {t("common.cancel")}
                  </button>
                  <button
                    type="button"
                    data-testid="persona-custom-apply"
                    onClick={applyCustom}
                    disabled={!customDraft.trim()}
                    className="rounded-lg bg-primary px-2.5 py-1 text-xs text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {t("chat.personaCustomApply")}
                  </button>
                </div>
              </div>
            ) : (
              <button
                type="button"
                data-testid="persona-option"
                data-value="custom"
                onClick={openCustom}
                className={`flex w-full items-start gap-2.5 px-3 py-2 text-left text-xs transition-colors ${
                  isCustom ? "bg-primary/5" : "hover:bg-accent"
                }`}
              >
                <Sparkles
                  className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                    isCustom ? "text-primary" : "text-muted"
                  }`}
                />
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">{t("chat.personaCustom")}</span>
                  <span className="mt-0.5 block text-[11px] text-muted">
                    {isCustom && personaDescription
                      ? personaDescription
                      : t("chat.personaCustomHint")}
                  </span>
                </span>
                {isCustom && <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />}
              </button>
            )}
          </div>

          <Link
            href="/settings#persona-settings"
            data-testid="persona-manage"
            onClick={() => {
              setOpen(false);
              setCustomOpen(false);
            }}
            className="mt-1 flex items-center gap-2 border-t border-border/60 px-3 py-2 text-[11px] text-muted transition-colors hover:bg-accent hover:text-foreground"
          >
            {t("chat.personaManage")}
          </Link>
        </div>
      )}
    </div>
  );
}
