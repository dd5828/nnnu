"""问答风格预设（§7.1）的提示词覆盖：内置预设的默认文本在 prompts/{zh,en}/chat.yaml，
前端可以在设置里改写每个预设的提示词要求，覆盖存 `data/user/personas/overrides.json`。

- 键 = 预设 id（PRESET_PERSONAS），值 = `{"zh": "...", "en": "..."}`；
- 读取时只认合法预设 id 与非空文本，坏数据/旧值静默跳过（不卡聊天）；
- 清除某预设的覆盖 = 恢复 YAML 默认；custom 仍走会话里的 persona_description，不在这里存；
- 写覆盖 / 恢复默认由路由记审计（services/audit.py::audit_log）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from nnnu.capabilities.chat.personas import (
    CUSTOM_PERSONA,
    PRESET_PERSONAS,
    resolve_persona_text,
)
from nnnu.runtime import home
from nnnu.services.settings.atomic import atomic_write_json

logger = logging.getLogger(__name__)

MAX_PERSONA_TEXT_CHARS = 4000

_OVERRIDE_LANGS = ("zh", "en")


class PersonaError(ValueError):
    """问答风格预设参数非法（路由映射 422）。"""


class PersonaPresetInfo(BaseModel):
    id: str
    text_zh: str
    text_en: str
    default_text_zh: str
    default_text_en: str
    overridden: bool


def overrides_path() -> Path:
    return home.get_data_root() / "user" / "personas" / "overrides.json"


def _lang_key(lang: str) -> str:
    return "zh" if str(lang or "zh").lower().startswith("zh") else "en"


def _load_overrides() -> dict[str, dict[str, str]]:
    """读覆盖文件：只保留合法预设 id 与非空语言文本。"""
    path = overrides_path()
    try:
        if not path.exists():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        logger.debug("问答风格覆盖文件不可读", exc_info=True)
        return {}
    if not isinstance(raw, dict):
        return {}
    overrides: dict[str, dict[str, str]] = {}
    for persona_id in PRESET_PERSONAS:
        item = raw.get(persona_id)
        if not isinstance(item, dict):
            continue
        texts = {lang: str(item.get(lang) or "").strip() for lang in _OVERRIDE_LANGS}
        if texts["zh"] or texts["en"]:
            overrides[persona_id] = texts
    return overrides


def _save_overrides(overrides: dict[str, dict[str, str]]) -> None:
    atomic_write_json(overrides_path(), overrides)


def _ensure_preset(persona_id: str) -> str:
    cleaned = (persona_id or "").strip()
    if cleaned not in PRESET_PERSONAS:
        allowed = "、".join(PRESET_PERSONAS)
        raise PersonaError(f"未知风格 {persona_id!r}，内置风格：{allowed}")
    return cleaned


def _default_text(persona_id: str, lang: str, prompts: Any | None = None) -> str:
    if prompts is None:
        from nnnu.services.i18n.prompts import get_prompt_manager

        prompts = get_prompt_manager()
    return resolve_persona_text(persona_id=persona_id, description=None, prompts=prompts, lang=lang)


def _preset_info(
    persona_id: str,
    *,
    prompts: Any | None = None,
    overrides: dict[str, dict[str, str]] | None = None,
) -> PersonaPresetInfo:
    defaults = {lang: _default_text(persona_id, lang, prompts) for lang in _OVERRIDE_LANGS}
    current = overrides if overrides is not None else _load_overrides()
    saved = current.get(persona_id, {})
    effective = {lang: saved.get(lang) or defaults[lang] for lang in _OVERRIDE_LANGS}
    return PersonaPresetInfo(
        id=persona_id,
        text_zh=effective["zh"],
        text_en=effective["en"],
        default_text_zh=defaults["zh"],
        default_text_en=defaults["en"],
        overridden=bool(saved.get("zh") or saved.get("en")),
    )


def list_personas(prompts: Any | None = None) -> list[PersonaPresetInfo]:
    """内置风格列表（按固定顺序）：当前生效文本 + 默认文本 + 是否被覆盖。"""
    overrides = _load_overrides()
    return [
        _preset_info(persona_id, prompts=prompts, overrides=overrides)
        for persona_id in PRESET_PERSONAS
    ]


def set_prompt(
    persona_id: str, *, text_zh: str, text_en: str, prompts: Any | None = None
) -> PersonaPresetInfo:
    """保存某个预设的提示词覆盖（中英都要非空、长度有上限）。"""
    cleaned = _ensure_preset(persona_id)
    texts = {"zh": (text_zh or "").strip(), "en": (text_en or "").strip()}
    for lang, text in texts.items():
        label = "中文" if lang == "zh" else "英文"
        if not text:
            raise PersonaError(f"{label}提示词不能为空")
        if len(text) > MAX_PERSONA_TEXT_CHARS:
            raise PersonaError(f"{label}提示词最多 {MAX_PERSONA_TEXT_CHARS} 个字符")
    overrides = _load_overrides()
    overrides[cleaned] = texts
    _save_overrides(overrides)
    return _preset_info(cleaned, prompts=prompts, overrides=overrides)


def reset_prompt(persona_id: str, *, prompts: Any | None = None) -> PersonaPresetInfo:
    """清除某个预设的覆盖，恢复 prompts YAML 默认文本（没有覆盖时幂等）。"""
    cleaned = _ensure_preset(persona_id)
    overrides = _load_overrides()
    if cleaned in overrides:
        overrides.pop(cleaned)
        _save_overrides(overrides)
    return _preset_info(cleaned, prompts=prompts, overrides=overrides)


def resolve_effective_persona_text(
    *, persona_id: str, description: str | None, prompts: Any, lang: str
) -> str:
    """回合用的人设文本：custom 用描述；预设优先用前端覆盖，没有覆盖回退 YAML 默认。"""
    if persona_id == CUSTOM_PERSONA:
        return (description or "").strip()
    if persona_id in PRESET_PERSONAS:
        saved = _load_overrides().get(persona_id, {}).get(_lang_key(lang), "")
        if saved:
            return saved
    return resolve_persona_text(
        persona_id=persona_id, description=description, prompts=prompts, lang=lang
    )


__all__ = [
    "MAX_PERSONA_TEXT_CHARS",
    "PersonaError",
    "PersonaPresetInfo",
    "list_personas",
    "overrides_path",
    "reset_prompt",
    "resolve_effective_persona_text",
    "set_prompt",
]
