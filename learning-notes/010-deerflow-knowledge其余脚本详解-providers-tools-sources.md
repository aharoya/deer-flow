# 010 - DeerFlow knowledge 包其余脚本详解：`providers.py` / `tools.py` / `sources.py`

> 接续 [009 - DeerFlow 知识检索契约 contract.py 与 Python Protocol 详解](009-deerflow知识检索契约contract与Protocol详解.md)。本文基于当前仓库源码整理，覆盖 `backend/packages/harness/deerflow/knowledge/` 下除 `contract.py` 外的三个核心文件，并补充相邻的 `knowledge_scope.py` 与 `runtime/user_context.py` 关键边界。

---

## 脚本作用与整体设计意图

### 1. 一句话定位：knowledge 包的职责分层

`deerflow/knowledge/` 不是“一个知识库实现”，而是一个**只读知识检索的统一接入框架**。它的几个文件各自解决一层问题：

| 文件 | 一句话定位 | 解决的问题 |
| --- | --- | --- |
| `contract.py` | 数据契约层 | 定义检索结果、来源证据、能力声明、请求上下文和 Provider 协议“长什么样” |
| **`providers.py`** | 能力与策略层 | 决定“哪些能力可用、scope 能不能用、用哪个 Provider、按什么规则调用” |
| **`tools.py`** | Agent 入口与边界层 | 把知识检索暴露成模型可调用的工具，并处理 runtime 上下文、身份和错误边界 |
| **`sources.py`** | 证据呈现与预算层 | 把 `RetrievalResult` 安全地变成“模型可见文本 + 结构化来源 artifact” |
| `__init__.py` | 包门面 | 只做 re-export，对外提供稳定导入入口（详见 [011 笔记](011-python基础-包与__init__的re-export.md)） |

可以把它类比成一个插件式检索系统：

```text
contract.py     = 插件的接口规范 + 数据表结构
providers.py    = 插件管理器 + 能力路由 + 调用策略
tools.py        = 面向 Agent/LLM 的 API 门面
sources.py      = 返回结果的序列化 + 引用格式 + 预算裁剪
__init__.py     = 包的公开导入入口
```

---

### 2. 各脚本是做什么的、为什么这样设计

#### 2.1 `providers.py` —— 知识检索的“能力路由与策略中心”

**它是做什么的：**

- 从 `app_config` 中找出配置了哪些知识工具（`knowledge_search`、`knowledge_entries_search`、`entity_relations_search`）；
- 计算所有已配置工具的**能力交集**（`get_knowledge_capabilities`）；
- 在扩展注册阶段校验 Provider 的能力声明与实现是否一致（`validate_provider`）；
- 根据工具配置解析出具体 Provider（`resolve_knowledge_provider`）：
  - 通用工具 → 扩展注册表中的 Provider；
  - RAGFlow legacy 工具 → `RAGFlowKnowledgeProvider` 兼容适配器；
- 校验 scope 与当前操作能力是否匹配（`validate_scope_capabilities` + `operation_capabilities`）；
- 构造 `KnowledgeRequestContext`，统一走 `search_scoped` / `entries_search` / `relations_search` / `search` 调用 Provider（`search_provider`）；
- 对 Provider 返回结果重新做 `RetrievalResult.model_validate`，确保坏数据不能直接进入证据链。

**它为什么这样设计：**

1. **策略与机制分离**：`providers.py` 自己不做 HTTP、不读密钥、不访问知识库、不做资源级权限检查。它只决定“该不该调、调谁、怎么调”；真正的检索和权限校验由具体 Provider 完成。
2. **能力必须显式声明并求交集**：一个 `selected` scope 必须对所有已配置知识工具都可执行；不同 Provider 的 dataset/document ID 没有共享命名空间，混用时只能保留 `all/disabled`，不能把 A Provider 的 ID 解释给 B Provider。
3. **失败不降级（fail-closed）**：带 `selected`/过滤条件的请求如果没有对应能力，直接抛错；有 `search_scoped` 时必须调它，不能偷偷退回无约束 `provider.search`，否则会绕过选库权限与范围。
4. **注册期尽早失败**：`validate_provider` 在扩展注册时检查每个能力声明是否有对应的 `async` 方法，避免配置错误拖到对话执行时才暴露。
5. **兼容老路径、统一新路径**：RAGFlow/LightRAG 作为早期 tool 接入保留兼容分支；新 Provider 统一走扩展注册表 + 通用 core tool，不让核心代码继续堆具体知识库逻辑。
6. **返回值二次校验**：即使 Provider 是第三方扩展，也必须通过 `RetrievalResult` 模型校验后才能变成模型可见证据。

#### 2.2 `tools.py` —— 模型与知识系统之间的“稳定入口与信任边界”

**它是做什么的：**

- 定义三个模型工具：
  - `knowledge_search`：搜索可访问的文档证据；
  - `knowledge_entries_search`：搜索已发布 Wiki/知识条目；
  - `entity_relations_search`：搜索上游实体与关系；
- 用 `StructuredTool.from_function(..., response_format="content_and_artifact")` 暴露工具：
  - `content` 给模型看；
  - `artifact` 存结构化来源，供前端引用、预算裁剪、子代理转发使用；
- 从 `runtime.context` 读取：
  - 当前轮 scope（`__knowledge_scope_execution`），经 `execution_scope` 去掉 `display`；
  - `app_config` 与扩展快照（`resolve_run_extensions`）；
- 解析身份：
  - `user_id`：`resolve_runtime_user_id(runtime)`；
  - `agent_name`：`_execution_agent_name(...)`，区分主 Agent 与子代理；
  - `authenticated_user_id`：由 `search_provider` 从宿主认证 ContextVar 读取；
- 先做整体能力预检，再解析 Provider、调用 `search_provider` 并 `format_result`；
- 统一处理错误：`PermissionError` 返回固定的 scope 不可访问文案；其他异常只记录类型名，返回通用失败信息。

**它为什么这样设计：**

1. **给模型稳定、最小的工具面**：模型只认识三个语义清晰的工具名和固定描述，不关心底层是 RAGFlow、LightRAG、百炼还是其他 Provider。
2. **content 与 artifact 双通道**：`content` 是模型推理可见的文本，`artifact` 是机器可验证的结构化证据；两者分开，避免把内部结构化字段直接塞进 prompt，同时让前端和后续裁剪能精确对应引用。
3. **使用运行快照而不是全局可变状态**：优先用 `runtime.context["app_config"]` 和运行扩展快照，保证一次 run 执行期间配置/Provider 不被全局替换影响。
4. **明确的身份语义**：`agent_name` 是“当前执行者”而不是父 assistant；子代理缺 `agent_id` 宁可报错也不回退到 `lead_agent`，避免按 agent 授权时判错权限。
5. **安全错误边界**：第三方 Provider 的异常可能包含 API Key、内部资源 ID、租户信息；工具层只记录异常类型名，不把 `str(exc)` 暴露给模型或前端。
6. **工具描述约束模型行为**：描述中固定追加“只引用提供的 `[citation:...]` 链接，不得编造来源/关系”，从入口降低模型幻觉引用。
7. **前置校验**：空 query、`disabled` scope 直接返回错误，不进入 Provider 调用，减少无效请求与副作用。

#### 2.3 `sources.py` —— “证据与引用一致性”的保障层

**它是做什么的：**

- 把 `RetrievalResult` 格式化为：
  - `content`：模型可读的 Markdown 文本，含序号、引用链接、证据依赖行和摘录；
  - `artifact`：结构化来源列表 `knowledge_sources` + 必要时附带 `knowledge_result_layout`；
- 做预算控制：默认单条 800 字符、总量 8000 字符，**整条命中保留或跳过**，不切断 citation；
- 校验证据真实性：
  - `source.excerpt` 必须与命中内容一致，否则丢弃 source；
  - 截断后按新的可见 `excerpt` 重建 source（因此 source id 随可见证据变化）；
  - 只有带有效 source 的保留命中，才能满足后续 `depends_on` 依赖；
- 记录 layout（content 摘要、每条命中的起止偏移、来源 ID、依赖关系、截断/文件提示标记），支持后续工具输出预算（截断/外置）时重新投影整条证据；
- 提供：
  - `prune_sources`：内容裁剪后清理不可见来源，把孤儿引用降级为纯文本；
  - `budget_dependent_result`：按 layout 在更小预算下重新选择完整条目及其依赖/被引用证据；
  - `sources_from_messages`：只从合规的 tool 消息中回收来源；
  - `forward_sources`：子代理报告的证据转发，只转发报告实际引用且 id 校验通过的来源；
  - `redact_strings` / `strip_source_artifact`：密钥脱敏与防伪造服务端证据字段。

**它为什么这样设计：**

1. **解决“模型看到的文本”和“前端可点击来源”不一致的问题**：每个 citation 链接的 `#knowledge-source-<id>` 必须与 artifact 中的 `KnowledgeSource` 精确对应；文本里出现引用就必须有来源，artifact 里保留来源就必须在文本可见。
2. **预算裁剪以“证据完整性”为单位，而不是按字符硬切**：一条命中要么完整保留（可截断正文并重建 source），要么整条跳过；绝不会留下半截 citation 链接或孤立来源。
3. **不让 Provider 伪造证据**：`excerpt` 与命中正文不一致时不挂 source；截断到只剩 `…` 时不保留 source；依赖必须指向已保留且有有效来源的更早命中。
4. **支持多轮裁剪和上下文压缩**：通过 `knowledge_result_layout` 记录精确偏移和依赖关系，后续 `ToolOutputBudgetMiddleware` 再裁剪/外置时能按条目重投影，保持“引用 ↔ 来源 ↔ 依赖”闭环。
5. **只信任结构化工具证据**：`sources_from_messages` 和 `forward_sources` 都要求来自 `type=="tool"` 的消息、版本号严格为整数 1、来源 id 重新计算一致、`excerpt` 与链接都出现在 content 中；助手自述、模型伪造的引用不被接受。
6. **把复杂规则做成可复用纯函数**：格式化、裁剪、校验不依赖具体 Provider，RAGFlow/LightRAG/百炼扩展都能共享同一套证据规则，也便于单测覆盖边界条件。
7. **安全辅助内聚**：密钥脱敏、服务端 artifact 防伪造字段集中在这一层，Provider 归一化结果前即可调用，减少各适配器重复实现。

#### 2.4 `__init__.py` —— 包的公开 API 门面

**它是做什么的：** 只通过相对导入把 `contract.py` 的模型/协议和 `sources.py` 的格式化函数转发到 `deerflow.knowledge` 包命名空间，并声明 `__all__`。

**为什么这样设计：** 给外部稳定、简单的导入入口，隐藏内部文件拆分，方便内部重构且不产生导入副作用（详见 [011 笔记](011-python基础-包与__init__的re-export.md)）。

---

### 3. 为什么要拆成这几个文件（整体设计意图）

| 拆分维度 | 对应文件 | 设计意图 |
| --- | --- | --- |
| 数据与接口 | `contract.py` | 不依赖 I/O 的纯模型/协议，所有 Provider 与上层共用同一契约 |
| 策略与路由 | `providers.py` | 集中处理能力交集、scope 校验、Provider 解析与不降级调用策略 |
| Agent 边界 | `tools.py` | 隔离 LLM 工具协议、runtime 上下文、身份解析与错误脱敏 |
| 证据与预算 | `sources.py` | 统一格式化、引用生成、预算裁剪、布局重投影与来源回收 |
| 包入口 | `__init__.py` | 仅暴露公共 API，不承载逻辑 |

整体设计意图可以概括为五条：

1. **关注点分离**：模型定义、能力策略、工具入口、证据呈现各司其职，改一个层不影响其他层；
2. **面向扩展开放、对实现解耦**：新知识库只需实现 `contract.py` 的协议并在扩展注册表注册，不需要改 `tools.py` / `sources.py`；
3. **能力与权限 fail-closed**：能力显式声明、取交集、scope 失败不降级、身份不可伪造；
4. **证据可追溯**：从 Provider 返回 → `RetrievalResult` 校验 → `format_result` 预算 → 引用/来源配对 → 后续裁剪/转发，全程保持 evidence identity；
5. **兼容与演进并存**：旧 RAGFlow/LightRAG tool 路径不破坏，新 Provider 走统一扩展路径，逐渐收敛到同一套通用工具与证据契约。

### 4. 设计原则速记表

| 原则 | 代码体现 | 防止的问题 |
| --- | --- | --- |
| 能力显式声明 | `KnowledgeCapabilities.operations`、`validate_provider` | 调用了 Provider 没实现的方法 |
| 能力取交集 | `get_knowledge_capabilities` | 一个 scope 无法被所有已配置工具执行 |
| 失败不降级 | `search_provider` 不退回 `search` | 选库/过滤范围被绕过 |
| 身份双轨 | `user_id` + `authenticated_user_id` | 调用方可伪造上下文获得越权访问 |
| 运行快照 | `runtime.context["app_config"]` + 扩展快照 | 运行中被全局配置/单例替换导致不一致 |
| 证据配对 | `format_result` / `prune_sources` / `budget_dependent_result` | 孤儿引用、半截链接、伪造来源 |
| 安全错误 | tools 层只记录异常类型名 | Provider 异常泄露密钥/内部 ID |
| 只信工具证据 | `sources_from_messages` / `forward_sources` | Assistant 自述或子代理伪造引用 |
| 纯函数复用 | `contract.py` / `sources.py` | 各 Provider 重复实现且难测试 |

---

## 全文总结（面试速览版）

### 1. 先给结论：哪些需要深读

`backend/packages/harness/deerflow/knowledge/` 目录只有 5 个 `.py` 文件：

| 文件 | 是否需要深读 | 一句话作用 |
| --- | --- | --- |
| `contract.py` | 已读（见 009） | 数据模型 + Provider 协议定义 |
| **`providers.py`** | **需要，优先级最高** | 能力投影/校验、Provider 解析、scope 校验、统一调用 `search_scoped`/`search` |
| **`tools.py`** | **需要** | 暴露给模型的 3 个检索工具，串起 runtime scope、身份、Provider 调用、错误脱敏、结果格式化 |
| **`sources.py`** | **需要，最复杂** | 把 `RetrievalResult` 格式化成模型可见文本 + 结构化 artifact；预算裁剪、引用与来源配对、依赖投影、子代理转发 |
| `__init__.py` | 不用深读 | 只做 re-export，无业务逻辑 |

此外，理解这三者必须顺带掌握两个相邻模块：

- [`knowledge_scope.py`](../backend/packages/harness/deerflow/knowledge_scope.py)：`knowledge_scope` 的规范校验、`execution_scope` 去 `display`、模式 `all/selected/disabled` 与 ID 限制；
- [`runtime/user_context.py`](../backend/packages/harness/deerflow/runtime/user_context.py)：`resolve_runtime_user_id` 的解析顺序与 `authenticated_user_id` 的宿主认证边界。

### 2. 一次知识检索的完整链路

```text
模型发起 tool_call（knowledge_search / knowledge_entries_search / entity_relations_search）
  ↓
tools.py: StructuredTool(content_and_artifact)
  ↓ execute_knowledge_search(query, runtime)
  ├─ 读 runtime.context["__knowledge_scope_execution"] → execution_scope 去 display
  ├─ 读 runtime.context["app_config"] + resolve_run_extensions(context)
  ├─ get_knowledge_capabilities(app_config) 预检 scope 能力
  ├─ resolve_knowledge_provider(tool_name=...) → 扩展注册表 / RAGFlow 兼容适配器
  ├─ search_provider(provider, query, scope, user_id, agent_name, operation)
  │    ├─ operation_capabilities 投影当前操作能力
  │    ├─ validate_scope_capabilities 校验当前操作是否支持 selected/filter
  │    ├─ 构造 KnowledgeRequestContext（含 authenticated_user_id）
  │    └─ 调 search_scoped / entries_search / relations_search / search，并重新校验 RetrievalResult
  └─ sources.format_result → (模型可见文本, 结构化 artifact)
```

### 3. 三个文件各自的核心记忆点

**`providers.py`：**

- 不配置 HTTP、不访问知识库、不做具体权限判断；它只做“**能力声明 → 校验 → 解析出 Provider → 按 scope 调用**”。
- 一个核心原则：**能力必须交集，不能瞎猜**。`get_knowledge_capabilities` 对每个已配置知识工具做能力投影后取交集；不同 Provider 身份混用时，移除 `catalog/documents/dataset_filter/document_filter`，只保留 `all/disabled` 可用。
- `validate_provider` 在扩展注册时检查：声明的每个能力都有对应的 `async` 方法；`dataset_filter`/`document_filter` 必须有 `search_scoped`；`entries_*`/`relations_*` 的过滤器必须有对应检索操作。
- `search_provider` 的调用优先顺序：
  1. `operation == "search"` 且有 `search_scoped` → 调 `search_scoped(query, context=...)`；
  2. 其他操作且有对应方法（`entries_search`/`relations_search`）→ 调该方法并传 `context`；
  3. 没有上下文方法且 scope 是 `selected` → 抛错，**绝不退回 `provider.search`**；
  4. 只有无 scope 或 `all` 的 search-only provider 才允许调 `provider.search(query)`。
- `KnowledgeRequestContext.user_id` 来自 `resolve_runtime_user_id(runtime)`；`authenticated_user_id` 来自宿主认证 ContextVar `get_authenticated_user_id()`，**不从 run context 读取**。
- 返回结果必须再走一次 `RetrievalResult.model_validate`，保证 provider 返回值在成为模型可见证据前经过契约校验。

**`tools.py`：**

- 三个工具：`knowledge_search`（文档证据）、`knowledge_entries_search`（已发布 Wiki/知识条目）、`entity_relations_search`（上游实体/关系）；统一用 `StructuredTool.from_function(..., response_format="content_and_artifact")`。
- `content` 给模型看，`artifact` 存结构化来源；工具描述强制要求引用格式 `[citation:Title](#knowledge-source-ID)`，禁止编造链接或关系。
- scope 从 `runtime.context["__knowledge_scope_execution"]` 读取，先经 `execution_scope` 去掉 `display`；`disabled` 直接返回错误。
- **执行者身份**：主 agent 默认 `lead_agent`；子代理取 `context["agent_id"]`，不能用父级 `agent_name` 回退；子代理缺失 `agent_id` 直接报错。
- 错误处理：`PermissionError` 返回统一的“scope 不可访问”；其他异常只记录 `type(exc).__name__`，返回通用失败信息，避免 provider 异常中的凭据/资源 ID 泄露给模型。
- 优先使用 `runtime.context` 中的 `app_config` 和扩展快照，避免运行期配置变化或单例替换影响正在执行的 run。

**`sources.py`：**

- 核心不变量：**模型可见文本里的 citation 与 artifact 里的 `KnowledgeSource` 必须成对存在**；被截断/裁剪掉的内容不能留下孤儿引用，也不能留下模型看不见的来源。
- `format_result` 默认单条 800 字符、总量 8000 字符；**整条命中保留或跳过**，不把 citation 切成两半；`source.excerpt` 必须与命中内容一致，否则丢弃归属；只有被保留且有有效 source 的命中才能作为后续 `depends_on` 的证据。
- 引用格式：`[citation:标题](#knowledge-source-<32位ID>)`；`artifact` 为 `{"knowledge_sources_version": 1, "knowledge_sources": [...]}`，必要时附带 `knowledge_result_layout`（内容摘要 `digest`、每条命中的 `start/end` 偏移、`source_id`、`depends_on`、`truncated`、`file_notice`）。
- 后续工具输出预算（`ToolOutputBudgetMiddleware`）截断/外置结果时，`budget_dependent_result` 会按 layout **重新投影整条命中及其依赖/被引用的证据**，不会切断引用对；没有 layout 时返回 `None` 走通用预算，再由 `prune_sources` 清理孤儿引用。
- `sources_from_messages`：只信任 `type=="tool"`、`knowledge_sources_version` 严格为整数 `1`、来源 id 重新计算一致、`excerpt` 与链接都出现在 `content` 中的来源；不接受助手自称的引用；按 id 去重，最多保留最后 100 个。
- `forward_sources`：子代理/委派报告转发时，只保留报告中实际出现 citation 且来源 id 校验通过的证据；无证据时把报告里的 citation 降级为纯文本。
- `redact_strings` 在 provider 归一化前递归脱敏 API Key；`strip_source_artifact` 防止不可信写入伪造服务端证据字段。

### 4. 高频面试问题速答

1. **为什么 `providers.py` 要做能力交集？**  
   多个已配置知识工具必须共享同一个 scope 语义；只有所有工具都支持的能力才能对用户开放。不同 Provider 的 dataset/document ID 没有共享命名空间，混用时不能把 selected ID 解释给另一个 Provider，所以只保留 `all/disabled`。
2. **`search_provider` 为什么不直接把 query 丢给 `provider.search`？**  
   要先按 operation 投影能力、校验 scope、构造带身份的 context；有 `search_scoped` 时必须走带上下文路径；选库/过滤失败必须整体失败，不能降级为无约束检索。
3. **`search_scoped` 与 `search` 的区别？**  
   `search` 是 search-only 最小契约；`search_scoped(query, *, context)` 是带用户/agent/scope 的检索路径，凡声明过滤能力必须实现，`all` scope 也会收到 context。
4. **为什么 `execute_knowledge_search` 返回通用错误？**  
   第三方 provider 的异常可能带 API Key、内部 resource id 或租户信息；只记录异常类型名，模型只看到固定安全文案。
5. **`authenticated_user_id` 和 `user_id` 为什么要分开？**  
   `user_id` 是运行时/存储归属身份，可能来自运行上下文；`authenticated_user_id` 只能由宿主认证边界通过 `bind_authenticated_user` 绑定，provider 授予共享用户访问前必须比对两者，不能信任调用方可伪造元数据。
6. **为什么 `KnowledgeSource.excerpt` 必须等于命中内容？**  
   防止 provider 把不相关文本、伪造链接/页码挂到结果上；`format_result` 发现 `source.excerpt != raw_content` 会丢弃 source，只保留无归属文本。
7. **为什么切掉部分内容后要重新计算 source id？**  
   截断后的可见摘录变了，source id 由可见证据哈希得到，必须由新 `excerpt` 重新生成，保证 id 与模型真正看到的证据一致。
8. **`sources_from_messages` 为什么要求 `excerpt in content` 且链接存在？**  
   只有模型实际看到文本和 citation 链接时才承认该来源；被截断的内容不会在 UI 展示误导性引用，助手也不能凭空声明来源。
9. **`knowledge_result_layout` 有什么用？**  
   记录每条命中在文本里的偏移和证据关系；后续工具输出预算截断/外置时，用它重新选完整条目并带上依赖证据，避免出现半截引用或孤儿来源。
10. **为什么 `__init__.py` 不用深读？**  
    只是把 contract 模型、协议和 `format_result`、`sources_from_messages` 重导出，无逻辑。

---

## 1. 目录地图与阅读顺序

### 1.1 文件职责

| 文件 | 行数规模 | 职责 | 建议 |
| --- | --- | --- | --- |
| [`contract.py`](../backend/packages/harness/deerflow/knowledge/contract.py) | ~150 行 | 模型、协议、上下文、分页目录 | 已读，见 009 |
| [`providers.py`](../backend/packages/harness/deerflow/knowledge/providers.py) | ~188 行 | 能力投影/校验、Provider 解析、统一搜索入口 | **先读** |
| [`tools.py`](../backend/packages/harness/deerflow/knowledge/tools.py) | ~99 行 | 三个 `StructuredTool` 与执行入口 | **再读** |
| [`sources.py`](../backend/packages/harness/deerflow/knowledge/sources.py) | ~388 行 | 格式化、预算、引用/来源配对、布局重投影、转发 | **最后细读** |
| [`__init__.py`](../backend/packages/harness/deerflow/knowledge/__init__.py) | ~37 行 | 只做 re-export（公开对象转发导出），详见 [011 笔记](011-python基础-包与__init__的re-export.md) | 浏览即可 |

### 1.2 相关但不在 `knowledge/` 下的关键文件

| 文件 | 为什么要知道 |
| --- | --- |
| [`knowledge_scope.py`](../backend/packages/harness/deerflow/knowledge_scope.py) | `KnowledgeScope` 校验；`execution_scope` 去 `display`；`version=1`、`mode=all/selected/disabled`、最多 100 个 dataset ID、最多 1000 个 document ID、总量 ≤64KB |
| [`runtime/user_context.py`](../backend/packages/harness/deerflow/runtime/user_context.py) | `resolve_runtime_user_id` 的 5 级来源；`bind_authenticated_user` / `get_authenticated_user_id` 的认证边界 |
| [`extensions/registry.py`](../backend/packages/harness/deerflow/extensions/registry.py) | `knowledge_provider(name, provider)` 在注册时调用 `validate_provider` |
| [`extensions/__init__.py`](../backend/packages/harness/deerflow/extensions/__init__.py) | `resolve_run_extensions(context)`：优先取运行快照，否则回退全局单例 |
| [`app/gateway/routers/knowledge.py`](../backend/app/gateway/routers/knowledge.py) | 目录/文档接口调用 `get_knowledge_capabilities` / `resolve_knowledge_provider` |
| [`app/gateway/knowledge_scope_admission.py`](../backend/app/gateway/knowledge_scope_admission.py) | run 创建前的 scope 准入校验 |
| [`agents/middlewares/tool_output_budget_middleware.py`](../backend/packages/harness/deerflow/agents/middlewares/tool_output_budget_middleware.py) | 调用 `budget_dependent_result` / `prune_sources` 做后续预算 |

---

## 2. `providers.py` 详解：能力、解析与调用

### 2.1 模块定位

文件头 docstring 写得很清楚：

> Resolve read-only providers and enforce operation-level scope capabilities. No provider configuration, HTTP calls or resource permissions live here. Legacy tool paths select compatibility adapters; new providers are installed through the operator-controlled extension registry and the generic core tool.

拆开理解：

- **只读**：知识检索 provider 只做检索，不管理知识库写入；
- **不配置、不发 HTTP、不做资源级权限**：这些属于具体 provider（RAGFlow/LightRAG/扩展）或网关层；
- **兼容旧路径**：RAGFlow/LightRAG 是早期以 tool 形式接入的，`providers.py` 保留兼容分支；
- **新路径**：扩展通过 `registry.knowledge_provider()` 注册，统一由通用 core tool 调用。

### 2.2 常量与工具映射

```python
RAGFLOW_KNOWLEDGE_TOOL = "deerflow.community.ragflow.tools:knowledge_search_tool"
LIGHTRAG_KNOWLEDGE_TOOL = "deerflow.community.lightrag.tools:knowledge_search_tool"
GENERIC_KNOWLEDGE_TOOL = "deerflow.knowledge.tools:knowledge_search_tool"

KNOWLEDGE_TOOL_OPERATIONS = {
    "knowledge_search": "search",
    "knowledge_entries_search": "entries_search",
    "entity_relations_search": "relations_search",
}
GENERIC_KNOWLEDGE_TOOLS = {name: f"deerflow.knowledge.tools:{name}_tool" for name in KNOWLEDGE_TOOL_OPERATIONS}
```

对应关系：

| 工具名（config 中的 `name`） | 通用 core tool 的 `use` | operation | 说明 |
| --- | --- | --- | --- |
| `knowledge_search` | `deerflow.knowledge.tools:knowledge_search_tool` | `search` | 也可配成 RAGFlow 或 LightRAG 的 legacy tool 路径 |
| `knowledge_entries_search` | `deerflow.knowledge.tools:knowledge_entries_search_tool` | `entries_search` | 只能走通用路径（`_configured_tools` 只对 `knowledge_search` 特判 legacy） |
| `entity_relations_search` | `deerflow.knowledge.tools:entity_relations_search_tool` | `relations_search` | 只能走通用路径 |

> 注意：`KNOWLEDGE_TOOL_OPERATIONS` 的 key 是**模型看到的工具名**，不是 Python 入口函数名。入口函数分别是 `_knowledge_search_entrypoint`、`_entries_search_entrypoint`、`_relations_search_entrypoint`。

### 2.3 `operation_capabilities`：把 Provider 能力投影到某个操作

```python
def operation_capabilities(capabilities, operation):
    if operation == "search":
        return KnowledgeCapabilities(operations=capabilities.operations & {
            "search", "sources", "catalog", "documents", "dataset_filter", "document_filter"
        })
    ...
```

作用：针对某一次具体操作，返回一个“经过裁剪的能力视图”。

示例：假设 Provider 声明：

```python
operations = {
    "search", "sources", "dataset_filter", "document_filter",
    "entries_search", "entries_dataset_filter",
}
```

则：

| 操作 | 投影后能力 | 解释 |
| --- | --- | --- |
| `search` | `search`, `sources`, `dataset_filter`, `document_filter` | 丢弃 entries/relations 专属能力 |
| `entries_search` | `search`, `sources`, `dataset_filter` | `entries_search` 存在 → 归一化为 `search`；`entries_dataset_filter` 存在 → 保留 `dataset_filter`；没有 `entries_document_filter` → 无 `document_filter` |

几个细节：

- `operation` 只接受 `search`/`entries_search`/`relations_search`，否则抛 `ValueError("Unknown knowledge retrieval operation")`。
- 对 entries/relations，把“该操作自身是否支持”归一化成 `"search"`，这样后续校验统一判断“这个操作可不可用”。
- `sources`/`catalog`/`documents` 是通用能力，若 Provider 声明了，投影后保留。
- 过滤器能力按前缀映射：`entries_dataset_filter` → `entries_search` 视图里的 `dataset_filter`；`relations_document_filter` → `relations_search` 视图里的 `document_filter`。

### 2.4 `validate_provider`：注册期校验

```python
def validate_provider(provider: Any) -> None:
```

校验规则：

1. `provider.capabilities` 必须是 `KnowledgeCapabilities` 实例；
2. 至少要支持 `search`、`entries_search`、`relations_search` 中的一个；
3. 声明了 `search` → 必须有 `async def search`；
4. 声明了 `catalog` → 必须有 `async def catalog`；
5. 声明了 `documents` → 必须有 `async def documents`；
6. 声明了 `dataset_filter` 或 `document_filter` → 必须有 `async def search_scoped`；
7. 声明了 `entries_search` → 必须有 `async def entries_search`；声明了 `relations_search` → 必须有 `async def relations_search`；
8. 声明了 `entries_dataset_filter`/`entries_document_filter` 但没声明 `entries_search` → 报错 `"Filter capability requires its retrieval operation"`；`relations_*` 同理；
9. 所有要求的方法必须通过 `inspect.iscoroutinefunction(...)` 检查，错误信息 `"Knowledge provider capability requires async {method}"`。

调用点：`ExtensionRegistry.knowledge_provider()` 在把 provider 放入注册表前调用 `validate_provider(provider)`，因此配置错误会在 Gateway 启动加载扩展时 fail-fast，而不是等到对话中才炸。

> 面试点：这里是**声明式能力与实现一致性**的守门人。能力不是文档说明，而是可执行校验。

### 2.5 `_configured_tools` 与 `get_knowledge_capabilities`：配置发现与能力交集

`_configured_tools(app_config)`：

- 调 `app_config.get_tool_config(name)` 分别取三个工具配置；
- 只有当工具的 `use` 等于对应通用 tool 路径，或者 `knowledge_search` 的 `use` 是 RAGFlow/LightRAG legacy 路径时才纳入；
- 返回 `[(tool_name, tool_config), ...]`。

`get_knowledge_capabilities(app_config, *, extensions=None)`：

1. 没有配置任何知识工具 → 返回空 `KnowledgeCapabilities(operations=frozenset())`；
2. 逐个工具计算能力并按工具身份记录 `identities`：
   - RAGFlow legacy → `CAPABILITIES` 来自 `community/ragflow/formatting.py`，identity 为 RAGFlow tool 路径；
   - LightRAG legacy → `CAPABILITIES` 来自 `community/lightrag/formatting.py`，identity 为 LightRAG tool 路径；
   - 通用工具 → `_registered_provider(tool, extensions)` 找到注册 provider，取 `model_extra["provider"]` 名称；若 provider 不存在或未声明对应 operation，记录 error 日志并抛 `ValueError("Invalid knowledge tool configuration; check operator logs")`；随后用 `operation_capabilities` 投影；
3. `operations = set.intersection(*projected)`：**所有已配置操作都能执行的能力才保留**；
4. 如果 `len(identities) > 1`（多个不同 provider/适配器混用）→ 从交集中移除 `catalog`、`documents`、`dataset_filter`、`document_filter`，只留 `all/disabled` 可用的能力。

为什么混用 Provider 要移除选库能力？源码注释：

> One scope must be enforceable by every configured retrieval operation. Different provider registrations have no shared resource-ID namespace; their combination supports all/disabled only. Never reinterpret selected IDs.

即：A Provider 的 dataset ID 不能拿去给 B Provider 用，同一个 `selected` scope 无法保证对所有已配置工具生效，所以只能禁用精细选库。

> 注意：这里 `get_knowledge_capabilities` 做的是“整体配置视角”的能力；最终单次检索时，`search_provider` 还会用 `operation_capabilities(provider.capabilities, operation)` 做一次“具体工具视角”的校验。

### 2.6 `_registered_provider` 与 `resolve_knowledge_provider`：从工具配置解析到 Provider

`_registered_provider(tool, *, extensions=None)`：

- 只处理 `tool.use in GENERIC_KNOWLEDGE_TOOLS.values()` 的通用工具；
- `loaded = extensions if extensions is not None else get_loaded_extensions()`；
- 从 `tool.model_extra["provider"]` 取 provider 名；
- 在 `loaded.knowledge_providers` 中按名字匹配，返回 provider，未找到返回 `None`。

`resolve_knowledge_provider(app_config, *, extensions=None, tool_name=None)`：

1. 从 `_configured_tools(app_config)` 选工具（`tool_name` 指定则按名筛选，否则取第一个）；
2. 如果选中的工具 `use` 是 RAGFlow legacy 路径 → 返回 `RAGFlowKnowledgeProvider(app_config)`；
3. 否则按 `_registered_provider` 查找；找不到抛 `LookupError("Knowledge provider is not configured")`。

**LightRAG 为什么不在 `resolve_knowledge_provider` 里？** 因为 LightRAG 目前只有 legacy tool，没有走通用 `knowledge_search_tool`，它自己在 `community/lightrag/tools.py` 中调用 `LightRAGClient`；`resolve_knowledge_provider` 只服务通用 core tool 和 RAGFlow 兼容适配器（RAGFlow 还提供 provider 给 Gateway 目录/scope 路由使用）。

### 2.7 `validate_scope_capabilities`：scope 到能力的校验

```python
def validate_scope_capabilities(scope: object, capabilities: KnowledgeCapabilities) -> dict[str, Any]:
    canonical = execution_scope(scope)
    if not capabilities.supports("search"):
        raise ValueError("Knowledge retrieval is unavailable")
    if canonical["mode"] == "selected":
        if not capabilities.supports("dataset_filter"):
            raise ValueError("Knowledge provider does not support dataset_filter")
        if canonical.get("document_filters") and not capabilities.supports("document_filter"):
            raise ValueError("Knowledge provider does not support document_filter")
    return canonical
```

要点：

- 先通过 `execution_scope` 做规范化校验并去掉 `display`；
- 连 `search` 都不支持 → 直接不可用；
- `mode == "selected"` 必须支持 `dataset_filter`；
- 若还带了 `document_filters`（按数据集限定文档），必须支持 `document_filter`；
- `all`/`disabled` 不需要过滤能力；
- 返回的 canonical 只含执行字段（`version`、`mode`、`dataset_ids`、必要时 `document_filters`），不含展示名称。

### 2.8 `search_provider`：统一执行入口

```python
async def search_provider(
    provider, query, *, scope, user_id, agent_name, operation="search"
) -> RetrievalResult:
```

执行步骤：

1. `capabilities = operation_capabilities(provider.capabilities, operation)`；
2. 若不支持归一化后的 `search` → `ValueError("Knowledge retrieval operation is unavailable")`；
3. `scope is not None` → `validate_scope_capabilities(scope, capabilities)`；否则 `canonical = None`；
4. `canonical["mode"] == "disabled"` → `ValueError("Knowledge search is disabled for this turn")`；
5. 构造上下文：

   ```python
   KnowledgeRequestContext(
       user_id=user_id,
       agent_name=agent_name,
       scope=canonical,
       authenticated_user_id=get_authenticated_user_id(),
   )
   ```

6. 选取上下文方法：
   - `operation == "search"` → 看 `provider.search_scoped`；
   - `operation == "entries_search"` → 看 `provider.entries_search`；
   - `operation == "relations_search"` → 看 `provider.relations_search`；
7. 如果该方法可调用 → `await method(query, context=context)`；
8. 否则：
   - `canonical` 是 `selected` → 抛 `ValueError("Knowledge provider cannot apply the selected scope")`；
   - `operation != "search"` → 抛 `ValueError("Knowledge retrieval operation is unavailable")`；
   - 否则 `await provider.search(query)`（仅 search-only 的无上下文路径）；
9. 返回值再校验：

   ```python
   payload = result.model_dump() if isinstance(result, RetrievalResult) else result
   return RetrievalResult.model_validate(payload)
   ```

**仔细体会第 8 步的顺序**：`selected` scope 下没有 `search_scoped` 时，绝不尝试 `provider.search(query)`。这条规则与 `contract.py` 中 `ScopedRetrievalProvider` 的 docstring 对应——约束性请求不能降级为无约束搜索。

另外，异常（如 provider 抛 `PermissionError`）不会被 `search_provider` 吞掉；它让调用方（如 `tools.execute_knowledge_search`）统一转换成安全错误文案。测试 `test_permission_denial_never_retries_unconstrained` 明确断言 `provider.search` 未被调用。

---

## 3. `tools.py` 详解：模型看到的三个检索工具

### 3.1 工具定义：`StructuredTool` + `content_and_artifact`

```python
def _tool(name, coroutine, description):
    return StructuredTool.from_function(
        coroutine=coroutine,
        name=name,
        response_format="content_and_artifact",
        description=description + " Within this turn's scope. Cite only supplied [citation:Title](#knowledge-source-ID) links exactly; never invent source locators or relations.",
    )
```

三个工具：

| 工具 | 入口函数 | 描述重点 |
| --- | --- | --- |
| `knowledge_search` | `_knowledge_search_entrypoint` | 搜索可访问的文档证据 |
| `knowledge_entries_search` | `_entries_search_entrypoint` | 搜索已发布的 Wiki 与知识条目 |
| `entity_relations_search` | `_relations_search_entrypoint` | 返回上游实体/关系；返回的路径可能不完整，未出现不代表不存在关系 |

`response_format="content_and_artifact"` 意味着 Python 函数返回 `(content, artifact)`：

- `content: str`：给 LLM 看的文本，含 `[citation:标题](#knowledge-source-ID)` 和摘录；
- `artifact: dict`：结构化数据，含 `knowledge_sources`、版本、可选 layout；用于前端引用渲染、后续裁剪、子代理转发，不直接当 prompt 文本。

描述里固定追加的两句也很重要：

- “Within this turn's scope”：只在当前轮 scope 内检索；
- “Cite only supplied ... links exactly; never invent source locators or relations”：限制模型不得编造来源。

### 3.2 `_execution_agent_name`：当前执行者，而不是父助手

```python
def _execution_agent_name(context: Mapping, config: object = None) -> str:
    if context.get("is_subagent") is True:
        name = context.get("agent_id")
    else:
        configurable = config.get("configurable") if isinstance(config, Mapping) else None
        legacy_name = configurable.get("agent_name") if isinstance(configurable, Mapping) else None
        name = context.get("agent_name", legacy_name)
    if name is None and context.get("is_subagent") is not True:
        return "lead_agent"
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Invalid knowledge execution agent identity")
    return name
```

规则：

| 场景 | 取值 | 缺失时 |
| --- | --- | --- |
| 主 Agent | `context["agent_name"]`，兼容旧路径 `config["configurable"]["agent_name"]` | 缺省/`None` → `"lead_agent"` |
| 子代理（`is_subagent is True`） | `context["agent_id"]` | 缺失 → `name` 为 `None` → 抛 `ValueError`，**不会回退到 `lead_agent`** |
| 任一场景拿到非字符串或空白字符串 | — | 抛 `ValueError` |

为什么子代理不能回退父级 `agent_name`？`KnowledgeRequestContext.agent_name` 的契约是“当前执行者”，子代理调工具时如果误记成父 assistant，会导致按 agent 授权的 provider 判错权限。测试 `test_subagent_identity_takes_precedence_over_inherited_parent_name` 和 `test_missing_subagent_identity_does_not_fall_back_to_lead_agent` 覆盖了这点。

### 3.3 `execute_knowledge_search` 完整流程

```python
async def execute_knowledge_search(
    query: str, runtime: Runtime, *, tool_name: str = "knowledge_search"
) -> tuple[str, dict | None]:
```

按顺序：

1. **空 query 检查**：`query.strip()` 为空 → 返回 `("Error: query must not be empty.", None)`；
2. **读取 runtime context**：

   ```python
   context = runtime.context if isinstance(runtime.context, Mapping) else {}
   raw_scope = context.get(KNOWLEDGE_SCOPE_RUNTIME_KEY)  # "__knowledge_scope_execution"
   scope = execution_scope(raw_scope) if raw_scope is not None else None
   if scope is not None and scope["mode"] == "disabled":
       return "Error: Knowledge search is disabled for this turn.", None
   ```

3. **获取配置与扩展快照**：

   ```python
   app_config = context.get("app_config")
   if not isinstance(app_config, AppConfig):
       app_config = get_app_config()
   extensions = resolve_run_extensions(context)
   ```

   `runtime.context` 中的 `app_config` 是本次 run 的快照；没有时才用全局 `get_app_config()`。扩展同理，`resolve_run_extensions` 只接受 `LoadedExtensions` 实例，不接受伪造对象。

4. **整体能力预检**（仅当有 scope）：

   ```python
   if scope is not None:
       validate_scope_capabilities(scope, get_knowledge_capabilities(app_config, extensions=extensions))
   ```

   注意这里用的是“所有已配置知识工具的交集能力”；后面 `search_provider` 还会用当前工具的 operation 专项能力再校验一次。

5. **解析 Provider 并调用**：

   ```python
   provider = resolve_knowledge_provider(app_config, extensions=extensions, tool_name=tool_name)
   result = await search_provider(
       provider,
       query.strip(),
       scope=scope,
       user_id=resolve_runtime_user_id(runtime),
       operation=KNOWLEDGE_TOOL_OPERATIONS[tool_name],
       agent_name=_execution_agent_name(context, getattr(runtime, "config", None)),
   )
   return format_result(result)
   ```

6. **错误处理**：

   ```python
   except PermissionError:
       return "Error: The selected knowledge scope is not accessible.", None
   except Exception as exc:
       logger.warning("Knowledge retrieval failed (%s)", type(exc).__name__)
       return "Error: Knowledge retrieval failed; check the provider and selected scope.", None
   ```

   为什么只记录 `type(exc).__name__`？源码注释：`Provider exceptions may contain credentials or resource identifiers.` 避免把异常 `str` 中的密钥、内部库 ID 暴露给模型或前端。

### 3.4 两条身份线的来源

`execute_knowledge_search` 同时传了两个身份：

1. **`user_id`**：`resolve_runtime_user_id(runtime)`，解析顺序（见 [`runtime/user_context.py`](../backend/packages/harness/deerflow/runtime/user_context.py) 注释）：
   1. `runtime.server_info.user.identity`（当前 LangGraph runtime 的认证用户，server-owned）；
   2. `config["configurable"]["langgraph_auth_user_id"]`（旧 runtime / LangGraph Server auth）；
   3. `runtime.context["user_id"]`（gateway 在创建 run 时由认证用户注入）；
   4. `_current_user` ContextVar（认证中间件在请求入口设置）；
   5. `DEFAULT_USER_ID`（未认证 CLI/迁移/测试的最后兜底）。
2. **`authenticated_user_id`**：在 `search_provider` 中通过 `get_authenticated_user_id()` 从 ContextVar 读取；它只能由宿主认证边界通过 `bind_authenticated_user(user_id)` 绑定，**绝不从 run context / 配置 / 模型输入读取**。授权禁用或内部调用时绑定 `None`。

因此对 provider 来说：

- `context.user_id` 用于识别“存储归属/调用身份”；
- `context.authenticated_user_id` 是宿主认证证明；
- provider 在授予共享用户资源访问前必须比对二者，不能把 `context.scope` 当授权。

### 3.5 `tools.py` 与模型工具装配的关系

模型侧可见的工具对象就是 `knowledge_search_tool`、`knowledge_entries_search_tool`、`entity_relations_search_tool`。它们通过 `config.yaml` 的 `tools:` 配置按 `name` 和 `use` 装配（新扩展一般配置为）：

```yaml
tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.knowledge.tools:knowledge_search_tool
    provider: bailian
```

`provider` 字段落在 `tool.model_extra["provider"]`，由 `_registered_provider` 按名称匹配扩展注册的 provider。

---

## 4. `sources.py` 详解：证据、引用、预算与投影

这是 knowledge 包里最复杂、也最值得读源码的文件。它解决的核心问题是：

> **模型看到的文本、前端展示的引用、后续截断/压缩/子代理转发，如何保证“证据和引用永远成对且不伪造”？**

### 4.1 两个输出面：content 与 artifact

一次 `format_result(result)` 返回：

```text
content: 给模型看的 Markdown 文本
artifact: {
  "knowledge_sources_version": 1,
  "knowledge_sources": [
    {
      "provider": "demo",
      "title": "分布式光伏政策",
      "excerpt": "……",
      "url": "...",
      "dataset_name": "...",
      "page": 3,
      "id": "<32位十六进制>"
    }
  ],
  "knowledge_result_layout": {      # 某些情况下存在
    "digest": "<content 的 sha256>",
    "entries": [
      {"position": 1, "start": 0, "end": 120, "source_id": "<id>", "depends_on": []}
    ],
    "truncated": false
  }
}
```

`content` 中每条命中的格式：

```text
[1] [citation:分布式光伏政策](#knowledge-source-db18e496f91855d823cdadb9b5111680)
关于“补贴”的补贴说明。……
```

- `[1]` 是命中序号（1-based）；
- `citation` 的标题做了 Markdown 转义（`\`、`[`、`]`、换行）；
- 链接 fragment 是 `#knowledge-source-<id>`，与 artifact 中的 `source.id` 对应；
- 若没有合法 source，则显示 `Unattributed content`，但正文仍可给模型参考，且该条不计入证据依赖的“已保留证据”。

### 4.2 关键常量与正则

| 名称 | 值/作用 |
| --- | --- |
| `ARTIFACT_VERSION` | `1`，artifact 版本号 |
| `TRUNCATION_MARKER` | `"… (response truncated)"` |
| `_RESULT_LAYOUT_KEY` | `"knowledge_result_layout"`，布局元数据键 |
| `_SOURCE_ARTIFACT_KEYS` | `knowledge_sources`、`knowledge_sources_version`、`retrieval_sources`、`knowledge_result_layout`，`strip_source_artifact` 会移除这些服务端字段 |
| `_CITATION_PATTERN` | 匹配 `[citation:标签](#knowledge-source-<32位小写十六进制>)` |
| `_ResultEntry` | `position`(1–100)、`start`(≥0)、`end`(>0)、`source_id`、`depends_on`(≤99) |
| `_ResultLayout` | `digest`、`entries`(≤100)、`truncated`、`file_notice` |

### 4.3 `format_result`：格式化与预算一体

签名：

```python
def format_result(
    result: RetrievalResult,
    *,
    max_chars_per_chunk: int = 800,
    max_total_chars: int = 8000,
) -> tuple[str, dict[str, Any]]:
```

逐条处理逻辑：

1. 遍历 `result.hits`，`index` 从 1 开始；超过 100 条 → `truncated=True` 并停止（与 artifact/委派账本上限对齐）；
2. **依赖检查**：`retained_evidence` 必须覆盖 `hit.depends_on`，否则 `truncated=True` 跳过这条（被依赖的证据没保留，不能输出依赖它的结论）；
3. `evidence_line = _evidence_line(hit.depends_on)`，格式如 `Evidence: result [1], result [2].\n`；
4. `raw_content = hit.content.strip()`；`content = truncate(raw_content, max_chars_per_chunk - len(evidence_line))`；
5. 如果 `content` 为空，或者有依赖行且截断后只剩 `…` → 跳过并标记 truncated；
6. **来源一致性检查**：若 `source.excerpt != raw_content` → `source = None`（provider 不能把不相关证据挂到命中上）；
7. 若正文被截断成只剩 `…` 且原文更长 → `source = None`（截断标记不是证据）；
8. 若有 source → 用新 `excerpt=content` 重建 `KnowledgeSource`（因此 source id 随可见摘录变化）；
9. 生成 header：
   - 有 source：`[index] [citation:标题](#knowledge-source-ID)\n`
   - 无 source：`[index] Unattributed content\n`
10. `entry = header + evidence_line + content`；如果整条超过剩余总预算 → 跳过该条（`truncated=True`），**不会切成半条**，后续更短的条目仍可能放进剩余预算；
11. 记录 layout：`position/start/end/source_id/depends_on`；
12. 只有 `source is not None` 的命中才 `sources.append(source)` 并加入 `retained_evidence`；
13. 拼接文本；若发生过截断，用剩余预算追加 `TRUNCATION_MARKER`；若最终为空，输出 `"No relevant content found."`（受预算裁剪）；
14. 生成 `artifact = source_artifact(sources)`，并在需要时写入 `knowledge_result_layout`。

**关键不变量（测试重点）：**

- `len(content) <= max_total_chars`；
- artifact 里每个 source 的 `excerpt` 一定出现在 content 中，且 `#knowledge-source-<id>` 链接存在；
- content 中每个 citation 链接都有对应 source；
- 被跳过的 oversized 命中不会截断成半条引用；
- 只有带有效 source 的保留命中，才能满足后续 hit 的 `depends_on`；仅有文本但没有 source 的命中的不计入 `retained_evidence`（见 `test_visible_text_without_a_valid_source_cannot_satisfy_a_dependency`）。

### 4.4 `_ResultLayout` 与 `budget_dependent_result`：后续预算的重投影

为什么需要 layout？因为工具返回后，`ToolOutputBudgetMiddleware` 可能再次对内容做**截断**或**外置到文件**（比 `format_result` 的预算更小）。如果只是粗暴按字符切 content，会把 citation 链接或来源证据切断。

`_set_result_layout` 写入布局的条件：

```python
if preserve or file_notice is not None or any(entry["depends_on"] for entry in entries):
```

即：存在依赖关系、有 file_notice，或调用方要求保留时，才把 layout 写入 artifact。`layout.digest` 是 content 的 sha256，用于确认 layout 与当前 content 仍匹配；`start/end` 是每条命中的字符区间。

`budget_dependent_result(content, artifact, max_chars, *, file_notice="", max_total_chars=None)` 的流程（概要）：

1. 没有 `knowledge_result_layout` → 返回 `None`（调用方退回通用预算路径）；
2. 校验 layout 结构；若 digest 与当前 content 不一致 → 忽略 layout（内容已被外部改写，不能信任旧偏移）；
3. 从 content 的 last entry 末尾之后识别遗留的截断标记/文件提示，支持旧格式的 `file_notice` 恢复；
4. 如果结果外置为文件，文件提示本身占预算；若提示太长放不下则省略；
5. 按 layout 的 `entries` 从 content 中切出每条命中文本，校验：
   - 位置单调、`start < end` 且在 content 范围内；
   - 文本前缀与 header/evidence line 匹配；
   - 若 `source_id` 存在，source 必须在 artifact 中，且正文与 source.excerpt 一致；
   - 去掉所有 citation 链接后仍放不下的条目直接淘汰（连最小化形式都放不下）；
6. `_project_result_entries(candidates)`：对候选集合重建引用与来源，处理“删除某条导致其 citation 目标不再存在”的级联，必要时重建 source id，直到稳定；
7. 先尝试“全部候选一起放入预算”；放不下则进入迭代选择：
   - 按 position 逐个尝试纳入；
   - `_result_trial` 会把候选的 `depends_on` 依赖以及正文中引用到的 source 对应条目一起拉入 trial；
   - 每次 trial 都从**原始正文**重新投影（因为恢复链接/重建 source id 都会改变长度）；
   - 只有投影后包含当前条目且不超过预算才接受；
   - 循环直到没有新条目能加入（位置集合单调增长，最多 100 条）；
8. 生成截断标记、追加 `file_notice`，更新 artifact 的 sources 与 layout（保留标记 `preserve`），返回新的 `(content, artifact)`。

这部分的意义：**在多轮裁剪中仍然保持“引用 ↔ 来源 ↔ 依赖”三者闭环**。面试如果被问“长上下文工具输出怎么防止引用丢失/伪造”，这就是很好的回答素材。

### 4.5 `prune_sources`：裁剪后清理不可见来源

```python
def prune_sources(content: str, artifact: Any) -> tuple[str, Any]:
```

逻辑：

1. artifact 不是 dict 或版本不是 1 → 原样返回；
2. 从合成消息 `{"type": "tool", "content": content, "artifact": artifact}` 调 `sources_from_messages`，得到“当前文本里仍然可见且链接有效的来源”；
3. 用 `_prune_citations` 把 `allowed` 之外的 citation 链接降级为纯标签文本（`[citation:Tex](#...)` → `Tex`），保留文字但去掉失效链接；
4. 更新 artifact：
   - 如果有 `retrieval_sources` 键 → 只更新 `retrieval_sources`（兼容 RAGFlow native 与统一契约混合场景）；
   - 否则用 `source_artifact(sources)` 重建 `knowledge_sources` 与版本号。

什么时候调用？`ToolOutputBudgetMiddleware` 在未走专用 `budget_dependent_result`（或结果被通用截断/预览）后调用 `prune_sources(replacement, artifact)`，确保内容里看不到的证据不出现在 artifact 中。

### 4.6 `sources_from_messages`：从消息中回收可信来源

```python
def sources_from_messages(messages: Iterable[Any]) -> list[KnowledgeSource]:
```

它被用于 UI 引用、子代理证据合并、压缩后保留来源等场景。信用边界：

- 同时支持原生消息对象和序列化后的 dict（看 `type/artifact/content` 属性或 key）；
- 只接受 `type == "tool"`；
- `content` 必须是字符串；
- `artifact` 必须是 Mapping；
- `artifact["knowledge_sources_version"]` 必须是 **int 且等于 1**（用 `type(...) is not int` 排除 `True`/字符串）；
- `raw_sources` 优先取 `knowledge_sources`（若为 list），否则取 `retrieval_sources`；
- 最多检查前 100 条，每条 `KnowledgeSource.model_validate` 失败跳过；
- 要求 `raw` 是 Mapping，且 `raw.get("id") == source.id`（防止 forge id 与内容不匹配）；
- 要求 `source.excerpt in content` 且 `f"#knowledge-source-{source.id}" in content`；
- 用 `dict` 按 id 去重，最后保留最后 100 个。

也就是说，如果内容被截断，某个 source 的 excerpt 或链接不再出现，它就不会被回收。

### 4.7 `forward_sources`：子代理/委派报告的证据转发

```python
def forward_sources(
    report: str, raw_sources: Iterable[Any], *, max_total_chars: int = 8000
) -> tuple[str, dict[str, Any]]:
```

用于 `task_tool.py` 合并子代理报告。逻辑：

1. 遍历子代理传回的 `raw_sources`，校验：
   - `KnowledgeSource.model_validate(raw)` 成功；
   - `raw` 是 Mapping 且 `raw.get("id") == source.id`；
   - `report` 中确实包含 `#knowledge-source-{source.id}`；
2. 满足条件 → 构造 `RetrievalHit(content=source.excerpt, source=source)`；
3. 没有有效 hit → `prune_sources(report, source_artifact([]))`，把报告中无证据的 citation 降级；
4. 有有效 hit → `format_result(hits, max_chars_per_chunk=100_000, max_total_chars=max_total_chars)` 重新生成证据段，然后拼到报告后：
   `f"{report}\n\nKnowledge evidence:\n{evidence}"`，再 `prune_sources` 清理报告里未被保留的引用。

设计目的：子代理不能凭空给父代理提供“证据”；只有真正被引用的、id 合法的子工具证据才会被转发。

### 4.8 辅助函数

| 函数 | 作用 |
| --- | --- |
| `redact_strings(value, secret)` | 递归把字符串/字典/列表中的 `secret` 替换为 `[REDACTED]`；RAGFlow/LightRAG provider 在归一化结果前调用，避免 API Key 进入结果或日志 |
| `strip_source_artifact(artifact)` | 从不可信写入中移除服务端专属证据键（`knowledge_sources`、`knowledge_sources_version`、`retrieval_sources`、`knowledge_result_layout`），防止外部伪造证据 |
| `truncate(value, max_chars, marker="…")` | 安全截断，预留 marker 长度；`marker` 超预算时只返回 marker 前缀 |
| `citation(source)` | 生成转义后的 `[citation:标题](#knowledge-source-ID)` |
| `source_artifact(sources)` | 生成版本 1 的 `knowledge_sources` artifact |
| `has_result_layout(artifact)` | 判断 artifact 是否带 layout，决定是否走专用投影 |
| `_content_digest(content)` | sha256(content.encode("utf-8", errors="surrogatepass")) |

---

## 5. 可运行端到端示例（实测通过）

以下示例覆盖 `providers.py`、`tools.py`、`sources.py` 的主要路径：扩展注册与能力交集、selected scope 下必须走 `search_scoped`、display 不下发、`format_result` 与 `sources_from_messages` 的引用来回、`prune_sources` 清理、通过 `tools._knowledge_search_entrypoint` 走完整工具入口。

在仓库根目录保存为 `knowledge_demo.py`，执行 `backend\.venv\Scripts\python.exe knowledge_demo.py`（已在当前环境实际运行通过）。

```python
# 运行：在仓库根目录保存为 knowledge_demo.py 后执行 backend\.venv\Scripts\python.exe knowledge_demo.py
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path.cwd() / "backend/packages/harness"))

from deerflow.config.app_config import AppConfig
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.config.tool_config import ToolConfig
from deerflow.extensions import EXTENSION_SNAPSHOT_CONTEXT_KEY, ExtensionRegistry, set_loaded_extensions
from deerflow.knowledge import KnowledgeCapabilities, KnowledgeSource, RetrievalHit, RetrievalResult, format_result, sources_from_messages
from deerflow.knowledge import tools
from deerflow.knowledge.providers import get_knowledge_capabilities, search_provider
from deerflow.knowledge.sources import prune_sources

class DemoProvider:
    capabilities = KnowledgeCapabilities(operations=frozenset({"search", "sources", "dataset_filter"}))

    def __init__(self):
        self.calls = []

    async def search(self, query):
        raise AssertionError("scoped search must not fall back to unconstrained search")

    async def search_scoped(self, query, *, context):
        self.calls.append((query, context))
        source = KnowledgeSource(provider="demo", title="分布式光伏政策", excerpt=f"关于“{query}”的补贴说明。" + "x" * 120)
        return RetrievalResult(hits=[RetrievalHit(content=source.excerpt, source=source, score=0.9)])

async def main():
    provider = DemoProvider()
    registry = ExtensionRegistry()
    with registry.attributed_to("demo:install"):
        registry.knowledge_provider("demo", provider)
    loaded = registry.build()
    set_loaded_extensions(loaded)

    config = AppConfig(
        sandbox=SandboxConfig(use="example.remote:Sandbox"),
        tools=[ToolConfig(name="knowledge_search", group="knowledge", use="deerflow.knowledge.tools:knowledge_search_tool", provider="demo")],
    )
    print("aggregate capabilities:", sorted(get_knowledge_capabilities(config, extensions=loaded).operations))

    scope = {"version": 1, "mode": "selected", "dataset_ids": ["kb-policy"], "display": {"datasets": [{"id": "kb-policy", "name": "政策库"}]}}
    result = await search_provider(provider, "补贴", scope=scope, user_id="alice", agent_name="lead_agent")
    context = provider.calls[0][1]
    print("provider sees scope:", context.scope)
    print("provider sees user/agent:", context.user_id, context.agent_name)

    content, artifact = format_result(result, max_chars_per_chunk=80, max_total_chars=400)
    print("formatted content:", content)
    print("artifact sources:", len(artifact["knowledge_sources"]))
    print("round-trip sources:", len(sources_from_messages([{"type": "tool", "content": content, "artifact": artifact}])))
    print("pruned sources after truncation:", len(prune_sources("truncated", artifact)[1]["knowledge_sources"]))

    runtime = SimpleNamespace(
        context={
            "app_config": config,
            "user_id": "alice",
            "agent_name": "researcher",
            "__knowledge_scope_execution": scope,
            EXTENSION_SNAPSHOT_CONTEXT_KEY: loaded,
        }
    )
    tool_content, tool_artifact = await tools._knowledge_search_entrypoint("补贴", runtime)
    print("tool call ok:", not tool_content.startswith("Error:"), "artifact version:", tool_artifact and tool_artifact["knowledge_sources_version"])
    print("tool context agent:", provider.calls[-1][1].agent_name)

asyncio.run(main())
```

实测输出：

```text
aggregate capabilities: ['dataset_filter', 'search', 'sources']
provider sees scope: {'version': 1, 'mode': 'selected', 'dataset_ids': ['kb-policy']}
provider sees user/agent: alice lead_agent
formatted content: [1] [citation:分布式光伏政策](#knowledge-source-db18e496f91855d823cdadb9b5111680)
关于“补贴”的补贴说明。xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx…
artifact sources: 1
round-trip sources: 1
pruned sources after truncation: 0
tool call ok: True artifact version: 1
tool context agent: researcher
```

输出要点解读：

- `aggregate capabilities` 是 `{search, sources, dataset_filter}` 的交集结果，来自 `get_knowledge_capabilities`；
- `provider sees scope` 中没有 `display`，证明 `execution_scope` 去掉了展示信息；
- `formatted content` 的 source id 对应截断后的可见摘录，说明 `format_result` 用新 `excerpt` 重建了 source；
- `round-trip sources: 1` 证明 `sources_from_messages` 能从内容/链接/artifact 中还原来源；
- `pruned sources after truncation: 0` 证明文本被替换后 `prune_sources` 会清掉不再可见的来源；
- `tool context agent: researcher` 证明 `tools.execute_knowledge_search` 将 `runtime.context["agent_name"]` 正确传给了 provider。

---

## 6. 测试与练习建议

### 6.1 建议运行的测试（已在本机验证）

```powershell
cd D:\projects\ideaProjects\deer-flow\backend
.\.venv\Scripts\python.exe -m pytest tests/test_knowledge_contract.py tests/test_knowledge_provider.py tests/test_knowledge_retrieval_tools.py -q
# 145 passed
.\.venv\Scripts\python.exe -m pytest tests/test_knowledge_citation_budget.py -q
# 46 passed
```

重点阅读的测试文件：

| 测试文件 | 覆盖内容 |
| --- | --- |
| [`tests/test_knowledge_provider.py`](../backend/tests/test_knowledge_provider.py) | 能力交集、非法配置、scope 校验、Provider 解析、PermissionError 不降级、通用工具运行时快照与身份 |
| [`tests/test_knowledge_retrieval_tools.py`](../backend/tests/test_knowledge_retrieval_tools.py) | 三种操作、混合工具配置、disabled scope、identity 优先级、组合能力 |
| [`tests/test_knowledge_contract.py`](../backend/tests/test_knowledge_contract.py) | 证据真实性、依赖校验、预算/引用配对、oversized 跳过、sources_from_messages |
| [`tests/test_knowledge_citation_budget.py`](../backend/tests/test_knowledge_citation_budget.py) | 后续工具输出预算（externalize/fallback/override/history）下的引用-证据配对、混合 native/unified 契约 |

### 6.2 动手练习

1. **写一个最小带过滤 provider**：声明 `search + sources + dataset_filter`，实现 `search_scoped`，验证 `selected` scope 下 `search` 不会被调用；再把 scope 改成 `all`，确认仍然走 `search_scoped` 且收到 context。
2. **验证降级防线**：让 `search_scoped` 抛 `PermissionError`，确认 `execute_knowledge_search` 返回固定错误文案，且 provider 的 `search` 调用次数为 0。
3. **验证 display 隔离**：在 scope 里塞 `display`，断言 provider 收到的 `context.scope` 不含 `display`。
4. **验证来源一致性**：构造 `KnowledgeSource.excerpt` 与 `hit.content` 不一致的 `RetrievalResult`，观察 `format_result` 把它变成 `Unattributed content` 且 artifact 无 source。
5. **验证预算整条跳过**：构造一个超长命中在前、短命中在后，确认 `format_result` 跳过长的、保留短的，且后面依赖前面被跳过命中的 hit 也被丢弃。
6. **验证 prune_sources**：对 `format_result` 的 content 做任意截断后调用 `prune_sources`，确认 artifact 中只留下仍出现在 content 中的来源，citation 链接要么保留要么降级为纯文本。
7. **验证 forward_sources**：报告里保留某个 citation、删除另一个，确认只转发被引用且 id 校验通过的来源。

### 6.3 自测题（附简答）

1. **`providers.py` 中哪些函数是运行时调用，哪些是启动/配置期调用？**  
   启动/配置期：`validate_provider`（扩展注册）、`get_knowledge_capabilities`（配置/准入/路由）；运行时：`resolve_knowledge_provider`、`validate_scope_capabilities`、`search_provider`、`operation_capabilities`。
2. **为什么 `get_knowledge_capabilities` 要做交集，而 `search_provider` 还要再做一次 operation 检查？**  
   前者保证配置层的各工具共享一个可执行 scope；后者保证具体这次工具调用的能力、scope 与 operation 匹配，防止配置变化或错误路由。
3. **RAGFlow、LightRAG、扩展 Provider 在 `providers.py` 里各走哪条路？**  
   RAGFlow：`knowledge_search` 可走 legacy tool，另有 `RAGFlowKnowledgeProvider` 兼容分支供 `resolve_knowledge_provider`/目录路由；LightRAG：只有 legacy tool，自身直接调客户端，不在通用 resolver；扩展：通过 `registry.knowledge_provider` 注册，走通用 core tool + `_registered_provider`。
4. **`search_provider` 什么时候允许调用 `provider.search`？**  
   只有 `operation == "search"`、provider 没有 `search_scoped`、且 scope 不是 `selected`（`None` 或 `all`）时。
5. **`tools.py` 为什么优先使用 `runtime.context["app_config"]`？**  
   run 启动时的配置快照，避免执行中全局配置被替换造成行为不一致；扩展快照同理。
6. **`tools.py` 如何防止异常信息泄露？**  
   只记录 `type(exc).__name__`，返回固定通用错误；`PermissionError` 单独返回 fixed scope 不可访问文案。
7. **`format_result` 中 `source.excerpt != raw_content` 会怎样？**  
   丢掉 source，该条变成 `Unattributed content`，不进入 artifact，也不计入 `retained_evidence`。
8. **为什么 `format_result` 重建 source 时重新 `model_validate` 并替换 `excerpt`？**  
   截断后的可见摘录才是实际证据，source id 必须与新证据匹配，保证 `#knowledge-source-ID` 对应模型真正看到的内容。
9. **`sources_from_messages` 为什么只接受 tool 消息？**  
   只信任工具返回的结构化证据，不信任 assistant 文本中的自称引用。
10. **`budget_dependent_result` 没有 layout 时为什么返回 `None`？**  
    没有 layout 无法可靠知道条目边界与依赖关系，强行按字符切会破坏引用对；交给通用预算再用 `prune_sources` 清理，避免伪造/孤儿引用。
11. **`forward_sources` 的安全意义？**  
    子代理报告只能转发确实在报告中出现 citation 且 id 与内容匹配的来源，防止子代理凭空制造父级可见证据。
12. **为什么 `authenticated_user_id` 不能用 `runtime.context["user_id"]` 代替？**  
    `runtime.context` 可被调用方合并/提供，属于不可信输入；`authenticated_user_id` 只能来自宿主认证边界绑定的 ContextVar。

---

## 7. 源码索引

| 主题 | 源码位置 |
| --- | --- |
| 能力视图投影 | [`providers.py:33`](../backend/packages/harness/deerflow/knowledge/providers.py#L33) |
| Provider 注册校验 | [`providers.py:48`](../backend/packages/harness/deerflow/knowledge/providers.py#L48) |
| 配置工具发现 | [`providers.py:70`](../backend/packages/harness/deerflow/knowledge/providers.py#L70) |
| 聚合能力交集 | [`providers.py:85`](../backend/packages/harness/deerflow/knowledge/providers.py#L85) |
| 注册 Provider 查找 | [`providers.py:130`](../backend/packages/harness/deerflow/knowledge/providers.py#L130) |
| Provider 解析 | [`providers.py:143`](../backend/packages/harness/deerflow/knowledge/providers.py#L143) |
| scope 能力校验 | [`providers.py:156`](../backend/packages/harness/deerflow/knowledge/providers.py#L156) |
| 统一检索入口 | [`providers.py:168`](../backend/packages/harness/deerflow/knowledge/providers.py#L168) |
| 执行者身份 | [`tools.py:20`](../backend/packages/harness/deerflow/knowledge/tools.py#L20) |
| 检索执行入口 | [`tools.py:35`](../backend/packages/harness/deerflow/knowledge/tools.py#L35) |
| 三个工具定义 | [`tools.py:75`](../backend/packages/harness/deerflow/knowledge/tools.py#L75) |
| 结果格式化 | [`sources.py:120`](../backend/packages/harness/deerflow/knowledge/sources.py#L120) |
| 布局重投影 | [`sources.py:235`](../backend/packages/harness/deerflow/knowledge/sources.py#L235) |
| 从消息回收来源 | [`sources.py:343`](../backend/packages/harness/deerflow/knowledge/sources.py#L343) |
| 子代理证据转发 | [`sources.py:372`](../backend/packages/harness/deerflow/knowledge/sources.py#L372) |
| scope 规范化 | [`knowledge_scope.py:95`](../backend/packages/harness/deerflow/knowledge_scope.py#L95) |
| 执行 scope 去 display | [`knowledge_scope.py:179`](../backend/packages/harness/deerflow/knowledge_scope.py#L179) |
| 认证身份边界 | [`runtime/user_context.py:58`](../backend/packages/harness/deerflow/runtime/user_context.py#L58) |
