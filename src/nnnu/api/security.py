"""Web 安全公共口（§11.5）：CORS 来源解析、WS 同源判断与一次性握手令牌。

- CORS 来源读设置区 `network.cors_origins`（effect=restart；改完重启后端生效），
  读不到时回退本机默认来源；
- WS 同源校验：浏览器带 Origin 时，只接受 configured origins、当前 Host 同源、
  以及本机前端端口的来源（Next 代理可能改写 Host，设置里的 frontend_port 兜底）；
  非浏览器客户端不带 Origin，仍必须通过下一道握手令牌；
- 首帧握手令牌：`GET /api/v1/ws-token` 发一个短期、一次性、进程内效验的随机令牌，
  建连后第一帧必须是 `{"type":"auth","token":...}`，否则 1008 断开。令牌不放
  查询串（避免进访问日志），也不落盘。
"""

from __future__ import annotations

import secrets
import time
from urllib.parse import urlparse

from nnnu.services.settings.service import get_settings_service

# §11.5 默认只允许本机前端来源
DEFAULT_CORS_ORIGINS: list[str] = [
    "http://localhost:3782",
    "http://127.0.0.1:3782",
]

WS_TOKEN_TTL_S = 60.0
WS_TOKEN_MAX = 256
_ws_tokens: dict[str, float] = {}


def configured_cors_origins() -> list[str]:
    """设置区 network.cors_origins（规范化去尾斜杠）；读不到/全空回退默认本机来源。"""
    try:
        raw = get_settings_service().load_area("network").get("cors_origins")
        if isinstance(raw, list):
            cleaned = [str(item).strip().rstrip("/") for item in raw if str(item).strip()]
            if cleaned:
                return cleaned
    except Exception:
        # 设置服务未就绪/文件损坏：宁可回退最严格的本机默认，也不放行任意来源
        pass
    return list(DEFAULT_CORS_ORIGINS)


def is_loopback_origin(origin: str) -> bool:
    """来源主机是不是本机（localhost / 127.0.0.1 / ::1）。"""
    try:
        host = (urlparse(origin).hostname or "").lower()
    except ValueError:
        return False
    return host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def origin_allowed(
    origin: str,
    host: str = "",
    *,
    origins: list[str] | None = None,
    frontend_port: int | None = None,
) -> bool:
    """WS 同源校验：不带 Origin（非浏览器客户端）放行，交给握手令牌；带了就必须在白名单。"""
    candidate = (origin or "").strip().rstrip("/").lower()
    if not candidate:
        return True
    allowed = {
        str(item).strip().rstrip("/").lower()
        for item in (origins if origins is not None else configured_cors_origins())
        if str(item).strip()
    }
    host_value = (host or "").strip().lower()
    if host_value:
        allowed.add(f"http://{host_value}")
        allowed.add(f"https://{host_value}")
    if frontend_port is None:
        try:
            frontend_port = int(
                get_settings_service().load_area("network").get("frontend_port") or 3782
            )
        except Exception:
            frontend_port = 3782
    for loopback in ("localhost", "127.0.0.1"):
        allowed.add(f"http://{loopback}:{frontend_port}")
        allowed.add(f"https://{loopback}:{frontend_port}")
    return candidate in allowed


def _purge_expired(now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    for token in [key for key, expires_at in _ws_tokens.items() if expires_at <= now]:
        _ws_tokens.pop(token, None)


def issue_ws_token(*, ttl_s: float = WS_TOKEN_TTL_S) -> str:
    """发一个一次性短期令牌；超过上限时挤掉最早签发的那批。"""
    _purge_expired()
    token = secrets.token_urlsafe(32)
    _ws_tokens[token] = time.monotonic() + max(1.0, ttl_s)
    while len(_ws_tokens) > WS_TOKEN_MAX:
        _ws_tokens.pop(next(iter(_ws_tokens)))
    return token


def consume_ws_token(token: str) -> bool:
    """校验并作废令牌（单次有效）；过期或不存在一律 False。"""
    _purge_expired()
    expires_at = _ws_tokens.pop(token, None) if token else None
    return expires_at is not None and expires_at > time.monotonic()


def reset_ws_tokens() -> None:
    """清空令牌表（测试用）。"""
    _ws_tokens.clear()


__all__ = [
    "DEFAULT_CORS_ORIGINS",
    "WS_TOKEN_MAX",
    "WS_TOKEN_TTL_S",
    "configured_cors_origins",
    "consume_ws_token",
    "is_loopback_origin",
    "issue_ws_token",
    "origin_allowed",
    "reset_ws_tokens",
]
