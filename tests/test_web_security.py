"""§11.5 Web 安全：CORS 来源读设置、WS 同源校验、首帧一次性握手令牌。"""

import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nnnu.api import security
from nnnu.api.main import create_app


@pytest.fixture(autouse=True)
def _reset_tokens():
    security.reset_ws_tokens()
    yield
    security.reset_ws_tokens()


@pytest.fixture
def ws_client(tmp_home):
    app = create_app()
    with TestClient(app) as client:
        yield client, tmp_home


def _write_network(tmp_home, values: dict) -> None:
    settings_dir = tmp_home / "data" / "user" / "settings"
    settings_dir.mkdir(parents=True, exist_ok=True)
    (settings_dir / "network.json").write_text(json.dumps(values), encoding="utf-8")


def test_cors_origins_follow_settings(tmp_home):
    _write_network(tmp_home, {"cors_origins": ["http://allowed.example:3800"]})
    app = create_app()
    with TestClient(app) as client:
        ok = client.get("/api/v1/health", headers={"Origin": "http://allowed.example:3800"})
        assert ok.headers.get("access-control-allow-origin") == "http://allowed.example:3800"
        blocked = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in blocked.headers


def test_cors_defaults_to_loopback(tmp_home):
    app = create_app()
    with TestClient(app) as client:
        ok = client.get("/api/v1/health", headers={"Origin": "http://localhost:3782"})
        assert ok.headers.get("access-control-allow-origin") == "http://localhost:3782"
        blocked = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in blocked.headers


def test_origin_allowed_rules():
    # 非浏览器客户端不带 Origin：放行，交给握手令牌
    assert security.origin_allowed("", "", origins=["http://localhost:3782"])
    assert not security.origin_allowed(
        "https://evil.example", "127.0.0.1:8001", origins=["http://localhost:3782"]
    )
    # 设置来源（大小写/尾斜杠容错）
    assert security.origin_allowed("HTTP://LOCALHOST:3782/", "", origins=["http://localhost:3782"])
    # 当前 Host 同源（反向代理可能转发外部 Host）
    assert security.origin_allowed(
        "https://chat.example", "chat.example", origins=["http://localhost:3782"]
    )
    # 本机前端端口兜底（Next 代理可能改写 Host；端口来自设置 frontend_port）
    assert security.origin_allowed(
        "http://localhost:3790", "127.0.0.1:8002", origins=[], frontend_port=3790
    )
    assert not security.origin_allowed(
        "http://localhost:9999", "127.0.0.1:8002", origins=[], frontend_port=3790
    )


def test_ws_token_endpoint_and_expiry(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(security.time, "monotonic", lambda: now[0])
    token = security.issue_ws_token(ttl_s=5)
    assert security.consume_ws_token(token) is True
    assert security.consume_ws_token(token) is False  # 一次性

    expiring = security.issue_ws_token(ttl_s=5)
    now[0] += 6
    assert security.consume_ws_token(expiring) is False


def test_ws_endpoint_issues_tokens(ws_client):
    client, _ = ws_client
    response = client.get("/api/v1/ws-token")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["token"], str) and len(body["token"]) >= 20
    assert body["expires_in"] >= 1


def test_ws_requires_handshake_token(ws_client):
    client, _ = ws_client
    # 第一帧不是 auth → 1008 断开
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"type": "chat", "message": "偷跑"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 1008

    # 假令牌同样拒
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"type": "auth", "token": "not-a-real-token"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 1008


def test_ws_token_is_single_use(ws_client):
    client, _ = ws_client
    token = client.get("/api/v1/ws-token").json()["token"]
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"type": "auth", "token": token})
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "heartbeat"

    # 同一个令牌重放：服务端已作废
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"type": "auth", "token": token})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 1008


def test_ws_rejects_cross_origin(ws_client):
    client, _ = ws_client
    token = client.get("/api/v1/ws-token").json()["token"]
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(
            "/api/v1/ws", headers={"origin": "https://evil.example"}
        ) as ws:
            ws.send_json({"type": "auth", "token": token})
            ws.receive_json()
    assert exc.value.code == 1008

    # 白名单来源 + 有效令牌正常连上
    token = client.get("/api/v1/ws-token").json()["token"]
    with client.websocket_connect("/api/v1/ws", headers={"origin": "http://localhost:3782"}) as ws:
        ws.send_json({"type": "auth", "token": token})
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "heartbeat"


def test_run_server_env_overrides(monkeypatch):
    from nnnu.api import run_server

    monkeypatch.setenv("NNNU_BACKEND_PORT", "9001")
    monkeypatch.setenv("NNNU_HOST", "127.0.0.1")
    assert run_server._backend_port() == 9001
    assert run_server._bind_host() == "127.0.0.1"
    monkeypatch.delenv("NNNU_BACKEND_PORT")
    monkeypatch.delenv("NNNU_HOST")
    assert run_server._bind_host() == "0.0.0.0"
