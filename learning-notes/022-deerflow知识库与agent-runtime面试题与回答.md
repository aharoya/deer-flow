# 022 - DeerFlow 知识库（Knowledge/RAG）与 Agent Runtime 面试题与回答

> 面向 DeerFlow 项目面试的**知识库**与 **Agent Runtime** 两个专项题库：每题给出「考什么 → 参考回答 → 加分点/追问」，并附 60 秒介绍稿、架构图、核心不变式、源码速查表与常见排错。知识库部分基于 007~010、016 与 `deerflow/knowledge/` 源码；Runtime 部分基于 012 与 `deerflow/runtime/`、Gateway 路由/服务源码及 `backend/docs/`。

---

# 第一部分：知识库（Knowledge / RAG）

## 0. 面试速览

### 0.1 一句话定位

> DeerFlow 的 knowledge 不是内置向量库或 RAG 引擎，而是一套**只读知识检索契约 + 可插拔 Provider + 证据/引用/预算格式化**框架：文档上传、切分、embedding、索引、ACL 都在外部知识库完成；DeerFlow 只负责“按当前用户和本轮 scope 检索证据，并把证据变成模型可引用、前端可验证的 citation”。

### 0.2 白板架构图

```text
浏览器：选库 UI（capabilities 驱动）
   │ knowledge_scope（HumanMessage 上的 v1 快照：all / selected / disabled）
   ▼
Gateway Admission：校验 scope ↔ 能力（不支持 422），写入 server-owned runtime key
   ▼
Worker runtime context：__knowledge_scope_execution = execution_scope(scope)（去掉 display）
   ▼
Lead Agent / Subagent → knowledge_search / knowledge_entries_search / entity_relations_search
   │  从 ToolRuntime.context 取 app_config、扩展快照、scope、身份
   ▼
deerflow.knowledge.tools.execute_knowledge_search
   │  空 query / disabled 拦截 → 能力预检 → resolve provider → search_provider
   ▼
providers.py：能力投影、scope 校验、search_scoped vs search 选择（失败不降级）
   ▼
扩展注册的 RetrievalProvider（RAGFlow 兼容适配 / 轻量 LightRAG / 百炼 / WeKnora ...）
   │  返回 RetrievalResult（hits + KnowledgeSource + depends_on）
   ▼
sources.py：format_result
   ├─ content：[1] [citation:标题](#knowledge-source-<id>) + 摘录（预算整条取舍）
   └─ artifact：knowledge_sources_version=1 + knowledge_sources + layout
   ▼
模型生成回答 + citation；前端按 artifact 解析可点击来源；ToolOutputBudget 可重投影
```

### 0.3 五条必须记住的原则

1. **只读契约**：`knowledge/` 四个核心文件（`contract.py`、`providers.py`、`tools.py`、`sources.py`）不写库、不解析文档、不做索引。
2. **能力显式声明**：Provider 通过 `KnowledgeCapabilities` 声明支持的操作；上层先做能力交集/投影，运行时用 `capabilities.supports()` 判断，不猜实现。
3. **Scope 是约束不是授权**：`KnowledgeRequestContext` 和 scope 只表达“本轮检索约束”；资源权限由 Provider 按连接/当前用户/Agent 策略在每次操作自行校验。
4. **失败不降级**：带 `selected`/过滤的请求若选库无能力或不可访问，必须整体失败，禁止重试成无约束全库搜索。
5. **证据闭环**：`excerpt` 必须与命中正文一致、`KnowledgeSource.id` 只由可见证据哈希、citation 链接与 artifact 来源精确对应；模型自述不能伪造来源。

### 0.4 60 秒介绍稿

> “DeerFlow 的知识库是一套只读检索接入层，不是向量库。核心有五层：`contract.py` 定义统一数据模型和 Protocol 协议，`providers.py` 做能力投影、scope 校验和 provider 解析，`tools.py` 把检索暴露成三个 StructuredTool，`sources.py` 负责 budget、citation 和结构化来源，外部 Provider 通过扩展注册表接入。每次检索都带本轮 scope 和身份上下文，Gateway 在准入阶段先校验 provider 是否有对应过滤能力；执行时如果选中库不可访问就整体失败，绝不降级成全库搜。返回结果同时生成给模型看的文本和给前端用的 artifact，来源 ID 是可见证据的哈希，`excerpt` 必须与正文一致；后续上下文压缩或工具输出外置时，还会按 layout 重新投影，保证引用、来源、依赖关系不失真。”

### 0.5 高频名词速记

| 名词 | 一句话解释 |
| --- | --- |
| 知识库 vs RAG | 知识库是外部存储/索引/检索系统；RAG 是“检索证据 → 组织上下文 → LLM 生成 → 引用”的流程 |
| `KnowledgeCapabilities` | 显式声明支持哪些操作（默认 `{"search"}`，共 12 个可选 operation） |
| `RetrievalProvider` | 最小协议：`capabilities` + `async search(query)` |
| `ScopedRetrievalProvider` | `search_scoped(query, *, context)`，带过滤能力时必须实现 |
| `KnowledgeSource` | 可归属来源证据：`provider/title/excerpt` 必填；`id` 由可见证据 SHA-256 取前 32 位 |
| `RetrievalHit` / `RetrievalResult` | 命中 + 来源 + score + `depends_on`（1-based，只能指向更早 hit） |
| `KnowledgeRequestContext` | 执行上下文：`user_id`、`agent_name`、`scope`、`authenticated_user_id`；**不是授权** |
| `authenticated_user_id` | 宿主认证边界的独立证明，只能由受信边界绑定，不能从 run context/客户端伪造 |
| scope 三模式 | `all`（provider 可访问范围）、`selected`（限定数据集/文档）、`disabled`（禁搜） |
| `content_and_artifact` | 工具返回双通道：文本给模型、artifact 给引用/预算/转发 |
| `knowledge_sources_version: 1` | 共享来源 envelope 版本；读取端强制校验 |
| `depends_on` | 命中依赖前序证据的位置；依赖丢失或来源无效时整条丢弃 |
| `layout` | 记录每条命中的偏移/来源/依赖/截断标记，供后续裁剪与回放重投影 |

### 0.6 回答方法论

- 先给**定位**（只读检索接入层，不是向量数据库），再讲**分层**（contract / providers / tools / sources + scope admission），最后补**安全与证据一致性**（fail-closed、scope 不授权、citation 校验）。
- 不确定的字段/常量不要编，讲清“在哪一层、怎么保证”；被追问实现时再落到文件/函数。
- 不要把 `memory`（DeerMem 长期记忆）说成知识库，也不要把百炼“知识问答 Chat”接口说成 `RetrievalProvider` 该调的接口。

---

## 一、基础概念与架构

### Q1：DeerFlow 有没有自己的向量数据库或 RAG 引擎？知识库模块到底是做什么的？

**考什么**：定位是否准确，能否区分“知识库”“RAG”“记忆”。

**参考回答**：
- 没有内置向量库/embedding/切分/索引引擎。`deerflow/knowledge/` 是**只读检索契约与适配层**：外部知识库（RAGFlow、LightRAG、百炼、WeKnora 等）负责文档摄入、切块、索引、ACL 和检索 API；DeerFlow 负责统一模型、Provider 协议、能力协商、scope 约束、证据格式化、citation 和预算裁剪。
- RAG 是一种应用流程：检索证据 → 放进上下文 → LLM 生成 → 给引用。DeerFlow 的 knowledge 模块位于其中的“检索 + 证据”层，生成由 Lead Agent + 模型 + middleware/prompt 完成。
- 记忆（DeerMem）也不是知识库：它是跨对话的长期记忆，默认 SQLite FTS5/BM25 词法检索，存用户偏好/事实/摘要，不是文档知识库。

**加分点**：`backend/docs/KNOWLEDGE.md` 明确这是 read-only contract；知识库的 create/upload/parse/delete 永远在外部系统。

### Q2：`knowledge/` 里的几个核心文件怎么分工？

**参考回答**：

| 文件 | 职责 |
| --- | --- |
| [`contract.py`](../backend/packages/harness/deerflow/knowledge/contract.py) | 数据模型 + Provider 协议；不含 I/O、不发起检索 |
| [`providers.py`](../backend/packages/harness/deerflow/knowledge/providers.py) | 能力投影/交集、scope 校验、provider 解析、统一调用 `search_scoped`/`search`/`entries_search`/`relations_search` |
| [`tools.py`](../backend/packages/harness/deerflow/knowledge/tools.py) | 三个模型工具入口；读 runtime scope/身份/配置快照；错误脱敏；调用格式化 |
| [`sources.py`](../backend/packages/harness/deerflow/knowledge/sources.py) | `format_result`、引用/来源配对、预算裁剪、`layout` 重投影、`prune_sources`、子代理来源转发 |
| `__init__.py` | 仅 re-export 公共 API |

相邻模块：`knowledge_scope.py` 负责 scope 规范化/去 display；Gateway 的 `knowledge_scope_admission.py` / `routers/knowledge.py` 负责准入与 catalog 代理；扩展注册表 `extensions/registry.py` 提供 `knowledge_provider(name, provider)`。

**加分点**：关注点分离让新知识库只写 Provider 适配器，不碰 tools/sources；改动一处不会牵动模型工具面的稳定 API。

### Q3：知识库和 RAG 有什么区别？DeerFlow 属于哪一层？

**参考回答**：
- 知识库是存储 + 切片/索引 + 管理权限 + 检索 API（类似图书馆 + 索引系统）；RAG 是把检索结果注入模型上下文再生成的应用架构（开卷答题流程）。
- 知识库不一定用向量（BM25/倒排/SQL/图谱也可以）；向量库也不等于知识库。
- DeerFlow 提供 RAG 流程中的检索/证据层和引用闭环；百炼“知识问答 Chat”这种“检索 + LLM 生成”的平台内建 RAG 不适合直接当 `RetrievalProvider`，否则会双重生成、证据无法进入统一 `knowledge_sources` 体系。

### Q4：为什么用 `Protocol` 而不是抽象基类定义 Provider？能力如何声明？

**参考回答**：
- Provider 来自外部扩展，不想强迫它们继承框架基类、引入运行时依赖。`Protocol` 是结构化子类型：只要 `capabilities` 属性和 `async def search(...)` 形状匹配就满足接口，mypy/pyright 能做静态检查；`ABC` 适合需要共享实现或明确继承关系的场景。
- 能力用 `KnowledgeCapabilities(operations=frozenset(...), frozen=True)` 显式声明，默认只有 `search`；运行时用 `capabilities.supports(op)` 判断，而不是 `isinstance` 猜协议（协议也没加 `@runtime_checkable`）。
- 双层约束：`Protocol` 管静态形状，`KnowledgeCapabilities` 管运行时能力广告；注册期 `validate_provider()` 校验“声明了什么操作就必须有对应的 async 方法”，且 filter 能力必须配套对应的检索操作。

**追问：`@runtime_checkable` 能校验签名吗？** 不能，只检查成员是否存在（hasattr 级别），所以这里故意不用它替代能力判断。

### Q5：`KnowledgeSource` 和 `RetrievalResult` 为什么要设计依赖关系 `depends_on`？有哪些校验？

**参考回答**：
- `RetrievalHit` 包含 `content`、`source`、`score`、`depends_on`。`depends_on` 是 1-based 位置，表示该 hit 依赖原始结果中更早的 hit（例如总结性摘录依赖前几条原始证据）。
- `RetrievalResult` 的模型校验要求：依赖位置唯一、必须是正整数、严格小于当前 hit 位置 → 保证证据依赖无环、可追溯，不会有悬空/自依赖/前向依赖；空依赖序列化时省略。
- `KnowledgeSource.id` 由可见证据（provider/title/excerpt/dataset_name/url/page）做 SHA-256 取前 32 位，不暴露 Provider 内部文档/分块 ID；同一证据稳定同 ID，便于去重与 citation。
- `KnowledgeSource.url` 禁止带用户名密码；`score` 禁止 NaN/Inf；`title/excerpt/page` 必须来自实际检索证据，不能按 chunk 序号猜页码。

**加分点**：格式化和后续裁剪都感知依赖——依赖的证据不可见时，依赖它的 hit 整条丢弃，不会留下只有引用链接却没有来源的文本。

---

## 二、Provider 接入与能力协商

### Q6：怎么接入一个新的知识库 Provider？注册和校验流程是什么？

**参考回答**：
1. 在独立扩展包里 `@extension(api="0.2.7", name="...")`，在 `install()` 中调用 `registry.knowledge_provider("my-provider", MyProvider(config))`；连接配置/凭据放在 `plugins[].config` 或环境变量。
2. 注册名校验 `[a-z][a-z0-9_-]{0,63}`，`ragflow`/`lightrag` 为保留名；重复注册报错；`registry.knowledge_provider` 返回 `False` 表示宿主版本不支持。
3. `validate_provider()` 在注册期校验：`capabilities` 类型正确且至少包含一个检索操作；每个声明的操作/能力有对应 **async** 方法；filter 能力必须同时声明对应检索操作。
4. `config.yaml` 的 `tools:` 配 `use: deerflow.knowledge.tools:knowledge_search_tool` + `provider: my-provider`，并开启 `knowledge_base.enabled`（如需选库 UI，`scope_selection_enabled: true` 且 Provider 声明 `catalog` + `dataset_filter`）。
5. 重启 Gateway 让扩展加载（扩展是 startup-only）；运行期工具读取 run 的配置/扩展快照。

**加分点**：校验尽早失败，避免配置错误拖到用户对话时才暴露；Provider 返回的结果仍会被 `RetrievalResult.model_validate` 二次校验。

### Q7：`KnowledgeCapabilities` 支持哪些操作？选库 UI 的开启条件是什么？

**参考回答**：
- 12 个 operation：`search`、`sources`、`catalog`、`documents`、`dataset_filter`、`document_filter`、`entries_search`、`entries_dataset_filter`、`entries_document_filter`、`relations_search`、`relations_dataset_filter`、`relations_document_filter`。
- `/api/features` 只有在 `knowledge_base.enabled && scope_selection_enabled`，**并且**当前 Provider 能力同时支持 `catalog` + `dataset_filter` 时才显示选库；文件级选择还要求 `documents` + `document_filter`。
- `GET /api/knowledge/capabilities?agent_name=...` 返回该 assistant 对应的操作集合和是否启用选择。
- 搜索工具的选择：`knowledge_search`、`knowledge_entries_search`、`entity_relations_search` 分别映射到 `search`/`entries_search`/`relations_search`，`get_knowledge_capabilities` 对已配置的知识工具做**能力交集**，保证一个 scope 对所有已配置工具都可执行。

**追问：只做搜索的 Provider 需要实现 catalog 吗？** 不需要，默认 `{"search"}` 就能工作；只是不能启用选库 UI。`scope_selection_enabled` 配置为 true 也不会让它凭空获得能力，能力预检仍会拒绝不支持的过滤。

### Q8：`KnowledgeRequestContext` 是干什么的？为什么反复强调“上下文不是授权”？

**参考回答**：
- 它是 frozen dataclass，包含 `user_id`（调用者身份）、`agent_name`（当前执行者）、`scope`（执行期快照，去掉 display 标签）和 `authenticated_user_id`（可选，宿主认证证明）。
- 它只提供执行上下文和约束，不是权限凭证：Provider 必须在每次操作（包括全范围搜索）自行校验用户/租户/连接/资源/Agent 策略；不能从调用方元数据推断 tenant 或凭据。
- `agent_name` 是当前执行者：主 Agent 默认 `lead_agent`，子代理取它自己的 `agent_id`；子代理缺身份宁可报错也不回退到 `lead_agent`，避免按 agent 授权时判错权限。委派保留父用户身份与 scope，但 Provider 仍要按执行 Agent 校验。
- `authenticated_user_id` 的语义更强：只有 Gateway 对已验证的 session/PAT 才绑定，不能用客户端 flag、runtime `user_id`、保存的 assistant 配置或存储 owner 恢复出来；普通隔离子代理从已认证父执行继承，durable batch 由 Gateway 启动轮询器发起，不继承提交请求的认证证明；Provider 要开放共享访问时必须要求它与 `context.user_id` 非空且完全一致。

**加分点**：这能防止“调用方传个 user_id 就冒充别人”“子代理把父身份当成自己的授权”这类越权。

### Q9：为什么带 scope/过滤的请求失败不能降级为无约束搜索？

**参考回答**：
- 选中的数据集/文档本身就是用户或调用方的访问边界。`selected` 只做约束、不授予权限；如果选中库不存在/无权限/Provider 不支持过滤，必须整体失败（`PermissionError` 或校验错误），绝不能退化成 `provider.search()` 全库搜索，否则会绕过权限与范围。
- 实现上：`search_provider` 在需要 scope 且 Provider 声明了对应 filter 能力时走 `search_scoped(query, context=context)`；只要实现了 `search_scoped`，即便本次是 `all` 范围也会收到 context，方便按用户动态过滤。
- `search_scoped` 的契约注释明确指出：缺失/不可访问选择必须整体失败，永不重试约束请求为无约束搜索。

**追问：`all` 和 `disabled` 怎么理解？** `all` 表示 Provider 可访问的操作者范围（不是数据库全部），`disabled` 直接阻止知识检索、不进 Provider；search-only Provider 可以接受这两种非过滤模式。

---

## 三、工具链路、Scope 准入与执行

### Q10：一次 `knowledge_search` 从模型调用到返回，完整链路是什么？

**参考回答**：
1. 模型调用 `knowledge_search`（`StructuredTool.from_function(..., response_format="content_and_artifact")`），入口在 [`tools.py`](../backend/packages/harness/deerflow/knowledge/tools.py)。
2. `execute_knowledge_search`：
   - 空 query 直接返回错误；从 `ToolRuntime.context` 读取本轮 `KNOWLEDGE_SCOPE_RUNTIME_KEY`，用 `execution_scope()` 去掉 display；`disabled` 直接拒绝；
   - 取 runtime 快照里的 `app_config` 与 `resolve_run_extensions(context)`，缺失时才回退全局配置；
   - 若带 scope，`validate_scope_capabilities` 对当前配置的知识工具能力交集做校验；
   - `resolve_knowledge_provider` 解析 Provider（通用工具从扩展注册表找 `provider` 名称；RAGFlow/LightRAG 走兼容分支）；
   - `search_provider(...)` 构造 `KnowledgeRequestContext`，调 `search_scoped` 或 `search`（entries/relations 对应各自方法），对返回的 `RetrievalResult` 再 `model_validate`；
   - `format_result(result)` 返回 `(content, artifact)`。
3. 错误边界：`PermissionError` 返回固定文案“selected knowledge scope is not accessible”；其他异常只记录异常类型名，返回通用失败信息，不泄露凭据/内部 ID。
4. `content` 给模型，`artifact` 随 `ToolMessage.artifact` 持久化，供前端解析 citation、预算重投影、子代理转发。

**加分点**：工具描述固定追加“只引用提供的 `[citation:...]` 链接，不得编造来源/位置/关系”，从入口降低引用幻觉。

### Q11：知识库 scope 从哪来？准入怎么做？编辑重跑/恢复时怎么处理？

**参考回答**：
- scope 存放在本轮 HumanMessage 的 `knowledge_scope` 字段快照（`version: 1`，`mode: all | selected | disabled`，`dataset_ids` 最多 100，`document_filters` 最多 1000 个文档 ID）。
- Gateway 准入阶段 `admit_message_knowledge_scope` 规范化并校验：当前 Provider 不支持对应 dataset/document filter 时返回 422，与 UI 是否显示无关；执行前还会再次检查能力，防止运行期配置变化绕过。
- 最终写入 server-owned runtime key；worker 再以 `execution_scope`（去掉 display）写入 runtime context，工具只认这份快照，不信任模型/客户端伪造。
- 编辑重跑（Edit & Rerun）、regenerate、resume 会恢复**原始服务端快照**，不会采用中途变化的 Agent 默认 scope；历史 scope 的 display 标签只用于展示。

**追问：为什么 scope 不放在 system prompt 或模型参数里？** 会被提示注入/模型篡改；放在结构化消息快照 + 服务端准入/runtime key，模型只能看到工具结果，不能修改约束。

### Q12：检索结果怎么变成 citation 和 artifact？如何保证模型看不到“假来源”？

**参考回答**：
- `format_result` 输出模型可见文本：序号 + `[citation:标题](#knowledge-source-<id>)` + 摘录；同时构造 artifact：
  ```json
  {
    "knowledge_sources_version": 1,
    "knowledge_sources": [
      {"id": "<32 位小写 hex>", "provider": "...", "title": "...", "excerpt": "真实摘录"}
    ]
  }
  ```
  可附 `knowledge_result_layout` 记录每条命中偏移、来源 ID、依赖、截断标记。
- 校验规则：
  - `source.excerpt` 必须与命中正文真实片段一致，否则丢弃该 source；只有有效 source 的命中才能满足后续 `depends_on`；
  - `id` 由可见证据计算；读取端会重算 ID 并校验 envelope 版本、source 字段、source handle 和 content 中实际摘录；
  - assistant 文本/自述不构成证据；Gateway 写入与客户端输入会剥离 `knowledge_sources`/`retrieval_sources` 等保留键，只有服务端受信生产者能写；
  - 前端按消息历史里前置 ToolMessage 的 artifact 解析引用，缺失/畸形引用渲染为惰性标签，不编造元数据。

**追问：budget 裁剪会不会切断引用或留下孤儿来源？** 不会：预算默认单条 800 字符、总量 8000，按**整条命中**取舍（先截断正文再打包，不缩短已保留摘录、不改其 source ID）；缺失依赖/无有效来源/无法容纳的命中整条跳过，后续仍可继续装箱；后续 `ToolOutputBudgetMiddleware` 外置或截断时会按 `layout` 重新投影，清理不可见来源并把孤儿引用降级为纯文本。

### Q13：Provider 返回的异常里有 API Key、内部 ID 怎么办？如何做安全测试？

**参考回答**：
- 工具层只记录异常类型名（`logger.warning("Knowledge retrieval failed (%s)", type(exc).__name__)`），对模型/前端只返回通用错误，不打印 `str(exc)`、headers、响应正文。
- Provider 自身返回前要做字段边界：URL 必须是真实 HTTP(S) 且不带凭据；`page` 必须是唯一正整数（例如百炼 `page_number` 是数组，只有唯一正整数才映射）；`score` 只能是有限数（排除 bool/NaN/Inf）；`file_path` 不能当 URL；`excerpt` 与 content 完全一致。
- 测试用 MockTransport 覆盖：URL/Header/请求体字段、响应 nodes 映射、边界字段、429/500/业务错误、输出不含密钥；对返回做 `RetrievalResult.model_validate` 校验。

### Q14：RAGFlow 和 LightRAG 在 DeerFlow 里是什么关系？为什么新 Provider 不建议写进 core？

**参考回答**：
- RAGFlow 是早期内置接入，保留兼容适配器 `RAGFlowKnowledgeProvider`（`community/ragflow/provider.py`），实现 capabilities/search/search_scoped，并支持 catalog/documents、操作者 allowlist、可搜索文档检查、catalog 映射；RAGFlow 的 dataset ID 作为路径段只允许字母数字下划线连字符，防目录穿越和编码分隔符。LightRAG 是 legacy `knowledge_search` 工具路径，单 workspace，不声明 dataset/document filter。
- 新接入统一走**扩展注册 + 通用 core tool**（如百炼、WeKnora 示例），把连接配置、响应映射、凭据留在独立扩展包里；core 只保留契约、策略、证据格式化和工具门面，避免每个知识库都把 HTTP 细节堆进主仓库。
- 旧路径仍兼容：Complete RAGFlow 响应保留原生 v1 快照格式；无完整 locator 时回退共享 contract。两套格式都能读，Gateway 写入时都会剥离保留键。

### Q15：选百炼知识库接入时，为什么用单库 Retrieve 而不是知识问答 Chat？关键字段怎么映射？

**参考回答**：
- `RetrievalProvider` 的任务是返回检索证据（chunks），生成由 DeerFlow 自己的模型做并进入统一 citation 体系。百炼 `POST /api/v2/apps/knowledge/chat` 是 SSE 生成答案的问答接口，再调一次会双重 LLM 生成、证据无法进入 `knowledge_sources`，且 citation 不可控。
- 用 Knowledge API 单库 Retrieve：`POST https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/rag/index/retrieve`，`index_id` + `query`（可选 `rerank_top_n`、`dense/sparse_similarity_top_k`、`search_filters` 等）；不需要发布检索服务。注意没有 `top_k`，切片数量是 `rerank_top_n`；dense 和 sparse 不能同时为 0（按建库配置补齐后两路候选和需 ≥ `rerank_top_n`）。
- 映射：`content = node["text"].strip()`；`KnowledgeSource.excerpt` 必须与 content 完全一致；title 依次取 `metadata.title` → `doc_name` → 默认值并截断 500；url 只接受真实 `doc_url` 且不含凭据；page 只在 `page_number` 数组唯一正整数时映射；score 只保留有限数；`provider="bailian"`；`dataset_name` 只作展示。
- 限流/错误：429 `THROTTLING.pipelineQPSLimit` 等错误返回安全错误信息并退避重试；日志可留 request_id/业务 code，但绝不打印 API Key 和响应正文。

### Q16：双通道 `content + artifact` 与预算外置、上下文压缩怎么配合？

**参考回答**：
- `content` 是给模型的文本（带 citation 链接），`artifact` 是机器可验证的结构化来源；两者分离避免把大 JSON 直接塞 prompt，同时让前端和后续裁剪能精确匹配。
- `layout` 记录每条命中的起止偏移、来源 ID、依赖关系和截断/文件提示标记；`ToolOutputBudgetMiddleware` 之后把工具结果截断或外置到文件时，调用 `budget_dependent_result`/重投影逻辑，按 layout 在更小预算下完整保留条目及其依赖/被引用证据；`prune_sources` 清理不可见来源、把孤儿引用降级为纯文本。
- 历史回放时读取端重新校验显示摘录与 source ID，确保“引用 ↔ 来源 ↔ 依赖”闭环；子代理报告只转发报告实际引用且 ID 校验通过的来源（跨 values 帧累计最多 100 条），普通 `task` 带受界证据附录，避免伪造来源转发父级。

### Q17：知识库模块常见排错有哪些？

| 现象 | 排查顺序 |
| --- | --- |
| 工具不存在/报未配置 | `tools:` 是否有 `knowledge_search` + `provider`，插件是否加载（需重启），`knowledge_base.enabled` |
| 选库 UI 不出现 | `knowledge_base.scope_selection_enabled`，Provider 是否声明并实现 `catalog` + `dataset_filter`（文件级还要 `documents` + `document_filter`） |
| 选库请求返回 422/403 | 当前 assistant 对应 Provider 能力不足；选中 ID 不存在/不属于可访问目录（403/404）；不允许退化成全库 |
| 回答里有引用但前端点不开 | 检查 ToolMessage.artifact 是否有 `knowledge_sources_version: 1`、url 是否合法、content 里的 citation 是否与 source id 一致；是否被 budget 裁剪/外置后 layout 未重投影 |
| citation 缺失 | Provider 返回的 `excerpt` 与 `content` 不一致、或没有提供有效 source；无来源 chunk 只能作为普通文本 |
| 保存/读取历史后引用消失 | 检查 Gateway 是否剥离了客户端伪造的保留键；是否来自 assistant 自述而非 tool artifact |
| 429/超时 | Provider 限流/网络错误；工具层会脱敏返回通用错误，查 Gateway 日志里的异常类型与 Provider 自身 request_id |

---

## 四、知识库面试问答（追问/开放题）

### Q18：如果让你设计一个支持多租户的知识库 Provider，你会怎么保证不越权？

**参考回答**：
- Provider 自己维护用户/租户到连接/空间/索引的映射，每次搜索、catalog、documents 都基于当前已验证身份重新解析资源，不信任调用方传来的 tenant/scope；
- `user_auth`/共享访问场景要求 `authenticated_user_id` 与 `user_id` 非空且完全一致，绝不把普通 runtime user_id 当认证证明；
- `scope` 只做收窄：选中的 dataset/document ID 必须经过 Provider 的访问校验；不存在的资源整体失败（403/404），不降级全库；
- 返回结果去内部 ID、脱敏异常；catalog 只返回有权限且 `selectable` 的条目，ID 长度受限（256 code points）不截断；
- 测试覆盖跨用户/跨租户/伪造 scope/凭据缺失/上游错误脱敏。

### Q19：为什么检索结果要给 `depends_on`？举一个业务场景。

**参考回答**：
- 场景：知识库返回一条汇总性摘录（如“2026 年浙江分布式光伏政策要点：……”），它依赖前两条原始条款摘录。如果返回结果只保留汇总而原始条款因预算被裁掉，模型就会引用一个无法核验的二手结论。
- 用 `depends_on: [1, 2]` 声明依赖后，格式化器只在该 hit 依赖的所有证据都可见且同一 artifact 中有有效 source 时输出它；依赖丢失就整条跳过，保证模型拿到的每条引用都有可追溯的一手证据。

### Q20：knowledge 工具和 MCP 工具、普通工具在架构上的区别是什么？

**参考回答**：
- 普通工具/插件 ModelTool 是通用工具通道；MCP 是外部协议工具接入（stdio/HTTP/SSE），工具发现与调用由 MCP 客户端管；
- knowledge 是**领域专用只读检索契约**，额外提供：统一证据模型与 citation/artifact、能力协商、选库 scope 准入、预算依赖投影、子代理来源转发、认证边界 `authenticated_user_id`；
- 自定义 ModelTool 可以使用 `content_and_artifact` 返回共享 `knowledge_sources` envelope，但不会自动获得 knowledge provider 的 scope 协商与 catalog UI；核心会对 artifact 证据做校验，命名成 `knowledge_search` 本身不授予证据权威。

### Q21：知识库检索和长期记忆（DeerMem）有什么区别？为什么不能混用？

**参考回答**：
- 知识库是企业/外部文档证据，强调来源可归属、citation、权限、scope 选库，检索结果必须可验证；DeerMem 是跨会话的个性化长期记忆，抽取用户偏好/事实、摘要，用于给对话补充背景，不面向文档引用。
- 两者存储/检索/权限模型不同：DeerMem 默认 SQLite FTS5/BM25，知识库走外部 Provider API；把记忆当证据会导致引用来源缺失或把用户偏好误当企业政策。

---

# 第二部分：Agent Runtime

## 0. 面试速览

### 0.1 一句话定位

> DeerFlow 的 Agent Runtime 是 Gateway 内嵌的运行层：它把用户请求变成持久化的 Run，做线程级单写者准入、后台 worker 执行 LangGraph agent、把事件经 StreamBridge 推成 SSE、用 RunJournal/RunEventStore 记录可审计证据、用 Checkpointer 持久化线程状态，并通过租约/恢复机制支持多实例部署与断线恢复。

### 0.2 白板架构图

```text
浏览器 / IM / Scheduler / Extension
     │ POST /api/langgraph/threads/{id}/runs/stream（或 /runs/wait / stateless）
     ▼
Nginx :2026 → Gateway :8001 (FastAPI)
     │ Auth / CSRF / Trace 中间件 + 请求访问校验
     ▼
services.start_run_reporting_reuse
     │ normalize_input → 幂等键 → agent factory → build_run_config
     │ 身份注入（剥离客户端伪造 key）→ 知识 scope 准入 → 项目/引用/调度能力
     │ 初始 checkpoint → RunManager.create_or_reject（线程级单写者准入）
     │ asyncio.create_task(run_agent) → 返回 StreamingResponse(sse_consumer)
     ▼
RunManager（RunRecord 生命周期 / lease 心跳 / 恢复 / 取消）
     │ pending → running → terminal / waiting_for_input
     ▼
worker.run_agent（后台 Task）
     │ preflight → _build_runtime_context → install Runtime/context
     │ assemble_lead_agent（model + tools + middlewares + system prompt）
     │ agent.astream（LangGraph create_agent）
     │   ├─ middleware（sanitize/scope/budget/PII/sandbox/summarize/...）
     │   ├─ 模型调用 / tool loop
     │   └─ checkpoint 写入（RunOwnedSaver 绑定 lease）
     │ publish → StreamBridge（Memory / Redis，有界窗口 + 事件 ID）
     │ finalize：journal flush → run.terminal → Seal → publish_end
     ▼
sse_consumer：bridge.subscribe(run_id, Last-Event-ID) → SSE 帧
     ├─ metadata / messages / updates / custom / values / error / end
     ├─ gap（保留窗口被裁剪）→ 前端重载 durable state 后 join
     └─ heartbeat 保活
     ▼
浏览器 LangGraph SDK/useStream → 更新 messages/state → React 渲染
（并行持久化：RunEventStore（memory/db/jsonl）、Checkpointer、RunStore、ThreadStore）
```

### 0.3 五条必须记住的不变式

1. **一个线程同一时刻只能有一个写者**：本地 admission gate + 锁内检查 + DB `(thread_id) WHERE status IN ('pending','running')` 唯一约束跨进程仲裁；删除、分支、checkpoint 写、artifact 写也走同一线程准入。
2. **Run 在后台执行，HTTP 只消费事件**：`stream_run` 创建后台 Task 并返回 `sse_consumer`；生产者与 HTTP 消费者通过 `StreamBridge` 解耦，断线是否取消由 `on_disconnect` 决定。
3. **只有拥有 lease 的 worker 能提交终态**：终态写入是 CAS/ACK 证明；lease 丢失后的写入被 fence；恢复接管只由原子 claim 成功者执行。
4. **服务端上下文剥离客户端伪造字段**：`user_id`、内部 context key、`knowledge_scope`、保留 artifact 键、`deerflow_*` metadata 等由服务端注入或校验，客户端同名输入会被清理/拒绝。
5. **实时流与持久证据是两条并行通道**：SSE 丢失不影响 RunJournal/RunEventStore；`run.end` 只能在终态提交 + Journal drain 之后由 owning worker 发布，`gap` 是恢复边界不是 run 完成。

### 0.4 60 秒介绍稿

> “DeerFlow 的 Agent Runtime 跑在 Gateway 里，核心是把一次对话做成一个可恢复的 Run。请求先经过 Gateway 的校验、输入标准化、身份注入、知识 scope 准入和幂等检查，再由 RunManager 做线程级单写者准入：本地锁加数据库唯一约束，保证同一线程不会同时跑两个 run。准入后 worker 在后台 Task 执行，先构建 runtime context，再装配模型、工具、中间件和系统提示词，用 LangGraph 的 create_agent 跑模型/工具循环。每个流式 chunk 经 serialize 后 publish 到 StreamBridge，sse_consumer 订阅并写成 SSE；同时 RunJournal 通过回调把 LLM/工具/中间件事件写入 RunEventStore 做审计和回放。断线重连靠 Last-Event-ID，窗口被裁剪时发 gap 让前端重载 checkpoint 再 join；多实例靠 RunStore、worker lease 心跳和孤儿恢复保证只有 lease owner 能提交终态。线程状态由 checkpointer 按 thread_id 持久化，支持分支、regenerate、edit replay 和 HITL 暂停恢复。”

### 0.5 高频名词速记

| 名词 | 一句话解释 |
| --- | --- |
| Run | 一次 agent 执行；状态 `pending/running/success/waiting_for_input/error/timeout/interrupted` |
| RunRecord | 运行记录（run_id/thread_id/status/lease/on_disconnect/…），可持久化到 RunStore |
| RunManager | 线程准入、RunRecord 生命周期、lease 心跳、取消/回滚、孤儿恢复 |
| Worker | `run_agent`：组装并执行 graph、发布事件、收割结果、finalize |
| StreamBridge | 生产者-消费者解耦的事件缓冲（Memory / Redis），支持有界窗口、事件 ID、多订阅者 |
| `Last-Event-ID` / `gap` | SSE 重连游标；窗口被裁剪时返回 gap 而非部分重放 |
| `on_disconnect` | 创建者 SSE 断开时 `cancel`（默认）或 `continue`；`join` 观察者断开不取消 |
| `multitask_strategy` | 同线程已有 inflight 时的策略：`reject`（409）/`interrupt`/`rollback` |
| RunJournal / RunEventStore | 可审计持久事件（LLM/工具/中间件/子代理/交付）；`run.terminal` 是结果权威 |
| `run.terminal` / `run.end` | 终态 singleton（无内容细节）/ 完成后发布的根输出事件 |
| Checkpointer | LangGraph 线程状态持久化；full/delta channel mode；支持 lineage 分支 |
| HITL / `waiting_for_input` | LangGraph interrupt 暂停（澄清/工具审批等），等待 resume，不是终态 |
| Steer / Queue | run 进行中用户追加输入的两种模式（转向当前执行 / 排队下一轮） |
| `__pregel_runtime` | `config["configurable"]` 中注入给 LangGraph 工具的 `Runtime(context=runtime_ctx, store=store)` |

### 0.6 回答方法论

- 先讲**链路**（准入 → worker → agent → 流 → 持久化），再讲**两个不变量**（单写者 + lease 终态），最后讲**异常路径**（断线、取消、gap、HITL、多实例恢复）——面试官最看重异常与并发语义。
- 不要把 LangGraph 的能力说成 DeerFlow 自己实现的：agent loop/graph/checkpoint 由 LangGraph 提供，DeerFlow 做的是运行时编排、隔离、流、持久化、安全与恢复。
- 不背完整 middleware 列表；按“输入边界 → 上下文/状态 → 工具/安全 → 压缩/预算 → 交互/结束”分层说明，被问到再举具体模块。

---

## 五、Run 生命周期与准入

### Q1：介绍下 DeerFlow 的 Agent Runtime，和 LangGraph 是什么关系？

**参考回答**：
- DeerFlow Runtime 位于 `deerflow/runtime/`（harness 内）+ Gateway 路由/服务（`app/gateway/`），负责：Run 准入与状态机、后台 worker 执行、StreamBridge 事件流、checkpoint 持久化与保留、RunEventStore/Journal 审计、run input control、HITL、恢复与多实例租约。
- Agent 的图构建/模型-工具循环由 LangGraph `create_agent` 提供；DeerFlow 在其外做了 runtime context 注入、middleware 链、工具/模型/技能/子代理/沙箱装配、流式协议、持久化、安全与恢复。
- 与 `DeerFlowClient` 的 sync in-process 路径分开：client 直接 yield 原生对象，不需要 Gateway 的 Queue/RunManager/SSE；两条路径共享 `create_agent` 工厂但刻意不强行合并。

### Q2：一次聊天从提交到流式返回，经过哪些关键步骤？

**参考回答**：
1. 浏览器 `InputBox` 组装 HumanMessage/additionalKwargs（含附件、技能引用、知识 scope 等）→ `useThreadStream.sendMessage` → LangGraph SDK `thread.submit` → `POST /api/langgraph/threads/{id}/runs/stream`；
2. Nginx rewrite `/api/langgraph/*` → `/api/*`，转发 Gateway；
3. `thread_runs.stream_run` → `start_run_reporting_reuse`：权限/thread 归属/模型 allowlist 校验 → `normalize_input` → 幂等键检查 → agent factory 解析 → `build_run_config`（服务端夹取 recursion_limit、强制 thread_id、清理 `__` 私有 key）→ 知识 scope 准入 → `inject_authenticated_user_context` 身份注入 → 项目/会话引用/调度能力准备 → checkpoint 初始化 → `RunManager.create_or_reject` 准入 → `asyncio.create_task(run_agent)`；
4. `stream_run` 返回 `StreamingResponse(sse_consumer)`；
5. worker `run_agent`：preflight → `try_start`（pending→running CAS）→ 构建并安装 runtime context → `assemble_lead_agent` 组装 model/tools/middlewares/system prompt → `agent.astream` → chunk `serialize` + `bridge.publish` → 结束/取消/异常处理 → `finalize` → `bridge.publish_end`；
6. `sse_consumer` 从 bridge 订阅并按 `Last-Event-ID` 输出 SSE 帧（metadata/messages/updates/custom/values/error/end/gap/heartbeat）；
7. 前端 SDK `useStream` 累积消息与状态，`onFinish` 刷新缓存；同时 RunJournal 写持久事件。

### Q3：为什么一个线程同一时刻只能有一个 run？怎么保证跨进程也成立？

**参考回答**：
- 原因：同一线程共享消息历史、checkpoint 链、workspace/artifacts；两个 run 并发写会破坏状态一致性和分支血缘。所有写线程的操作（`run`、`checkpoint_write`、`artifact_write`、`artifact_archive`、`branch`、`delete`）都走同一套线程级 admission。
- 保证：
  - 进程内：`_admission_locks.hold(thread_id)` + `RunManager._lock` 检查本地 inflight（pending/running/finalizing 等）；
  - 跨进程：持久化 `create_thread_operation_atomic` 在事务里插入 run，DB 有 `(thread_id) WHERE status IN ('pending','running')` 的部分唯一索引；冲突时按策略处理或读取已有 row 做幂等复用；
  - `multitask_strategy`：`reject` 默认返回 409；`interrupt`/`rollback` 在同一事务里标记旧 run 为 interrupted 并触发取消/回滚，需要 `runs:cancel` 权限；
  - 数据库行与本地注册表同步更新，非 run 的线程操作复用 `reserve_thread_operation`。

**加分点**：admission 门是线程级的，不只是“检查再写”两步；并发窗口由锁/事务/唯一约束封死，防止两个请求都以为自己是空线程。

### Q4：为什么创建 run 的请求不能重试？幂等怎么做的？

**参考回答**：
- 创建 run 是**非幂等写**：如果服务端已创建并执行、但响应丢失，客户端盲目重试会创建第二个 run（甚至重复产生外部副作用）。因此前端 SDK 对创建 run 的请求设 `maxRetries: 0`；只有读 SSE/join 才可重试。
- 服务端另做幂等：支持 `Idempotency-Key`，`_find_admitted_run_for_idempotency_key` / `create_or_reject` 若命中同一个 key 返回已有 record（`idempotency_reused=True`）；同一 key 但请求内容/input hash 不同返回 409，防止把不同请求误当重放。
- 消息补齐稳定 ID（`_assign_missing_run_input_message_ids`）便于幂等和回放；客户端提交的 metadata/private keys 会被清洗。

### Q5：`multitask_strategy` 三种值分别是什么语义？

**参考回答**：
- `reject`（默认）：线程已有活跃 run 时返回 HTTP 409，不打断旧任务；
- `interrupt`：取消旧 run，状态置 `interrupted`，保留旧 checkpoint，新 run 继续；
- `rollback`：终止旧 run 并按 rollback point 恢复 checkpoint（状态记 error，"Rolled back by user"），再允许新 run；回滚恢复完成前终态发布要等待 restoration。
- 三者都走同一原子线程操作；`interrupt`/`rollback` 要求调用方有 `runs:cancel` 权限。

### Q6：Run 有哪些状态？`waiting_for_input` 为什么不算终态？

**参考回答**：
- `RunStatus`：`pending`（已准入待 worker 启动）、`running`、`success`、`waiting_for_input`、`error`、`timeout`、`interrupted`。
- `waiting_for_input` 是 HITL 暂停：LangGraph interrupt（澄清问题、工具审批等）让图停在可恢复点，等用户 `Command(resume=...)` 后由新 run 续跑。它不是成功也不是失败；goals、交付校验、batch continuation、edit-replay 回滚都必须保留该暂停；新的 run 不能丢弃暂停状态。
- 暂停的 run 不发布 `run.end`，由恢复后的 run 在最终终止时发布；`run.terminal` 只有 worker 确认的最终业务结果（`success/error/interrupted/timeout`）。

**追问：Clarification 和 HITL approval 都走这个吗？** 是，都是 LangGraph interrupt 暂停 + resume；交互策略（`RunInteractionPolicy`）决定是否允许向人提问，非交互模式必须用已有上下文做最小可逆假设或结构化 `BLOCKED`，不能同步等人。

---

## 六、Worker、Agent 组装与 Middleware

### Q7：`worker.run_agent` 主要做哪几件事？

**参考回答**：
1. **preflight**：解包 RunContext，归一化 stream modes（`messages-tuple` → `messages`），创建 RunJournal，等待同线程前一个 run finalize，`try_start` pending→running 屏障（取消竞争在此处理），做 checkpoint channel mode 兼容检查、workspace 快照、发布 metadata 事件；
2. **runtime context**：`_build_runtime_context` 合并调用方 context（剥离服务端字段并加入 app_config、扩展快照、project、知识 scope execution_scope、RunJournal、input control、HITL ApprovalRuntime 等），`_install_runtime_context` 写入 `config["context"]` 与 `configurable.__pregel_runtime`；
3. **agent 组装**：`assemble_lead_agent` 解析模型/授权、装配工具（config/builtin/MCP/subagent/deferred）、构建 middleware 链、生成 system prompt、`create_agent` 编译图；
4. **执行与发布**：`_stream_once` 持有线程级 checkpoint 锁，按 `stream_mode` 调 `agent.astream`，检查 abort、处理 pause/fallback、serialize 并 publish 到 bridge；关闭 stream 的 `finally` 防止泄漏；
5. **收尾**：根据取消/异常/交付/pause 设置终态（取消优先）；`finalize` 关闭 input control、flush journal、记录 workspace changes/usage/delivery receipt、确认 `run.terminal` 与 Evidence Seal、释放 finalizing barrier、`bridge.publish_end`。

### Q8：`assemble_lead_agent` 怎么组装 Agent？`create_agent` 实际是谁？

**参考回答**：
- 解析运行配置（model_name、is_plan_mode、subagent_enabled、agent_name、thinking_enabled、reasoning_effort 等），解析自定义 agent 配置/记忆策略；
- 模型：`_resolve_model_name` + `authorize_selected_model` 校验权限 → 解析 reasoning contract/fallback → `create_chat_model` 反射 `config.yaml` 的模型类（OpenAI/DeepSeek/Anthropic 等，有些包装成 Guarded 类），实例化 LangChain ChatModel；
- 工具：`get_available_tools` 选配置工具、内置工具、MCP 缓存/个人工具、子代理工具、deferred 工具过滤、授权过滤；
- 中间件：`build_middlewares` 组装共享基础链 + Lead 专属链 + 扩展中间件，再插入 HITL/审批；
- 系统提示词：`apply_prompt_template`（技能索引、子代理信息、memory、plan/capabilities、MCP routing hints、动态 context 等）；
- 最终调 LangChain `create_agent(model=chat_model, tools=final_tools, middleware=..., system_prompt=..., state_schema=get_thread_state_schema(mode), context_schema=dict)` 编译图。模型/工具循环、ToolNode 路由、流式 chunk 由 LangGraph 负责，DeerFlow 负责装配和外围运行时。

**追问：工具/中间件怎么拿到 `app_config`、user_id、知识 scope？** 从 `ToolRuntime.context` 读，它来自 worker 注入的 `runtime_ctx`（挂到 `__pregel_runtime`），而不是全局单例或模型参数。

### Q9：Middleware 链的执行顺序有什么坑？举几个关键 Middleware 的职责。

**参考回答**：
- `create_agent` 对 middleware 的调用顺序不同：
  - `before_agent`/`before_model`：列表正序（0→N）；
  - `after_model`/`after_agent`：列表反序（N→0），所以列表尾部的 `ClarificationMiddleware` 可能最早看到模型输出；
  - `wrap_model_call`/`wrap_tool_call`：洋葱模型，列表第一项是最外层 wrapper（外→内）。
- 关键职责分层：
  - **输入/模型边界**：`InputSanitizationMiddleware`（最外层净化用户/外部输入，防提示注入）、`KnowledgeScopeMiddleware`、`ToolResultSanitizationMiddleware`、`PiiRedactionMiddleware`（若启用）；
  - **输出预算**：`ToolOutputBudgetMiddleware`（超大工具输出外置到文件/按证据重投影）；
  - **线程/环境**：`ThreadDataMiddleware`（workspace/uploads/outputs 目录）、`UploadsMiddleware`、`SandboxMiddleware`（获取/释放沙箱、skills 投影）；
  - **工具安全/一致性**：`ToolReceiptMiddleware`（收据）、`ArtifactResolutionMiddleware`、`GuardrailMiddleware`、`ReadBeforeWriteMiddleware`、`ToolErrorHandlingMiddleware`（错误脱敏）、`ToolApprovalMiddleware`（HITL 暂停）；
  - **上下文/交互/结束**：`DynamicContextMiddleware`（日期/记忆以 system-reminder 注入首条 HumanMessage 保持 system prompt 静态）、`SkillActivationMiddleware`（/skill 激活与权限）、`DurableContextMiddleware`、`DeerFlowSummarizationMiddleware`（摘要压缩）、`TodoMiddleware`、`TitleMiddleware`、`MemoryMiddleware`、`LoopDetectionMiddleware`、`TokenBudgetMiddleware`、`ClarificationMiddleware`、`RunInputMiddleware` 等。

**加分点**：外层先处理不可信输入，内层处理模型/工具；错误处理和审批放在工具调用边界；动态上下文放在消息而非 system prompt 以利于 prefix cache。

### Q10：ThreadState 里有哪些状态？为什么需要 reducer？

**参考回答**：
- `ThreadState` 继承 LangGraph `AgentState`，包含 `messages`、`title`、`artifacts`、`todos`、`goal`、`viewed_images`、`promoted`、`delegations`、`skill_context`、`tool_artifacts`、`summary_text` 等字段，各自有 reducer。
- reducer 决定并发/增量更新如何合并（如消息按 id 合并、artifacts 去重累加、todos 覆盖等），保证 middleware、工具 Command 更新、子代理和前端 updates 不会互相覆盖或产生重复。模型看到的历史文本与前端 state 来自同一组事件/checkpoint。

### Q11：工具调用在 Runtime 中怎么走？为什么说 `ToolRuntime.context` 是权威来源？

**参考回答**：
- 模型输出 `tool_calls` → LangGraph ToolNode 路由到工具节点 → `wrap_tool_call` 中间件链（收据/安全/预算/错误处理/审批等）→ 执行具体工具 → 返回 `ToolMessage`（可能带 artifact）→ 写回 state → 下一轮模型调用。
- 工具的运行时依赖（当前用户、thread/run、app_config、扩展快照、知识 scope、沙箱状态、HITL/审批、journal）由 worker 构建的 `runtime_ctx` 提供，通过 `Runtime(context=...)` 暴露成 `ToolRuntime.context`。服务端-owned key 不能被客户端 context 覆盖，且不会从 checkpoint 恢复伪造值。

---

## 七、流式输出、断线与事件

### Q12：为什么要 `StreamBridge`？Memory 和 Redis 两种实现分别适合什么场景？

**参考回答**：
- 生产者（worker 后台 Task）和消费者（HTTP SSE/`/wait`/IM watcher）生命周期不同：浏览器可能慢、断开、重连、多人观察同一 run；Bridge 提供解耦、缓冲、事件 ID、多订阅者 fan-out、心跳与 END 哨兵。
- MemoryBridge：单进程、低延迟，支持按 run 的 Condition、有界队列（默认 256 数据事件）、深拷贝隔离生产者/订阅者对象、generation/close fence；适合本地/单实例。
- RedisBridge：跨 Gateway 实例共享事件流，支持多观察者、重连/恢复、producer lease、原子 Lua 发布/END、retained TTL、stream cleanup；生产多实例部署要求 Redis 并保持 version 升级约束。
- 两者都只保留有限窗口；`Last-Event-ID` 只在窗口内完整重放。

### Q13：SSE 事件有哪些？前端怎么消费？为什么聊天默认不请求 `values`？

**参考回答**：
- 事件：`metadata`、`messages`（前端请求 `messages-tuple`；`messages` 是 LangGraph graph 层，`messages-tuple` 是 LangGraph Platform SDK HTTP 层，worker 显式翻译）、`updates`、`custom`（`task_*` 等）、`values`（完整 ThreadState 快照）、`error`、`end`、`gap`、`: heartbeat`。
- `messages-tuple` 是 delta：SDK 按 message id 累积 `AIMessageChunk`、替换完整消息；`updates` 只合并非 messages 状态（artifacts/todos/goal 等），否则会重复消息；`custom` 驱动子任务卡片、进度事件。
- 聊天默认只请求 `["messages-tuple","updates","custom"]`，去掉 `values`：SDK lazy message tracking 会为了 values 重发完整 thread state，聊天只需增量事件；重连 hydration 时再按需取 values/state。

**追问：`custom` 事件如何同时给 callback 消费方？** 通过 `deerflow.utils.custom_events` helper 先写 `custom` stream，再 best-effort `dispatch_custom_event`，使 `astream_events(version="v2")` 的 `on_custom_event` 也能观察到同一事件；内置 payload 必须有非空字符串 `type`。

### Q14：浏览器断线重连怎么工作？`gap` 和 `Last-Event-ID` 是什么？

**参考回答**：
- 每个流事件有递增 ID（SSE `id:`）；浏览器重连带 `Last-Event-ID`，`bridge.subscribe(run_id, last_event_id)` 若游标仍在保留窗口则从下一条继续。
- 游标已被裁剪/流已清理时 bridge 返回 `StreamGap`，`sse_consumer` 输出 `event: gap`（没有 `id:`，也没有正常 `end`）并关闭当前订阅；它只是恢复边界，不触发 `on_disconnect=cancel`。
- 前端 `recoverStreamReplayGaps`：收到 gap 后不把 run 当结束、不取消 run；重新加载 durable state（thread checkpoint/history），再用 `latest_available_event_id` 或空 cursor `joinStream`；最多连续恢复 5 次，超限抛 `StreamReplayGapError`。`on_disconnect` 的 `cancel` 语义只针对创建者原始 SSE 连接；`join_run` 的观察者断开不取消。

**加分点**：游标视为不可信输入要校验；MemoryBridge close 是 generation fence，拒绝迟到写入、不消耗序号、END 幂等，防止旧 run 写入新流。

### Q15：`on_disconnect` 两种模式有什么不同？取消、rollback、steer/queue 怎么区分？

**参考回答**：
- `on_disconnect=cancel`（默认）：创建者的 SSE 消费断开且被观察到时取消后台 run；`continue`：后台继续跑，客户端以后可 join 读取。观察者 join 断开不触发取消（`apply_on_disconnect=False`）。
- `multitask_strategy=interrupt`：新 run 抢占时终止旧 run，保留旧 checkpoint（状态 interrupted）；`rollback`：按 rollback point 恢复 checkpoint（最终 error/回滚结果），旧 run 的 `interrupted` ACK 是中间状态，发布要等恢复完成。
- run 进行中用户追加输入分两种模式：`steer` 注入当前执行（可能打断/重规划，子代理用 `ChildInputGate` 协调、被 steer 打断的子代理保持暂停），`queue` 排队到后续 turn；由 `RunInputControl`/`RunInputMiddleware` 管理，子代理/并行工具调用也有对应 gate。

### Q16：`RunJournal` 和 SSE 是什么关系？为什么 `run.end` 必须由 owning worker 发？

**参考回答**：
- 两条并行通道：SSE 是实时消费（StreamBridge → sse_consumer），可能丢/断开；`RunJournal` 是 LangChain callback 驱动的持久事件记录（写入 RunEventStore），用于审计、历史/回放、token usage 聚合、workspace changes、子任务步骤、交付证据等。
- 事件契约：每条事件有 `thread_id/run_id/seq/event_type/category/content/metadata/created_at`；`seq` 是线程全局递增（不是 run 内），DB 还有独立 high-water mark 防止删除后序号复用；category 包括 `message`、`trace`、`outputs`、`error`、`middleware`、`context`、`subagent`、`workspace`。
- 终态权威：`run.terminal` 是 `(thread_id, run_id, event_type)` 的 singleton（`put_if_absent`），由 owning worker 在终态提交 ACK 后确认；内容只含 `status`（success/error/interrupted/timeout）和 `recovered` 标记。`run.end` 在终态提交 + Journal drain 完成后由 owning worker 发布一次，`metadata.status` 与之匹配；暂停的 run 不发布 `run.end`。
- 证据顺序（finalizing barrier 内）：完成回调 → 冻结/drain Journal → 校验终态权威并确认 singleton → 捕获 Evidence Receipt 边界 → 持久化 Evidence Seal → 释放 barrier → 发布 SSE END。

**加分点**：`created=False` 不证明成功或冲突；写入结果未知（UNKNOWN）不 seal 为完整；崩溃恢复只有原子 claim 成功的接管者能发 `recovered: true` 的 terminal，不能覆盖原 owner 的已确认结果。

---

## 八、Checkpoint、并发恢复与多实例

### Q17：LangGraph checkpoint 在 DeerFlow 里怎么用？为什么有 full/delta 两种模式？

**参考回答**：
- `agent.checkpointer` 在每个 LangGraph super-step 保存线程状态，按 `thread_id` 隔离；checkpoint 形成 parent 链，支持 resume、branch、regenerate、edit replay、HITL 暂停恢复。
- channel mode 有 `full` / `delta`：delta 只保存变化量，节省存储/序列化但可能增加读取复杂度；channel mode 在进程生命周期内固定，full reader 拒绝 delta checkpoint；`CheckpointStateAccessor` 必须配合线程有效 schema 使用并保留 mode、parentage、pending writes。
- 写保护：`RunOwnedSaver` 检查当前活跃 run lease，避免旧 worker/失去所有权的写者覆盖；PostgreSQL checkpoint 写入与 run row 锁在同一事务，并用 `clock_timestamp()` 在锁后检查 lease 过期；完成终态前必须先完成 run 相关的 checkpoint 写入。

### Q18：分支、重生成、编辑重跑和 checkpoint 血缘有什么关系？

**参考回答**：
- 这些操作需要找到“目标消息之前的 replay base”。`checkpoint_lineage.py` 沿 `parent_config` 祖先链查找，而不是按全局时间顺序扫描，因为 regenerate 会产生 sibling branches，时间顺序可能选错分支。
- replay base 必须是 **settled checkpoint**：`has_pending_tasks` 为 false（没有 scheduled `next` tasks）。中途 checkpoint 可能处于“某节点即将执行”的状态，恢复会重放该节点写入；message id 也不能排除，因为 middleware 可能改过 id（如 DynamicContextMiddleware 把首条用户消息改成 `{id}__user`）。缺失证据的 degraded 路径保持宽松而不是误判。
- 新分支先写 pre-user replay anchor 再写可见 head，保留 materialized state（full/delta 都适用）；显式 lineage 断裂/成环/无效链接 fail closed；并发写入受线程 ownership reservation 保护。
- 编辑重跑暂停在工具审批时仍是当前 attempt；只有失败/超时/取消才恢复 pre-edit checkpoint，暂停后的 resume 是普通 run，失败保留编辑。

### Q19：Checkpoint 保留/清理为什么不能简单按时间删？保护集是什么？

**参考回答**：
- Checkpoint 是每线程的 parent chain，简单删旧行会静默破坏功能：branch/regenerate 找不到祖先抛 `CheckpointLineageIntegrityError`，显式 resume 丢失目标。
- 保护集（contract）：
  1. 显式 resume target（客户端可能仍持有的 checkpoint_id）；
  2. branch ancestors（从可分支 head 回溯到最老可分支消息之前的整条 ancestor 链）；
  3. pending writes（未提交/进行中的状态，不是垃圾）；
  4. duration-only chain links（被后续 run fork 的 duration-only checkpoint，删需 graft 重写 parent_config）；
  5. 每线程最新可恢复 checkpoint。
- 可安全删的形态是 leaf sibling branches 和无后代的 trailing duration-only leaf；生产入口 `enforce_completed_run_retention` 在下一次同线程 run 赢得持久 admission 后、首次 checkpoint 读前执行，且只操作有界的两层 lookup/leaf deletion，保护当前 run 的 checkpoint_id 与 checkpoint_map selector；不完整/不可证明安全的删除不 ship。旧 duration leaf 还承载历史 fast-path 缓存，删除会触发回退扫描和重写。

### Q20：多 Gateway 实例下 Run 的 lease、心跳和孤儿恢复怎么设计？

**参考回答**：
- 每个 run 记录 owner worker/lease 过期时间；RunManager 后台 heartbeat 续租，只有 lease owner 能提交终态/继续 checkpoint 写；租约丢失后写入被 fence（记 `ownership_lost`、跳过状态更新等）。
- 启动时 `reconcile_orphaned_inflight_runs()` 和周期恢复扫描处理无主 run：先原子 claim 过期 lease，再把 orphan run 持久化为 `error`（`stop_reason=orphan_recovered`），随后走 Gateway stream terminalization 发布 `END_SENTINEL` 并安排 stream cleanup；恢复 task 是受监督 single-flight，慢任务不堆积、不阻塞 lease heartbeat。
- 恢复写入采用一次性 target 绑定 claim 的 Run identity，`recovered: true` 只能由成功 claim 的接管者写；已有详细 delivery receipt 不被覆盖；并发删线程赢过过期恢复，防止复活孤儿事件。
- Redis producer lease：durable admission 前取得短租约，经 request task → worker → finalizer 转移并保留到 END；只有显式 `orphan_recovered` 或 durable terminal + 已失效 producer lease 才在 heartbeat 触发 END fallback，active/untracked producer 继续等待，避免截断尾帧；Redis END 用 Lua 原子校验 token/检测重复追加，重复调用至多追加一个 END。

### Q21：`RunRecord` 的终态提交为什么复杂？有哪些竞态和防护？

**参考回答**：
- 竞态：取消与正常完成竞争、旧 worker 失去 lease 后迟到写、请求重试、崩溃在写终态/写证据/发 END 之间、恢复与 owner 竞争、SSE 断开。
- 防护：
  - `set_status_if_not_cancelled`/CAS：取消优先，只有当前 run 合法状态迁移能成功；终态 ACK 返回后才算拥有发布权威；
  - 只有一个中台提交终态，finalizing barrier 挡住下一 run 直到清理/证据完成；
  - Journal 先 flush/drain，`run.terminal` singleton 确认，Evidence Receipt 边界捕获 + Seal，最后才发 SSE END；barrier 释放早于 END，保证下一条消息能立即准入而不被慢清理阻塞；
  - 任何终态阶段取消/失败都有外层 teardown guard：关闭 stream iterator、RunJournal.close、清理 runtime context/图引用、调度 bridge/run-record 清理与 GC，避免资源泄漏；
  - 异常写入未知不 seal、不伪造成功；终态失败不重写已 ACK 业务状态。

### Q22：HITL 工具审批怎么和 Runtime 状态机配合？有哪些边界？

**参考回答**：
- 独立于 interaction/reasoning 模式的可选 `hitl_approval` 策略（Ask/Auto/Full + 强制 deny/ask 规则 + 运营上限）。工具调用在**执行边界**通过 LangGraph interrupt 暂停，durable run 变 `waiting_for_input`；resume 用 `Command(resume=...)` 消耗 pending action，compare-and-swap 绑定每个 pending action 的 request ID，并行 interrupts 按图 ID 路由。
- Auto：用一个独立的、无工具的 reviewer 审视原始用户意图和精确绑定操作；review 结果 checkpoint 化，resume 不能拿新裁决或悄悄换参数；模型结果不能覆盖宿主策略/内层授权；invalid/uncertain 仍需人工，拿不到回答则 fail closed。
- 交互式子调用经 parent-owned bridge 限时等待（session 认证、owner scoped HTTP 回答）；取消/过期/所有权丢失/worker 重启作废 live request；unattended parent 不能开 child 等待，没有 bridge 的 child fail closed。
- 没有稳定审批决策的调用（null/重复 call id）绝不暂停，而是从模型响应中剥离并给出可见拒绝说明，避免永久卡住线程；旧版本已保存的坏 pause 不被自动清理，需新开线程。

### Q23：Run Journal / RunEventStore 有哪些后端？多进程怎么选？

**参考回答**：
- `run_events.backend` 默认 database（`db`），可选 `memory`、`jsonl` 或扩展注册后端；`memory` 仅进程内，`jsonl` 是单进程存储（LF 分行、崩溃尾部恢复），多进程必须用 DB store。
- DB store 维护每线程 high-water mark，删除 run 不降低/复用 seq；同一线程事件写受 in-process lock + PostgreSQL advisory locks（mutation fence）串行化；事件读取传可信用户身份，RunRecord owner 与持久 row 匹配。
- 事件存储、RunStore、ThreadStore、Checkpointer 各有职责：事件是可追加审计记录，RunStore 是 run 生命周期行，checkpoint 是图状态，不能互相替代。

### Q24：权限、身份和不可信输入在 Runtime 里怎么收口？

**参考回答**：
- Gateway 入口验证 thread 归属/访问（owner）、模型 allowlist、请求 origin，内部调用用受信 owner header；
- `normalize_input` 只留合法 channel，剥离伪造的 `deerflow_*` metadata/verdict 等；`build_run_config` 强制 thread_id、夹取 recursion_limit、删除客户端 `__` 私有 context key；`merge_run_context_overrides` 只允许白名单覆盖；非内部调用 `strip_internal_context_keys`；
- `inject_authenticated_user_context` 清除客户端 user_id，写入真实认证身份（user_id/user_role/oauth 等），服务端 context key（scheduler、conversation reader、agent MCP authority 等）由 server 安装且不接受调用方副本；
- 知识 scope 准入校验能力；artifact 保留键（knowledge_sources/retrieval_sources 等）从客户端与 checkpoint 写剥离；interaction_mode/non_interactive 等 internal-only key 不能从公共请求伪造；
- RunJournal/事件读取按 owner/user scope；stream 重连 cursor 视为不可信输入校验；错误消息统一脱敏。

### Q25：Runtime 常见排错怎么查？

| 现象 | 排查顺序 |
| --- | --- |
| 提交返回 409 | 同线程有 inflight run（`multitask_strategy=reject`）；查 RunManager/RunStore 活跃行；等待或带 cancel 权限用 interrupt/rollback |
| 页面一直转圈 | 查 worker 是否启动（`run_agent` 日志/task 状态）、SSE 是否收到 metadata；bridge 是否 END/心跳；Gateway/Nginx buffering 是否关闭 |
| 断线后重连看到 gap | 正常恢复边界：前端应重载 checkpoint/history 后 join；若反复 gap 查 `queue_maxsize`/慢消费者/Redis TTL 与 stream cleanup |
| run 卡在 pending | worker 未启动/未 `try_start`、前一个 run finalizing 等待、lease/orphan 恢复；查 RunStore 状态和 heartbeat |
| 状态是 waiting_for_input 不结束 | 等 HITL approval/clarification 的 resume；查 pending interrupts/approval request id；不是卡死也不是终态 |
| 同一线程两个 run 抢写/状态错乱 | 检查是否绕过 admission 的直接写（checkpoint/artifact/branch）；确认 DB 部分唯一索引和 `reserve_thread_operation` 生效 |
| 多实例下 run 被误取消/收不到尾帧 | 检查 Redis bridge、producer lease 配置（producer_lease_recovery_enabled 升级门）、Gateway 是否统一 stream mode、lease heartbeat |
| 消息顺序/重复异常 | 查 message seq stamping（`deerflow_seq` 仅 root values）、RunJournal message identity（provider call id 不等于消息身份）、前端 messageId 合并 |

---

## 九、Agent Runtime 面试问答（追问/开放题）

### Q26：为什么 `tools` 调用结果的文本和前端状态能保持一致？

**参考回答**：
- 模型侧文本来自 LangGraph `messages` mode（`AIMessageChunk`/`ToolMessage`），流式经 worker serialize + bridge → SSE；前端 SDK 按 message id 累积 delta，同时 `updates` 只合并 artifacts/todos 等非消息状态，避免重复。
- 持久侧 checkpoint 保存完整 ThreadState；RunJournal 通过 callback 记录 LLM/tool 事件并给 ToolMessage 补稳定 ID（`RunJournal` 会给缺失 ID 的工具消息分配 ID，使 checkpoint 与事件流一致）；`RunEventStore.get_message_seqs` 给 root `values` 帧附加 `deerflow_seq`，让前端能把 checkpoint 保留的消息与事件流顺序对齐。provider 的 `tool_call_id` 可能重复，不是线程全局身份，消息身份按消息 ID。

### Q27：如果 SSE 连接断了，run 一定取消吗？怎么保证不丢结果？

**参考回答**：
- 不一定。创建者连接断开、`on_disconnect=cancel` 且 `apply_on_disconnect=True` 时才会取消；`continue` 则后台继续，之后 `join`/history 可读结果；观察者 join 断开不取消。gap 恢复也不取消。
- 结果不丢靠两层持久化：checkpoint（线程状态，可直接重载/续跑）和 RunEventStore/Journal（run 历史/审计/usage）；StreamBridge 只保留有限窗口用于实时重放，窗口外靠 `gap` 让客户端重载 durable state。最终 `end` 与 `run.terminal`/Receipt 保证终态可见。

### Q28：为什么需要 `RunInteractionPolicy`？非交互 run 怎么处理澄清？

**参考回答**：
- 交互式 run 可向用户提问，但 scheduled/webhook/autonomous 模式不能同步等人类回答，否则任务卡死。策略从 run context 解析唯一模式：显式 `interaction_mode` 优先，未知显式值报配置错误；否则按 `non_interactive`（scheduled）→ `channel_name=github`（webhook）→ `disable_clarification`（autonomous）→ interactive。
- 非交互 run 必须使用已有上下文、做最小可逆假设并列出假设，或对高风险/不可逆且授权不足的工作返回结构化 `BLOCKED`；被抑制的澄清工具结果不能反过来告诉模型“随便做”。子代理始终拒绝 pending 网络请求；unattended run 也不打开 HITL 人工等待。
- Gateway 只允许内部调用设置这些 context key，防止公共请求禁用澄清或伪装 webhook/scheduled 绕过。

### Q29：goals / delivery / 验收在 Runtime 终态里怎么体现？

**参考回答**：
- 带 goal 的 run 会做 goal 评估与延续；goal 要求的交付校验是强制的：扫描 `/mnt/user-data/outputs` 中本轮新改的常规文件（排除内部工具外置文件/dot 隐藏工作状态），至少有一个被 `present_files`/`present_shared_artifact` 归属呈现才满足交付；缺失呈现或交付 receipt 无法持久验证 → run 变 error。
- 普通聊天没有输出变化时保持普通 chat 行为，verdict 标记 `advisory` 不作为失败；truncated pre-run snapshot 不能证明文件不存在，receipt 会带 `verification_skipped` 标记。
- delivery receipt 先于终态提交持久化，worker 持有 lease 期间有界重试；orphan 恢复补零交付 receipt，不覆盖已存在的详细 receipt；delivery 失败不自动触发 hidden continuation。

### Q30：如果要优化 Agent Runtime 的性能，你会看哪些点？

**参考回答**：
- **首 token/流式延迟**：减少 admission 阶段阻塞操作（用 `run_assembly` 把装配/模型加载/配置解析放到线程池，不堵 event loop），关闭不必要的 values 重发，stream mode 最小化，模型/工具启动并行化；
- **上下文与 checkpoint 成本**：工具输出外置（`ToolOutputBudgetMiddleware`）避免大结果每步重新 checkpoint；delta checkpoint 评估；摘要压缩/上下文预算；prefix cache（动态 context 注入消息而非改 system prompt）；
- **并发与多实例**：RunManager 锁粒度（heartbeat 共享短锁）、StreamBridge 内存/Redis 选择与队列大小、单线程 admission 竞争、task 清理/GC 节流（合并 GC 最多 10 秒一次）；
- **模型/工具调用**：direct tool 优先、deferred MCP 工具懒加载、并行工具调用、子代理容量与超时、summarization/title/memory 触发频率；
- **观测**：RunJournal step 事件、token usage/cost、context usage、assembly evidence、run duration，用评测/压测验证而非拍脑袋。

### Q31：为什么 `configure_agent` 要在请求准入前/worker 里做？模型和工具装配放在哪一层合适？

**参考回答**：
- 请求准入前解析 agent factory/模型 allowlist，是为了不创建注定失败的 pending run，也防止导入/配置错误留下孤儿记录；模型授权与工具装配在 worker 里做，是为了使用这次 run 的 runtime context/配置快照（可热更新）和隔离执行，不在 Gateway 请求线程里阻塞。
- 装配结果要记录 assembly evidence（实际模型、工具、中间件）供审计与前端展示；模型名变化会更新 RunRecord。模型/工具权限（Layer 1 声明裁剪 + Layer 2 调用时授权）与运行时输入清洗分层，保证既不暴露越权工具 schema，也防止动态调用绕过。

### Q32：如果要新增一种 Agent 运行模式（比如新的流式事件或新的暂停类型），需要改哪些地方？

**参考回答**：
- 事件流：从 LangGraph 事件源/worker `_stream_once` 接入，经 `runtime/stream_modes.py` 映射、`serialization.py` 序列化、`sse_consumer` 直出，更新前端 SDK/状态归并；注意命名协议层（Graph 的 `messages` vs HTTP 的 `messages-tuple`）不能混用。
- 暂停/交互：遵循 LangGraph interrupt + resume 机制，更新 RunStatus/InteractionPolicy/审批中间件/恢复校验；若引入新状态必须同步 RunStatus、schema/contract、前端、恢复与保留逻辑（但 cap 类结果优先用 `stop_reason` 表达而不是新增 status）。
- 持久化/审计：新增事件需进 `runtime/events/catalog.py` 与 `contracts/run_event_stream_contract.json`，处理序列/类别/回放/权限与 DB migration；不要绕过 Journal/terminal 权威顺序。

---

## 十、源码速查表

### 知识库

| 主题 | 源码 |
| --- | --- |
| 契约/模型/协议 | [`contract.py`](../backend/packages/harness/deerflow/knowledge/contract.py) |
| 能力/路由/调用 | [`providers.py`](../backend/packages/harness/deerflow/knowledge/providers.py) |
| 工具入口 | [`tools.py`](../backend/packages/harness/deerflow/knowledge/tools.py) |
| 证据/引用/预算/重投影 | [`sources.py`](../backend/packages/harness/deerflow/knowledge/sources.py) |
| Scope 规范化 | [`knowledge_scope.py`](../backend/packages/harness/deerflow/knowledge_scope.py) |
| 配置模型 | [`knowledge_base_config.py`](../backend/packages/harness/deerflow/config/knowledge_base_config.py) |
| 文档/契约说明 | [`KNOWLEDGE.md`](../backend/docs/KNOWLEDGE.md) |
| 扩展注册 | [`registry.py`](../backend/packages/harness/deerflow/extensions/registry.py) |
| RAGFlow 兼容适配 | [`community/ragflow/provider.py`](../backend/packages/harness/deerflow/community/ragflow/provider.py) |

### Agent Runtime

| 主题 | 源码/文档 |
| --- | --- |
| Runtime 设计约束 | [`runtime/AGENTS.md`](../backend/packages/harness/deerflow/runtime/AGENTS.md) |
| Gateway 入口/服务 | [`thread_runs.py`](../backend/app/gateway/routers/thread_runs.py)、[`services.py`](../backend/app/gateway/services.py)、[`deps.py`](../backend/app/gateway/deps.py) |
| RunManager | [`runs/manager.py`](../backend/packages/harness/deerflow/runtime/runs/manager.py)、[`runs/schemas.py`](../backend/packages/harness/deerflow/runtime/runs/schemas.py) |
| Worker | [`runs/worker.py`](../backend/packages/harness/deerflow/runtime/runs/worker.py) |
| StreamBridge | [`stream_bridge/`](../backend/packages/harness/deerflow/runtime/stream_bridge/) |
| 事件/Journal | [`runtime/events/`](../backend/packages/harness/deerflow/runtime/events/)、[`RUN_EVENT_STREAM.md`](../backend/docs/RUN_EVENT_STREAM.md) |
| 流式设计 | [`STREAMING.md`](../backend/docs/STREAMING.md) |
| 交互与 HITL | [`RUN_INTERACTION_POLICY.md`](../backend/docs/RUN_INTERACTION_POLICY.md) |
| 线程生命周期/分支 | [`THREAD_LIFECYCLE.md`](../backend/docs/THREAD_LIFECYCLE.md) |
| Checkpoint 保留 | [`checkpoint-retention-contract.md`](../backend/docs/checkpoint-retention-contract.md) |
| Agent 组装/中间件 | [`lead_agent/agent.py`](../backend/packages/harness/deerflow/agents/lead_agent/agent.py)、[`middleware-execution-flow.md`](../backend/docs/middleware-execution-flow.md) |
| 模型工厂/工具装配 | [`models/factory.py`](../backend/packages/harness/deerflow/models/factory.py)、[`tools/tools.py`](../backend/packages/harness/deerflow/tools/tools.py) |
| 完整链路走读 | [012 笔记](012-deerflow-agent-runtime与一次完整run链路.md) |

---

## 十一、自测清单（面试前 5 分钟）

1. 知识库是向量数据库吗？——不是，是只读检索接入层；外部系统负责摄入/切分/索引/ACL。
2. `contract.py` 里的最大原则？——能力显式声明、来源可归属、ID 不泄露内部、上下文不是授权、约束失败不降级。
3. `KnowledgeSource.id` 怎么来的？——可见证据字段 SHA-256 前 32 位；读取端会重算校验。
4. scope 三模式与失败策略？——`all/selected/disabled`；选中资源不可访问整体失败，不退化成全库。
5. 为什么用 content + artifact 双通道？——文本给模型，结构化证据给前端/预算/转发，保证引用与来源配对。
6. 知识检索工具和 MCP 工具的区别？——领域专用只读契约 + 能力/scope/引用/预算/认证边界；MCP 是外部工具协议。
7. Run 的完整链路？——前端提交 → Gateway 校验准入 → RunManager 线程单写者 → 后台 worker 装配执行 → bridge/SSE + RunJournal + checkpoint → finalize/END。
8. 线程单写者怎么保证跨进程？——本地 admission gate/锁 + DB 部分唯一索引事务 + 线程操作统一准入。
9. 为什么创建 run 的请求不能重试？——非幂等写；SDK 创建不重试，服务端用 Idempotency-Key + 请求 hash 校验复用/冲突。
10. 断线与 gap 怎么处理？——`Last-Event-ID` 窗口内重放，窗口外发 gap，前端重载 checkpoint/事件历史后 join，不当 run 结束、不取消 run。
11. `waiting_for_input` 是什么？——HITL interrupt 暂停，resume 后继续；不是终态，暂停 run 不发 `run.end`。
12. 多实例如何避免两个 worker 抢同一 run？——RunStore/lease 心跳 + owner-only 终态提交 + fence 迟到写 + orphan 原子 claim 恢复。
13. 为什么 `run.end` 必须 worker 在终态提交和 Journal drain 后发？——保证证据完整、状态一致、SSE END 不乱序/不截断。
14. Checkpoint 为什么不能按时间删？——parent chain 支撑 branch/regenerate/resume，删祖先会静默破坏；保护集见 retention contract。
15. Runtime 的信任边界收口在哪？——Gateway 准入清洗/身份注入/scope 准入；worker runtime context 服务端-owned；工具/Provider 自行授权；artifact/event 保留键剥离。
