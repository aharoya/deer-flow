"""后端侧实现：保留命令 + 技能名正则（对应 deerflow/skills/slash.py）。"""

from __future__ import annotations

import re

RESERVED_SLASH_SKILL_NAMES = frozenset(
    {"agent", "help", "memory", "new", "status"}
)
SLASH_SKILL_RE = re.compile(r"^/([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s+|$)")


def parse_leading_skill(text: str) -> str | None:
    """如果文本以 `/skill` 激活开头则返回技能名，否则 None。"""
    match = SLASH_SKILL_RE.match(text)
    if match is None:
        return None
    name = match.group(1)
    return None if name in RESERVED_SLASH_SKILL_NAMES else name
