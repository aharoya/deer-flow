# 027 - DeerFlow Python 扩展机制深度学习：设计理念、原理、实现与案例

> 整理日期：2026-12-29。面向想彻底搞懂 `plugins:` / `deerflow-extension-api` / `ExtensionRegistry` / 扩展生命周期与运行时钩子的读者。
> 主要源码：`backend/packages/harness/deerflow/extensions/`、`backend/packages/extension-api/`、`backend/app/gateway/`（集成点）、`examples/deerflow-extension-example/`、`examples/deerflow-extension-bookmarks/`。
> 前置阅读：026（可扩展机制全景）、025（设计理念与 Provider 模式）、023/024（Computer Use 与 community provider）。仓库内扩展相关包/模块的全景地图见 [028](028-扩展相关包与模块全景地图.md)；Python 扩展、full-stack 插件与能力中心“插件”的概念辨析见 [029](029-Python扩展与插件及full-stack插件辨析.md)。

---

## 目录

1. [设计理念](#一设计理念)
2. [全景分层与术语地图](#二全景分层与术语地图)
3. [配置与加载原理](#三配置与加载原理)
4. [注册阶段：ExtensionRegistry 与 LoadedExtensions](#四注册阶段extensionregistry-与-loadedextensions)
5. [运行时：各类贡献如何被宿主消费](#五运行时各类贡献如何被宿主消费)
6. [宿主能力与授权边界](#六宿主能力与授权边界)
7. [扩展管理与生命周期](#七扩展管理与生命周期)
8. [案例一：deerflow-extension-example 逐行走读](#八案例一deerflow-extension-example-逐行走读)
9. [案例二：deerflow-extension-bookmarks（full-stack 插件）](#九案例二deerflow-extension-bookmarksfull-stack-插件)
10. [开发扩展的步骤、测试与常见陷阱](#十开发扩展的步骤测试与常见陷阱)
11. [小结](#十一小结)

---

## 一、设计理念

### 1.1 契约与实现彻底分离

- **公开契约包** `deerflow-extension-api`（import `deerflow_extension_api`）：独立发布、`dependencies = []`、明确**不 import `deerflow`**。提供协议、数据类、注册入口、测试替身。第三方扩展只依赖它（以及自己声明的框架依赖）。
- **宿主实现** `deerflow/extensions/`：加载器、注册表、中间件注入、服务/路由生命周期、观测钩子、权限投影等。宿主实现继承/校验公开契约（例如 `ExtensionRegistry(ExtensionRegistryContract, CapabilityLookup)`），但**宿主专有机制**（来源归属、`mark/rollback_to`、`build()`）刻意不放进公开契约。

好处：扩展按自己的节奏发版；宿主可以重构内部实现而不破坏扩展；契约能用 `TestRegistry` 在宿主外测试。

### 1.2 扩展是受信任代码，不是沙箱

`extensions/AGENTS.md` 的 Trust model：

> Extension code runs with Gateway privileges. It is trusted, not sandboxed.

所以：

- `plugins:` 只从运维控制的 `config.yaml` 读取，**启动时执行一次**，没有任何在线写入 API；
- 通过 Gateway API 可写的一切（MCP、skills 状态、personal MCP）都在 `extensions_config.json`，那是数据不是代码导入路径；
- `ExtensionManager` 安装扩展时有显式信任确认（`--yes`），修改 `plugins:` 事务化并提示需要重启；
- 源码检查（快照过滤凭证文件/Git 元数据、来源形式校验）防误操作，不防恶意来源。

### 1.3 契约只增不改（可演进）

- 契约里的每个 Protocol 方法都有默认实现（旧宿主返回 `False`/`None`），每个可选 dataclass 字段都有默认值 → 新增能力是加法的；
- 扩展版本用 `@extension(api="0.2.x")` 打标记 `__deerflow_api__`，宿主按 semver 窗口校验（1.0 前同 major.minor、补丁向下兼容；1.0 后同 major、宿主版本 ≥ 声明版本）；不匹配给出可操作的 pip 安装提示；
- 新宿主提供新能力时用 `lookup_capability` / `require_capability` 探测，缺失时给出 `CAPABILITY_UNAVAILABLE` 诊断而不是深层 `AttributeError`。

### 1.4 失败隔离：观测出错不拖垮用户 run

- 扩展加载：可选扩展 fail-open（记录 `Diagnostic` 并跳过），`required: true` 才 fail-closed 中止启动；
- 扩展中间件：统一包进 `IsolatedMiddleware`，异常降级为诊断并让调用直通（handler 只调用一次）；
- 观测钩子（task lifecycle、system-model observer、agent assembly、context compaction）：单个观察者失败/超时只记日志，不影响后续观察者和 run；真正的取消（`host_is_cancelling()`）才传播；
- 扩展服务：`start_services` 逐项 fail-open；`stop_services` 逆序、每个都有独立超时预算。

### 1.5 归属（attribution）、回滚与一致快照

- 注册必须在 `registry.attributed_to(source)` 上下文里，每条贡献都记录 `source`，用于诊断、排序报错定位责任方；
- `install()` 中途失败用**位置回滚** `mark()/rollback_to()`（不用按 source 删除，因为同一个 `use` 可以带不同 config 被注册多次）；
- 加载完成后 `registry.build()` 产出不可变 `LoadedExtensions` 快照：一次 run 只用一份快照（通过运行时 context 的 `__deerflow_extension_snapshot` 传播），不会混用两代扩展。

### 1.6 窄投影，不暴露宿主内部

- 扩展只拿到 `ExtensionData`（类型键控的私有状态）、`HostPolicySnapshot`（受限策略投影）、`ExtensionRuntimeDeps` 等窄接口，不接触 `AppConfig`；
- 行为指纹（`AgentAssemblyDescriptor.fingerprint`）和 release policy 参数由组件自己声明，而不是外部反射猜测；
- 每个扩展想用更高权限能力（模型调用、run evidence、skill mutations）必须由 `host_access` 显式授予，绑定在安装身份上。

---

## 二、全景分层与术语地图

```
┌─────────────────────────────────────────────────────────────────────────┐
│ 扩展包（独立 PyPI / Git / 本地快照）                                     │
│   @extension(api="0.2.x") install(registry, config)                     │
│   依赖 deerflow_extension_api + 自己声明的 fastapi/langchain 等          │
└───────────────┬─────────────────────────────────────────────────────────┘
                │ pyproject [project.entry-points."deerflow.extensions"]
                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ config.yaml: plugins: [ExtensionSpec{use, config, enabled, required...}]│
└───────────────┬─────────────────────────────────────────────────────────┘
                │ Gateway 启动 create_app() → load_extensions()
                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ harness: deerflow/extensions/                                           │
│  loader.py     解析 use、版本检查、install(registry, config)、回滚       │
│  registry.py   收集贡献 → build() → LoadedExtensions 不可变快照          │
│  injection.py / anchors.py / ordering.py / isolation.py / stack.py      │
│                中间件注入、语义锚点、排序校验、失败隔离、组合入口          │
│  notify.py     任务/系统模型/装配/压缩等观测钩子的 fail-open 通知         │
│  gateway.py    贡献路由挂载校验、服务 start/stop                         │
│  host_capabilities.py / host_access.py / model_access.py / policy.py    │
│                宿主能力、授权与生命周期绑定                               │
│  plugin_tools.py / browser_assets.py / documentation.py                 │
│                full-stack 插件工具、浏览器资产、扩展说明文档               │
│  manager.py / cli.py  扩展安装/升级/启停/卸载（事务化）                   │
│  completed_run_evidence.py / run_evidence.py / model_invocation.py      │
│                可选宿主能力实现                                           │
└───────────────┬─────────────────────────────────────────────────────────┘
                │ Gateway 装配/运行时钩子
                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ app/gateway/ 集成点                                                     │
│  app.py: load_extensions → set_loaded_extensions / app.state.extensions │
│          include_contributed_routers；lifespan 里 start_services/stop    │
│  deps.py: HostCapabilities 等                                           │
│  routers/plugins.py: /api/plugins 描述、模块/资源、动作调用              │
│  frontend/src/core/extensions/ + workspace/capabilities/                │
└─────────────────────────────────────────────────────────────────────────┘
```

公开契约包（`extension-api/deerflow_extension_api/`）模块：

| 模块 | 内容 |
| --- | --- |
| `contracts.py` | `ExtensionRegistry` Protocol、`ExtensionSpec` 无关的运行期类型（`TaskInfo`、`TaskOutcome`、`TaskStopDetail`、`SystemModelRequest/Result`、`ExtensionRuntimeDeps`、`ExtensionService`、`MiddlewareContributor`、`TaskLifecycleContributor`、`SystemModelCallObserver`、`HostPolicySnapshot`、`ReadOnlyDict`）、`@extension`、`ExtensionInstall`、`RunEventStoreFactory` |
| `placement.py` | `Placement`（MODEL_LOGICAL / MODEL_PHYSICAL / TOOL_VISIBLE / TOOL_RAW / STANDARD）、`AgentScope`（LEAD/SUBAGENT/BOTH）、`AgentBuildContext`、`MiddlewarePlacement` |
| `plugins.py` | `PluginContribution`、`BrowserModule`、`BrowserAssets`、`BackendAction`、`ModelTool`、`PluginToolResult`、`ActionContext`、`ToolContext` |
| `settings.py` | `SettingsField`、`SettingsContribution`、`FrontendBinding`（非秘密的部署期设置，无在线写） |
| `assembly.py` | `AgentAssemblyDescriptor`、`ToolDescriptor`、`MiddlewareDescriptor`、`AgentAssemblyObserver`（含 `fingerprint`） |
| `capabilities.py` | `CapabilityLookup`、`RunEventStoreRegistry`、`DocumentConverterRegistry`、`CapabilityUnavailableError`、`lookup_capability/require_capability` |
| `auth.py` | `ExtensionPrincipal`、`resolve_principal`、`require_admin`、`require_plugin_management` / async 变体（fail-closed） |
| `agent_runs.py` | `AgentRuns` Protocol、`AgentRun`、`AgentRunError`、`ExecutionFence`（完整 Agent run 控制） |
| `model_invocation.py` | `ModelInvoker`、`ModelInvocationRequest/Result`、错误类型、`ModelMessage`、`ModelUsage` |
| `run_evidence.py` / `completed_run_evidence.py` | 只读 run 证据读取接口 |
| `skill_mutations.py` | 受控的 skill 变更接口（stage/check/commit/revert） |
| `search.py` | `WorkspaceSearchProvider` 相关数据模型与 Protocol |
| `state.py` | `ExtensionData`（按类型键控的私有状态存储） |
| `runtime_bridge.py` | `EXTENSION_TASK_STORE_KEY`、`task_store_from_runtime()` |
| `release.py` / `provenance.py` | 行为参数声明、消息来源标注键与工具函数 |
| `compaction.py` | `CompactionEvent`、`ContextCompactionObserver` |
| `testing.py` | `TestRegistry`（扩展独立单测替身） |

---

## 三、配置与加载原理

### 3.1 `plugins:` 配置模型

`config.yaml` 顶层 `plugins:` → `AppConfig.plugins: list[ExtensionSpec]`（`config/app_config.py:250`）。`ExtensionSpec`（`extensions/loader.py:31`）字段：

| 字段 | 说明 |
| --- | --- |
| `use` | 必填，入口路径 `module.path:install`，走 `resolve_variable` 解析 |
| `config` | 扩展私有配置字典，原样传给 `install()`（浅拷贝 `_frozen_config`） |
| `enabled` | 默认 `true`；`false` 时完全不解析、不导入 |
| `required` | 默认 `false`；`true` 时加载失败中止启动（fail-closed） |
| `name` | 运维可见的稳定名称（扩展管理器记录）；`host_access` 授予时必填且需唯一 |
| `package` | 安装的 Python distribution 名（管理器记录） |
| `host_access` | 宿主能力授权（`model_invocation`、`evidence`、`skill_mutations` 等） |
| `table_prefix` | 声明扩展自有数据库表前缀，启动时无条件注册到 alembic autogenerate 排除过滤器（即使 disabled/失败也要注册，避免误删已有表）；与宿主表冲突直接中止启动 |

### 3.2 `load_extensions()` 步骤

`extensions/loader.py:161`：

1. `bind_host_access(specs)`：先校验授权归属（在任何导入之前），有 `host_access` 的 spec 必须有唯一 `name` 与唯一 `use`，绑定 `plugin_id = sha256([name, use])`；
2. 创建 `ExtensionRegistry()`；
3. 遍历 specs（顺序即配置顺序，中间件顺序敏感）：
   - 若 `table_prefix` 存在：无条件注册；冲突抛 `ExtensionLoadError`；
   - `enabled=False` 跳过；
   - `resolve_variable(spec.use)` → 失败记诊断；`required` 则抛 `ExtensionLoadError`；非可调用同理；
   - 检查 `__deerflow_api__`：属性读取本身异常、格式非法、版本不兼容都记诊断（`required` 则中止）。不兼容信息包含 `_range_for()` 生成的 pip 安装范围；
   - `mark = registry.mark()`；
   - `scope = ModelInvocationScope(...)`（若授予 `model_invocation`）；
   - `with registry.attributed_to(spec.use, model_access=scope): install(registry, _frozen_config(spec.config))`；
   - 异常 → `registry.rollback_to(mark)`，记诊断，`required` 则中止；
   - 成功 → 记录 `loaded_sources`；有新增贡献时读取 `deerflow-extension.json` 文档（坏文档只告警不影响加载）；
4. 记录 `Extensions loaded: x/y (...)` 日志；
5. 返回 `(LoadedExtensions, diagnostics)`。

版本兼容 `_compatible(declared, current)`：

- 解析失败 → 不兼容；
- 0.x：要求 major 相同且 minor 相同，且 `current >= declared`（补丁可加，minor 可能破坏）；
- ≥1.0：major 必须相同，且 `current >= declared`。

### 3.3 快照如何传到运行时

`extensions/__init__.py`：

- `_loaded: LoadedExtensions = EMPTY_EXTENSIONS` 进程级快照，`get_loaded_extensions()` 读取；
- `bind_agent_build_extensions(loaded)` 用 ContextVar 绑定一次 agent 建图期间的快照，`get_agent_build_extensions()` 优先返回它；
- `EXTENSION_SNAPSHOT_CONTEXT_KEY = "__deerflow_extension_snapshot"`：通过 runtime context 传给任务/工具/子代理，`resolve_run_extensions(context)` 做类型校验后返回；`__` 前缀由 Gateway 剥离，客户端不能伪造；
- `set_loaded_extensions()` / `reset_loaded_extensions()`（测试用新空实例，不复用带可变 `app_store` 的 `EMPTY_EXTENSIONS`）；
- 运行时诊断：`initialize_runtime_diagnostics` / `record_runtime_diagnostic(s)` / `get_runtime_diagnostics`，环形上限 1000 条，供 `GET /api/plugins/diagnostics`（管理员）返回脱敏摘要。

`plugins` 是 `startup-only` 字段（`config/reload_boundary.py`）：启动加载一次，修改必须重启。

---

## 四、注册阶段：ExtensionRegistry 与 LoadedExtensions

### 4.1 宿主侧注册表实现

`deerflow/extensions/registry.py:85` 的 `ExtensionRegistry(ExtensionRegistryContract, CapabilityLookup)`：

- 内部 12 个列表 bucket（middlewares、task_lifecycle、system_model_observers、agent_assembly_observers、context_compaction_observers、services、routers、plugins、knowledge_providers、workspace_search_providers、run_event_stores、document_converters），元素是 `(source, item)`；
- `_current_source` / `_model_access` 通过 `attributed_to()` 维护；任何注册都要在 `attributed_to` 里（否则 `_source()` 抛原始 RuntimeError）；
- `capability(type)` 只提供显式支持的注册句柄（`_CAPABILITY_FACTORIES`：`RunEventStoreRegistry`、`DocumentConverterRegistry`），其他返回 `None`（触发 `CapabilityUnavailableError` 路径）；
- `mark()` 记录每个 bucket 的长度元组；`rollback_to(mark)` 按位置截断；`discard(source)` 按来源删除（调用方一般优先 use mark）；
- `build()` 产出 `LoadedExtensions`（frozen dataclass），预计算 `has_middleware_contributors`、`has_task_lifecycle`、`has_system_model_observers`、`has_agent_assembly_observers`、`needs_task_store` 供运行时快速短路；同时创建 `app_store = ExtensionData("app")`。

### 4.2 各注册方法的校验与行为

| 方法 | 校验要点 | 运行时产物 |
| --- | --- | --- |
| `plugin(contribution)` | 必须是 `PluginContribution` 且 `api_version == 1`；至少提供 frontend/backend/tools 之一；工具名 `[a-z][a-z0-9_]{0,63}`、唯一、有描述、async handler、inline JSON schema（拒绝 `$ref` 等）、`response_format` 合法；action 名 `[a-z][a-z0-9_-]{0,63}`、唯一、async；`BrowserAssets` 现场加载清单与资源并限制大小/路径；`BrowserModule` 非空且 ≤512KiB；settings 贡献校验；namespace 与 browser module 不得重复。全部校验通过后才写入 bucket | `LoadedExtensions.plugins`；`plugin_tools.build_plugin_tools()` 在工具装配时生成模型工具 |
| `workspace_search(provider)` | 最多一个；必须 async `search` | `workspace_search_providers` |
| `middlewares(contributor)` | 仅记来源 | 与 `anchors/injection` 组合 |
| `knowledge_provider(name, provider)` | 名称 `[a-z][a-z0-9_-]{0,63}`，`ragflow`/`lightrag` 保留；调用 `knowledge.providers.validate_provider()`：`capabilities` 为 `KnowledgeCapabilities`、至少支持一个操作、每个声明方法为 async；重名拒绝 | `knowledge_providers` |
| `run_event_store(name, factory)` | 名称匹配 `RUN_EVENTS_BACKEND_PATTERN`、不能是内置 backend、不能重名 | `run_event_store_factories` |
| `document_converter(name, suffixes, convert)`（经 `DocumentConverterRegistry` 句柄） | 名称 `[a-z][a-z0-9_-]{0,63}`；后缀序列非空、每个匹配 `\.[a-z0-9][a-z0-9_-]{0,15}`、不是宿主内置可转换后缀且不能是 `.md`；不得重复；convert 必须同步可调用；名字和后缀不能与其他转换器冲突 | `document_converters`（记录 source/name/suffixes/convert） |
| `task_lifecycle(contributor)` / `system_model_observer` / `agent_assembly_observer` / `context_compaction_observer` | 仅记来源；调用时 fail-open | 对应 tuple |
| `service(service)` | 若当前 install 有 `model_access`，自动包一层 `ModelInvocationService` 绑定授权预算 | `services` |
| `routers(routers)` | 仅记来源；挂载时 `include_contributed_routers` 逐路由检查冲突 | `routers` |

### 4.3 `ExtensionData`：扩展私有状态

`deerflow_extension_api/state.py`：

- 按**类型**作为 key 存取（`get(T)` / `get_or_init(T, init)` / `set(value)` / `remove(T)`），避免多个扩展字符串 key 冲突；
- 宿主为每个作用域创建一个：`app_store`（与扩展快照同生命周期）、`task_store`（每个任务 run 一个，通过 `task_store_from_runtime(runtime)` 从 LangGraph runtime context 取），任务结束自动丢弃；
- 扩展不要捕获 store 引用、不要自己写 runtime context；每次回调都会拿到当前作用域 store。

---

## 五、运行时：各类贡献如何被宿主消费

### 5.1 中间件贡献（最复杂的一条链）

契约：`MiddlewareContributor.contribute_middlewares(app_store, ctx: AgentBuildContext) -> Sequence[MiddlewarePlacement]`；`MiddlewarePlacement(middleware, placement: Placement, scope: AgentScope = BOTH, order: int = 0)`。

**设计要点**：

1. **语义位置而非固定索引**：`Placement` 表达"我要观察什么"而不是"放到第几层"：
   - `MODEL_LOGICAL`：重试/错误处理之外，每次逻辑决策一次；
   - `MODEL_PHYSICAL`：所有请求转换中间件之内，每次真实模型调用一次；
   - `TOOL_VISIBLE`：截断/清洗/错误包装之外，观察模型最终看到的结果；
   - `TOOL_RAW`：紧邻真实工具调用边界，观察原始返回；
   - `STANDARD`：无特殊 before/after 要求，彼此相对顺序不保证。
2. **锚点表**（`anchors.py` + `stack.py` 的 `_anchors()`）：把语义位置翻译成具体索引的规则链（`outer_of` / `inner_of_last` / `inner_of_last_after` / `outer_of_last` / `outermost` / `innermost`）；某个锚点主规则没命中时降级到次规则并产生警告诊断（`used_primary=False`），不会静默改变语义；`AgentScope.SUBAGENT` 对 `MODEL_PHYSICAL` 额外调整锚点。
3. **组合时机**：`stack.py` 的 `compose_with_extensions(middlewares, scope, ctx, extensions)` 必须在最终中间件列表装配完成后调用一次（base builder 之后，lead 的 ~18 个专属中间件已追加）；否则 `MODEL_PHYSICAL` 会落在错误位置。
4. **注入算法**（`injection.py`）：
   - 遍历 contributors，捕获其异常并记诊断（贡献失败不影响其他扩展）；逐项校验 `MiddlewarePlacement` 类型、scope/placement/enum、order 是 int 且非 bool、middleware 是 `AgentMiddleware`；按 `scope & 当前 scope` 过滤；
   - 按 `(order, 注册顺序)` 排序保证确定性；
   - 解析每个锚点得到索引；从后往前插入（避免索引漂移）；同一索引按 priority 处理，保证 high priority 在外层；
   - 为每个中间件包一层 `IsolatedMiddleware(inner, source, diagnostic_sink, name="extension:{source}:{inner}:{priority}")`，名字做 graph-safe 规范化并保证全局唯一；
   - 返回 `(result, provenance, diagnostics)`，`provenance` 记录最终索引→扩展 source。
5. **排序不变量校验**（`ordering.py`）：
   - `assert_ordering(middlewares, provenance)` 检查 `core_ordering_constraints()`（延迟 import 避免反向依赖/循环）：如 `ToolProgress/ToolReceipt` 必须在 `ToolErrorHandling` 外层、`ToolReceipt` 必须包住所有 short-circuiter、`ArtifactResolution` 在策略之前、`RunInputReplan` 在若干 after_model 之外等；违反时抛 `RuntimeError`，并用 provenance 指名责任扩展；这是唯一"硬失败"（不变量坏了会静默产生错误行为）。
6. **失败隔离**（`isolation.py` `IsolatedMiddleware`）：
   - 通过 `__new__` 返回按 inner 实现 hook 集合缓存生成的子类，精确镜像 inner 的 hook 接口（LangChain 靠类级身份检查发现能力）；同步/异步 wrap hook 单边实现时自动补 passthrough；
   - 跟踪 `tracked_handler`：handler 只能调用一次（重复调用报错）；pre-handler 失败 → 记录诊断后直接调一次 handler；post-handler 失败 → 返回已捕获的 handler 结果；handler 自身失败继续由图的错误策略处理；`GraphBubbleUp`（interrupt 等控制流）透传；lifecycle hook 失败 → 返回 `None`（不更新状态）；
   - 注：首版贡献都是观察型故 fail-open；未来若有决策型（可拦截）贡献需要显式选择 fail-closed 并绕过此包装；
   - 重写了 `__copy__` 保留已收窄的 tools/transformers/state_schema 声明。
7. **运行时取任务存储**：扩展中间件里 `task_store_from_runtime(request.runtime)` 读取当前 task_store；没有时（如直接调用测试）直通不记录。

示例：`deerflow-extension-example` 的 `ExampleMiddlewareContributor` 返回：

```python
MiddlewarePlacement(
    ExampleMiddleware(),
    Placement.TOOL_VISIBLE,
    AgentScope.BOTH,
)
```

`ExampleMiddleware` 同时实现 `wrap_tool_call` / `awrap_tool_call`，从 `task_store` 取 `ExampleStats` 统计调用次数、outcome（returned/raised/cancelled）和耗时，异常/取消原样重新抛出（观察不消费控制流）。

### 5.2 任务生命周期、系统模型观察与压缩观察

`notify.py` 的统一规则：

- `_notify_each`：按注册顺序调用贡献者，**fail-open**；多个贡献者共享一个 timeout 预算，预算耗尽则跳过后续（warning）；贡献者自己抛 `TimeoutError` 记为 hook 失败；抛 `CancelledError` 时只有宿主真的在取消才传播，否则捕获记录；其他异常记录并继续；
- 扩展资源必须在启动它们的中间件/宿主 event loop 上访问，`_notify_each_on_extension_loop` 把通知 `run_coroutine_threadsafe` 到 `set_extension_notify_loop()` 注册的 loop（子代理可能在独立 loop 运行）；`drain_extension_notify_dispatches(timeout=5.0)` 在 Gateway 关停时先停止新发、再有限等待已提交的 fire-and-forget 观察。

各钩子：

| 钩子 | 触发点 | 参数与语义 |
| --- | --- | --- |
| `TaskLifecycleContributor.on_task_start/on_task_stop` | lead run 和子代理任务开始/结束 | `(app_store, task_store, TaskInfo[, outcome])`；`TaskInfo` 里有 `task_id`/`run_id`/`thread_id`/`kind` 等；`on_task_stop` 有 `TaskStopDetail`（状态、错误、goal verdict、是否持久化）；传入的是 `ReadOnlyDict` 只读副本 |
| `SystemModelCallObserver.on_system_model_call` | 摘要、标题、goal、memory 等宿主自有模型调用 | `(app_store, task_store, kind: SystemOperationKind, SystemModelRequest, SystemModelResult)`；`kind ∈ goal/memory/title/summarization`；`SystemModelRequest.messages` 规范化为 tuple（防误把字符串逐字符迭代）；fire-and-forget 观察在 Gateway 关停时被暂停/drain |
| `AgentAssemblyObserver.on_agent_assembled` | agent 构造完成时（同步） | 拿到 `AgentAssemblyDescriptor`（模型、prompt hash、工具描述哈希、中间件顺序与 policy 参数、技能、策略、build 信息），`fingerprint` 计算行为身份；实现必须同步、廉价、不抛异常 |
| `ContextCompactionObserver` | 上下文压缩事件 | `CompactionEvent`，经 `notify_context_compacted()` |

### 5.3 知识库 provider / 工作区搜索 / run event store / 文档转换器

- **知识库 provider**：`registry.knowledge_provider(name, provider)` → `LoadedExtensions.knowledge_providers`；`deerflow/knowledge/providers.py` 中 `resolve_knowledge_provider(app_config, extensions, tool_name)` 在工具配置的 `use` 为通用 `deerflow.knowledge.tools:knowledge_search_tool`（或 entries/relations 变体）时，从 `loaded.knowledge_providers` 按工具条目 extra 的 `provider` 字段查找；`get_knowledge_capabilities` 校验 provider 已注册且声明了该操作能力，能力取交集，不降级。
- **工作区搜索**：`registry.workspace_search(provider)` 只能有一个、异步 `search`；宿主经 `LoadedExtensions.workspace_search_providers` 使用。
- **run event store**：`registry.run_event_store(name, factory)` 或 `registry.capability(RunEventStoreRegistry)`；`run_events.backend` 配置选择扩展注册名；`loader` 确认扩展存在后才允许配置解析（见 CHANGELOG：Gateway 在 `load_extensions()` 后对照扩展快照解析）。
- **文档转换器**：`registry.capability(DocumentConverterRegistry).document_converter(name, suffixes, convert)`；`convert(Path) -> str`（Markdown），同步、可能并发调用、超时/内存自控；后缀不得与宿主内置冲突（`.md` 永远是输出伴随文件，不是输入）。

### 5.4 扩展服务（ExtensionService）

契约：

```python
class ExtensionService(Protocol):
    async def start(self, deps: ExtensionRuntimeDeps) -> None: ...
    async def stop(self) -> None: ...
```

`ExtensionRuntimeDeps` 字段：`app_store`、`policy: HostPolicySnapshot`、`session_factory`、`run_evidence_reader`、`model_invoker`（仅授予 `host_access.model_invocation` 时）、`completed_run_evidence`、`skill_mutations`、`agent_runs_restore`。

- `gateway.py:start_services()`：按注册顺序启动，每项失败 fail-open 并记录诊断（含 `CancelledError` 非宿主取消的情况）；被 `ModelInvocationService` 包装的服务走 `start_with_host(deps, app_config)` 绑定 invoker；
- **生命周期时序**：服务在 Gateway lifespan 启动阶段启动（`session_factory` 等已就绪），在关停时 `stop_services()` **逆序**、每项独立超时 `DEFAULT_STOP_TIMEOUT_SECONDS = 30s`；宿主取消才传播；
- 服务通过构造函数接收需要的注册期对象（如示例的 router 共享同一个 `ExampleService` 实例）；路由器在 `install()` 期间构建，运行时依赖在 `start()` 后用 `Depends(service.require_deps)` 取，未启动时返回 503。

### 5.5 路由贡献（routers）

`gateway.py:include_contributed_routers(app, extensions)`：

- 在 `create_app()` 末尾调用，路由都挂载在宿主 `AuthMiddleware` 之后，不能进入宿主保留或 auth-exempt 前缀；
- 检查每个路由与已存在路由（宿主或其他扩展）的方法/路径是否冲突（处理标准 convertor、路径形状、段覆盖等，拒绝"确定遮挡"），冲突的路由不挂载并记诊断；同时保持 `include_router` 中途失败的原子性（回滚已添加的 route）；
- 身份与授权通过 `deerflow_extension_api.auth`：`resolve_principal(request)`、`require_admin(request)`、`require_plugin_management(request, namespace, scope="read"|"write")`（异步用 `arequire_plugin_management`）；resolver 不存在/失败一律 fail-closed；
- `AgentRuns` 通过 `require_agent_runs(request)` 获取（宿主绑定认证 principal，不信任插件传入的 user_id）。

### 5.6 Full-stack 插件（`load_plugin_tools`、`/api/plugins`、前端）

- `registry.plugin(PluginContribution(...))` 的校验见 4.2；
- **模型工具**：`deerflow/tools/tools.py` 在 `get_available_tools()` 里调用 `build_plugin_tools(loaded, groups=groups)`，名字为 `ext_{namespace_slug}_{name}_{sha256[:12]}`；`plugin_settings()` 取 manifest 默认值（含 `enabled`），禁用时构建/调用都跳过（`ToolException("Plugin disabled by administrator.")`）；输入 schema 用 `Draft202012Validator` 校验、payload ≤256KiB、输出 ≤64KiB、超时 30s；`response_format="content_and_artifact"` 时返回 `PluginToolResult(content, artifact)`，artifact 键必须是字符串；调用 `handler(payload, ToolContext(principal, settings, thread_id, run_id, agent_runs))`；工具带 `tag_plugin_tool` 归属元数据；与宿主/其他工具重名走去重（plugin 之间重名直接抛错）；
- **后端动作**：`POST /api/plugins/{namespace}/actions/{name}`，宿主注入认证 principal（浏览器 session；模型/其他调用方 `interaction="other"`）；`ActionContext` 带 `agent_runs`、`settings`、`principal`；
- **浏览器模块 / 资产**：`BrowserModule(code)` 内联 ES module；`BrowserAssets(root, manifest)` 在注册时由 `load_browser_assets()` 读取清单（`schema_version: 1`，`entry` + `files` 列表，禁止符号链接/路径穿越/重复键，大小上限 `MAX_FILES`/`MAX_FILE_BYTES`/`MAX_PACKAGE_BYTES`），计算内容哈希作为 `revision`，`/api/plugins/{ns}/assets/{revision}/{path}` 按不可变缓存提供；`/api/plugins/modules/{module}/{sha256}.mjs` 提供内联模块；
- **浏览器只读配置**：`GET /api/plugins` 只暴露 `enabled` 与 `public_fields` 列出的非秘密字段；`SettingsField` 只是部署默认值，无在线覆盖 API；`deerflow-extension.json` 提供 `documentation` 供能力中心「扩展」tab 展示（`documentation.py` 校验 schema/id/locales/usage 等）；
- **前端**：`frontend/src/core/extensions/` 拉取 `/api/plugins`，加载模块，支持 `surfaces`（`page` slot，挂载到 `/workspace/extensions/{namespace}/{surface_id}`，可带 `navigation` 侧边栏入口）与 `conversationActions`；宿主提供 `callBackend`、`openConversation(threadId)` 等上下文能力；
- 注意：页面代码与 Python 后端同属受信任部署代码，Shadow DOM 只是样式隔离不是安全边界。

### 5.7 扩展管理器（ExtensionManager / CLI）

`extensions/manager.py` + `cli.py`，根目录 Makefile 包装（make 目标只暴露 `SOURCE` / `NAME`，不转发 `--yes` / `--required`）：

```text
# Makefile 包装（仓库根目录）
make extension-install  SOURCE=<package|git-url|dir>
make extension-upgrade  SOURCE=<...>
make extension-list
make extension-enable   NAME=<...>
make extension-disable  NAME=<...>
make extension-remove   NAME=<...>

# 直接调用 backend CLI（支持信任确认 --yes、失败中止启动 --required、--json）
cd backend && uv run deerflow extensions install <source> [--yes] [--required]
```

Makefile 目标内部走 `uv run --frozen --no-group extensions deerflow extensions ...`，**没有传入 `--yes`**，所以交互终端会提示 `Install this trusted source? [y/N]`（CI/非交互场景直接调用 backend CLI 加 `--yes`）。另外 manager 要求所选 `config.yaml` 已存在（首次需 `make config`），否则 `_read_plugins()` 抛 `FileNotFoundError`。

一次变更的事务对象：`backend/pyproject.toml`（`extensions` 依赖组）、`backend/uv.lock`、`config.yaml` 的 `plugins:` 块、受管源码快照（`backend/extensions/sources/<dist>/`）。持有 `.deer-flow/extension-manager.lock`，失败时 `_FileSnapshot` 恢复所有文件（含权限位）并重新 `uv sync`；遇到外部并发修改会停止并报告而不是覆盖。

来源限制：

- 发布包（PyPI 规格）/ Git URL / 本地目录；
- 本地目录按**快照**复制，拒绝符号链接/junction，拒绝只存在于操作者机器的 reference（lock 校验 `file://`/外部路径等不可重建来源）；生产镜像必须能从仓库重建；
- 安装时校验入口点存在且为 `deerflow.extensions` entry point（`_validate_entry_point`、`_discover_installed_entry_point`）；写入 `plugins:` 时保留其他字段并维护 `name`/`package`/`use`/`enabled`/`required`/`config`；**新安装时 manager 自动写入 `config: {}`，已有条目的 `config` 不会被覆盖**（`existing.setdefault("config", {})`）；
- `upgrade` = `install(replace=True)`，保留私有 config 和 enabled 状态；`disable` 只把 `enabled: false`，不卸载；
- 启动时 Gateway 只读取配置、不解析安装；
- 任何变更都需要重启 Gateway。

打包/文档检查工具：`scripts/check_extension.py`（检查包与 `deerflow-extension.json` 资源）、`scripts/sync_extension_documentation.py`（同步内置示例描述到前端）、`deerflow-extension.json` 的 schema。

---

## 六、宿主能力与授权边界

`host_access`（`extensions/host_access.py`，Pydantic `extra="forbid"` frozen）：

| 授权 | 字段 | 说明 |
| --- | --- | --- |
| 模型调用 | `model_invocation: {roles: {default: <model>, fast: <model>}, max_concurrency, timeout_seconds, max_input_chars, max_output_chars}` | 角色映射到已配置模型；安装级并发预算（`ModelInvocationBudget`：信号量 + admitted 上限 + retained worker 引用）；`HostModelInvoker.invoke()` 支持 `response_schema` 校验、超时、取消语义，错误归一化不泄露 provider 异常/凭证；`close()` 吊销句柄并取消调用者，但已启动的 provider 任务保留预算直到真正结束；模型调用能力随服务启动绑定、启动失败撤销、关停吊销 |
| 已完成 run 证据 | `evidence: {owners: [...]}` | 精确 owner id 列表（无通配符、去重、≤1000）；`HostCapabilities` 创建绑定 plugin_id 的 `HostCompletedRunEvidenceReader` |
| Skill 变更 | `skill_mutations: {owners, operations(4种), trigger_agents, target_skills, topology: "single_host_local"}` | 必须显式声明单机本地拓扑、owner 必须是 evidence owners 子集；仅 sqlite/postgres 支持；启动时初始化 `SkillMutationRuntime`、`MutationWorkers`、恢复/GC 与维护任务 |
| 归属绑定 | `bind_host_access(specs)` | 有授权时必须有唯一稳定 `name` 且同一 `use` 唯一；`plugin_id = sha256(json([name, use]))`；`host_access` 与扩展私有 `config` 分离，且不能用 `extensions_config.json` 编辑 |

其他授权/投影：

- `HostPolicySnapshot`（`project_host_policy`）：只投影 token budget 开关/上下限/告警阈值、单 run 最大子代理数，避免扩展绑定整个 `AppConfig`；
- `AgentRuns`（`docs/extension-agent-runs.md`）：`create_thread/start/get/wait/cancel/...`，使用 Gateway 正常准入/装配/取消；绑定认证请求状态，插件不能传 user_id；支持 `operation_id` 幂等、`configuration_revision`（进程内 HMAC 不泄露配置）、执行围栏 `ExecutionFence`；PAT/内部凭证不获得 retained run control；
- 事件/证据读取：`RunEvidenceReader`、`CompletedRunEvidenceReader`（只读、有游标/大小限制，引用不代表授权）；
- 认证辅助（`auth.py`）：fail-closed 的 `resolve_principal/require_admin/require_plugin_management`；
- `CompletedRunEvidenceReader`、`SkillMutationService` 等能力句柄通过 `ExtensionRuntimeDeps` 或 `registry.capability()` 提供，缺失时抛出 `HostCapabilityError` 子类（稳定 code + 可选 retry_after）；
- `provenance.py`：消息生产者标注键（`deerflow_content_kind` 等）是宿主拥有键，调用方输入会被剥离；
- `release.py`：`ReleasePolicyProvider` 让中间件自行声明影响行为的参数（`release_policy_parameters()`），用于 `AgentAssemblyDescriptor.fingerprint` 和跨版本一致性比较。

---

## 七、扩展管理与生命周期

### 7.1 启动时序（Gateway）

1. `create_app()` 构建 FastAPI app，安装中间件；
2. 读取 `get_app_config().plugins`（config 解析失败直接抛，只有 config.yaml 不存在时容忍）；`load_extensions(configured_plugins)`；`ExtensionLoadError` 直接抛出（required 失败中止启动）；其他异常记日志后继续空扩展；
3. `set_loaded_extensions(loaded)`、`app.state.extensions = loaded`、初始化 runtime diagnostics；
4. `include_contributed_routers(app, loaded)` 挂载路由并记录诊断；
5. 后续 lifespan 启动阶段：`HostCapabilities.start()`、`start_services(loaded, app_config, session_factory, ...)`；
6. 运行中：工具装配、中间件组合、各 notify 钩子按快照消费；
7. 关停：停止接收新观察 → drain 已提交观察 → `stop_services` 逆序（每项独立超时）→ `HostCapabilities.close()` → 清理等。

### 7.2 「需要重启」的所有场景

- 增删改 `config.yaml` 的 `plugins:` 条目（含 `enabled`、`config`、`required`、`host_access`）；
- 升级/安装/卸载扩展包（manager 修改 pyproject/uv.lock/源码快照）；
- 修改扩展的 `deerflow-extension.json`（启动时读取）、扩展服务配置；
- 对比：`extensions_config.json` 中的 MCP/skills 状态可以动态刷新（见 024/026）。

---

## 八、案例一：`deerflow-extension-example` 逐行走读

位置：`examples/deerflow-extension-example/`。定位：独立 Python 包，只依赖 `deerflow-extension-api>=0.2,<0.3` 和显式声明的 fastapi/langchain/langgraph；从不 import `deerflow.*` / `app.*`。演示 **5 种贡献**：middleware、task lifecycle、system-model observer、service、router。

### 8.1 包结构与入口点

```
deerflow-extension-example/
├── pyproject.toml                  # 依赖 + entry-points."deerflow.extensions"
├── README.md
├── deerflow_extension_example/
│   ├── __init__.py                 # @extension(api="0.2.0") install(registry, config)
│   ├── plugin.py                   # 五个贡献实现 + build_router
│   └── deerflow-extension.json     # 能力中心展示文档
└── tests/
    ├── test_entry_point.py         # 校验 distribution 的 entry point 与 __deerflow_api__
    ├── test_plugin.py              # 用测试替身 FakeRegistry/TestRegistry 测 install 接线
    └── test_tool_stats.py          # 中间件/task lifecycle 行为
```

`pyproject.toml`：

```toml
[project]
name = "deerflow-extension-example"
dependencies = [
    "deerflow-extension-api>=0.2,<0.3",
    "fastapi>=0.115.0,<1",
    "langchain>=1.3,<2",
    "langgraph>=1.2.9,<1.3",
]

[project.entry-points."deerflow.extensions"]
example = "deerflow_extension_example:install"
```

### 8.2 入口函数

```python
# deerflow_extension_example/__init__.py
from collections.abc import Mapping
from typing import Any
from deerflow_extension_api import ExtensionInstall, ExtensionRegistry, extension
from deerflow_extension_example.plugin import (
    ExampleMiddlewareContributor, ExampleService, ExampleSystemObserver,
    ExampleTaskLifecycle, build_router,
)

@extension(api="0.2.0", name="example")
def install(registry: ExtensionRegistry, config: Mapping[str, Any]) -> None:
    if config.get("enabled", True) is False:
        return
    service = ExampleService()
    registry.middlewares(ExampleMiddlewareContributor())
    registry.task_lifecycle(ExampleTaskLifecycle())
    registry.system_model_observer(ExampleSystemObserver())
    registry.service(service)
    registry.routers((build_router(service),))

_entry_point: ExtensionInstall = install
```

要点：

- 用 `@extension(api="0.2.0", name="example")` 打版本标记；宿主 0.2.16 检查通过（0.x 同 minor、宿主 >= 声明）；
- `config` 来自 `config.yaml` 的 `plugins[].config`；这里支持 `enabled: false` 提前返回；
- 同一个 `ExampleService` 实例同时注册为 service 并传给 router，使 HTTP 端点能依赖运行期 `ExtensionRuntimeDeps`；
- `install` 中任何一步抛异常都会触发宿主位置回滚，不会留下半注册状态。

### 8.3 贡献 1：Middleware（TOOL_VISIBLE 观察工具调用）

```python
class ExampleMiddleware(AgentMiddleware):
    @contextmanager
    def _observe(self, request: ToolCallRequest) -> Generator[None, None, None]:
        task_store = task_store_from_runtime(getattr(request, "runtime", None))
        task_stats = task_store.get(ExampleStats) if task_store is not None else None
        if task_stats is None:
            yield
            return
        task_stats.note_tool_call()
        started = monotonic_ns()
        outcome = "returned"
        try:
            yield
        except CancelledError:
            outcome = "cancelled"
            raise
        except BaseException:
            # Includes graph interrupts; observation must not consume control flow.
            outcome = "raised"
            raise
        finally:
            task_stats.note_tool_outcome(outcome, monotonic_ns() - started)

    def wrap_tool_call(self, request, handler):
        with self._observe(request):
            return handler(request)

    async def awrap_tool_call(self, request, handler):
        with self._observe(request):
            return await handler(request)

class ExampleMiddlewareContributor:
    def contribute_middlewares(self, app_store: ExtensionData, ctx: AgentBuildContext):
        return (MiddlewarePlacement(ExampleMiddleware(), Placement.TOOL_VISIBLE, AgentScope.BOTH),)
```

走读：

- 只从 `task_store_from_runtime(runtime)` 取任务级 store；无 task store 时直通（例如测试/非任务调用），不抛错；
- 同时实现 sync/async 两条 wrap 路径；`IsolatedMiddleware` 会镜像这些 hook；
- 放在 `TOOL_VISIBLE`：在截断/清洗/错误包装之外，统计的是模型最终看到的那一层；lead 与 subagent 都生效（`AgentScope.BOTH`）；
- 异常/取消原样抛出，只是 finally 里记账；`GraphBubbleUp` 属于 `BaseException` 会被记为 `raised` 并继续传播；
- `ExampleStats` 用锁保护，计数器会随 `task_store` 在任务结束时归还/合并。

### 8.4 贡献 2：Task lifecycle

```python
class ExampleTaskLifecycle:
    async def on_task_start(self, app_store, task_store, info: TaskInfo) -> None:
        task_store.set(ExampleStats())

    async def on_task_stop(self, app_store, task_store, info, outcome: TaskOutcome) -> None:
        task_stats = task_store.remove(ExampleStats)
        if task_stats is not None:
            _stats(app_store).absorb_task(task_stats, outcome)
```

- `on_task_start` 为每个任务创建独立统计；`on_task_stop` 消费 task stats 并合并进 `app_store`（app-store 的 `ExampleStats` 通过 `get_or_init` 懒创建）；
- 重复 stop 或无匹配 start 不会重复累加（第一次 remove 后已为空）；
- 如果宿主在工具调用还没结束时停了任务，只合并 stop 时的快照；统计只在进程内，重启清零。

### 8.5 贡献 3：System-model observer

```python
class ExampleSystemObserver:
    async def on_system_model_call(self, app_store, task_store, kind, request, result) -> None:
        _stats(app_store).note_system_call(kind, failed=result.error is not None)
```

观察宿主自有模型调用（标题生成、摘要、goal、memory），只计数成功/失败，不含模型输出内容。

### 8.6 贡献 4 + 5：Service + Router

```python
class ExampleService:
    def __init__(self) -> None:
        self._deps: ExtensionRuntimeDeps | None = None
    async def start(self, deps: ExtensionRuntimeDeps) -> None:
        self._deps = deps
    async def stop(self) -> None:
        self._deps = None
    async def require_deps(self) -> ExtensionRuntimeDeps:
        deps = self._deps
        if deps is None or deps.app_store is None:
            raise HTTPException(status_code=503, detail="extension-example is not running")
        return deps

def build_router(service: ExampleService) -> APIRouter:
    router = APIRouter(prefix="/api/extension-example", tags=["extension-example"])
    @router.get("/stats")
    async def read_stats(deps: ExtensionRuntimeDeps = Depends(service.require_deps)) -> dict[str, Any]:
        assert deps.app_store is not None
        return {
            "scope_id": deps.app_store.scope_id,
            "session_factory_available": deps.session_factory is not None,
            "host_policy": {"max_subagents_per_run": deps.policy.max_subagents_per_run},
            **_stats(deps.app_store).snapshot(),
        }
    return router
```

- 路由在 `install()` 里就声明好（路径拓扑稳定），运行期依赖通过 `start(deps)` 后注入；未启动/已停止返回 503；
- router 由 `include_contributed_routers` 挂载在 Gateway Auth 之后（登录用户可访问，扩展自己决定是否需要进一步授权）；
- 返回的 `deps` 是宿主窄投影：`app_store`、`policy`、`session_factory` 等，不含 `AppConfig`。

### 8.7 安装与运行

```bash
# 前提：config.yaml 已存在（首次 make config）。在仓库根目录执行，Windows 下用绝对路径：
make extension-install SOURCE="C:\path\to\deer-flow\examples\deerflow-extension-example"
# 交互终端会询问 "Install this trusted source? [y/N]"，输入 y；
# 或直接调用 CLI：cd backend && uv run deerflow extensions install "<绝对路径>" --yes
make extension-list
make dev   # 启动 Gateway；若 Gateway 已在运行，需手动重启
```

**整体流程是「安装 → 重启」两步，不需要手动编辑 `config.yaml`**：`ExtensionManager` 在安装时会自动把完整条目写进 `config.yaml`（且保留其它字段）：

```yaml
plugins:
  - name: example
    package: deerflow-extension-example
    use: deerflow_extension_example:install
    enabled: true
    required: false
    config: {}
```

示例扩展对 `config` 的约定是 `config.get("enabled", True)`，所以默认的 `config: {}` 即启用，无需再改；只有在你需要给扩展传私有配置时才手动编辑 `config` 字段，并在编辑后重启。安装动作本身也会完成：复制源码快照到 `backend/extensions/sources/...`、`uv add` 进 `backend/pyproject.toml` 的 `extensions` 组并更新 `backend/uv.lock`、`uv sync` 同步环境、写入并启用 `plugins:` 条目；**Manager 不负责重启 Gateway**（CLI 只打印 `Restart DeerFlow to load it.`）。

启动日志会看到 `Extensions loaded: 1/1 (deerflow_extension_example:install)`，访问 `GET /api/extension-example/stats` 查看统计。独立测试（不依赖宿主）：

```bash
cd examples/deerflow-extension-example
uv venv --python 3.12
uv pip install -e ../../backend/packages/extension-api
uv pip install -e ".[dev]"
uv run --no-project pytest -q
uv run --no-project ruff check .
uv run --no-project ruff format --check .
```

测试用 `deerflow_extension_api.testing.TestRegistry`（或自写 `FakeRegistry` 记录方法调用）验证 `install()` 接线；`test_entry_point.py` 校验已安装 distribution 的 `deerflow.extensions` entry point 与 `__deerflow_api__ == "0.2.0"`。

---

## 九、案例二：`deerflow-extension-bookmarks`（full-stack 插件）

位置：`examples/deerflow-extension-bookmarks/`。它展示一个完整功能如何封装在一个受信任扩展包中：**浏览器页面 + 对话动作 + 5 个后端动作 + 1 个只读模型工具 + SQLite 存储**，宿主不写任何书签专用代码。

### 9.1 入口与配置

```python
@extension(api="0.2.3", name="bookmarks")
def install(registry, config):
    enabled = config.get("enabled", False)
    if type(enabled) is not bool or not isinstance(config.get("storage_path"), str):
        raise ValueError("Configure boolean enabled and an absolute storage_path at deployment")
    store = Bookmarks(config["storage_path"])  # 校验绝对路径并建表
    search = store.handler("search")
    if registry.plugin(PluginContribution(
        namespace="community.bookmarks",
        title="会话书签 / Bookmarks",
        description="...",
        enabled=enabled,
        frontend=BrowserAssets("bookmarks.v1", Path(__file__).parent),
        backend=tuple(BackendAction(name, store.handler(name)) for name in ("save", "search", "get", "rename", "delete")),
        tools=(ModelTool(
            "search_bookmarks",
            "Search the current user's saved conversation bookmarks by literal text. ...",
            {"type": "object", "properties": {"query": {"type": "string", "maxLength": 200}}, "required": ["query"], "additionalProperties": False},
            search,
        ),),
    )) is not True:
        raise RuntimeError("This example requires the full-stack plugin host contract")
```

**安装步骤与 example 不同：bookmarks 需要私有配置，所以是「安装 → 编辑 config → 重启」三步**：

```bash
# 1) 安装（manager 写入带 config: {} 的完整条目）
make extension-install SOURCE="C:\path\to\deer-flow\examples\deerflow-extension-bookmarks"
# 或：cd backend && uv run deerflow extensions install "../examples/deerflow-extension-bookmarks" --yes
```

```yaml
# 2) 编辑 config.yaml 中该条目：补上 config（需要持久化可写目录；文件/目录须存在且可写）
plugins:
  - name: bookmarks
    package: deerflow-extension-bookmarks
    use: deerflow_extension_bookmarks:install
    enabled: true
    required: false
    config:
      enabled: true
      storage_path: /var/lib/deerflow/bookmarks.sqlite   # 必须是绝对路径
```

```bash
# 3) 重启 Gateway（如 make dev / docker compose restart gateway 等）
```

**为什么要手动改 `config`**：bookmarks 的 `install()` 第一行就校验 `config.enabled` 是 bool 且 `config.storage_path` 是字符串（还会校验是绝对路径并建 SQLite 表），而 manager 自动写入的初始 `config` 是 `{}`；若不补全就启动，Gateway 加载扩展时 `install()` 会抛 `ValueError`，该扩展加载失败（`required: false` 时记录诊断并跳过，页面/动作/工具都不可用）。另外 `upgrade`（`replace=True`）和 `enable/disable` 都会保留已有 `config`，所以写好一次即可复用。

- 双层开关：外层 `plugins[].enabled` 控制包是否加载；`config.enabled` 控制 `PluginContribution.enabled`（生成 `SettingsContribution` 的 `enabled` 默认值，浏览器可见、禁用时无导航入口/动作被拒/模型工具不装配）；
- `registry.plugin()` 返回 `False` 表示旧宿主不支持插件契约，这里显式抛错而不是静默忽略。

### 9.2 数据与授权边界

- `Bookmarks` 所有 SQL 都带 `owner = context.principal.user_id` 谓词；`handler(action)` 返回 async 函数，内部用 `asyncio.to_thread` 把阻塞 SQLite 操作移出事件循环；
- payload 字段白名单校验（`fields[action]` 精确匹配）、长度上限、容量 200/用户、答案 12000 字符、搜索最多 10 条截断到 1000；
- 模型工具 `search_bookmarks` 只接收 query（`additionalProperties: False`），不接收 user_id，使用宿主注入的 `ToolContext.principal` 决定数据范围；只读，不能保存/修改/删除；
- 后端动作通过 `POST /api/plugins/community.bookmarks/actions/{action}` 调用，宿主提供认证 principal 和公开设置；
- 这只是演示「单机本地 SQLite」，不是多节点存储契约，也不持有宿主配置覆盖。

### 9.3 前端资产与页面

- `ui_manifest.json`：

```json
{
  "schema_version": 1,
  "entry": "static/dist/index.mjs",
  "files": [
    "static/dist/index.mjs",
    "static/dist/chunks/bookmarks.mjs",
    "static/dist/styles.css",
    "static/dist/bookmark.svg"
  ]
}
```

- `load_browser_assets()` 在注册期读取并快照这些文件（大小/类型/路径校验，计算 revision 哈希），路由 `/api/plugins/community.bookmarks/assets/{revision}/{path}` 提供；
- 前端模块导出 `surfaces`（page slot，id `library`，`navigation: {label: "My bookmarks", labelZh: "我的书签", icon: "bookmark"}`）与 `conversationActions`（“Bookmarks → Save last answer”，使用宿主提供的可见答案清洗服务，排除隐藏消息/工具输出/推理）；
- 页面 URL 由宿主生成 `/workspace/extensions/community.bookmarks/library`，刷新可直达；页面通过宿主 `callBackend` 调五个动作、`openConversation(threadId)` 返回原会话（无权限/不存在时报错而不是回退到默认 agent）；
- `deerflow-extension.json` 提供能力中心展示文案（zh-CN / en-US，title/description/usage/docs_url）；能力中心对所有人只读，不提供在线配置写入。

### 9.4 模型工具装配

`build_plugin_tools()` 在 `get_available_tools()` 里把它变为 `ext_..._search_bookmarks_<hash>`；依赖 `plugin_settings()` 的 `enabled`；受 `groups` 过滤与宿主普通授权约束（限制在其它 tool group 的 agent 收不到它）；输入过多、输出过大、超时、格式不合法都走宿主标准工具错误路径。

---

## 十、开发扩展的步骤、测试与常见陷阱

### 10.1 推荐步骤

1. **开 Extension proposal issue**（仓库规则要求先在 `deer-flow` 示例外独立仓库开发）；
2. 建包：`deerflow-extension.json` + `pyproject.toml`（声明 `deerflow-extension-api>=0.2,<0.3` 及你实际 import 的框架依赖，如 fastapi/langchain；注册 `deerflow.extensions` entry point）；
3. 实现 `@extension(api="0.2.x", name="...")` 的 `install(registry, config)`；
4. 只 import `deerflow_extension_api`，不要 import `deerflow.*` / `app.*`；
5. 按需在 `install` 中调用 `registry.*` / `registry.capability(...)`；需要宿主能力时在运维配置里申请 `host_access`；
6. 用 `TestRegistry` 或自建 Fake 在宿主外写单测；打包检查 `python scripts/check_extension.py <path>`；
7. `make extension-install SOURCE=...`（或 backend CLI 加 `--yes`）安装——manager 会自动写入并启用 `plugins:` 条目、更新依赖与快照；若扩展需要私有配置（如 storage_path），再编辑该条目的 `config` 字段——最后**手动重启 Gateway** 验证（安装不会自动重启）。

### 10.2 编排与贡献选择速查

| 想做什么 | 用哪个注册方法 / 契约 |
| --- | --- |
| 观察或包装模型/工具调用 | `registry.middlewares(MiddlewareContributor)` + `MiddlewarePlacement`（注意 Placement 语义与 scope） |
| 统计任务开始/结束 | `registry.task_lifecycle`（`on_task_start/on_task_stop`） |
| 观察标题/摘要/goal/memory 等系统模型调用 | `registry.system_model_observer` |
| 记录 agent 装配结果/比较指纹 | `registry.agent_assembly_observer`（`AgentAssemblyDescriptor.fingerprint`） |
| 观察上下文压缩 | `registry.context_compaction_observer` |
| 提供只读知识库检索 | `registry.knowledge_provider(name, provider)`（实现 `RetrievalProvider` + `KnowledgeCapabilities`，异步方法） |
| 提供工作区消息搜索 | `registry.workspace_search(provider)`（唯一、async `search`） |
| 提供 run 事件存储后端 | `registry.capability(RunEventStoreRegistry)` 或 `registry.run_event_store` |
| 支持新的上传文档格式 | `registry.capability(DocumentConverterRegistry).document_converter(...)`（同步返回 Markdown） |
| 长生命周期后台资源 | `registry.service(service)`（`start(deps)`/`stop()`；注意 Gateway 启动/关停顺序） |
| 增加 HTTP API | `registry.routers((APIRouter(...),))`（注意路由冲突与 Auth 中间件；自己做授权） |
| 给 agent 加工具 | 通过 full-stack `PluginContribution.tools`（`ModelTool`），或用 MCP |
| 加前端页面/对话动作 | `registry.plugin(PluginContribution(frontend=BrowserModule/BrowserAssets, ...))` |
| 调用宿主模型（不持有凭证） | `host_access.model_invocation` + 服务 `deps.model_invoker`（或 `context` 拿到 `ModelInvoker`） |
| 创建/控制完整 Agent run | `context.agent_runs` / `require_agent_runs(request)` |
| 只读访问 run 证据 / skill 变更 | `host_access.evidence` / `host_access.skill_mutations` + `deps.completed_run_evidence` / `skill_mutations` |

### 10.3 常见陷阱

- ❌ 在扩展包中 `from deerflow...` 或硬依赖宿主内部模块 → 失去独立发版能力，宿主重构就坏（应只用 `deerflow_extension_api`）；
- ❌ 在 `install()` 里做耗时阻塞或启动前台线程/协程但不提供 `stop()` → 卸载/重启无法清理；长生命周期逻辑放 `ExtensionService`；
- ❌ 忘记同时在 `pyproject.toml` 声明 fastapi/langchain 等依赖（契约包故意无框架依赖）；
- ❌ 在 `contribute_middlewares()` 里抛异常或返回错误类型 → 只产生诊断、该扩展中间件被跳过，但语义位置降级（`used_primary=False`）可能改变观察结果；
- ❌ 把 `Placement` 当"固定第几层" → 宿主重排栈时会错位；只声明语义需求；
- ❌ 扩展中间件依赖 `app_store`/`task_store` 捕获引用 → 应每次回调取 `task_store_from_runtime` 或使用传入的 store；
- ❌ 在观测钩子里抛 `CancelledError` 或做不结束的 await → 会被记录/跳过或耗共享预算；观测要快、要 fail-open；
- ❌ 多个扩展注册同名 `knowledge_provider` / `run_event_store` / `document_converter` 后缀 / plugin namespace / browser module → 加载期抛错（回滚整个 install）；
- ❌ 在 `host_access` 下改名或复用相同 `use` 多次 → `bind_host_access` 要求唯一 stable `name` 和唯一入口点；
- ❌ 以为改 `plugins:` 或扩展 `config` 能热生效 → 必须重启（startup-only）；
- ❌ 以为 `PluginContribution.enabled` 能在文件外在线打开 → `plugin_settings()` 只取 manifest 默认值，无在线覆盖 API；
- ❌ 浏览器资产放符号链接、路径穿越、过大文件或不在 manifest 中 → 注册时直接拒绝；
- ❌ 在插件路由里把"已登录"当"有权限" → 必须用 `require_principal`/`require_admin`/`require_plugin_management` 做资源级授权；
- ❌ 用 `PluginContribution` 在 Gateway 里存"配置覆盖" → 它是部署设置 + 私有业务数据，不是宿主配置存储；
- ❌ 依赖 Python 代码热卸载 → 不支持；卸载/升级需重启进程。

---

## 十一、小结

- **理念**：契约与实现分离（独立 `deerflow-extension-api`）、扩展是受信任代码（`plugins:` 运维控制 + 启动加载）、只增不改的契约 + `__deerflow_api__` 版本标记、观测 fail-open / required fail-closed、执行隔离（`IsolatedMiddleware`）、归属与位置回滚、每 run 一份不可变快照、窄投影与显式 `host_access` 授权。
- **原理**：`config.yaml` `plugins:` → `load_extensions()` 解析 `use: module:install` → 校验版本 → `install(registry, config)` 注册 → `registry.build()` 生成 `LoadedExtensions`（app_store + 各类贡献 tuple）→ 运行时由中间件注入、通知钩子、路由/服务生命周期、工具装配等消费。
- **实现**：`extensions/` 的 loader/registry/injection/anchors/ordering/isolation/stack/notify/gateway/host_access/model_access/model_invocation/plugin_tools/browser_assets/documentation/manager/cli + Gateway 与前端集成；契约包 20 个模块覆盖中间件、插件、知识库、搜索、证据、模型调用、AgentRuns、auth、settings、testing 等。
- **案例**：`deerflow-extension-example` 用最小代码演示 5 种贡献（TOOL_VISIBLE 中间件 + 任务生命周期 + 系统模型观察 + 服务 + 路由）；`deerflow-extension-bookmarks` 用真实业务演示 full-stack 插件（SQLite 按用户数据隔离 + 5 后端动作 + 只读模型工具 + BrowserAssets 页面 + 对话动作）。
