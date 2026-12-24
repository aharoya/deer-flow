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
