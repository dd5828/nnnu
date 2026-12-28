"""学情分析 API（GET 统计零 LLM + POST 诊断用 scripted LLM）：跨路径薄弱点排行、错因分布、诊断缓存与过期。"""

import pytest
from httpx import ASGITransport, AsyncClient

from nnnu.services.learning import analytics
from nnnu.services.llm.factory import install_scripted, uninstall_scripted
from nnnu.services.llm.scripted import ScriptedLLM, ScriptedStep
from nnnu.services.settings.service import get_settings_service

NODES = [
    {"title": "记忆节点", "node_type": "memory"},
    {"title": "流程节点", "node_type": "procedure"},
    {"title": "概念节点", "node_type": "concept"},
    {"title": "已掌握节点", "node_type": "memory"},
    {"title": "未开始节点", "node_type": "memory"},
]


@pytest.fixture(autouse=True)
def _clean_llm_injection():
    uninstall_scripted()
    yield
    uninstall_scripted()


@pytest.fixture
async def hub(tmp_home, repo_prompts):
    from nnnu.api.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c, app


async def _add_answer(
    app,
    node_id: str | None,
    *,
    score: float,
    causes: list[str] | None = None,
    stem: str = "题目",
) -> None:
    """挂一道题（可带错因）并作答一次；挂了节点就顺带回写节点掌握度。"""
    question = await app.state.questions.create_question(
        stem=stem,
        options=["1", "2"],
        answer="A",
        node_id=node_id,
        error_causes=causes or [],
    )
    await app.state.questions.record_attempt(
        question.id,
        answer="A",
        correct=score >= 0.6,
        score=score,
        source="deterministic",
    )
    if node_id:
        await app.state.learning.on_attempt(node_id)


async def _seed_path(app):
    """一条 5 节点路径：三个薄弱点（记忆/概念/流程）+ 已掌握 + 未开始。"""
    path, _ = await app.state.learning.create_path(
        topic="信号与系统", title="信号与系统", nodes=NODES
    )
    nodes = await app.state.learning.list_nodes(path.id)
    # 记忆节点：错一道（掌握度 0 / 门 90，差 90，比值 1.0），带两种错因
    await _add_answer(
        app, nodes[0].id, score=0.0, causes=["concept_unclear", "memory_weak"], stem="记忆题"
    )
    # 概念节点：答对一道 + 定性评定没过 → 掌握度封顶 40 / 定性门（差 60，比值 0.6）
    await _add_answer(app, nodes[2].id, score=1.0, causes=["calculation"], stem="概念题")
    await app.state.learning.record_qualitative(nodes[2].id, passed=False)
    # 流程节点：三次作答 [1,1,0] → 掌握度 64.3 / 门 90（差 25.7，比值 ~0.286）
    for index, score in enumerate((1.0, 1.0, 0.0)):
        await _add_answer(
            app,
            nodes[1].id,
            score=score,
            causes=["calculation"] if score == 0.0 else None,
            stem=f"流程题 {index + 1}",
        )
    # 已掌握节点：三题全对 → 过 90 的门，不算薄弱点
    for index in range(3):
        await _add_answer(app, nodes[3].id, score=1.0, stem=f"掌握题 {index + 1}")
    return path, nodes


async def test_weak_points_ranked_across_paths(hub):
    client, app = hub
    path, nodes = await _seed_path(app)

    body = (await client.get("/api/v1/analytics/learning")).json()
    assert body["has_data"] is True
    weak = body["weak_points"]
    assert [item["title"] for item in weak] == ["记忆节点", "概念节点", "流程节点"]
    assert [item["rank"] for item in weak] == [1, 2, 3]
    assert all(item["path_title"] == "信号与系统" and item["path_id"] == path.id for item in weak)

    memory = weak[0]
    assert memory["node_type"] == "memory" and memory["gate_kind"] == "quantitative"
    assert memory["mastery"] == 0.0
    assert memory["gate"] == 90.0 and memory["gap"] == 90.0
    assert (memory["attempted"], memory["attempts"], memory["wrong"]) == (1, 1, 1)
    assert memory["wrong_rate"] == 1.0
    assert memory["causes"] == ["concept_unclear", "memory_weak"]
    assert memory["last_attempt_at"] is not None

    concept = weak[1]
    assert concept["node_type"] == "concept" and concept["gate_kind"] == "qualitative"
    assert concept["gate"] == 0.0
    assert concept["mastery"] == 40.0 and concept["gap"] == 60.0
    assert concept["causes"] == ["calculation"]

    procedure = weak[2]
    assert procedure["node_type"] == "procedure"
    assert procedure["mastery"] == 64.3
    assert procedure["gap"] == 25.7
    assert (procedure["attempted"], procedure["attempts"], procedure["wrong"]) == (3, 3, 1)
    assert procedure["wrong_rate"] == 0.333
    assert procedure["causes"] == ["calculation"]
    # 节点 id 与库里一致，前端深链才对得上
    assert [item["node_id"] for item in weak] == [nodes[0].id, nodes[2].id, nodes[1].id]


async def test_error_cause_distribution_and_coverage(hub):
    client, app = hub
    plan = [
        (["concept_unclear", "calculation"], 0.0),  # 错，归因为 概念不清 + 计算
        (["concept_unclear"], 0.0),  # 错，概念不清
        (["memory_weak"], 0.0),  # 错，记忆不牢
        ([], 0.0),  # 错，但还没归因
        ([], None),  # 没作答过
    ]
    for index, (causes, score) in enumerate(plan):
        question = await app.state.questions.create_question(
            stem=f"题目 {index + 1}",
            options=["1", "2"],
            answer="A",
            error_causes=causes,
        )
        if score is not None:
            await app.state.questions.record_attempt(
                question.id, answer="A", correct=False, score=score, source="deterministic"
            )

    body = (await client.get("/api/v1/analytics/learning")).json()
    assert body["has_data"] is True
    assert body["weak_points"] == []
    causes = body["error_causes"]
    assert causes["total_questions"] == 5
    assert causes["wrong_questions"] == 4
    assert causes["classified_questions"] == 3
    assert causes["wrong_questions_without_causes"] == 1
    # 按次数降序；并列按固定错因顺序（calculation 在 memory_weak 前）
    assert causes["distribution"] == [
        {"cause": "concept_unclear", "count": 2},
        {"cause": "calculation", "count": 1},
        {"cause": "memory_weak", "count": 1},
    ]


async def test_empty_data_returns_422_without_llm(hub):
    client, _app = hub
    scripted = ScriptedLLM([])  # 一旦调用就炸
    install_scripted(lambda: scripted)

    body = (await client.get("/api/v1/analytics/learning")).json()
    assert body["has_data"] is False
    assert body["weak_points"] == []
    assert body["error_causes"]["total_questions"] == 0
    assert body["error_causes"]["distribution"] == []
    assert body["diagnosis"] is None and body["diagnosis_stale"] is False

    resp = await client.post("/api/v1/analytics/learning/diagnosis")
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "no_data"
    assert scripted.calls == []


async def test_diagnosis_generates_caches_and_marks_stale(hub):
    client, app = hub
    _path, nodes = await _seed_path(app)
    first = "## 诊断结论\n- 先补记忆节点。\n## 本周建议\n- 每天练两道。"
    second = "## 诊断结论\n- 更新后的诊断。\n## 本周建议\n- 复习概念节点。"
    scripted = ScriptedLLM([ScriptedStep(chunks=[first]), ScriptedStep(chunks=[second])])
    install_scripted(lambda: scripted)

    before = (await client.get("/api/v1/analytics/learning")).json()
    assert before["diagnosis"] is None and before["diagnosis_stale"] is False

    resp = await client.post("/api/v1/analytics/learning/diagnosis")
    assert resp.status_code == 200
    diag = resp.json()
    assert diag["content"] == first
    assert diag["language"] == "zh"
    assert len(diag["fingerprint"]) == 16
    assert len(scripted.calls) == 1
    request = scripted.calls[0]
    assert request.temperature == 0.3
    assert request.max_tokens == analytics._LLM_MAX_TOKENS
    assert "学习数据分析助手" in request.messages[0]["content"]
    user_prompt = request.messages[1]["content"]
    assert "记忆节点" in user_prompt
    assert "概念不清" in user_prompt
    assert "薄弱点排行" in user_prompt
    assert "weak_points_total" not in user_prompt

    cached = (await client.get("/api/v1/analytics/learning")).json()
    assert cached["diagnosis"]["content"] == first
    assert cached["diagnosis_stale"] is False

    # 统计变了：旧诊断保留但标 stale，不自动再调模型
    await _add_answer(app, nodes[2].id, score=0.0, causes=["method_missing"], stem="新错题")
    stale = (await client.get("/api/v1/analytics/learning")).json()
    assert stale["diagnosis"]["content"] == first
    assert stale["diagnosis_stale"] is True
    assert len(scripted.calls) == 1

    resp = await client.post("/api/v1/analytics/learning/diagnosis")
    assert resp.json()["content"] == second
    assert len(scripted.calls) == 2
    fresh = (await client.get("/api/v1/analytics/learning")).json()
    assert fresh["diagnosis"]["content"] == second
    assert fresh["diagnosis_stale"] is False


async def test_diagnosis_language_switch_ignores_old_cache(hub):
    client, app = hub
    await _add_answer(app, None, score=0.0, causes=["memory_weak"], stem="错题")
    scripted = ScriptedLLM(
        [
            ScriptedStep(chunks=["## 诊断结论\n- 中文诊断"]),
            ScriptedStep(chunks=["## Diagnosis\n- English diagnosis"]),
        ]
    )
    install_scripted(lambda: scripted)

    assert (await client.post("/api/v1/analytics/learning/diagnosis")).json()["language"] == "zh"
    get_settings_service().save_area("appearance", {"output_language": "en"})

    body = (await client.get("/api/v1/analytics/learning")).json()
    assert body["language"] == "en"
    assert body["diagnosis"] is None  # 另一种语言的缓存不可用
    resp = await client.post("/api/v1/analytics/learning/diagnosis")
    assert resp.json()["content"] == "## Diagnosis\n- English diagnosis"
    assert "learning analytics assistant" in scripted.calls[1].messages[0]["content"]
    assert "weak recall" in scripted.calls[1].messages[1]["content"]


async def test_diagnosis_llm_failure_and_empty_output(hub):
    client, app = hub
    await _add_answer(app, None, score=0.0, causes=["concept_unclear"], stem="错题")

    # 脚本耗尽 → 模型调用抛错 → 503 可恢复信封
    install_scripted(lambda: ScriptedLLM([]))
    resp = await client.post("/api/v1/analytics/learning/diagnosis")
    assert resp.status_code == 503
    error = resp.json()["error"]
    assert error["code"] == "llm_unavailable" and error["recoverable"] is True
    assert "模型调用失败" in error["message"]

    # 模型只回空白 → 502
    install_scripted(lambda: ScriptedLLM([ScriptedStep(chunks=["   \n"])]))
    resp = await client.post("/api/v1/analytics/learning/diagnosis")
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "llm_output_invalid"
    assert resp.json()["error"]["recoverable"] is True
