"""首页推荐（起步建议，§7.21）：素材采集、提示词生成、清洗、缓存与接口。

LLM 一律脚本化（install_scripted 全局接管 create_client），零网络。
"""

import asyncio
import json
import time
from types import SimpleNamespace as NS

import pytest
from httpx import ASGITransport, AsyncClient

from nnnu.runtime import home
from nnnu.services import suggestions
from nnnu.services.llm.factory import install_scripted, uninstall_scripted
from nnnu.services.llm.scripted import ScriptedLLM, ScriptedStep
from nnnu.services.memory.models import MemoryDoc, MemoryEntry
from nnnu.services.memory.store import MemoryStore
from nnnu.services.settings.service import get_settings_service

pytestmark = pytest.mark.usefixtures("tmp_home")


@pytest.fixture(autouse=True)
def _clean_llm_injection():
    uninstall_scripted()
    yield
    uninstall_scripted()


def _json_step(items: list[dict[str, str]]) -> ScriptedStep:
    return ScriptedStep(chunks=[json.dumps(items, ensure_ascii=False)])


def _three(prefix: str = "概念") -> list[dict[str, str]]:
    return [
        {
            "label": f"{prefix}{i}和{prefix}{i + 1}的区别是什么",
            "prompt": f"请讲清楚{prefix}{i}和{prefix}{i + 1}的本质区别",
        }
        for i in range(3)
    ]


async def _settle_probes() -> None:
    """等后台探测任务收尾（get_suggestions 是 stale-while-revalidate）。"""
    for _ in range(50):
        pending = [task for task in suggestions._inflight.values() if not task.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)


def _seed_l3(slot: str, *texts: str, stale: bool = False) -> None:
    store = MemoryStore(home.get_data_root())
    doc = MemoryDoc(
        layer="l3",
        key=slot,
        entries=[
            MemoryEntry(
                id=None,
                date="2026-09-19",
                text=text,
                refs=[],
                stale=stale,
                layer="l3",
                key=slot,
            )
            for text in texts
        ],
    )
    store.save("l3", slot, doc)


@pytest.fixture
async def hub(tmp_home, repo_prompts):
    from nnnu.api.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c, app


# ── 清洗 ─────────────────────────────────────────────────────────────────


def test_sanitize_requires_three_usable_items():
    good = _three()
    assert len(suggestions._sanitize(json.dumps(good, ensure_ascii=False), "zh")) == 3
    # 只有两条：整批丢弃，不显示半截
    assert suggestions._sanitize(json.dumps(good[:2], ensure_ascii=False), "zh") == ()
    # 不是数组 / 解析不了
    assert suggestions._sanitize('{"label": "x"}', "zh") == ()
    assert suggestions._sanitize("这不是 JSON", "zh") == ()


def test_sanitize_trims_dedupes_and_caps_at_three():
    items = [
        {"label": '  "  概念甲  "', "prompt": "  请解释 概念甲  "},
        {"label": "概念甲", "prompt": "重复的标签会被丢掉"},
        {"label": "概念乙", "prompt": "解释概念乙"},
        {"label": "概念丙", "prompt": "解释概念丙"},
    ]
    result = suggestions._sanitize(json.dumps(items, ensure_ascii=False), "zh")
    assert [item.label for item in result] == ["概念甲", "概念乙", "概念丙"]
    assert result[0].prompt == "请解释 概念甲"


def test_sanitize_length_bounds_are_per_language():
    # 60 字标签 / 200 字提问：英文上限（95/400）放行，中文上限（40/160）拒收
    english = [{"label": f"{'A' * 60}{i}", "prompt": "B" * 200} for i in range(3)]
    raw = json.dumps(english)
    assert len(suggestions._sanitize(raw, "en")) == 3
    assert suggestions._sanitize(raw, "zh") == ()
    # 中文超长发一条：凑不满三条就整批丢弃
    mixed = _three()
    mixed[1]["label"] = "长" * 41
    assert suggestions._sanitize(json.dumps(mixed, ensure_ascii=False), "zh") == ()


# ── 素材 ─────────────────────────────────────────────────────────────────


def test_select_topics_filters_noise_dedupes_and_cuts():
    now = 1_800_000_000.0
    hits = [
        suggestions._RawHit("chat", "新对话", now - 10),  # 占位标题
        suggestions._RawHit("chat", "q", now - 20),  # 太短
        suggestions._RawHit("chat", "Agentic RAG 检索流程", now - 3 * 86400),
        suggestions._RawHit("kb", "agentic rag 检索流程", now - 1 * 86400),  # 去重保留更新的
        suggestions._RawHit("notebook", "很旧的笔记标题", now - 40 * 86400),  # 超出 30 天
        suggestions._RawHit("book", "信号与系统", now - 5 * 86400),
        suggestions._RawHit("cowriter", "论文提纲", now - 2 * 86400),
    ]
    topics = suggestions._select_topics(hits, 10, now=now)
    # 同名标签（忽略大小写）只留最新一条：chat 的 3 天前那条被 kb 的 1 天前顶掉
    assert [topic.label for topic in topics] == [
        "agentic rag 检索流程",
        "论文提纲",
        "信号与系统",
    ]
    assert topics[0].surface == "kb"
    # trace_count 截断
    assert len(suggestions._select_topics(hits, 2, now=now)) == 2


def test_render_l3_budget_order_and_stale_skipped():
    _seed_l3("preferences", "偏好先直觉后推导")
    store = MemoryStore(home.get_data_root())
    doc = store.load("l3", "preferences")
    doc.entries.append(
        MemoryEntry(
            id=None,
            date="2026-09-19",
            text="这条已过期",
            refs=[],
            stale=True,
            layer="l3",
            key="preferences",
        )
    )
    store.save("l3", "preferences", doc)
    _seed_l3("scope", "熟悉：信号处理 在练：采样定理")
    _seed_l3("profile", "工程落地取向的学习者")
    _seed_l3("recent", "近期在做知识库检索")
    text = suggestions._render_l3(store, 160)
    # 顺序：preferences → scope → profile → recent
    positions = [
        text.index(f"## {title}") for title in ("偏好", "知识范围", "用户画像", "近期动态")
    ]
    assert positions == sorted(positions)
    assert "这条已过期" not in text
    assert "偏好先直觉后推导" in text
    assert "熟悉：信号处理 在练：采样定理" in text
    assert len(text) <= 160 + 6  # 每篇预算之和 ≤ cap，再加上篇间空行


def test_render_l3_drops_entries_that_do_not_fit():
    _seed_l3("scope", "很长很长的一条" * 50)
    store = MemoryStore(home.get_data_root())
    # 预算 40 → 每篇 10 字，标题都放不下：该篇整块不出现，也不报错
    text = suggestions._render_l3(store, 40)
    assert "很长很长的一条" not in text


async def test_collect_material_gathers_all_surfaces():
    now = time.time()
    _seed_l3("profile", "工程落地取向的学习者")

    class _Sessions:
        def __init__(self) -> None:
            self.partner_calls: list[str] = []

        async def list_sessions(self, *, limit=50, offset=0):
            return [NS(title="Agentic RAG 检索流程", updated_at=now - 60)]

        async def list_partner_sessions(self, partner_id, *, limit=50, offset=0):
            self.partner_calls.append(partner_id)
            return [
                NS(
                    title="微信里的追问",
                    partner_conversation="oc_1",
                    id="sess-p",
                    updated_at=now - 30,
                )
            ]

    sessions = _Sessions()

    class _Questions:
        async def list_questions(self, *, limit=50, offset=0):
            return [NS(stem="采样定理说明了什么", last_attempt_at=None, created_at=now - 120)]

    class _Notebooks:
        async def list_notebooks(self):
            return [NS(id="nb1", name="信号处理笔记")]

        async def list_records(self, notebook_id):
            return [NS(id="nbr1", title="傅里叶变换直觉", created_at=now - 90)]

    class _Kb:
        def list_kbs(self):
            return [NS(name="数字信号处理", updated_at=now - 70)]

    class _Book:
        async def list_books(self):
            return [{"id": "bk1", "title": "信号与系统", "updated_at": now - 50}]

    class _CoWriter:
        async def list_docs(self):
            return [{"id": "cw1", "title": "论文提纲", "updated_at": now - 40}]

    class _Partners:
        def list(self):
            return [NS(id="pt-1", name="小助手")]

    state = NS(
        runtime=NS(_sessions=sessions),
        partners=_Partners(),
        questions=_Questions(),
        notebooks=_Notebooks(),
        kb=_Kb(),
        book=_Book(),
        co_writer=_CoWriter(),
    )
    material = await suggestions._collect_material(20, state)
    assert "工程落地取向的学习者" in material.profile
    labels = {topic.label for topic in material.topics}
    assert {
        "Agentic RAG 检索流程",
        "微信里的追问 · 小助手",
        "采样定理说明了什么",
        "傅里叶变换直觉 · 信号处理笔记",
        "数字信号处理",
        "信号与系统",
        "论文提纲",
    } <= labels
    # 扁平列表：只按时间倒序（最近的在最前）
    stamps = [topic.ts for topic in material.topics]
    assert stamps == sorted(stamps, reverse=True)
    assert sessions.partner_calls == ["pt-1"]


async def test_collect_material_skips_broken_sources():
    now = time.time()

    class _Broken:
        async def list_questions(self, **kwargs):
            raise RuntimeError("db down")

    class _Sessions:
        async def list_sessions(self, *, limit=50, offset=0):
            return [NS(title="还能用的对话", updated_at=now)]

    state = NS(runtime=NS(_sessions=_Sessions()), questions=_Broken())
    material = await suggestions._collect_material(20, state)
    assert [topic.label for topic in material.topics] == ["还能用的对话"]


# ── 生成 ─────────────────────────────────────────────────────────────────


def _material(
    profile: str = "", topics: list[suggestions._Topic] | None = None
) -> suggestions._Material:
    return suggestions._Material(profile=profile, topics=topics or [])


async def test_generate_without_material_makes_no_llm_call():
    scripted = ScriptedLLM([])  # 一调用就炸
    install_scripted(lambda: scripted)
    result = await suggestions._generate("zh", _material())
    assert result.suggestions == ()
    assert scripted.calls == []


async def test_generate_builds_prompt_and_sanitizes():
    now = time.time()
    material = _material(
        profile="## 用户画像\n- 工程落地取向的学习者",
        topics=[suggestions._Topic("chat", "Agentic RAG 检索流程", now - 2 * 86400)],
    )
    scripted = ScriptedLLM([_json_step(_three())])
    install_scripted(lambda: scripted)
    result = await suggestions._generate("zh", material)
    assert len(result.suggestions) == 3
    assert len(scripted.calls) == 1
    request = scripted.calls[0]
    assert request.temperature == 0.8
    assert request.max_tokens == suggestions._LLM_MAX_TOKENS
    system_prompt = request.messages[0]["content"]
    user_prompt = request.messages[1]["content"]
    assert "JSON 数组" in system_prompt
    assert "工程落地取向的学习者" in user_prompt
    assert "[对话，2 天前] Agentic RAG 检索流程" in user_prompt


async def test_generate_english_prompt_uses_english_labels():
    now = time.time()
    material = _material(
        profile="## Profile\n- prefers intuition first",
        topics=[suggestions._Topic("quiz", "What is a sampling theorem", now - 1 * 86400)],
    )
    scripted = ScriptedLLM(
        [
            _json_step(
                [
                    {
                        "label": f"Why sampling needs bandwidth bounds {i}",
                        "prompt": f"Explain theorem {i}",
                    }
                    for i in range(3)
                ]
            )
        ]
    )
    install_scripted(lambda: scripted)
    result = await suggestions._generate("en", material)
    assert len(result.suggestions) == 3
    request = scripted.calls[0]
    assert "JSON array" in request.messages[0]["content"]
    assert "[practice question, 1d ago]" in request.messages[1]["content"]
    assert "# Recent activity" in request.messages[1]["content"]


async def test_bad_model_reply_is_not_cached_but_no_material_empty_is():
    material = _material(
        profile="画像", topics=[suggestions._Topic("chat", "某个话题标题", time.time())]
    )
    scripted = ScriptedLLM([ScriptedStep(chunks=["不是 JSON"])])
    install_scripted(lambda: scripted)
    value = await suggestions._generate_and_cache("zh", material)
    assert value.suggestions == ()
    assert not suggestions._cache_path().exists()
    # 确实没素材：空结果是正确答案，写缓存且不调模型
    empty_material = _material()
    result = await suggestions._generate_and_cache("zh", empty_material)
    assert result.suggestions == ()
    assert suggestions._cache_path().exists()
    assert len(scripted.calls) == 1


# ── 缓存 / 接口 ──────────────────────────────────────────────────────────


def _seed_material() -> None:
    _seed_l3("profile", "工程落地取向的学习者")
    store = MemoryStore(home.get_data_root())
    assert store.load("l3", "profile").entries


async def _add_session(app, title: str) -> None:
    manager = app.state.runtime._sessions
    session = await manager.ensure_session(None)
    await manager.rename_session(session.id, title)


async def test_suggestions_api_stale_while_revalidate(hub):
    client, app = hub
    _seed_material()
    await _add_session(app, "Agentic RAG 检索流程")
    first = _three("一")
    second = _three("二")
    third = _three("三")
    scripted = ScriptedLLM([_json_step(first), _json_step(second), _json_step(third)])
    install_scripted(lambda: scripted)

    # 第一次读：空缓存 → 立刻返回空集 + stale，后台去生成
    resp = await client.get("/api/v1/dashboard/suggestions")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["suggestions"] == []
    assert payload["stale"] is True
    await _settle_probes()
    assert len(scripted.calls) == 1

    # 第二次读：拿到缓存，不再调模型
    resp = await client.get("/api/v1/dashboard/suggestions")
    payload = resp.json()
    assert [item["label"] for item in payload["suggestions"]] == [item["label"] for item in first]
    assert payload["stale"] is False
    await suggestions._regenerate_if_due(app.state)
    assert len(scripted.calls) == 1  # 指纹未变：不重生成

    # 素材变了：下一次后台探测重生成（节流表清掉模拟间隔已过）
    await _add_session(app, "采样定理和混叠")
    suggestions._last_probe.clear()
    resp = await client.get("/api/v1/dashboard/suggestions")
    assert resp.json()["suggestions"]  # 仍先给旧缓存
    await _settle_probes()
    assert len(scripted.calls) == 2
    resp = await client.get("/api/v1/dashboard/suggestions")
    assert [item["label"] for item in resp.json()["suggestions"]] == [
        item["label"] for item in second
    ]

    # 手动换一批：同步生成、绕过 TTL
    resp = await client.post("/api/v1/dashboard/suggestions/refresh")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["stale"] is False
    assert [item["label"] for item in payload["suggestions"]] == [item["label"] for item in third]
    assert len(scripted.calls) == 3


async def test_language_switch_invalidates_cache(hub):
    client, _app = hub
    _seed_material()
    suggestions._save(
        suggestions.SuggestionSet(
            suggestions=tuple(suggestions.Suggestion(**item) for item in _three()),
            language="zh",
            generated_at=time.time(),
            fingerprint="old",
        )
    )
    get_settings_service().save_area("appearance", {"output_language": "en"})
    english = [
        {"label": f"Concept {i} versus concept {i + 1}", "prompt": "Explain the difference"}
        for i in range(3)
    ]
    scripted = ScriptedLLM([_json_step(english)])
    install_scripted(lambda: scripted)

    resp = await client.get("/api/v1/dashboard/suggestions")
    payload = resp.json()
    assert payload["suggestions"] == []  # 另一种语言的缓存不可用
    assert payload["stale"] is True
    assert payload["language"] == "en"
    await _settle_probes()
    assert len(scripted.calls) == 1
    assert "JSON array" in scripted.calls[0].messages[0]["content"]
    resp = await client.get("/api/v1/dashboard/suggestions")
    assert len(resp.json()["suggestions"]) == 3


async def test_disabled_env_returns_empty_without_llm(hub, monkeypatch):
    client, _app = hub
    _seed_material()
    monkeypatch.setenv("NNNU_SUGGESTIONS_DISABLED", "1")
    scripted = ScriptedLLM([])  # 一旦调用就炸
    install_scripted(lambda: scripted)

    resp = await client.get("/api/v1/dashboard/suggestions")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["suggestions"] == []
    assert payload["stale"] is False
    resp = await client.post("/api/v1/dashboard/suggestions/refresh")
    assert resp.status_code == 200
    assert resp.json()["suggestions"] == []
    assert scripted.calls == []


async def test_starters_settings_area(client):
    resp = await client.get("/api/v1/settings/starters")
    assert resp.status_code == 200
    data = resp.json()
    assert data["values"] == {"trace_count": 20}
    field = next(f for f in data["fields"] if f["key"] == "trace_count")
    assert field["type"] == "int"
    assert field["label_key"] == "settings.starters.traceCount"
    # 超出 3–100 的范围拒绝
    bad = await client.put("/api/v1/settings/starters", json={"values": {"trace_count": 101}})
    assert bad.status_code == 422
