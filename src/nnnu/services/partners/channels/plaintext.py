"""把 Markdown 回复降级成纯文本（QQ / 微信这类不渲染 Markdown 的平台共用）。"""

from __future__ import annotations

import re

_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_MD_QUOTE_RE = re.compile(r"^\s{0,3}>\s?", re.MULTILINE)
_MD_BOLD_RE = re.compile(r"(\*\*|__)(.+?)\1", re.DOTALL)
_MD_ITALIC_RE = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")
_MD_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+", re.MULTILINE)


def to_plain(text: str) -> str:
    """去标题/强调/代码标记，链接保留文字和地址；正文本身不动。"""
    plain = text.replace("\r\n", "\n").replace("\r", "\n")
    plain = re.sub(r"^\s*```[\w+-]*\s*$", "", plain, flags=re.MULTILINE)
    plain = _MD_LINK_RE.sub(lambda match: f"{match.group(1)}（{match.group(2)}）", plain)
    plain = _MD_HEADING_RE.sub("", plain)
    plain = _MD_QUOTE_RE.sub("", plain)
    plain = _MD_BULLET_RE.sub(r"\1· ", plain)
    plain = _MD_BOLD_RE.sub(r"\2", plain)
    plain = _MD_ITALIC_RE.sub(r"\1", plain)
    plain = plain.replace("`", "")
    return plain.strip()


def chunks(text: str, size: int) -> list[str]:
    """按段落切成平台单条上限内的段；段落太长就硬切，不丢字。"""
    raw = text.strip()
    if not raw:
        return []
    parts: list[str] = []
    while len(raw) > size:
        cut = raw.rfind("\n", 0, size)
        if cut < size // 2:
            cut = size
        parts.append(raw[:cut].strip())
        raw = raw[cut:].strip()
    if raw:
        parts.append(raw)
    return parts
