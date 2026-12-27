"use client";

/**
 * IM 伴侣面板（§7.11 P13）：列表、新建/编辑、删除，以及每个伴侣的 IM 会话。
 *
 * 编辑表单直接替换那张卡片，不另开抽屉——渠道字段较多，放在原位置用户不会
 * 找不到自己在改哪一个。渠道徽章只反映「启用 / 只存了密钥 / 没开通」，
 * 不额外为每个伴侣拉一次微信状态（那会变成 N 个轮询）。
 */

import { useState } from "react";
import { Loader2, MessageSquare, MessagesSquare, Pencil, Plus, Trash2 } from "lucide-react";
import PartnerForm from "@/components/partners/PartnerForm";
import PartnerSessions from "@/components/partners/PartnerSessions";
import OrphanSessions from "@/components/partners/OrphanSessions";
import { usePartnerChannelSchema, usePartners, useDeletePartner } from "@/hooks/usePartners";
import { confirmDialog } from "@/hooks/useConfirm";
import { useI18n } from "@/hooks/useI18n";
import { errorText } from "@/lib/errors";
import { channelConfigured } from "@/lib/partners";
import type { Partner, PartnerChannelView } from "@/types/api";

export default function PartnersPanel() {
  const { t } = useI18n();
  const partnersQuery = usePartners();
  const schemaQuery = usePartnerChannelSchema();
  const remove = useDeletePartner();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Partner | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  const partners = partnersQuery.data?.partners ?? [];
  const schema = schemaQuery.data;
  const formOpen = creating || editing !== null;

  const closeForm = () => {
    setCreating(false);
    setEditing(null);
  };

  const startDelete = async (partner: Partner) => {
    const ok = await confirmDialog({
      message: t("partners.deleteConfirm", { name: partner.name }),
      danger: true,
      confirmLabel: t("partners.delete"),
    });
    if (ok) {
      remove.mutate(partner.id, {
        onSuccess: () => {
          if (expanded === partner.id) {
            setExpanded(null);
          }
        },
      });
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-medium">{t("partners.listTitle")}</h2>
        <span className="rounded bg-accent px-1.5 py-0.5 text-[10px] text-muted">
          {t("partners.listCount", { n: String(partners.length) })}
        </span>
        <button
          type="button"
          data-testid="partner-new"
          disabled={!schema || formOpen}
          onClick={() => {
            setCreating(true);
            setEditing(null);
          }}
          className="ml-auto inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm transition-colors hover:bg-accent disabled:opacity-50"
        >
          <Plus className="h-3.5 w-3.5" />
          {t("partners.new")}
        </button>
      </div>

      {schemaQuery.error && (
        <p className="text-xs text-danger">
          {t("partners.schemaFailed")} · {errorText(schemaQuery.error, t("common.requestFailed"))}
        </p>
      )}

      {creating && schema && <PartnerForm partner={null} schema={schema} onClose={closeForm} />}

      {partnersQuery.isLoading ? (
        <div className="flex justify-center py-8">
          <Loader2 className="h-4 w-4 animate-spin text-muted" />
        </div>
      ) : partnersQuery.error ? (
        <p className="text-sm text-danger">
          {errorText(partnersQuery.error, t("common.requestFailed"))}
        </p>
      ) : partners.length === 0 && !creating ? (
        <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-border py-12 text-center">
          <MessagesSquare className="h-6 w-6 text-muted" />
          <p className="max-w-md text-sm text-muted">{t("partners.empty")}</p>
        </div>
      ) : (
        <ul className="grid gap-2">
          {partners.map((partner) =>
            editing?.id === partner.id && schema ? (
              <li key={partner.id}>
                <PartnerForm partner={partner} schema={schema} onClose={closeForm} />
              </li>
            ) : (
              <PartnerCard
                key={partner.id}
                partner={partner}
                deleting={remove.isPending && remove.variables === partner.id}
                deleteError={
                  remove.isError && remove.variables === partner.id ? remove.error : null
                }
                expanded={expanded === partner.id}
                onToggleSessions={() =>
                  setExpanded((current) => (current === partner.id ? null : partner.id))
                }
                onEdit={() => {
                  setCreating(false);
                  setEditing(partner);
                  setExpanded(null);
                }}
                onDelete={() => void startDelete(partner)}
                canEdit={Boolean(schema)}
              />
            )
          )}
        </ul>
      )}

      <OrphanSessions />
    </div>
  );
}

function channelState(channel: PartnerChannelView): "on" | "configured" | "off" {
  if (channel.enabled) {
    return "on";
  }
  return channelConfigured(channel) ? "configured" : "off";
}

function PartnerCard({
  partner,
  deleting,
  deleteError,
  expanded,
  onToggleSessions,
  onEdit,
  onDelete,
  canEdit,
}: {
  partner: Partner;
  deleting: boolean;
  deleteError: Error | null;
  expanded: boolean;
  onToggleSessions: () => void;
  onEdit: () => void;
  onDelete: () => void;
  canEdit: boolean;
}) {
  const { t } = useI18n();
  const allow =
    partner.allowlist.length === 0
      ? t("partners.allowAll")
      : t("partners.allowCount", { n: String(partner.allowlist.length) });

  return (
    <li
      data-testid={`partner-card-${partner.id}`}
      className="rounded-xl border border-border bg-surface p-4"
    >
      <div className="flex flex-wrap items-start gap-2">
        <MessageSquare className="mt-0.5 h-4 w-4 shrink-0 text-muted" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="truncate text-sm font-semibold">{partner.name}</h3>
            <span
              data-testid={`partner-model-${partner.id}`}
              className="rounded bg-accent px-1.5 py-0.5 text-[10px] text-muted"
            >
              {partner.model || t("partners.modelDefault")}
            </span>
          </div>
          <p className="mt-0.5 truncate font-mono text-[10px] text-muted" title={partner.workspace}>
            {t("partners.workspaceLine", { path: partner.workspace })}
          </p>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            data-testid={`partner-sessions-toggle-${partner.id}`}
            aria-pressed={expanded}
            onClick={onToggleSessions}
            className={`inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[11px] transition-colors ${
              expanded ? "bg-accent" : "hover:bg-accent"
            }`}
          >
            <MessagesSquare className="h-3 w-3" />
            {expanded ? t("partners.sessions.hide") : t("partners.sessions.show")}
          </button>
          <button
            type="button"
            data-testid={`partner-edit-${partner.id}`}
            disabled={!canEdit}
            onClick={onEdit}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[11px] transition-colors hover:bg-accent disabled:opacity-50"
          >
            <Pencil className="h-3 w-3" />
            {t("partners.edit")}
          </button>
          <button
            type="button"
            data-testid={`partner-delete-${partner.id}`}
            disabled={deleting}
            onClick={onDelete}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[11px] text-danger transition-colors hover:bg-danger/10 disabled:opacity-50"
          >
            {deleting ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <Trash2 className="h-3 w-3" />
            )}
            {t("partners.delete")}
          </button>
        </div>
      </div>

      <div className="mt-2 flex flex-wrap gap-1.5 text-[10px] text-muted">
        <span className="rounded bg-background/60 px-1.5 py-0.5">
          {t("partners.kbCount", { n: String(partner.kb_ids.length) })}
        </span>
        <span className="rounded bg-background/60 px-1.5 py-0.5">
          {t("partners.skillCount", { n: String(partner.skill_names.length) })}
        </span>
        <span className="rounded bg-background/60 px-1.5 py-0.5">
          {t("partners.notebookCount", { n: String(partner.notebook_ids.length) })}
        </span>
        <span
          data-testid={`partner-allow-${partner.id}`}
          className="rounded bg-background/60 px-1.5 py-0.5"
        >
          {allow}
        </span>
        {partner.allow_first_sender && (
          <span className="rounded bg-background/60 px-1.5 py-0.5">
            {t("partners.allowFirstBadge")}
          </span>
        )}
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {partner.channels.map((channel) => {
          const state = channelState(channel);
          const tone =
            state === "on"
              ? "bg-success/10 text-success"
              : state === "configured"
                ? "bg-accent text-foreground/70"
                : "bg-background/60 text-muted";
          return (
            <span
              key={channel.kind}
              data-testid={`partner-channel-badge-${partner.id}-${channel.kind}`}
              data-state={state}
              className={`rounded px-1.5 py-0.5 text-[10px] ${tone}`}
            >
              {t(`partners.channelName.${channel.kind}`)} ·{" "}
              {state === "on"
                ? t("partners.channelStateOn")
                : state === "configured"
                  ? t("partners.channelStateConfigured")
                  : t("partners.channelStateOff")}
            </span>
          );
        })}
      </div>

      {expanded && <PartnerSessions partner={partner} />}

      {deleteError && (
        <p className="mt-2 text-xs text-danger">
          {errorText(deleteError, t("partners.deleteFailed"))}
        </p>
      )}
    </li>
  );
}
