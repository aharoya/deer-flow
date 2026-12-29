"""后端侧：产生 artifact envelope（对应 deerflow/knowledge/sources.py 的输出）。"""

from __future__ import annotations

from typing import Any

SCHEMA_VERSION = 1


def build_envelope(title: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "title": title, "items": items}
