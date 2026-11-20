"""会话与消息模型（§6.8 / §8.2 表结构）。"""

import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from nnnu.core.ids import new_id

MessageRole = Literal["user", "assistant", "tool", "system"]


class Session(BaseModel):
    id: str
    title: str = ""
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    capability: str = "chat"
    model: str | None = None
    persona: str | None = None
    persona_description: str | None = None  # 自定义 persona（§7.1）的行为描述
    kb_ids: list[str] = Field(default_factory=list)
    tool_overrides: dict[str, Any] = Field(default_factory=dict)
    language: str = "zh"
    # 会话粘性选中的子代理连接（§7.12，v16 加）：agents/connections.json 里的 ag-…，
    # None = 没选（工具层此时按「只有一个连接就自动选」兜底）
    agent_connection: str | None = None
    # 归属伴侣（§7.11 P13，v18 加）：pt-…；None = 网页主线会话（侧栏只看这些）
    partner_id: str | None = None
    # 渠道内的会话键（Feishu chat_id / 微信 peer / QQ 群号或私聊 id）：
    # 同一伴侣在不同群里的对话各算一条会话，互不串台
    partner_conversation: str | None = None
    # 这条会话来自哪个渠道（feishu / weixin / qq；v19 加）：网页端代回复按它
    # 选适配器。飞书的会话键就是 chat_id，不带渠道前缀，只能单独存
    partner_channel: str | None = None

    @classmethod
    def new(cls, **kwargs) -> "Session":
        return cls(id=new_id("sess"), **kwargs)


class Message(BaseModel):
    id: str
    session_id: str
    role: MessageRole
    content: str = ""
    thinking: str | None = None
    tool_calls: list[dict] = Field(default_factory=list)
    citations: list[dict] = Field(default_factory=list)
    cost: dict | None = None
    # 消息级元数据（v12 加）：现用途是 user 消息的引用快照 {"refs": [...]}，
    # 刷新后引用 chip 还原、regenerate 重解析都读它；空 dict 落库为 NULL
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)

    @classmethod
    def new(cls, *, session_id: str, role: MessageRole, **kwargs) -> "Message":
        return cls(id=new_id("msg"), session_id=session_id, role=role, **kwargs)
