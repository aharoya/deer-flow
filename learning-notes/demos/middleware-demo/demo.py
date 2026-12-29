"""DeerFlow 中间件链最小可运行 Demo（离线，无需 API Key）。

对应笔记：learning-notes/035-LangGraph中间件与中间件链深度学习-基础原理深层机制与二次开发.md

四个实验（每个都先给结论、再给可视化 trace、最后断言验证）：
  1. 生命周期钩子顺序：before_* 正序、after_* 反序（真实 create_agent，无工具一轮）。
  2. 环绕型钩子嵌套：wrap_model_call / wrap_tool_call 第一个实现者最外层
     （真实 create_agent，模型先调 echo 工具再给最终回答，两轮模型 + 一次工具执行）。
  3. 扩展注入 inject_middlewares：锚点解析表、同下标 order 推演、回退诊断、失败隔离调用树。
  4. 顺序不变量 assert_ordering：违反约束如何报错并指名扩展。

运行（在仓库根目录）：
    backend/.venv/Scripts/python.exe learning-notes/demos/middleware-demo/demo.py
"""

from __future__ import annotations

import logging
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.prebuilt.tool_node import ToolCallRequest

from deerflow.agents.middlewares.clarification_middleware import ClarificationMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.agents.middlewares.tool_receipt_middleware import ToolReceiptMiddleware
from deerflow.extensions.injection import inject_middlewares
from deerflow.extensions.isolation import IsolatedMiddleware
from deerflow.extensions.ordering import assert_ordering
from deerflow.extensions.registry import LoadedExtensions
from deerflow.extensions.stack import PLACEMENT_ANCHORS
from deerflow_extension_api import (
    AgentBuildContext,
    AgentScope,
    ExtensionData,
    MiddlewarePlacement,
    Placement,
)


# ---------------------------------------------------------------------------
# 输出小工具 + 全局事件日志（Demo 单线程顺序执行，用全局列表保持操作简单）
# ---------------------------------------------------------------------------

EVENTS: list[tuple] = []

# 生产运行里这些诊断会进 logger；demo 为了输出干净只保留本脚本自己打印的表格/调用树。
logging.getLogger("deerflow.extensions").setLevel(logging.CRITICAL)


def banner(no: str, title: str, claim: str) -> None:
    print("=" * 80)
    print(f"实验 {no}：{title}")
    print(f"结论：{claim}")
    print("-" * 80)


def ok(message: str) -> None:
    print(f"  [PASS] {message}")


def mw_name(mw: object) -> str:
    return getattr(mw, "name", type(mw).__name__)


# ---------------------------------------------------------------------------
# 可脚本控制的假模型 + 带日志的 echo 工具
# ---------------------------------------------------------------------------

class ScriptedChatModel(BaseChatModel):
    """依次返回 responses；每次模型调用往 EVENTS 记一条 ("model", 轮次, 类型, 文本)。"""

    responses: list[AIMessage]
    _cursor: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        index = min(self._cursor, len(self.responses) - 1)
        self._cursor += 1
        message = self.responses[index]
        kind = "tool_call" if message.tool_calls else "final"
        EVENTS.append(("model", index + 1, kind, message.content))
        return ChatResult(generations=[ChatGeneration(message=message)])


@tool
def echo(text: str) -> str:
    """回显给定文本。"""
    EVENTS.append(("tool", f"echo(text={text!r})", f"echo:{text}"))
    return f"echo:{text}"


def make_model(*, with_tool_call: bool) -> ScriptedChatModel:
    responses = [
        AIMessage(
            content="",
            tool_calls=[{"name": "echo", "args": {"text": "hi"}, "id": "call_1", "type": "tool_call"}],
        ),
        AIMessage(content="done"),
    ] if with_tool_call else [AIMessage(content="done")]
    return ScriptedChatModel(responses=responses)


# ---------------------------------------------------------------------------
# 实验 1：生命周期钩子顺序
# ---------------------------------------------------------------------------

class LifecycleProbe(AgentMiddleware):
    def __init__(self, label: str) -> None:
        super().__init__()
        self._label = label

    @property
    def name(self) -> str:  # create_agent 要求链内 name 唯一
        return self._label

    def before_agent(self, state, runtime):
        EVENTS.append(("before_agent", self._label))
        return None

    def before_model(self, state, runtime):
        EVENTS.append(("before_model", self._label))
        return None

    def after_model(self, state, runtime):
        EVENTS.append(("after_model", self._label))
        return None

    def after_agent(self, state, runtime):
        EVENTS.append(("after_agent", self._label))
        return None


def experiment_1_lifecycle() -> None:
    banner(
        "1",
        "生命周期钩子顺序（三个中间件，列表顺序 A → B → C，无工具）",
        "before_* 正序 0→N；after_* 反序 N→0。",
    )
    EVENTS.clear()
    mws = [LifecycleProbe("A"), LifecycleProbe("B"), LifecycleProbe("C")]
    model = make_model(with_tool_call=False)
    graph = create_agent(model=model, tools=[], middleware=mws, system_prompt="demo")
    graph.invoke({"messages": [{"role": "user", "content": "go"}]})

    grouped: list[tuple[str, list[str]]] = []
    for kind, label in (e for e in EVENTS if e[0] != "model"):
        if grouped and grouped[-1][0] == kind:
            grouped[-1][1].append(label)
        else:
            grouped.append((kind, [label]))
    width = max(len(k) for k, _ in grouped)
    model_rounds = [e for e in EVENTS if e[0] == "model"]
    assert len(model_rounds) == 1
    for kind, labels in grouped:
        print(f"  {kind:<{width}} : {'  →  '.join(labels)}")
        if kind == "before_model":
            print("  " + " " * width + "   ↳ ★ model.invoke()（发生在 before_model 与 after_model 之间）")

    assert [e[1] for e in EVENTS if e[0] == "before_agent"] == ["A", "B", "C"]
    assert [e[1] for e in EVENTS if e[0] == "before_model"] == ["A", "B", "C"]
    assert [e[1] for e in EVENTS if e[0] == "after_model"] == ["C", "B", "A"]
    assert [e[1] for e in EVENTS if e[0] == "after_agent"] == ["C", "B", "A"]
    ok("before_agent / before_model 正序；after_model / after_agent 反序")
    print()


# ---------------------------------------------------------------------------
# 实验 2：环绕型钩子的洋葱嵌套
# ---------------------------------------------------------------------------

class WrapProbe(AgentMiddleware):
    def __init__(self, label: str) -> None:
        super().__init__()
        self._label = label

    @property
    def name(self) -> str:
        return self._label

    def wrap_model_call(self, request, handler):
        EVENTS.append(("wrap_model_call", "enter", self._label))
        result = handler(request)
        EVENTS.append(("wrap_model_call", "exit", self._label))
        return result

    def wrap_tool_call(self, request: ToolCallRequest, handler):
        EVENTS.append(("wrap_tool_call", "enter", self._label))
        result = handler(request)
        EVENTS.append(("wrap_tool_call", "exit", self._label))
        return result


def render_wrap_trace() -> None:
    axis_names = {
        "wrap_model_call": "模型轴 wrap_model_call（外层 → 内层）",
        "wrap_tool_call": "工具轴 wrap_tool_call（外层 → 内层）",
    }
    depth = 0
    last_axis: str | None = None
    for event in EVENTS:
        kind = event[0]
        if kind in axis_names:
            _, action, label = event
            if last_axis != kind:
                if last_axis is not None:
                    print()
                print(f"  {axis_names[kind]}:")
                last_axis = kind
                depth = 0
            if action == "enter":
                print("  " + "  " * depth + f"┌─ [{label}] enter")
                depth += 1
            else:
                depth -= 1
                print("  " + "  " * depth + f"└─ [{label}] exit")
        elif kind == "model":
            _, turn, resp_kind, content = event
            desc = "返回 AI: tool_calls=[echo]" if resp_kind == "tool_call" else f"返回 AI: 最终文本 {content!r}"
            print("  " + "  " * depth + f"★ 第 {turn} 次 model.invoke() → {desc}")
        elif kind == "tool":
            _, call_desc, result = event
            print("  " + "  " * depth + f"★ 执行工具 {call_desc} → {result!r}")
    print()


def experiment_2_wrap_onion() -> None:
    banner(
        "2",
        "环绕型钩子洋葱嵌套（列表顺序 A → B → C；模型先调 echo 工具，再给最终回答）",
        "wrap_model_call / wrap_tool_call 都是「第一个实现者最外层」：进入 A→B→C，退出 C→B→A。",
    )
    EVENTS.clear()
    mws = [WrapProbe("A"), WrapProbe("B"), WrapProbe("C")]
    model = make_model(with_tool_call=True)
    graph = create_agent(model=model, tools=[echo], middleware=mws, system_prompt="demo")
    graph.invoke({"messages": [{"role": "user", "content": "go"}]})
    render_wrap_trace()

    enters = [e[2] for e in EVENTS if e[0] == "wrap_model_call" and e[1] == "enter"]
    exits = [e[2] for e in EVENTS if e[0] == "wrap_model_call" and e[1] == "exit"]
    tool_enters = [e[2] for e in EVENTS if e[0] == "wrap_tool_call" and e[1] == "enter"]
    tool_exits = [e[2] for e in EVENTS if e[0] == "wrap_tool_call" and e[1] == "exit"]
    assert enters == ["A", "B", "C", "A", "B", "C"]
    assert exits == ["C", "B", "A", "C", "B", "A"]
    assert tool_enters == ["A", "B", "C"] and tool_exits == ["C", "B", "A"]
    assert sum(1 for e in EVENTS if e[0] == "tool") == 1
    ok("两次模型调用：A→B→C 进入、C→B→A 退出；工具调用同样嵌套，且 echo 只执行一次")
    ok("第一轮返回 tool_calls → tools 节点 → 回到模型第二轮；工具轴与模型轴是两个独立的洋葱")
    print()


# ---------------------------------------------------------------------------
# 实验 3：扩展注入 inject_middlewares
# ---------------------------------------------------------------------------

class NamedObserver(AgentMiddleware):
    def __init__(self, tag: str) -> None:
        super().__init__()
        self._tag = tag

    @property
    def name(self) -> str:
        return self._tag

    def wrap_tool_call(self, request, handler):
        EVENTS.append(("wrap", "enter", self._tag))
        result = handler(request)
        EVENTS.append(("wrap", "exit", self._tag))
        return result


class ExplodingObserver(AgentMiddleware):
    """故意在调用 handler 前抛异常：验证 IsolatedMiddleware fail-open。"""

    def wrap_tool_call(self, request, handler):
        EVENTS.append(("wrap", "enter", "ExplodingObserver"))
        raise RuntimeError("boom from extension observation")


class Contributor:
    def __init__(self, placements: list[MiddlewarePlacement]) -> None:
        self._placements = placements

    def contribute_middlewares(self, app_store: ExtensionData, ctx: AgentBuildContext):
        return self._placements


def _render_injection_trace(merged: list[object]) -> None:
    """按注入后栈的顺序给日志事件定深度，画出 wrap_tool_call 调用树。"""
    logged = {"obs_b", "obs_a", "obs_c", "ExplodingObserver", "obs_fallback"}
    order: list[str] = []
    for mw in merged:
        inner = mw.inner if isinstance(mw, IsolatedMiddleware) else mw
        name = mw_name(inner)
        if name in logged:
            order.append(name)
    depths = {name: i for i, name in enumerate(order)}

    print("  ⑥ wrap_tool_call 调用树（按实际发生顺序；仅画出会打日志的中间件）：")
    active: set[str] = set()
    for event in EVENTS:
        if event[0] == "wrap":
            _, action, label = event
            d = depths[label]
            if action == "enter":
                print("  " + "  " * d + f"┌─ [{label}] enter")
                if label == "ExplodingObserver":
                    print("  " + "  " * d + "│  ✗ 抛出 RuntimeError（此时尚未调用 handler）")
                    print("  " + "  " * d + "│  ↳ IsolatedMiddleware 捕获 → 上报诊断 → 补调一次 downstream handler")
                    print("  " + "  " * d + "│  ↳ 下游继续执行（注意：ExplodingObserver 没有 exit）")
                active.add(label)
            else:
                active.discard(label)
                print("  " + "  " * d + f"└─ [{label}] exit")
        elif event[0] == "tool":
            _, call_desc, result = event
            d = max((depths[name] for name in active), default=0) + 1
            print("  " + "  " * d + f"★ 真正执行工具 {call_desc} → {result!r}（仅此一次）")
    print()


def experiment_3_injection() -> None:
    banner(
        "3",
        "扩展注入 inject_middlewares：锚点解析、同下标 order 推演、回退诊断、失败隔离",
        "先从基座栈解析出目标下标（回退会告警），再按 (index, priority) 降序插入；"
        "扩展抛异常被 IsolatedMiddleware 降级为诊断，工具照常执行。",
    )
    EVENTS.clear()
    base_stack: list[object] = [
        ToolReceiptMiddleware(render_mode="always"),
        ToolErrorHandlingMiddleware(),
        ClarificationMiddleware(),
    ]
    print("  ① 注入前的基座栈（core）：")
    for i, mw in enumerate(base_stack):
        print(f"     [{i}] {mw_name(mw)}")

    # 每个 placement 的中间件实例只在注入时构造一次；下面表格式解析演示直接复用锚点表
    ext_a = Contributor([
        MiddlewarePlacement(NamedObserver("obs_b"), Placement.TOOL_VISIBLE, AgentScope.BOTH, order=0),
        MiddlewarePlacement(NamedObserver("obs_c"), Placement.TOOL_RAW, AgentScope.BOTH, order=5),
    ])
    ext_b = Contributor([
        MiddlewarePlacement(NamedObserver("obs_a"), Placement.TOOL_VISIBLE, AgentScope.BOTH, order=0),
        MiddlewarePlacement(ExplodingObserver(), Placement.TOOL_RAW, AgentScope.LEAD, order=9),
    ])
    # 仅声明给 SUBAGENT：当前是 LEAD 装配，应被过滤（静默忽略）
    ext_c = Contributor([
        MiddlewarePlacement(NamedObserver("obs_subagent_only"), Placement.TOOL_VISIBLE, AgentScope.SUBAGENT),
    ])
    # 故意选 STANDARD：基座里没有 LLMErrorHandlingMiddleware，主锚点失败 → 回退 innermost + warning
    ext_d = Contributor([
        MiddlewarePlacement(NamedObserver("obs_fallback"), Placement.STANDARD, AgentScope.LEAD, order=100),
    ])

    loaded = LoadedExtensions(
        app_store=ExtensionData("app"),
        middleware_contributors=(("ext-a", ext_a), ("ext-b", ext_b), ("ext-c", ext_c), ("ext-d", ext_d)),
        has_middleware_contributors=True,
        needs_task_store=True,
    )
    ctx = AgentBuildContext(scope=AgentScope.LEAD)

    # ② 逐条展示锚点解析（与 inject_middlewares 内部使用同一份锚点表和 resolve）
    print("\n  ② 锚点解析（在注入前的基座栈上解析；返回的下标是插入前的坐标系）：")
    print("  来源    中间件              Placement      scope    order  解析(index, primary)  说明")
    probe_specs = [
        ("ext-a", "obs_b", Placement.TOOL_VISIBLE, AgentScope.BOTH, 0),
        ("ext-a", "obs_c", Placement.TOOL_RAW, AgentScope.BOTH, 5),
        ("ext-b", "obs_a", Placement.TOOL_VISIBLE, AgentScope.BOTH, 0),
        ("ext-b", "ExplodingObserver", Placement.TOOL_RAW, AgentScope.LEAD, 9),
        ("ext-c", "obs_subagent_only", Placement.TOOL_VISIBLE, AgentScope.SUBAGENT, 0),
        ("ext-d", "obs_fallback", Placement.STANDARD, AgentScope.LEAD, 100),
    ]
    for source, name, placement, scope, order in probe_specs:
        if not (scope & ctx.scope):
            resolved, note = "-", "scope 不匹配 → 静默过滤（不 import/不构造）"
        else:
            index, primary = PLACEMENT_ANCHORS[placement].resolve(base_stack)
            resolved = f"({index}, {primary})"
            note = "主锚点命中" if primary else "回退到次选锚点（产生 warning 诊断）"
        print(f"  {source:<7} {name:<18} {placement.name:<13} {scope.name:<8} {order:<6} {resolved:<20} {note}")

    # ③ 真正注入
    merged, provenance, diagnostics = inject_middlewares(
        base_stack, PLACEMENT_ANCHORS, AgentScope.LEAD, ctx, loaded
    )
    print("\n  ③ 注入后的最终栈（下标 → 名字 → 来源）：")
    for i, mw in enumerate(merged):
        src = provenance.get(i, "core")
        wrapped = f" (inner={type(mw.inner).__name__})" if isinstance(mw, IsolatedMiddleware) else ""
        print(f"     [{i}] {mw_name(mw):<42} source={src}{wrapped}")
    print("     说明：ext-d 选 STANDARD 且基座无 LLMErrorHandling → 回退 innermost 落在 Clarification 之后（下标 7），")
    print("           这是没有任何位置保证的位置；需要语义保证的扩展应选 TOOL_RAW / MODEL_PHYSICAL 等。")

    print("\n  ④ 同下标推演（只看 ext-a obs_b 与 ext-b obs_a，两者都解析到 TOOL_VISIBLE → 0）：")
    print("     基座:  [Receipt(0), ToolError(1), Clarification(2)]")
    print("     ordered（按 order 升序、注册序兜底）: ext-a obs_b → priority=0；ext-b obs_a → priority=1")
    print("     插入按 (index, priority) 降序 → 先插 obs_a(0)，再插 obs_b(0)：")
    print("       插 obs_a: [obs_a(0), Receipt(1), ToolError(2), Clarification(3)]")
    print("       插 obs_b: [obs_b(0), obs_a(1), Receipt(2), ToolError(3), Clarification(4)]")
    print("       ← 后插的 obs_b 占 0（更外），obs_a 被推到 1（更内）；其余贡献随后也按规则插入")
    print("     结论：同下标时 order 更小（或同 order 注册更早）的更靠外。")

    assert not any("subagent_only" in mw_name(m) for m in merged)
    assert_ordering(merged, provenance)
    print("\n  ⑤ 诊断（回退是 warning，不会中止装配）：")
    for d in diagnostics:
        print(f"     [{d.level}] source={d.source}: {d.message}")
    assert any(d.level == "warning" and d.source == "ext-d" for d in diagnostics)
    ok("SUBAGENT-only 被过滤；ext-d 回退到 innermost 并产生 warning；assert_ordering 通过")

    # ⑥ 用注入后的栈真实跑一轮工具调用，展示失败隔离调用树
    EVENTS.clear()
    model = make_model(with_tool_call=True)
    graph = create_agent(model=model, tools=[echo], middleware=merged, system_prompt="demo")
    graph.invoke({"messages": [{"role": "user", "content": "go"}]})
    _render_injection_trace(merged)
    wrap_events = [e for e in EVENTS if e[0] == "wrap"]
    assert wrap_events[:4] == [
        ("wrap", "enter", "obs_b"),
        ("wrap", "enter", "obs_a"),
        ("wrap", "enter", "obs_c"),
        ("wrap", "enter", "ExplodingObserver"),
    ]
    assert [e[2] for e in wrap_events if e[1] == "exit"] == ["obs_fallback", "obs_c", "obs_a", "obs_b"]
    assert sum(1 for e in EVENTS if e[0] == "tool") == 1
    ok("调用链 obs_b → obs_a → obs_c → Exploding(throw) → [隔离层补调] obs_fallback → 工具执行一次")
    ok("Exploding 没有 exit；内层 obs_fallback 与外围 obs_c/obs_a/obs_b 正常退出")
    print()


# ---------------------------------------------------------------------------
# 实验 4：assert_ordering 违反约束
# ---------------------------------------------------------------------------

def _wrap_text(text: str, width: int) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        while len(raw) > width:
            cut = raw.rfind(" ", 0, width)
            if cut <= 0:
                cut = width
            lines.append(raw[:cut])
            raw = raw[cut:].lstrip()
        lines.append(raw)
    return lines


def experiment_4_ordering_violation() -> None:
    banner(
        "4",
        "故意违反顺序约束 assert_ordering",
        "核心约束都是「outer 必须在 inner 外侧（下标更小）」；违规时报错并用 provenance 指明责任扩展。",
    )
    bad_stack = [ToolErrorHandlingMiddleware(), ToolReceiptMiddleware()]
    print("  错误栈：[0] ToolErrorHandlingMiddleware（应为内层）, [1] ToolReceiptMiddleware（应在外层）")
    print("  被违反的约束：ToolReceiptMiddleware 必须在所有 ToolErrorHandlingMiddleware 之前")
    print("  实际下标：ToolReceipt [1] vs ToolErrorHandling [0] → 1 < 0 不成立")
    print("  provenance = {1: 'my-broken-extension'}（下标 1 的中间件来自该扩展）")
    try:
        assert_ordering(bad_stack, {1: "my-broken-extension"})
        raise AssertionError("本该抛出 RuntimeError")
    except RuntimeError as exc:
        message = str(exc)
        print("\n  实际抛出的 RuntimeError（换行展示）：")
        for line in _wrap_text(message, width=86):
            print(f"    {line}")
        assert "ToolReceiptMiddleware must be outer" in message
        assert "Contributed by: my-broken-extension" in message
    ok("违反不变量被拦截，错误信息包含约束原因与责任来源 my-broken-extension")
    print()


if __name__ == "__main__":
    print("DeerFlow 中间件链 Demo：4 个实验，全部离线、无需 API Key")
    print("速记：节点型 before_* 正序 / after_* 反序；环绕型 wrap_* 第一个实现者最外层")
    print()
    experiment_1_lifecycle()
    experiment_2_wrap_onion()
    experiment_3_injection()
    experiment_4_ordering_violation()
    print("=" * 80)
    print("所有实验通过。")
