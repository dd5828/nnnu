/** IM 伴侣页（§7.11 P13）的纯函数：渠道表单转换、登录状态、会话标识。 */

import { describe, expect, it } from "vitest";

import {
  channelConfigured,
  channelModeKey,
  channelPayload,
  conversationParts,
  entrypointUrl,
  initialChannelValues,
  isWeixinPolling,
  kbDocPayload,
  splitList,
  weixinStatusKey,
} from "@/lib/partners";
import type {
  PartnerChannelField,
  PartnerChannelKindMeta,
  PartnerChannelView,
  PartnerWeixinStatus,
} from "@/types/api";

function field(
  partial: Partial<PartnerChannelField> & Pick<PartnerChannelField, "key" | "type">
): PartnerChannelField {
  return {
    label: partial.key,
    label_key: "",
    description: "",
    required: false,
    default: "",
    choices: null,
    ...partial,
  };
}

const CHANNEL: PartnerChannelKindMeta = {
  kind: "feishu",
  display_name: "飞书",
  mode: "webhook",
  fields: [
    field({ key: "app_id", type: "string", required: true }),
    field({ key: "app_secret", type: "secret", required: true }),
    field({
      key: "mode",
      type: "choice",
      default: "webhook",
      choices: ["webhook", "long_connection"],
    }),
    field({ key: "notify", type: "bool", default: true }),
    field({ key: "tags", type: "string_list", default: [] }),
    field({ key: "limit", type: "int", default: 10 }),
  ],
};

function view(
  config: Record<string, unknown> = {},
  secrets: Record<string, { set: boolean; masked: string | null; pending: boolean }> = {}
): PartnerChannelView {
  return {
    kind: "feishu",
    display_name: "飞书",
    mode: "webhook",
    entrypoint: "/api/v1/partners/pt-1/channels/feishu/events",
    enabled: true,
    config,
    secrets,
  };
}

function weixin(login: string, options: { loggedIn?: boolean; outer?: string } = {}) {
  return {
    partner_id: "pt-1",
    enabled: true,
    logged_in: options.loggedIn ?? false,
    bot_id: "",
    status: (options.outer ?? login) as PartnerWeixinStatus["status"],
    last_error: "",
    polling: false,
    login: {
      status: login,
      qrcode: "",
      qr_url: "",
      qr_image: "",
      verify_needed: false,
      error: "",
    },
  } satisfies PartnerWeixinStatus;
}

describe("splitList", () => {
  it("中英文逗号和换行都能分隔，空项丢掉", () => {
    expect(splitList("a, b，c\nd ,, ")).toEqual(["a", "b", "c", "d"]);
  });

  it("空串给空数组", () => {
    expect(splitList("   ")).toEqual([]);
  });
});

describe("initialChannelValues", () => {
  it("密钥永远从空开始，其它字段取已保存值", () => {
    const values = initialChannelValues(
      CHANNEL,
      view({ app_id: "cli_123", mode: "long_connection", notify: false, tags: ["a", "b"] })
    );
    expect(values.app_secret).toBe("");
    expect(values.app_id).toBe("cli_123");
    expect(values.mode).toBe("long_connection");
    expect(values.notify).toBe(false);
    expect(values.tags).toBe("a, b");
  });

  it("没有已保存值时用字段默认值", () => {
    const values = initialChannelValues(CHANNEL, null);
    expect(values.app_id).toBe("");
    expect(values.mode).toBe("webhook");
    expect(values.notify).toBe(true);
    expect(values.tags).toBe("");
    expect(values.limit).toBe("10");
  });
});

describe("channelPayload", () => {
  it("新建时提交全部非密钥字段和填了值的密钥", () => {
    expect(
      channelPayload(CHANNEL, {
        app_id: "cli_123",
        app_secret: " sk-1 ",
        mode: "webhook",
        notify: true,
        tags: "a，b",
        limit: "30",
      })
    ).toEqual({
      app_id: "cli_123",
      app_secret: "sk-1",
      mode: "webhook",
      notify: true,
      tags: ["a", "b"],
      limit: 30,
    });
  });

  it("空密钥不提交（后端保留原值）", () => {
    expect(channelPayload(CHANNEL, { app_secret: "   " })).not.toHaveProperty("app_secret");
  });

  it("编辑时没动过的非密钥字段也省略，避免盖掉扫码写入的配置", () => {
    const initial = initialChannelValues(CHANNEL, view({ app_id: "cli_123" }));
    expect(channelPayload(CHANNEL, initial, initial)).toEqual({});
  });

  it("编辑时只提交真正改动的字段（false / 空列表也算改动）", () => {
    const initial = initialChannelValues(CHANNEL, view({ app_id: "cli_123", tags: ["a", "b"] }));
    const next = { ...initial, app_id: "cli_456", notify: false, tags: "" };
    expect(channelPayload(CHANNEL, next, initial)).toEqual({
      app_id: "cli_456",
      notify: false,
      tags: [],
    });
  });

  it("数字填错时退回字段默认值", () => {
    const initial = initialChannelValues(CHANNEL, view());
    const config = channelPayload(CHANNEL, { ...initial, limit: "" }, initial);
    expect(config.limit).toBe(10);
  });
});

describe("entrypointUrl", () => {
  it("普通回调拼站点地址", () => {
    expect(entrypointUrl("/api/v1/partners/x/events", "http://localhost:3000")).toBe(
      "http://localhost:3000/api/v1/partners/x/events"
    );
  });

  it("QQ 反向 WS 换成 ws(s) 协议", () => {
    expect(entrypointUrl("/api/v1/partners/x/channels/qq/ws", "https://example.com")).toBe(
      "wss://example.com/api/v1/partners/x/channels/qq/ws"
    );
  });

  it("空地址给空串", () => {
    expect(entrypointUrl("", "http://localhost:3000")).toBe("");
  });
});

describe("channelModeKey", () => {
  it("已知方式映射到文案键，未知方式原样返回", () => {
    expect(channelModeKey("webhook")).toBe("partners.modeWebhook");
    expect(channelModeKey("qr")).toBe("partners.modeQr");
    expect(channelModeKey("carrier_pigeon")).toBe("carrier_pigeon");
  });
});

describe("conversationParts", () => {
  it("拆出私聊 / 群聊 / 其它会话键", () => {
    expect(conversationParts("private:wxid_1")).toEqual({ kind: "private", id: "wxid_1" });
    expect(conversationParts("group:g1:topic")).toEqual({ kind: "group", id: "g1:topic" });
    expect(conversationParts("oc_chat")).toEqual({ kind: "other", id: "oc_chat" });
    expect(conversationParts(null)).toEqual({ kind: "other", id: "" });
  });

  it("没有 id 的前缀不算私聊/群聊", () => {
    expect(conversationParts("private:")).toEqual({ kind: "other", id: "private:" });
  });
});

describe("微信登录状态", () => {
  it("扫码中的状态继续轮询，终态和 idle 停", () => {
    for (const status of ["wait", "scaned", "need_verifycode"]) {
      expect(isWeixinPolling(status)).toBe(true);
    }
    for (const status of ["idle", "confirmed", "expired", "error", "verify_code_blocked"]) {
      expect(isWeixinPolling(status)).toBe(false);
    }
  });

  it("已登录优先，其次看登录过期和具体扫码状态", () => {
    expect(weixinStatusKey(weixin("confirmed", { loggedIn: true }))).toBe(
      "partners.weixin.connected"
    );
    expect(weixinStatusKey(weixin("expired", { outer: "expired" }))).toBe(
      "partners.weixin.expiredStatus"
    );
    expect(weixinStatusKey(weixin("need_verifycode"))).toBe("partners.weixin.needVerify");
    expect(weixinStatusKey(weixin("binded_redirect"))).toBe("partners.weixin.binded");
    expect(weixinStatusKey(weixin("idle"))).toBe("partners.weixin.loggedOut");
    expect(weixinStatusKey(null)).toBe("partners.weixin.loggedOut");
  });
});

describe("kbDocPayload", () => {
  it("只留当前挂载的库，空列表丢掉（空 = 整库）", () => {
    expect(
      kbDocPayload(["kb-1", "kb-2"], {
        "kb-1": ["doc-a", "doc-b"],
        "kb-2": [],
        "kb-gone": ["doc-x"],
      })
    ).toEqual({ "kb-1": ["doc-a", "doc-b"] });
    expect(kbDocPayload([], { "kb-1": ["doc-a"] })).toEqual({});
  });
});

describe("channelConfigured", () => {
  it("启用或存过密钥都算配置过", () => {
    expect(channelConfigured(undefined)).toBe(false);
    expect(
      channelConfigured(view({}, { app_secret: { set: false, masked: null, pending: false } }))
    ).toBe(true); // enabled: true
    expect(
      channelConfigured({
        ...view({}, { app_secret: { set: true, masked: "sk-****", pending: false } }),
        enabled: false,
      })
    ).toBe(true);
    expect(channelConfigured({ ...view(), enabled: false })).toBe(false);
  });
});
