# 035 - LangGraph 中间件（Middleware）与中间件链深度学习：基础、原理、深层机制与二次开发

> 整理日期：2026-12-29。
> 代码目录：`backend/packages/harness/deerflow/agents/middlewares/`（约 40 个中间件）、`agents/lead_agent/agent.py`（`build_middlewares`）、`agents/factory.py`（`create_deerflow_agent`）、`extensions/stack.py`（扩展注入与锚点）、`packages/extension-api/deerflow_extension_api/placement.py`（Placement 契约）。
> 框架源码：`backend/.venv/Lib/site-packages/langchain/agents/middleware/types.py`（`AgentMiddleware` 定义）、`langchain/agents/factory.py`（`create_agent` 把中间件编译成 LangGraph 图）；当前环境 `langchain 1.3.14`、`langgraph 1.2.14`。
> 权威文档：`agents/middlewares/AGENTS.md`、`backend/docs/middleware-execution-flow.md`、`backend/docs/GUARDRAILS.md`、`backend/docs/summarization.md`、`extensions/stack.py` 模块 docstring。
> 前置笔记：012（一次完整 Run 链路）、017（Middleware/Guardrail 入门）、027（Python 扩展机制）、034（Runtime 骨架）。

---

## 目录

1. [一句话定位：中间件解决什么问题](#一句话定位中间件解决什么问题)
2. [基础：AgentMiddleware 的六个钩子](#基础agentmiddleware-的六个钩子)
3. [原理：create_agent 如何把中间件编译成图](#原理create_agent-如何把中间件编译成图)
4. [DeerFlow 的中间件链如何装配](#deerflow-的中间件链如何装配)
5. [深层机制与设计不变量](#深层机制与设计不变量)
6. [源码走读：三个典型中间件](#源码走读三个典型中间件)
7. [二次开发：五种接入方式与最小可运行模板](#二次开发五种接入方式与最小可运行模板)
8. [自测题（附参考答案）](#自测题附参考答案)
9. [源码索引](#源码索引)
10. [深挖：扩展中间件注入流水线（anchors / injection / ordering / isolation）](#十深挖扩展中间件注入流水线anchors--injection--ordering--isolation)
11. [可运行 Demo：middleware-demo](#十一可运行-demomiddleware-demo)
12. [补充辨析：关于「Contributions 与洋葱执行模型」的逐条核对](#十二补充辨析关于contributions-与洋葱执行模型的逐条核对)
13. [中间件组装点全景：除了 `_build_runtime_middlewares` 还在哪里装配？](#十三中间件组装点全景除了-_build_runtime_middlewares-还在哪里装配)

---

## 一句话定位：中间件解决什么问题

LangGraph 的 `create_agent` 本质是一个极简循环（graph）：

```
START → [model 节点] → (有 tool_calls?) → [tools 节点] → 回到 model … → END
```

这个循环本身什么都不会：不裁剪上下文、不拦截危险工具、不注入记忆、不生成标题、不统计 token。
**中间件（Middleware）就是插入这个循环各个缝隙里的可组合钩子**：在每个模型调用之前/之后、每个工具调用之前/之后、整个 agent 开始/结束之前/之后执行自定义逻辑。

可以把它理解成三类东西的合体：

| 类比 | 对应 | 说明 |
| --- | --- | --- |
| Web 框架的中间件（Koa/Express） | `wrap_model_call` / `wrap_tool_call` | 包住一次调用，可以改请求、改响应、重试、短路 |
| LangGraph 的图节点 | `before_agent` / `before_model` / `after_model` / `after_agent` | 每个钩子被编译成独立 node，有明确的边 |
| 插件/装饰器 | 一次只实现需要的钩子 | 大多数 DeerFlow 中间件只用 1 个钩子 |

**在 DeerFlow 里，中间件是 Agent 行为的真正载体**：`create_agent(model, tools, middleware=[...], system_prompt, state_schema)` 组装出来的图，绝大部分治理逻辑（输入清洗、工具授权、沙箱审计、上下文压缩、循环检测、token 预算、澄清中断、标题、记忆写入……）都在中间件链里，而不是在 prompt 或工具内部。

---

## 基础：AgentMiddleware 的六个钩子

基类定义在 `langchain/agents/middleware/types.py:383`，泛型 `AgentMiddleware[StateT, ContextT, ResponseT]`。

### 2.1 钩子一览

| 钩子（同步 / 异步） | 形态 | 何时运行 | 能做什么 | 返回值 |
| --- | --- | --- | --- | --- |
| `before_agent` / `abefore_agent` | 节点 | 整个 agent 运行一次，最开头 | 初始化资源、补状态 | `dict` 状态更新 / `None` |
| `before_model` / `abefore_model` | 节点 | 每一轮模型调用前 | 改 state（压缩、注入） | `dict` / `None` |
| `after_model` / `aafter_model` | 节点 | 每一轮模型返回后 | 检查/改写最后一条 AIMessage、截断 tool_calls | `dict` / `None` |
| `after_agent` / `aafter_agent` | 节点 | 整个 agent 结束一次，最末尾 | 清理、入队记忆 | `dict` / `None` |
| `wrap_model_call` / `awrap_model_call` | 环绕 | 包住「一次真实的模型调用」 | 改 `ModelRequest`、重试、短路、换模型、改 `ModelResponse` | `ModelResponse` / `AIMessage` / `ExtendedModelResponse` |
| `wrap_tool_call` / `awrap_tool_call` | 环绕 | 包住「一次真实的工具执行」 | 授权、改参数、拦截、把异常转成 `ToolMessage` | `ToolMessage` / `Command` |

四个「before/after」是**图节点**，返回 state 增量；两个「wrap」是**函数嵌套（洋葱）**，通过调用 `handler(...)` 进入下一层。

### 2.2 同步/异步必须成对

- 只实现 `wrap_model_call`（同步），却在 `ainvoke/astream` 路径调用 → 框架抛 `NotImplementedError` 提示你补 `awrap_model_call`。
- 反之亦然：只实现 async，在同步 `invoke/stream` 下调用也会抛错。
- DeerFlow 的约定是**两个都实现**，同步/异步共享同一套内部逻辑（例如 `ClarificationMiddleware.after_model` 与 `aafter_model` 都调用 `_drop_parallel_non_clarification_tools`）。

### 2.3 关键对象

**`ModelRequest`**（`types.py:86`）——一次模型请求的完整视图：

- `model`、`tools`、`system_message`、`messages`、`tool_choice`、`response_format`、`model_settings`
- `state`（当前 graph state，只读参考）、`runtime`（含 `context`、`store`、`stream_writer` 等）
- `override(**changes)`：**返回一个新 request**，不要原地修改。

**`ModelResponse`**（`types.py:271`）——模型返回：

- `result: list[BaseMessage]`（通常是一条 `AIMessage`）
- `structured_response`

**`ToolCallRequest`**（LangGraph `prebuilt.tool_node`）——一次工具调用：

- `tool_call`（`{"name", "args", "id"}`）、`tool`（绑定到的工具对象或 `None`）、`state`、`runtime`
- `override(tool_call=...)` 同样返回新对象。

**`Command`**——LangGraph 控制流对象：`Command(update={"messages": [...]}, goto=END)` 可以同时更新 state 并指定下一步跳转。

**`Runtime`**——`runtime.context` 是本次 run 的上下文字典（`thread_id`、`run_id`、`user_id`、`__run_journal` 等），是中间件读取 run 级信息与写入 stop_reason / 授权结果的主要通道。

### 2.4 最小示例（框架语义）

```python
from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langgraph.prebuilt.tool_node import ToolCallRequest
from langchain_core.messages import ToolMessage

class MyMiddleware(AgentMiddleware):
    # 节点型：每一轮模型调用前
    def before_model(self, state, runtime):
        return None

    # 环绕型：一次模型调用
    def wrap_model_call(self, request: ModelRequest, handler):
        request = request.override(system_message=request.system_message)  # 改请求
        return handler(request)                                             # 调用内层

    # 环绕型：一次工具调用
    def wrap_tool_call(self, request: ToolCallRequest, handler):
        if request.tool_call["name"] == "dangerous":
            return ToolMessage(content="denied", tool_call_id=request.tool_call["id"])
        return handler(request)
```

---

## 原理：create_agent 如何把中间件编译成图

这一段对应 `langchain/agents/factory.py` 的 `create_agent`（860+ 行到 1800 行），是理解所有顺序问题的根。

### 3.1 分类：按「实现了哪些钩子」把中间件分桶

`create_agent` 并不为每个中间件建一个统一节点，而是先按钩子分桶（factory.py:1083-1124）：

```python
middleware_w_before_agent  = [m for m in middleware if 实现了 before_agent]
middleware_w_before_model  = [...]
middleware_w_after_model   = [...]
middleware_w_after_agent   = [...]
middleware_w_wrap_model_call = [...]
middleware_w_wrap_tool_call  = [...]
```

**没实现某个钩子的中间件不会出现在那条链上**。这一点很重要：列表里有 40 个中间件，但 `wrap_tool_call` 链上可能只有 10 个。

### 3.2 节点型钩子：每个钩子一个 node，按正序/反序连边

- `before_agent`：只有实现它的中间件参与；**正序**串起来：`... → m1.before_agent → m2.before_agent → 循环入口`
  - 入口节点 `entry_node` 是第一个 `before_agent`（或第一个 `before_model`，或 `model`），`graph.add_edge(START, entry_node)`。
- `before_model`：**正序**，最后一个 `before_model` 后面直接连到 `model` 节点；工具执行完回到第一个 `before_model`（`loop_entry_node`）。
- `after_model`：**反序**！`model` 节点先连到**列表最后一个**实现 `after_model` 的中间件：

  ```python
  graph.add_edge("model", f"{middleware_w_after_model[-1].name}.after_model")
  for idx in range(len(middleware_w_after_model) - 1, 0, -1):
      m1, m2 = middleware_w_after_model[idx], middleware_w_after_model[idx - 1]
      # m1.after_model → m2.after_model
  ```

  最后一个 `after_model` 节点（即列表中**最靠前**的那个）负责条件路由：`tools` / `exit_node` / `loop_entry_node`（由 `jump_to` 决定）。
- `after_agent`：**反序**，列表中最后一个实现 `after_agent` 的先跑，最靠前的最后跑并连到 `END`。

所以：

```
列表顺序（0 最外层 / 最靠前）        after_model 实际执行顺序
[0] A                                 ... → D → C → B → A
[1] B
[2] C
[3] D  （列表最后）                    D 最先执行
```

同步 `before_*` 正序、`after_*` 反序，与「进入时从外到内、退出时从内到外」的直觉一致，但框架的实现方式不是函数嵌套，而是**边的方向**。

### 3.3 环绕型钩子：真正的洋葱，函数组合

**`wrap_model_call`**（factory.py:235-324）：

```python
# _chain_model_call_handlers(handlers)
# "Composes handlers so first in list becomes outermost layer."
composed_handler = compose_two(handlers[-2], handlers[-1])
for h in reversed(handlers[:-2]):
    composed_handler = compose_two(h, composed_handler)
```

执行顺序：`handlers[0] → handlers[1] → ... → handlers[-1] → 真实模型调用 → 返回逐层穿回`。
**列表中第一个实现 `wrap_model_call` 的中间件是最外层**；它里面调用的 `handler(request)` 会进入下一个中间件，直到 `_execute_model_sync/async` 真正调模型（做 `_get_bound_model`、`bind_tools`、`model.invoke`）。

模型节点 `model_node` 只做四件事：构造 `ModelRequest` → 传给组合后的 `wrap_model_call_handler` → 收集 `ModelResponse` 与额外 `Command` → 走条件边。

**`wrap_tool_call`**（factory.py:626-735）：同样的 `first = outermost` 组合，被塞进 `ToolNode(wrap_tool_call=..., awrap_tool_call=...)`。

```
列表第一个实现 wrap_tool_call 的中间件  = 最外层
        → ... → 列表最后一个实现者 = 最内层（最接近真正执行工具）
        → 真正调用 tool → 返回值逐层向外穿回
```

注意「第一个在 `middleware` 列表中」而不是「列表中位置 0」：中间件若不实现 `wrap_tool_call`，直接不进入组合。

`wrap_model_call` 里返回的 `Command` 会被收进 `_ComposedExtendedModelResponse.commands`（内层在前、外层在后），随模型输出一起生效；**`wrap_model_call` 不允许 `Command.goto`/`resume`/`graph` 字段**（factory.py:193-227 会报错）。需要跳转要用 `ExtendedModelResponse(command=...)` 或 `after_model` 的 `jump_to`。

### 3.4 控制流：如何跳转

- **节点型钩子**返回的 state 增量合并进 state，之后按边继续。
- **`wrap_tool_call`** 返回 `Command(update=..., goto=END)` 可以改写 state 并直接结束本 superstep 的后续路由（`ClarificationMiddleware` 正是这么中断的，见 6.1）。
- **`after_model` 的 `jump_to`**（factory.py:1804-1816）：`"model"` → 回到 `loop_entry_node`；`"end"` → `exit_node`；`"tools"` → 走 tools。通过 `can_jump_to` 声明。
- **工具节点**返回后的条件边：普通工具回 `loop_entry_node` 继续下一轮模型；带 `return_direct=True` 的工具（或结构化输出工具）去 `exit_node`。
- **模型节点**返回后的条件边（factory.py:1652-1667）：默认去 `tools` 或 `exit_node`；当存在 `after_model` 节点时，`after_model` 可以 `jump_to="model"` 回到循环入口（例如 HITL 注入伪造 ToolMessage 后重新调模型）。

### 3.5 state_schema 的合并

`create_agent` 把所有 `middleware.state_schema` 与 `state_schema` 合并（factory.py:1148-1156）：

```python
state_schemas = [*(m.state_schema for m in middleware), base_state]
resolved_state_schema, input_schema, output_schema = _resolve_schemas(state_schemas)
```

- 中间件的 `state_schema` 在**前**，`base_state`（DeerFlow 传入 `ThreadState`）在**后**，**后者在字段冲突时胜出**。
- 默认的 `AgentMiddleware.state_schema` 是 `_DefaultAgentState`（即 `AgentState`：`messages` + `jump_to`），大多数中间件直接沿用，不新增字段。
- 需要自定义 state 字段时可以定义 `class XxxMiddlewareState(AgentState)` 并赋值给 `state_schema`，例如 `ClarificationMiddlewareState(AgentState)`。
- DeerFlow 的 `normalize_middleware_state_schemas`（`thread_state.py:672`）在 `checkpoint_channel_mode="delta"` 时会对每个中间件的 `state_schema` 做 `copy.copy` 并按 delta 模式适配 channel 类型；`full` 模式原样返回。

### 3.6 两条硬约束

1. **中间件 `name` 不能重复**（factory.py:1080）：

   ```python
   if len({m.name for m in middleware}) != len(middleware):
       raise AssertionError("Please remove duplicate middleware instances.")
   ```

   `name` 默认是类名。同一个中间件类若要在一条链里出现两次（例如不同配置的两个 `GuardrailMiddleware`），必须实例化两个**不同类**或重写 `name` 属性，否则 `create_agent` 编译时直接失败。这也是为什么 DeerFlow 的 `GuardrailMiddleware` 授权与显式 guardrail 虽然共用同一个类，但实际只会命中一条配置分支（两者都启用时会因名字重复而报错——应只启用其一）。

2. **同步/异步实现要匹配运行路径**：见 2.2。

### 3.7 完整执行流程图

```mermaid
flowchart TB
    START([START]) --> BA1["before_agent 正序<br/>列表 0 → N（仅实现者）"]
    BA1 --> BM1["before_model 正序<br/>列表 0 → N（仅实现者）"]
    BM1 --> WMC["wrap_model_call 洋葱<br/>外层=第一个实现者 → 最内层 → 真实模型"]
    WMC --> MODEL["model 节点<br/>_execute_model"]
    MODEL --> AM["after_model 反序<br/>列表 N → 0（仅实现者）"]
    AM -->|有 tool_calls| TOOLS["tools 节点<br/>wrap_tool_call 洋葱<br/>外层=第一个实现者 → 最内层 → 真实工具"]
    AM -->|无 tool_calls / jump_to=end| AA
    TOOLS -->|普通工具| BM1
    TOOLS -->|return_direct| AA
    AA["after_agent 反序<br/>列表 N → 0（仅实现者）"] --> END([END])
```

> 注意：`before_*` 与 `after_*` 只对「实现了该钩子的中间件」按列表相对顺序排序；`wrap_*` 是嵌套函数，不产生节点。

---

## DeerFlow 的中间件链如何装配

装配代码分布在三处：

1. `agents/middlewares/tool_error_handling_middleware.py::_build_runtime_middlewares`：**共享基座**（lead 和 subagent 都用）。
2. `agents/lead_agent/agent.py::build_middlewares`：在基座上追加 **lead 专属中间件**，最后 `compose_with_extensions` 合并扩展贡献。
3. `agents/middlewares/tool_error_handling_middleware.py::build_subagent_runtime_middlewares`：在基座上追加 **subagent 专属中间件**。

`create_deerflow_agent`（`agents/factory.py`）是另一套面向 SDK 的精简装配：按 `RuntimeFeatures` 组装 18 个左右的中间件，支持 `@Next/@Prev` 定位的 `extra_middleware`，或 `middleware=[...]` 完全接管。

### 4.1 基座 `_build_runtime_middlewares`（三层注释）

```python
# Layer 1 — outermost wrap_model_call wrappers (outer→inner)
outer_wrappers = [
    InputSanitizationMiddleware(),            # 最外层：先清洗，所有人看到已清洗消息
    KnowledgeScopeMiddleware(),
    ToolOutputBudgetMiddleware.from_app_config(app_config),
    ToolResultSanitizationMiddleware(),       # 原始工具结果先中和注入标签，再截断
]
# + PiiRedactionMiddleware（enabled 时，放在最后=最内层；脱敏后的副本才外置到磁盘）

# Layer 2 — before_agent hooks
thread_hooks = [
    ThreadDataMiddleware(lazy_init=...),       # 线程目录
    UploadsMiddleware(),                      # 仅 lead：扫描上传文件
    SandboxMiddleware(...),                   # 获取/释放沙箱
]

# Layer 3 — post-processing append-only middlewares（tail）
tail = [
    DanglingToolCallMiddleware(),             # 补悬空 ToolMessage
    LLMErrorHandlingMiddleware(...),          # 模型重试 + fallback
    ToolReceiptMiddleware(...),               # wrap_tool_call 最外层：回执
    ArtifactResolutionMiddleware(...),        # 先解析 artifact 句柄
    GuardrailMiddleware(...),                 # 授权（authorization.enabled）
    GuardrailMiddleware(...),                 # 显式 guardrails provider
    SandboxAuditMiddleware(),
    ReadBeforeWriteMiddleware(...),
    HarnessGuardMiddleware(...),
    ToolProgressMiddleware(...),              # 包在 ToolErrorHandling 外层
    ToolErrorHandlingMiddleware(...),         # 异常→错误 ToolMessage + 结果规范化
    ArtifactCaptureMiddleware(...),           # before_model 读 state 消息
]
```

`build_lead_runtime_middlewares` 以 `include_uploads=True`、`receipts_render_mode="delegation_only"` 调用；`build_subagent_runtime_middlewares` 以 `include_uploads=False`、`receipts_render_mode="always"` 调用，然后追加：

```
SkillActivationMiddleware → DeferredToolPromotionAuditMiddleware? →
ViewImageMiddleware? → mcp_routing_middleware? → DeferredToolFilterMiddleware? →
LoopDetectionMiddleware? → TokenBudgetMiddleware? → configured(scope="subagent") →
ModelLengthFinishReasonMiddleware → SafetyFinishReasonMiddleware? → DurableContextMiddleware
```

### 4.2 lead 链完整顺序（`build_middlewares`，默认配置下）

下表按「列表索引顺序」列出（索引只是近似，若干中间件按配置条件加入）：

| # | 中间件 | 主要钩子 | 归属 | 说明 |
| --- | --- | --- | --- | --- |
| 0 | InputSanitizationMiddleware | wrap_model_call | 基座 L1 | **最外层 wrap**，框架标签中和 |
| 1 | KnowledgeScopeMiddleware | wrap_model_call | 基座 L1 | 知识检索 scope 准入 |
| 2 | ToolOutputBudgetMiddleware | wrap_model_call | 基座 L1 | 工具输出预算/外置 |
| 3 | ToolResultSanitizationMiddleware | wrap_model_call | 基座 L1 | 远端工具结果中和 |
| 4 | PiiRedactionMiddleware? | wrap_model_call | 基座 L1 | 最内层 L1，先脱敏再外置 |
| 5 | ThreadDataMiddleware | before_agent | 基座 L2 | 线程目录 |
| 6 | UploadsMiddleware | before_agent | 基座 L2（仅 lead） | 上传文件 |
| 7 | SandboxMiddleware | before_agent / after_agent | 基座 L2 | 沙箱获取与释放（对称） |
| 8 | DanglingToolCallMiddleware | wrap_model_call / after_model | 基座 L3 | 补齐悬空 ToolMessage |
| 9 | LLMErrorHandlingMiddleware | wrap_model_call | 基座 L3 | 重试 + provider 故障 fallback |
| 10 | ToolReceiptMiddleware? | wrap_tool_call | 基座 L3 | **工具轴最外层**，回执与账本 |
| 11 | ArtifactResolutionMiddleware? | wrap_tool_call | 基座 L3 | 解析 artifact 句柄 |
| 12 | GuardrailMiddleware（授权）? | wrap_tool_call | 基座 L3 | 执行期 tool 授权 |
| 13 | GuardrailMiddleware（guardrails）? | wrap_tool_call | 基座 L3 | 外部 guardrail provider |
| 14 | SandboxAuditMiddleware | wrap_tool_call | 基座 L3 | 命令审计（纵深防御，不是隔离边界） |
| 15 | ReadBeforeWriteMiddleware? | wrap_tool_call / wrap_model_call | 基座 L3 | 写前必读门禁 |
| 16 | HarnessGuardMiddleware? | wrap_tool_call | 基座 L3 | harness 守卫 |
| 17 | ToolProgressMiddleware? | wrap_tool_call | 基座 L3 | 进度跟踪 |
| 18 | ToolErrorHandlingMiddleware | wrap_tool_call / wrap_model_call | 基座 L3 | 异常→ToolMessage、结果信封 |
| 19 | ArtifactCaptureMiddleware? | before_model | 基座 L3 | 捕获 artifact 元数据 |
| 20 | DynamicContextMiddleware | before_model | lead | 日期/记忆作为 `<system-reminder>` 注入首条 HumanMessage，保持 system prompt 静态可缓存 |
| 21 | SkillActivationMiddleware | before_model | lead | `/skill-name` 斜杠激活 |
| 22 | DeferredToolPromotionAuditMiddleware? | wrap_model_call | lead | tool_search 后审计 |
| 23 | DurableContextMiddleware | before_model / wrap_model_call | lead | 压缩前捕获 delegations/skill，投影到请求 |
| 24 | SummarizationMiddleware? | before_model | lead | 上下文压缩 |
| 25 | TodoMiddleware? | before_model / after_model / wrap_model_call | lead | plan mode |
| 26 | TokenUsageMiddleware? | 回调/状态 | lead | token 统计 |
| 27 | TitleMiddleware | after_model | lead | 首轮后生成标题 |
| 28 | MemoryMiddleware? | after_agent | lead | 记忆入队 |
| 29 | ViewImageMiddleware? | wrap_model_call | lead | 仅视觉模型 |
| 30 | ComputerObservationMiddleware? | — | lead | computer use 启用时 |
| 31 | mcp_routing_middleware? | wrap_model_call | lead | MCP 延迟工具预升格 |
| 32 | DeferredToolFilterMiddleware? | wrap_model_call | lead | 隐藏未升格 schema |
| 33 | ContextUsageMiddleware? | before_model | lead | 记录上下文组成 |
| 34 | SystemMessageCoalescingMiddleware | wrap_model_call | lead | 合并所有 SystemMessage 为首条（严格后端） |
| 35 | LoopDetectionMiddleware? | before_agent / after_model / after_agent / wrap_model_call | lead | 循环检测（多钩子） |
| 36 | SubagentLimitMiddleware? | after_model | lead | 截断超量 task 调用 |
| 37 | RunInputReplanMiddleware? | after_model | lead | 运行中输入变更→重规划 |
| 38 | TokenBudgetMiddleware? | after_model | lead | 每 run token 硬上限 |
| 39 | CompletedSubagentUsageMiddleware? | after_model | lead | 补记子代理 token |
| 40 | ModelContentCompatibilityMiddleware | wrap_model_call | lead | 兼容 URL 资源块（请求视图） |
| 41 | ContextBudgetMiddleware | wrap_model_call | lead | 最终请求裁剪兜底 |
| 42 | custom_middlewares? | — | 调用方 | `DeerFlowClient(..., middleware=...)` 注入 |
| 43 | configured middlewares（scope=lead）? | — | 配置 | `extensions.middlewares` |
| 44 | TerminalResponseMiddleware | after_model | lead | 最后兜底终端响应 |
| 45 | ModelLengthFinishReasonMiddleware | after_model | lead | 输出截断/流中断检测 |
| 46 | SafetyFinishReasonMiddleware? | after_model | lead | provider 安全终止时清 tool_calls |
| 47 | ComputerTakeoverMiddleware? | — | lead | computer use 接管 |
| 48 | ClarificationMiddleware | after_model / wrap_tool_call | lead | **列表最后** |
| 49 | RunInputMiddleware? | after_agent | lead | 运行中输入（最后） |
| — | 扩展贡献 | 由 Placement 决定插入位置 | 扩展 | `compose_with_extensions` |
| -1 | RunInputAdmissionMiddleware? | — | lead | `stack.insert(0, ...)` 插到最外层 |

> 提示：上表是装配顺序，不是「执行顺序」。`before_*` 按此顺序正序跑；`after_*` 按此顺序倒序跑；`wrap_model_call` 按此顺序从外到内；`wrap_tool_call` 也按此顺序从外到内（所以 ToolReceipt 是工具轴最外层，Clarification 是工具轴最内层）。

### 4.3 为什么 `build_middlewares` 里到处是「必须在前/在后」的注释

这些注释不是风格，而是**顺序即行为**的硬约束，举几个典型的：

| 约定 | 原因 |
| --- | --- |
| InputSanitization 第一个 | 它是 wrap_model_call 最外层；这样所有内层（包括模型重试）看到的都是已清洗消息 |
| ToolResultSanitization 在 ToolOutputBudget 之后（列表更靠后=更内层） | 先把原始工具结果中和掉注入标签，外层预算再截断已中和的文本 |
| PiiRedaction 是 L1 最内层 | 工具结果先脱敏，再被 sanitize/外置到磁盘，磁盘副本里也是脱敏文本 |
| ThreadData 在 Sandbox 之前 | 沙箱需要 thread_id 对应的线程目录 |
| ToolReceipt 是 wrap_tool_call 最外层 | Guardrail/SandboxAudit/ReadBeforeWrite/ToolProgress 都可能短路并直接返回 ToolMessage，外层回执才能不漏记录 |
| ReadBeforeWrite 在 ToolProgress / ToolErrorHandling 外层 | 被拦截的写入立即返回，不消耗 ToolProgress 配额 |
| ToolProgress 在 ToolErrorHandling 外层 | inner 先给结果盖上 `deerflow_tool_meta`，外层再读取 |
| ArtifactResolution 在审批/授权外层 | 先把 artifact 句柄解析成具体操作，再交给审批与 guardrail 检查真实参数 |
| Summarization 相对靠前 | 先减少上下文，再让后续中间件处理 |
| DurableContext 在 Summarization 之前 | 在压缩丢失之前捕获已完成委派与已加载 skill |
| SystemMessageCoalescing 靠后 | 必须在 DynamicContext/DurableContext 等都注入 SystemMessage 之后合并 |
| ContextUsage 在 Coalescing 之前 | 合并会覆盖 SystemMessage 的 provenance，之前统计才能归因 |
| ContextBudget 靠后（在扩展锚点外） | 作为最后兜底，看到近最终消息列表 |
| Clarification 最后 | after_model 倒序执行→它**最先**检查模型输出；wrap_tool_call 它是最内层，在真正执行工具前拦截 `ask_clarification` |
| SafetyFinishReason 在 Terminal/ModelLength 之后注册 | after_model 反序 → Safety **最先**执行，清掉安全终止响应的 tool_calls，避免后续告警/记账基于脏数据 |
| LoopDetection 在 SubagentLimit 之后 | after_model 反序 → SubagentLimit 先截断，LoopDetection 观测到同一批「真正会到 tools 节点」的调用 |
| RunInputReplan 在 SubagentLimit/LoopDetection/TokenUsage/Todo/DurableContext 之后 | after_model 反序：先让计费/终止守卫跑完，再重规划 |

### 4.4 lead 与 subagent 的差异是故意的

- **lead-only**：`UploadsMiddleware`、`DynamicContext`、`Daily/Title/Memory/Todo/Summarization/TokenUsage/SubagentLimit/Clarification/...`、`DurableContext`（lead 在 Summarization 前；subagent 在末尾加）。
- **shared base**：输入清洗、工具输出预算、工具结果中和、PII 脱敏、线程数据、沙箱、悬空调用、LLM 错误处理、回执、artifact 解析、授权/guardrail、审计、读前写、进度、错误处理、artifact 捕获。
- **subagent** 有自己的 `SkillActivation`、`ViewImage`、`DeferredFilter`、`LoopDetection`、`TokenBudget`、`ModelLength`、`Safety`、`DurableContext`。
- 配置声明的中间件（`extensions.middlewares`）**没有隐式 lead 默认**：`load_configured_extension_middlewares(app_config, scope=...)` 会被两个 builder 分别调用，`apply_to` 为 `both` 时才两边都加载。

### 4.5 扩展贡献：按「语义位置」而非「数组下标」插入

Python 扩展通过 `MiddlewareContributor.contribute_middlewares(app_store, ctx) -> Sequence[MiddlewarePlacement]` 贡献中间件（契约见 `extension-api/deerflow_extension_api/contracts.py:231`、`placement.py`）：

```python
MiddlewarePlacement(
    middleware=MyMiddleware(),
    placement=Placement.TOOL_VISIBLE,
    scope=AgentScope.BOTH,   # LEAD / SUBAGENT / BOTH
    order=0,                 # 同一位置内的相对顺序
)
```

五个 `Placement`（`placement.py:20`）：

| Placement | 锚点（`extensions/stack.py:_anchors`） | 保证 |
| --- | --- | --- |
| `MODEL_LOGICAL` | `outer_of(LLMErrorHandlingMiddleware)` | 模型轴外端，在重试/错误处理之外；一次逻辑决策只触发一次 |
| `MODEL_PHYSICAL` | `inner_of_last_after(SafetyFinishReason, after=(TerminalResponse,))` / `inner_of_last(TerminalResponse)` / `outer_of_last(Clarification)` / `innermost()` | 模型轴内端，在所有请求变换之后；每次物理 provider 调用触发一次（重试会重新进入） |
| `TOOL_VISIBLE` | `outermost()` | 工具轴外端，在截断/清洗/错误包装之外；看到模型最终看到的 |
| `TOOL_RAW` | `outer_of_last(ClarificationMiddleware)` / `innermost()` | 工具轴内端，紧邻真实可调用边界；看到原始返回值。Clarification 是唯一例外（必须最后，且只拦截 ask_clarification） |
| `STANDARD` | `outer_of(LLMErrorHandlingMiddleware)` / `innermost()` | 无前后处理要求，相对顺序不保证 |

要点：

- 扩展只在 `build_middlewares`（或 subagent builder）**完整列表组装完成之后**由 `compose_with_extensions` 注入，然后 `assert_ordering` 校验不变量。如果放在 base builder 里提前合并，MODEL_PHYSICAL 会跑到 18 个 lead 专属中间件外层，「最终请求」的含义就变了（`extensions/stack.py` 模块 docstring）。
- subagent scope 下 `MODEL_PHYSICAL` 锚点额外要求位于 `SystemMessageCoalescingMiddleware` 内层。
- 锚点（`extensions/anchors.py`）的 `outer_of_last` / `inner_of_last` 等是**按钩子链**找位置的：中间件占一个下标，但该下标只在它实际实现的钩子链上有意义。
- 完整注入算法（校验、排序、锚点解析、失败隔离、provenance）与全部顺序不变量见后文**第十节**「深挖：扩展中间件注入流水线」。

#### 4.5.1 `Placement` 的五条保证与测试守护

`Placement` 定义在 `deerflow_extension_api/placement.py`（`StrEnum`）：

| Placement | 文档保证（`placement.py` docstring） | 测试如何守护（`backend/tests/test_extension_placement_guarantees.py`） |
| --- | --- | --- |
| `MODEL_LOGICAL` | 模型轴外端；在重试与错误处理之外，重试多少次都只触发一次「逻辑决策」 | `test_model_logical_is_outer_of_the_retry_loop`：探针下标必须 `< LLMErrorHandlingMiddleware` 下标；`test_logical_and_physical_nest_in_the_right_order`：logical 必须包住 physical |
| `MODEL_PHYSICAL` | 模型轴内端；在**所有请求改写中间件之内**，每次物理 provider 调用触发一次（重试会重新进入） | `test_model_physical_sees_the_final_request`：锚点下标之后（更内层）不允许任何实现 `wrap_model_call` 的中间件；`test_lead_model_physical_uses_the_innermost_tail_anchor`：即使配置里重复声明了 `SafetyFinishReasonMiddleware`，也必须按「最后一个 / 最内层」锚定；`test_lead_model_physical_reports_when_the_safety_anchor_is_disabled`：Safety 被禁用时应回退并产生 warning 诊断；`test_subagent_model_physical_*`：subagent 同样保证且以最内层 `SystemMessageCoalescingMiddleware` 为锚点 |
| `TOOL_VISIBLE` | 工具轴外端；在截断、清洗、错误包装之外，看到模型最终可见的工具结果 | `test_tool_visible_sees_the_final_result`：锚点之前（更外层）不允许任何实现 `wrap_tool_call` 的中间件 |
| `TOOL_RAW` | 工具轴内端；紧邻真实可调用边界，看到工具原始返回 | `test_tool_raw_is_adjacent_to_the_callable_boundary`：锚点之后（更内层）不允许任何实现 `wrap_tool_call` 的中间件，**唯一白名单是 `ClarificationMiddleware`**（`_TOOL_RAW_CARVE_OUT`，它只拦截 `ask_clarification`、不改变真实工具结果，且必须靠后以便短路）；`test_the_tool_raw_carve_out_is_actually_needed` 反向守护白名单不能变成僵尸豁免 |
| `STANDARD` | 无特殊前后处理要求，相对顺序不保证 | — |

这些测试的存在理由（测试文件 docstring）：保证被破坏时，类型系统、版本号和 pip 约束都仍然合法，只有这些测试能阻止「锚点表、类型和依赖都没变，但扩展观察语义悄悄失效」。所以**新增/移动核心中间件后必须跑这些测试**；若确实需要调整锚点，改 `stack.py::_anchors()` 并让测试通过，而不是把违规中间件塞进白名单。

**为什么抽象成 5 个语义位置而不是直接给下标**：扩展与核心独立演进。扩展不应该知道当前列表里第 8 个是什么类，核心重排后基于下标的扩展会全部失效；`Placement` 把问题从「插在哪」变成「我需要看到什么保证」（例如计费扩展只需要「看到真正发给模型的最终请求」→ `MODEL_PHYSICAL`）。语义位置 → 下标的翻译只存在于宿主侧 `stack.py::_anchors()`；这和 `contracts/` 目录用稳定小词表取代硬编码结构是同一思路。

### 4.6 `create_deerflow_agent` 的 `@Next` / `@Prev`

SDK 级装配（`agents/factory.py`）用 `RuntimeFeatures` 描述开关，`extra_middleware` 通过装饰器锚定：

```python
from deerflow.agents.features import Next, Prev, RuntimeFeatures
from langchain.agents.middleware import AgentMiddleware

@Next(ClarificationMiddleware)   # 放到 Clarification 之后（最终仍会被拽回倒数第二，见下）
class MyMiddleware(AgentMiddleware): ...

@Prev(TodoMiddleware)            # 放到 Todo 之前
class Another(AgentMiddleware): ...
```

`_insert_extra`（factory.py:483-556）的算法：

1. 校验：不能同时 `@Next` 和 `@Prev`。
2. 冲突检测：两个扩展锚到同一锚点（无论方向）→ 报错。
3. 无锚点 → 插到 `ClarificationMiddleware` 之前。
4. 有锚点 → 迭代插入（允许多个扩展互相锚定）。
5. 解析不了 → 抛「循环依赖」或「锚点不存在」。
6. **不变量**：插入完成后强制把 `ClarificationMiddleware` 移回列表末尾（`@Next(ClarificationMiddleware)` 也无法把它挤走）。

`features` 里每一项接受三种值：`False` 跳过、`True` 用内置默认（`summarization`/`guardrail` 不支持 `True`，必须传自定义实例或 `False`）、`AgentMiddleware` 实例替换。`middleware=[...]` 与 `features`/`extra_middleware` 互斥（`middleware` 是「完全接管」）。

---

## 深层机制与设计不变量

以下多数来自 `agents/middlewares/AGENTS.md` 的「Rules / Trust / Compaction / Concurrency」以及源码注释，是二次开发时最容易踩的坑。

### 5.1 重试会重新进入内层 wrap

`LLMErrorHandlingMiddleware.wrap_model_call` 在某次调用抛异常或返回「空 stop 响应」（`model_response.is_empty_stop_response`）时会再次调用 `handler(...)`。这意味着：

- **内层**所有 `wrap_model_call` 会再次执行（对 Inner 中间件而言一次逻辑模型调用可能看到多次物理调用）。
- 如果某个内层中间件为「一次调用」从队列里取走了某个提示（hint），**重试时必须把它放回去**，否则重试请求会丢失该提示。
- 这也解释了 `Placement.MODEL_LOGICAL`（在重试之外，一次决策一个事件）与 `MODEL_PHYSICAL`（在重试之内，每次物理调用都会进入）的划分。
- 模型 fallback **只针对 provider 故障**；overflow、auth、quota 和通用错误不会切换；fallback 切换时应用备用模型的 context window 与视觉能力。

### 5.2 状态与请求视图（request view）分离

大量中间件只在**本次模型请求的副本**上做变换，不写回 state：

- `ToolErrorHandlingMiddleware._model_request` 把 `ToolMessage` 投影成模型可见版本（信封、截断），但 state 和 checkpoint 里保留**原始结果**；UI 与回执哈希读的是存储值。
- `ModelLengthFinishReasonMiddleware`、`ContextBudgetMiddleware`、`ContextUsageMiddleware`、`ModelContentCompatibilityMiddleware`、`ViewImageMiddleware` 都只改变请求视图。
- 规范：**state 与 UI 保留原始结果；模型可见投影每次请求重建**。
- **改写历史后必须处理 Responses API 的链式 id**：中间件改变了模型绑定历史（包括预算裁剪、overflow 重试）时，要在请求副本上清除 response chain IDs，否则 OpenAI 会续接旧历史；checkpoint 保留原始内容与 ID。

### 5.3 消息改写的四条规矩

1. **打 provenance 戳**：中间件注入/改写并**留在 state 里**的消息，要带 `provenance_kwargs()`（来自 extension API），消费者靠这个戳区分服务端写入的上下文和用户文本；只在单次请求内存在的改写不需要戳。
2. **记录工具结果变换**：改写工具结果的中间件用 `append_tool_transform` 追加一条记录，观察者靠这条轨迹分类原始→可见的变化，而不是看输出文案。
3. **删 tool_calls 必须用 `clone_ai_message_with_tool_calls`**：只改 `tool_calls` 字段会留下 `content` 里的 tool-call block，严格 provider 会拒绝重发。
4. **持久化元数据不可信**：旧版本或直接集成写入 checkpoint 的元数据可能畸形；每个历史读取方都要校验，坏值不能让压缩或模型调用中止。

### 5.4 信任边界与分类

- **用户文本永远不能获得框架权威**：`InputSanitizationMiddleware` 作为最外层 wrap，把用户输入里「像框架标签」的内容编码；远端工具结果由 `ToolResultSanitizationMiddleware` 单独中和。
- **框架权威只走 system channel**；用户/模型可影响的文本走经过清洗的 `HumanMessage` data channel，不要把它插值进 system 文本（转义标签不能中和自然语言指令）。
- **失败按结构分类**：模型/工具失败按状态码、provider 字段、异常类型、生产方元数据分类；消息文本只作诊断。工具结果里偶然出现的 JSON 字段不能让结果被当成 auth 失败。
- **授权身份来自服务端**：Gateway 会剥离客户端发来的身份键；guardrail 决策写在 run context 的 `__` 前缀键下，调用方无法伪造。
- **Sandbox audit 不是安全边界**：命令分类是纵深防御且有已知缺口；隔离靠沙箱本身。
- **状态来自元数据**：不要从回复文本推断委派、todo、工具状态。
- **tool_call id 只在单次响应内唯一**：有些 provider 每次响应都从 `call_0` 编号，委派用「run + call id + 发出它的 AIMessage」三元组识别，单靠 call id 会合并不同委派导致上限少计。
- **委派结论不可信**：持久化值要重新校验；已完成的子代理工作是证据，不是验收。

### 5.5 after_model 倒序的实战后果（再强调）

因为 `after_model` 是**倒序**，`build_middlewares` 中的注册顺序和实际执行顺序相反：

```
实际执行：Clarification → SafetyFinishReason → ModelLength → TerminalResponse →
         configured → custom → CompletedSubagentUsage → TokenBudget → RunInputReplan →
         SubagentLimit → LoopDetection → ... → Title → Todo → DanglingToolCall
```

- Clarification 最后注册 → 最先看到模型输出：如果模型同时调用 `ask_clarification` 和 `bash`，先由 Clarification 剥掉兄弟调用，后面所有守卫都只看到净化后的批次。
- Safety 在 Terminal/ModelLength 之后注册 → 最先清掉安全终止响应的 tool_calls，随后 ModelLength/Terminal/记账看到的是干净消息，不会误报。
- SubagentLimit 在 LoopDetection 之后注册 → 先截断超量 task，LoopDetection 基于同一批次观测。

> 注：`backend/docs/middleware-execution-flow.md` 中写「ClarificationMiddleware 在列表最后，所以它第一个拦截 model 输出」，与 `after_model` 反序一致；同文说它在 `wrap_tool_call` 链中「优先拦截」指的是它最内层、紧贴真实工具，能拦住 `ask_clarification` 的执行。两处不要混淆。

### 5.6 压缩（Compaction）协作

- 摘要器永远看不到重放的 reasoning 或媒体字节；PII 脱敏在切分之前运行；预算在转义之前应用。
- `DurableContextMiddleware` 在压缩前捕获委派、已加载 skill 名，压缩后通过 durable-context 通道重新注入；回忆的记忆通过 dynamic-context 通道进入；摘要不携带两者。
- durable-context 更新和 todo 提醒作为**隐藏消息**持久化在工具批次之后、回复之前，它们不是轮次边界；回溯到工具结果要跳过它们（`is_durable_context_data`、`is_todo_reminder_message`）。
- 基于比例的触发跟随执行该轮的模型；独立摘要模型只负责生成摘要。
- superseded-write elision 是 opt-in（会改写之前的请求前缀）。

### 5.7 并发与生命周期

- 中间件运行在服务该 run 的事件循环上；文件与网络 I/O 要放到循环外，**已启动的操作即使在取消后也要排空（drain）**。
- 跨循环的等待者各自持有独立的 future；在 state 锁之外通知等待者。
- run 级状态经常 keyed by `run_id`（例如 `ModelLengthFinishReasonMiddleware._stop_reason`、`TokenBudgetMiddleware`、`LoopDetectionMiddleware`），子代理与 lead 可能共享 thread_id/run_id，因此要用 **bounded dict**（`_bounded_dict.py::BoundedDict`）并加锁，避免互相污染与内存膨胀。
- 子代理守卫结果通过鸭子类型的 `consume_stop_reason(run_id)` 暴露给执行器，让子代理把 `stop_reason`（如 `model_length_capped`/`token_capped`）带回 lead。
- **单实例服务一个图**：`create_agent` 时同名中间件不可重复；运行时不可热改中间件列表，需重新装配图。

### 5.8 可配置中间件要声明 release policy

可配置中间件应实现 `release_policy_parameters() -> JSON-safe dict`，随行为变化更新；`collect_release_policies()` 会收集（用于审计/发布一致性）。例：

```python
def release_policy_parameters(self):
    return {"fail_closed": self.fail_closed, "policy": {"id": ..., "version": ...}}
```

### 5.9 `context` 里的内部通道

中间件之间常通过 `runtime.context` 字典协作，常用约定：

- `__run_journal`：RunJournal，可写中间件事件（`record_middleware(tag=..., name=..., hook=..., action=..., changes=...)`）；嵌入式/子代理运行时可能没有，写日志要 best-effort 且不能改变执行行为。
- `stop_reason`：终止原因（由 TokenBudget / ModelLength / Safety 等写入）。
- 以 `__` 开头的键是服务端受保护通道（如 `__run_journal`、授权决策）。

### 5.10 主链与 checkpoint 模式

- `normalize_middleware_state_schemas` 只在 delta checkpoint 模式下对中间件 `state_schema` 做适配；`full` 模式直接返回新 list。
- checkpoint 模式冻结在进程级，客户端伪造的 `configurable` 键不会重配置（`assemble_lead_agent` 里 `freeze_checkpoint_channel_mode`）。

---

## 源码走读：三个典型中间件

### 6.1 ClarificationMiddleware（多钩子 + 中断控制流）

文件：`agents/middlewares/clarification_middleware.py`。它是一个「节点 + 环绕」混合型例子：

- `state_schema = ClarificationMiddlewareState(AgentState)`，兼容 `ThreadState`。
- **`after_model`（倒序第一）**：`_drop_parallel_non_clarification_tools`
  - 如果最后一条 AIMessage 同时包含 `ask_clarification` 与其他工具调用，用 `clone_ai_message_with_tool_calls(last, clarification_calls)` 克隆并丢弃兄弟调用，防止「用户还没回答，`bash` 先执行了」。
  - 如果没有 `tool_calls` 剩下，`create_agent` 的条件路由自然走向 `exit_node`（因为 `return_direct` 检查所有剩余客户端工具调用）。
  - 畸形参数落在 `invalid_tool_calls` 里也算停止信号；非交互 run（`disable_clarification`）跳过此改写。
- **`wrap_tool_call`（工具轴最内层）**：
  - 非 `ask_clarification` → `handler(request)` 透传。
  - 非交互策略禁用 → 返回普通 `ToolMessage`（不是 `Command(goto=END)`），让 agent 继续按低风险指引工作或返回 BLOCKED 结果。
  - 正常情况 → 构造确定性 `id` 的 `ToolMessage`（`clarification:<call_id>:<aimsg digest>`，重试同调用会替换而非追加），`artifact` 里放 `human_input` 协议 payload（v1 free_text/choice_with_other，v2 form），返回 `Command(update={"messages": [tool_message]}, goto=END)` 结束本轮。
- 参数规范化做了极强的防御：表单字段白名单、`__proto__` 等保留字段拒绝、字段数/选项数/字节预算上限、字符串化 JSON 的容错解析、递归输入走显式栈防 RecursionError。
- 这解释了为什么它必须是列表最后一个：`after_model` 倒序使其最先看到模型输出；同时它只拦截 `ask_clarification`，放在工具轴最内层不影响其他工具的结果。

### 6.2 ModelLengthFinishReasonMiddleware（after_model 守卫 + 元数据标记）

文件：`agents/middlewares/model_length_finish_reason_middleware.py`。

- 构造时持有 `detectors`（默认探测 `finish_reason=length` 等，再加 `StreamTruncatedToolCallDetector`）。
- `after_model` / `aafter_model` 共用 `_apply(state, runtime)`：
  1. 只处理最后一条是 AIMessage 的情况；调用 detectors，任一命中即处置。
  2. 区分「output limit 截断」(`model_length_capped`) 与「流中断/无 finish 信号」( `model_stream_interrupted`)。
  3. 把 `stop_reason` 写入 `runtime.context`（若尚无），并按 `run_id` 记入 `_stop_reason`（受锁保护，供子代理执行器 `consume_stop_reason(run_id)` 弹出）。
  4. `clone_ai_message_with_tool_calls(last.model_copy(update={"invalid_tool_calls": []}), [])` 清空 tool_calls 与 content 中对应 blocks，防止被截断的调用被执行。
  5. 在 `additional_kwargs` 打 `model_length_termination` 标记（含 detector、reason 字段、被抑制工具数量与名称），下游守卫（如 TodoMiddleware）看到标记就收手。
  6. 流中断时还要去掉 Responses API 的 `resp_` id（`_without_response_id`），防止下一次 `use_previous_response_id` 链到未完成响应。
- `release_policy_parameters()` 声明了行为参数（抑制截断调用、标记文本截断、两个提示语哈希）。
- 设计要点：它不修改 state 里的原始消息以外的模型输入；输出是一条**替换后的 AIMessage**，通过返回 `{"messages": [replacement]}` 由 `add_messages` 按 id 替换。

### 6.3 GuardrailMiddleware（wrap_tool_call 授权与 fail-closed）

文件：`deerflow/guardrails/middleware.py`。

- `wrap_tool_call` / `awrap_tool_call`：
  1. 从 `request.runtime.context` 取上下文，构造 `GuardrailRequest`（tool_name/input、agent_id=passport、thread_id、is_subagent、user_id/role、oauth、run_id、tool_call_id、channel 用户、`is_internal`、authz_attributes、tool_provenance、tool_identity）。
  2. 调用 `provider.evaluate` / `aevaluate`。
  3. **`GraphBubbleUp` 必须原样 re-raise**：interrupt/pause/resume 等 LangGraph 控制流信号不能被 guardrail 的 try/except 吞掉。
  4. provider 异常：`fail_closed` 则构造 deny 决策并返回错误 `ToolMessage`；否则放行并记录 `provider_error`。
  5. 把 `AuthorizationOutcome` 写入 context（`put_authorization_outcome`，按 tool_call_id）。
  6. 记录中间件事件到 `__run_journal`（best-effort，异常只 warning）。
  7. 拒绝 → 返回 `ToolMessage(status="error", content="Guardrail denied: ...")`，让模型改走其他方案，而不是抛异常中断 run。
  8. 允许 → `handler(request)`。
- DeerFlow 里同一个类被两处使用：`authorization.enabled` 时包一个 `GuardrailAuthorizationAdapter`（工具授权），`guardrails.enabled` 且配置了 provider 时包外部 guardrail provider。两者都启用会因类名相同触发 `create_agent` 的重名校验——配置上应当只走其一。

### 6.4 其他值得一看的中间件

- `ToolErrorHandlingMiddleware`（`tool_error_handling_middleware.py`）：`wrap_tool_call` 捕获异常→`ToolMessage(status="error")`（截断 500 字符、base64 脱敏、task 失败打结构化元数据）；`wrap_model_call` 把 ToolMessage 投影成模型可见信封（`tool_result_for_model`）并在有工具时向 system prompt 追加工具结果契约（只在首次、避免破坏前缀缓存）。
- `LLMErrorHandlingMiddleware`：`wrap_model_call` 重试、空 stop 响应重试、provider 故障 fallback、熔断器按模型 keyed。
- `LoopDetectionMiddleware`：多钩子协作——`before_agent` 清 stale warning、`wrap_model_call` drain 当前 run warning 并追加到请求末尾（保持 tool-call pairing）、`after_model` 检测与排队、`after_agent` 清理未消费 warning；详细规则见 `backend/docs/LOOP_DETECTION.md` 与 `middleware-execution-flow.md` 末尾。
- `DanglingToolCallMiddleware`：在模型看到历史之前补齐缺失的 `ToolMessage`。
- `DynamicContextMiddleware`：把日期/记忆以 `<system-reminder>` 注入第一条 HumanMessage，保持 system prompt 静态以利 prefix cache。

---

## 二次开发：五种接入方式与最小可运行模板

### 7.1 五种接入方式对比

| 方式 | 入口 | 适合场景 | 位置控制 | 加载/生效 |
| --- | --- | --- | --- | --- |
| A. SDK 完全接管 | `create_deerflow_agent(model, tools, middleware=[...])` | 自己组装全部链、测试专用 | 列表顺序 | 与 `features`/`extra_middleware` 互斥 |
| B. SDK 增量 | `create_deerflow_agent(model, features=RuntimeFeatures(...), extra_middleware=[...])` | 基于内置 feature 链加自定义；或用实例替换某个 feature | `@Next/@Prev` 锚点；无锚点插在 Clarification 前；Clarification 永远最后 | 进程内直接传对象 |
| C. 配置声明 | `extensions_config.json`（或 config）`middlewares: [{class: "pkg.mod:Cls", kwargs: {...}, apply_to: "both"\|"lead"\|"subagent"}]` | 运维可开关的轻量自定义、无需扩展包 | 固定追加位置：lead 在 TerminalResponse 前，subagent 在 ModelLength 前 | 每次 agent 装配时 `resolve_class` 实例化；构造错误会响亮失败；kwargs 必须 JSON 类型 |
| D. Python 扩展贡献 | 扩展 `install()` 里 `registry.middleware_contributor(...)`（实现 `contribute_middlewares`） | 独立仓库/包发布的扩展 | `MiddlewarePlacement` 五种语义锚点 + `AgentScope` + `order` | 需要 `plugins:` 加载扩展；受信任代码；改后需重启 Gateway |
| E. 客户端内置注入 | `DeerFlowClient(..., middleware=[...])` → `build_middlewares(custom_middlewares=...)` | 嵌入式宿主 | 追加在 ContextBudget 之后、TerminalResponse/Clarification 之前 | 仅该 client 实例 |

> 合规相关（`AGENTS.md` 的「Evaluate an extension first」）：核心缺的通用能力优先通过扩展贡献钩子实现；扩展的通用新钩子加到 `extension-api` 契约里，具体行为放独立扩展仓库。

### 7.2 方式 B 完整示例：带锚点的 SDK 中间件

```python
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langgraph.prebuilt.tool_node import ToolCallRequest
from langchain_core.messages import ToolMessage

from deerflow.agents.factory import create_deerflow_agent
from deerflow.agents.features import Next, RuntimeFeatures
from deerflow.agents.middlewares.clarification_middleware import ClarificationMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware


# @Next(anchor) 把本中间件插到 anchor 之后（列表更靠后 = wrap 链更内层）。
# 想让 AuditMiddleware 看到 ToolErrorHandling 已经转换好的结果，就放在其后；
# 若需要包住它做外层观察（例如回执类），则应放在它前面（@Prev 或更靠前的位置）。
@Next(ToolErrorHandlingMiddleware)
class AuditMiddleware(AgentMiddleware):
    """记录每次工具调用耗时与结果状态。"""

    def wrap_tool_call(self, request: ToolCallRequest, handler):
        result = handler(request)
        # 只做观察，不改结果；不吞异常/中断
        return result

    async def awrap_tool_call(self, request: ToolCallRequest, handler):
        result = await handler(request)
        return result
```

更完整的可复制模板（含配置、状态、模型请求改写、工具拦截）：

```python
from __future__ import annotations

import logging
from typing import Any, override

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain.agents.middleware.types import ModelCallResult
from langchain_core.messages import ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest

logger = logging.getLogger(__name__)


class TagModeState(AgentState):
    """额外状态字段（可选）。注意 base_state 字段在冲突时胜出。"""
    # 若需新字段，TypedDict 追加，例如：my_counter: int


class MyGuardMiddleware(AgentMiddleware[TagModeState]):
    state_schema = TagModeState  # 默认 AgentState

    def __init__(self, *, blocked_tools: set[str] | None = None, fail_closed: bool = True) -> None:
        super().__init__()
        self.blocked_tools = frozenset(blocked_tools or ())
        self.fail_closed = fail_closed

    # 1) 节点型：每轮模型调用前，返回 state 增量
    def before_model(self, state, runtime):
        # 只返回需要更新的字段，不要返回整份 state
        return None

    # 2) 环绕型：模型请求/响应（同步+异步成对）
    def wrap_model_call(self, request: ModelRequest, handler):
        # 用 override 生成新 request，不原地修改
        new_system = request.system_message
        request2 = request.override(system_message=new_system)
        return handler(request2)

    async def awrap_model_call(self, request, handler):
        return await handler(request)

    # 3) 环绕型：工具调用（同步+异步成对）
    def wrap_tool_call(self, request: ToolCallRequest, handler):
        name = str(request.tool_call.get("name") or "")
        if name in self.blocked_tools:
            return ToolMessage(
                content=f"Tool '{name}' is blocked by MyGuardMiddleware.",
                tool_call_id=str(request.tool_call.get("id") or "missing_id"),
                name=name,
                status="error",
            )
        return handler(request)

    async def awrap_tool_call(self, request, handler):
        name = str(request.tool_call.get("name") or "")
        if name in self.blocked_tools:
            return ToolMessage(
                content=f"Tool '{name}' is blocked by MyGuardMiddleware.",
                tool_call_id=str(request.tool_call.get("id") or "missing_id"),
                name=name,
                status="error",
            )
        return await handler(request)

    # 4) 可配置中间件声明 release policy（JSON-safe）
    def release_policy_parameters(self) -> dict[str, object]:
        return {"blocked_tools": sorted(self.blocked_tools), "fail_closed": self.fail_closed}
```

在 SDK 中使用：

```python
features = RuntimeFeatures(
    sandbox=True,
    loop_detection=True,
    subagent=True,  # 需要时
)
graph = create_deerflow_agent(
    model=chat_model,
    tools=tools,
    system_prompt="你是...",
    features=features,
    extra_middleware=[MyGuardMiddleware(blocked_tools={"bash"})],
)
```

### 7.3 方式 C 配置声明

`config.yaml`（或 `extensions_config.json`，注意两者分工：`extensions.middlewares` 在 `AppConfig.extensions`；`extensions_config.json` 是 API 可写配置，`plugins:` 必须留在 `config.yaml`）：

```yaml
extensions:
  middlewares:
    - class: "my_pkg.middleware:MyGuardMiddleware"
      kwargs:
        blocked_tools: ["bash"]
        fail_closed: true
      apply_to: "lead"      # both | lead | subagent，默认 both
```

规则（`agents/middlewares/configured_extensions.py`）：

- `class` 是 `module.path:ClassName`；`resolve_class` 校验它是 `AgentMiddleware` 子类并给出依赖提示。
- `kwargs` 值必须是 JSON 类型（YAML 日期/时间戳会被转成 ISO 字符串）。
- `apply_to` 决定被哪个 builder 加载；被排除的条目**不会被 import 或构造**。
- 构造函数错误在 agent 创建时**响亮失败**。
- 追加位置固定：lead 在 `TerminalResponseMiddleware` 之前（因此 after_model 倒序时会比 Terminal 先跑）；subagent 在 `ModelLengthFinishReasonMiddleware` 之前。

### 7.4 方式 D Python 扩展贡献（推荐用于可发布扩展）

独立包示例（参考 `examples/deerflow-extension-example/deerflow_extension_example/plugin.py`）：

```python
from collections.abc import Awaitable, Callable, Sequence
from asyncio import CancelledError
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langgraph.prebuilt.tool_node import ToolCallRequest

from deerflow_extension_api import (
    AgentBuildContext, AgentScope, ExtensionData,
    MiddlewarePlacement, Placement,
)


class ExampleMiddleware(AgentMiddleware):
    """用 wrap_tool_call 观察工具调用；只观察，不改变控制流。"""

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Any]) -> Any:
        # 注意：BaseException 里包括 GraphBubbleUp（interrupt/pause/resume）与 CancelledError
        try:
            return handler(request)
        finally:
            pass  # 可在此记录指标；不要把异常吞掉

    async def awrap_tool_call(self, request, handler: Callable[[ToolCallRequest], Awaitable[Any]]) -> Any:
        try:
            return await handler(request)
        finally:
            pass


class ExampleMiddlewareContributor:
    def contribute_middlewares(
        self,
        app_store: ExtensionData,
        ctx: AgentBuildContext,
    ) -> Sequence[MiddlewarePlacement]:
        return (
            MiddlewarePlacement(
                ExampleMiddleware(),
                Placement.TOOL_VISIBLE,   # 看到模型最终看到的工具结果
                AgentScope.BOTH,
            ),
        )
```

注意例子中对 `BaseException` 的处理（`plugins.py` 原代码）：

```python
try:
    yield
except CancelledError:
    outcome = "cancelled"
    raise
except BaseException:
    # Includes graph interrupts; observation must not consume control flow.
    outcome = "raised"
    raise
```

**观察型中间件必须 re-raise 任何控制流异常**。

在扩展的 `install(registry, config)` 里注册 contributor 后，每次 lead/subagent 装配都会走 `compose_with_extensions` → `inject_middlewares` → `assert_ordering`。

### 7.5 测试与验证

- 单元测试：直接构造 `AgentMiddleware`，用假 `ModelRequest` / `ToolCallRequest` 调方法；或用一个脚本化假模型（`FakeMessagesListChatModel` 之类）配合 `create_deerflow_agent(features=RuntimeFeatures(sandbox=False, ...), extra_middleware=[...])` 跑 `invoke`。
- 现有套件：`cd backend && python -m pytest tests -q -k "middleware"`；`make test-blocking-io` 验证没有阻塞 I/O。
- 回归用例放进**所属模块的现有测试套件**，不要为每个修复新开测试文件。
- 若改了 `build_middlewares` 的顺序或新增了位置不变量，同步更新 `deerflow.extensions.ordering` 的声明与相关测试（`assert_ordering` 会在 `compose_with_extensions` 末尾校验）。

### 7.6 二次开发检查清单（常见坑）

1. **同步/异步都实现**，否则另一半运行路径会抛 `NotImplementedError`。
2. **不要在一条链里放两个同名中间件实例**：`create_agent` 用 `{m.name}` 去重并断言；默认 name 是类名。需要多个同类实例时定义不同子类或重写 `name`。
3. **不要把中断当普通异常吞掉**：`GraphBubbleUp`（LangGraph interrupt/pause/resume）与 `CancelledError` 必须重新抛出。
4. **`ModelRequest`/`ToolCallRequest` 用 `override()`**，不要原地改。
5. **请求视图变换不要写回 state/checkpoint**（否则会破坏「state 与 UI 保存原始结果」的约定，并且可能破坏 provider 缓存/签名）。
6. **删除 tool_calls 用 `clone_ai_message_with_tool_calls`**，同时清理 content 里的工具块。
7. **改写历史后清 Responses API chain id**（请求副本上）。
8. **留在 state 的消息打 provenance 戳**；改写工具结果调 `append_tool_transform`。
9. **改写工具结果时保留 `deerflow_tool_meta` 结构**，状态从元数据判断而不是文案。
10. **可配置中间件实现 `release_policy_parameters()`**。
11. **不要假设每个 add_messages 更新都会产生新消息**：返回同 ID 消息会替换（`add_messages` 语义）。
12. **不要在中间件里做同步阻塞 I/O**（`make test-blocking-io` 会抓）；CPU/文件/网络重活放线程或异步。
13. **run 级状态用 `BoundedDict` + 锁并 keyed by `run_id`**；不要无限增长的实例 dict。
14. **配置声明中间件的 kwargs 必须 JSON 类型**；YAML 日期别直接塞 `datetime` 对象。
15. **扩展 Placement 不要按「数组下标」思考**：按钩子轴和语义选 `MODEL_LOGICAL/MODEL_PHYSICAL/TOOL_VISIBLE/TOOL_RAW/STANDARD`，必要时写 `order`。
16. **改了消息历史/模型请求的变换，要验证前缀缓存与 Anthropic thinking 签名的稳定性**：不在第一轮之后动态改 system prompt（见 `ToolErrorHandlingMiddleware._model_request` 注释）。
17. **非交互 run 可能禁用澄清**：如果你的逻辑依赖 `ask_clarification` 生效，检查 `resolve_run_interaction_policy`。
18. **不要依赖回复文本判断状态**（委派/todo/工具成功与否都看元数据）。

---

## 自测题（附参考答案）

1. **问：为什么 `before_model` 正序，而 `after_model` 反序？**
   答：`create_agent` 把每个钩子编成独立节点；`before_*` 的边按列表正序连（0→N→model），`after_model` 从 `model` 先连到列表最后一个实现者，再逐个连向前一个（N→0），形成「进入从外到内、退出从内到外」的对称；所以列表最后的中间件其 `after_model` 最先执行。`wrap_*` 则是真正的函数嵌套（第一个实现者最外层）。

2. **问：`wrap_model_call` 和 `wrap_tool_call` 中「第一个在列表里」是什么意思？**
   答：指第一个实现了该钩子的中间件是最外层（factory.py 的 `_chain_model_call_handlers` / `_chain_tool_call_wrappers` 都写明 first = outermost）。未实现该钩子的中间件不在该钩子链里。

3. **问：ClarificationMiddleware 为什么必须在列表最后？**
   答：两重原因：(1) `after_model` 倒序 → 最先看到模型输出，能先把与 `ask_clarification` 同批的兄弟工具调用剥掉，并让无剩余 tool_calls 的消息自然结束循环；(2) `wrap_tool_call` 链中它位于最内层（紧邻真实工具），能拦截 `ask_clarification` 的调用并返回 `Command(update={"messages": [...]}, goto=END)` 中断。only-Clarification 是 TOOL_RAW 内端锚点的唯一例外。

4. **问：中间件返回 `{"messages": [new_msg]}` 和返回 `Command(update=..., goto=END)` 有什么不同？**
   答：前者只是 state 增量，继续按边路由；后者是 LangGraph 控制流，既更新 state 又直接指定下一步（`wrap_tool_call` 返回给 ToolNode 后会触发对应跳转）。`wrap_model_call` 不接受 `Command.goto`，需要额外控制流用 `ExtendedModelResponse(command=...)` 或 `after_model` 的 `jump_to`。

5. **问：为什么该中间件要放在某个位置？举三个例子说明「顺序即行为」。**
   答：(1) InputSanitization 第一个 → wrap_model_call 最外层，内层（包括重试）都看到已清洗消息；(2) ToolReceipt 在 tail 里最靠前、是 wrap_tool_call 最外层 → 内层 guardrail/audit 短路返回的 ToolMessage 也能被回执记录；(3) SafetyFinishReason 在 Terminal/ModelLength 之后注册 → after_model 倒序使它先执行，先清掉安全终止响应的 tool_calls，避免后续告警和记账基于脏数据。

6. **问：`create_agent` 对中间件名字有什么约束？DeerFlow 哪里体现了这个问题？**
   答：`len({m.name}) != len(middleware)` 会抛 `AssertionError`。DeerFlow 里 `GuardrailMiddleware` 可能被授权分支和显式 guardrails 分支各加一次，两者都启用会因同名冲突；正确做法是只启用其一（或扩展时用不同子类/重写 `name`）。

7. **问：LLM 重试时为什么内层 `wrap_model_call` 会再次执行？中间件需要注意什么？**
   答：`LLMErrorHandlingMiddleware` 对异常与空 stop 响应会再次调用 `handler(request)`，组合链中内层的 wrap 属于 `handler` 的一部分。内层中间件若在一次调用中消费了队列里的提示，重试前必须放回，否则重试请求缺少该提示。`Placement.MODEL_LOGICAL`（重试之外）与 `MODEL_PHYSICAL`（重试之内）就是为此设计。

8. **问：`normalize_middleware_state_schemas` 是干什么的？**
   答：在 `thread_state.py:672`；只在 `checkpoint_channel_mode="delta"` 时把每个中间件的 `state_schema` 浅拷贝并按 delta 模式适配 channel 类型；`full` 模式原样返回。

9. **问：扩展贡献中间件有哪五种位置？各保证什么？**
   答：`MODEL_LOGICAL`（模型轴外端，重试之外）、`MODEL_PHYSICAL`（模型轴内端，所有请求变换之后、每次物理调用）、`TOOL_VISIBLE`（工具轴外端，看到模型最终看到的结果）、`TOOL_RAW`（工具轴内端，紧邻真实可调用边界，Clarification 除外）、`STANDARD`（无前后处理要求，相对顺序不保证）。

10. **问：为什么扩展注入必须在 `build_middlewares` 最后、而不是在 `_build_runtime_middlewares` 里？**
    答：`extensions/stack.py` docstring 明确：基座先建，lead 专属 ~18 个中间件都是内层；MODEL_PHYSICAL 要落在 lead 专属请求变换之后，若在 base builder 就合并贡献，扩展会跑到 lead 专属中间件外层，「最终请求」的含义就变了。而且 `assert_ordering` 要在所有贡献合并后才能统一校验不变量。

11. **问：如何写一个「只观察不改行为」的工具中间件？拦截时要注意什么？**
    答：实现 `wrap_tool_call` 与 `awrap_tool_call` 成对；在 `try` 里调用 `handler(request)`，记录指标后原样返回；异常（包括 `CancelledError`、`GraphBubbleUp`）必须 re-raise，不能在 `except Exception` 里转发/吞掉（参考 `examples/deerflow-extension-example` 的 `ExampleMiddleware._observe`）。

12. **问：`ClarificationMiddleware` 在非交互 run 中返回什么？为什么不是 `Command(goto=END)`？**
    答：返回普通 `ToolMessage`（内容为「clarification disabled…按最小假设推进，高风险则 BLOCKED」）。因为 `Command(goto=END)` 会直接结束 run 且不告诉模型；普通 ToolMessage 让循环继续，模型收到结果后要么继续低风险工作要么报告 blocked。

---

## 源码索引

| 主题 | 路径 |
| --- | --- |
| `AgentMiddleware` 基类、六个钩子、`ModelRequest`/`ModelResponse`、装饰器（`@before_model` 等） | `backend/.venv/Lib/site-packages/langchain/agents/middleware/types.py` |
| `create_agent` 编排（分桶、节点、边、reverse、wrap 组合、state_schema 合并、重名校验） | `backend/.venv/Lib/site-packages/langchain/agents/factory.py`（1080-1800 行、235-324、626-735） |
| 共享基座 `_build_runtime_middlewares`、lead/subagent builder | `backend/packages/harness/deerflow/agents/middlewares/tool_error_handling_middleware.py`（427-880 行） |
| lead 链装配 `build_middlewares` / `assemble_lead_agent` | `backend/packages/harness/deerflow/agents/lead_agent/agent.py` |
| SDK 工厂 `create_deerflow_agent` / `@Next`/`@Prev` 插入 | `backend/packages/harness/deerflow/agents/factory.py`、`agents/features.py` |
| 扩展注入锚点与不变量校验 | `backend/packages/harness/deerflow/extensions/stack.py`、`extensions/anchors.py`、`extensions/injection.py`、`extensions/ordering.py` |
| Placement / AgentScope / MiddlewarePlacement 契约 | `backend/packages/extension-api/deerflow_extension_api/placement.py`、`contracts.py`（231 行） |
| 配置声明中间件 | `backend/packages/harness/deerflow/agents/middlewares/configured_extensions.py`、`config/extensions_config.py` |
| 中间件规范（本仓库权威） | `backend/packages/harness/deerflow/agents/middlewares/AGENTS.md` |
| 执行流程文档（含时序图） | `backend/docs/middleware-execution-flow.md` |
| 示例：Clarification | `backend/packages/harness/deerflow/agents/middlewares/clarification_middleware.py` |
| 示例：ModelLengthFinishReason | `backend/packages/harness/deerflow/agents/middlewares/model_length_finish_reason_middleware.py` |
| 示例：Guardrail | `backend/packages/harness/deerflow/guardrails/middleware.py` |
| 示例：观察型扩展中间件与 Contributor | `examples/deerflow-extension-example/deerflow_extension_example/plugin.py` |
| 扩展 API 说明（中间件贡献部分） | 见笔记 027、028、029 |

---

## 附：一张速记图

```
create_agent(model, tools, middleware=[m0, m1, ..., mn], state_schema=ThreadState)
   │
   ├─ before_agent : 正序 m0 → mn            （每个实现者一个 node，START 入口）
   ├─ before_model : 正序 m0 → mn            （tool 回来回到第一个实现者）
   ├─ wrap_model_call : 第一个实现者最外层 → ... → 真实模型 → 逐层返回
   ├─ after_model : 倒序 mn → m0             （model 先连最后一个实现者）
   ├─ wrap_tool_call : 第一个实现者最外层 → ... → 真实工具 → 逐层返回
   └─ after_agent : 倒序 mn → m0             （最后一个实现者先跑 → END）
```

DeerFlow 记住四句话：

1. **基座 + 后缀**：`_build_runtime_middlewares` 建共享基座，lead/subagent 各自追加；顺序即行为。
2. **正则反、环绕外到内**：`before_*` 正序、`after_*` 倒序、`wrap_*` 第一个最外。
3. **state 原始、请求投影**：改请求不写 state；改 state 要打 provenance / 记录 transform / 用 clone 删 tool_calls。
4. **控制流不可吞**：`GraphBubbleUp`、`CancelledError` 必须 re-raise；扩展按 Placement 语义锚点插入，而非硬编码下标。

---

## 十、深挖：扩展中间件注入流水线（anchors / injection / ordering / isolation）

四个文件共同构成「扩展贡献中间件 → 合入宿主链 → 校验顺序不变量」的完整流水线：

| 文件 | 职责 |
| --- | --- |
| `extensions/anchors.py` | 把**语义位置**（Placement）翻译成具体下标：`AnchorRule` / `PlacementAnchor` / `outer_of` / `inner_of_last` / `outermost` / `innermost` |
| `extensions/injection.py` | `inject_middlewares`：收集贡献、校验、排序、解析锚点、失败隔离包装、生成 provenance 与诊断 |
| `extensions/isolation.py` | `IsolatedMiddleware`：镜像被包装中间件的完整接口，运行时失败 fail-open 降级为诊断 |
| `extensions/ordering.py` | `OrderingConstraint` + `assert_ordering`：在所有贡献合并完成后统一校验顺序不变量，失败时按 provenance 指名扩展 |
| `extensions/stack.py` | `PLACEMENT_ANCHORS` 锚点表与唯一组合入口 `compose_with_extensions` |

调用链（`stack.py:134-169`）：

```
build_middlewares() 组装完整 core 列表
  └─ compose_with_extensions(middlewares, scope, ctx, extensions)
        ├─ get_agent_build_extensions() 拿到 LoadedExtensions
        ├─ inject_middlewares(result, anchors_for_scope(scope), scope, ctx, extensions,
        │                     isolation_diagnostic_sink=record_runtime_diagnostic)
        │     → (result, provenance, diagnostics)
        ├─ _record_diagnostics(diagnostics)
        └─ assert_ordering(result, provenance)
```

没有任何扩展时，`compose_with_extensions` 直接 `assert_ordering(middlewares, {})` 返回列表，不构造 `AgentBuildContext`。

### 10.1 `anchors.py`：语义位置 → 下标

**`AnchorRule`**（`anchors.py:25`）是一次定位尝试，字段 `side / types / after_types`：

| `side` | 含义 | 返回值 |
| --- | --- | --- |
| `"outer"` | 第一个类型命中 `types` 的中间件**外侧** | 命中下标 `i` |
| `"inner"` | 第一个类型命中的**内侧** | `i + 1` |
| `"outer_last"` | 从后往前找，最后一个命中 `types` 的外侧 | `i` |
| `"inner_last"` | 最后一个命中的内侧 | `i + 1` |
| `"inner_last_after"` | 先找最后一个命中 `after_types` 的边界 `b`（找不到返回 `None`），再在 `(b, len)` 区间内从后往前找最后一个命中 `types` 的，取其内侧 | `i + 1` |
| `"start"` | 绝对最外层，忽略 `types` | `0` |
| `"end"` | 绝对最内层 | `len(middlewares)` |
| 未命中 | — | `None` |

注意「内侧/外侧」与列表下标的关系：**下标越小越靠外**（`wrap_*` 第一个实现者最外层；`after_*` 倒序执行）。

**`PlacementAnchor`** 是一条**有序回退链**（`PlacementAnchor.of(*anchors)` 把多条 chain 拼接）。`resolve(middlewares) -> (index, used_primary)`：

- 依次尝试每条 `AnchorRule`，第一个返回非 `None` 的下标生效；
- `used_primary = (position == 0)`；
- 所有规则都未命中时返回 `(len(middlewares), False)`（落到末尾并标记非主锚点）。

`used_primary` 的作用：回退到次选锚点会改变扩展实际观察到的语义，`inject_middlewares` 会发 `Diagnostic.warning`（"fell back to a secondary anchor ... observation semantics ... may differ"），**不会静默降级**。

**`PLACEMENT_ANCHORS` 锚点表**（`stack.py:33-76`）对应的回退链：

| Placement | 规则链（主 → 备选） |
| --- | --- |
| `MODEL_LOGICAL` | `outer_of(LLMErrorHandlingMiddleware)`（只有一条，缺失时回退到最内层 + warning） |
| `MODEL_PHYSICAL` | `inner_of_last_after(SafetyFinishReasonMiddleware, after=(TerminalResponseMiddleware,))` → `inner_of_last(TerminalResponseMiddleware)` → `outer_of_last(ClarificationMiddleware)` → `innermost()` |
| `TOOL_VISIBLE` | `outermost()` |
| `TOOL_RAW` | `outer_of_last(ClarificationMiddleware)` → `innermost()` |
| `STANDARD` | `outer_of(LLMErrorHandlingMiddleware)` → `innermost()` |

**subagent scope 的覆盖**（`stack.py:120-131`）：`_placement_anchors_for_scope(AgentScope.SUBAGENT)` 把 `MODEL_PHYSICAL` 替换为 `PlacementAnchor.of(inner_of_last(SystemMessageCoalescingMiddleware), 原 MODEL_PHYSICAL 链)`，即 subagent 下额外要求位于 `SystemMessageCoalescingMiddleware` 内层，其余锚点不变。

`anchors.py` 模块 docstring 明确它是**唯一知道 DeerFlow 堆栈形状的模块**：重构栈时只改锚点表，扩展侧只声明它需要观察到什么，不需要跟着改。当前环境里还没有其他模块引用这些 helper 去自查，真正消费 `PLACEMENT_ANCHORS` 的就是 `stack.py` 与测试。

#### 10.1.1 完整下标翻译示例（以实测栈为例）

先看真实数据。用当前仓库代码 + 最小 `AppConfig`（`sandbox=LocalSandboxProvider`）实际跑 `build_middlewares`，得到的 lead 栈共 **31** 个中间件（数字随配置变化，这里只作为具体载体）：

```
 0 InputSanitizationMiddleware         15 ArtifactCaptureMiddleware
 1 KnowledgeScopeMiddleware            16 DynamicContextMiddleware
 2 ToolOutputBudgetMiddleware          17 SkillActivationMiddleware
 3 ToolResultSanitizationMiddleware    18 DurableContextMiddleware
 4 ThreadDataMiddleware                19 TokenUsageMiddleware
 5 UploadsMiddleware                   20 TitleMiddleware
 6 SandboxMiddleware                   21 MemoryMiddleware
 7 DanglingToolCallMiddleware          22 ContextUsageMiddleware
 8 LLMErrorHandlingMiddleware          23 SystemMessageCoalescingMiddleware
 9 ToolReceiptMiddleware               24 LoopDetectionMiddleware
10 ArtifactResolutionMiddleware        25 ModelContentCompatibilityMiddleware
11 SandboxAuditMiddleware              26 ContextBudgetMiddleware
12 ReadBeforeWriteMiddleware           27 TerminalResponseMiddleware
13 HarnessGuardMiddleware              28 ModelLengthFinishReasonMiddleware
14 ToolErrorHandlingMiddleware         29 SafetyFinishReasonMiddleware
                                       30 ClarificationMiddleware
```

对这张表逐个 Placement 调用 `anchor.resolve(lead_stack)` 的实测结果：

| Placement | 规则链 | 命中的规则 | 返回 `(index, used_primary)` | 落点（插入后效果） |
| --- | --- | --- | --- | --- |
| `MODEL_LOGICAL` | `outer_of(LLMErrorHandlingMiddleware)` | rule0 | `(8, True)` | 插在 `LLMErrorHandlingMiddleware` 之前，即在重试循环外侧 |
| `MODEL_PHYSICAL` | `inner_of_last_after(Safety, after=(Terminal,))` → `inner_of_last(Terminal)` → `outer_of_last(Clarification)` → `innermost()` | rule0 | `(30, True)` | 先找到最后一个 `Terminal`（27），再从尾部向前在 28..30 区间找 `Safety`（29），返回 29+1=30 → 插在 `Safety` 之后、`Clarification` 之前 |
| `TOOL_VISIBLE` | `outermost()` | rule0 | `(0, True)` | 插在列表最前面（`InputSanitization` 之前） |
| `TOOL_RAW` | `outer_of_last(Clarification)` → `innermost()` | rule0 | `(30, True)` | 找到最后一个 `Clarification`（30），`outer_last` 返回它的下标 30 → 插在 `Clarification` 外侧（前面） |
| `STANDARD` | `outer_of(LLMErrorHandling)` → `innermost()` | rule0 | `(8, True)` | 与 `MODEL_LOGICAL` 同下标 8（外层于重试） |

注意 `MODEL_PHYSICAL` 在这条链上恰好也解析到 30：`Safety`（29）的内侧就是 `Clarification`（30）之前，与 `TOOL_RAW` 的 `outer_of_last(Clarification)` 同一下标；两者同时被贡献时，谁更靠外由后面的同下标优先级规则决定（见下文两个扩展的例子）。

**示例 A：单个扩展声明 `TOOL_RAW`**

1. 查表得到规则链 `outer_of_last(ClarificationMiddleware) → innermost()`。
2. `AnchorRule("outer_last", (ClarificationMiddleware,))` 从尾部向前扫，在下标 30 命中 `ClarificationMiddleware`，因为 `side == "outer_last"` 返回下标本身 **30**（不是 31）。
3. 这条规则是链中第 0 条，`PlacementAnchor.resolve` 返回 `(30, True)`；`inject_middlewares` 不产生降级告警。
4. 真正插入 `result.insert(30, wrapped)`：

```
插入前: [..., SafetyFinishReason(29), Clarification(30)]
插入后: [..., SafetyFinishReason(29), 扩展MW(30), Clarification(31)]
```

扩展排在 `Clarification` **前面**（外侧），`Clarification` 被顺延到 31。这样扩展的 `wrap_tool_call` 位于 `Clarification` 之外，既满足 `TOOL_RAW` 要求的「贴近真实可调用边界」，又不把 `Clarification` 挤到更外层去——`Clarification` 仍是最靠近工具的一层（它只拦截 `ask_clarification` 并 `Command(goto=END)`，不改变真实工具结果，所以 `TOOL_RAW` 依然看到原始结果）。

**示例 B：两个扩展贡献同一下标（`order` 决定内外）**

假设扩展 A（`order=10`）和扩展 B（`order=20`）都声明 `TOOL_RAW`，都在插入前的同一个基座列表上解析到下标 30：

1. `ordered` 按 `(order, 注册序)` 升序排列：A 在 `priority=0`，B 在 `priority=1`。
2. 插入循环按 `(index, priority)` **降序**处理：先插 B（priority=1），再插 A（priority=0）。

```
初始:   [..., Safety(29), Clarification(30)]
插 B:   [..., Safety(29), B(30), Clarification(31)]     # B 占 30，Clarification 推到 31
插 A:   [..., Safety(29), A(30), B(31), Clarification(32)]  # A 占 30，B 推到 31（更内侧）
```

最终 A（`order` 更小、优先级更高）在 30 更靠外，B 在 31 更靠内，`Clarification` 在 32 仍居最后。注意方向：`insert(30, A)` 把旧占用者 B 推到 `30+1=31`（**更内侧**，下标更大），而不是"挤到外层"；源码注释里 "pushes the previous occupant outward" 的 "outward" 用词与下标方向相反，结论（高优先级后插、最终最靠外）是对的。

**示例 C：subagent 栈没有 `ClarificationMiddleware` 时的回退**

subagent 装配出的栈共 24 个（`build_subagent_runtime_middlewares`，`Clarification` 是 lead 专属，不在其中）。此时 `TOOL_RAW`：

1. rule0 `outer_of_last(Clarification)` 从尾扫到头都找不到，返回 `None`。
2. 换 rule1 `innermost()`（`AnchorRule("end")`），直接返回 `len(middlewares) = 24`。
3. 命中的是链中第 1 条规则，`resolve` 返回 `(24, False)` —— `used_primary=False`。
4. `inject_middlewares` 记一条 warning 诊断：「placement TOOL_RAW fell back to a secondary anchor ... the observation semantics of this placement may differ from its documented guarantee」，然后把扩展插入列表末尾（下标 24）。

这就是 `used_primary` 的意义：回退到次选位置**允许继续装配**，但必须显式告诉调用方「契约保证已经退化」，而不是静默接受。

**示例 D：`MODEL_PHYSICAL` 的 `inner_last_after` 两阶段搜索**

以 lead 栈（Terminal=27、ModelLength=28、Safety=29、Clarification=30）走 `inner_last_after(SafetyFinishReasonMiddleware, after=(TerminalResponseMiddleware,))`：

1. 第一阶段：从尾向前找最后一个 `Terminal` → `boundary = 27`；找不到则整条规则返回 `None`。
2. 第二阶段：只在 `index ∈ (27, len)` 即 `index = 30, 29, 28` 中从后往前找 `Safety` → 首个命中是 29。
3. 返回 `29 + 1 = 30`（`Safety` 的内侧）。

如果配置把 `safety_finish_reason.enabled` 设为 `False`，rule0 第二阶段找不到 Safety 返回 `None`，则走 rule1 `inner_of_last(Terminal)`（返回 `Terminal` 下标 + 1），并因 `position == 1` 产生 `used_primary=False` 的 warning（测试 `test_lead_model_physical_reports_when_the_safety_anchor_is_disabled` 正是断言这条诊断）。如果 `Terminal` 也不存在，则继续回退到 `outer_of_last(Clarification)` → `innermost()`。

如果配置里重复声明了一个 `SafetyFinishReasonMiddleware`，`inner_last` / `inner_last_after` 的"从尾向前找最后一个"语义保证锚定到**最内层**那个真实的核心 Safety，而不是被配置副本抢先捕获（`test_lead_model_physical_uses_the_innermost_tail_anchor` 守护这一点）。

**一个小提醒**：不要把这理解成「排在 `Clarification` 后面的中间件永远执行不到」。`Clarification` 在工具轴上是内层（`wrap_tool_call` 接近真实工具），它只对 `ask_clarification` 调用短路（不调 `handler`），其他工具调用照常透传给更内层的 `wrap_tool_call`；在 `after_model` 轴它靠倒序最先执行；lead 链启用 run-input 控制时 `RunInputMiddleware` 就位于 `Clarification` 之后且照常工作。锚点让 `TOOL_RAW` / `MODEL_PHYSICAL` 的扩展落在 `Clarification` 外侧，是为了维持「最终请求 / 原始结果」的语义边界，而不是因为其后的代码不会执行。

### 10.2 `injection.py::inject_middlewares` 六步流水线

签名：

```python
def inject_middlewares(
    middlewares: Sequence[object],
    anchors: Mapping[Placement, PlacementAnchor],
    scope: AgentScope,
    ctx: AgentBuildContext,
    extensions: LoadedExtensions,
    *,
    isolation_diagnostic_sink: Callable[[Diagnostic], None] | None = None,
) -> tuple[list[object], dict[int, str], list[Diagnostic]]:
```

返回值：`(合并后的栈, provenance: 最终下标→扩展来源（core 不在内）, 诊断列表)`。

**Step 1：收集与逐项校验（41-78）**

遍历 `extensions.middleware_contributors` 的 `(source, contributor)`：

1. 调用 `contributor.contribute_middlewares(extensions.app_store, ctx)`；**任何异常** → `Diagnostic.error(source, "...")` + `logger.exception` + `continue`，不会使装配失败。
2. 对每个 contribution 依次校验，任一失败记 error 诊断并跳过该项：
   - 必须是 `MiddlewarePlacement` 实例；
   - `placement.scope` 必须是 `AgentScope`（Flag 枚举）；
   - `placement.placement` 必须是 `Placement`；
   - `placement.order` 必须是 `int` 且**不是 `bool`**（`isinstance(order, bool)` 单独拒绝，防止 `True/False` 混入）；
   - `placement.middleware` 必须是 `AgentMiddleware` 实例。
3. `if not (placement.scope & scope): continue` —— 用 Flag 位与判断是否作用于当前装配的 scope；不匹配的**静默过滤**（例如仅 `SUBAGENT` 的贡献不进 lead 链）。

若最终 `collected` 为空，直接返回原栈 + `{}` + 已有诊断（无贡献时零开销）。

**Step 2：确定性排序（83-85）**

```python
ordered = sorted(enumerate(collected), key=lambda item: (item[1][1].order, item[0]))
```

先按 `order` 升序，再按**注册顺序**（contributor 顺序 + contribution 下标）升序。同一个 `order` 与同一目标下标时，注册更早的优先（见 Step 4）。随后为每个条目分配 `priority` = 它在 `ordered` 中的下标（0 最高）。

**Step 3：解析锚点（98-109）**

对 `ordered` 中每个贡献（此时 `result` 仍是未插入任何扩展的基座列表，所有下标都在同一坐标系）：

- `anchor = anchors.get(placement.placement)`；缺失 → error 诊断。
- `index, used_primary = anchor.resolve(result)`；非主锚点 → warning 诊断并记日志。
- 收集 `(index, priority, source, middleware)`。

**Step 4：插入顺序——两次降序排序的巧妙之处（87-97、115）**

```python
for index, priority, source, middleware in sorted(resolved, key=lambda item: (item[0], item[1]), reverse=True):
    ...
    result.insert(index, wrapped)
```

两个维度都降序：

1. **下标降序**：先插靠后的位置。`insert` 会平移其后元素的下标，先处理更大的下标可保证之前解析出的较小下标仍然有效（等价于从内向外插入）。
2. **同下标时 `priority` 降序**：priority 数值更大（`order` 更靠后 / 注册更晚）的**先插**；priority 更小（优先级更高）的**后插**，后插的会把先前占用该位置的贡献推到 `index+1`（更内侧）。所以**同一下标处，优先级更高（`order` 更小、注册更早）的贡献最终更靠外**。

> ⚠️ 读源码注释时的易混点：`injection.py:92-94` 与 `115` 附近注释写的是 "inserting always pushes the previous occupant of that index outward"。按「下标越小越靠外」的约定，`list.insert(index, new)` 实际是把旧占用者推到 `index+1`（**更内侧**），新插入者占据 `index`（更外侧）。结论（高优先级最后插入、最终最靠外）是对的，但「outward」一词按列表下标方向是反的；以 demo 输出和 `index` 比较为准。

举例（demo 实测）：`base = [ToolReceipt, ToolErrorHandling, Clarification]`，`obs_b(order=0, priority=0)` 与 `obs_a(order=0, priority=1)` 都锚 `TOOL_VISIBLE = outermost() → 0`；`obs_c(order=5, priority=2)`、`Exploding(order=9, priority=3)` 都锚 `TOOL_RAW → outer_of_last(Clarification) → 2`。处理顺序：

```
(2, 3) Exploding 插入 2  → [Receipt, ToolError, Exploding, Clarification]
(2, 2) obs_c     插入 2  → [Receipt, ToolError, obs_c, Exploding, Clarification]
(0, 1) obs_a     插入 0  → [obs_a, Receipt, ToolError, obs_c, Exploding, Clarification]
(0, 0) obs_b     插入 0  → [obs_b, obs_a, Receipt, ToolError, obs_c, Exploding, Clarification]
```

最终 `obs_b` 在最外、`obs_a` 次之；`obs_c` 在 `Exploding` 外侧（因为 `obs_c.order=5 < Exploding.order=9`）；两者都在 `Clarification` 之外但贴得最近（`TOOL_RAW` 的"最后一层非 Clarification").

> 注意：这里 `TOOL_RAW` 的语义锚点解析时 `Clarification` 在基座里；如果基座没有 `Clarification`（例如 `create_deerflow_agent` 那条链总有它，但自定义栈可能没有），`outer_of_last` 返回 `None` → 回退 `innermost()`，`used_primary=False` 发 warning。

**Step 5：命名与 `IsolatedMiddleware` 包装（111-136）**

- `used_names` 从当前 `result` 收集已有名字：`getattr(m, "name", type(m).__name__)`。
- 对每个贡献生成 `base_name = graph_safe_middleware_name(f"extension:{source}:{inner_name}:{priority}")`：非 `[A-Za-z0-9_.-]` 的字符替换为 `_`（所以冒号会变下划线，LangGraph node 名安全）。若重名，追加 `_2`、`_3`… 去重。
- 用 `IsolatedMiddleware(middleware, source, runtime_diagnostic_sink, name=name)` 包装；**包装本身抛异常**（如构造期问题）→ error 诊断 + 跳过该项。
- `used_names.add(name)` 后 `result.insert(index, wrapped)`。
- `isolation_diagnostic_sink`：`compose_with_extensions` 传入 `record_runtime_diagnostic`（Gateway 可展示在 `app.state`）；独立调用方不传则隔离期的错误诊断追加到返回的 `diagnostics`。

**Step 6：provenance（138）**

```python
provenance = {index: mw.source for index, mw in enumerate(result) if isinstance(mw, IsolatedMiddleware)}
```

只有被包装的扩展中间件有来源；core 中间件不在 map 里。`ordering.py` 用它把违规归咎到具体扩展，否则显示 "core middleware order"。

### 10.3 `isolation.py::IsolatedMiddleware`：可观察性失败隔离（fail-open）

为什么不能直接用 `AgentMiddleware` 子类透传包装？`isolation.py` docstring 列出的关键约束：LangChain 通过**类级别 identity 检查**判断中间件实现了哪些钩子（`m.__class__.before_model is not AgentMiddleware.before_model`），还从实例上读 `tools / state_schema / transformers`。如果包装类只重写几个方法，LangChain 会把包装类当成「只实现了这些钩子」的不同中间件；而且 LangChain 把每个 sync/async wrap 对视为一项能力，只要一侧存在就会同时装配两个路径，另一侧缺失会在隔离生效前就抛 `NotImplementedError`（base 类实现）。

解决：

- `IsolatedMiddleware.__new__`：当直接实例化基类时，按被包装中间件**实际实现的钩子集合**（`_implemented_hooks`，用与 LangChain 相同的类级 identity 检查）从 `_subclass_cache` 取/创建一个**动态子类**。该子类为每个实现的钩子生成委托方法，并为只有一侧的 wrap 对补上对应的**静默直通方法**（`_make_sync_wrap_passthrough` / `_make_async_wrap_passthrough`），这样 LangChain 看到的接口与内部中间件一致。
- `__init__`：保存 `_inner / _source / _on_error / _name`；镜像 `tools`、`transformers`、`state_schema`（每实例赋值，因为动态子类按钩子集合共享，而不同贡献的 schema 可能不同）。
- `__copy__`：手动 `object.__new__` + 复制 `__dict__`；不复用 `__new__`（那会要求 `inner` 等参数）也不重新镜像 `tools`（否则 delta 模式或授权声明缩减后拷贝会把已收窄的 `tools` 悄悄恢复）。
- `name` 属性返回安全名；`inner` 属性供 ordering/测试解包；`source` 供 provenance。

**wrap 钩子的 `_invoke_sync` / `_invoke_async` 状态机**：

```
inner_hook(request, tracked_handler)
  tracked_handler:
    - 第二次调用 handler → 记录 duplicate_call_error 并抛 RuntimeError（只允许调用一次）
    - 调真实下游 handler(request)；异常暂存到 handler_error 并 re-raise；成功则记录 handler_result
  inner_hook 返回后：
    - 若 handler_error 存在 → 原样抛出（保留下游异常）
    - 若 inner 重复调用过 handler → 抛 duplicate_call_error
    - 若 inner 从未调用 handler → 抛 RuntimeError("did not call the downstream handler")
    - 正常返回 handler_result
  except GraphBubbleUp as exc:
    - 如果 handler_error 是 exc → 原样 raise（控制流来自下游）
    - 如果 handler_error 存在但不是 exc → 抛 handler_error（下游异常优先）
    - 若 handler 已成功执行（inner 在 handler 返回后自己抛了 BubbleUp）→ 报告诊断，返回已捕获的 handler_result
    - 否则原样 re-raise（控制流来自 inner）
  except Exception as exc:
    - 如果 handler_error 存在 → 抛 handler_error（下游失败归图错误策略，不被隔离吞掉）
    - 否则这是 inner 自身失败：_report(hook, exc) → 若 handler 已成功执行，返回捕获的 handler_result（避免重复副作用）；否则调用 handler(request) 一次（pre-handler 失败时补跑下游）
```

**隔离语义总结**：

| 失败位置 | 行为 |
| --- | --- |
| `contribute_middlewares` 抛异常 / 贡献格式非法 | 装配期 error 诊断，跳过该贡献，其余继续 |
| 锚点缺失 / 构造包装失败 | 装配期 error 诊断，跳过 |
| 锚点回退到次选 | 装配期 warning 诊断（语义可能偏移） |
| inner 在 `wrap_*` 中、调用 handler 之前抛异常 | 报告 error 诊断，补调一次 handler，结果正常返回 |
| inner 在 handler 返回之后抛异常 | 报告诊断，返回已捕获的 handler 结果，不重复副作用 |
| inner 不调用 handler / 多次调用 handler | 视为失败：分别抛错 / 报告并降级（已成功则返回捕获结果） |
| 下游 handler 自身抛异常 | 原样抛出，由图的错误策略处理（不被隔离吞掉） |
| inner 抛 `GraphBubbleUp`（interrupt/pause/resume） | 原样 re-raise；若 handler 已成功则报告并返回结果 |
| 生命周期钩子（before/after_agent/model）抛普通异常 | 报告诊断并返回 `None`（即不应用任何 state 更新）；`GraphBubbleUp` re-raise |

`isolation.py` docstring 特别说明：**当前第一版所有贡献都是「观察型」，所以统一 fail-open**；未来如果支持「决策/拦截型」贡献，那必须 fail-closed 并且显式 opt-out 这个包装。

### 10.4 `ordering.py::assert_ordering`：顺序不变量

```python
@dataclass(frozen=True)
class OrderingConstraint:
    outer: type
    inner: type
    reason: str
```

**校验算法**（`ordering.py:36-57`）：

1. `_indices_of(middlewares, target)`：遍历列表，若是 `IsolatedMiddleware` 取 `inner` 再 `isinstance(..., target)`，返回所有命中下标（支持同一类型的多个实例）。
2. 任一侧不存在 → `continue`（约束在两边都存在时才检查；例如未启用 `ToolProgressMiddleware` 时其约束自动失效）。
3. 要求 `max(outer_indices) < min(inner_indices)`：**所有 outer 实例都必须严格在列表更靠前（更外侧）于所有 inner 实例**，不是只检查相邻的一对。
4. 违规时收集 `violating_indices`（`outer >= min(inner)` 的 outer 与 `<= max(outer)` 的 inner），再用 `provenance` 把落在这些下标上的扩展来源挑出来作为 `culprits`；`blame = ", ".join(culprits)` 或 `"core middleware order"`。
5. 抛 `RuntimeError`，消息包含：外层类名、内层类名、实际 outer/inner 下标、`constraint.reason`、`Contributed by: <blame>`。

`ordering.py` 模块 docstring 的定位：这是**唯一硬失败**的系统检查——「缺一个观察只是少看一点，顺序破坏会无报错地产生错误行为」。用手写下标比较替代为声明式约束，并且因为 `assert_ordering` 在**扩展合并之后**运行，贡献无法绕过不变量。

**当前全部核心约束**（`core_ordering_constraints()`，`ordering.py:61-165`；`@cache` 缓存，惰性 import 中间件类）：

| 类别 | `outer` | `inner` | `reason` 要点 | 系统原因 |
| --- | --- | --- | --- | --- |
| 元数据 | `ToolProgressMiddleware` | `ToolErrorHandlingMiddleware` | Progress 读取 `deerflow_tool_meta`，其 wrap 链必须包住 stamp 它的步骤 | wrap 链下标更小=更外层 |
| 元数据 | `ToolReceiptMiddleware` | `ToolErrorHandlingMiddleware` | Receipt 读取 ToolErrorHandling 盖的状态 | 同上 |
| 回执不漏 | `ToolReceiptMiddleware` | `ArtifactResolution` / `Guardrail` / `SandboxAudit` / `ReadBeforeWrite` / `ToolProgress` | 这些中间件可能短路或重建 ToolMessage，Receipt 必须包住它们 | 同上 |
| 句柄先解析 | `ArtifactResolutionMiddleware` | `Guardrail` / `SandboxAudit` / `ReadBeforeWrite` / `ToolProgress` | 句柄必须在参数敏感策略之前解析 | 同上 |
| after_model 倒序 | `DurableContext` / `Todo` / `TokenUsage` / `LoopDetection` / `SubagentLimit` | `RunInputReplanMiddleware` | after_model 倒序执行；RunInputReplan 必须先丢弃过时 tool calls，下游才不会记录未执行的委派/todo/计费/循环/子代理上限 | outer 下标小 → after_model 中后执行；inner(RunInputReplan) 下标大 → 先执行 |
| after_model 倒序 | `RunInputReplanMiddleware` | `TokenBudgetMiddleware` | TokenBudget 必须先计费并执行 `token_capped`，RunInputReplan 才能跳回模型 | RunInputReplan 下标小 → 后执行 |
| after_model 倒序 | `RunInputReplanMiddleware` | `CompletedSubagentUsageMiddleware` | 先回填已完成子代理用量，再 replan | 同上 |
| after_model 倒序 | `RunInputReplanMiddleware` | `ModelLengthFinishReasonMiddleware` | 先清 tool_calls、打 `model_length_capped`，再 replan | 同上 |
| after_model 倒序 | `RunInputReplanMiddleware` | `SafetyFinishReasonMiddleware` | 先清 tool_calls、打 `safety_capped`，再 replan | 同上 |

> 读法：普通约束（前两类）是「outer 必须在 inner 的 wrap 链外层」（下标更小）；`RunInputReplan` 相关约束利用 **after_model 反序** —— `outer` 是「应在 after_model 更晚执行的守卫」，`inner` 是「应更早执行的守卫」，所以要求 inner 下标更大（更靠后）。写新约束时先想清楚哪条钩子链、方向是什么，再对照 reason 文案。

**为什么惰性 import**（docstring 解释）：`extensions/` 是被中间件层调用的下层；如果在 `ordering.py` 模块顶层 import `agents.middlewares`，会形成反向依赖，且任何中间件模块级 import `extensions` 的东西时立刻成环。所以把 import 推迟到 `assert_ordering` 运行时——那时候本来就在中间件 builder 里，是同层内的前向引用。

**新增约束的步骤**：

1. 在 `core_ordering_constraints()` 里追加 `OrderingConstraint(outer=..., inner=..., reason=...)`，写清楚「为什么顺序反了会静默错」；
2. 确认 `build_middlewares` / `build_subagent_runtime_middlewares` 的追加顺序满足它（必要时调整锚点表 `PLACEMENT_ANCHORS`，让扩展也可以落在正确一侧）；
3. 跑 `cd backend && python -m pytest tests -q -k "middleware or ordering or extension"`（包含扩展定位与不变量测试）。

### 10.5 一次完整注入的时序（含失败路径）

```mermaid
sequenceDiagram
    participant BM as build_middlewares
    participant CWE as compose_with_extensions
    participant IM as inject_middlewares
    participant CT as MiddlewareContributor
    participant AN as PlacementAnchor
    participant ISO as IsolatedMiddleware
    participant AO as assert_ordering
    BM->>CWE: core stack (已完整装配)
    CWE->>IM: stack + anchors(scope) + ctx + LoadedExtensions
    loop 每个 (source, contributor)
        IM->>CT: contribute_middlewares(app_store, ctx)
        alt 抛异常
            CT-->>IM: Exception
            IM->>IM: Diagnostic.error + 跳过该扩展
        else 返回 contributions
            CT-->>IM: [MiddlewarePlacement]
            IM->>IM: 校验类型/scope/placement/order/middleware；scope 位与过滤
        end
    end
    IM->>IM: sorted(order, 注册序) → priority
    loop 每个贡献
        IM->>AN: resolve(result)
        AN-->>IM: (index, used_primary)
        IM->>IM: 非主锚点 → Diagnostic.warning
    end
    IM->>IM: sorted(index, priority) 降序 → 从内向外 insert
    IM->>ISO: 包装（安全命名 + 重名去重）
    ISO-->>IM: 动态子类实例
    IM-->>CWE: (result, provenance, diagnostics)
    CWE->>CWE: _record_diagnostics
    CWE->>AO: assert_ordering(result, provenance)
    alt 违反约束
        AO--xBM: RuntimeError（含 Reason 与 Contributed by）
    else 通过
        AO-->>BM: 返回最终栈
    end
```

---

## 十一、可运行 Demo：middleware-demo

目录：`learning-notes/demos/middleware-demo/`，离线、无需 API Key，直接使用仓库 `backend/.venv` 里真实的 LangChain 与 DeerFlow 代码。

```powershell
# 在仓库根目录
backend\.venv\Scripts\python.exe learning-notes\demos\middleware-demo\demo.py
```

Demo 内用 `ScriptedChatModel`（`BaseChatModel` 子类，`bind_tools` 返回自身，`_generate` 依次返回「带一个 `echo` tool_call 的 AIMessage」和「最终文本 AIMessage」）驱动真实的 `create_agent`；带日志的 `echo` 工具与探针中间件统一往全局事件列表 `EVENTS` 记事件，最后渲染成按实验分节、带缩进调用树的输出，每个实验都有 `[PASS]` 断言。

### 实验 1：生命周期钩子顺序（单独展示）

三个只实现生命周期钩子的中间件 `A, B, C`（列表顺序），无工具、跑一轮。输出按连续同类事件聚合成一行：

```
before_agent : A  →  B  →  C
before_model : A  →  B  →  C
               ↳ ★ model.invoke()（发生在 before_model 与 after_model 之间）
after_model  : C  →  B  →  A
after_agent  : C  →  B  →  A
```

### 实验 2：环绕型钩子洋葱嵌套（带缩进的调用树）

三个只实现 `wrap_*` 的中间件 `A, B, C`，模型先调 `echo` 工具再返回最终文本，跑两轮模型 + 一次工具执行。输出用树形缩进区分「进入 / 退出」深度，并在最内层标出真正发生的模型调用/工具执行：

```
模型轴 wrap_model_call（外层 → 内层）:
┌─ [A] enter
  ┌─ [B] enter
    ┌─ [C] enter
      ★ 第 1 次 model.invoke() → 返回 AI: tool_calls=[echo]
    └─ [C] exit
  └─ [B] exit
└─ [A] exit

工具轴 wrap_tool_call（外层 → 内层）:
┌─ [A] enter
  ┌─ [B] enter
    ┌─ [C] enter
      ★ 执行工具 echo(text='hi') → 'echo:hi'
    └─ [C] exit
  └─ [B] exit
└─ [A] exit

模型轴 wrap_model_call（外层 → 内层）:
┌─ [A] enter
  ┌─ [B] enter
    ┌─ [C] enter
      ★ 第 2 次 model.invoke() → 返回 AI: 最终文本 'done'
    └─ [C] exit
  └─ [B] exit
└─ [A] exit
```

断言验证：两次模型调用都是 A→B→C 进入、C→B→A 退出；工具调用同样嵌套且 `echo` 只执行一次；模型轴与工具轴是两个独立的洋葱。

### 实验 3：注入 `inject_middlewares`（锚点解析表 + 同下标推演 + 回退诊断 + 隔离调用树）

基座是真实类组成的最小栈 `[ToolReceiptMiddleware, ToolErrorHandlingMiddleware, ClarificationMiddleware]`，四个贡献者提交 6 个 `MiddlewarePlacement`：

- `ext-a`：`obs_b`(TOOL_VISIBLE, BOTH, order=0)、`obs_c`(TOOL_RAW, BOTH, order=5)
- `ext-b`：`obs_a`(TOOL_VISIBLE, BOTH, order=0)、`ExplodingObserver`(TOOL_RAW, LEAD, order=9)
- `ext-c`：`obs_subagent_only`(TOOL_VISIBLE, SUBAGENT) → 当前 LEAD 装配应被静默过滤
- `ext-d`：`obs_fallback`(STANDARD, LEAD, order=100) → 基座没有 `LLMErrorHandlingMiddleware`，主锚点失败回退 `innermost()` 并产生 warning

Demo 先打印**锚点解析表**（直接调用 `PLACEMENT_ANCHORS[placement].resolve(base_stack)`，与 `inject_middlewares` 内部同一套规则）：

```
来源    中间件              Placement      scope    order  解析(index, primary)  说明
ext-a   obs_b              TOOL_VISIBLE  BOTH     0      (0, True)            主锚点命中
ext-a   obs_c              TOOL_RAW      BOTH     5      (2, True)            主锚点命中
ext-b   obs_a              TOOL_VISIBLE  BOTH     0      (0, True)            主锚点命中
ext-b   ExplodingObserver  TOOL_RAW      LEAD     9      (2, True)            主锚点命中
ext-c   obs_subagent_only  TOOL_VISIBLE  SUBAGENT 0      -                    scope 不匹配 → 静默过滤
ext-d   obs_fallback       STANDARD      LEAD     100    (3, False)           回退到次选锚点（产生 warning 诊断）
```

然后是**注入后的最终栈**：

```
[0] extension_ext-a_obs_b_0                    source=ext-a (inner=NamedObserver)
[1] extension_ext-b_obs_a_1                    source=ext-b (inner=NamedObserver)
[2] ToolReceiptMiddleware                      source=core
[3] ToolErrorHandlingMiddleware                source=core
[4] extension_ext-a_obs_c_2                    source=ext-a (inner=NamedObserver)
[5] extension_ext-b_ExplodingObserver_3        source=ext-b (inner=ExplodingObserver)
[6] ClarificationMiddleware                    source=core
[7] extension_ext-d_obs_fallback_4             source=ext-d (inner=NamedObserver)
```

并打印**同下标推演**：`obs_b` 与 `obs_a` 都解析到下标 0；`ordered` 中 `obs_b` 是 priority 0、`obs_a` 是 priority 1；按 `(index, priority)` 降序插入——先插 `obs_a` 再到 `obs_b`——得到 `[obs_b(0), obs_a(1), Receipt, ToolError, Clarification]`，验证「同下标时 order 更小 / 注册更早的更靠外」且「后插者占位、先插者被推到更内」。

诊断列表只含一条 `[warning] source=ext-d: placement STANDARD fell back to a secondary anchor ...`，`assert_ordering(merged, provenance)` 通过；`SUBAGENT`-only 的 `obs_subagent_only` 不在栈中。

最后把注入后的栈喂给真实 `create_agent` 跑一轮工具调用，打印 `wrap_tool_call` 调用树（按最终栈顺序计算缩进深度）：

```
┌─ [obs_b] enter
  ┌─ [obs_a] enter
    ┌─ [obs_c] enter
      ┌─ [ExplodingObserver] enter
      │  ✗ 抛出 RuntimeError（此时尚未调用 handler）
      │  ↳ IsolatedMiddleware 捕获 → 上报诊断 → 补调一次 downstream handler
      │  ↳ 下游继续执行（注意：ExplodingObserver 没有 exit）
        ┌─ [obs_fallback] enter
          ★ 真正执行工具 echo(text='hi') → 'echo:hi'（仅此一次）
        └─ [obs_fallback] exit
    └─ [obs_c] exit
  └─ [obs_a] exit
└─ [obs_b] exit
```

注意 `ExplodingObserver` 在调用 handler 前就抛了异常，没有 `exit`；`IsolatedMiddleware` 捕获后**补调一次下游 handler**，所以内层 `obs_fallback` 仍会进入并真正执行工具一次，然后 `obs_c` / `obs_a` / `obs_b` 正常退出——对应 10.3 的 fail-open 语义。`ext-d` 落在 `Clarification` 之后是因为它选了无位置保证的 `STANDARD` 且回退到 `innermost()`（已有 warning），并不是正常语义锚点的行为。

### 实验 4：`assert_ordering` 违规

故意构造反序栈 `[ToolErrorHandlingMiddleware, ToolReceiptMiddleware]`，并传入 `provenance={1: "my-broken-extension"}`；Demo 先打印下标对比，再把完整的 `RuntimeError` 按宽度换行输出：

```
Middleware ordering constraint violated: ToolReceiptMiddleware must be outer (lower
index) of every ToolErrorHandlingMiddleware, but found outer indices [1] vs inner
indices [0]. Reason: ToolReceiptMiddleware reads the deerflow_tool_meta status
stamped by ToolErrorHandlingMiddleware when building each receipt, so its
wrap_tool_call chain must enclose the stamping step. Contributed by:
my-broken-extension.
```

验证了：约束检查把所有 outer/inner 实例下标列出、给出 `reason`，并通过 provenance 指名责任扩展。

### 你可以自己改的地方

- 把 `obs_a`/`obs_b` 的 `order` 改掉，观察同一 `Placement` 下的相对位置变化；
- 把某个贡献的 `placement` 改成 `Placement.MODEL_LOGICAL`：当前基座没有 `LLMErrorHandlingMiddleware`，会触发「回退到次选锚点」的 warning 诊断；
- 把 `AgentScope.LEAD` 换成 `AgentScope.SUBAGENT` 再调用 `inject_middlewares`，观察 `obs_subagent_only` 出现而仅 LEAD 的 `ExplodingObserver` 被过滤；
- 给 `ExplodingObserver` 改成「先 `handler(request)` 成功、再抛异常」，观察隔离层返回已捕获的结果而不是再次调用 handler（不重复副作用）；
- 在 `bad_stack` 里换一对核心约束（如 `ToolProgressMiddleware` 与 `ToolErrorHandlingMiddleware`），观察不同的 `Reason`。

---

## 十二、补充辨析：关于「Contributions 与洋葱执行模型」的逐条核对

学习过程中常见一段概括性说法，逐条对照源码后的结论如下（✅ 对 / ⚠️ 部分对需限定 / ❌ 不对）：

| 说法 | 判定 | 源码依据与正确表述 |
| --- | --- | --- |
| 中间件不是只能整体替换，还可以通过「贡献点」注入轻量逻辑 | ✅ | 扩展实现 `MiddlewareContributor.contribute_middlewares(app_store, ctx)`，返回若干 `MiddlewarePlacement(middleware, placement, scope, order)`。**贡献的是完整的 `AgentMiddleware` 实例**（`injection.py:71` 强制校验 `isinstance(placement.middleware, AgentMiddleware)`），会被 `IsolatedMiddleware` 包装并受失败隔离；不是只往某个钩子挂一段轻量回调。此处「贡献点」的准确名字是 `MiddlewarePlacement`。 |
| 每个贡献点有明确的位置锚点（如 `before_model`、`wrap_tool_call`） | ❌ | 混淆了两个概念：`before_model` / `wrap_tool_call` 是**中间件实现的钩子**，由贡献的中间件自己决定实现哪些；`Placement` 是**语义位置锚点**，只有 5 个：`MODEL_LOGICAL`、`MODEL_PHYSICAL`、`TOOL_VISIBLE`、`TOOL_RAW`、`STANDARD`。Placement 决定它插入中间件列表的哪个下标（再由下标影响它在各条钩子链上的位置），并不是在某个钩子上注册回调。 |
| `TOOL_VISIBLE` 位于截断、清洗和错误包装的外层，能观察到模型最终真正看到的内容 | ✅（契约语义） | 这是 `placement.py:30-32` 的原文保证；实现上锚点为 `outermost()`（下标 0，即工具轴 `wrap_tool_call` 最外层，见 `stack.py:56`）。注意这是对**工具轴**结果的语义保证；把工具结果投影成模型请求（信封、截断）发生在 `wrap_model_call` 轴上，两轴要分开理解。 |
| 多个贡献解析到同一位置时按 `order` 排序，`order` 越小越在外层 | ✅（有前提） | 准确规则见 10.2 Step 4：先按 `(order, 注册顺序)` 得到 `priority`；解析后的插入下标若不同，**下标优先**（小下标更外），`order` 不能跨越不同下标直接重排；只有解析到**同一个下标**时，`order` 更小（同 order 注册更早）的最终更靠外。 |
| 审计、延迟计量、策略遥测等横切逻辑可独立于中间件本体演进 | ✅ | 正是 `anchors.py` docstring 所说「重构栈只改锚点表，扩展只声明它需要观察什么」与 `examples/deerflow-extension-example` 的观察型中间件设计。注意当前第一版贡献统一按观察型 **fail-open** 隔离（`isolation.py` docstring），拦截/决策型贡献未来需另行 fail-closed 并显式 opt-out。 |
| `before_*` 正序（0→N）、`after_*` 反序（N→0） | ✅ | 仅统计**实现了该钩子**的中间件（`create_agent` 按钩子分桶），未实现的中间件不参与该链；`before_agent`/`after_agent` 每次 agent 调用各跑一次，`before_model`/`after_model` 每轮循环跑一次；`after_model` 在路由到 tools 之前执行。 |
| 链首创建的上下文（如 `ThreadDataMiddleware` 的线程目录）会被链尾的中间件最先「收尾」使用 | ⚠️ 规则方向对，例子错 | 「内侧 `after_*` 先执行、外侧后执行」成立；但 `ThreadDataMiddleware` 只实现 `before_agent`，**没有 `after_agent`**。真正成对的是 `SandboxMiddleware`（列表靠前，约 7 位）：`before_agent` 获取沙箱、`after_agent` 释放；由于它靠外，它的 `after_agent` 在内层 `Title`/`Memory`/`Todo`/`LoopDetection`/`TokenBudget` 等之后才执行，是**较晚收尾**而不是最先。所谓「洋葱」对 `wrap_*` 是真正的函数嵌套；对 `before_*`/`after_*` 是图边方向造成的对称顺序，且大多数中间件只实现一侧，所以 `backend/docs/middleware-execution-flow.md` 也提醒不能当纯洋葱理解。 |
| 默认链包含 14 个中间件 | ❌ | 14 来自**过期的** `backend/docs/middleware-execution-flow.md` 旧表（0-13 共 14 行）；`agents/factory.py` docstring 里写的「18 个」也已过时。当前 `make_lead_agent` 的候选槽位约 50 项，数量随配置/运行时开关变化（无可选功能时也远多于 14，默认配置约 30+）。以 `tool_error_handling_middleware.py::_build_runtime_middlewares` 与 `lead_agent/agent.py::build_middlewares` 的实际追加为准。 |
| `ClarificationMiddleware` 被强制固定在最后，因为触发澄清时同批其他工具调用要提前移除 | ⚠️ 部分对 | (1) `create_deerflow_agent` 的 `_insert_extra` 确实在插入 `extra_middleware` 后强制把它移回末尾；(2) 但在 `build_middlewares`（lead）里它并不是无条件最后一个：启用 run-input 控制时 `RunInputMiddleware` 会追加在它之后，不过 `RunInputMiddleware` 不实现 `after_model`，不影响 Clarification 在 after_model 中第一个执行；(3) 原因不止「移除兄弟调用」：`after_model` 反序使它最先看到模型输出，用 `clone_ai_message_with_tool_calls` 去掉同批兄弟 `tool_calls`（否则兄弟先执行且 `return_direct` 检查不通过会回到模型）；`wrap_tool_call` 中拦截 `ask_clarification` 返回 `Command(update=..., goto=END)` 直接结束本轮；它还是 `TOOL_RAW` 锚点的内端边界（`outer_of_last(ClarificationMiddleware)`）。 |
| 放错位置会导致依赖的状态尚未建立或已被清理 | ✅ | 这正是 `ordering.py` 声明式不变量的目的：例如 `ToolReceiptMiddleware` 必须包住所有可能短路的 `wrap_tool_call` 中间件；`ToolProgressMiddleware` 必须包住 `ToolErrorHandlingMiddleware` 才能读到其盖的 `deerflow_tool_meta`；`RunInputReplanMiddleware` 依赖 `after_model` 反序，必须在 TokenBudget/CompletedSubagentUsage/ModelLength/Safety 之后（下标更靠前）执行，而在 DurableContext/Todo/TokenUsage/LoopDetection/SubagentLimit 之前（下标更靠后）执行，顺序错了会无报错地产生错误行为。 |

> 本文前文对应章节：Contributions 注入见 4.5 与第十节；洋葱/反序/`after_model` 后果见 3.2、3.3、5.5；Clarification 原理见 4.3、6.1；链装配顺序与候选数量见 4.2。建议以本节作为「听到二手概括时」的对照表。

### 总结性表述

**Contributions 侧**：DeerFlow 的「贡献机制」是扩展提交**完整的 `AgentMiddleware` 实例 + `MiddlewarePlacement`**，不是一个只挂单个钩子的回调。`MiddlewarePlacement` 表达的是 5 种**语义位置**（`MODEL_LOGICAL` / `MODEL_PHYSICAL` / `TOOL_VISIBLE` / `TOOL_RAW` / `STANDARD`），与 `before_model`、`wrap_tool_call` 这类**钩子**是两个维度：中间件自己决定实现哪些钩子，Placement 只负责把它放到列表的正确下标，再用锚点表（`anchors.py` + `PLACEMENT_ANCHORS`）把语义翻译成下标；`order` 只在解析到同一下标时决定内外（`order` 越小、注册越早越靠外），不同下标时下标优先。合入前统一做类型/scope/锚点校验与命名去重，合入时用 `IsolatedMiddleware` 包裹（当前第一版观察型贡献一律 fail-open，失败降级为诊断，不吞下游异常和控制流），合入后由 `assert_ordering` 按已合并的完整栈校验声明式顺序不变量并用 provenance 指名责任扩展。因此扩展可以只声明「我要观察什么」就独立演进，宿主重构栈只改锚点表。

**执行模型侧**：只有 `wrap_model_call` / `wrap_tool_call` 是真正的洋葱（函数嵌套，列表第一个实现者最外层，可以多次调用 handler、重试或短路）；`before_*` / `after_*` 是 LangGraph 里各自成桶的节点链——`before_*` 正序、`after_*` 反序，且**只有实现该钩子的中间件参与**，`before_agent`/`after_agent` 每次运行一次、`before_model`/`after_model` 每轮一次，所以不能把每个中间件都想成「成对的 before/after 嵌套」。`after_*` 反序的真实含义是「内层先收尾、外层后收尾」：例如 `SandboxMiddleware` 作为较外层的资源持有者，`after_agent` 要在内层 Title/Memory/Todo/LoopDetection/TokenBudget 等之后才释放沙箱，而 `ThreadDataMiddleware` 只建目录、没有对应的 `after_agent`。`after_model` 反序还决定了治理优先级：列表末尾的 Clarification 最先看到模型输出，Safety 先于记账清掉 tool_calls，SubagentLimit 先于 LoopDetection 截断超量委派；`RunInputReplan` 与 TokenBudget/CompletedSubagentUsage/ModelLength/Safety 的相对位置也由此而来。Clarification 的「最后」是这套规则的综合结果（after_model 最先执行剥兄弟调用 + wrap_tool_call 拦截 `ask_clarification` 返回 `Command(goto=END)` + `TOOL_RAW` 锚点内端边界），在 SDK 工厂里被强制拉回末尾，在 lead 链启用 run-input 时会有一个不实现 `after_model` 的 `RunInputMiddleware` 跟在它后面。最后，链的规模不是固定数字：旧文档的 14 和工厂注释的 18 都已过时，实际以 `_build_runtime_middlewares` + `build_middlewares` 的装配代码为准（候选约 50 项，默认配置约 30+，随配置与扩展数量变化）。

---

## 十三、中间件组装点全景：除了 `_build_runtime_middlewares` 还在哪里装配？

`_build_runtime_middlewares` 只负责 lead/subagent **共享基座**；其余中间件分散在几条不同的装配路径里。总览：

```mermaid
flowchart TB
    BASE["_build_runtime_middlewares()<br/>tool_error_handling_middleware.py:427<br/>共享基座：outer_wrappers → thread_hooks → tail"]
    LEADB["build_lead_runtime_middlewares()<br/>同文件:643<br/>base + include_uploads=True, receipts_render_mode=delegation_only"]
    SUBB["build_subagent_runtime_middlewares()<br/>同文件:678<br/>base + subagent 专属段"]
    LEAD["build_middlewares()<br/>lead_agent/agent.py:486<br/>base + lead 专属 append"]
    EXT["compose_with_extensions()<br/>extensions/stack.py:134<br/>扩展贡献按 Placement 注入 + assert_ordering"]
    ADM["build_middlewares 收尾<br/>RunInputAdmissionMiddleware insert(0)?"]
    ASM["_assemble_lead_agent()<br/>bootstrap 与正常 lead 两条路径"]
    SUBE["subagents/executor.py:1324<br/>子代理执行器"]
    SDKA["create_deerflow_agent()<br/>agents/factory.py<br/>_assemble_from_features + _insert_extra"]
    HITL["_insert_hitl_approval_middleware()<br/>lead_agent/agent.py:907"]
    NORM["normalize_middleware_state_schemas()<br/>verify_declared_tool_view()"]
    CA["create_agent(middleware=...)<br/>LangChain 编译成图"]

    BASE --> LEADB --> LEAD
    BASE --> SUBB --> SUBE
    LEAD --> EXT --> ADM
    ADM --> ASM
    ASM --> HITL --> NORM --> CA
    SDKA --> NORM
```

### 13.1 各装配点逐一说明

| 层级 / 入口 | 函数与文件 | 负责拼什么 | 注入方式 |
| --- | --- | --- | --- |
| 1. 共享基座 | `_build_runtime_middlewares`（`agents/middlewares/tool_error_handling_middleware.py:427`） | lead 与 subagent 共用：outer_wrappers（InputSanitization / KnowledgeScope / ToolOutputBudget / ToolResultSanitization / 可选 PII）、thread_hooks（ThreadData / 可选 Uploads / Sandbox）、tail（Dangling / LLMErrorHandling / 可选 Receipt / ArtifactResolution / 授权 Guardrail / 显式 Guardrail / SandboxAudit / ReadBeforeWrite / HarnessGuard / ToolProgress / ToolErrorHandling / ArtifactCapture） | 固定三段顺序拼接 |
| 1a. lead 基座包装 | `build_lead_runtime_middlewares`（同文件:643） | 调 `_build_runtime_middlewares(include_uploads=True, receipts_render_mode=app_config.verification.receipts_render_mode, ...)` 并透传授权、skill、fallback 等参数 | 薄包装 |
| 1b. subagent 基座+专属 | `build_subagent_runtime_middlewares`（同文件:678） | 调 `_build_runtime_middlewares(include_uploads=False, receipts_render_mode="always", ...)`，**然后在同一函数里追加 subagent 专属中间件**：`SkillActivation`、可选 `DeferredToolPromotionAudit`、可选 `ViewImage`、`mcp_routing_middleware`、可选 `DeferredToolFilter`、可选 `LoopDetection`、可选 `TokenBudget`、配置声明中间件（`scope="subagent"`）、`ModelLengthFinishReason`、可选 `SafetyFinishReason`、`DurableContext`。调用方是 `subagents/executor.py:1324` | 直接 append |
| 2. lead 总装 | `build_middlewares`（`agents/lead_agent/agent.py:486`） | 先调 `build_lead_runtime_middlewares(**runtime_middleware_kwargs)` 得基座，再逐个 append lead 专属：`DynamicContext`、`SkillActivation`、可选 `DeferredToolPromotionAudit`、`DurableContext`、可选 `Summarization`、可选 `Todo`（plan mode）、可选 `TokenUsage`、`Title`、可选 `Memory`、可选 `ViewImage`、可选 `ComputerObservation`、可选 `mcp_routing`、可选 `DeferredToolFilter`、可选 `ContextUsage`、`SystemMessageCoalescing`、可选 `LoopDetection`、可选 `SubagentLimit`、可选 `RunInputReplan`、可选 `TokenBudget`、可选 `CompletedSubagentUsage`、`ModelContentCompatibility`、`ContextBudget`、`custom_middlewares`、配置声明中间件（`scope="lead"`）、`TerminalResponse`、`ModelLengthFinishReason`、可选 `SafetyFinishReason`、可选 `ComputerTakeover`、`Clarification`、可选 `RunInput` | 直接 append / extend（顺序有大量注释约束） |
| 3. 扩展注入 | `compose_with_extensions`（`extensions/stack.py:134`）+ `inject_middlewares`（`extensions/injection.py:19`） | 第三方扩展通过 `MiddlewareContributor.contribute_middlewares` 提交的中间件 | 按 `Placement` 语义锚点插入指定位置（不是 append），包装为 `IsolatedMiddleware`，然后 `assert_ordering` 校验 |
| 4. 收尾强插 | `build_middlewares` 末尾（agent.py:891-895） | 启用 run-input 控制时 `stack.insert(0, RunInputAdmissionMiddleware())`，把它放到扩展与所有 core 中间件之外 | 下标 0 插入 |
| 5. 调用入口（lead） | `_assemble_lead_agent`（agent.py:1078+） | 分 **bootstrap**（`setup_agent` 流程）与**正常 lead** 两条路径，各自准备 tools、skill、模型等之后调用 `build_middlewares`；随后调用 `_insert_hitl_approval_middleware`（若启用 `hitl_approval`，把 `ToolApprovalMiddleware` 插到 `ArtifactResolutionMiddleware` 之前）、`narrow_declared_tools`（按授权收窄中间件声明的 tools，不改顺序）、`normalize_middleware_state_schemas`（delta 模式适配 state_schema）、`verify_declared_tool_view`，最后 `create_agent(middleware=bound_middlewares, ...)` | 装配后处理 |
| 6. 嵌入式客户端 | `DeerFlowClient`（`harness/deerflow/client.py:570`） | 复用 `build_middlewares(..., custom_middlewares=self._middlewares)`，拿到与 lead 相同的链，支持宿主注入自定义中间件 | 传入 `custom_middlewares` |
| 7. SDK 独立装配 | `create_deerflow_agent`（`agents/factory.py:73`） | 不走 `build_middlewares`，而是 `_assemble_from_features` 按 `RuntimeFeatures` 拼约 18 个槽位的独立链；`extra_middleware` 通过 `@Next/@Prev` 锚点由 `_insert_extra` 插入（无锚点插在 `Clarification` 前，之后强制把 `Clarification` 拉回末尾）；`middleware=[...]` 是完整接管 | 追加 + 锚点插入；最终同样 `normalize_middleware_state_schemas` 后传给 `create_agent` |
| 8. 配置声明中间件 | `load_configured_extension_middlewares`（`agents/middlewares/configured_extensions.py`） | `extensions.middlewares` 中声明的类（`module:Class` + `kwargs` + `apply_to: both/lead/subagent`），不是扩展包里的 `MiddlewareContributor` | 由 lead 的 `build_middlewares`（scope="lead"）和 `build_subagent_runtime_middlewares`（scope="subagent"）分别在固定位置 append/extend |
| 9. 编译 | `create_agent`（LangChain `agents/factory.py`） | 把最终列表按钩子分桶编译成 StateGraph 节点/环绕链、合并 state_schema | 真正“变成可执行图”的地方 |

### 13.2 按「其他在哪里」快速定位

- **lead 的认知/治理层中间件**（日期上下文、skill 激活、DurableContext、摘要、Todo、Token 统计/预算、Title、Memory、ViewImage、SystemMessageCoalescing、LoopDetection、SubagentLimit、RunInput、ContextBudget、ModelContentCompatibility、TerminalResponse、ModelLength、Safety、Clarification 等）：都在 `lead_agent/agent.py::build_middlewares` 里手工 append。
- **subagent 专属那一批**（SkillActivation、DeferredFilter、LoopDetection、TokenBudget、ModelLength、Safety、DurableContext 等）：在 **`build_subagent_runtime_middlewares`**（`tool_error_handling_middleware.py:678` 之后），不是 `_build_runtime_middlewares` 本身；后者只提供公共基座。
- **第三方/扩展可插拔部分**：由 `compose_with_extensions` → `inject_middlewares` 按 `Placement` 锚点注入，不在上面两个函数里硬编码。
- **配置声明中间件**：`configured_extensions.py` 按 `apply_to` 分发给 lead/subagent 两个 builder。
- **特殊插入**：HITL 的 `ToolApprovalMiddleware` 由 `_insert_hitl_approval_middleware` 插到 `ArtifactResolutionMiddleware` 之前；run-input 的 `RunInputAdmissionMiddleware` 在末尾 `stack.insert(0, ...)`；`narrow_declared_tools` 只收窄中间件声明的 `tools` 声明不改顺序。
- **所有路径的终点**：同一个 `create_agent(model=..., tools=..., middleware=bound_middlewares, system_prompt=..., state_schema=..., ...)`；`create_agent` 的中间件重名校验、按钩子分桶、正反序连边等规则（见第三节）对所有装配路径一视同仁。

### 13.3 两个容易说错的细节

1. **subagent 专属中间件的位置**：不在 `_build_runtime_middlewares` 的参数分支里，而在它的调用者 `build_subagent_runtime_middlewares` 尾部；`_build_runtime_middlewares` 只通过 `include_uploads`、`receipts_render_mode`、`isolate_skill_files` 等参数改变基座的构成。
2. **`MODEL_PHYSICAL` 锚点的准确含义**：`stack.py::_anchors()` 是 `inner_of_last_after(SafetyFinishReasonMiddleware, after=(TerminalResponseMiddleware,))` + 回退链。即优先取**最后一个位于 Terminal 之后的 Safety 的内侧**（比 Safety 更靠内/下标更大），并不是「Safety 之后、Terminal 之前」；当前 lead 链中 `Clarification` 在内侧，所以锚点在 `Clarification` 之前（外侧）；subagent scope 下追加 `inner_of_last(SystemMessageCoalescingMiddleware)` 作为首选。锚点的准确语义以 `anchors.py` 的 `AnchorRule.resolve` 为准。

