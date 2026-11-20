"use client";

/**
 * 微信扫码登录（§7.11 P13）：点「扫码登录」→ 后端画二维码 → 前端每 2 秒问一次状态。
 *
 * 二维码只在前端显示，`bot_token` 由后端扫码确认后直接写进 user-secrets——这个组件
 * 从头到尾拿不到密钥明文。终态（confirmed/expired/...）自动停轮询，刷新页面也能从
 * `status` 接口恢复「已连接」。
 */

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Loader2, LogOut, QrCode, RefreshCw } from "lucide-react";
import { confirmDialog } from "@/hooks/useConfirm";
import { useI18n } from "@/hooks/useI18n";
import {
  useLogoutWeixin,
  useStartWeixinLogin,
  useWeixinLogin,
  useWeixinStatus,
} from "@/hooks/usePartners";
import { errorText } from "@/lib/errors";
import { isWeixinPolling, weixinStatusKey } from "@/lib/partners";

export default function WeixinLogin({
  partnerId,
  onLoggedIn,
  onLoggedOut,
}: {
  partnerId: string;
  onLoggedIn?: () => void;
  onLoggedOut?: () => void;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const statusQuery = useWeixinStatus(partnerId);
  const status = statusQuery.data?.status;
  const [started, setStarted] = useState(false);
  const [verifyCode, setVerifyCode] = useState("");
  const [verifyTick, setVerifyTick] = useState(0);
  const poll = started || isWeixinPolling(status?.login.status ?? "");
  const loginQuery = useWeixinLogin(partnerId, poll, verifyCode, verifyTick);
  const login = loginQuery.data?.login ?? status?.login;
  const start = useStartWeixinLogin();
  const logout = useLogoutWeixin();
  const confirmed = useRef(false);

  useEffect(() => {
    if (login?.status !== "confirmed") {
      confirmed.current = false;
      return;
    }
    if (confirmed.current) {
      return;
    }
    confirmed.current = true;
    // 扫码确认后渠道会被后端自动启用，列表与状态都得重取
    onLoggedIn?.();
    void queryClient.invalidateQueries({ queryKey: ["partners"] });
    void queryClient.invalidateQueries({ queryKey: ["partners", "weixin", "status", partnerId] });
  }, [login?.status, onLoggedIn, partnerId, queryClient]);

  const startLogin = () => {
    setVerifyCode("");
    setVerifyTick((value) => value + 1);
    start.mutate(partnerId, {
      onSuccess: () => {
        setStarted(true);
        void queryClient.invalidateQueries({
          queryKey: ["partners", "weixin", "login", partnerId],
        });
      },
    });
  };

  const submitVerify = (event: FormEvent) => {
    event.preventDefault();
    const code = verifyCode.trim();
    if (!code) {
      return;
    }
    setVerifyTick((value) => value + 1);
  };

  const doLogout = async () => {
    const ok = await confirmDialog({
      message: t("partners.weixin.logoutConfirm"),
      danger: true,
      confirmLabel: t("partners.weixin.logout"),
    });
    if (!ok) {
      return;
    }
    logout.mutate(partnerId, {
      onSuccess: () => {
        setStarted(false);
        setVerifyCode("");
        onLoggedOut?.();
      },
    });
  };

  const badgeTone = status?.logged_in
    ? "bg-success/10 text-success"
    : status?.status === "expired"
      ? "bg-danger/10 text-danger"
      : "bg-accent text-muted";
  const busy = start.isPending || logout.isPending;
  const showVerify = login?.status === "need_verifycode" || login?.verify_needed;

  return (
    <div
      data-testid="weixin-login"
      className="mt-2 rounded-lg border border-border/70 bg-background/40 p-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <QrCode className="h-3.5 w-3.5 text-muted" />
        <span className="text-xs font-medium">{t("partners.weixin.title")}</span>
        <span
          data-testid="weixin-status"
          className={`rounded px-1.5 py-0.5 text-[10px] ${badgeTone}`}
        >
          {t(weixinStatusKey(status))}
        </span>
        {status?.bot_id && (
          <span className="font-mono text-[10px] text-muted">
            {t("partners.weixin.botId", { id: status.bot_id })}
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          <button
            type="button"
            data-testid="weixin-start"
            disabled={busy}
            onClick={startLogin}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[11px] transition-colors hover:bg-accent disabled:opacity-50"
          >
            {start.isPending ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <RefreshCw className="h-3 w-3" />
            )}
            {status?.logged_in ? t("partners.weixin.relink") : t("partners.weixin.start")}
          </button>
          {status?.logged_in && (
            <button
              type="button"
              data-testid="weixin-logout"
              disabled={busy}
              onClick={() => void doLogout()}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[11px] text-danger transition-colors hover:bg-danger/10 disabled:opacity-50"
            >
              {logout.isPending ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <LogOut className="h-3 w-3" />
              )}
              {t("partners.weixin.logout")}
            </button>
          )}
        </div>
      </div>

      <p className="mt-1.5 text-[11px] text-muted">{t("partners.weixin.desc")}</p>
      {status?.last_error && <p className="mt-1 text-[11px] text-danger">{status.last_error}</p>}
      {statusQuery.error && (
        <p className="mt-1 text-[11px] text-danger">
          {errorText(statusQuery.error, t("common.requestFailed"))}
        </p>
      )}
      {loginQuery.error && (
        <p className="mt-1 text-[11px] text-danger">
          {errorText(loginQuery.error, t("partners.weixin.pollFailed"))}
        </p>
      )}

      {login && login.status !== "idle" && (
        <div className="mt-2 flex flex-wrap items-start gap-3">
          {login.status === "confirmed" ? (
            <p className="inline-flex items-center gap-1.5 text-xs text-success">
              <CheckCircle2 className="h-3.5 w-3.5" />
              {t("partners.weixin.confirmedHint")}
            </p>
          ) : (
            <>
              {login.qr_image ? (
                // SVG data URL 由后端生成；不经过外网，不走 next/image
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  data-testid="weixin-qr"
                  src={login.qr_image}
                  alt={t("partners.weixin.qrAlt")}
                  className="h-36 w-36 shrink-0 rounded-lg bg-white p-1"
                />
              ) : (
                <p className="max-w-[16rem] break-all text-[11px] text-muted">
                  {t("partners.weixin.qrMissing")}
                  {login.qr_url ? (
                    <a
                      href={login.qr_url}
                      target="_blank"
                      rel="noreferrer"
                      className="ml-1 underline"
                    >
                      {t("partners.weixin.openQrLink")}
                    </a>
                  ) : null}
                </p>
              )}
              <div className="min-w-0 flex-1 space-y-1 text-[11px] text-muted">
                <p>{t(weixinStatusKey(status))}</p>
                {login.error && <p className="text-danger">{login.error}</p>}
                {showVerify && (
                  <form onSubmit={submitVerify} className="flex items-center gap-1.5">
                    <input
                      data-testid="weixin-verify-input"
                      value={verifyCode}
                      onChange={(event) => setVerifyCode(event.target.value)}
                      inputMode="numeric"
                      placeholder={t("partners.weixin.verifyPlaceholder")}
                      className="w-28 rounded-lg border border-border bg-surface px-2 py-1 text-xs outline-none focus:border-primary"
                    />
                    <button
                      type="submit"
                      data-testid="weixin-verify-submit"
                      disabled={!verifyCode.trim()}
                      className="rounded-lg border border-border px-2 py-1 text-xs transition-colors hover:bg-accent disabled:opacity-50"
                    >
                      {t("partners.weixin.verifySubmit")}
                    </button>
                  </form>
                )}
                {login.status === "expired" && (
                  <button
                    type="button"
                    onClick={startLogin}
                    className="rounded-lg border border-border px-2 py-1 text-xs transition-colors hover:bg-accent"
                  >
                    {t("partners.weixin.refreshQr")}
                  </button>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
