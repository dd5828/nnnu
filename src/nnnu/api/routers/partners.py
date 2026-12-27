"""Partner 伴侣 REST（§7.11 P13）：配置、SOUL、渠道与 IM 会话。

- 渠道表单是 schema 驱动的：`GET /partners/channels/schema` 先声明字段，前端照着
  渲染，新增渠道只改 `services/partners/spec.py`；
- 渠道密钥只在保存时进来，读回只有掩码摘要（`secrets`），明文没有出口；
- 伴侣的 IM 会话不混进网页侧栏（`list_sessions` 只查 partner_id IS NULL），
  这里单独列，点开走既有的 `/sessions/{id}` 看消息；主人还能在这里代伴侣回一句，
  这句话按会话记录的渠道原样发到 IM，并记进同一条会话。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from nnnu.services.partners.channels.feishu import FeishuWebhookError
from nnnu.services.partners.channels.weixin import WeixinError, WeixinLoginRequired
from nnnu.services.partners.runtime import PartnerReplyFailed, PartnerReplyRejected
from nnnu.services.partners.service import (
    PartnerInvalid,
    PartnerNotFound,
    get_partner_service,
)
from nnnu.services.partners.spec import ChannelConfigInput

router = APIRouter()


def _error(status: int, code: str, message: str, *, recoverable: bool = False) -> JSONResponse:
    """§9.1 统一错误信封 {error:{code,message,recoverable}}。"""
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "recoverable": recoverable}},
    )


class PartnerCreateBody(BaseModel):
    """建伴侣：名字必填，其余都有默认；channels 的密钥字段也在 config 里。"""

    name: str
    model: str | None = None
    kb_ids: list[str] = Field(default_factory=list)
    kb_doc_ids: dict[str, list[str]] = Field(default_factory=dict)
    skill_names: list[str] = Field(default_factory=list)
    notebook_ids: list[str] = Field(default_factory=list)
    allowlist: list[str] = Field(default_factory=list)
    allow_first_sender: bool = False
    tools_enabled: list[str] = Field(default_factory=list)
    tools_disabled: list[str] = Field(default_factory=list)
    soul: str | None = None
    channels: dict[str, ChannelConfigInput] = Field(default_factory=dict)


class PartnerPatchBody(BaseModel):
    """改伴侣：字段缺席即不变；显式 null 清空（name 除外）。

    channels 按渠道名合并，值为 null 表示移除该渠道（连同它的密钥）。
    """

    name: str | None = None
    model: str | None = None
    kb_ids: list[str] | None = None
    kb_doc_ids: dict[str, list[str]] | None = None
    skill_names: list[str] | None = None
    notebook_ids: list[str] | None = None
    allowlist: list[str] | None = None
    allow_first_sender: bool | None = None
    tools_enabled: list[str] | None = None
    tools_disabled: list[str] | None = None
    soul: str | None = None
    channels: dict[str, ChannelConfigInput | None] | None = None


class PartnerReplyBody(BaseModel):
    """网页代回复的正文（原样发出去，不再过模型）。"""

    text: str = ""


# ---- 固定路径必须在 /{partner_id} 之前声明 ----


@router.get("/api/v1/partners/channels/schema")
async def channel_schema():
    """三种国内渠道的字段声明（类型/必填/默认值/是否密钥）。"""
    service = get_partner_service()
    return service.channel_schema()


@router.get("/api/v1/partners")
async def list_partners():
    """全部伴侣：配置 + 人格 + 渠道掩码视图。"""
    service = get_partner_service()
    return {"partners": [service.view(partner) for partner in service.list()]}


@router.post("/api/v1/partners")
async def create_partner(body: PartnerCreateBody):
    service = get_partner_service()
    try:
        partner = await service.create(
            name=body.name,
            model=body.model,
            kb_ids=body.kb_ids,
            kb_doc_ids=body.kb_doc_ids,
            skill_names=body.skill_names,
            notebook_ids=body.notebook_ids,
            allowlist=body.allowlist,
            allow_first_sender=body.allow_first_sender,
            tools_enabled=body.tools_enabled,
            tools_disabled=body.tools_disabled,
            soul=body.soul,
            channels=body.channels,
        )
    except PartnerInvalid as exc:
        # 校验消息是写给用户看的（名字为空 / 渠道缺必填项 / 字段类型不对），原样透出
        return _error(400, "partner_invalid", str(exc))
    return {"partner": service.view(partner)}


@router.get("/api/v1/partners/orphan-sessions")
async def list_orphan_partner_sessions(http_request: Request, limit: int = 50, offset: int = 0):
    """伴侣被删后还留在库里的 IM 会话（配置没了、聊天记录仍在）。"""
    service = get_partner_service()
    known = [partner.id for partner in service.list()]
    sessions = await http_request.app.state.runtime._sessions.list_orphan_partner_sessions(
        known, limit=limit, offset=offset
    )
    return {"sessions": [session.model_dump(mode="json") for session in sessions]}


@router.get("/api/v1/partners/{partner_id}")
async def get_partner(partner_id: str):
    service = get_partner_service()
    try:
        partner = service.get(partner_id)
    except PartnerNotFound as exc:
        return _error(404, "partner_not_found", str(exc))
    except PartnerInvalid as exc:
        return _error(400, "partner_invalid", str(exc))
    return {"partner": service.view(partner)}


@router.patch("/api/v1/partners/{partner_id}")
async def update_partner(partner_id: str, body: PartnerPatchBody, http_request: Request):
    service = get_partner_service()
    patch = body.model_dump(exclude_unset=True, exclude={"soul", "channels"})
    soul = body.soul if "soul" in body.model_fields_set else None
    channels = body.channels if "channels" in body.model_fields_set else None
    try:
        partner = await service.update(partner_id, patch=patch, soul=soul, channels=channels)
    except PartnerNotFound as exc:
        return _error(404, "partner_not_found", str(exc))
    except PartnerInvalid as exc:
        return _error(400, "partner_invalid", str(exc))
    # 微信是常驻长轮询：渠道刚被停用/启用时得让适配器立刻停/起，别等下次重启
    adapter = getattr(http_request.app.state, "weixin_adapter", None)
    if adapter is not None:
        await adapter.sync_channel(partner_id)
    return {"partner": service.view(partner)}


@router.delete("/api/v1/partners/{partner_id}")
async def delete_partner(partner_id: str, http_request: Request):
    """删伴侣：配置、人格、工作区、渠道密钥一起删（不可恢复）。"""
    service = get_partner_service()
    try:
        partner = await service.delete(partner_id)
    except PartnerNotFound as exc:
        return _error(404, "partner_not_found", str(exc))
    except PartnerInvalid as exc:
        return _error(400, "partner_invalid", str(exc))
    # 删完让微信适配器收掉这个伴侣的长轮询（读不到配置就按停处理）
    adapter = getattr(http_request.app.state, "weixin_adapter", None)
    if adapter is not None:
        await adapter.sync_channel(partner_id)
    return {"deleted": partner.id}


@router.post("/api/v1/partners/{partner_id}/channels/feishu/events")
async def feishu_events(partner_id: str, body: dict[str, Any], http_request: Request):
    """飞书事件回调（URL 验证与消息事件共用这个地址）。"""
    adapter = getattr(http_request.app.state, "feishu_adapter", None)
    if adapter is None:
        return _error(503, "feishu_unavailable", "飞书渠道还没装配")
    try:
        return await adapter.handle_webhook(partner_id, body)
    except FeishuWebhookError as exc:
        return _error(exc.status, "feishu_webhook_invalid", str(exc))


def _weixin_error(exc: Exception) -> JSONResponse:
    """微信渠道错误：配置问题回 4xx，网关/网络问题回 502 且可重试。"""
    if isinstance(exc, PartnerNotFound):
        return _error(404, "partner_not_found", str(exc))
    if isinstance(exc, PartnerInvalid):
        return _error(400, "partner_invalid", str(exc))
    if isinstance(exc, WeixinLoginRequired):
        return _error(400, "weixin_login_required", str(exc), recoverable=True)
    return _error(502, "weixin_unavailable", str(exc), recoverable=True)


@router.post("/api/v1/partners/{partner_id}/channels/weixin/qr")
async def weixin_start_qr(partner_id: str, http_request: Request):
    """取扫码登录二维码（同时把上一次的登录状态重置成 wait）。"""
    adapter = getattr(http_request.app.state, "weixin_adapter", None)
    if adapter is None:
        return _error(503, "weixin_unavailable", "微信渠道还没装配")
    try:
        return {"login": await adapter.start_login(partner_id)}
    except (PartnerNotFound, PartnerInvalid, WeixinError) as exc:
        return _weixin_error(exc)


@router.get("/api/v1/partners/{partner_id}/channels/weixin/qr")
async def weixin_poll_qr(partner_id: str, http_request: Request, verify_code: str = ""):
    """前端轮询扫码状态；需要验证码时带上 verify_code 再查。"""
    adapter = getattr(http_request.app.state, "weixin_adapter", None)
    if adapter is None:
        return _error(503, "weixin_unavailable", "微信渠道还没装配")
    try:
        return {"login": await adapter.poll_login(partner_id, verify_code)}
    except (PartnerNotFound, PartnerInvalid, WeixinError) as exc:
        return _weixin_error(exc)


@router.delete("/api/v1/partners/{partner_id}/channels/weixin/session")
async def weixin_logout(partner_id: str, http_request: Request):
    """退出微信登录：停轮询、清令牌与会话缓存、渠道置为停用。"""
    adapter = getattr(http_request.app.state, "weixin_adapter", None)
    if adapter is None:
        return _error(503, "weixin_unavailable", "微信渠道还没装配")
    try:
        return {"status": await adapter.logout(partner_id)}
    except (PartnerNotFound, PartnerInvalid, WeixinError) as exc:
        return _weixin_error(exc)


@router.get("/api/v1/partners/{partner_id}/channels/weixin/status")
async def weixin_status(partner_id: str, http_request: Request):
    """登录/轮询状态（伴侣页显示「已连接 / 已退出 / 登录过期」）。"""
    adapter = getattr(http_request.app.state, "weixin_adapter", None)
    if adapter is None:
        return _error(503, "weixin_unavailable", "微信渠道还没装配")
    try:
        return {"status": await adapter.status(partner_id)}
    except (PartnerNotFound, PartnerInvalid, WeixinError) as exc:
        return _weixin_error(exc)


@router.websocket("/api/v1/partners/{partner_id}/channels/qq/ws")
async def qq_reverse_ws(partner_id: str, websocket: WebSocket):
    """NapCat 反向 WebSocket：鉴权通过后接管连接，事件/回复都走这一条。"""
    adapter = getattr(websocket.app.state, "qq_adapter", None)
    if adapter is None:
        await websocket.close(code=1013)
        return
    reason = adapter.authenticate(
        partner_id,
        authorization=websocket.headers.get("authorization", ""),
        query_token=websocket.query_params.get("access_token", ""),
    )
    if reason is not None:
        # 握手前 close：NapCat 日志里会看到被拒绝的原因，比静默断开好排查
        await websocket.close(code=1008, reason=reason[:120])
        return
    await websocket.accept()
    await adapter.serve(partner_id, websocket)


@router.get("/api/v1/partners/{partner_id}/sessions")
async def list_partner_sessions(
    partner_id: str, http_request: Request, limit: int = 50, offset: int = 0
):
    """这个伴侣的 IM 会话（按最近活跃排）；消息详情走 `/sessions/{id}`。"""
    service = get_partner_service()
    try:
        partner = service.get(partner_id)
    except PartnerNotFound as exc:
        return _error(404, "partner_not_found", str(exc))
    except PartnerInvalid as exc:
        return _error(400, "partner_invalid", str(exc))
    sessions = await http_request.app.state.runtime._sessions.list_partner_sessions(
        partner_id, limit=limit, offset=offset
    )
    return {
        "partner_id": partner.id,
        "partner_name": partner.name,
        "sessions": [session.model_dump(mode="json") for session in sessions],
    }


@router.post("/api/v1/partners/{partner_id}/sessions/{session_id}/reply")
async def reply_partner_session(
    partner_id: str, session_id: str, body: PartnerReplyBody, http_request: Request
):
    """代伴侣回一句：原样发到这条会话的 IM 渠道，成功后作为 assistant 记入历史。"""
    runtime = getattr(http_request.app.state, "partner_runtime", None)
    if runtime is None:
        return _error(503, "partners_unavailable", "伴侣运行时还没装配")
    try:
        message = await runtime.reply_as_partner(partner_id, session_id, body.text)
    except PartnerNotFound as exc:
        return _error(404, "partner_not_found", str(exc))
    except (PartnerInvalid, PartnerReplyRejected) as exc:
        return _error(400, "partner_reply_invalid", str(exc))
    except PartnerReplyFailed as exc:
        # 没登录 / 没连上 / 平台报错：换一下再试可能就好，按上游故障回
        return _error(502, "partner_reply_failed", str(exc), recoverable=True)
    return {"message": message.model_dump(mode="json")}
