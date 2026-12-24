# 016 - 百炼 Knowledge Provider 与“政策问答”Vertical Slice

> 对应两周计划第 6–10 天：**百炼 provider + 政策问答 vertical slice**。产出：可运行的 `deerflow-extension-bailian`（search-only `RetrievalProvider`）、`pv-policy-qa` Skill、接入配置、检索/引用验证与验收测试清单。本文只使用“百炼 Knowledge API 单库 Retrieve”检索接口，不调用问答接口，原因见 007。

---

## 全文总结（面试/复习速览）

### 1. 为什么用“单库 Retrieve”而不是“知识问答 Chat”

- DeerFlow 的 `RetrievalProvider` 契约要求返回 **检索证据（chunks）**，回答由 DeerFlow 自己的模型生成并走 citation 体系；
- 百炼 `POST /api/v2/apps/knowledge/chat` 是 SSE 生成答案的问答接口，包含 LLM 生成和工具调用帧；在 DeerFlow 中再调一次会造成**双重 LLM 生成**、证据模型不匹配、citation 无法进入 `knowledge_sources`；
- 单库 Retrieve `POST /api/v1/indices/rag/index/retrieve` 只需要 `index_id`，不需要发布检索服务，字段与 `RetrievalResult` 最贴合，是首选。

### 2. 关键接口字段（已核对）

- URL：`https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve`
- Header：`Authorization: Bearer <DASHSCOPE_API_KEY>`、`Content-Type: application/json`
- 请求：`index_id`（必填）、`query`（必填）、`rerank_top_n`（1–200，默认 5）、`rerank_min_score`（0–1）、`dense_similarity_top_k`（≥0，≤100 默认上限，0 关闭）、`sparse_similarity_top_k`（≥0）、`search_filters`（数组）；
- **没有 `top_k`、没有顶层 `enable_reranking`**；`rerank_top_n` 才是切片数量；
- 约束：`dense_similarity_top_k` 与 `sparse_similarity_top_k` 不能同时为 0；两路候选数之和（补齐建库配置后）必须 ≥ `rerank_top_n`；否则 HTTP 400 `Index.InvalidParameter`；
- 响应：`success`、`code`（成功为 `"Success"`）、`status_code`、`request_id`、`data.nodes[]`、`data.total`、`data.isDowngrade`；
  - `nodes[]`：`text`、`score`、`metadata`；metadata 常见字段：`doc_id`、`doc_name`、`title`、`hier_title`、`doc_url`、`file_path`、`page_number`（**数组**）、`image_url`（数组）等，因文档类型而异；
- 限流：标准版约 1 QPS，超限 HTTP 429 `THROTTLING.pipelineQPSLimit`；接入时按账号/知识库限流策略重试退避。

### 3. Provider 映射规则（必须守住）

- `capabilities = KnowledgeCapabilities(operations=frozenset({"search", "sources"}))`：search-only，不声明 catalog/dataset_filter，因此不会出现选库 UI；
- `content = node["text"].strip()`；`KnowledgeSource.excerpt` 必须与 `content` 完全一致（`sources.py` 会校验 `excerpt == raw_content`，否则丢来源）；
- `title`：`metadata.title` → `metadata.doc_name` → `"Bailian document"`，截断 500 字符；
- `url`：只有真实 HTTP(S) `doc_url` 且不含 `username/password` 才映射；`file_path` 不当 URL；
- `page`：`page_number` 是数组，**只有唯一正整数**时才映射到 `KnowledgeSource.page`，不能盲取 `[0]`；
- `score`：仅有限数字（非 bool、非 NaN/Inf）才保留；
- `provider="bailian"`；`dataset_name` 只用于展示（来自部署配置 `display_name`），不是内部 ID；
- 错误只返回安全信息：HTTP 状态、业务 `code/request_id` 可以在日志/异常中保留，**绝不打印 API Key、响应正文**。

### 4. 接入配置三步

1. 独立扩展包 `deerflow-extension-bailian`：
   - `@extension(api="0.2.7", name="bailian-knowledge")`；
   - `registry.knowledge_provider("bailian", BailianKnowledgeProvider(config))`；
2. `config.yaml` 的 `plugins:` 添加扩展配置（`workspace_id`/`index_id`/`rerank_top_n` 等），`tools:` 中 `knowledge_search` 配 `use: deerflow.knowledge.tools:knowledge_search_tool` + `provider: bailian`，并开启 `knowledge_base.enabled: true`（`scope_selection_enabled: false`，因为 search-only 没有选库能力）；
3. `.env` 设置 `DASHSCOPE_API_KEY`，重启 Gateway（扩展加载是 startup-only）。

### 5. Vertical slice 组成

```text
用户：“浙江嘉兴现在还能装光伏吗？补贴多少？”
  → /pv-policy-qa Skill 指导流程
  → 规则/知识库优先：knowledge_search（Bailian provider）检索政策 chunks
  → 需要最新政策：policy_fetch_recent 工具（014 的政策爬虫封装）
  → format_result 生成 [citation:标题](#knowledge-source-ID)
  → DeerFlow 模型基于证据回答，带引用、无依据时明确说未覆盖
```

### 6. 验收标准

- `knowledge_search` 能在聊天气泡中返回知识库政策片段，citation 可点击且来自 `knowledge_sources`；
- 工具调用事件中可见 `knowledge_search`，artifact 含 `knowledge_sources_version: 1` 与 `knowledge_sources`；
- 问“没有覆盖的地区/政策”时模型不编造，给出“未覆盖/建议咨询当地”；
- 上游 429/500/业务错误时不返回半真半假的答案，工具返回错误，UI 可见失败；
- MockTransport 单测覆盖：URL/Header/body 字段、nodes 映射、URL/page/score 边界、错误响应；
- 用 10–20 条评测问题记录检索命中、引用正确率、无依据兜底率（见 017）。

---

## 1. Vertical slice 架构

### 1.1 数据流

```text
┌──────────────┐       ┌──────────────────────────────┐
│  DeerFlow UI │──────▶│  Lead Agent (pv-policy-qa)   │
└──────────────┘       │                              │
                       │  knowledge_search(tool)      │
                       │        │                     │
                       │        ▼                     │
                       │  providers.search_provider   │
                       │        │                     │
                       │        ▼                     │
                       │  BailianKnowledgeProvider    │
                       │  POST .../rag/index/retrieve │
                       │        │                     │
                       │        ▼                     │
                       │  data.nodes[] → RetrievalHit │
                       │  → KnowledgeSource           │
                       │        │                     │
                       │        ▼                     │
                       │  sources.format_result       │
                       │  [citation:标题](#knowledge-  │
                       │  source-<id>) + artifact     │
                       │        │                     │
                       │        ▼                     │
                       │  LLM 生成回答 + 引用         │
                       └──────────────────────────────┘
```

### 1.2 组件职责

| 组件 | 职责 | 不做什么 |
| --- | --- | --- |
| 百炼知识库控制台/服务 | 文档上传、解析、切块、embedding、索引、rerank、ACL | 不负责 DeerFlow 的对话编排 |
| `deerflow-extension-bailian` | 调 Retrieve，把响应映射成 `RetrievalResult` | 不做文档管理，不调用 Chat 问答接口，不把 API Key 暴露给模型 |
| `knowledge_search`（core tool） | 读取 scope、校验能力、调 provider、格式化证据/引用 | 不实现百炼 HTTP 细节 |
| `sources.py` | 预算、citation、artifact、来源配套 | 不解析百炼响应 |
| `pv-policy-qa` Skill | 指导模型：澄清地区/时间、检索、引用、无依据兜底 | 不执行检索/不授予权限 |
| `policy_fetch_recent`（014） | 调政策爬虫接口按更新时间拉取最新政策 | 不是全文检索；生产靠同步+索引 |
| LLM（如 DeepSeek） | 基于工具证据组织回答、生成引用 | 不负责事实检索/数值计算 |

---

## 2. 百炼单库 Retrieve 请求/响应（再确认）

### 2.1 请求示例

```http
POST https://llm-xxxx.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve
Authorization: Bearer <DASHSCOPE_API_KEY>
Content-Type: application/json

{
  "index_id": "kb-xxxxxxxx",
  "query": "浙江分布式光伏补贴政策",
  "rerank_top_n": 5,
  "rerank_min_score": 0.2,
  "dense_similarity_top_k": 50,
  "sparse_similarity_top_k": 50,
  "search_filters": [
    {"region": "浙江"}
  ]
}
```

注意：

- `search_filters` 的具体可用字段取决于知识库字段配置/索引结构（如 `doc_id`、`tags`、自定义元数据）；不要臆造字段；
- 若配置了 `dense_similarity_top_k`/`sparse_similarity_top_k`，要满足“不能同时 0、两路之和 ≥ `rerank_top_n`”的约束；不确定时可以不传，让知识库使用建库默认配置；
- `rerank_min_score` 显式传 0 可以降低阈值；不传则使用建库配置；
- 不同地域（如 `cn-beijing`/其它）的 workspace 域名可能不同，优先让部署配置 `endpoint` 可覆盖。

### 2.2 响应示例

```json
{
  "code": "Success",
  "status_code": 200,
  "success": true,
  "message": "success",
  "request_id": "req-...",
  "data": {
    "total": 1,
    "isDowngrade": false,
    "nodes": [
      {
        "text": "分布式光伏补贴按季度结算。",
        "score": 0.91,
        "metadata": {
          "doc_id": "doc-1",
          "doc_name": "浙江光伏政策",
          "title": "浙江分布式光伏补贴政策",
          "doc_url": "https://example.com/policy/1",
          "page_number": [3]
        }
      }
    ]
  }
}
```

判断顺序（推荐）：

1. HTTP 状态码：429 → 限流错误；非 200 → 上游错误；
2. 解析 JSON；`success is True` 且 `code == "Success"` 才继续；
3. 取 `data.nodes`（数组）和 `data.isDowngrade`；
4. 空 `nodes` 是“检索无结果”，不是接口失败；
5. 所有过程不打印响应正文/Authorization。

---

## 3. 完整扩展代码：`deerflow-extension-bailian`

### 3.1 目录结构

```text
deerflow-extension-bailian/
├── pyproject.toml
├── README.md
└── deerflow_extension_bailian/
    └── __init__.py
```

### 3.2 `pyproject.toml`

```toml
[project]
name = "deerflow-extension-bailian"
version = "0.1.0"
description = "Read-only Alibaba Cloud Bailian knowledge retrieval provider for DeerFlow"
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

> 说明：`deerflow-harness` 提供 `KnowledgeCapabilities`/`KnowledgeSource`/`RetrievalHit`/`RetrievalResult`；本地开发时可用 `backend/packages/harness` 的 editable 安装或 `PYTHONPATH`。如果只允许依赖 extension-api，则不能直接 import `deerflow.knowledge`；当前官方 provider 示例（`deerflow-extension-knowledge`/`deerflow-extension-weknora`）都依赖 harness，因此这里按官方做法声明依赖。

### 3.3 `deerflow_extension_bailian/__init__.py` 完整代码

```python
"""Read-only Bailian knowledge retrieval provider (single-index Retrieve API)."""
from __future__ import annotations

import logging
import math
import os
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import AnyHttpUrl, ValidationError

from deerflow.knowledge import (
    KnowledgeCapabilities,
    KnowledgeSource,
    RetrievalHit,
    RetrievalResult,
)
from deerflow_extension_api import extension

logger = logging.getLogger(__name__)


class BailianKnowledgeProvider:
    """Search-only provider using Bailian Knowledge API single-index Retrieve."""

    capabilities = KnowledgeCapabilities(operations=frozenset({"search", "sources"}))

    def __init__(self, config: dict[str, Any]):
        self.api_key_env = str(config.get("api_key_env", "DASHSCOPE_API_KEY"))
        self.api_key = os.environ.get(self.api_key_env)
        if not self.api_key:
            raise ValueError(f"Environment variable {self.api_key_env} is required")

        self.workspace_id = str(config["workspace_id"]).strip()
        self.index_id = str(config["index_id"]).strip()
        if not self.workspace_id or not self.index_id:
            raise ValueError("workspace_id and index_id are required")

        self.endpoint = str(
            config.get("endpoint")
            or f"https://{self.workspace_id}.cn-beijing.maas.aliyuncs.com"
            "/api/v1/indices/rag/index/retrieve"
        )
        self.display_name = str(config.get("display_name", "Bailian knowledge base"))[:500]

        self.rerank_top_n = int(config.get("rerank_top_n", 5))
        if not 1 <= self.rerank_top_n <= 200:
            raise ValueError("rerank_top_n must be in [1, 200]")

        raw_min_score = config.get("rerank_min_score")
        self.rerank_min_score: float | None = None
        if raw_min_score is not None:
            self.rerank_min_score = float(raw_min_score)
            if not 0 <= self.rerank_min_score <= 1:
                raise ValueError("rerank_min_score must be in [0, 1]")

        self.dense_similarity_top_k = config.get("dense_similarity_top_k")
        self.sparse_similarity_top_k = config.get("sparse_similarity_top_k")
        for field, value in (
            ("dense_similarity_top_k", self.dense_similarity_top_k),
            ("sparse_similarity_top_k", self.sparse_similarity_top_k),
        ):
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or value < 0
            ):
                raise ValueError(f"{field} must be a non-negative integer")

        self.search_filters = config.get("search_filters")
        if self.search_filters is not None and not isinstance(self.search_filters, list):
            raise ValueError("search_filters must be a list")

        self.timeout = float(config.get("timeout", 30))
        if not 1 <= self.timeout <= 600:
            raise ValueError("timeout must be in [1, 600] seconds")

        # 测试注入点：允许传入 MockTransport 的 client 工厂，避免跨事件循环复用 client。
        self._client_factory = config.get("client_factory")

    def _client(self) -> httpx.AsyncClient:
        if callable(self._client_factory):
            return self._client_factory(timeout=self.timeout)
        return httpx.AsyncClient(timeout=self.timeout)

    def _payload(self, query: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "index_id": self.index_id,
            "query": query,
            "rerank_top_n": self.rerank_top_n,
        }
        if self.rerank_min_score is not None:
            payload["rerank_min_score"] = self.rerank_min_score
        if self.dense_similarity_top_k is not None:
            payload["dense_similarity_top_k"] = self.dense_similarity_top_k
        if self.sparse_similarity_top_k is not None:
            payload["sparse_similarity_top_k"] = self.sparse_similarity_top_k
        if self.search_filters is not None:
            payload["search_filters"] = self.search_filters
        return payload

    async def search(self, query: str) -> RetrievalResult:
        query = query.strip()
        if not query:
            return RetrievalResult()

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with self._client() as client:
                response = await client.post(
                    self.endpoint,
                    json=self._payload(query),
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            raise RuntimeError("Bailian retrieve request failed") from exc

        if response.status_code == 429:
            raise RuntimeError("Bailian rate limited; retry with backoff")
        if response.status_code != 200:
            raise RuntimeError(f"Bailian retrieve failed: HTTP {response.status_code}")

        try:
            body = response.json()
        except ValueError as exc:
            raise RuntimeError("Bailian retrieve returned invalid JSON") from exc

        if not isinstance(body, dict) or body.get("success") is not True or body.get("code") != "Success":
            code = body.get("code") if isinstance(body, dict) else None
            request_id = body.get("request_id") if isinstance(body, dict) else None
            raise RuntimeError(
                f"Bailian retrieve failed: code={code} request_id={request_id}"
            )

        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        if data.get("isDowngrade"):
            logger.warning("Bailian retrieve returned downgraded results")

        hits: list[RetrievalHit] = []
        for node in data.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            raw_text = node.get("text")
            if not isinstance(raw_text, str):
                continue
            content = raw_text.strip()
            if not content:
                continue
            content = content[:100000]

            metadata = node.get("metadata") if isinstance(node.get("metadata"), dict) else {}

            raw_title = metadata.get("title") or metadata.get("doc_name") or "Bailian document"
            title = str(raw_title).strip()[:500] or "Bailian document"

            url: AnyHttpUrl | None = None
            raw_url = metadata.get("doc_url")
            if isinstance(raw_url, str) and raw_url.strip():
                parts = urlsplit(raw_url)
                if (
                    parts.scheme in {"http", "https"}
                    and parts.hostname
                    and not parts.username
                    and not parts.password
                ):
                    try:
                        url = AnyHttpUrl(raw_url)
                    except ValidationError:
                        url = None

            page: int | None = None
            pages = metadata.get("page_number")
            if (
                isinstance(pages, list)
                and len(pages) == 1
                and type(pages[0]) is int
                and 0 < pages[0] <= 9_007_199_254_740_991
            ):
                page = pages[0]

            try:
                source = KnowledgeSource(
                    provider="bailian",
                    title=title,
                    excerpt=content,
                    dataset_name=self.display_name,
                    url=url,
                    page=page,
                )
            except ValidationError:
                # 不因为单个坏元数据丢弃整条证据；退回不带 locator 的来源。
                source = KnowledgeSource(
                    provider="bailian",
                    title=title,
                    excerpt=content,
                    dataset_name=self.display_name,
                )

            raw_score = node.get("score")
            score = None
            if (
                isinstance(raw_score, (int, float))
                and not isinstance(raw_score, bool)
                and math.isfinite(raw_score)
            ):
                score = float(raw_score)

            hits.append(RetrievalHit(content=content, source=source, score=score))

        return RetrievalResult(hits=hits)


@extension(api="0.2.7", name="bailian-knowledge")
def install(registry, config):
    provider = BailianKnowledgeProvider(dict(config))
    if registry.knowledge_provider("bailian", provider) is not True:
        raise RuntimeError("This host does not support knowledge provider registration")
```

### 3.4 MockTransport 单测（已实测）

```python
import asyncio
import json
import os

import httpx

from deerflow_extension_bailian import BailianKnowledgeProvider


def make_provider(handler, **overrides):
    os.environ["DASHSCOPE_API_KEY"] = "test-key"
    config = {
        "workspace_id": "llm-ws",
        "index_id": "kb-1",
        "client_factory": lambda timeout: httpx.AsyncClient(
            timeout=timeout, transport=httpx.MockTransport(handler)
        ),
    }
    config.update(overrides)
    return BailianKnowledgeProvider(config)


async def test_mapping():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "success": True,
                "code": "Success",
                "status_code": 200,
                "request_id": "req-1",
                "data": {
                    "total": 2,
                    "isDowngrade": False,
                    "nodes": [
                        {
                            "text": " 分布式光伏补贴按季度结算。 ",
                            "score": 0.91,
                            "metadata": {
                                "title": "浙江光伏政策",
                                "doc_url": "https://example.com/policy/1",
                                "page_number": [3],
                            },
                        },
                        {
                            "text": "另一条政策",
                            "score": None,
                            "metadata": {
                                "doc_name": "政策B",
                                "doc_url": "https://user:pass@example.com/x",
                                "page_number": [1, 2],
                            },
                        },
                    ],
                },
            },
        )

    provider = make_provider(handler)
    result = await provider.search("浙江光伏补贴")

    assert seen["url"] == (
        "https://llm-ws.cn-beijing.maas.aliyuncs.com"
        "/api/v1/indices/rag/index/retrieve"
    )
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"] == {
        "index_id": "kb-1",
        "query": "浙江光伏补贴",
        "rerank_top_n": 5,
    }

    assert len(result.hits) == 2
    assert result.hits[0].content == "分布式光伏补贴按季度结算。"
    assert result.hits[0].source.excerpt == result.hits[0].content
    assert result.hits[0].source.url is not None
    assert result.hits[0].source.page == 3
    assert result.hits[0].score == 0.91

    # 带凭据的 doc_url 被丢弃；多元素 page_number 不猜页码。
    assert result.hits[1].source.url is None
    assert result.hits[1].source.page is None


asyncio.run(test_mapping())
```

实测输出要点：

```text
seen url: https://llm-ws.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve
seen auth: Bearer test-key
seen body: {'index_id': 'kb-1', 'query': '浙江光伏补贴', 'rerank_top_n': 5}
hits: 2
first: 分布式光伏补贴按季度结算。 浙江光伏政策 https://example.com/policy/1 3 0.91
second: 政策B None None None
```

可以再补的测试：

- 429 返回 “rate limited”；500 返回 “HTTP 500”；`success=false`/`code!=Success` 抛业务错误；
- `nodes=[]` 返回空 `RetrievalResult`；
- 空 query 不发请求；
- `doc_url` 为 `file_path`/本地路径时不映射；
- 带 `search_filters`、`dense_similarity_top_k`、`sparse_similarity_top_k` 时 body 字段正确。

---

## 4. 接入配置与运行

### 4.1 安装扩展

```bash
make extension-install SOURCE="D:/projects/deerflow-extension-bailian"
make extension-list
```

安装后 `plugins:` 自动写入；手动配置示例：

```yaml
plugins:
  - name: bailian-knowledge
    package: deerflow-extension-bailian
    use: deerflow_extension_bailian:install
    enabled: true
    required: true
    config:
      api_key_env: DASHSCOPE_API_KEY
      workspace_id: "llm-xxxxxxxx"
      index_id: "kb-xxxxxxxx"
      display_name: "光伏政策知识库"
      rerank_top_n: 5
      # rerank_min_score: 0.2
      # dense_similarity_top_k: 50
      # sparse_similarity_top_k: 50
      # search_filters:
      #   - region: "浙江"
      timeout: 30
```

> `required: true`：扩展加载失败会让 Gateway 启动失败；生产可用，开发时可先 false。

### 4.2 配置 `knowledge_search` 工具

```yaml
knowledge_base:
  enabled: true
  scope_selection_enabled: false

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.knowledge.tools:knowledge_search_tool
    provider: bailian
```

注意：

- 如果 `config.yaml` 中已有 RAGFlow/LightRAG 的 `knowledge_search`，**替换**它，不要保留两个同名条目（重复名字会只保留第一个）；
- `knowledge_base.scope_selection_enabled` 对 search-only provider 保持 false：`catalog + dataset_filter` 没有声明，前端不显示选库器；
- 需要让 agent 有 `knowledge` 工具组时，检查 `tool_groups`/agent `tool_groups` 配置；
- `.env` 中增加：
  ```dotenv
  DASHSCOPE_API_KEY=sk-...
  ```
  不要把 key 写进 `config.yaml` 或 `plugins[].config`。

### 4.3 重启与检查

```bash
make stop
make dev
```

检查：

- Gateway 日志应有扩展加载信息；
- `GET /api/knowledge/capabilities?agent_name=lead_agent`（或 `/api/features`）应返回 search/sources 能力，`scope_selection_enabled=false`；
- 聊天中问一个政策问题，观察 SSE 工具调用是否出现 `knowledge_search`，artifact 是否有 `knowledge_sources`；
- 抓 SSE/日志方法见 002/012。

---

## 5. `pv-policy-qa` Skill

### 5.1 完整 `SKILL.md`

```markdown
---
name: pv-policy-qa
description: 解答光伏与电力交易政策问题（补贴、备案、红区、电价、并网）。当用户询问某地能否安装、政策影响、补贴标准或电力市场交易规则时使用。
version: 0.1.0
---

# 光伏政策问答

## 工作流程

1. 确认问题涉及的地区（省/市）和时间范围；缺少关键地区时先向用户澄清。
2. 判断问题类型：补贴、备案、红区、电价、并网、电力市场交易。
3. 优先使用知识库检索工具获取政策依据；需要最新政策时调用政策工具补充。
4. 引用政策时给出来源标题、地区、发布日期、链接（如有），不要编造文号、页码或链接。
5. 规则命中（红区/补贴表）时以规则结果为准，并说明规则版本/日期。
6. 没有检索到依据时回答：“当前政策库未覆盖该地区/问题，建议咨询当地主管部门或补充政策文档”，不要臆测。
7. 区分政策原文、工具返回值和推断，不要把推断写成政策要求。
```

校验（实测）：

```text
(True, 'Skill is valid!', 'pv-policy-qa')
```

放置位置：

- 公共/共享：仓库 `skills/public/pv-policy-qa/SKILL.md`；
- 用户自定义：`{DEER_FLOW_HOME}/users/<user_id>/skills/custom/pv-policy-qa/SKILL.md`；
- 修改后 `POST /api/skills/reload` 或 Capability Center 点 Reload skills。

### 5.2 与 014 的 `pv-business-qa` 的关系

- 014 的 `pv-business-qa` 同时覆盖政策+经营数据，用于 Day 1–3 的工具/Skill 练习；
- 本节的 `pv-policy-qa` 是政策问答 vertical slice 的专用 Skill，流程更聚焦；
- 实际部署二选一或合并：建议先用 `pv-policy-qa` 做政策问答验收，后续把经营问数分支合并成 `pv-business-qa`，避免两个 Skill 职责重叠。

---

## 6. 端到端验证流程

### 6.1 最小验证（不依赖真实百炼 key）

1. 运行 MockTransport 单测（第 3.4 节），确认请求体/响应映射/边界；
2. 用 `registry.knowledge_provider("bailian", provider)` 注册，确认 `validate_provider` 通过（search + sources，async search）；
3. 在本地 `config.yaml` 配置 tools/provider，用真实 `DASHSCOPE_API_KEY` 和测试 `workspace_id/index_id` 启动 Gateway；
4. 聊天输入：`/pv-policy-qa 浙江嘉兴现在还能装分布式光伏吗？补贴多少？`；
5. 浏览器 Network 看 SSE：
   - `event: messages` 中有 AI tool_calls（`knowledge_search`）；
   - 工具结果事件中有 `[citation:...](#knowledge-source-...)`；
   - `updates`/`messages` 里 ToolMessage artifact 有 `knowledge_sources_version: 1`；
6. 点击回答中的 citation，打开/定位来源面板，确认标题/摘录来自返回 slice；
7. 问一个知识库未覆盖的问题，确认模型不编造并给出兜底说明；
8. 临时把 `index_id` 改错或断开网络，确认 SSE 出现工具错误/回答说明失败，而不是编造政策。

### 6.2 真实环境验收清单

- [ ] 百炼控制台：workspace/index 正确、文档已解析可用、检索测试能返回 nodes；
- [ ] `.env` 有 `DASHSCOPE_API_KEY`，且不会出现在日志/SSE/模型上下文（检查 `logs/gateway.log`、RunEvent、checkpoint）；
- [ ] `tools` 中只有一条 `knowledge_search`，`provider: bailian`；
- [ ] Gateway 启动无 extension 加载错误；
- [ ] `knowledge_search` 工具结果中 `source.excerpt == hit.content`（sources.py 校验通过，citation 可点击）；
- [ ] 限流/超时/无结果/业务码失败四种情况都有明确的行为；
- [ ] 10–20 条评测问题通过（见 017）。

### 6.3 常见排错

| 现象 | 可能原因 | 排查 |
| --- | --- | --- |
| 工具不存在/模型不调用 `knowledge_search` | `tools` 未配置或 `knowledge_base.enabled=false`；模型不知道工具 | 检查 config、重启；看 system prompt 工具列表 |
| 报 “Knowledge provider is not configured” | `plugins` 未启用/未重启/`provider` 名字不匹配 | 扩展是否加载；`tools[].provider` 是否为 `bailian` |
| 工具报 HTTP 401/403 | API Key 错误/workspace 不匹配/权限不足 | 检查 `.env` key、workspace_id、北京地域 |
| HTTP 400 `Index.InvalidParameter` | `rerank_top_n`/dense/sparse 组合不满足约束 | 去掉 dense/sparse 让知识库用默认配置，或调整候选数 |
| HTTP 429 | 标准版限流 1 QPS | 降低并发/加退避重试；评测不要并发轰炸 |
| 回答没有 citation | provider 返回空/`excerpt` 与 content 不一致/URL 无效 | 看工具 artifact；单测映射；检查 sources.py 逻辑 |
| 选库 UI 不显示 | 正常：search-only 没有 catalog/dataset_filter | 需要选库时实现 catalog/documents/filter 扩展能力（见 007/008） |
| 页码缺失 | `page_number` 不是唯一正整数 | 不猜页码是正确行为；不要用 `[0]` 强取 |

---

## 7. 与 006/007/008 的关系

- **006**：业务需求与接口（经营问数/政策爬虫）；本笔记的政策问答属于 006 的 #4 模块；
- **007**：百炼 API 核对与 provider 设计原则；本笔记实现其 5.1 的 search-only 版本并补充测试/配置；
- **008**：从零写 provider 的契约/`providers.py`/`sources.py` 机制；本笔记不再重复源码解析，而是落地实现；
- **010/012**：通用 `knowledge_search` 工具/引用/服务端预算；本笔记复用 core，不额外实现一套 citation。

---

## 8. 自测题（附简答）

1. **为什么不用百炼 Chat 接口做 DeerFlow 知识检索？**  
   Chat 是生成式问答（SSE），会二次 LLM 生成，返回的是答案+工具帧而不是检索切片，无法直接映射 `RetrievalResult` 与 `knowledge_sources` citation。
2. **单库 Retrieve 的 URL、鉴权、必填字段是什么？**  
   `POST https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve`，Bearer `DASHSCOPE_API_KEY`，必填 `index_id`、`query`。
3. **`rerank_top_n` 和 `dense_similarity_top_k`/`sparse_similarity_top_k` 的关系？**  
   `rerank_top_n` 是最终返回切片数；dense/sparse 是召回候选数；不能同时为 0，候选数之和需 ≥ rerank_top_n（默认上限 100，解除需工单）。
4. **`KnowledgeSource.excerpt` 为什么必须等于 `hit.content`？**  
   `sources.py` 会校验 `source.excerpt == raw_content`；不一致会丢弃 source，导致 citation 缺失/不可信。
5. **`doc_url` 什么时候可以映射到 `url`？**  
   只有真实 HTTP(S) 地址、host 合法且不含 username/password 时才映射；`file_path` 不可当 URL；带凭据 URL 必须丢弃。
6. **`page_number` 是 `[3]` 和 `[1,2]` 分别怎么处理？**  
   唯一正整数 `[3]` 可以映射 `page=3`；多元素/非正整数无法确定页码，省略 `page`。
7. **为什么 `capabilities` 只声明 `search` 和 `sources`？**  
   search-only provider 没有 catalog/documents/dataset_filter；实现这些协议后才能声明，否则 `validate_provider` 会拒绝，前端也不应显示选库器。
8. **上游返回 `success=false` 但 HTTP 200 怎么办？**  
   视为业务错误，抛异常/返回失败，不把空结果当成功；检查 HTTP 状态后再检查 `code/success`。
9. **如果把 `rerank_top_n` 写成 `top_k` 会怎样？**  
   单库 Retrieve 没有 `top_k` 字段，可能被忽略或返回错误；必须使用 `rerank_top_n`。
10. **政策问答无依据时的正确行为？**  
    Skill 要求明确“当前政策库未覆盖…建议咨询当地或补充文档”，不能编造；`policy_fetch_recent` 只能提供已拉取页内信息，也不能冒充全量检索。

---

## 9. 下一步

- 第 11–14 天：做评测集、加简单 middleware/guardrail、整理项目 README 与面试链路图（见 017）；
- 如果百炼知识库需要选库/选文档 UI：在 provider 增加 `catalog`/`documents`/`dataset_filter`/`document_filter` 与 `search_scoped`，并确认 `search_filters` 的字段映射（`doc_id`/`tags`/自定义字段）。
