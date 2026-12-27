"""Partner 伴侣规格（§7.11 P13）：渠道字段 schema 与持久化模型。

渠道表单是**数据驱动**的：每个渠道声明自己的字段（类型/是否密钥/是否必填/
默认值），`GET /partners/channels/schema` 原样吐给前端自动渲染。新增渠道只改
本文件，不在路由或前端里散落 if/else。

密钥字段（type=secret）永远不进 partner.json：服务层把它们拆到
`data/system/user-secrets/partners-<id>.json`，接口只回掩码摘要。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: 渠道字段类型；secret 走独立存储，string_list 本轮先留给将来的白名单类字段
ChannelFieldType = Literal["string", "secret", "bool", "int", "choice", "string_list"]
#: 渠道接入方式（前端据此决定显示二维码、Webhook 地址还是反向 WS 提示）
ChannelMode = Literal["webhook", "long_connection", "qr", "reverse_ws"]


@dataclass(frozen=True, slots=True)
class ChannelField:
    key: str
    type: ChannelFieldType
    label: str
    label_key: str = ""
    description: str = ""
    required: bool = False
    default: Any = ""
    choices: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ChannelKind:
    id: str
    display_name: str
    mode: ChannelMode
    fields: tuple[ChannelField, ...]
    #: 平台侧要填的回调地址（飞书事件 / NapCat 反向 WS）；空 = 不需要
    entrypoint: str = ""

    @property
    def secret_keys(self) -> tuple[str, ...]:
        return tuple(field.key for field in self.fields if field.type == "secret")

    @property
    def config_keys(self) -> tuple[str, ...]:
        return tuple(field.key for field in self.fields if field.type != "secret")


CHANNEL_KINDS: dict[str, ChannelKind] = {
    "feishu": ChannelKind(
        id="feishu",
        display_name="飞书",
        # 本版本只有 webhook 入站；长连接（lark-oapi）还没接，别在界面上假装能选
        mode="webhook",
        entrypoint="/api/v1/partners/{partner_id}/channels/feishu/events",
        fields=(
            ChannelField(
                "app_id",
                "string",
                "App ID",
                label_key="partners.channels.feishu.appId",
                required=True,
            ),
            ChannelField(
                "app_secret",
                "secret",
                "App Secret",
                label_key="partners.channels.feishu.appSecret",
                required=True,
            ),
            ChannelField(
                "verification_token",
                "secret",
                "Verification Token",
                label_key="partners.channels.feishu.verificationToken",
                description="飞书后台配置了 Verification Token 才需要填，用来校验事件来源",
            ),
            ChannelField(
                "mode",
                "choice",
                "接入方式",
                label_key="partners.channels.feishu.mode",
                default="webhook",
                choices=("webhook",),
                description="本版本只接了 webhook；长连接要另装 lark-oapi（暂未接入）",
            ),
        ),
    ),
    "weixin": ChannelKind(
        id="weixin",
        display_name="微信",
        mode="qr",
        fields=(
            ChannelField(
                "base_url",
                "string",
                "接口地址",
                label_key="partners.channels.weixin.baseUrl",
                default="https://ilinkai.weixin.qq.com",
                description="扫码成功后按服务端返回的 baseurl 自动更新",
            ),
            ChannelField(
                "route_tag",
                "string",
                "路由标签",
                label_key="partners.channels.weixin.routeTag",
                description="服务端要求时再填；一般留空",
            ),
            ChannelField(
                "bot_id",
                "string",
                "机器人账号",
                label_key="partners.channels.weixin.botId",
                description="扫码成功后自动写入",
            ),
            ChannelField(
                "token",
                "secret",
                "登录令牌",
                label_key="partners.channels.weixin.token",
                required=True,
                description="由扫码登录写入；退出登录时清除",
            ),
        ),
    ),
    "qq": ChannelKind(
        id="qq",
        display_name="QQ（NapCat）",
        mode="reverse_ws",
        entrypoint="/api/v1/partners/{partner_id}/channels/qq/ws",
        fields=(
            ChannelField(
                "access_token",
                "secret",
                "访问令牌",
                label_key="partners.channels.qq.accessToken",
                description="NapCat 反向 WebSocket 配置里的 token；没配可留空",
            ),
            ChannelField(
                "group_policy",
                "choice",
                "群聊策略",
                label_key="partners.channels.qq.groupPolicy",
                default="mention",
                choices=("mention", "open"),
                description="mention = 只回 @ 与回复；open = 每条都回",
            ),
        ),
    ),
}

CHANNEL_IDS: tuple[str, ...] = tuple(CHANNEL_KINDS)


class PartnerChannel(BaseModel):
    """一个伴侣绑定的某个渠道（非密钥配置落 partner.json）。"""

    model_config = ConfigDict(extra="forbid")

    kind: str
    enabled: bool = False
    config: dict[str, Any] = Field(default_factory=dict)


class ChannelConfigInput(BaseModel):
    """渠道保存请求体：config 里可以带密钥字段，服务层负责拆去密钥文件。

    密钥与普通配置共用一个表单字典，前端不用知道哪些字段要单独提交；
    读回时密钥只给掩码摘要（`secrets`），明文永远不回显。
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    config: dict[str, Any] = Field(default_factory=dict)


class Partner(BaseModel):
    """伴侣配置（磁盘为准：data/partners/<id>/partner.json）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    model: str | None = None
    kb_ids: list[str] = Field(default_factory=list)
    #: 按库收窄文档范围：kb_id → 允许检索的 doc_id 列表；缺省或空列表 = 整个库
    kb_doc_ids: dict[str, list[str]] = Field(default_factory=dict)
    skill_names: list[str] = Field(default_factory=list)
    notebook_ids: list[str] = Field(default_factory=list)
    #: 允许给这个伴侣发消息的渠道用户 id；空列表 = 谁都能聊
    allowlist: list[str] = Field(default_factory=list)
    #: 空名单时把第一个来消息的人自动加进 allowlist（之后只认名单；默认关）
    allow_first_sender: bool = False
    tools_enabled: list[str] = Field(default_factory=list)
    tools_disabled: list[str] = Field(default_factory=list)
    channels: dict[str, PartnerChannel] = Field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0

    def channel(self, kind: str) -> PartnerChannel | None:
        return self.channels.get(kind)
