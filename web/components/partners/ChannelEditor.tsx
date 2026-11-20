"use client";

/**
 * 渠道配置（§7.11 P13）：字段完全来自 `/partners/channels/schema`，这里不写死
 * 「飞书有 app_id / 微信有 token」——新增渠道只要改后端 spec，表单自动长出来。
 *
 * 密钥输入框永远从空开始，占位提示「已保存：sk-****abcd，留空不改」；填了新值才提交。
 * 微信的二维码登录单独一块（`WeixinLogin`），token 由扫码写入，不要求用户手抄。
 */

import { useState } from "react";
import { Check, Copy, Link2 } from "lucide-react";
import WeixinLogin from "@/components/partners/WeixinLogin";
import { useI18n } from "@/hooks/useI18n";
import { useMounted } from "@/hooks/useMounted";
import {
  channelFieldDescription,
  channelFieldLabel,
  channelModeKey,
  entrypointUrl,
  type ChannelValues,
} from "@/lib/partners";
import type { PartnerChannelField, PartnerChannelKindMeta, PartnerChannelView } from "@/types/api";

const FIELD_CLASS =
  "w-full rounded-lg border border-border bg-surface px-2.5 py-1.5 text-sm outline-none focus:border-primary";

export default function ChannelEditor({
  kind,
  stored,
  partnerId,
  enabled,
  values,
  onEnabledChange,
  onChange,
}: {
  kind: PartnerChannelKindMeta;
  stored: PartnerChannelView | undefined;
  partnerId?: string;
  enabled: boolean;
  values: ChannelValues;
  onEnabledChange: (enabled: boolean) => void;
  onChange: (values: ChannelValues) => void;
}) {
  const { t } = useI18n();
  const mounted = useMounted();
  const [copied, setCopied] = useState(false);
  const target =
    stored?.entrypoint && mounted ? entrypointUrl(stored.entrypoint, window.location.origin) : "";

  const copy = async () => {
    if (!target) {
      return;
    }
    try {
      await navigator.clipboard.writeText(target);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // 剪贴板被浏览器拒绝时保留地址文本，用户可手动选中
    }
  };

  const setField = (field: PartnerChannelField, value: string | boolean) => {
    onChange({ ...values, [field.key]: value });
  };

  return (
    <section
      data-testid={`partner-channel-${kind.kind}`}
      className="rounded-xl border border-border bg-surface p-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium">{t(`partners.channelName.${kind.kind}`)}</span>
        <span className="rounded bg-accent px-1.5 py-0.5 text-[10px] text-muted">
          {t(channelModeKey(kind.mode))}
        </span>
        <label className="ml-auto inline-flex cursor-pointer items-center gap-1.5 text-xs text-muted">
          <input
            type="checkbox"
            data-testid={`partner-channel-enabled-${kind.kind}`}
            checked={enabled}
            onChange={(event) => onEnabledChange(event.target.checked)}
            className="h-3.5 w-3.5 accent-[var(--primary)]"
          />
          {t("partners.enabled")}
        </label>
      </div>

      {target && (
        <div className="mt-2 rounded-lg bg-background/50 p-2">
          <div className="flex items-center gap-1 text-[10px] text-muted">
            <Link2 className="h-3 w-3" />
            {t("partners.entrypoint", { mode: t(channelModeKey(kind.mode)) })}
          </div>
          <p
            data-testid={`partner-entrypoint-${kind.kind}`}
            className="mt-0.5 break-all font-mono text-[10px] text-foreground/80"
          >
            {target}
          </p>
          <div className="mt-1 flex items-center gap-2">
            <button
              type="button"
              onClick={() => void copy()}
              className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-[10px] text-muted transition-colors hover:bg-accent"
            >
              {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
              {copied ? t("partners.copied") : t("partners.copy")}
            </button>
            <span className="text-[10px] text-muted">{t("partners.entrypointHint")}</span>
          </div>
        </div>
      )}

      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        {kind.fields.map((field) => {
          const id = `partner-field-${kind.kind}-${field.key}`;
          const description = channelFieldDescription(kind.kind, field, t);
          if (field.type === "bool") {
            return (
              <label key={field.key} className="flex items-start gap-2 text-xs sm:col-span-2">
                <input
                  type="checkbox"
                  id={id}
                  data-testid={id}
                  checked={Boolean(values[field.key])}
                  onChange={(event) => setField(field, event.target.checked)}
                  className="mt-0.5 h-3.5 w-3.5 accent-[var(--primary)]"
                />
                <span>
                  <span>{channelFieldLabel(field, t)}</span>
                  {description && (
                    <span className="block text-[10px] text-muted">{description}</span>
                  )}
                </span>
              </label>
            );
          }
          if (field.type === "choice") {
            return (
              <label key={field.key} className="space-y-0.5">
                <span className="text-[11px] text-muted">
                  {channelFieldLabel(field, t)}
                  {field.required ? ` · ${t("partners.required")}` : ""}
                </span>
                <select
                  id={id}
                  data-testid={id}
                  value={String(values[field.key] ?? "")}
                  onChange={(event) => setField(field, event.target.value)}
                  className={FIELD_CLASS}
                >
                  {(field.choices ?? []).map((choice) => (
                    <option key={choice} value={choice}>
                      {t(`partners.choiceValue.${choice}`)}
                    </option>
                  ))}
                </select>
                {description && <span className="block text-[10px] text-muted">{description}</span>}
              </label>
            );
          }
          const secret = field.type === "secret";
          const summary = secret ? stored?.secrets?.[field.key] : undefined;
          const placeholder = secret
            ? summary?.set
              ? t("partners.secretSaved", { masked: summary.masked ?? "****" })
              : field.required
                ? t("partners.required")
                : t("partners.secretEmpty")
            : undefined;
          return (
            <label key={field.key} className="space-y-0.5">
              <span className="text-[11px] text-muted">
                {channelFieldLabel(field, t)}
                {field.required ? ` · ${t("partners.required")}` : ""}
              </span>
              <input
                id={id}
                data-testid={id}
                type={secret ? "password" : field.type === "int" ? "number" : "text"}
                autoComplete={secret ? "new-password" : "off"}
                value={String(values[field.key] ?? "")}
                placeholder={placeholder}
                onChange={(event) => setField(field, event.target.value)}
                className={`${FIELD_CLASS} ${secret ? "font-mono text-xs" : ""}`}
              />
              {description && <span className="block text-[10px] text-muted">{description}</span>}
            </label>
          );
        })}
      </div>

      {kind.kind === "weixin" && partnerId && (
        <WeixinLogin
          partnerId={partnerId}
          onLoggedIn={() => onEnabledChange(true)}
          onLoggedOut={() => onEnabledChange(false)}
        />
      )}
    </section>
  );
}
