# 008 - RAGFlow 与 LightRAG 知识库接入实现详解（从零开始）

> 整理日期：2026-12-23
> 依据：DeerFlow 当前工作区源码（`backend/packages/harness/deerflow/community/ragflow/`、`community/lightrag/`、`knowledge/`、`knowledge_scope.py`、`docs/CONFIGURATION.md`、`config.example.yaml`）。本文把英文 `CONFIGURATION.md` 的要点与真实代码实现逐层拆开，目标是：读完后你可以**独立完成 RAGFlow 或 LightRAG 的本地部署接入、配置、验证、排错**，并理解如果要自己复刻/扩展一套知识库接入需要做哪些事。

---

## 0. 全景：DeerFlow 接入一个外部知识库到底做什么

DeerFlow 不存储知识库文档，也不做向量化/索引；它只做 **只读检索 + 证据/引用**：

```text
用户提问
  │
  ▼
Lead Agent / 模型决定调用 knowledge_search 工具
  │
  ▼
community/ragflow 或 community/lightrag 的 knowledge_search_tool
  │  1) 读取 config.yaml 里 tools[].name=knowledge_search 的配置（base_url/api_key/参数）
  │  2) 校验知识库 scope（all / disabled / selected）
  │  3) 异步 HTTP 调用外部知识库检索 API
  │  4) 把外部响应规范化成证据模型（RetrievalHit / KnowledgeSource）
  │  5) 预算裁剪 + 生成 citation 链接 + 源证据 artifact
  ▼
返回给模型的文本（含 [citation:...] 链接）+ tool artifact（来源快照）
  │
  ▼
模型基于证据生成答案；前端展示可点击引用；后续可复盘证据
```

关键边界：

- **只读**：创建知识库、上传文档、解析切片、重建索引/图、删除文档都在 RAGFlow / LightRAG 系统中完成，DeerFlow 不提供这些操作工具（RAGFlow 的 catalog/document 接口仅用于给前端选库 UI 提供列表/校验）。
- **配置位置**：连接参数、API Key、检索参数写在使用它的 `tools[].name: knowledge_search` 条目上；`knowledge_base` 块只负责总开关和前端选库能力，不写 provider 连接参数。
- **只能配置一个 `knowledge_search`**：RAGFlow 与 LightRAG 的工具同名，DeerFlow 遇到重复工具名时保留**第一条**，所以必须二选一（把不需要的注释掉）。
- **凭证**：`api_key` 用 `$ENV_VAR` 引用，放 `.env`；日志/错误信息会做脱敏。

两种内置接入的定位差异：

| | RAGFlow | LightRAG |
| --- | --- | --- |
| 定位 | 多知识库/多数据集检索，支持选库/选文档 | 轻量、图+向量模式检索，单 workspace |
| 源码入口 | `community/ragflow/`（`tools.py` + `provider.py` 通用契约适配） | `community/lightrag/`（独立 legacy 工具） |
| 外部版本验证 | 代码注释标注针对 RAGFlow v0.26.4 / v0.27.0 验证 | 最低 v1.4.9；消费字段按 LightRAG v1.5.7 源码树交叉核对 |
| 是否支持前端选库/选文档 | 支持（catalog + documents + dataset_filter + document_filter） | 不支持（capabilities 只有 `search` + `sources`） |

---

## 1. 先理解 DeerFlow 的证据/引用模型（两套接入共用）

无论 RAGFlow 还是 LightRAG，最终都要产出统一的证据模型（`deerflow/knowledge/contract.py`）：

```python
class KnowledgeSource(BaseModel):
    provider: str          # "ragflow" 或 "lightrag"
    title: str             # 文档名/标题（真实来源）
    excerpt: str           # 实际检索到的文本片段（必须与 hit.content 对应）
    dataset_name: str | None = None
    url: HttpUrl | None = None      # 真实可访问 URL，禁止带账号密码
    page: int | None = None         # 真实页码（正整数）；无则不填

class RetrievalHit(BaseModel):
    content: str
    source: KnowledgeSource | None = None
    score: float | None = None
    depends_on: list[int] = []      # 证据依赖（可选）

class RetrievalResult(BaseModel):
    hits: list[RetrievalHit]
```

两个格式化函数：

- `knowledge/sources.py::format_result(result, max_chars_per_chunk=800, max_total_chars=8000)`：
  - 通用 provider 路径（LightRAG 及自定义 provider）使用；
  - 输出每条为 `[序号] [citation:标题](#knowledge-source-<hash>)` + 证据原文；
  - artifact 为 `{"knowledge_sources_version": 1, "knowledge_sources": [...]}`；
  - 会校验 `source.excerpt` 必须等于实际返回片段（不匹配时来源会被置空），预算裁剪按整条证据进行。
- RAGFlow 旧版/原生格式（`community/ragflow/formatting.py`）：
  - 使用 `[citation:N](#knowledge-<call_id>-<n>)` + `{"knowledge_sources": {"version": 1, "sources": [...]}}`；
  - sources 带 `dataset_id`、`document_id`、`chunk_id`（截断/脱敏）、`dataset_name`、`document_name`、`text`、`truncated`、`pages`；
  - 只有完整 locator 的 chunk 才能成为可点击来源，否则退回到通用 `format_result`。

模型只被允许引用工具返回的 citation 链接；不要把内部 chunk id/dataset UUID 暴露进模型可见文本。

---

## 2. RAGFlow 接入实现

### 2.1 文件分工

| 文件 | 职责 |
| --- | --- |
| `community/ragflow/client.py` | 极简异步 HTTP 客户端：`/api/v1/datasets`、`/api/v1/datasets/{id}/documents`、`/api/v1/retrieval`；错误分类与脱敏 |
| `community/ragflow/tools.py` | `_RAGFlowRetrievalSettings` 配置校验；数据集解析/allowlist/scope；文档过滤校验；按 embedding 模型分组、并发检索、合并结果；`knowledge_search_tool` 与 `list_knowledge_bases_tool` 注册；`knowledge_search()` 直接函数 |
| `community/ragflow/formatting.py` | `CAPABILITIES` 声明；`normalize_retrieval_result`（转 `RetrievalResult`）；`format_retrieval_result`（文本格式化）；`format_retrieval_sources`（原生引用快照/预算） |
| `community/ragflow/provider.py` | `RAGFlowKnowledgeProvider`：实现 `search`/`search_scoped`/`catalog`/`documents`，供通用 knowledge provider 契约和前端 catalog API 使用 |
| `community/ragflow/sources.py` | 子代理/批处理等场景的 RAGFlow 原生 source artifact 预算与转发 |
| `community/ragflow/AGENTS.md` | 该模块的额外规则（引用快照、文档校验等） |

测试命令：

```bash
cd backend
python -m pytest tests -q -k "ragflow"
```

### 2.2 配置字段（`tools[].name: knowledge_search` 上）

`_RAGFlowRetrievalSettings` 的真实定义（`tools.py`）：

| 字段 | 类型 | 默认 | 约束 | 说明 |
| --- | --- | --- | --- | --- |
| `base_url` | AnyHttpUrl | `http://localhost:9380` | 不允许内嵌 username/password | RAGFlow 服务地址；Docker/K8s 中要填 Gateway 容器可访问地址 |
| `api_key` | SecretStr | 无 | 运行时必须非空，建议 `$RAGFLOW_API_KEY` | 绑定在 RAGFlow 租户上的 API Key；缺失时工具返回错误并打一次 warning |
| `datasets` | list[str] \| null | `null` | 最多 100 个 ID；显式 `[]` 非法；每个 ID 1–256 字符、去重 | operator allowlist；省略表示检索该 API Key 可见的全部数据集 |
| `timeout` | float | `30` | `0 < timeout ≤ 600` | 单次 HTTP 超时（秒） |
| `page_size` | int | `8` | `1–100` | 全局返回 chunk 上限（多组合并后也受此限制） |
| `similarity_threshold` | float | `0.2` | `0–1` | 传给 RAGFlow `/retrieval` |
| `vector_similarity_weight` | float | `0.3` | `0–1` | 传给 RAGFlow `/retrieval` |
| `top_k` | int | `256` | `1–1024` | 传给 RAGFlow `/retrieval` 的候选数 |
| `max_chars_per_chunk` | int | `800` | `1–100000` | 每条证据给模型的最大字符数 |
| `max_total_chars` | int | `8000` | `1–1,000,000` | 所有证据总预算 |

校验细节：

- 整数/数字字段会拒绝布尔值（防止 `True` 被 Pydantic 转成 `1`）；
- `base_url` 校验禁止 URL 中带凭据；
- 配置读取来源：`get_app_config().get_tool_config("knowledge_search")`，解析 `model_extra`（即 `tools` 条目下除 `name/group/use` 外的字段）；
- 未配置 `knowledge_search`、配置校验失败、缺少 API key 都返回可读的 `Error: ...`，不会抛出到模型调用之外。

配置示例：

```yaml
tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.community.ragflow.tools:knowledge_search_tool
    base_url: http://localhost:9380
    api_key: $RAGFLOW_API_KEY
    datasets:                                  # 可选 allowlist；不要写 []
      - 0123456789abcdef0123456789abcdef
    timeout: 30
    page_size: 8
    similarity_threshold: 0.2
    vector_similarity_weight: 0.3
    top_k: 256
    max_chars_per_chunk: 800
    max_total_chars: 8000

  # 可选：让模型能查询知识库名称（不暴露 UUID）
  # - name: list_knowledge_bases
  #   group: knowledge
  #   use: deerflow.community.ragflow.tools:list_knowledge_bases_tool

knowledge_base:
  enabled: true
  scope_selection_enabled: true       # 可选：前端选库/选文件 UI
```

`.env`：

```dotenv
RAGFLOW_API_KEY=<RAGFlow 控制台/API 中该租户的 API Key>
```

### 2.3 RAGFlow HTTP 接口契约（DeerFlow 实际调用的部分）

`RAGFlowClient` 的行为：

- 基础地址：`base_url.rstrip("/") + "/api/v1"`；
- 请求头：`Authorization: Bearer <api_key>`、`Accept: application/json`；
- 每次调用新建 `httpx.AsyncClient`（通过 `asyncio.to_thread` 构造，避免阻塞事件循环），用完即关；
- 响应约定：HTTP 非 2xx 或 JSON 不可解析/非对象、或 `code != 0` 都转为异常：
  - `RAGFlowAPIError(code, message)`：业务 `code != 0` / HTTP 错误响应带 `code`；
  - `RAGFlowProtocolError`：无效 JSON、非对象、非预期结构、listing 超 100 页等；
  - `RAGFlowConnectionError`：超时/网络连接失败。
- 所有异常/错误消息中的 API Key 会被 `redact_secret` 脱敏；错误路径还会把 RAGFlow UUID 形态的 ID 替换为 `[DATASET_ID]`。

#### 接口 1：查询数据集列表

- 单 ID 查询（用于 allowlist / selected scope）：
  ```
  GET /api/v1/datasets?ids=<dataset_id>
  ```
  注意：代码刻意使用 `ids` 而不是 `id`，因为 RAGFlow 对不可访问/不存在的 `id` 过滤返回通用 `DATA_ERROR`，而 `ids` 过滤返回成功空列表，能区分“绑定缺失”与真实 API 错误。
- 全量分页（`datasets` 未配置时）：
  ```
  GET /api/v1/datasets?page=<page>&page_size=100
  ```
  - 最多翻 100 页（`_MAX_DATASET_PAGES`）；
  - 响应 `data` 必须是 list；总数读取 `total`，缺失则尝试 `total_datasets`；如果总数有效而实际取到的数量不足且返回空页，按协议错误处理；没有有效总数时以返回条数 < 100 作为结束。
- 消费的数据集字段（`_resolved_dataset`）：
  - `id`（必需，非空字符串）；
  - `name`（缺省显示 `"Unknown dataset"`）；
  - `chunk_count`（非负整数或缺失）；
  - `embedding_model`（必需，除非 `chunk_count == 0` 的空知识库——此时会跳过并日志 warning；可搜索却缺 embedding_model 则视为协议错误）。

#### 接口 2：查询某知识库的文档列表（`documents` 能力 / 文档过滤校验）

```
GET /api/v1/datasets/{dataset_id}/documents?page=<n>&page_size=<n>&ids=<doc_id>&ids=<doc_id>...
```

- `dataset_id` 在发 HTTP 前必须匹配 `[A-Za-z0-9_-]+`（防路径穿越/编码分隔符）；不合法直接 `ValueError`（不发射请求）；
- 文档过滤校验时每批最多 100 个 document ID（`_MAX_DOCUMENT_IDS_PER_REQUEST`）；
- 响应 `data.docs` 必须是 list；
- 校验选中文档：`id` 存在、`run == "DONE"`、`chunk_count` 是正整数；任一不满足则整个 selected scope 失败（返回错误让用户重选，不会悄悄放宽范围）。

#### 接口 3：检索

```http
POST /api/v1/retrieval
Content-Type: application/json
```

请求体（代码构造）：

```json
{
  "question": "用户查询",
  "dataset_ids": ["<dataset_id>", "..."],
  "page_size": 8,
  "similarity_threshold": 0.2,
  "vector_similarity_weight": 0.3,
  "top_k": 256
}
```

带选中文档过滤时额外加：

```json
{
  "document_ids": ["<doc_id>", "..."]
}
```

代码要求 `dataset_ids` 非空且每个都是非空字符串；`document_ids` 若提供也必须非空且元素非空。响应只接受 `data` 为对象。

RAGFlow 返回中被 DeerFlow 使用的字段（`formatting.py` 注释标注针对 v0.26.4 / v0.27.0 验证）：

- `data.chunks[]`：`content`（字符串）、`dataset_id`、`document_id`、`document_keyword`（文档名）、`similarity`（分数）、`id`（chunk id，原生快照使用）、`positions`（页码位置，原生快照提取页码用）；
- `data.doc_aggs[]`（或 map 形式）：`doc_id`、`doc_name`、`count`，用于补全文档名与“Matched documents”汇总；
- 每条 chunk 的 `dataset_id` 会映射回 operator 配置的数据集显示名 `dataset_names_by_id`（日志/模型不暴露内部 UUID）。

> 注意：RAGFlow 不同版本字段可能有差异；如果升级 RAGFlow，先跑 `tests -k "ragflow"` 并用真实响应验证上述字段。

### 2.4 一次 `knowledge_search` 的完整流程

1. **读取配置**（`_settings_or_error`）：校验 settings、确认 API key 存在；配置解析用 `asyncio.to_thread` 放到工作线程（`get_app_config` 每次会 stat/hash 配置文件）。
2. **解析 scope**（`_runtime_knowledge_scope`）：
   - 从 runtime context 的 `KNOWLEDGE_SCOPE_RUNTIME_KEY` 读取（Gateway 写入的 execution scope）；
   - `canonicalize_knowledge_scope` 校验结构；`mode == "disabled"` 直接返回 `Error: Knowledge search is disabled for this turn.`；非法 scope 返回错误。
   - 运行时只取 `execution_scope`（去掉 UI display 字段）。
3. **解析数据集**（`_resolve_datasets`）：
   - `mode == "selected"`：`dataset_ids` 必须都在 operator `datasets` allowlist 内（如果配置了 allowlist）；逐个通过 `ids=` 查询，任一缺失/不可访问 → 返回 `Error: The selected knowledge scope is no longer available; choose the knowledge bases again.`；
   - 无 selected、且未配置 allowlist：分页列出当前 API Key 可见所有数据集，按 id 去重；没有可用数据集 → 返回错误；
   - 配置了 allowlist 且没有 selected：逐个查询 allowlist ID；任何一项找不到/不可访问 → 返回 `The Nst/2nd/3rd... entry of knowledge_search.datasets was not found or is inaccessible; check config.yaml.`（日志记录具体 position/id/code，模型侧不暴露 ID）。
4. **文档过滤校验**（仅 `mode == "selected"` 且带 `document_filters`）：
   - 按 dataset 分组，每批 ≤100 个 ID 调 `list_documents`；
   - 任一文档缺失、`run != "DONE"` 或 `chunk_count <= 0` → 整个请求失败，返回让用户重新选择。
5. **按 embedding 模型分组**（`_group_scoped_datasets`）：
   - `chunk_count == 0` 的数据集跳过；
   - 分组键是 `(embedding_model, 是否有 document_ids)`——不同 embedding 空间的相似度不可直接比较，必须分组检索；
   - 同一组内合并 dataset_ids/document_ids。
6. **并发检索**（`_retrieve_dataset_groups`）：
   - 用信号量限制最多 **4 个并发请求**（`_MAX_PARALLEL_RAGFLOW_REQUESTS`）；
   - 每组调用 `client.retrieve(query, dataset_ids=..., page_size=settings.page_size, similarity_threshold=..., vector_similarity_weight=..., top_k=..., 可选 document_ids=...)`；
   - `asyncio.gather(..., return_exceptions=True)` 收集：**任意一组失败整次工具调用失败**（不静默丢弃部分范围）；全部成功后合并。
7. **合并多组结果**（`_merge_group_results`）：
   - 轮询交错（round-robin）各组的排名列表，保留每组内部排序；总 chunk 数截到 `page_size`；
   - 当超过 1 组时，**删除 `similarity` 字段**（不同 embedding 模型分数不可比）；
   - 汇总 `doc_aggs`：按合并后选中 chunk 的 `document_id` 顺序收集聚合项；`total` 求和。
8. **规范化与格式化**：
   - 工具入口 `_knowledge_search_entrypoint(query, runtime)` 传 `_source_artifact={}`；
   - `knowledge_search()` 若带 `_source_artifact`：优先 `format_retrieval_sources`（原生 RAGFlow citation）；
     - 只处理 `chunks[:100]`；
     - 要求 `dataset_id/document_id/chunk_id` 都是非空且 ≤256 字符的字符串，且 `dataset_id` 在本次解析的名字映射里，否则跳过该 chunk；
     - `source_id = f"{uuid4().hex}-{index}"`；链接 `[citation:N](#knowledge-<source_id>)`；
     - 文本截断遵循 `max_chars_per_chunk` / `max_total_chars`，超预算按完整条目丢弃（不截断已有 ID）；
     - `pages` 取 `positions` 中合法的页码（`positions[i][0]`，去重排序，1..1e6）；
     - artifact 记录 `knowledge_sources: {version: 1, sources: [...]}`；
     - 如果没有完整 locator 的 sources，则退回共享 `format_result(normalize_retrieval_result(...))`；
   - 非 artifact 路径：`format_retrieval_result` 把结果格式化成分段文本 `[i] dataset / document (score x.xx)\n内容` + `Matched documents: ...`；预算裁剪整体；API Key 在返回前脱敏。
9. **错误处理**（`_tool_error`）：
   - `RAGFlowAPIError` → `Error: <脱敏后的服务端 message>`；
   - `RAGFlowConnectionError` → `Error: Unable to connect to RAGFlow (<safe base_url>): ...`；
   - `RAGFlowProtocolError` → `Error: RAGFlow request failed: ...`；
   - 其他异常 → 固定 `Error: An unexpected RAGFlow retrieval error occurred; try again later.`，日志只记异常类型。

### 2.5 RAGFlow 的 scope / catalog / 前端选库

`formatting.py` 声明：

```python
CAPABILITIES = KnowledgeCapabilities(
    operations=frozenset({"search", "sources", "catalog", "documents", "dataset_filter", "document_filter"})
)
```

- `RAGFlowKnowledgeProvider`（`provider.py`）实现：
  - `search(query)` / `search_scoped(query, context)`：复用 `_resolve_datasets`、`_validate_document_filters`、`_group_scoped_datasets`、`_retrieve_dataset_groups`，最后 `normalize_retrieval_result` + `redact_strings`；
  - `catalog(context, page, page_size, search)`：列出当前 API key 可见/allowlist 限制的数据集，返回 `RetrievalCatalogItem(id, name, selectable=bool(embedding_model) and chunk_count != 0)`；按 name 做 `search` 过滤（`casefold` 子串）；
  - `documents(dataset_id, context, page, page_size, search)`：调用 `client.list_documents`（page/page_size，可选 `keywords`）；如果配置了 `datasets` allowlist 且 id 不在里面，直接 `FileNotFoundError`。
- 前端选库 UI 的生效条件（Gateway 侧）：
  - `knowledge_base.enabled: true`；
  - `knowledge_base.scope_selection_enabled: true`；
  - 配置的 provider 能力同时包含 `catalog` + `dataset_filter`（文件选择还要 `documents` + `document_filter`）；
  - 满足时 `/api/features` 与 `/api/knowledge/capabilities` 才会启用选择器；catalog API 路由把 provider 异常统一映射成 403/404/409/502/503，不泄露 provider 原始错误/凭据。
- 注意代码里有两层：
  - Agent 调用的 `knowledge_search` 工具是 `community/ragflow/tools.py` 里的 legacy `StructuredTool`（带 `metadata={"knowledge_capabilities": CAPABILITIES...}`）；
  - Gateway catalog/scope 与通用契约使用 `resolve_knowledge_provider` 对 RAGFlow 的特殊兼容返回 `RAGFlowKnowledgeProvider`；
  - 两者共享 `tools.py` 的解析/检索/校验逻辑与 `formatting.py` 规范化。

### 2.6 从零接入 RAGFlow 的操作步骤

1. **部署并初始化 RAGFlow**（在 DeerFlow 之外）：
   - 按 RAGFlow 官方文档部署服务（本地/Docker），确认版本与代码兼容（参考代码验证的 v0.26.4 / v0.27.0）；
   - 创建知识库（dataset）、上传文档并完成解析/切片（确保 `chunk_count > 0`、文档状态 `run == "DONE"`）；记录 dataset ID；
   - 获取租户 API Key。
2. **验证 Gateway 能访问 RAGFlow**（本地 `make dev` 可用 localhost；容器内用后端可达地址）：
   ```powershell
   # 只读验证（不要在日志/共享文档里泄露 key）
   Invoke-WebRequest -Uri 'http://localhost:9380/api/v1/datasets?page=1&page_size=1' `
     -Headers @{ Authorization = "Bearer $env:RAGFLOW_API_KEY" } -UseBasicParsing
   ```
   返回 JSON 的 `code` 应为 0，`data` 为 list。
3. **在 `.env` 设置 key**：
   ```dotenv
   RAGFLOW_API_KEY=...
   ```
4. **配置 `config.yaml`**（单条 `knowledge_search`，参考 2.2 示例；`knowledge_base.enabled: true`；想用前端选库再开 `scope_selection_enabled: true`）。
5. **重启 Gateway**（`make stop && make dev`；改动 `config.yaml` 有的字段可热重载，但工具/provider 解析与测试建议重启确认）。
6. **验证**：
   - 对话里问一个知识库中的问题，确认模型调用了 `knowledge_search`，回答带 `[citation:...]` 来源；
   - 在浏览器里点引用能打开来源对话框，看到 dataset/document 名与摘录；
   - 如有前端选库：确认出现 Knowledge 选择器并能选择数据集/文件；
   - 跑离线测试：`cd backend && python -m pytest tests -q -k "ragflow"`。
7. **常见问题**：
   - `Error: RAGFlow API key is not configured...`：`api_key` 没配或 `$RAGFLOW_API_KEY` 为空；
   - `Unable to connect to RAGFlow ...`：base_url 不可达/端口错/容器里 localhost 指向容器自身/超时；
   - `The 1st entry of knowledge_search.datasets was not found or is inaccessible`：allowlist 里第 1 个 dataset ID 不存在或该 API Key 无权访问；
   - `The selected knowledge scope is no longer available...`：选中的数据集/文档被删、无权限、或文档未解析完成/没有 chunk；重新选库或修复 RAGFlow；
   - `No relevant content found.`：不是错误，所有组无命中或数据集为空（`chunk_count==0` 的会被跳过）；检查解析状态/阈值/关键词；
   - 多组检索时没有 similarity 分数是预期行为（不同 embedding 空间不可比）；
   - `datasets: []` 校验失败：省略该字段表示全量；不允许显式空数组。

---

## 3. LightRAG 接入实现

### 3.1 文件分工

| 文件 | 职责 |
| --- | --- |
| `community/lightrag/client.py` | 极简异步 HTTP 客户端：只读 `POST /query/data`；API key 放 `X-API-Key`；错误分类；检测 v1.4.8 旧响应 |
| `community/lightrag/tools.py` | `_LightRAGRetrievalSettings` 配置校验；`_search`；`knowledge_search_tool` 注册与 scope 检查；`knowledge_search(query)->str` 兼容函数 |
| `community/lightrag/formatting.py` | `CAPABILITIES`（只有 `search` + `sources`）；`normalize_retrieval_result`（chunks + references → 通用证据）；`query_excerpt`（按查询词提取片段）；legacy 文本格式化 |

测试命令：

```bash
cd backend
python -m pytest tests -q -k "lightrag"
```

### 3.2 配置字段（`tools[].name: knowledge_search` 上）

`_LightRAGRetrievalSettings` 真实定义：

| 字段 | 类型 | 默认 | 约束 | 说明 |
| --- | --- | --- | --- | --- |
| `base_url` | AnyHttpUrl | `http://localhost:9621` | 不允许 URL 带 username/password | LightRAG 服务地址（Gateway 可达） |
| `api_key` | SecretStr \| null | 无 | 可空；空白视为未配置 | LightRAG 开启鉴权时发送 `X-API-Key`；可信内网未开启鉴权可省略 |
| `mode` | Literal | `mix` | `naive` / `local` / `global` / `hybrid` / `mix` | 检索策略；**拒绝 `bypass`**（bypass 绕过索引直接回答，违背只读检索工具目标） |
| `timeout` | float | `30` | `0 < timeout ≤ 600` | HTTP 超时秒数 |
| `top_k` | int | `60` | `1–1000` | 实体（local）/关系（global）召回上限；LightRAG 服务端也限制 1000 |
| `chunk_top_k` | int \| null | `null` | `1–1000` 或 null | 重排后保留的文本 chunk 上限；不传则用服务端默认 |
| `max_chars_per_chunk` | int | `800` | `1–100000` | 每条证据给模型的最大字符数 |
| `max_total_chars` | int | `8000` | `1–1,000,000` | 总预算 |

校验细节：拒绝布尔值冒充数字、拒绝 base_url 内嵌凭据；`api_key` 缺失不报错（LightRAG 可无鉴权），但在非可信网络请开启鉴权。

配置示例：

```yaml
tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.community.lightrag.tools:knowledge_search_tool
    base_url: http://localhost:9621
    api_key: $LIGHTRAG_API_KEY       # 可信内网无鉴权可省略
    mode: mix
    timeout: 30
    top_k: 60
    chunk_top_k: 8                   # 可选
    max_chars_per_chunk: 800
    max_total_chars: 8000

knowledge_base:
  enabled: true
  # scope_selection_enabled: true   # 无效：LightRAG 不声明 catalog/dataset_filter
```

### 3.3 LightRAG 版本要求与 HTTP 契约

- **最低版本 v1.4.9**：
  - v1.4.8 已有 data-retrieval endpoint，但返回的是扁平 `{entities, relationships, chunks, metadata}`，没有 `status`/`data` envelope 和 citation 字段；
  - v1.4.9 引入了 `status`/`data` envelope 与 chunk `file_path`/`reference_id` 等引用字段；
  - 代码注释说明消费字段（`chunks[].content/file_path/chunk_id/reference_id` 与 `references[].reference_id/file_path`）与 **LightRAG v1.5.7** 源码树交叉核对过。
- 请求：
  ```
  POST {base_url}/query/data
  Accept: application/json
  X-API-Key: <api_key>   （仅配置了 api_key 时）
  Content-Type: application/json

  {
    "query": "检索文本",
    "mode": "mix",
    "top_k": 60,
    "chunk_top_k": 8        // 仅 chunk_top_k 非 None 时发送
  }
  ```
- 响应要求：
  - 必须是 JSON 对象；
  - `status == "success"`，`data` 必须是对象；否则抛错：
    - 如果 `status != success` 且 payload 含 `chunks` 或 `entities` → 判定为 **v1.4.8 旧格式**，提示升级到 v1.4.9+；
    - HTTP 404 → 提示 `LightRAG data-retrieval endpoint not found; check base_url or upgrade LightRAG to v1.4.9 or newer.`；
    - 其他 HTTP 错误：从 `message` 或 FastAPI `detail`（字符串或 pydantic 校验项列表取 `msg`，去掉 `Value error, ` 前缀）提取信息并脱敏；取不到则返回稳定协议错误；
    - 超时/请求错误分别映射为 `LightRAGConnectionError` / `LightRAGProtocolError` / `LightRAGAPIError`；
  - 代码**只使用 `data`**，传给 `normalize_retrieval_result` 处理 `chunks` 与 `references`。
- 不调用 LightRAG 的图实体/关系输出（`entities`/`relationships` 会被丢弃）：LightRAG 的 `mode` 已经完成图+向量排序，DeerFlow 只保留排好序的文本 chunks，保持与 RAGFlow 一致的引用形态和紧凑预算。

### 3.4 结果规范化与引用

1. **取引用映射**（`formatting.py::_reference_file_paths`）：
   - `data.references[]` 中每项 `reference_id`（str）+ `file_path`（非空 str），建 `reference_id -> file_path` 映射（首次出现为准）。
2. **遍历 `data.chunks[]`**：
   - 只接受 mapping；`content` 必须是字符串且 strip 后非空；
   - `content = content.strip()[:100000]`；
   - 如果传入 `query` 与 `excerpt_chars`，用 `query_excerpt` 做**查询相关片段提取**：
     - 若长度 ≤ 预算，原样保留；
     - 否则提取查询词（中文按 bigram，英文/数字按词），找覆盖最多不同查询词的最短窗口，前后加 `…`，尽量落在行/句边界；没有匹配词时退回截头。
   - 文档标题：优先 `chunk.file_path`，否则用 `references[chunk.reference_id]`；空或 `unknown` / `unknown_source` / `unknown document`（大小写不敏感）时不给 `KnowledgeSource`（只返回无来源 content）；
   - `KnowledgeSource(provider="lightrag", title=..., excerpt=content)`；`score` 不设置（LightRAG data 响应中没有可用的 chunk score 字段，不在 DeerFlow 侧猜测）。
3. **工具输出**：
   - `knowledge_search` 入口（`_knowledge_search_entrypoint`）：
     - 先从 runtime context 取 `KNOWLEDGE_SCOPE_RUNTIME_KEY`，`validate_scope_capabilities(scope, CAPABILITIES)`：
       - `CAPABILITIES = {"search", "sources"}`；
       - `scope.mode == "disabled"` → `Error: Knowledge retrieval is disabled for this turn.`；
       - `scope.mode == "selected"`（含 dataset/document 过滤）→ `validate_scope_capabilities` 抛出 ValueError → 返回 `Error: LightRAG does not support the selected knowledge scope.`；
       - 无 scope 或 `mode == "all"` 可正常检索；LightRAG 永远搜索部署的单一 indexed workspace。
     - `_search(query, with_sources=True)`：调 `/query/data` → 脱敏 → `normalize_retrieval_result(..., query=query, excerpt_chars=settings.max_chars_per_chunk)` → `format_result(normalized, max_chars_per_chunk=..., max_total_chars=...)`，返回 `(content, artifact)`；
     - artifact 是 `knowledge_sources_version: 1` + `knowledge_sources`（见 1. 通用证据模型）。
   - 兼容的 `knowledge_search(query)` 直接函数是文本-only：用 `format_retrieval_result` 输出 `[i] 文档名\n内容` + `Matched documents: ...`，超总预算追加 `… (response truncated)`（内部 chunk/reference ID 永不输出）。
4. **错误与脱敏**：返回给模型的错误文本中的 API Key 会被 `redact_secret` 替换；日志只记异常类型/base_url（脱敏）。

### 3.5 从零接入 LightRAG 的操作步骤

1. **部署 LightRAG v1.4.9+ 并建好索引**（在 DeerFlow 之外）：
   - 启动 LightRAG server（默认常见端口 9621，以实际部署为准）；
   - 通过 LightRAG 自身工具/API 上传文档并完成索引/图构建（DeerFlow 不负责插入/索引）；
   - 如服务暴露到非可信网络，开启 API Key 认证；记录 base_url 与 key。
2. **验证服务与版本**：确认 `POST {base_url}/query/data` 存在且返回 `status: success` + `data` envelope；如果返回扁平 `{entities, relationships, chunks, metadata}` 说明版本低于 v1.4.9，需要升级；如果 404 检查 base_url/版本。
3. **配置 `.env`**（如启用鉴权）：
   ```dotenv
   LIGHTRAG_API_KEY=...
   ```
4. **配置 `config.yaml`**：只保留 LightRAG 的 `knowledge_search` 条目（把 RAGFlow 条目注释掉；重名保留第一个会坑你），按 3.2 示例填写；`knowledge_base.enabled: true` 可开启知识能力（但前端选库 UI 不会出现，因为 capabilities 无 catalog/dataset_filter）。
5. **重启 Gateway**（`make stop && make dev`）。
6. **验证**：
   - 对话里问一个索引中的问题，确认调用 `knowledge_search`、答案带 `[citation:...]` 链接；
   - 点击引用可看到来源标题（`file_path`）与摘录；
   - `cd backend && python -m pytest tests -q -k "lightrag"`。
7. **常见问题**：
   - `LightRAG data-retrieval endpoint not found; check base_url or upgrade LightRAG to v1.4.9 or newer.`：端口/路径错或版本过旧；
   - `LightRAG server response predates v1.4.9...`：响应是旧扁平结构，升级 LightRAG；
   - `Error: LightRAG does not support the selected knowledge scope.`：不要对 LightRAG 使用选库/选文件（scope selected）；清除前端选择或改用 RAGFlow；
   - `Unable to connect to LightRAG ...`：base_url 不可达/容器里 localhost 错/超时；
   - 短查询报服务端可读错误：LightRAG 服务端有最小长度校验，换更具体的问题；
   - 返回无来源只有文本：chunk 的 `file_path` 为空且 references 没有对应 `reference_id`，或标题为 `unknown*`；检查 LightRAG 索引中的文件路径元数据；
   - 文档切片很长被截断：DeerFlow 会优先保留覆盖查询词的片段（`max_chars_per_chunk` 控制）；可调大该值或调小 LightRAG 侧 chunk 大小。

---

## 4. 两者横向对比与选型

| 维度 | RAGFlow | LightRAG |
| --- | --- | --- |
| 外部服务版本 | 代码注释验证 v0.26.4 / v0.27.0（升级后需回归测试） | ≥ v1.4.9；消费字段按 v1.5.7 源码核对 |
| 配置必填 | `api_key` 必须；`base_url`、`datasets` 可选 | `base_url` 可选默认 9621；`api_key` 可选（无鉴权时） |
| 支持的 scope | `all` / `disabled` / `selected`（dataset + document 过滤） | `all` / `disabled`；`selected` 返回错误 |
| 前端选库 UI | 支持（`knowledge_base.scope_selection_enabled` + catalog/document 能力） | 不支持 |
| 多知识库 | 支持多 dataset；按 embedding 模型分组、最多 4 路并发、轮询合并、多组隐藏分数 | 单 index workspace |
| 额外工具 | `list_knowledge_bases` 可列出名称 | 无 |
| 检索接口 | `POST /api/v1/retrieval` | `POST /query/data` |
| 生成方式 | 纯检索（不做 LLM 生成） | 纯检索（`/query/data` 不生成；`bypass` 被拒绝） |
| 图/关系结果 | 无 | 丢弃 entities/relationships，只保留 chunks |
| 引用格式 | 原生 `knowledge_sources`（uuid 形状 source id + `#knowledge-...`；不完整时退回共享格式） | 共享 `knowledge_sources_version: 1`（hash source id + `#knowledge-source-...`） |
| 错误信息 | 业务/连接/协议三类 + UUID/Key 脱敏 | 业务/连接/协议三类 + Key 脱敏 + 旧版本检测 |

选型建议：

- 需要**多租户/多知识库/选文件/浏览 catalog**：选 RAGFlow；
- 已有 LightRAG 部署、单 workspace 够用、希望利用图+向量混合模式排序文本切片：选 LightRAG；
- 两者都必须配合部署外部服务；DeerFlow 本身不改文档摄入流程；
- 如果未来接入其他知识库（如百炼），不要往 core 里硬编码，优先按 `deerflow.knowledge` 的 `RetrievalProvider` 契约做扩展（见 007）。

---

## 5. 如果你要自己从零实现一套接入（复刻/新增）

> **先理清命名**：
> - 本文第 2、3 节是**使用仓库已有的 RAGFlow / LightRAG 接入**，只需要部署外部服务 + 改 `config.yaml`，不用写代码。
> - 本节讲的是**新增一套知识库接入代码**，与 [007](007-deerflow-knowledge-rag与百炼知识库接入.md) 的关系：
>   - **本节的路径 A = 007 的路径 A**：写扩展 `RetrievalProvider`（推荐，适合新接入百炼等外部知识库）。
>   - **本节的路径 B ≠ 007 的路径 B**：本节的路径 B 是「改 DeerFlow 核心，做成内置 `community/<provider>` 工具」（只有给上游贡献或维护 fork 才用）；007 的路径 B 是「把问答/检索能力包成 MCP 或自定义 ModelTool」（不写 knowledge provider）。
> - 如果你只是要把百炼问答应用接进来，不需要走本节路径 B，按 007 路径 B 即可。

### 路径 A：新外部知识库 → 写扩展 `RetrievalProvider`（推荐；与 007 路径 A 相同）

参考 [007 - 百炼接入](007-deerflow-knowledge-rag与百炼知识库接入.md) 与 `examples/deerflow-extension-knowledge`。步骤：

1. **实现契约**（`deerflow.knowledge`）：
   - `capabilities = KnowledgeCapabilities(operations={"search", "sources"})`（仅检索）或增加 `catalog`/`documents`/`dataset_filter`/`document_filter`；
   - `async def search(query) -> RetrievalResult`（或 `search_scoped`）；
   - 如声明 `catalog`/`documents`，实现对应 async 方法；
   - 保证 `KnowledgeSource.excerpt` 与 `RetrievalHit.content` 一致，不编造 URL/页码。
2. **HTTP 客户端**：`httpx.AsyncClient`（超时、TLS 构造尽量离事件循环）；错误分类；所有日志/错误脱敏。
3. **注册扩展**：`@extension(api="0.2.7", name="my-provider")` 的 `install(registry, config)` 调 `registry.knowledge_provider("myprov", MyProvider(config))`；名称需匹配 `[a-z][a-z0-9_-]{0,63}` 且不能用 `ragflow`/`lightrag`。
4. **配置**：
   ```yaml
   plugins: [...]
   knowledge_base:
     enabled: true
     scope_selection_enabled: true   # 只有实现 catalog+dataset_filter 才生效
   tool_groups:
     - name: knowledge
   tools:
     - name: knowledge_search
       group: knowledge
       use: deerflow.knowledge.tools:knowledge_search_tool
       provider: myprov
   ```
5. **测试**：用 `httpx.MockTransport` 覆盖成功/空结果/429/5xx/畸形 payload/凭据脱敏；跑 `scripts/check_extension.py`、安装并重启 Gateway 验证。

### 路径 B：把新知识库做成 DeerFlow 内置 `community/<provider>` 工具（仅维护/贡献 core；与 007 路径 B 不同）

如果希望直接贡献到 DeerFlow core（不推荐给普通二次开发；优先扩展），按以下组件拆分：

1. `client.py`：只封装本 provider 需要的只读 HTTP API；错误分类（API/Connection/Protocol）；响应结构校验；超时；脱敏；构造 client 时注意事件循环（RAGFlow 使用 `asyncio.to_thread` 创建 `httpx.AsyncClient`）。
2. `settings` Pydantic model：字段类型/默认值/范围/布尔拒绝/URL 无凭据；从 `tools[].name: knowledge_search` 的 `model_extra` 读取；缺失必需 key 时返回可读错误而不是抛栈。
3. `normalize` 函数：外部响应 → `RetrievalResult`/`KnowledgeSource`（RAGFlow 用 `doc_aggs` 补文档名；LightRAG 用 `references` 补 `file_path`）。
4. 格式化：优先复用 `knowledge/sources.py::format_result`（共享 citation/预算/artifact）；只有需要原生 locator 快照时才像 RAGFlow 一样写 `format_retrieval_sources`。
5. 工具注册：
   ```python
   knowledge_search_tool = StructuredTool.from_function(
       coroutine=_knowledge_search_entrypoint,
       name="knowledge_search",
       response_format="content_and_artifact",
       metadata={"knowledge_capabilities": CAPABILITIES.model_dump(mode="json")},
   )
   ```
   并在入口读取 runtime context 的 `KNOWLEDGE_SCOPE_RUNTIME_KEY` 校验 scope（参考 LightRAG 的 `validate_scope_capabilities` 或 RAGFlow 的 scope 解析）。
6. `formatting.py` 声明 `CAPABILITIES`（决定 `/api/features` 与 scope admission 看到的能力）。
7. 测试：monkeypatch / `httpx.MockTransport` 模拟外部响应（离线），覆盖成功、空 chunks、超预算、缺字段、API 错误、429、连接超时、凭据脱敏、scope 拒绝、多组 embedding 合并（RAGFlow）等。
8. 文档：更新 `docs/CONFIGURATION.md`（或本中文笔记）、`config.example.yaml` 注释；遵循 `community/AGENTS.md` 规则（先校验响应再规范化、禁止 raw payload fallback、HTTPX client 离循环构造、测试用真实工具+离线 transport、日志不含凭据/查询/负载）。

---

## 6. 源码与文档索引（便于对照阅读）

- RAGFlow：
  - [client.py](../backend/packages/harness/deerflow/community/ragflow/client.py)
  - [tools.py](../backend/packages/harness/deerflow/community/ragflow/tools.py)
  - [formatting.py](../backend/packages/harness/deerflow/community/ragflow/formatting.py)
  - [provider.py](../backend/packages/harness/deerflow/community/ragflow/provider.py)
  - [sources.py](../backend/packages/harness/deerflow/community/ragflow/sources.py)
  - [AGENTS.md](../backend/packages/harness/deerflow/community/ragflow/AGENTS.md)
  - 英文配置文档：`backend/docs/CONFIGURATION.md` 的「RAGFlow Knowledge Retrieval」
  - 配置示例：`config.example.yaml` 中 RAGFlow 注释段
- LightRAG：
  - [client.py](../backend/packages/harness/deerflow/community/lightrag/client.py)
  - [tools.py](../backend/packages/harness/deerflow/community/lightrag/tools.py)
  - [formatting.py](../backend/packages/harness/deerflow/community/lightrag/formatting.py)
  - 英文配置文档：`backend/docs/CONFIGURATION.md` 的「LightRAG Knowledge Retrieval」
  - 配置示例：`config.example.yaml` 中 LightRAG 注释段
- 通用知识层：
  - [contract.py](../backend/packages/harness/deerflow/knowledge/contract.py)
  - [providers.py](../backend/packages/harness/deerflow/knowledge/providers.py)
  - [tools.py](../backend/packages/harness/deerflow/knowledge/tools.py)
  - [sources.py](../backend/packages/harness/deerflow/knowledge/sources.py)
  - [knowledge_scope.py](../backend/packages/harness/deerflow/knowledge_scope.py)
  - `backend/docs/KNOWLEDGE.md`、`docs/guide/knowledge-retrieval.md`
- 相关笔记：[007 - Knowledge/RAG 与百炼接入（核对版）](007-deerflow-knowledge-rag与百炼知识库接入.md)、[006 - 光伏 AI 业务助手落地方案](006-光伏AI业务助手落地方案.md)

---

## 7. 补充（2026-12-24）：示例定位、Provider/Tool 关系与扩展安装注册机制

### 7.1 示例与参考代码怎么选

| 路径 | 定位 | 内容/用途 |
| --- | --- | --- |
| `examples/deerflow-extension-knowledge/` | **最小离线 demo** | 只有约 52 行 `__init__.py` 的 `SyntheticKnowledgeProvider`（完整原文见 8.1），数据写死在内存，无 HTTP/鉴权/配置校验；用来理解契约模型、`search`/`search_scoped`/`catalog`/`documents` 签名和 `registry.knowledge_provider` 注册方式 |
| `examples/deerflow-extension-weknora/` | **完整扩展范本（推荐参考）** | 真实只读知识库扩展：`provider.py` 实现六种只读操作（search/sources/catalog/documents/dataset_filter/document_filter），`config.py` 有完整 Pydantic 配置校验、按用户/Agent/知识库范围约束权限，带离线测试与 VALIDATION 记录 |
| `examples/deerflow-extension-lightrag/` | 扩展示例 | 展示 LightRAG 实体关系检索（`relations_search` 能力） |
| `community/ragflow/` | **DeerFlow 核心内置实现**（不是 extension） | `client.py` + `tools.py` + `formatting.py` + `provider.py` + `sources.py`，完整展示多知识库、scope、文档过滤、原生引用快照 |
| `community/lightrag/` | 核心内置实现（不是 extension） | `client.py` + `tools.py` + `formatting.py`，单 workspace 只读检索工具 |

结论：
- 为百炼写扩展：先看 `deerflow-extension-knowledge` 理解契约，再照 `deerflow-extension-weknora` 的目录/配置/权限/测试结构写真实实现。
- 看核心内置接入：参考 `community/ragflow`、`community/lightrag`，但不要把百炼代码写进这些 core 目录（除非给上游贡献或维护 fork）。

### 7.2 为什么 RAGFlow 和 LightRAG 的实现结构不同

| 维度 | RAGFlow | LightRAG |
| --- | --- | --- |
| 能力需求 | 多 dataset、catalog、documents、dataset/document filter、前端选库、原生来源快照 | 单 workspace、只读检索；没有多库/选库需求 |
| 实现文件 | `client.py`、`tools.py`、`formatting.py`、`provider.py`、`sources.py` | `client.py`、`tools.py`、`formatting.py`（**没有 `provider.py`**） |
| Provider 契约 | 有 `RAGFlowKnowledgeProvider`（`provider.py`），实现 `search`/`search_scoped`/`catalog`/`documents`，供 Gateway catalog/scope 路由和 `knowledge/providers.py` 的 RAGFlow 兼容分支使用 | 无 provider 类；`tools.py` 的 `knowledge_search_tool` 自己读配置、调 `/query/data`、校验 scope、规范化/格式化 |
| Agent 实际入口 | `config.yaml` 的 `tools[].use` 指向 `deerflow.community.ragflow.tools:knowledge_search_tool`（legacy 工具入口），与 provider 适配器共享 helper | `tools[].use` 指向 `deerflow.community.lightrag.tools:knowledge_search_tool`，工具对象带 `metadata={"knowledge_capabilities": CAPABILITIES}` |
| capabilities | `{"search","sources","catalog","documents","dataset_filter","document_filter"}` | `{"search","sources"}`；`selected` scope 会被拒绝 |
| 引用 | 原生 RAGFlow `knowledge_sources`（source id 形如 `call_id-index`，链接 `#knowledge-...`），无完整 locator 时退回通用 `format_result` | 通用 `KnowledgeSource` + `format_result`（`knowledge_sources_version: 1`，链接 `#knowledge-source-<hash>`） |
| 历史/演进原因 | 功能更复杂，同时保留 legacy 工具路径并补了通用 provider 适配 | 更简单的只读工具，沿用早期独立 tool 形态 |

要点：
- **有没有 `provider.py` 不是接入是否“正确”的标准**；统一层是 `knowledge/` 的契约模型、能力协商、scope 与证据格式化，两种实现都产出 `RetrievalResult`/`KnowledgeSource`。
- RAGFlow 的 `RAGFlowKnowledgeProvider` 主要是给 Gateway catalog/选库等通用 provider 消费者用的兼容适配；Agent 调用的仍是 `community/ragflow/tools.py` 的 `knowledge_search_tool`。
- 新接入外部知识库（如百炼）应写 **provider 扩展**，不要照 LightRAG 只写一个独立 tool。

### 7.3 “Provider 是新版、Tool 是老版”要准确理解

更准确的说法：

- **Provider（`RetrievalProvider` + `registry.knowledge_provider` + extension-api 0.2.7）是新的、统一推荐的知识库接入契约**：把“知识库检索后端”抽象成能力对象；`knowledge/` 的通用工具、scope/catalog 路由、证据/引用/预算、子代理转发都建立在它之上。
- **Tool 不是被淘汰的东西**，而是模型真正调用的接口形式：
  - 新的推荐架构里，模型仍然调用通用 `knowledge_search_tool`（`deerflow.knowledge.tools:knowledge_search_tool`）；这个工具本身只是薄壳，它会按 `tools[].provider` 找到 provider 并调用。
  - 旧的 built-in 实现（LightRAG、RAGFlow 的 legacy 工具入口）是“**自己写一个完整的 knowledge_search 工具**”的形态，它们早于通用 provider 契约；LightRAG 没有 provider，RAGFlow 是“legacy tool + provider 兼容适配”并存。
  - 非“检索型”集成仍然用 tool 形式：例如百炼问答 Chat、百炼/第三方 MCP、自定义 `ModelTool`，它们不实现 `RetrievalProvider`，只作为 Agent 工具（007 路径 B / 示例 `deerflow-extension-retrieval`、`bookmarks` 的 PluginContribution tools）。

一句话：**Provider 是“知识库检索后端”的新契约；Tool 是“模型可调用能力”的统一入口形式。新知识库应实现 Provider，让通用 knowledge_search 工具来调；只有问答/MCP/非检索类能力才直接写 Tool。**

### 7.4 扩展的 install 与启动加载逻辑

以 `examples/README.md`、`extensions/manager.py`、`extensions/loader.py` 为依据。

#### 包需要提供什么

- `pyproject.toml`：
  ```toml
  [project]
  name = "deerflow-extension-bailian"
  dependencies = [
    "deerflow-extension-api>=0.2.7,<0.3",
    "deerflow-harness>=2.1,<3",
  ]

  [project.entry-points."deerflow.extensions"]
  bailian-knowledge = "deerflow_extension_bailian:install"
  ```
- 入口函数用装饰器标记 API 版本：
  ```python
  @extension(api="0.2.7", name="bailian-knowledge")
  def install(registry, config):
      if not registry.knowledge_provider("bailian", BailianKnowledgeProvider(dict(config))):
          raise RuntimeError("Host does not support knowledge provider registration")
  ```
- `deerflow-extension.json`：Capability Center 展示用描述（title/description/usage/locales），不是安装入口；入口点在 `pyproject.toml` 的 `deerflow.extensions`。
- 目录结构建议：`__init__.py`（install）、`provider.py`、`client.py`、`config.py`、`formatting.py`、`deerflow-extension.json`、`tests/`。

#### `make extension-install SOURCE=...` 做了什么（`ExtensionManager.install`）

1. **信任确认**：若未传 `--yes`，CLI 要求确认（扩展以 Gateway 权限运行）；本地目录还会校验不含符号链接/junction。
2. **本地目录 → 快照**：复制到 `backend/extensions/sources/<distribution>/`（忽略 `.git`、`.venv`、`venv`、`__pycache__`、`*.pyc`）。本地扩展不是可编辑安装；修改源码后需要 `make extension-upgrade SOURCE=...` 重新复制。
3. **依赖事务**：先快照 `backend/pyproject.toml`、`backend/uv.lock`；执行 `uv add --project backend --group extensions --no-workspace --no-sync -- <source>`，把包加入 `backend/pyproject.toml` 的 `extensions` 依赖组并更新 `uv.lock`；同步环境。
4. **校验入口点**：从已安装包元数据发现 `deerflow.extensions` entry point（`name`、`use`），并与本地包元数据比对一致。
5. **写 `config.yaml` 的 `plugins:`（最后一步）**：通过 YAML 解析边界原位重写块，添加：
   ```yaml
   plugins:
     - name: bailian-knowledge
       package: deerflow-extension-bailian
       use: deerflow_extension_bailian:install
       enabled: true
       required: false
       config: {}
   ```
   `upgrade` 时保留原来的 `enabled` 与 `config`；不覆盖相邻配置/重复键检查。
6. **回滚**：任何步骤失败恢复 `pyproject.toml`/`uv.lock`、删除新快照（升级时恢复旧快照）、恢复配置与同步环境；整个操作由管理锁串行化；不改写并发外部编辑。
7. **需要重启 Gateway**：插件只在启动时加载一次。

#### Gateway 启动时 `load_extensions(specs)` 做什么

1. 读取 `config.yaml` 的 `plugins:` 为 `ExtensionSpec`（`use`、`enabled`、`required`、`config`、`table_prefix` 等）；`enabled: false` 跳过（但 `table_prefix` 仍先注册，供 Alembic 过滤扩展表）。
2. 对每个启用项：`resolve_variable(spec.use)` 导入模块并取 `install` 函数；
3. 校验可调用；校验 `@extension(api=...)` 写入的 `__deerflow_api__` 与宿主 `extension-api` 版本兼容；
4. `mark = registry.mark()`；调用 `install(registry, _frozen_config(spec.config))`：
   - 扩展调用 `registry.knowledge_provider(name, provider)`；
   - 注册时校验名字（`[a-z][a-z0-9_-]{0,63}`，保留名 `ragflow`/`lightrag`，禁止重复）、调用 `validate_provider` 检查 `KnowledgeCapabilities` 与 async 方法；
5. 若 `install()` 抛异常：`registry.rollback_to(mark)`；`required: true` → 抛 `ExtensionLoadError` 启动失败；`required: false` → 记录诊断并跳过（fail-open）；
6. 全部加载完构造不可变 `LoadedExtensions`（包含 `knowledge_providers` 等），绑定到 Gateway state 和每个 run 的扩展快照；读取 `deerflow-extension.json` 文档用于 Capability Center；
7. 日志打印 `Extensions loaded: N/M (...)`。

#### 已有 RAGFlow / LightRAG 是怎么“注册”的

它们**不走 extension 安装，也没有 `plugins:` 条目**：

- 属于 DeerFlow core 的 `deerflow.community` 模块；
- 在 `config.yaml` 的 `tools:` 里写 `use: deerflow.community.ragflow.tools:knowledge_search_tool` 或 `deerflow.community.lightrag.tools:knowledge_search_tool` 就启用（属于普通工具配置）；
- 工具加载器按 `use` 路径直接导入对应 `StructuredTool`；capabilities 来自 `formatting.CAPABILITIES` 或 tool 的 `metadata["knowledge_capabilities"]`，供 `get_knowledge_capabilities`/scope 准入使用；
- RAGFlow 的 `RAGFlowKnowledgeProvider` 由 `resolve_knowledge_provider` 特殊兼容分支返回（用于 catalog/scope 等通用 provider 消费者）；LightRAG 没有 provider 类，只有 tool；
- `knowledge_base` 块只控制知识能力/选库 UI 的总开关，连接配置在 `tools[]` 条目上；
- RAGFlow 与 LightRAG 的工具同名，重复时保留第一个，所以只能启用一个。

### 7.5 Provider vs Tool 对照

| | **Provider（`RetrievalProvider`）** | **Tool（`StructuredTool`）** |
| --- | --- | --- |
| 职责 | 知识检索后端：`capabilities` + async `search`（可选 `search_scoped`/`catalog`/`documents`/`entries_search`/`relations_search`） | 模型可调用的工具函数（入参通常 query，返回文本/artifact） |
| 注册/启用 | 扩展 `install()` 中 `registry.knowledge_provider(name, provider)`；配置 `tools[].provider: name` 绑定通用 `knowledge_search` 工具 | 配置 `tools[].use` 指向模块/工具对象；或扩展注册 `ModelTool`/全功能插件工具 |
| 调用链 | Agent → `deerflow.knowledge.tools:knowledge_search_tool` → `providers.search_provider()` → provider | Agent → 工具自身 `coroutine`（自己处理配置/HTTP/scope/格式化） |
| Scope/选库 | 自动参与 capability 协商、scope 校验、catalog/documents API 与前端选择器 | 需自己读 runtime context 校验 scope；无自动 catalog/选择器（legacy） |
| 引用/证据 | 自动走 `sources.py` 通用证据/预算/citation；也可自行定制 artifact 但要符合校验 | 自己决定返回格式；想用原生引用 UI 仍需输出合规 `knowledge_sources` envelope |
| 适用 | 新接入外部知识库（如百炼检索接口），推荐 | 问答接口（百炼 Chat）、MCP、非检索类专家工具；或历史内置实现（LightRAG） |
| 例子 | `examples/deerflow-extension-knowledge`、`examples/deerflow-extension-weknora`、`RAGFlowKnowledgeProvider` | `community/lightrag/tools.py`、`community/ragflow/tools.py`（Agent 入口）、`examples/deerflow-extension-retrieval` 的 `ModelTool` |

### 7.6 百炼接入的最终目录建议

1. 新建独立扩展仓库/目录（放在 DeerFlow 仓库之外，例如 `D:\projects\ideaProjects\deerflow-extension-bailian\` 或公司私有 Git 仓库），结构参考 `examples/deerflow-extension-weknora`。
2. **不要**放到 `backend/packages/harness/deerflow/community/bailian/`（那是改核心，008 路径 B，仅上游贡献/维护 fork 时用）。
3. **不要**手改 `backend/extensions/sources/`（扩展管理器管理的安装快照）。
4. 安装流程：`check_extension.py` 校验 → `make extension-install SOURCE=绝对路径` → 重启 Gateway；确认 `config.yaml` 里 `plugins:` 条目、`tool_groups: knowledge`、`tools: knowledge_search`（`use: deerflow.knowledge.tools:knowledge_search_tool`、`provider: bailian`）、`knowledge_base.enabled: true`。
5. 先实现 search-only provider 跑通；需要前端选库再实现 `catalog` + `search_scoped`（及 `documents`/`document_filter`），并在配置打开 `scope_selection_enabled: true`。

---

## 8. 补充（2026-12-24）：前序问答细节补全（示例代码、knowledge 包、内置实现与百炼放置）

> 第 7 节为便于阅读做了压缩；这里把此前问答中提到的完整目录、代码、命令和细节补齐，方便照着手写实现。

### 8.1 `examples/deerflow-extension-knowledge` 的完整内容

实际目录（很小、是刻意设计的最小示例，不是“没有代码”）：

```text
examples/deerflow-extension-knowledge/
  LICENSE
  README.md
  pyproject.toml
  deerflow-extension.json
  deerflow_extension_knowledge/
    __init__.py            # 约 52 行，完整可运行的合成 provider
```

`__init__.py` 原文（展示了 `search` / `search_scoped` / `catalog` / `documents` 和注册方式）：

```python
"""One synthetic corpus exercising the public read-only knowledge contract."""

from deerflow.knowledge import KnowledgeCapabilities, KnowledgeRequestContext, KnowledgeSource, RetrievalCatalogPage, RetrievalHit, RetrievalResult
from deerflow_extension_api import extension

_DATASET = "synthetic-guides"
_DOCUMENT = "demo-note"
_TITLE = "Synthetic knowledge note"
_TEXT = "The fictional Cedar team keeps its invented demonstration notes in a read-only knowledge base. This text is synthetic test evidence."


class SyntheticKnowledgeProvider:
    capabilities = KnowledgeCapabilities(operations={"search", "sources", "catalog", "documents", "dataset_filter", "document_filter"})

    async def search(self, query: str) -> RetrievalResult:
        hits = []
        if query.strip().casefold() in (_TITLE + " " + _TEXT).casefold():
            source = KnowledgeSource(provider="synthetic-example", title=_TITLE, excerpt=_TEXT, dataset_name="Synthetic guides")
            hits.append(RetrievalHit(content=_TEXT, source=source))
        return RetrievalResult(hits=hits)

    async def search_scoped(self, query: str, *, context: KnowledgeRequestContext) -> RetrievalResult:
        scope = context.scope
        if scope is not None:
            if scope["mode"] == "disabled":
                raise ValueError("Knowledge search is disabled")
            if scope["mode"] == "selected":
                if scope["dataset_ids"] != [_DATASET]:
                    raise PermissionError("Selected dataset is unavailable")
                for item in scope.get("document_filters", []):
                    if item["dataset_id"] != _DATASET or item["document_ids"] != [_DOCUMENT]:
                        raise PermissionError("Selected document is unavailable")
        return await self.search(query)

    async def catalog(self, *, context: KnowledgeRequestContext, page: int, page_size: int, search: str) -> RetrievalCatalogPage:
        items = [{"id": _DATASET, "name": "Synthetic guides", "selectable": True}] if search.strip().casefold() in "synthetic guides" else []
        start = (page - 1) * page_size
        return RetrievalCatalogPage(items=items[start : start + page_size], page=page, page_size=page_size, total=len(items))

    async def documents(self, dataset_id: str, *, context: KnowledgeRequestContext, page: int, page_size: int, search: str) -> RetrievalCatalogPage:
        if dataset_id != _DATASET:
            raise FileNotFoundError("Dataset unavailable")
        items = [{"id": _DOCUMENT, "name": _TITLE, "selectable": True}] if search.strip().casefold() in _TITLE.casefold() else []
        start = (page - 1) * page_size
        return RetrievalCatalogPage(items=items[start : start + page_size], page=page, page_size=page_size, total=len(items))


@extension(api="0.2.7", name="knowledge-example")
def install(registry, config):
    if not registry.knowledge_provider("synthetic-example", SyntheticKnowledgeProvider()):
        raise RuntimeError("This host does not support knowledge provider registration")
```

`pyproject.toml` 关键内容：

```toml
[project]
name = "deerflow-extension-knowledge"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["deerflow-extension-api>=0.2.7,<0.3", "deerflow-harness>=2.1,<3"]

[project.entry-points."deerflow.extensions"]
knowledge-example = "deerflow_extension_knowledge:install"
```

`deerflow-extension.json` 是 Capability Center 展示文档（schema_version/id/category/icon/locales/usage/requirements/docs_url），**不是安装/加载入口**；真正的入口是 `pyproject.toml` 的 `deerflow.extensions` 和 `@extension(...)` 装饰的 `install()`。

完整真实扩展示例看 `examples/deerflow-extension-weknora/`（`provider.py`、`config.py`、`VALIDATION.md`、`AGENTS.md`、README 等，实现完整六种只读操作与用户/Agent/知识库权限绑定）；`examples/deerflow-extension-lightrag/` 展示 `relations_search` 能力。

### 8.2 `backend/packages/harness/deerflow/knowledge/` 逐文件职责

| 文件 | 内容 / 职责 | 不负责什么 |
| --- | --- | --- |
| `contract.py` | `KnowledgeCapabilities`、`KnowledgeSource`、`RetrievalHit`、`RetrievalResult`、`RetrievalProvider`、`ScopedRetrievalProvider`、`RetrievalCatalogProvider`、`RetrievalDocumentsProvider`、`KnowledgeEntriesProvider`、`EntityRelationsProvider`、`KnowledgeRequestContext`、`RetrievalCatalogItem/Page` | 不存储文档、不调 HTTP、不建索引 |
| `providers.py` | 从配置/扩展快照解析 provider（`_registered_provider` 按 `tools[].provider` 名匹配）、按 operation 投影 capabilities（`operation_capabilities`）、校验 `validate_provider`、校验 scope 能力（`validate_scope_capabilities`）、执行 `search_provider`（选 `search_scoped` 或 `search`、验证返回 `RetrievalResult`）；含 RAGFlow legacy 常量 | 不含具体 provider 的 HTTP/权限逻辑 |
| `sources.py` | 证据校验与预算：`format_result` 生成 `[citation:标题](#knowledge-source-<32hex>)` + `knowledge_sources_version:1` artifact；`prune_sources`、`budget_dependent_result`（预算裁剪/投影到后续预算）；子代理引用转发与失败时证据校验 | 不决定知识库内容/索引 |
| `tools.py` | Agent 可见的通用工具：`knowledge_search_tool`、`knowledge_entries_search_tool`、`entity_relations_search_tool`（`StructuredTool`，`response_format="content_and_artifact"`）；`execute_knowledge_search` 从 runtime context 取 `KNOWLEDGE_SCOPE_RUNTIME_KEY`、校验 scope、解析 provider、调 `search_provider`、返回 `format_result`；异常统一成安全错误文案 | 不实现具体 provider |
| `__init__.py` | 导出契约模型与 `format_result`/`sources_from_messages` | — |

相关但不在该目录的组件：

- `knowledge_scope.py`：scope 快照模型（`version:1`、`mode: all|selected|disabled`、`dataset_ids`、`document_filters`、`display`、大小上限）；`execution_scope` 去掉不可信 display。
- `app/gateway/routers/knowledge.py`：`/api/knowledge/capabilities`、`/retrieval-catalog/datasets`、`.../documents`，做鉴权/异常映射。
- `app/gateway/knowledge_scope_admission.py`：Gateway 入口对 `knowledge_scope` 的准入校验与恢复语义。
- `extensions/registry.py`：扩展注册表，`knowledge_provider(name, provider)` 存入 `_knowledge_providers`；`providers.py::_registered_provider` 按名字查找。

### 8.3 `community/ragflow/` 与 `community/lightrag/` 逐文件职责

**RAGFlow**（内置核心，非 extension）：

| 文件 | 职责 |
| --- | --- |
| `client.py` | `RAGFlowClient`：调 RAGFlow REST（基础路径 `/api/v1`）：`GET /datasets?ids=` 或分页 `GET /datasets?page=&page_size=100`、`GET /datasets/{dataset_id}/documents`（校验 dataset_id 仅 `[A-Za-z0-9_-]+`）、`POST /retrieval`（body `question/dataset_ids/page_size/similarity_threshold/vector_similarity_weight/top_k`，可选 `document_ids`）；错误分类 `RAGFlowAPIError`/`RAGFlowConnectionError`/`RAGFlowProtocolError`；超时/脱敏/每次调用新建 AsyncClient（`asyncio.to_thread`） |
| `tools.py` | `_RAGFlowRetrievalSettings`（配置校验）；`_resolve_datasets`（allowlist/scope/all + 分页、按 id 查询、missing 报错）；`_validate_document_filters`（每批 100 个文档、`run=="DONE"`、`chunk_count>0`）；`_group_scoped_datasets`（按 `(embedding_model, 是否有 document_ids)` 分组，跳过 chunk_count==0）；`_retrieve_dataset_groups`（最多 4 路并发，任意组失败整体失败）；`_merge_group_results`（轮询合并、多组隐藏 similarity、合并 doc_aggs）；`knowledge_search`（支持 scope/artifact/原生引用）；`list_knowledge_bases`；注册 `knowledge_search_tool`、`list_knowledge_bases_tool`（metadata 带 `knowledge_capabilities`） |
| `formatting.py` | `CAPABILITIES`（search/sources/catalog/documents/dataset_filter/document_filter）；`normalize_retrieval_result`（`data.chunks`/`doc_aggs` → `RetrievalResult`，只使用公开字段，不伪造 URL/页码）；`format_retrieval_result`（文本：`[i] dataset / document (score x.xx)` + 内容 + `Matched documents`）；`format_retrieval_sources`（原生 RAGFlow `knowledge_sources` 快照：uuid-based id、截断到 256 的内部 locator、pages 从 `positions` 提取、预算整条丢弃、无完整 locator 退回通用格式） |
| `provider.py` | `RAGFlowKnowledgeProvider` 兼容适配：`capabilities = CAPABILITIES`，实现 `search`、`search_scoped`、`catalog`（名称过滤、可选性 = 有 embedding_model 且 chunk_count!=0）、`documents`（list_documents、allowlist 不可越权）；复用 `tools.py` 的解析/检索 helper，输出 `normalize_retrieval_result`；由 `knowledge/providers.py::resolve_knowledge_provider` 对 `RAGFLOW_KNOWLEDGE_TOOL` 特殊分支返回（供 catalog/scope 路由等通用消费者） |
| `sources.py` | 子代理/批处理结果中 RAGFlow 原生 `knowledge_sources` 的预算裁剪与转发（`budget_source_artifact`、`cited_source_artifact`、`durable_source_artifact` 等） |
| `AGENTS.md` | 该模块的引用快照/文档校验规则 |

**LightRAG**（内置核心，非 extension）：

| 文件 | 职责 |
| --- | --- |
| `client.py` | `LightRAGClient`：`POST {base_url}/query/data`，请求体 `{query, mode, top_k[, chunk_top_k]}`，可选 `X-API-Key`；要求 `status == "success"` 且 `data` 为对象；检测 v1.4.8 扁平响应（`chunks`/`entities` 无 envelope）并报升级提示；HTTP 404 提示检查 base_url/升级到 v1.4.9+；解析 `message`/FastAPI `detail`（列表取 `msg`、去 `Value error, `）并脱敏 |
| `tools.py` | `_LightRAGRetrievalSettings`（配置校验：mode 五种、拒绝 bypass、top_k/chunk_top_k 上限 1000 等）；`_search`（调 `query_data` → 脱敏 → `normalize_retrieval_result` + `format_result` 或 legacy `format_retrieval_result`）；`knowledge_search_tool`（`metadata={"knowledge_capabilities": CAPABILITIES}`；`_knowledge_search_entrypoint` 从 runtime context 校验 scope：disabled 拒绝，selected 不支持返回错误，all/无 scope 通过）；`knowledge_search(query)->str` 兼容函数 |
| `formatting.py` | `CAPABILITIES = {"search","sources"}`；`normalize_retrieval_result`（只取 `chunks`，用 `file_path` 或 `references[reference_id]` 做标题，过滤 `unknown/unknown_source/unknown document`，丢弃 entities/relationships；可选 `query_excerpt` 提取覆盖查询词的最短片段）；`format_retrieval_result`（legacy 文本格式：`[i] 文档名\n内容` + `Matched documents`，总预算截断标记）；无 provider.py、无 catalog/documents/filter |

二者“注册”方式：都属于 core 的 `deerflow.community`，**不需要 extension install**，在 `config.yaml` 的 `tools:` 写各自 `use` 路径即启用。RAGFlow 的 `provider.py` 仅通过 `resolve_knowledge_provider` 特殊分支供 catalog/scope 使用；LightRAG 没有 provider 对象。

### 8.4 百炼扩展代码放置与打包完整示例

**推荐目录**（放 DeerFlow 仓库之外，作为独立仓库/目录，例如 `D:\projects\ideaProjects\deerflow-extension-bailian\`）：

```text
deerflow-extension-bailian/
  pyproject.toml
  README.md
  deerflow_extension_bailian/
    __init__.py             # @extension(api="0.2.7") + install(registry, config)
    client.py               # httpx.AsyncClient 调百炼 Knowledge API Retrieve
    provider.py             # BailianKnowledgeProvider：KnowledgeCapabilities + async search（/search_scoped）
    config.py / formatting.py  # 按需：Pydantic 配置；响应 → RetrievalResult/KnowledgeSource
    deerflow-extension.json # Capability Center 文档
  tests/
    test_provider.py        # httpx.MockTransport 离线测试
```

`pyproject.toml` 模板：

```toml
[project]
name = "deerflow-extension-bailian"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
  "deerflow-extension-api>=0.2.7,<0.3",
  "deerflow-harness>=2.1,<3",
  "httpx>=0.27,<1",
  "pydantic>=2,<3",
]

[project.entry-points."deerflow.extensions"]
bailian-knowledge = "deerflow_extension_bailian:install"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["deerflow_extension_bailian"]
```

`__init__.py` 模板：

```python
from deerflow_extension_api import extension

from .provider import BailianKnowledgeProvider


@extension(api="0.2.7", name="bailian-knowledge")
def install(registry, config):
    if not registry.knowledge_provider("bailian", BailianKnowledgeProvider(dict(config))):
        raise RuntimeError("Host does not support knowledge provider registration")
```

安装命令：

```bash
cd D:\projects\ideaProjects\deer-flow
uv run --project backend --no-sync python scripts/check_extension.py D:\projects\ideaProjects\deerflow-extension-bailian
make extension-install SOURCE=D:\projects\ideaProjects\deerflow-extension-bailian
make extension-list
# 重启 Gateway
make stop && make dev
```

安装后位置变化（管理前不要手改）：

- 快照复制到 `backend/extensions/sources/deerflow-extension-bailian/`
- `backend/pyproject.toml` 的 `[dependency-groups] extensions` 增加该包依赖，`backend/uv.lock` 更新
- `config.yaml` 的 `plugins:` 新增条目（`enabled: true`、`required: false`、`config: {}`；实际 config 需按需填写 provider 配置）

完整 `config.yaml`：

```yaml
plugins:
  - name: bailian-knowledge
    package: deerflow-extension-bailian
    use: deerflow_extension_bailian:install
    enabled: true
    required: true
    config:
      api_key_env: DASHSCOPE_API_KEY
      workspace_id: "<workspaceId>"
      index_id: "<知识库ID>"
      display_name: "公司知识库"
      rerank_top_n: 5
      timeout: 30

knowledge_base:
  enabled: true
  scope_selection_enabled: false      # search-only 先关闭；实现 catalog+dataset_filter 后再开

tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.knowledge.tools:knowledge_search_tool
    provider: bailian
```

`.env`：

```dotenv
DASHSCOPE_API_KEY=<百炼 API Key>
```

**不要放的位置**：

- ❌ `backend/packages/harness/deerflow/community/bailian/`：这是修改 DeerFlow 核心（008 路径 B，上游贡献/fork 维护才考虑）；公司二次开发优先扩展，升级冲突少、可独立发布。
- ❌ `backend/packages/harness/deerflow/knowledge/`：通用契约与工具层，不应塞具体 provider。
- ❌ `backend/extensions/sources/`：扩展管理器管理的安装快照，重新 install/upgrade 会覆盖；源码只在独立目录维护。
- ❌ `skills/custom/`：Skill 目录，不是知识库 provider。

**参考优先级**：注册/契约最小写法看 `examples/deerflow-extension-knowledge/`；真实工程/配置校验/权限/测试结构看 `examples/deerflow-extension-weknora/`；内置检索/scope 细节看 `community/ragflow/`、`community/lightrag/` 与本文第 2、3 节。

### 8.5 百炼官方接口与实现文档对应关系（快速导航）

- 百炼 API 真实字段与版本（Knowledge API 单库 Retrieve / Search / Chat、OpenAPI Retrieve 2023-12-29、MCP）→ [007 第 4 节](007-deerflow-knowledge-rag与百炼知识库接入.md#4-阿里云百炼知识库-api按官方文档核对2026-12-23-抓取)
- 百炼 provider 最小代码（`BailianKnowledgeProvider`、字段映射、响应校验）→ 007 第 5 节
- 为何 harness 接检索接口而非问答接口、公司统一 DeerFlow 入口方案 → 007 补充（2026-12-24）
- RAGFlow / LightRAG 配置与 HTTP/格式化/scope 全流程 → 本文第 2、3 节
- 扩展 install/加载、provider/tool 区别、示例定位 → 本文第 7 节与本节

---

## 9. 补充（2026-12-24）：WeKnora 知识库扩展示例

### 9.1 定位：外部知识库 + 官方扩展示例，不是核心内置

- **WeKnora** 是外部开源知识库（腾讯开源），需要独立部署服务并完成文档入库/索引，不是 DeerFlow 的一部分；
- `examples/deerflow-extension-weknora/` 是 DeerFlow 官方提供的 **WeKnora 只读接入扩展示例**，也是当前**最完整、最适合作为真实 provider 开发参考的扩展范本**；
- 它**不是内置实现**：不像 RAGFlow/LightRAG 那样写在 `deerflow.community` 里，需要通过 `make extension-install` 安装为扩展后在 `config.yaml` 的 `plugins:` 中启用；
- 当前本机尚未安装/启用 WeKnora（`config.yaml` 没有对应的 `plugins:` 条目）。

### 9.2 与其它知识库实现的定位对照

| 类别 | 知识库 | 位置 | 启用方式 | 形态 |
| --- | --- | --- | --- | --- |
| 核心内置 | **RAGFlow**、**LightRAG** | `backend/packages/harness/deerflow/community/ragflow`、`community/lightrag` | `config.yaml` 的 `tools[].use` | 内置工具/适配器，不需要扩展安装 |
| 扩展示例（完整 provider） | **WeKnora** | `examples/deerflow-extension-weknora/` | `make extension-install` + `plugins:` + `tools[].provider: weknora` | 完整六种只读操作 + scope/权限 |
| 扩展示例（关系检索） | LightRAG 实体关系检索 | `examples/deerflow-extension-lightrag/` | 扩展安装 | 提供 `relations_search` 能力 |
| 最小演示 | Synthetic 合成知识库 | `examples/deerflow-extension-knowledge/` | 扩展安装 | 仅演示契约，无真实服务 |
| 其他知识示例 | `knowledge-center` / `knowledge-management` / `knowledge-platform` / `retrieval` 等 | `examples/` 下 | 各自 README | 前端/管理/工具示例，不是通用检索 provider 模板 |

### 9.3 WeKnora 扩展示例的内容

| 文件 | 作用 |
| --- | --- |
| `provider.py`（约 18KB） | 实现完整只读 provider 契约：`search`、`search_scoped`、`catalog`、`documents`，并声明 `search`/`sources`/`catalog`/`documents`/`dataset_filter`/`document_filter` 能力 |
| `config.py` | 严格 Pydantic 配置校验：`spaces`（1–20 个连接）、`timeout`、`match_count`；每个 space 含 `base_url`、`tenant_id`、`api_key_env`、`access_mode`、`user_ids`/`agent_names`/`knowledge_base_ids` 等 |
| `__init__.py` | `@extension(api="0.2.7", name="weknora")` + `registry.knowledge_provider("weknora", WeKnoraProvider(...))` |
| `deerflow-extension.json` | Capability Center 展示信息 |
| `README.md` / `VALIDATION.md` / `AGENTS.md` | 配置说明、按 WeKnora v0.8.3 的验证记录、开发规则 |

实现要点：

- **API 映射**按 **WeKnora v0.8.3**（commit `3e22822c1d2397be730c458c7539d0eb8c113a24`）核对过；使用其他版本需要重新验证接口兼容性；
- **访问控制**：
  - `access_mode: users`（默认）：必须显式配置 `user_ids`（精确的 DeerFlow 用户 ID，不支持通配符）；可按 `agent_names` 限定可执行的 Agent（含子代理名），按 `knowledge_base_ids` 限定知识库范围；`user_ids` 缺失/为空会拒绝，不会放开访问；
  - `access_mode: authenticated`：面向所有已认证用户共享该连接（必须省略 `user_ids`）；用于动态用户共享检索；
  - `base_url` 禁止含凭据/query/fragment；每个 `(base_url, tenant_id)` 只能配置一次；
  - 支持多个 workspace/tenant：`spaces` 中每个连接单独配置凭据环境变量与用户绑定。
- **引用与选库**：复用 DeerFlow 通用 `knowledge_search` 工具、前端范围选择器、共享 citation 校验、证据预算、子代理/历史回放；返回来源包含真实标题、摘录、知识库名，不伪造页码或 URL；
- **只读**：文档入库/索引/管理留在 WeKnora 侧，DeerFlow 不提供写操作。

### 9.4 配置与安装示例

```yaml
plugins:
  - use: deerflow_extension_weknora:install
    enabled: true
    required: true
    config:
      timeout: 30
      match_count: 8
      spaces:
        - base_url: https://weknora.example.com
          tenant_id: "42"
          api_key_env: WEKNORA_API_KEY
          user_ids: ["YOUR_DEERFLOW_USER_ID"]
          # 可选：精确限制执行的 Agent（含允许的子代理名）；省略表示该空间的显式用户允许所有 Agent
          agent_names: ["lead_agent", "researcher"]
          # 可选：operator 范围限制；省略表示该连接可见的知识库；空列表非法
          knowledge_base_ids: ["YOUR_WEKNORA_KB_ID"]
          # 共享给所有已认证用户时改用：
          # access_mode: authenticated
          # （此时不要设置 user_ids）

knowledge_base:
  enabled: true
  scope_selection_enabled: true

tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.knowledge.tools:knowledge_search_tool
    provider: weknora
```

`.env`：

```dotenv
WEKNORA_API_KEY=<WeKnora API Key>
```

安装与验证：

```bash
cd D:\projects\ideaProjects\deer-flow
make extension-install SOURCE=D:\projects\ideaProjects\deer-flow\examples\deerflow-extension-weknora
make extension-list
# 重启 Gateway
make stop && make dev
```

在对话中通过范围选择器选择知识库（可选文件），提问并检查引用是否显示标题、摘录、知识库名。

> 参考：`examples/deerflow-extension-weknora/README.md` 还包含 Wiki 搜索（`GET /api/v1/knowledgebase/{kb_id}/wiki/search?q=...&limit=...`）等配置说明；如果项目里已有其他 `knowledge_search` 条目（如 RAGFlow/LightRAG），应**替换**为同一 name 的条目，不要新增第二个同名工具。

### 9.5 对百炼接入的借鉴意义

- 如果公司使用 **WeKnora**：可以直接按上述 README 安装接入，权限/选库/引用最完整；
- 如果公司使用 **阿里云百炼知识库**：不需要部署 WeKnora，但应照 `examples/deerflow-extension-weknora/` 的工程结构编写 `deerflow-extension-bailian`：
  - `config.py`：Pydantic 配置校验（workspace/index/allowlist/用户权限等）
  - `provider.py`：实现 `search`，后续按需补 `search_scoped`/`catalog`/`documents`
  - `__init__.py`：`@extension` + `registry.knowledge_provider("bailian", ...)`
  - 复用它的错误处理、凭据脱敏、权限绑定、离线测试结构
- 区别：WeKnora 六种只读操作全支持，可作为目标形态参考；百炼 provider 起步先实现 `search` + `sources` 即可，后续再加 `catalog`/`dataset_filter`。
