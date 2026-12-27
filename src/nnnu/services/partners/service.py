"""Partner 伴侣服务（§7.11 P13）：增删改查、SOUL.md、工作区与渠道凭据。

磁盘结构（§8.1）：

    data/partners/<pt-xxxxxxxx>/
        partner.json    伴侣配置（非密钥字段）
        SOUL.md         人格与行为约定，每回合注入
        workspace/      这个伴侣自己的文件区（附件/产出都落这里，不串台）

渠道密钥不落 partner.json：`data/system/user-secrets/partners-<id>.json`，
键名 `<渠道>.<字段>`。接口只回掩码摘要，明文没有读取出口（§5 配置铁律）。

所有写路径走一个 asyncio.Lock + 原子写：读-改-写撞上并发请求会丢配置，
而这份配置是用户手点的，丢了没人能还原。删伴侣会连同工作区一起删，落审计。
"""

from __future__ import annotations

import asyncio
import builtins
import json
import logging
import re
import shutil
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from nnnu.core.ids import new_id
from nnnu.runtime.home import get_data_root
from nnnu.services.audit import audit_log
from nnnu.services.partners.spec import (
    CHANNEL_KINDS,
    ChannelConfigInput,
    ChannelField,
    ChannelKind,
    Partner,
    PartnerChannel,
)
from nnnu.services.secrets.store import get_secrets_store
from nnnu.services.settings.atomic import atomic_write_json, atomic_write_text

logger = logging.getLogger(__name__)

PARTNER_ID_RE = re.compile(r"^pt-[0-9a-f]{8}$")
NAME_MAX_CHARS = 80
SOUL_MAX_CHARS = 20_000
PARTNER_FILE = "partner.json"
SOUL_FILE = "SOUL.md"
WORKSPACE_DIR = "workspace"

#: 建伴侣时的默认 SOUL：给一个能直接聊的起点，用户可随时改
DEFAULT_SOUL_TEMPLATE = """# {name}

你是我的私人学习伴侣，长期陪我学东西。

- 先听清我问什么，再回答；不清楚就反问一句。
- 讲知识先给直觉，再给细节，最后给一个能马上做的小练习。
- 不确定就说不确定，别编。
"""

#: PATCH 可改的字段（id / channels / 时间戳走各自路径）
_PATCHABLE = frozenset(
    {
        "name",
        "model",
        "kb_ids",
        "kb_doc_ids",
        "skill_names",
        "notebook_ids",
        "allowlist",
        "allow_first_sender",
        "tools_enabled",
        "tools_disabled",
    }
)


class PartnerNotFound(ValueError):
    """伴侣不存在（配置目录里没有这个 id）。"""


class PartnerInvalid(ValueError):
    """建/改伴侣时给的参数不成立（消息直接给用户看）。"""


class PartnerService:
    """伴侣配置与工作区的单一入口（路由、IM 入站、工具都走它）。"""

    def __init__(self, data_root: Path | None = None) -> None:
        self._data_root = data_root or get_data_root()
        self._lock = asyncio.Lock()
        self._secrets = get_secrets_store()

    # ---- 路径 ----

    @property
    def partners_root(self) -> Path:
        return self._data_root / "partners"

    def workspace_dir(self, partner_id: str) -> Path:
        """伴侣工作区路径（未建则返回路径，不创建）。"""
        return self._partner_dir(partner_id) / WORKSPACE_DIR

    def ensure_workspace(self, partner_id: str) -> Path:
        """确保工作区存在（入站收文件/启动渠道时调用）。"""
        path = self.workspace_dir(partner_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _partner_dir(self, partner_id: str) -> Path:
        if not PARTNER_ID_RE.fullmatch(partner_id or ""):
            # id 直接拼进路径：形状不对一律当不存在，不给路径穿越留口子
            raise PartnerNotFound(f"伴侣不存在：{partner_id}")
        return self.partners_root / partner_id

    @staticmethod
    def _secret_domain(partner_id: str) -> str:
        return f"partners-{partner_id}"

    @staticmethod
    def _secret_name(kind: str, key: str) -> str:
        return f"{kind}.{key}"

    # ---- 读 ----

    def list(self) -> list[Partner]:
        """全部伴侣（按创建时间排，界面上顺序稳定）。"""
        root = self.partners_root
        if not root.is_dir():
            return []
        items: list[Partner] = []
        for child in root.iterdir():
            if not child.is_dir() or not PARTNER_ID_RE.fullmatch(child.name):
                continue
            try:
                items.append(self._read_partner(child.name))
            except (PartnerNotFound, PartnerInvalid) as exc:
                # 单个目录坏了不该让整个列表打不开；日志留痕，界面少这一条
                logger.warning("跳过读不出来的伴侣配置 %s：%s", child.name, exc)
        items.sort(key=lambda item: (item.created_at, item.id))
        return items

    def get(self, partner_id: str) -> Partner:
        return self._read_partner(partner_id)

    def count(self) -> int:
        return len(self.list())

    def get_soul(self, partner_id: str) -> str:
        path = self._partner_dir(partner_id) / SOUL_FILE
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""
        except OSError as exc:
            raise PartnerInvalid(f"读取伴侣人格失败：{exc}") from exc

    def view(self, partner: Partner) -> dict[str, Any]:
        """对外视图：配置 + SOUL + 各渠道（密钥只给掩码摘要）。"""
        data = partner.model_dump(mode="json")
        data["soul"] = self.get_soul(partner.id)
        data["workspace"] = str(self.workspace_dir(partner.id))
        data["channels"] = self._channel_views(partner)
        return data

    def channel_schema(self) -> dict[str, Any]:
        """渠道字段 schema：前端据此自动渲染表单，不在页面里写死字段。"""
        return {
            "channels": [
                {
                    "kind": kind.id,
                    "display_name": kind.display_name,
                    "mode": kind.mode,
                    "fields": [
                        {
                            "key": field.key,
                            "type": field.type,
                            "label": field.label,
                            "label_key": field.label_key,
                            "description": field.description,
                            "required": field.required,
                            "default": field.default,
                            "choices": list(field.choices) if field.choices else None,
                        }
                        for field in kind.fields
                    ],
                }
                for kind in CHANNEL_KINDS.values()
            ],
            "soul_template": DEFAULT_SOUL_TEMPLATE,
        }

    # ---- 写 ----

    async def create(
        self,
        *,
        name: str,
        model: str | None = None,
        kb_ids: builtins.list[str] | None = None,
        kb_doc_ids: Mapping[str, builtins.list[str]] | None = None,
        skill_names: builtins.list[str] | None = None,
        notebook_ids: builtins.list[str] | None = None,
        allowlist: builtins.list[str] | None = None,
        allow_first_sender: bool = False,
        tools_enabled: builtins.list[str] | None = None,
        tools_disabled: builtins.list[str] | None = None,
        soul: str | None = None,
        channels: Mapping[str, ChannelConfigInput] | None = None,
    ) -> Partner:
        cleaned_name = _clean_name(name)
        now = time.time()
        async with self._lock:
            partner_id = new_id("pt")
            channel_map, secret_writes = self._prepare_channels(
                partner_id, channels or {}, existing={}
            )
            partner = Partner(
                id=partner_id,
                name=cleaned_name,
                model=_clean_optional(model),
                kb_ids=_clean_list(kb_ids),
                kb_doc_ids=_clean_doc_map(kb_doc_ids),
                skill_names=_clean_list(skill_names),
                notebook_ids=_clean_list(notebook_ids),
                allowlist=_clean_list(allowlist),
                allow_first_sender=bool(allow_first_sender),
                tools_enabled=_clean_list(tools_enabled),
                tools_disabled=_clean_list(tools_disabled),
                channels=channel_map,
                created_at=now,
                updated_at=now,
            )
            self._apply_secret_writes(partner_id, secret_writes)
            self._write_partner(partner)
            self.ensure_workspace(partner_id)
            soul_text = DEFAULT_SOUL_TEMPLATE.format(name=partner.name) if soul is None else soul
            self._write_soul(partner_id, soul_text)
        audit_log("partner_create", id=partner.id, name=partner.name)
        return partner

    async def update(
        self,
        partner_id: str,
        *,
        patch: Mapping[str, Any] | None = None,
        soul: str | None = None,
        channels: Mapping[str, ChannelConfigInput | None] | None = None,
    ) -> Partner:
        """改伴侣：patch 只带要改的字段；soul=None 表示不动人格。"""
        async with self._lock:
            partner = self.get(partner_id)
            data = partner.model_dump()
            for key, value in (patch or {}).items():
                if key not in _PATCHABLE:
                    raise PartnerInvalid(f"不能通过这个接口改字段 {key!r}")
                if key == "name":
                    value = _clean_name(value)
                elif key == "model":
                    value = _clean_optional(value)
                elif key == "kb_doc_ids":
                    value = _clean_doc_map(value)
                elif key == "allow_first_sender":
                    if not isinstance(value, bool):
                        raise PartnerInvalid("allow_first_sender 必须是布尔值")
                elif key in _PATCHABLE - {"name", "model", "kb_doc_ids", "allow_first_sender"}:
                    value = _clean_list(value)
                data[key] = value
            try:
                updated = Partner.model_validate(data)
            except ValidationError as exc:
                raise PartnerInvalid(f"伴侣配置不成立：{exc.errors()[0]['msg']}") from exc
            secret_writes: dict[str, str | None] = {}
            if channels is not None:
                updated.channels, secret_writes = self._prepare_channels(
                    partner_id, channels, existing=partner.channels
                )
            updated.updated_at = time.time()
            self._apply_secret_writes(partner_id, secret_writes)
            self._write_partner(updated)
            if soul is not None:
                self._write_soul(partner_id, soul)
        changed = sorted(set(patch or {}) | ({"soul"} if soul is not None else set()))
        audit_log("partner_update", id=partner_id, fields=changed)
        return updated

    async def permit_sender(self, partner_id: str, sender_id: str) -> bool:
        """判断发信人能不能聊；空名单 + allow_first_sender 时原子地锁定第一个人。

        判断与写入必须在同一把锁里：两条不同人的消息同时到达时，各自读到空名单、
        各自把自己加进去，allow_first_sender 就变成了「前两个人」。
        """
        sender = (sender_id or "").strip()
        if not sender:
            return False
        async with self._lock:
            partner = self.get(partner_id)
            if sender in partner.allowlist:
                return True
            if partner.allowlist:
                return False
            if not partner.allow_first_sender:
                return True
            partner.allowlist = [sender]
            partner.updated_at = time.time()
            self._write_partner(partner)
        audit_log("partner_allowlist_add", id=partner_id, sender=sender)
        return True

    async def add_allowlist_sender(self, partner_id: str, sender_id: str) -> Partner:
        """把指定发信人加进名单（管理动作）；已存在则原样返回。"""
        sender = (sender_id or "").strip()
        if not sender:
            raise PartnerInvalid("发信人 id 不能为空")
        async with self._lock:
            partner = self.get(partner_id)
            if sender in partner.allowlist:
                return partner
            partner.allowlist = [*partner.allowlist, sender]
            partner.updated_at = time.time()
            self._write_partner(partner)
        audit_log("partner_allowlist_add", id=partner_id, sender=sender)
        return partner

    async def delete(self, partner_id: str) -> Partner:
        """删伴侣：配置、SOUL、工作区、渠道密钥一起删（不可恢复，接口层需确认）。"""
        async with self._lock:
            partner = self.get(partner_id)
            try:
                shutil.rmtree(self._partner_dir(partner_id))
            except OSError as exc:
                raise PartnerInvalid(f"删除伴侣目录失败：{exc}") from exc
            self._secrets.clear_domain(self._secret_domain(partner_id))
        audit_log("partner_delete", id=partner_id, name=partner.name)
        return partner

    # ---- 渠道 ----

    def _prepare_channels(
        self,
        partner_id: str,
        payloads: Mapping[str, ChannelConfigInput | None],
        *,
        existing: Mapping[str, PartnerChannel],
    ) -> tuple[dict[str, PartnerChannel], dict[str, str | None]]:
        """校验并组装渠道配置；顺带收集密钥写入（校验全过才落盘）。

        payload 值为 None = 移除这个渠道（连同它的密钥）。
        """
        channels = dict(existing)
        writes: dict[str, str | None] = {}
        for kind, payload in payloads.items():
            spec = CHANNEL_KINDS.get(kind)
            if spec is None:
                raise PartnerInvalid(f"不认识的渠道 {kind!r}：取 {', '.join(CHANNEL_KINDS)} 之一")
            if payload is None:
                channels.pop(kind, None)
                for field in spec.fields:
                    if field.type == "secret":
                        writes[self._secret_name(kind, field.key)] = None
                continue
            channels[kind] = self._build_channel(
                partner_id, spec, channels.get(kind), payload, writes
            )
        return channels, writes

    def _build_channel(
        self,
        partner_id: str,
        spec: ChannelKind,
        current: PartnerChannel | None,
        payload: ChannelConfigInput,
        writes: dict[str, str | None],
    ) -> PartnerChannel:
        raw = dict(payload.config or {})
        known = {field.key for field in spec.fields}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise PartnerInvalid(f"渠道「{spec.display_name}」不认识的字段：{', '.join(unknown)}")
        domain = self._secret_domain(partner_id)
        config: dict[str, Any] = {}
        secrets: dict[str, str | None] = {}
        for field in spec.fields:
            if field.type == "secret":
                name = self._secret_name(spec.id, field.key)
                if field.key in raw:
                    value = raw[field.key]
                    if value is None or (isinstance(value, str) and not value.strip()):
                        secrets[field.key] = None
                        writes[name] = None
                    elif not isinstance(value, str):
                        raise PartnerInvalid(
                            f"渠道「{spec.display_name}」的 {_field_label(field)}必须是字符串"
                        )
                    elif self._is_masked(value, domain, name):
                        # 前端把掩码原样回传：不是要改密钥，保持原值
                        secrets[field.key] = self._secrets.get(domain, name)
                    else:
                        cleaned = value.strip()
                        secrets[field.key] = cleaned
                        writes[name] = cleaned
                else:
                    secrets[field.key] = self._secrets.get(domain, name)
                continue
            value = raw.get(field.key)
            if value is None and current is not None and field.key in current.config:
                value = current.config[field.key]
            if value is None:
                value = field.default
            config[field.key] = _check_field(spec, field, value)
        if payload.enabled:
            missing = [
                field
                for field in spec.fields
                if field.required and not _has_value(field, config, secrets)
            ]
            if missing:
                labels = "、".join(_field_label(field) for field in missing)
                raise PartnerInvalid(f"渠道「{spec.display_name}」还差必填项：{labels}")
        return PartnerChannel(kind=spec.id, enabled=bool(payload.enabled), config=config)

    def _is_masked(self, value: str, domain: str, name: str) -> bool:
        masked = self._secrets.summary(domain, name)["masked"]
        return isinstance(masked, str) and bool(masked) and value == masked

    def _apply_secret_writes(self, partner_id: str, writes: Mapping[str, str | None]) -> None:
        domain = self._secret_domain(partner_id)
        for name, value in writes.items():
            if value is None:
                self._secrets.clear(domain, name)
            else:
                self._secrets.set_active(domain, name, value)

    def _channel_views(self, partner: Partner) -> builtins.list[dict[str, Any]]:
        domain = self._secret_domain(partner.id)
        views: builtins.list[dict[str, Any]] = []
        for kind in CHANNEL_KINDS.values():
            stored = partner.channels.get(kind.id)
            config: dict[str, Any] = {}
            for field in kind.fields:
                if field.type == "secret":
                    continue
                if stored is not None and field.key in stored.config:
                    config[field.key] = stored.config[field.key]
                else:
                    config[field.key] = field.default
            views.append(
                {
                    "kind": kind.id,
                    "display_name": kind.display_name,
                    "mode": kind.mode,
                    "entrypoint": kind.entrypoint.format(partner_id=partner.id)
                    if kind.entrypoint
                    else "",
                    "enabled": bool(stored and stored.enabled),
                    "config": config,
                    "secrets": {
                        field.key: self._secrets.summary(
                            domain, self._secret_name(kind.id, field.key)
                        )
                        for field in kind.fields
                        if field.type == "secret"
                    },
                }
            )
        return views

    # ---- 文件 ----

    def _read_partner(self, partner_id: str) -> Partner:
        path = self._partner_dir(partner_id) / PARTNER_FILE
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise PartnerNotFound(f"伴侣不存在：{partner_id}") from exc
        except (OSError, ValueError) as exc:
            raise PartnerInvalid(f"伴侣配置读不出来（{partner_id}）：{exc}") from exc
        if not isinstance(payload, dict) or payload.get("id") != partner_id:
            raise PartnerInvalid(f"伴侣配置的 id 与目录对不上：{partner_id}")
        try:
            return Partner.model_validate(payload)
        except ValidationError as exc:
            raise PartnerInvalid(
                f"伴侣配置不成立（{partner_id}）：{exc.errors()[0]['msg']}"
            ) from exc

    def _write_partner(self, partner: Partner) -> None:
        directory = self._partner_dir(partner.id)
        directory.mkdir(parents=True, exist_ok=True)
        atomic_write_json(directory / PARTNER_FILE, partner.model_dump(mode="json"))

    def _write_soul(self, partner_id: str, soul: str) -> None:
        if len(soul) > SOUL_MAX_CHARS:
            raise PartnerInvalid(f"人格描述最多 {SOUL_MAX_CHARS} 字，当前 {len(soul)} 字")
        directory = self._partner_dir(partner_id)
        directory.mkdir(parents=True, exist_ok=True)
        atomic_write_text(directory / SOUL_FILE, soul)


# ================= 校验小工具 =================


def _clean_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PartnerInvalid("伴侣名字不能为空")
    cleaned = value.strip()
    if len(cleaned) > NAME_MAX_CHARS:
        raise PartnerInvalid(f"伴侣名字最多 {NAME_MAX_CHARS} 字")
    return cleaned


def _clean_optional(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PartnerInvalid("model 必须是字符串或 null")
    return value.strip() or None


def _clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise PartnerInvalid("这个字段必须是字符串列表")
    return [item.strip() for item in value if item.strip()]


def _clean_doc_map(value: Any) -> dict[str, list[str]]:
    """kb_id → 选定 doc_id 列表：去掉空项与空列表（空 = 整个库，不落盘）。"""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise PartnerInvalid("kb_doc_ids 必须是「知识库 id → 文档 id 列表」的映射")
    cleaned: dict[str, list[str]] = {}
    for raw_kb, raw_docs in value.items():
        if not isinstance(raw_kb, str) or not raw_kb.strip():
            raise PartnerInvalid("kb_doc_ids 的知识库 id 必须是非空字符串")
        if not isinstance(raw_docs, list) or any(not isinstance(item, str) for item in raw_docs):
            raise PartnerInvalid("kb_doc_ids 的每个值必须是字符串列表")
        docs = [item.strip() for item in raw_docs if item.strip()]
        if docs:
            # 去重但保留用户勾选顺序
            cleaned[raw_kb.strip()] = list(dict.fromkeys(docs))
    return cleaned


def _field_label(field: ChannelField) -> str:
    """报错里同时给中文名和字段键：用户看名字，排查的人看键。"""
    return f"{field.label}（{field.key}）"


def _check_field(spec: ChannelKind, field: ChannelField, value: Any) -> Any:
    if field.type == "string":
        if not isinstance(value, str):
            raise PartnerInvalid(f"渠道「{spec.display_name}」的 {_field_label(field)}必须是字符串")
        return value.strip()
    if field.type == "bool":
        if not isinstance(value, bool):
            raise PartnerInvalid(f"渠道「{spec.display_name}」的 {_field_label(field)}必须是布尔值")
        return value
    if field.type == "int":
        if isinstance(value, bool):
            raise PartnerInvalid(f"渠道「{spec.display_name}」的 {_field_label(field)}必须是整数")
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
        raise PartnerInvalid(f"渠道「{spec.display_name}」的 {_field_label(field)}必须是整数")
    if field.type == "choice":
        choices = field.choices or ()
        if not isinstance(value, str) or value not in choices:
            raise PartnerInvalid(
                f"渠道「{spec.display_name}」的 {_field_label(field)}只能取 {', '.join(choices)} 之一"
            )
        return value
    if field.type == "string_list":
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise PartnerInvalid(
                f"渠道「{spec.display_name}」的 {_field_label(field)}必须是字符串列表"
            )
        return [item.strip() for item in value if item.strip()]
    raise PartnerInvalid(f"渠道字段类型不认识：{field.type}")


def _has_value(
    field: ChannelField, config: Mapping[str, Any], secrets: Mapping[str, str | None]
) -> bool:
    if field.type == "secret":
        return bool((secrets.get(field.key) or "").strip())
    value = config.get(field.key)
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


# ---- 单例装配（路由 / IM 入站用）——照 agents 的存取器模式 ----

_partner_service: PartnerService | None = None


def get_partner_service() -> PartnerService:
    if _partner_service is None:
        raise RuntimeError("伴侣服务尚未装配（lifespan 未调用 set_partner_service）")
    return _partner_service


def set_partner_service(service: PartnerService | None) -> None:
    global _partner_service
    _partner_service = service


__all__ = [
    "DEFAULT_SOUL_TEMPLATE",
    "PartnerInvalid",
    "PartnerNotFound",
    "PartnerService",
    "get_partner_service",
    "set_partner_service",
]
