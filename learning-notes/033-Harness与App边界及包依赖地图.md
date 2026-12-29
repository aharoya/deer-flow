# 033 - Harness / App 边界与包依赖地图

> 整理日期：2026-12-29。对应 [004 推荐学习顺序](004-deer-flow-资深agent开发者学习计划.md)中的 **033**：把 DeerFlow 后端的物理分层、包依赖方向、各模块职责与“新功能该写在哪一层”的判定方法整理清楚。
> 前置笔记：025（设计理念）、026/027/028（扩展机制与包地图）、012/022（运行时链路）、030（跨语言契约）。

---

## 一、总体结论：三个 Python 包 + 一个前端 + 非 Python 资产

| 包 / 目录 | 分发名 / 位置 | 导入命名空间 | 是否发布 | 职责 |
| --- | --- | --- | --- | --- |
| **契约包** | `backend/packages/extension-api/`（`deerflow-extension-api`，版本 `0.2.16`，`dependencies = []`） | `deerflow_extension_api` | 是（独立 PyPI 包） | 第三方扩展唯一依赖的公开契约；明确**不 import `deerflow`**、不依赖框架 |
| **Harness** | `backend/packages/harness/`（`deerflow-harness`，版本 `2.3.0-dev`） | `deerflow.*` | 是（可独立安装的 agent 框架） | Agent 运行时的一切核心能力：agents、runtime、tools、sandbox、models、MCP、skills、memory、knowledge、extensions、config、persistence、guardrails、authz 等 |
| **App** | `backend/`（`deer-flow`，版本 `2.3.0-dev`） | `app.*` | 否（产品应用代码） | 产品入口与集成：FastAPI Gateway、REST/LangGraph 兼容路由、认证会话/OIDC/CSRF、IM channels、scheduler/mcp_tasks/subagent_batches 应用服务、把 harness 运行时嵌入 Gateway |
| **Frontend** | `frontend/`（Next.js） | — | 否（构建产物由 nginx 服务） | Web UI；只通过 HTTP/SSE 调 Gateway，不直接 import Python |
| **跨语言契约** | `contracts/` | — | — | 后端 Python/前端 TS/CI 共享的 JSON Schema 与词表夹具（见 [030](030-跨语言契约测试入门-contracts目录与两种契约详解.md)） |
| **部署/编排** | `docker/`、`deploy/helm/`、`scripts/` | — | — | nginx、Compose、provisioner、Helm、开发/CI 脚本 |

### 依赖方向（铁律）

```
            ┌──────────────────────────────┐
            │  backend/  (app.*)           │   产品层：Gateway / IM / 认证 / CRUD
            │  deer-flow                   │
            └───────┬───────────────┬──────┘
                    │ 依赖          │ 直接依赖（公开契约）
                    ▼               ▼
            ┌──────────────────────────────┐      ┌──────────────────────────────┐
            │ packages/harness (deerflow.*)│ ───► │ packages/extension-api       │
            │ deerflow-harness             │ 精确钉住 │ deerflow_extension_api       │
            │                              │ ==0.2.16 │ dependencies = []，不 import deerflow │
            └──────────────────────────────┘      └──────────────────────────────┘
                    ▲                                     ▲
                    │                                     │
            app 可 import harness                 第三方扩展包只依赖此契约
            harness 绝不 import app（CI 强制）     （harness 实现/校验契约）

  frontend/ ──HTTP/SSE──► Gateway (app) ──调用──► harness runtime ──► 外部服务/沙箱/模型
  contracts/ ◄──前后端/CI 同时读取──► backend tests / frontend tests
```

---

## 二、包配置里的依赖关系

### 2.1 uv workspace

`backend/pyproject.toml`：

```toml
[tool.uv.workspace]
members = ["packages/harness", "packages/extension-api"]

[tool.uv.sources]
deerflow-harness = { workspace = true }
deerflow-extension-api = { workspace = true }
```

- 三个包在同一个 uv workspace，本地开发直接源码联动（`uv sync` 安装可编辑版本）；
- `backend/pyproject.toml`（`deer-flow`）依赖 `deerflow-harness` 和 `deerflow-extension-api`（后者是**直接依赖**：`app/gateway/app.py`、`app/gateway/services.py` 会直接 import 契约包里的 principal resolver、provenance 键集合等公开符号，声明出来避免依赖 harness 间接转供）；
- `backend/pyproject.toml` 的 `[dependency-groups] extensions = []` 由 `ExtensionManager` 管理扩展包（与 dev 工具分离）；
- 可选依赖以 extra 形式挂在 harness 上（`postgres`、`redis`、`browser`、`boxlite`、`tenki`、`opensandbox`、`boxd`、`tui`、`ollama` 等），app 通过对应 extra 透传。

### 2.2 harness 对契约包的精确钉住

`backend/packages/harness/pyproject.toml`：

```toml
dependencies = [
    ...
    "deerflow-extension-api==0.2.16",
    ...
]
```

注释说明设计意图：宿主**精确固定**它实现的契约版本，扩展声明范围；如果这里用范围导致装到更新契约，新扩展会看起来被支持、实际运行时缺能力。版本字段同时由 `scripts/verify_versions.sh` 等检查体系约束（参见仓库根 `AGENTS.md`）。

### 2.3 构建与隔离的兜底

- harness 不 import app：`backend/tests/test_harness_boundary.py` 用 `ast` 扫描 `packages/harness/deerflow/**/*.py` 的所有 `import`/`from ... import`，出现 `app.` 即失败；
- extension-api 独立：其 `__init__.py` docstring 明确 “This package MUST NOT import `deerflow`”，并且刻意不依赖 FastAPI/Pydantic/LangChain（`dependencies = []`），保证扩展可独立测试/发版；
- 前端/后端跨语言一致由 `contracts/` + 前后端契约测试保证（见 030）。

---

## 三、Harness 模块地图（`backend/packages/harness/deerflow/`）

顶层目录 / 根模块共 30+ 个，按职责可分成六组：

### 3.1 Agent 编排与能力

| 模块 | 职责 |
| --- | --- |
| `agents/` | Lead Agent 装配（`lead_agent/`）、`middlewares/`（几十个中间件）、`thread_state.py`（ThreadState + reducer）、`memory/`（长期记忆 manager、backends、prescreen、signals）、`memory` 工具、interaction/authorization policy 等 |
| `subagents/` | `task` / `batch_task` 子代理执行、隔离执行、验收检查、capacity、durable batch runtime 等 |
| `tools/` | 工具类型 `types.py`、装配 `tools.py`（`get_available_tools`）、内置工具（`builtin`/`builtins`）、tool search、deferred tools、artifact 注册/交付、工具来源标记、计划任务工具等 |
| `skills/` | Skill 存储、frontmatter 解析/校验、catalog/describe、加载/激活、沙箱投影、skillscan、mutations（变更/回滚）、slash 解析等 |
| `mcp/` | MCP 客户端/工具发现/缓存/session pool/interceptors（oauth、agent_auth、user_scoped_auth、context_headers）、MCP tasks、personal MCP 访问控制等 |
| `knowledge/` | 只读知识检索契约（`contract.py`）、provider 解析/能力交集（`providers.py`）、通用 `knowledge_search` 工具、结果/来源/artifact 格式化（`sources.py`） |
| `knowledge_scope.py` / `mcp_scope.py` | 知识检索 scope、MCP scope 的运行时语义（与 HTTP 无关的抽象） |
| `community/` | 社区 provider 包（搜索/抓取/浏览器/CUA/沙箱/知识库/数据工具）及顶层共享辅助（`url_safety`、`provider_credentials`、`search_*`、`warm_pool_lifecycle`） |
| `sandbox/` | 沙箱契约 `Sandbox`/`SandboxProvider`、catalog、lease、middleware、prewarm、`tools.py`（bash/文件工具等）、安全/path policy、环境清洗、artifact mirror 等 |
| `computer/` | Computer Use 核心：`ComputerBackend` 契约、会话/租约/控制器、middleware、policy、errors、fake backend |
| `models/` | 模型适配与工厂（LangChain 模型创建、DeepSeek/OpenAI 等） |
| `extensions/` | Python 扩展宿主实现：loader/registry/injection/anchors/ordering/isolation/notify/gateway/host_access/model_access/model_invocation/plugin_tools/browser_assets/documentation/run_evidence/manager/cli 等（详见 027/028） |
| `uploads/` | 上传文件管理、类型/大小限制、文档转换触发等 |
| `projects/` | 项目/文档架子（Document Shelf）、摘要生成、成员/权限相关逻辑 |
| `workspace_changes/` | 工作区文件变更记录/快照 |

### 3.2 运行时与状态

| 模块 | 职责 |
| --- | --- |
| `runtime/` | Run 生命周期与流式骨架：`runs/`（`manager.py` 准入/所有权/lease/取消/恢复、`worker.py` `run_agent`、`inputs`/`input_control`）、`stream_bridge/`（base/memory/redis，事件分发/重连缓冲/fan-out）、`events/`（RunEvent 定义/catalog/store/terminal/producer/evidence）、`store/`（LangGraph `BaseStore` 工厂 memory/sqlite/postgres）、`checkpointer/`（checkpointer 构建/缓存/run-owned saver/thread spans）、`checkpoint_cache/`、`journal.py`、goal/goal_progress、context_compaction、user/secret context、stream_modes、keyed_lock、serialization 等 |
| `persistence/` | 数据库模型、repository、migrations（alembic）、run/lease/thread/project 等持久化、`extension_leases`（AgentRuns 围栏）、user/agent storage 等 |
| `storage/` | 对象/文件 blob storage 抽象与后端（用于附件等） |
| `scheduler/` | 定时任务引擎相关（调度能力接口/运行时支撑，与 app/scheduler 服务协作） |
| `capabilities/` | 能力中心目录（`builtin.json`、`PluginManifest`）与能力运行时辅助（installation id、MCP 工具选择等） |

### 3.3 治理、安全与可观测性

| 模块 | 职责 |
| --- | --- |
| `authz/` | 授权抽象：`AuthorizationProvider`、RBAC、plugin authz、沙箱/工具目标等；app 的 `gateway/authz.py` 基于它做路由/资源权限判定 |
| `guardrails/` | Pre-tool-call 授权中间件与 provider（`GuardrailProvider`、`GuardrailDecision`、`GuardrailMiddleware`、内置 `AllowlistProvider`、TypeSafe/OAP 接入） |
| `approvals/` | 工具/操作审批（HITL）相关策略与拒绝处理 |
| `tracing/` | 链路追踪工厂/元数据/Monocle 接入/脱敏（`factory.py`、`metadata.py`、`monocle.py`、`sanitization.py`） |
| `typesafe/`、`openai_decisions/` | TypeSafe 集成辅助、OpenAI 决策/预筛实现等辅助模块 |
| `trace_context.py`、`logging_config.py` | `X-Trace-Id` 请求关联上下文（ContextVar + 工具函数）、日志格式/级别配置 |
| `approvals` 等 | — |

### 3.4 配置、扩展与门户

| 模块 | 职责 |
| --- | --- |
| `config/` | `AppConfig`、`config.yaml` 加载、各子系统配置模型、`extensions_config.py`、`plugin_settings.py`、`reload_boundary.py`、`paths.py`、runtime paths 等 |
| `reflection/` | `resolve_variable` / `resolve_class`（`use: module:Symbol` 解析） |
| `extensions/` | 扩展加载/注册/生命周期/宿主能力（上面已列） |
| `integrations/` | 外部集成辅助（如 Lark CLI 等） |
| `tui/` | 终端工作台（`deerflow` console script → `deerflow.tui.cli:main`） |
| `client.py` | `DeerFlowClient` 嵌入式同步客户端：**不经过 HTTP** 驱动同一套 run 生命周期，与 Gateway 共享 config、数据目录、响应 schema（`TestGatewayConformance` 在 `tests/test_client.py` 中校验它与 Gateway 路由模型一致） |
| `utils/` | 文件 IO（原子写、drain）、时间、线程 ID、messages 工具、file_conversion（含扩展 document converters 消费）等 |
| 根文件 | `__init__.py`、`constants.py`、`env.py`、`checkpoint_patches.py`、`coordination_runtime.py`、`coordination_references.py`、`knowledge_scope.py`、`mcp_scope.py`、`trace_context.py`、`logging_config.py` |

> 每个子包都有自己的 `AGENTS.md`（见 `backend/AGENTS.md` 的表），改动前按该目录指南阅读（例如 `runtime/AGENTS.md`、`agents/middlewares/AGENTS.md`、`extensions/AGENTS.md`）。

### 3.5 Harness 的可替换/扩展边界

- **配置型 provider**：`models[].use`、`authorization.use`、`guardrails.provider.use`、`skills.use`、`memory.*.use`、`manager_class`、`safety_finish_reason.detectors[].use`、工具 `use:`、沙箱 `use:`；
- **Python 扩展**：`plugins:` → `deerflow/extensions/` 加载 → `ExtensionRegistry` 注册（middleware/observer/service/router/knowledge provider/run event store/document converter/plugin 等）；
- **社区 provider**：`community/` 下可替换实现；
- **契约包**：`deerflow_extension_api` 定义扩展可见的公开协议/数据模型/宿主能力接口。

---

## 四、App 模块地图（`backend/app/`）

| 目录 / 关键文件 | 职责 |
| --- | --- |
| `app/gateway/app.py` | FastAPI app 创建：安装中间件（Auth/CSRF/Trace 等）、启动 `load_extensions()`、设置 snapshot 与 runtime diagnostics、挂路由、挂扩展贡献路由、生命周期钩子接线 |
| `app/gateway/deps.py` | 依赖注入与运行时装配：`langgraph_runtime`、初始化持久化/checkpointer/store/run_manager/stream bridge、`HostCapabilities`、`start_services`/`stop_services`、extension notify loop、`run_evidence_reader`、services 启停等 |
| `app/gateway/routers/` | 所有 HTTP 路由：`thread_runs`/`runs`（LangGraph 兼容 run/thread API）、`threads`、`models`、`agents`、`mcp`、`skills`、`plugins`、`capabilities`、`knowledge`、`uploads`、`artifacts`、`projects`、`trash`、`scheduled_tasks`、`subagents`、`auth`、`console`、`feedback`、`browser`、`computer`、`channels` 等（具体列表见路由目录） |
| `app/gateway/auth/` | 认证实现：本地密码/OIDC/JWT/会话 cookie/PAT/credential 文件/登录限速等 |
| `app/gateway/*_middleware.py` / `authz.py` / `internal_auth.py` | `AuthMiddleware`、`CSRFMiddleware`、`TraceMiddleware`、路由/模型/技能/沙箱权限判定、内部服务认证 |
| `app/gateway/extension_agent_runs.py` | 把 Gateway run 路由适配为扩展的 `AgentRuns` 句柄（principal 绑定、权限上限、HMAC configuration_revision、取消/恢复围栏） |
| `app/gateway/extension_artifacts.py` | 扩展 AgentRuns 的有界输出捕获（防符号链接/可变路径重读，2 MiB 上限） |
| `app/gateway/capabilities.py` + `routers/capabilities.py` | 能力中心适配器（MCP/business/Lark/skills/computer_use）与安装 API（写 `extensions_config.json` 或触发适配器动作） |
| `app/gateway/services.py`、`run_inputs.py`、`hitl_approval.py`、`tool_approvals.py`、`stream_auth.py`、`share_*.py`、`artifact_archive.py` 等 | Gateway 侧服务与产品行为：流鉴权、HITL 审批状态、分享/快照、上传摄取、历史种子、项目规则、SSE headers 等 |
| `app/channels/` | IM 平台接入：Feishu/Lark、Slack、Telegram、Discord、DingTalk、WeCom、WeChat、QQ、Buzz(Nostr)、GitHub 等 adapter 与渠道管理层（`manager.py`、`service.py`、`message_bus.py`、`run_policy.py`、`dedupe_store.py`、`leader_lease` 等）——它们调用 harness 运行时执行同一套 agent |
| `app/scheduler/` | 定时任务产品服务（轮询、租约、调度执行、恢复）与指南 |
| `app/mcp_tasks/` | Durable MCP Task 的应用侧服务/轮询等 |
| `app/subagent_batches/` | Durable subagent batch 的应用侧服务/worker/仓储/身份等 |
| `app/__init__.py` | 仅包标记 |

### 4.1 app 依赖 harness 的实际情况（AST 统计）

对 `backend/app/**/*.py` 的 import 做静态统计，app 直接使用的 `deerflow.*` 顶层模块（按引用文件数从多到少）包括：

- 配置与工具：`deerflow.config`（~66 个文件）、`deerflow.utils`（~54）；
- 运行时与状态：`deerflow.runtime`（~50）、`deerflow.persistence`（~45）、`deerflow.agents`（~17）；
- 能力组件：`deerflow.uploads`（~13）、`deerflow.mcp`（~10）、`deerflow.sandbox`（~10）、`deerflow.subagents`（~8）、`deerflow.community`（~7）、`deerflow.projects`（~6）、`deerflow.scheduler`（~6）、`deerflow.knowledge`/`knowledge_scope`、`deerflow.approvals`、`deerflow.authz`、`deerflow.computer`、`deerflow.extensions`、`deerflow.capabilities`、`deerflow.models`、`deerflow.skills` 等；
- 根模块：`deerflow.trace_context`、`deerflow.constants`、`deerflow.env`、`deerflow.logging_config`、`deerflow.reflection`、`deerflow.storage`、`deerflow.tracing`、`deerflow.workspace_changes` 等。

（说明：以上是对当前源码的快速统计，数量只用于体现耦合面分布；真正设计约束是“只允许这个方向”。）

---

## 五、几条跨层协作的真实例子（帮你理解边界如何落地）

### 5.1 扩展机制横跨三层

| 层 | 内容 |
| --- | --- |
| `extension-api`（契约） | `ExtensionRegistry` Protocol、`PluginContribution`、`ModelTool`、`ExtensionRuntimeDeps`、`AgentRuns`、`ModelInvoker`、`ExtensionPrincipal` 等 |
| `harness/extensions`（宿主实现） | `load_extensions()` 加载 `plugins:`、`ExtensionRegistry` 实现、中间件注入/排序/隔离、通知钩子、`HostModelInvoker`、run evidence、manager；契约校验与运行时消费 |
| `app/gateway`（产品集成） | `app.py` 启动加载并挂贡献路由；`deps.py` 构造 `HostCapabilities` 并启停服务；`extension_agent_runs.py` 把 Gateway run 路由适配成 `AgentRuns`；`routers/plugins.py` 把浏览器资产/动作暴露给前端 |

**判断技巧**：如果实现是“与入口无关的加载/编排/契约”，在 harness；如果它要感知 HTTP 请求、会话身份/CSRF、把 Gateway 的 run 接口映射给扩展，在 app。

### 5.2 知识库检索

- 契约与工具、scope、格式化、artifact/引用：`harness/knowledge/`；
- provider 实现：`harness/community/ragflow`、`lightrag` 或独立 extension 包；
- HTTP 目录/能力投影：`app/gateway/routers/knowledge.py`（依赖 harness 的 `get_knowledge_capabilities` / `resolve_knowledge_provider`）；
- 前端选择器调 `/api/knowledge/*`。

### 5.3 认证 / 授权

- 会话、OIDC、CSRF、PAT、路由级权限：`app/gateway/auth*`、`auth_middleware.py`、`csrf_middleware.py`、`authz.py`；
- 授权契约/Provider（RBAC/authz provider）、工具调用前 guardrail、HITL 审批：`harness/authz/`、`harness/guardrails/`、`harness/approvals/`；
- 用户上下文抽象（不依赖 HTTP）：`harness/runtime/user_context.py`、`harness/mcp_scope.py` 等；
- 所以“谁登录了”的会话实现归 App，“一次 run 以哪个用户身份执行/资源是否允许”的运行时机制归 Harness（App 把认证结果投影给 Harness）。

### 5.4 运行链路

- 请求入口/Auth/SSE 响应/重连：`app/gateway/routers/thread_runs.py`、`runs.py`、`stream_auth.py`、`deps.py`；
- 准入/所有权 lease/worker 执行/StreamBridge/事件/journal/checkpointer：`harness/runtime/`；
- 嵌入式无 HTTP 路径：`harness/client.py` 的 `DeerFlowClient`——同一套 harness 运行，不依赖 Gateway，证明核心不绑 HTTP。

### 5.5 IM 渠道

- `app/channels/` 的 Feishu/Slack/Telegram 等 adapter 把消息转成 run 请求，调用 harness 运行时/上传/沙箱工具/配置；说明**同一套 Agent 核心被多个入口复用**——这也是为什么核心能力不应写进 Gateway 专属路由。

### 5.6 配置与写入边界

- 读取/校验 schema：`harness/config/`（`AppConfig`、`reload_boundary.py` 等）；
- `extensions_config.json` 的 API 写入、重载与缓存重建：`app/gateway/routers/{mcp,skills,personal_mcp}.py` 等（写文件/API 属于 App），harness 只负责读取与校验；
- 热重载/启动期字段规则在 harness 定义，App 遵循同一套边界。

---

## 六、怎么判断新功能该放哪一层？

### 6.1 决策树

```
这个功能是什么？
├─ 第三方提供的可安装能力（新知识库/新工具/新页面/新中间件…）
│    → 独立扩展包（依赖 deerflow_extension_api，通过 plugins: 加载）
│      （见 026/027/029）
├─ 只涉及前后端共享的 JSON 规则/数据形状/错误码
│    → contracts/ + 两端契约测试（见 030）
├─ 新的可替换能力实现（搜索、抓取、沙箱、CUA、知识库 provider 等）
│    → harness/community/ 或核心 provider 槽位（视是否随仓库分发）
├─ 与入口无关的 Agent 运行时机制
│   （agent loop / middleware / tool 装配 / sandbox 编排 / runtime / state / memory /
│     extension 加载 / persistence / tracing / guardrail 策略接口）
│    → harness: packages/harness/deerflow/<子包>/（先读该目录 AGENTS.md）
├─ 需要知道 HTTP 请求、Cookie/JWT/OIDC/PAT、CSRF、路由参数、SSE 输出、
│   Web 回调、IM 平台 SDK、产品 CRUD、管理 API、用户会话
│    → app/gateway/ 或 app/channels/（或对应 app 服务目录）
├─ 浏览器界面交互
│    → frontend/（或通过 full-stack PluginContribution 由扩展包提供）
└─ 部署/端口/nginx/Compose/Helm/CI
     → docker/、deploy/helm/、scripts/、.github/
```

### 6.2 快速自检问题

1. **没有 HTTP、没有 Gateway，只靠 CLI/嵌入式 `DeerFlowClient` 能不能跑？** 能 → 大概率属于 Harness（或扩展）。
2. **它是否依赖 `fastapi.Request` / 用户会话 / cookie / CSRF / 渠道 SDK / 路由权限？** 是 → 属于 App。
3. **它是否需要直接 import `app.*`？** 需要 → 不能放进 Harness（CI `test_harness_boundary.py` 会失败）；要么把依赖抽象成 Harness 里的接口/上下文，由 App 注入，要么功能本身就在 App 层实现。
4. **它是否要被第三方扩展直接 import？** 是 → 契约必须放进 `extension-api`（且不能反向依赖 harness/框架）。
5. **它是否需要在前后端之间严格一致（枚举/错误码/正则/字段形状）？** 是 → 放 `contracts/` 并补两端测试。
6. **改动是否需要产品级配置/权限/审计？** 在对应层内完成，但不要破坏 Harness/App 单向依赖（App 可以依赖 Harness 的抽象，Harness 不能依赖 App）。

---

## 七、验证与常见陷阱

### 7.1 验证命令

```bash
cd backend
# 1) 边界铁律：harness 不得 import app
uv run pytest tests/test_harness_boundary.py -q
# 2) 契约包公开面/版本一致
uv run pytest tests/test_extension_api_surface.py tests/test_extension_api_contracts.py -q
# 3) Gateway 与嵌入式客户端响应 schema 一致性（其中一组）
uv run pytest tests/test_client.py -q -k "Conformance or conformance"
# 4) 可选：查看 app 对 harness 各子包引用分布（示例脚本思路见下）
```

小脚本思路（统计 app 是否直接依赖某块 harness，便于评估分层）：

```python
import ast, pathlib, collections
root = pathlib.Path("backend")
app_imports = collections.Counter()
for p in (root / "app").rglob("*.py"):
    tree = ast.parse(p.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("deerflow."):
            app_imports[".".join(n.module.split(".")[:2])] += 1
print(app_imports.most_common())
```

### 7.2 常见陷阱

1. **在 Harness 里写 HTTP/会话逻辑**：比如为了一个 Gateway 回调把 `fastapi.Request`/用户 cookie 解析放进 harness；正确做法是在 harness 定义抽象（provider/上下文/接口），由 app 注入实现。
2. **Harness import app**：`test_harness_boundary.py` 会失败；如果确实要复用逻辑，把公共抽象下沉到 harness，App 作为调用方。
3. **契约包反向依赖 harness/框架**：扩展包就无法独立测试/发版；扩展需要的协议/数据类应放 `deerflow_extension_api`，实现放扩展包。
4. **重复定义跨语言常量**：例如 `/skill` 保留字、状态枚举、错误码在 Python 和 TS 各写一份；应放 `contracts/` 并写两端契约测试（见 030）。
5. **把产品扩展点写死在核心**：先评估能否作为 provider / community package / Python extension/full-stack plugin 解决（`AGENTS.md` 的 “Evaluate an extension first” 规则）。
6. **混淆 `extension-api` 契约与 `harness/extensions` 实现**：扩展作者只 import 前者；后者是宿主内部实现，版本不承诺给扩展直接用。
7. **修改 `plugins:`/配置边界误以为热生效**：`plugins`、`sandbox`、数据库等是 startup-only（`reload_boundary.py`），改完要重启；API 可写的 `extensions_config.json` 才走动态加载（见 024/026/027）。

---

## 八、学习任务与自测

1. 不看文档，画出 `backend/` 三个包 + `frontend/` + `contracts/` 的依赖方向，并标出 CI 如何强制 `harness ↛ app`；
2. 回答：为什么 `backend/pyproject.toml` 要**直接**依赖 `deerflow-extension-api`，明明 `deerflow-harness` 已经带了它？
3. 给出三个真实例子并说明分别放在哪一层：`ExtensionRegistry` 的具体实现、`extension_agent_runs.py`、`/api/knowledge/retrieval-catalog/...` 路由；
4. 跑 `uv run pytest tests/test_harness_boundary.py -q`，再人为在某个 harness 文件里加一行 `import app` 验证测试能拦住，然后还原；
5. 用 7.1 的统计脚本看看你关注的功能依赖哪些 harness 子模块，判断它属于“核心运行时”还是“产品入口”。

---

## 九、小结

- **三层包**：`deerflow_extension_api`（无依赖契约）← `deerflow-harness`（可发布 runtime，精确钉契约版本）← `deer-flow` app（Gateway/IM/认证/产品服务，可反向依赖 harness）；前端与 `contracts/` 通过 HTTP/共享 JSON 与后端协作。
- **唯一硬规则**：App → Harness → Extension API 单向依赖；Harness 不 import App（CI 强制），扩展不 import Harness 内部实现（只依赖 Extension API）。
- **判断口诀**：入口/HTTP/会话/渠道/CRUD 归 App；与入口无关的 agent loop、运行时、状态、能力编排归 Harness；第三方可装能力走 extension 包；跨语言一致性走 `contracts/`。
- 记住代表性跨层协作：扩展机制（extension-api / harness extensions / app gateway integration）、知识库（harness 契约+工具、app 路由投影）、认证（app 会话/OIDC/CSRF、harness authz/用户上下文）、运行时（app 路由/SSE、harness runs/worker/StreamBridge）、IM（app channels 复用 harness runtime）。
