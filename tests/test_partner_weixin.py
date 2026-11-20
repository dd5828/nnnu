"""微信渠道（§7.11 P13）：iLink 扫码登录、私聊解析、长轮询、context_token 回复。"""

import asyncio
import base64
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nnnu.api.routers import partners as partners_router
from nnnu.services.partners.channels import weixin
from nnnu.services.partners.channels.weixin import (
    WeixinAdapter,
    WeixinError,
    WeixinLoginRequired,
    inbound_from_weixin,
)
from nnnu.services.partners.runtime import OutboundMessage
from nnnu.services.partners.service import PartnerService
from nnnu.services.partners.spec import ChannelConfigInput
from nnnu.services.secrets.store import get_secrets_store


class FakeRuntime:
    def __init__(self):
        self.received = []

    async def handle_inbound(self, inbound):
        self.received.append(inbound)


@pytest.fixture
def service(tmp_home):
    return PartnerService()


@pytest.fixture
async def logged_in_partner(service):
    return await service.create(
        name="微信助教",
        channels={
            "weixin": ChannelConfigInput(
                enabled=True,
                config={"base_url": "https://ilink.test", "bot_id": "bot-1", "token": "tok-1"},
            )
        },
    )


@pytest.fixture
async def qr_partner(service):
    """扫码阶段还没登录：渠道可以停用，但要有接口地址。"""
    return await service.create(
        name="待扫码",
        channels={
            "weixin": ChannelConfigInput(enabled=False, config={"base_url": "https://ilink.test"})
        },
    )


def _message(**overrides):
    message = {
        "message_id": "msg-1",
        "from_user_id": "wx-user-1",
        "to_user_id": "bot-1",
        "message_type": 1,
        "context_token": "ctx-1",
        "item_list": [{"type": 1, "text_item": {"text": "你好"}}],
    }
    message.update(overrides)
    return message


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_private_text_message_becomes_inbound():
    inbound = inbound_from_weixin("pt-12345678", _message(), own_id="bot-1")
    assert inbound is not None
    assert inbound.partner_id == "pt-12345678"
    assert inbound.channel == "weixin"
    assert inbound.conversation == "private:wx-user-1"
    assert inbound.sender_id == "wx-user-1"
    assert inbound.text == "你好"
    assert inbound.message_id == "msg-1"
    assert inbound.is_group is False
    assert inbound.mentioned is True


def test_group_bot_and_empty_messages_are_ignored():
    assert inbound_from_weixin("pt-12345678", _message(room_id="room-1"), own_id="bot-1") is None
    assert inbound_from_weixin("pt-12345678", _message(message_type=2), own_id="bot-1") is None
    assert (
        inbound_from_weixin("pt-12345678", _message(from_user_id="bot-1"), own_id="bot-1") is None
    )
    assert (
        inbound_from_weixin("pt-12345678", _message(to_user_id="someone-else"), own_id="bot-1")
        is None
    )
    assert inbound_from_weixin("pt-12345678", _message(item_list=[]), own_id="bot-1") is None


def test_voice_image_file_and_reply_are_rendered_as_text():
    message = _message(
        item_list=[
            {
                "type": 1,
                "text_item": {"text": "这个怎么做"},
                "ref_msg": {"title": "上一题"},
            },
            {"type": 3, "voice_item": {"text": "语音转出来的字"}},
            {"type": 2, "image_item": {}},
            {"type": 4, "file_item": {"file_name": "讲义.pdf"}},
            {"type": 5, "video_item": {}},
        ]
    )
    inbound = inbound_from_weixin("pt-12345678", message, own_id="bot-1")
    assert inbound is not None
    assert inbound.text == (
        "[引用：上一题]\n这个怎么做\n语音转出来的字\n[图片]\n[文件：讲义.pdf]\n[视频]"
    )
    assert inbound.attachments == [{"type": "image"}]


async def test_start_login_gets_qr_and_draws_svg(service, qr_partner):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "qrcode": "qr-token-1",
                "qrcode_img_content": "https://weixin.qq.com/x/abc",
            },
        )

    client = _client(handler)
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service, client=client)
    view = await adapter.start_login(qr_partner.id)

    assert view["status"] == "wait"
    assert view["qrcode"] == "qr-token-1"
    assert view["qr_url"] == "https://weixin.qq.com/x/abc"
    assert view["qr_image"].startswith("data:image/svg+xml;base64,")
    request = requests[0]
    assert request.url.path == "/ilink/bot/get_bot_qrcode"
    assert request.url.params["bot_type"] == "3"
    assert request.headers["AuthorizationType"] == "ilink_bot_token"
    assert request.headers["iLink-App-Id"] == "bot"
    # X-WECHAT-UIN 是 base64(随机 uint32)，服务端按这个格式校验
    assert int(base64.b64decode(request.headers["X-WECHAT-UIN"]).decode()) >= 0

    await adapter.close()
    await client.aclose()


async def test_poll_login_redirect_verify_and_confirm(service, qr_partner, monkeypatch):
    started = []
    responses = [
        {"status": "scaned_but_redirect", "redirect_host": "redirect.test"},
        {"status": "need_verifycode"},
        {
            "status": "confirmed",
            "bot_token": "tok-2",
            "ilink_bot_id": "bot-2",
            "baseurl": "https://ilink2.test",
        },
    ]
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("get_bot_qrcode"):
            return httpx.Response(200, json={"qrcode": "qr-token-2"})
        return httpx.Response(200, json=responses.pop(0))

    client = _client(handler)
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service, client=client)
    monkeypatch.setattr(adapter, "_start_poller", lambda partner_id: started.append(partner_id))

    await adapter.start_login(qr_partner.id)

    redirect = await adapter.poll_login(qr_partner.id)
    assert redirect["status"] == "scaned"
    assert requests[-1].url.host == "ilink.test"

    verify = await adapter.poll_login(qr_partner.id)
    assert verify["status"] == "need_verifycode"
    assert verify["verify_needed"] is True
    assert requests[-1].url.host == "redirect.test"

    confirmed = await adapter.poll_login(qr_partner.id, "123456")
    assert confirmed["status"] == "confirmed"
    assert requests[-1].url.params["verify_code"] == "123456"

    partner = service.get(qr_partner.id)
    channel = partner.channel("weixin")
    assert channel is not None
    assert channel.enabled is True
    assert channel.config["bot_id"] == "bot-2"
    assert channel.config["base_url"] == "https://ilink2.test"
    assert get_secrets_store().get(f"partners-{qr_partner.id}", "weixin.token") == "tok-2"
    assert started == [qr_partner.id]

    await adapter.close()
    await client.aclose()


async def test_poll_login_requires_started_qr(service, qr_partner):
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service)
    with pytest.raises(WeixinLoginRequired, match="先获取二维码"):
        await adapter.poll_login(qr_partner.id)


async def test_status_and_logout_clear_token(service, logged_in_partner, monkeypatch):
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service)
    monkeypatch.setattr(adapter, "_start_poller", lambda partner_id: None)

    status = await adapter.status(logged_in_partner.id)
    assert status["enabled"] is True
    assert status["logged_in"] is True
    assert status["status"] == "connected"
    assert status["bot_id"] == "bot-1"

    after = await adapter.logout(logged_in_partner.id)
    assert after["logged_in"] is False
    assert after["enabled"] is False
    assert after["status"] == "logged_out"
    channel = service.get(logged_in_partner.id).channel("weixin")
    assert channel is not None
    assert channel.enabled is False
    assert channel.config["bot_id"] == ""
    assert get_secrets_store().get(f"partners-{logged_in_partner.id}", "weixin.token") is None


async def test_start_restores_pollers_only_for_logged_in_partners(service, monkeypatch):
    enabled = await service.create(
        name="已登录",
        channels={
            "weixin": ChannelConfigInput(enabled=True, config={"bot_id": "bot-1", "token": "tok-1"})
        },
    )
    await service.create(
        name="没登录",
        channels={"weixin": ChannelConfigInput(enabled=False)},
    )
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service)
    started = []
    monkeypatch.setattr(adapter, "_start_poller", lambda partner_id: started.append(partner_id))
    adapter.start()
    assert started == [enabled.id]


async def test_sync_channel_starts_and_stops_poller(service, logged_in_partner, monkeypatch):
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service)
    started: list[str] = []
    stopped: list[str] = []
    monkeypatch.setattr(adapter, "_start_poller", lambda partner_id: started.append(partner_id))

    async def stop(partner_id: str) -> None:
        stopped.append(partner_id)

    monkeypatch.setattr(adapter, "_stop_poller", stop)

    await adapter.sync_channel(logged_in_partner.id)
    assert started == [logged_in_partner.id]

    # 手动停用：长轮询要立刻停，令牌留着（重新启用不用再扫码）
    await service.update(
        logged_in_partner.id,
        channels={"weixin": ChannelConfigInput(enabled=False, config={})},
    )
    await adapter.sync_channel(logged_in_partner.id)
    assert stopped == [logged_in_partner.id]

    await service.update(
        logged_in_partner.id,
        channels={"weixin": ChannelConfigInput(enabled=True, config={})},
    )
    await adapter.sync_channel(logged_in_partner.id)
    assert started == [logged_in_partner.id, logged_in_partner.id]

    # 伴侣删了：再对账就是停轮询
    await service.delete(logged_in_partner.id)
    await adapter.sync_channel(logged_in_partner.id)
    assert stopped[-1] == logged_in_partner.id


async def test_send_uses_context_token_and_degrades_markdown(
    service, logged_in_partner, monkeypatch
):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"ret": 0})

    client = _client(handler)
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service, client=client)
    monkeypatch.setattr(weixin, "CHUNK_DELAY", 0)
    adapter._remember_context(logged_in_partner.id, "wx-user-1", "ctx-1")

    await adapter.send(
        logged_in_partner,
        OutboundMessage(
            channel="weixin",
            conversation="private:wx-user-1",
            text="**收到**\n" + "内容" * 700,
        ),
    )

    assert len(bodies) == 2
    first = bodies[0]["msg"]
    assert first["to_user_id"] == "wx-user-1"
    assert first["context_token"] == "ctx-1"
    assert first["item_list"][0]["text_item"]["text"].startswith("收到")
    assert "**" not in first["item_list"][0]["text_item"]["text"]
    assert bodies[0]["base_info"]["channel_version"]
    assert all(len(body["msg"]["item_list"][0]["text_item"]["text"]) <= 1000 for body in bodies)

    await adapter.close()
    await client.aclose()


async def test_send_without_login_or_context(service, qr_partner):
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service)
    with pytest.raises(WeixinError, match="没有启用"):
        await adapter.send(
            qr_partner,
            OutboundMessage(channel="weixin", conversation="private:wx-user-1", text="hi"),
        )


async def test_send_marks_expired_when_ilink_reports_minus_14(service, logged_in_partner):
    def handler(request):
        return httpx.Response(200, json={"ret": -14, "errmsg": "session timeout"})

    client = _client(handler)
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service, client=client)
    with pytest.raises(WeixinError, match="重新扫码"):
        await adapter.send(
            logged_in_partner,
            OutboundMessage(channel="weixin", conversation="private:wx-user-1", text="hi"),
        )
    status = await adapter.status(logged_in_partner.id)
    assert status["logged_in"] is False
    assert status["status"] == "expired"
    assert "重新扫码" in status["last_error"]

    await adapter.close()
    await client.aclose()


async def test_updates_persist_context_and_dedupe(service, logged_in_partner):
    runtime = FakeRuntime()
    adapter = WeixinAdapter(runtime=runtime, partners=service)
    data = {"msgs": [_message()]}

    await adapter._process_updates(logged_in_partner.id, data)
    await adapter._process_updates(logged_in_partner.id, data)
    for _ in range(50):
        if runtime.received:
            break
        await asyncio.sleep(0.01)

    assert len(runtime.received) == 1
    assert runtime.received[0].text == "你好"
    contexts_file = adapter._contexts_file(logged_in_partner.id)
    assert json.loads(contexts_file.read_text(encoding="utf-8")) == {
        "contexts": {"wx-user-1": "ctx-1"}
    }


async def test_cursor_is_persisted_and_reloaded(service, logged_in_partner):
    adapter = WeixinAdapter(runtime=FakeRuntime(), partners=service)
    adapter._save_cursor(logged_in_partner.id, "cursor-1")
    adapter._cursors.pop(logged_in_partner.id)
    assert adapter._cursor(logged_in_partner.id) == "cursor-1"
    cursor_file = adapter._cursor_file(logged_in_partner.id)
    assert json.loads(cursor_file.read_text(encoding="utf-8"))["get_updates_buf"] == "cursor-1"


class StubWeixinAdapter:
    def __init__(self):
        self.verify_code = None
        self.calls = []

    async def start_login(self, partner_id):
        self.calls.append(("start", partner_id))
        return {"status": "wait", "qrcode": "qr-1"}

    async def poll_login(self, partner_id, verify_code=""):
        self.verify_code = verify_code
        self.calls.append(("poll", partner_id))
        return {"status": "need_verifycode", "verify_needed": True}

    async def logout(self, partner_id):
        self.calls.append(("logout", partner_id))
        return {"status": "logged_out"}

    async def status(self, partner_id):
        self.calls.append(("status", partner_id))
        return {"status": "connected"}


def test_weixin_routes_forward_login_actions():
    app = FastAPI()
    app.include_router(partners_router.router)
    adapter = StubWeixinAdapter()
    app.state.weixin_adapter = adapter
    with TestClient(app) as client:
        started = client.post("/api/v1/partners/pt-12345678/channels/weixin/qr")
        assert started.status_code == 200
        assert started.json()["login"]["status"] == "wait"

        polled = client.get(
            "/api/v1/partners/pt-12345678/channels/weixin/qr", params={"verify_code": "123456"}
        )
        assert polled.json()["login"]["verify_needed"] is True
        assert adapter.verify_code == "123456"

        assert (
            client.get("/api/v1/partners/pt-12345678/channels/weixin/status").json()["status"][
                "status"
            ]
            == "connected"
        )
        assert (
            client.delete("/api/v1/partners/pt-12345678/channels/weixin/session").json()["status"][
                "status"
            ]
            == "logged_out"
        )
    assert [call[0] for call in adapter.calls] == ["start", "poll", "status", "logout"]


def test_weixin_route_maps_missing_login_to_400():
    class NeedsLogin(StubWeixinAdapter):
        async def poll_login(self, partner_id, verify_code=""):
            raise WeixinLoginRequired("还没有开始扫码登录，请先获取二维码")

    app = FastAPI()
    app.include_router(partners_router.router)
    app.state.weixin_adapter = NeedsLogin()
    with TestClient(app) as client:
        response = client.get("/api/v1/partners/pt-12345678/channels/weixin/qr")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "weixin_login_required"
