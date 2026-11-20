"use client";

/** IM 伴侣页（§7.11 P13）：一页管飞书 / 微信 / QQ 的伴侣配置与 IM 会话。 */

import { MessageSquare } from "lucide-react";
import PartnersPanel from "@/components/partners/PartnersPanel";
import { useI18n } from "@/hooks/useI18n";

export default function PartnersPage() {
  const { t } = useI18n();

  return (
    <main className="no-scrollbar min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex max-w-3xl flex-col gap-4 px-4 py-6">
        <div className="flex items-start gap-3">
          <div className="rounded-xl bg-accent p-2 text-primary">
            <MessageSquare className="h-5 w-5" />
          </div>
          <div className="min-w-0 flex-1">
            <h1 className="text-xl font-semibold">{t("nav.partners")}</h1>
            <p className="mt-0.5 text-xs text-muted">{t("partners.pageDesc")}</p>
          </div>
        </div>

        <PartnersPanel />
      </div>
    </main>
  );
}
