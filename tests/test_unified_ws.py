"""WS 全协议：事件序、双连接隔离、心跳、stop、断线补发（验收③）、合成 done、空会话 resume。"""

import asyncio
import threading
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from nnnu.api.main import create_app
from nnnu.core.events import StreamEventType
from nnnu.services.llm.factory import install_scripted, uninstall_scripted
from nnnu.services.llm.protocol import LLMChunk, LLMRequest
from nnnu.services.llm.scripted import ScriptedLLM, ScriptedStep


@pytest.fixture
def ws_client(tmp_home):
    """TestClient 跑 lifespan（数据库/运行时装配在 portal 线程事件循环）。"""
    app = create_app()
    with TestClient(app) as client:
        yield client


@pytest.fixture(autouse=True)
def _clean_llm_injection():
    uninstall_scripted()
    yield
    uninstall_scripted()


def _receive_until(ws, predicate, limit=100) -> list[dict]:
    events = []
    for _ in range(limit):
        event = ws.receive_json()
        events.append(event)
        if predicate(event):
            return events
    raise AssertionError(f"未等到目标事件，已收 {len(events)} 条")


@contextmanager
def _authed_ws(client, *, headers: dict[str, str] | None = None):
    """建连并送首帧握手令牌（§11.5）：所有正常路径用例都从这里进。"""
    token = client.get("/api/v1/ws-token").json()["token"]
    with client.websocket_connect("/api/v1/ws", headers=headers or {}) as ws:
        ws.send_json({"type": "auth", "token": token})
        yield ws


async def test_event_ordering_per_connection(ws_client):
    install_scripted(
        lambda: ScriptedLLM(
            [
                ScriptedStep(
                    chunks=["你好，世界"], usage={"prompt_tokens": 3, "completion_tokens": 2}
                )
            ]
        )
    )
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "chat", "message": "你好"})
        events = _receive_until(ws, lambda e: e["type"] == "done")
    types = [e["type"] for e in events]
    assert types[0] == "turn_start"
    assert "content_delta" in types
    assert "cost_summary" in types
    assert types[-1] == "done"
    # seq 单调
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)


async def test_two_connections_isolated(ws_client):
    calls = []

    def factory():
        calls.append(1)
        return ScriptedLLM([ScriptedStep(chunks=[f"回答{len(calls)}"])])

    install_scripted(factory)
    with (
        _authed_ws(ws_client) as ws1,
        _authed_ws(ws_client) as ws2,
    ):
        ws1.send_json({"type": "chat", "message": "问题A"})
        events1 = _receive_until(ws1, lambda e: e["type"] == "done")
        ws2.send_json({"type": "chat", "message": "问题B"})
        events2 = _receive_until(ws2, lambda e: e["type"] == "done")
    assert events1[-1]["payload"]["response"] == "回答1"
    assert events2[-1]["payload"]["response"] == "回答2"
    # 互不串流：两回合 turn_id 不同且各自事件都属自己
    turn1 = events1[0]["turn_id"]
    turn2 = events2[0]["turn_id"]
    assert turn1 != turn2
    assert all(e["turn_id"] == turn1 for e in events1)
    assert all(e["turn_id"] == turn2 for e in events2)


async def test_ping_heartbeat(ws_client):
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "ping"})
        event = ws.receive_json()
        assert event["type"] == "heartbeat"


async def test_busy_error_recoverable(ws_client):
    release = threading.Event()

    class SlowClient:
        async def complete(self, request: LLMRequest):
            raise NotImplementedError

        async def stream(self, request: LLMRequest):
            yield LLMChunk(text="部分")
            await asyncio.to_thread(release.wait)
            yield LLMChunk(finish_reason="stop")

    install_scripted(lambda: SlowClient())
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "chat", "session_id": "sess-x", "message": "第一个"})
        _receive_until(ws, lambda e: e["type"] == "content_delta")
        # 同 session 并发第二个 → busy error（recoverable=true）
        ws.send_json({"type": "chat", "session_id": "sess-x", "message": "第二个"})
        busy = _receive_until(ws, lambda e: e["type"] == "error")
        assert busy[-1]["payload"]["recoverable"] is True
        release.set()


async def test_stop_turn(ws_client):
    release = threading.Event()

    class SlowClient:
        async def complete(self, request: LLMRequest):
            raise NotImplementedError

        async def stream(self, request: LLMRequest):
            yield LLMChunk(text="部分")
            await asyncio.to_thread(release.wait)
            yield LLMChunk(finish_reason="stop")

    install_scripted(lambda: SlowClient())
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "chat", "message": "停我"})
        events = _receive_until(ws, lambda e: e["type"] == "content_delta")
        turn_id = events[0]["turn_id"]
        ws.send_json({"type": "stop", "turn_id": turn_id})
        stopped = _receive_until(ws, lambda e: e["type"] == "stopped")
        assert stopped[-1]["turn_id"] == turn_id
        release.set()


async def test_reconnect_replays_buffered_events(ws_client):
    """验收③：断线后回合后台继续，重连 resume 从断点补发，seq 连续。"""
    release = threading.Event()

    class SlowClient:
        async def complete(self, request: LLMRequest):
            raise NotImplementedError

        async def stream(self, request: LLMRequest):
            yield LLMChunk(text="第一块")
            await asyncio.to_thread(release.wait)
            yield LLMChunk(text="第二块")
            yield LLMChunk(finish_reason="stop")

    install_scripted(lambda: SlowClient())
    with _authed_ws(ws_client) as ws1:
        ws1.send_json({"type": "chat", "message": "长回答"})
        events1 = _receive_until(ws1, lambda e: e["type"] == "content_delta")
        session_id = events1[0]["session_id"]
        last_seq = events1[-1]["seq"]
    # ws1 断开（回合后台继续，阻塞在 release）
    with _authed_ws(ws_client) as ws2:
        ws2.send_json({"type": "resume", "session_id": session_id, "after_seq": last_seq})
        # 尚无新事件（回合仍阻塞）——不空转等待；先放行回合
        release.set()
        events2 = _receive_until(ws2, lambda e: e["type"] == "done", limit=100)
    # 补发事件从断点连续（无重复无缺口）
    seqs2 = [e["seq"] for e in events2 if e["seq"]]
    assert seqs2[0] == last_seq + 1
    assert seqs2 == list(range(last_seq + 1, seqs2[-1] + 1))
    assert events2[-1]["type"] == "done"
    assert events2[-1]["payload"]["response"] == "第一块第二块"


async def test_resume_finished_synthesized_done(ws_client):
    install_scripted(lambda: ScriptedLLM([ScriptedStep(chunks=["已完成回答"])]))
    session_id = None
    with _authed_ws(ws_client) as ws1:
        ws1.send_json({"type": "chat", "message": "问题"})
        events1 = _receive_until(ws1, lambda e: e["type"] == "done")
        session_id = events1[0]["session_id"]
    # 等回合完全收尾（迁入 _finished）后，模拟 LRU 淘汰/服务重启：
    # 清空内存缓冲 → resume 走会话快照合成路径
    import time

    runtime = ws_client.app.state.runtime
    for _ in range(100):
        if not runtime._executions:
            break
        time.sleep(0.05)
    runtime._finished.clear()
    with _authed_ws(ws_client) as ws2:
        ws2.send_json({"type": "resume", "session_id": session_id})
        events2 = _receive_until(ws2, lambda e: e["type"] == "done")
    done = events2[-1]
    assert done["payload"]["synthesized"] is True
    assert done["payload"]["response"] == "已完成回答"


async def test_resume_empty_session_is_not_an_error(ws_client):
    """空会话 resume 不是故障：刚打开一条学习路径的聊天就是这样，用户还没开口。

    「从学习看板点进聊天」现在**不跑回合**（第一句由用户自己打），所以 attach 后
    必然 resume 一个零消息会话。这里以前回一条不可恢复的 error，前端把它当顶部
    红条弹出来（`useChat` 的 topError），等于每次进路径都报一次假故障。
    """
    install_scripted(lambda: ScriptedLLM([ScriptedStep(chunks=["好，我们从向量开始。"])]))
    empty = ws_client.post("/api/v1/sessions", json={"capability": "mastery_path"}).json()
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "resume", "session_id": empty["id"]})
        # 空会话没有可回放的东西：直接接着说话，一条 error 都不该混进来
        ws.send_json({"type": "chat", "session_id": empty["id"], "message": "继续"})
        events = _receive_until(ws, lambda e: e["type"] == "done")
    assert [e for e in events if e["type"] == "error"] == []
    assert events[0]["type"] == "turn_start"  # resume 不留痕，回合照常起


async def test_unknown_type_error(ws_client):
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "bogus"})
        event = ws.receive_json()
        assert event["type"] == "error"
        assert event["payload"]["recoverable"] is False


async def test_turn_start_reports_effective_model(ws_client):
    """§6.10：turn_start 的 model 是生效值——当回合报显式选择，之后的回合报会话里存的。"""
    install_scripted(lambda: ScriptedLLM([ScriptedStep(chunks=["回答"])]))
    with _authed_ws(ws_client) as ws:
        ws.send_json(
            {
                "type": "chat",
                "session_id": "sess-ws-model",
                "message": "一",
                "model": "kimi:kimi-k2",
            }
        )
        events = _receive_until(ws, lambda e: e["type"] == "done")
    assert events[0]["payload"]["model"] == "kimi:kimi-k2"

    # done 先发、会话互斥在收尾时才解除：不等它，下一发会被挡成 busy error 帧
    import time

    runtime = ws_client.app.state.runtime
    for _ in range(100):
        if runtime.active_turn_for("sess-ws-model") is None:
            break
        time.sleep(0.05)

    # 新连接、不带 model：沿用会话里的选择（粘性）
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "chat", "session_id": "sess-ws-model", "message": "二"})
        events = _receive_until(ws, lambda e: e["type"] == "done")
    assert events[0]["payload"]["model"] == "kimi:kimi-k2"


async def test_invalid_model_ref_returns_error_frame(ws_client):
    """坏 model 引用 fail-fast 成 error 帧，连接不断（后续消息照常处理）。"""
    with _authed_ws(ws_client) as ws:
        ws.send_json({"type": "chat", "message": "问题", "model": "nope:x"})
        event = ws.receive_json()
        assert event["type"] == "error"
        assert "未知模型引用" in event["payload"]["message"]

        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "heartbeat"


async def _wait_turn_settled(ws_client, session_id: str, *, turn_id: str | None = None) -> None:
    """done 先发、落库在收尾时完成：不等它，读会话会读到半截。

    turn_id 是「刚发起、还没跑起来」的回合要传的：start_turn 只建后台任务，
    活跃标记由任务开跑（先 await 一次 ensure_session）时才登记——POST 刚返回
    就去等「已空闲」，会在标记登记前当场放行，把整个回合漏过去。本地磁盘快、
    登记先完成，所以只在 CI 红。给了 turn_id 就认任务本身（落库在任务返回前
    完成），不看标记。
    """
    import time

    runtime = ws_client.app.state.runtime
    if turn_id is not None:
        execution = runtime._executions.get(turn_id)
        assert execution is not None, f"回合 {turn_id} 不在运行时里"
        assert execution.task is not None
        for _ in range(400):  # 10s
            if execution.task.done():
                return
            time.sleep(0.025)
        raise AssertionError("回合未在预期时间内收尾")
    for _ in range(100):
        if runtime.active_turn_for(session_id) is None:
            return
        time.sleep(0.05)
    raise AssertionError("回合未在预期时间内收尾")


async def test_regenerate_keeps_capability(ws_client, repo_prompts):
    """§6.4/§6.8：学习路径会话点「重新生成」还是学习路径，不会悄悄退回聊天。

    脚本给 2 步（两回合各一次循环调用）：重新生成若走成 chat 也消耗 1 步，
    但落库的 capability 会被回写成 chat——能力断言会红。
    """
    texts = ["第一回合产出", "第二回合产出"]
    scripted = ScriptedLLM([ScriptedStep(chunks=[text]) for text in texts])
    install_scripted(lambda: scripted)
    with _authed_ws(ws_client) as ws:
        ws.send_json(
            {
                "type": "chat",
                "session_id": "sess-mastery-regen",
                "message": "继续学习",
                "capability": "mastery_path",
                "language": "zh",
            }
        )
        events = _receive_until(ws, lambda e: e["type"] == "done")
    session_id = events[0]["session_id"]
    await _wait_turn_settled(ws_client, session_id)

    resp = ws_client.post(f"/api/v1/sessions/{session_id}/regenerate")
    assert resp.status_code == 200, resp.text
    await _wait_turn_settled(ws_client, session_id, turn_id=resp.json()["turn_id"])

    assert scripted.exhausted  # 两回合各一次循环调用，2 步正好用尽
    detail = ws_client.get(f"/api/v1/sessions/{session_id}").json()
    assert detail["capability"] == "mastery_path"
    assistant = [m for m in detail["messages"] if m["role"] == "assistant"]
    assert assistant
    assert "第二回合产出" in assistant[-1]["content"]


async def test_old_session_capability_falls_back_to_chat(ws_client):
    """已下线能力的历史会话（解题/出题，2026-10-03 删除）：入口回落 chat，不撞未知能力。

    库里存着 capability=deep_solve 的老会话，点「重新生成」走 session_capability——
    不回落的话编排器会以「未知能力」拒掉这一回合。
    """
    created = ws_client.post("/api/v1/sessions", json={"capability": "deep_solve"})
    assert created.status_code == 200, created.text
    session_id = created.json()["id"]
    runtime = ws_client.app.state.runtime
    assert await runtime.session_capability(session_id) == "chat"
    # 回落只发生在读取时，不篡改会话里记着的历史值
    detail = ws_client.get(f"/api/v1/sessions/{session_id}").json()
    assert detail["capability"] == "deep_solve"
