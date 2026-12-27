/** IM 伴侣（§7.11 P13）的协议性纯函数：渠道表单取值、状态判断、会话标识。 */

import type {
  PartnerChannelField,
  PartnerChannelKindMeta,
  PartnerChannelView,
  PartnerWeixinStatus,
} from "@/types/api";

/** 表单里统一存字符串（bool 存布尔），提交时再按字段类型转换。 */
export type ChannelValues = Record<string, string | boolean>;

/** 扫码状态的终态：到这儿就不再轮询。 */
export const WEIXIN_TERMINAL_STATUSES = [
  "confirmed",
  "expired",
  "verify_code_blocked",
  "binded_redirect",
  "error",
] as const;

export function isWeixinPolling(status: string): boolean {
  return (
    Boolean(status) &&
    status !== "idle" &&
    !(WEIXIN_TERMINAL_STATUSES as readonly string[]).includes(status)
  );
}

/** 渠道字段的初始值：普通字段取已保存值 / 默认值，密钥永远从空开始（回显只有掩码）。 */
export function initialChannelValues(
  kind: PartnerChannelKindMeta,
  stored?: PartnerChannelView | null
): ChannelValues {
  const values: ChannelValues = {};
  for (const field of kind.fields) {
    if (field.type === "secret") {
      values[field.key] = "";
      continue;
    }
    const saved = stored?.config?.[field.key];
    const raw = saved === undefined ? field.default : saved;
    if (field.type === "bool") {
      values[field.key] = Boolean(raw);
    } else if (field.type === "string_list") {
      values[field.key] = Array.isArray(raw) ? raw.map(String).join(", ") : String(raw ?? "");
    } else {
      values[field.key] = raw === null || raw === undefined ? "" : String(raw);
    }
  }
  return values;
}

/** 逗号/中文逗号/换行都能分隔；空项丢掉。 */
export function splitList(value: string): string[] {
  return value
    .split(/[,，\n]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

/**
 * 渠道表单 → PATCH/POST 的 config。**空密钥不提交**，后端据此保留原值。
 *
 * 编辑已有渠道时传 `initial`：没改过的非密钥字段也省略，让后端沿用当前值。
 * 扫码登录会由后端改写 `bot_id/base_url`，表单里这两格可能还是旧值；不带回去
 * 才不会把刚写进去的登录信息覆盖掉。新建（不传 initial）则把默认值一并提交。
 */
export function channelPayload(
  kind: PartnerChannelKindMeta,
  values: ChannelValues,
  initial?: ChannelValues
): Record<string, unknown> {
  const config: Record<string, unknown> = {};
  for (const field of kind.fields) {
    const raw = values[field.key];
    if (field.type === "secret") {
      if (typeof raw === "string" && raw.trim()) {
        config[field.key] = raw.trim();
      }
      continue;
    }
    if (initial !== undefined && initial[field.key] === raw) {
      continue;
    }
    if (field.type === "bool") {
      config[field.key] = Boolean(raw);
    } else if (field.type === "string_list") {
      config[field.key] = splitList(typeof raw === "string" ? raw : "");
    } else if (field.type === "int") {
      const parsed = Number.parseInt(typeof raw === "string" ? raw : String(raw ?? ""), 10);
      config[field.key] = Number.isFinite(parsed)
        ? parsed
        : Number.parseInt(String(field.default ?? 0), 10) || 0;
    } else {
      config[field.key] = typeof raw === "string" ? raw.trim() : String(raw ?? "");
    }
  }
  return config;
}

/** 表单里字段的中文名优先用后端 label_key 的译文，没有译文再用后端给的 label。 */
export function channelFieldLabel(field: PartnerChannelField, t: (key: string) => string): string {
  return field.label_key ? t(field.label_key) : field.label;
}

/** 说明文字是后端中文；英文界面用本地键覆盖，缺键退回后端原文。 */
const FIELD_DESCRIPTION_KEYS: Record<string, string> = {
  "feishu.app_id": "partners.fieldDesc.feishuAppId",
  "feishu.app_secret": "partners.fieldDesc.feishuAppSecret",
  "feishu.verification_token": "partners.fieldDesc.feishuVerificationToken",
  "feishu.mode": "partners.fieldDesc.feishuMode",
  "weixin.base_url": "partners.fieldDesc.weixinBaseUrl",
  "weixin.route_tag": "partners.fieldDesc.weixinRouteTag",
  "weixin.bot_id": "partners.fieldDesc.weixinBotId",
  "weixin.token": "partners.fieldDesc.weixinToken",
  "qq.access_token": "partners.fieldDesc.qqAccessToken",
  "qq.group_policy": "partners.fieldDesc.qqGroupPolicy",
};

export function channelFieldDescription(
  kind: string,
  field: PartnerChannelField,
  t: (key: string) => string
): string {
  const key = FIELD_DESCRIPTION_KEYS[`${kind}.${field.key}`];
  return key ? t(key) : field.description;
}

/** 渠道接入方式 → 界面文案键（前端据此决定显示二维码还是回调地址）。 */
export function channelModeKey(mode: string): string {
  switch (mode) {
    case "webhook":
      return "partners.modeWebhook";
    case "long_connection":
      return "partners.modeLongConnection";
    case "qr":
      return "partners.modeQr";
    case "reverse_ws":
      return "partners.modeReverseWs";
    default:
      return mode;
  }
}

/** 平台侧要填的回调地址；反向 WS 把 http(s) 换成 ws(s)。 */
export function entrypointUrl(path: string, origin: string): string {
  if (!path) {
    return "";
  }
  if (path.includes("/channels/qq/ws")) {
    return `${origin.replace(/^http/, "ws")}${path}`;
  }
  return `${origin}${path}`;
}

/** 会话键拆成「私聊 / 群聊 / 其它平台会话（飞书 chat_id）」。 */
export function conversationParts(raw: string | null): {
  kind: "private" | "group" | "other";
  id: string;
} {
  const value = (raw ?? "").trim();
  const [prefix, ...rest] = value.split(":");
  const id = rest.join(":");
  if ((prefix === "private" || prefix === "group") && id) {
    return { kind: prefix, id };
  }
  return { kind: "other", id: value };
}

/** 微信登录状态的徽章文案键（没有状态 = idle）。 */
export function weixinStatusKey(status?: PartnerWeixinStatus | null): string {
  if (status?.status === "expired") {
    return "partners.weixin.expiredStatus";
  }
  if (status?.logged_in) {
    return "partners.weixin.connected";
  }
  const login = status?.login?.status ?? "idle";
  switch (login) {
    case "wait":
      return "partners.weixin.waiting";
    case "scaned":
      return "partners.weixin.scaned";
    case "need_verifycode":
      return "partners.weixin.needVerify";
    case "confirmed":
      return "partners.weixin.confirmed";
    case "expired":
      return "partners.weixin.expired";
    case "verify_code_blocked":
      return "partners.weixin.blocked";
    case "binded_redirect":
      return "partners.weixin.binded";
    default:
      return "partners.weixin.loggedOut";
  }
}

/**
 * 表单里的文档裁剪 → 提交用的 kb_doc_ids：只留当前挂载的库，空列表丢掉
 * （后端口径：没列或空列表 = 整个库）。
 */
export function kbDocPayload(
  kbIds: string[],
  kbDocIds: Record<string, string[]>
): Record<string, string[]> {
  const mounted = new Set(kbIds);
  const payload: Record<string, string[]> = {};
  for (const [kbId, docs] of Object.entries(kbDocIds)) {
    if (!mounted.has(kbId)) {
      continue;
    }
    const cleaned = docs.filter(Boolean);
    if (cleaned.length > 0) {
      payload[kbId] = cleaned;
    }
  }
  return payload;
}

/** 渠道是否算「配置过」：启用了，或已经存着任意密钥。 */
export function channelConfigured(channel: PartnerChannelView | undefined): boolean {
  if (!channel) {
    return false;
  }
  return channel.enabled || Object.values(channel.secrets ?? {}).some((secret) => secret.set);
}
