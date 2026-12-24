# 007 - DeerFlow Knowledge / RAG 体系与阿里云百炼知识库 API 接入（核对版）

> 整理日期：2026-12-23
> 核对范围：DeerFlow 当前工作区源码（`backend/packages/harness/deerflow/knowledge/`、`extensions/`、`agents/memory/`、相关文档） + 阿里云百炼官方文档（抓取日期 2026-12-23，部分页面未显示更新时间）。
> 目的：纠正/核实前面关于「DeerFlow 没有 RAG、接百炼要写 provider」的说法，并给出基于**真实百炼 API** 的接入设计，不凭猜测编写接口字段。

---

## 0. 结论摘要

1. **DeerFlow 没有内置向量数据库/RAG 引擎**：`deerflow.knowledge` 是一套**只读检索契约 + provider 抽象 + 证据/引用格式化**；文档摄入、切分、embedding、索引维护在外部知识库完成。
2. **DeerMem 是长期记忆不是知识库**：默认 SQLite FTS5 + BM25 词法检索（可选 jieba 中文分词），没有向量检索；可选 `retrieval_relevance_enabled` 也是确定性词法相关性 + 置信度排序。
3. **仓库内置的 knowledge 检索实现**：RAGFlow（有 `RAGFlowKnowledgeProvider` 兼容适配，支持 catalog/documents/scope）与 LightRAG（legacy `knowledge_search` 工具，单 workspace，不声明 dataset/document filter）。**没有内置百炼 provider**。
4. **自定义 provider 注册路径已确认可用**：扩展通过 `registry.knowledge_provider(name, provider)` 注册（`@extension(api="0.2.7")`），`tools[].provider` 选择注册名；通用工具为 `deerflow.knowledge.tools:knowledge_search_tool`。
5. **修正一个说法**：`knowledge_base.scope_selection_enabled` 在当前代码中并非只对 RAGFlow 硬编码开放，而是**按 provider capabilities 决定**：要求 `KnowledgeCapabilities` 同时声明 `catalog` + `dataset_filter`（文件级选择还需 `documents` + `document_filter`）。
6. **阿里云百炼有两套不同体系的知识库 API**（不可混用）：
   - **Knowledge API（原 RAG API，maas 网关 + API Key）**：单库检索 `POST /api/v1/indices/rag/index/retrieve`、多库检索服务 `POST /api/v1/indices/knowledge/search`、知识问答服务 `POST /api/v2/apps/knowledge/chat`（SSE）。
   - **阿里云 OpenAPI（版本 `2023-12-29`，AccessKey 签名）**：`POST /{WorkspaceId}/index/retrieve`，字段为 PascalCase。
   - DeerFlow `knowledge` provider 应优先对接 **Knowledge API 的单库检索 Retrieve**（或 Search）。
7. 知识库通常提供两类接口：**检索接口（返回 chunks/证据）** 与 **问答接口（直接返回生成答案）**；DeerFlow 的 `RetrievalProvider` 应使用**检索接口**，问答接口只适合作为独立的 MCP/ModelTool 专家工具。

---

## 1. 对前面那段回答的逐条核对

| 前面回答的说法 | 核对结果 | 依据（当前仓库） |
| --- | --- | --- |
| DeerFlow 没有自己的向量知识库/RAG 引擎，是「抽象层 + 外部 provider」 | ✅ 正确 | `knowledge/contract.py` 只有 Pydantic 模型与 `Protocol`；`knowledge/providers.py` 负责解析注册 provider 与调用，不包含任何存储/索引实现；`backend/docs/KNOWLEDGE.md` 明确是只读合同 |
| DeerMem 是长期记忆，不是文档知识库；FTS5/BM25，无向量检索；`retrieval_relevance_enabled` 是确定性词法相关性 | ✅ 正确 | `agents/memory/backends/deermem/deermem/core/retrieval.py` 基于 SQLite FTS5/BM25；`deermem/config.py` 描述 `retrieval_relevance_enabled` 为 deterministic lexical relevance + confidence；memory 后端目录为 `deermem`、`mem0`、`honcho`、`openviking`、`noop` |
| 内置 provider 只有 RAGFlow / LightRAG | ✅ 基本正确，需补充细节 | `knowledge/providers.py` 有 `RAGFLOW_KNOWLEDGE_TOOL`、`LIGHTRAG_KNOWLEDGE_TOOL` 常量；`community/ragflow/provider.py` 有 `RAGFlowKnowledgeProvider`（实现 `capabilities`/`search`/`search_scoped`）；`community/lightrag/tools.py` 是独立 `knowledge_search` 工具（单 workspace，无 dataset/document filter）。`examples/deerflow-extension-weknora` 是**外部扩展示例**，不是内置 provider |
| `knowledge_base.scope_selection_enabled` 只对内置 RAGFlow 开放 | ⚠️ **不准确（需修正）** | `backend/app/gateway/routers/features.py::_knowledge_scope_selection_enabled` 只看 `knowledge_base.enabled && scope_selection_enabled` 并由 `get_knowledge_capabilities` 判断是否同时支持 `catalog` + `dataset_filter`；`app/gateway/routers/knowledge.py`、`knowledge_scope_admission.py` 同样基于 capabilities。文档指南主要用 RAGFlow 举例，但自定义 provider 声明并实现这些能力后也可启用选库 UI；`examples/deerflow-extension-knowledge` 的 `SyntheticKnowledgeProvider` 就声明了 `catalog/dataset_filter/document_filter`，`deerflow-extension-weknora` 支持完整的只读操作 |
| 扩展注册：`extensions/registry.py` 有 `_knowledge_providers`；`providers.py::_registered_provider` 按工具配置 `provider` 名字查找 | ✅ 正确 | `extensions/registry.py::knowledge_provider(name, provider)` 校验名字（正则 `[a-z][a-z0-9_-]{0,63}`，保留 `ragflow`/`lightrag`）、调用 `validate_provider` 检查 `KnowledgeCapabilities` 与 async 方法、拒绝重复；`providers.py::_registered_provider` 从 `loaded.knowledge_providers` 中按 `tools[].provider` 匹配 |
| 自定义 provider 注册入口没完全展开验证 | ✅ 已核实，可参考现成示例 | `examples/deerflow-extension-knowledge` 完整演示 `@extension(api="0.2.7")` + `registry.knowledge_provider("synthetic-example", SyntheticKnowledgeProvider())`、`search`/`search_scoped`/`catalog`/`documents`；`backend/docs/KNOWLEDGE.md` 完整说明操作表、scope、citations；注册 API 需 extension-api **0.2.7** |
| 路径 B（MCP/自定义 tool）没有统一引用格式 | ✅ 基本正确，补充一点 | 自定义 `ModelTool` 仍可用 `content_and_artifact` 返回共享的 `knowledge_sources` envelope（`knowledge_sources_version: 1`），核心会校验证据；但不会有 knowledge provider 的 scope 协商/前端选库 UI（见 `backend/docs/KNOWLEDGE.md`「Sources and citations」） |
| knowledge 层只读，不做文档摄入/索引 | ✅ 正确 | `knowledge/` 目录只有 `contract.py`、`providers.py`、`sources.py`、`tools.py`；`KNOWLEDGE.md` 明确 create/upload/parse/delete 在外部系统完成 |
| 百炼没有现成 provider | ✅ 正确 | 仓库内无 `bailian` / `dashscope` 知识库 provider（仅模型配置里有百炼/Qwen 模型预设） |

补充：`deerflow/knowledge/contract.py` 的操作集合实际比前面列的更细，包括 `search`、`sources`、`catalog`、`documents`、`dataset_filter`、`document_filter`、`entries_search`、`entries_dataset_filter`、`entries_document_filter`、`relations_search`、`relations_dataset_filter`、`relations_document_filter`；对应协议类有 `RetrievalProvider`、`ScopedRetrievalProvider`、`RetrievalCatalogProvider`、`RetrievalDocumentsProvider`、`KnowledgeEntriesProvider`、`EntityRelationsProvider`。

---

## 2. 知识库（Knowledge Base）与 RAG 的区别

| 概念 | 定义 | 类比 | 是否必须用 LLM |
| --- | --- | --- | --- |
| **知识库** | 文档/数据的存储 + 切块/索引 + 管理/权限 + 检索 API（如百炼知识库、RAGFlow dataset、WeKnora workspace） | 图书馆 + 索引/检索系统 | 否（可以只有搜索） |
| **RAG（Retrieval-Augmented Generation）** | 一种应用架构：query → 检索证据 → 组织上下文/prompt → LLM 生成 → 引用与评测 | 开卷答题流程 | 是（最终生成依赖 LLM） |

```text
知识库（外部系统：文档、切片、embedding/BM25/图谱、权限、检索 API）
   │ 提供检索结果（chunks / evidence）
   ▼
RAG 流程（DeerFlow 的 Agent Runtime 内）
   knowledge_search 工具 → 只读 RetrievalProvider → 证据模型 KnowledgeSource
   → sources.py 预算/引用格式化 → 注入模型上下文 → 模型生成 + citation
```

要点：

- **RAG 不一定用向量**：BM25/倒排、SQL、图查询、网页搜索都可以作为检索器；**向量库也不一定是知识库**（它只是检索索引实现）。
- DeerFlow 的 `knowledge` 模块对应 RAG 中的「检索 + 证据」层；生成由 Lead Agent/模型 + middleware/prompt 完成。
- DeerFlow 的 `memory`（DeerMem）属于跨对话的长期记忆，不是文档知识库：它抽取用户偏好/事实/摘要，存成 Markdown facts + `memory.json`，用 FTS5/BM25 检索。
- 百炼知识库的「知识问答 Chat」接口本身已经包含检索 + LLM 生成，属于“平台内建 RAG 应用”；接入 DeerFlow 时要和“检索接口 + DeerFlow 自己的模型生成”区分开。

---

## 3. DeerFlow 当前 Knowledge 实现细节（2026-12-23 工作区核对）

### 3.1 契约与数据模型（`knowledge/contract.py`）

- `KnowledgeCapabilities(operations=frozenset(...))`：默认只有 `{"search"}`；provider 必须显式声明支持的操作。
- `KnowledgeSource`：
  - `provider`（1–100 字符）、`title`（1–500）、`excerpt`（1–100000）必填；
  - 可选 `dataset_name`、`url`（HttpUrl，禁止带 username/password）、`page`（正整数）；
  - `id` 是由 `(provider, title, excerpt, dataset_name, url, page)` 计算出的 32 位 hex；
  - 规则：标题/URL/页码必须是**实际检索证据**，不能从 chunk 序号猜页码、不能把本地路径编成 URL。
- `RetrievalHit`：`content`、`source: KnowledgeSource | None`、`score: float | None`（禁止 NaN/Infinity）、`depends_on`（依赖前序命中位置，用于证据依赖）。
- `RetrievalResult`：`hits: list[RetrievalHit]`。
- `RetrievalProvider`：`capabilities: KnowledgeCapabilities` + `async def search(query: str) -> RetrievalResult`。
- 可选协议：
  - `ScopedRetrievalProvider.search_scoped(query, *, context: KnowledgeRequestContext)`
  - `RetrievalCatalogProvider.catalog(*, context, page, page_size, search)`
  - `RetrievalDocumentsProvider.documents(dataset_id, *, context, page, page_size, search)`
  - `KnowledgeEntriesProvider.entries_search(...)`、`EntityRelationsProvider.relations_search(...)`
- `KnowledgeRequestContext`：`user_id`、`agent_name`、`scope`、`authenticated_user_id`；**不是 provider 授权**，provider 仍须按自己的连接/资源/用户策略执行权限校验。

### 3.2 注册与解析（`extensions/registry.py`、`knowledge/providers.py`）

```python
@extension(api="0.2.7", name="knowledge-example")
def install(registry, config):
    if not registry.knowledge_provider("bailian", BailianKnowledgeProvider(config)):
        raise RuntimeError("Host does not support knowledge provider registration")
```

- 注册名校验：`[a-z][a-z0-9_-]{0,63}`，`ragflow`/`lightrag` 为保留名；重复注册报错；`registry.knowledge_provider` 返回 `False` 表示旧宿主不支持。
- `validate_provider()` 会检查：
  - `capabilities` 必须是 `KnowledgeCapabilities` 且至少包含一个检索操作；
  - 声明 `search` / `catalog` / `documents` / `search_scoped` / `entries_search` / `relations_search` 等就必须有对应 **async** 方法；
  - 声明 `entries_dataset_filter` 等 filter 能力时必须同时声明对应检索操作。
- 配置解析：
  - `tools[].use` 必须是 `deerflow.knowledge.tools:knowledge_search_tool`（或 entries/relations 工具），并带 `provider: bailian`；
  - `_registered_provider` 从当前 run 的扩展快照（`resolve_run_extensions`）或已加载扩展中查找同名 provider；
  - `knowledge_search` 的通用执行入口会：读取 scope（`KNOWLEDGE_SCOPE_RUNTIME_KEY`）→ 校验能力 → 解析 provider → 调 `search_scoped`（若实现）或 `search` → `format_result`；抓取异常只记日志，不回显凭据/原始异常。
- 配置示意（来自 `backend/docs/KNOWLEDGE.md` / `examples/deerflow-extension-weknora`）：

```yaml
plugins:
  - use: my_extension:install
    enabled: true
    required: true
    config:
      # provider 连接配置（凭据用环境变量名/密钥管理）

knowledge_base:
  enabled: true
  scope_selection_enabled: true    # 仅当 provider 声明并实现 catalog + dataset_filter 时才生效

tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.knowledge.tools:knowledge_search_tool
    provider: bailian
```

### 3.3 Scope 选择与能力协商（修正“仅 RAGFlow”说法）

- `GET /api/knowledge/capabilities?agent_name=...` 返回该 assistant 支持的 operations 以及 `scope_selection_enabled`；`/api/features` 只有满足以下条件才在前端显示选库 UI：
  - `knowledge_base.enabled && knowledge_base.scope_selection_enabled`；
  - provider capabilities 同时支持 `catalog` 与 `dataset_filter`；
  - 文件级选择还要求 `documents` + `document_filter`。
- scope 存在于当前 HumanMessage 的 `knowledge_scope` 字段快照（`version: 1`，`mode: all | selected | disabled`，`dataset_ids` max 100，`document_filters` 最多 1000 个文档 ID）；Gateway 校验、运行时只取 `execution_scope`（去掉 display）；不可访问的选择整体失败（`PermissionError`），**不会退化成全库检索**。
- API 端点（`routers/knowledge.py`）：
  - `GET /api/knowledge/capabilities`
  - `GET /api/knowledge/retrieval-catalog/datasets`
  - `GET /api/knowledge/retrieval-catalog/datasets/{dataset_id}/documents`
- `KNOWLEDGE.md` 的官方说明提到文档中主要展示 RAGFlow 场景，但实现是 capability 驱动的；`examples/deerflow-extension-weknora` 已经用自定义 provider 完整复用了这套选库/引用/证据机制。

### 3.4 证据格式化、预算与引用

- `knowledge_search`（`knowledge/tools.py`）返回 `(content, artifact)`：
  - `StructuredTool(response_format="content_and_artifact")`；
  - 输出文本中每条证据形如 `[1] [citation:标题](#knowledge-source-<id>)` + 文本；
  - 默认预算：`format_result(result)` 的 `max_chars_per_chunk=800`、`max_total_chars=8000`（`knowledge/sources.py`）；预算裁剪按整条证据处理，保留可引用的证据；
  - artifact 包含 `knowledge_sources_version: 1`、`knowledge_sources`（`KnowledgeSource` 列表）以及布局元数据。
- 模型被要求只引用提供的 citation 链接，不得编造来源定位/关系。
- 关键校验：`sources.py` 中 `source.excerpt != raw_content` 时来源会被置空（即 `excerpt` 必须与 `RetrievalHit.content` 的真实片段一致）。

---

## 4. 阿里云百炼知识库 API（按官方文档核对，2026-12-23 抓取）

> 注意：百炼官方文档分页更新，部分页面“更新时间”为空；以下以抓取时的官方页面内容为准。**不要混用两套 API**。

### 4.1 两套 API 体系对比（官方概览）

| 对比项 | Knowledge API（原 RAG API，maas 网关） | 阿里云 OpenAPI |
| --- | --- | --- |
| Base / 路径 | `https://{workspace_id}.cn-beijing.maas.aliyuncs.com` + `/api/v1/...` | OpenAPI 产品 `bailian`，版本 `2023-12-29`，`POST /{WorkspaceId}/index/retrieve` |
| 鉴权 | 百炼 API Key：`Authorization: Bearer <DASHSCOPE_API_KEY>` | 阿里云 AccessKey 签名（RAM 权限 `sfm:Retrieve`，如 `AliyunBailianDataFullAccess`） |
| 单库检索 | `POST /api/v1/indices/rag/index/retrieve`（字段 `index_id`, `query`, ...） | `POST /{WorkspaceId}/index/retrieve`（字段 `IndexId`, `Query`, ...） |
| 多库/检索服务 | `POST /api/v1/indices/knowledge/search`（`agent_id`） | — |
| 知识问答 | `POST /api/v2/apps/knowledge/chat`（SSE，`agent_id`） | — |
| 共同点 | HTTPS、UTF-8、响应外层 `code/status_code/success/message/request_id`（大小写因 API 而异） | 同左（OpenAPI 字段为 PascalCase） |

**推荐给 DeerFlow 的来源**：Knowledge API 的**单库检索 Retrieve**（API Key 网关）；它只需要 `index_id`，无需发布检索服务，最贴近 `RetrievalProvider`。

### 4.2 单库检索 Retrieve（Knowledge API，推荐）

- 方法与完整 URL：
  `POST https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve`
- 请求头：
  - `Authorization: Bearer <DASHSCOPE_API_KEY>`
  - `Content-Type: application/json`
- 前置：使用北京地域同一业务空间的 API Key 和空间 ID；**不需要发布检索服务**。

#### 请求体字段（已核对官方页面）

| 字段 | 类型 | 必填 | 范围/默认 | 说明 |
| --- | --- | --- | --- | --- |
| `index_id` | string | 是 | — | 文档搜索类知识库 ID |
| `query` | string | 是 | ≥1 字符 | 要检索的问题 |
| `rerank_top_n` | integer | 否 | 1–200，默认 5 | 重排后最多返回切片数；匹配不足时返回更少 |
| `rerank_min_score` | number | 否 | [0, 1] | 保留重排分数 ≥ 阈值的切片；省略用建库配置；显式 `0` 可降为 0 |
| `dense_similarity_top_k` | integer | 否 | 最小 0；默认上限 100 | 向量召回候选数，0 关闭；省略/null 用建库配置 |
| `sparse_similarity_top_k` | integer | 否 | 最小 0；默认上限 100 | 关键词召回候选数，0 关闭；省略/null 用建库配置 |
| `search_filters` | array\<object\> | 否 | — | 组内字段默认 AND，可用 `_operator`/`_conditions`；组间 AND；支持 `doc_id`、`tags`、`is_displayed_chunk_content: "true"` 及自定义元数据字段 |

**重要勘误/注意：**
- 该 API Key 单库检索**没有 `top_k`、`enable_reranking`、`rerank` 顶层参数**；只传 `top_k` 可能返回 HTTP 200 但不生效，**要用 `rerank_top_n`**。
- `enable_reranking` 只在 OpenAPI AccessKey 签名接口里出现，不要混用。
- 约束：`dense_similarity_top_k` 与 `sparse_similarity_top_k` 不能同时为 0；补齐建库配置后两路候选数之和必须 ≥ `rerank_top_n`，否则 HTTP 400 `Index.InvalidParameter`；单路超上限也报错；向量/关键词默认上限 100（提额后可能更高，需工单确认）。
- `search_filters` 示例（官方）：
  ```json
  {
    "index_id": "YOUR_INDEX_ID",
    "query": "星野A17手机的价格是多少？",
    "rerank_top_n": 2,
    "search_filters": [
      {"doc_id": "YOUR_DOC_ID"}
    ]
  }
  ```
  OR 条件（官方）：
  ```json
  {
    "index_id": "YOUR_INDEX_ID",
    "query": "星野 A17 手机的价格是多少？",
    "rerank_top_n": 2,
    "search_filters": [
      {
        "_operator": "OR",
        "_conditions": [
          {"doc_id": "FIRST_DOC_ID"},
          {"doc_id": "SECOND_DOC_ID"}
        ]
      }
    ]
  }
  ```

#### 响应结构（官方页面给出的字段与示例节选）

```json
{
  "code": "Success",
  "status_code": 200,
  "data": {
    "nodes": [
      {
        "text": "星野A17手机售价 2399 元。",
        "score": 0.9985604882240295,
        "metadata": {
          "doc_id": "YOUR_DOC_ID"
        }
      }
    ],
    "total": 1,
    "isDowngrade": false
  },
  "success": true,
  "message": "success",
  "request_id": "...",
  "status": "SUCCESS"
}
```

- 顶层：`code`（成功为 `Success`）、`status_code`、`request_id`、`data`、`success`、`message`、`status`（`SUCCESS`/`FAILED`）。官方说明先检查 HTTP 状态，再结合业务 `code/success/status`。
- `data`：`nodes[]`（按相关性分数降序）、`total`、`isDowngrade`（本次是否降级）。
- `nodes[]`：`text`（原文片段）、`score`（最终相关性分数）、`metadata`（来源/属性；文档类切片常见字段包括）：
  - `doc_id`、`doc_name`、`title`、`hier_title`、`pipeline_id`、`workspace_id`、`nid`、`_id`、`content`、`doc_url`、`file_path`、`page_number`（**数组**）、`image_url`（数组）、`is_displayed_chunk_content`、`source` 等；不同文档类型/解析方式可能不同。
- **不要用 `page_number[0]` 盲猜**：DeerFlow 的 `KnowledgeSource.page` 是单个正整数；只有当 `page_number` 是单一明确的正整数时才填，否则省略。
- `doc_url` 若是真实 HTTP(S) 地址可以映射到 `KnowledgeSource.url`（需去掉/拒绝带用户名密码的 URL）；`file_path` 在文档知识库中可能不代表可访问地址，不要直接当 URL。
- 官方页面未给出完整全量响应示例；上面只列页面确认的字段。
- 限流（官方 Search 页面说明，按知识库/pipeline 维度）：标准版固定 1 QPS（每 10 秒最多 10 次）；旗舰版/企业版 1–200 RCU（1 RCU = 50 QPS）；超限 HTTP 429 `THROTTLING.pipelineQPSLimit`，应重试/退避。单库 Retrieve 页面未单列限流数字，接入时需按同一账号/知识库限流策略处理。

### 4.3 阿里云 OpenAPI Retrieve（`2023-12-29`，AccessKey 体系）

如果企业已有 RAM/AccessKey 接入方式，也可使用：

- API 版本：`2023-12-29`；方法：`POST`；路径：`/{WorkspaceId}/index/retrieve`；RAM 权限 `sfm:Retrieve`（如 `AliyunBailianDataFullAccess`）；AccessKey 签名（**不是**百炼 API Key）。
- 请求字段（PascalCase）：`IndexId`（必填）、`Query`、`DenseSimilarityTopK`（0–100，默认 100）、`SparseSimilarityTopK`（0–100，默认 100）、`EnableReranking`（默认 true）、`EnableRewrite`、`SaveRetrieverHistory`、`Rerank[]`（`ModelName` 支持 `qwen3-rerank`/`qwen3-rerank-hybrid`/`gte-rerank*`；`RerankMode` `qa|similar|custom`；`RerankMinScore` 0.01–1.00；`RerankTopN` 1–20 默认 5；`RerankInstruct` 等）、`Rewrite[]`、`SearchFilters[]`、`Images[]`、`QueryHistory[]`。
- 约束：`DenseSimilarityTopK + SparseSimilarityTopK ≤ 200`；OpenAPI 的 `SearchFilters` 不支持嵌套 `_conditions`（只支持平铺 Map，标签数组要按 SDK 要求序列化为 JSON 字符串）。
- 响应字段：`Code`（成功 `Success`）、`Data.Nodes[]`（`Metadata`、`Score` 0–1、`Text`）、`Message`、`RequestId`、`Status`、`Success`。
- 与 Knowledge API 的差异：路径、鉴权、字段大小写都不同，**不要拿 API Key 调 OpenAPI 路径**。

### 4.4 多库联合检索 Search（`agent_id`，Knowledge API）

- `POST https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/knowledge/search`
- 鉴权同上 `Authorization: Bearer <API-Key>`。
- **必须先在控制台创建并发布「知识检索服务」，拿到 `agent_id`（形如 `aid-...`）**；不能传知识库 ID，否则报 `RagAgentNotExist`/`RagAgentGroupNotExist`。
- 请求字段：`agent_id`（必填）、`query`（≤4500 UTF-8 字节；向量检索时 `query` 和 `images` 至少一个）、`images`（最多 10 个，只用第一张）、`query_history`（最多 60 条消息/30 轮）、`agent_version`、`enable_kb_router`、`kb_router_model`、`intent_prompt`、`hybrid_rerank`（`model_name`/`rerank_mode`/`rerank_instruct`）、`rerank_top_n`（1–20）、`kb_search_configs[]`（`id`、`search_filters`、`enable_rewrite`、`dense_similarity_top_k`、`sparse_similarity_top_k`、`rerank`、`rerank_min_score`、`rerank_top_n`、`weight`、`credibility_level`）。
- 响应同样是 `data.nodes[]`（`score`/`text`/`metadata`，`score` 可能为 `null`，范围由检索/重排模型决定）、`total`、`cost_time`。
- 检索类型（切片 `chunk` / Wiki `wiki`）在创建服务时确定，调用时不能切换；Wiki 检索对 `query` 必填，返回 `wiki_page_id`、`slug`、标题、摘要等，不支持向量检索的 `doc_id`/`tags`/自定义元数据过滤。
- 支持企业版知识库 ACL：请求头 `X-DashScope-Rag-IdentityTags`（JSON 数组字符串），未传按公开身份；非企业版传该头会报 `AclNotEnabled`；必须由业务服务端注入，不能由终端拼接。
- 适用场景：需要多知识库路由/权重混合/全局 rerank 或 Wiki 检索时；单库按 `index_id` 直接检索用 4.2 的 Retrieve 即可。

### 4.5 知识问答 Chat（SSE，`agent_id`，属于「问答接口」）

- `POST https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v2/apps/knowledge/chat`
- 请求头：`Authorization: Bearer <API-Key>`、`Content-Type: application/json`、`Accept: text/event-stream`。
- 请求体：`input.messages[]`（`role` user/assistant + `content`）、`input.request_id`（可选）、`parameters.agent_options.agent_id`（必填，需已发布问答服务）、`stream: true`（**当前只支持 SSE 流式**，false/空会失败）；`agent_options` 还支持 `agent_model`、`enable_thinking`、`user_system_prompt`、`enable_citation`、`citation_format`、`enable_doc_url`、`enable_rich_text`、`enable_refusal`、`enable_anti_leak`、`hybrid_rerank`、`rerank_top_n`、`kb_search_configs[]` 等。
- 响应是 SSE `data:` 帧，含 `output.choices[].message`（`role`、`content`、`tool_calls`、`extra` 等），阶段事件 `plan_start/plan_end/tool_calling/tool_return/generation_start/generation_end` 等；`usage` 字段；即便 HTTP 200 也要检查流内错误帧。
- 引用来源：不是固定顶层字段；官方说明工具返回结果放在 `tool_return` 帧的 `additional_kwargs.extra_json.docs` 中（检索工具 `semantic_search` 的 arguments 含 `query`、`target_ids`）；可通过 `enable_citation`/`enable_doc_url` 控制引用。
- 限流与搜索服务一致（按 pipeline；标准版 1 QPS；旗舰/企业 1–200 RCU；HTTP 429 `THROTTLING.pipelineQPSLimit`）；平台不保存会话状态，多轮需传完整 `messages`；`session_files` 最多 10 个、`max_num_llm_calls` 上限 30。
- **不适合直接作为 `RetrievalProvider`**：它返回生成后的回答和工具调用帧，而非标准检索切片；适合作为独立工具（MCP/ModelTool）或路径 B。

### 4.6 MCP 接入方式（可选路径）

官方「服务渠道」页给出百炼知识库 MCP 端点：

- URL：`https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/mcp`
- 传输：Streamable HTTP（POST + GET SSE），MCP 协议版本 `2024-11-05`；鉴权 `Authorization: Bearer <API-Key>`。
- 提供工具：`Retrieve`（参数 `IndexId`、`Query`、`DenseSimilarityTopK`、`SparseSimilarityTopK`、`EnableReranking`、`Rerank.ModelName`；与 4.2 的字段命名不同，是 MCP 工具参数）与 `ListIndices`（`pageNumber`、`pageSize`、`indexName`）。
- 注意：MCP 页没有给出响应结构；如果采用 MCP 路径，直接把百炼 MCP 作为 DeerFlow 的 MCP server 配置，或在其之上写 MCP→provider 适配（需先验证实际返回）。

---

## 4.1 先看路线总览（避免和 008 的路径 A/B 混淆）

- **007 路径 A = 008 路径 A**：都是「给新知识库写一个 `RetrievalProvider` 扩展」——使用 `registry.knowledge_provider` 注册，复用 DeerFlow 的 scope/citation/证据契约。这是接入百炼检索接口等外部知识库的**推荐路线**。
- **007 路径 B**：不写 knowledge provider，把百炼的检索/问答能力包成 **MCP server 或自定义 ModelTool**（工具形式，不接 scope/citation 契约）。适合百炼只有问答/Chat 接口或想快速验证的场景。
- **008 路径 B（不同概念）**：把新知识库做成 **DeerFlow 内置 `community/<provider>` 工具**（改 core、随 DeerFlow 发布），只有给上游贡献或维护 fork 时才需要；普通二次开发不要走这条。
- **使用现成的 RAGFlow / LightRAG**：既不是 007 路径 A/B，也不用按 008 第 5 节写代码，只需按 008 第 2/3 节做部署 + `config.yaml` 配置即可。

---

## 5. 接入方案 A：为 DeerFlow 编写 `bailian` Knowledge Provider

### 5.1 最小可用（search-only，推荐先做）

参考 `examples/deerflow-extension-knowledge`（`@extension(api="0.2.7")` + `registry.knowledge_provider`）。以下代码按 **4.2 单库 Retrieve** 的真实请求/响应字段编写；`endpoint`、`index_id`、响应字段以官方文档为准。

```python
# deerflow_extension_bailian/__init__.py
from __future__ import annotations

import asyncio
import logging
import math
import os
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import AnyHttpUrl

from deerflow.knowledge import (
    KnowledgeCapabilities,
    KnowledgeRequestContext,
    KnowledgeSource,
    RetrievalHit,
    RetrievalResult,
)
from deerflow_extension_api import extension

logger = logging.getLogger(__name__)


class BailianKnowledgeProvider:
    # 仅声明 search；实现 selectable scope 后再加 catalog/dataset_filter 等
    capabilities = KnowledgeCapabilities(operations={"search", "sources"})

    def __init__(self, config: dict[str, Any]):
        self.api_key = os.environ[config["api_key_env"]]
        self.workspace_id = config["workspace_id"]
        # 官方 Knowledge API（RAG API）网关：
        # https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve
        self.endpoint = config.get(
            "endpoint",
            f"https://{self.workspace_id}.cn-beijing.maas.aliyuncs.com"
            "/api/v1/indices/rag/index/retrieve",
        )
        self.index_id = config["index_id"]          # operator allowlist，单库
        self.display_name = config.get("display_name", "Bailian knowledge base")
        self.rerank_top_n = int(config.get("rerank_top_n", 5))
        self.rerank_min_score = config.get("rerank_min_score")
        self.timeout = float(config.get("timeout", 30))
        # 用工厂注入 client，便于测试 MockTransport；不要复用跨事件循环的 client
        self._client_factory = config.get("client_factory")

    def _client(self) -> httpx.AsyncClient:
        if callable(self._client_factory):
            return self._client_factory(timeout=self.timeout)
        return httpx.AsyncClient(timeout=self.timeout)

    async def search(self, query: str) -> RetrievalResult:
        payload: dict[str, Any] = {
            "index_id": self.index_id,
            "query": query,
            "rerank_top_n": self.rerank_top_n,
        }
        if self.rerank_min_score is not None:
            payload["rerank_min_score"] = float(self.rerank_min_score)

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with self._client() as client:
            resp = await client.post(self.endpoint, json=payload, headers=headers)

        if resp.status_code == 429:
            # 按官方限流约定：429 后重试/退避（简化示例仅抛出）
            raise RuntimeError("Bailian rate limited")
        if resp.status_code != 200:
            # 不要把响应正文/凭据写进日志
            raise RuntimeError(f"Bailian retrieve failed: HTTP {resp.status_code}")

        body = resp.json()
        # 官方响应：success/code/status_code/data.nodes[]
        if not body.get("success") or body.get("code") != "Success":
            raise RuntimeError(
                f"Bailian retrieve failed: code={body.get('code')} "
                f"request_id={body.get('request_id')}"
            )

        data = body.get("data") or {}
        if data.get("isDowngrade"):
            logger.warning("Bailian retrieve returned downgraded results")

        hits: list[RetrievalHit] = []
        for node in data.get("nodes") or []:
            text = (node.get("text") or "").strip()
            if not text:
                continue
            meta = node.get("metadata") or {}

            title = meta.get("title") or meta.get("doc_name") or "Bailian document"
            title = str(title)[:500]

            # 只有官方返回真实可访问的 HTTP(S) doc_url 时才作为 url
            url: AnyHttpUrl | None = None
            raw_url = meta.get("doc_url")
            if isinstance(raw_url, str) and raw_url.strip():
                parts = urlsplit(raw_url)
                if parts.scheme in {"http", "https"} and parts.hostname and not parts.username and not parts.password:
                    try:
                        url = AnyHttpUrl(raw_url)
                    except ValueError:
                        url = None

            # page_number 是数组；只有唯一正整数时才映射到 KnowledgeSource.page
            page: int | None = None
            pages = meta.get("page_number")
            if isinstance(pages, list) and len(pages) == 1:
                candidate = pages[0]
                if isinstance(candidate, int) and candidate > 0:
                    page = candidate

            source = KnowledgeSource(
                provider="bailian",
                title=title,
                excerpt=text[:100000],   # 必须与 hit.content 对应真实片段
                dataset_name=self.display_name,
                url=url,
                page=page,
            )

            raw_score = node.get("score")
            score = None
            if isinstance(raw_score, (int, float)) and math.isfinite(raw_score):
                score = float(raw_score)

            hits.append(RetrievalHit(content=text, source=source, score=score))

        return RetrievalResult(hits=hits)


@extension(api="0.2.7", name="bailian-knowledge")
def install(registry, config):
    if not registry.knowledge_provider("bailian", BailianKnowledgeProvider(config)):
        raise RuntimeError("Host does not support knowledge provider registration")
```

说明：

- `rerank_top_n` 对应百炼单库 Retrieve 的真实字段（不是 `top_k`）；`dense_similarity_top_k`/`sparse_similarity_top_k` 可按需求配进 config 并放入请求体。
- 真实响应可能还有 `meta.content`、`hier_title`、`nid` 等字段，但 DeerFlow `KnowledgeSource` 没有通用 metadata 字段，不要把内部 ID 泄露到引用里；如需调试可只记录 `request_id`/数量，不记录凭据。
- 官方 `KnowledgeSource.excerpt` 会被 `sources.py` 校验必须等于 `RetrievalHit.content`（截断后的内容）——不要让 `source.excerpt` 与 `hit.content` 不一致。
- `title` 为空时给一个通用标题，不能伪造具体文档名；`url` 没有真实 `doc_url` 就省略；`page_number` 为数组，不能盲取第一个。

### 5.2 接入配置

```yaml
plugins:
  - name: bailian-knowledge
    package: deerflow-extension-bailian
    use: deerflow_extension_bailian:install
    enabled: true
    required: true
    config:
      api_key_env: DASHSCOPE_API_KEY
      workspace_id: "<百炼业务空间ID，如 llm-xxx>"
      index_id: "<知识库 ID>"
      display_name: "售后政策知识库"     # 仅作为 dataset_name 展示，不是内部 ID
      rerank_top_n: 5
      timeout: 30

knowledge_base:
  enabled: true
  scope_selection_enabled: false        # search-only provider 不显示选库器

tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.knowledge.tools:knowledge_search_tool
    provider: bailian
```

`.env`：`DASHSCOPE_API_KEY=<百炼 API Key>`。

> 如果当前 `tools:` 已有 RAGFlow/LightRAG 的 `knowledge_search` 条目，**替换/合并**而不是新增两条同名工具。

### 5.3 后续扩展：支持 Catalog / Scope 选择器

如果希望前端出现选库/选文档 UI，需要按官方文档实现对应能力：

1. `capabilities` 增加 `{"search","sources","catalog","dataset_filter"}`（以及文件选择需要时 `documents`、`document_filter`）。
2. `catalog(context=..., page, page_size, search)`：返回可选的百炼知识库列表（可由 operator 配置的 allowlist 映射为 `RetrievalCatalogItem(id=<index_id>, name=<显示名>, selectable=True)`；若调用百炼「查询知识库列表」API，需按官方该接口文档核实请求/分页/响应字段后再接，当前页未涵盖该 API 的完整字段）。
3. `search_scoped(query, *, context)`：
   - `context.scope["mode"] == "selected"` 时，只检索 `dataset_ids` 中的 `index_id`；
   - 本库是单 `index_id` 的 Retrieve API，可对每个选中的 `index_id` 并发调用 Retrieve 然后按 `score` 合并；注意百炼按知识库/pipeline 限流（标准版 1 QPS），并发需限速/退避；
   - 若任一选中 ID 未在 operator allowlist 中或不可访问，整体抛 `PermissionError`，**绝不退化成无过滤检索**；
   - 如需支持 `document_filter`，将 `document_filters[].document_ids` 映射到 Retrieve 的 `search_filters`（官方的 `doc_id` 过滤已验证支持）——但要同时声明并实现 `documents`（文档列表接口需另行核对官方文档），否则不要声明 `document_filter`。
4. 验证能力：`GET /api/knowledge/capabilities` 返回 `scope_selection_enabled` 为 true 才会显示 UI。

### 5.4 权限与安全边界

- **凭据**：`DASHSCOPE_API_KEY` 只从环境变量/密钥管理读取，不写 config/日志/异常文本；HTTP 错误不要回显响应体（可能包含内部 ID）。
- **用户隔离**：官方单库 Retrieve 文档明确：企业版可做员工身份隔离，但该接口示例**没有传员工身份，不能验证文档访问权限**。如果公司知识库要求按用户/部门 ACL：
  - 使用支持 `X-DashScope-Rag-IdentityTags` 的 Search/Chat 接口（企业版 `enterprise-pro`）并在服务端注入身份标签；或
  - 在 provider 侧按 DeerFlow `context.user_id`/`authenticated_user_id` 映射可访问的 `index_id` allowlist（更简单，但粒度是知识库级）。
- **不要信任模型传入的 index ID**：`index_id` 来自 operator 配置/allowlist，scope 只能收窄，不可扩大。
- **限流**：标准版知识库约 1 QPS（每 10 秒最多 10 次）；在 provider 内做并发限制/重试退避/超时；429 时不要无限重试。

### 5.5 测试与安装

- 独立扩展仓库单测：用 `httpx.MockTransport` 模拟百炼官方响应（包含 `success/code/data.nodes[]`、降级标记、空 nodes、429、业务错误），验证：
  - `hit.content == source.excerpt`；
  - `doc_url` 不存在/带凭据时不填 `url`；
  - `page_number` 多值/空时不猜页码；
  - 429/失败错误不含 API Key。
- 安装流程（参考 `examples/README.md`）：

```bash
uv run --project backend --no-sync python scripts/check_extension.py D:\path\to\deerflow-extension-bailian
make extension-install SOURCE=D:\path\to\deerflow-extension-bailian
# 重启 Gateway（make stop && make dev）
```

---

## 6. 路径 B：MCP / 自定义工具（何时用）

### 6.1 百炼官方 MCP 端点（已核对「服务渠道」页）

- `https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/mcp`
- Streamable HTTP（POST + GET SSE），MCP 协议版本 `2024-11-05`，`Authorization: Bearer <API-Key>`。
- 提供 `Retrieve`（`IndexId`/`Query`/`DenseSimilarityTopK`/`SparseSimilarityTopK`/`EnableReranking`/`Rerank.ModelName`）与 `ListIndices`（`pageNumber`/`pageSize`/`indexName`）。
- 可作为 DeerFlow 的 MCP server 接入（配置 `mcp_servers`/`extensions_config.json`/`mcp` 相关配置），更快验证；但没有 DeerFlow 原生 `KnowledgeSource` scope/引用 UI，适合先跑通或作为通用工具。

### 6.2 把百炼问答 Chat 当专家工具（路径 B）

如果业务要求直接用百炼知识库的问答应用（4.5 的 `/api/v2/apps/knowledge/chat`）：

- 写成独立的扩展 `ModelTool`（参考 `examples/deerflow-extension-retrieval` 的 `ModelTool` / `PluginToolResult`），工具入参 `query`，内部处理 SSE 帧：
  - 流内 `output.choices[].message.content` 作为答案；
  - `tool_return` 帧里 `additional_kwargs.extra_json.docs` 的引用来源可单独作为文本/artifact 返回（解析前确认实际结构）；
- 缺点：相当于在 DeerFlow 的模型调用之外又调用了一次百炼的 LLM（双重生成、成本/延迟增加），且引用不是 DeerFlow 原生 `KnowledgeSource` 证据；**不要**把它伪装成 `RetrievalProvider` 的检索结果。
- 自定义工具若想使用原生引用 UI，可以用 `content_and_artifact` 输出共享 `knowledge_sources` envelope，但必须提供真实 excerpt、标题、可验证证据（核心会校验）。

---

## 7. 知识库一般提供哪些接口？怎么选

| 接口类型 | 典型输入 → 输出 | 本质 | 适用 |
| --- | --- | --- | --- |
| **检索接口 Retrieve / Search** | query (+ index/KB、filters、top_k) → **chunks/nodes**（`text`、`score`、`metadata`） | 找证据；不生成答案 | **DeerFlow `knowledge` provider / RAG 编排首选**；百炼用 4.2 单库 Retrieve 或 4.4 Search |
| **问答接口 Chat / RAG App** | messages/query (+ agent_id/模型参数) → **生成答案**（+ citations/工具帧） | 平台内完成检索 + LLM 生成 | 简单问答、或当独立专家工具（路径 B）；不适合伪装成 provider |
| **管理接口** | 创建知识库、上传/解析文档、切片管理、删除等 | 数据治理 | 外部系统/脚本维护；DeerFlow 只读不调用（除非写额外 service） |
| **MCP / OpenAI 兼容工具接口** | 工具调用（如百炼 MCP Retrieve、Responses API `file_search`） | 平台包装 | 快速集成或平台锁定场景；注意引用/权限差异 |

选型建议：

- **在 DeerFlow Agent 里做 RAG**：用检索接口（百炼单库 Retrieve，多库/路由需求用 Search）→ `BailianKnowledgeProvider` → DeerFlow 模型生成 + 原生 `[citation:...]` 引用 + 证据预算/回放。
- **只需要百炼应用自带的问答能力**：用问答 Chat 接口包成 MCP/ModelTool；接受平台侧模型/prompt/引用格式和额外成本。
- **已有百炼 MCP**：先配 MCP 快速验证；需要选库 UI、统一引用/scope/评测时再写 provider。

---

## 8. 参考来源（官方文档抓取于 2026-12-23）

阿里云百炼官方文档：

- [Knowledge（原 RAG）API 概览](https://help.aliyun.com/zh/model-studio/rag-api-overview)
- [单库检索 Retrieve（Knowledge API）](https://help.aliyun.com/zh/model-studio/rag-api-retrieve)
- [知识检索 Search（agent_id）](https://help.aliyun.com/zh/model-studio/knowledgesearch)
- [知识问答 Chat（SSE，agent_id）](https://help.aliyun.com/zh/model-studio/knowledgechat)
- [知识检索服务说明（chunk/wiki、限制、自动发布）](https://help.aliyun.com/zh/model-studio/rag-knowledge-retrieval)
- [知识库服务渠道（含 MCP 端点）](https://help.aliyun.com/zh/model-studio/rag/channels)
- [OpenAPI Retrieve（API 版本 2023-12-29）](https://help.aliyun.com/en/model-studio/api-bailian-2023-12-29-retrieve)
- [知识库 SearchFilters 用法](https://help.aliyun.com/zh/model-studio/how-to-use-search-filters)

DeerFlow 源码/文档（当前工作区）：

- `backend/packages/harness/deerflow/knowledge/contract.py`
- `backend/packages/harness/deerflow/knowledge/providers.py`
- `backend/packages/harness/deerflow/knowledge/tools.py`
- `backend/packages/harness/deerflow/knowledge/sources.py`
- `backend/packages/harness/deerflow/knowledge_scope.py`
- `backend/packages/harness/deerflow/extensions/registry.py`
- `backend/packages/harness/deerflow/community/ragflow/provider.py`
- `backend/packages/harness/deerflow/community/lightrag/tools.py`
- `backend/app/gateway/routers/features.py`、`routers/knowledge.py`、`knowledge_scope_admission.py`
- `backend/docs/KNOWLEDGE.md`、`docs/guide/knowledge-retrieval.md`
- `examples/deerflow-extension-knowledge/`、`examples/deerflow-extension-weknora/README.md`

---

## 9. 尚未核实 / 实现前需确认

1. **百炼知识库/文档列表管理 API**的准确路径、请求分页字段与响应字段：官方概览列出了相关接口，但本次未抓取其单页字段；如果 `catalog`/`documents` 需要动态调用百炼 API，应另行核对官方文档后再实现（或先使用 operator 配置的 allowlist catalog）。
2. **百炼官方页面的更新时间**：多个页面抓取时“更新时间”为空；上线前请以控制台/官方最新文档为准确认字段是否变更。
3. **单库 Retrieve 的 ACL**：官方单库 Retrieve 页面示例未传员工身份，不能验证文档访问权限；若需要按用户隔离请核对 Search/Chat 的 `X-DashScope-Rag-IdentityTags`（企业版 `enterprise-pro`）用法。
4. **百炼返回的 `doc_url`/`page_number` 实际形态**因知识库类型和解析方式不同；provider 必须按实际返回做防御式校验（本文件已给出不猜页码、不伪造 URL 的规则）。
5. **DeerFlow 当前代码状态**随上游版本演进：本文基于 2026-12-23 工作区核对，升级 DeerFlow 后请重新检查 `knowledge/contract.py`、`providers.py`、`registry.py` 与 `KNOWLEDGE.md`。

## 补充（2026-12-23）：本机 RAGFlow / LightRAG 接入现状与配置说明

### 一、结论：仓库已内置接入实现，但本机还没有启用/部署

是的，**DeerFlow 源码里已经内置了 RAGFlow 和 LightRAG 两套接入实现**，但要注意区分两件事：

- 「代码里有适配器/工具实现」≠「你本机已经部署并启用了」
- 检查本机配置：`config.yaml` 里的 RAGFlow / LightRAG 条目都还是**注释状态**，`knowledge_base` 默认未启用；本机 9380 / 9621 端口没有对应服务进程。所以现在是「仓库支持，但本地还没接上」。

### 二、仓库里现成的两套接入

| | **RAGFlow** | **LightRAG** |
| --- | --- | --- |
| 位置 | `backend/packages/harness/deerflow/community/ragflow/`（`tools.py` + `provider.py` 通用契约适配） | `backend/packages/harness/deerflow/community/lightrag/`（`tools.py` 独立 legacy 工具） |
| 外部服务 | 需单独部署 RAGFlow（常见端口 9380） | 需单独部署 LightRAG（默认端口 9621），**要求 v1.4.9+** |
| 配置入口 | `tools[].use: deerflow.community.ragflow.tools:knowledge_search_tool` | `tools[].use: deerflow.community.lightrag.tools:knowledge_search_tool` |
| 检索方式 | 调 RAGFlow 检索接口（只读），按 embedding 模型分组、支持多数据集 | 调 LightRAG `POST /query/data`（无 LLM 生成），返回 chunks；`mode` 支持 `naive/local/global/hybrid/mix`，拒绝 `bypass` |
| 知识库范围 | 多 dataset；`datasets` 可选 allowlist；支持前端选库/选文档（catalog + dataset_filter + document_filter） | 单一 indexed workspace，不支持 dataset/document 过滤，也不支持选库 UI |
| 额外工具 | 可配 `list_knowledge_bases`（列出配置的知识库名称） | 无 |
| Provider 契约 | 有 `RAGFlowKnowledgeProvider` 兼容适配（catalog/documents/search_scoped） | 是独立 `knowledge_search` 工具，走自身的 `knowledge_capabilities` 校验，**不是**通过 `registry.knowledge_provider` 注册的通用 provider |
| 配置参数 | `base_url`、`api_key`、`datasets`、`timeout`、`page_size`、`similarity_threshold`、`vector_similarity_weight`、`top_k`、`max_chars_per_chunk`、`max_total_chars` | `base_url`、`api_key`（可选，发送为 `X-API-Key`）、`mode`、`timeout`、`top_k`、`chunk_top_k`、`max_chars_per_chunk`、`max_total_chars` |

#### 典型配置（二选一，不能同时配两个同名 `knowledge_search`）

```yaml
# 方案一：RAGFlow
tool_groups:
  - name: knowledge
knowledge_base:
  enabled: true
  scope_selection_enabled: true      # 想用前端选库时开
tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.community.ragflow.tools:knowledge_search_tool
    base_url: http://localhost:9380
    api_key: $RAGFLOW_API_KEY
    datasets:                          # 可选 operator allowlist；[] 是非法的
      - 0123456789abcdef0123456789abcdef
    timeout: 30
    page_size: 8
    similarity_threshold: 0.2
    vector_similarity_weight: 0.3
    top_k: 256
    max_chars_per_chunk: 800
    max_total_chars: 8000
  # 可选：让模型列出知识库名称
  # - name: list_knowledge_bases
  #   group: knowledge
  #   use: deerflow.community.ragflow.tools:list_knowledge_bases_tool
```

```yaml
# 方案二：LightRAG（把上面 RAGFlow 条目替换成这个，且 knowledge_base 按需开启）
tool_groups:
  - name: knowledge
knowledge_base:
  enabled: true
  # scope_selection_enabled: true  # LightRAG 不支持 scope，不要指望选库 UI
tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.community.lightrag.tools:knowledge_search_tool
    base_url: http://localhost:9621
    api_key: $LIGHTRAG_API_KEY       # 可信内网无鉴权可省略
    mode: mix                        # naive/local/global/hybrid/mix
    timeout: 30
    top_k: 60
    chunk_top_k: 8
    max_chars_per_chunk: 800
    max_total_chars: 8000
```

对应 `.env`：

```dotenv
RAGFLOW_API_KEY=...      # 方案一
# 或
LIGHTRAG_API_KEY=...     # 方案二（服务开启鉴权时需要）
```

### 三、启用步骤（任选其一）

1. **先部署外部知识库服务**：
   - RAGFlow：按其官方文档 Docker/容器部署，创建知识库、上传并解析文档，取得 API Key、知识库（dataset）ID 与访问地址；
   - LightRAG：部署 v1.4.9+ 服务并先把文档建索引/写入图库，取得地址（默认 `http://localhost:9621`）；如暴露到非可信网络要开启认证。
2. **确认 Gateway 能访问该地址**：
   - 本地 `make dev` 可用 `http://localhost:<port>`；
   - Docker Compose / 容器里的 Gateway 中 `localhost` 指容器自身，要填宿主机可达地址或 compose 服务名。
3. **编辑 `config.yaml`**：只保留一个 `knowledge_search` 条目（RAGFlow 与 LightRAG 重名时保留第一个，所以**不要同时启用两条**），把 `knowledge_base.enabled` 设为 `true`（RAGFlow 想用选库再开 `scope_selection_enabled`）。
4. **写入 key 到 `.env`**（`RAGFLOW_API_KEY` / `LIGHTRAG_API_KEY`），重启 Gateway（`make stop && make dev`）。
5. **验证**：
   - 在对话里问一个知识库中的内容，观察模型调用 `knowledge_search` 并给出带 `[citation:...]` 的来源；
   - RAGFlow 可用 `GET /api/knowledge/capabilities` 等确认 scope 能力；
   - 注意两者都是**只读检索**：建库、上传、解析、删除、重建索引都在 RAGFlow/LightRAG 侧完成，DeerFlow 不负责摄入。

### 四、业务场景选择建议

- 政策问答/售后文档多知识库、需要按知识库/文档筛选和统一引用溯源 → **RAGFlow 更合适**（支持 catalog/document filter，且已有 `list_knowledge_bases`、前端选库能力）。
- 已有 LightRAG 部署、想要图/向量混合模式且只有一个工作空间 → **LightRAG** 可用，但注意它要求 v1.4.9+、无多库 scope 过滤，返回只保留 chunks（图实体/关系会被丢弃，仅用于排序后保留文本引用）。
- 如果要用阿里云百炼知识库 → 仓库目前**没有**内置百炼 provider，需要按本文写 `bailian` knowledge provider（或走百炼 MCP / 自定义工具）。
- 光伏 AI 助手方案里的政策库也可以直接选择 RAGFlow 或 LightRAG 作为外部知识库，不必自己造索引；但「红区/补贴规则表」仍建议用确定性规则查询，不要只靠 RAGFlow/LightRAG 检索。

> 更详细的从零实现级说明（RAGFlow / LightRAG 的 HTTP 接口、配置字段、结果规范化、引用/scope/错误处理、如何照着自己实现）见 [008 - RAGFlow 与 LightRAG 知识库接入实现详解](008-ragflow与lightrag知识库接入实现详解.md)。权威英文文档见 `backend/docs/CONFIGURATION.md` 的「RAGFlow Knowledge Retrieval」「LightRAG Knowledge Retrieval」章节与 `config.example.yaml` 对应注释。

## 补充（2026-12-24）：为 Harness 引入知识库的原则，以及公司百炼知识库 + 统一 DeerFlow 入口方案

### 一、核心原则：给 Harness 引入知识库，接“检索接口”而不是“问答接口”

需要先分清知识库对外提供的两类接口：

| 接口类型 | 输入 → 输出 | 本质 | 谁来做最终回答 |
| --- | --- | --- | --- |
| **检索接口（Retrieve / Search）** | query (+ 知识库/过滤/top_k) → **知识切片 chunks**（text、score、来源元数据） | 只负责找证据，不调用 LLM 生成 | **Harness 及配置的 LLM**（DeerFlow 的 Agent/模型）把 chunks 作为上下文整合回答 |
| **问答接口（Chat / RAG Application）** | query/消息 → **生成好的答案 + 引用** | 平台内部完成「检索 + LLM 生成」 | 知识库平台的内部模型/提示词 |

结论：

- **为 Harness（DeerFlow）引入知识库时，应接入知识库的“检索接口”，只拿回知识切片（证据），再由 Harness 及其配置的 LLM 来整合生成回答。**
- **只有在“想直接让知识库进行问答”（不经过 Harness 的 Agent/模型生成）时，才使用知识库的问答接口。**
- **如果在 Harness 中又调用了知识库的问答接口，会发生两次模型问答生成**：
  1. 知识库问答接口内部先跑一次检索 + LLM 生成；
  2. Harness 拿到这份“生成后的答案”后，自己的 LLM 还要再生成一次（并且通常会带自己的提示词/工具调用/引用格式）。
  - 后果：**成本翻倍、延迟增加、模型/提示词不可控、可能出现两套答案不一致、引用无法进入 DeerFlow 原生证据体系、很难做统一评测与审计**。

```text
推荐：Harness + 检索接口（单次生成）
用户问题
  → DeerFlow Agent（决定调 knowledge_search）
  → 知识库检索接口 → chunks（证据）
  → chunks 注入上下文（预算+citation）
  → DeerFlow 配置的 LLM 生成 → 回答 + 引用
  → 统一审计/评测

不推荐：Harness + 知识库问答接口（双重生成）
用户问题
  → DeerFlow Agent 调“知识库问答工具”
  → 知识库内部：检索 + 内部 LLM 生成 → 答案
  → DeerFlow 的 LLM 再对答案总结/改写 → 回答
  → 两次 LLM 调用，引用/提示词/模型两套体系
```

所以：

- **路径选择**：为 Harness 接知识库 → 选 `RetrievalProvider`（007 路径 A / 008 路径 A）接入检索接口；
- **不建议**把知识库问答接口包成 `knowledge_search` 的 `RetrievalProvider`（它返回生成答案不是检索证据）；
- 如果确实需要调用知识库问答接口（例如只有问答 API、或有特殊合规/产品逻辑），只把它当作**独立的专家工具**（007 路径 B：MCP/ModelTool），并且要接受双重生成及引用不统一的代价。

### 二、公司使用百炼知识库 + AI 入口统一到 DeerFlow：推荐方案

结论：**首选 007 路径 A（= 008 路径 A）：为 DeerFlow 编写 `bailian` Knowledge Provider 扩展，调用百炼知识库的“检索接口”返回 chunks，由 DeerFlow 统一编排模型生成与引用；百炼只作为“知识库 + 检索/embedding/rerank 后端”保留，不迁移现有知识库。**

#### 1. 为什么不是把百炼问答接进来

既然目标是把 AI 入口统一成 DeerFlow，生成链路就应由 DeerFlow 统一掌控：

| 维度 | 路径 A：接入百炼**检索接口**（推荐） | 路径 B：封装百炼**问答 Chat** |
| --- | --- | --- |
| 生成模型 | DeerFlow 统一选择 DeepSeek/Qwen 等，可随时切换 | 百炼内部模型/参数，难以统一 |
| 上下文/记忆/工具循环 | 与 DeerFlow 的 middleware、skills、tools、subagents、memory 完整协同 | 百炼 Chat 自己有工具/规划循环，与 DeerFlow agent loop 两套体系 |
| 引用与证据 | 复用 DeerFlow 原生 `KnowledgeSource`/citation/来源弹窗/历史回放 | 百炼返回 answer + references，需解析 SSE `tool_return` 的 `extra_json.docs`，格式不统一 |
| 成本与延迟 | 只检索 chunks，生成只发生一次 | 百炼 Chat 生成一次 + DeerFlow LLM 再生成一次，双重成本/延迟 |
| 权限与 scope | 可接 operator allowlist、前端选库（补充 catalog/filter 能力后） | 只能当黑盒工具，scope 控制弱 |
| 审计/评测 | 工具调用、证据、token 统一在 DeerFlow 观测 | 两段调用，追踪割裂 |
| 复用现有知识库 | ✅ 文档/索引/embedding/rerank 留在百炼，DeerFlow 只读调用 | 同样复用，但绑定百炼生成链路 |

例外：如果公司要求答案必须由百炼 RAG 应用生成（特殊合规或产品逻辑），或者拿不到任何百炼检索接口权限，才用路径 B 作为临时/专家工具；后续仍应尽量申请检索接口或发布检索服务转正到路径 A。

#### 2. 百炼检索接口怎么选

按百炼官方文档（本文第 4 节已核对）：

| 场景 | 推荐接口 | 说明 |
| --- | --- | --- |
| **单个知识库、常规文档问答**（最常见） | Knowledge API 单库 Retrieve：`POST https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve` | 用 `index_id` 直接检，无需发布检索服务；Bearer `DASHSCOPE_API_KEY`；字段 `query`/`rerank_top_n`/`rerank_min_score`/`dense_similarity_top_k`/`sparse_similarity_top_k`/`search_filters`；响应 `data.nodes[].text/score/metadata` |
| **多个知识库、跨库路由/混合重排、Wiki 检索** | Knowledge API Search：`POST .../api/v1/indices/knowledge/search` | 需在控制台创建并发布“知识检索服务”，拿到 `agent_id`（不是 `index_id`）；支持多库权重/路由/全局 rerank；标准版知识库限流约 1 QPS |
| 已有 RAM/AccessKey 体系 | OpenAPI Retrieve `2023-12-29`：`POST /{WorkspaceId}/index/retrieve` | AccessKey 签名（`sfm:Retrieve`），PascalCase 字段；与 Knowledge API 路径/鉴权不同，不可混用 |
| 企业版按用户/部门做文档 ACL | 核对并使用 Search/Chat 的 `X-DashScope-Rag-IdentityTags`（企业版 `enterprise-pro`）；单库 Retrieve 官方示例未传员工身份，不能验证文档访问权限 | 若合规不允许调外部云 API，则改用自建 RAGFlow/LightRAG |

建议先实现**单库 Retrieve 的 `bailian` provider**；后续若要多知识库/Wiki/统一重排，再把 provider 内部扩展为调用 Search（`agent_id`），对外仍是同一个 `knowledge_search` 工具。

#### 3. 统一入口架构

```text
现有业务系统 / IM / 员工浏览器
   │ 统一入口：DeerFlow（SSO / Internal Auth）
   ▼
DeerFlow Gateway + 内嵌 Agent Runtime
  ├─ 模型（DeepSeek V4 / Qwen 等可配置）
  ├─ Skills（政策问答、商机评估、项目问答、售后日清等）
  ├─ Tools（问数接口、政策爬虫、规则表、征信……）
  ├─ 知识检索：knowledge_search → 自建扩展 bailian provider
  │       └─ 百炼 Knowledge API Retrieve（只读）
  │             └─ 百炼知识库（文档/embedding/rerank，保持现状）
  ├─ 引用/证据：KnowledgeSource + citation + 来源弹窗
  └─ 审计/观测：X-Trace-Id、Langfuse/LangSmith、tool call 日志
```

要点：

- 百炼知识库的建库、上传、解析、embedding 仍在百炼侧，DeerFlow **只读**，不需要迁移文档。
- 生成模型不必是百炼：百炼知识库的 embedding/rerank 与 DeerFlow 选用的 LLM 相互独立；可以继续用 DeepSeek V4，也可以配 Qwen。
- 如果百炼只给“问答 Chat 应用”且拿不到检索接口/权限：先用 007 路径 B 包成工具做临时接入，同时向百炼/管理员申请“知识检索”接口或发布检索服务，再转正到路径 A。

#### 4. 实施步骤

1. **确认百炼侧信息**（按官方文档核对，不要猜字段）：
   - 业务空间 ID、知识库 `index_id`、API Key（`DASHSCOPE_API_KEY`）；
   - 单库还是多库、是否 Wiki、是否企业版 ACL；
   - 用一次真实请求验证 `POST .../api/v1/indices/rag/index/retrieve` 返回 `data.nodes[].text/score/metadata`。
2. **写独立扩展 `deerflow-extension-bailian`**（复制 `examples/deerflow-extension-knowledge` 模板）：
   - `capabilities = KnowledgeCapabilities(operations={"search", "sources"})` 起步；
   - 实现 `async search(query)` 调 Retrieve；映射 `nodes[].text`、`metadata.title/doc_name/doc_url`、`page_number`（仅唯一正整数才映射 `page`）、`score` 为 `RetrievalHit` + `KnowledgeSource`；
   - 先检查 `success`/`code`/`status_code`；错误日志只留 `request_id`，脱敏 API Key；
   - 用 `httpx.MockTransport` 写离线测试（成功、空结果、429、业务错误、无 `doc_url`、多值 `page_number`）。
3. **注册与配置**（示例）：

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
  scope_selection_enabled: false   # 先 search-only；实现 catalog+dataset_filter 后再开

tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.knowledge.tools:knowledge_search_tool
    provider: bailian
```

`.env`：`DASHSCOPE_API_KEY=<百炼 API Key>`。流程：`check_extension.py` 校验 → `make extension-install SOURCE=...` → 重启 Gateway。

4. **验证与评测**：
   - 通过 DeerFlow 入口提问，检查 `knowledge_search` 调用、`[citation:...]` 来源及点击引用能否展示真实摘录；
   - 建 30–50 条评测集（命中、未命中、多文档、引用正确性），记录检索命中率、引用准确率、时延、token 成本；
   - 需要前端选库/多知识库时，再给 provider 实现 `catalog` + `search_scoped`（需要文档过滤再实现 `documents` + `document_filter`；百炼文档列表 API 字段需按官方文档核对，不要猜）。
5. **权限与合规确认**：
   - 企业版如需按用户/部门隔离：确认百炼 ACL 方案（Search/Chat 的 `X-DashScope-Rag-IdentityTags`）或在 provider 内按 DeerFlow 用户映射可访问的 `index_id` allowlist；
   - 数据是否允许调用阿里云公有网关（网络/脱敏/审批）；如不允许，改用自建 RAGFlow 或 LightRAG（DeerFlow 侧仅改配置，见 008）。

#### 5. 一句话总结

**用百炼知识库的“检索接口”写 `bailian` 扩展 provider（007 路径 A / 008 路径 A）；百炼继续管知识库和检索，DeerFlow 统一做 Agent 入口、模型生成、工具调用、引用和审计。** 不建议把百炼问答 Chat 作为主方案（双重生成、引用与治理割裂）；只有拿不到检索接口时才临时用 007 路径 B 包成工具。
