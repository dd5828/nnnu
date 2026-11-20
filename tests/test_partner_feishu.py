"""飞书渠道（§7.11 P13）：webhook 解析、token 校验、卡片出站。"""

import asyncio
import json

import httpx
import pytest

from nnnu.services.partners.channels.feishu import (
    FeishuAdapter,
    FeishuWebhookError,
    _chunks,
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
        name="飞书助教",
        channels={
            "feishu": ChannelConfigInput(
                enabled=True,
                config={
                    "app_id": "cli_1",
                    "app_secret": "secret-123456",
                    "verification_token": "verify-123",
                },
            )
        },
    )


def _event(token="verify-123", text="你好 @_user_1", chat_type="p2p"):
    return {
        "schema": "2.0",
        "header": {"event_type": "im.message.receive_v1", "token": token},
        "event": {
            "sender": {
                "sender_type": "user",
                "sender_id": {"open_id": "ou_sender"},
            },
            "message": {
                "message_id": "om_1",
                "chat_id": "oc_chat",
                "chat_type": chat_type,
                "message_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False),
                "mentions": [{"key": "@_user_1", "name": "助教"}],
            },
        },
    }


def test_parse_message_strips_mentions(service, partner):
    adapter = FeishuAdapter(runtime=FakeRuntime(), partners=service)
    inbound = adapter.parse_message(partner, _event())
    assert inbound is not None
    assert inbound.partner_id == partner.id
    assert inbound.channel == "feishu"
    assert inbound.conversation == "oc_chat"
    assert inbound.sender_id == "ou_sender"
    assert inbound.text == "你好"
    assert inbound.message_id == "om_1"
    assert inbound.is_group is False
    assert inbound.mentioned is True


def test_parse_message_ignores_bot_and_other_events(service, partner):
    adapter = FeishuAdapter(runtime=FakeRuntime(), partners=service)
    body = _event()
    body["event"]["sender"]["sender_type"] = "app"
    assert adapter.parse_message(partner, body) is None

    body = _event()
    body["header"]["event_type"] = "im.chat.updated_v1"
    assert adapter.parse_message(partner, body) is None


async def test_webhook_challenge_and_token(service, partner):
    adapter = FeishuAdapter(runtime=FakeRuntime(), partners=service)
    challenge = await adapter.handle_webhook(
        partner.id, {"challenge": "abc", "token": "verify-123"}
    )
    assert challenge == {"challenge": "abc"}

    with pytest.raises(FeishuWebhookError) as exc:
        await adapter.handle_webhook(
            partner.id,
            {"challenge": "abc", "token": "wrong", "header": {"token": "wrong"}},
        )
    assert exc.value.status == 403


async def test_webhook_rejects_encrypted_events(service, partner):
    adapter = FeishuAdapter(runtime=FakeRuntime(), partners=service)
    with pytest.raises(FeishuWebhookError, match="Encrypt Key"):
        await adapter.handle_webhook(
            partner.id, {"encrypt": "xxx", "header": {"token": "verify-123"}}
        )


async def test_webhook_dispatches_in_background(service, partner):
    runtime = FakeRuntime()
    adapter = FeishuAdapter(runtime=runtime, partners=service)
    response = await adapter.handle_webhook(partner.id, _event())
    assert response == {"code": 0}
    for _ in range(10):
        if runtime.received:
            break
        await asyncio.sleep(0.01)
    assert runtime.received[0].text == "你好"
    await adapter.close()


async def test_send_card_uses_tenant_token(service, partner):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/auth/v3/tenant_access_token/internal"):
            return httpx.Response(
                200, json={"code": 0, "tenant_access_token": "t-1", "expire": 7200}
            )
        return httpx.Response(200, json={"code": 0, "data": {"message_id": "om_reply"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = FeishuAdapter(runtime=FakeRuntime(), partners=service, client=client)
    await adapter.send(
        partner,
        OutboundMessage(channel="feishu", conversation="oc_chat", text="**你好**"),
    )

    assert len(requests) == 2
    token_request = requests[0]
    assert json.loads(token_request.content)["app_id"] == "cli_1"
    send_request = requests[1]
    assert send_request.headers["Authorization"] == "Bearer t-1"
    assert send_request.url.params["receive_id_type"] == "chat_id"
    payload = json.loads(send_request.content)
    assert payload["receive_id"] == "oc_chat"
    assert payload["msg_type"] == "interactive"
    card = json.loads(payload["content"])
    assert card["elements"][0]["text"]["content"] == "**你好**"
    await client.aclose()


def test_long_reply_is_split_into_cards():
    text = "\n".join(["一段内容"] * 2000)
    chunks = _chunks(text, 100)
    assert len(chunks) > 1
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")
