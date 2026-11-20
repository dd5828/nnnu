"""QQ 渠道（§7.11 P13）：OneBot 事件解析、Markdown 降级、反向 WS 收发。"""

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nnnu.api.routers import partners as partners_router
from nnnu.services.partners.channels.qq import (
    QQ_TEXT_LIMIT,
    QQAdapter,
    QQError,
    _chunks,
    inbound_from_event,
    to_plain,
)
from nnnu.services.partners.runtime import OutboundMessage
from nnnu.services.partners.service import PartnerService
from nnnu.services.partners.spec import ChannelConfigInput


class FakeRuntime:
    def __init__(self):
        self.received = []

    async def handle_inbound(self, inbound):
        self.received.append(inbound)


@pytest.fixture
def service(tmp_home):
    return PartnerService()


@pytest.fixture
async def partner(service):
    return await service.create(
        name="QQ 助教",
        channels={"qq": ChannelConfigInput(enabled=True, config={"access_token": "qq-token-123"})},
    )


def _event(**overrides):
    event = {
        "post_type": "message",
        "message_type": "private",
        "self_id": 10000,
        "user_id": 200,
        "message_id": 42,
        "message": [{"type": "text", "data": {"text": "你好"}}],
        "sender": {"nickname": "小明"},
    }
    event.update(overrides)
    return event


def test_private_message_becomes_inbound():
    inbound = inbound_from_event("pt-12345678", _event())
    assert inbound is not None
    assert inbound.partner_id == "pt-12345678"
    assert inbound.channel == "qq"
    assert inbound.conversation == "private:200"
    assert inbound.sender_id == "200"
    assert inbound.sender_name == "小明"
    assert inbound.text == "你好"
    assert inbound.message_id == "42"
    assert inbound.is_group is False
    assert inbound.mentioned is True  # 私聊天然是找机器人


def test_group_message_only_mentioned_when_at_or_reply():
    plain = inbound_from_event(
        "pt-12345678",
        _event(message_type="group", group_id=999, group_name="学习群"),
    )
    assert plain is not None
    assert plain.conversation == "group:999"
    assert plain.conversation_name == "学习群"
    assert plain.is_group is True
    assert plain.mentioned is False

    at_bot = _event(
        message_type="group",
        group_id=999,
        message=[
            {"type": "at", "data": {"qq": "10000", "name": "助教"}},
            {"type": "text", "data": {"text": " 这题怎么做"}},
        ],
    )
    inbound = inbound_from_event("pt-12345678", at_bot)
    assert inbound is not None
    assert inbound.mentioned is True
    assert inbound.text == "@助教 这题怎么做"

    at_other = _event(
        message_type="group",
        group_id=999,
        message=[{"type": "at", "data": {"qq": "300", "name": "同学"}}],
    )
    inbound = inbound_from_event("pt-12345678", at_other)
    assert inbound is not None
    assert inbound.mentioned is False

    reply_bot = _event(
        message_type="group",
        group_id=999,
        message=[{"type": "reply", "data": {"id": "777"}}],
    )
    assert inbound_from_event("pt-12345678", reply_bot, sent_ids={"777"}).mentioned is True
    assert inbound_from_event("pt-12345678", reply_bot, sent_ids={"888"}).mentioned is False


def test_self_and_non_message_events_are_ignored():
    assert inbound_from_event("pt-12345678", _event(user_id=10000)) is None
    assert inbound_from_event("pt-12345678", _event(post_type="meta_event")) is None
    assert inbound_from_event("pt-12345678", _event(message_type="guild")) is None
    assert inbound_from_event("pt-12345678", _event(message_type="group")) is None


def test_string_message_and_media_segments():
    inbound = inbound_from_event(
        "pt-12345678",
        _event(message=" 纯文本 ", message_type="private"),
    )
    assert inbound is not None
    assert inbound.text == "纯文本"

    media = _event(
        message=[
            {"type": "image", "data": {"url": "https://x/y.png", "file_size": "2048"}},
            {"type": "face", "data": {"id": "1"}},
            {"type": "record", "data": {}},
        ]
    )
    inbound = inbound_from_event("pt-12345678", media)
    assert inbound is not None
    assert inbound.text == "[图片][表情][语音，暂不支持转写]"
    assert inbound.attachments[0]["url"] == "https://x/y.png"
    assert inbound.attachments[0]["file_size"] == 2048


def test_markdown_is_degraded_to_plain_text():
    source = "# 标题\n**粗体** 和 `code`\n[链接](https://example.com)\n- 第一项\n> 引用"
    assert to_plain(source) == "标题\n粗体 和 code\n链接（https://example.com）\n· 第一项\n引用"
    # 代码块保留代码内容，只去掉围栏
    assert to_plain("```python\nprint(1)\n```") == "print(1)"


def test_long_reply_is_split():
    text = "\n".join(["一段内容"] * 1000)
    chunks = _chunks(text, 100)
    assert len(chunks) > 1
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")
    assert QQ_TEXT_LIMIT >= 1000


async def test_authenticate_uses_channel_token(service, partner):
    adapter = QQAdapter(runtime=FakeRuntime(), partners=service)
    assert adapter.authenticate(partner.id) == "invalid access token"
    assert adapter.authenticate(partner.id, authorization="Bearer qq-token-123") is None
    assert adapter.authenticate(partner.id, query_token="qq-token-123") is None
    assert adapter.authenticate(partner.id, authorization="Bearer wrong") == "invalid access token"

    open_partner = await service.create(
        name="无 token", channels={"qq": ChannelConfigInput(enabled=True, config={})}
    )
    assert adapter.authenticate(open_partner.id, authorization="anything") is None

    disabled = await service.create(name="没开", channels={"qq": ChannelConfigInput(enabled=False)})
    assert adapter.authenticate(disabled.id) == "qq channel disabled"
    assert adapter.authenticate("pt-deadbeef") == "partner not found"


class FakeWebSocket:
    """假 NapCat 连接：收帧从队列来，action 发出后自动回一条成功响应。"""

    def __init__(self):
        self.incoming: asyncio.Queue[str | None] = asyncio.Queue()
        self.actions = []
        self.closed = False

    async def receive_text(self):
        item = await self.incoming.get()
        if item is None:
            raise RuntimeError("closed")
        return item

    async def send_text(self, data):
        payload = json.loads(data)
        self.actions.append(payload)
        echo = payload.get("echo")
        if echo is not None:
            await self.incoming.put(
                json.dumps(
                    {
                        "echo": echo,
                        "status": "ok",
                        "retcode": 0,
                        "data": {"message_id": 777},
                    }
                )
            )

    async def close(self, code=1000, reason=None):
        self.closed = True
        await self.incoming.put(None)


async def test_serve_dispatches_inbound_and_sends_reply(service, partner):
    runtime = FakeRuntime()
    adapter = QQAdapter(runtime=runtime, partners=service)
    ws = FakeWebSocket()
    serve_task = asyncio.create_task(adapter.serve(partner.id, ws))

    await ws.incoming.put(json.dumps(_event()))
    for _ in range(50):
        if runtime.received:
            break
        await asyncio.sleep(0.01)
    assert runtime.received[0].text == "你好"
    assert adapter.connected(partner.id) is True

    await adapter.send(
        partner,
        OutboundMessage(channel="qq", conversation="private:200", text="**回声**"),
    )
    action = ws.actions[0]
    assert action["action"] == "send_private_msg"
    assert action["params"]["user_id"] == 200
    assert action["params"]["message"][0]["data"]["text"] == "回声"

    await adapter.close()
    await serve_task
    assert adapter.connected(partner.id) is False
    assert ws.closed is True


async def test_send_without_connection_reports_actionable_error(service, partner):
    adapter = QQAdapter(runtime=FakeRuntime(), partners=service)
    with pytest.raises(QQError, match="还没连上"):
        await adapter.send(
            partner,
            OutboundMessage(channel="qq", conversation="private:200", text="hi"),
        )


class StubAdapter:
    def __init__(self, reason=None):
        self.reason = reason
        self.served = []

    def authenticate(self, partner_id, *, authorization="", query_token=""):
        return self.reason

    async def serve(self, partner_id, websocket):
        self.served.append(partner_id)


def test_websocket_route_rejects_bad_token():
    app = FastAPI()
    app.include_router(partners_router.router)
    app.state.qq_adapter = StubAdapter(reason="invalid access token")
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/api/v1/partners/pt-12345678/channels/qq/ws"):
                pass
        assert exc.value.code == 1008


def test_websocket_route_accepts_and_hands_connection_to_adapter():
    app = FastAPI()
    app.include_router(partners_router.router)
    adapter = StubAdapter()
    app.state.qq_adapter = adapter
    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/partners/pt-12345678/channels/qq/ws"):
            pass
    assert adapter.served == ["pt-12345678"]
