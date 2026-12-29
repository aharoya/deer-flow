"""Python 枚举基础 Demo：Enum / StrEnum / Flag / auto（Python 3.11+）。

对应笔记：learning-notes/036-Python基础-枚举Enum-StrEnum-Flag-auto详解.md
以 DeerFlow `deerflow_extension_api/placement.py` 的真实定义为例。

运行：
    backend/.venv/Scripts/python.exe learning-notes/demos/python-enum-demo/demo.py
"""

from __future__ import annotations

import json
from enum import Enum, Flag, StrEnum, auto, unique


# ---------------------------------------------------------------------------
# 1. 普通 Enum：成员是单例对象，适合内部状态/模式
# ---------------------------------------------------------------------------

class Color(Enum):
    RED = "red"
    GREEN = "green"
    BLUE = "blue"


def demo_enum() -> None:
    print("== 1. Enum ==")
    print("  Color.RED        :", Color.RED)
    print("  .name / .value   :", Color.RED.name, "/", Color.RED.value)
    print("  Color('red')     :", Color("red"))
    print("  Color['RED']     :", Color["RED"])
    print("  list(Color)      :", list(Color))
    print("  str(Color.RED)   :", str(Color.RED), "（普通 Enum 默认 str 是 'Color.RED'）")
    print("  Color.RED == 'red':", Color.RED == "red", "（False：普通 Enum 不等于原始值）")
    print()


# ---------------------------------------------------------------------------
# 2. StrEnum：3.11+，既是 str 又是枚举，适合对外契约（JSON/HTTP 配置）
# ---------------------------------------------------------------------------

class Placement(StrEnum):
    MODEL_LOGICAL = "model_logical"
    MODEL_PHYSICAL = "model_physical"
    TOOL_VISIBLE = "tool_visible"
    TOOL_RAW = "tool_raw"
    STANDARD = "standard"


class Mode(StrEnum):
    FAST = auto()        # auto() 在 StrEnum 中取成员名的小写
    SLOW_MODE = auto()


@unique
class UniquePlacement(StrEnum):
    A = "a"
    B = "b"


def demo_strenum() -> None:
    print("== 2. StrEnum ==")
    print("  Placement.TOOL_RAW        :", Placement.TOOL_RAW)
    print("  str(...) / f-string       :", str(Placement.TOOL_RAW), "/", f"{Placement.TOOL_RAW}")
    print("  == 'tool_raw'             :", Placement.TOOL_RAW == "tool_raw")
    print("  isinstance(..., str)      :", isinstance(Placement.TOOL_RAW, str))
    print("  json.dumps                :", json.dumps({"placement": Placement.TOOL_RAW}))
    print("  Placement('tool_raw')     :", Placement("tool_raw"))
    print("  Placement['TOOL_RAW']     :", Placement["TOOL_RAW"])
    print("  auto() 小写               :", [(m.name, m.value) for m in Mode])
    try:
        Placement("nope")
    except ValueError as exc:
        print("  非法值 Placement('nope')  : ValueError ->", exc)
    print()


# ---------------------------------------------------------------------------
# 3. Flag：位标志组合，适合「作用域/权限/开关集合」
# ---------------------------------------------------------------------------

class AgentScope(Flag):
    LEAD = auto()         # 1
    SUBAGENT = auto()     # 2
    BOTH = LEAD | SUBAGENT  # 3（组合成员）


def demo_flag() -> None:
    print("== 3. Flag ==")
    print("  成员与值          :", [(m.name, m.value) for m in AgentScope])
    print("  BOTH              :", AgentScope.BOTH, AgentScope.BOTH.value)
    print("  LEAD | SUBAGENT   :", AgentScope.LEAD | AgentScope.SUBAGENT)
    print("  BOTH & LEAD       :", AgentScope.BOTH & AgentScope.LEAD, bool(AgentScope.BOTH & AgentScope.LEAD))
    print("  LEAD & SUBAGENT   :", AgentScope.LEAD & AgentScope.SUBAGENT, bool(AgentScope.LEAD & AgentScope.SUBAGENT))
    print("  LEAD in BOTH      :", AgentScope.LEAD in AgentScope.BOTH)
    print("  BOTH in BOTH      :", AgentScope.BOTH in AgentScope.BOTH)
    print("  ~LEAD             :", repr(~AgentScope.LEAD))
    print("  AgentScope(3)     :", AgentScope(3))
    print("  AgentScope(0)     :", repr(AgentScope(0)), "bool =", bool(AgentScope(0)))
    print("  list(AgentScope)  :", list(AgentScope), "（只列单 bit 成员，BOTH 是组合成员）")
    print()

    # 模拟 DeerFlow injection.py:76 的 scope 过滤
    current_scope = AgentScope.LEAD
    placements = [
        ("ext-a", AgentScope.BOTH),
        ("ext-b", AgentScope.LEAD),
        ("ext-c", AgentScope.SUBAGENT),
    ]
    kept = [source for source, scope in placements if scope & current_scope]
    print("  模拟 injection.py 的 `placement.scope & scope`:")
    print("    current scope = LEAD，保留 =", kept)
    assert kept == ["ext-a", "ext-b"]
    print()


if __name__ == "__main__":
    demo_enum()
    demo_strenum()
    demo_flag()
    print("所有演示完成。")
