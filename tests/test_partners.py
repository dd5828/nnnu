"""Partner 伴侣（§7.11 P13 刀一）：配置布局、渠道校验、密钥掩码、会话隔离。"""

import asyncio
import json
import sqlite3

import pytest
from httpx import ASGITransport, AsyncClient

from nnnu.capabilities.chat.personas import CUSTOM_PERSONA
from nnnu.runtime.turn_runtime import TurnRuntimeManager
from nnnu.services.memory import paths as memory_paths
from nnnu.services.partners.runtime import (
    InboundMessage,
    PartnerReplyFailed,
    PartnerReplyRejected,
    PartnerRuntime,
)
from nnnu.services.partners.service import (
    PartnerInvalid,
    PartnerNotFound,
    PartnerService,
)
from nnnu.services.partners.spec import CHANNEL_KINDS, ChannelConfigInput
from nnnu.services.sessions.db import Database
from nnnu.services.sessions.models import Message
from nnnu.services.sessions.schema import db_path, migrate
from nnnu.services.sessions.service import SessionManager


@pytest.fixture
def service(tmp_home):
    return PartnerService()


@pytest.fixture
async def manager(tmp_home):
    data_root = tmp_home / "data"
    migrate(data_root)
    db = Database(db_path(data_root))
    await db.connect()
    try:
        yield SessionManager(db)
    finally:
        await db.close()


@pytest.fixture
async def hub(tmp_home):
    """整只应用 + 测试客户端：代回复要能换掉真实渠道适配器。"""
    from nnnu.api.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c, app


def _secrets_path(tmp_home, partner_id):
    return tmp_home / "data" / "system" / "user-secrets" / f"partners-{partner_id}.json"


class EchoOrchestrator:
    """替身编排器：不回模型，只把用户消息原样回声成 DONE。"""

    def __init__(self):
        self.contexts = []

    async def handle(self, ctx, bus):
        self.contexts.append(ctx)
        await bus.emit_done(response=f"回声：{ctx.message.content}", status="completed")


class RecordingAdapter:
    """记录型出站适配器：测试里当飞书/QQ 用，发出去的消息都留在这里。"""

    def __init__(self, kind="feishu"):
        self.kind = kind
        self.sent = []  # [(partner, OutboundMessage)]

    async def send(self, partner, message):
        self.sent.append((partner, message))


def _dispatcher(service, manager, adapter, orchestrator=None):
    runtime = TurnRuntimeManager(
        sessions=manager,
        costs=None,
        orchestrator=orchestrator or EchoOrchestrator(),
    )
    return PartnerRuntime(
        runtime=runtime,
        sessions=manager,
        partners=service,
        adapters={adapter.kind: adapter},
    )


# ---- 布局与 SOUL ----


async def test_create_writes_partner_layout(service, tmp_home):
    partner = await service.create(name="小助教")

    root = tmp_home / "data" / "partners" / partner.id
    assert (root / "partner.json").is_file()
    assert (root / "SOUL.md").is_file()
    assert (root / "workspace").is_dir()
    assert partner.id.startswith("pt-")
    assert service.get(partner.id).name == "小助教"
    assert [item.id for item in service.list()] == [partner.id]
    # 默认人格带名字，用户可以直接聊，也可以随时改
    assert "小助教" in (root / "SOUL.md").read_text(encoding="utf-8")


async def test_soul_can_be_customized(service):
    partner = await service.create(name="A", soul="# 我的人格\n")
    assert service.get_soul(partner.id) == "# 我的人格\n"

    await service.update(partner.id, soul="# 新人格\n")
    assert service.get_soul(partner.id) == "# 新人格\n"


async def test_update_patch_and_channel_merge(service):
    partner = await service.create(
        name="A",
        kb_ids=["kb-1"],
        channels={"qq": ChannelConfigInput(config={"group_policy": "open"})},
    )
    updated = await service.update(
        partner.id, patch={"name": "B", "kb_ids": ["kb-2"], "model": "m1"}
    )
    assert updated.name == "B"
    assert updated.kb_ids == ["kb-2"]
    assert updated.model == "m1"

    # 只改微信，QQ 的配置不能被冲掉
    updated = await service.update(
        partner.id, channels={"weixin": ChannelConfigInput(config={"route_tag": "r1"})}
    )
    assert updated.channels["qq"].config["group_policy"] == "open"
    assert updated.channels["weixin"].config["route_tag"] == "r1"

    removed = await service.update(partner.id, channels={"qq": None})
    assert "qq" not in removed.channels


async def test_workspaces_are_isolated(service, tmp_home):
    first = await service.create(name="甲")
    second = await service.create(name="乙")
    assert service.workspace_dir(first.id) != service.workspace_dir(second.id)
    assert service.workspace_dir(first.id).parent.parent == tmp_home / "data" / "partners"


def test_invalid_partner_id_is_not_a_path(service):
    for bad in ("../etc/passwd", "pt-nope", "", "pt-1234567"):
        with pytest.raises(PartnerNotFound):
            service.get(bad)
        with pytest.raises(PartnerNotFound):
            service.workspace_dir(bad)


# ---- 渠道与密钥 ----


async def test_channel_secret_never_lands_in_partner_json(service, tmp_home):
    partner = await service.create(
        name="飞书助教",
        channels={
            "feishu": ChannelConfigInput(
                config={
                    "app_id": "cli_1",
                    "app_secret": "plain-secret-xyz",
                    "verification_token": "verify-token",
                }
            )
        },
    )
    raw = (tmp_home / "data" / "partners" / partner.id / "partner.json").read_text(encoding="utf-8")
    assert "plain-secret-xyz" not in raw
    assert "verify-token" not in raw
    assert json.loads(raw)["channels"]["feishu"]["config"]["app_id"] == "cli_1"

    stored = json.loads(_secrets_path(tmp_home, partner.id).read_text(encoding="utf-8"))
    assert stored["keys"]["feishu.app_secret"] == "plain-secret-xyz"
    assert stored["keys"]["feishu.verification_token"] == "verify-token"

    view = service.view(partner)
    feishu = next(item for item in view["channels"] if item["kind"] == "feishu")
    assert feishu["secrets"]["app_secret"]["set"] is True
    assert feishu["secrets"]["app_secret"]["masked"]
    assert feishu["entrypoint"] == f"/api/v1/partners/{partner.id}/channels/feishu/events"
    assert "plain-secret-xyz" not in json.dumps(view)


async def test_masked_secret_roundtrip_keeps_existing_value(service, tmp_home):
    partner = await service.create(
        name="飞书助教",
        channels={"feishu": ChannelConfigInput(config={"app_secret": "super-secret-123456"})},
    )
    view = service.view(partner)
    feishu = next(item for item in view["channels"] if item["kind"] == "feishu")
    masked = feishu["secrets"]["app_secret"]["masked"]
    assert masked and masked != "super-secret-123456"

    # 前端把掩码原样回传：不是要改密钥，不能把真密钥写成掩码
    await service.update(
        partner.id,
        channels={"feishu": ChannelConfigInput(config={"app_secret": masked})},
    )
    stored = json.loads(_secrets_path(tmp_home, partner.id).read_text(encoding="utf-8"))
    assert stored["keys"]["feishu.app_secret"] == "super-secret-123456"


async def test_enabled_channel_requires_its_secret(service):
    with pytest.raises(PartnerInvalid, match="app_secret"):
        await service.create(
            name="飞书助教",
            channels={"feishu": ChannelConfigInput(enabled=True, config={"app_id": "cli_1"})},
        )


async def test_disabled_channel_may_be_incomplete(service):
    partner = await service.create(
        name="草稿",
        channels={"feishu": ChannelConfigInput(enabled=False, config={"app_id": "cli_1"})},
    )
    assert partner.channels["feishu"].enabled is False
    assert partner.channels["feishu"].config["app_id"] == "cli_1"


async def test_channel_validation_rejects_unknown_and_bad_values(service):
    with pytest.raises(PartnerInvalid, match="不认识的渠道"):
        await service.create(name="x", channels={"telegram": ChannelConfigInput()})
    with pytest.raises(PartnerInvalid, match="不认识的字段"):
        await service.create(name="x", channels={"qq": ChannelConfigInput(config={"oops": 1})})
    with pytest.raises(PartnerInvalid, match="group_policy"):
        await service.create(
            name="x",
            channels={"qq": ChannelConfigInput(config={"group_policy": "all"})},
        )


async def test_channel_defaults_are_materialized(service):
    partner = await service.create(name="QQ", channels={"qq": ChannelConfigInput(config={})})
    assert partner.channels["qq"].config["group_policy"] == "mention"


async def test_delete_removes_config_soul_workspace_and_secrets(service, tmp_home):
    partner = await service.create(
        name="要删的",
        channels={"feishu": ChannelConfigInput(config={"app_secret": "secret-to-remove"})},
    )
    secrets_path = _secrets_path(tmp_home, partner.id)
    assert secrets_path.is_file()

    await service.delete(partner.id)

    with pytest.raises(PartnerNotFound):
        service.get(partner.id)
    assert not (tmp_home / "data" / "partners" / partner.id).exists()
    assert not secrets_path.exists()
    assert service.list() == []


async def test_kb_doc_ids_are_validated_and_normalized(service):
    """按伴侣裁剪 KB：空列表 = 整库（不落盘），重复项去掉，坏形状直接拒。"""
    partner = await service.create(
        name="裁剪",
        kb_ids=["kb-1"],
        kb_doc_ids={"kb-1": ["doc-1", "doc-1", " "], "kb-2": []},
    )
    assert partner.kb_doc_ids == {"kb-1": ["doc-1"]}

    updated = await service.update(
        partner.id, patch={"kb_doc_ids": {"kb-1": ["doc-2"], "kb-2": ["doc-3"]}}
    )
    assert updated.kb_doc_ids == {"kb-1": ["doc-2"], "kb-2": ["doc-3"]}
    assert service.view(updated)["kb_doc_ids"] == {"kb-1": ["doc-2"], "kb-2": ["doc-3"]}

    cleared = await service.update(partner.id, patch={"kb_doc_ids": {}})
    assert cleared.kb_doc_ids == {}

    with pytest.raises(PartnerInvalid):
        await service.update(partner.id, patch={"kb_doc_ids": {"kb-1": "doc-1"}})
    with pytest.raises(PartnerInvalid):
        await service.update(partner.id, patch={"kb_doc_ids": ["doc-1"]})


async def test_inbound_turn_passes_kb_doc_scope(service, manager):
    """伴侣勾的文档范围随回合进 config，rag 工具只在这个范围里检索。"""
    partner = await _feishu_partner(
        service,
        kb_ids=["kb-1", "kb-2"],
        kb_doc_ids={"kb-1": ["doc-a"]},
    )
    orchestrator = EchoOrchestrator()
    dispatcher = _dispatcher(service, manager, RecordingAdapter("feishu"), orchestrator)

    result = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="在吗",
        )
    )
    assert result.status == "replied"
    config = orchestrator.contexts[-1].config
    assert config["kb_doc_ids"] == {"kb-1": ["doc-a"]}
    assert config["skill_names"] == []
    assert config["notebook_ids"] == []


# ---- 会话归属 ----


async def test_partner_session_is_reused_and_scoped(manager):
    first = await manager.ensure_partner_session(
        "pt-12345678", "feishu:chat1", channel="feishu", title="群一"
    )
    again = await manager.ensure_partner_session("pt-12345678", "feishu:chat1")
    assert again.id == first.id
    assert first.partner_id == "pt-12345678"
    assert first.partner_conversation == "feishu:chat1"
    assert first.partner_channel == "feishu"
    assert first.title == "群一"

    other = await manager.ensure_partner_session("pt-12345678", "feishu:chat2")
    main = await manager.ensure_session(None)

    # 网页侧栏只看主线会话，伴侣的 IM 会话不混进来
    listed = await manager.list_sessions()
    assert [session.id for session in listed] == [main.id]
    partner_list = await manager.list_partner_sessions("pt-12345678")
    assert {session.id for session in partner_list} == {first.id, other.id}


async def test_orphan_partner_sessions_after_partner_delete(manager):
    """伴侣配置没了、聊天记录还在：按当前伴侣名单反查孤儿会话。"""
    gone = await manager.ensure_partner_session(
        "pt-aaaa0001", "feishu:chat1", channel="feishu", title="飞书 · 老会话"
    )
    live = await manager.ensure_partner_session("pt-bbbb0002", "qq:private:1", channel="qq")
    main = await manager.ensure_session(None)

    orphans = await manager.list_orphan_partner_sessions(["pt-bbbb0002"])
    assert [session.id for session in orphans] == [gone.id]
    assert orphans[0].partner_channel == "feishu"
    assert main.id not in {session.id for session in orphans}

    assert await manager.list_orphan_partner_sessions(["pt-bbbb0002", "pt-aaaa0001"]) == []
    assert {session.id for session in await manager.list_orphan_partner_sessions([])} == {
        gone.id,
        live.id,
    }
    assert len(await manager.list_orphan_partner_sessions([], limit=1)) == 1


async def test_partner_session_channel_is_filled_on_next_message(manager):
    # v18 老会话没有渠道：第一次再收到消息时补上，网页代回复才有得选适配器
    legacy = await manager.ensure_partner_session("pt-12345678", "feishu:chat1")
    assert legacy.partner_channel is None

    healed = await manager.ensure_partner_session("pt-12345678", "feishu:chat1", channel="feishu")
    assert healed.id == legacy.id
    assert healed.partner_channel == "feishu"
    assert (await manager.get_session(legacy.id)).partner_channel == "feishu"


async def test_schema_v19_adds_partner_channel(tmp_home):
    data_root = tmp_home / "data"
    migrate(data_root)
    conn = sqlite3.connect(db_path(data_root))
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    finally:
        conn.close()
    assert {"partner_id", "partner_conversation", "partner_channel"} <= columns


# ---- REST ----


async def test_api_schema_is_not_treated_as_partner_id(client):
    response = await client.get("/api/v1/partners/channels/schema")
    assert response.status_code == 200
    kinds = [item["kind"] for item in response.json()["channels"]]
    assert kinds == list(CHANNEL_KINDS)
    feishu = next(item for item in response.json()["channels"] if item["kind"] == "feishu")
    assert any(
        field["key"] == "app_secret" and field["type"] == "secret" for field in feishu["fields"]
    )
    # 本版本实际只有 webhook 入站：schema 不能把长连接列成可选项
    assert feishu["mode"] == "webhook"
    mode_field = next(field for field in feishu["fields"] if field["key"] == "mode")
    assert mode_field["choices"] == ["webhook"]
    # 没实现的能力不摆成可填字段：事件加密没接，QQ 图片也还只发占位提示
    assert "encrypt_key" not in {field["key"] for field in feishu["fields"]}
    qq = next(item for item in response.json()["channels"] if item["kind"] == "qq")
    assert {field["key"] for field in qq["fields"]} == {"access_token", "group_policy"}


async def test_api_create_read_update_delete(client, tmp_home):
    created = await client.post(
        "/api/v1/partners",
        json={
            "name": "飞书助教",
            "channels": {
                "feishu": {
                    "enabled": False,
                    "config": {"app_id": "cli_1", "app_secret": "plain-secret-xyz"},
                }
            },
        },
    )
    assert created.status_code == 200
    payload = created.json()["partner"]
    assert payload["name"] == "飞书助教"
    assert "plain-secret-xyz" not in created.text
    partner_id = payload["id"]

    listed = await client.get("/api/v1/partners")
    assert [item["id"] for item in listed.json()["partners"]] == [partner_id]

    fetched = await client.get(f"/api/v1/partners/{partner_id}")
    assert fetched.status_code == 200
    assert fetched.json()["partner"]["soul"].startswith("# 飞书助教")

    patched = await client.patch(
        f"/api/v1/partners/{partner_id}",
        json={"name": "改过的名字", "soul": "# 新人格\n"},
    )
    assert patched.status_code == 200
    assert patched.json()["partner"]["name"] == "改过的名字"
    assert patched.json()["partner"]["soul"] == "# 新人格\n"

    deleted = await client.delete(f"/api/v1/partners/{partner_id}")
    assert deleted.status_code == 200
    assert (await client.get(f"/api/v1/partners/{partner_id}")).status_code == 404
    assert not (tmp_home / "data" / "partners" / partner_id).exists()


async def test_api_invalid_channel_returns_error_envelope(client):
    response = await client.post(
        "/api/v1/partners",
        json={
            "name": "飞书助教",
            "channels": {"feishu": {"enabled": True, "config": {"app_id": "cli_1"}}},
        },
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "partner_invalid"
    assert "app_secret" in error["message"]


async def test_api_kb_doc_ids_roundtrip(client):
    created = await client.post(
        "/api/v1/partners",
        json={
            "name": "裁剪",
            "kb_ids": ["kb-1"],
            "kb_doc_ids": {"kb-1": ["doc-1"], "kb-2": []},
        },
    )
    assert created.status_code == 200
    payload = created.json()["partner"]
    assert payload["kb_doc_ids"] == {"kb-1": ["doc-1"]}
    partner_id = payload["id"]

    patched = await client.patch(
        f"/api/v1/partners/{partner_id}",
        json={"kb_doc_ids": {"kb-1": ["doc-2"]}},
    )
    assert patched.status_code == 200
    assert patched.json()["partner"]["kb_doc_ids"] == {"kb-1": ["doc-2"]}

    cleared = await client.patch(f"/api/v1/partners/{partner_id}", json={"kb_doc_ids": {}})
    assert cleared.status_code == 200
    assert cleared.json()["partner"]["kb_doc_ids"] == {}


async def test_api_orphan_sessions_survive_partner_delete(hub):
    """删伴侣后它的 IM 会话变成孤儿：能在孤儿列表里看、导出、删。"""
    client, app = hub
    created = await client.post("/api/v1/partners", json={"name": "将删除"})
    partner_id = created.json()["partner"]["id"]
    sessions = app.state.runtime._sessions
    session = await sessions.ensure_partner_session(
        partner_id, "feishu:chat9", channel="feishu", title="飞书 · 旧群"
    )
    await sessions.append_message(Message.new(session_id=session.id, role="user", content="你好"))

    # 伴侣还在：不算孤儿
    assert (await client.get("/api/v1/partners/orphan-sessions")).json()["sessions"] == []

    deleted = await client.delete(f"/api/v1/partners/{partner_id}")
    assert deleted.status_code == 200
    orphans = await client.get("/api/v1/partners/orphan-sessions")
    assert orphans.status_code == 200
    items = orphans.json()["sessions"]
    assert [item["id"] for item in items] == [session.id]
    assert items[0]["partner_id"] == partner_id
    assert items[0]["partner_channel"] == "feishu"
    assert items[0]["title"] == "飞书 · 旧群"

    # 既有会话详情与导出对孤儿会话照样可用
    detail = await client.get(f"/api/v1/sessions/{session.id}")
    assert detail.status_code == 200
    assert [message["content"] for message in detail.json()["messages"]] == ["你好"]
    export = await client.get(f"/api/v1/sessions/{session.id}/export")
    assert export.status_code == 200
    assert "你好" in export.text

    await client.delete(f"/api/v1/sessions/{session.id}")
    assert (await client.get("/api/v1/partners/orphan-sessions")).json()["sessions"] == []


async def test_api_partner_sessions_empty(client):
    created = await client.post("/api/v1/partners", json={"name": "空会话"})
    partner_id = created.json()["partner"]["id"]
    response = await client.get(f"/api/v1/partners/{partner_id}/sessions")
    assert response.status_code == 200
    body = response.json()
    assert body["partner_id"] == partner_id
    assert body["partner_name"] == "空会话"
    assert body["sessions"] == []


# ---- 入站运行时 ----


async def _feishu_partner(service, **kwargs):
    return await service.create(
        name="飞书助教",
        channels={
            "feishu": ChannelConfigInput(
                enabled=True, config={"app_id": "cli_1", "app_secret": "secret-123456"}
            )
        },
        **kwargs,
    )


async def test_inbound_replies_and_reuses_session(service, manager):
    partner = await _feishu_partner(service, soul="# 人格\n")
    adapter = RecordingAdapter("feishu")
    dispatcher = _dispatcher(service, manager, adapter)

    first = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="你好",
        )
    )
    assert first.status == "replied"
    assert first.reply == "回声：你好"
    assert adapter.sent[-1][1].text == "回声：你好"
    assert adapter.sent[-1][1].session_id == first.session_id

    second = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="再问一句",
        )
    )
    assert second.session_id == first.session_id
    assert len(adapter.sent) == 2

    session = await manager.get_session(first.session_id)
    assert session.partner_id == partner.id
    assert session.partner_conversation == "feishu:chat1"
    # SOUL.md 被当成 custom persona 注入回合
    assert session.persona == CUSTOM_PERSONA
    assert session.persona_description == "# 人格\n"
    roles = [message.role for message in await manager.list_messages(session.id)]
    assert roles == ["user", "assistant", "user", "assistant"]


async def test_inbound_turn_uses_partner_workspace(service, manager):
    """§7.11 工作区隔离：伴侣回合的工具都落到自己的 workspace，不是主人主工作区。"""
    partner = await _feishu_partner(
        service,
        soul="# 人格\n",
        skill_names=["my-flash"],
        notebook_ids=["nb-12345678"],
    )
    orchestrator = EchoOrchestrator()
    dispatcher = _dispatcher(service, manager, RecordingAdapter("feishu"), orchestrator)

    result = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="在吗",
        )
    )
    assert result.status == "replied"
    assert orchestrator.contexts
    config = orchestrator.contexts[-1].config
    assert config["workspace_root"] == str(service.workspace_dir(partner.id))
    assert config["memory_surface"] == memory_paths.partner_surface(partner.id)
    assert config["skill_names"] == ["my-flash"]
    assert config["notebook_ids"] == ["nb-12345678"]


async def test_inbound_turn_suppresses_ask_user(service, manager):
    """IM 回合屏蔽 ask_user：它是网页聊天的暂停卡，IM 没有作答入口，模型一调就永远挂起。

    真机踩到：QQ 侧发来一条不完整的消息，模型想反问就用 ask_user 发了张卡，QQ 永远等不到回复；
    伴侣自己的 tools_disabled 仍然照常生效，两者合并进同一个 suppressed 集合。
    """
    partner = await _feishu_partner(service, soul="# 人格\n", tools_disabled=["exec"])
    orchestrator = EchoOrchestrator()
    dispatcher = _dispatcher(service, manager, RecordingAdapter("feishu"), orchestrator)

    result = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="我",
        )
    )
    assert result.status == "replied"
    suppressed = orchestrator.contexts[-1].config["suppressed_tools"]
    assert "ask_user" in suppressed
    assert "exec" in suppressed


async def test_inbound_allowlist_rejects_stranger(service, manager):
    partner = await _feishu_partner(service, allowlist=["owner"])
    adapter = RecordingAdapter("feishu")
    dispatcher = _dispatcher(service, manager, adapter)

    result = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="stranger",
            text="你好",
        )
    )
    assert result.status == "rejected"
    assert result.detail == "sender_not_allowed"
    assert "允许名单" in adapter.sent[-1][1].text
    assert await manager.list_partner_sessions(partner.id) == []

    owner = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="owner",
            text="我来了",
        )
    )
    assert owner.status == "replied"


async def test_inbound_first_sender_is_locked_into_allowlist(service, manager):
    partner = await _feishu_partner(service, allow_first_sender=True)
    adapter = RecordingAdapter("feishu")
    dispatcher = _dispatcher(service, manager, adapter)

    first = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="第一条",
        )
    )
    assert first.status == "replied"
    assert service.get(partner.id).allowlist == ["u1"]

    second = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat2",
            sender_id="u2",
            text="我也来",
        )
    )
    assert second.status == "rejected"


async def test_first_sender_claim_is_atomic_under_concurrency(service):
    partner = await service.create(name="抢首位", allow_first_sender=True)
    results = await asyncio.gather(
        service.permit_sender(partner.id, "u1"),
        service.permit_sender(partner.id, "u2"),
    )
    assert sorted(results) == [False, True]
    allowlist = service.get(partner.id).allowlist
    assert len(allowlist) == 1
    assert allowlist[0] in {"u1", "u2"}

    # 名单不为空后，没被锁进去的人再试也不会被放行
    loser = "u2" if allowlist[0] == "u1" else "u1"
    assert await service.permit_sender(partner.id, loser) is False


async def test_inbound_disabled_channel_is_not_answered(service, manager):
    partner = await service.create(name="没启用")
    adapter = RecordingAdapter("feishu")
    dispatcher = _dispatcher(service, manager, adapter)

    result = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="你好",
        )
    )
    assert result.status == "rejected"
    assert adapter.sent == []


async def test_qq_group_replies_only_when_mentioned(service, manager):
    partner = await service.create(
        name="QQ 助教",
        channels={"qq": ChannelConfigInput(enabled=True)},
    )
    adapter = RecordingAdapter("qq")
    dispatcher = _dispatcher(service, manager, adapter)

    silent = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="qq",
            conversation="qq:group:42",
            sender_id="u1",
            text="随便聊聊",
            is_group=True,
        )
    )
    assert silent.status == "ignored"
    assert adapter.sent == []

    mentioned = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="qq",
            conversation="qq:group:42",
            sender_id="u1",
            text="@机器人 帮我看看",
            is_group=True,
            mentioned=True,
        )
    )
    assert mentioned.status == "replied"


# ---- 网页代回复 ----


async def test_manual_reply_uses_session_channel_and_is_stored(service, manager):
    partner = await _feishu_partner(service)
    adapter = RecordingAdapter("feishu")
    dispatcher = _dispatcher(service, manager, adapter)

    inbound = await dispatcher.handle_inbound(
        InboundMessage(
            partner_id=partner.id,
            channel="feishu",
            conversation="feishu:chat1",
            sender_id="u1",
            text="你好",
        )
    )
    session = await manager.get_session(inbound.session_id)
    assert session is not None
    assert session.partner_channel == "feishu"

    message = await dispatcher.reply_as_partner(partner.id, session.id, "  我来补一句  ")
    assert message.role == "assistant"
    assert message.content == "我来补一句"
    assert message.metadata["source"] == "web_manual_reply"

    outbound = adapter.sent[-1][1]
    assert outbound.channel == "feishu"
    assert outbound.conversation == "feishu:chat1"
    assert outbound.text == "我来补一句"

    stored = await manager.list_messages(session.id)
    assert stored[-1].id == message.id
    assert stored[-1].content == "我来补一句"


async def test_manual_reply_rejects_foreign_session_and_empty_text(service, manager):
    partner = await _feishu_partner(service)
    other = await service.create(name="另一个")
    dispatcher = _dispatcher(service, manager, RecordingAdapter())
    foreign = await manager.ensure_partner_session(other.id, "chat-1", channel="feishu")

    with pytest.raises(PartnerReplyRejected, match="不属于"):
        await dispatcher.reply_as_partner(partner.id, foreign.id, "你好")
    with pytest.raises(PartnerReplyRejected, match="不属于"):
        await dispatcher.reply_as_partner(partner.id, "sess-missing", "你好")

    own = await manager.ensure_partner_session(partner.id, "chat-1", channel="feishu")
    with pytest.raises(PartnerReplyRejected, match="不能为空"):
        await dispatcher.reply_as_partner(partner.id, own.id, "   ")


async def test_manual_reply_requires_enabled_channel(service, manager):
    partner = await _feishu_partner(service)
    session = await manager.ensure_partner_session(partner.id, "chat-1", channel="feishu")
    await service.update(
        partner.id, channels={"feishu": ChannelConfigInput(enabled=False, config={})}
    )
    dispatcher = _dispatcher(service, manager, RecordingAdapter())

    with pytest.raises(PartnerReplyRejected, match="没有启用"):
        await dispatcher.reply_as_partner(partner.id, session.id, "你好")


async def test_manual_reply_failure_does_not_store_fake_message(service, manager):
    class FailingAdapter(RecordingAdapter):
        async def send(self, partner, message):
            raise RuntimeError("平台抽风")

    partner = await _feishu_partner(service)
    session = await manager.ensure_partner_session(partner.id, "chat-1", channel="feishu")
    dispatcher = _dispatcher(service, manager, FailingAdapter())

    with pytest.raises(PartnerReplyFailed, match="平台抽风"):
        await dispatcher.reply_as_partner(partner.id, session.id, "你好")
    # 没发出去就不该留下一条「看起来已发送」的助手消息
    assert await manager.list_messages(session.id) == []


async def test_api_manual_reply(hub):
    client, app = hub
    created = await client.post(
        "/api/v1/partners",
        json={
            "name": "飞书助教",
            "channels": {
                "feishu": {"enabled": True, "config": {"app_id": "cli_1", "app_secret": "s"}}
            },
        },
    )
    partner_id = created.json()["partner"]["id"]
    adapter = RecordingAdapter("feishu")
    app.state.partner_runtime.register_adapter(adapter)
    session = await app.state.runtime._sessions.ensure_partner_session(
        partner_id, "chat-1", channel="feishu"
    )

    response = await client.post(
        f"/api/v1/partners/{partner_id}/sessions/{session.id}/reply",
        json={"text": "代回一句"},
    )
    assert response.status_code == 200
    message = response.json()["message"]
    assert message["role"] == "assistant"
    assert message["content"] == "代回一句"
    assert adapter.sent[-1][1].text == "代回一句"

    empty = await client.post(
        f"/api/v1/partners/{partner_id}/sessions/{session.id}/reply",
        json={"text": "  "},
    )
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "partner_reply_invalid"

    missing = await client.post(
        f"/api/v1/partners/{partner_id}/sessions/sess-nope/reply",
        json={"text": "你好"},
    )
    assert missing.status_code == 400

    unknown = await client.post(
        "/api/v1/partners/pt-00000000/sessions/sess-nope/reply",
        json={"text": "你好"},
    )
    assert unknown.status_code == 404
