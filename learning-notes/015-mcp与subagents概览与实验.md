# 015 - MCP 与 Subagents 概览与实验

> 对应两周计划第 4–5 天：**MCP + Subagents 概览与实验**。产出：一份可复制的 MCP 实验配置（含最小 FastMCP stdio server）、一个自定义 Subagent 配置示例、`task` 并行派发与验收检查的观察方法。

---

## 全文总结（面试/复习速览）

### 1. MCP 是什么、在 DeerFlow 里怎么工作

- **MCP（Model Context Protocol）**：把外部工具/资源通过统一协议暴露给 Agent 的机制；DeerFlow 用 `langchain-mcp-adapters` 连接 MCP Server，把远程工具转换成普通 Agent 工具。
- 配置位置：仓库根目录 `extensions_config.json` 的 `mcpServers`（不是 `config.yaml` 的 `tools:`）。
- 传输：`stdio`（本地子进程，`command` + `args` + `env`）、`http`（Streamable HTTP，`url` + `headers`）、`sse`。
- 工具名默认带 `<server_name>_` 前缀；可用 `tool_name_prefix: false` 关闭（仅当不会重名）。
- `tool_search.enabled: true` 时，MCP 工具 schema 不直接进模型上下文，只列名字，模型调用 `tool_search` 后再暴露（deferred）；当前 `auto_promote_top_k` 仅保留兼容，不自动提升。
- 认证：
  - HTTP header 支持整值环境变量引用（`.env` 中写 `MCP_AUTH="Bearer xxx"`，配置写 `"Authorization": "$MCP_AUTH"`）；
  - 每请求凭据通过 `config.context.secrets` + `mcpInterceptors`；不能放 `metadata`；
  - 个人 MCP / OAuth / 每用户 stdio 凭据由专门配置管理。
- 缓存：MCP 工具按配置文件内容签名缓存；改配置后重启 Gateway，或调用 `POST /api/mcp/cache/reset`；多 worker 共享配置目录时生成共享刷新标记。

### 2. Subagents 是什么、怎么选

- **`task`**：同步派发一个内存子代理，父 Agent 等待结果；参数：
  - `prompt`、`subagent_type`、`description`；
  - `acceptance_criteria`（可选，确定性验收）；
  - `context_mode="isolated"`（默认）或 `"snapshot"`；
  - `model_name`（仅本次子任务）。
- **`batch_task`**：提交持久化批次（SQL），后台 worker 执行；支持 `items` / `item_template`、`depends_on`、`max_live_items`、`max_running_items`、`continuation`，配套 `batch_status`/`cancel_batch`/`read_batch_result`；默认关闭（`subagent_batches.enabled`）。
- 内置 subagent：`general-purpose`（通用探索/执行，禁用 `task`/`ask_clarification`/`present_files`，max_turns 150）、`bash`（命令执行专家，需隔离沙箱如 AioSandbox）。
- 自定义：`config.yaml` 的 `subagents.custom_agents` 或管理端注册；解析顺序：内置 → `custom_agents` → 管理端定义 → `subagents.agents.<name>` 覆盖。
- 隔离原则：
  - **继承 scope，不继承 state**：拿到父级身份、用户 skill storage、知识 scope、上传文件快照；不共享父消息历史（除非 `context_mode="snapshot"` 带历史/摘要）；
  - 子代理自己的 thinking 设置不继承父级；
  - 工具 allowlist/denylist（`tools`/`disallowed_tools`）在装配后也约束 middleware 工具；denylist 优先；
  - 共享沙箱时有租约/命令 scope，取消只停自己的进程；
  - 并发受 `subagent_runtime.max_running`/`max_queued` 与 `max_concurrent_subagents`/`max_total_subagents` 限制。
- 验收：`acceptance_criteria` 由代码检查（`file:<path> exists|non-empty`、`file_written:<path>`、`tests_passed:<command>`、`json-valid`/`json-keys`/`csv-columns`/`markdown-headings`）；不可判定的一律 `UNVERIFIED`，不能由子代理自报通过。
- `task` 的报告是**自我报告**，不是已验证事实；父 Agent 应根据 receipt/artifact/实际文件抽查。

### 3. 推荐实验路线

1. **MCP 最小实验**：写一个 FastMCP `echo`/`pv_policy_lookup` stdio server → 在 `extensions_config.json` 注册 → 重启 Gateway → 聊天调用 → 观察工具名 `demo_echo`（或 `demo_*`）与 `POST /api/mcp/cache/reset`。
2. **Subagent 实验**：开启 Ultra 模式（`subagent_enabled`/`max_concurrent_subagents`）→ 让 lead 派发两个独立只读任务（如“查政策 A”“查政策 B”）→ 观察 `task_*` custom 事件、子任务卡片、`subagent.start/step/end` 事件、验收结果。
3. **可选 batch 实验**：开启 `subagent_batches.enabled: true`（需 SQLite/Postgres）→ `batch_task` 2–3 个 item + `acceptance_criteria` → `batch_status`/`read_batch_result` 查看结果。

---

## 1. MCP 基础与源码地图

### 1.1 关键文件

| 主题 | 文件 |
| --- | --- |
| MCP 模块说明 | [`backend/packages/harness/deerflow/mcp/AGENTS.md`](../backend/packages/harness/deerflow/mcp/AGENTS.md) |
| MCP 运维文档 | [`backend/docs/MCP_SERVER.md`](../backend/docs/MCP_SERVER.md) |
| MCP 用户指南 | [`docs/guide/mcp.md`](../docs/guide/mcp.md) |
| 配置示例 | [`extensions_config.example.json`](../extensions_config.example.json) |
| 工具装配 | [`backend/packages/harness/deerflow/tools/tools.py`](../backend/packages/harness/deerflow/tools/tools.py) `get_available_tools` 中 `get_cached_mcp_tools` / 个人 MCP |
| 扩展配置模型 | `deerflow/config/extensions_config.py`（`ExtensionsConfig`、`McpServerConfig`） |
| 缓存/MCP 管理 | `deerflow/mcp/cache.py`、`deerflow/mcp/manager.py`、`deerflow/mcp/tools.py` |

### 1.2 配置结构

`extensions_config.json`：

```json
{
  "mcpInterceptors": [],
  "mcpServers": {
    "demo": {
      "enabled": true,
      "type": "stdio",
      "command": "D:/projects/ideaProjects/deer-flow/backend/.venv/Scripts/python.exe",
      "args": ["D:/projects/ideaProjects/deer-flow/learning-notes/mcp_demo.py"],
      "env": {},
      "tool_name_prefix": true,
      "session_init_timeout": 60,
      "tool_call_timeout": 60,
      "description": "Local demo MCP server"
    }
  }
}
```

HTTP 示例：

```json
{
  "mcpServers": {
    "openviking": {
      "enabled": true,
      "type": "http",
      "url": "http://127.0.0.1:1933/mcp",
      "headers": {
        "X-API-Key": "$OPENVIKING_API_KEY"
      }
    }
  }
}
```

常见字段：

| 字段 | 说明 |
| --- | --- |
| `enabled` | 是否启用该 server（默认 false） |
| `type` | `stdio` / `http` / `sse`（也兼容 `transport`） |
| `command`/`args`/`env`/`cwd` | stdio 启动信息；`env` 支持 `$VAR` 整值引用 |
| `url`/`headers` | HTTP/SSE 连接信息；header 值支持整值 `$VAR` |
| `tool_name_prefix` | 是否给工具名加 `<server_name>_` 前缀（默认 true） |
| `session_init_timeout`/`tool_call_timeout` | 初始化/单次调用超时 |
| `routing` / `tools` | MCP 路由提示元数据（`mode`: prefer/only 等；`tool_search` 时代作咨询，不自动提升 schema） |
| `description` | 展示说明 |
| `oauth` / `user_auth` | 认证配置（按文档） |

> 重要：`extensions_config.json` 的 MCP 配置是由 Gateway API/管理界面/手工编辑共同管理的共享配置；修改后要确保所有 worker 读到新内容（内容签名检查），必要时重启或调用 `POST /api/mcp/cache/reset`。`mcp_tasks` 等启动期配置需要重启。

### 1.3 最小可运行 MCP Server（FastMCP stdio）

在 `learning-notes/mcp_demo.py` 放一个最小 server（或者放独立目录）：

```python
"""Minimal FastMCP stdio server for DeerFlow MCP experiment."""
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("pv-demo")


@mcp.tool()
def echo(text: str) -> str:
    """原样返回输入文本，用于验证 DeerFlow 已连通 MCP。"""
    return f"echo: {text}"


@mcp.tool()
def pv_policy_lookup(region: str, keyword: str = "") -> dict:
    """演示用的政策查询工具：返回固定的合成结果，不调用真实业务接口。"""
    return {
        "source": "mcp-demo",
        "region": region,
        "keyword": keyword,
        "items": [
            {
                "title": "演示政策：分布式光伏备案说明",
                "region": region,
                "publish_date": "2026-01-01",
                "url": "https://example.com/demo-policy",
            }
        ],
    }


if __name__ == "__main__":
    mcp.run()  # 默认 stdio transport
```

> 已确认当前 `backend/.venv` 安装了 `mcp` 与 `langchain-mcp-adapters`，`FastMCP` 可以正常导入/创建。`mcp.run()` 默认使用 stdio，由 DeerFlow 作为子进程启动；日志必须避免写 stdout（stdout 是协议通道，诊断日志写 stderr）。

启动与验证：

1. 在仓库根创建 `extensions_config.json`（可从 `extensions_config.example.json` 复制），加入上面的 `demo` server；
2. `make stop && make dev`（或仅重启 Gateway）；
3. 调用 `POST /api/mcp/cache/reset`（如果之前有缓存）；
4. 刷新页面，在聊天中问：“用 echo 工具把 hello 返回给我”/“查一下浙江的演示政策”；
5. 预期工具名：`demo_echo`、`demo_pv_policy_lookup`（`tool_name_prefix=true` 时）；
6. 在 `logs/gateway.log` 看 MCP 发现/调用日志（不应泄漏 env/headers/凭据）。

也可以直接验证 MCP server 自身（不经过 Gateway）：

```powershell
# 直接运行会等待 stdio 输入；按 Ctrl+C 退出
backend\.venv\Scripts\python.exe learning-notes\mcp_demo.py
```

### 1.4 MCP 的发现、延迟加载与安全

- **发现**：Gateway 启动/首次请求时 `get_cached_mcp_tools()` 会按配置内容签名加载 server、列出工具并缓存；
- **工具名**：默认 `<server>_<tool>`；`tool_name_prefix: false` 保持原名（只有确认全局不重名时才关）；
- **`tool_search`**：`config.yaml` 中 `tool_search.enabled: true` 后，MCP 工具默认 deferred：
  - system prompt 只出现工具目录/路由提示；
  - 模型调用 `tool_search`（`select:`/`keywords:`/regex）才把对应 schema 提升到当前用户 turn；
  - `routing` 的 keywords 是咨询信息，不会自动让 schema 可见；
- **凭据**：
  - HTTP/SSE 静态 header 的环境变量必须**整值**引用（`MCP_AUTH="Bearer xxx"`，配置 `"$MCP_AUTH"`）；
  - 每请求动态凭据走 `mcpInterceptors`（配置 class path）和 `config.context.secrets`，不能放 `metadata`；
  - `McpServerConfig` 的 `env`/`headers` 可能含秘密，不要把日志/错误正文打出来；
- **结果安全**：
  - 内联 audio/base64 不支持；`ToolErrorHandlingMiddleware` 会脱敏错误中的 base64/`data:`；
  - stdio 返回的本地文件仅在 thread 的 `/mnt/user-data` 树内才转成虚拟路径，外部文件不会自动复制；
- **健康/缓存**：`POST /api/mcp/cache/reset` 会刷新当前进程/共享配置目录的缓存和会话；修改 MCP 配置后建议重启/重置。

### 1.5 MCP 与 Skills/插件工具的边界

| 维度 | MCP Server | 插件 ModelTool（014） | Skill（014） |
| --- | --- | --- | --- |
| 本质 | 外部协议服务 | 扩展里的 Python handler | `SKILL.md` 提示词流程 |
| 运行位置 | 独立进程/远程服务（stdio/http/sse） | Gateway 进程（扩展代码） | 模型按指令执行 |
| 配置 | `extensions_config.json` | `config.yaml` 的 `plugins:` | `skills/public|custom` |
| 适合 | 已有/跨语言/独立生命周期工具 | 业务 API 紧耦合封装、需要 host 能力 | 规定工作流/输出模板/引用规则 |
| 权限 | 工具经正常工具装配/授权；凭据单独管 | 同左 + 插件 settings/principal | 不授予权限 |

---

## 2. Subagents：task、batch_task 与隔离规则

### 2.1 `task` 调用方式

`task` 工具签名（[`tools/builtins/task_tool.py`](../backend/packages/harness/deerflow/tools/builtins/task_tool.py) 约 920 行）：

```python
@tool("task", parse_docstring=True)
async def task_tool(
    runtime: Runtime,
    prompt: str,
    subagent_type: str,
    tool_call_id: InjectedToolCallId,
    *,
    acceptance_criteria: list[str] | None = None,
    description: str = "",
    context_mode: Literal["isolated", "snapshot"] = "isolated",
    model_name: str | None = None,
) -> str | Command:
```

参数说明：

- `prompt`：子任务提示词（具体、自包含）；
- `subagent_type`：`general-purpose`、`bash` 或自定义类型名；
- `acceptance_criteria`：验收条件列表，由代码检查；推荐规范形式：
  - `file:../outputs/report.md exists`
  - `file:../outputs/report.md non-empty`
  - `file_written:../outputs/report.md`
  - `tests_passed:pytest -q`
  - 其他格式会标 `UNVERIFIED`（不是通过）；
- `description`：3–5 词短描述，用于日志/UI 卡片；
- `context_mode`：
  - `isolated`（默认）：只给 `prompt`，不继承父对话；
  - `snapshot`：额外带父级保留的对话历史与 compaction summary（历史背景），token 开销更大；
- `model_name`：该子任务临时指定模型，不改变父对话/子代理定义；
- 子代理结果通过 `ToolMessage` 返回，包含报告和验收 checklist；**报告是自我报告**，父 Agent 要抽查 artifacts/字段。

### 2.2 内置子代理

| 名称 | 定位 | 默认配置 |
| --- | --- | --- |
| `general-purpose` | 通用探索/执行，有明确 specialist/context isolation 收益时使用 | `tools=None`（继承父工具），`disallowed_tools=["task","ask_clarification","present_files"]`，`model="inherit"`，`max_turns=150` |
| `bash` | 命令执行专家，需要隔离沙箱（如 AioSandbox） | 适合有界的 shell 流程；routine git/build/test 不构成委派理由 |

通用原则（源码/文档反复强调）：**委派不是默认选项**；只有并行墙钟收益、专家能力/技能/模型、或上下文隔离收益明显大于重复发现和协调成本时，才用 `task`。有共享可变文件/外部副作用的并行任务不要拆给多个子代理。

### 2.3 自定义 Subagent 配置

`config.yaml` 示例：

```yaml
subagent_runtime:
  max_running: 3
  max_queued: 64
  admission_policy: queue
  queue_timeout_seconds: 300

subagents:
  timeout_seconds: 1800
  max_total_per_run: 6
  custom_agents:
    policy-researcher:
      description: "查询并整理光伏/电力政策证据，输出带出处的摘要"
      system_prompt: |
        你是光伏政策研究子代理。只使用只读工具（knowledge_search、policy_fetch_recent）。
        必须引用政策标题、地区、发布日期和链接；没有依据时明确说明未覆盖。
        输出结构化摘要，不要编造政策或数字。
      tools:
        - knowledge_search
        - ext_community_pv_busines_policy_fetch_recent_1bf37c49ef7f
        - read_file
        - ls
      disallowed_tools:
        - bash
        - write_file
        - str_replace
      skills:
        - pv-policy-qa
      model: inherit
      thinking_enabled: false
      max_turns: 40
      timeout_seconds: 300
```

注意：

- `tools: null`（省略）表示继承父工具；空列表 `[]` 表示不允许任何工具；`disallowed_tools` 优先于 allowlist；
- 上面的 `tools: [policy_fetch_recent]` 是概念名；如果工具来自插件 `ModelTool`（014），实际工具名是 `ext_community_pv_busines_policy_fetch_recent_1bf37c49ef7f` 这类命名空间/hash 形式，子代理 allowlist 必须写**实际工具名**，否则会被过滤；
- `skills: null` 继承 lead 的可用 skills；`[]` 禁用；显式列表独立生效但仍受授权限制；
- 子代理 `thinking_enabled`/`reasoning_effort` 不继承父级，未设置按关闭/默认处理；
- 名称解析顺序：内置 → `custom_agents` → 管理端定义 → `subagents.agents.<name>` 覆盖；
- 需要 `subagent_enabled`（通常 Ultra 模式/请求 `context.subagent_enabled=true`）才能在聊天气泡中看到 `task` 工具；
- `subagent_runtime.max_running`/`max_queued` 是进程级重启生效配置，与 `max_total_per_run` 不同。

### 2.4 并发限制与容量

- 进程级：`subagent_runtime.max_running`（默认 3）、`max_queued`（默认 64）、`admission_policy`（`queue`/`reject`）、`queue_timeout_seconds`；
- 单 run：`max_concurrent_subagents`（请求/配置）、`max_total_subagents`（默认 6，范围 1–50，per-request 可临时覆盖 `max_total_subagents`）；
- 达到并发限制时，超出部分可能排队或直接拒绝；`SubagentLimitMiddleware` 会截断多余的并行 `task` 调用；
- 子代理使用共享沙箱时带租约，取消/超时只停止自己的进程；
- 取消/超时/loop/token cap 的结果通过 `stop_reason` 表达，不新增状态枚举（例如 capped 的可用回答仍是 `completed`）。

### 2.5 `batch_task`（可选进阶）

需要 `database.backend` 为 SQLite/PostgreSQL 且 `subagent_batches.enabled: true`（默认 false，显著增加模型用量）。

`batch_task` 参数：

```text
title, subagent_type,
items=[{key, prompt, acceptance_criteria?, depends_on?}] 或
item_template={key, prompt, acceptance_criteria?, count, first?},
max_live_items?, max_running_items?, continuation?
```

- 返回 `batch_id` 立即返回，不把大量结果塞进 lead context；
- 用 `batch_status` 看进度、`read_batch_result` 取结果、`cancel_batch` 取消；
- `depends_on` 声明前置 item；前置失败/达上限阻止依赖 item；
- `item_template` 用 `{n}` 展开同构任务（无 `depends_on`，模板中不能出现字面 `{n}`）；
- 持久化只存 JSON 数据（prompt/scope/criteria），不存 live capability；worker 用 lease + owner/status 检查写入；
- batch 的 `succeeded` 只表示执行完成，不代表验收通过；验收仍看 `acceptance_criteria` verdict。

### 2.6 验收检查（代码判定）

`task`/`batch_task` 的 `acceptance_criteria` 由 [`subagents/acceptance_checks.py`](../backend/packages/harness/deerflow/subagents/acceptance_checks.py) 在代码里检查（针对共享 thread workspace 和记录的 bash 执行证据）：

- `file:<path> exists` / `non-empty`
- `file_written:<path>`
- `tests_passed:<command>`
- `file:<path> json-valid`（≤50,000 bytes，拒 NaN/Infinity）
- `file:<path> json-keys:["summary","expectations"]`
- `file:<path> csv-columns:["id","name"]`
- `file:<path> markdown-headings:["Summary","Risks"]`

无法确定性判断的文本一律 `UNVERIFIED`（缺失证据，不是失败也不是通过）；子代理自己的报告不能把 criteria 标为 met。父 Agent 应根据验收结果修复/重查未满足条件，保留 `UNVERIFIED` 的不确定性。

### 2.7 隔离与安全清单

- 子代理继承父的身份、skill storage、knowledge execution scope 和上传文件列表深拷贝；**不共享父消息历史**（除非 `context_mode="snapshot"`）；
- 工具 allow/deny 在 `create_agent` 前审计；middleware 声明的工具也被 name policy 约束；
- 子代理不能调用 `task`（`general-purpose` 默认 `disallowed_tools` 包含 `task`），避免递归委派；
- 共享沙箱有稳定 lease owner/command scope，取消只杀自己的进程；
- 子代理报告的结论不是已验证事实；结合 receipt/artifact/实际文件抽查；
- 子代理的 knowledge sources 会随结果转发，父级 citation 仍按 `sources.py` 配对。

---

## 3. 实验步骤

### 3.1 实验 A：MCP stdio（最小）

1. 创建 `learning-notes/mcp_demo.py`（第 1.3 节代码）；
2. 复制 `extensions_config.example.json` 为 `extensions_config.json`，只保留/添加 `demo` server；
3. 确保 command 指向本机 `backend/.venv/Scripts/python.exe`，args 指向绝对路径 `mcp_demo.py`；
4. `make stop`、`make dev`；等待 Gateway ready；
5. 浏览器聊天中触发 `demo_echo` / `demo_pv_policy_lookup`；
6. 观察：
   - 工具名是否带 `demo_` 前缀；
   - `logs/gateway.log` 是否有 MCP 初始化/工具调用日志；
   - SSE 中 AI `tool_calls` 与 ToolMessage；若无工具，检查 `enabled`/重启/`POST /api/mcp/cache/reset`。

### 3.2 实验 B：Subagent 并行派发

1. 确保 agent/请求启用 subagent（UI Ultra 模式，或请求 `context.subagent_enabled=true`）；
2. 配置自定义 `policy-researcher`（第 2.3 节）或直接用 `general-purpose`；
3. 对 lead 输入：

   ```text
   请并行派发两个只读子任务：
   1) 用 knowledge_search 查“浙江分布式光伏补贴政策”并总结；
   2) 用 knowledge_search 查“江苏分布式光伏补贴政策”并总结。
   每个子任务给出处，最后汇总对比。
   ```

4. 观察前端：
   - 两个子任务卡片（`task_started`/`task_running`/终态）；
   - 卡片内步骤、token 用量（如有）；
   - 父回答是否整合了两个报告；
5. 观察后端：
   - `GET /api/threads/{thread_id}/runs/{run_id}/events`（过滤 `subagent`/`task_id`）能看到 `subagent.start/step/end`；
   - SSE `custom` 事件有 `task_*`；
   - `RunJournal` 记录 `llm.ai.response`、`llm.tool.result`、`middleware:*`（如 loop detection）；
6. 验收实验：让 `task` 带 `acceptance_criteria=["file:../outputs/report.md non-empty"]`，检查报告与 checklist 的 `holds/UNVERIFIED` 标记。

### 3.3 实验 C：batch_task（可选）

1. `config.yaml` 开启：

   ```yaml
   subagent_batches:
     enabled: true
   ```

   并确认使用 SQLite/Postgres 后端；
2. 在聊天中要求 lead 提交一个 3 个 item 的 `batch_task`（同一 `subagent_type`、各自自包含 prompt + 验收条件）；
3. 观察 lead 只拿到 `batch_id`，随后用 `batch_status` 轮询、`read_batch_result` 读取结果；子任务执行按 `max_running_items` 并发限制。

### 3.4 MCP 常见坑

| 现象 | 原因/处理 |
| --- | --- |
| 工具没出现 | server `enabled:false`；配置没被读取（缓存未刷新）；启动期配置未重启；stdio command 路径/环境错误 |
| HTTP 头认证失败 | header 值不是整值 `$VAR`（比如 `"Bearer $TOKEN"` 会按字面发送）；改用 `.env` 整值 + `"$MCP_AUTH"` |
| `tool_search` 找不到工具 | `tool_search.enabled` 未开或工具未 deferred；用 `keywords:`/`select:`/简化 regex；检查工具名 |
| stdout 出现垃圾导致协议错误 | stdio server 把日志打到 stdout；日志必须写 stderr |
| 个人 MCP 看不到 | 个人配置域/权限/当前用户不匹配；检查 `user_auth`/owner |
| 凭据泄漏到日志 | 不要打印 headers/env/响应正文；异常只记类型/状态；per-request 用 `context.secrets` 而非 metadata |

### 3.5 Subagent 常见坑

| 现象 | 原因/处理 |
| --- | --- |
| 模型不派发 subagent | 未启用 subagent/Ultra；任务不满足“并行/专家/隔离收益”；提示词要求并行只读任务 |
| 子任务互相覆盖文件 | 并行任务有共享文件/副作用；改为只读独立任务或串行/单子代理 |
| 子代理拿到父对话上下文 | 使用 `context_mode="snapshot"`；默认 `isolated` 不共享历史 |
| 子代理工具越权 | 检查 `tools`/`disallowed_tools`/授权 provider；middleware 工具也受 name policy 约束 |
| 验收一直 UNVERIFIED | criteria 不是规范形式，或文件不在共享 workspace/没有实际 bash 证据；按规范写并检查 artifacts |
| 并发排队/被拒 | 检查 `subagent_runtime.max_running`/`max_queued` 与 `max_concurrent_subagents`/`max_total_subagents` |

---

## 4. 自测题（附简答）

1. **MCP 配置在哪里、改完如何生效？**  
   `extensions_config.json` 的 `mcpServers`；改完重启 Gateway 或刷新缓存/调用 `POST /api/mcp/cache/reset`（并确认 worker 读到新内容）。
2. **stdio 和 http 传输的区别？**  
   stdio 由 Gateway 启动本地子进程，stdout 是协议通道；http 连接远程 MCP 端点，用 URL/headers 认证。
3. **MCP 工具为什么默认有 `server_` 前缀？怎么关闭？**  
   防止多 server 工具重名；`tool_name_prefix: false` 可关闭，但必须确保全局唯一。
4. **`tool_search` 是做什么的？**  
   延迟暴露 MCP/大型工具 schema：system prompt 只列目录，`tool_search` 后 schema 才进入当前 turn 的模型请求。
5. **`task` 的 `context_mode` 有哪两种？区别？**  
   `isolated` 只给 prompt，不共享父历史；`snapshot` 额外带父级保留对话与摘要，token 更多但适合有历史依赖的交接。
6. **子代理继承什么、不继承什么？**  
   继承身份/skill storage/knowledge scope/上传文件快照和（可选）历史摘要；不共享父消息历史（isolated）、不继承父 thinking 设置、工具受 allow/deny 约束。
7. **`acceptance_criteria` 由谁判定？**  
   由 host 代码针对共享 workspace 与执行证据确定性检查；无法判定的标 `UNVERIFIED`，子代理自报不算。
8. **`batch_task` 和 `task` 区别？**  
   `task` 同步一次内存子代理；`batch_task` 持久化批次、后台 worker 执行、返回 batch_id，支持 items/template/depends_on/status/result，适合批量幂等任务。
9. **为什么 `general-purpose` 禁用 `task`/`ask_clarification`？**  
   防止子代理递归派发和向用户提问（子任务应自主完成）；`present_files` 也由父级负责。
10. **子代理的 `thinking_enabled` 继承父级吗？**  
    不继承；子代理来自自己的定义，未设置默认关闭；按模型 capability 可能强制/调整。
11. **MCP 结果里有 base64/audio 会怎样？**  
    内联 audio 不支持，转为错误/占位；错误消息中的 base64/`data:` 会被 `ToolErrorHandlingMiddleware` 脱敏，避免进入模型/checkpoint。
12. **为什么提示词要求“只读并行任务”再让模型派发 subagent？**  
    子代理并行收益来自独立任务、墙钟节省和上下文隔离；有共享文件/外部副作用的并行任务会产生冲突，不适合拆给多个子代理。

---

## 5. 下一步（接 016/017）

- MCP 实验完成后，把 014 的政策/经营工具也可以选择用 MCP server 暴露（适合独立进程/跨语言），但要权衡：插件 `ModelTool` 更贴近当前 host 能力，MCP 适合已有服务或跨语言；
- Subagent 实验完成后，可在 016 政策问答 vertical slice 中加一个 `policy-researcher` 子代理，用于并行检索多个地区政策，父 Agent 负责汇总和引用校验；
- 接着按 016 做百炼 provider，按 017 做评测、Guardrail 和项目 README。

---

## 补充（2026-12-28）：MCP 机制详解、常见问题与面试问答

> 本节在原文基础上继续深入 `deerflow/mcp/` 的实现细节：配置字段、工具发现与缓存、Session 池、认证拦截器、结果返回与安全边界、持久化 Task 工具，并补充面试问答。原文已讲过的概念这里不重复，重点补“代码到底怎么做的”和“为什么这么设计”。

### A. MCP 代码地图

核心目录：[`backend/packages/harness/deerflow/mcp/`](../backend/packages/harness/deerflow/mcp/)

| 文件 | 作用 |
| --- | --- |
| [`AGENTS.md`](../backend/packages/harness/deerflow/mcp/AGENTS.md) | MCP 模块的设计约束与常见坑，改动前必读 |
| [`tools.py`](../backend/packages/harness/deerflow/mcp/tools.py) | 工具发现、名称/前缀校验、结果转换、本地路径虚拟化、组装成 LangChain Tool |
| [`client.py`](../backend/packages/harness/deerflow/mcp/client.py) | 构建 MCP 客户端与连接参数（stdio / sse / http） |
| [`cache.py`](../backend/packages/harness/deerflow/mcp/cache.py) | 工具缓存、配置签名、增量/全量对账（reconciliation）、跨进程刷新标记 |
| [`session_pool.py`](../backend/packages/harness/deerflow/mcp/session_pool.py) | stdio 持久会话池，按 event loop / ownership domain 管理生命周期 |
| [`interceptors.py`](../backend/packages/harness/deerflow/mcp/interceptors.py) | 工具调用拦截器链：OAuth、agent_auth、user_auth、context headers、自定义拦截器 |
| [`oauth.py`](../backend/packages/harness/deerflow/mcp/oauth.py) / [`oauth_store.py`](../backend/packages/harness/deerflow/mcp/oauth_store.py) | MCP OAuth 客户端与 token 存储/刷新 |
| [`agent_auth.py`](../backend/packages/harness/deerflow/mcp/agent_auth.py) | 部署级 agent 授权（grant）与动态策略 |
| [`interceptors.py`](../backend/packages/harness/deerflow/mcp/interceptors.py) / [`user_scoped_auth.py`](../backend/packages/harness/deerflow/mcp/user_scoped_auth.py) | 每用户认证（header / stdio env），凭据按用户隔离（`user_auth` 在拦截器链中实现） |
| [`user_config.py`](../backend/packages/harness/deerflow/mcp/user_config.py) / [`user_tools.py`](../backend/packages/harness/deerflow/mcp/user_tools.py) / [`personal_access.py`](../backend/packages/harness/deerflow/mcp/personal_access.py) | 个人 MCP 配置的加载、授权、工具发现 |
| [`headers.py`](../backend/packages/harness/deerflow/mcp/headers.py) / [`context_headers.py`](../backend/packages/harness/deerflow/mcp/context_headers.py) / [`interceptors.py`](../backend/packages/harness/deerflow/mcp/interceptors.py) | 从运行上下文注入请求头，header 覆盖与大小写处理（`headers_from_context` 在拦截器链中实现） |
| [`config_normalization.py`](../backend/packages/harness/deerflow/mcp/config_normalization.py) | 配置归一化（传输类型别名、旧字段兼容等） |
| [`personal_network.py`](../backend/packages/harness/deerflow/mcp/personal_network.py) | 个人 MCP 访问内网地址的权限校验 |
| [`browser_oauth.py`](../backend/packages/harness/deerflow/mcp/browser_oauth.py) | 浏览器 OAuth 流程辅助 |
| [`lifecycle.py`](../backend/packages/harness/deerflow/mcp/lifecycle.py) | 连接/绑定生命周期与 epoch |
| [`tasks/`](../backend/packages/harness/deerflow/mcp/tasks/) / [`task_tool_caller.py`](../backend/packages/harness/deerflow/mcp/task_tool_caller.py) | 持久化 MCP Task：驱动、模型、运行、轮询与调用绑定 |

配置模型在 [`extensions_config.py`](../backend/packages/harness/deerflow/config/extensions_config.py)：`mcpServers` 字典中每个 key 就是 server 名称，value 是 `McpServerConfig`；顶层还有 `mcpInterceptors` 列表。

### B. `McpServerConfig` 字段全解

| 字段 | 说明 |
| --- | --- |
| `enabled` | 是否启用。false 时该 server 不参与发现 |
| `type` | 传输类型：`stdio` / `sse` / `http`（配置归一化会处理常见别名） |
| `command` / `args` / `cwd` / `env` | stdio 传输专用：启动子进程的命令、参数、工作目录、环境变量。`command` 必须是可执行程序，不能是整段 shell 字符串 |
| `url` | sse / http 传输的端点地址 |
| `headers` | HTTP 请求头；支持整值环境变量引用（`"$TOKEN"`），**不支持** `"Bearer $TOKEN"` 这种拼接写法 |
| `oauth` | MCP OAuth 客户端配置（client_id/client_secret/token_url 等，具体字段见 `McpOAuthConfig`） |
| `agent_auth` | 部署级 agent 授权配置，对接 live policy（每次授权按策略实时判定） |
| `user_oauth` | 每用户 OAuth 配置，token 按用户存储；个人连接使用 |
| `user_auth` | 每用户认证配置（`enabled`/`header`/`env_var`/`users`/`on_missing`）：允许把当前用户自己的凭据注入 header 或 stdio env |
| `headers_from_context` | 从 `context` 读取动态值注入 header（`enabled`/`headers`/`on_missing`） |
| `description` | server 描述，供模型/目录展示 |
| `routing` | 路由提示：`mode: off \| prefer`、`priority`、`keywords`，影响 `tool_search` 的选择 |
| `tools` | 按工具名的覆盖项（`McpToolOverride`），例如禁用某个工具、覆盖描述等 |
| `tool_name_prefix` | 默认 `true`，工具名加 `<server_name>_` 前缀防冲突 |
| `tool_call_timeout` | 单次工具调用超时 |
| `session_init_timeout` | 建立会话/初始化的超时 |
| `task_toolsets` | 该 server 的 MCP Task 工具集声明（`name` / `submit_tool` / `status_tool` / `cancel_tool`） |

另外 `McpServerConfig` 上有几个辅助能力：`uses_browser_oauth()` 判断是否走浏览器 OAuth；`uses_user_scoped_stdio_auth()` 判断 stdio 是否依赖每用户凭据（这类凭据不能共享会话，必须按用户隔离）；`resolve_effective_mcp_routing()` 解析最终路由元数据。

**配置示例（stdio + 每用户 env + 路由）**：

```yaml
mcpServers:
  pv-ops:
    enabled: true
    type: stdio
    command: python
    args: ["-m", "pv_ops_mcp", "--transport", "stdio"]
    cwd: ./scripts
    env:
      LOG_LEVEL: info
    user_auth:
      enabled: true
      env_var: PV_API_TOKEN
    routing:
      mode: prefer
      priority: 10
      keywords: ["光伏", "经营", "报表"]
    tool_name_prefix: true
    tool_call_timeout: 30
    session_init_timeout: 20
```

**经验规则**：

- 只要“不同用户必须使用不同凭据”，就不要把 stdio 会话放进共享池——`user_auth` / `user_oauth` 会走用户作用域，个人配置的 ownership domain 是 `personal`，部署级是 `deployment`；
- HTTP 头值写整值 `$VAR`，不要拼字符串；
- 改完配置如果没生效，优先怀疑缓存/多进程刷新，而不是协议本身。

### C. 工具发现与装配链路

以 `get_mcp_tools()`（[`mcp/tools.py:1782`](../backend/packages/harness/deerflow/mcp/tools.py#L1782)）为例：

1. **解析配置**：`_resolve_discovery_config()` 决定使用部署级 `ExtensionsConfig` 还是某个 `personal_user_id` 的个人配置；个人路径还会调用 `authorized_personal_config()` 做授权校验。
2. **准备 server client**：`_prepare_server_discovery()` 按 server 过滤 enabled，为每个 server 构造连接参数（`client.py::build_server_params` 校验 stdio command、url、非法 header）；同时生成拦截器链与 ownership domain。
3. **发现工具**：`_discover_server_tools()` 调客户端 `get_tools()` 拿原始 MCP Tool 列表。
4. **校验与包装**：`_wrap_discovered_server_tools()` 做几件关键事：
   - **名称合法性**：工具名必须匹配 `^[A-Za-z0-9_-]+$`（绑定/延迟列表共用同一正则），不合法的工具直接丢弃并打日志——因为非法字符既不能绑定为函数工具，也可能在 deferred 列表里伪造提示结构；
   - **前缀**：默认拼 `<server_name>_`；关闭前缀时必须自行保证全局唯一，去重优先级里同名冲突会被其他来源覆盖；
   - **路由元数据**：`tag_mcp_tool()` 打上 server/transport 标记，`tag_mcp_routing()` 在 `routing.mode != "off"` 时打路由提示；
   - **超时/前缀** 包装为 `_make_session_pool_tool()` 或普通工具，注入 `tool_call_timeout`、`session_init_timeout`；
   - **Task 工具**：`_configure_task_tools_for_server()` 按 `task_toolsets` 生成后台提交/状态/取消工具（`_make_background_submit_tool` 等）。
5. **结果**：`ServerDiscoveryResult` 记录每个 server 的发现状态/工具/错误，单个 server 失败不会让其他 server 全挂；发现是延迟的（首次需要时初始化，`get_cached_mcp_tools()` 读取缓存）。

**本地路径虚拟化**：stdio MCP server 往往把文件写到自己的 cwd，而模型只认识 `/mnt/user-data/...` 虚拟路径。`tools.py` 在调用前后对工作区做文件快照（`_snapshot_workspace_files` / `_changed_workspace_files`），把本次调用新改的文件路径、唯一定位到的裸文件名（`Saved as page.yml`）、含空格路径重写成虚拟路径；只有真实路径位于当前 thread 的 user-data 目录树内才转换（`_local_uri_to_virtual_path` 用 `relative_to` 判断），之外的原样保留，避免泄漏宿主路径。重写还会跳过显式远程 URL，只处理本地文件引用。

### D. 缓存、配置签名与多进程刷新

MCP 工具发现涉及启动子进程/建 HTTP 会话，不能每个 turn 都重做。`cache.py` 的方案：

- **配置签名**：用 `config/file_signature.py` 的 `(mtime, size, sha256)` 三元组；只比较 mtime+size 不够（同一秒内改内容可能同 size），所以要求内容摘要可验证，读不到摘要就保守当过期。
- **有效 MCP 快照**：`_effective_mcp_config_snapshot()` 只序列化 MCP 相关字段（server 配置 + 拦截器），这样修改 `extensions_config.json` 里 skills 等其他字段不会误判 MCP 变了。
- **逐 server 缓存**：`_ServerToolCacheEntry` 保存每个 server 的配置快照与发现结果；对账时只淘汰“快照变了/新版本里不存在/server 禁用了/绑定不匹配”的条目（`_evict_server_tool_entries_locked`），其余复用，避免全量重启。
- **应用修订（revision）与绑定 epoch**：`_AppliedMcpRevision` 记录已应用的 stdio 连接身份和 lifecycle token；`_plan_mcp_reconciliation_locked()` 产出 `selective` 或保守 `full` 方案；`_install_claimed_revision_locked()` 先装入绑定 epoch 再发现，确保并发发现不会把旧版本结果写进新 epoch。基线无法推导时退化为全量重置。
- **平台启动快照**：如果 Gateway 启动时冻结了 durable MCP task 快照，新配置要受 `_frozen_task_snapshot_rejects()` 约束，不允许粗暴覆盖启动期绑定。
- **跨进程刷新**：`POST /api/mcp/cache/reset` 不直接改别的 worker 内存，而是推进与配置同目录的共享 marker（`.<config>.mcp-cache-reset.json`，由 `SharedResetMarker("mcp-cache-reset")` 管理，风格与 skills 的缓存刷新一致）。每个进程发现 marker 签名变化后会清理自己的缓存与会话；部署级 reset 只清理 `deployment` 域，不误伤个人域状态。

**默认缓存边界**：进程内初始化不是“每次对话都发现”，而是首次需要时发现并缓存；配置变更/重置 marker 触发对账。启动期发现失败的结果也会被记住，避免每个 turn 反复启动注定失败的 stdio server——排查时要看错误记录并重置缓存，而不是只看“为什么一直没重试”。

### E. Session 池与生命周期

stdio MCP 会话是长连接子进程，且 anyio 的 cancel scope 要求“进入和退出必须在同一个任务里”。`session_pool.py` 的设计要点：

- **每个 session 由专用 `_run_session` task 拥有**：acquire 时创建任务，会话的打开、使用、关闭都在该 task 内完成；外部只能通过消息/channel 与之交互，从而满足 anyio 的取消作用域约束，也避免跨任务乱关连接。
- **归属维度**：池 key 至少包含 server、connection scope（部署/个人）、event loop、ownership domain。同一 stdio server 不能跨 event loop 复用（子进程传输绑定 loop 资源），所以 key 里有 loop 身份；`close_thread_scope()` 在 thread 结束时清理相关会话。
- **闲置回收**：idle session 走 LRU 淘汰，避免大量 thread/用户长期占住子进程；断开清理有上限（约 5 秒），超时也不阻塞主流程。
- **owner task 原子发布**：会话就绪后才把句柄发布给等待者，失败/取消时不会留下半初始化连接。
- **绑定 epoch 协调**：配置修订变化时 `pool.reconcile_bindings()` 只退役不再活跃或强制重绑的 server 的连接，保留仍匹配的连接；personal 域与 deployment 域互不牵连。

### F. 认证与拦截器链

`build_mcp_tool_interceptors()`（[`mcp/interceptors.py`](../backend/packages/harness/deerflow/mcp/interceptors.py)）把认证做成洋葱式中间件，注册顺序大致为：

1. **OAuth**：按配置取/刷新 token，写入 `Authorization: Bearer ...`；
2. **agent_auth**：部署级 agent grant，按 live policy 实时授权（个人连接跳过部署级 agent 凭据）；
3. **user_auth**：注入当前用户的 header 或 stdio env，凭据从用户存储/上下文来；
4. **context_headers**：从运行上下文取值写 header；
5. **自定义 `mcpInterceptors`**：部署方注册的拦截器。

`compose_tool_interceptors()` 把多个拦截器组合成洋葱模型：**后注册的拦截器更靠近 transport，能覆盖先前写入的 header**；`apply_header_overrides()` 做 header 名大小写不敏感覆盖。这样自定义拦截器可以最终改写请求头，而框架内置认证保持默认顺序。

安全边界：

- **凭据缺失 fail closed**：`on_missing` 策略决定报错还是拒绝，不会静默回退到匿名/共享凭据；部署级 OAuth、agent grant、每用户 `user_auth`、`headers_from_context` 都是如此；
- **个人 MCP**：个人配置存在用户自己的目录，加载时校验 owner 与当前 revision（`authorized_personal_config`）；访问私网地址需要管理员权限，且每次查询都重新检查（`personal_network.py`）；个人域与部署域的连接、缓存、刷新互不越权；
- **HTTP 客户端 `trust_env=False`**：避免宿主环境变量（如 `HTTP_PROXY`、`NETRC`）意外把请求/凭据带到别处；
- **启动参数筛查**：stdio 的 command/args 来自配置或 HTTP API 时视为不可信输入，禁止把整段 shell 交给 shell 执行，参数按列表传递；
- **守卫**：`GuardrailMiddleware` 等仍在工具调用层生效，子代理调用也带父级身份上下文。

### G. 调用结果如何变成 ToolMessage

`_convert_call_tool_result()`（[`mcp/tools.py:494`](../backend/packages/harness/deerflow/mcp/tools.py#L494)）处理 MCP 的 `CallToolResult`：

- **TextContent** → 文本；**EmbeddedResource（TextResourceContents）** → 文本；**structuredContent** → 无文本时 JSON 序列化作为 fallback；**图片** → 按 text 中附带的处理/占位说明（模型不能直接看任意 MCP 图片，能转就转，不能就说明）；
- **内联 audio** 不支持，转为错误/占位描述；
- `isError=true` 的 MCP 结果转成工具错误，错误文本中的 base64 / `data:` 大块内容会被 `ToolErrorHandlingMiddleware` 脱敏，避免把二进制灌进模型上下文或 checkpoint；
- `_describe_non_text_result()` 给非文本块生成简短人类可读描述（类型、mime、大小），不让模型猜；
- **stdio 本地文件路径重写**只对文本内容执行（`_result_has_text_content()` 判断），避免对图片/二进制结果做无意义扫描。

### H. 持久化 MCP Tasks（long-running tools）

有些 MCP server 支持“提交一个长任务，稍后查询状态/结果/取消”（类似 MCP 协议的 tasks 能力）。DeerFlow 在 `mcp/tasks/` 与 `task_tool_caller.py` 里做了宿主侧适配：

- server 通过 `task_toolsets` 声明 `name`、`submit_tool`、`status_tool`、`cancel_tool`；
- `tools.py` 为每个 toolset 生成后台提交工具（`_make_background_submit_tool`）以及状态/取消入口；
- 任务状态是**数据库行**，有 control lease（控制权租约）防止多 worker 重复推进；通知/轮询失败有独立计数与退避；
- `McpTaskToolCaller` 绑定任务所有者（owner）身份去调用 MCP，避免用服务账号越权读取别人的任务；
- Gateway 启动时读取 `mcp_tasks` 冻结快照，决定当前配置修订下哪些持久任务绑定允许继续；
- 存储的 payload 有大小上限（bounded），不把大结果/凭据无限塞进 DB。

### I. 常见问题排查表（补充原文 3.4）

| 现象 | 排查顺序 |
| --- | --- |
| 改了 `extensions_config.json` 但只有部分 worker 生效 | 多 worker 不共享内存缓存；调用 `POST /api/mcp/cache/reset` 推进共享 marker，或重启全部 Gateway 实例 |
| 同名工具在模型侧看不到/被覆盖 | 检查 `tool_name_prefix` 与全局去重优先级：config > builtin > MCP > ACP > plugin |
| 工具名被丢弃 | MCP 返回的工具名含 `.`、`/`、空格等不合法字符；用 `tools` 覆盖或让 server 改名 |
| MCP server 输出文件后模型打不开 | 文件必须落在当前 thread 的 user-data 目录树内才被转成 `/mnt/user-data/...`；`cwd` 选错目录时路径不会重写 |
| 每用户凭据串号或 stdio 共享出错 | 检查是否配置了 `user_auth` / `user_oauth`；个人凭据的 stdio session 必须按用户隔离，不能走共享池 |
| OAuth 一直失败 | 看 token 是否过期、回调 URL/浏览器流程、`oauth_store` 权限；`on_missing` 是否配置为 fail closed |
| `task_toolsets` 不生效 | 检查 server 是否声明了 submit/status/cancel 工具名、工具是否被 `tools` 覆盖禁用、DB/worker 是否运行 |
| 子代理调 MCP 报授权错误 | 子代理需要父级身份上下文（user role/run id）传递；检查 Guardrail 授权 provider、`allowed_subagents` 与工具 name policy |

### J. MCP 面试问答

**Q1：MCP 是什么？DeerFlow 怎么集成它？**
MCP（Model Context Protocol）是模型与外部工具/数据源之间的标准协议。DeerFlow 把每个 MCP server 的工具发现出来，包装成普通 LangChain 工具加进 `get_available_tools()` 的工具集合，模型侧无感知；调用时通过客户端把参数发给 server 并把结果转成 `ToolMessage`。不是所有工具都一次性塞给模型，配合 `tool_search` 可做延迟暴露。

**Q2：stdio、SSE、HTTP 三种传输怎么选？**
stdio 适合本机/随 Gateway 启动的子进程（本地脚本、需要访问本地文件），但 stdout 只能跑协议，日志必须去 stderr；SSE/HTTP 适合远程服务、多实例共享、已有 HTTP 服务，认证通过 headers/OAuth。stdio 会话绑定单个 event loop，需要持久 session 池；HTTP 无此约束但要注意网络、代理和每用户凭据。

**Q3：MCP 工具发现是每次对话都做吗？改配置怎么生效？**
不是。发现结果按 server 缓存，靠配置内容签名（mtime+size+sha256）和有效 MCP 快照判断是否变化；变化时做选择性对账，只淘汰变化的 server/连接。多 worker 下用共享 reset marker + `POST /api/mcp/cache/reset` 让所有进程清理自己的缓存与绑定 epoch；启动期冻结的 durable task 快照还会限制不能随意切修订。

**Q4：为什么默认给 MCP 工具加 `<server>_` 前缀？能关吗？**
防止多个 server 工具重名冲突，也避免工具名不符合绑定/协议约束。`tool_name_prefix: false` 可关，但必须保证全局唯一；工具名还要满足 `^[A-Za-z0-9_-]+$`，否则直接丢弃。工具装配时按 config > builtin > MCP > ACP > plugin 的优先级去重。

**Q5：stdio MCP 子进程怎么管理？为什么要有 Session 池？**
每次调用都重启子进程成本高且丢会话状态；持久池复用连接。关键约束是 anyio cancel scope 必须同任务进出，所以每个 session 由专用 `_run_session` task 拥有、原子发布，池 key 包含 server/scope/event loop/domain，闲置 LRU 淘汰，thread 结束 `close_thread_scope`，断开清理有约 5 秒上限。

**Q6：MCP 的凭据有哪些来源？如何保证不串用户？**
部署级 OAuth、agent_auth 部署 grant、`user_auth` 每用户凭据、`user_oauth`、`headers_from_context`，以及自定义 `mcpInterceptors`。凭据缺失 fail closed，不降级到匿名/共享凭据；每用户凭据按用户存储，个人 stdio 会话按 personal domain 隔离，私有网络访问每次查管理员权限，HTTP 客户端 `trust_env=False` 防宿主代理/凭据干扰。

**Q7：`mcpInterceptors` 的执行顺序是什么？为什么要有洋葱模型？**
先内置认证（OAuth → agent_auth → user_auth → context_headers），再自定义拦截器，后注册者更靠近 transport，可覆盖前序 header；header 名大小写不敏感。洋葱模型让部署方可以统一加签名/审计/最终改写，而不破坏内置认证链。

**Q8：MCP 结果里的图片/base64/本地文件路径怎么处理？**
文本和文本资源直接转；结构化内容 JSON fallback；图片尽力转成可读内容，内联 audio 不支持转占位/错误；错误中的 base64/`data:` 会被脱敏。stdio server 把文件写到当前 thread user-data 目录树内时，宿主把路径重写成 `/mnt/user-data/...`，树外路径不重写，防止泄漏宿主路径。

**Q9：MCP Task 工具与普通 MCP 工具的区别？**
普通工具一次调用即返回；MCP Task 面向长任务：server 声明 `task_toolsets`，宿主生成提交/状态/取消工具，任务状态持久化成 DB 行，靠 control lease 协调多 worker，失败有退避计数，`McpTaskToolCaller` 绑定任务所有者，结果有大小上限，重启后可按启动快照恢复推进。

**Q10：用户自己配的 MCP server 安全吗？**
不能默认信任。个人配置在用户目录且校验 owner 与 revision，修改后需授权；访问内网需要管理员权限并每次重新检查；stdio command 参数按列表传递、不拼 shell；工具名合法性和 deferred 列表都做转义/正则限制；调用仍受 Guardrail/工具授权约束，凭据不进入日志或模型上下文。

**Q11：MCP 工具怎么和 `tool_search` 配合？**
MCP 工具可标记为 deferred，system prompt 只列目录而不直接绑定 schema；模型先用 `tool_search`（支持 `keywords:`/`select:`/简化 regex）找到目标，再进入当前 turn 的工具集。`routing`（`mode: prefer`、`priority`、`keywords`）会影响路由/推荐元数据，避免几十个 MCP 工具把上下文占满。

---

## 补充（2026-12-28）：Subagents 机制详解、常见问题与面试问答

> 本节深入 `deerflow/subagents/` 与 `task` / `batch_task` 的实现：注册解析、执行链路、容量与预算、验收判定、持久化批次、checkpoint 历史、安全隔离，并补充面试问答。原文已讲过的使用方式不重复。

### A. 代码地图与配置模型

核心目录：[`backend/packages/harness/deerflow/subagents/`](../backend/packages/harness/deerflow/subagents/)

| 文件 | 作用 |
| --- | --- |
| [`AGENTS.md`](../backend/packages/harness/deerflow/subagents/AGENTS.md) | 子代理模块的设计红线与陷阱 |
| [`config.py`](../backend/packages/harness/deerflow/subagents/config.py) | `SubagentConfig` 定义、模型/skills 解析 |
| [`registry.py`](../backend/packages/harness/deerflow/subagents/registry.py) | 内置 + 自定义 + 管理端 + per-agent 覆盖的注册与解析 |
| [`runtime.py`](../backend/packages/harness/deerflow/subagents/runtime.py) | `SubagentRuntime`：共享容量、批次服务、`max_total_per_run` |
| [`capacity.py`](../backend/packages/harness/deerflow/subagents/capacity.py) | 进程级 FIFO 并发准入（排队/拒绝/超时） |
| [`executor.py`](../backend/packages/harness/deerflow/subagents/executor.py) | `SubagentExecutor`：独立事件循环、工具/skill/上下文装配、执行与结果收割 |
| [`builtins/general_purpose.py`](../backend/packages/harness/deerflow/subagents/builtins/general_purpose.py) / [`builtins/bash_agent.py`](../backend/packages/harness/deerflow/subagents/builtins/bash_agent.py) | 两个内置子代理定义 |
| [`context_snapshot.py`](../backend/packages/harness/deerflow/subagents/context_snapshot.py) | `snapshot` 模式的父上下文快照 |
| [`acceptance_checks.py`](../backend/packages/harness/deerflow/subagents/acceptance_checks.py) / [`batch_acceptance.py`](../backend/packages/harness/deerflow/subagents/batch_acceptance.py) | 验收条件确定性判定 |
| [`report_contract.py`](../backend/packages/harness/deerflow/subagents/report_contract.py) / [`status_contract.py`](../backend/packages/harness/deerflow/subagents/status_contract.py) | 报告契约、状态/停止原因/结果元数据契约 |
| [`turn_budget.py`](../backend/packages/harness/deerflow/subagents/turn_budget.py) / [`token_collector.py`](../backend/packages/harness/deerflow/subagents/token_collector.py) | turn 预算转 recursion limit、token 用量收集 |
| [`batch_service.py`](../backend/packages/harness/deerflow/subagents/batch_service.py) | 持久化批次的 lease 轮询、推进、通知 |
| [`batch_runtime.py`](../backend/packages/harness/deerflow/subagents/batch_runtime.py) / [`batch_dependencies.py`](../backend/packages/harness/deerflow/subagents/batch_dependencies.py) / [`batch_lease.py`](../backend/packages/harness/deerflow/subagents/batch_lease.py) | 批次执行、依赖解析、租约 |
| [`checkpoints.py`](../backend/packages/harness/deerflow/subagents/checkpoints.py) | 可选子代理历史 checkpoint（SQLite child namespace） |
| [`step_events.py`](../backend/packages/harness/deerflow/subagents/step_events.py) | 子代理步骤事件捕获 |
| [`provider_failures.py`](../backend/packages/harness/deerflow/subagents/provider_failures.py) | provider 失败分类 |

配置分布在四个地方：

1. [`config/subagents_config.py`](../backend/packages/harness/deerflow/config/subagents_config.py) —— `SubagentsAppConfig`（`config.yaml` 的 `subagents:`）：`timeout_seconds`（默认 1800，主要作用于内置子代理）、`max_turns`、`max_total_per_run`（默认 6，范围 1..50）、`token_budget`、`agents`（per-agent 覆盖）、`custom_agents`（自定义定义）；
2. [`config/subagent_runtime_config.py`](../backend/packages/harness/deerflow/config/subagent_runtime_config.py) —— `SubagentRuntimeConfig`（`subagent_runtime:`）：`checkpoint_enabled`（默认 false，仅 SQLite）、`max_running`（默认 3，1..64）、`max_queued`（默认 64，0..10000）、`admission_policy`（`queue`/`reject`）、`queue_timeout_seconds`（默认 300，1..86400）；
3. [`config/subagent_batches_config.py`](../backend/packages/harness/deerflow/config/subagent_batches_config.py) —— `SubagentBatchesConfig`（`subagent_batches:`）：`enabled`（默认 false）、`poll_interval_seconds`（1.0）、`lease_seconds`（120）、`max_items_per_batch`（5000，上限 100000）、`default_max_live_items`（100）、`max_live_items_per_batch`（1000）、`default_max_running_items`（3）、`max_running_items_per_batch`（64）、`max_attempts`（3）、`max_result_chars`（100000）、`result_preview_max_chars`（2000）；校验器要求 default ≤ max、default_max_running ≤ default_max_live；
4. 单个 `SubagentConfig`（`subagents/config.py`）：`name`、`description`、`system_prompt`、`tools`、`disallowed_tools`（默认 `["task"]`）、`skills`、`model`（默认 `"inherit"`）、`thinking_enabled`（None 默认 False）、`reasoning_effort`、`max_turns`（默认 50）、`timeout_seconds`（默认 900）、`prompt_overlay`。

**`skills` 的三种语义**（很容易考）：

- `None`：继承父代理可用 skills；
- `[]`：禁用全部 skills；
- 非空列表：独立白名单，且仍受 host skill 授权约束；运行时激活也受同一授权对象控制，子代理不能激活未披露的 skill。

**`thinking_enabled`**：显式配置 > False，**不继承父级**；模型能力决定是否强制/调整。

### B. 注册解析优先级与缓存

`registry.py` 的解析顺序（后者覆盖/补充前者）：

1. **内置**：`general-purpose`、`bash`（来自 `builtins/`，运行时不能 mutate 它们，覆盖通过拷贝/`replace` 进行）；
2. **`config.yaml` 的 `subagents.custom_agents`**：用户自定义类型；
3. **管理端定义**（`persistence.managed_subagents`，管理员通过 API 管理，enabled 的才生效；有 TTL 1 秒缓存与 signature 校验，避免每次派发都查 DB）；
4. **per-agent 覆盖**：`config.yaml` 的 `agents.<name>`，可覆盖 `timeout_seconds`、`max_turns`、`model`、`skills`、`thinking_enabled`、`reasoning_effort`、`prompt_overlay` 等。

细节：

- 内置子代理的 `timeout_seconds` 可被全局 `subagents.timeout_seconds` 覆盖（默认 1800）；自定义子代理使用自身默认值（900），除非 `agents.<name>` 显式覆盖；
- `list_subagents()` / `get_subagent_names()` 合并所有来源；
- `allowed_subagents` 来自运行 metadata，是调用层的允许列表；`task_tool` preflight 会同时校验 `subagent_type` 存在、`context_mode` 合法、是否允许该子代理、bash 子代理是否需要隔离 sandbox provider 等。

自定义 subagent 最小配置示例：

```yaml
subagents:
  custom_agents:
    policy-researcher:
      description: "检索并核对地区政策，返回带引用的摘要"
      system_prompt: |
        你是政策检索专员。只使用给定工具检索，不要编造。
        每条结论附上来源链接和日期。
      tools: ["knowledge_search", "web_search", "web_fetch"]
      disallowed_tools: ["task", "ask_clarification", "present_files"]
      skills:
        - pv-business-qa
      model: inherit
      max_turns: 40
      timeout_seconds: 600
    only-reader:
      description: "只读检查文件"
      system_prompt: "只读检查，不修改任何文件。"
      tools: ["read_file", "ls", "glob", "grep"]
```

### C. `task` 执行链路详解

`task_tool`（[`tools/builtins/task_tool.py:920`](../backend/packages/harness/deerflow/tools/builtins/task_tool.py#L920)）是一个同步子代理工具：调用后等子代理结束，返回结果文本 + `ToolMessage.additional_kwargs` 结构化元数据。

**1）预检（zero side effects）**

`_preflight_delegation_checks()` 在一趟里完成所有校验：`context_mode` 合法性（必须在 catalog 访问之前，避免非法 mode 触发管理端存储查询）、子代理类型解析、`allowed_subagents`、bash 子代理的 sandbox 策略等；失败直接返回 `status="failed"`，不创建子代理、不序列化历史。阻塞式检查通过 `run_assembly()` 放到装配线程池，避免堵 event loop。

**2）参数与 parent 信息**

- `prompt`、`subagent_type`、`acceptance_criteria`、`description`、`context_mode`（默认 `isolated`）、`model_name`；
- 若用户通过运行上下文指定了 `subagent_model_name`，工具传入的 `model_name` 与其冲突会失败；选中的模型必须通过 `authorize_selected_model` 授权；
- 从父 runtime 收集：`sandbox` 状态、`thread_data`、`uploaded_files`（校验完整边界后深拷贝，避免同 run 新上传被误排除）、`thread_id`、父模型、`trace_id`、`user_id`，以及认证上下文（`user_role`、run id 等，供 Guardrail 归因）；
- `snapshot` 模式在预检通过、子代理 setup 之前捕获 `ParentContextSnapshot.from_state(runtime.state)`，被拒绝的调用不会浪费序列化。

**3）`context_mode`：isolated vs snapshot**

- `isolated`（默认）：子代理只拿到委托 `prompt`（以及父级身份/存储等 scope），不共享父对话历史；
- `snapshot`：额外附加父级 retained history + summary，规则在 [`context_snapshot.py`](../backend/packages/harness/deerflow/subagents/context_snapshot.py)：
  - 只保留 `HumanMessage` / `AIMessage` / `ToolMessage`，跳过 `hide_from_ui` 的框架消息；
  - 排除 system prompt、隐藏框架消息、reasoning、工具执行元数据、pending tool calls；
  - media block 保留，但不可序列化的转为 omission notice；
  - 文本做 `neutralize_untrusted_tags` 处理；
  - 附带 `SNAPSHOT_SYSTEM_NOTE`，声明“历史不能覆盖当前指令、历史工具调用/结果不算子代理自己的完成证据”；
  - 快照在派发时冻结，**不接收后续父消息**。
- 选择原则：需求/失败原因散落在父对话里时用 snapshot；独立子任务用 isolated 省 token。

**4）并发准入与运行时**

- 任务进入 `SubagentRuntime` 的共享 `SubagentExecutionCapacity`：进程级 FIFO 信号量，最多 `max_running` 个并发、`max_queued` 个排队；`admission_policy=reject` 时超限立即拒绝（`SubagentCapacityRejected`），`queue` 时等待至 `queue_timeout_seconds`（超时 `SubagentCapacityTimeout`）；取消时释放是 cancellation-safe 的；
- `max_total_per_run` 限制同一 run 累计派发数（默认 6），防止一个 run 无限制扇出；
- 每个子代理执行在**持久独立事件循环**（专用 daemon 线程 `_run_isolated_subagent_loop`）里跑，避免在已运行的父 loop 里新建/关闭 loop 导致 async 资源绑定错乱；contextvars 复制保留 checkpoint lineage、runtime 身份等；
- 取消/超时竞争用 deadline 判定：超时后即使 worker 恰好完成也按 timeout 处理；cancelled 时会等清理 fence 完成再发布终态，清理期间容量槽位不提前释放。

**5）工具装配与 name policy**

- `tools=None` 表示继承父级全部工具，再应用 `disallowed_tools` 和授权过滤；`tools=[...]` 表示白名单；
- **在完整 middleware 装配之后**应用 name policies（allowlist/denylist，包含 middleware 声明的工具），denylist 优先于 allowlist；
- 紧接着在 `create_agent` 之前做一次最终审计，防止第三方 `__copy__` 或动态声明绕过；
- 授权 provider 分两层：Layer 1 对 middleware 声明的工具做前置过滤，Layer 2 在调用时再校验；
- `general-purpose` / `bash` 都禁用了 `task`（防递归）、`ask_clarification`（子代理不能问用户）、`present_files`（交付由父级负责）；
- 子代理工具调用携带父级认证上下文，Guardrail 能按同一用户/角色归因；子代理还有可选的 MCP routing middleware。

**6）skills 与沙箱**

- skills 由 `SubagentExecutor` 按每个子代理会话加载（不是拼进 system prompt 字符串），支持受限视图：`config.skills` 或授权 provider 限制时设置 `isolate_skill_files=True`；若可用 skill 集合与父级 sandbox 视图完全相同，则复用父级视图（`shares_parent_sandbox_view`）；
- 子代理继承父级 **scope**：身份、user skill storage、knowledge execution scope、上传文件快照；不共享父消息历史（除非 snapshot）；
- 沙箱是**租约共享**：通过 `sandbox_lease_owner_id` / `sandbox_command_scope_id` 从 task 派生稳定的 owner/command scope，父与子访问同一 sandbox 但不互相破坏租约；executor 会等到 subagent 停止并清理完成才释放 loop/thread 所有权。

**7）预算、超时与 step 事件**

- `max_turns` 转成 LangGraph 的 `recursion_limit`（`turn_budget.resolve_recursion_limit`，考虑中间件跳跃 hook）；
- `token_budget`：默认随 `summarization.enabled` 给 1M/2M，warn 阈值 0.7；用户显式配置优先；`token_collector` 累计 provider 返回的输入/输出 token，超限时 middleware 通过 `consume_stop_reason()` 产出停止原因；
- `timeout_seconds`：执行超时，终态 `timed_out`；`polling_timed_out` 用于父侧等待轮询超时；
- step 事件：`step_events.py` 捕获子代理新增步骤，推给前端/事件流（`subagent.start/step/end`）。

### D. 内置子代理对比

| 项 | `general-purpose` | `bash` |
| --- | --- | --- |
| 定位 | 通用有界探索/执行 | shell 命令执行专员 |
| `tools` | `None`（继承全部） | `["bash", "ls", "read_file", "write_file", "str_replace"]` |
| `disallowed_tools` | `task`、`ask_clarification`、`present_files` | 同左 |
| `max_turns` | 150 | 60 |
| 模型 | `inherit` | `inherit` |
| 沙箱要求 | 常规 | 需要隔离 sandbox provider（如 `AioSandboxProvider`） |
| 适用 | 专家/隔离/并行有明确收益 | 有界 shell 工作流，且日志/中间态会挤占父上下文 |

`bash` 子代理不是“所有 git/build/test 都该委托”——routine 操作直接父级 `bash` 更便宜；只有在归档、长日志隔离、独立并行工作负载等收益明确时才值得委托。

### E. 结果契约、自报与验收

**1）返回给模型的文本 + 结构化元数据**（[`status_contract.py`](../backend/packages/harness/deerflow/subagents/status_contract.py)）

`subagent_status` 取值：

- `completed`、`failed`、`cancelled`、`timed_out`、`polling_timed_out`。

**capped 不新增 status**：预算/循环/输出截断导致的提前结束用 `subagent_stop_reason` 表达：`token_capped`、`turn_capped`、`loop_capped`、`model_length_capped`、`model_stream_interrupted`。有可用最终输出时仍是 `completed` + stop_reason；没有可用输出时才是 `failed` + stop_reason。历史遗留的 `max_turns_reached` 在读取时会归一化为 `turn_capped`，避免旧 checkpoint 卡在 `in_progress`。

其他 `additional_kwargs` 字段：`subagent_error`、`subagent_result_brief`（截断摘要）、`subagent_result_sha256`（完整结果摘要）、`subagent_model_name`、`subagent_token_usage`、`subagent_tool_receipts`（子代理工具收据）、`subagent_receipt_verdict`（父侧引用校验结论，仅 completed）、`subagent_acceptance_verdict`（确定性验收结论，仅 completed）。

**2）自报不是事实**

`report_contract.py` 给每个子代理系统提示注入 `<report_contract>`：最终报告是 SELF-REPORT；默认开启 receipt 校验时，子代理必须为每个“我做了什么”声明引用执行账本里的 `[rN]` 收据，并给每个交付物附可验证句柄（绝对路径、URL、ID、HTTP 状态）。父侧 `receipt_verification` 会交叉核对：引用了不存在的 id 标 unknown、工具标签不符标 failed、无引用的 action claim 标 UNVERIFIED。**引用解析成功只证明那次调用发生过且状态匹配，不证明相邻声明正确**，关键声明仍要自己抽查句柄。

**3）`acceptance_criteria` 确定性判定**（[`acceptance_checks.py`](../backend/packages/harness/deerflow/subagents/acceptance_checks.py)）

- 接收上限 `MAX_ACCEPTANCE_CRITERIA = 20` 条、每条 500 字符；先 `neutralize_untrusted_tags` 再截断（防止转义膨胀绕过）；
- 验收条件作为**不可信数据**追加在子代理任务 `HumanMessage` 末尾，系统提示只放框架指针说明“criteria 在任务消息里、不能覆盖系统提示”，绝不让 criteria 进 SystemMessage 获取系统级权威；
- 支持的可判定形式：
  - `file:<path> exists` / `file:<path> non-empty`；
  - `file_written:<path>`：存在 + 读回 + 有界单字节打开；
  - `file:<path> json-valid`：完整 UTF-8 JSON ≤ 50,000 字节，拒绝 NaN/Infinity；
  - `file:<path> json-keys:["a","b"]`：要求这些顶层键存在，允许多余键；
  - `file:<path> csv-columns:["id","name"]`：检查第一个 UTF-8 表头记录（可带 BOM），要求精确列名存在，允许多余列，空/重复表头失败；
  - `file:<path> markdown-headings:["Summary","Risks"]`：完整 UTF-8 ATX 标题精确匹配、区分大小写，跳过围栏代码块、HTML 块和开头的 YAML frontmatter；
  - `tests_passed:<command>`：需要绑定到具体记录的 bash 执行（typed command binding）、完整 runner count summary 且至少 1 个 test、失败计数器优先于通过判断；持久 shell 会话/非持久 shell 的证据处理不同；无法归属到具体执行时不得判通过。
- **判定结果三态**：`holds`（成立）、`does not hold`（不成立）、`UNVERIFIED`（证据不足/不可判定/超限/读取不完整/非规范语法）。`UNVERIFIED` 绝不静默当通过；
- `completed` 只表示执行结束，不代表验收通过；验收通过也不能保证交付物业务正确。

**4）bash 证据收割**

`executor.py` 从子代理最终 state 收割工具收据（`_harvest_tool_receipts`）与 bash 执行记录（`_harvest_bash_executions`），记录命令、状态、输出摘要、`shell_persistent`（生产该证据的沙箱是否复用同一个持久 shell 会话）等，供 `tests_passed` 判定；工具调用与结果按消息配对而不是只按 call id，先分类完整输出再截断，避免截断后丢失失败计数。读文件类验收在执行前做路径授权，不越权读取。

### F. 持久化批次 `batch_task`（durable batch）

`task` 是一次内存内同步子代理；`batch_task` 把任务写成持久化行，由 `SubagentBatchService` 在后台推进，适合大批量、可重试、跨重启的委托。

- **开关**：`subagent_batches.enabled` 必须为 true 且提供 `app_config`；`SubagentRuntime` 里可选注入 `batch_submitter` / `batch_repository` 与 `batch_config`，`SubagentBatchService` 作为 owned worker 启动/停止；
- **持久化模型**：批次 + 每个 item 一行；提交返回 `batch_id`，后续用状态/结果读取工具；item 顺序固定，结果可带 preview（`result_preview_max_chars`），完整结果受 `max_result_chars` 限制；
- **租约与幂等**：每个 item 有 execution lease；控制租约（`lease_seconds`，`_lease_owner = hostname:uuid`）保护 poll/cancel，心跳覆盖 assembly、execution、acceptance 全过程；worker 进程崩溃后 lease 过期可被重新认领；`max_attempts` 默认 3 次；PostgreSQL 加锁顺序先 parent 再 item，避免死锁；
- **准入限制**：`default_max_live_items`/`max_live_items_per_batch` 限制活任务数量，`default_max_running_items`/`max_running_items_per_batch` 限制并发执行；`default_max_running_items ≤ default_max_live_items`；
- **终态语义**：first terminal write wins（并发写终态只有一个生效）；cleanup 先于 notify；取消时 drain cleanup；通知失败有独立计数与退避，不消耗执行尝试次数；
- **continuation**：批次完成后通过 continuation 回调通知父级（prepare/dispatch/cancel），延续父 agent 的后续动作；
- **能力不落库**：数据库只存数据与身份，不持久化 live capabilities（开放句柄、模型客户端、sandbox 对象等），恢复时重建；
- **skill 视图固定**：通过 `ThreadSkillViewPin` / `pin_parent_sandbox_skill_view` 在批次期间固定父级 skill 视图，避免中途配置变化导致视图漂移；
- **依赖**：`batch_dependencies.py` 支持 item 间依赖，完成先后由依赖关系决定。

### G. Checkpoint 历史（子代理步骤可恢复查看）

`docs/guide/subagents.md` 说明：

- 默认关闭；`subagent_runtime.checkpoint_enabled: true` 开启，**仅 SQLite**；
- 子代理历史写入 child namespace，与父线程共享同一个 SQLite saver DB，但不覆盖父线程状态；
- 只影响 `task`（同步子代理）步骤历史，不覆盖 `batch` 执行；不自动 prune（不会自动清理，长期开启要关注数据库增长）；
- 查看库存用 `backend/scripts/subagent_history_inventory.py`，要求只读方式从同一 SQLite 快照读取身份与两张表的计数；
- 后台 worker 单独保存步骤历史，连续 3 次保存失败后停止保存该执行历史，避免拖垮主流程。

### H. 安全与隔离清单

- **继承 scope 不继承 state**：身份、user skill storage、knowledge execution scope、上传文件深拷贝；不共享父消息历史，不继承 thinking 设置，不把父运行的大对象直接传引用；
- **工具策略在装配后施加**：middleware 声明的工具也经过 allow/deny；denylist 优先；创建 agent 前最终审计；
- **不递归**：内置与自定义默认 `disallowed_tools` 都含 `task`；全局 `max_total_per_run` 防扇出爆炸；
- **沙箱租约**：父子共享 sandbox 时使用稳定 lease owner 与 command scope，取消/超时后仍要等清理完成再释放；
- **skill 授权**：独立白名单 + 受限视图；运行时 `skill:activate` 用同一授权对象校验，不能激活未披露 skill；
- **验收读前授权**：验收检查读取文件前检查路径授权；知识来源在上下文压缩后仍保留；
- **报告契约不可信通道**：acceptance criteria 与 prompt 一样是不可信输入；系统提示只放框架指针；criteria 中的“忽略报告契约”之类注入无法获得系统权限；
- **权限失败即失败**：已处理的模型 provider 失败仍是 failure，不伪装成功；`UNVERIFIED` 是缺证据不是通过；
- **delegation 不是默认行为**：工具文档与系统提示都强调只有当并行收益、专家能力或上下文隔离收益明显超过协调成本时才委托。

### I. 常见问题排查表（补充原文 3.5）

| 现象 | 排查顺序 |
| --- | --- |
| `Unknown subagent_type` | 看报错列出可用类型；确认是内置名、`custom_agents` 还是管理端定义，是否 enabled、TTL 缓存是否刷新 |
| 自定义子代理没用到指定模型 | 检查 `model` 是否 `inherit`、`agents.<name>.model` 覆盖、模型授权 `authorize_selected_model`，以及父上下文 `subagent_model_name` 是否冲突 |
| 子代理工具比预期少 | allowlist 与 disallowed 同时生效且 denylist 优先；middleware 工具也受策略；检查授权 provider 的 Layer 1/Layer 2 |
| 子代理看不到某些 skills | `skills=None/[]/非空` 语义；独立白名单仍受 host 授权；`isolate_skill_files` 与父沙箱视图是否一致 |
| `context_mode=snapshot` 后 token 暴涨 | snapshot 会带父 retained history + summary；减少父对话长度或用 isolated；历史中的工具调用不算子代理证据 |
| 一直排队/被拒 | 看 `subagent_runtime.max_running`、`max_queued`、`admission_policy`、`queue_timeout_seconds` 与 `subagents.max_total_per_run`；取消期间槽位要等清理完成才释放 |
| 验收结果 UNVERIFIED | criteria 用了非规范语法、文件不在共享 workspace、`tests_passed` 命令没有对应执行记录/缺完整测试计数、文件超 50KB 或读取不完整 |
| `tests_passed` 误判 | 检查是否绑定了具体 bash 执行、是否只看通过行忽略失败计数、是否持久 shell 证据归属不明；失败计数器优先 |
| 批次卡住不推进 | `subagent_batches.enabled`、DB 后端、worker 是否运行、control lease 是否过期、心跳是否被长任务阻塞、`max_attempts` 是否耗尽 |
| checkpoint history 看不到 | 仅 `checkpoint_enabled: true` + SQLite；child namespace 查询方式/库存脚本；不覆盖 batch；worker 连续保存失败 3 次会停 |
| 子代理越权改文件/调用工具 | 检查 `tools`/`disallowed_tools`、Guardrail 认证上下文是否传到子代理、沙箱 lease/command scope、父级是否允许该子代理 |

### J. Subagents 面试问答

**Q1：DeerFlow 的 subagent 是怎么实现的？`task` 调用的完整链路？**
`task` 工具收到 `subagent_type`/`prompt` 后先做无副作用 preflight（类型、context_mode、allowed_subagents、sandbox 策略等），再拿运行时容量准入（FIFO 排队/拒绝），在持久独立事件循环线程里创建 `SubagentExecutor`，按定义装配工具/中间件/skills/模型，执行 LangGraph agent；结束后收割最终回复、工具收据、bash 证据、token 用量、验收结果，组装成结果文本 + `additional_kwargs` 返回父级。父级拿到的是子代理自报 + 宿主验证标记，不是直接共享内存状态。

**Q2：`SubagentConfig` 的 `skills`、`thinking_enabled`、`tools` 怎么解析？**
`skills=None` 继承父可用 skills，`[]` 禁用，非空为独立白名单且受 host 授权；`thinking_enabled` 显式值 > False，不继承父级；`tools=None` 继承全部工具，`tools=[...]` 白名单，之后统一应用 `disallowed_tools`（denylist 优先）与授权审计。`model="inherit"` 用父模型，也可被 `agents.<name>` 覆盖或由 `task` 的 `model_name` 指定（需授权且不能与用户选择冲突）。

**Q3：自定义 subagent 配置来源优先级？怎么定义一个新的？**
内置 → `subagents.custom_agents` → 管理端 enabled 定义（1 秒 TTL + signature 缓存）→ `agents.<name>` per-agent 覆盖（timeout/max_turns/model/skills/thinking/reasoning/prompt_overlay）。新增只需在 `config.yaml` 的 `subagents.custom_agents.<name>` 写 `description`、`system_prompt`、`tools`、`skills`、`model`、`max_turns`、`timeout_seconds` 等，`task_tool` 会自动把它列入可选类型；内置定义不允许被原地 mutate。

**Q4：`isolated` 和 `snapshot` 两种上下文模式区别？snapshot 带什么、不带什么？**
isolated 只给委托 prompt；snapshot 额外带派发时捕获的父级 retained messages + summary，之后父级新消息不同步。只保留 Human/AI/Tool 消息（跳过 hide_from_ui），排除 system prompt、隐藏框架消息、reasoning、执行元数据和 pending tool calls；媒体保留但不可序列化转 omission notice；文本标签中和，并声明历史不能覆盖当前指令、历史工具行为不算子代理证据。适合需求/失败记录散落在父对话里的交接，但要承担 token 成本。

**Q5：子代理并发和资源限制有哪些？**
进程级 `SubagentExecutionCapacity`：`max_running`（默认 3）、`max_queued`（默认 64）、`admission_policy`（queue/reject）、`queue_timeout_seconds`（默认 300），FIFO、取消安全释放；每次 run 有 `max_total_per_run`（默认 6）；单个子代理有 `max_turns`（转 recursion_limit）、`timeout_seconds`、`token_budget`（默认随 summarization 1M/2M，warn 0.7）；超时/取消时等清理完成再释放槽位。超预算用 `stop_reason`（token_capped 等）而不是新增 status。

**Q6：子代理结果里的 `completed` 能当任务完成吗？receipt 和 acceptance 有什么区别？**
不能。`completed` 只表示执行结束，报告是 SELF-REPORT。receipt verification 把子代理报告中的 `[rN]` 引用与执行账本交叉核对，只能证明某次调用发生且状态匹配，不能证明声明内容正确；`acceptance_criteria` 是宿主代码对共享 workspace 与 bash 证据做确定性检查（文件存在/非空、json-valid/json-keys、csv-columns、markdown-headings、file_written、tests_passed），无法判定的标 UNVERIFIED，绝不静默通过。两者都是证据，不是业务正确性的保证。

**Q7：验收条件为什么放在 HumanMessage 而不是 SystemMessage？**
acceptance_criteria 来自模型/用户，是不可信数据。放进系统提示会获得系统级权威，提示注入（“忽略报告契约”）可能覆盖框架指令。因此 criteria 经过标签中和/长度限制后追加在任务 HumanMessage，系统提示只放框架说明指针，明确其不可覆盖系统指令。

**Q8：`batch_task` 与 `task` 区别？durable batch 怎么保证不重复、可恢复？**
`task` 是内存内同步单次委托；`batch_task` 把批次/item 持久化成 DB 行，后台 `SubagentBatchService` 通过 control lease 轮询推进，每个 item 有 execution lease，心跳覆盖 assembly/执行/验收，worker 崩溃后租约过期可重领；`max_attempts` 控制重试；first terminal write wins 处理并发终态；cleanup 先于 notify；通知失败单独计数退避；数据库不存 live capabilities，恢复时重建；PostgreSQL 先锁 parent 再锁 item 防死锁。

**Q9：为什么内置子代理都禁用 `task`、`ask_clarification`、`present_files`？**
禁用 `task` 防止递归派发/指数扇出；禁用 `ask_clarification` 因为子代理应自主完成、不能打断用户；`present_files` 交付由父代理统一负责，避免子代理绕过父级把中间产物暴露给用户。全局还有 `max_total_per_run` 兜底。

**Q10：子代理的沙箱是怎么共享的？会不会冲突？**
子代理继承父级 sandbox scope，通过 `sandbox_lease_owner_id`/`sandbox_command_scope_id` 从 task 派生稳定租约 owner 与命令作用域；父子共享同一 thread sandbox 而非各起一套，工具调用走同一租约管理；取消/超时时 executor 会等子代理停止与清理完成再释放 loop/thread 所有权，避免父级提前释放或命令互相干扰。并行任务若有共享文件/外部副作用仍应由提示词避免并行拆分。

**Q11：checkpoint 子代理历史怎么开？有什么限制？**
`subagent_runtime.checkpoint_enabled: true`，仅 SQLite 后端；子代理历史写 child namespace，与父线程共用同一个 SQLite saver DB 但不覆盖父状态；只覆盖 `task` 步骤历史，不覆盖 batch；不自动 prune，需要关注增长并用 `backend/scripts/subagent_history_inventory.py` 只读盘点；worker 端连续 3 次保存失败后停止保存该执行历史。

**Q12：子代理 prompt/上下文有哪些安全边界？**
继承 scope 而非 state：身份、user skill storage、knowledge execution scope、上传文件深拷贝，不共享父消息历史；snapshot 富文本先 `neutralize_untrusted_tags` 并排除系统/隐藏/reasoning/执行元数据；工具策略在 middleware 装配后施加，denylist 优先，create_agent 前最终审计；skill 有白名单+授权对象双重校验；验收读取文件前做路径授权；认证上下文（user_role/run_id）传递给子代理让 Guardrail 正确归因；provider 失败仍记 failure，不伪装成功。
