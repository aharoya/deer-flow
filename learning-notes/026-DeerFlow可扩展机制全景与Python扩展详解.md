# 026 - DeerFlow 可扩展机制全景与 Python 扩展（plugins）详解

> 整理日期：2026-12-29。回答三个问题：(1) 仓库里到底有哪些可扩展机制，各自怎么挂载；(2) `plugins:` / `deerflow-extension-api` / `__deerflow_api__` / `ExtensionRegistry` /「代码即权限」分别是什么、在哪里；(3) 容易漏掉的同类扩展点补充。
>
> 相关笔记：024（community provider 汇总与 provider 概念）、025（设计理念与 Provider 模式 demo）、023（Computer Use 与浏览器自动化）。Python 扩展机制的完整深入版（设计理念/原理/实现/两个案例走读）见 [027](027-DeerFlow-Python扩展机制深度学习-design原理实现与案例.md)；扩展相关包/模块全景地图见 [028](028-扩展相关包与模块全景地图.md)。

---

## 一、可扩展机制全景

DeerFlow 里“可替换/可扩展”的东西不止一种形态。按**挂载位置**和**加载时机**可以分成下面这些：

| # | 机制 | 挂载位置 | 入口形状 | 加载/生效时机 | 权限与写入边界 |
| --- | --- | --- | --- | --- | --- |
| 1 | **Community Provider** | `config.yaml`：`tools[].use`、`sandbox.use`、`knowledge_search` 工具路径 | `module:Class`（SandboxProvider 子类）或 `module:@tool对象`（BaseTool） | 工具：下次装配热生效；沙箱：进程单例，需重启 | 运维 `config.yaml` 控制 |
| 2 | **核心配置型 Provider** | `config.yaml`：`models[].use`、`authorization.use`、`guardrails.provider.use`、`skills.use`、`memory.prescreen.use` / `signal_classification.use`、`safety_finish_reason.detectors[].use`、`memory.manager_class` 等 | `module:Class`，通过同一个 `resolve_variable` / `resolve_class` 解析 | 多数随 `get_app_config()` 重载或首次使用时解析 | 运维 `config.yaml` 控制 |
| 3 | **Python 扩展（extension / full-stack plugin）** | `config.yaml` 顶层 `plugins: [ {use: module:install, config, enabled, required, host_access, ...} ]` | 可调用 `install(registry, config)`，用 `@extension(api="...")` 标注版本 | Gateway 启动 `create_app()` 时 `load_extensions()` 一次 | 运维 `config.yaml` 控制，无在线写 API，改动需重启 |
| 4 | **MCP Server** | `extensions_config.json` 的 `mcpServers`（也支持 personal MCP / 用户 scope） | 配置数据（stdio command/args 或 http/sse URL + 认证） | 动态：API/能力中心可增删启停，重建工具缓存 | **API 可写**，但不是任意 Python 导入路径（只拉起进程或连 URL） |
| 5 | **Skills** | 文件系统 `skills/public`、`skills/custom`（`SKILL.md` + 资源），状态在 `extensions_config.json` 的 `skills` | 自然语言指令 + 脚本/资源，运行时由技能系统按需读取/投影到沙箱 | 动态启停，支持 slash 激活、延迟发现 | 文件与扩展状态 |
| 6 | **配置声明的 AgentMiddleware** | `extensions_config.json` 的 `middlewares`（字符串或 `ConfiguredMiddlewareSpec{class, kwargs, apply_to}`） | `module:ClassName`（必须为 AgentMiddleware 子类） | 每次 agent 装配时 `load_configured_extension_middlewares()` 加载 | 位于 `extensions_config.json` 文件中；该文件整体是 API 可写的（MCP/skills 有专用写接口会读-改-写并保留其它字段），但 `middlewares` 目前没有专门的写 API/UI，需手工编辑，且本质是代码导入路径，应按受信配置对待 |
| 7 | **自定义 Agent / Subagent** | Agent 目录下的 `config.yaml` / `memory` / `SOUL.md`；`config.yaml` 的 subagent 定义 | 配置数据 + prompt；字段有 `tool_groups`、`skills`、`mcp_plugins`、`knowledge_scope`、`allowed_subagents`、模型行为覆盖等 | API/Web 可动态创建编辑（`/api/agents`），下次装配生效 | API 可写，但只能引用已配置的工具/技能/MCP，不能引入新代码 |
| 8 | **全栈前端插件（full-stack plugin）** | Python extension 的 `registry.plugin(PluginContribution(...))`：`BrowserModule` / `BrowserAssets` + `BackendAction` + `ModelTool` | 扩展在 `install()` 中注册，宿主提供 `/api/plugins`、`/api/plugins/{ns}/actions/*`、页面挂载 `/workspace/extensions/{namespace}/{id}` | 随 `plugins:` 启动加载；前端页面与模型工具进入普通装配/授权链 | 受 `plugins:` 与 `deerflow-extension-api` 约束 |
| 9 | **能力中心目录与适配器** | 内置 `deerflow/capabilities/builtin.json`（`PluginManifest` 清单）+ Gateway `AdapterRegistry` | 5 个适配器：`mcp`、`business`、`lark`、`skills`、`computer_use` | Web 动态安装/启停 | 写 `extensions_config.json` 或触发安装动作，不写 `config.yaml` |
| 10 | **扩展贡献的各种可替换实现** | Python extension 通过 `ExtensionRegistry`（或 `registry.capability(...)` 能力句柄）注册 | `knowledge_provider`、`workspace_search`、`run_event_store`、`document_converter`（经 `DocumentConverterRegistry` 句柄）、`middlewares`、`task_lifecycle`、`system_model_observer`、`agent_assembly_observer`、`context_compaction_observer`、`service`、`routers`、`plugin` | 启动期注册，与进程同生命周期 | 见下文详解 |

> 前面几轮讨论主要集中在 #1（community provider）和 #4（MCP 动态管理）；本文重点是 #3 / #8 / #10，同时补上 #2、#5、#6、#7、#9 等容易漏掉的同类机制。

---

## 二、Python 扩展（plugins）机制详解

### 2.1 关键文件与概念定位

| 概念 | 在哪里 | 说明 |
| --- | --- | --- |
| `plugins:` 配置 | `config.yaml` 顶层；模型 `deerflow/config/app_config.py:250` (`plugins: list[ExtensionSpec]`) | 注意：harness 里没有叫 `plugins.py` 的模块，机制在 `deerflow/extensions/`；`AppConfig` 里还有一个 `extensions` 字段（对应 `extensions_config.json` 的 MCP/skills），名字相近但无关 |
| `ExtensionSpec` | `deerflow/extensions/loader.py:31` | `use`（`module:install`）、`config`、`enabled`、`required`、`name`、`package`、`host_access`、`table_prefix` |
| 加载器 | `deerflow/extensions/loader.py:161` `load_extensions(specs)` | 依次 `resolve_variable`、检查 API 版本、`install(registry, config)`、失败位置回滚 |
| 宿主调用点 | `app/gateway/app.py:1401` | Gateway 启动 `create_app()` 时读取 `get_app_config().plugins` 并加载；`plugins` 属于 `reload_boundary.py` 的 startup-only 字段 |
| 公开契约包 | `backend/packages/extension-api/`（import `deerflow_extension_api`） | 独立发布，`dependencies = []`，明确不 import `deerflow`；当前 `API_VERSION = "0.2.16"` |
| 版本标记 | `extension-api/deerflow_extension_api/contracts.py:351` 的 `@extension(api=..., name=...)` | 给 `install` 函数写 `__deerflow_api__` / `__deerflow_name__` 属性；可选，pip 版本依赖是主机制，它是错配时的启动诊断安全网 |
| 注册表 | 契约：`extension-api/.../contracts.py:279` `ExtensionRegistry` Protocol；实现：`deerflow/extensions/registry.py:85` | `ExtensionRegistry` 继承契约协议并提供真实收集、校验、来源归属、回滚与快照构建 |
| 管理器 | `deerflow/extensions/manager.py` + `cli.py` | `deerflow extensions install/upgrade/remove/enable/disable/list`，根目录有 `make extension-install / extension-upgrade / extension-list / extension-enable / extension-disable / extension-remove` |
| 扩展包入口点 | 扩展的 `pyproject.toml`：`[project.entry-points."deerflow.extensions"]` | 例：`example = "deerflow_extension_example:install"` |
| 扩展描述文档 | 扩展包内 `deerflow-extension.json` | 供能力中心「扩展」tab 展示的公开文案（必须有 id 与各 locale 的 title/description/usage），不证明已激活 |
| 诊断 | `GET /api/plugins/diagnostics`（管理员） | 返回扩展加载失败的脱敏摘要 |

### 2.2 加载流程（`load_extensions`）

```
config.yaml plugins:
  └─ ExtensionSpec(use="my_ext:install", config={...}, enabled/required/...)
        │
        ├─ resolve_variable(use)                # module:install，格式/依赖校验
        ├─ getattr(install, "__deerflow_api__") # 可选版本标记
        │     └─ _compatible(declared, API_VERSION) 不符 → 诊断并跳过（required 则中止启动）
        ├─ mark = registry.mark()
        ├─ with registry.attributed_to(use, model_access=scope):
        │      install(registry, _frozen_config(spec.config))
        │         └─ 抛异常 → registry.rollback_to(mark)（位置回滚，可保留同 Use 的其他实例）
        ├─ loaded_sources.append(use)
        └─ 读取 deerflow-extension.json 文档（可选）
最后 registry.build() → LoadedExtensions 快照
```

关键规则：

- **fail-open / fail-closed**：可选扩展失败只记录诊断并跳过，Gateway 照常启动；`required: true` 的扩展失败会抛 `ExtensionLoadError` 中止启动。
- **配置只读视角**：传给 `install()` 的是 `spec.config` 的浅拷贝 `_frozen_config()`；扩展拿不到 `host_access` 和其他扩展的配置。
- **一次 run 一个扩展快照**：运行时通过 `get_loaded_extensions()` / `resolve_run_extensions(context)` 取同一代快照，避免一次 run 里混用两个版本。
- **加载顺序即配置顺序**：中间件链对顺序敏感，`plugins:` 列表顺序是显式的。

### 2.3 扩展能通过 `ExtensionRegistry` 注册什么

契约侧（`extension-api/contracts.py`）的 `ExtensionRegistry` 每个方法都有默认实现（旧宿主返回 `False` 或 `None`，保持向后兼容）；宿主侧 `deerflow/extensions/registry.py` 的实现如下：

| 注册方法 | 用途 | 宿主消费位置/说明 |
| --- | --- | --- |
| `middlewares(contributor)` | 贡献 AgentMiddleware（`MiddlewareContributor.contribute_middlewares(...)`） | 按语义位置由 `extensions/ordering.py` 组合进 lead/subagent 链；`IsolatedMiddleware` 隔离扩展失败 |
| `task_lifecycle(contributor)` | 任务生命周期钩子（`on_task_start` / `on_task_stop`） | run/subagent 任务事件 |
| `system_model_observer(observer)` | 观察系统级模型调用（摘要、标题等） | `notify_system_model_call` |
| `agent_assembly_observer(observer)` | 观察 agent 装配结果（模型、工具、中间件、策略） | `AgentAssemblyDescriptor` |
| `context_compaction_observer(observer)` | 观察上下文压缩事件 | 压缩中间件回调 |
| `knowledge_provider(name, provider)` | 注册只读知识检索 provider（`RetrievalProvider`） | 校验名称/保留名/重复，`validate_provider` 检查 `KnowledgeCapabilities` 与 async 方法；配套通用工具 `deerflow.knowledge.tools:knowledge_search_tool` + 工具条目里的 `provider: <name>` |
| `workspace_search(provider)` | 注册唯一的工作区消息搜索实现（要求异步 `search`） | 后端 `GET` 等接口使用 |
| `run_event_store(name, factory)` | 注册命名 run-event 存储后端，`run_events.backend: <name>` 选择 | 禁止内置保留名/重名 |
| `plugin(contribution)` | 注册 full-stack plugin（`PluginContribution`：浏览器模块/资产、`BackendAction`、`ModelTool`） | 见 2.5 |
| `service(service)` | 注册带 `start()`/`stop()` 生命周期或 `runtime_deps` 的服务 | Gateway lifespan 启停、`HostCapabilities` 授权 |
| `routers(routers)` | 注册 FastAPI Router | 由 `include_contributed_routers` 挂到 Gateway（`/api/extensions/` 等受控前缀） |
| 通过 `registry.capability(Type)` 按能力查找的接口 | `RunEventStoreRegistry`、`DocumentConverterRegistry`（`document_converter(name, suffixes, convert)` 注册上传文档转换器） | 旧宿主不支持时返回 `None`，用 `require_capability()` 可给出 `CAPABILITY_UNAVAILABLE` 诊断 |

其他契约（`extension-api/capabilities.py`）：`CapabilityLookup.capability`、`RunEventStoreRegistry.run_event_store`、`DocumentConverterRegistry.document_converter`；扩展可先 `lookup_capability()` 探测宿主能力，再用 `require_capability()` 强制要求。

### 2.4 宿主能力授权（`host_access`）与安全边界

《`deerflow/extensions/AGENTS.md`》的 Trust model 写得很直白：

- **扩展代码以 Gateway 权限运行，是受信任代码，不是沙箱。**
- `plugins:` 只在启动时读取，没有任何在线写 API；能通过 Gateway API 编辑的东西都在别处（`extensions_config.json`）。
- 源码检查（快照过滤凭证文件/Git 元数据等）防的是误操作，不是恶意来源。
- `required: true` 才中止启动；否则 fail-open + 诊断。
- 不支持的注册返回 `False`，避免旧宿主静默忽略导致缺功能。

需要对扩展开放的宿主能力通过 `config.yaml` 的 `host_access` 显式授予（与扩展私有 `config` 分离，且不能通过 `extensions_config.json` 编辑）：

- `host_access.model_invocation`：按角色（如 `default`、`fast`）映射到 `models:` 中已配置的模型，带 `max_concurrency` / `timeout_seconds` / `max_input_chars` / `max_output_chars`；`ExtensionRuntimeDeps.model_invoker` 给服务提供非流式文本调用，扩展不需要模型凭证或 LangChain 依赖。每次安装拥有自己的授权与并发预算，启动时绑定、失败撤销、关停时吊销（见 `backend/docs/extension-model-invocation.md`）。
- `host_access` 还控制其他宿主能力授予（如 run evidence、插件管理权限等，由 `extensions/host_access.py` 校验；`host_access` 需要显式稳定的 `name`）。
- 扩展如需 HTTP 路由，**必须自己做调用者与资源授权**；`AgentRuns` 句柄由 Gateway 绑定 principal 并限制权限，不直接给出全局 `RunManager`。

### 2.5 Full-stack 插件（`PluginContribution`）与前端扩展

扩展在 `install()` 中 `registry.plugin(PluginContribution(...))`（规格见 `docs/full-stack-plugins.md`、`extension-api/plugins.py`）：

- `BrowserModule(module, code, public_fields=())`：自包含 ES module，≤512KiB，可导出 `surfaces`（页面）与 `conversationActions`（对话动作），`apiVersion: 1`；
- `BrowserAssets(module, root, manifest="ui_manifest.json", public_fields=())`：从扩展包读取带版本资源清单；
- `BackendAction(name, handler)`：异步处理器，接收 JSON + `ActionContext(principal, settings)`；`interaction` 关键字区分 session/other；
- `ModelTool(name, description, input_schema, handler, group="extensions")`：异步模型工具，进入普通工具装配与授权链，名字带 namespace 哈希防冲突，输入 ≤256KiB、输出 ≤64KiB、超时 30s；可选 `response_format="content_and_artifact"` 返回 `PluginToolResult`；
- `SettingsField`：部署期配置字段，无在线覆盖存储/写 API；浏览器只看到 `enabled` 和显式公开字段。

宿主暴露的接口（`app/gateway/routers/plugins.py`，前缀 `/api/plugins`）：

- `GET /api/plugins`：已部署插件描述、公开配置、动作列表、模型工具名、文档；
- `GET /api/plugins/modules/{module}/{sha256}.mjs`、`/api/plugins/{ns}/assets/{rev}/{path}`：按内容哈希提供的浏览器代码/资源；
- `POST /api/plugins/{ns}/actions/{name}`：调用后端动作（校验认证与 viewer header，避免账号切换后旧视图调用）。

前端侧（`frontend/src/core/extensions/`、`components/workspace/capabilities/`）：

- 能力中心「扩展」tab 只读展示已加载扩展与说明文档；扩展可贡献独立工作区页面 `/workspace/extensions/{namespace}/{id}`、侧边栏入口、对话动作；
- 扩展目录/市场：`NEXT_PUBLIC_EXTENSION_REGISTRY_URL` 拉取 registry 列表；`frontend/src/core/extensions/catalog.ts` 里还有本地 catalog 与已迁移示例映射；`deerflow-extension.json` 提供安装前展示文案；
- 浏览器端不能传文件路径、导入字符串或任意远端 URL；模块与资源由宿主服务并按哈希缓存。

### 2.6 扩展管理器（安装、升级、启停、卸载）

- 入口：`deerflow extensions {install,upgrade,remove,enable,disable,list}`（`deerflow/extensions/cli.py`），根目录对应 `make extension-install/upgrade/remove/enable/disable/list`。
- `ExtensionManager`（`extensions/manager.py`）在一个事务里同时修改四样东西：`pyproject.toml`、`uv.lock`、由它管理的 `config.yaml` `plugins:` 块、源码快照（放在 `backend/extensions/sources/`，本地目录按快照安装而非可编辑链接）；持有 `.deer-flow/extension-manager.lock`；任一步失败会恢复全部（含权限位）并重新同步环境。
- 只能从可重建来源安装（发布包 / Git URL 等），拒绝只存在于操作者机器的本地 wheel / `file://` / 外部路径（生产镜像必须能从仓库重建）；并审计 lock 文件中的此类引用。
- 只有 manager 会为扩展更新 `backend/uv.lock`；生产容器启动时不解析/安装扩展。
- 每次变更后**都需要重启 Gateway**（插件只在启动时加载）。
- 描述文件 `deerflow-extension.json`：`id`、`category`（orchestration/knowledge/workspace/governance/examples）、`icon`、`locales.*.title/description/usage` 等；`scripts/check_extension.py` 可用于检查扩展包；`scripts/sync_extension_documentation.py` 同步内置示例的前端快照。

---

## 三、容易漏掉的同类扩展点补充

1. **核心配置型 Provider（同一个 `use:` 家族）**——不只是 community：`models[].use`（模型类）、`authorization.use`（`AuthorizationProvider`）、`guardrails.provider.use`（护栏 provider）、`skills.use`（`SkillStorage`，默认 `LocalSkillStorage`）、`memory.prescreen.use` / `memory.signal_classification.use`（记忆预筛/信号分类 provider）、`memory.manager_class`（记忆后端，支持 `backends/<name>` 注册名或类路径）、`safety_finish_reason.detectors[].use`（安全终止检测器）。它们都走 `deerflow.reflection.resolve_variable/resolve_class`，契约先行、失败给可操作提示，属于同一设计模式。
2. **固定枚举的后端选择器（不是 `use:` 模块路径）**：如 `database.backend`（memory/sqlite/postgres）、`agent_storage.backend`（file/db）、`checkpointer`、`run_events.backend`（内置或 extension 注册名）、`computer_use.backend`（remote_cua/local_cua_driver）、`sandbox.ownership`（memory/redis）、`stream_bridge` 等。它们通过字面量/名称选择内置或扩展注册实现，很多属于 `reload_boundary.py` 的 startup-only 字段。
3. **配置声明的中间件**：`extensions_config.json` 的 `middlewares`（`deerflow/agents/middlewares/configured_extensions.py`）允许用 `class: module:ClassName` + `kwargs` + `apply_to`（both/lead/subagent）声明 AgentMiddleware，每次 agent 装配时 `resolve_class(..., AgentMiddleware)` 加载并实例化；属于代码导入路径，虽然存在 `extensions_config.json` 结构中，部署时也要按受信配置看待。
4. **MCP 的细分能力**（容易只记得“MCP 开关”）：`McpServerConfig` 支持 `enabled`、`tools` 单工具覆盖、`routing`（prefer/off 软路由与关键词）、`tool_name_prefix`、`tool_call_timeout`、`session_init_timeout`、`oauth`（client_credentials/refresh_token）、`agent_auth`（管理员授予的 agent 身份）、`user_oauth`（浏览器 OAuth）、`user_auth`（用户作用域凭证注入，按 header 或 stdio 环境变量）、`headers_from_context`（请求级头注入）、`task_toolsets`（durable MCP task 的 submit/status/cancel 工具映射）等；还有 personal MCP（用户自己的连接）与 `/api/mcp/cache/reset` 缓存代际机制。
5. **Skills 子系统**：`skills/public`（仓库提交）、`skills/custom`（本地、gitignored）、用户级技能存储；`SKILL.md` frontmatter 校验、延迟发现/斜杠激活、沙箱子代理隔离投影、`required-secrets`、安装/校验/历史回滚/安全扫描（`skills/skillscan`）、`skill_manage` 工具与 `skill-evolution` 扩展、`extensions_config.json` 的 `skills` 启停状态。它和 extension/community provider 是不同层面的扩展：instruction 层而非代码契约层。
6. **自定义 Agent 与 Subagent**：`/api/agents` 的 CRUD + 导入导出（`deerflow.agent.package`）、Agent 目录下 `config.yaml`（`tool_groups`、`skills`、`mcp_plugins`、`knowledge_scope`、`allowed_subagents`、模型行为字段、`model_bindings` 等）和 `SOUL.md`、`memory` 数据；subagent 既有内置（`task`/`batch_task`）也有配置定义与自定义。它们只做选择/约束，不引入新的 Python 代码。
7. **能力中心目录不是扩展注册表**：`deerflow/capabilities/builtin.json` 的 `PluginManifest` 是安装前展示的元数据（`kind: mcp|cli|native`，`adapter` 指向 5 个适配器），不会执行代码；真正安装时由 `AdapterRegistry` 分发到 MCP/business/Lark/skills/computer_use 适配器，写入 `extensions_config.json` 或触发安装动作。
8. **宿主侧扩展基础设施**（不是“可扩展点”，但和扩展能力配套）：`extensions/ordering.py`（中间件排序约束与最终组合校验）、`extensions/isolation.py`（`IsolatedMiddleware` 隔离扩展失败）、`extensions/host_access.py`、`extensions/model_access.py`、`extensions/run_evidence.py`、`extensions/policy.py`（`project_host_policy` 对扩展只暴露 `HostPolicySnapshot` 窄投影而不是完整 `AppConfig`）、`extensions/notify.py`（系统观察通知与关停时序）、`extensions/documentation.py`（读取 `deerflow-extension.json`）、`extensions/browser_assets.py`、`extensions/plugin_tools.py`。
9. **扩展开发辅助**：`deerflow_extension_api.testing.TestRegistry`（宿主外单测）、`backend/scripts/check_extension.py`（打包检查）、`examples/README.md`（扩展提交流程：先开 Extension proposal issue，在独立仓库开发）、`backend/docs/full-stack-plugins.md`、`extension-agent-runs.md`、`extension-model-invocation.md`、`examples/deerflow-extension-example/` 和 `examples/deerflow-extension-bookmarks/` 两个内置示例。

---

## 四、最小 Python 扩展示例

参考 `examples/deerflow-extension-example/`：

```python
# deerflow_extension_example/__init__.py
from collections.abc import Mapping
from typing import Any

from deerflow_extension_api import ExtensionInstall, ExtensionRegistry, extension

@extension(api="0.2.0", name="example")
def install(registry: ExtensionRegistry, config: Mapping[str, Any]) -> None:
    if config.get("enabled", True) is False:
        return
    registry.middlewares(ExampleMiddlewareContributor())
    registry.task_lifecycle(ExampleTaskLifecycle())
    registry.system_model_observer(ExampleSystemObserver())
    registry.service(ExampleService())
    registry.routers((build_router(service),))
```

打包（`pyproject.toml`）：

```toml
[project]
name = "deerflow-extension-example"
dependencies = ["deerflow-extension-api>=0.2,<0.3", "fastapi>=0.115.0,<1", "langchain>=1.3,<2", "langgraph>=1.2.9,<1.3"]

[project.entry-points."deerflow.extensions"]
example = "deerflow_extension_example:install"
```

在 `config.yaml` 中启用（通常由 `make extension-install SOURCE=...` 自动维护）：

```yaml
plugins:
  - name: example
    use: deerflow_extension_example:install
    enabled: true
    config:
      some_option: value
```

> 扩展包首次安装后需要重启 Gateway；`required: true` 时若加载失败 Gateway 会拒绝启动，用于“缺了它行为就变了”的部署。

---

## 五、一页对照：几种“扩展”到底怎么选

| 需求 | 选哪种机制 | 挂载/配置 |
| --- | --- | --- |
| 新增某个搜索/抓取/沙箱/知识库后端，随 DeerFlow 代码交付 | Community Provider（`community/`） | `config.yaml` `tools[].use` / `sandbox.use` |
| 新增第三方知识库检索，独立仓库维护 | Python extension 注册 `knowledge_provider` | `plugins:` + `deerflow.knowledge.tools:knowledge_search_tool` + 工具条目 `provider: <name>` |
| 让 agent 能调用外部系统的工具（HTTP/stdio） | MCP server | 能力中心/`extensions_config.json` 的 `mcpServers` |
| 给模型在 Windows 桌面/浏览器外部操作能力 | `computer_use` / `browser_automation`（community provider） | `config.yaml`（`computer_use.*`、`tools:`） |
| 增加中间件、生命周期观察、Gateway 路由或后端服务 | Python extension（`registry.middlewares` / `service` / `routers` 等） | `plugins:` |
| 增加工作区页面、对话动作、前端 UI | Full-stack plugin（`registry.plugin` + `BrowserModule`/`BrowserAssets`） | `plugins:`；前端自动挂到 `/workspace/extensions/...` |
| 教 agent 一套操作流程/领域知识 | Skill（`SKILL.md`） | `skills/public` 或 `skills/custom`，状态在 `extensions_config.json` |
| 按用户/助手裁剪工具与知识范围 | 自定义 Agent 配置 | `/api/agents` / `tool_groups` / `knowledge_scope` 等 |
| 上传格式支持 | Python extension 注册 `document_converter`（通过 `registry.capability(DocumentConverterRegistry)`） | `plugins:` |
| 自定义 run 事件存储 / 工作区搜索 | Python extension 注册 `run_event_store` / `workspace_search` | `plugins:` + 对应配置选择 |

---

## 六、小结

- DeerFlow 的扩展体系是分层的：**provider 家族（`use:` 类路径）解决“具体实现可替换”，Python extension（`plugins:` + `deerflow-extension-api` + `ExtensionRegistry`）解决“新贡献接入宿主”，MCP/skills/custom agent 解决“数据和指令层扩展”，能力中心解决“已定义能力的动态启停”**。
- 其中只有 `plugins:` / `config.yaml` 能加载任意 Python 代码（代码即权限），所以它们只归运维在启动期控制；API 可写的 `extensions_config.json` 只承载 MCP、skills 状态等数据（以及结构上存在但需按受信配置对待的 `middlewares`）。
- 写扩展时的固定套路：继承/实现扩展契约（通过 `deerflow_extension-api` 导入，不依赖 harness 内部）→ 用 `@extension(api=...)` 标注兼容版本 → 在 `install(registry, config)` 里通过 `ExtensionRegistry` 注册贡献 → 通过 `host_access` 显式申请宿主能力 → 用 `TestRegistry` 写离线测试 → `make extension-install` 安装并重启 Gateway。
