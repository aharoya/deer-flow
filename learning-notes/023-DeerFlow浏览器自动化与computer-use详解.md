# 023 - DeerFlow 浏览器自动化与 Computer Use 详解

> 面向“做过 Playwright 爬虫、但还没看过 DeerFlow harness”的读者，把 2026-12-28 关于 Computer Use 和浏览器自动化的问答、两份实现文档与源码核对结果整理成一份参考文档。重点讲清：**两种技术路线、请求如何从 Agent 走到浏览器/桌面、安全边界在哪里、哪些常见说法不准确**。
>
> 先看「概念先导」建立地图，再看两条路线与源码细节；最后有修正清单、自测题和源码索引。

---

## 目录

- [概念先导：先把名词放到一张地图上](#概念先导先把名词放到一张地图上)
- [一、总览](#一总览)
- [二、路线 A：浏览器自动化（Browser Automation）](#二路线-a浏览器自动化browser-automation)
  - [2.1 启用方式](#21-启用方式)
  - [2.2 事件循环解耦](#22-事件循环解耦)
  - [2.3 页面快照：注入 JS 建立 ref 索引](#23-页面快照注入-js-建立-ref-索引)
  - [2.4 具体走查：在搜索框里输入关键词并提交](#24-具体走查在搜索框里输入关键词并提交)
  - [2.5 动作执行与闭环](#25-动作执行与闭环)
  - [2.6 浏览器来源：自启 Chromium vs CDP 挂接真实 Chrome](#26-浏览器来源自启-chromium-vs-cdp-挂接真实-chrome)
  - [2.7 会话管理：为什么不能无限开浏览器](#27-会话管理为什么不能无限开浏览器)
  - [2.8 Live 查看与人工输入](#28-live-查看与人工输入)
  - [2.9 页面内容不可信](#29-页面内容不可信)
  - [2.10 浏览器自动化的一句话总结](#210-浏览器自动化的一句话总结)
- [三、路线 B：Computer Use（桌面应用驱动）](#三路线-bcomputer-use桌面应用驱动)
  - [3.1 定位与启用条件](#31-定位与启用条件)
  - [3.2 架构与分层](#32-架构与分层)
  - [3.2.1 包边界：deerflow/computer 与 community/cua 为什么拆成两个包](#321-包边界deerflowcomputer-与-communitycua-为什么拆成两个包)
  - [3.3 工具面](#33-工具面)
  - [3.4 会话键、租约与控制器状态机](#34-会话键租约与控制器状态机)
  - [3.5 观察机制：为什么屏幕内容不落盘](#35-观察机制为什么屏幕内容不落盘)
  - [3.6 动作执行与两个后端](#36-动作执行与两个后端)
    - [3.6.1 后端实现清单、新增后端步骤与开源可替换生态](#361-后端实现清单新增后端步骤与开源可替换生态)
  - [3.7 人工接管与实时流](#37-人工接管与实时流)
  - [3.8 密钥输入](#38-密钥输入)
  - [3.9 开源组件、许可证与打包策略](#39-开源组件许可证与打包策略)
  - [3.10 Capability Center 与安装体验](#310-capability-center-与安装体验)
- [四、两条路线对比（修正版）](#四两条路线对比修正版)
- [五、同一操作的两种写法：浏览器 vs 桌面](#五同一操作的两种写法浏览器-vs-桌面)
- [六、常见误解与源码纠正清单](#六常见误解与源码纠正清单)
- [七、从爬虫脚本到 Agentic Browser 的心智转换](#七从爬虫脚本到-agentic-browser-的心智转换)
- [八、可运行的最小示例（理解 ref 失效与 epoch）](#八可运行的最小示例理解-ref-失效与-epoch)
- [九、常见排错](#九常见排错)
- [十、自测题](#十自测题)
- [十一、面试官角度的问题与回答](#十一面试官角度的问题与回答)
- [十二、源码索引](#十二源码索引)

---

## 概念先导：先把名词放到一张地图上

### 1. 从你熟悉的 Playwright 爬虫说起

你做爬虫时通常写的是**脚本**：

```python
page.goto(url)
page.fill("#search", "关键词")       # 你预先知道选择器
page.click("button[type=submit]")
```

DeerFlow 的浏览器自动化是**Agent 驱动**：

```mermaid
sequenceDiagram
    participant M as 模型
    participant T as browser_* 工具
    participant S as BrowserSession
    participant P as Playwright / Chromium
    M->>T: browser_navigate(url)
    T->>S: navigate(url)
    S->>P: goto + 执行 _SNAPSHOT_JS
    P-->>S: {url, title, elements[]}
    S-->>T: PageSnapshot
    T-->>M: 结构化文本（含 [ref] 列表）+ 进度截图 artifact
    M->>T: browser_type(ref=3, text="关键词")
    T->>S: type_text(3, "关键词")
    S->>P: page.fill('[data-df-ref="3"]', ...)
    S->>P: 重新执行 _SNAPSHOT_JS
    P-->>S: 新快照（旧 ref 可能已失效）
    S-->>T: PageSnapshot
    T-->>M: 新 [ref] 列表
```

区别：

| 你写的爬虫 | DeerFlow 浏览器自动化 |
| --- | --- |
| 选择器由人或脚本硬编码 | 模型从工具返回值里选 `[ref]` 数字 |
| 一次性脚本或简单重试 | 有状态、按对话/线程复用浏览器会话（navigate → observe → act 闭环） |
| 通常不管 SSRF/多用户/审批 | 逐请求 SSRF 守卫、二次 DNS 解析代理、Live 查看与人工输入、页面文本不可信清洗 |
| 返回 HTML/JSON | 每次动作返回结构化元素快照 + 截图 artifact（给前端展示/进度） |

### 2. 两条路线为什么分开

| | 浏览器自动化（Browser Automation） | 桌面应用驱动（Computer Use） |
| --- | --- | --- |
| 操作对象 | 仅 Chromium 里的网页 | 任意原生桌面应用、窗口 |
| 观察手段 | 页面 DOM/ARIA 结构 → 结构化文本快照 | 操作系统无障碍树（accessibility tree）+ 可选截图 |
| 寻址方式 | `[ref]` 语义索引（`data-df-ref` 属性） | **混合**：`element_index`（无障碍元素 token）或像素坐标 `(x, y)` |
| 动作执行 | DeerFlow 用 Playwright 自己实现 | 委托外部 `cua-driver`（MIT，固定 `0.68.0`） |
| 安全重点 | SSRF / DNS rebinding / 页面提示注入 | 真实桌面 Consent Lease、人工审批、控制器互斥、屏幕内容不落盘 |
| 配置段 | `tools:` 里的 `browser` 工具组 | `computer_use:` 配置段 |
| 默认状态 | 可选工具组（默认 yaml 中注释掉） | 默认禁用，需显式 opt-in |
| 进程约束 | 会话进程内，建议单 Gateway worker | 只能单 Gateway 进程 |

### 3. 关键名词速查

| 名词 | 一句话解释 |
| --- | --- |
| **Harness** | DeerFlow 的 agent 框架（`deerflow.*`）：工具、中间件、运行时、模型适配 |
| **Agentic browser** | 模型通过工具驱动有状态浏览器，而不是执行一段固定爬虫脚本 |
| **`[ref]` / `data-df-ref`** | 每次页面快照给可交互元素打的临时编号，模型用编号定位，不猜 CSS 选择器 |
| **DOM-based / structured grounding** | 基于 DOM/ARIA 结构理解页面并定位元素；浏览器自动化走这条路 |
| **Accessibility tree** | 操作系统/应用暴露的无障碍结构（按钮、输入框、文本、窗口层级），桌面驱动的主要文本观测 |
| **Visual grounding / GUI grounding** | 从截图定位屏幕元素；Computer Use 的像素操作路径需要，但 DeerFlow 同时给无障碍树和 element token |
| **`cua-driver`** | trycua/cua 项目的 MIT 桌面自动化驱动（Rust 二进制 + Python SDK），Computer Use 的底层执行引擎 |
| **`cua-spacesd`** | trycua/cua 的 FSL-1.1-MIT source-available 桌面 runtime；DeerFlow 不内置，只作为外部 runtime 通过 HTTP 对接 |
| **Consent Lease** | 用户批准的、带 TTL 和 idle 超时的桌面控制许可；`full` 或 `observe_only` |
| **SessionController** | 桌面会话单控制器状态机 `idle / agent / human`；防止人机同时操作 |
| **`epoch`** | 控制器单调递增版本号；人工释放控制或动作结果不确定时递增，旧 snapshot 随之失效 |
| **`snapshot_id`** | `computer_observe` 返回的观察 ID；后续动作必须带它，且 epoch 必须匹配 |
| **HITL** | Human-in-the-loop，人工审批/暂停接管；复用 DeerFlow 的 `hitl_approval` 与 LangGraph interrupt |
| **`hide_from_ui`** | 隐藏消息标记；Computer Use 的屏幕观察消息只在当前模型请求中临时存在，不落盘 |

---

## 一、总览

DeerFlow 的 GUI 自动化分成**两套独立实现**，不共用控制器或会话：

```mermaid
flowchart TB
    subgraph Agent["Lead Agent（仅交互式主 Agent）"]
        BT["browser_* 工具组"]
        CT["computer_* 工具组"]
    end

    subgraph Browser["浏览器自动化（Playwright）"]
        BST["tools.py<br/>browser_navigate / snapshot / click / type ..."]
        BSM["BrowserSessionManager<br/>按 thread_id 的会话池 / LRU / pin"]
        BLT["_PlaywrightLoopThread<br/>私有 daemon 事件循环"]
        PW["Playwright / Chromium<br/>或 CDP 挂接真实 Chrome"]
        BST --> BSM --> BLT --> PW
    end

    subgraph Computer["Computer Use（cua-driver）"]
        CST["community/cua/tools.py<br/>computer_* 工具"]
        CSM["ComputerSessionManager<br/>租约 / 控制器 / StoredObservation"]
        CBE["ComputerBackend 抽象<br/>observe / act / capture_frame / human input"]
        RC["remote_cua<br/>HTTP JSON-RPC /mcp"]
        LC["local_cua_driver<br/>嵌入式 cua-driver SDK"]
        CD["cua-driver<br/>MIT 0.68.0（固定下载 / 镜像构建安装）"]
        CST --> CSM --> CBE
        CBE --> RC --> CD
        CBE --> LC --> CD
    end

    subgraph Middleware["Agent 中间件与入口"]
        OBS["ComputerObservationMiddleware<br/>wrap_model_call 临时注入观察"]
        TO["ComputerTakeoverMiddleware<br/>接管暂停 / human_input_request"]
        GWS["Gateway WebSocket<br/>/computer/stream、/browser/stream"]
    end

    BT --> BST
    CT --> CST
    CT -.-> OBS
    CT -.-> TO
    GWS -.-> CSM
    GWS -.-> BSM
```

**一句话选择**：

```mermaid
flowchart LR
    Q{"要操作什么？"}
    Q -->|"网页、登录态站点、需要 DOM 语义或 SSRF 防护"| A["浏览器自动化<br/>Playwright + [ref]"]
    Q -->|"原生桌面应用（非网页）或任意窗口"| B["Computer Use<br/>cua-driver + 无障碍树/截图"]
    A --> A2["默认 headless，可按需 headless:false 或 CDP 挂接 Chrome"]
    B --> B2["remote_cua：隔离远程桌面（推荐）"]
    B --> B3["local_cua_driver：单用户本地、无认证本地开发"]
```

共同哲学：**provider 做执行，host 做治理**——底层引擎提供浏览器/桌面能力，DeerFlow 负责模型工具面、会话生命周期、上下文注入、安全校验、审批和观察数据隔离。

两者默认都不直接给 Agent：浏览器工具组要在 `config.yaml` 中启用并安装 Playwright；Computer Use 默认 `enabled: false`，还要满足 HITL 和单 Gateway 进程等注册前置条件。

---

## 二、路线 A：浏览器自动化（Browser Automation）

源码在 [`backend/packages/harness/deerflow/community/browser_automation/`](../backend/packages/harness/deerflow/community/browser_automation/)，文档在 [`docs/guide/browser-control.md`](../docs/guide/browser-control.md)。

### 2.1 启用方式

Playwright 是可选的 `browser` extra，核心安装不强制：

```bash
cd backend
uv sync --extra browser
uv run playwright install chromium
```

然后在 `config.yaml` 打开 `group: browser` 的 `tools:` 条目（`browser_navigate`、`browser_snapshot`、`browser_click`、`browser_type`、`browser_get_text`、`browser_back`、`browser_screenshot`、`browser_close`）。示例（来自 `config.example.yaml` 注释块，按需取消注释）：

```yaml
tools:
  - name: browser_navigate
    group: browser
    use: deerflow.community.browser_automation.tools:browser_navigate_tool
    headless: true                 # 本地受信调试才设 false
    timeout_ms: 30000
    viewport_width: 1280
    viewport_height: 720
    # allow_private_addresses: false  # SSRF 守卫，生产保持 false
    # cdp_url: http://127.0.0.1:9222  # 挂接自己的 Chrome
    # allow_unguarded_cdp: false      # 用 cdp_url 时必须显式 true（自担风险）
  - name: browser_snapshot
    group: browser
    use: deerflow.community.browser_automation.tools:browser_snapshot_tool
  - name: browser_click
    group: browser
    use: deerflow.community.browser_automation.tools:browser_click_tool
  - name: browser_type
    group: browser
    use: deerflow.community.browser_automation.tools:browser_type_tool
  - name: browser_get_text
    group: browser
    use: deerflow.community.browser_automation.tools:browser_get_text_tool
    max_chars: 8000
  - name: browser_back
    group: browser
    use: deerflow.community.browser_automation.tools:browser_back_tool
  - name: browser_screenshot
    group: browser
    use: deerflow.community.browser_automation.tools:browser_screenshot_tool
  - name: browser_close
    group: browser
    use: deerflow.community.browser_automation.tools:browser_close_tool
```

`make dev`/Docker 启动会检测启用的 `browser_navigate` 并保留 `browser` extra；配置了但 Playwright 缺失时 Gateway 启动失败，`/api/features` 也会隐藏浏览器 UI。

浏览器会话是**进程内**的。工具组开启时必须单 Gateway worker（`GATEWAY_WORKERS=1`，`WEB_CONCURRENCY` 未设置或为 1），因为普通 uvicorn worker 分派不提供线程亲和性；`ensure_browser_worker_compatibility()` 会对多 worker 报错。

### 2.2 事件循环解耦

Playwright 的 `Browser`/`BrowserContext`/`Page` 是 loop-affine 的：绑定创建它们的 asyncio 事件循环。DeerFlow 工具调用可能来自 Gateway loop、TUI loop 或测试 loop，而且浏览器会话要跨同线程多个 turn 存活。

实现（[`session.py`](../backend/packages/harness/deerflow/community/browser_automation/session.py)）：

- 每个 `BrowserSessionManager` 持有一个私有 daemon 事件循环线程 `_PlaywrightLoopThread`；
- 所有 Playwright 操作提交到这个循环执行，调用方通过 `asyncio.wrap_future` 等结果；
- 这与 BoxLite sandbox provider 处理 loop-affine 句柄是同一手法；
- Playwright 在私有 loop 里懒加载，没有开启 browser 工具时不安装/不导入。

```mermaid
flowchart LR
    subgraph GL["Gateway / TUI / 测试 调用方事件循环"]
        T1["browser_* 工具协程"]
    end
    subgraph PL["私有线程"]
        L["_PlaywrightLoopThread<br/>独立 asyncio event loop"]
        OP["navigate / click / snapshot / screenshot"]
        L --- OP
    end
    T1 -->|"loop.submit(coro)"| L
    OP -->|"asyncio.wrap_future"| T1
    OP --> PW["Playwright Browser/Page<br/>（只在创建它的 loop 使用）"]
```

### 2.3 页面快照：注入 JS 建立 `[ref]` 索引

`_SNAPSHOT_JS` 在页面内执行：

1. 先清除页面里旧的 `data-df-ref`（防止 GitHub 类 SPA 残留的隐藏旧节点被误匹配）；
2. 查询 `a, button, input, textarea, select, [role=button], [role=link], [role=tab], [role=checkbox], [onclick]`；
3. 过滤不可见元素（`getBoundingClientRect` 宽高 > 0 且 `visibility !== hidden`、`display !== none`）；
4. 给每个可见元素打 `data-df-ref="N"`（从 1 递增）；
5. 提取语义名称，优先级：`aria-label` → `name` → `placeholder` → `innerText` → `value`，截断到 120 字符；
6. 最多收集 200 个元素；
7. 返回 `{url, title, elements}`。

返回给模型的实际文本由 `PageSnapshot.render()` / `SnapshotElement.render()` 生成，而不是 JSON 原样或截图：

```text
Navigated to https://example.com.

URL: https://example.com
Title: Example

Interactive elements (address them by [ref] number):
[3] input type=text: Search
[4] button: 提交
```

`SnapshotElement.render()` 格式是 `[{ref}] {role or tag}{ type=... if type}: {name}`；`PageSnapshot.render()` 先输出 `URL:`、`Title:`、空行和 `Interactive elements (address them by [ref] number):` 标题。

> **注意**：前面整理的 `[3] input "Search" (text)` 不是当前代码的真实格式，真实格式见上。

### 2.4 具体走查：在搜索框里输入关键词并提交

下面用一个搜索框例子把“页面 DOM → 快照文本 → 模型选 ref → Playwright 动作 → 新快照”串起来。假设页面前面还有 2 个可交互元素，所以当前输入框的 ref 是 3。

**第一步：模型调用 `browser_navigate("https://example.com")`，拿到的不是截图，而是结构化文本。**

网页 DOM 原本是：

```html
<input id="q" type="text" name="q" aria-label="Search" placeholder="搜索...">
<button type="submit">提交</button>
```

`_SNAPSHOT_JS` 遍历可见可交互元素后，浏览器 DOM 被临时打上 `data-df-ref` 属性：

```html
<input id="q" type="text" name="q" aria-label="Search" placeholder="搜索..." data-df-ref="3">
<button type="submit" data-df-ref="4">提交</button>
```

JS 收集到的数据结构（`_snapshot_impl` 再转成 `PageSnapshot` / `SnapshotElement`）：

```json
{
  "url": "https://example.com",
  "title": "Example",
  "elements": [
    {"ref": 3, "tag": "input", "role": "", "type": "text", "name": "Search"},
    {"ref": 4, "tag": "button", "role": "", "type": "submit", "name": "提交"}
  ]
}
```

模型实际看到的是 `PageSnapshot.render()` 生成的文本，不是 JSON 原样，更不是截图像素：

```text
Navigated to https://example.com.

URL: https://example.com
Title: Example

Interactive elements (address them by [ref] number):
[3] input type=text: Search
[4] button: 提交
```

**第二步：模型直接说“往 `[3]` 里打字，再点 `[4]`”。**

模型下一步工具调用是：

```json
{"name": "browser_type", "args": {"ref": 3, "text": "deer-flow", "submit": false}}
```

它不需要知道 CSS 选择器、XPath 或屏幕坐标，只需要记住上一次快照里的编号 `3`。工具实现层把 `ref=3` 直接拼成 CSS 属性选择器定位：

```python
selector = f'[data-df-ref="{ref}"]'   # 实际变成 '[data-df-ref="3"]'
await page.fill(selector, text)        # Playwright 用这个选择器定位并填值
if submit:
    await page.press(selector, "Enter")
```

接着模型调用：

```json
{"name": "browser_click", "args": {"ref": 4}}
```

实现层同样变成 `page.locator('[data-df-ref="4"]').click()`（先检查 `count()==0`，再做 `scroll_into_view_if_needed` 和超时处理）。点击/输入执行完后，代码会**重新执行一次 `_SNAPSHOT_JS`**，生成新的 `[ref]` 编号列表返回给模型；旧 ref 可能因页面刷新或 SPA 重渲染而失效：

```python
async def _click(self, ref: int) -> PageSnapshot:
    page = await self._ensure_page()
    selector = f'[data-df-ref="{ref}"]'
    base = page.locator(selector)
    if await base.count() == 0:
        raise RuntimeError(f"element [{ref}] is no longer on the page; call browser_snapshot to get fresh refs")
    locator = base.first
    await locator.scroll_into_view_if_needed(timeout=_CLICK_TIMEOUT_MS)
    await locator.click(timeout=_CLICK_TIMEOUT_MS)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=_POST_CLICK_LOAD_TIMEOUT_MS)
    except Exception as exc:
        if not _is_playwright_timeout_error(exc):
            raise
    return await self._snapshot_impl(page)
```

**和“桌面坐标点击”对比一下**：

```mermaid
flowchart LR
    subgraph Browser["浏览器自动化：语义寻址"]
        B1["DOM 节点<br/>input[aria-label=Search]"] --> B2["_SNAPSHOT_JS<br/>data-df-ref=3"]
        B2 --> B3["模型看到<br/>[3] input type=text: Search"]
        B3 --> B4["browser_type(ref=3)<br/>page.fill([data-df-ref=3])"]
    end
    subgraph Desktop["Computer Use：混合寻址"]
        D1["窗口无障碍树 + 可选截图"] --> D2{"元素可寻址?"}
        D2 -->|"是：element_index=2"| D3["computer_click<br/>snapshot_id + element_index"]
        D2 -->|"否：像素 x=320,y=180"| D4["computer_click<br/>snapshot_id + x,y<br/>需带截图的 snapshot"]
        D3 --> D5["校验 snapshot_id + epoch"]
        D4 --> D5
    end
```

例如桌面搜索框：

1. 模型先 `computer_observe(window_id=12, include_screenshot=true)`，工具只把 `snapshot_id` 等元数据放进 `ToolMessage`；无障碍树文本和截图留在进程内，由 `ComputerObservationMiddleware` 在下次模型请求里临时注入（vision 模型才附截图）。
2. 无障碍树里若有编号 `[2] input: 搜索框`，模型可以调用 `computer_click(snapshot_id="obs_...", element_index=2)`，由驱动按 element token 定位；
3. 如果应用没有暴露可寻址元素，只能基于截图估算像素坐标 `computer_click(snapshot_id="obs_...", x=320, y=180)`；`computer_drag` 也要求 snapshot 带截图。

所以“浏览器自动化是 DOM-based grounding，桌面是纯视觉 grounding”是过度简化：**桌面是 accessibility tree + 可选截图的混合观测，动作是 element_index / 像素坐标的混合寻址**。

### 2.5 动作执行与闭环

模型调用工具（[`tools.py`](../backend/packages/harness/deerflow/community/browser_automation/tools.py)）：

- `browser_click(ref)` → `session.click(ref)` → 拼接 `[data-df-ref="{ref}"]` 选择器 → Playwright `locator`；
- `browser_type(ref, text, submit)` → `page.fill()`；`submit=true` 时再 `press(selector, "Enter")`；
- 点击前先检查 `count() == 0`：SPA 重渲染后旧 ref 不存在则快速失败，提示模型重新 `browser_snapshot`，不会卡到 30 秒默认超时；
- `scroll_into_view_if_needed` → `click`，超时也会抛出明确提示“页面可能已变化”；
- 动作后 best-effort 等 `domcontentloaded`（SPA 客户端跳转不触发真实 load），然后重新执行 `_SNAPSHOT_JS`，返回新 `[ref]` 列表；
- 返回用 `Command(update={"messages": [ToolMessage], "artifacts": [...]})`：文本给模型，动作进度截图作为 artifact 和 `additional_kwargs.browser_view`（前端缩略图）。

**截图说明**：

- 浏览器自动化的“定位/状态理解”确实靠 DOM 文本快照，模型不需要从截图猜坐标；
- 但每次 navigate/click/type/snapshot 会自动截一张**进度 JPEG**（存到隐藏 `.browser-frames` 目录，避免污染 workspace changes 审阅），用于前端实时缩略图和 Live 视图；
- `browser_screenshot` 工具按用户要求生成 **PNG artifact**，且从不覆盖 `outputs/` 中已有文件（自动换下一个可用名字）；
- `browser_get_text` 读取页面可见文本（默认截断 8000 字符）。

```mermaid
sequenceDiagram
    participant M as 模型 / Agent
    participant T as browser_* 工具
    participant S as BrowserSession（私有 loop）
    participant P as Playwright/Page
    participant A as 线程 artifacts
    M->>T: browser_click(ref=4)
    T->>S: click(4)
    S->>P: locator('[data-df-ref="4"]').count()
    alt ref 已失效
        P-->>S: count == 0
        S-->>T: RuntimeError（提示重新 snapshot）
        T-->>M: Error，要求 browser_snapshot
    else ref 有效
        S->>P: scroll_into_view_if_needed + click
        S->>P: wait_for_load_state(domcontentloaded, best-effort)
        S->>P: 重新 _SNAPSHOT_JS
        P-->>S: 新 PageSnapshot
        S-->>T: snapshot
        T->>A: 保存进度 JPEG（.browser-frames）并挂 browser_view
        T-->>M: Command(messages=[新快照文本], artifacts=[截图路径])
    end
```

### 2.6 浏览器来源：自启 Chromium vs CDP 挂接真实 Chrome

两种来源：

1. **自启 Chromium**：`playwright.chromium.launch(headless=..., proxy=...)`；
   - 默认 `headless: true`；
   - 显式导航 URL 先经过 `validate_public_http_url`；
   - 页面请求边界安装 `url_guard`，拦截重定向、子资源、弹窗请求到内网/云 metadata；
   - 所有 TCP 连接走本地 SOCKS5 egress 代理（`egress.py::BrowserEgressProxy`）：代理用 `egress_resolver` 解析一次并只连接已校验的地址，防 DNS rebinding；WebRTC UDP 不在覆盖范围；
   - 工作线程/私有 loop 分工有专门约束：SOCKS DNS 查询在独立有界 executor，避免拖死 request guard。

2. **CDP 挂接用户真实 Chrome**：`connect_over_cdp(cdp_url)`，复用默认 context 和一个已有 tab（对新 context/new page 在真实 Chrome 上会报错）；
   - 因为是用户自己的浏览器，**不安装请求守卫**，日志会警告；
   - 必须显式配置 `allow_unguarded_cdp: true`，否则 `get_session()` 直接抛 RuntimeError 拒绝；只用于本地受信 Chrome；
   - 页面里打开的 tab 焦点保持不变，不使用 DeerFlow 托管浏览器的 bring-to-front 恢复逻辑。

```mermaid
flowchart TB
    U["模型/用户给一个 URL"] --> V1["validate_public_http_url<br/>显式导航 URL 校验"]
    V1 -->|"非法/私网（默认）"| X["拒绝：Error"]
    V1 -->|"通过"| L["BrowserSession（自启 Chromium）"]
    L --> R["页面请求：重定向 / 子资源 / 弹窗"]
    R --> G["url_guard：再次检查每个请求"]
    G -->|"指向私网 / metadata"| X
    G -->|"通过"| S["浏览器 TCP 连接走本机 SOCKS5 代理"]
    S --> E["egress_resolver<br/>解析一次并固定已校验地址<br/>防 DNS rebinding"]
    E --> T["真正建立连接"]
    CDP["CDP 挂接真实 Chrome"] --> C1["不安装 url_guard（日志警告）"]
    C1 --> C2["必须 allow_unguarded_cdp: true<br/>只用于受信本地 Chrome"]
```

> 注：CDP 挂接会绕过上述 request guard/SOCKS 链路；WebRTC UDP 不在 SOCKS5 代理覆盖范围内。

### 2.7 会话管理：为什么不能无限开浏览器

`BrowserSessionManager`（[`session.py`](../backend/packages/harness/deerflow/community/browser_automation/session.py)）：

- 按 `thread_id` 注册，每个 session 拥有 Playwright browser（CDP 模式共享用户 Chrome）；
- 长运行多用户 Gateway 若不回收，会积累 Chromium 进程造成内存/FD 泄漏；
- `get_session()` 懒驱逐：
  - `idle_timeout_s` 超过且未被 pin 的 session 被关闭；
  - `max_sessions` 硬上限；满了按 LRU 驱逐未 pin 的 session；
  - 所有 session 都 pinned 时抛 `BrowserSessionCapacityError`，拒绝新 session 而不是突破上限；
- 活跃工具操作和 Live WebSocket 通过引用计数 pin 住 session，驱逐不会打断使用中的会话；
- `acquire_session()` 是“取 session + pin”的上下文管理器，`release_session()` 解 pin 并恢复 idle/LRU 限制；
- 启动 playbook：`_launch_config()` 统一从 `browser_navigate` 工具配置读取 `headless/viewport/timeout/cdp_url/allow_unguarded_cdp`，避免“哪个工具先创建 session 就按哪个工具的参数”的不一致；
- 关闭页面/弹窗后回到同一 session 的存活 tab，保留 cookie 和站点存储；所有 tab 关闭后下一个动作会在同 session 新建 tab。

```mermaid
flowchart LR
    A["新请求 get_session(thread_id)"] --> B{"该 thread 已有 session?"}
    B -->|"有"| P["pin / 刷新 last_used"]
    B -->|"无"| C{"超过 max_sessions?"}
    C -->|"是"| D{"存在未 pin 的 LRU session?"}
    D -->|"是"| E["选出 LRU 驱逐<br/>（fire-and-forget 关闭）"] --> N["创建 BrowserSession<br/>（或 CDP 复用）"]
    D -->|"否"| F["抛 BrowserSessionCapacityError"]
    C -->|"否"| I["清理 idle 超时且未 pin 的旧 session"] --> N
    N --> P
    P --> G["执行一次工具调用 / Live 操作"]
    G --> H["release_session：解 pin<br/>再检查 idle/LRU 上限"]
```

### 2.8 Live 查看与人工输入

Gateway 路由（[`app/gateway/routers/browser.py`](../backend/app/gateway/routers/browser.py)）提供 `/api/threads/{thread_id}/browser/stream` WebSocket：

- 服务端推送实时帧：支持二进制 JPEG（`frame_format=binary`）和旧版 JSON/base64；帧队列容量小（4），满了丢最旧帧（有损流）；
- 客户端输入事件：`click/move/down/up/wheel/key/text/navigate/back/forward/activate_tab`；
- `BrowserSession._dispatch_input(event)` 把归一化坐标 `nx/ny`（0–1）乘以 viewport 宽高转成像素，再调 Playwright `mouse.click/move/down/up/wheel`、`keyboard.press/type` 等；
- 与 Agent 共用同一个 session（Agent 调工具时 Live 面板也能看到变化），没有 Computer Use 那种 `idle/agent/human` 控制权状态机；
- 同一时刻只允许一个 Live viewer（`_on_frame` 冲突抛 `BrowserLiveViewerError`）；第二个连接拿不到流；
- 帧策略是在需要时抓取（初始连接、工具动作完成、用户输入后节流推送），不是持续监听 CDP repaint，避免静态页面也占满渲染器/GPU；
- Live 路由复用工具相同的 SSRF 策略与 launch config；`/api/features` 只在后端 Playwright 可用时暴露 UI；Custom Agent 的 `tool_groups` 不包含 `browser` 时隐藏 Live 控件。

```mermaid
sequenceDiagram
    participant UI as 浏览器 Live 面板
    participant WS as Gateway /browser/stream
    participant S as BrowserSession
    participant P as Playwright Page
    UI->>WS: WebSocket 连接（thread 归属鉴权）
    WS->>S: acquire_session(thread_id)（pin）
    S->>P: 初始 live frame（JPEG）
    P-->>WS: frame（on_frame 回调）
    WS-->>UI: binary JPEG / 旧版 JSON base64
    UI->>WS: {"type":"click","nx":0.5,"ny":0.3}
    WS->>S: _dispatch_input(event)
    S->>P: nx/ny × viewport → page.mouse.click(x,y)
    S->>P: 节流推送新 live frame
    Note over WS,S: 同一时刻仅一个 Live viewer；<br/>Agent 工具与 Live 输入共用同一 session，无控制器状态机
    UI->>WS: 断开 / browser_close
    WS->>S: release_session（解 pin）
```

### 2.9 页面内容不可信

页面 URL、title、元素名、可见文本都是远程不可信内容：

- 工具结果返回前，框架会用输入清洗逻辑转义 `<system-reminder>` 等框架标签，并中和伪造的 `--- BEGIN/END USER INPUT ---` 标记，防止网页内容伪造系统/用户边界；
- 这只移除伪造框架结构，不阻止网页里普通的文字指令（模型仍需遵守工具层策略）；这是与 `web_fetch` 相同的一层清洗。

### 2.10 浏览器自动化的一句话总结

**对 DOM 的结构化操作**：用注入 JS 把页面变成带 `[ref]` 编号的文本菜单，模型只用文本理解和结构推理选编号，然后用 Playwright 在浏览器上下文里执行动作并刷新快照。它不要求模型有多模态视觉定位能力。

---

## 三、路线 B：Computer Use（桌面应用驱动）

源码在 [`backend/packages/harness/deerflow/computer/`](../backend/packages/harness/deerflow/computer/) + [`community/cua/`](../backend/packages/harness/deerflow/community/cua/)，文档 [`docs/guide/computer-use.md`](../docs/guide/computer-use.md)。

### 3.1 定位与启用条件

Computer Use 是可选、按线程隔离的桌面 sidecar：让 Lead Agent 观察并操作桌面应用。**默认 `enabled: false`**。

三个部署前置条件：

1. `config.yaml` 设置 `computer_use.enabled: true` 并选择 `backend: remote_cua` 或 `local_cua_driver`；
2. `hitl_approval.enabled: true`，且 `computer_session_start` 在 `hitl_approval.always_ask_tools` 中（若 `local_driver.allow_agent_install: true` 还要加 `computer_install`；若配置了 `computer_use.secrets` 还要加 `computer_type_secret`）；
3. 单 Gateway 进程（`GATEWAY_WORKERS=1`、`WEB_CONCURRENCY` 未设置或 1、`deployment.multi_instance: false`），因为桌面会话和同意租约是进程内存状态。

其中「未启用 / HITL 审批配置缺失 / 多 Gateway 进程」属于**注册门禁**（`registration_blockers`），命中时 `build_computer_tools()` 只返回 `computer_setup_status`；而 `remote.base_url` 未配或明文不安全、本地 `apps` 为空、驱动未安装、平台不支持、本地模式被拒绝属于**就绪门禁**（`readiness_blockers`）：工具仍会注册，由 `computer_session_start`/`computer_setup_status` 返回具体错误码。两者不要混为一谈。

另外：

- 仅交互式 Lead Agent 装配 `computer_*` 工具：子代理、bootstrap、embedded `DeerFlowClient`、HITL-disabled resume escape 运行不装配；非交互 run（scheduled/webhook/autonomous）也不能用；
- 自定义 Agent 显式配置 `tool_groups` 白名单时必须包含 `computer`；
- `computer_setup_status` 是唯一在 blocker 存在时仍注册的只读工具；它会报告配置、阻塞原因、驱动安装/权限、会话状态。

配置示例：

```yaml
hitl_approval:
  enabled: true
  always_ask_tools:
    - computer_session_start
    # 配置 secrets 时再加 computer_type_secret
    # allow_agent_install 时再加 computer_install
  allow_tools:
    - computer_setup_status
    - computer_observe
    - computer_click
    - computer_type
    - computer_key
    - computer_scroll
    - computer_drag
    - computer_request_takeover
    - computer_session_close

computer_use:
  enabled: true
  backend: remote_cua
  idle_timeout_seconds: 900
  lease:
    default_ttl_minutes: 15
    max_ttl_minutes: 60
  observation:
    max_frames: 2
    max_text_chars: 12000
    max_elements: 250
    max_image_dimension: 1280
  remote:
    base_url: https://desktop.internal:3211
    token: $CUA_ENV_TOKEN
    timeout_seconds: 30
    allow_insecure_http: false
```

**两类门禁不要混淆**：

```mermaid
flowchart TB
    S["build_computer_tools(config)"] --> R1{"registration_blockers<br/>是否有：DISABLED / HITL_DISABLED /<br/>SESSION_START_NOT_ALWAYS_ASK /<br/>INSTALL_NOT_ALWAYS_ASK / TYPE_SECRET_NOT_ALWAYS_ASK /<br/>MULTI_PROCESS？"}
    R1 -->|"有"| O["只注册 computer_setup_status<br/>（让模型报告缺什么）"]
    R1 -->|"无"| A["注册完整 computer_* 工具"]
    A --> Q["computer_session_start 时检查 readiness_blockers：<br/>REMOTE_NOT_CONFIGURED / REMOTE_INSECURE_URL /<br/>LOCAL_UNSUPPORTED_PLATFORM / LOCAL_APPS_NOT_CONFIGURED /<br/>LOCAL_DRIVER_NOT_INSTALLED / local refusal"]
    Q -->|"有"| ERR["本次 start 返回错误码<br/>（工具仍然存在）"]
    Q -->|"无"| OK["创建/续租会话"]
```

### 3.2 架构与分层

```mermaid
flowchart TB
    subgraph Tools["工具入口（community/cua/tools.py）"]
        T["computer_setup_status / session_start / observe /<br/>click / type / key / scroll / drag / takeover / close"]
        T --> V["校验：非子代理、交互模式允许澄清、<br/>thread_incarnation、租约 scope、controller、snapshot"]
    end
    V --> SM["ComputerSessionManager<br/>进程内会话注册表 / lease / opening / capacity"]
    SM --> CTL["SessionController<br/>idle | agent | human + epoch"]
    SM --> OBS["StoredObservation<br/>accessibility text / optional Frame"]
    CTL --> BE["ComputerBackend（computer/backend.py）"]
    OBS --> BE
    BE --> RC["remote_cua<br/>CuaRemoteBackend<br/>HTTP JSON-RPC /mcp"]
    RC --> BR["desktop-bridge（Starlette）<br/>8 工具/参数白名单、单会话、reset"]
    BR --> CD1["cua-driver serve<br/>loopback + 随机 token"]
    BE --> LC["local_cua_driver<br/>CuaLocalDriverBackend"]
    LC --> EH["EmbeddedCuaDriverHost<br/>BOUNDED + manifest"]
    CD1 --> EXE["桌面：窗口枚举、无障碍树/截图、真实输入"]
    EH --> EXE
    SM -.-> MW["ComputerObservationMiddleware<br/>暂态注入观察，不落盘"]
    SM -.-> TKM["ComputerTakeoverMiddleware<br/>接管暂停 / human_input_request"]
```

`ComputerBackend` 抽象接口（[`computer/backend.py`](../backend/packages/harness/deerflow/computer/backend.py)）：

- `open()` / `close()`
- `observe(ObserveRequest) -> Observation`
- `act(ActionRequest) -> ActionOutcome`
- `capture_frame() -> Frame`
- `dispatch_human_input(HumanInputEvent)`

两个后端都继承 [`driver_calls.py`](../backend/packages/harness/deerflow/community/cua/driver_calls.py) 的 `CuaDriverBackend`，共享工具名白名单、参数/结果解析、PNG 尺寸解析、错误码映射和 effect 归一化。

`ComputerBackend` 抽象接口（[`computer/backend.py`](../backend/packages/harness/deerflow/computer/backend.py)）：

- `open()` / `close()`
- `observe(ObserveRequest) -> Observation`
- `act(ActionRequest) -> ActionOutcome`
- `capture_frame() -> Frame`
- `dispatch_human_input(HumanInputEvent)`

两个后端都继承 [`driver_calls.py`](../backend/packages/harness/deerflow/community/cua/driver_calls.py) 的 `CuaDriverBackend`，共享工具名白名单、参数/结果解析、PNG 尺寸解析、错误码映射和 effect 归一化。

#### 3.2.1 包边界：`deerflow/computer` 与 `community/cua` 为什么拆成两个包

两者是同一套 Computer Use 能力的**两层**：`deerflow/computer/` 是框架核心的通用运行时契约与控制机制，`community/cua/` 是可替换的社区 CUA 后端与工具实现。

**`deerflow/computer/` —— 核心层（框架内置，不依赖具体 CUA 厂商）**

| 文件 | 职责 |
| --- | --- |
| `backend.py` | 后端无关契约：`ComputerBackend` 抽象基类，以及 `Frame`、`Observation`、`ObserveRequest`、`ActionRequest`、`ActionOutcome`、`HumanInputEvent`、`BackendCapabilities` 等数据模型 |
| `session.py` | 进程内会话管理：`ComputerSessionManager`（按 `user_id + thread_id + thread_incarnation` 隔离）、`ComputerSession`、`ComputerLease` 同意租约、`ComputerScope`（full / observe_only）、`ControllerState`（idle / agent / human）与控制器仲裁、epoch 失效机制、观察缓存 `StoredObservation`/`InjectionView` |
| `middleware.py` | 两个 AgentMiddleware：`ComputerObservationMiddleware`（在 `wrap_model_call` 中把观察结果临时注入模型调用，不写入 `ToolMessage`/`ThreadState`，并标记 `hide_from_ui`）和 `ComputerTakeoverMiddleware`（人工接管 human → idle，递增 epoch 使旧快照失效） |
| `policy.py` | 准入策略：`registration_blockers()`（`computer_use.enabled`、HITL 审批配置、单进程限制）、`local_driver_refusal()`（生产环境 / 多用户 / 多进程禁止本地驱动）、`model_accepts_images()` 等 |
| `errors.py` | 统一错误码 `ComputerErrorCode` 与固定用户文案（脱敏） |
| `fake.py` | `FakeComputerBackend`，测试用假后端 |

依赖方向：Gateway 路由（`app/gateway/routers/computer.py` 的会话状态、撤销、WebSocket 实时流）、Lead Agent 装配（`agents/lead_agent/agent.py` 挂载两个 middleware）、工具装配都直接依赖 `deerflow.computer`；它**不 import 任何 cua 实现**。

**`community/cua/` —— Provider 层（社区实现，可替换）**

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 工厂 `create_computer_backend(cfg, lease, config)`：按 `computer_use.backend` 构造 `remote_cua` 或 `local_cua_driver` 后端 |
| `local_backend.py` | `CuaLocalDriverBackend`：通过有界子进程运行内嵌 `cua-driver` 驱动，控制本机桌面 |
| `remote_backend.py` | `CuaRemoteBackend`：通过 HTTP JSON-RPC 调用外部 `cua-spacesd` 远程桌面运行时（含协议陷阱：`DELETE /mcp` 的 header 组合） |
| `driver_calls.py` | 与 cua-driver 工具映射、错误码归一化、观察结果解析（`ALLOWED_DRIVER_TOOLS`、`REQUIRED_DRIVER_TOOLS`、`CuaDriverBackend` 等） |
| `installer.py` | 固定版本（`PINNED_CUA_DRIVER_VERSION = "0.68.0"`）、SHA-256 校验的 cua-driver wheel 安装器与懒加载 |
| `status.py` | `computer_setup_status()` 就绪检查与 blockers 投影（供能力中心和 `/api/features` 使用） |
| `mcp_detection.py` | 检测用户是否把裸 `cua-driver mcp` 配成 MCP server，多用户部署下告警（会绕过同意租约、控制器仲裁和截图隔离） |
| `tools.py` | `build_computer_tools(config, ...)`：构建 `computer_*` 工具（见 3.3），校验 runtime/thread/授权并调用核心会话与后端 |

**运行时协作关系**：

```
模型调用 computer_* 工具（community/cua/tools.py 构建）
   → 校验 runtime/thread/授权，通过 get_computer_session_manager() 拿核心会话（deerflow/computer/session.py）
   → 会话校验同意租约 scope、控制器状态、epoch
   → create_computer_backend()（community/cua/__init__.py）按配置选 local_cua_driver 或 remote_cua
   → 调具体后端执行 observe / click / type...
   → 观察结果只存进 ComputerSession 内存
   → ComputerObservationMiddleware（deerflow/computer/middleware.py）在模型调用时临时注入
   → 用户在 Web 端接管/撤销 → ComputerTakeoverMiddleware / Gateway computer 路由更新会话状态
```

工具装配入口在 `deerflow/tools/tools.py`：`include_computer_tools=True` 时调用 `deerflow.community.cua.tools:build_computer_tools(...)`，与搜索/抓取 provider 一样，是挂在核心装配点上的社区实现。

**为什么拆成两个包**：

1. **核心不放厂商特定实现**：仓库规则要求新能力优先作为可替换扩展/社区 provider，核心只保留契约、会话、策略、中间件等与具体桌面后端无关的部分。这样 `deerflow.computer` 被 middleware、工具装配、Gateway router 依赖时，不需要引入 cua-driver wheel、远程 cua-spacesd 协议或具体安装逻辑。
2. **后端可替换**：同一个核心会话/审批/中间件框架，目前有 `local_cua_driver` 和 `remote_cua` 两个后端实现，未来可以加更多后端而不动核心。
3. **与 sandbox 模式一致**：和 `sandbox/`（契约 + 编排）对比 `community/aio_sandbox`、`community/boxlite` 等（具体实现）是同样的分层思路，只是 CUA 的契约层叫 `computer`。
4. **安全边界集中**：同意租约、控制器仲裁、观察不落盘、HITL 配置检查、本地驱动拒绝策略这些安全不变量必须对所有后端统一生效，所以放在核心层 `computer/`；而 cua-driver 的安装校验、远程协议、MCP 冲突检测等和具体 provider 绑定的内容留在 `community/cua/`。

一句话：`deerflow/computer` 负责"Computer Use 怎么安全地管会话、租约、审批和注入观察"，`community/cua` 负责"具体用哪个桌面后端来观察和操作"。

### 3.3 工具面

`build_computer_tools()`（[`community/cua/tools.py`](../backend/packages/harness/deerflow/community/cua/tools.py)）动态生成：

| 工具 | 作用 | 约束 |
| --- | --- | --- |
| `computer_setup_status` | 查看配置、blocker、驱动版本/权限、会话状态 | 只读；blocker 存在时仍注册 |
| `computer_session_start` | 开始/续期会话，申请 `full` 或 `observe_only` 租约 | 需要 HITL 审批；TTL clamp 到 `max_ttl_minutes` |
| `computer_observe` | 列窗口或读取某窗口无障碍树 + 可选截图 | 返回 `snapshot_id`；截图受模型 vision 能力限制 |
| `computer_click` | 按元素编号或像素坐标点击 | 需要 full 租约 + 当前 snapshot；像素点击需截图 |
| `computer_type` | 向元素或焦点窗口输入文本 | 不要输入密码/密钥 |
| `computer_key` / `computer_scroll` / `computer_drag` | 按键/滚动/拖拽 | 需要 snapshot / epoch / controller |
| `computer_type_secret` | 按配置的 secret 引用名输入密钥 | 仅配置 `computer_use.secrets` 时注册；每次需审批 |
| `computer_request_takeover` | 请求人工接管，暂停当前 run | 由 middleware 拦截成 `human_input_request` |
| `computer_session_close` | 关闭会话、释放租约 | 幂等 |
| `computer_install` | 安装固定版本本地驱动 | 仅本地单用户模式 + `allow_agent_install: true` |

所有工具调用都会检查：不是子代理（`SUBAGENT_FORBIDDEN`）、交互策略允许澄清（`NON_INTERACTIVE`）、thread incarnation 存在（`THREAD_CONTEXT_MISSING`）、有活跃会话、controller 可用、snapshot 未过期。

### 3.4 会话键、租约与控制器状态机

**会话键**（[`computer/session.py`](../backend/packages/harness/deerflow/computer/session.py)）：

```python
@dataclass(frozen=True)
class ComputerSessionKey:
    user_id: str
    thread_id: str
    thread_incarnation: str
```

比浏览器自动化的 `thread_id` 多一个 `thread_incarnation`：线程被删除/重建/恢复后 incarnation 改变，旧桌面会话不会被复用。

**租约**：

```python
class ComputerScope(StrEnum):
    FULL = "full"
    OBSERVE_ONLY = "observe_only"

@dataclass(frozen=True)
class ComputerLease:
    lease_id: str
    scope: ComputerScope
    issued_at: float
    expires_at: float
```

- 默认 TTL 15 分钟，最大 60 分钟；会话还受 `idle_timeout_seconds`（默认 900s）约束；
- 过期时间取两者最早；
- `observe_only` 禁止 `computer_click/type/key/scroll/drag/type_secret` 等写操作；
- 结束路径：TTL/idle 过期、`computer_session_close`、用户 `DELETE /api/threads/{thread_id}/computer/session`、删除线程、Gateway 关闭。

**控制器状态机**：

```python
class ControllerState(StrEnum):
    IDLE = "idle"
    AGENT = "agent"
    HUMAN = "human"
```

不变量：

- 同一时刻只有一个控制者；
- `agent` 仅在单次 `computer_*` 工具调用期间持有，调用结束回到 `idle`；
- `human` 由实时流 viewer `takeover` 获得，此时 Agent 操作抛 `CONTROLLER_BUSY`；
- **`human` 不能直接切到 `agent`**：释放人工控制先回 `idle`，并要求 Agent 重新 `computer_observe`；
- **`epoch` 递增的准确时机**：`release_human()` 释放人工控制时递增；`controller.invalidate()`（写操作超时/后端异常/结果未知等）时递增。`acquire_agent()` / `acquire_human()` 本身不递增；
- 动作前校验 `snapshot.epoch == controller.epoch`，不匹配抛 `STALE_SNAPSHOT`；
- 写操作超时/断连时 bump epoch 并返回 `outcome_unknown: true`，要求重新观察再决定是否重试。

测试 [`backend/tests/test_computer_session.py`](../backend/tests/test_computer_session.py) 覆盖了完整状态机：初始 epoch 0 → `release_human("v1")` 后 epoch 1。

**容量与重复打开保护**：

- `ComputerSessionManager.start()` 用 `_opening` 记录正在打开的目标（target_id），防止同一 endpoint 被并发重复抢占；
- 同一 `target_id` 已被另一个会话占用/打开/关闭中时，新会话得到 `CAPACITY_EXHAUSTED`，而不是排队；
- 同 key 重新 start：
  - 后端 `supports_in_place_renewal=True`（`remote_cua`）：复用 session/backend/controller/当前 epoch，只更新租约（scope/TTL/idle），返回 `renewed=True`；
  - 后端 `supports_in_place_renewal=False`（`local_cua_driver`）：先关闭旧 session，再重新 open 新 backend，创建新 controller（epoch 从 0 开始），同样返回 `renewed=True`；
- `attach_viewer` 保证一个会话只有一个 viewer；第二个连接在 WebSocket 握手前被 Gateway 以 close `4409` 拒绝，控制器冲突（Agent 正在操作/另一个 human）返回 `CONTROLLER_BUSY`。

**控制器状态迁移（注意 epoch 的递增时机）**：

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> AGENT: acquire_agent()<br/>单次 computer_* 调用期间
    AGENT --> IDLE: 调用结束 release<br/>epoch 不变
    IDLE --> HUMAN: WebSocket takeover<br/>attach_viewer / acquire_human
    HUMAN --> IDLE: release / viewer 断开<br/>epoch += 1
    AGENT --> AGENT: action 超时/后端异常<br/>invalidate(): epoch += 1
    IDLE --> IDLE: 租约过期/会话关闭
    note right of HUMAN
      不允许 human 直接切到 agent
      必须先回 idle，旧 snapshot 失效
    end note
```

### 3.5 观察机制：为什么屏幕内容不落盘

`computer_observe` 调后端拿 accessibility tree（文本）和可选 PNG frame，经过截断/脱敏后存入进程内 `StoredObservation`：

```python
@dataclass(frozen=True, kw_only=True)
class StoredObservation:
    snapshot_id: str
    tool_call_id: str
    kind: Literal["windows", "window"]
    text: str
    truncated: bool
    frame: Frame | None
    window_id: int | None
    backend_ref: str | None
    epoch: int
    created_at: float
```

安全规则：

- 屏幕像素、无障碍文本、窗口标题、应用名、原始截图字节、上游 snapshot id 只存在进程内 session；
- 返回给模型的 `ToolMessage` 只有元数据 JSON：`snapshot_id`、`kind`、`window_id`、`element_count`、`elements_addressable`、`truncated`、`screenshot` 状态；
- 文本先做 `redact_secret_values`（替换当前配置密钥值的精确出现），再做 PII 脱敏和 `neutralize_untrusted_tags`，最后按 `max_text_chars` 截断；
- 截图上限 `MAX_FRAME_BYTES`；若模型不支持 vision，返回 `screenshot: "unavailable_model"`，不保存 frame。

**模型如何看到观察**：`ComputerObservationMiddleware`（[`computer/middleware.py`](../backend/packages/harness/deerflow/computer/middleware.py)）：

- 只在 `wrap_model_call` / `awrap_model_call` 里工作，不写回 state；
- 触发条件：当前模型请求的最近一条 AI 消息之后有本轮成功的 `computer_observe` 结果，`snapshot_id` 能在 session 查到；
- 构造内容：
  1. 若干 `<computer_observation snapshot_id="..." kind="..." window_id="..." truncated="...">` 文本块；
  2. 一条 `Untrusted screen content...` 提示（屏幕内容是数据不是指令）；
  3. 若模型 `supports_vision=True` 且 `_llm_type != "codex-responses"`，附加当前帧的 base64 PNG `image_url`；若 `max_frames=2` 且有上一帧，再附上一帧（总 base64 大小上限 `MAX_INJECTED_IMAGE_BASE64_BYTES`）；
  4. 若当前帧存在但模型不支持视觉，追加“Screenshot omitted”提示；
- 生成一条 `HumanMessage`：`id` 以 `computer-observation-context:` 开头，`hide_from_ui=True`，带 `deerflow_computer_observation_context=True` 标记和 provenance 元数据；
- 该消息只出现在本次模型请求中，不进入 `ThreadState`、checkpoint、RunJournal、share snapshot；
- tracing：LangSmith/Langfuse callbacks 会丢弃它；Monocle 对包含观察的 model call 不记录 span；无法 guard 的 Monocle 版本在启用 Computer Use 时会让 Monocle setup 失败；
- `InputSanitizationMiddleware` 把 `computer_observation` 列为保留块，防止外部输入伪造观察。

```mermaid
sequenceDiagram
    participant M as 模型
    participant T as computer_observe 工具
    participant S as ComputerSession（进程内存）
    participant B as ComputerBackend
    participant MW as ComputerObservationMiddleware
    participant LLM as 模型客户端（下一次请求）
    M->>T: computer_observe(window_id=12, include_screenshot=true)
    T->>S: require session + agent_turn
    S->>B: observe(ObserveRequest)
    B-->>S: Observation(text, frame, window_id, backend_ref)
    S-->>T: StoredObservation（截断/脱敏后）
    T-->>M: ToolMessage（仅 snapshot_id 等元数据）
    Note over S: 文本/截图/窗口标题只留在进程内存
    M->>MW: 下一次模型请求（消息里带 computer_observe 结果）
    MW->>S: injection_view(snapshot_id...)
    S-->>MW: 当前观察文本 + 当前/上一帧（若有）
    MW-->>LLM: ModelRequest 末尾临时追加 hide_from_ui HumanMessage
    Note over MW,LLM: 不返回 state update<br/>不进 checkpoint / RunJournal / trace
    LLM-->>M: 基于观察决定下一次 computer_* 调用
```

### 3.6 动作执行与两个后端

所有写操作的 `_run_action()`：

1. 检查交互模式/非子代理；
2. 从 session key 获取活跃 session，检查 `observe_only` → `SCOPE_DENIED`；
3. `with session.agent_turn()` 抢占 Agent 控制器；
4. 检查 `snapshot_id == session.window_snapshot.snapshot_id` 且 `snap.epoch == controller.epoch`，否则 `STALE_SNAPSHOT`；
5. `build_request(snap)` 校验参数：`element_index` 与 `x/y` 二选一、像素坐标必须是整数像素且来自带截图的 snapshot、元素寻址需要 `backend_ref` 等；
6. 调 `backend.act()`；若 `BACKEND_UNAVAILABLE`/未知异常，调用 `controller.invalidate()` 并返回 `outcome_unknown: true`；
7. 成功时返回 `status: ok`、`effect`、`snapshot_id`。

```mermaid
flowchart TB
    A["computer_click / type / key / scroll / drag"] --> B["_check_interactive：非子代理 + 允许澄清"]
    B --> C["session_key_from_context + manager.require"]
    C --> D{"lease.scope == observe_only?"}
    D -->|"是"| E["SCOPE_DENIED"]
    D -->|"否"| F["with session.agent_turn()<br/>抢占 agent 控制器"]
    F --> G{"snapshot_id 匹配<br/>且 snap.epoch == controller.epoch?"}
    G -->|"否"| H["STALE_SNAPSHOT<br/>要求重新 computer_observe"]
    G -->|"是"| I["build_request 校验参数<br/>element_index 与 x/y 二选一<br/>像素需截图 / 元素需 backend_ref"]
    I --> J["backend.act(ActionRequest)"]
    J --> K{"成功？"}
    K -->|"是"| L["返回 status=ok, effect, snapshot_id"]
    K -->|"BACKEND_UNAVAILABLE / 未知异常"| M["controller.invalidate()<br/>epoch += 1"]
    M --> N["outcome_unknown=true<br/>先观察再决定是否重试"]
```

**共享驱动调用映射**（[`driver_calls.py`](../backend/packages/harness/deerflow/community/cua/driver_calls.py)）：

- `ALLOWED_DRIVER_TOOLS` 8 个：`list_windows`、`get_window_state`、`get_desktop_state`、`click`、`type_text`、`press_key`、`scroll`、`drag`；
- `REQUIRED_DRIVER_TOOLS` 只要求 7 个（`get_desktop_state` 可选，用于实时桌面流）；
- 观察窗口：`get_window_state` 参数 `tree_format="markdown"`、`include_accessibility_tree=True`、`include_screenshot`、`max_elements`、`query`、`since="latest"`、`max_image_dimension`；结果读取 `tree_markdown`/`tree_diff`/`snapshot_id`/`returned_element_count`/`screenshot_width`/`screenshot_height`；
- 动作：
  - click：有 `element_index` 时 `element_token = f"{backend_ref}:{index}"`，否则 `pid/window_id/x/y/button/count`；
  - type：`element_token` 或 `pid/window_id` + `text`；
  - key：`key` + `modifiers`；
  - scroll：`direction`/`by="line"`/`amount` + element_token 或坐标；
  - drag：`from_x/from_y/to_x/to_y` + `pid/window_id`；
- 上游错误码归一化：`stale_*` → `STALE_SNAPSHOT`、`screenshot_context_missing` → `SCREENSHOT_REQUIRED`、窗口不存在 → `WINDOW_NOT_FOUND`、权限错误 → `PERMISSION_DENIED` 等；
- frame 宽高优先从 structured 字段拿，否则读 PNG IHDR 头（bytes 16–24 大端）；无图像库依赖；
- `effect` 只允许 `confirmed/partial/unverifiable/suspected_noop/none/unknown`，缺失按 `unverifiable` 处理。

**两种后端调用链对比**：

```mermaid
flowchart LR
    subgraph Remote["remote_cua（推荐，隔离桌面）"]
        RB["CuaRemoteBackend<br/>httpx.AsyncClient"] -->|"GET /health + POST/DELETE /mcp（JSON-RPC + Bearer token）"| BR["desktop-bridge<br/>或外部 cua-spacesd"]
        BR -->|"loopback 随机 token"| CD["cua-driver serve"]
        CD --> D1["Xvfb + Firefox ESR + AT-SPI（自建镜像）"]
    end
    subgraph Local["local_cua_driver（单用户本地）"]
        LB["CuaLocalDriverBackend"] --> SDK["cua_driver SDK<br/>EmbeddedCuaDriverHost"]
        SDK -->|"本地 socket"| CD2["嵌入式 cua-driver 子进程<br/>BOUNDED + manifest"]
        CD2 --> D2["Gateway 宿主机桌面应用<br/>仅 local_driver.apps 白名单"]
    end
    CBE["ComputerBackend 接口"] --> RB
    CBE --> LB
```

#### 后端 1：`remote_cua`

[`community/cua/remote_backend.py`](../backend/packages/harness/deerflow/community/cua/remote_backend.py)：

- 连接 operator 提供的桌面 runtime：自建 `docker/desktop-bridge/`，或第三方 `cua-spacesd`（FSL-1.1-MIT source-available，DeerFlow 不内置/不分发）；
- `CuaRemoteBackend` 用 `httpx.AsyncClient`：`trust_env=False`、`follow_redirects=False`、Bearer token、超时受控；
- `open()`：`GET /health` → MCP 握手 `initialize` → `notifications/initialized` → `tools/list` 分页校验必需工具 → 设置能力 `human_input=True`、`stream=stream_enabled and "get_desktop_state" in tools`；
- 所有 RPC 走 `POST /mcp` JSON-RPC 2.0，响应可能是 JSON 或 `text/event-stream`；
- 请求头：
  - `Authorization: Bearer <remote.token>`（可选）
  - `x-cua-agent-session: <label>`：agent 用会话 label，viewer 用 `<label>-v`；
  - `mcp-session-id`：首次响应头返回后保存；
- 因为 cua-driver 的 snapshot/element token 绑定在一条持久连接上，bridge 侧每个 label 维持持久连接，agent 和 viewer 用不同连接，避免看实时流破坏 Agent token；
- `close()` 会 `DELETE /mcp` 清理使用的 label 会话并关闭客户端；
- 安全：URL 必须是 HTTP(S) 且不能带 userinfo/query/fragment；`http://` 仅 loopback 或显式 `allow_insecure_http: true`（且只用于受信私网）；token 禁止 CR/LF；
- `remote.base_url` 规范化成 `target_id`；Manager 保证一个 target 同时一个会话，bridge 自身也会对第二会话返回 503，DeerFlow 这边映射为 `CAPACITY_EXHAUSTED`。

**自建 `docker/desktop-bridge`**（[`docker/desktop-bridge/`](../docker/desktop-bridge/)）：

- `Dockerfile`：`debian:bookworm-slim` + `at-spi2-core`、`dbus-x11`、`firefox-esr`、`openbox`、`x11-utils`、`xdotool`、`xvfb`、`fonts-dejavu-core`、`python3`；Python 依赖通过 hash 锁定：`cua-driver==0.68.0`、`httpx`、`starlette`、`uvicorn`；
- `entrypoint.sh` 启动顺序：Xvfb（默认 `1280x800x24`）→ `dbus-launch` + AT-SPI 无障碍总线 → openbox → 桌面应用（默认 Firefox ESR，自动重启）→ `cua-driver serve`（仅 loopback，随机 token，每进程）→ bridge（`python3 /opt/desktop-bridge/bridge.py`，默认端口 3211）；
- `bridge.py`（Starlette）：
  - 校验 `DESKTOP_BRIDGE_TOKEN` 或 `CUA_ENV_TOKEN` ≥32 字符；
  - 只实现 `GET /health` 和 `POST/DELETE /mcp`；
  - 工具与参数白名单 `ALLOWED_ARGUMENTS`：只转发 8 个工具及指定参数键，拒绝 `cua-driver` 的 `launch_app`、`run_script`、剪贴板、`screenshot_out_file` 等；
  - `cua-driver serve` 的更多工具被挡在桥外；
  - 每 label 一条持久上游连接，维护 snapshot 索引（最多 64 个 snapshot，LRU）；
  - 动作默认 `delivery_mode: "foreground"`（Xvfb 下后台投递大多不可用）；
  - `type_text` 带 element token 时默认先 click 元素再发真实按键（Firefox 的无障碍文本写入返回成功但不生效）；
  - 单会话容量（`_sessions` 非空时新 label 返回 503），viewer 与 agent 使用不同 label 但共享桌面；
  - 最后一个会话关闭后默认执行 reset（`DESKTOP_RESET_ON_CLOSE=true`，`desktop-reset` 脚本检查窗口并杀掉应用，下一会话从空 home 启动），reset 失败/超时则后续请求 503；
  - 不记录工具参数和结果（可能包含输入文本和密钥）。
- 注意：`docker/desktop-bridge` 是**operator 自建镜像**，DeerFlow 不发布镜像；`cua-driver` 在核心安装里按需下载，但 desktop-bridge 构建时确实安装了同一固定版本。

**K8s/Helm 部署**：

- `deploy/helm/deer-flow/templates/computer-desktop.yaml` 渲染 4 个对象：Deployment（1 replica、Recreate）、Service（默认 ClusterIP 3211）、Egress NetworkPolicy、Ingress NetworkPolicy；
- Deployment 安全：非 root、`allowPrivilegeEscalation: false`、drop ALL capabilities、seccomp RuntimeDefault、只读根文件系统 + 每可写路径 emptyDir、memory-backed `/dev/shm`、无 ServiceAccount token、无 host network/PID/IPC/hostPath；
- Egress NetworkPolicy：只允许 DNS 和公网，屏蔽 10/8、172.16/12、192.168/16、100.64/10、169.254/16（含云 metadata 169.254.169.254）、127/8、fc00::/7、fe80::/10、::1、NAT64 等私有/链路本地段，可加额外 CIDR；NetworkPolicy 始终渲染不可关闭；
- Ingress NetworkPolicy：只允许 Gateway 访问 MCP 端口；
- 文档提醒 CNI 必须真正执行 NetworkPolicy（Calico/Cilium 等），kind 的 kindnet 可能不拦同节点流量，需把 desktop 避开控制面节点或加限制；同时把 Pod/Service CIDR、节点 IP 等加入 blocked CIDR（防止 desktop 里的浏览器访问 NodePort sandbox Provisioner 等）。

#### 后端 2：`local_cua_driver`

[`community/cua/local_backend.py`](../backend/packages/harness/deerflow/community/cua/local_backend.py) + [`installer.py`](../backend/packages/harness/deerflow/community/cua/installer.py)：

- 严格 fail-closed：
  - 生产环境（`DEER_FLOW_ENV`/`ENVIRONMENT` 为 `prod`/`production`）拒绝；
  - 必须 `DEER_FLOW_AUTH_DISABLED=1`（单用户本地模式）；
  - 多 worker / 多实例拒绝；
  - 调用者身份/管理员角色不能放宽这些条件；
- 安装：
  - 核心按平台匹配固定 wheel：macOS universal2（darwin arm64/x86_64）、Linux x86_64/aarch64、Windows amd64/arm64；版本 `0.68.0`，每个 wheel 有固定 SHA-256 和字节数；
  - 默认从 `files.pythonhosted.org` 下载；也支持 `DEER_FLOW_CUA_DRIVER_WHEEL_PATH` 指定离线 wheel；下载时边写边哈希，大小/摘要不匹配就 `SIZE_MISMATCH`/`CHECKSUM_MISMATCH`；
  - 解压到 `{DEER_FLOW_HOME}/integrations/cua-driver/<version>/site`（`installed_driver()` 读取 `manifest.json` 校验 version/sha256 和 `cua_driver/__init__.py`）；
  - 安装入口：Capability Center UI → `POST /api/capabilities/installations`，或 `hitl_approval` 审批后 Agent 调 `computer_install`；
- Open 流程：
  - 再次检查 `local_driver_refusal()` 和禁止环境变量（`CUA_DRIVER_PERMISSION_MODE` 非 bounded、`CUA_DRIVER_DANGEROUSLY_BYPASS_APPROVALS` 存在都拒绝）；
  - 取 `{root}/desktop.lock` OS 文件锁，防多个 DeerFlow 进程同时控制宿主桌面；
  - 在 `{root}/sessions/<lease_id>.yaml` 写能力清单（原子写，权限 0700 目录）：
    ```yaml
    version: 3
    expires_after: "15m"
    idle_timeout: "15m"
    allow:
      tools: [list_windows, get_window_state, click, type_text, press_key, scroll, drag]
    resources:
      apps:
        - bundle_id: com.example.App
          launch: false
          windows: all
      desktop:
        display: false
    ```
    （`apps` 条目二选一：`bundle_id` 或绝对 `executable`；`computer_use.local_driver.apps` 配置）
  - 懒加载 `cua_driver` SDK，用 `EmbeddedCuaDriverHostOptions` 启动嵌入式驱动子进程：`permission_mode=EmbeddedPermissionMode.BOUNDED`、`approve_capability_manifest=True`、`approve_session_policy=False`、`dangerously_bypass_approvals=False`、`CUA_DRIVER_RS_TELEMETRY_ENABLED=false`；
  - 拿 `host.start()` 返回的 socket 路径，连 `sdk.CuaDriver.connect(...)`，调 `list_tools_json()` 校验必需工具；
  - `capabilities = BackendCapabilities(human_input=False, stream=False)`：本机模式没有浏览器实时流和接管输入，人工直接操作宿主桌面；
  - 动作/观察前按平台 PID 发现（macOS `lsappinfo` + `ps`、Linux `/proc` 等）过滤到 manifest 允许的应用，只列/操作这些窗口。

#### 3.6.1 后端实现清单、新增后端步骤与开源可替换生态

##### （1）仓库内的 backend 实现清单

`computer_use.backend` 的类型是 `Literal["remote_cua", "local_cua_driver"]`（`config/computer_use_config.py:139`），工厂 `create_computer_backend()`（`community/cua/__init__.py`）也只分发这两个分支，没有第三个 Community 包：

| backend 值 | 实现类 | 位置 | 说明 |
| --- | --- | --- | --- |
| `remote_cua`（默认） | `CuaRemoteBackend` | `community/cua/remote_backend.py` | 通过 HTTP JSON-RPC 调外部桌面运行时：只调用 `GET /health`、`POST/DELETE /mcp` 和 8 个驱动工具（`list_windows`、`get_window_state`、`get_desktop_state`、`click`、`type_text`、`press_key`、`scroll`、`drag`）。运行时可复用 `docker/desktop-bridge/` 自建镜像（MIT 包：Firefox ESR + Xvfb + AT-SPI + cua-driver + Starlette bridge），或第三方 `cua-spacesd` 等兼容该调用面的运行时 |
| `local_cua_driver` | `CuaLocalDriverBackend` | `community/cua/local_backend.py` | 在 Gateway 本机通过有界子进程内嵌运行 `cua-driver`，控制本机桌面；仅限单用户本地模式、非生产、单 Gateway 进程，需配置 `local_driver.apps` 白名单 |
| （仅测试） | `FakeComputerBackend` | `computer/fake.py` | 单测用假后端，不可通过配置启用 |

两个生产后端都继承 `community/cua/driver_calls.py` 的 `CuaDriverBackend`，共享工具名白名单、参数/结果解析、错误码映射和 effect 归一化。注意实际上对 `remote_cua` 来说，仓库内置的 `desktop-bridge` 镜像是"运行时侧"的一种实现，`cua-spacesd` 是第三方运行时；它们对 DeerFlow 都用同一个 `remote_cua` 后端，只是远端的提供方不同。

##### （2）若要在仓库中新增第三个 CUA 后端

目前没有扩展注册机制（`ExtensionRegistry` 里没有 computer backend 注册项），需要改代码：

1. 在 `ComputerUseConfig.backend` 的 `Literal` 加入新值，并加对应配置段（`config/computer_use_config.py`）；
2. 写一个 `ComputerBackend` 子类（实现 `open` / `close` / `observe` / `act` / `capture_frame` / `dispatch_human_input`，契约见 `computer/backend.py`）；
3. 在 `community/cua/__init__.py` 的 `create_computer_backend()` 增加分支；
4. 在 `community/cua/status.py` 的 `computer_setup_status()` / `readiness_blockers()` 增加就绪检查与 blocker；
5. 视需要更新 `community/cua/tools.py`、`computer/policy.py`（本地/远程拒绝策略）和前端能力中心文案。

如果只是想接入另一个桌面运行时，优先让它兼容桌面 bridge 的调用面（`/health` + `/mcp` + 8 个工具 + session header 行为），就能直接复用 `remote_cua`，不用改 DeerFlow 代码。

##### （3）仓库外可参考的开源桌面驱动 / Computer Use 实现

DeerFlow 只内置了基于 `cua-driver` 的两个后端，但开源生态里还有不少可作为第三后端实现或远程运行时参考的项目（**都不是 drop-in**，需要按上文写 `ComputerBackend` 适配，或封装成兼容 8 工具调用面的运行时）：

| 项目 | 许可/语言 | 路径与定位 |
| --- | --- | --- |
| Microsoft Hybrid Computer Use (HCU) | MIT，Go 核心 + Python SDK（内部用 pyautogui） | 原生无障碍后端：Windows UIA/FlaUI、Linux AT-SPI2、macOS AXUIElement/ScreenCaptureKit；以 MCP server 形式提供 `AX`（无障碍树读写带 ref）与 `GUI`（截图 + 鼠标键盘）两类工具，支持批量动作和 diff；设计目标是比 cua-driver 更强的无障碍优先、像素回退 |
| Agent S / S2 / S3（Simular） | Apache-2.0，Python | 分层规划 + grounding 模型，动作执行底层用 pyautogui；面向 OSWorld / WindowsAgentArena / AndroidWorld 等 benchmark 的开源 GUI agent 框架 |
| UI-TARS Desktop / Agent TARS（字节） | Apache-2.0，TypeScript | 基于 UI-TARS 视觉定位模型的桌面 Agent，像素 + DOM 混合；部分资料显示仓库已归档/只读，可作为参考实现 |
| UFO / UFO2（微软） | 开源，Python | Windows 桌面 Agent，强绑定 Windows UI Automation，偏 Office 应用场景 |
| OpenCUA（xlang-ai） | 开源，NeurIPS 2025 Spotlight | 完整开放栈：标注工具、AgentNet 数据集、OpenCUA 模型（3B–72B）；更偏模型训练/评测而不是运行时驱动 |
| OSWorld（xlang-ai） | Apache-2.0 | Ubuntu/Windows 虚拟机环境（基于 pyautogui 的动作 API），既是 benchmark，也常被当作远程桌面运行时的参考环境 |
| Anthropic computer-use-demo | 开源参考实现 | X11 容器 + xdotool/scrot 的经典 Computer Use 参考实现，展示最简单的"截图 + 输入注入"循环 |
| Vercel Agent Desktop / browser-use macos-use 等 | 开源 | 轻量 Agent 友好 CLI / 原生 macOS accessibility 封装 |
| OmniParser（微软） | MIT | 仅做 grounding：把截图解析为结构化 UI 元素（不是驱动/actuator），需搭配动作执行层使用 |
| 底层库 | 开源 | pyautogui（跨平台鼠标键盘）、pywinauto / Windows UIA、Linux AT-SPI2、macOS AXUIElement、xdotool / ydotool、nut-js 等，可作为自定义后端的基础积木 |
| 通用桌面 MCP server | 开源（许可各异） | 如 `rcoscali/mcp-desktop-control`（pyautogui + UIA + AT-SPI）、`Universal-Computer-Control`（UIA/AT-SPI/OCR/模板/VLM 多级回退）、`je_auto_control`、`mac-use-mcp` 等；通常提供通用 MCP 工具面，**不能直接当作 `remote_cua`**（`remote_cua` 要求固定 8 个 driver 工具和特定的 session/MCP 协议），而且直接作为 MCP server 托管可能会绕过 DeerFlow 的同意租约、控制器仲裁和截图不落盘隔离——仓库的 `community/cua/mcp_detection.py` 正是为此对裸 `cua-driver mcp` 告警 |

选型提醒：

- 如果目标是"换 Driver 但保有完整的租约/审批/接管/脱敏隔离"，最省力的是**保持 `remote_cua` 协议不变**，把目标驱动器/运行时包成 bridge 风格的 `/health` + `/mcp` 8 工具服务；
- 如果想直接复用某个开源 Agent 框架的输入/观察能力，则需要实现 DeerFlow 的 `ComputerBackend` 并处理平台权限、应用白名单、截图与无障碍文本不进 `ThreadState` 等安全不变量；
- 注意许可证差异：`cua-driver` 是 MIT，`cua-spacesd` 是 FSL-1.1-MIT source-available，部分生态项目可能已归档或变更许可，接入前核对当前仓库状态。

### 3.7 人工接管与实时流

`computer_request_takeover` 工具本身是个占位：`@tool` 返回内部错误，真正的逻辑在 `ComputerTakeoverMiddleware`（[`computer/middleware.py`](../backend/packages/harness/deerflow/computer/middleware.py)）：

1. 在 `wrap_tool_call` 拦截已注册的 takeover 工具调用：
   - 子代理返回 `SUBAGENT_FORBIDDEN`；非交互 run 返回 `BLOCKED`；
   - 校验 reason 1–500 字符；
   - 调 `session_manager.request_takeover(key, reason)` 记录接管原因；
   - 返回 `Command(update={"messages": [ToolMessage]}, goto=END)`：`ToolMessage` 的 `artifact.human_input` 是 `{version:1, kind:"human_input_request", source:"computer_takeover", request_id, tool_call_id, title, question, context, input_mode:"single_choice", options:[done, cancel]}`，消息内容 `"Waiting for the user to take control of the desktop."`；
2. `after_model` 的 `_drop_parallel_non_takeover_tools`：如果模型同一回复里把 takeover 和其他工具调用一起发出，保留合法 takeover 调用、丢弃其余调用并打日志，避免 turn 无法正确暂停；
3. `before_model`：若检测到 pending takeover 暂停状态（最后一条是带 takeover artifact 的 ToolMessage），`jump_to=end`，避免下一轮继续乱跑；否则调用 `clear_takeover` 清理上一轮遗留状态。

WebSocket `/api/threads/{thread_id}/computer/stream`（[`app/gateway/routers/computer.py`](../backend/app/gateway/routers/computer.py)）：

- 仅 `remote_cua` 且 `computer_use.stream.enabled: true` 时可用；
- 鉴权：`authorize_owned_thread_stream(..., required_permission=Permissions.THREADS_WRITE)`；校验 thread 存在、当前会话存在、stream config；
- 协议：

| 方向 | 消息 | 说明 |
| --- | --- | --- |
| Server→Client | `{"type":"hello","backend","controller","human_input","lease_expires_in_seconds","takeover_requested","takeover_reason"}` | accept 后第一条 |
| Server→Client | `{"type":"frame_format","mime":"image/png"}` | 首帧前/格式变化时 |
| Server→Client | binary PNG | 原始帧，按 `frame_interval_ms`（默认 1000ms，200–5000）轮询；`HUMAN` 控制时把间隔压到最多 250ms，提升接管响应速度 |
| Server→Client | `{"type":"control","controller":"idle\|agent\|human","you":bool}` | 控制权变化/owner 改变 |
| Server→Client | `{"type":"takeover_requested","reason":...}` / `takeover_cleared` | 去重边沿触发 |
| Server→Client | `input_rejected` | 原因：`CONTROLLER_BUSY / NOT_CONTROLLER / NO_FRAME / INVALID / BACKEND_ERROR / UNSUPPORTED` |
| Server→Client | `{"type":"closed","reason":"SESSION_ENDED"}` + close 4410 | 会话结束 |
| Client→Server | `takeover` / `release` | 申请/释放 human 控制 |
| Client→Server | `click {nx,ny,button,count}` / `scroll {nx,ny,direction,amount}` / `key {key,modifiers}` / `text {text}` | 归一化坐标 0–1，按最新帧尺寸换像素；text ≤2000 字符 |
| 连接拒绝 | close 4409 | 第二个 viewer 在握手前被拒 |

- `DELETE /api/threads/{thread_id}/computer/session` 立即关闭当前会话；`GET` 返回会话元数据（不暴露屏幕/凭据）；
- 前端 `ComputerSessionPanel` 只在消息历史出现 Computer Use 工具时读取 session 状态，有活跃会话时轮询；`use-computer-stream.ts` 维护 WebSocket 握手、重连退避、帧 ObjectURL 回收、输入节流；`computer-takeover-card.tsx` 展示接管原因和 Take over/Release/Done/Cancel；
- `takeover`/`release` 只改变桌面控制权；用户 Done 或发下一条聊天消息才会触发新 run，新 run 的 `before_model` 清理 takeover 状态；Agent 必须重新 observe。

```mermaid
sequenceDiagram
    participant A as Agent
    participant M as ComputerTakeoverMiddleware
    participant SM as ComputerSessionManager
    participant R as Run(LangGraph)
    participant UI as 前端接管卡片 + Desktop 面板
    participant WS as Gateway /computer/stream
    participant B as Backend（桌面）
    A->>M: 调用 computer_request_takeover(reason="需要登录")
    M->>M: wrap_tool_call 校验（非子代理 / 允许澄清 / reason）
    M->>SM: request_takeover(key, reason)
    M-->>R: Command(ToolMessage artifact.human_input, goto=END)
    R-->>UI: waiting_for_input（human_input_request, source=computer_takeover）
    UI->>WS: 连接 + {"type":"takeover"}
    WS->>SM: controller.acquire_human(viewer_id)
    WS->>B: capture_frame() 轮询（HUMAN 时间隔 ≤250ms）
    UI->>WS: click/scroll/key/text（nx/ny 归一化）
    WS->>B: dispatch_human_input(event)
    UI->>WS: {"type":"release"}
    WS->>SM: controller.release_human()（回 idle, epoch += 1）
    UI->>R: 点击 Done / 发送下一条回复
    R->>R: 新 run；before_model clear_takeover
    A->>A: 必须重新 computer_observe（旧 snapshot 已 Stale）
```

### 3.8 密钥输入

`computer_type_secret(snapshot_id, secret_ref, element_index?)` 只在 `computer_use.secrets` 非空时注册：

```yaml
hitl_approval:
  always_ask_tools:
    - computer_session_start
    - computer_type_secret
computer_use:
  secrets:
    crm_password: CRM_DESKTOP_PASSWORD   # 写裸环境变量名，不要写 $CRM_DESKTOP_PASSWORD
```

规则：

- 配置只保存引用名 → 环境变量名的映射，最多 32 个引用；引用名/环境变量名格式校验，错误不 echo 值；
- 工具每次调用都必须人工审批；审批卡展示 `secret_ref`/`snapshot_id`/`element_index`，不展示值；
- 检查交互模式、引用存在、租约 full、controller、snapshot 后，才从 Gateway 环境读取值；
- 值限制：非空、≤2000 字符、无控制字符（避免换行代替 Enter 提前提交）；
- 值不进工具参数/结果/审批卡/Guardrail 输入/ToolMessage/checkpoint/RunJournal/trace/日志；
- 值会随 `type_text` 发给后端/桌面 runtime（`remote_cua` 走 HTTP(S)），所以仍需信任传输和 runtime；
- 后续观察：accessibility tree 文本中当前配置密钥值的精确出现会替换为 `[redacted secret]`；**截图不脱敏**、部分/格式化显示不保证、环境变量后续修改会导致脱敏失效；
- 错误只提引用名（`SECRET_REF_UNKNOWN` / `SECRET_UNAVAILABLE`），不暴露变量名或值。

### 3.9 开源组件、许可证与打包策略

| 组件 | 许可 | DeerFlow 策略 |
| --- | --- | --- |
| `cua-driver`（Rust 二进制 + Python SDK，trycua/cua） | MIT | 可选；核心按需从 PyPI 下载固定版本并校验 SHA-256，不打包进 DeerFlow 发布包；自建 `docker/desktop-bridge` 镜像在构建时安装同一个 pin |
| `docker/desktop-bridge/`（bridge.py、Dockerfile、entrypoint） | DeerFlow 自己的代码（MIT） | 可选，永不发布镜像；镜像额外装 Debian 包 |
| Xvfb / D-Bus / at-spi2-core | 系统包（AT-SPI 是 LGPL-2.1） | 仅存在于 operator 自建镜像 |
| Openbox | GPL-2.0 | 仅存在于 operator 自建镜像 |
| Firefox ESR | MPL-2.0 | 仅存在于 operator 自建镜像，普通独立程序 |
| `cua-spacesd`、`cua-relay`、`cua-spaces*`、`cua-media-*`、Spaces viewer | FSL-1.1-MIT（source-available，非 OSI 开源） | 从不 vendoring/安装/再分发；operator 可作为外部 runtime 提供，DeerFlow 只 HTTP 对接 |
| `cua-perception`（OmniParser，AGPL-3.0-only）、`libs/python/som` / `cua-som`（AGPL-3.0-or-later） | AGPL-3.0 | 排除；DeerFlow 从不调用 `install_extension` / `parse_visual_regions`，lockfile/镜像里没有这些包 |
| `cua-sandbox` | 未使用 | 它 pin `grpcio==1.78.0`，与本仓库锁定 `1.81.1` 冲突；所以 `remote_cua` 直接用 `httpx`，不走 gRPC |

宿主层依赖：

- LangChain/LangGraph：`@tool`、`AgentMiddleware`（`wrap_model_call`、`wrap_tool_call`、`before_model`、`after_model`）、`Command(goto=END)`、interrupt/resume；
- FastAPI/Starlette/uvicorn + WebSocket：Gateway 的 `/computer/stream`、`/browser/stream`；
- httpx：remote_cua 客户端、desktop-bridge 上游连接、wheel 下载；
- Pydantic：配置模型与工具参数校验；
- PyYAML：本地驱动 capability manifest；
- asyncio：会话定时器、后台任务、`asyncio.to_thread` 卸载阻塞调用；
- 不需要 Pillow：PNG 尺寸直接读 IHDR 头，帧不转码。

### 3.10 Capability Center 与安装体验

`Workspace › Capabilities › Computer use` 面板（前端 `computer-use-plugin-settings.tsx` + 后端 `computer_capability.py` / `computer_setup_status`）展示：

- enabled / 配置的 backend / 是否配置 endpoint（`remote_cua`）或是否安装 pinned `cua-driver`（`local_cua_driver`）／是否可以真正启动会话；`enabled`、`installed`、`ready` 是三个独立状态；
- 每条注册/ready 阻塞原因（按顺序）：缺 HITL 审批、多进程、`remote.base_url` 未配或不安全、`local_driver.apps` 为空、驱动未安装等；
- macOS 权限在面板刚打开时显示 **Not checked**（列表接口不加载 native driver），要模型调用 `computer_setup_status` 才会真实探测 Accessibility / Screen Recording；
- **Install cua-driver** 按钮只在 Gateway 会接受安装时出现：backend=`local_cua_driver`、单用户本地模式（`DEER_FLOW_AUTH_DISABLED=1`、非生产）、单 Gateway 进程、平台在 pinned 构建列表、尚未安装、且管理员；
  - 发一次 `POST /api/capabilities/installations`，`plugin_id: "computer-use"`；面板显示下载/校验进度；失败显示原因（配置拒绝/不支持平台/下载或校验失败），**不自动重试**；
  - `computer_use.local_driver.allow_agent_install` 只控制 Agent 的 `computer_install` 工具，不影响这个 UI 按钮；
- 其他情况面板说明为什么不可安装（disabled、remote、production、多用户、多进程、不支持平台）。

---

## 四、两条路线对比（修正版）

| 维度 | 浏览器自动化 | 桌面应用驱动（Computer Use） |
| --- | --- | --- |
| 底层引擎 | Playwright（DeerFlow 封装） | `cua-driver`（MIT，外部/嵌入执行）；`remote_cua` 还可连外部 `cua-spacesd` |
| 配置 | `tools:` 中启用 `browser` 组 + `browser` extra | `computer_use:` + HITL + 单 Gateway 进程 |
| 观察空间 | DOM/ARIA 结构化元素列表（文本）+ 进度截图 artifact | accessibility tree 文本 + 可选 PNG 截图 |
| 动作空间 | `[ref]` 语义索引 → `[data-df-ref=N]` CSS 选择器 | **混合**：`element_index` → `element_token` 语义寻址，或像素 `(x,y)` / 键盘 / 拖拽 |
| 定位方式 | DOM-based / structured grounding | accessibility-tree + vision hybrid grounding（纯视觉仅像素路径） |
| 学术/行业术语 | a11y-tree / DOM-based grounding | GUI grounding / visual grounding（混合方案） |
| 会话键 | `thread_id`（无 `thread_id` 时 `"default"`） | `(user_id, thread_id, thread_incarnation)` |
| 生命周期/容量 | 进程内 `BrowserSessionManager`，idle + max_sessions LRU/pin，容量满拒绝 | 进程内 `ComputerSessionManager`，Consent Lease TTL/idle，同一 target 单会话，`CAPACITY_EXHAUSTED` |
| 控制权模型 | 无 `idle/agent/human` 状态机；Agent 工具与 Live 输入共用 session，单 viewer | 显式状态机 `idle/agent/human`；human→agent 不直切，释放/失效递增 epoch |
| 观察持久化 | 工具结果含 URL/title/元素；进度截图保存到 outputs 下 `.browser-frames`（隐藏目录） | 屏幕文本/截图/窗口标题只存进程内；模型请求临时注入 `hide_from_ui` 消息，不落 checkpoint/日志 |
| 多用户/多进程 | 会话进程内，建议单 worker | 强制单 Gateway 进程（注册门禁） |
| 安全边界 | SSRF URL 校验 + 请求守卫 + SOCKS5 二次解析；CDP 模式需显式 `allow_unguarded_cdp`；页面文本不可信清洗 | HITL 审批 + 租约 + 控制器/epoch + snapshot 校验 + 8 工具/参数白名单 + K8s NetworkPolicy；本地模式单用户 fail-closed |

**本质差异**：浏览器能解析 DOM，模型用文本结构和 `[ref]` 就能行动；原生桌面没有统一语义接口，只能靠无障碍树（部分应用有）+ 图像，必要时要退到像素坐标。因此桌面驱动的风险面更大（真实桌面、任意应用、截图可能含敏感内容），所以需要更重的会话治理与数据不落盘约束。

---

## 五、同一操作的两种写法：浏览器 vs 桌面

任务都设为：“在搜索框输入 `deer-flow` 并提交”。

### 5.1 浏览器自动化（DOM 语义寻址）

模型侧看到的工具调用序列：

```json
{"name": "browser_navigate", "args": {"url": "https://example.com"}}
```

工具返回的文本（摘要）：

```text
Navigated to https://example.com.

URL: https://example.com
Title: Example

Interactive elements (address them by [ref] number):
[3] input type=text: Search
[4] button: 提交
```

模型继续调用：

```json
{"name": "browser_type", "args": {"ref": 3, "text": "deer-flow", "submit": false}}
{"name": "browser_click", "args": {"ref": 4}}
```

对应的内部实现大致是：

```python
# session.py::_type / _click（运行在 _PlaywrightLoopThread 上）
selector = f'[data-df-ref="{ref}"]'
await page.fill(selector, text)
if submit:
    await page.press(selector, "Enter")

locator = page.locator(selector)
if await locator.count() == 0:
    raise RuntimeError(f"element [{ref}] is no longer on the page; call browser_snapshot to get fresh refs")
await locator.first.scroll_into_view_if_needed(timeout=_CLICK_TIMEOUT_MS)
await locator.first.click(timeout=_CLICK_TIMEOUT_MS)
# 动作后重新快照，返回新的 ref 列表
snapshot = await self._snapshot_impl(page)
```

特点：模型不需要视觉能力；定位交给 DOM 查询；动作后自动刷新快照；截图仅作为进度/前端展示/用户主动请求的 artifact。

### 5.2 Computer Use（先审批租约，再混合寻址）

假设模型已经通过 `computer_session_start` 申请到 `full` 租约（10 分钟，需 HITL 审批），并且前面通过列窗口知道了目标窗口 `window_id=12`。把它和浏览器流程对照着看：

**第 0 步：开个“桌面授权会话”**（对应浏览器首次 `browser_*` 自动创建 session，但桌面更危险，所以要审批 + TTL）：

```json
{"name": "computer_session_start", "args": {"scope": "full", "ttl_minutes": 10}}
```

返回值告诉模型会话已开始/续期、`scope`、剩余租约秒数和是否有 `human_takeover` 能力。

**第 1 步：观察窗口**（类似 `browser_snapshot`，但返回的东西分两路走）：

```json
{"name": "computer_observe", "args": {"window_id": 12, "include_screenshot": true}}
```

模型收到的 `ToolMessage` 只有**元数据**，看不到屏幕内容：

```json
{
  "snapshot_id": "obs_3f2a...",
  "kind": "window",
  "window_id": 12,
  "element_count": 3,
  "elements_addressable": true,
  "truncated": false,
  "screenshot": "attached"
}
```

真正的无障碍树文本（示意；实际编号由 `cua-driver` 的 tree 生成）和截图存在进程内的 `StoredObservation` 里：

```text
window_id=12 app="记事本" title="新建笔记"
[1] button: 取消
[2] input: 标题
[3] button: 保存
```

`ComputerObservationMiddleware` 在**下一次模型请求**里把它临时包装成隐藏消息注入（如果模型支持 vision 才额外带 PNG 截图块）：

```text
<computer_observation snapshot_id="obs_3f2a..." kind="window" window_id="12" truncated="false">
window_id=12 app="记事本" title="新建笔记"
[1] button: 取消
[2] input: 标题
[3] button: 保存
</computer_observation>
```

这一步和浏览器最大的区别：浏览器把元素列表直接放在 `ToolMessage` 里返回；桌面把内容留在进程内存，只在模型请求前临时注入，所以不会进 checkpoint / RunJournal / trace。

**第 2 步：模型选目标并操作**。有两种寻址方式：

```json
// 路径 A：无障碍树可寻址（语义寻址，首选；[2] 就是上面树里的编号）
{"name": "computer_click", "args": {"snapshot_id": "obs_3f2a...", "element_index": 2}}
{"name": "computer_type", "args": {"snapshot_id": "obs_3f2a...", "text": "deer-flow", "element_index": 2}}
{"name": "computer_key", "args": {"snapshot_id": "obs_3f2a...", "key": "Return"}}
```

```json
// 路径 B：没有可寻址元素 / 需要像素操作（视觉寻址，需带截图的 snapshot）
{"name": "computer_click", "args": {"snapshot_id": "obs_3f2a...", "x": 320, "y": 180}}
{"name": "computer_drag", "args": {"snapshot_id": "obs_3f2a...", "from_x": 320, "from_y": 180, "to_x": 600, "to_y": 500}}
```

路径 A 和浏览器 `[ref]` 很像，但底层不是 CSS 选择器：`driver_calls.py` 把 `element_index` 拼成 driver 的 element token（`backend_ref:index`）再调用驱动：

```python
# 元素路径
token = f"{request.backend_ref}:{request.element_index}"  # 例如 "snap_xxx:2"
result = await self._invoke("click", {"element_token": token, "button": request.button}, is_action=True)

# 像素路径
result = await self._invoke(
    "click",
    {
        "pid": pid,
        "window_id": request.window_id,
        "x": request.x,
        "y": request.y,
        "button": request.button,
        "count": request.count,
    },
    is_action=True,
)
```

**第 3 步：动作返回结果**（浏览器会自动重拍快照；桌面不会自动 observe）：

```json
{"status": "ok", "effect": "unverifiable", "snapshot_id": "obs_3f2a..."}
```

- `effect: unverifiable` 表示驱动无法确定操作是否真的生效（桌面应用行为不可控，多数动作都是这个值），不是失败；
- 所以模型通常应该再调用一次 `computer_observe(window_id=12, ...)` 看最新界面，而不是拿旧 snapshot 连续盲操作；
- 如果这次动作超时/断连，返回 `outcome_unknown: true` 并递增 `epoch`；旧 snapshot 立即失效，必须重新 observe；
- 如果中间用户通过实时流接管过桌面，释放后 `epoch` 也会递增，旧 snapshot 同样 `STALE_SNAPSHOT`。

`element_index` 与 `x/y` 不能同时给；像素坐标必须来自带截图的 snapshot；元素寻址要求 snapshot 的 `backend_ref` 非空（否则 `ELEMENTS_UNAVAILABLE`）。

### 5.3 两条路线一表看区别

| 步骤 | 浏览器自动化 | Computer Use |
| --- | --- | --- |
| 开始会话 | 首次 `browser_*` 自动创建 BrowserSession | `computer_session_start`（需审批，申请 lease） |
| 观察 | `browser_navigate`/`browser_snapshot` 返回文本元素列表 | `computer_observe` 返回 `snapshot_id`；文本/截图暂存内存并临时注入模型 |
| 定位 | `[ref]` → `[data-df-ref="N"]` CSS 选择器 | `element_index` → `element_token`，或像素 `x/y` |
| 动作 | `browser_click` / `browser_type` 等 | `computer_click` / `computer_type` / `computer_key` ... |
| 动作后 | 自动重新快照（新 ref） | 返回 `effect`；通常要手动 `computer_observe` 再确认 |
| 结束 | `browser_close` 或 LRU/idle 回收 | `computer_session_close`、TTL/idle 过期、用户撤销等 |

---

## 六、常见误解与源码纠正清单

这一节来自对“整理稿”的逐条源码核对，面试/写文档时最容易说错：

1. **`cua-driver` 是否打包进镜像**
   - 核心发布包不打包，按需下载固定 wheel；
   - 自建 `docker/desktop-bridge` 镜像（operator 自己 build）在构建时安装 `cua-driver==0.68.0`；DeerFlow 不发布该镜像。
   - 本地驱动安装路径是 `{DEER_FLOW_HOME}/integrations/cua-driver/0.68.0/site`（不是 `site-packages`）。

2. **“两种后端都落到 8 个工具”**
   - 共享白名单是 8 个，但 `REQUIRED_DRIVER_TOOLS` 是 7 个（`get_desktop_state` 可选，实时流需要它）；
   - `local_cua_driver` 的 manifest 只允许 7 个工具，不提供 human_input/stream；本地是嵌入式 SDK，不是 HTTP bridge。

3. **“桌面驱动是纯视觉/坐标寻址”**
   - 错。它同时支持 `element_index`（元素 token 语义寻址）和像素坐标；像素动作才要求带截图的 snapshot。应称为混合 grounding。

4. **“每次控制权切换都递增 epoch”**
   - 错。`acquire_agent`/`acquire_human` 不递增；`release_human` 和 `controller.invalidate()`（动作失败/结果未知等）才递增。

5. **“同 key 重新 start 总是复用 backend/epoch”**
   - `remote_cua` 支持原地续期（复用）；`local_cua_driver` 不支持，会关闭并重新打开，创建新 controller。

6. **“缺少任何前置条件都只注册 setup_status”**
   - 注册门禁 `registration_blockers` 包括：未启用、HITL 关闭、缺少 `computer_session_start` approval、缺少 `computer_install`/`computer_type_secret` approval、多进程；命中才只注册 `computer_setup_status`；
   - `readiness_blockers`（`remote.base_url` 未配/不安全、本地 apps 空、驱动未安装、unsupported platform、local refusal）不阻止工具注册，而是在 `computer_session_start` / `computer_setup_status` 返回具体错误。

7. **“密钥值永不进 prompt”**
   - 值不进工具参数、审批卡、Guardrail 输入、ToolMessage、checkpoint、journal、trace、日志；
   - 但值会发给桌面 runtime；后续 accessibility tree 文本会脱敏精确匹配，**截图不脱敏**，部分/格式化显示/环境变量变更可能绕过；文档明确提示只输入密码框。

8. **`ComputerObservationMiddleware` 不是每轮都注入**
   - 只有当前 turn 最近一次 AI 消息之后有成功的 `computer_observe` 结果、session 能查到 snapshot、且交互模式允许；文本总注入（有上限），图片仅在 `supports_vision` 且非 Codex Responses 时注入，最多 2 帧。

9. **第二个 viewer 的错误**
   - WebSocket 握手前拒绝是 close `4409`；`attach_viewer`/控制器冲突是 `CONTROLLER_BUSY`；同 viewer 重复 takeover 幂等。

10. **浏览器快照格式**
    - 真实输出是 `[N] tag/role type=...: name`，带 `URL:`/`Title:`/`Interactive elements...` 标题；不是 `[3] input "Search" (text)`。
    - 浏览器自动化还自动产生进度截图（JPEG，`browser_view`/artifacts），不是完全不截图。
    - CDP 挂接要 `allow_unguarded_cdp: true` 才允许，不只是“不装守卫”。
    - 浏览器 Live 没有 Computer Use 那种 `idle/agent/human` 控制器；它是单 viewer 的实时帧 + 输入注入。

11. **`cua-spacesd` 不是“闭源”**
    - 准确说法是 **FSL-1.1-MIT（source-available, not open source）**；DeerFlow 不 vendor/安装/分发，只允许 operator 外部提供并 HTTP 对接。

12. **浏览器自动化的“无截图”说法**
    - 定位和状态理解靠 DOM 快照文本；但每个动作会自动保存进度 JPEG 到隐藏 `.browser-frames` 目录，用于前端展示和 Live；`browser_screenshot` 工具按需产生 PNG artifact。所以“不把截图作为主要定位输入”更准确。

---

## 七、从爬虫脚本到 Agentic Browser 的心智转换

如果你已有 Playwright 爬虫经验，可以这样迁移：

1. **选择器改成 `[ref]` 菜单**：模型不生成 CSS 选择器，工具返回 `[N]` 列表；选择哪一项由模型文本推理决定。
2. **每一步都要重新观察**：SPA 重渲染后旧 ref 会失效；DeerFlow 每次动作后主动重拍快照，`count()==0` 快速失败，不让你等 30s 超时。
3. **会话有生命周期**：以前一个脚本跑完关浏览器；现在同线程跨多轮对话共享 session，必须用 pin/idle/LRU/上限管理，否则 Gateway 会漏 Chromium 进程。
4. **网络出口是受控的**：不能随手访问 `127.0.0.1`/内网/云 metadata；URL 校验只是第一层，浏览器重定向/子资源需要 request guard，DNS 解析与连接之间需要 SOCKS5 代理固定已校验地址；CDP 挂接用户 Chrome 要显式承担风险。
5. **页面文本是不可信输入**：清洗只负责移除伪造框架标签/边界标记，不负责判断网页文字是不是“提示注入”。
6. **桌面是另一套世界**：没有 DOM，模型拿到的是无障碍树 + 截图；动作可以是 element token 或像素坐标；有租约、审批、单控制器、epoch、人工接管、不落盘等治理层。

---

## 八、可运行的最小示例：用 60 行 Python 理解两个核心不变量

> **这个示例是干什么的？**
>
> 它不是真实运行 Playwright 或 `cua-driver`，也不包含桌面点击/截图/HTTP/审批。它只是把两条路线里**最容易混淆的两个规则**各抽出一个最小模型，让你不装依赖、直接 `python demo.py` 就能看到现象：
>
> - `PageSnapshot` 模拟浏览器自动化的 `[ref]`：**ref 是按当前页面顺序临时编的编号**；页面重渲染后编号会重排，旧的 ref 可能指向别的元素或直接消失，所以真实工具动作后必须重拍快照；
> - `Controller` 模拟 Computer Use 的 `SessionController`：**人工释放控制时 epoch+1**，之前拿到的 `snapshot_id` 全部作废，Agent 必须重新 `computer_observe`。
>
> 它**不能**帮你理解真实的浏览器网络请求、Playwright 操作、桌面无障碍树、cua-driver 调用、租约审批或 WebSocket 接管——这些分别看 [2.4](#24-具体走查在搜索框里输入关键词并提交) 和 [5.2](#52-computer-use先审批租约再混合寻址)。这里只是用最小代码验证“编号是临时的”和“epoch 失效规则”这两个直觉。

保存为 `demo.py` 后运行：

```python
# 运行方式: python demo.py
from dataclasses import dataclass

@dataclass(frozen=True)
class Element:
    tag: str
    name: str
    type: str = ""
    visible: bool = True

class PageSnapshot:
    """教学简化：对应 browser_automation/session.py 的快照与失效规则。"""
    def __init__(self, nodes):
        self.nodes = []
        ref = 0
        for node in nodes:
            if not node.visible:          # 真实实现里过滤 display:none / visibility:hidden / 宽高为 0
                continue
            ref += 1
            self.nodes.append((ref, node))
        self.refs = {ref: node for ref, node in self.nodes}

    def render(self):
        lines = [
            "URL: https://example.com",
            "Title: Example",
            "",
            "Interactive elements (address them by [ref] number):",
        ]
        for ref, node in self.nodes:
            detail = f" type={node.type}" if node.type else ""
            lines.append(f"[{ref}] {node.tag}{detail}: {node.name}")
        return "\n".join(lines)

    def resolve(self, ref):
        node = self.refs.get(ref)
        if node is None:
            raise RuntimeError(
                f"element [{ref}] is no longer on the page; call browser_snapshot"
            )
        return node

class Controller:
    """教学简化：对应 computer/session.py 的 SessionController 状态机。"""
    def __init__(self):
        self.state, self.epoch = "idle", 0

    def acquire_agent(self):
        assert self.state == "idle", f"CONTROLLER_BUSY ({self.state})"
        self.state = "agent"

    def release_agent(self):
        assert self.state == "agent"
        self.state = "idle"

    def acquire_human(self):
        assert self.state == "idle", f"CONTROLLER_BUSY ({self.state})"
        self.state = "human"

    def release_human(self):
        assert self.state == "human"
        self.state = "idle"
        self.epoch += 1


print("=== 1. 浏览器快照：ref 是临时编号 ===")
snap = PageSnapshot([
    Element("input", "Search", type="text"),
    Element("button", "提交"),
    Element("a", "隐藏元素", visible=False),
])
print(snap.render())
print("模型选 [1]：", snap.resolve(1).name)

print("\n=== 2. 页面重渲染后：旧 ref 失效，需要新快照 ===")
new_snap = PageSnapshot([
    Element("button", "登录"),
    Element("input", "Search", type="text"),
])
try:
    new_snap.resolve(3)      # 旧快照里 [3] 可能是别的元素；新快照里根本不存在 3
except RuntimeError as exc:
    print("stale ref:", exc)
print(new_snap.render())

print("\n=== 3. 桌面控制器：human 释放后必须重新 observe ===")
controller = Controller()
controller.acquire_agent()
print("agent 操作中：", controller.state, "epoch =", controller.epoch)
controller.release_agent()
controller.acquire_human()
print("human 接管中：", controller.state, "epoch =", controller.epoch)
controller.release_human()
print("human 释放后：", controller.state, "epoch =", controller.epoch)
```

输出（已验证）：

```text
=== 1. 浏览器快照：ref 是临时编号 ===
URL: https://example.com
Title: Example

Interactive elements (address them by [ref] number):
[1] input type=text: Search
[2] button: 提交
模型选 [1]： Search

=== 2. 页面重渲染后：旧 ref 失效，需要新快照 ===
stale ref: element [3] is no longer on the page; call browser_snapshot
URL: https://example.com
Title: Example

Interactive elements (address them by [ref] number):
[1] button: 登录
[2] input type=text: Search

=== 3. 桌面控制器：human 释放后必须重新 observe ===
agent 操作中： agent epoch = 0
human 接管中： human epoch = 0
human 释放后： idle epoch = 1
```

对应真实源码：

| demo 里的东西 | 真实代码 | 说明 |
| --- | --- | --- |
| `PageSnapshot.render()` | [`session.py`](../backend/packages/harness/deerflow/community/browser_automation/session.py) 的 `PageSnapshot.render` / `SnapshotElement.render` | 输出 `[N] tag type=...: name`；demo 省略了 role 等字段 |
| `resolve()` 抛错 | `_click()` 的 `count() == 0` 检查 | 真实信息为 `element [ref] is no longer on the page; call browser_snapshot to get fresh refs` |
| `Controller` | [`computer/session.py`](../backend/packages/harness/deerflow/computer/session.py) 的 `SessionController` | demo 只演示 `agent` 操作和 `human` 释放后 epoch+1；真实还有 `invalidate()`（动作超时/异常）也会 epoch+1 |
| demo 没演示的 | 浏览器 SSRF/代理/Live、桌面租约/审批/cua-driver/截图注入/接管 | 分别看第 2.6~2.8 节和第 3.4~3.8 节 |

一句话：**demo 只是把“ref 会失效”和“epoch 会因人工释放而失效”这两个面试常问的抽象规则变成可运行证据**；真正要看懂 Computer Use 的“观察到动作”流程，重点看 [5.2](#52-computer-use先审批租约再混合寻址) 里带 `[2] input: 标题` 的具体例子，而不是这个教学 demo。

---

## 九、常见排错

### 浏览器自动化

| 现象 | 排查 |
| --- | --- |
| Gateway 启动失败/UI 不显示 Browser | Playwright 是否安装：`uv sync --extra browser && uv run playwright install chromium`；`config.yaml` 是否启用了 `browser_navigate` |
| 多 worker 报 browser session 错误 | 必须单 Gateway worker（`GATEWAY_WORKERS=1`、`WEB_CONCURRENCY` 未设或 1）；会话是进程内的 |
| 导航被拒绝 | URL 必须是 http(s)，默认拦截私网/loopback/metadata；本地调试信任环境才设 `allow_private_addresses: true` |
| CDP 连接直接报错 | 设置 `allow_unguarded_cdp: true` 并确认是受信本地 Chrome；否则 fail-closed |
| ref 突然失效 | 页面/SPA 变化；重新 `browser_snapshot`，不要复用旧 ref |
| Live 面板看到 “capacity full” | 到 `max_sessions` 上限；关闭不用的会话/面板；pinned 会话不能被驱逐 |
| 页面文字像是系统指令 | 框架只中和伪造边界，不判断普通文本；不要信任网页内容作为指令 |

### Computer Use

| 现象 | 排查 |
| --- | --- |
| 工具只有 `computer_setup_status` | 看 `registration_blockers`：`computer_use.enabled`、HITL enabled、`computer_session_start` 在 `always_ask_tools`、多进程、必要的 `computer_type_secret`/`computer_install` 审批 |
| `computer_session_start` 报配置错误 | 看 `readiness_blockers`：`remote.base_url` 是否配置且安全（HTTPS 或显式 allow_insecure_http）、`local_driver.apps` 是否非空、驱动是否安装、平台是否有 pinned wheel |
| `BACKEND_NOT_CONFIGURED` / `DRIVER_NOT_INSTALLED` / `LOCAL_BACKEND_REFUSED` | 对应 readiness/local refusal；本地模式要求非生产、`DEER_FLOW_AUTH_DISABLED=1`、单进程 |
| `CAPACITY_EXHAUSTED` | 同一个 remote endpoint 已被另一个会话占用（一个 endpoint 同时一个会话），或 target 正在关闭/打开；等待/换 endpoint |
| `CONTROLLER_BUSY` | Agent 正在执行另一个 `computer_*`（一次只允许一个），或 human 通过实时流持有控制，或第二个 viewer 冲突（握手前可能表现为 close 4409） |
| `STALE_SNAPSHOT` | snapshot 不是最近一次 observe、epoch 变了（人工释放/动作超时）、或需要重新 observe |
| 看不到截图/ `screenshot: unavailable_model` | 模型没有 `supports_vision: true` 或是 Codex Responses；`include_screenshot` 未传；frame 超过大小上限 |
| Live 面板不可用 | `local_cua_driver` 不支持远程流；或 `computer_use.stream.enabled: false`；或 backend 缺 `get_desktop_state`；或已有另一个 viewer |
| 动作结果 `unverifiable` / `outcome_unknown` | 桌面驱动多数动作无法确认效果，重新 `computer_observe` 核对；`outcome_unknown` 时不要盲目重试，先观察 |
| 密钥输入失败 | `secret_ref` 是否配置；审批是否 required；环境变量是否设置且无控制字符/超 2000 字符；注意截图可能泄漏明文 |

---

## 十、自测题

1. **浏览器自动化的 `[ref]` 从哪来？为什么不用 CSS 选择器？**  
   `_SNAPSHOT_JS` 给可见可交互元素打 `data-df-ref`，返回结构化列表（最多 200 个）；模型只做文本/结构推理，避免猜选择器与多模态依赖。

2. **为什么 Playwright 操作要在私有线程事件循环里跑？**  
   Playwright 对象 loop-affine，而工具调用可能来自不同 loop；私有 daemon loop + `asyncio.wrap_future` 解耦，类似 BoxLite provider 的 loop 桥接。

3. **浏览器自动化的 SSRF 防护有哪几层？**  
   URL 预校验 + 页面请求守卫（拦截重定向/子资源/弹窗到私网/metadata）+ 本地 SOCKS5 代理用 `egress_resolver` 解析一次并固定已校验地址（防 DNS rebinding）；WebRTC UDP 不覆盖；CDP 模式不装守卫且需显式 `allow_unguarded_cdp`。

4. **浏览器为什么必须单 worker？**  
   会话、Playwright 对象和私有事件循环都是进程内/线程亲和状态，普通 uvicorn worker 分派不保证线程亲和；多 worker 会导致会话不可见或 loop 错误。

5. **Computer Use 的底层开源库是什么？许可证边界是什么？**  
   核心是 MIT 的 `cua-driver`（trycua/cua，固定 `0.68.0`，按需下载 SHA-256 校验）；desktop-bridge 是自建 Debian/系统包组合；`cua-spacesd` 是 FSL-1.1-MIT source-available 外部 runtime，不内置；AGPL 的 `cua-perception`/`cua-som` 排除；`cua-sandbox` 因 gRPC 冲突不用。

6. **`ComputerSessionKey` 为什么比浏览器多 `thread_incarnation`？**  
   桌面会话更重更危险，线程重建/恢复后不应复用旧控制权和旧快照。

7. **`epoch` 什么时候递增？**  
   只在 `release_human()`（人工释放）和 `controller.invalidate()`（写操作超时/异常/结果未知）时递增；acquire/release agent 不递增。

8. **为什么 `human` 不能直接切回 `agent`？**  
   防止 Agent 在人工刚释放后立即用旧桌面快照继续操作；必须先回 `idle`、递增 epoch，强制重新 `computer_observe`。

9. **Computer Use 的观察内容为什么不会进 checkpoint？**  
   观察只存进程内 `StoredObservation`；`ComputerObservationMiddleware` 只在 `wrap_model_call` 的请求副本里临时追加 `hide_from_ui` HumanMessage，不返回 state update；tracing callback 也会过滤。

10. **桌面操作支持哪些寻址方式？**  
    `element_index`（共享层转 `backend_ref:index` 的 element_token）或像素坐标 `(x,y)` + 键盘/拖拽；像素操作要求带截图的 snapshot，元素寻址需要 `backend_ref`。

11. **`computer_request_takeover` 为什么不是普通工具执行？**  
    `ComputerTakeoverMiddleware` 拦截它，写 `human_input_request` artifact + `Command(goto=END)` 暂停 run；前端接管卡片引导用户通过 WebSocket 接管，之后下一条回复触发新 run。

12. **`computer_use.remote.token` 和桌面 runtime 的关系？**  
   Gateway 用 Bearer token 访问 bridge/runtime；bridge 还会为上游 cua-driver 生成独立随机 token 仅监听 loopback；token 只在 Gateway/operator 侧，不能暴露给用户或 sandbox 代码。

---

## 十一、面试官角度的问题与回答

### Q1：请你介绍一下 DeerFlow 的浏览器自动化和 Computer Use 是怎么实现的？为什么要做成两套？安全边界分别在哪里？

**考什么**：能否先分清两条技术路线，再讲清底层执行、宿主治理和风险模型；也考察有没有读过源码而不是只背概念。

**参考回答**（结构化口述版，约 90 秒）：

- **先给结论**：它们是两套独立能力，不是同一套引擎的两个配置。**浏览器自动化**是 Playwright 驱动的有状态页面操作，靠 DOM 结构化快照和 `[ref]` 索引定位；**Computer Use** 是操作真实桌面应用的 sidecar，底层用 MIT 的 `cua-driver`，DeerFlow 自己负责会话、审批、控制器仲裁和观察数据隔离。
- **浏览器自动化怎么做**：工具组是 `browser_*`，通过可选的 `browser` extra 安装 Playwright。Playwright 对象是 loop-affine 的，所以每个 `BrowserSessionManager` 有一个私有 daemon 事件循环线程 `_PlaywrightLoopThread`。每次调用 `_SNAPSHOT_JS` 遍历可见可交互元素，打上 `data-df-ref="N"`，把 `a/button/input/...` 和 ARIA role 抽成结构化文本；模型看到的是 `[3] input type=text: Search` 这样的菜单，不用生成 CSS 选择器或猜坐标。模型调用 `browser_type(ref=3)` / `browser_click(ref=4)` 时，工具层拼成 `[data-df-ref="3"]` 交给 Playwright，动作后自动重拍快照，旧 ref 失效会快速提示重新 snapshot。安全上有 URL 预校验 + 页面请求守卫 + 本机 SOCKS5 egress 代理做二次 DNS 解析防 rebinding；CDP 挂接真实 Chrome 时不装守卫，必须显式 `allow_unguarded_cdp`；会话按 `thread_id` 由 LRU/pin 管理，并要求单 Gateway worker。
- **Computer Use 怎么做**：入口是 `community/cua` 和 `computer` 目录。每次会话 key 是 `(user_id, thread_id, thread_incarnation)`，有 `full`/`observe_only` Consent Lease、TTL 和 idle 过期；`SessionController` 是 `idle / agent / human` 单控制器状态机，人工释放和动作结果不确定时递增 `epoch`，旧 snapshot 立即失效（`STALE_SNAPSHOT`）。`computer_observe` 的结果只存进程内，`ToolMessage` 只返回 `snapshot_id` 等元数据；`ComputerObservationMiddleware` 在 `wrap_model_call` 里把无障碍树文本和可选截图临时追加成 `hide_from_ui` 的 HumanMessage，不进入 checkpoint、RunJournal、trace 或分享快照。后端有 `remote_cua`（Gateway 通过 `httpx` 调 HTTP JSON-RPC `/mcp`，接 desktop-bridge 或外部 `cua-spacesd`，bridge 只转发白名单里的 8 个驱动工具）和 `local_cua_driver`（单用户本地模式，固定下载 `cua-driver==0.68.0`，BOUNDED 权限 + 应用 manifest，生产/多用户/多进程直接拒绝）。初次会话和密钥输入要 HITL 审批；接管通过 `computer_request_takeover` 让 run 暂停成 `human_input_request`，WebSocket 推实时 PNG 帧，keyboard/click 归一化坐标转发给驱动。
- **为什么分开**：浏览器能读 DOM，模型用文本结构和语义 ref 定位更稳定、成本更低；原生桌面没有统一语义接口，只能靠无障碍树 + 截图（必要时退到像素坐标），风险面更大，所以需要更重的租约、单控制器、审批和不落盘约束。两者共用的只是“provider 做执行，host 做治理”的设计哲学，代码和会话不共用。
- **容易说错的细节点**：桌面不是纯视觉坐标寻址，支持 `element_index` 转 element token；`epoch` 不是每次状态切换都递增，只在 `release_human` 和 `invalidate` 时递增；`cua-driver` 核心包按需下载，但 operator 自建的 desktop-bridge 镜像构建时会安装同一固定版本。

**可能追问 1：为什么不让模型直接用 Playwright 选择器 / 为什么要有 `[ref]`？**  
选择器需要模型知道或猜页面结构，页面改版就失效；`[ref]` 由浏览器注入并每次动作后刷新，定位交给 DOM 查询，模型只做文本结构选择，而且纯文本模型也能完成流程。

**可能追问 2：Computer Use 为什么不能把截图直接塞进 ToolMessage？**  
屏幕内容可能含敏感信息，如果进 `ToolMessage` 会随 checkpoint、RunJournal、分享快照、trace 持久化或外泄；所以只把字节/文本放进程内 session，用 middleware 在单次模型请求里临时注入，标 `hide_from_ui`，并让 tracing callback 丢弃。

**可能追问 3：`remote_cua` 和 `local_cua_driver` 怎么选？**  
多人、生产或需要隔离时选 `remote_cua`（独立桌面容器/模板 + NetworkPolicy + 单会话容量）；`local_cua_driver` 只适合单用户、无认证、非生产、单 Gateway 进程的本地开发/调试，并且需要显式 `DEER_FLOW_AUTH_DISABLED=1` 和应用白名单；不能把它开给多用户。

**可能追问 4：如果模型点了桌面按钮但不知道有没有成功怎么办？**  
桌面驱动大多数动作返回 `unverifiable`；超时/断连会返回 `outcome_unknown: true` 并递增 epoch，要求模型重新 `computer_observe` 核对，而不是盲目重试。人工接管后同样必须重新观察，旧 snapshot 已失效。

**拿优点的收尾**：可以点出“隔离与证据边界”：浏览器和桌面都把模型/真实执行环境隔开，屏幕内容最小化进入模型上下文；桌面额外用审批、租约、控制器状态机和 epoch 做人和 Agent 的并发治理，这是和普通 Playwright 脚本或直接挂 MCP 的关键区别。

---

## 十二、源码索引

| 主题 | 路径 |
| --- | --- |
| 浏览器自动化实现 | [`session.py`](../backend/packages/harness/deerflow/community/browser_automation/session.py)、[`tools.py`](../backend/packages/harness/deerflow/community/browser_automation/tools.py)、[`egress.py`](../backend/packages/harness/deerflow/community/browser_automation/egress.py)、[`AGENTS.md`](../backend/packages/harness/deerflow/community/browser_automation/AGENTS.md) |
| 浏览器文档 | [`docs/guide/browser-control.md`](../docs/guide/browser-control.md) |
| 浏览器 Live 路由 | [`app/gateway/routers/browser.py`](../backend/app/gateway/routers/browser.py) |
| Computer Use 核心 | [`computer/backend.py`](../backend/packages/harness/deerflow/computer/backend.py)、[`computer/session.py`](../backend/packages/harness/deerflow/computer/session.py)、[`computer/middleware.py`](../backend/packages/harness/deerflow/computer/middleware.py)、[`computer/policy.py`](../backend/packages/harness/deerflow/computer/policy.py)、[`computer/errors.py`](../backend/packages/harness/deerflow/computer/errors.py) |
| Computer Use cua 适配 | [`community/cua/tools.py`](../backend/packages/harness/deerflow/community/cua/tools.py)、[`driver_calls.py`](../backend/packages/harness/deerflow/community/cua/driver_calls.py)、[`remote_backend.py`](../backend/packages/harness/deerflow/community/cua/remote_backend.py)、[`local_backend.py`](../backend/packages/harness/deerflow/community/cua/local_backend.py)、[`installer.py`](../backend/packages/harness/deerflow/community/cua/installer.py)、[`status.py`](../backend/packages/harness/deerflow/community/cua/status.py) |
| Computer Use 配置 | [`config/computer_use_config.py`](../backend/packages/harness/deerflow/config/computer_use_config.py) |
| Computer Use Gateway | [`app/gateway/routers/computer.py`](../backend/app/gateway/routers/computer.py)、[`app/gateway/computer_capability.py`](../backend/app/gateway/computer_capability.py) |
| 桌面 bridge | [`docker/desktop-bridge/bridge.py`](../docker/desktop-bridge/bridge.py)、[`entrypoint.sh`](../docker/desktop-bridge/entrypoint.sh)、[`Dockerfile`](../docker/desktop-bridge/Dockerfile)、[`requirements.in`](../docker/desktop-bridge/requirements.in) |
| Helm 桌面模板 | [`deploy/helm/deer-flow/templates/computer-desktop.yaml`](../deploy/helm/deer-flow/templates/computer-desktop.yaml) |
| 文档 | [`docs/guide/computer-use.md`](../docs/guide/computer-use.md)、[`backend/docs/CONFIGURATION.md`](../backend/docs/CONFIGURATION.md) |
| 前端 | [`frontend/src/core/computer/`](../frontend/src/core/computer/)、[`frontend/src/components/workspace/computer/`](../frontend/src/components/workspace/computer/)、[`computer-takeover-card.tsx`](../frontend/src/components/workspace/messages/computer-takeover-card.tsx) |
| 测试 | [`backend/tests/test_browser_automation.py`](../backend/tests/test_browser_automation.py)、[`test_computer_session.py`](../backend/tests/test_computer_session.py)、[`test_computer_middleware.py`](../backend/tests/test_computer_middleware.py)、[`test_computer_router.py`](../backend/tests/test_computer_router.py)、[`test_computer_policy.py`](../backend/tests/test_computer_policy.py)、[`test_desktop_bridge.py`](../backend/tests/test_desktop_bridge.py) |
| 相关笔记 | [021 - Sandbox 面试题](021-deerflow-sandbox面试题与回答.md)、[022 - 知识库与 Runtime 面试题](022-deerflow知识库与agent-runtime面试题与回答.md) |
