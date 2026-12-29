# 024 - deerflow/community 包汇总与 Provider 概念详解

> 整理日期：2026-12-29。对象：`backend/packages/harness/deerflow/community/` 下的全部 34 个 provider 包及顶层共享模块；并解释"什么是 provider、为什么有的包叫 provider 有的不叫、怎么区分"。

---

## 一、`community/` 是什么

`deerflow/community/` 是 DeerFlow 的**社区/可选 Provider 集合**：可替换的搜索、网页抓取、知识库检索、沙箱实现。它们**不属于核心 agent loop**，按 `config.yaml` 里的 `tools:` / `sandbox:` 配置按需启用；不配置就不会被导入和调用（部分包需要额外安装可选依赖，如 `pip install "deerflow-harness[boxd]"`）。

共 34 个 provider 包 + 若干顶层共享辅助模块。按 `community/AGENTS.md` 的定义，这里的 provider 分四类方向：**search、fetch、knowledge、sandbox**。

---

## 二、包汇总

### 1. 搜索 / 抓取（Web Search & Fetch）

多数包注册 `web_search` 和/或 `web_fetch` 工具，同一类工具在 `config.yaml` 的 `tools:` 里选一个实现即可（`use:` 指向函数/工具对象）。

| 包 | 注册的工具 | 作用 | 服务/地址 | 是否需要 Key |
|---|---|---|---|---|
| `tavily` | `web_search`、`web_fetch` | Tavily API 搜索 + 网页抓取 | Tavily SaaS | 是 |
| `exa` | `web_search`、`web_fetch` | Exa 语义搜索 + 抓取 | Exa SaaS | 是 |
| `firecrawl` | `web_search`、`web_fetch` | Firecrawl 搜索 + 抓取（常用商业爬虫） | Firecrawl SaaS | 是 |
| `fastcrw` | `web_search`、`web_fetch` | Firecrawl 兼容的开源/Rust 数据引擎，复用 Firecrawl 客户端只换 base URL，可自托管 | `https://fastcrw.com/api` 或自建 | 视部署 |
| `brave` | `web_search`、`image_search` | Brave Search API 搜索 + 图片搜索 | api.search.brave.com | 是 |
| `serper` | `web_search`、`image_search` | Serper（Google 搜索代理）搜索 + 图片搜索 | google.serper.dev | 是 |
| `serply` | `web_search` | Serply 搜索 API | api.serply.io | 是 |
| `searxng` | `web_search` | 自托管 SearXNG 搜索 | `http://localhost:8088` | 否 |
| `ddg_search` | `web_search` | DuckDuckGo 免 Key 搜索 | DuckDuckGo | 否 |
| `deepseek` | `web_search` | DeepSeek 服务端联网搜索（走 chat completions 的 web_search），返回带引用的来源与摘录 | api.deepseek.com | 是 |
| `jina_ai` | `web_fetch` | Jina Reader 抓取网页，输出干净 markdown | r.jina.ai | 可选 |
| `crawl4ai` | `web_fetch` | 自托管 Crawl4AI 服务抓取网页为 markdown | `http://localhost:11235` | 自建 |
| `browserless` | `web_fetch`、`web_capture` | 自托管 Browserless 浏览器服务：抓取 + 截图/渲染 | `http://localhost:3032` | 自建 |
| `sofya` | `web_search`、`web_fetch` | Sofya 托管搜索（返回正文而非摘要）+ 抓取 | sofya.co | 是 |
| `specstream` | `web_search`、`web_fetch` | SpecStream 实时 Web 数据引擎：搜索（带直接答案）+ 抓取（支持 PDF/Word/Excel 转 markdown） | api.specstream.ai | 是 |
| `tencent_wsa` | `web_search` | 腾讯云 Web Search API（WSA） | api.wsa.cloud.tencent.com | 是 |
| `groundroute` | `web_search`、`web_fetch` | GroundRoute 托管搜索 + 抓取 | api.groundroute.ai | 是 |
| `infoquest` | `web_search`、`web_fetch`、`image_search` | BytePlus InfoQuest 搜索 + 阅读器 + 图片搜索 | search/reader.infoquest.bytepluses.com | 是 |
| `webz` | `web_search` | Webz.io 新闻搜索（News API），按时间范围查新闻 | api.webz.io | 是 |
| `youcom` | `web_search` | You.com Search API | api.you.com | 是 |
| `unbrowse` | `web_fetch` | Unbrowse 把网站转成 API；走其 MCP 端点 `tools/call`，纯 HTTP 不够时回退云端浏览器渲染 | unbrowse.ai | 是 |
| `image_search` | `image_search` | 基于 DuckDuckGo 的纯图片搜索，给图像生成提供参考图 | DuckDuckGo | 否 |

### 2. 浏览器自动化与 Computer Use

| 包 | 注册的工具 | 作用 |
|---|---|---|
| `browser_automation` | `browser_navigate`、`browser_snapshot`、`browser_click`、`browser_type`、`browser_get_text`、`browser_back`、`browser_screenshot`、`browser_close` | 基于 Playwright 的交互式浏览器工具集；按 thread 隔离会话（cookies/origin storage 属于 context）；带 egress 出网安全控制、SSRF 守卫、SOCKS5 DNS 独立线程池；页面文本按不可信内容清洗；`browser_screenshot` 产出 artifact（PNG），自动进度帧用 JPEG |
| `cua` | `computer_setup_status`、`computer_session_start`、`computer_observe`、`computer_click`、`computer_type`、`computer_key`、`computer_scroll`、`computer_drag`、`computer_request_takeover`、`computer_session_close`、`computer_type_secret`、`computer_install` | Computer Use（桌面 GUI 操作）；支持本地与远程后端；风险分层；屏幕像素/无障碍文本/窗口标题不进 `ToolMessage` 与 `ThreadState`，观察只存进程内会话内存并临时注入；`computer_type_secret` 只接收运维配置的引用名，密钥从环境读取直接传给后端并做后续观察脱敏。**注意**：它只是 Computer Use 的社区后端/工具层，契约、会话、租约、middleware、策略在核心包 `deerflow/computer/`；两个包的分工与拆分原因见 023 §3.2.1 |

### 3. 知识库检索（Knowledge Retrieval）

| 包 | 作用 |
|---|---|
| `ragflow` | RAGFlow 只读知识检索（`http://localhost:9380`）。包内分 `provider.py`（`RAGFlowKnowledgeProvider`，实现 `RetrievalProvider` Protocol）与 `tools.py`（operator 作用域工具 `knowledge_search_tool`），另有 `client.py`、`formatting.py`、`sources.py` |
| `lightrag` | LightRAG 只读知识图谱/RAG 检索（`http://localhost:9621`）。结构类似：`client.py`、`formatting.py`、`tools.py` |

说明：`deerflow/knowledge/providers.py` 里登记了兼容入口 `RAGFLOW_KNOWLEDGE_TOOL` / `LIGHTRAG_KNOWLEDGE_TOOL` 与通用 `deerflow.knowledge.tools:knowledge_search_tool`；新 provider 走 operator 控制的 extension registry 注册 `RetrievalProvider`。

### 4. 数据 / 其他工具

| 包 | 注册的工具 | 作用 |
|---|---|---|
| `jsonify` | `jsonify_dataset_rows` | 读取 Jsonify 维护的数据集（调度修复、发布为 dataset），带分页、列选择、精确过滤、版本固定。dataset 的 serve URL 即凭证，由运维在配置中给出（`datasets:` 命名映射），不经过模型传参，错误文本里也会脱敏 |

### 5. 沙箱实现（Sandbox Providers）

都实现 `Sandbox` / `SandboxProvider` 契约，由 `config.yaml` 的 `sandbox.use` 选择：

| 包 | Provider 类 | 作用 |
|---|---|---|
| `aio_sandbox` | `AioSandboxProvider` | **默认**容器沙箱：本地 Docker / Apple Container，或通过 provisioner 的远程 Pod/K8s（`http://provisioner:8002`）；含预热池、跨 Gateway 所有权租约（`ownership/` memory/redis 存储）、网络代理、隔离区 quarantine、命令清理、受限本地后端等，是最复杂的一个包 |
| `e2b_sandbox` | `E2BSandboxProvider` | E2B 云 VM 沙箱；新 VM 注册前恢复线程文件，复用 VM 保留现场内容，失败恢复通过所有权围栏清理，含容量计数（`capacity/redis.py`） |
| `opensandbox` | `OpenSandboxProvider` | OpenSandbox（自托管）沙箱，基于其同步 Python SDK 包装出异步契约 |
| `boxd_sandbox` | `BoxdSandboxProvider` | boxd（boxd.sh）托管 Ubuntu 微 VM 沙箱；线程空闲超 `idle_timeout` 后删除，下一轮重建并恢复 `/mnt/user-data` 文件 |
| `boxlite` | `BoxliteProvider` | BoxLite 无守护进程、OCI 原生本地微 VM（Linux libkrun/KVM、macOS Hypervisor.framework）；provider 持有独立的私有 asyncio loop |
| `tenki` | `TenkiSandboxProvider` | Tenki（tenki.cloud）云托管微 VM 沙箱，无需本地虚拟化，是容器 AIO 与本地 BoxLite 之间的云托管替代 |
| `vefaas_sandbox` | `VeFaaSSandboxProvider` | BytePlus veFaaS 云函数沙箱（All-in-One Sandbox 镜像）；控制面走 SigV4 OpenAPI，数据面复用 `AioSandbox` 客户端；支持 skills 隔离、持久存储挂载、暂停/恢复、快照、镜像预热、推测性预热 |

### 6. 顶层共享辅助模块（非 provider 包）

| 文件 | 作用 |
|---|---|
| `url_safety.py` | 结果 URL 安全筛查（`safe_public_result_url`、`validate_public_http_url`、`validate_hosted_fetch_url` 等，纯字符串检查不做 DNS，连接时再由下载器兜底） |
| `provider_credentials.py` | API Key 解析（`resolve_api_key`）、密钥脱敏（`redact_secret`）、拒绝 URL 内嵌凭证（`reject_url_userinfo`） |
| `search_filters.py` | 搜索过滤参数统一规范化 |
| `search_max_results.py` | `max_results` 参数校验与默认值（`coerce_max_results`） |
| `search_time_range.py` | 时间范围枚举 `SearchTimeRange` 定义 |
| `fetch_signals.py` | 抓取相关的信号 / 取消处理 |
| `warm_pool_lifecycle.py` | 沙箱预热池生命周期混入基类 `WarmPoolLifecycleMixin`，被 aio/boxd/boxlite/opensandbox/tenki/vefaas 等 provider 复用 |

### 7. 搜索/抓取 provider 通用约定（摘自 `community/AGENTS.md`）

- 成功响应先校验结构再规范化：容器类型错误、非空列表里没有对象 = 格式错误；缺失/null/空结果列表 = 空搜索；跳过非对象条目并保持顺序。
- 永不把原始 payload 直接当 fallback 返回（会绕过结果 URL 筛查）。
- 结果 URL 用共享的 `url_safety.safe_public_result_url` 筛查，IDNA 的 Unicode 点分隔符先归一化。
- DeepSeek 引用来源需与摘录配对，校验 offset 并按配置做 PII 脱敏。
- 诊断日志只报格式错误的容器类型，不打印查询、URL、凭证、payload 值。
- API Key 统一走 `provider_credentials.resolve_api_key`。
- HTTPX 客户端在事件循环外构建（TLS 初始化是同步的），请求与清理留在 loop 内。
- 测试用离线 HTTPX transport 打真实工具边界，不 mock normalizer 或最终输出。

---

## 三、什么是 Provider？

### 1. 一句话定义

在这套代码里，**Provider = 某个可替换能力的"实现"**。系统定义一个稳定的插槽（契约：抽象基类 / Protocol / 固定工具名）和一套配置字段，多个厂商/后端各自提供一份实现，运维通过 `config.yaml` 里的 `use:` 全路径（`模块路径:类名或变量名`）选择挂哪一个。

关键词：**插槽固定 + 实现可换 + 配置选择**。Provider 不是某一种具体技术，而是"提供某个能力"的角色。

### 2. DeerFlow 中常见的 provider 类目

| 能力 | 契约/基类 | 配置位置 | 示例 |
|---|---|---|---|
| 沙箱 | `SandboxProvider`（ABC）+ `Sandbox` | `sandbox.use: deerflow.community.boxlite:BoxliteProvider` | aio / boxlite / e2b / tenki / vefaas / boxd / opensandbox |
| 知识检索 | `RetrievalProvider` Protocol + `KnowledgeCapabilities` | `tools[].use: ...ragflow.tools:knowledge_search_tool`，或 extension 注册 | ragflow / lightrag / 百炼扩展 |
| 搜索/抓取工具 | 固定工具名（`web_search` / `web_fetch` / `image_search`）的 `BaseTool` | `tools[].use: deerflow.community.tavily.tools:web_search_tool` | tavily / exa / brave / 等 |
| 模型 | 模型类（`deerflow.models`） | `models[].use` | DeepSeek / OpenAI 等 |
| 授权 | `AuthorizationProvider` | `authorization.use` | `RbacAuthorizationProvider` |
| 护栏 | guardrails provider | `guardrails.provider.use` | `AllowlistProvider` |
| 记忆预筛/信号 | `use` 类路径 | `memory.*.use` | prescreen / signals 实现 |

### 3. `use:` 是怎么被解析的

- 工具加载：`deerflow/tools/tools.py:228` 对每个配置的 tool 做 `resolve_variable(cfg.use, BaseTool)`，拿到的是**一个已经构造好的 LangChain 工具对象**（`@tool` 装饰的函数或 `StructuredTool`）。`cfg.name` 必须和工具自身的 `.name` 一致，否则告警。
- 沙箱：`deerflow/sandbox/sandbox_provider.py:352` 的 `get_sandbox_provider()` 通过 `resolve_sandbox_factory_path(config.sandbox.use)` + `resolve_class(..., SandboxProvider)` 解析并构造**单例**，缓存到进程级。
- 知识库：`deerflow/knowledge/providers.py` 从已配置的 tools 里找 `use` 属于知识库 provider 的条目，校验能力与 scope，不允许静默降级。

所以"选 provider"在实现上就是**配置一个 `module:attr` 全路径，启动时用 `importlib` 解析出来**（`deerflow/reflection/resolvers.py` 的 `resolve_variable` / `resolve_class`）。

### 4. 为什么有的包叫 provider、有的不叫？

**叫不叫 provider 主要是命名习惯，不是严格的类型边界。** 具体原因有三：

1. **有独立契约和多个可互换实现的能力，习惯叫 provider。** 沙箱、知识检索、模型、授权这类能力有明确的抽象基类或 Protocol，多个后端都实现同一契约，社区包里就常以 `*_provider.py` / `XxxProvider` 命名（如 `AioSandboxProvider`、`RAGFlowKnowledgeProvider`）。
2. **搜索/抓取类"provider"其实提供的是工具对象，不是类。** 它们在 `community/AGENTS.md` 里也被统称为 provider（"Optional search, fetch, knowledge and sandbox providers"），但源码形态是模块级 `@tool` 函数（如 `tavily/tools.py:77` 的 `web_search`），通过 `tools[].use` 挂载并把固定名字（`web_search`）暴露给模型。所以没有 `provider.py`，但角色上仍是"可替换的搜索/抓取实现"。
3. **只提供一个具体工具、且没有同名多实现竞争的包，就没有必要起 provider 名。** 比如 `jsonify` 只提供 `jsonify_dataset_rows` 数据集读取工具；`image_search` 只提供图片搜索；`fastcrw` 本质是 Firecrawl 客户端的兼容变体。它们是"某个具体工具的实现"，不是面向抽象契约的多后端家族，所以名字里不带 provider。

换言之：**"provider"强调的是可插拔的能力实现，而不是包里有没有 `Provider` 后缀。**

### 5. 怎么区分一个包是不是/是哪种 provider

按顺序看三处即可：

1. **看 `config.yaml` 里配置在哪个槽位**
   - 配在 `sandbox.use:` → 沙箱 provider（必须实现 `SandboxProvider`）。
   - 配在 `tools:` 列表、`use:` 指向一个工具对象 → 工具 provider（可能是搜索、抓取、知识库、数据查询或 GUI 自动化，取决于注册的工具名）。
   - 配在 `models:` / `authorization:` / `guardrails:` / `memory:` → 对应能力的 provider。
2. **看源码形态**
   - 定义 `class XxxProvider(SandboxProvider)` 或实现 `RetrievalProvider` Protocol → 有明确契约的 provider。
   - 定义 `@tool("web_search", ...)` / `StructuredTool` / 工厂函数 → 工具型 provider，由 `tools[].use` 挂载。
   - 只有辅助 HTTP client / 格式化函数 → 底层 client，供 provider 或工具调用（如 `infoquest_client.py`、`boxlite/box.py`、`cua/driver_calls.py`）。
3. **看包内 `__init__.py` 与 AGENTS.md/README 的配置示例**：通常会直接写出 `use: deerflow.community.<pkg>:<Symbol>` 的选型方式。

### 6. 以本目录举例

- **有契约、多实现、叫 provider**：`aio_sandbox`、`boxlite`、`e2b_sandbox`、`tenki`、`vefaas_sandbox`、`opensandbox`、`boxd_sandbox`（沙箱家族）；`ragflow`、`lightrag`（知识库，包内同时有 `provider.py` 契约实现和 `tools.py` 工具外壳）。
- **角色上是 provider、源码是工具对象、名字不带 provider**：`tavily`、`brave`、`ddg_search`、`jina_ai` 等全部搜索/抓取包；`browser_automation`、`cua`、`image_search`。
- **单点工具实现**：`jsonify`（数据集查询）。
- **底层客户端/辅助模块**：`fastcrw` 复用 Firecrawl 客户端；`community/` 顶层的 `url_safety.py`、`provider_credentials.py` 等是给所有 provider 共用的基础设施，不是 provider。

---

## 四、Provider 加载与使用原理（补充）

> 本节的源码位置：`deerflow/reflection/resolvers.py`、`deerflow/config/app_config.py`、`deerflow/tools/tools.py`、`deerflow/sandbox/catalog.py`、`deerflow/sandbox/sandbox_provider.py`、`deerflow/sandbox/tools.py`、`deerflow/knowledge/providers.py`、`deerflow/knowledge/tools.py`、`deerflow/extensions/loader.py`、`deerflow/extensions/registry.py`。

### 4.1 总原则：配置驱动 + 惰性导入 + 契约校验 + 生命周期托管

所有 provider 的加载都遵循同一套流程：

```
config.yaml（运维写的 use: 模块路径:符号名）
   │  get_app_config()   Pydantic AppConfig，按文件 mtime/内容签名热重载
   ▼
装配阶段（每个请求/每个 agent 装配时按需触发，或启动时执行一次）
   │  resolve_variable() / resolve_class()  用 importlib 惰性导入 + 类型校验
   ▼
拿到实现：工具对象 / Provider 类（构造为单例）/ 注册到 ExtensionRegistry
   │  校验名称、能力、参数
   ▼
运行阶段：LLM tool_call → 工具函数 → 读配置里的 extra 字段 → 调 provider 客户端 → 规范化结果
```

关键点：

- **惰性导入**：没配置的 provider 根本不会被 import，所以可选依赖（boxd、e2b、playwright 等）不需要在未使用时安装。
- **契约校验**：`resolve_variable(path, expected_type)` 在导入后用 `isinstance` 校验；`resolve_class(path, base_class)` 校验是类型且是 `base_class` 子类，不满足直接抛 `ValueError`。
- **配置驱动**：provider 的行为参数（`api_key`、`base_url`、`max_results` 等）不写在代码里，而是存在对应配置条目的 `model_extra`（Pydantic `extra="allow"`）里，运行时通过 `get_app_config().get_tool_config(name)` 读取。

### 4.2 `resolve_variable` / `resolve_class`：路径解析的底层细节

`deerflow/reflection/resolvers.py`：

1. `variable_path.rsplit(":", 1)` 拆成 `module_path` 和 `variable_name`（例如 `deerflow.community.tavily.tools:web_search_tool`）。
2. 格式校验：必须恰好一个冒号、两段都非空、模块路径不能以 `.` 开头/结尾、不能含空白字符、属性名必须是合法标识符形态；否则抛统一的 `ImportError` 格式提示。
3. `import_module(module_path)`：若模块或依赖缺失，会根据 `MODULE_TO_PACKAGE_HINTS`（如 `langchain_anthropic → langchain-anthropic`）拼出可执行的安装提示：`Missing dependency 'xxx'. Install it with uv add xxx ... then restart DeerFlow.`；非缺依赖的 `ImportError` 保留原始信息。
4. `getattr(module, variable_name)` 取符号，再按 `expected_type` 做 `isinstance` 校验。
5. `resolve_class` 在此之上要求结果是 `type`，并可选做 `issubclass(..., base_class)` 校验。

### 4.3 配置层：`get_app_config()` 与热重载边界

- `AppConfig` 是 Pydantic 模型，`config.yaml` 中被 `$ENV_VAR` 引用的值在加载时解析。
- `get_app_config()` 返回进程级缓存单例，但每次调用会检查文件 mtime / 内容签名 / `extensions_config.json` 是否变化，变了就重新构造 `AppConfig`。因此 **tools 列表的增删改、provider 的 extra 参数在下一个请求即可生效**。
- 但有一个显式的 **startup-only 边界**（`config/reload_boundary.py` 的 `STARTUP_ONLY_FIELDS`）：`sandbox`、`plugins`、`database`、`checkpointer`、`stream_bridge` 等字段被标记为"改了必须重启进程"。原因是它们对应进程级单例/连接池/启动期注册表，例如：
  - `sandbox`：`get_sandbox_provider()` 缓存了 provider 单例（`_default_sandbox_provider`），换 `sandbox.use` 只在下次进程启动生效。
  - `plugins`：`load_extensions()` 只在 `create_app()` 启动时跑一次，扩展注册表不会在编辑 `config.yaml` 后重建。
- 这些字段在 schema 的 `Field(description=...)` 里都带 `startup-only:` 前缀（`format_field_description` 生成），测试会强制注册表与 schema 双向一致。

### 4.4 工具型 provider 的加载与使用（搜索/抓取/浏览器/CUA/jsonify 等）

#### 加载

1. **配置**：`tools:` 每条是一个 `ToolConfig`（`deerflow/config/tool_config.py`）：
   ```yaml
   - name: web_search
     group: web
     use: deerflow.community.tavily.tools:web_search_tool
     max_results: 5
     api_key: $TAVILY_API_KEY      # 其它字段进 model_extra
   ```
2. **装配**：agent 构造时调用 `get_available_tools()`（`deerflow/tools/tools.py`）：
   - `_select_tool_configs()` 按规则过滤：`groups` 过滤；`knowledge_base.enabled=False` 时隐藏 `group: knowledge`；不允许 host bash 时剔除 bash 工具；host-granted 工具（`schedule_task` 等）不允许通过 YAML 注册；conversation reader 非授权时剔除。
   - 对每条调用 `resolve_variable(cfg.use, BaseTool)`，拿到**模块级已构造好的 LangChain 工具对象**（`@tool` 装饰的函数或 `StructuredTool`）。
   - 校验 `cfg.name == tool.name`，不一致只告警（工具自身 `.name` 生效，但可能导致运行时路由找不到工具，issue #1803）。
   - 给 async-only 工具挂同步包装 `_ensure_sync_invocable_tool`；给 `write_file` 的 description 追加基于模型 `max_tokens` 的预算提示（克隆工具，不污染模块单例）。
   - 另外按条件追加内置工具（MCP、subagent、computer tools、vision 等），最终返回列表绑定给模型。
3. **内置 `cua` 例外**：`computer_*` 工具不是走 `tools:` 配置条目，而是 `include_computer_tools=True` 时由 `build_computer_tools(config, ...)` 动态构建并按风险分层暴露（见 `tools.py:278-288`）。`browser_automation` 则是正常的 `tools:` 条目（`use: ...browser_navigate_tool` 等）。

#### 调用

1. LLM 返回 tool_call → LangChain `BaseTool` 执行对应函数。
2. 函数内部用 `get_app_config().get_tool_config("<tool_name>")` 取自己的配置对象，从 `config.model_extra` 读 `api_key` / `base_url` / `max_results` 等；`api_key` 统一走 `provider_credentials.resolve_api_key`（配置值 → 环境变量回退）。
3. 构造 HTTPX 客户端（在事件循环外做 TLS 初始化）调用外部 API，按社区约定校验结构、筛 URL、规范化，返回字符串或 `(content, artifact)`。
4. 失败时返回脱敏后的错误文本，不泄露查询、URL、凭证。

### 4.5 沙箱 provider 的加载与使用

#### 加载

1. **配置**：`sandbox.use` 支持三种写法：
   - 注册短 ID：`aio` / `boxlite` / `e2b` / `tenki` / `vefaas` / `opensandbox` / `boxd` / `local`；
   - 规范工厂路径：`deerflow.community.boxlite:BoxliteProvider`；
   - 历史别名：`deerflow.community.boxlite.provider:BoxliteProvider`（`class_path_aliases`）。
   未注册的自定义路径（合法的 `pkg.mod:Class`）也允许直通。
2. **SDK-free 目录**（`sandbox/catalog.py`）：模块导入时**不 import 任何 provider 模块或第三方 SDK**。`_BUILTIN_SANDBOX_DESCRIPTORS` 用惰性字符串保存 `factory`、`validate_config`、`probe_readiness`；`resolve_sandbox_factory_path(use)` 把短 ID/别名映射成规范路径，不合法抛 `ValueError`；`resolve_sandbox_capabilities(sandbox_config)` 返回预构造能力（`supports_isolated_bash`、`supports_prewarm`、`lark_cli_runtime_mode`），用于工具/子代理装配等位于 asyncio 事件循环上的纯内存查询（未注册 provider 读已加载类的声明，否则告警并 fail-closed 过渡）。
3. **进程单例**（`sandbox/sandbox_provider.py` 的 `get_sandbox_provider()`）：
   - 先无锁快路径读缓存；冷启动时在锁外 `resolve_class(factory_path, SandboxProvider)` 并构造实例（导入和构造函数属于插件代码，不能持锁执行，避免重入死锁和长时间阻塞）；
   - 加锁安装单例，安装竞争失败者立刻 `shutdown()` 自清理（如 AioSandboxProvider 的 idle-checker 线程）；
   - 提供 `reset_sandbox_provider()` / `shutdown_sandbox_provider()` 清理缓存；Gateway lifespan 通过 `hold_sandbox_shutdown_ownership()` 声明由宿主负责优雅关停（先 drain in-flight run 再 shutdown），此时 provider 不装 SIGTERM/SIGINT handler。

#### 契约与运行

- `SandboxProvider`（ABC）必须实现：`acquire(thread_id, user_id)`、`get(sandbox_id)`、`release(sandbox_id)`；返回的 `Sandbox` 对象提供命令执行、文件读写、上传/下载等操作。另有大量带默认实现的可选能力：`acquire_async`（默认 `asyncio.to_thread` 包同步实现）、`get_scoped`（身份感知、失败关闭）、`acquire_instance`/`report_failure`/`release_instance`（实例恢复）、`sync_agent_skills`（skills 投影上传）、`delete_thread_storage`、网络策略事件接口、能力声明开关（`supports_isolated_bash`、`uses_thread_data_mounts`、`supports_agent_skill_isolation` 等）。
- **使用链路**：`bash` / `read_file` / `write_file` 等沙箱工具（`sandbox/tools.py`，由 `tools:` 配置中的 `deerflow.sandbox.tools:bash_tool` 等挂载）在调用时：
  1. 从 runtime 解析 `thread_id`、`user_id`，做执行授权检查；
  2. `provider = get_sandbox_provider()`；
  3. 若 `state["sandbox"]` 已有 sandbox_id：`get_scoped()` 验证归属，失败则 `acquire()` 重新获取；有 lease owner 时走 `SandboxLeaseManager.reuse_or_acquire()`（支持 fork 复用、引用计数）；
  4. `provider.get(sandbox_id)` 拿到 `Sandbox` 执行命令/文件操作；run 结束（`after_agent`）时释放回预热池或销毁。
- 配置修改 `sandbox.use` 属于 startup-only，必须重启 Gateway。

### 4.6 知识库 provider 的加载与使用

知识库有**两条加载路径**，最终统一到 `RetrievalProvider` 契约（`deerflow/knowledge/contract.py`）：

#### 路径 A：Legacy 工具路径（RAGFlow / LightRAG）

- 配置 `tools:` 里 `use: deerflow.community.ragflow.tools:knowledge_search_tool`（或 lightrag）。
- `deerflow/knowledge/providers.py` 的常量登记了这三个路径：`RAGFLOW_KNOWLEDGE_TOOL`、`LIGHTRAG_KNOWLEDGE_TOOL`、`GENERIC_KNOWLEDGE_TOOL`。
- 运行时 `resolve_knowledge_provider(app_config, tool_name=...)` 检测到 `use == RAGFLOW_KNOWLEDGE_TOOL` 就直接 `from deerflow.community.ragflow.provider import RAGFlowKnowledgeProvider` 并以 `RAGFlowKnowledgeProvider(app_config)` 构造；能力来自 `ragflow/formatting.py` 的 `CAPABILITIES`。

#### 路径 B：Extension 注册路径（推荐，供第三方扩展）

1. 启动时 `load_extensions(specs)`（`extensions/loader.py`）遍历 `config.yaml` 的 `plugins:`，对每项 `resolve_variable(spec.use)` 找到 `install()` 入口并调用；默认 fail-open（坏的扩展跳过并记 diagnostic），`required: true` 则 fail-closed 中止启动。
2. 扩展在 `install()` 中调用 `registry.knowledge_provider(name, provider)`（`extensions/registry.py`）注册实例：
   - 名称校验（小写标识符、`ragflow`/`lightrag` 为保留名、不允许重名）；
   - `validate_provider(provider)` 校验 `capabilities` 是 `KnowledgeCapabilities`、至少支持一个操作、声明支持的每个操作对应的方法必须是 `async def`。
3. 配置里 `tools:` 写通用工具 `use: deerflow.knowledge.tools:knowledge_search_tool`，并在条目 extra 里用 `provider: <name>` 指向注册名（可选 `knowledge_entries_search` / `entity_relations_search` 等操作）。

#### 运行时执行链

`deerflow/knowledge/tools.py` 的 `execute_knowledge_search`：

1. 拒绝空 query；从 runtime context 读 `KNOWLEDGE_SCOPE_RUNTIME_KEY` 得到本轮知识范围 scope，`mode == "disabled"` 直接返回错误。
2. 取 `app_config`（context 中没有则 `get_app_config()`）和本轮 extensions（`resolve_run_extensions(context)`）。
3. 若有 scope，先 `get_knowledge_capabilities(app_config, extensions)` 计算所有已配置工具能力的**交集**，再 `validate_scope_capabilities` 校验 scope 是否被支持（不支持就抛错，**不降级**）。
4. `resolve_knowledge_provider` 取到 provider → `search_provider`：
   - 按操作裁剪能力 `operation_capabilities`，无 `search` 能力则拒绝；
   - 构造 `KnowledgeRequestContext(user_id, agent_name, scope, authenticated_user_id)`；
   - 有 `search_scoped` 就用 context 调用，否则 `selected` 模式必须报错（不能忽略范围）；再否则调 `provider.search(query)`；
   - 返回值经 `RetrievalResult.model_validate` 强校验后才变成模型可见证据。
5. `format_result` 生成带引用/artifact 的输出；异常统一捕获，日志只记类型，返回脱敏错误文本。

### 4.7 Extension Registry：其他形态的 provider 注册

`plugins:` 扩展机制是“可扩展 provider”的通用入口之一：`ExtensionRegistry` 支持注册 `knowledge_provider`（知识库）、`workspace_search`（唯一异步 search 实现）、`run_event_store`（事件存储 backend）、`document_converter`（通过 `registry.capability(DocumentConverterRegistry)` 句柄）、`middlewares`、`task_lifecycle`、`system_model_observer`、`agent_assembly_observer`、`context_compaction_observer`、`service`、`routers` 以及 full-stack `plugin`（含浏览器模块/资产、`BackendAction`、`ModelTool`）；不同能力有各自校验规则（如 workspace search 要求唯一的异步 `search` 方法）。注意：`authz`、`guardrails`、模型、工具、沙箱等核心 provider 是通过 `config.yaml` 各自的 `use:` 字段挂载的，不经过 `ExtensionRegistry`。扩展在启动期注册一次，运行期通过 `get_loaded_extensions()` / `resolve_run_extensions(context)` 读取。

### 4.8 加载方式对比

| 类型 | 导入时机 | 实例形态 | `use:` 指向 | 配置何时生效 | 生命周期 |
|---|---|---|---|---|---|
| 搜索/抓取/浏览器/CUA/jsonify 工具 | 每次 `get_available_tools()` 装配（`import_module` 缓存后是 O(1)） | 模块级 `@tool` 对象（进程单例）；cua 按需构建 | `BaseTool` 对象 | 热更新，下一请求生效 | 无状态或内部会话表（如 browser_automation 按 thread LRU） |
| 沙箱 provider | 首次 `get_sandbox_provider()` | `SandboxProvider` 子类单例 | `SandboxProvider` 类 | 改 `sandbox.*` 需重启 | Gateway 托管：预热池、租约、shutdown |
| 知识库 provider（legacy） | 每次执行检索时解析 | `RAGFlowKnowledgeProvider` 按配置构造 | 专用工具路径 | 工具条目热更新 | 无状态（HTTP client） |
| 知识库 provider（extension） | 进程启动 `load_extensions()` | 扩展 `install()` 内注册的实例 | `install()` 函数 `plugins:` | 需重启 | 与进程同生命周期 |
| 其他能力（authz/guardrails/模型等） | 首次使用时 `resolve_variable`/`resolve_class` 或启动时 | 单例或每次构造 | 对应配置段 `use` | 多为热更新，部分 startup-only | 视能力而定 |

### 4.9 常见排错对照

| 现象 | 原因 | 处理 |
|---|---|---|
| 启动/装配时报 `Could not import module ... Missing dependency 'xxx'` | `use:` 指向的模块依赖未安装 | 按提示 `uv add/pip install` 后重启 |
| `... doesn't look like a variable path` | `use:` 多了/少了冒号、前导点、空白等 | 改成 `pkg.mod:symbol` 形式 |
| `Module ... does not define a ... attribute/class` | 符号名拼错，或只存在于子模块未在 `__init__` 导出 | 检查目标模块实际定义，`__init__.py` 是否 re-export |
| `... is not an instance of BaseTool` / `not a subclass of SandboxProvider` | 契约不匹配（拿函数当类、拿普通对象当工具等） | 对齐目标符号的形态 |
| 日志提示 `Tool name mismatch` | `tools[].name` 与工具自身 `.name` 不一致 | 让 `name` 与工具注册名一致 |
| 修改 `sandbox.use` / `plugins` 后无效果 | startup-only 字段，进程单例或启动注册表已缓存 | 重启 Gateway |
| 知识库工具报 "Invalid knowledge tool configuration" | provider 未在 extension 注册，或未声明该 operation 能力 | 检查 `plugins:` 是否成功加载、`capabilities` 是否包含该操作 |

---

## 五、Provider 能否在启动后从 Web 页面动态启用（补充）

> 源码位置：`backend/app/gateway/routers/capabilities.py`、`backend/app/gateway/capabilities.py`、`backend/app/gateway/routers/mcp.py`、`backend/app/gateway/routers/agents.py`、`backend/app/gateway/routers/features.py`、`backend/app/gateway/routers/knowledge.py`、`backend/app/gateway/routers/plugins.py`、`backend/packages/harness/deerflow/config/extensions_config.py`、`backend/packages/harness/deerflow/config/reload_boundary.py`、`backend/packages/harness/deerflow/config/plugin_settings.py`、前端 `frontend/src/components/workspace/capabilities/`、`frontend/src/components/workspace/agents/agent-settings-dialog.tsx`。

### 5.1 结论速览

**`community/` 下这些 provider（tavily/exa/browser_automation/ragflow/boxlite 等）不能在 Web 页面上直接"安装/切换/启用"**——它们的 `use:`、`tools:`、`sandbox:`、`knowledge_base:` 配置只在运维控制的 `config.yaml` 里，Web UI 没有编辑 `config.yaml` 中这些段的接口。但存在几类**间接的、部分的动态能力**，以及一条**只需改文件即可热生效（无需重启）**的路径：

| 对象 | Web 页面能否动态启用/切换 | 生效方式 |
|---|---|---|
| 搜索/抓取/浏览器/CUA/jsonify 等工具 provider（`config.yaml` 的 `tools:`） | ❌ 不能安装/切换 provider；✅ 可在「自定义 Agent 设置」里按 `tool_groups` 白名单动态开/关某个 agent 能看到的分组 | 改 `config.yaml` 后热重载、下一请求生效；或通过 Agent API 改 `tool_groups` |
| 沙箱 provider（`sandbox.use`） | ❌ 完全不能；Web 页面无入口 | 改 `config.yaml` 后必须重启 Gateway（startup-only 单例） |
| 知识库 provider（`ragflow`/`lightrag`/extension） | ❌ 不能切换 provider；✅ 开启 `scope_selection_enabled` 后可在聊天里动态选数据集/文档 scope | provider 来自 `config.yaml`/`plugins:`；scope 选择走 `/api/knowledge/*` |
| 全栈扩展（`plugins:` 加载的 extension，可注册知识库 provider 等） | ⚠️ 「扩展」tab 只读展示已加载的扩展和文档，无启用开关 | `plugins:` 在 `config.yaml`，启动 `load_extensions()` 加载一次，改动需重启 |
| CUA（`cua` 包） | ⚠️ 仅能在能力中心触发 `cua-driver` 运行时的安装 | `computer_use.enabled`、`hitl_approval` 等仍在 `config.yaml`，改后按热重载/重启规则 |
| MCP / 预置 business 插件 / Lark / 技能 | ✅ **可以在能力中心动态安装、启用、停用** | 写 `extensions_config.json` + 重载 + 缓存重建，无需重启 |

一句话：**Web 页面动态管理的是 `extensions_config.json` 管辖的 MCP / 技能等集成，而不是 `config.yaml` 管辖的 community provider**；但 community provider 的普通配置（`tools:` 等）通过文件热重载可以在不改代码、不重启进程的情况下生效。

### 5.2 Web 页面上真正能动态操作的地方

#### （1）能力中心（`/workspace/capabilities`，UI 名「能力中心/工具与集成」）

三个 tab：

- **插件（plugins）**：展示并管理 MCP server、内置 business 插件（`BusinessAdapter`）、Lark（`LarkAdapter`）、Computer Use（`ComputerUseAdapter`）。管理员可在 deployment scope 安装/停用，普通用户可管理自己的 user scope MCP（personal MCP）以及打开 OAuth 连接。
- **扩展（extensions）**：展示 `config.yaml` `plugins:` 加载的全栈扩展（`GET /api/plugins`），以及扩展自带的前端页面/文档；「已启用/已停用」只读展示，没有启用开关（`plugin_settings()` 明确注释 *no runtime override*，settings 只取扩展 manifest 的 `defaults`）。
- **技能（skills）**：技能启停走 `extensions_config.json` 的 `skills` 状态，动态生效。

#### （2）自定义 Agent 设置对话框

`agent-settings-dialog.tsx` 中可编辑并保存：

- `tool_groups`：工具分组白名单（分组名来自 `config.yaml` 里各 `tools[].group`，由 `GET /api/agent-tool-groups` 返回）；
- `skills`、`mcp_plugins`、`knowledge_scope`、`allowed_subagents`。

保存走 `PUT /api/agents/{name}`（需要 `agents:write` 权限），写入该 agent 的 `config.yaml`。下一次装配时 `deerflow/tools/tools.py` 的 `_select_tool_configs()` 会按 `groups` 过滤 `config.yaml` 里已配置的工具条目，因此**「已在 `config.yaml` 中配置的工具分组」可以被按 agent 动态打开或关闭**。它不能新增一个 `config.yaml` 里根本不存在的 provider，也不能切换 provider 实现。

#### （3）聊天中的知识库 scope 选择

当 `config.yaml` 的 `knowledge_base.enabled: true` 且 `knowledge_base.scope_selection_enabled: true`，并且知识库 provider 支持 `catalog` + `dataset_filter` 能力时，`/api/features` 返回 `knowledge_base.scope_selection_enabled=true`，聊天输入框出现知识库范围选择器；用户每轮可选「全部 / 选定数据集·文档」，由 `GET /api/knowledge/capabilities`、`/api/knowledge/retrieval-catalog/datasets` 等接口提供（`backend/app/gateway/routers/knowledge.py`），运行时写进 `KNOWLEDGE_SCOPE_RUNTIME_KEY` 影响本轮检索。这仍然是在**已配置好的 provider** 上动态收窄检索范围，而不是启用一个新 provider。

#### （4）Computer Use 面板

能力中心里的 Computer Use 卡片可显示 `computer_setup_status()` 的 blockers/权限状态，并在满足条件时触发 `computer_install` 驱动的安装（`ComputerUseAdapter.install` → `install_cua_driver()`）。但 `computer_use.enabled: true`、`hitl_approval.enabled: true`、`computer_session_start` 加入 `always_ask_tools` 等**都必须由管理员在 `config.yaml` 配置**；未满足时页面只给出提示文案（`frontend/src/core/capabilities/copy.ts`）。

### 5.3 动态启用的具体操作与原理（以 Web 能做的 MCP 为例）

操作步骤（能力中心 → 插件）：

1. 管理员登录 → 进入 `/workspace/capabilities?tab=plugins`；
2. 搜索目录里的某个插件（`GET /api/capabilities/catalog` 读取 `deerflow/capabilities/builtin.json` 的 `PluginManifest` 清单，**只是元数据，不加载可执行代码**）；
3. 点安装/启用 → 前端 `POST /api/capabilities/installations`，body 为 `{plugin_id, name, configuration, scope: "deployment" | "user"}`；`scope=deployment` 需要管理员；
4. 后端 `capabilities.py` 用 `registry.get(manifest.adapter)` 找到适配器（`MCPAdapter` / `BusinessAdapter` / `LarkAdapter` / `SkillAdapter` / `ComputerUseAdapter`），调用 `adapter.install(...)`；
5. `MCPAdapter.install` 把配置包装成 `McpConfigUpdateRequest` 后调用 `mcp.create_mcp_servers()`；其 worker 线程在 `extensions_config_write_lock` + 文件锁下：
   - 读原始 `extensions_config.json`（保留未认识的字段/不格式化覆盖）；
   - 校验候选配置 `validate_raw_extensions_config`；
   - 用 `plan_mcp_lifecycle` 计算生命周期账本 `LIFECYCLE_KEY` 并写入；
   - `atomic_write_extensions_config()` 原子落盘（临时文件 + fsync + rename）；
   - `reload_extensions_config()` 刷新进程内缓存；
   - 返回 `prepare_mcp_reconciliation` 信息，由外部 drained 流程重建/退役 MCP 工具缓存与会话池（`GET /api/mcp/config`、`PUT /api/mcp/config`、`POST /api/mcp/config/servers`、`PATCH /api/mcp/config`（单独启停某 server）、`DELETE /api/mcp/config/servers/{name}`）；
6. 下一轮 `get_available_tools()` 读取 `get_cached_mcp_tools()`，新启用的 MCP 工具自动绑定给模型。停用同理（`enabled: false` + 缓存刷新）。

**原理要点**：MCP 配置是**数据**（命令、URL、headers 等），不是 Python import 路径，且写入的是**明确可被 API 管理的 `extensions_config.json`**；每次修改都需要树外协调（生命周期账本 + 缓存/会话重建），因此有专门的 MCP 运行时与路由来处理，能够在不停进程的情况下增删启停。

### 5.4 为什么 community provider 不能从 Web 页面动态启用

1. **代码执行边界**：`config.yaml` 的 `tools[].use`、`sandbox.use`、一个 `plugins:` 条目都是 `模块路径:符号名`，加载时会 `importlib.import_module()` 并可能执行构造函数/`install()`（`SandboxProvider` 构造、extension `install()` 拥有 Gateway 权限）。如果让 API 能写这些字段，就等于让 API 调用者获得任意 Python 导入与执行能力。因此仓规明确规定：**扩展只从 `config.yaml` 的 `plugins:` 加载，不能放进 API 可写的 `extensions_config.json`**（见根 AGENTS.md「Extensions are operator-controlled code」）。community provider 的 `tools:`/`sandbox:` 同属 `config.yaml`，因此只由运维在文件系统上控制。
2. **没有对应的写接口**：Gateway 中没有编辑 `config.yaml` 的 REST 路由；所有 `atomic_write_*` 写操作集中在 `extensions_config.json`（MCP、skills、personal MCP）和用户数据（skills 目录、USER.md、artifacts 等）。`config.yaml` 只被读取（`get_app_config()`）。
3. **启动期状态**：`sandbox.use` 解析成进程单例，`plugins` 的 `load_extensions()` 只在 `create_app()` 跑一次，这些属于 `reload_boundary.py` 的 `STARTUP_ONLY_FIELDS`，即使手动改了文件也不会在运行中切换。
4. **能力中心目录不是 provider 注册表**：`builtin.json` 的 `PluginManifest.kind` 只有 `mcp`/`cli`/`native`，`adapter` 也只对应那 5 个适配器；没有 "community provider" 适配器，UI 自然不会出现相关开关。

### 5.5 想在运行中启用 community provider，实际可用的方式

| 方式 | 操作 | 是否需重启 | 适用 |
|---|---|---|---|
| 直接编辑 `config.yaml` 的 `tools:` 条目（新增/替换 `use:` 或改 provider 参数） | 改文件保存，Gateway 在下次 `get_app_config()` 时检测到 mtime/内容签名变化，重建 `AppConfig` | 否，下一请求生效 | 搜索/抓取/浏览器/CUA/jsonify 等工具型 provider 的增删改；`knowledge_base.enabled` 等普通开关 |
| 通过 Agent API 改 `tool_groups` | `PUT /api/agents/{name}`，或 Web 的 Agent 设置对话框 | 否 | 在不同自定义 agent 间动态开启/关闭已配置的某个工具分组 |
| 改 `config.yaml` 的 `sandbox.use`、`sandbox.*` | 改文件后重启 Gateway | 是 | 切换沙箱 provider（AIO/BoxLite/E2B/Tenki...） |
| 改 `config.yaml` 的 `plugins:` | 改文件后重启 Gateway | 是 | 安装/卸载 extension 型 provider（含注册知识库 provider 的扩展） |
| 把外部能力包装成 MCP server | 在能力中心安装该 MCP（写 `extensions_config.json`） | 否 | 想获得 Web 动态启停体验时的通用做法；但它是 MCP 工具，不是社区目录中的原生 provider |
| Operator CLI 管理扩展 | `deerflow/extensions/manager.py` 负责安装扩展包（uv/pip 包、版本校验），再在 `config.yaml` 配 `plugins:` 并重启 | 是 | 安装新扩展包本身 |

> 注意：Web 页面不能"从零安装"一个 community provider 的 Python 依赖；例如启用 `boxd` 需要先 `pip install "deerflow-harness[boxd]"` 或设置 `UV_EXTRAS`（见各包 README），再改 `sandbox.use` 并重启。

### 5.6 三条动态路径的原理对比

```
① config.yaml 热重载（工具型 provider）
   文件修改 → get_app_config() 比对 mtime/签名 → 新 AppConfig → 下次 get_available_tools()
   → resolve_variable(cfg.use, BaseTool)（模块已缓存时 O(1)）→ 新工具列表绑定给模型

② MCP 动态管理（Web 能力中心）
   POST /api/capabilities/installations → Adapter → mcp router
   → 锁内：读取 → 校验 → plan_mcp_lifecycle → 原子写 extensions_config.json → reload_extensions_config()
   → 锁外 drained 流程：rebuild/retire MCP 工具缓存与会话池
   → 下次 get_available_tools() 读取 get_cached_mcp_tools() 得到新工具集合

③ 自定义 Agent 白名单（Web Agent 设置）
   PUT /api/agents/{name} → 写该 agent 的 config.yaml（tool_groups 等）
   → 下次装配 get_available_tools(groups=...) → _select_tool_configs() 按 tool.group 过滤
   → 仅改变暴露范围，不导入新的 provider
```

三条路径共同的边界：**配置变更只影响"下一次装配/下一次请求"**，已经在跑的 run 使用装配时拿到的工具与配置快照；`sandbox` 与 `plugins` 不在热重载范围内，必须重启。

### 5.7 常见误区

- ❌「能力中心能安装 community provider」→ 能力中心管理的是 MCP/business/Lark/skills/Computer Use 驱动；community provider 在 `config.yaml`。
- ❌「在 Web 里启用了某个 MCP，就等于启用了 `ragflow` / `tavily`」→ 两者是不同加载路径；MCP 工具来自 `extensions_config.json`，社区 provider 来自 `config.yaml` 的 `use:`。
- ❌「改 `tools:` 必须重启」→ 不需要，`get_app_config()` 热重载下一请求生效；只有 `sandbox.use`、`plugins:` 等 startup-only 字段需要重启。
- ❌「扩展 tab 里能看到某扩展就说明可一键启用」→ 扩展页仅展示 `plugins:` 加载结果与说明文档，启用需改 `config.yaml` 并重启。
- ❌「管理员能在界面点一下把沙箱换成 boxlite」→ 没有该接口；沙箱 provider 是启动期单例。

---

## 六、小结

- `community/` = 34 个可替换实现的集合，按 `config.yaml` 的 `use:` 路径插挂，围绕搜索、抓取、知识库、沙箱四条主线，外加浏览器自动化、Computer Use、数据集工具。
- **Provider** 是"固定契约 + 可换实现 + 配置选择"的角色；`use: module:Symbol` 是统一的挂载点。
- 命名带 `Provider` 后缀只是惯例，不代表分层；真正的区分要看它挂在哪个配置槽位、以及源码是实现了哪个契约/暴露了哪个工具名。
