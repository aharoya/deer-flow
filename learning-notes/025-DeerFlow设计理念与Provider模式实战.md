# 025 - DeerFlow 设计理念与 Provider 模式实战（含可运行 Demo）

> 整理日期：2026-12-29。上半部分总结 DeerFlow 的设计理念（以 `AGENTS.md`、`docs/ARCHITECTURE.md`、`backend/docs/` 和各模块源码为依据）；下半部分用 `learning-notes/demos/provider-pattern-demo/` 里的标准库 demo 演示「数据模型 → Protocol/ABC → 能力声明 → `use:` 挂载 → 校验/脱敏 → 离线边界测试」这一固定模式。

---

## 一、DeerFlow 的设计理念

一句话：**DeerFlow 是一个 super-agent harness，核心理念是「契约先行、能力可插拔、边界清晰、默认安全、运行可验证」。**

### 1. 契约先行（Contract-first）

DeerFlow 不先写某个具体 provider，而是先定义稳定的"槽位"：

- **数据模型 + Protocol/ABC**：知识检索先有 `RetrievalResult` / `RetrievalHit` / `KnowledgeCapabilities` / `RetrievalProvider` Protocol（`deerflow/knowledge/contract.py`），才有 ragflow、lightrag 或第三方扩展实现；沙箱先有 `SandboxProvider` / `Sandbox`（`deerflow/sandbox/`），才有 aio、boxlite、e2b 等实现；Computer Use 先有 `ComputerBackend`（`deerflow/computer/backend.py`），才有 cua 的 local / remote 两个后端。
- **能力声明而非隐式假设**：provider 声明 `KnowledgeCapabilities`（支持 search / catalog / dataset_filter 等哪些操作），系统按能力求交集、做 scope 准入、绝不静默降级；沙箱有 SDK-free 的 `catalog.py` 声明 `supports_isolated_bash`、`supports_prewarm` 等能力，避免为了查询能力把第三方 SDK 拉进事件循环。
- **统一挂载方式**：所有替换点都通过 `config.yaml` 的 `use: module:Symbol` 全路径，`resolve_variable` / `resolve_class` 做导入与类型校验；工具型 provider 暴露固定工具名（`web_search`、`web_fetch` 等）。
- **结果先校验再使用**：provider 返回值必须经过 `model_validate` / 规范化才能进入模型可见内容；搜索/抓取响应先验容器结构再规范化，绝不把原始 payload 直接当 fallback。
- **扩展契约带版本**：第三方扩展依赖独立的 `deerflow-extension-api`，用 `__deerflow_api__` 声明兼容版本。（`plugins:` / `ExtensionRegistry` / `deerflow-extension-api` / `host_access` 等 Python 扩展机制的完整拆解见 [026](026-DeerFlow可扩展机制全景与Python扩展详解.md)。）

### 2. 扩展优先，核心保持精简

`AGENTS.md` 明确要求：加功能前先判断能否作为 packaged extension；核心只保留 bug 修复、agent loop、memory、context compaction、authentication。由此分出：

- **核心层**：`deerflow/computer`（会话、租约、middleware、策略），而不是直接写死 cua；
- **社区 provider**：`community/aio_sandbox`、`boxlite`、`cua`、`ragflow` 等，按需启用；
- **第三方扩展**：通过 `plugins:` + `deerflow-extension-api` + `ExtensionRegistry` 注册；
- **代码即权限**：`plugins:` 只留在运维控制的 `config.yaml`，不进 API 可写的 `extensions_config.json`。

### 3. 分层与单向依赖

- `harness`（`deerflow.*`）是可独立发布的 agent 框架，不能 import `app.*`，由 `test_harness_boundary.py` 在 CI 强制；
- `app`（Gateway、IM channels）依赖 harness；
- `deerflow-extension-api` 是 host 无关的扩展契约；
- 配置分成运维的 `config.yaml` 与 API 可写的 `extensions_config.json`，`config/reload_boundary.py` 显式标注哪些字段必须重启（startup-only）；
- 规则写在最近的 `AGENTS.md` 里，强调"陷阱和原因写在代码旁边"（`make check-agent-guidance` 限制篇幅）。

### 4. 明确的信任边界与 fail-closed

- 浏览器页面文本、Computer Use 观察到的屏幕/无障碍树、用户文档都视为 untrusted；观察只存进程内会话，不写 `ToolMessage` / `ThreadState`，只在模型调用时临时注入；
- 结果 URL 统一走 `url_safety` 筛查；不返回 raw payload 绕过检查；
- 密钥不进日志、参数、审批卡片和 checkpoint；统一 `provider_credentials.resolve_api_key` + 脱敏；
- 高风险操作走 HITL 审批；CUA 有同意租约、控制器仲裁、epoch 失效、本地驱动拒绝策略；
- **fail-closed**：未确认释放不算已释放、坏配置和未知 scope 拒绝或告警、错误文本只说类型不泄露值。

### 5. 显式生命周期与可恢复性

- Run 有所有权、lease、terminal 事件，多实例有所有权租约和孤儿恢复；
- 沙箱有预热池、跨 Gateway 所有权租约、隔离区、实例恢复、优雅关停；
- 扩展/MCP 配置变更是原子写 + 生命周期账本 + 缓存重建；
- 热重载边界显式登记，不靠猜。

### 6. 可测试、可诊断、可演进

- CI 强制的离线测试、blocking-IO 专项测试、harness 边界测试、契约测试；
- 日志/诊断只报类型或结构，不泄露查询、URL、凭证；
- 保留 legacy 路径并给出迁移过渡告警，新能力走 extension 路径，不破坏已有部署。

---

## 二、契约全景汇总

在 DeerFlow 里，“契约”不只是某个 Protocol：凡是**两个组件之间的稳定边界**——数据形状、行为不变量、失败语义、版本规则、权限归属——只要被代码、测试或 CI 强制约束，就算契约。按维度汇总如下。

### 2.1 Provider 契约（可替换能力）

| 契约 | 载体 | 设计原理 |
| --- | --- | --- |
| 知识检索 | `RetrievalResult` / `RetrievalHit` / `KnowledgeSource` / `KnowledgeCapabilities` / `RetrievalProvider`（`deerflow/knowledge/contract.py`） | 能力显式声明（search / catalog / documents / dataset_filter / document_filter），宿主按能力求交集、做 scope 准入、不允许静默降级；provider 负责连接/鉴权/映射，宿主负责格式化、预算、引用与投影 |
| 沙箱 | `SandboxProvider`（ABC）+ `Sandbox` + 能力标志（`supports_isolated_bash`、`supports_agent_skill_isolation` 等） | 把执行隔离抽象成可替换后端；`acquire/get/release` 生命周期、租约与预热池归宿主编排；能力声明必须显式，未声明按 fail-closed 处理 |
| Computer Use | `ComputerBackend`（ABC：`open/close/observe/act/capture_frame/dispatch_human_input`）+ `ComputerSession` 租约/仲裁 | 核心管会话、HITL、观察不落盘，后端只管具体桌面；后端可替换（`remote_cua` / `local_cua_driver`） |
| 工具型 provider | `ToolConfig{name, group, use}` + 固定工具名（`web_search` / `web_fetch` / `image_search`） | 模型只依赖稳定工具名，不感知供应商；`use: module:Symbol` 配置挂载；结果在边界统一校验、URL 筛查、脱敏 |
| 其他核心 provider | `models[].use`、`authorization.use`、`guardrails.provider.use`、`skills.use`、`memory.prescreen.use`、`memory.signal_classification.use`、`manager_class`、`safety_finish_reason.detectors[].use` | 共用 `resolve_variable/resolve_class` 的惰性解析和类型校验；配置驱动可替换实现 |

**共同原理**：固定槽位 + 惰性导入 + 契约校验（`isinstance`/`issubclass`/能力声明）+ 单一共享工具（如 `url_safety`）+ 边界离线测试；新增实现不改核心调用方。

### 2.2 Python 扩展契约（插件 / full-stack）

载体是独立包 `deerflow-extension-api`：

- `ExtensionRegistry` Protocol（注册方法带默认实现，旧宿主返回 `False`/`None`）；
- `install(registry, config)` 入口与 `@extension(api=...)` 版本标记（`__deerflow_api__`，宿主 `API_VERSION` 当前 `0.2.16`）；
- `MiddlewareContributor` + `Placement`（语义位置）+ `AgentScope`；
- `TaskLifecycleContributor`、观察者 Protocol（system model / agent assembly / compaction）；
- `PluginContribution`（`BrowserModule` / `BrowserAssets`、`BackendAction`、`ModelTool`、`SettingsContribution`，插件契约 `api_version == 1`）；
- `CapabilityLookup` / `RunEventStoreRegistry` / `DocumentConverterRegistry`；
- `host_access` 显式授权、`AgentRuns`、`ModelInvoker`、`RunEvidenceReader`、`SkillMutationService`；
- `TestRegistry` 测试替身。

**设计原理**：契约包不依赖宿主与任何框架，扩展可独立发版；新增能力只加方法/字段并给默认值（只增不改）；插件是受信任代码所以 `plugins:` 只由运维在 `config.yaml` 启动时加载；观测失败 fail-open、`required` fail-closed；宿主只向扩展暴露窄投影（`HostPolicySnapshot`、`ExtensionData`、`ExtensionRuntimeDeps`），高权限能力必须显式授权。详见 [026](026-DeerFlow可扩展机制全景与Python扩展详解.md)、[027](027-DeerFlow-Python扩展机制深度学习-design原理实现与案例.md)、[028](028-扩展相关包与模块全景地图.md)。

### 2.3 运行时 / Agent 状态契约

- `ThreadState` 扩展 `AgentState`（`sandbox`、`artifacts`、`thread_data`、`title`、`todos`、`viewed_images`）；
- 中间件链的**排序不变量**（`extensions/ordering.py` 的 `core_ordering_constraints`）：例如 `ToolReceipt` 必须在 `ToolErrorHandling` 外层，`RunInputReplan` 必须在若干 after_model 之外；
- Run 生命周期与状态机、run 所有权/租约、`run.terminal`/`run.end`、`RunJournal`/`RunEventStore`、checkpoint 保留契约（`backend/docs/checkpoint-retention-contract.md`）；
- SSE 流协议（事件类型、gap/重连、子代理命名空间）、`RUN_INTERACTION_POLICY`（HITL 审批交互）、`thread_origin` / `thread_goal` / `subagent_status` 等 JSON 契约（`contracts/*.json`）；
- Agent 装配描述 `AgentAssemblyDescriptor` + `fingerprint`（记录真正影响行为的模型/工具/中间件顺序/策略，决定“是否同一个 agent”）。

**设计原理**：状态和生命周期显式建模，保证可中断、可恢复、多实例/多 worker 下归属明确、一次 run 只用一份一致快照。

### 2.4 API / 前后端契约

- **Gateway REST API 与 LangGraph-compatible runtime**：Nginx 把 `/api/langgraph/*` 重写到 Gateway 原生路由，让标准 LangGraph SDK 无需改代码接入（`docs/guide/api-and-client.md`、`backend/docs/API.md`、根 `docs/guide/agent-service-topology.md`）；
- **SSE 事件流格式**（`backend/docs/RUN_EVENT_STREAM.md`、`contracts/run_event_stream_contract.json`）；
- **JSON 契约目录 `contracts/`**：跨端共享契约（部分为 JSON Schema、部分为词表夹具），详见 2.4.1；
- **Artifact 虚拟路径契约**：`/mnt/user-data/outputs/...` 经 Gateway `/api/threads/{id}/artifacts/...` 提供，前端解析 Markdown 内联图片并展示 artifact 面板；
- **前端插件契约**：`GET /api/plugins` 描述、`/api/plugins/modules/{module}/{sha256}.mjs`、assets、actions；`BrowserModule`（`apiVersion: 1` 的 `surfaces` / `conversationActions`）、`ui_manifest.json` schema v1、`deerflow-extension.json` schema、`public_fields` 白名单（前端用 Zod 校验）。

**设计原理**：对外接口稳定（SDK/URL/JSON schema）；服务端权威（身份、权限、路径都由宿主下发）；浏览器只能拿公开投影，不能提交任意文件路径/导入字符串/远端 URL。

#### 2.4.1 `contracts/` 目录是干什么的？

`contracts/` 位于仓库根目录，是**跨语言（后端 Python + 前端 TypeScript + CI/脚本）共享的“线上契约”单一事实来源**：把双方都必须一致的字段名、枚举值、错误码、正则语法、事件目录等抽成仓库里的 JSON 文件，后端测试和前端测试**都读取同一份文件**来断言自己的实现，避免两端各自维护一份字符串常量慢慢漂移。它本身不是运行时代码，也不会被应用导入执行。

里面有两类文件，**并非所有文件都是 JSON Schema**：

**（1）真正的 JSON Schema（Draft 2020-12，带 `$schema` / `$defs` / `properties`）**

| 文件 | 定义什么 | 谁消费/校验 |
| --- | --- | --- |
| `knowledge_sources.v1.json` | 检索来源 evidence envelope：`knowledge_sources_version` 必须为 1，`knowledge_sources` 数组（最多 100 项，每项含 `id`（32 位 hex）、`provider`、`title`、`excerpt`、可选 `dataset_name` / `url`（仅 http(s) 且无凭证）/ `page`） | 后端 `knowledge/sources.py` 产出的 artifact 形状；前后端测试读取 schema 校验（backend `test_knowledge_contract.py`、frontend `knowledge-sources.test.ts`） |
| `skill_review/package_snapshot.v1.schema.json` | Skill 包快照结构（subject、limits、files、truncated、reader_errors 等） | skill review 脚本与测试（`test_skill_review_*`） |
| `skill_review/review_facts.v1.schema.json` | Skill 审核事实输入（profile、completeness、summary、findings、resources、evals…） | 同上 |
| `skill_review/review_report.v1.schema.json` | 审核报告（readiness、assurance、dimensions、issues、evidence、recommended_actions…） | 同上 |
| `skill_review/waiver_manifest.v1.schema.json` | 豁免清单（waiver 的 package/source/rule_id/路径/哈希/原因/过期日期等） | `test_skill_review_waivers.py` 等读取 schema 校验 |

**（2）契约夹具 / 词表（带 `version` + `description` + 枚举/正则/键名，不是 JSON Schema，整体不可直接当 schema 验证器使用）**

| 文件 | 定义什么 | 前后端如何共用 |
| --- | --- | --- |
| `run_event_stream_contract.json` | Run 事件流的**元契约**：compatibility 规则（哪些是加法变更/破坏性变更、consumer 遇到未知字段必须忽略）、`legacy_event_aliases`、`record_schema`、`sequence`、`categories`、`events` 目录、`dynamic_event_patterns` 等 | 后端 `test_run_event_stream_contract.py` 对照事件生产者；前端/消费方按同一规则处理 SSE 事件 |
| `slash_skill_contract.json` | 前导 `/skill` 激活语法：保留控制命令名（agent/bootstrap/context/goal/help/memory/model/models/new/status）与技能名正则 | 后端 `skills/slash.py` 与前端 `core/skills/slash.ts` 各自实现，由 `test_slash_skill_contract.py` + `slash-contract.test.ts` 分别对照同一份文件断言一致 |
| `subagent_status_contract.json` | 子代理结构化状态枚举（`subagent_status`、`subagent_stop_reason`） | 后端与前端 `subtask-result.ts` 的测试共用 |
| `thread_goal_contract.json` | goal 状态词表：`stand_down_reason_codes`、`check_failure_codes`、`goal_outcome` channel/字段、`history_head_keys`、host 写入的 reason 文本等 | 后端 `test_thread_goal_contract.py` 与前端 `thread-goal-contract.test.ts` 读取同一文件 |
| `thread_origin_contract.json` | 服务端拥有的 thread/run 来源标记：key `deerflow_origin` 与合法 `kinds`（schedule/extension/im_channel/…） | 后端 `runtime/run_origin.py`、前端 `core/threads/origin.ts` 及其测试 |
| `scheduled_goal_notes_contract.json` | 定时任务 goal/stop 由宿主写入的字符串与 code（`auto_pause_last_error`、`unmet_reason_codes`、`host_run_errors`、`lifecycle_events` 等） | 后端 `host_notes.py` 与前端 `core/scheduled-tasks/*`、IM notice 渲染器共用，避免页面显示原始 code |
| `scheduled_task_errors_contract.json` | `/api/scheduled-tasks*` 与 `schedule_task` 的 `detail.code` 错误码（`ui_codes` 给前端翻译，`agent_only_codes` 只给模型） | 后端 `scheduled_task_errors.py` 与前端 `core/scheduled-tasks/errors.ts` 测试共用 |
| `ui_locales.v1.json` | 支持的语言码与显示名（`en-US`、`zh-CN`） | 前端 `locale-contract.test.ts` 等与后端配置校验 |

**为什么两种形态并存**：

- 有些契约本质是**数据形状验证** → 用标准 JSON Schema（Draft 2020-12），可以直接交给 `jsonschema` 校验器；
- 有些契约本质是**两端必须对齐的语义词表**（枚举、保留字、错误码、正则、字段名列表、兼容性规则）→ 写成结构化 JSON 夹具 + 测试断言双向一致；用 JSON Schema 描述反而绕（例如 `slash_skill_contract.json` 核心是一个正则和一个保留名单）；
- `run_event_stream_contract.json` 是“**契约的说明文档 + 部分 schema**”的混合体：它记录了兼容性政策（未知事件/字段必须忽略、哪些改动算加法/破坏）、事件目录（`events`/`categories`/`dynamic_event_patterns`/`sequence`）以及 `record_schema`，运行时行为保持冻结，测试校验生产者与该文件一致。

**使用与维护方式**：

- 修改 `contracts/` 下文件会同时触发后端与前端 CI（`scripts/ci_changed_scopes.py` 把 `contracts/` 映射到 backend + frontend）；
- 改契约时通常同步改三处：契约文件本身、后端实现/测试、前端实现/测试；只改一端会导致对应 contract test 失败；
- 它不是全部契约的总目录：Python Protocol/ABC 类契约（`RetrievalProvider`、`SandboxProvider`、`extension-api` 等）存在于 Python 源码；`contracts/` 专用于**语言边界上、需要跨端一致且适合 JSON 表达**的那部分契约。

> 跨语言契约测试的完整入门教学（JSON Schema 与词表夹具两种类型、字段逐项解释、可运行的 Python + Node 双端 demo）见 [030](030-跨语言契约测试入门-contracts目录与两种契约详解.md)。

### 2.5 工具与结果契约

- 工具名、分组（`group`）+ 组白名单过滤；JSON Schema 输入（插件工具用 `Draft202012Validator`，拒绝 `$ref` 等内联限制）；输出大小/超时/并发预算；
- 结果格式：普通文本或 `content_and_artifact`（`PluginToolResult(content, artifact)`，artifact 键必须字符串）；`ToolMessage` 的结构化状态/元数据/来源标记（`tool_result_meta`、`tool_receipt`、`provenance`）；
- 工具审批契约：可寻址的 tool_call id、HITL 审批、不可变参数快照；未审批结果不能执行；
- 不可信内容处理：页面/文档/桌面观察在进入模型前被标记/隔离/脱敏；工具结果脱敏后只报异常类型。

**设计原理**：模型看到的是稳定、最小化、可审计的工具面；所有安全策略在宿主侧统一执行，而不是依赖工具实现自觉。

### 2.6 知识库 / 检索契约

`deerflow.knowledge` 的只读契约：`RetrievalResult`、`KnowledgeCapabilities`、`RetrievalProvider`、`RetrievalCatalogProvider`、`RetrievalDocumentsProvider`、`ScopedRetrievalProvider`。

**设计原理**：不做向量库、不做问答，只做“只读检索接入层”；能力声明驱动准入/选库；`KnowledgeRequestContext` 携带宿主身份与 scope；citation 与 excerpt 配对、PII 脱敏后切片、预算与 artifact 重投影；失败不降级为无范围搜索。

### 2.7 沙箱与虚拟文件系统契约

- 虚拟路径约定：`/mnt/user-data/{workspace,uploads,outputs}`，宿主映射到线程隔离目录；
- `Sandbox` 命令执行/文件读写/上传下载/技能投影契约；`SandboxProvider` 生命周期（acquire/get/get_scoped/release/delete_thread_*）；
- 产物契约：outputs 快照交付校验、远程 provider 的 artifact mirror、`present_files` 登记；
- 能力契约：隔离 bash、线程数据挂载、skill 视图隔离、网络策略事件。

**设计原理**：Agent 代码永远不直接接触宿主真实路径；不同 provider 行为外观一致；隔离/租户边界由 provider 能力显式声明并在编排层强制。

### 2.8 MCP 与配置契约

- **MCP 配置 schema**（`McpServerConfig`：transport、oauth、agent_auth、user_auth、headers_from_context、tools override、routing、task_toolsets 等）、`mcpInterceptors` 自定义拦截器链、工具前缀与生命周期围栏/缓存签名（`backend/docs/MCP_SERVER.md`、`mcp-control-leases.md`）；
- **`config.yaml` 的 Pydantic `AppConfig` schema**：环境变量引用解析；`config/reload_boundary.py` 显式列出 startup-only 字段（`sandbox`、`plugins`、`database` 等）；
- **`extensions_config.json` 的读-改-写契约**：API 写入保留未知字段；`extensions_config.py` 校验；`ConfiguredMiddlewareSpec` 等代码路径属于受信配置；
- **插件设置契约**：`SettingsField` 只有部署期默认值，无在线覆盖、无秘密字段；浏览器只看到 `enabled` 与 `public_fields`。

**设计原理**：**运维控制的 `config.yaml`（任意代码/基础设施）与 API 可写的 `extensions_config.json`（数据配置）严格分离**；热生效与必须重启的边界显式登记，不靠猜。

### 2.9 持久化与存储契约

- Alembic 迁移与 `table_prefix` 声明（扩展自有表不参与宿主 autogenerate，前缀冲突中止启动）；
- Repository / 事务契约：如项目文档“先文件后行”、trash tier 只改行、原子替换、删除/恢复加锁顺序；
- `extension_execution_leases` 表与 `ExecutionFence`（AgentRuns 的 epoch/租约围栏）；
- 存储边界：`database.backend` 枚举、blob storage、`agent_storage.backend`、checkpoint saver。

**设计原理**：崩溃安全、幂等、可重试、多实例下用数据库时钟/租约围栏消除竞态，而不是假设单进程。

### 2.10 安全、身份与信任边界契约

- 认证/授权：`ExtensionPrincipal`、`resolve_principal` / `require_admin` / `require_plugin_management`（fail-closed）、route 权限标签、`AuthorizationProvider`、沙箱执行授权、工具审批；
- 信任分层：用户输入、MCP 工具结果、页面文本、文档、桌面观察都是 untrusted；`ThreadState`/checkpoint 不持久化屏幕内容；`provenance` 键由宿主拥有，客户端伪造被剥离；
- 隐私与防护：PII 脱敏、URL 安全筛查、密钥只在工具调用时从环境读取、日志只报类型；
- 受信任代码边界：`plugins:` 扩展以 Gateway 权限运行，没有沙箱，所以只由运维在 `config.yaml` 控制。

**设计原理**：身份由宿主绑定（不信任客户端参数）；不可信内容数据化、带标记；任何权限问题无法回答时默认拒绝（fail-closed）。

### 2.11 工程与治理契约

- 每个目录的 `AGENTS.md`（作用域、验证命令、陷阱、决策原因），有大小预算（`make check-agent-guidance`）；
- 测试契约：`harness` 不得 import `app`（CI 强制）、离线测试套件、blocking-IO 专项、community provider 的真实边界离线测试、扩展包 `check_extension.py` 与 `bundled_extension` CI；
- 文档与行为同步修改；版本字段四端一致（`scripts/verify_versions.sh`）；
- 打包契约：`deerflow-extension.json` 文档 schema、wheel 资源检查、本地扩展不可重建来源拒绝安装。

**设计原理**：契约必须能被机器执行/检查，否则会退化；把“为什么”写在代码旁边供后续修改者遵守。

### 2.12 契约先行的共同套路

1. **先定稳定边界**：数据模型 + Protocol/ABC + 固定名称/路径/URL（如 `web_search`、`/mnt/user-data/...`、`RetrievalResult`）；
2. **显式声明能力与权限**：`KnowledgeCapabilities`、`SandboxProvider` 标志、`host_access`、`public_fields`、`PluginManifest`；
3. **只增不改 + 版本化**：契约方法默认实现、字段默认值、`API_VERSION`/`__deerflow_api__`、带版本号的 `contracts/*.v1.json`；
4. **失败语义显式**：fail-open（观测）/ fail-closed（安全、必需扩展）/ 不降级（引用与 scope）/ 只报类型不泄露值；
5. **边界处统一校验与投影**：结果先 `validate`，给扩展/浏览器/模型的都是窄投影（`HostPolicySnapshot`、`RetrievalResult`、`ToolMessage`），原始 payload 不直出；
6. **可替换实现围绕契约挂载**：`use:` 路径、`register...` 表、`extensions_config.json`、frontend `/api/plugins`；
7. **可执行约束**：CI 测试、脚本检查、文档同改，让契约长期保持真实。

---

## 三、固定模式：数据模型 → Protocol/ABC → 能力声明 → `use:` 挂载 → 校验/脱敏 → 离线边界测试

以"搜索 provider"为例，六步在 DeerFlow 里分别对应：

| 步骤 | 本 demo 文件 | DeerFlow 里的对应 |
| --- | --- | --- |
| 1. 数据模型 | `contract.py` 的 `SearchHit`、`SearchResult` | `knowledge/contract.py` 的 `RetrievalResult` / `RetrievalHit` |
| 2. Protocol / ABC | `contract.py` 的 `SearchProvider(Protocol)` | `RetrievalProvider` Protocol、`SandboxProvider` ABC、`ComputerBackend` ABC |
| 3. 能力声明 | `contract.py` 的 `Capabilities(operations=frozenset(...))` | `KnowledgeCapabilities`、`SandboxCapabilities` |
| 4. `use:` 挂载 | `loader.py` 的 `resolve_variable("module:Symbol")` + `validate_provider()` | `reflection/resolvers.py` + `get_available_tools()` / `resolve_knowledge_provider()` |
| 5. 校验 / 脱敏 | `SearchResult.validate()`、`url_safety.py`、`credentials.redact_secret()`、`runtime.py` | `safe_public_result_url`、`resolve_api_key`、`redact_secret`、只报异常类型的日志 |
| 6. 离线边界测试 | `test_contract.py` 替换 provider 自己的 `_request` | AGENTS.md「patch the provider's own httpx reference」的离线 transport 测试 |

### 3.1 目录结构

```
learning-notes/demos/provider-pattern-demo/
├── contract.py            # 数据模型 + Capabilities + SearchProvider Protocol
├── url_safety.py          # 共享 URL 安全筛查（对应 community/url_safety.py）
├── credentials.py         # 凭证解析 + 脱敏（对应 provider_credentials.py）
├── loader.py              # use: module:Symbol 解析 + 契约校验
├── runtime.py             # 运行时：加载 → 调用 → 校验 → 脱敏错误
├── providers/
│   ├── __init__.py
│   ├── fake_search.py     # 合规 provider（模块级单例，测试替换自己的 _request）
│   └── raw_passthrough.py # 反面示例：无能力声明 / 返回非 dict 的原始载荷
├── demo.py                # 可运行演示
└── test_contract.py       # 离线边界测试（unittest）
```

### 3.2 关键代码

**`contract.py`：先定契约，再谈实现**

```python
class Capability(StrEnum):
    SEARCH = "search"
    IMAGE = "image"

@dataclass(frozen=True)
class Capabilities:
    operations: frozenset[str]
    def supports(self, operation: str) -> bool:
        return operation in self.operations

@dataclass(frozen=True)
class SearchResult:
    query: str
    hits: tuple[SearchHit, ...]

    @classmethod
    def validate(cls, payload: Any) -> "SearchResult":
        if not isinstance(payload, dict):
            raise FormatError(f"provider returned {type(payload).__name__}, expected dict")
        raw_results = payload.get("results")
        ...
        if results and not any(isinstance(item, dict) for item in results):
            raise FormatError("results is a non-empty list without any object")
        for item in results:
            if not isinstance(item, dict):
                continue
            ...
            if safe_public_result_url(url) is None:
                continue
            hits.append(SearchHit(title=title.strip(), url=url))
        return cls(query=..., hits=tuple(hits))

@runtime_checkable
class SearchProvider(Protocol):
    capabilities: Capabilities
    def search(self, query: str) -> dict[str, Any]: ...
```

**`providers/fake_search.py`：具体实现 + 可替换的传输层**

```python
class DemoSearchProvider:
    capabilities = Capabilities(frozenset({Capability.SEARCH}))

    def search(self, query: str) -> dict[str, Any]:
        try:
            return _request(query=query, api_key=None)
        except Exception as exc:  # 只报类型，不泄露查询/凭证
            raise RuntimeError(f"search request failed: {type(exc).__name__}") from None

provider = DemoSearchProvider()   # 模块级单例，对应真实项目里 @tool 装饰后的工具对象
```

**`loader.py`：`use:` 挂载与加载期契约校验**

```python
def resolve_variable(variable_path: str) -> Any:
    module_path, variable_name = variable_path.rsplit(":", 1)
    # 格式校验（空段 / 前导点 / 空白 / 多个冒号）统一报 ImportError
    module = import_module(module_path)
    return getattr(module, variable_name)

def validate_provider(provider: Any) -> None:
    capabilities = getattr(provider, "capabilities", None)
    if not isinstance(capabilities, Capabilities):
        raise ValueError("provider must declare a Capabilities instance")
    if not capabilities.supports(Capability.SEARCH):
        raise ValueError("provider capabilities must include the 'search' operation")
    if not callable(getattr(provider, "search", None)):
        raise ValueError("provider must implement a callable search(query) method")

def load_provider(cfg: ToolConfig) -> Any:
    provider = resolve_variable(cfg.use)
    validate_provider(provider)
    return provider
```

配置就是一条 `ToolConfig(name="web_search", use="providers.fake_search:provider")`，对应 `config.yaml`：

```yaml
tools:
  - name: web_search
    group: web
    use: providers.fake_search:provider
```

**`runtime.py`：调用 + 校验 + 脱敏**

```python
provider = load_provider(cfg)
payload = provider.search(query)
result = SearchResult.validate(payload)   # 结构校验 + URL 筛查
```

出错时只记录异常类型/容器类型，返回固定错误文案，不把查询、凭证、原始 payload 交给调用方。

**`test_contract.py`：离线边界测试**

```python
def _patch(self, payload: dict) -> None:
    # 修改 provider 模块自己的引用（等价于 patch provider 的 httpx）
    fake_search._request = lambda **kwargs: payload

def test_valid_payload_is_normalized_and_unsafe_urls_are_screened(self):
    self._patch({"query": "deer-flow", "results": [
        {"title": "Docs", "url": "https://docs.example.com/a"},
        "not-an-object",
        {"title": "Evil", "url": "http://localhost/admin"},
        {"title": "NoCreds", "url": "https://user:pass@example.com/x"},
    ]})
    result = run_search("deer-flow", [ToolConfig(name="web_search", use="providers.fake_search:provider")])
    self.assertEqual([(h.title, h.url) for h in result.hits], [("Docs", "https://docs.example.com/a")])
```

关键点：测试替换的是**传输层**（provider 自己的 `_request`），而不是 mock `SearchResult.validate` 或最终输出——这样才真正验证了边界行为。

### 3.3 运行方式与输出

在 `learning-notes/demos/provider-pattern-demo/` 下（标准库即可，无需安装依赖）：

```powershell
python demo.py
python -m unittest test_contract.py -v
```

`demo.py` 输出（实测）：

```
WARNING search response rejected (results container is str, expected list)
== 正常结果（已校验 + 已筛 URL）==
- DeerFlow: https://deer-flow.example.com/docs

== 格式错误被拒绝 ==
search provider returned malformed data

== 诊断日志只报异常类型，不含查询/凭证（见上方 WARNING 日志）==
```

`python -m unittest test_contract.py -v` 实测 8 个用例全部通过，覆盖：

1. 合法载荷规范化 + 非对象条目跳过 + 私有地址/内嵌凭证 URL 被筛掉；
2. 畸形容器被拒绝，且错误信息不泄露查询和 payload 值；
3. 空结果列表是"空搜索"而不是格式错误；
4. 缺失 `results` 或非空列表无对象 → `FormatError`；
5. 缺少能力声明 → 加载期被拒绝；
6. `search` 返回非 `dict`（原始字符串载荷）→ 运行时被拒绝，不会到达模型；
7. 非法 `use:` 路径（无冒号）→ 报错；
8. 脱敏函数与 URL 安全筛查的单元验证。

### 3.4 这个 demo 想说明的三件事

1. **契约先定、实现后接**：`providers/` 里的实现只需满足 `SearchProvider` + `Capabilities`，核心运行时代码一行都不用改；
2. **校验放在边界上**：无论哪个 provider，返回值都过同一个 `SearchResult.validate()`，URL 筛查与结构校验只有一份；
3. **测试打传输层**：用离线替换 `_request` 验证真实边界，mock 最终输出或规范化函数并不能证明 provider 接得对。

---

## 四、小结

- DeerFlow 的设计理念可以归纳为：**契约先行、扩展优先、分层单向依赖、信任边界与 fail-closed、显式生命周期、离线可测/可诊断/可演进**。
- 写一个新的 provider 时，按这个固定套路走：先建数据模型和 Protocol/ABC → 声明能力 → 用 `use: module:Symbol` 在配置里挂载 → 运行时校验结果并做 URL 排查/脱敏 → 用替换传输层的离线测试守住边界。
- 可运行 demo 位于 `learning-notes/demos/provider-pattern-demo/`，可直接用 `python demo.py` 与 `python -m unittest test_contract.py -v` 验证。
