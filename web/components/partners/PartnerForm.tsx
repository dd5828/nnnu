"use client";

/**
 * 建/改伴侣（§7.11）：人格、模型、挂载的知识库/技能/笔记本、白名单与三个渠道。
 *
 * 渠道字段由 schema 驱动（`ChannelEditor`），这里只管把表单值拼成后端入参。
 * 密钥留空 = 不改：后端保留原值，界面只显示掩码；只有填了新值才会覆盖。
 */

import { useMemo, useState } from "react";
import { Loader2, Save, X } from "lucide-react";
import ChannelEditor from "@/components/partners/ChannelEditor";
import { useKbList } from "@/hooks/useKnowledge";
import { useNotebookList } from "@/hooks/useNotebooks";
import {
  useCreatePartner,
  useUpdatePartner,
  type PartnerChannelInput,
  type PartnerInput,
} from "@/hooks/usePartners";
import { useSkillList } from "@/hooks/useSkills";
import { useI18n } from "@/hooks/useI18n";
import { errorText } from "@/lib/errors";
import {
  channelPayload,
  initialChannelValues,
  kbDocPayload,
  splitList,
  type ChannelValues,
} from "@/lib/partners";
import type {
  Partner,
  PartnerChannelKindMeta,
  PartnerChannelSchemaResponse,
  PartnerChannelView,
} from "@/types/api";

const FIELD_CLASS =
  "w-full rounded-lg border border-border bg-surface px-2.5 py-1.5 text-sm outline-none focus:border-primary";
const SOUL_MAX = 20_000;

interface ChannelDraft {
  enabled: boolean;
  values: ChannelValues;
}

interface PickOption {
  value: string;
  label: string;
}

function buildDrafts(
  schema: PartnerChannelSchemaResponse,
  partner: Partner | null
): Record<string, ChannelDraft> {
  const drafts: Record<string, ChannelDraft> = {};
  for (const kind of schema.channels) {
    const stored = partner?.channels.find((channel) => channel.kind === kind.kind);
    drafts[kind.kind] = {
      enabled: stored?.enabled ?? false,
      values: initialChannelValues(kind, stored),
    };
  }
  return drafts;
}

function MultiPick({
  label,
  hint,
  options,
  selected,
  onChange,
  testId,
}: {
  label: string;
  hint: string;
  options: PickOption[];
  selected: string[];
  onChange: (next: string[]) => void;
  testId: string;
}) {
  const { t } = useI18n();
  const known = new Set(options.map((option) => option.value));
  const rows = [
    ...options,
    ...selected
      .filter((value) => !known.has(value))
      .map((value) => ({ value, label: `${value} · ${t("partners.missingOption")}` })),
  ];
  const toggle = (value: string) => {
    onChange(
      selected.includes(value) ? selected.filter((item) => item !== value) : [...selected, value]
    );
  };
  return (
    <div data-testid={testId} className="space-y-0.5">
      <div className="text-[11px] text-muted">{label}</div>
      <div className="max-h-28 space-y-0.5 overflow-y-auto rounded-lg border border-border bg-surface p-1.5">
        {rows.length === 0 ? (
          <p className="px-1 py-1 text-[11px] text-muted">{t("partners.noOptions")}</p>
        ) : (
          rows.map((option) => (
            <label
              key={option.value}
              className="flex cursor-pointer items-center gap-1.5 rounded px-1 py-0.5 text-xs hover:bg-accent/60"
            >
              <input
                type="checkbox"
                data-testid={`${testId}-${option.value}`}
                checked={selected.includes(option.value)}
                onChange={() => toggle(option.value)}
                className="h-3.5 w-3.5 shrink-0 accent-[var(--primary)]"
              />
              <span className="truncate">{option.label}</span>
            </label>
          ))
        )}
      </div>
      <p className="text-[10px] text-muted">{hint}</p>
    </div>
  );
}

export default function PartnerForm({
  partner,
  schema,
  onClose,
}: {
  partner: Partner | null;
  schema: PartnerChannelSchemaResponse;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const create = useCreatePartner();
  const update = useUpdatePartner();
  const kbs = useKbList();
  const skills = useSkillList();
  const notebooks = useNotebookList();

  const initialDrafts = useMemo(() => buildDrafts(schema, partner), [schema, partner]);
  const [name, setName] = useState(partner?.name ?? "");
  const [model, setModel] = useState(partner?.model ?? "");
  const [kbIds, setKbIds] = useState<string[]>(partner?.kb_ids ?? []);
  const [kbDocIds, setKbDocIds] = useState<Record<string, string[]>>(partner?.kb_doc_ids ?? {});
  const [skillNames, setSkillNames] = useState<string[]>(partner?.skill_names ?? []);
  const [notebookIds, setNotebookIds] = useState<string[]>(partner?.notebook_ids ?? []);
  const [allowlist, setAllowlist] = useState((partner?.allowlist ?? []).join(", "));
  const [allowFirst, setAllowFirst] = useState(partner?.allow_first_sender ?? false);
  const [toolsEnabled, setToolsEnabled] = useState((partner?.tools_enabled ?? []).join(", "));
  const [toolsDisabled, setToolsDisabled] = useState((partner?.tools_disabled ?? []).join(", "));
  const [soul, setSoul] = useState(partner?.soul ?? "");
  const [drafts, setDrafts] = useState<Record<string, ChannelDraft>>(initialDrafts);

  const pending = create.isPending || update.isPending;
  const error = create.error ?? update.error;

  const storedChannel = (kind: string): PartnerChannelView | undefined =>
    partner?.channels.find((channel) => channel.kind === kind);

  const setChannel = (kind: PartnerChannelKindMeta, next: ChannelDraft) => {
    setDrafts((current) => ({ ...current, [kind.kind]: next }));
  };

  const toggleKbDoc = (kbId: string, docId: string) => {
    setKbDocIds((current) => {
      const list = current[kbId] ?? [];
      const next = list.includes(docId) ? list.filter((item) => item !== docId) : [...list, docId];
      const updated = { ...current };
      if (next.length > 0) {
        updated[kbId] = next;
      } else {
        delete updated[kbId];
      }
      return updated;
    });
  };

  const submit = () => {
    const trimmedName = name.trim();
    if (!trimmedName) {
      return;
    }
    const channels: Record<string, PartnerChannelInput> = {};
    for (const kind of schema.channels) {
      const draft = drafts[kind.kind];
      if (!draft) {
        continue;
      }
      channels[kind.kind] = {
        enabled: draft.enabled,
        // 编辑时没动过的字段不回传：扫码写进去的 bot_id/base_url 不会被旧表单覆盖
        config: channelPayload(
          kind,
          draft.values,
          partner ? initialDrafts[kind.kind]?.values : undefined
        ),
      };
    }
    const body: PartnerInput = {
      name: trimmedName,
      model: model.trim() || null,
      kb_ids: kbIds,
      kb_doc_ids: kbDocPayload(kbIds, kbDocIds),
      skill_names: skillNames,
      notebook_ids: notebookIds,
      allowlist: splitList(allowlist),
      allow_first_sender: allowFirst,
      tools_enabled: splitList(toolsEnabled),
      tools_disabled: splitList(toolsDisabled),
      // 新建留空 = 用后端默认人格；编辑时清空则真的清空
      soul: soul.trim() ? soul : partner ? "" : null,
      channels,
    };
    if (partner) {
      update.mutate({ id: partner.id, body }, { onSuccess: onClose });
    } else {
      create.mutate(body, { onSuccess: onClose });
    }
  };

  const soulPlaceholder = schema.soul_template.replace(
    "{name}",
    name.trim() || t("partners.soulNamePlaceholder")
  );

  return (
    <section
      data-testid="partner-form"
      className="space-y-3 rounded-xl border border-border bg-surface p-4"
    >
      <div className="flex items-center gap-2">
        <h2 className="text-sm font-semibold">
          {partner ? t("partners.editTitle", { name: partner.name }) : t("partners.newTitle")}
        </h2>
        <button
          type="button"
          data-testid="partner-cancel"
          onClick={onClose}
          className="ml-auto rounded-lg p-1 text-muted transition-colors hover:bg-accent hover:text-foreground"
          aria-label={t("common.cancel")}
          title={t("common.cancel")}
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="grid gap-2 sm:grid-cols-2">
        <label className="space-y-0.5">
          <span className="text-[11px] text-muted">
            {t("partners.name")} · {t("partners.required")}
          </span>
          <input
            data-testid="partner-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t("partners.namePlaceholder")}
            className={FIELD_CLASS}
          />
        </label>
        <label className="space-y-0.5">
          <span className="text-[11px] text-muted">{t("partners.model")}</span>
          <input
            data-testid="partner-model"
            value={model}
            onChange={(event) => setModel(event.target.value)}
            placeholder={t("partners.modelPlaceholder")}
            className={FIELD_CLASS}
          />
        </label>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <MultiPick
          label={t("partners.kbIds")}
          hint={t("partners.kbHint")}
          options={(kbs.data?.kbs ?? []).map((kb) => ({ value: kb.id, label: kb.name }))}
          selected={kbIds}
          onChange={setKbIds}
          testId="partner-kb"
        />
        <MultiPick
          label={t("partners.skillNames")}
          hint={t("partners.skillHint")}
          options={(skills.data?.skills ?? []).map((skill) => ({
            value: skill.name,
            label: skill.name,
          }))}
          selected={skillNames}
          onChange={setSkillNames}
          testId="partner-skills"
        />
        <MultiPick
          label={t("partners.notebookIds")}
          hint={t("partners.notebookHint")}
          options={(notebooks.data?.notebooks ?? []).map((notebook) => ({
            value: notebook.id,
            label: notebook.name,
          }))}
          selected={notebookIds}
          onChange={setNotebookIds}
          testId="partner-notebooks"
        />
      </div>

      {kbIds.length > 0 && (
        <div
          data-testid="partner-kb-docs"
          className="space-y-1.5 rounded-lg border border-border/70 bg-background/40 p-2"
        >
          <div className="text-[11px] text-muted">{t("partners.kbDocs")}</div>
          <p className="text-[10px] text-muted">{t("partners.kbDocsHint")}</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {kbIds.map((kbId) => {
              const kb = (kbs.data?.kbs ?? []).find((item) => item.id === kbId);
              if (!kb) {
                return null;
              }
              const docs = kb.docs.filter((doc) => doc.status !== "deleted");
              const picked = kbDocIds[kbId] ?? [];
              return (
                <div key={kbId} data-testid={`partner-kb-docs-${kbId}`} className="space-y-0.5">
                  <div className="truncate text-[11px] font-medium">
                    {kb.name}{" "}
                    <span className="font-normal text-muted">
                      ·{" "}
                      {picked.length
                        ? t("partners.kbDocsCount", { n: String(picked.length) })
                        : t("partners.kbDocsAll")}
                    </span>
                  </div>
                  {docs.length === 0 ? (
                    <p className="text-[10px] text-muted">{t("partners.kbDocsEmpty")}</p>
                  ) : (
                    <div className="max-h-24 space-y-0.5 overflow-y-auto rounded-lg border border-border bg-surface p-1">
                      {docs.map((doc) => (
                        <label
                          key={doc.doc_id}
                          className="flex cursor-pointer items-center gap-1.5 rounded px-1 py-0.5 text-[11px] hover:bg-accent/60"
                        >
                          <input
                            type="checkbox"
                            data-testid={`partner-kb-doc-${kbId}-${doc.doc_id}`}
                            checked={picked.includes(doc.doc_id)}
                            onChange={() => toggleKbDoc(kbId, doc.doc_id)}
                            className="h-3.5 w-3.5 shrink-0 accent-[var(--primary)]"
                          />
                          <span className="truncate">{doc.filename || doc.doc_id}</span>
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="grid gap-2 sm:grid-cols-2">
        <label className="space-y-0.5">
          <span className="text-[11px] text-muted">{t("partners.allowlist")}</span>
          <textarea
            data-testid="partner-allowlist"
            value={allowlist}
            onChange={(event) => setAllowlist(event.target.value)}
            rows={2}
            placeholder={t("partners.allowlistPlaceholder")}
            className={`${FIELD_CLASS} resize-y font-mono text-xs`}
          />
          <span className="block text-[10px] text-muted">{t("partners.allowlistHint")}</span>
        </label>
        <div className="space-y-2">
          <label className="flex items-start gap-2 text-xs">
            <input
              type="checkbox"
              data-testid="partner-allow-first"
              checked={allowFirst}
              onChange={(event) => setAllowFirst(event.target.checked)}
              className="mt-0.5 h-3.5 w-3.5 accent-[var(--primary)]"
            />
            <span>
              {t("partners.allowFirst")}
              <span className="block text-[10px] text-muted">{t("partners.allowFirstHint")}</span>
            </span>
          </label>
          <label className="space-y-0.5">
            <span className="text-[11px] text-muted">{t("partners.toolsEnabled")}</span>
            <input
              data-testid="partner-tools-enabled"
              value={toolsEnabled}
              onChange={(event) => setToolsEnabled(event.target.value)}
              placeholder={t("partners.toolsPlaceholder")}
              className={`${FIELD_CLASS} font-mono text-xs`}
            />
          </label>
          <label className="space-y-0.5">
            <span className="text-[11px] text-muted">{t("partners.toolsDisabled")}</span>
            <input
              data-testid="partner-tools-disabled"
              value={toolsDisabled}
              onChange={(event) => setToolsDisabled(event.target.value)}
              placeholder={t("partners.toolsPlaceholder")}
              className={`${FIELD_CLASS} font-mono text-xs`}
            />
          </label>
        </div>
      </div>

      <label className="block space-y-0.5">
        <span className="flex items-center text-[11px] text-muted">
          {t("partners.soul")}
          <span className="ml-auto tabular-nums">
            {soul.length}/{SOUL_MAX}
          </span>
        </span>
        <textarea
          data-testid="partner-soul"
          value={soul}
          onChange={(event) => setSoul(event.target.value.slice(0, SOUL_MAX))}
          rows={8}
          placeholder={soulPlaceholder}
          className={`${FIELD_CLASS} resize-y font-mono text-xs leading-relaxed`}
        />
        <span className="block text-[10px] text-muted">{t("partners.soulHint")}</span>
      </label>

      <div className="space-y-2">
        <div>
          <h3 className="text-xs font-medium">{t("partners.channelsTitle")}</h3>
          <p className="text-[10px] text-muted">{t("partners.channelsHint")}</p>
        </div>
        {schema.channels.map((kind) => {
          const draft = drafts[kind.kind];
          if (!draft) {
            return null;
          }
          return (
            <ChannelEditor
              key={kind.kind}
              kind={kind}
              stored={storedChannel(kind.kind)}
              partnerId={partner?.id}
              enabled={draft.enabled}
              values={draft.values}
              onEnabledChange={(enabled) => setChannel(kind, { ...draft, enabled })}
              onChange={(values) => setChannel(kind, { ...draft, values })}
            />
          );
        })}
      </div>

      {error && (
        <p data-testid="partner-error" className="text-xs text-danger">
          {errorText(error, t("partners.saveFailed"))}
        </p>
      )}

      <div className="flex items-center gap-2">
        <button
          type="button"
          data-testid="partner-save"
          disabled={pending || !name.trim()}
          onClick={submit}
          className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-sm text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {pending ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Save className="h-3.5 w-3.5" />
          )}
          {pending ? t("partners.saving") : partner ? t("partners.save") : t("partners.create")}
        </button>
        <button
          type="button"
          onClick={onClose}
          className="rounded-lg border border-border px-3 py-1.5 text-xs text-muted transition-colors hover:bg-accent"
        >
          {t("common.cancel")}
        </button>
      </div>
    </section>
  );
}
