# 014 - Tools 与 Skills 实战：经营问数/政策工具 + 光伏业务问答 Skill

> 对应两周计划第 1–3 天：**Tools + Skills 源码与实验**。产出：经营问数工具 `pv_stats_query`、政策工具 `policy_fetch_recent`、一个可安装的 `pv-business-qa` Skill。本文按“概念 → 源码机制 → 设计 → 完整代码 → Skill → 安装验证”的顺序整理，便于复习时直接翻阅。

---

## 全文总结（面试/复习速览）

### 1. 这一块到底在学什么

- **Tool（工具）**：模型可以调用的函数。模型只看到工具的 `name`、`description`、`input_schema`；模型输出 `tool_calls`，运行时执行工具，把 `ToolMessage` 放回消息列表，再让模型继续回答。
- **Skill（技能）**：写给模型看的“工作流程说明书”（`SKILL.md`）。模型在 `<skill_index>` 中看到技能名，通过 `describe_skill`/`read_file` 或 `/skill-name` 显式激活后，按 `SKILL.md` 里的步骤调用工具、组织输出。`SKILL.md` 是提示词/流程，不是权限边界，也不能替代代码校验。
- **DeerFlow 的定位**：`tools/` 负责工具装配；`extensions/plugin_tools.py` 把扩展里的 `ModelTool` 变成 LangChain `StructuredTool`；`skills/` 负责加载/投影/激活 `SKILL.md`。

### 2. 接工具的三条路

| 方式 | 适合场景 | 入口 | 注意 |
| --- | --- | --- | --- |
| 内置/配置工具 | core 工具或 operator 自己装的 Python 工具 | `config.yaml` 的 `tools:` + `use: module:attr` | `resolve_variable` 导入 `BaseTool`；第三方不推荐直接改 core |
| **插件 `ModelTool`** | **推荐给扩展/业务工具** | `@extension` + `registry.plugin(PluginContribution(tools=(ModelTool(...),)))` | 自动生成 `ext_<namespace>_<name>_<hash>` 工具名；输入 256 KiB/输出 64 KiB/30s 超时 |
| MCP Server | 已有 MCP 服务或独立进程工具 | `extensions_config.json` 的 `mcpServers` | 协议独立，可配合 `tool_search` 延迟暴露 schema |

### 3. Tool 的关键规范

- `ModelTool(name, description, input_schema, handler, group="extensions", response_format="content")`
  - `name`：`[a-z][a-z0-9_]{0,63}`，同一插件内唯一；
  - `input_schema`：必须是 **inline JSON Schema object**（`type: "object"`），不允许 `$ref`；不能包含保留参数 `runtime`/`config`；
  - `handler` 必须是 `async def handler(payload, context)`；
  - 输入上限 256 KiB，输出上限 64 KiB（JSON），执行超时 30 秒；
  - 默认返回 JSON 编码内容；需要结构化 artifact 时声明 `response_format="content_and_artifact"` 并返回 `PluginToolResult(content, artifact)`；
  - 插件工具最终名字由 `plugin_tool_name(namespace, name)` 生成，例如：
    - namespace `community.pv-business` + name `pv_stats_query` → `ext_community_pv_busines_pv_stats_query_4be7ac53ad5d`；
    - name `policy_fetch_recent` → `ext_community_pv_busines_policy_fetch_recent_1bf37c49ef7f`。
- 工具通过 `ToolContext` 获得主身份：`context.principal.user_id`、`context.thread_id`、`context.run_id`、`context.agent_runs`；**绝不能从模型参数里接收 `user_id` 当授权**。
- 工具结果要控制大小：长内容截断并标明 `truncated`，大结构化数据放 artifact 或文件，不要把整篇政策/整张表塞回模型。

### 4. Skill 的关键规范

- 文件：`<skill_dir>/SKILL.md`，目录下可放 `scripts/`、`references/` 等支持文件；
- frontmatter 必填：
  - `name`：hyphen-case，`^[a-z0-9-]+$`，≤64 字符，不能首尾 `-` 或连续 `--`；
  - `description`：非空，≤1024 字符，**不能包含 `<` 或 `>`**；
- 可选字段：`allowed-tools`、`argument-hint`、`required-secrets`、`secrets-autonomous`、`license`、`metadata`、`compatibility`、`version`、`author`；未知字段会校验失败；
- **`allowed-tools` 只是兼容元数据，不限制工具调用**；真正的工具权限由 Agent 配置、授权/guardrail 决定；
- Skill 位置：
  - 公共：仓库 `skills/public/<name>/SKILL.md`；
  - 用户自定义：`{DEER_FLOW_HOME}/users/<user_id>/skills/custom/<name>/SKILL.md`（本机 `DEER_FLOW_HOME` 默认 `backend/.deer-flow`）；
  - 容器内：`/mnt/skills/public/...` 或 `/mnt/skills/custom/...`；
- 生效方式：
  - 模型自由发现：系统 prompt 的 `<skill_index>` 只列名字 → 模型调 `describe_skill(name)` 获取描述 → `read_file` 读取完整 `SKILL.md`；
  - 用户显式 `/skill-name 问题`：`SkillActivationMiddleware` 直接把完整 `SKILL.md` 注入为 `<slash_skill_activation>` 上下文；
- 修改 `SKILL.md` 后需要刷新缓存：Capability Center 的 Reload skills，或调用 `POST /api/skills/reload`。

### 5. 两个业务工具的设计结论

- **`pv_stats_query`（经营问数）**
  - 入参严格校验：`start_month`/`end_month`（`YYYYMM`）、跨度 ≤24 个月、`province_list` ≤20、`display_province` 0/1、`page_size` 1–200；
  - 工具内部调用经营问数接口并自动翻页（上限 2000 行）；校验 `errCode == 0`；
  - 字符串数值统一解析为数字，合计由工具计算并标 `computed_by="tool"`；
  - 返回 `source="pv_stats_api"`、查询口径、`fetched_at`；失败返回 `{"ok": false, "error": ...}`，不返回 token/上游原文；
- **`policy_fetch_recent`（政策爬虫）**
  - 政策接口**只有更新时间分页，没有关键词参数**；
  - 工具限制日期范围 ≤90 天、`max_pages` ≤5、`page_size` ≤100，`keyword` 只在已拉取页内本地过滤；
  - 只返回标题/摘要/来源/地区/日期/链接/正文节选（≤1200 字），避免整篇长文进入上下文；
  - 生产问答不能只靠这个工具：应先 **增量同步 → 切块入库 → knowledge provider 检索**（见 006/007/008）。

### 6. 这份样例的产出

1. `deerflow_extension_pv_business` 扩展包：注册两个 `ModelTool`；
2. `SKILL.md`：`pv-business-qa`，指导模型在政策问题与经营数据问题之间路由、澄清、引用来源、禁止编造；
3. `pyproject.toml` + `plugins:` 配置 + 安装/验证命令；
4. 实测过的输出（工具注册名、mock 调用结果、Skill 校验结果）。

---

## 1. Tools 基础：模型是怎么“用上”工具的

### 1.1 一次工具调用的心智模型

```text
用户：“浙江 2026 年 6 月并网多少套？”
  → 模型看到 tools schema（名字/描述/JSON Schema）
  → 模型返回 AIMessage(tool_calls=[{name: "ext_..._pv_stats_query", args: {start_month: "202606", end_month: "202606", province_list: ["浙江"]}}])
  → LangGraph ToolNode 执行对应工具（wrap_tool_call middleware 链）
  → 工具 handler 调经营问数接口，返回 JSON 内容
  → 作为 ToolMessage 写回 state
  → 模型基于 ToolMessage 生成最终回答
```

关键点：

- 模型**不会直接调用 Python 函数**，只会输出符合工具 schema 的 `tool_calls`；
- 工具 `description` 决定了模型何时愿意调用它，`input_schema` 决定了模型能传什么参数；
- 工具执行结果 `ToolMessage` 会再次进入模型上下文，因此要控制大小、脱敏、结构化；
- 工具里的数值/规则计算由代码保证，LLM 只负责参数提取与解释。

### 1.2 DeerFlow 工具装配链路

核心文件：[`backend/packages/harness/deerflow/tools/tools.py`](../backend/packages/harness/deerflow/tools/tools.py) 的 `get_available_tools()`（约 163 行）。

装配顺序（简化）：

```text
get_available_tools(...)
  ├─ _select_tool_configs(config, groups, include_conversation_reader)
  │    → 读取 config.yaml 的 tools[]；按 group 过滤
  ├─ resolve_variable(cfg.use, BaseTool)  // 配置工具
  ├─ BUILTIN_TOOLS + 条件内置工具
  │    → file/bash/todo/ask_clarification/task/tool_search/...（按配置/模式启用）
  ├─ get_cached_mcp_tools() + 个人 MCP 工具
  ├─ ACP 工具
  ├─ build_plugin_tools(extensions, groups=groups)  // 插件 ModelTool
  ├─ 按 name 去重（config > builtin > MCP > ACP > plugin）
  └─ 返回 raw_tools
```

然后在 [`lead_agent/agent.py`](../backend/packages/harness/deerflow/agents/lead_agent/agent.py) 中继续：

```text
raw_tools
  → apply_tool_authorization(...)       // 工具授权/策略过滤
  → assemble_deferred_tools(...)        // tool_search / deferred MCP schema
  → final_tools
  → create_agent(model=chat_model, tools=final_tools, ...)
```

注意：

- `agent_config.tool_groups` 为 `None` 时不过滤；如果设置了工具组，插件工具默认属于 `group="extensions"`，需要在允许的组里包含 `"extensions"`，否则模型看不到；
- 工具名冲突时后加入的会被丢弃，所以插件工具使用 `ext_...` 命名空间前缀；
- 工具装配完成后还有授权层：插件工具同样经过 `apply_tool_authorization` 和 `GuardrailMiddleware`。

### 1.3 `ToolRuntime` / `ToolContext`：工具从哪里拿上下文

普通 LangChain 工具可以接收 `runtime: ToolRuntime`，从 `runtime.context` 读取：

- `thread_id`、`run_id`
- `app_config`、扩展快照
- `user_id`（由 `resolve_runtime_user_id` 解析）
- 知识 scope（`__knowledge_scope_execution`）等

插件 `ModelTool` 的 handler 签名是 `async def handler(payload, context: ToolContext)`，host 在 `_build_tool` 中帮你构造 `ToolContext`：

```python
ToolContext(
    principal=ExtensionPrincipal(resolve_runtime_user_id(runtime)),
    settings=MappingProxyType(settings),
    thread_id=context.get("thread_id"),
    run_id=context.get("run_id"),
    agent_runs=...,
)
```

所以：

- 需要用户身份时用 `context.principal.user_id`，不要从模型参数里取；
- 需要确认插件是否启用时由 host 检查，handler 也可读 `context.settings["enabled"]`；
- 需要发起/控制 Agent run 时可用 `context.agent_runs`（需扩展 API 0.2.7+）。

---

## 2. 接入工具的方式对比

### 2.1 方式 A：config.yaml 配置工具

```yaml
tools:
  - name: my_tool
    group: my-group
    use: my_package.tools:my_tool
```

`get_available_tools` 用 `resolve_variable(cfg.use, BaseTool)` 导入对象，要求它是 LangChain `BaseTool`（如 `StructuredTool`）。

适用：

- DeerFlow 内置/community 工具（如 `web_search`、`knowledge_search`）；
- 运维方自己安装到 Gateway 环境的受信任 Python 包。

不推荐给业务扩展直接污染 core；新业务能力优先做成独立扩展。

### 2.2 方式 B：插件 `ModelTool`（本文采用）

在独立扩展包的 `install(registry, config)` 中：

```python
registry.plugin(PluginContribution(
    namespace="community.pv-business",
    title="光伏业务工具",
    enabled=True,
    tools=(
        ModelTool(
            name="pv_stats_query",
            description="...",
            input_schema={...},
            handler=pv_stats_query,
        ),
    ),
))
```

工具自动进入 `get_available_tools` 的插件工具分支，并经过普通工具组过滤、授权与 middleware 链。

优点：

- 符合 DeerFlow 扩展架构（独立仓库、不 import `deerflow.*`/`app.*`）；
- host 自动做 schema 校验、输入/输出大小/超时限制、错误脱敏、工具名命名空间化；
- 可以同时贡献 backend action / 页面（这里只需要 tools）。

### 2.3 方式 C：MCP Server

在 `extensions_config.json` 中配置 `mcpServers`，由 MCP 客户端连接外部 server 并把远程工具转换为本地工具。适合已有 MCP 服务；和 Skill 类似，MCP 工具也可以被 `tool_search` 延迟发现。MCP 细节留到第 4–5 天的 MCP 专题。

---

## 3. Plugin `ModelTool` 实现细节与限制

### 3.1 注册期校验（`registry.plugin`）

[`backend/packages/harness/deerflow/extensions/registry.py`](../backend/packages/harness/deerflow/extensions/registry.py) 中 `plugin()` 校验：

- 必须是 `PluginContribution` 且 `api_version == 1`；
- 必须有 frontend、backend action 或 tools 至少一个；
- 每个 `ModelTool`：
  - `name` 匹配 `^[a-z][a-z0-9_]{0,63}$`，同插件内唯一；
  - `description` 非空；
  - `handler` 必须 `inspect.iscoroutinefunction`（`async def`）；
  - `input_schema` 必须通过 `validate_schema(..., tool=True)`：
    - 必须是 object schema；
    - 不允许 `$ref`/`$dynamicRef`/`$recursiveRef`；
    - 不允许 `properties` 里出现 `runtime`/`config`；
    - 通过 Draft 2020-12 校验；
  - `response_format` 只能是 `content` 或 `content_and_artifact`；
- 插件 namespace 全局唯一（同一 host 内不能重复）。

### 3.2 执行期行为（`_build_tool`）

[`backend/packages/harness/deerflow/extensions/plugin_tools.py`](../backend/packages/harness/deerflow/extensions/plugin_tools.py)：

1. 解析 `plugin_settings`，如果 `enabled` 不是 `True` → `ToolException("Plugin disabled by administrator.")`；
2. 校验 payload 大小 ≤ 256 KiB 且符合 JSON Schema；
3. 从 `runtime.context` 取 `AGENT_RUNS_CONTEXT_KEY`，构造 `ToolContext`；
4. `asyncio.timeout(30)` 包裹 handler；
5. 输出序列化为 JSON，必须能 `allow_nan=False`，大小 ≤ 64 KiB；
6. 异常处理：
   - `ToolException` 原样抛出；
   - 其他异常只记日志 `type(exc).__name__`，向模型抛 `ToolException("Plugin tool unavailable or input rejected.")`，避免泄漏内部细节；
7. 工具名 = `plugin_tool_name(namespace, name)`；
8. 工具被 `tag_plugin_tool` 打上 provenance（来源/授权/审计可见）。

### 3.3 常用数据结构

```python
from deerflow_extension_api import (
    ModelTool,
    PluginContribution,
    PluginToolResult,
    extension,
)

# 普通 JSON 返回
ModelTool(
    name="pv_stats_query",
    description="...",
    input_schema={"type": "object", "properties": {...}, "required": [...]},
    handler=async_handler,
    group="extensions",  # 默认值
)

# 需要给前端/后续预算提供结构化 artifact 时
ModelTool(
    name="...",
    description="...",
    input_schema={...},
    handler=async_handler,
    response_format="content_and_artifact",
)
# handler 返回 PluginToolResult(content="...", artifact={"rows": [...]})
```

---

## 4. 产出 1：经营问数工具 `pv_stats_query` 设计

### 4.1 接口事实（来自 006 笔记）

请求字段：

- 公共：`returnTotalNum`、`pageNum`（必填）、`pageSize`（必填）；
- 业务：`startMonth`、`endMonth`（`YYYYMM`）、`provinceList`、`displayProvince`（0/1）。

返回字段：

- 外层：`errCode`、`errMsg`、`requestId`、`data`；
- `data`：`pageNum`、`pageSize`、`totalNum`、`rows[]`；
- 行字段：`monthId`、`provinceCode`、`provinceName`、`deliveryCnt`、`deliveryCapacity`、`installCnt`、`installCapacity`、`powerCnt`、`powerCapacity`（数值在接口中是字符串）。

### 4.2 工具策略（为什么这样设计）

1. **严格输入校验**：
   - `start_month`/`end_month` 必填，格式 `YYYYMM`，`end >= start`，跨度 ≤24 个月；
   - `province_list` 最多 20 个非空字符串；
   - `display_province` 只能 0/1；
   - `page_size` 1–200；
   - 校验失败返回 `{ok: false, error: "invalid_input", message: ...}`，不要把参数错误变成上游请求。
2. **分页与上限**：
   - 自动翻页直到 `totalNum` 或空页，最多 20 页、2000 行；
   - 超出时返回 `truncated: true`，提示用户缩小范围。
3. **数值处理**：
   - 把字符串数值解析为 `int`/`float`；
   - 合计由工具计算：`totals` 字段 + `computed_by: "tool"`，模型不得自己算。
4. **错误语义**：
   - HTTP 错误、`errCode != 0`、未配置 URL 分别返回不同 `error` 码；
   - 不把 token、内部 URL、上游原始错误信息返回给模型。
5. **审计/口径**：
   - 返回 `source: "pv_stats_api"`、查询口径、`fetched_at`；
   - 认证 token 只从环境变量 `PV_STATS_API_TOKEN` 读取，绝不进 prompt/参数。

### 4.3 输入 Schema

```json
{
  "type": "object",
  "properties": {
    "start_month": {"type": "string", "pattern": "^[0-9]{6}$"},
    "end_month": {"type": "string", "pattern": "^[0-9]{6}$"},
    "province_list": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
    "display_province": {"type": "integer", "enum": [0, 1]},
    "page_size": {"type": "integer", "minimum": 1, "maximum": 200}
  },
  "required": ["start_month", "end_month"],
  "additionalProperties": false
}
```

### 4.4 Handler 关键逻辑（完整代码见第 6 节）

```python
async def pv_stats_query(payload, context):
    if not stats_url:
        return {"ok": False, "error": "not_configured", "message": "stats_url is not configured"}
    try:
        start_year, start_month = _validate_month(payload.get("start_month"), "start_month")
        end_year, end_month = _validate_month(payload.get("end_month"), "end_month")
        start_idx = _month_index(start_year, start_month)
        end_idx = _month_index(end_year, end_month)
        if end_idx < start_idx:
            raise ValueError("end_month must be >= start_month")
        if end_idx - start_idx + 1 > 24:
            raise ValueError("month range must be <= 24 months")
        provinces = payload.get("province_list") or []
        if not isinstance(provinces, list) or any(not isinstance(p, str) or not p.strip() for p in provinces) or len(provinces) > 20:
            raise ValueError("province_list must be a list of at most 20 non-empty strings")
        display_province = payload.get("display_province", 0)
        if display_province not in (0, 1):
            raise ValueError("display_province must be 0 or 1")
        page_size = payload.get("page_size", 100)
        if not isinstance(page_size, int) or isinstance(page_size, bool) or not (1 <= page_size <= 200):
            raise ValueError("page_size must be an integer in [1, 200]")
    except ValueError as exc:
        return {"ok": False, "error": "invalid_input", "message": str(exc)}

    query = {
        "returnTotalNum": True, "pageNum": 1, "pageSize": page_size,
        "startMonth": payload["start_month"], "endMonth": payload["end_month"],
        "displayProvince": display_province,
    }
    if provinces:
        query["provinceList"] = [p.strip() for p in provinces]

    rows, total_num = [], 0
    try:
        for page in range(1, 21):
            query["pageNum"] = page
            data = await _post_json(stats_url, query, token=stats_token, timeout=timeout)
            page_rows = data.get("rows") or []
            total_num = int(data.get("totalNum") or total_num or 0)
            rows.extend(page_rows)
            if not page_rows or len(rows) >= total_num or len(rows) >= 2000:
                break
    except UpstreamError as exc:
        return {"ok": False, "error": "upstream_error", "message": str(exc)}
    ...
```

返回示例（mock 实测）：

```json
{
  "ok": true,
  "source": "pv_stats_api",
  "query": {"start_month": "202606", "end_month": "202606", "province_list": ["浙江"], "display_province": 0},
  "total_rows": 1,
  "returned_rows": 1,
  "truncated": false,
  "rows": [{"monthId": "202606", "provinceName": "浙江", "deliveryCnt": 10, "deliveryCapacity": 1.5, "installCnt": 8, "installCapacity": 1.2, "powerCnt": 6, "powerCapacity": 1.0}],
  "totals": {"deliveryCnt": 10, "deliveryCapacity": 1.5, "installCnt": 8, "installCapacity": 1.2, "powerCnt": 6, "powerCapacity": 1.0},
  "computed_by": "tool",
  "fetched_at": "2026-..."
}
```

---

## 5. 产出 2：政策工具 `policy_fetch_recent` 设计

### 5.1 接口事实

政策爬虫接口：

- 请求只有 `returnTotalNum`、`pageNum`、`pageSize`、`updateTimeStart`、`updateTimeEnd`；
- **没有关键词参数**；
- 返回 `data.rows[]`，字段：`id`、`url`、`title`、`content`、`abstract`、`issuing_department`、`publishing_agency`、`source`、`region`、`document_number`、`category`、`draft_date`、`publish_date`、`file_name`、`oss_path`、`images`（JSON 数组字符串）；
- 外层 `errCode`/`errMsg`/`requestId`。

### 5.2 工具策略（为什么不是“直接搜索”）

1. **接口没有 keyword**：不能让模型以为工具是全文搜索；`keyword` 只能是已拉取页内的本地过滤；工具返回 `note` 明确说明这一点。
2. **限制日期窗口和页数**：`update_time_start`/`update_time_end` 必填，跨度 ≤90 天；`max_pages` ≤5、`page_size` ≤100，防止一次拉取过量。
3. **控制返回体积**：只返回元数据 + `abstract` + `content_excerpt`（前 1200 字），不返回完整 `content`；每页最多返回 50 条。
4. **生产演进**：正式政策问答应走 `006/007/008` 的路线：
   - 后台 Service/定时任务按 `id` 增量同步政策；
   - 切块并保留 `title/region/publish_date/document_number/url`；
   - 接入 RAGFlow/LightRAG/百炼 `RetrievalProvider` 或自建索引；
   - 模型用 `knowledge_search` 检索政策库并输出 citation，而不是在对话中临时翻页。

### 5.3 输入 Schema

```json
{
  "type": "object",
  "properties": {
    "update_time_start": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
    "update_time_end": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
    "keyword": {"type": "string", "maxLength": 100},
    "page_size": {"type": "integer", "minimum": 1, "maximum": 100},
    "max_pages": {"type": "integer", "minimum": 1, "maximum": 5}
  },
  "required": ["update_time_start", "update_time_end"],
  "additionalProperties": false
}
```

### 5.4 处理逻辑

- 校验日期格式与跨度；
- 逐页请求 `updateTimeStart`/`updateTimeEnd`；
- `keyword` 非空时对 `title + abstract + content` 做 `casefold()` 过滤；
- 输出结构：

```json
{
  "ok": true,
  "source": "policy_api",
  "query": {"update_time_start": "2026-10-01", "update_time_end": "2026-10-31", "keyword": "浙江", "page_size": 50, "max_pages": 2},
  "total_rows": 1,
  "fetched_rows": 1,
  "returned_rows": 1,
  "truncated": false,
  "note": "政策接口没有关键词检索参数，keyword 只在已拉取的页内本地过滤；生产问答请先增量同步入知识库。",
  "rows": [{"id": 1, "title": "光伏补贴政策", "url": "https://example.com/p", "source": "...", "region": "浙江", "publish_date": "2026-10-19", "abstract": "浙江补贴", "content_excerpt": "正文"}],
  "fetched_at": "2026-..."
}
```

---

## 6. 产出 3：扩展包完整代码、配置与安装

### 6.1 目录结构（独立仓库/独立目录，不放进 DeerFlow core）

```text
deerflow-extension-pv-business/
├── pyproject.toml
├── README.md
└── deerflow_extension_pv_business/
    └── __init__.py
```

### 6.2 `pyproject.toml`

```toml
[project]
name = "deerflow-extension-pv-business"
version = "0.1.0"
description = "Read-only PV statistics and policy tools for DeerFlow"
requires-python = ">=3.12"
dependencies = [
    "deerflow-extension-api>=0.2.7,<0.3",
    "httpx>=0.28,<1",
]

[project.entry-points."deerflow.extensions"]
pv-business = "deerflow_extension_pv_business:install"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["deerflow_extension_pv_business"]
```

### 6.3 `deerflow_extension_pv_business/__init__.py` 完整代码

> 说明：代码只依赖 `deerflow_extension_api`、`httpx` 和标准库，不 import `deerflow.*`/`app.*`。接口 URL 与 token 由部署配置/环境变量提供，不进模型上下文。

```python
"""PV business tools extension: pv_stats_query + policy_fetch_recent."""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

import httpx
from deerflow_extension_api import ModelTool, PluginContribution, extension

_STATS_TOKEN_ENV = "PV_STATS_API_TOKEN"
_POLICY_TOKEN_ENV = "PV_POLICY_API_TOKEN"
_MONTH_RE = re.compile(r"^\d{6}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMERIC_FIELDS = (
    "deliveryCnt",
    "deliveryCapacity",
    "installCnt",
    "installCapacity",
    "powerCnt",
    "powerCapacity",
)
_MAX_STATS_ROWS = 2000


class UpstreamError(RuntimeError):
    """Expected upstream failure; message is safe to return to the model."""


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message}


def _validate_month(value: object, field: str) -> tuple[int, int]:
    if not isinstance(value, str) or not _MONTH_RE.match(value):
        raise ValueError(f"{field} must be YYYYMM")
    year, month = int(value[:4]), int(value[4:])
    if not 1 <= month <= 12:
        raise ValueError(f"{field} month must be 01-12")
    return year, month


def _month_index(year: int, month: int) -> int:
    return year * 12 + month


def _to_number(value: object) -> object:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return value
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return value


async def _post_json(
    url: str,
    payload: dict[str, Any],
    *,
    token: str | None,
    timeout: float,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            body = response.json()
    except httpx.HTTPError as exc:
        raise UpstreamError("upstream request failed") from exc
    if not isinstance(body, dict) or body.get("errCode") != 0:
        raise UpstreamError("upstream returned an error")
    data = body.get("data")
    return data if isinstance(data, dict) else {}


@extension(api="0.2.7", name="pv-business")
def install(registry, config: Mapping[str, Any]) -> None:
    enabled = config.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("config.enabled must be boolean")

    stats_url = config.get("stats_url") or os.environ.get("PV_STATS_API_URL")
    policy_url = config.get("policy_url") or os.environ.get("PV_POLICY_API_URL")
    timeout = float(config.get("timeout_seconds", 20))
    stats_token = os.environ.get(_STATS_TOKEN_ENV)
    policy_token = os.environ.get(_POLICY_TOKEN_ENV)

    async def pv_stats_query(payload: Mapping[str, Any], context) -> dict[str, Any]:
        if not stats_url:
            return _error("not_configured", "stats_url is not configured")
        try:
            start_year, start_month = _validate_month(payload.get("start_month"), "start_month")
            end_year, end_month = _validate_month(payload.get("end_month"), "end_month")
            start_idx = _month_index(start_year, start_month)
            end_idx = _month_index(end_year, end_month)
            if end_idx < start_idx:
                raise ValueError("end_month must be >= start_month")
            if end_idx - start_idx + 1 > 24:
                raise ValueError("month range must be <= 24 months")
            provinces = payload.get("province_list") or []
            if (
                not isinstance(provinces, list)
                or any(not isinstance(p, str) or not p.strip() for p in provinces)
                or len(provinces) > 20
            ):
                raise ValueError("province_list must be a list of at most 20 non-empty strings")
            display_province = payload.get("display_province", 0)
            if display_province not in (0, 1):
                raise ValueError("display_province must be 0 or 1")
            page_size = payload.get("page_size", 100)
            if (
                not isinstance(page_size, int)
                or isinstance(page_size, bool)
                or not 1 <= page_size <= 200
            ):
                raise ValueError("page_size must be an integer in [1, 200]")
        except ValueError as exc:
            return _error("invalid_input", str(exc))

        query = {
            "returnTotalNum": True,
            "pageNum": 1,
            "pageSize": page_size,
            "startMonth": payload["start_month"],
            "endMonth": payload["end_month"],
            "displayProvince": display_province,
        }
        if provinces:
            query["provinceList"] = [p.strip() for p in provinces]

        rows: list[dict[str, Any]] = []
        total_num = 0
        try:
            for page in range(1, 21):
                query["pageNum"] = page
                data = await _post_json(stats_url, query, token=stats_token, timeout=timeout)
                page_rows = data.get("rows") or []
                total_num = int(data.get("totalNum") or total_num or 0)
                rows.extend(page_rows)
                if not page_rows or len(rows) >= total_num or len(rows) >= _MAX_STATS_ROWS:
                    break
        except UpstreamError as exc:
            return _error("upstream_error", str(exc))

        truncated = len(rows) > _MAX_STATS_ROWS
        rows = rows[:_MAX_STATS_ROWS]
        normalized: list[dict[str, Any]] = []
        totals: dict[str, int | float] = {field: 0 for field in _NUMERIC_FIELDS}
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = {**row}
            for field in _NUMERIC_FIELDS:
                if field in item:
                    value = _to_number(item[field])
                    item[field] = value
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        totals[field] += value
            normalized.append(item)

        return {
            "ok": True,
            "source": "pv_stats_api",
            "query": {
                "start_month": payload["start_month"],
                "end_month": payload["end_month"],
                "province_list": [p.strip() for p in provinces],
                "display_province": display_province,
            },
            "total_rows": total_num,
            "returned_rows": len(normalized),
            "truncated": truncated,
            "rows": normalized,
            "totals": totals,
            "computed_by": "tool",
            "fetched_at": datetime.now(UTC).isoformat(),
        }

    async def policy_fetch_recent(payload: Mapping[str, Any], context) -> dict[str, Any]:
        if not policy_url:
            return _error("not_configured", "policy_url is not configured")
        try:
            start_text = payload.get("update_time_start")
            end_text = payload.get("update_time_end")
            if (
                not isinstance(start_text, str)
                or not _DATE_RE.match(start_text)
                or not isinstance(end_text, str)
                or not _DATE_RE.match(end_text)
            ):
                raise ValueError("update_time_start/end must be YYYY-MM-DD")
            start_date, end_date = date.fromisoformat(start_text), date.fromisoformat(end_text)
            if end_date < start_date:
                raise ValueError("update_time_end must be >= update_time_start")
            if (end_date - start_date).days > 90:
                raise ValueError("date range must be <= 90 days")
            keyword = payload.get("keyword", "")
            if not isinstance(keyword, str) or len(keyword) > 100:
                raise ValueError("keyword must be a string of at most 100 chars")
            page_size = payload.get("page_size", 50)
            max_pages = payload.get("max_pages", 2)
            if (
                not isinstance(page_size, int)
                or isinstance(page_size, bool)
                or not 1 <= page_size <= 100
            ):
                raise ValueError("page_size must be an integer in [1, 100]")
            if (
                not isinstance(max_pages, int)
                or isinstance(max_pages, bool)
                or not 1 <= max_pages <= 5
            ):
                raise ValueError("max_pages must be an integer in [1, 5]")
        except ValueError as exc:
            return _error("invalid_input", str(exc))

        query = {
            "returnTotalNum": True,
            "pageNum": 1,
            "pageSize": page_size,
            "updateTimeStart": payload["update_time_start"],
            "updateTimeEnd": payload["update_time_end"],
        }
        rows: list[dict[str, Any]] = []
        total_num = 0
        try:
            for page in range(1, max_pages + 1):
                query["pageNum"] = page
                data = await _post_json(policy_url, query, token=policy_token, timeout=timeout)
                page_rows = data.get("rows") or []
                total_num = int(data.get("totalNum") or total_num or 0)
                rows.extend(page_rows)
                if not page_rows or len(rows) >= total_num:
                    break
        except UpstreamError as exc:
            return _error("upstream_error", str(exc))

        needle = keyword.strip().casefold()
        selected: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            haystack = "\n".join(str(row.get(key) or "") for key in ("title", "abstract", "content"))
            if needle and needle not in haystack.casefold():
                continue
            content = str(row.get("content") or "")
            selected.append(
                {
                    "id": row.get("id"),
                    "title": row.get("title"),
                    "url": row.get("url"),
                    "source": row.get("source"),
                    "region": row.get("region"),
                    "issuing_department": row.get("issuing_department"),
                    "document_number": row.get("document_number"),
                    "category": row.get("category"),
                    "publish_date": row.get("publish_date"),
                    "abstract": row.get("abstract"),
                    "content_excerpt": content[:1200],
                }
            )
            if len(selected) >= 50:
                break

        return {
            "ok": True,
            "source": "policy_api",
            "query": {
                "update_time_start": payload["update_time_start"],
                "update_time_end": payload["update_time_end"],
                "keyword": keyword,
                "page_size": page_size,
                "max_pages": max_pages,
            },
            "total_rows": total_num,
            "fetched_rows": len(rows),
            "returned_rows": len(selected),
            "truncated": len(selected) >= 50 or len(rows) < total_num,
            "note": "政策接口没有关键词检索参数，keyword 只在已拉取的页内本地过滤；生产问答请先增量同步入知识库。",
            "rows": selected,
            "fetched_at": datetime.now(UTC).isoformat(),
        }

    tools = (
        ModelTool(
            name="pv_stats_query",
            description=(
                "查询按月份/省份统计的光伏经营数据（发货、报装、并网套数与容量）。"
                "需要 start_month、end_month（YYYYMM）；数值全部来自经营问数接口。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "start_month": {"type": "string", "pattern": "^[0-9]{6}$"},
                    "end_month": {"type": "string", "pattern": "^[0-9]{6}$"},
                    "province_list": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 20,
                    },
                    "display_province": {"type": "integer", "enum": [0, 1]},
                    "page_size": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "required": ["start_month", "end_month"],
                "additionalProperties": False,
            },
            handler=pv_stats_query,
        ),
        ModelTool(
            name="policy_fetch_recent",
            description=(
                "按更新时间范围拉取光伏/电力政策列表，可按标题/摘要/正文在已拉取页内本地过滤。"
                "接口不支持关键词检索，结果需核对原文。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "update_time_start": {
                        "type": "string",
                        "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                    },
                    "update_time_end": {
                        "type": "string",
                        "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                    },
                    "keyword": {"type": "string", "maxLength": 100},
                    "page_size": {"type": "integer", "minimum": 1, "maximum": 100},
                    "max_pages": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["update_time_start", "update_time_end"],
                "additionalProperties": False,
            },
            handler=policy_fetch_recent,
        ),
    )

    contribution = PluginContribution(
        namespace="community.pv-business",
        title="光伏业务工具 / PV business tools",
        description="封装经营问数与政策爬虫接口的只读模型工具。",
        enabled=enabled,
        tools=tools,
    )
    if registry.plugin(contribution) is not True:
        raise RuntimeError("PV business tools require the full-stack plugin host contract")
```

### 6.4 安装与配置

1. 在独立目录创建包后，从 DeerFlow 仓库根安装：

   ```bash
   make extension-install SOURCE="D:/projects/deerflow-extension-pv-business"
   ```

   或按示例使用 `uv run deerflow extensions install ... --yes`；安装后需要**重启 Gateway**（扩展只在 Gateway 构造应用/启动时加载）。

2. `config.yaml` 的 `plugins:` 示例：

   ```yaml
   plugins:
     - name: pv-business
       package: deerflow-extension-pv-business
       use: deerflow_extension_pv_business:install
       enabled: true
       required: false
       config:
         enabled: true
         stats_url: http://your-metrics-service/api/pv/stats/query
         policy_url: http://your-policy-service/api/policy/list
         timeout_seconds: 20
   ```

3. `.env`/Gateway 环境变量（只在服务端读取，不进入 prompt）：

   ```text
   PV_STATS_API_TOKEN=...
   PV_POLICY_API_TOKEN=...
   ```

4. 如果 agent 配置了 `tool_groups`，确保包含 `extensions`（`ModelTool` 默认 group）；否则模型工具列表里不会出现这两个插件工具。

5. 本地验证（已实测）：

```text
插件注册后的工具名：
  ext_community_pv_busines_pv_stats_query_4be7ac53ad5d
  ext_community_pv_busines_policy_fetch_recent_1bf37c49ef7f
mock 调用：
  pv_stats_query -> ok=True, returned_rows=1, totals={...}
  policy_fetch_recent -> ok=True, returned_rows=1, title=光伏补贴政策
```

> 工具名由 `plugin_tool_name(namespace, name)` 生成：namespace 前 20 字符清洗 + `_` + name 前 25 字符 + `_` + `sha256(f"{namespace}:{name}")[:12]`。写 Skill 时如果不确定 hash，可让模型按工具描述识别，或在 UI/`/api/tools` 中确认实际工具名。

---

## 7. 产出 4：`pv-business-qa` Skill

### 7.1 完整 `SKILL.md`

放在 `deerflow-extension-pv-business/skills/pv-business-qa/SKILL.md` 或用户自定义目录：

```markdown
---
name: pv-business-qa
description: 解答光伏与电力交易政策问题，并查询经营数据（发货、报装、并网套数与容量）。当用户询问政策、补贴、备案、红区、电价，或查询某月/某省经营数据时使用。
version: 0.1.0
---

# 光伏业务问答

## 工作流程

1. 先判断问题类型：
   - 政策/补贴/备案/红区/电价 → 走「政策解答」流程；
   - 某月/某省的套数、容量、发货、报装、并网 → 走「经营问数」流程；
   - 两者混合时先拆成两个子问题分别处理。
2. 缺少关键信息时先向用户澄清，不要默认猜测：
   - 经营问数至少需要起止月份；用户未给省份时明确说明是“全部省份”还是请求补充；
   - 政策问题尽量确认地区（省/市）和时间范围。
3. 政策解答：
   - 优先使用知识库检索或规则/工具结果，不要只凭记忆回答；
   - 引用政策时给出来源标题、发文地区、发布日期和链接（如有）；
   - 未查到依据时回答：“当前政策库未覆盖该地区/问题，建议咨询当地主管部门或补充政策文档”，不要编造。
4. 经营问数：
   - 调用 `pv_stats_query` 工具，数值必须全部来自工具返回；
   - 不要自行计算或猜测数字；需要合计时使用工具返回的 `totals`，并标注“由工具计算”；
   - 输出表格并注明查询口径（起止月份、省份、是否显示省份）和数据来源“经营问数接口”；
   - 接口失败或无数据时明确说明，不要用 0 或估算值代替。
5. 回答中区分“接口返回值”“工具计算值”“知识库/政策原文”，不要混为一谈。
```

> 校验结果（用 `deerflow.skills.validation.validate_skill_frontmatter_text` 实测）：
> `True Skill is valid! pv-business-qa`。

### 7.2 为什么这样写 Skill

- **description 先写触发条件**：Skill 名字在 `<skill_index>` 中只给名字，模型调用 `describe_skill(name)` 时主要依据 description 判断是否匹配；
- **流程写成可执行步骤**：模型按步骤调用工具，而不是自由发挥；
- **把“禁止编造/必须引用”写进流程**：规则由 Skill 约束，但工具本身也要返回 `source`、`fetched_at` 等可验证信息；
- **不把 `allowed-tools` 当权限**：它是兼容元数据，DeerFlow 不据此限制工具；权限由 Agent/授权层决定；
- **没有在 Skill 中硬编码插件工具 hash 名**：Skill 里写 `pv_stats_query` 作为语义名称；实际模型看到的工具名是 `ext_community_pv_busines_pv_stats_query_4be7ac53ad5d`，模型可通过工具列表/描述匹配。若希望更严格，可在部署后查看实际工具名并在 Skill 中补充。

### 7.3 安装自定义 Skill

方式一（直接放磁盘，适合本地开发/复习）：

1. 查看本地 `DEER_FLOW_HOME`（默认 `backend/.deer-flow`）下的用户目录：
   ```powershell
   Get-ChildItem backend\.deer-flow\users
   ```
2. 假设你的用户 id 是 `<user_id>`，创建：
   ```text
   backend\.deer-flow\users\<user_id>\skills\custom\pv-business-qa\SKILL.md
   ```
3. 调用刷新（管理员 session 或 UI Capability Center 的 Reload skills）：
   ```http
   POST /api/skills/reload
   ```
   或重启 Gateway。

方式二（Capability Center）：

- 将 `pv-business-qa/` 目录打包成 `.skill`（ZIP，根目录包含 `SKILL.md`），在 Capability Center → Skills 上传安装；
- 或使用已安装 Skill 的在线编辑功能修改 `SKILL.md`，保存后按提示刷新。

### 7.4 验证 Skill 行为

在聊天中可测试：

- `/pv-business-qa 浙江嘉兴现在还能装光伏吗？补贴多少？`  
  预期：先走政策/知识检索，给出处；无依据时说明未覆盖并建议咨询当地；
- `2026 年 6 月浙江发货、报装、并网套数分别是多少？`  
  预期：先确认月份/省份（如已给全则直接调 `pv_stats_query`），返回工具结果和口径；
- `2026 年 6 月江苏并网容量是多少？`  
  预期：只能给工具返回值；接口失败时不能编造数字。

---

## 8. 源码阅读地图与设计意图

### 8.1 关键文件

| 主题 | 文件 |
| --- | --- |
| 工具装配入口 | [`tools/tools.py`](../backend/packages/harness/deerflow/tools/tools.py) `get_available_tools` |
| 工具运行时类型 | [`tools/types.py`](../backend/packages/harness/deerflow/tools/types.py) `Runtime = ToolRuntime[dict[str, Any], ThreadState]` |
| 工具开发约束 | [`tools/AGENTS.md`](../backend/packages/harness/deerflow/tools/AGENTS.md) |
| 插件工具构建/限制 | [`extensions/plugin_tools.py`](../backend/packages/harness/deerflow/extensions/plugin_tools.py) |
| 插件注册校验 | [`extensions/registry.py`](../backend/packages/harness/deerflow/extensions/registry.py) `plugin()` |
| 扩展 API 数据结构 | [`extension-api/deerflow_extension_api/plugins.py`](../backend/packages/extension-api/deerflow_extension_api/plugins.py) `ModelTool`、`PluginContribution`、`ToolContext`、`PluginToolResult` |
| 插件工具示例 | [`examples/deerflow-extension-jev-classify`](../examples/deerflow-extension-jev-classify/deerflow_extension_jev_classify/__init__.py)、[`examples/deerflow-extension-bookmarks`](../examples/deerflow-extension-bookmarks/deerflow_extension_bookmarks/__init__.py) |
| Skill 元数据解析/校验 | [`skills/frontmatter.py`](../backend/packages/harness/deerflow/skills/frontmatter.py)、[`skills/validation.py`](../backend/packages/harness/deerflow/skills/validation.py)、[`skills/parser.py`](../backend/packages/harness/deerflow/skills/parser.py) |
| Skill 发现与索引 | [`skills/catalog.py`](../backend/packages/harness/deerflow/skills/catalog.py)、[`skills/describe.py`](../backend/packages/harness/deerflow/skills/describe.py) |
| Skill 激活中间件 | [`agents/middlewares/skill_activation_middleware.py`](../backend/packages/harness/deerflow/agents/middlewares/skill_activation_middleware.py) |
| Skill 存放/投影 | [`skills/AGENTS.md`](../backend/packages/harness/deerflow/skills/AGENTS.md)、[`config/paths.py`](../backend/packages/harness/deerflow/config/paths.py) |
| Skill 管理路由 | [`app/gateway/routers/skills.py`](../backend/app/gateway/routers/skills.py) |

### 8.2 设计意图速记

1. **工具是受控能力，不是 prompt 文本**：schema 校验、授权、guardrail、预算都在 host 侧；插件代码只是执行者。
2. **插件工具走普通工具装配/授权路径**：`build_plugin_tools` 产出的 `StructuredTool` 进入 `get_available_tools`，再经过 `apply_tool_authorization`/middleware，不会绕过安全链。
3. **Skill 是流程提示，不是权限**：`allowed-tools` 只是兼容元数据；Skill 不能授予工具、跳过审批或访问秘密；`required-secrets` 由调用方每次在 `context.secrets` 传入，服务端不保存。
4. **Skill 发现采用延迟加载**：system prompt 只放技能名，模型按需 `describe_skill`/`read_file`；显式 `/skill` 才直接注入全文，减少 token。
5. **工具结果要为模型和前端双通道设计**：普通 JSON 内容给模型；结构化表格/来源可用 `PluginToolResult` artifact 给前端，且受 64 KiB 上限。
6. **失败语义要明确**：工具返回结构化错误码（`invalid_input`/`not_configured`/`upstream_error`），Skill 要求模型不得把失败/无数据包装成 0 或估算值。

---

## 9. 常见坑与检查清单

1. **`ModelTool` handler 不是 async**：`registry.plugin` 校验会直接报错。
2. **input_schema 用了 `$ref` 或不是 object**：校验拒绝；必须 inline schema。
3. **工具没出现在模型工具列表**：
   - `PluginContribution.enabled` 为 False；
   - agent 设置了 `tool_groups` 但不包含 `extensions`；
   - 扩展安装后没重启 Gateway；
   - 工具名冲突被去重；
   - `plugins:` 配置未启用。
4. **输出超过 64 KiB / 输入超过 256 KiB**：抛 `ToolException`；要分页、截断或使用 artifact。
5. **handler 抛普通异常**：host 只返回通用错误，日志只记录类型名；需要业务级错误提示时返回 `{"ok": false, ...}`。
6. **把 token 放进工具参数或输出**：绝不允许；token 仅服务端环境变量读取。
7. **政策接口没有关键词参数**：不要以为 `policy_fetch_recent(keyword=...)` 是服务端搜索；只能本地过滤已拉取页，生产需要同步+索引。
8. **Skill 文件校验失败**：常见原因：`description` 含 `<`/`>`；`name` 大写/下划线/超过 64；frontmatter 多了未知字段；YAML 重复键或冒号未加引号。
9. **Skill 写了但模型看不到**：放错目录/未启用/缓存未刷新；自定义 skill 应在 `{DEER_FLOW_HOME}/users/{user_id}/skills/custom/<name>/SKILL.md`，并 Reload skills。
10. **`allowed-tools` 不生效**：这是预期行为；工具权限由 Agent 配置和授权层控制。
11. **Skill 里硬编码不存在的工具名**：插件工具是 `ext_<namespace>_...` 命名；需要确认实际工具名或让 model 通过描述匹配。
12. **政策长文整篇塞上下文**：必须只返回元数据+摘要+节选；全文通过 URL/附件或知识库检索获取。

---

## 10. 自测题（附简答）

1. **模型调用工具时，DeerFlow 的完整链路是什么？**  
   模型返回 `AIMessage.tool_calls` → LangGraph ToolNode + middleware `wrap_tool_call` 链 → 执行 `StructuredTool`（插件 `ModelTool` 由 `_build_tool` 包装）→ 返回 `ToolMessage` → 进入下一次模型调用。
2. **`get_available_tools` 会合并哪些来源？**  
   配置 `tools[]` 工具、内置工具、MCP 工具、ACP 工具、插件 `ModelTool`；按名字去重（config > builtin > MCP > ACP > plugin），再经过授权与 deferred 处理。
3. **插件 `ModelTool` 的输入/输出/时间限制？**  
   输入 ≤256 KiB，输出 ≤64 KiB，执行超时 30 秒；schema 必须是 inline object schema。
4. **`ToolContext` 提供什么？为什么不能在参数里放 user_id？**  
   提供 `principal.user_id`、`thread_id`、`run_id`、`agent_runs`、settings；参数来自模型，不可信，不能当授权身份。
5. **`allowed-tools` 会限制模型调用工具吗？**  
   不会；它只是兼容元数据，DeerFlow 不据此过滤/拒绝；权限在 Agent 配置和授权层。
6. **Skill 模型是怎么发现的？**  
   系统 prompt 的 `<skill_index>` 列出名字；模型调用 `describe_skill` 看描述，再 `read_file` 读 `SKILL.md`；用户 `/skill-name` 时 `SkillActivationMiddleware` 直接注入内容。
7. **自定义 Skill 放哪里？**  
   `{DEER_FLOW_HOME}/users/{user_id}/skills/custom/<name>/SKILL.md`；公共技能在仓库 `skills/public/<name>/SKILL.md`。
8. **`pv_stats_query` 为什么由工具算 `totals` 而不是让模型算？**  
   避免 LLM 算术错误；工具返回 `computed_by="tool"`，模型只引用数字。
9. **政策接口为什么不能直接做知识问答检索？**  
   它只有 `updateTimeStart/End` 分页，没有关键词/向量检索；需要增量同步、切块入库，再由知识 provider 检索。
10. **插件工具 handler 抛异常会怎样？**  
     `ToolException` 原样传递；其他异常只记录异常类型名并向模型返回通用错误，避免泄漏内部细节。
11. **为什么插件工具名不是 `pv_stats_query`？**  
    `build_plugin_tools` 使用 `plugin_tool_name(namespace, name)` 生成 `ext_<namespace>_<name>_<hash>`，避免与其它工具冲突。
12. **Skill 修改后为什么模型行为没变？**  
    可能没刷新 skill prompt cache（`POST /api/skills/reload` 或 Capability Center Reload skills），或正在运行的 run 仍使用旧快照。

---

## 11. 下一步

- 第 4–5 天：MCP + Subagents 概览与实验——把一份外部服务接成 MCP server，或让 `task` 并行派发两个子任务并观察事件/验收；
- 第 6–10 天：写 `deerflow-extension-bailian` search-only RetrievalProvider，把政策问答接到知识检索 + citation；
- 在此之前，可以先把本笔记的扩展包放到独立目录跑通 `make extension-install`，在页面里验证两个工具和 `/pv-business-qa` Skill。

---

## 补充（2026-12-28）：Tools 目录地图、装配细节与面试问答

> 这一节先回答一个常见困惑：**为什么在 `tools/builtins/` 找不到 `bash`、`ls`、`glob`、`grep`？** 然后系统补充 Tools 的分类、装配、配置、权限、deferred、常见排查和面试题。前文 1.2 节把 file/bash 归在 `BUILTIN_TOOLS` 下的表述不够精确，以本节为准。

### A. 先纠正：`bash` / `ls` / `glob` / `grep` 不在 `tools/builtins/`

`tools/builtins/` 里是**不依赖沙箱的运行时内置工具**；而 `bash`、`ls`、`glob`、`grep`、`read_file`、`write_file`、`str_replace` 是**沙箱工具**，定义在：

`backend/packages/harness/deerflow/sandbox/tools.py`

| 工具 | 定义位置（行号） | 底层 | 备注 |
| --- | --- | --- | --- |
| `bash` | `sandbox/tools.py:3150` | `ensure_sandbox_initialized` → `sandbox.execute_command` | local provider 会返回禁用错误；`local`/host-bash 不允许时还会在装配层被过滤 |
| `ls` | `sandbox/tools.py:3244` | `sandbox.list_dir` | |
| `glob` | `sandbox/tools.py:3318` | `sandbox.glob` | `max_results` 可从 config 读并取较小值 |
| `grep` | `sandbox/tools.py:3401` | `sandbox.grep` | 同上 |
| `read_file` | `sandbox/tools.py:3647` | `sandbox.read_file`（内部 `read_current_file_content` 共用） | 支持行/列范围、截断提示 |
| `write_file` | `sandbox/tools.py:3830` | `sandbox.write_file` | 支持 append；可选 per-response budget 提示 |
| `str_replace` | `sandbox/tools.py:4260` | 读→改→写 | 受 read-before-write 门禁约束 |

它们**不是** `BUILTIN_TOOLS`，而是通过在 `config.yaml` 的 `tools:` 里声明注册（`config.example.yaml:1474-1504`）：

```yaml
  - name: ls
    group: file:read
    use: deerflow.sandbox.tools:ls_tool
  - name: read_file
    group: file:read
    use: deerflow.sandbox.tools:read_file_tool
  - name: glob
    group: file:read
    use: deerflow.sandbox.tools:glob_tool
    max_results: 200
  - name: grep
    group: file:read
    use: deerflow.sandbox.tools:grep_tool
    max_results: 100
  - name: write_file
    group: file:write
    use: deerflow.sandbox.tools:write_file_tool
  - name: str_replace
    group: file:write
    use: deerflow.sandbox.tools:str_replace_tool
  - name: bash
    group: bash
    use: deerflow.sandbox.tools:bash_tool
```

`get_available_tools()` 用 `resolve_variable(cfg.use, BaseTool)` 反射加载它们；`_select_tool_configs` 在 `host_bash` 不允许时（如 `local` provider 默认）会跳过 `group == "bash"` 或 `use == deerflow.sandbox.tools:bash_tool` 的条目（`tools.py:58-66, 124, 139-141`）。此外 `bash_tool` 自身也会检查 `LocalSandbox`/`is_local_sandbox` 并返回 `LOCAL_HOST_BASH_DISABLED_MESSAGE`。

**为什么分开放：**
- 沙箱工具统一依赖 `ensure_sandbox_initialized(runtime)`（懒加载/复用/预热认领/授权闸门）；
- 需要虚拟路径映射、路径穿越检查、read-before-write、命令取消/超时、secrets 脱敏、输出截断等沙箱专属逻辑；
- 放在 `sandbox/` 包里与 `Sandbox`/`SandboxProvider`/租约机制同层，避免 `tools/` 反向依赖细节；
- `tools/builtins/` 的工具大多只依赖 LangChain runtime/state（如 `present_files` 写 state、`ask_clarification` 触发人机交互、`task` 派发子代理），不需要先拿沙箱。

### B. Tools 全目录/分类地图

| 类别 | 位置 | 例子 | 加载方式 |
| --- | --- | --- | --- |
| **沙箱工具**（config 工具） | `deerflow/sandbox/tools.py` | `ls`、`read_file`、`glob`、`grep`、`write_file`、`str_replace`、`bash` | `config.yaml` 的 `tools:` → `use: deerflow.sandbox.tools:*_tool` |
| **社区能力工具**（config 工具） | `deerflow/community/*/tools.py` | `web_search`、`web_fetch`、`web_capture`、`image_search`、`browser_*`、`knowledge_search`、`computer_*` | `config.yaml` 的 `tools:` → `use: deerflow.community.xxx.tools:*`；部分放在 `examples/` 或独立插件包 |
| **运行时内置工具**（始终加入） | `deerflow/tools/builtins/` + `tools/artifact_handoff.py` | `present_files`、`present_shared_artifact`、`ask_clarification`、`review_skill_package` | `BUILTIN_TOOLS`（`tools.py:36-41`） |
| **条件内置工具** | `deerflow/tools/builtins/`、`deerflow/tools/scheduled_tasks.py`、`deerflow/tools/skill_manage_tool.py` 等 | `task`、`batch_task`/`batch_status`/`cancel_batch`/`read_batch_result`、`view_image`（模型支持 vision 时）、`list_uploaded_files`（`include_upload_tool`）、`inspect_run_status`（始终追加）、`schedule_task`/`stop_scheduled_task`（host grant）、后台任务工具（MCP task runtime）、`skill_manage`（`skill_evolution.enabled`）、`computer_*`（交互式 lead 且开启）、`setup_agent`/`update_agent`（引导/自定义 agent）、`invoke_acp_agent`（配置了 `acp_agents`） | 按条件在 `get_available_tools` 或 lead agent 装配中追加 |
| **记忆工具** | `deerflow/agents/memory/tools.py` | `memory_search`、`memory_get`、`memory_add`、`memory_update`、`memory_delete` | 由 memory 能力装配 |
| **知识库工具** | `deerflow/knowledge/tools.py`、community knowledge providers | `knowledge_search` 等 | `knowledge_base.enabled` 为真且配置了对应 tool 条目 |
| **MCP 工具** | `extensions_config.json` 的 `mcpServers`（及个人 MCP） | `<server>_<tool>` | 启动时缓存 `get_cached_mcp_tools()`；可配合 `tool_search.enabled` deferred |
| **ACP 工具** | `deerflow/tools/builtins/invoke_acp_agent_tool.py` | `invoke_acp_agent` | 配置 `acp_agents` 时动态构建 |
| **插件 `ModelTool`** | 扩展包 `PluginContribution(tools=(ModelTool(...),))` | `ext_<namespace>_<name>_<hash>` | `build_plugin_tools(extensions, groups=groups)`；受 `plugins:` 与 `extensions` 工具组约束 |

注意：`deerflow/tools/*.py` 下还有 `artifact_registry.py`（`tool_artifacts` 短句柄）、`artifact_handoff.py`（跨会话交接）、`sync.py`（同步/异步包装）、`types.py`（`Runtime = ToolRuntime[...]`）、`resource_placeholder.py`、`tool_provenance.py` 等基础设施，不是工具本身。

### C. `get_available_tools()` 装配细节（`tools/tools.py:163-436`）

```text
get_available_tools(groups=None, include_mcp=True, model_name=..., subagent_enabled=False, ...)
  ① 选模型配置（未指定 model_name 用 config.models[0]），计算 write_file 的 per-response budget 提示
     （按 model effective max_tokens * 3 * 0.7 估算；模型缺失/非有限/过大就不加）
  ② 对 config.tools 逐项 _select_tool_configs 过滤：
       - groups 过滤（agent/请求只允许某些工具组）
       - 排除由 host grant 提供的工具路径 _HOST_GRANTED_TOOL_USES
       - 未开启 include_conversation_reader 时排除 read_conversation
       - knowledge_base.enabled 为 false 时排除 group == "knowledge"
       - host_bash 不允许时排除 group == "bash" / use == sandbox.tools:bash_tool
     → resolve_variable(cfg.use, BaseTool)
     → 检查 cfg.name 与 tool.name：不一致只告警，绑定用 tool.name
     → _ensure_sync_invocable_tool：async-only 工具补同步 wrapper
     → write_file 附加 budget 提示（克隆工具避免污染全局单例）
  ③ builtin_tools = BUILTIN_TOOLS.copy()
     + schedule_task/stop_scheduled_task（host grant）
     + list_background_tasks/cancel_background_task（MCP task runtime 可用）
     + list_uploaded_files（include_upload_tool）
     + skill_manage_tool（skill_evolution.enabled）
     + task / batch_*（subagent_enabled 且能力可用）
     + inspect_run_status（始终追加）
     + view_image（注意：这里是在 model supports_vision 时追加；builtin 目录里还有它）
     + computer_*（include_computer_tools）
  ④ MCP：get_cached_mcp_tools() + 个人/浏览器 MCP；按 mcp_plugins 过滤
  ⑤ ACP：配置了 acp_agents 时构建 invoke_acp_agent
  ⑥ plugin_tools = build_plugin_tools(extensions, groups=groups)
  ⑦ 按工具名去重：config-loaded > builtin > MCP > ACP > plugin（重名告警并跳过）
  ⑧ lead agent 层继续处理（lead_agent/agent.py）：
     raw_tools + [setup_agent] → apply_tool_authorization（RBAC 可用工具过滤）
     → assemble_deferred_tools(enabled=tool_search.enabled) → 绑定 tool_search/DeferredToolFilterMiddleware
```

补充说明：
- **`BUILTIN_TOOLS` 的真实内容**（`tools.py:36-41`）：`present_files`、`present_shared_artifact`、`ask_clarification`、`review_skill_package`；其余大多按条件追加，`inspect_run_status` 也是始终追加，但不是放在 `BUILTIN_TOOLS` 常量里，而是后面 `builtin_tools.append(build_inspect_run_status_tool(...))`。
- **`tools/builtins/__init__.py`** 只是导出各工具对象，不代表全部“始终启用”；是否加入看装配条件。
- **`max_results` 这类配置字段**（`ToolConfig` 设置 `extra="allow"`，`config/tool_config.py:11-20`）：不会通用地传给所有工具；沙箱 `glob`/`grep` 自己通过 `get_app_config().get_tool_config(name).model_extra` 读取 `max_results`，并取 `min(调用参数, 配置值)`（`sandbox/tools.py:664-689`）。其他工具/插件不一定消费这些 extra 字段，写配置前要看对应工具源码。
- **插件工具**（`extensions/plugin_tools.py`）有独立限制：`input_schema` 必须是 inline object schema、输入 ≤256 KiB、输出 ≤64 KiB、执行超时 30s；工具名 `plugin_tool_name(namespace, name)` 带 12 位哈希。

### D. 配置与权限：一个工具从“配置”到“模型可见”要过哪些门

1. **`config.yaml` 的 `tools:` 与 `tool_groups`**：只有配置了且在选中 group 内的 config 工具才会加载；知识库工具组还需要 `knowledge_base.enabled: true`。内置工具（`BUILTIN_TOOLS`/条件 builtin）不要求配置条目（但如果 Agent/角色限制工具组或 allowlist 仍会被裁剪）。
2. **Agent 自己的工具范围**：自定义 Agent 配置的 `tools` / `disallowed_tools`、subagent 默认禁用 `task`/`ask_clarification`/`present_files` 等（`subagents/builtins/*`、`persistence/managed_subagents/base.py`）；`groups` 过滤也会裁剪。
3. **授权（Layer 1 `apply_tool_authorization`）**：`authorization.enabled: true` 时按 Principal 和 RBAC 策略过滤可用工具；`deerflow/authz/tool_filter.py`。
4. **Guardrail**：`guardrails` 提供 `allowed_tools`/`denied_tools` 策略（在工具执行前再做一次准入检查）；`deerflow/guardrails/typesafe.py`。
5. **工具审批（ToolApprovalMiddleware）**：按 `tool_approval_mode` / 策略请求人工批准或自动决定（`deerflow/approvals/`）。
6. **工具自身校验**：沙箱工具还需通过 `sandbox:execute`（如 `bash`/`read_file` 等）和参数/路径校验；插件工具做 schema 校验；MCP 工具受 `tool_search` deferred 控制是否暴露完整 schema。
7. **Deferred / `tool_search.enabled: true`**：MCP 工具（以及配置的 deferred 集合）初始只在系统提示的 `<available-deferred-tools>` 中列名字，模型调用 `tool_search`（`deferred_tools.py:build_tool_search_tool`）后才把完整 schema 提升到本次运行可调用工具中；`keywords:`/`select:` 是明确检索语法，routing keywords 只是提示。`skills.deferred_discovery` 是技能侧的独立开关，不要混用。
8. **名称冲突**：按 `config-loaded > builtin > MCP > ACP > plugin` 顺序去重，重名后者被跳过并打 warning；插件工具名带哈希，天然避免冲突；`cfg.name` 与 `tool.name` 不一致时以 `tool.name` 为准并告警。

### E. Tools 常见问题与排查

| 问题 | 原因/排查 |
| --- | --- |
| **配置了 `bash`/`ls` 等，但模型工具列表里没有** | 先查 provider：`local` 会过滤 `bash`（`_is_host_bash_tool`）且 `bash_tool` 拒绝；再查 `config.yaml` 的 `tools:` 是否真的写了对应条目、`group` 是否在 agent/请求允许的 `tool_groups`/工具列表中；再查授权（`authorization.enabled`、RBAC 是否 deny）、guardrail、`tool_search` 是否 defer、工具名是否冲突被去重；改 config 后确认 Gateway 是否重新加载/重启 |
| **`present_files` 等没配 `config.yaml` 也在** | 它们在 `BUILTIN_TOOLS` / 条件 builtin 中，不需要 `tools:` 条目；但可能被子代理默认 `disallowed_tools`、Agent 工具 allowlist、授权/guardrail 裁剪 |
| **`tool_search` 开了但工具还是直接可见 / 或完全看不到** | deferred 只影响被装配器判定为 deferred 的工具（主要是 MCP/候选集合）；检查 `tool_search.enabled` 与实际 assembly；`tool_search` 在预算失败时返回重试提示且不提升任何工具；`auto_promote_top_k` 只影响路由提示的自动提升 |
| **`max_results` 配置不生效** | 只有主动读取 `get_tool_config(name).model_extra` 的工具（如沙箱 `glob`/`grep`）才认该字段，且实际值 = `min(调用参数, 配置值)` 后再 clamp；其他工具/插件需要看各自源码 |
| **工具名和配置里的 `name` 不一致** | 日志会打 `Tool name mismatch` 警告，模型看到的是 `tool.name`（`cfg.name` 只是配置标识）；修复配置或工具定义 |
| **自定义工具怎么接** | 三条路：① `config.yaml` 的 `tools:` + `use: module:attr`（工具必须是 `BaseTool`，如 `@tool`/`StructuredTool`）；② 推荐扩展包 `ModelTool` + `PluginContribution`；③ MCP server。扩展工具记得安装后重启 Gateway/刷新 extensions |
| **工具写文件 / 读文件为什么被拦** | `read_before_write` 门禁要求先用 `read_file` 读当前版本（且任何写会使旧 read mark 失效）；大文件 >100MB 只能 bash 读；沙箱路径必须在 `/mnt/user-data/...` 或挂载范围内；`write_file`/`str_replace` 不是原子绕过手段 |
| **工具输出太长** | `ToolOutputBudgetMiddleware` 按 `tool_output` 预算做截断/外置；外置文件写到 outputs 下 `.tool-results`（默认名，`tool_output.storage_subdir` 可改，排除在交付物统计外）；read_file 有 `read_file_output_max_chars`（默认 50k）、bash/ls 有各自 20k 上限；超出上下文预算的文本也可通过 `tool_search`/`tool_output` 配置管理 |
| **工具同步/异步调用报错** | `get_available_tools` 会给 async-only 工具补 sync wrapper（`_ensure_sync_invocable_tool`）；主动实现工具时用 `@tool`/`StructuredTool`，异步 sandbox 工具通过 `_run_sync_tool_after_async_sandbox_init` 把初始化和执行移出事件循环 |
| **`bash` 能执行 Python 吗？** | 能，且没有独立 Python 工具；在 `bash` 中调用 `python script.py` / `python -c ...`（详见 021 面试笔记第十三节） |
| **插件工具参数/返回报错** | schema 非 `type: object` 或含 `$ref` 注册期拒绝；输入 >256KiB、输出 >64KiB、执行 >30s 会抛 `ToolException`；handler 必须是 `async def`；普通异常只返回通用错误 |
| **工具白名单有什么优先级** | `tools:` 配置决定候选 → agent `groups`/allowlist/disallowed 过滤 → RBAC 授权过滤 → guardrail allowed/denied → approval 审批 → 工具内部校验/沙箱授权；`allowed-tools`（Skill frontmatter）只是元数据，不生效 |

### F. 面试问答（Tools 方向补充）

#### Q1：`bash`、`ls`、`glob`、`grep` 这些工具在哪里？为什么不在 `tools/builtins/`？

**参考回答**：
- 它们在 `deerflow/sandbox/tools.py`，是**沙箱工具**，不是 `tools/builtins/` 中的运行时内置工具；通过 `config.yaml` 的 `tools:` 条目 `use: deerflow.sandbox.tools:*_tool` 注册，由 `get_available_tools()` 用 `resolve_variable` 加载。
- 原因：这些工具都需要先 `ensure_sandbox_initialized` 获取/复用沙箱，依赖 `sandbox:execute` 授权、虚拟路径映射、provider 能力差异、read-before-write、输出截断/脱敏等；放在 `sandbox/` 包内更内聚，也避免 `tools/` 反依赖沙箱实现。
- `tools/builtins/` 是不依赖沙箱的运行时内置工具：`present_files`、`ask_clarification`、`task`、`view_image`、`batch_*` 等，多数直接通过 `BUILTIN_TOOLS` 或按条件加入。
- 加分：local provider 下 `bash` 不仅在装配时被 `_is_host_bash_tool` 过滤，`bash_tool` 自己也会拒绝执行并返回禁用提示。

#### Q2：`get_available_tools()` 的工具来源和去重顺序是什么？

**参考回答**：
- 来源：`config.yaml` 的 `tools:`（沙箱工具、社区工具、自定义配置工具）、`BUILTIN_TOOLS` 与条件内置工具、MCP（含个人 MCP/浏览器 MCP）、ACP（`acp_agents`）、插件 `ModelTool`。
- 过滤：`_select_tool_configs` 按 `groups`、host grant、conversation reader、knowledge 开关、host-bash 过滤；之后主流程还会做授权过滤（`apply_tool_authorization`）和 deferred 处理。
- 去重优先级：**config-loaded > builtin > MCP > ACP > plugin**，重名跳过并打 warning（`#1803` 的修复）；插件工具名自带 12 位哈希减少冲突。
- 加分：`write_file` 会按模型输出上限克隆并追加 budget 提示，不污染全局单例；`_ensure_sync_invocable_tool` 为 async-only 工具补同步入口。

#### Q3：为什么有些工具（如 `present_files`）不用写进 `config.yaml`，而 `bash`/`grep` 必须写？

**参考回答**：
- `present_files`、`present_shared_artifact`、`ask_clarification`、`review_skill_package` 等属于 `BUILTIN_TOOLS`，是运行时内置能力/Harness 自带的交互与交付工具，装配时直接加入（仍受 agent 工具范围和授权裁剪）。
- `bash`、`ls`、`glob`、`grep`、`read_file`、`write_file`、`str_replace` 是**可配置的沙箱工具**，需要由 operator 在 `config.yaml` 显式声明 `name`/`group`/`use`，这样才可按 group 开关、传入 `max_results` 等配置、以及根据 host-bash 策略过滤；`knowledge_search` 等社区工具同样走配置。
- 条件内置工具（`task`、`batch_*`、`view_image`、`list_uploaded_files`、`schedule_task`、`skill_manage`、`computer_*` 等）由对应的功能开关/运行时能力决定是否追加，也不是全部无条件可用。

#### Q4：`tool_search`（deferred tool discovery）解决什么问题？怎么工作？

**参考回答**：
- 问题：MCP 等工具数量多时把所有完整 schema 放进模型上下文会占用大量 token。
- 机制：`assemble_deferred_tools(enabled=tool_search.enabled)` 把候选工具分成正常绑定与 deferred 集合；deferred 工具只在系统提示的 `<available-deferred-tools>` 中列名字，完整 schema 不绑定给模型；模型调用 `tool_search`（支持关键词/精确 `select:`/正则等查询）后返回匹配工具的完整 schema 并写入 state 的 promotion 记录，后续模型回合可调用；`DeferredToolFilterMiddleware` 隐藏未提升的 schema。
- 要点：`tool_search` 是唯一提升 deferred schema 的路径；routing keywords/advisory hints 由 `McpRoutingMiddleware` 提示；搜索有超时预算，失败提示重试且不提升；不要和技能的 `skills.deferred_discovery` 混淆。

#### Q5：一个工具调用从前到后要经过哪些“门”？如何做工具权限控制？

**参考回答**：
- **装配层**：`config.tools` 选择 + `groups` 过滤 + 内置/条件工具；Host 授权（如 `sandbox:execute` 的 `sandbox.use` 能力判断、host bash 策略）；`apply_tool_authorization` 按 Principal + RBAC 过滤候选工具。
- **Agent 配置层**：自定义 agent 的 `tools`/`disallowed_tools`（以及 subagent 默认禁止 `task`、`ask_clarification`、`present_files` 等）；Skill 的 `allowed-tools` 只是元数据，**不是**权限。
- **运行时中间件**：Guardrail 的 `allowed_tools`/`denied_tools` 准入；ToolApprovalMiddleware 按 `tool_approval_mode` 请求人类批准或自动决定；`wrap_tool_call` 链里还有 output budget、read-before-write、sandbox lease/授权等。
- **工具内部**：参数 schema/值校验（插件 `ModelTool` 输入 256KiB/schema、沙箱 tool 路径校验、`_validate_extra_env`、`sandbox:execute` 闸门等）。
- 结论：**工具 schema 暴露 ≠ 有权执行**，每一层都可能拒绝；提示词/Skill 不能授予权限。

#### Q6：`config.yaml` 配置工具、插件 `ModelTool`、MCP 工具三者的区别和限制？

**参考回答**：
| 维度 | config 工具 | 插件 ModelTool | MCP 工具 |
| --- | --- | --- | --- |
| 注册 | `config.yaml` 的 `tools:` + `use: module:attr` | 扩展包 `PluginContribution(tools=(ModelTool(...),))`，`plugins:` 加载 | `extensions_config.json` 的 `mcpServers` |
| 定义 | 任意 `BaseTool`（`@tool`/`StructuredTool`） | `ModelTool(name, description, input_schema, handler)`，插件的 `input_schema` 必须 inline object | MCP server 的 tools/list |
| 限制 | 取决于工具自身；tool config extras 由工具自行读取 | 输入 ≤256 KiB、输出 ≤64 KiB、30s 超时、异步 handler、工具名 `ext_<namespace>_<name>_<hash>` | 协议独立；可由 `tool_search` deferred；权限/认证走 MCP 配置 |
| 适用 | core 自带/operator 自定义本地工具 | 推荐给扩展/业务工具（如 014 的 `pv_stats_query`） | 已有 MCP 服务或独立进程 |
| 装配 | `get_available_tools` → 去重与授权 | `build_plugin_tools` → 同样进入 `get_available_tools` 去重/授权 | `get_cached_mcp_tools` + 过滤/延迟加载 |

#### Q7：工具输出太长或结果不确定时，框架怎么处理？

**参考回答**：
- `ToolOutputBudgetMiddleware` 对超过 `tool_output` 预算的结果做截断或外置：外置文件写到线程 outputs 下的 `.tool-results`（默认，排除在用户交付物统计之外），结果里给出可读路径；需要远程沙箱时会通过 `ensure_sandbox_initialized` 获取沙箱写入。
- 文本截断上限：`read_file_output_max_chars`（默认 50000）、`bash_output_max_chars` / `ls_output_max_chars`（默认 20000），`bash` 中间截断保留头尾、`read_file`/`ls` 头截断并给续读提示；`0` 可关闭。
- 工具失败语义要明确：沙箱读失败返回 `ReadFailureText` 并带 `marks_read_failures`、`str_replace` 不会把错误文本写回文件；`execute_command` 结构化的 `CommandOutput` 保留 exit code（`_bash_command_result` 标记 `ToolMessage.status`）；插件普通异常只返回通用错误；UI/模型看到结果后由 middleware 做脱敏/外部化。

#### Q8：为什么在 `local` provider 下模型看不到 `bash`？如果你新增一个自定义沙箱工具，要注意什么？

**参考回答**：
- `local` provider 的 `supports_isolated_bash=False`（catalog fail-closed），`_select_tool_configs` 会过滤 `group: bash` / `use: deerflow.sandbox.tools:bash_tool`；即使绕过装配，`bash_tool` 也会拒绝本地沙箱并返回 `LOCAL_HOST_BASH_DISABLED_MESSAGE`。要执行命令需要切隔离 provider（AIO 等），并检查授权。
- 新增沙箱工具：放到 `deerflow/sandbox/tools.py` 或独立扩展包；工具签名接收 `runtime: Runtime`，通过 `ensure_sandbox_initialized(_async)` 获取沙箱；遵守路径/错误/截断/脱敏契约；需要 `sandbox:execute` 闸门；注意 `get_available_tools` 的 sync/async wrapper；如果可被配置影响，自行读取 `get_tool_config(name)`；在现有测试套件补单测并跑 `make test-blocking-io`。

#### Q9：怎么排查“我加了工具但模型不调用 / 工具列表里没有”？

**参考回答**（按顺序）：
1. 看日志 `Total tools loaded`、`Tool name mismatch`、`Duplicate tool name`；
2. 是否在 `config.yaml` 的 `tools:` 里（config 工具）或被功能开关/能力条件加入（builtin/条件工具）；
3. `groups` / 自定义 agent 的 `tools`/`disallowed_tools` 是否允许；是否是 subagent（默认禁 `present_files` 等）；
4. 是否被 `local` provider 过滤 `bash`；host-bash/`sandbox:execute` 授权是否允许；
5. `authorization.enabled`/RBAC、guardrail `allowed_tools`/`denied_tools`、tool approval 配置；
6. `tool_search.enabled` 是否把工具 defer 了（只列名字，需 `tool_search` 提升）；
7. 扩展插件是否安装/启用、是否需要重启 Gateway；
8. 工具名是否与内置/其他来源重名被去重（config 优先，其余被跳过）。

#### Q10：本笔记前文说 “BUILTIN_TOOLS + 条件内置工具 → file/bash/todo/...”，这句话怎么理解/哪里不准确？

**参考回答**：
- 不够精确。`BUILTIN_TOOLS` 常量里只有 `present_files`、`present_shared_artifact`、`ask_clarification`、`review_skill_package`；`task`、`batch_*`、`view_image`、`schedule_task`、`list_uploaded_files`、`inspect_run_status`、`skill_manage`、`computer_*` 等是按条件追加的内置/运行时能力；`ls`/`read_file`/`glob`/`grep`/`write_file`/`str_replace`/`bash` 则是 `config.yaml` 注册的沙箱工具；`todo` 更接近中间件/状态能力（plan mode 的 `TodoMiddleware` 与状态字段），不是放在 `BUILTIN_TOOLS` 里的工具。
- 记忆方式：**“builtin = 运行时自带、通常不依赖 config；config tools = 由 `tools:` 显式声明；sandbox tools = 沙箱能力，位于 `sandbox/tools.py`；MCP/ACP/plugin 是动态来源”**。

---

## 补充（2026-12-28）：Skills 机制详解、常见问题与面试问答

> 014 前文已经把 SKILL.md 的基础规范和两个业务 Skill 讲清楚了。这里按源码重新梳理一遍 Skills 的**存放位置、校验规则、加载与激活链路、沙箱投影、请求级 secrets、管理/安装/扫描/历史、缓存刷新**，并补充常见问题和面试题。

### A. Skills 目录地图

| 主题 | 位置 |
| --- | --- |
| 核心数据模型与枚举 | `backend/packages/harness/deerflow/skills/types.py`（`Skill`、`SkillCategory`、`SecretRequirement`） |
| frontmatter 唯一解析器 | `skills/frontmatter.py`（`safe_load` 变体、重复 key 拒绝、BOM 容忍、`split_skill_markdown`） |
| SKILL.md 解析与字段解析 | `skills/parser.py`（`parse_skill_file`、`allowed-tools`、`required-secrets`、`secrets-autonomous`） |
| 前端提交/安装校验 | `skills/validation.py`（`_validate_skill_frontmatter` / `validate_skill_frontmatter_text`） |
| 存储抽象与加载模板 | `skills/storage/skill_storage.py`（`SkillStorage.load_skills`、路径/名称安全） |
| 本地存储 | `skills/storage/local_skill_storage.py`（`LocalSkillStorage`） |
| 用户隔离存储 | `skills/storage/user_scoped_skill_storage.py`（`UserScopedSkillStorage`） |
| 目录/延迟发现 | `skills/catalog.py`（`SkillCatalog`）、`skills/describe.py`（`describe_skill`、`<skill_index>`） |
| 斜杠激活 | `skills/slash.py`、`agents/middlewares/skill_activation_middleware.py` |
| 沙箱技能投影 | `skills/projection.py`、`sandbox/skill_view.py`、`sandbox/middleware.py` |
| 请求级 secrets | `runtime/secret_context.py`、`skill_activation_middleware.py`、`sandbox/tools.py`（bash 注入） |
| 安装/导出/安全扫描/历史 | `skills/installer.py`、`skills/export.py`、`skills/security_scanner.py`、`skills/security_static_scanner.py`、`skills/skillscan/`、`skills/review/`、`skills/mutations/` |
| Agent 管理工具 | `tools/skill_manage_tool.py`（`skill_manage`，`skill_evolution.enabled` 时装配） |
| HTTP 路由 | `app/gateway/routers/skills.py`（`/api/skills...`） |
| 技能存放 | 仓库 `skills/public/`、`skills/custom/`（gitignored）；用户 `{DEER_FLOW_HOME}/users/{user_id}/skills/custom/`；集成 `{DEER_FLOW_HOME}/integrations/skills/{provider}/` |
| 配置 | `config/skills_config.py`（`skills.use`、`path`、`container_path`、`deferred_discovery`） |
| 公共技能示例 | `skills/public/`：`data-analysis`、`ppt-generation`、`deep-research`、`chart-visualization`、`skill-creator`、`skill-reviewer` 等 |

### B. SKILL.md 规范与校验（严格模式）

`skills/frontmatter.py` 是所有路径（运行时加载、安装校验、review）共用的唯一 frontmatter 解析器，避免三处对同一文件的解释不一致：

```markdown
---
name: my-skill
description: 一句话说明这个技能做什么
allowed-tools: Bash Read Write        # 兼容元数据，不执行权限控制
required-secrets:
  - MY_API_KEY
  - name: OPTIONAL_TOKEN
    optional: true
secrets-autonomous: true
license: MIT
argument-hint: "<query>"
version: "1.0.0"
author: someone
metadata:
  key: value
compatibility: ...
---

# 标题

技能正文/工作流说明……
```

**允许的 frontmatter 字段**（`ALLOWED_FRONTMATTER_PROPERTIES`，`frontmatter.py:15-27`）：
`name`、`description`、`license`、`allowed-tools`、`argument-hint`、`required-secrets`、`secrets-autonomous`、`metadata`、`compatibility`、`version`、`author`。**出现未知字段校验失败**。

**校验规则**（`validation.py` / `parser.py`）：
- `name` 必填且必须是**小写字母/数字/连字符**的 hyphen-case：`^[a-z0-9-]+$`，不能首尾 `-`、不能连续 `--`，≤64 字符；
- 创建/安装时 `name` 还会拒绝 Windows 保留设备名（`nul`、`con`、`com1` 等），且 frontmatter 的 `name` 必须与目标目录名一致；
- `description` 必填、非空、≤1024 字符，**不能包含 `<` 或 `>`**（防止提示词标签注入）；
- `allowed-tools`：接受空格分隔字符串（Agent Skills 标准风格）或字符串列表；字符串形式会把常见可移植别名归一化（`Bash→bash`、`Edit→str_replace`、`Glob→glob`、`Grep→grep`、`Read→read_file`、`WebFetch→web_fetch`、`WebSearch→web_search`、`Write→write_file`）；括号模式/引号必须闭合；**DeerFlow 只解析/校验/导出，不用它限制工具**；
- `required-secrets`：必须是 list，元素可以是字符串（secrets 名/环境变量名）或 `{name, optional}`；名称必须匹配 POSIX 变量名；非法条目会丢弃并 warning；同名重复时只要有一个 required 就按 required；
- `secrets-autonomous`：bool，默认 `true`；false 时只有显式 `/slash` 激活才允许绑定该 skill 声明的 secrets；
- YAML 解析使用自定义 `_UniqueKeySafeLoader`：**拒绝重复 key**、检测递归 merge；`split_skill_markdown` 容忍 UTF-8 BOM，只接受标准 `---` frontmatter 边界；frontmatter 必须是 YAML mapping；
- 运行时 `parse_skill_file` 会跳过描述为空/非法名称等坏 skill（并记录诊断），加载失败不影响其他 skill。

### C. Skill 存放位置、分类与用户隔离

`SkillCategory`（`types.py:10-24`）：
- `public`：平台内置技能，只读；来自仓库 `skills/public/`（或 `skills.path` 指向目录下的 `public/`）；
- `custom`：用户自定义技能，可编辑/删除；每个用户隔离在 `{DEER_FLOW_HOME}/users/{user_id}/skills/custom/<name>/SKILL.md`；
- `legacy`：迁移前全局 `skills/custom/` 下的旧技能，以只读方式对还没有自定义技能的用户可见；一旦用户有自己的 custom 目录，legacy 回退消失（shadow 语义）；
- `integrations`：受管的第三方集成技能，只读；全局位于 `{DEER_FLOW_HOME}/integrations/skills/{provider}/`。

`skills.use` 默认 `deerflow.skills.storage.local_skill_storage:LocalSkillStorage`；用户隔离场景用 `UserScopedSkillStorage`（`get_or_new_user_skill_storage(user_id)`）。`skills.path` 解析顺序：显式 `path` → `DEER_FLOW_SKILLS_PATH` 环境变量 → 项目根 `skills/` → 旧仓库根位置；`skills.container_path` 默认 `/mnt/skills`（去掉尾随 `/`）。

**启用/禁用状态**：
- `PUBLIC` 的启用状态在 `extensions_config.json` 的 `skills: { <name>: { enabled: bool } }`（`SkillStateConfig`，默认 enabled）；
- `CUSTOM`/`LEGACY` 的启用状态在用户目录 `{user_skills_root}/_skill_states.json`（按 skill 名存 `{"enabled": bool}`），并与 `extensions_config` 的全局默认做 AND（全局禁用不能被用户状态悄悄重新启用）；
- `extensions_config.json` 读取失败时 fail closed：所有 skill 仍列出但 `enabled=False`；`_skill_states.json` 损坏时按“无覆盖”处理（历史行为，避免锁死用户自己的技能）。

**加载规则**（`SkillStorage.load_skills` / `_iter_skill_files`）：
- 递归遍历分类目录，跳过隐藏目录；
- **包含 `SKILL.md` 的目录是包边界**：遇到后停止向下递归，嵌套的 `SKILL.md` 不会成为 catalog 条目（防止 eval fixture 等污染注册表或覆盖公共技能）；
- 同名 skill 后出现者覆盖先出现者（`skills_by_name[skill.name] = skill`）；
- 排序按 `skill.name`；`enabled_only=True` 返回启用项；`enabled=False` 列表用于 prompt 中的 `<disabled_skills>` 警示。

### D. 加载、发现、激活：模型怎么“看到”并使用 Skill

#### 1. Prompt 注入的两种模式

**A. 传统全量模式（默认）**：`get_skills_prompt_section()`（`agents/lead_agent/prompt.py:894-1019`）生成 `<skill_system>`：
- `<available_skills>`：每个启用的 skill 列 `name`、`description`、分类、容器内 `SKILL.md` 路径；
- `<disabled_skills>`：被禁用的 skill 明确告诉模型“存在但不得读取/引用/使用，包括 SKILL.md 和支持资源”；
- 附只读提示（`format_skills_readonly_guidance`）：`/mnt/skills` 下的文件是只读运行时资产，不能通过 `write_file`/`str_replace`/`bash` 修改，修改技能必须用 `skill_manage`（启用时）或外部管理；
- `allowed-tools` 的说明专门强调它只是兼容元数据，不是权限。

**B. 延迟发现模式（`skills.deferred_discovery: true`）**：
- system prompt 中只放 `<skill_index>` 的 **skill 名字列表**（`get_skill_index_prompt_section`，`describe.py:223-263`），减少 token、利于 prefix cache；
- 同时装配 `describe_skill` 工具（`skills/describe.py:52-153`，`build_skill_search_setup`）：
  - 查询语法：`select:data-analysis,deep-research`（精确名字，不限制返回数）、`chart visualization`（名称+描述字面意图匹配，最多 5 个，query ≤256 字符、≤16 个 term）、`+podcast gen`（要求名称含 `podcast`，其余词排序）；
  - 返回结构化元数据（描述、allowed-tools 兼容信息、容器内路径、`[custom, editable]` / `[built-in]`），模型再决定是否 `read_file` 完整 `SKILL.md`；
  - 结果经过 `skill:activate` 授权检查（`authz/skill_filter.py`），被拒绝的 skill 从结果中省略且不泄露原因；
  - `describe_skill` 只返回 `ToolMessage`，不修改 state（和 `tool_search` 不同）。

#### 2. 斜杠显式激活 `/skill-name`

`skills/slash.py` + `SkillActivationMiddleware`（`agents/middlewares/skill_activation_middleware.py`）：
- 用户消息以 `/skill-name ...` 开头（或消息 `additional_kwargs.skill_references` 显式列出 1~16 个名字）时，中间件解析并到 live registry 校验 skill 名；
- 把完整 `SKILL.md` 内容作为**隐藏的激活提醒消息**注入本轮 model request（不写进 graph state；只在当前请求的 messages 中出现）；
- 运行期间只做一次磁盘读取/激活审计/usage 记录（通过 run context 的 `_RecordedActivation` 记录）；同一 run 后续每次模型调用都重放这条提醒，保证工具循环中 skill 内容持续有效；被取消/重试的重放逻辑不会重复计费/计 usage；
- 需要 `skill:activate` 授权（read-only 模型不可通过 slash 越权）；返回时记录 skill usage 供前端展示；
- 显式 `/skill` 激活还会携带 `required-secrets` 的绑定资格（见下节）。

#### 3. 进入沙箱：skill 投影（Projection）

Skill 文件不能直接暴露宿主原始目录，DeerFlow 用 `skills/projection.py` 生成**只含启用 skill 的投影视图**：
- `SkillProjectionPaths`：`public`、`custom`、`legacy`、`integrations` 四个稳定分类根；
- 普通用户投影位于 `{DEER_FLOW_HOME}/skills-view/...`（public 全局视图 + 每用户 custom/legacy/integrations 子视图）；受限子 agent 或策略化运行使用 per-thread 投影 `{paths.thread_skills_view_dir(thread_id, user_id)}`（`get_thread_skill_projection_paths`）；
- 投影是**复制**而不是硬链接（`_copy_into_view` 注释：硬链接会让沙箱 bash 写入直接改到 canonical skill 文件，`PathMapping.read_only` 只拦工具不拦 `execute_command`）；复制前检查 symlink，拒绝逃出包绝对链接和指向外部/被省略 skill 的链接；
- 投影更新在 `_projection_lock` 下原子替换（进程内 RLock + 跨进程 flock，含 `SkillProjectionPaths` 固定根）；
- provider 侧：本地 provider 通过 `PathMapping` 把投影分类根挂载/映射到 `/mnt/skills/{public,custom,legacy,integrations}`；AIO 本地通过 bind mount；AIO 远程/其他上传型 provider 在 acquire/控制面通过 `sync_agent_skills` 上传投影（见 sandbox 笔记）；
- 受限子 agent 使用 `SkillSandboxScope`（`(thread_id, available_skills)` 组合；provider 需要 `supports_agent_skill_isolation`，AIO 支持 `supports_lazy_agent_skill_isolation` 时延迟准备 `DeferredSkillView`，在首次工具使用时投影并 `sync_agent_skills`）；`DeferredSkillView` 共享一次准备的投影，并用 lease/recovery 语义保证沙箱不被提前释放；
- 沙箱工具侧禁止访问 disabled skill：`ls`/`read_file` 等检查 `_is_disabled_skill_path`（传 user_id），即使文件在挂载里存在也阻断；`sandbox/search.py` 对 skills 根按挂载搜索并过滤。

#### 4. 请求级 Secrets（`required-secrets`）

- 调用方每次运行通过 `config.context.secrets` 传入 `{name: value}`（`extract_request_secrets`）；**服务端不保存**，subagent 不继承；
- 只有当前激活/正在使用且声明了 `required-secrets` 的 skill，其名字才会被解析出值；`SkillActivationMiddleware` 每个 model call 重新计算 `__active_skill_secrets` 并替换上一轮的值，故密钥不会在 skill 失活后继续存在；
- `secrets-autonomous`：默认 `true`，允许模型自主通过 `read_file` 加载 SKILL.md（in-context）时绑定 secrets；设为 `false` 时仅显式 `/slash` 激活才允许绑定；
- `bash_tool` 读取 `read_active_secrets(context)` 作为当前命令的 `env` 注入；secret 值只出现在结构化 env 中，不进入 prompt、tool 参数、命令字符串、trace、checkpoint、audit journal；输出回传前 `mask_secret_values` 掩码；旧字段 `metadata.auth_token` 在 run 准入时被拒绝（`validate_run_metadata_secrets`）；
- 未提供 required 的 secret（非 optional）时激活路径会按授权策略失败/提示，不会静默运行（具体回归见 `secret_context.py` / middleware 测试）。

#### 5. 技能 prompt 缓存与刷新

- `storage` 自身不缓存 catalog；prompt 层的 LRU 缓存（`agents/lead_agent/prompt.py` 的 `_enabled_skills_cache` / `_get_cached_skills_prompt_section`）是各 Gateway 进程间唯一可能不一致的 skill 状态；
- 任何 mutation（`/api/skills` 增删改、安装、回滚、`skill_manage`）以及 `POST /api/skills/reload` 都会调用 `publish_skills_cache_reset()` 发布共享 marker 文件（`.skills-cache-reset.json` 等），其他 Gateway 进程通过 `SharedResetMarkerTracker` 轮询并失效缓存；
- **活动 run 不受影响**：它使用启动时的 snapshot；新 run/后续请求才看到新列表（文档明确）；修改 SKILL.md 后：Capability Center “Reload skills” 或 `POST /api/skills/reload`，跨进程写入时注意共享 config 目录。
- 用户自定义 skill 的 YAML 语法错误可在 Capability Center 看到诊断（`/api/skills/diagnostics/custom`，`skills/diagnostics.py`），但只覆盖 caller 拥有且 YAML 语法错误，其他加载失败看 Gateway logs。

### E. 创建、安装、管理、安全扫描与历史

#### 1. 三条管理入口
- **HTTP API**（`app/gateway/routers/skills.py`）：`GET /api/skills`、`POST /api/skills/install`（`.skill` 上传）、`POST /api/skills/reload`、`/api/skills/custom` 列表/读取/更新/删除、`/api/skills/custom/{name}/history` / `rollback`、`export-manifest` / `export` 下载、`diagnostics/custom`；支持用户/权限隔离与 `custom_skill_mutation` 跨进程锁；
- **`skill_manage` 工具**（仅 `skill_evolution.enabled` 时装配到工具列表）：`action` 支持 `create`、`patch`、`edit`、`delete`、`write_file`、`remove_file`；只允许编辑 `CUSTOM` skill（public/legacy/integration 只读，会给出“创建自己的同名版本以覆盖”的提示）；支持文件仅限 `references/`、`templates/`、`scripts/`、`assets/` 下的受控路径；
- **Capability Center UI**：列表、安装/上传 `.skill`、编辑、删除、历史/回滚、Reload skills（见 docs/guide/skills-and-tools.md）。

#### 2. 安装 `.skill` 归档（`installer.py` / `local_skill_storage.py`）
- 后缀必须 `.skill`（ZIP 归档），安全解压（拒绝路径穿越/非法成员/危险 symlink/过大包），校验包结构与 frontmatter（`_validate_skill_frontmatter`），名称冲突抛 `SkillAlreadyExistsError`，非法包 `ValueError`（路由 400），其他错误 500 不泄露临时路径；
- 限制：文件数/单文件/模型文件大小上限（`package_files.py`：`MAX_MODEL_FILES`、`MAX_MODEL_FILE_BYTES`、`MAX_MODEL_BYTES`），路径长度/深度/段长检查（兼容 Windows 限制），Windows 保留设备名拒绝；
- 安装前运行安全扫描（见下）；成功后将 skill 树设为沙箱可读权限并触发投影/缓存刷新。

#### 3. 安全扫描与 Review
- **SkillScan 静态扫描**（`security_static_scanner.py`、`skills/skillscan/`）：确定性、离线，运行在模型扫描之前；扫描 `.skill` 归档和 agent 管理的 skill 写入；对 findings 证据做脱敏；规则变更要有正反用例（`skills/AGENTS.md:71-82`）；
- **模型扫描**（`security_scanner.py:scan_skill_content`）：调用模型输出 `allow|warn|block`；对 executable 文件（`scripts/` 等）要求 `allow`；扫描输出不可解析/不可用/可执行内容不可用时 `block`（fail-closed）；block 写入被拒绝；
- **Review 核心**（`skills/review/`）：只读、CLI/API 使用，**不执行被审查 skill 的脚本**，不 import `app.*`；`skills/public/skill-reviewer` 是内置 reviewer skill；
- 扫描/静态检查失败在安装/保存时抛错（`SkillSecurityScanError` / `StaticScanBlockedError`，路由映射 400）。
- 注意：**Export 不是 secret audit**（`skills/AGENTS.md:67-69`）：导出返回原始保存文件，相对路径和通用错误，不截断而是报告限制；不要把 secret 放进 skill 文件。

#### 4. 历史、回滚、并发与写入安全
- custom skill 的写操作在 `custom_skill_mutation(user, name)` 跨进程锁下执行（per owner），`skill_manage` 内还有 per `(user, skill)` 异步锁；
- 每次创建/编辑/patch/删除/写文件/删文件追加一条 JSONL 历史记录（只按 `\n` 分割，Unicode 行分隔符保留在字段内；`append_history` 在文件锁下整条写入）；
- 支持 `rollback` 到历史版本（路由/API）；
- 写入用同目录临时文件 + 原子 replace，`newline=""` 保留精确 LF/CRLF（避免 Windows 文本模式转换），并授予沙箱可读权限；删除失败清理临时文件；
- 自定义 skill 目录/名称写入禁止 Windows 保留名，读/删保持宽松以兼容旧版本创建的 skill。

### F. Skills 常见问题与排查

| 问题 | 原因/排查 |
| --- | --- |
| **Skill 不出现在模型列表/目录里** | 目录放错（public 在 `skills/public/<name>/SKILL.md`，用户 custom 在 `{DEER_FLOW_HOME}/users/<user_id>/skills/custom/<name>/SKILL.md`）；`SKILL.md` 缺失或不是文件；frontmatter 非法（名称/描述/未知字段/YAML 重复 key/描述含 `<>`/超过长度）；被禁用（`_skill_states.json` 或 `extensions_config.json` 中 `skills.<name>.enabled=false` 或 extensions_config 读失败导致全部禁用的 fail-closed）；缓存未刷新（调用 `POST /api/skills/reload` / Capability Center Reload）；Agent 的 `skills` allowlist/授权过滤不包含它；`skills.deferred_discovery` 开启时 prompt 只有名字（需 `describe_skill` 查） |
| **用户看不到公共/旧技能** | `legacy` 只对“尚无自定义 skill”的用户回退可见；用户创建过自定义 skill 后全局 `skills/custom` 旧技能不再回退；public 是否启用由 `extensions_config.json` 控制；集成技能来自 `integrations/skills/{provider}` |
| **`/skill-name` 没激活** | 名字必须是 registry 中的规范名（frontmatter `name`，通常也等于目录名）；消息必须以 `/` 开头且匹配 slash 解析规则；需要 `skill:activate` 权限（authorization enabled 时可能被拒）；显式引用数限制 1..16；被禁用的 skill 不可激活；当前 run 可能使用旧的 skill snapshot |
| **`required-secrets` 没有注入** | 请求没有在 `config.context.secrets` 传对应名字；skill 未激活（或 `secrets-autonomous: false` 且不是 `/slash` 激活）；`required-secrets` 名称不是合法 POSIX 环境变量名（会被丢弃并 warning）；optional 标记错误；subagent 不继承 secrets；只有 bash 子进程环境注入，其他工具没有；secret 值不落盘/不写日志，不要去 checkpoint 或 metadata 找 |
| **`allowed-tools` 没限制工具** | 预期行为：它只是兼容元数据（Agent Skills 标准），DeerFlow 的权限由 Agent `tools`/`disallowed_tools`、authorization、guardrail、tool approval 决定 |
| **改了 SKILL.md 但模型行为没变** | 活动 run 保留原 snapshot；新 run 需要刷新 prompt 缓存：`POST /api/skills/reload` / Capability Center Reload skills（mutation 会自动发布跨进程 reset marker）；确认改的是用户自己的 custom skill、不是只读 public/legacy/integration；多 Gateway 共享 config 目录才看得到 marker |
| **自定义 skill 在沙箱里看不到/“文件是旧版本”** | 投影只包含启用 skill，且是复制到 `skills-view`/thread view 后再挂载或上传；检查 provider 是否支持技能隔离/`sync_agent_skills`、受限 subagent 的 `available_skills` 范围、投影重建是否完成（`reload`/重新 acquire）；确认写的是投影而非宿主原文件 |
| **无法编辑/删除技能** | public/legacy/integrations 只读（`ensure_custom_skill_is_editable`），只能创建自己的 custom 版本；`skill_manage` 需 `skill_evolution.enabled`；路由/权限需要 `skill:activate` 或 management 权限；skill 名称冲突/Windows 保留名不能创建 |
| **安装 `.skill` 失败** | 不是 `.skill`/非法 ZIP、解压安全校验失败、frontmatter 非法、名称已存在、包超大小/文件数/路径长度限制、SkillScan 或模型扫描 block；看 Gateway 日志/响应错误；`skills/custom` 已存在同名先删或换名 |
| **Skill 文件内容含 `<`/`>` 校验失败** | description 禁止尖括号；正文可以正常使用 Markdown/HTML，但模型可见内容会做标签中和；不要把外部内容直接拼进 description |
| **YAML 语法报错提示行号** | Capability Center diagnostics 给出包内相对文件、行列与“值含冒号需加引号”提示；修正后 Reload skills；frontmatter 只用 `frontmatter.py` 规则 |

### G. 面试问答（Skills 方向）

#### Q1：Skill 是什么？和 Tool / MCP 有什么区别？

**参考回答**：
- **Tool** 是模型可以调用的可执行函数（有 JSON schema、运行时执行、返回 ToolMessage）；**Skill** 是给模型看的“工作流说明书” `SKILL.md`（Markdown + YAML frontmatter），模型通过 `read_file` 或 `/slash` 激活后按步骤调用已有工具、组织输出。
- Skill 不是权限边界：`allowed-tools` 只是元数据，真正的权限在 Agent 配置、authorization、guardrail、approval 和工具自身校验；Skill 也不能替代代码校验。
- MCP 是外部工具协议；Skill 可以把 MCP 工具/普通工具编排成复杂流程。实际项目常见：工具负责“查数据/算数/改文件”，Skill 负责“先澄清→查哪个工具→引用来源→输出格式”。

#### Q2：一个 SKILL.md 的格式和校验规则是什么？

**参考回答**：
- frontmatter 必须存在且是 YAML mapping；允许字段：`name`、`description`、`license`、`allowed-tools`、`argument-hint`、`required-secrets`、`secrets-autonomous`、`metadata`、`compatibility`、`version`、`author`，未知字段拒绝；
- `name`：小写字母/数字/连字符，≤64，不能首尾 `-` 或连续 `--`；创建/安装时不能是 Windows 保留设备名且必须与目录名一致；
- `description`：非空、≤1024、不能含 `<`/`>`；
- `allowed-tools`：字符串（空格分隔，常见别名归一化）或 list；只是兼容元数据，不控制 DeerFlow 权限；
- `required-secrets`：list，元素为字符串或 `{name, optional}`，名称必须 POSIX env 名；`secrets-autonomous` bool 默认 true；
- YAML 用唯一键 SafeLoader，拒绝重复键；BOM 容忍；`frontmatter.py` 是唯一解析器，运行时加载/安装/review 共用，避免三处规则漂移。

#### Q3：Skills 有哪些来源/存放位置？用户隔离是怎么做的？

**参考回答**：
- 四类：`public`（仓库 `skills/public/`，只读）；`custom`（`{DEER_FLOW_HOME}/users/{user_id}/skills/custom/<name>/`，可编辑）；`legacy`（全局 `skills/custom/` 旧技能，对尚无自定义技能的用户只读回退可见，用户有 custom 后 shadow 消失）；`integrations`（全局 `{DEER_FLOW_HOME}/integrations/skills/{provider}/`，托管只读）。
- `UserScopedSkillStorage` 按用户重定向 custom 路径；enabled 状态：public 存在 `extensions_config.json` 的 `skills` 下，custom/legacy 存在用户目录 `_skill_states.json`，两者 AND（extensions 读取失败 fail-closed 全部禁用）。
- 沙箱中统一投影到 `/mnt/skills/{public,custom,legacy,integrations}`（或配置 `skills.container_path`），通过 PathMapping/bind mount/`sync_agent_skills` 暴露，隐藏目录跳过、每个含 `SKILL.md` 的目录是包边界（嵌套不注册）。

#### Q4：Skill 的发现和激活流程是什么？

**参考回答**：
- **默认全量模式**：`get_skills_prompt_section` 把启用 skill 的 name/description/category/容器路径放进 `<available_skills>`，禁用项放进 `<disabled_skills>` 警示；模型按描述匹配并 `read_file` 读取 SKILL.md。
- **延迟发现（`skills.deferred_discovery: true`）**：prompt 只放 `<skill_index>` 名字列表；新增 `describe_skill` 工具，支持 `select:` 精确名字、`+prefix` 必含词、普通关键词意图匹配（≤5 个结果/256 字符），并做 `skill:activate` 授权过滤；模型按需获取元数据后再 `read_file`。
- **斜杠激活**：用户输入 `/skill-name`（或 `skill_references` 列表）→ `SkillActivationMiddleware` 校验名字并把完整 SKILL.md 作为隐藏提醒注入本轮模型请求（不写 graph state），同一 run 后续调用重放，激活侧效应只执行一次；需要 `skill:activate` 权限。
- prompt 层有按 config/user 的缓存，所有 mutation/reload 通过共享 reset marker 跨进程失效；活动 run 保持旧 snapshot。

#### Q5：Skill 是怎么进入沙箱的？受限 Subagent 怎么隔离技能？

**参考回答**：
- `skills/projection.py` 只把启用 skill 物化成投影视图（`public/custom/legacy/integrations` 四个根），在进程内锁 + 跨进程 flock 下原子替换；复制而非硬链接，防止沙箱 bash 通过投影改到 canonical 文件；复制前拒绝逃出包的 symlink。
- 本地 provider 用 PathMapping，AIO 本地用 bind mount，上传型远程 provider 通过 `sync_agent_skills`；容器内路径是 `skills.container_path`（默认 `/mnt/skills`）。
- 受限 subagent 使用 `SkillSandboxScope`（thread_id + available_skills）和 per-thread 投影；provider 需要 `supports_agent_skill_isolation`（AIO 支持 lazy 视图和 skill view pinning）；`DeferredSkillView` 在首次工具使用时准备投影并 `sync_agent_skills`，通过 lease 保证共享/释放正确；沙箱工具会阻断 disabled skill 路径。

#### Q6：`required-secrets` 的请求级密钥是怎么保护的？

**参考回答**：
- 调用方每次请求在 `config.context.secrets` 提供 `{name: value}`，服务端不存储；只有激活且声明了 `required-secrets` 的 skill 名字会被绑定；`secrets-autonomous: false` 时只允许显式 `/slash` 激活绑定，模型自主读取 SKILL.md 不自动绑定。
- `SkillActivationMiddleware` 每个 model call 重新计算 `__active_skill_secrets`（替换上一轮），`bash_tool` 通过 `read_active_secrets` 把值作为结构化 env 传给 `execute_command`（不拼命令字符串、不进 prompt/tool 参数/trace/checkpoint/audit journal）；输出前 `mask_secret_values` 掩码；旧 `metadata.auth_token` 在 run 准入时拒绝；subagent 不继承。
- 加分：密钥值不能通过日志/事件/tool 结果泄漏，代码里有专门的 redaction 和测试覆盖。

#### Q7：Skill 的创建、安装、历史与安全扫描流程？

**参考回答**：
- 管理入口：`/api/skills` 路由（列表/CRUD/导出/历史/回滚/安装/重载）和 `skill_manage` 工具（`skill_evolution.enabled` 时启用，动作 create/patch/edit/delete/write_file/remove_file，只允许 CUSTOM，支持文件限 `references/templates/scripts/assets`）。
- `.skill` 安装：ZIP 安全解压（拒绝穿越/坏文件/路径长度/等）、frontmatter 严格校验、名称冲突检测；安装前执行 SkillScan 离线确定性静态扫描 + 模型安全扫描（block 拒绝）；executable 文件必须 allow；扫描不可用时 fail-closed。
- 写入：`custom_skill_mutation` 跨进程锁 + per-user/skill 锁，原子 replace、`newline=""` 保留 LF，沙箱可读权限；每次变更写 JSONL 历史，支持 rollback；导出返回原始文件（不是 secret audit）。
- 安全：Review 核心只读、不执行 skill 脚本；SkillScan findings 证据脱敏；public/legacy/integration 只读。

#### Q8：修改 Skill 后为什么模型行为没变？怎么刷新？

**参考回答**：
- 原因：prompt 层有缓存（`_enabled_skills_cache` / `_get_cached_skills_prompt_section`），活动 run 使用启动时 snapshot，不会中途更新；或者改的是只读 public/legacy/integration 而不是用户 custom；或者当前 Gateway 没看到跨进程 reset marker（多进程共享 config/home 目录）。
- 解决：Capability Center → Reload skills 或 `POST /api/skills/reload`；正常 mutation 路由/`skill_manage` 会自动 `publish_skills_cache_reset`；等当前 run 结束或新开 run；确认 skill enabled 状态。
- 如果沙箱里看到的文件还是旧的：检查投影重建/`sync_agent_skills` 和 provider 的挂载方式（投影是复制视图，不是直接挂宿主 custom 目录）。

#### Q9：Skill 和 Tool 的配置/权限边界如何区分？`allowed-tools` 为什么没用？

**参考回答**：
- Tool 的可用性由 `config.yaml tools:`、Agent 工具范围、authorization/RBAC、guardrail、approval 和工具内部校验共同控制；Skill 只是模型阅读的流程/提示资产，通过 prompt/`read_file` 或 slash 注入提供指引。
- `allowed-tools` 从 Agent Skills 标准引入，用于兼容导出/其它框架；DeerFlow 明确将其作为兼容元数据，不据此过滤或拒绝工具（`skills/AGENTS.md`、prompt 里都写明了）；权限不能依赖 skill 文件，必须由 host 侧配置与授权保证。
- 同样 `required-secrets` 的注入也由运行上下文与 middleware 控制，不是 Skill 能自行索取的权限。

#### Q10：如果 Skill 不出现在模型上下文或 `/slash` 不生效，怎么排查？

**参考回答**（分层排查）：
1. 文件位置：public 在 `skills/public/<name>/SKILL.md`，用户 custom 在 `{DEER_FLOW_HOME}/users/<user_id>/skills/custom/<name>/SKILL.md`；确认 `SKILL.md` 是文件；
2. 校验：frontmatter 必填/字段名/name 规则/description 尖括号/长度/重复 YAML key；看 Capability Center diagnostics 或 Gateway logs；
3. 启用与隔离：`_skill_states.json` / `extensions_config.json` 是否 enabled；`legacy` 是否被用户的 custom 目录 shadow；Agent 的 `available_skills`/授权过滤；
4. 刷新：Reload skills / `POST /api/skills/reload`；确认活动 run 是否还在用旧 snapshot；
5. 模式：`deferred_discovery` 开启时 `<skill_index>` 只有名字，需要 `describe_skill`；确认 `describe_skill` 是否被 `skill:activate` 权限过滤；
6. `/slash`：名字是否 registry 规范名、是否有 `skill:activate` 权限、是否超过 1..16 引用限制、是否 disabled；
7. 沙箱侧：确认 provider 的技能投影/挂载与 `sync_agent_skills` 已执行，尤其受限子代理的 `SkillSandboxScope`。
