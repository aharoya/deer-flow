# 009 - DeerFlow 知识检索契约 `contract.py` 与 Python `Protocol` 详解

> 来源：Web 端问答整理。原文完整保留；文末「补充说明」已对照 [contract.py](../backend/packages/harness/deerflow/knowledge/contract.py) 逐项核对，并附可运行验证代码。

---

## 全文总结（面试速览版）

### 1. `contract.py` 是做什么的

`backend/packages/harness/deerflow/knowledge/contract.py` 是 DeerFlow 知识检索层的**数据模型与接口契约文件**，本身不发起任何检索请求，也不包含 RAG/向量库逻辑。它解决两个问题：

1. **统一数据形状**：所有知识库 provider（RAGFlow、LightRAG、WeKnora、未来的百炼等）返回的命中、来源、分数、目录分页，都必须长成同一套 Pydantic 模型，上层 `knowledge_search_tool`、引用格式化、scope 校验才能统一处理；
2. **统一插件接口**：用一组最小 `Protocol` 规定 provider 必须有哪些成员、可选能力有哪些协议，外部插件无需继承框架基类即可接入。

可以把它理解成「知识检索领域的 OpenAPI/Schema + 插件接口定义」：**只定义边界，不实现具体业务**。

### 2. 核心数据模型速记

| 模型 | 关键字段/行为 | 设计要点 |
| --- | --- | --- |
| `KnowledgeCapabilities` | `operations: frozenset[Literal[...]]`，默认 `{"search"}`；`supports(op)` 判断 | 12 个可选操作：`search`、`sources`、`catalog`、`documents`、`dataset_filter`、`document_filter`、`entries_search`、`entries_dataset_filter`、`entries_document_filter`、`relations_search`、`relations_dataset_filter`、`relations_document_filter`；`frozen=True`，只能显式声明才算支持 |
| `KnowledgeSource` | `provider`/`title`/`excerpt` 必填；`dataset_name`/`url`/`page` 可选；`id` 计算字段 | `url` 禁止带用户名密码；`excerpt` 必须是真实返回的摘录；`id` 由可见证据做 SHA-256 取前 32 位，不暴露内部 ID；`extra="ignore"`、冻结、自动去首尾空格 |
| `RetrievalHit` | `content`、`source`、`score`、`depends_on` | `depends_on` 是 1-based 的“更早 hit”位置；`score` 禁止 NaN/Inf；空依赖列表序列化时省略 |
| `RetrievalResult` | `hits: list[RetrievalHit]` + 模型级校验 | 依赖必须唯一且严格早于当前 hit，保证证据依赖无环可追溯 |
| `KnowledgeRequestContext` | frozen dataclass：`user_id`、`agent_name`、`scope`、`authenticated_user_id` | **执行约束，不是授权**；`scope` 是执行期快照且 `display` 标签不下发；`authenticated_user_id` 只能由宿主认证边界设置；provider 必须在每次操作自行鉴权 |
| `RetrievalCatalogItem` / `RetrievalCatalogPage` | `id`/`name`/`selectable`；`items`≤100、`page`、`page_size`(1–100)、`total` | 用于数据集/文档目录分页；`extra="forbid"`，防止上层塞入未定义字段 |

### 3. Provider 协议族速记

- **基础协议 `RetrievalProvider`**：`capabilities` 属性 + `async def search(query) -> RetrievalResult`。所有 provider 至少要满足它。
- **可选协议**：
  - `ScopedRetrievalProvider.search_scoped(query, *, context)`：带执行上下文/过滤范围的检索；**只要声明了 `dataset_filter` 或 `document_filter` 就必须实现**；选中的库或文档不可访问时必须整体失败，**严禁退化成无约束全库搜索**。
  - `RetrievalCatalogProvider.catalog(...)`：列举可选数据集/目录。
  - `RetrievalDocumentsProvider.documents(dataset_id, ...)`：列举某数据集下的文档。
  - `KnowledgeEntriesProvider.entries_search(query, *, context)`：条目级检索，过滤能力可独立于 `search` 声明。
  - `EntityRelationsProvider.relations_search(query, *, context)`：返回上游实体/边/路径证据，**不推断新边**。
- **双层契约**：`Protocol` 在静态检查期约束“对象长什么样”；`KnowledgeCapabilities` 在运行期声明“当前支持哪些操作”。运行时用 `capabilities.supports(...)` 判断能力，不用 `isinstance` 猜协议。这些协议均未加 `@runtime_checkable`。

### 4. 必须记住的安全与一致性原则

1. **能力显式声明**：没有声明 `catalog`/`documents`/过滤能力，就不能假设 provider 支持。
2. **来源可归属、摘录真实**：`KnowledgeSource.title/excerpt/url/page` 必须是 provider 实际拿到的证据，不能编造链接、页码或引用序号；`excerpt` 必须与命中内容一致。
3. **来源 ID 不泄露内部标识**：`id` 只由可见证据哈希得到，同一证据稳定得到同一 ID，可用于去重和 citation。
4. **上下文不是授权**：`KnowledgeRequestContext` 只携带宿主身份和执行约束；provider 必须在每个操作上自行做权限检查，不能从调用方元数据推断 tenant 或凭据。
5. **约束失败不降级**：带 scope/过滤的请求若选库缺失或无权限，必须整体失败，禁止重试为无约束检索，否则会绕过权限与范围。
6. **证据依赖无环可追溯**：`depends_on` 只能指向当前位置之前且唯一的 hit，防止循环依赖和悬空引用。
7. **关系证据不臆造**：`relations_search` 只能返回上游真实存在的实体/边/路径。

### 5. Pydantic `BaseModel` / `Field` 要点（详见文末补充 5）

- `BaseModel` 负责：构造时类型解析与校验、约束检查、`model_dump()`/`model_dump_json()` 序列化、`model_validate()` 从 dict 还原、嵌套模型自动校验、`model_config` 配置（`frozen`、`extra`、`str_strip_whitespace`）。
- `Field` 负责：声明默认值/必填与字段约束，如 `min_length`、`max_length`、`gt`、`ge`、`le`、`strict`、`allow_inf_nan`、`exclude_if`；可与 `Annotated[int, Field(...)]` 组合复用。
- `@computed_field @property`：把计算属性（如 `KnowledgeSource.id`）加入序列化输出，但不作为入参校验。
- `@field_validator`：单个字段校验（如 `url` 禁止凭据）；`@model_validator(mode="after")`：整模型校验（如 `depends_on` 必须指向更早 hit）。
- `extra="ignore"`（`KnowledgeSource`）会静默丢弃未知字段；`extra="forbid"`（Catalog 模型）会直接报错。调试 provider 时传错字段名要留意这一差异。
- `strict=True` 禁止类型隐式转换（如 `"2"` 不能当 int）；`frozen=True` 让模型实例不可变。
- `HttpUrl` 是 Pydantic 自带 URL 类型，会做 URL 合法性校验，再叠加自定义凭据检查。

### 6. Python `Protocol` 面试要点

- **结构化子类型**：只看成员形状是否匹配，不要求显式继承；本质是把鸭子类型静态化，让 mypy/pyright 能检查。
- **为什么不用 `ABC`**：provider 是外部插件，不能让插件强依赖并继承框架基类；`Protocol` 允许第三方类、SDK 适配器直接满足接口，不 import 框架基类。
- **`Protocol` vs `ABC`**：`ABC` 是名义子类型、可共享实现；`Protocol` 是结构子类型、通常只声明接口。需要共享代码用 ABC，只约束成员用 Protocol。
- **方法与属性**：方法体 `...` 表示声明；数据属性 `capabilities: KnowledgeCapabilities` 也是协议成员，类属性/实例属性/property 都可满足。
- **`async def`**：协议要求协程方法时，实现类也必须是 `async def`。
- **`@runtime_checkable`**：不装饰时 `isinstance` 会 `TypeError`；装饰后只检查成员是否存在（`hasattr` 级别），**不检查签名/类型**。本文件刻意不加，运行时能力判断交给 `capabilities.supports()`。
- **协议可组合**：一个类可同时满足 `RetrievalProvider`、`ScopedRetrievalProvider`、`RetrievalCatalogProvider`、`RetrievalDocumentsProvider` 等多个协议，无需多继承。

### 7. 快速自测（面试前 3 分钟过一遍）

1. `contract.py` 是否发起检索？——否，只是契约与数据模型。
2. 只做搜索的 provider 最少要实现什么？——`capabilities` + `async search`，默认 `operations={"search"}`。
3. 为什么过滤失败不能退化成全库搜索？——否则选库权限/范围被绕过，违反 scope 约束。
4. 为什么 `KnowledgeSource.id` 要用证据哈希而不是上游文档 ID？——不暴露 provider 内部标识，同证据稳定去重/引用。
5. `KnowledgeRequestContext` 为什么不是授权？——它是执行上下文；provider 必须自己对每个操作鉴权，且不能信任调用方元数据。
6. `depends_on` 的规则？——1-based，指向原始结果中更早的 hit，唯一且不能自依赖/前向依赖。
7. `extra="ignore"` 和 `extra="forbid"` 区别？——前者静默丢未知字段，后者报错。
8. 为什么用 `Protocol` 而不是 `ABC`？——插件解耦、零继承、结构化类型。
9. `@runtime_checkable` 能校验签名吗？——不能，只检查成员存在性。
10. 运行时怎么判断 provider 是否支持 `catalog`？——`provider.capabilities.supports("catalog")` 或上层按能力声明校验。

---

# 这段代码的作用

这是一组 **知识检索（knowledge retrieval）领域的类型契约**：用 Pydantic 模型定义“检索结果长什么样”，用 `Protocol` 定义“提供者（provider）需要实现哪些方法”。它本身不实现任何检索逻辑，而是给上层调用方和各类 provider 之间划出统一的接口与数据边界。

下面分块说明。

---

## 1. `KnowledgeCapabilities` —— 能力声明

```python
operations: frozenset[Literal["search", "sources", "catalog", ...]] = frozenset({"search"})
```

- 一个 provider 支持哪些操作，必须**显式声明**（“An operation is supported only when explicitly advertised”）。
- 默认只有 `"search"`，也就是说**只做搜索的 provider 不需要实现目录、文档、过滤等任何东西**。
- `frozen=True` 让能力对象不可变；`supports(op)` 是简单的成员判断。
- 这样上层可以按能力做能力发现（capability discovery），避免“调用一个 provider 没有的方法”或“要求所有 provider 都实现全套接口”。

---

## 2. `KnowledgeSource` —— 可归属的来源证据

一条真正由检索工具返回的摘录（excerpt）及其出处。

- `provider / title / excerpt` 必填；`dataset_name / url / page` 可选。
- `reject_credentials` 校验器：URL 里不允许带用户名/密码（防止凭据泄漏进结果）。
- `id` 是 `@computed_field`：对 `provider + title + excerpt + dataset_name + url + page` 做 SHA-256 取前 32 位。
  - 关键设计：**ID 只由可见证据派生，不暴露 provider 内部标识**（文档注释强调 “IDs expose no provider internals”）。
  - 同样的证据永远得到同样的 ID，可用于去重/引用。
- 注释还强调：title 和 locator 是**provider 提供的证据**，系统不会去“推断”链接、页码或本地引用序号。

---

## 3. `RetrievalHit` / `RetrievalResult` —— 检索结果

- `RetrievalHit`：一条命中，包含 `content`、可选 `source`、可选 `score`，以及 `depends_on`。
- `depends_on`：**该命中依赖的是原始结果中更早的、从 1 开始的位置**（截断前的 `RetrievalResult.hits` 下标）。
  - `exclude_if=lambda positions: not positions`：空列表在序列化时被省略。
- `RetrievalResult.validate_evidence_dependencies` 校验：
  - 依赖位置必须唯一；
  - 每个依赖必须 **严格小于当前 hit 的位置**（只能依赖更早的 hit）。
  - 目的：保证结果里的证据依赖是**无环、可追溯**的（例如某条总结性 hit 依赖前面几条原始摘录）。

---

## 4. `RetrievalProvider` —— 基础协议

```python
class RetrievalProvider(Protocol):
    capabilities: KnowledgeCapabilities
    async def search(self, query: str) -> RetrievalResult: ...
```

所有 provider 的最小契约：声明能力 + 提供 `search`。

---

## 5. `KnowledgeRequestContext` —— 请求上下文（执行约束，不是授权）

一个 frozen dataclass，携带：

- `user_id`：调用者身份。
- `agent_name`：当前**执行者**（默认 lead_agent，或正在执行的 subagent 配置名；不是父 assistant 名）。
- `scope`：一次执行期内的快照，**仅用于执行约束，display label 不会传给 provider**。
- `authenticated_user_id`：只能由宿主认证边界设置，**不能从序列化的 run context 里来**；provider 在授予共享用户访问前必须把它和 `user_id` 比对。

注释反复强调的核心原则：
- 上下文里的身份/约束**不是授权**，provider 必须在**每个操作**上自己执行权限检查。
- 不从调用方提供的元数据推断 tenant 或凭据。

---

## 6. `RetrievalCatalogItem` / `RetrievalCatalogPage` —— 目录分页

- `RetrievalCatalogItem`：`id / name / selectable`，`extra="forbid"` 防止塞入额外字段。
- `RetrievalCatalogPage`：`items`（最多 100）、`page`、`page_size`（1~100）、`total`。
- 用于 catalog（数据集/文档列表）这类需要分页列举的场景。

---

## 7. 可选扩展协议

| 协议 | 方法 | 作用 |
|---|---|---|
| `ScopedRetrievalProvider` | `search_scoped(query, *, context)` | 带上下文的搜索；**只要实现了任一过滤能力就必须实现它** |
| `RetrievalCatalogProvider` | `catalog(*, context, page, page_size, search)` | 列举可选数据集/目录 |
| `RetrievalDocumentsProvider` | `documents(dataset_id, *, context, page, page_size, search)` | 列举某个数据集下的文档 |
| `KnowledgeEntriesProvider` | `entries_search(query, *, context)` | 条目级检索（过滤能力可独立于 search 声明） |
| `EntityRelationsProvider` | `relations_search(query, *, context)` | 返回上游的实体/边/路径证据，**绝不推断新的边** |

`ScopedRetrievalProvider` 的注释里有一条重要约束：

> “A missing/inaccessible selection must fail as a whole. Never retry a constrained request as an unconstrained search.”

即：带约束/选择的请求若失败，**必须整体失败，不能悄悄退化成无约束搜索**（防止权限或范围被绕过）。并且即使用“全范围”搜索，只要 provider 实现了该方法，也应收到 context。

---

## 整体设计意图（一句话总结）

> **用一套冻结的 Pydantic 模型统一“检索证据 + 来源溯源 + 能力声明 + 请求上下文 + 分页目录”的数据形状，再用一组最小 `Protocol` 划清 provider 必须实现的（search）与可选实现的（scoped/catalog/documents/entries/relations）边界；把“能力显式广告、来源可归属、ID 不泄内部、上下文不等于授权、约束失败不降级”这些安全和一致性原则固化成类型约束。**

它常见于一个 Agent/RAG 平台里作为 **knowledge provider 插件层的公共接口定义**。

---

# `Protocol` 是什么

`typing.Protocol` 是 Python 的**结构化子类型（structural subtyping）**工具。一句话：

> 只要你长得像这个协议，我就认你是这个协议——**不需要显式继承**。

它是把“鸭子类型（duck typing）”从运行时口头约定升级成**静态类型检查器能理解**的东西。

```python
from typing import Protocol

class Greeter(Protocol):
    def greet(self, name: str) -> str: ...

def welcome(g: Greeter) -> str:
    return g.greet("world")

class Person:                       # 注意：没有继承 Greeter
    def greet(self, name: str) -> str:
        return f"hi {name}"

class Robot:                        # 也没有继承
    def greet(self, name: str) -> str:
        return f"BEEP {name}"

welcome(Person())   # mypy 通过
welcome(Robot())    # mypy 通过
welcome(42)         # mypy 报错：int 没有 greet
```

`Person` 和 `Robot` 都没写 `class Person(Greeter)`，但因为它们**有匹配的 `greet` 方法**，类型检查器就接受。这就是“协议”。

---

## 为什么这份代码用 `Protocol` 而不是 `ABC`

这是关键。看这几个协议：

```python
class RetrievalProvider(Protocol):
    capabilities: KnowledgeCapabilities
    async def search(self, query: str) -> RetrievalResult: ...
```

这里的 provider 是**外部插件**——可能是别人写的类、第三方 SDK 的适配器、甚至运行期动态构造的对象。如果用 `ABC`：

```python
class RetrievalProvider(ABC):
    @abstractmethod
    async def search(self, query: str) -> RetrievalResult: ...
```

那所有实现**必须** `class MyProvider(RetrievalProvider)`，并 `import` 你的基类。这会带来：

1. **强耦合**：插件作者必须依赖你的包才能实现接口。
2. **多继承冲突**：一个类想同时是 `RetrievalProvider` 和别的基类时受限。
3. **无法适配已有类**：你拿到一个第三方类，不能给它“补”一个基类（除非 `register`）。

用 `Protocol`，插件作者只需要：

```python
class MyProvider:
    capabilities = KnowledgeCapabilities(operations=frozenset({"search"}))
    async def search(self, query: str) -> RetrievalResult:
        return RetrievalResult(hits=[...])
```

**不 import 任何你的基类**，只要签名对得上，mypy/pyright 就认为它满足 `RetrievalProvider`。这就是这里选 `Protocol` 的根本原因：**定义接口契约，但不强制继承关系**。

---

## `ABC` vs `Protocol` 对照

| | `ABC` / 抽象基类 | `Protocol` |
|---|---|---|
| 判定方式 | 名义（nominal）：必须继承 | 结构（structural）：看有没有成员 |
| 需要显式继承 | 是 | 否 |
| 能否适配已有第三方类 | 难（除非 `register`） | 直接可用 |
| 运行期 `isinstance` | 天然支持 | 需要 `@runtime_checkable`，且只查存在性 |
| 能否提供共享实现 | 能（有方法体） | 一般不提供（方法体是 `...`） |
| 主要面向 | 继承体系 | 接口契约 / 插件边界 |

一个经验法则：**需要共享代码就用 ABC；只想约束“有什么方法”就用 Protocol**。这份代码的 provider 是纯接口契约，没有共享实现，所以全用 Protocol。

---

## 语法细节

### 1. 方法体是 `...`

```python
async def search(self, query: str) -> RetrievalResult: ...
```

`...`（Ellipsis）只是占位，表示“这是个声明，没有实现”。`Protocol` 本身**不能被实例化**：

```python
RetrievalProvider()   # TypeError: Protocols cannot be instantiated
```

### 2. 属性也能作为协议成员

```python
class RetrievalProvider(Protocol):
    capabilities: KnowledgeCapabilities   # 数据属性
    async def search(self, query: str) -> RetrievalResult: ...
```

`capabilities: KnowledgeCapabilities` 是一个**数据属性**声明。任何满足协议的类必须有这个属性（实例属性或类属性都行，只要能通过 `obj.capabilities` 访问到 `KnowledgeCapabilities`）。

- 类属性 `capabilities = KnowledgeCapabilities(...)` ✅
- `self.capabilities = ...` 在 `__init__` 里设置 ✅
- `@property def capabilities` ✅

### 3. `async def` 会被正确检查

协议里写 `async def search(...)`，实现类也必须 `async def`，否则 mypy 会报“返回类型不匹配”（协程 vs 非协程）。这在这份代码里很重要，因为检索是异步的。

### 4. 协议可以组合

`KnowledgeEntriesProvider` 和 `EntityRelationsProvider` 是独立协议——一个类可以同时满足多个协议，天然支持“可选能力”。这正是代码里把能力拆成多个小协议的原因：**能力独立声明、独立实现**。

### 5. `@runtime_checkable`

默认协议只在**静态检查**期生效。如果代码里要写 `isinstance(obj, RetrievalProvider)`，必须加装饰器：

```python
from typing import Protocol, runtime_checkable

@runtime_checkable
class RetrievalProvider(Protocol):
    capabilities: KnowledgeCapabilities
    async def search(self, query: str) -> RetrievalResult: ...
```

但要非常清楚它的局限：

```python
isinstance(obj, RetrievalProvider)   # 只检查 obj 有没有 capabilities 和 search 这两个属性
```

- **只检查成员是否存在**，不检查签名（参数类型、返回类型都不查）。
- 对数据属性，**只检查实例上是否存在该属性**，所以类属性在 `isinstance` 时可能表现不同（`hasattr` 语义）。
- 不能用于带参数化泛型的协议（除非 Python 3.12+ 的特定写法）。

这份代码**没有加** `@runtime_checkable`，说明它的设计是：能力判断靠 `capabilities.supports("search")` 这种显式运行时检查，类型判断靠静态检查器——两者分工，不用 `isinstance` 猜协议。

---

## 在这份代码里，Protocol 具体怎么被用的

三个层次：

**1. 一个类同时实现多个协议**

```python
class MyKnowledgeProvider:
    capabilities = KnowledgeCapabilities(
        operations=frozenset({"search", "catalog", "documents"})
    )

    async def search(self, query): ...
    async def search_scoped(self, query, *, context): ...
    async def catalog(self, *, context, page, page_size, search): ...
    async def documents(self, dataset_id, *, context, page, page_size, search): ...
```

它满足 `RetrievalProvider`、`ScopedRetrievalProvider`、`RetrievalCatalogProvider`、`RetrievalDocumentsProvider` 四个协议，但**一个基类都没继承**。

**2. 函数签名用协议约束入参**

```python
async def run_search(provider: RetrievalProvider, query: str) -> RetrievalResult:
    if not provider.capabilities.supports("search"):
        raise ...
    return await provider.search(query)
```

调用方只看协议，不关心具体类。mypy 会检查你传进去的对象是否真的有 `capabilities` 和 `search`。

**3. 能力声明与协议解耦**

`capabilities` 是运行时数据，`Protocol` 是静态约束。注意代码的设计：

- `capabilities` 告诉上层“**这个 provider 现在支持什么**”（运行时、可变场景）。
- `Protocol` 告诉静态检查器“**这个对象长什么样**”（编译期）。

两者互补：静态上所有 provider 都满足 `RetrievalProvider`，但动态上 `supports("catalog")` 为 False 时就不该调 `catalog`。代码里 `ScopedRetrievalProvider` 的注释“过滤能力独立于 search 声明”体现的就是这个思路——**协议划形状，capabilities 划可用性**。

---

## 常见坑

1. **忘了 `...` 写成 `pass` 或空函数体**——空 `def` 会报语法错，`pass` 也能用但规范写法是 `...`。
2. **`isinstance` 不加 `@runtime_checkable`**——直接 `TypeError`。
3. **以为 `runtime_checkable` 会校验签名**——不会，只 `hasattr` 级别。
4. **在协议方法里写实现**——可以写，但实现类的行为不会继承你的默认实现，协议里的默认实现基本无意义。
5. **`Self` 返回类型**——如果方法返回自身类型，协议里用 `from typing import Self`，实现类才可能满足；这份代码没有用到。
6. **`Protocol` 和 `Generic` 混用**——`class P(Protocol[T])` 可以，但 `isinstance` 对参数化协议有限制。

---

## 小结

- `Protocol` = **“声明式接口”**：只描述成员形状，不要求继承。
- 选它而非 `ABC`，是因为 provider 是**外部插件**，必须允许“不 import 我、不继承我”也能实现。
- 这份代码用一组小协议把能力拆细（search / scoped / catalog / documents / entries / relations），配合 `KnowledgeCapabilities` 做运行时能力发现，达到“**静态约束形状 + 运行时约束可用性**”的双层契约。
- 静态检查靠 mypy/pyright，运行时的 `isinstance` 基本不用，所以没加 `@runtime_checkable`。

---

## 补充说明（对照源码核对，2026-12-24）

### 1. 与 `contract.py` 逐项核对结果

整体描述与源码一致，下面补充原文省略的实现细节（均为 [contract.py](../backend/packages/harness/deerflow/knowledge/contract.py) 中的实际约束）：

| 类型 | 原文未展开的源码细节 |
| --- | --- |
| `KnowledgeCapabilities` | `operations` 的完整 `Literal` 取值共 12 个：`search`、`sources`、`catalog`、`documents`、`dataset_filter`、`document_filter`、`entries_search`、`entries_dataset_filter`、`entries_document_filter`、`relations_search`、`relations_dataset_filter`、`relations_document_filter`。`operations` 本身没有 `default_factory`，但字段默认值是 `frozenset({"search"})`，因此 `KnowledgeCapabilities()` 即 search-only。 |
| `KnowledgeSource` | `model_config` 为 `frozen=True, extra="ignore", str_strip_whitespace=True`——**多余字段会被静默忽略**，与 `RetrievalCatalogItem`/`RetrievalCatalogPage` 的 `extra="forbid"` 不同。字段约束：`provider` 1–100、`title` 1–500、`excerpt` 1–100000、`dataset_name` ≤500、`url` 为 `HttpUrl`、`page` 为 `>0` 且 `≤ 9007199254740991` 的 strict int。`id` 的具体算法是 `sha256(json.dumps([provider, title, excerpt, dataset_name, str(url) or None, page], ensure_ascii=False).encode("utf-8")).hexdigest()[:32]`。 |
| `RetrievalHit` | `depends_on` 元素类型是 `Annotated[int, Field(strict=True, gt=0)]`（strict int、从 1 开始正数），默认空列表；`score` 使用 `allow_inf_nan=False`。`RetrievalResult.validate_evidence_dependencies` 在 `after` 校验器中同时检查“唯一”和“严格早于当前 hit”。 |
| `RetrievalResult` | 只有 `hits` 一个字段；命中依赖校验是模型级校验器，不是 provider 可选行为。 |
| `RetrievalProvider` | 只有 `capabilities` 属性 + `async def search(self, query: str) -> RetrievalResult` 两个成员。 |
| `KnowledgeRequestContext` | 是 `@dataclass(frozen=True)`，**不是 Pydantic 模型**；`agent_name`/`scope`/`authenticated_user_id` 默认都是 `None`。`scope: dict[str, Any] \| None` 是执行期快照，不是授权凭据。 |
| `RetrievalCatalogItem` | `id` 1–256、`name` 1–500、`selectable` 默认 `False`；`extra="forbid"`；`str_strip_whitespace=True`。 |
| `RetrievalCatalogPage` | `items` 默认空列表且 `max_length=100`；`page` ≥1 strict int；`page_size` 1–100 strict int；`total` ≥0 strict int；`extra="forbid"`。 |
| 可选协议 | 五个协议都**没有** `@runtime_checkable`；`ScopedRetrievalProvider` 要求实现任一 `dataset_filter`/`document_filter` 能力时实现 `search_scoped`。`KnowledgeEntriesProvider` 的 docstring 明确写着 “Optional entry retrieval; filters are advertised independently of search.” |

### 2. 需要修正/精确化的几处表述

1. **“过滤能力独立于 search 声明”的出处**：原文说这是 `ScopedRetrievalProvider` 的注释，实际这句出现在 **`KnowledgeEntriesProvider`** 的 docstring 中（“Optional entry retrieval; filters are advertised independently of search.”）。`ScopedRetrievalProvider` 的 docstring 说的是“filters 需要 `search_scoped`，且约束失败不能降级为无约束搜索”。两者都强调能力与协议解耦，但引用归属应区分。
2. **`KnowledgeSource` 的 `extra` 行为**：原文未提；实际是 `extra="ignore"`，不是 `forbid`。写 provider 时传错字段名会被静默丢弃，调试时要注意。
3. **`operations` 不止表里这些**：除了 `search/catalog/documents/dataset_filter/document_filter`，还有 `sources`、`entries_*`、`relations_*` 共 12 个取值；`knowledge/providers.py` 的 `validate_provider` 和 `validate_scope_capabilities` 会据此做一致性校验。
4. **“类属性在 `isinstance` 时表现不同”**：实际 `runtime_checkable` 用 `hasattr` 语义检查实例；类属性通过实例访问同样能被 `hasattr` 看到，所以带类属性的实现通常 `isinstance` 为 `True`（下文可运行示例已验证）。真正需要注意的是**只检查成员存在，不检查签名**。
5. **“参数化协议不能用于 `isinstance`（除非 Python 3.12+ 特定写法）”**：更准确的说法是：运行时对带类型参数下标的协议做 `isinstance` 通常不被支持；这份代码没有使用泛型协议，也没有用 `isinstance`，因此此处无需展开。

### 3. 可运行验证示例

以下示例使用仓库自带 `backend\.venv` 实际运行通过；先在仓库根目录保存为 `contract_demo.py`，再执行 `backend\.venv\Scripts\python.exe contract_demo.py`。

```python
# 运行：在仓库根目录保存为 contract_demo.py 后执行 backend\.venv\Scripts\python.exe contract_demo.py
from pathlib import Path
import sys, asyncio
from typing import Protocol, runtime_checkable

sys.path.insert(0, str(Path.cwd() / "backend/packages/harness"))

from deerflow.knowledge.contract import (
    KnowledgeCapabilities, KnowledgeSource, RetrievalHit, RetrievalResult,
    RetrievalProvider, RetrievalCatalogItem, RetrievalCatalogPage,
    KnowledgeRequestContext,
)
from pydantic import ValidationError

# 1) 能力声明：默认只有 search；显式声明后 supports 才为 True
caps = KnowledgeCapabilities(operations=frozenset({"search", "sources"}))
print("supports search:", caps.supports("search"), "catalog:", caps.supports("catalog"))

# 2) 来源 ID 只由可见证据派生，同证据得到同一 ID
src = KnowledgeSource(provider="demo", title="Policy A", excerpt="光伏补贴按季度结算")
print("source id:", src.id, len(src.id))

# 3) URL 凭据被拒绝
try:
    KnowledgeSource(provider="demo", title="bad", excerpt="x", url="https://user:pass@example.com/a")
except ValidationError as e:
    print("credential rejected:", e.errors()[0]["msg"])

# 4) depends_on 只能指向更早的 hit
try:
    RetrievalResult(hits=[
        RetrievalHit(content="later", depends_on=[2]),
        RetrievalHit(content="earlier"),
    ])
except ValidationError as e:
    print("dependency rejected:", e.errors()[0]["msg"])

# 5) 不显式继承 Protocol 也满足结构契约（静态类型检查器视角）
class DemoProvider:
    capabilities = caps
    async def search(self, query: str) -> RetrievalResult:
        return RetrievalResult(hits=[RetrievalHit(content=f"hit: {query}", source=src)])

async def main():
    p = DemoProvider()
    result = await p.search("光伏")
    print("hits:", len(result.hits), "content:", result.hits[0].content)
    print("ctx:", KnowledgeRequestContext(user_id="u1", agent_name="lead_agent", scope={"mode": "all"}))

asyncio.run(main())

# 6) 未加 @runtime_checkable 的协议不能 isinstance
class Greeter(Protocol):
    def greet(self, name: str) -> str: ...

class Person:
    def greet(self, name: str) -> str:
        return f"hi {name}"

print("structural call:", Person().greet("world"))
try:
    isinstance(Person(), RetrievalProvider)
except TypeError as e:
    print("non-runtime Protocol isinstance:", e)

# 7) runtime_checkable 只看成员存在性，不检查签名；类属性也能通过 hasattr 检查
@runtime_checkable
class RuntimeGreeter(Protocol):
    name: str
    def greet(self, name: str) -> str: ...

class NamedPerson:
    name = "p"
    def greet(self, name: str) -> str:
        return f"hi {name}"

print("runtime_checkable class attr:", isinstance(NamedPerson(), RuntimeGreeter))

# 8) 目录分页模型
page = RetrievalCatalogPage(
    items=[RetrievalCatalogItem(id="ds1", name="政策库", selectable=True)],
    page=1, page_size=10, total=1,
)
print("catalog page:", page.model_dump())
```

实际输出（后端 venv 实测）：

```text
supports search: True catalog: False
source id: 75b9602de3088402b1b947f7d6b40618 32
credential rejected: Value error, source URL must not contain credentials
dependency rejected: Value error, Hit 1 dependencies must be unique positions of earlier hits
hits: 1 content: hit: 光伏
ctx: KnowledgeRequestContext(user_id='u1', agent_name='lead_agent', scope={'mode': 'all'}, authenticated_user_id=None)
structural call: hi world
non-runtime Protocol isinstance: Instance and class checks can only be used with @runtime_checkable protocols
runtime_checkable class attr: True
catalog page: {'items': [{'id': 'ds1', 'name': '政策库', 'selectable': True}], 'page': 1, 'page_size': 10, 'total': 1}
```

### 4. 与 DeerFlow 调用链的关系

- `contract.py` 只是“数据形状 + 静态接口”；真正让 provider 生效的是 [providers.py](../backend/packages/harness/deerflow/knowledge/providers.py) 中基于 `LoadedExtensions.knowledge_providers` 的注册解析、`validate_provider` 校验，以及 [tools.py](../backend/packages/harness/deerflow/knowledge/tools.py) 里 `knowledge_search_tool` 的运行时调度。
- 读 `contract.py` 之后建议紧接读 `providers.py` → `tools.py` → `sources.py`，就能把“契约如何被消费、证据如何变成 citation”串起来。
- 写 provider 时记得：`capabilities` 声明必须与实际实现一致（否则 `validate_provider`/`validate_scope_capabilities` 会拦截）；带 scope/filter 的检索不要失败后退化成全库搜索；`KnowledgeSource.excerpt` 必须与命中内容一致，否则引用证据校验会失败。

### 5. Pydantic `BaseModel` 与 `Field` 速览

原文大量使用了 Pydantic，但没有解释 `BaseModel` 和 `Field`，这里补齐。先记住一个类比：

> `dataclass` 像“带字段名的数据容器”，`BaseModel` 像“带校验规则和序列化能力的数据容器”；`Field` 是字段声明上的“约束标签”。

#### 5.1 `BaseModel` 是什么

`pydantic.BaseModel` 是 Pydantic v2 的模型基类。继承它之后，普通类就获得以下能力：

1. **构造即校验**：`KnowledgeSource(provider="demo", title="t", excerpt="x")` 时，Pydantic 自动检查必填字段、类型、长度、范围、嵌套模型等；不合法直接抛 `ValidationError`。
2. **类型解析**：声明 `url: HttpUrl | None` 时，字符串 URL 会被解析成 `HttpUrl` 对象；`int`/`float` 等也会按规则转换（除非 `strict=True`）。
3. **序列化**：`model_dump()` 输出 Python dict，`model_dump_json()` 输出 JSON；`@computed_field` 的字段（如 `KnowledgeSource.id`）也会被包含。
4. **从 dict 还原**：`Model.model_validate(data)` 可把外部 JSON/dict 校验并还原成模型。
5. **嵌套校验**：`RetrievalResult.hits` 中的每个 dict 会自动交给 `RetrievalHit` 校验。
6. **模型级配置**：通过 `model_config = ConfigDict(...)` 控制行为，常见选项：
   - `frozen=True`：实例不可变，赋值会抛 `ValidationError`（`KnowledgeCapabilities`、`KnowledgeSource` 使用）；
   - `extra="ignore"`：忽略未声明字段（`KnowledgeSource` 使用）；
   - `extra="forbid"`：出现未声明字段直接报错（`RetrievalCatalogItem`/`RetrievalCatalogPage` 使用）；
   - `str_strip_whitespace=True`：字符串自动去掉首尾空白。
7. **钩子方法**：
   - `@field_validator("url")`：对单个字段做自定义校验（`KnowledgeSource.reject_credentials`）；
   - `@model_validator(mode="after")`：所有字段校验完之后做整模型校验，必须返回 `self`（`RetrievalResult.validate_evidence_dependencies`）；
   - `@computed_field @property`：定义只读计算字段，不参与输入校验，但会被序列化输出（`KnowledgeSource.id`）。

**为什么 `KnowledgeRequestContext` 不用 `BaseModel`？** 它是内部冻结 `dataclass`，不跨插件边界序列化，也不需要 Pydantic 的类型转换/校验；而 `KnowledgeSource`、`RetrievalHit` 等要跨 provider 边界传递、可能来自外部适配器，所以用 `BaseModel` 在边界上做强校验。

#### 5.2 `Field` 是什么

`Field(...)` 用于声明字段的默认值和约束，写在类型注解右侧，或放进 `Annotated[...]`。它本身返回 `FieldInfo`，告诉 Pydantic“这个字段要满足什么规则”。

`contract.py` 里用到的常见参数：

| 参数 | 作用 | 例子 |
| --- | --- | --- |
| 不传 default | 字段必填 | `provider: str = Field(min_length=1, max_length=100)` |
| `default` / `default_factory` | 默认值 / 可变对象默认工厂 | `depends_on: ... = Field(default_factory=list, ...)` |
| `min_length` / `max_length` | 字符串/列表长度限制 | `excerpt: str = Field(min_length=1, max_length=100_000)` |
| `gt` / `ge` / `lt` / `le` | 数值大小限制 | `page: int \| None = Field(default=None, gt=0, le=9_007_199_254_740_991, strict=True)` |
| `strict` | 禁止隐式类型转换 | `Annotated[int, Field(strict=True, gt=0)]`；`"2"` 不能当 `2` |
| `allow_inf_nan` | 是否允许 NaN/Inf | `score: float \| None = Field(default=None, allow_inf_nan=False)` |
| `exclude_if` | 满足条件时序列化省略该字段 | `depends_on` 为空列表时不输出 |
| `description` / `alias` 等 | 文档、别名、序列化控制 | 本文件未使用，但面试可能被问到 |

两种写法等价：

```python
page: int | None = Field(default=None, gt=0, strict=True)
page: Annotated[int | None, Field(gt=0, strict=True)] = None
```

`Field` 与 `field_validator` 的分工：

- **`Field`**：声明式、单字段、内置规则（长度/范围/strict），无需写函数；
- **`field_validator`**：需要自定义逻辑时使用，例如检查 URL 里是否带 `username/password`；
- **`model_validator`**：校验依赖其他字段或跨字段关系时使用，例如 `depends_on` 必须全部小于当前 hit 的 1-based 位置。

#### 5.3 `contract.py` 里的 Pydantic 用法对照

| 代码位置 | Pydantic 特性 | 作用 |
| --- | --- | --- |
| `KnowledgeCapabilities` | `BaseModel` + `ConfigDict(frozen=True)` | 能力声明不可变 |
| `KnowledgeSource` 字段 | `Field(min_length=..., max_length=...)` | 限制长度、保证必填 |
| `KnowledgeSource.url` | `HttpUrl \| None` + `@field_validator` | URL 合法性 + 禁止凭据 |
| `KnowledgeSource.id` | `@computed_field @property` | 由可见证据计算稳定 ID，参与序列化 |
| `KnowledgeSource.model_config` | `frozen=True, extra="ignore", str_strip_whitespace=True` | 冻结、忽略未知字段、去空白 |
| `RetrievalHit.depends_on` | `Annotated[int, Field(strict=True, gt=0)]` | 严格正整数；默认空列表；空列表不序列化 |
| `RetrievalResult` | `@model_validator(mode="after")` | 校验依赖唯一且指向更早 hit |
| `RetrievalCatalogItem` | `ConfigDict(extra="forbid")` | 禁止额外字段 |
| `RetrievalCatalogPage` | `Field(max_length=100)` + `strict=True` | 分页字段约束；`page`/`page_size`/`total` 严格整数 |

#### 5.4 可运行示例（`BaseModel` + `Field` + validator + computed field）

以下示例使用仓库自带 `backend\.venv` 实际运行通过；在仓库根目录保存为 `pydantic_demo.py` 后执行 `backend\.venv\Scripts\python.exe pydantic_demo.py`。

```python
# 运行：在仓库根目录保存为 pydantic_demo.py 后执行 backend\.venv\Scripts\python.exe pydantic_demo.py
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, ValidationError, computed_field, field_validator, model_validator

class DemoItem(BaseModel):
    # 模型级配置：冻结、忽略多余字段、去除字符串首尾空格
    model_config = ConfigDict(frozen=True, extra="ignore", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=10)
    count: Annotated[int, Field(strict=True, gt=0)] = 1
    tag: str = "default"

    @field_validator("name")
    @classmethod
    def reject_bad(cls, value: str) -> str:
        if "bad" in value:
            raise ValueError("name must not contain 'bad'")
        return value

    @computed_field
    @property
    def slug(self) -> str:
        return self.name.lower()

# 1) 构造即校验 + 去空白 + extra="ignore" 静默丢弃 unknown
item = DemoItem(name="  Policy  ", count=2, unknown="ignored")
print("item:", item)
print("dump:", item.model_dump())

# 2) frozen=True：赋值报错
try:
    item.name = "x"
except ValidationError as e:
    print("frozen rejected:", e.errors()[0]["msg"])

# 3) Field 约束：min_length
try:
    DemoItem(name="", count=1)
except ValidationError as e:
    print("min_length rejected:", e.errors()[0]["msg"])

# 4) strict=True：字符串 "2" 不会被转成 int
try:
    DemoItem(name="ok", count="2")
except ValidationError as e:
    print("strict rejected:", e.errors()[0]["msg"])

# 5) field_validator 自定义校验
try:
    DemoItem(name="bad-name")
except ValidationError as e:
    print("field_validator rejected:", e.errors()[0]["msg"])

# 6) extra="forbid"：未知字段直接报错
class StrictItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str

try:
    StrictItem(name="ok", unknown=1)
except ValidationError as e:
    print("extra forbid rejected:", e.errors()[0]["msg"])

# 7) model_validator(mode="after")：跨字段校验
class Pair(BaseModel):
    first: int
    second: int

    @model_validator(mode="after")
    def check_order(self) -> "Pair":
        if self.second <= self.first:
            raise ValueError("second must be greater than first")
        return self

print("pair ok:", Pair(first=1, second=2))
try:
    Pair(first=2, second=1)
except ValidationError as e:
    print("model_validator rejected:", e.errors()[0]["msg"])
```

实际输出（后端 venv 实测）：

```text
item: name='Policy' count=2 tag='default' slug='policy'
dump: {'name': 'Policy', 'count': 2, 'tag': 'default', 'slug': 'policy'}
frozen rejected: Instance is frozen
min_length rejected: String should have at least 1 character
strict rejected: Input should be a valid integer
field_validator rejected: Value error, name must not contain 'bad'
extra forbid rejected: Extra inputs are not permitted
pair ok: first=1 second=2
model_validator rejected: Value error, second must be greater than first
```

#### 5.5 常见坑

1. **`@field_validator` 漏写 `@classmethod`**：Pydantic v2 要求写成类方法，否则会报错/告警。
2. **`@model_validator(mode="after")` 忘记 `return self`**：会导致返回值变成 `None` 或校验异常。
3. **以为 `extra="ignore"` 会报错**：它只是静默丢弃字段；要严格校验必须写 `extra="forbid"`。`KnowledgeSource` 是 `ignore`，Catalog 模型是 `forbid`，行为不同。
4. **`Field(...)` 不传默认值就是必填**：不要误以为不写 `default` 就是可选；可选要写 `default=None` 或 `| None` 并给默认值（若允许缺省）。
5. **`computed_field` 不能作为输入传参校验**：它是输出字段；想约束输入要用普通字段 + validator。
6. **`strict=True` 与普通 `int` 的差别**：默认 Pydantic 会尽可能做类型转换（如 `"2"`→`2`），`strict=True` 要求传入类型严格匹配；`contract.py` 对 `depends_on`、`page`、`page_size` 等使用 strict，避免外部脏数据被悄悄转换。
