"""微信渠道（§7.11 P13）：iLink 扫码登录 + 长轮询收消息。

走微信 iLink Bot 网关（`ilinkai.weixin.qq.com`）：伴侣页点「扫码登录」拿二维码，
微信确认后把 `bot_token` 写进 user-secrets（不落 partner.json），随后后台
`getupdates` 长轮询收私聊消息，回复用 `sendmessage` 并回显该会话最新的
`context_token`——这是 iLink 把回复送回对应用户的凭据。

本期只接私聊：群聊依赖 room/session 语义，等有实机再补。图片/文件先给占位提示；
语音优先用微信自带的 ASR 文本，没有文本才提示暂不支持。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from nnnu.services.partners.channels.plaintext import chunks, to_plain
from nnnu.services.partners.runtime import InboundMessage, OutboundMessage, PartnerRuntime
from nnnu.services.partners.service import (
    PartnerInvalid,
    PartnerNotFound,
    PartnerService,
    get_partner_service,
)
from nnnu.services.partners.spec import ChannelConfigInput, Partner
from nnnu.services.secrets.store import SecretsStore, get_secrets_store
from nnnu.services.settings.atomic import atomic_write_json

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
CHANNEL_VERSION = "2.2.0"
ILINK_APP_ID = "bot"
#: (2 << 16) | (2 << 8)：iLink 客户端版本号，服务端只认这个整数形式
CLIENT_VERSION = (2 << 16) | (2 << 8)
LONG_POLL_TIMEOUT = 45.0
API_TIMEOUT = 15.0
QR_TIMEOUT = 20.0
#: 中文 UTF-8 三字节；1000 字约 3KB，短于微信单条消息上限
WEIXIN_TEXT_LIMIT = 1000
#: 连续切段时稍等一下，避免触发 iLink 的频率限制
CHUNK_DELAY = 0.5
SESSION_EXPIRED_ERRCODE = -14
RATE_LIMIT_ERRCODE = -2
SEEN_MESSAGE_MEMORY = 300
CONTEXT_FILE = "weixin_contexts.json"
CURSOR_FILE = "weixin_cursor.json"

ITEM_TEXT = 1
ITEM_IMAGE = 2
ITEM_VOICE = 3
ITEM_FILE = 4
ITEM_VIDEO = 5
MSG_TYPE_USER = 1
MSG_TYPE_BOT = 2
MSG_STATE_FINISH = 2

_TERMINAL_STATUSES = {"confirmed", "expired", "verify_code_blocked", "binded_redirect", "error"}


class WeixinError(RuntimeError):
    """微信渠道操作失败（消息直接给用户看）。"""


class WeixinTimeout(WeixinError):
    """长轮询到点没消息：正常现象，不算失败。"""


class WeixinLoginRequired(WeixinError):
    """还没开始扫码：前端应先让用户点「获取二维码」。"""


@dataclass(slots=True)
class LoginState:
    qrcode: str
    qr_url: str
    qr_image: str
    base_url: str
    status: str = "wait"
    verify_needed: bool = False
    error: str = ""
    updated_at: float = field(default_factory=time.time)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _random_wechat_uin() -> str:
    """iLink 要求每个请求带一个 base64(随机 uint32) 的 X-WECHAT-UIN。"""
    import secrets as random_secrets
    import struct

    value = struct.unpack(">I", random_secrets.token_bytes(4))[0]
    return base64.b64encode(str(value).encode("utf-8")).decode("ascii")


def _headers(token: str = "", route_tag: str = "") -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN": _random_wechat_uin(),
        "iLink-App-Id": ILINK_APP_ID,
        "iLink-App-ClientVersion": str(CLIENT_VERSION),
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if route_tag:
        headers["SKRouteTag"] = route_tag
    return headers


def _qr_data_url(data: str) -> str:
    """后端把扫码地址画成 SVG data URL，前端直接当图片显示。"""
    if data.startswith("data:image/"):
        return data
    try:
        import qrcode
        from qrcode.image.svg import SvgPathImage

        image = qrcode.make(data, image_factory=SvgPathImage)
        return "data:image/svg+xml;base64," + base64.b64encode(image.to_string()).decode("ascii")
    except Exception:
        logger.warning("生成微信登录二维码失败，前端可退回显示 qr_url", exc_info=True)
        return ""


def inbound_from_weixin(
    partner_id: str, message: Mapping[str, Any], *, own_id: str = ""
) -> InboundMessage | None:
    """一条 iLink 私聊消息 → 标准入站消息；群聊/机器人自己返回 None。"""
    sender_id = str(message.get("from_user_id") or "").strip()
    if not sender_id or sender_id == own_id:
        return None
    if _as_int(message.get("message_type")) == MSG_TYPE_BOT:
        return None
    room_id = str(message.get("room_id") or message.get("chat_room_id") or "").strip()
    to_user_id = str(message.get("to_user_id") or "").strip()
    if room_id or (own_id and to_user_id and to_user_id != own_id):
        # 群聊回复还要处理 room/session，本期只接私聊，别把群消息塞进私聊会话
        return None

    texts: list[str] = []
    attachments: list[dict[str, Any]] = []
    items = message.get("item_list")
    for raw_item in items if isinstance(items, list) else []:
        item = _as_dict(raw_item)
        item_type = _as_int(item.get("type"))
        if item_type == ITEM_TEXT:
            text_item = _as_dict(item.get("text_item"))
            text = str(text_item.get("text") or "")
            ref = _as_dict(item.get("ref_msg"))
            title = str(ref.get("title") or "")
            if text and title:
                text = f"[引用：{title}]\n{text}"
            if text:
                texts.append(text)
        elif item_type == ITEM_VOICE:
            voice_item = _as_dict(item.get("voice_item"))
            transcript = str(voice_item.get("text") or "").strip()
            texts.append(transcript or "[语音，暂不支持转写]")
        elif item_type == ITEM_IMAGE:
            texts.append("[图片]")
            attachments.append({"type": "image"})
        elif item_type == ITEM_FILE:
            file_item = _as_dict(item.get("file_item"))
            name = str(file_item.get("file_name") or file_item.get("filename") or "").strip()
            texts.append(f"[文件：{name}]" if name else "[文件]")
        elif item_type == ITEM_VIDEO:
            texts.append("[视频]")

    text = "\n".join(item for item in texts if item).strip()
    if not text and not attachments:
        return None
    sender_name = str(message.get("sender_name") or message.get("nickname") or "")
    return InboundMessage(
        partner_id=partner_id,
        channel="weixin",
        conversation=f"private:{sender_id}",
        sender_id=sender_id,
        text=text,
        sender_name=sender_name,
        conversation_name=sender_name or sender_id,
        message_id=str(message.get("message_id") or ""),
        is_group=False,
        mentioned=True,
        attachments=attachments,
    )


def _error_summary(data: Mapping[str, Any]) -> str:
    ret = _as_int(data.get("ret"))
    errcode = _as_int(data.get("errcode"))
    if ret in (None, 0) and errcode in (None, 0):
        return ""
    return str(data.get("errmsg") or data.get("msg") or f"ret={ret} errcode={errcode}").strip()


def _is_session_expired(data: Mapping[str, Any]) -> bool:
    ret = _as_int(data.get("ret"))
    errcode = _as_int(data.get("errcode"))
    if ret == SESSION_EXPIRED_ERRCODE or errcode == SESSION_EXPIRED_ERRCODE:
        return True
    # iLink 有时把过期会话报成 -2 + "unknown error"（不是真的限频）
    errmsg = str(data.get("errmsg") or "").strip().lower()
    return (
        ret == RATE_LIMIT_ERRCODE or errcode == RATE_LIMIT_ERRCODE
    ) and errmsg == "unknown error"


class WeixinAdapter:
    """iLink 微信渠道：扫码登录、长轮询入站、text 出站。"""

    kind = "weixin"

    def __init__(
        self,
        *,
        runtime: PartnerRuntime,
        partners: PartnerService | None = None,
        secrets: SecretsStore | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._runtime = runtime
        self._partners = partners or get_partner_service()
        self._secrets = secrets or get_secrets_store()
        self._client = client
        self._owns_client = client is None
        self._logins: dict[str, LoginState] = {}
        self._pollers: dict[str, asyncio.Task] = {}
        self._inbound_tasks: set[asyncio.Task] = set()
        self._contexts: dict[str, dict[str, str]] = {}
        self._cursors: dict[str, str] = {}
        self._seen: dict[str, deque[str]] = {}
        self._expired: dict[str, str] = {}
        self._closed = False

    # ---- 生命周期 ----

    def start(self) -> None:
        """进程启动时给已登录的伴侣拉起长轮询（不联网，失败只影响单个伴侣）。"""
        try:
            partners = self._partners.list()
        except Exception:
            logger.exception("读取伴侣列表失败，微信渠道不启动轮询")
            return
        for partner in partners:
            channel = partner.channel("weixin")
            if channel is not None and channel.enabled and self._token(partner.id):
                self._start_poller(partner.id)

    async def sync_channel(self, partner_id: str) -> None:
        """配置保存后对齐轮询：启用且有令牌就拉起，停用/没令牌就停掉。

        扫码登录自己会调 `_start_poller`；但用户在伴侣页手动停用再启用时没人替
        轮询收尾或重启，不在这里对齐就会一直空转到进程重启。
        """
        try:
            partner = self._partners.get(partner_id)
        except (PartnerNotFound, PartnerInvalid):
            await self._stop_poller(partner_id)
            return
        channel = partner.channel("weixin")
        if channel is None or not channel.enabled or not self._token(partner_id):
            await self._stop_poller(partner_id)
            return
        if not self._expired.get(partner_id):
            self._start_poller(partner_id)

    async def close(self) -> None:
        self._closed = True
        for partner_id in list(self._pollers):
            await self._stop_poller(partner_id)
        tasks = list(self._inbound_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    # ---- 扫码登录 ----

    async def start_login(self, partner_id: str) -> dict[str, Any]:
        partner = self._partners.get(partner_id)
        channel = partner.channel("weixin")
        if channel is None:
            raise PartnerInvalid("这个伴侣还没有配置微信渠道")
        base_url = self._base_url(partner)
        route_tag = str(channel.config.get("route_tag") or "")
        data = await self._get_json(
            base_url,
            "ilink/bot/get_bot_qrcode",
            params={"bot_type": "3"},
            route_tag=route_tag,
            timeout=QR_TIMEOUT,
        )
        error = _error_summary(data)
        if error:
            raise WeixinError(f"获取微信二维码失败：{error}")
        qrcode = str(data.get("qrcode") or "").strip()
        if not qrcode:
            raise WeixinError("微信没有返回二维码内容")
        qr_url = str(data.get("qrcode_img_content") or "").strip()
        state = LoginState(
            qrcode=qrcode,
            qr_url=qr_url,
            qr_image=_qr_data_url(qr_url or qrcode),
            base_url=base_url,
        )
        self._logins[partner_id] = state
        return self.login_view(partner_id)

    async def poll_login(self, partner_id: str, verify_code: str = "") -> dict[str, Any]:
        state = self._logins.get(partner_id)
        if state is None:
            raise WeixinLoginRequired("还没有开始扫码登录，请先获取二维码")
        if state.status in _TERMINAL_STATUSES:
            return self.login_view(partner_id)
        partner = self._partners.get(partner_id)
        channel = partner.channel("weixin")
        route_tag = str(channel.config.get("route_tag") or "") if channel else ""
        params: dict[str, str] = {"qrcode": state.qrcode}
        if verify_code.strip():
            params["verify_code"] = verify_code.strip()
        data = await self._get_json(
            state.base_url,
            "ilink/bot/get_qrcode_status",
            params=params,
            route_tag=route_tag,
            timeout=QR_TIMEOUT,
        )
        status = str(data.get("status") or "").strip()
        error = _error_summary(data)
        if status == "scaned_but_redirect":
            host = str(data.get("redirect_host") or "").strip()
            if host:
                state.base_url = host if host.startswith("http") else f"https://{host}"
            state.status = "scaned"
        elif status == "need_verifycode":
            state.status = "need_verifycode"
            state.verify_needed = True
            state.error = ""
        elif status == "verify_code_blocked":
            state.status = "verify_code_blocked"
            state.error = "验证码错误次数太多，请重新获取二维码"
        elif status == "binded_redirect":
            if str(data.get("bot_token") or "").strip():
                await self._activate_login(partner_id, state, data)
            else:
                state.status = "binded_redirect"
                state.error = "这个微信已经绑定过；旧登录失效时请重新扫码"
        elif status == "confirmed":
            await self._activate_login(partner_id, state, data)
        elif status == "expired":
            state.status = "expired"
            state.error = "二维码已过期，请重新获取"
        elif status:
            state.status = status
            state.error = ""
        elif error:
            state.status = "error"
            state.error = error
        else:
            state.status = "wait"
        state.updated_at = time.time()
        return self.login_view(partner_id)

    async def _activate_login(
        self, partner_id: str, state: LoginState, data: Mapping[str, Any]
    ) -> None:
        token = str(data.get("bot_token") or "").strip()
        bot_id = str(data.get("ilink_bot_id") or "").strip()
        if not token or not bot_id:
            raise WeixinError("微信扫码已确认，但没有返回 bot_token / ilink_bot_id")
        base_url = str(data.get("baseurl") or state.base_url).strip() or DEFAULT_BASE_URL
        domain = self._domain(partner_id)
        await self._stop_poller(partner_id)
        self._expired.pop(partner_id, None)
        self._clear_contexts(partner_id)
        self._secrets.set_active(domain, "weixin.token", token)
        try:
            await self._partners.update(
                partner_id,
                channels={
                    "weixin": ChannelConfigInput(
                        enabled=True,
                        config={"bot_id": bot_id, "base_url": base_url},
                    )
                },
            )
        except Exception:
            self._secrets.clear(domain, "weixin.token")
            raise
        state.status = "confirmed"
        state.error = ""
        state.base_url = base_url
        self._start_poller(partner_id)
        logger.info("微信伴侣 %s 扫码登录成功（bot=%s）", partner_id, bot_id)

    async def logout(self, partner_id: str) -> dict[str, Any]:
        partner = self._partners.get(partner_id)
        if partner.channel("weixin") is None:
            raise PartnerInvalid("这个伴侣还没有配置微信渠道")
        await self._stop_poller(partner_id)
        self._expired.pop(partner_id, None)
        self._logins.pop(partner_id, None)
        self._clear_contexts(partner_id)
        await self._partners.update(
            partner_id,
            channels={"weixin": ChannelConfigInput(enabled=False, config={"bot_id": ""})},
        )
        self._secrets.clear(self._domain(partner_id), "weixin.token")
        return await self.status(partner_id)

    def login_view(self, partner_id: str) -> dict[str, Any]:
        state = self._logins.get(partner_id)
        if state is None:
            return {
                "status": "idle",
                "qrcode": "",
                "qr_url": "",
                "qr_image": "",
                "verify_needed": False,
                "error": "",
            }
        return {
            "status": state.status,
            "qrcode": state.qrcode,
            "qr_url": state.qr_url,
            "qr_image": state.qr_image,
            "verify_needed": state.verify_needed,
            "error": state.error,
        }

    async def status(self, partner_id: str) -> dict[str, Any]:
        partner = self._partners.get(partner_id)
        channel = partner.channel("weixin")
        enabled = bool(channel and channel.enabled)
        token = self._token(partner_id)
        expired = self._expired.get(partner_id, "")
        logged_in = bool(enabled and token and not expired)
        poller = self._pollers.get(partner_id)
        return {
            "partner_id": partner_id,
            "enabled": enabled,
            "logged_in": logged_in,
            "bot_id": str((channel.config.get("bot_id") if channel else "") or ""),
            "status": "expired" if expired else ("connected" if logged_in else "logged_out"),
            "last_error": expired,
            "polling": bool(poller and not poller.done()),
            "login": self.login_view(partner_id),
        }

    # ---- 入站轮询 ----

    def _start_poller(self, partner_id: str) -> None:
        if self._closed:
            return
        current = self._pollers.get(partner_id)
        if current is not None and not current.done():
            return
        task = asyncio.create_task(self._poll_loop(partner_id), name=f"weixin-poll-{partner_id}")
        self._pollers[partner_id] = task

        def _done(finished: asyncio.Task) -> None:
            if self._pollers.get(partner_id) is finished:
                self._pollers.pop(partner_id, None)

        task.add_done_callback(_done)

    async def _stop_poller(self, partner_id: str) -> None:
        task = self._pollers.pop(partner_id, None)
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _poll_loop(self, partner_id: str) -> None:
        failures = 0
        while not self._closed:
            if self._expired.get(partner_id):
                return
            try:
                partner = self._partners.get(partner_id)
            except (PartnerNotFound, PartnerInvalid):
                return
            channel = partner.channel("weixin")
            if channel is None or not channel.enabled:
                return
            token = self._token(partner_id)
            if not token:
                return
            try:
                data = await self._post_json(
                    self._base_url(partner),
                    "ilink/bot/getupdates",
                    {"get_updates_buf": self._cursor(partner_id)},
                    token=token,
                    route_tag=str(channel.config.get("route_tag") or ""),
                    timeout=LONG_POLL_TIMEOUT,
                )
            except asyncio.CancelledError:
                raise
            except WeixinTimeout:
                continue
            except WeixinError as exc:
                failures += 1
                logger.warning("微信伴侣 %s 长轮询失败（%d/3）：%s", partner_id, failures, exc)
                await asyncio.sleep(30 if failures >= 3 else 2)
                if failures >= 3:
                    failures = 0
                continue
            error = _error_summary(data)
            if error:
                if _is_session_expired(data):
                    self._mark_expired(
                        partner_id, "微信登录已过期（errcode -14），请在伴侣页重新扫码"
                    )
                    return
                failures += 1
                logger.warning(
                    "微信伴侣 %s getupdates 返回错误（%d/3）：%s", partner_id, failures, error
                )
                await asyncio.sleep(30 if failures >= 3 else 2)
                if failures >= 3:
                    failures = 0
                continue
            failures = 0
            new_cursor = str(data.get("get_updates_buf") or "")
            if new_cursor:
                self._save_cursor(partner_id, new_cursor)
            await self._process_updates(partner_id, data)

    async def _process_updates(self, partner_id: str, data: Mapping[str, Any]) -> None:
        try:
            partner = self._partners.get(partner_id)
        except (PartnerNotFound, PartnerInvalid):
            return
        channel = partner.channel("weixin")
        own_id = str((channel.config.get("bot_id") if channel else "") or "")
        messages = data.get("msgs")
        seen = self._seen.setdefault(partner_id, deque(maxlen=SEEN_MESSAGE_MEMORY))
        for raw_message in messages if isinstance(messages, list) else []:
            message = _as_dict(raw_message)
            message_id = str(message.get("message_id") or "")
            if message_id and message_id in seen:
                continue
            inbound = inbound_from_weixin(partner_id, message, own_id=own_id)
            if inbound is None:
                continue
            if message_id:
                seen.append(message_id)
            context_token = str(message.get("context_token") or "").strip()
            if context_token:
                self._remember_context(partner_id, inbound.sender_id, context_token)
            task = asyncio.create_task(self._runtime.handle_inbound(inbound))
            self._inbound_tasks.add(task)
            task.add_done_callback(self._inbound_done)

    def _inbound_done(self, task: asyncio.Task) -> None:
        self._inbound_tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("微信入站处理失败", exc_info=(type(exc), exc, exc.__traceback__))

    # ---- 出站 ----

    async def send(self, partner: Partner, message: OutboundMessage) -> None:
        expired = self._expired.get(partner.id)
        if expired:
            raise WeixinError(expired)
        channel = partner.channel("weixin")
        if channel is None or not channel.enabled:
            raise WeixinError("伴侣的微信渠道没有启用")
        token = self._token(partner.id)
        if not token:
            raise WeixinError("微信还没登录：先在伴侣页扫码")
        target = self._target(message.conversation)
        context_token = self._context(partner.id, target)
        base_url = self._base_url(partner)
        route_tag = str(channel.config.get("route_tag") or "")
        parts = chunks(to_plain(message.text), WEIXIN_TEXT_LIMIT)
        for index, part in enumerate(parts):
            payload: dict[str, Any] = {
                "from_user_id": "",
                "to_user_id": target,
                "client_id": f"nnnu-{uuid.uuid4().hex}",
                "message_type": MSG_TYPE_BOT,
                "message_state": MSG_STATE_FINISH,
                "item_list": [{"type": ITEM_TEXT, "text_item": {"text": part}}],
            }
            if context_token:
                payload["context_token"] = context_token
            data = await self._post_json(
                base_url,
                "ilink/bot/sendmessage",
                {"msg": payload},
                token=token,
                route_tag=route_tag,
            )
            error = _error_summary(data)
            if error:
                if _is_session_expired(data):
                    self._mark_expired(
                        partner.id, "微信登录已过期（errcode -14），请在伴侣页重新扫码"
                    )
                    raise WeixinError(self._expired[partner.id])
                raise WeixinError(f"微信发消息失败：{error}")
            if index < len(parts) - 1:
                await asyncio.sleep(CHUNK_DELAY)

    @staticmethod
    def _target(conversation: str) -> str:
        kind, _, ident = conversation.partition(":")
        if kind != "private" or not ident:
            raise WeixinError(f"微信会话标识不认识：{conversation!r}")
        return ident

    def _mark_expired(self, partner_id: str, reason: str) -> None:
        self._expired[partner_id] = reason
        logger.warning("微信伴侣 %s 登录失效：%s", partner_id, reason)

    # ---- HTTP ----

    async def _get_json(
        self,
        base_url: str,
        endpoint: str,
        *,
        params: Mapping[str, str] | None = None,
        route_tag: str = "",
        timeout: float = API_TIMEOUT,
    ) -> dict[str, Any]:
        url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        try:
            response = await self._http().get(
                url, params=params, headers=_headers(route_tag=route_tag), timeout=timeout
            )
        except httpx.TimeoutException as exc:
            raise WeixinTimeout(f"微信接口 {endpoint} 超时") from exc
        except httpx.HTTPError as exc:
            raise WeixinError(f"连不上微信服务器：{exc}") from exc
        return _read_json(response, endpoint)

    async def _post_json(
        self,
        base_url: str,
        endpoint: str,
        payload: Mapping[str, Any],
        *,
        token: str,
        route_tag: str = "",
        timeout: float = API_TIMEOUT,
    ) -> dict[str, Any]:
        url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        body = {**payload, "base_info": {"channel_version": CHANNEL_VERSION}}
        try:
            response = await self._http().post(
                url,
                json=body,
                headers=_headers(token=token, route_tag=route_tag),
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise WeixinTimeout(f"微信接口 {endpoint} 超时") from exc
        except httpx.HTTPError as exc:
            raise WeixinError(f"连不上微信服务器：{exc}") from exc
        return _read_json(response, endpoint)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=API_TIMEOUT, follow_redirects=True)
        return self._client

    # ---- 文件与小工具 ----

    def _domain(self, partner_id: str) -> str:
        return f"partners-{partner_id}"

    def _token(self, partner_id: str) -> str:
        return self._secrets.get(self._domain(partner_id), "weixin.token") or ""

    @staticmethod
    def _base_url(partner: Partner) -> str:
        channel = partner.channel("weixin")
        value = str((channel.config.get("base_url") if channel else "") or "").strip()
        return (value or DEFAULT_BASE_URL).rstrip("/")

    @staticmethod
    def _partner_dir(partners: PartnerService, partner_id: str):
        return partners.workspace_dir(partner_id).parent

    def _contexts_file(self, partner_id: str):
        return self._partner_dir(self._partners, partner_id) / CONTEXT_FILE

    def _cursor_file(self, partner_id: str):
        return self._partner_dir(self._partners, partner_id) / CURSOR_FILE

    def _context(self, partner_id: str, user_id: str) -> str:
        contexts = self._contexts.get(partner_id)
        if contexts is None:
            contexts = self._load_contexts(partner_id)
            self._contexts[partner_id] = contexts
        return contexts.get(user_id, "")

    def _remember_context(self, partner_id: str, user_id: str, context_token: str) -> None:
        contexts = self._contexts.setdefault(partner_id, self._load_contexts(partner_id))
        contexts[user_id] = context_token
        try:
            atomic_write_json(
                self._contexts_file(partner_id),
                {"contexts": contexts},
                chmod=0o600,
            )
        except OSError:
            logger.warning("微信 context_token 写盘失败（内存里仍然可用）", exc_info=True)

    def _load_contexts(self, partner_id: str) -> dict[str, str]:
        path = self._contexts_file(partner_id)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            logger.warning("微信 context_token 文件读不出来，按空处理：%s", path)
            return {}
        values = raw.get("contexts") if isinstance(raw, dict) else None
        if not isinstance(values, dict):
            return {}
        return {str(key): str(value) for key, value in values.items() if isinstance(value, str)}

    def _clear_contexts(self, partner_id: str) -> None:
        self._contexts.pop(partner_id, None)
        self._cursors.pop(partner_id, None)
        self._seen.pop(partner_id, None)
        for path in (self._contexts_file(partner_id), self._cursor_file(partner_id)):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("清理微信登录缓存失败：%s", path, exc_info=True)

    def _cursor(self, partner_id: str) -> str:
        if partner_id in self._cursors:
            return self._cursors[partner_id]
        path = self._cursor_file(partner_id)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            cursor = str(raw.get("get_updates_buf") or "") if isinstance(raw, dict) else ""
        except (OSError, ValueError):
            cursor = ""
        self._cursors[partner_id] = cursor
        return cursor

    def _save_cursor(self, partner_id: str, cursor: str) -> None:
        self._cursors[partner_id] = cursor
        try:
            atomic_write_json(self._cursor_file(partner_id), {"get_updates_buf": cursor})
        except OSError:
            logger.warning("微信同步游标写盘失败", exc_info=True)


def _read_json(response: httpx.Response, endpoint: str) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise WeixinError(
            f"微信接口 {endpoint} 返回了非 JSON（HTTP {response.status_code}）"
        ) from exc
    if response.status_code >= 400:
        raise WeixinError(f"微信接口 {endpoint} HTTP {response.status_code}")
    return data if isinstance(data, dict) else {}


__all__ = [
    "WeixinAdapter",
    "WeixinError",
    "WeixinLoginRequired",
    "inbound_from_weixin",
]
