"""persona（§7.1）：预设/自定义切换、system prompt 渲染与 API 校验。"""

from nnnu.capabilities.chat.personas import (
    CUSTOM_PERSONA,
    PRESET_PERSONAS,
    is_valid_persona,
    resolve_persona_text,
)
from nnnu.services.i18n.prompts import get_prompt_manager
from nnnu.services.llm.factory import install_scripted, uninstall_scripted
from nnnu.services.llm.scripted import ScriptedLLM, ScriptedStep


def test_preset_ids_and_custom():
    assert PRESET_PERSONAS == ("teacher", "application_mentor", "peer", "research_assistant")
    assert is_valid_persona("teacher")
    assert is_valid_persona("application_mentor")
    assert is_valid_persona(CUSTOM_PERSONA)
    assert not is_valid_persona("pirate")
    assert not is_valid_persona("")


def test_application_mentor_preset_requires_real_applications():
    prompts = get_prompt_manager()
    zh = resolve_persona_text(
        persona_id="application_mentor", description=None, prompts=prompts, lang="zh"
    )
    en = resolve_persona_text(
        persona_id="application_mentor", description=None, prompts=prompts, lang="en"
    )
    assert "应用" in zh and "例子" in zh and "线性代数" in zh
    assert "application" in en and "example" in en and "linear algebra" in en


def test_resolve_preset_text_bilingual():
    prompts = get_prompt_manager()
    zh = resolve_persona_text(persona_id="teacher", description=None, prompts=prompts, lang="zh")
    en = resolve_persona_text(persona_id="teacher", description=None, prompts=prompts, lang="en")
    assert "老师" in zh
    assert "teacher" in en
    assert zh != en


def test_resolve_custom_uses_description():
    prompts = get_prompt_manager()
    text = resolve_persona_text(
        persona_id=CUSTOM_PERSONA, description="你是一只猫，只回答喵。", prompts=prompts, lang="zh"
    )
    assert text == "你是一只猫，只回答喵。"


def test_resolve_unknown_preset_falls_back_empty():
    prompts = get_prompt_manager()
    assert (
        resolve_persona_text(persona_id="pirate", description=None, prompts=prompts, lang="zh")
        == ""
    )


# ---- API：PATCH /sessions/{id} 的 persona 语义 ----


async def test_create_session_with_persona(client):
    created = await client.post("/api/v1/sessions", json={"persona": "application_mentor"})
    assert created.status_code == 200
    assert created.json()["persona"] == "application_mentor"
    assert created.json()["persona_description"] is None

    bad = await client.post("/api/v1/sessions", json={"persona": "pirate"})
    assert bad.status_code == 422
    missing = await client.post("/api/v1/sessions", json={"persona": "custom"})
    assert missing.status_code == 422


async def test_patch_session_persona_preset(client):
    created = await client.post("/api/v1/sessions", json={})
    session_id = created.json()["id"]

    resp = await client.patch(f"/api/v1/sessions/{session_id}", json={"persona": "teacher"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["persona"] == "teacher"
    assert body["persona_description"] is None

    # 会话粘性：重新获取仍保持
    detail = await client.get(f"/api/v1/sessions/{session_id}")
    assert detail.json()["persona"] == "teacher"


async def test_patch_session_persona_custom(client):
    created = await client.post("/api/v1/sessions", json={})
    session_id = created.json()["id"]
    resp = await client.patch(
        f"/api/v1/sessions/{session_id}",
        json={"persona": "custom", "persona_description": "你是苏格拉底式提问者"},
    )
    assert resp.status_code == 200
    assert resp.json()["persona_description"] == "你是苏格拉底式提问者"


async def test_patch_persona_clear_and_validation(client):
    created = await client.post("/api/v1/sessions", json={})
    session_id = created.json()["id"]
    await client.patch(f"/api/v1/sessions/{session_id}", json={"persona": "peer"})

    # 显式 null 清除
    cleared = await client.patch(f"/api/v1/sessions/{session_id}", json={"persona": None})
    assert cleared.json()["persona"] is None

    # 未知 persona id 拒绝
    bad = await client.patch(f"/api/v1/sessions/{session_id}", json={"persona": "pirate"})
    assert bad.status_code == 422

    # custom 缺描述拒绝
    missing = await client.patch(f"/api/v1/sessions/{session_id}", json={"persona": "custom"})
    assert missing.status_code == 422


async def test_patch_title_only_keeps_persona(client):
    created = await client.post("/api/v1/sessions", json={})
    session_id = created.json()["id"]
    await client.patch(f"/api/v1/sessions/{session_id}", json={"persona": "peer"})
    renamed = await client.patch(f"/api/v1/sessions/{session_id}", json={"title": "新标题"})
    assert renamed.json()["title"] == "新标题"
    assert renamed.json()["persona"] == "peer"


# ---- 端到端：persona 文本注入 system prompt ----


def _system_prompt_of(llm: ScriptedLLM) -> str:
    return llm.calls[0].messages[0]["content"]


async def test_preset_persona_injected_into_system_prompt(client, repo_prompts):
    captured: ScriptedLLM | None = None

    def factory() -> ScriptedLLM:
        nonlocal captured
        captured = ScriptedLLM([ScriptedStep(chunks=["回答"])])
        return captured

    install_scripted(factory)
    try:
        created = await client.post("/api/v1/sessions", json={})
        session_id = created.json()["id"]
        await client.patch(f"/api/v1/sessions/{session_id}", json={"persona": "teacher"})
        await client.post("/api/v1/chat", json={"session_id": session_id, "message": "问题"})
    finally:
        uninstall_scripted()
    assert captured is not None
    # 预设文本来自 prompts YAML（teacher 中文描述）
    assert "耐心" in _system_prompt_of(captured)


async def test_custom_persona_injected_into_system_prompt(client):
    captured: ScriptedLLM | None = None

    def factory() -> ScriptedLLM:
        nonlocal captured
        captured = ScriptedLLM([ScriptedStep(chunks=["回答"])])
        return captured

    install_scripted(factory)
    try:
        created = await client.post("/api/v1/sessions", json={})
        session_id = created.json()["id"]
        await client.patch(
            f"/api/v1/sessions/{session_id}",
            json={"persona": "custom", "persona_description": "只回答喵"},
        )
        await client.post("/api/v1/chat", json={"session_id": session_id, "message": "问题"})
    finally:
        uninstall_scripted()
    assert captured is not None
    assert "只回答喵" in _system_prompt_of(captured)


async def test_no_persona_leaves_prompt_without_preset_text(client):
    captured: ScriptedLLM | None = None

    def factory() -> ScriptedLLM:
        nonlocal captured
        captured = ScriptedLLM([ScriptedStep(chunks=["回答"])])
        return captured

    install_scripted(factory)
    try:
        await client.post("/api/v1/chat", json={"session_id": "sess-no-persona", "message": "问题"})
    finally:
        uninstall_scripted()
    assert captured is not None
    prompt = _system_prompt_of(captured)
    assert "老师" not in prompt and "同伴" not in prompt and "研究助理" not in prompt
    assert "注重实践" not in prompt


async def test_turn_persona_is_sticky_and_clearable(client, repo_prompts):
    captured: list[ScriptedLLM] = []

    def factory() -> ScriptedLLM:
        llm = ScriptedLLM([ScriptedStep(chunks=["回答"])])
        captured.append(llm)
        return llm

    install_scripted(factory)
    try:
        first = await client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-turn-persona",
                "message": "讲讲特征值",
                "persona": "application_mentor",
            },
        )
        assert first.status_code == 200
        assert "注重实践" in _system_prompt_of(captured[0])
        detail = await client.get("/api/v1/sessions/sess-turn-persona")
        assert detail.json()["persona"] == "application_mentor"
        assert detail.json()["persona_description"] is None

        # 下一回合不带 persona：沿用会话里存的风格
        second = await client.post(
            "/api/v1/chat", json={"session_id": "sess-turn-persona", "message": "再讲讲"}
        )
        assert second.status_code == 200
        assert "注重实践" in _system_prompt_of(captured[1])

        # 显式 null 清除：回到无预设的默认助手
        cleared = await client.post(
            "/api/v1/chat",
            json={"session_id": "sess-turn-persona", "message": "普通问题", "persona": None},
        )
        assert cleared.status_code == 200
        assert "注重实践" not in _system_prompt_of(captured[2])
        detail = await client.get("/api/v1/sessions/sess-turn-persona")
        assert detail.json()["persona"] is None

        # 自定义风格：描述随回合落库并注入提示词
        custom = await client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-turn-persona",
                "message": "问题",
                "persona": "custom",
                "persona_description": "只回答喵",
            },
        )
        assert custom.status_code == 200
        assert "只回答喵" in _system_prompt_of(captured[3])
        detail = await client.get("/api/v1/sessions/sess-turn-persona")
        assert detail.json()["persona"] == "custom"
        assert detail.json()["persona_description"] == "只回答喵"
    finally:
        uninstall_scripted()


async def test_turn_persona_validation(client):
    scripted = ScriptedLLM([])  # 非法请求不该走到模型
    install_scripted(lambda: scripted)
    try:
        bad = await client.post(
            "/api/v1/chat",
            json={"session_id": "sess-bad-persona", "message": "问题", "persona": "pirate"},
        )
        assert bad.status_code == 422
        missing = await client.post(
            "/api/v1/chat",
            json={"session_id": "sess-bad-persona", "message": "问题", "persona": "custom"},
        )
        assert missing.status_code == 422
    finally:
        uninstall_scripted()
    assert scripted.calls == []


async def test_persona_presets_list_edit_and_reset(client, repo_prompts, tmp_home):
    listed = await client.get("/api/v1/personas")
    assert listed.status_code == 200
    personas = listed.json()["personas"]
    assert [item["id"] for item in personas] == [
        "teacher",
        "application_mentor",
        "peer",
        "research_assistant",
    ]
    mentor = next(item for item in personas if item["id"] == "application_mentor")
    assert mentor["overridden"] is False
    assert "应用" in mentor["text_zh"]
    assert "application" in mentor["text_en"]
    assert mentor["text_zh"] == mentor["default_text_zh"]
    assert mentor["text_en"] == mentor["default_text_en"]

    updated = await client.put(
        "/api/v1/personas/application_mentor",
        json={
            "text_zh": "你是线代实践导师：每个概念先给一个工程应用例子。",
            "text_en": "You connect every linear algebra concept to a real engineering example.",
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["overridden"] is True
    assert body["text_zh"] == "你是线代实践导师：每个概念先给一个工程应用例子。"
    assert body["default_text_zh"] == mentor["default_text_zh"]
    assert body["text_en"].startswith("You connect")
    assert (tmp_home / "data" / "user" / "personas" / "overrides.json").exists()

    listed_again = (await client.get("/api/v1/personas")).json()["personas"]
    edited = next(item for item in listed_again if item["id"] == "application_mentor")
    assert edited["overridden"] is True
    assert edited["text_zh"].startswith("你是线代实践导师")
    # 其他预设不受影响
    assert next(item for item in listed_again if item["id"] == "teacher")["overridden"] is False

    # 非法 id / 空文本 / 超长拒绝
    bad_id = await client.put("/api/v1/personas/pirate", json={"text_zh": "a", "text_en": "b"})
    assert bad_id.status_code == 422
    assert bad_id.json()["error"]["code"] == "invalid_persona"
    empty = await client.put("/api/v1/personas/teacher", json={"text_zh": " ", "text_en": "b"})
    assert empty.status_code == 422
    too_long = await client.put(
        "/api/v1/personas/teacher", json={"text_zh": "a" * 4001, "text_en": "b"}
    )
    assert too_long.status_code == 422

    reset = await client.delete("/api/v1/personas/application_mentor")
    assert reset.status_code == 200
    assert reset.json()["overridden"] is False
    assert reset.json()["text_zh"] == mentor["default_text_zh"]
    # 幂等：再清一次仍成功
    assert (await client.delete("/api/v1/personas/application_mentor")).status_code == 200
    assert (await client.delete("/api/v1/personas/pirate")).status_code == 422


async def test_edited_persona_text_used_by_chat_and_mastery(client, repo_prompts):
    captured: list[ScriptedLLM] = []

    def factory() -> ScriptedLLM:
        llm = ScriptedLLM([ScriptedStep(chunks=["回答"])])
        captured.append(llm)
        return llm

    install_scripted(factory)
    try:
        await client.put(
            "/api/v1/personas/application_mentor",
            json={
                "text_zh": "【自定义实践要求】先举例再讲定义",
                "text_en": "custom English requirement",
            },
        )
        # 中文聊天回合读中文覆盖
        resp = await client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-edit-chat",
                "message": "讲讲矩阵",
                "persona": "application_mentor",
            },
        )
        assert resp.status_code == 200
        prompt = _system_prompt_of(captured[0])
        assert "【自定义实践要求】先举例再讲定义" in prompt
        assert "注重实践应用的导师" not in prompt

        # 英文回合按输出语言读英文覆盖
        resp = await client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-edit-en",
                "message": "explain matrices",
                "persona": "application_mentor",
                "language": "en",
            },
        )
        assert resp.status_code == 200
        assert "custom English requirement" in _system_prompt_of(captured[1])

        # 掌握路径也读同一份覆盖
        resp = await client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-edit-mastery",
                "capability": "mastery_path",
                "message": "讲讲特征值",
                "persona": "application_mentor",
            },
        )
        assert resp.status_code == 200
        mastery_prompt = _system_prompt_of(captured[2])
        assert "[掌握路径模式]" in mastery_prompt
        assert "【自定义实践要求】先举例再讲定义" in mastery_prompt

        # 恢复默认后回到 YAML 文本
        reset = await client.delete("/api/v1/personas/application_mentor")
        assert reset.status_code == 200
        await client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-edit-reset",
                "message": "讲讲矩阵",
                "persona": "application_mentor",
            },
        )
        assert "注重实践应用的导师" in _system_prompt_of(captured[3])
    finally:
        uninstall_scripted()


async def test_mastery_prompt_injects_persona(client, repo_prompts):
    captured: ScriptedLLM | None = None

    def factory() -> ScriptedLLM:
        nonlocal captured
        captured = ScriptedLLM([ScriptedStep(chunks=["回答"])])
        return captured

    install_scripted(factory)
    try:
        resp = await client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-mastery-persona",
                "capability": "mastery_path",
                "message": "讲讲特征值",
                "persona": "application_mentor",
            },
        )
        assert resp.status_code == 200
    finally:
        uninstall_scripted()
    assert captured is not None
    prompt = _system_prompt_of(captured)
    assert "[掌握路径模式]" in prompt
    assert "注重实践" in prompt
