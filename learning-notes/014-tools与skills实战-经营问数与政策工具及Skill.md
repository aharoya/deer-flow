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
