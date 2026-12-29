# 029 - Python 扩展、插件与 full-stack 插件辨析

> 整理日期：2026-12-29。解决 DeerFlow 里三个容易混淆的词：**Python 扩展（extension）**、**full-stack 插件（plugin）**、以及能力中心页面里的**“插件”tab**。相关笔记：026（可扩展机制全景）、027（Python 扩展机制深度详解）、028（扩展相关包地图）。

---

## 一、一句话结论

| 名词 | 本质 | 加载方式 | 是否为“可安装单元” |
| --- | --- | --- | --- |
| **Python 扩展**（extension） | 独立 Python 包，入口 `install(registry, config)` | `config.yaml` 顶层 `plugins:`（运维控制、启动时加载一次、需重启） | ✅ 是，依赖管理/安装/启停/卸载由 `ExtensionManager` 管理 |
| **full-stack 插件**（full-stack plugin） | Python 扩展在 `install()` 里调用 `registry.plugin(PluginContribution(...))` 注册的**一种贡献** | 依附于 Python 扩展；宿主提供 `/api/plugins` 与页面宿主路由 | ❌ 不是独立安装单元，必须由扩展注册 |
| **能力中心“插件”tab** 中的条目 | `deerflow/capabilities/builtin.json` 里的 `PluginManifest` 目录项（MCP / business / Lark / Codex 类适配器） | `extensions_config.json` + `AdapterRegistry` 适配器动态安装 | ✅ 但安装的是配置数据或触发适配器动作，**不走 Python 扩展加载** |

最容易踩的坑：**配置文件里的 `plugins:` 加载的其实是“Python 扩展”**，而界面上“插件”页管理的却是 MCP/技能等能力目录。名字撞车是历史命名造成的。

---

## 二、Python 扩展（Python extension）

### 2.1 定义

一个独立发布的 Python 包（PyPI / Git URL / 本地目录快照），通过 `pyproject.toml` 的 entry point 暴露 `install(registry, config)`：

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

```python
from collections.abc import Mapping
from typing import Any
from deerflow_extension_api import ExtensionRegistry, extension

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

### 2.2 关键特征

- **挂载**：`config.yaml` 顶层 `plugins:`（`ExtensionSpec{use, config, enabled, required, name, package, host_access, table_prefix}`）；Gateway `create_app()` 启动时 `load_extensions()` 读取，属于 startup-only，**改动需重启**。
- **依赖契约**：只能依赖 `deerflow-extension-api`（契约包），不应 import `deerflow.*` 内部实现。
- **信任模型**：扩展代码以 Gateway 权限运行，是**受信任代码，不是沙箱**。
- **可注册的贡献**（`ExtensionRegistry`）：
  - `middlewares`、`task_lifecycle`、`system_model_observer`、`agent_assembly_observer`、`context_compaction_observer`
  - `knowledge_provider`、`workspace_search`
  - `run_event_store`、`document_converter`（经 `registry.capability(...)` 句柄）
  - `service`、`routers`
  - `plugin`（即 full-stack 插件贡献，见第三节）
- **安装与管理**：`make extension-install/upgrade/enable/disable/remove/list`（底层 `deerflow extensions ...`），事务修改 `backend/pyproject.toml`、`backend/uv.lock`、`config.yaml` 的 `plugins:` 块与源码快照，安装不自动重启。
- **例子**：`examples/deerflow-extension-example` —— 只注册了 middleware、task lifecycle、system-model observer、service、routers，**没有** `registry.plugin(...)`，是纯后端 Python 扩展。

### 2.3 它解决什么问题

把“不影响 agent loop 核心、但需要接入宿主运行时”的能力做成独立可发布包：
观察/包装模型与工具调用、接入新知识库/文档转换器/事件存储、拉起后台服务、挂 HTTP 路由等，同时不和宿主内部实现耦合。

---

## 三、full-stack 插件（full-stack plugin / `PluginContribution`）

### 3.1 定义

它是 Python 扩展在 `install()` 中调用 `registry.plugin(PluginContribution(...))` 注册的**一个全栈贡献**：

```python
registry.plugin(PluginContribution(
    namespace="community.bookmarks",
    title="会话书签 / Bookmarks",
    description="...",
    enabled=enabled,
    frontend=BrowserAssets("bookmarks.v1", Path(__file__).parent),        # 浏览器页面/资产
    backend=tuple(
        BackendAction(name, store.handler(name))
        for name in ("save", "search", "get", "rename", "delete")
    ),                                                                     # 后端动作
    tools=(
        ModelTool(
            "search_bookmarks",
            "Search the current user's saved conversation bookmarks by literal text. ...",
            {"type": "object", "properties": {"query": {"type": "string", "maxLength": 200}}, "required": ["query"], "additionalProperties": False},
            search,
        ),
    ),                                                                     # 模型工具
))
```

### 3.2 宿主为它提供什么

| 贡献部分 | 宿主能力 |
| --- | --- |
| `frontend`：`BrowserModule`（内联 ES module）或 `BrowserAssets`（包内 `ui_manifest.json` + 静态文件） | 加载/校验资产并计算 revision；`GET /api/plugins` 返回描述与公开设置；`GET /api/plugins/modules/{module}/{sha256}.mjs`、`/api/plugins/{ns}/assets/{revision}/{path}` 提供代码与资源；前端把 `surfaces`（页面）挂到 `/workspace/extensions/{namespace}/{surface_id}`（可带侧边栏 `navigation`），把 `conversationActions` 挂到对话菜单/工具栏；宿主提供 `callBackend`、`openConversation(threadId)` 等上下文服务 |
| `backend`：`BackendAction(name, handler)` 列表 | `POST /api/plugins/{namespace}/actions/{name}`；宿主注入认证 `principal`、公开 `settings`、`ActionContext`（含 `agent_runs`）以及 `interaction: "session" | "other"`；动作上限 256 KiB 输入、30s 超时 |
| `tools`：`ModelTool(name, description, input_schema, handler, group="extensions")` | 自动进入 `get_available_tools()` 普通装配（命名空间化名称 `ext_*`、group 过滤、schema 校验、输入 256 KiB / 输出 64 KiB / 30s 超时、普通工具授权链）；支持 `PluginToolResult(content, artifact)`（`response_format="content_and_artifact"`） |
| `fields`：`SettingsField` | 非秘密部署期字段；`PluginContribution.enabled` 生成 `enabled` 设置默认值；浏览器只看到 `enabled` 与 `public_fields`；**无在线配置覆盖 API** |
| 展示文档 | `deerflow-extension.json`（id/category/locales title/description/usage 等）由宿主读取，能力中心「扩展」tab 只读展示 |

### 3.3 关键特征

- **不是独立安装单元**：必须由 `plugins:` 加载的 Python 扩展调用 `registry.plugin(...)` 注册；没有 `install()` 就没有插件。
- **“full-stack”含义**：后端 Python + HTTP 动作 + 模型工具 + 浏览器页面/资产 + 对话动作，全在同一个受信任扩展包里；宿主不变更前端代码、不重编译镜像即可挂载页面（只要宿主支持该插件契约）。
- **`enabled` 双层开关**：外层 `plugins[].enabled` 控制包是否加载；`config.enabled`（传给插件的 `PluginContribution.enabled` 默认值）控制插件贡献是否启用。
- **边界**：页面与 Python 后端同属受信任部署代码（Shadow DOM 只是样式隔离）；浏览器不能提交任意路径/导入字符串/远端 URL；后端动作必须自己基于 `principal` 做业务授权；`settings` 不是配置覆盖存储也不是密钥库。
- **例子**：`examples/deerflow-extension-bookmarks` —— BrowserAssets 页面 + conversation action + 5 个 BackendAction + 只读 `search_bookmarks` ModelTool + SQLite 按用户隔离数据。

### 3.4 既然已经有 Python 扩展，为什么还要 full-stack 插件？“贡献”到底解决了什么？

#### 3.4.1 “贡献（contribution）”是什么意思

在 DeerFlow 里，“贡献”是 **extension 通过 `ExtensionRegistry` 交给宿主的一段声明式描述**，而不是直接命令宿主“帮我渲染页面/调用接口”：

```python
registry.plugin(PluginContribution(
    namespace="community.bookmarks",
    title="会话书签",
    frontend=BrowserAssets("bookmarks.v1", Path(__file__).parent),
    backend=(BackendAction("save", handler), ...),
    tools=(ModelTool("search_bookmarks", ..., schema, handler),),
))
```

宿主把它收进 `LoadedExtensions.plugins`，再由**宿主自己的通用代码**消费：

| 宿主通用消费者 | 消费内容 |
| --- | --- |
| `extensions/registry.py::plugin()` | 校验并接收 `PluginContribution`（namespace、browser module、action 名、tool schema、assets 等） |
| `extensions/plugin_tools.py::build_plugin_tools()` | 把 `ModelTool` 并入普通工具装配（命名空间化名称、group 过滤、schema/大小/超时限制） |
| `app/gateway/routers/plugins.py` | 根据描述暴露 `/api/plugins`、提供浏览器模块/资产、分发 `BackendAction`、读 diagnostics |
| `frontend/src/core/extensions/` | 根据描述动态加载模块、挂载页面、插入对话动作 |
| `extensions/browser_assets.py` / `documentation.py` / `plugin_settings.py` | 浏览器资产校验与哈希、`deerflow-extension.json` 文档、部署期设置默认值 |

所以“这个贡献有什么用” = **它是一个宿主能识别的全栈扩展描述，宿主因此可以自动地、通用地把它变成一个完整功能（页面 + 动作 + 工具 + 设置）**，而不是每个功能都要去改宿主代码。

#### 3.4.2 只有 Python 扩展时缺什么

Python 扩展解决的是“**代码能接入宿主运行时**”，其 `ExtensionRegistry` 提供的后端贡献是：

- `middlewares`、`task_lifecycle`、`system_model_observer`、`agent_assembly_observer`、`context_compaction_observer`
- `knowledge_provider`、`workspace_search`
- `run_event_store`、`document_converter`
- `service`、`routers`

但对“一个面向用户的全栈功能”来说，还缺三块通用机制：

| 功能需要 | 只有 Python 扩展时 | full-stack 插件补上什么 |
| --- | --- | --- |
| **浏览器 UI**（页面、对话菜单动作、侧边栏入口） | 可以用 `registry.routers` 提供 HTTP API，但宿主前端**不会知道**有这个页面；要加 UI 必须改 `frontend/src` 并重新构建宿主 | 扩展包自带 `BrowserModule` 或 `BrowserAssets`（ES module + `ui_manifest.json`），宿主按内容哈希提供资源，并通过通用宿主页面 `/workspace/extensions/{namespace}/{surface_id}` 动态挂载；`conversationActions` 自动进入对话工具栏/菜单 |
| **用户态后端动作**（保存/搜索/删除等） | 要自己写 `APIRouter`，自己处理认证、CSRF、viewer 校验、参数大小/超时、向业务层传 principal | `BackendAction` 统一走 `POST /api/plugins/{namespace}/actions/{name}`，宿主注入认证后的 `principal`、公开设置、`ActionContext`（含 `agent_runs`），统一限制 256 KiB 输入 / 30s 超时；前端有 `callBackend` 封装 |
| **给模型的工具** | `ExtensionRegistry` 里**没有**任意注册模型工具的方法（除非走 MCP 或改核心） | `ModelTool` 自动进入 `get_available_tools()` 普通装配链：命名空间化工具名、group 过滤、JSON Schema 校验、输入 256 KiB / 输出 64 KiB / 30s、宿主工具授权、`content_and_artifact` 结果 |

此外还补上了：

- **显式交付契约**：`SettingsField`（部署期非秘密设置，浏览器只看到 `enabled` 与 `public_fields`，无在线覆盖存储）、`deerflow-extension.json` 文档、`PluginContribution.api_version == 1`（旧宿主 `registry.plugin()` 返回 `False`，扩展可显式报错而不是静默缺功能）；
- **统一的信任边界**：浏览器不能提交任意路径、导入字符串或远端 URL；资产由宿主按 manifest 校验并快照；页面路由由 namespace + surface id 生成。

#### 3.4.3 没有它会怎样：以 bookmarks 为例

如果没有 `PluginContribution`，要实现“会话书签”：

- **后端**：在 `app/gateway/routers/` 加专用 router、在 `tools/` 加 `search_bookmarks` 工具、再加权限/CSRF/参数校验；
- **前端**：在 `frontend/src` 加书签页面、路由、侧边栏入口、对话菜单项、API 调用层；
- **宿主**：每次改动都要重新构建镜像/前端，功能强耦合在主仓库代码里。

使用 full-stack 插件后，`deerflow-extension-bookmarks` 一个包内即可完成：

- `BrowserAssets` + `ui_manifest.json` 提供 `My bookmarks` 页面和“Bookmarks → Save last answer”菜单动作；
- 5 个 `BackendAction`（save/search/get/rename/delete）走宿主统一动作路由；
- 1 个只读 `ModelTool search_bookmarks` 自动进入模型工具链，按登录用户的数据范围搜索；
- SQLite 存储与 `owner = principal.user_id` 隔离都在插件里；
- 宿主的 `frontend/src`、`app/gateway/routers/` **没有一行书签专用代码**。

#### 3.4.4 结论：载体与扩展点

- **Python 扩展**是安装/运行载体：决定“宿主能不能加载并运行你这段受信任 Python 代码”（`plugins:`、`install()`、重启生效）；
- **full-stack 插件**是这个载体内部用来交付“**面向用户的全栈功能**”的标准扩展点：宿主据此通用地提供 UI 页面 + 对话动作 + 认证后端动作 + 模型工具 + 部署设置。

所以两者不是替代关系：纯后端能力（中间件、观察者、知识库 provider、事件存储、文档转换器等）用普通 Python 扩展贡献就够了；需要浏览器页面/对话入口/模型工具的一体化交付时，才使用 `PluginContribution`。这也是“full-stack”名字的含义——横跨 Python 后端、HTTP 契约、浏览器前端、模型工具与设置/文档，全部在同一个受信扩展包里，宿主无需为单个插件做定制改动。

---

## 四、两者的关系与区别

### 4.1 包含关系

```
Python 扩展（plugins: 加载的独立包，install(registry, config)）
├── 只注册后端贡献（middleware/observer/service/router/knowledge_provider/...）
│        → 纯后端扩展，例如 deerflow-extension-example
├── 注册 full-stack 插件贡献（registry.plugin(PluginContribution(...))）
│        → 带 UI 的扩展，例如 deerflow-extension-bookmarks
└── 两者同时存在（同一个包既注册 middleware 又注册 plugin，技术上完全允许）
```

- `PluginContribution` 是 `ExtensionRegistry` 的一个注册方法产物，**不是另一种安装机制**。
- 一个 Python 扩展可以注册多个 `PluginContribution`（要求 namespace 和 browser module 不重复，通常一个扩展对应一个）。反过来，不是所有 Python 扩展都需要 full-stack 插件：中间件观察者、知识库 provider、文档转换器等纯后端能力不需要页面。

### 4.2 对比表

| 维度 | Python 扩展（extension） | full-stack 插件（`PluginContribution`） |
| --- | --- | --- |
| 本质 | 独立 Python 包 + `install(registry, config)` 入口 | 扩展内注册的一种贡献（namespace + frontend/backend/tools/settings） |
| 加载路径 | `config.yaml` `plugins:` → `load_extensions()` → `resolve_variable(use)` | 扩展 `install()` 里 `registry.plugin(...)`；宿主在 `/api/plugins` 暴露 |
| 安装 | `make extension-install` / `deerflow extensions install` | 随所属扩展安装，无独立安装命令 |
| 前端能力 | 可以自己用 `registry.routers` 提供 API，但宿主不会自动提供 UI 槽位 | 宿主提供 `/api/plugins`、模块/资产服务、页面路由、对话动作槽、设置公开字段 |
| 后端能力 | `service`、`routers`、中间件、观察者、知识库/事件存储/文档转换器等 | `BackendAction`（经宿主统一 `/api/plugins/{ns}/actions/{name}` 调用） |
| 模型工具 | 通过其它机制自行暴露 | `ModelTool` 自动进入普通工具装配与授权链 |
| 开关 | `plugins[].enabled`（包加载） | `PluginContribution.enabled`（贡献启用）；两者叠加 |
| 需要的宿主要求 | 任何支持扩展加载的宿主 | 支持 full-stack plugin 契约的宿主（`registry.plugin()` 返回 `True`；旧宿主返回 `False`，扩展应显式报错） |
| 典型例子 | `deerflow-extension-example` | `deerflow-extension-bookmarks` |

---

## 五、易混淆项：能力中心的“插件”tab

能力中心（`/workspace/capabilities?tab=plugins`）里的“插件”是 UI 叫法，与上面的 `PluginContribution` **不是一回事**：

- 目录来源：`deerflow/capabilities/builtin.json` 的 `PluginManifest`（category：office/knowledge/research/business/development/custom；kind：mcp/cli/native；adapter 指向 5 个适配器之一）；
- 安装/启停走 `POST /api/capabilities/installations` → `AdapterRegistry`（`mcp` / `business` / `lark` / `skills` / `computer_use`）→ 写 `extensions_config.json`（MCP servers、skills 状态）或触发驱动安装；
- 可以在 Web 动态安装/启停（MCP 配置数据，写后重建工具缓存），**不是** `config.yaml` `plugins:` 的 Python 扩展；
- 不能贡献 Python 中间件/Router/Service，也不执行 `install(registry, config)`（除非它安装的是 MCP server，那是启动子进程或连 HTTP）。

而在能力中心的**「扩展」tab** 里看到的，才是 `config.yaml` `plugins:` 加载的 Python 扩展（只读展示 `deerflow-extension.json` 文档、状态、工具/动作；没有在线启用开关）。

---

## 六、对照总结与判断口诀

1. **看安装方式**：
   - 由 `make extension-install` / `config.yaml` `plugins:` 加载、需重启 → **Python 扩展**；
   - 能力中心点一下、写 `extensions_config.json`、动态生效 → **能力中心插件（MCP/技能等）**，不是 Python 扩展。
2. **看代码入口**：
   - 有 `@extension(...) def install(registry, config)` 的独立包 → **Python 扩展**；
   - 在 `install()` 里调用 `registry.plugin(PluginContribution(...))` → 该扩展同时贡献了一个 **full-stack 插件**；
   - 没有 `registry.plugin(...)` 只有 `registry.middlewares` 等 → 纯后端 Python 扩展。
3. **看能力**：需要浏览器页面 + 对话动作 + 后端动作 + 模型工具的一体化交付 → 用 full-stack 插件；只需要后端观察/路由/检索 → 普通 Python 扩展即可。
