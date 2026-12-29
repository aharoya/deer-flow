# 030 - 跨语言契约测试入门：以 `contracts/` 目录为例，详解 JSON Schema 与词表夹具两种契约

> 整理日期：2026-12-29。面向**完全没接触过跨语言契约测试**的读者：先讲为什么需要它，再拆解 `contracts/` 目录里两种不同类型的文件（JSON Schema vs 词表/夹具），最后给一个可运行的 Python + Node 双端 demo。
> 相关笔记：025 §2.4.1（`contracts/` 目录在 025 中的简要说明）、026/027（扩展契约）、029（扩展与插件辨析）。

---

## 一、先讲一个具体问题：同一条规则，两份代码

DeerFlow 的后端是 Python，前端是 TypeScript，两边是**独立编译、独立运行的代码库**。但很多规则必须两边完全一致，比如 `/skill` 命令：

- 后端 `deerflow/skills/slash.py` 用正则 `^/([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s+|$)` 判断文本是否在调用 skill，并且保留 `agent`、`help`、`memory`、`new`、`status` 等系统命令名（`RESERVED_SLASH_SKILL_NAMES`）；
- 前端 `frontend/src/core/skills/slash.ts` 要做**完全一样**的判断，才能决定是否把这段文字渲染成“技能激活卡片”。

如果两边不一致会怎样：前端显示“已激活技能 X”，后端却当成普通文本；或者反过来。更糟的是——**如果没有任何自动检查，这种不一致不会报错，只会在未来某天变成用户看到的 bug**。

人类靠记忆同步两份代码是不可靠的：改了后端正则忘了改前端、改了保留词列表忘了同步，都不会有任何编译错误。

## 二、核心思路：把“规则”抽成一份两边都能读的文件当锚点

`contracts/slash_skill_contract.json` 全部内容就是：

```json
{
  "version": 1,
  "description": "Cross-language contract fixture for the leading /skill activation gate. ...",
  "reserved_slash_skill_names": ["agent", "bootstrap", "context", "goal", "help", "memory", "model", "models", "new", "status"],
  "skill_name_pattern": "^/([a-z0-9]+(?:-[a-z0-9]+)*)(?:\\s+|$)"
}
```

然后**两边各写一个测试去和这个 JSON 对比**：

- 后端 `backend/tests/test_slash_skill_contract.py`：
  ```python
  assert set(RESERVED_SLASH_SKILL_NAMES) == set(contract["reserved_slash_skill_names"])
  assert _SLASH_SKILL_RE.pattern == contract["skill_name_pattern"]
  ```
- 前端 `frontend/tests/unit/core/skills/slash-contract.test.ts`：读取同一个 JSON，断言 TS 里的集合和正则与它一致。

于是形成一个**三角关系**：

```
         contracts/slash_skill_contract.json
            ▲                              ▲
            │ 后端契约测试断言相等            │ 前端契约测试断言相等
            │                              │
  backend/.../slash.py          frontend/src/core/skills/slash.ts
   (Python 常量/正则)              (TypeScript 常量/正则)
```

- 改了后端但没改 JSON → 后端测试挂；
- 改了 JSON 但没改前端 → 前端测试挂；
- 改了前端但没改 JSON → 前端测试挂；
- 只改 JSON 不改任何一端 → 两端都挂。

Python 和 JS 运行在完全不同的进程里（一个服务器进程，一个浏览器/Node 进程），**没法共享内存里的同一个变量或函数**；把规则写成两边都能解析的纯数据文件（JSON），再各自测试“我的实现 == 这份数据”，就能把“必须一致”从口头约定变成 **CI 能自动捕获的硬约束**。这就是“跨语言契约测试”：契约是双方共同遵守的共享锚点，测试是锚定代码的绳子。

## 三、`contracts/` 目录里两类完全不同的文件

都叫 contract，但性质不同，先要看是不是 JSON Schema。

### 类型 A：JSON Schema —— 校验“数据长什么样”

代表：`contracts/knowledge_sources.v1.json`、`contracts/skill_review/*.schema.json`。

**JSON Schema 是什么？** 它是一个**独立于编程语言的国际标准**（DeerFlow 用 `https://json-schema.org/draft/2020-12/schema`，简称 Draft 2020-12），用 JSON 本身描述“一份合法 JSON 数据该长什么样”：哪些字段必填、字段什么类型、字符串长度/正则、数组最多几项……Python 有 `jsonschema` 库（`Draft202012Validator`），JS/TS 也有对应库，都可以“喂一份数据进去，自动说是否合法”，不需要手写 if/else 校验。类似 XML 的 XSD，或者 OpenAPI 里描述数据结构的那部分。

以 `contracts/knowledge_sources.v1.json`（简化）为例：

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Shared retrieval source envelope v1",
  "type": "object",
  "required": ["knowledge_sources_version", "knowledge_sources"],
  "properties": {
    "knowledge_sources_version": { "const": 1, "type": "integer" },
    "knowledge_sources": {
      "type": "array",
      "maxItems": 100,
      "items": { "$ref": "#/$defs/source" }
    }
  },
  "$defs": {
    "source": {
      "type": "object",
      "required": ["id", "provider", "title", "excerpt"],
      "properties": {
        "id": { "type": "string", "pattern": "^[a-f0-9]{32}$" },
        "provider": { "type": "string", "minLength": 1, "maxLength": 100 },
        "title": { "type": "string", "minLength": 1, "maxLength": 500 },
        "excerpt": { "type": "string", "minLength": 1, "maxLength": 100000 },
        "dataset_name": { "type": "string", "maxLength": 500 },
        "url": { "type": "string", "format": "uri", "pattern": "^https?://" },
        "page": { "type": "integer", "minimum": 1, "maximum": 9007199254740991 }
      }
    }
  }
}
```

#### 3.1 JSON Schema 常用关键字逐个解释

| 关键字 | 含义 | 本例中 |
| --- | --- | --- |
| `$schema` | 声明本文件按哪个 JSON Schema 标准版本解释 | `.../draft/2020-12/schema` |
| `$id` | 这份 schema 的全局唯一 URI（`skill_review/*.schema.json` 有） | 用于引用/识别 |
| `title` / `description` | 给人和工具看的说明 | 不参与校验逻辑 |
| `type` | 节点类型：`object` / `array` / `string` / `integer` / `boolean` / `null` | `object` 表示数据必须是一个 JSON 对象 |
| `required` | 对象里必须出现的字段名数组 | 必须有 `knowledge_sources_version` 和 `knowledge_sources` |
| `properties` | 各字段的 schema；未列出的字段默认**允许**（除非 `additionalProperties: false`） | `knowledge_sources` 的规则等 |
| `const` | 值必须**精确等于**某个常量 | `knowledge_sources_version` 必须恰好是 `1` |
| `minLength` / `maxLength` | 字符串长度上下限（按字符计） | `provider` 长度 1~100 |
| `pattern` | 字符串必须匹配的**正则表达式**（ECMA-262 语义的一个子集） | `id` 必须是 32 位小写 hex |
| `format` | 语义格式提示（如 `uri`、`date`），需配合 `FormatChecker` 才严格生效 | `url` 是 URI |
| `minimum` / `maximum` | 数字上下限 | `page` 至少 1 |
| `maxItems` | 数组最多几项 | `knowledge_sources` 最多 100 条 |
| `items` | 数组里每个元素的 schema | 每个元素走 `$ref` 指向 `source` 定义 |
| `$defs` + `$ref` | 把可复用的子 schema 起名放进 `$defs`，用 `{"$ref": "#/$defs/source"}` 引用（避免重复写） | `source` 定义 |
| `additionalProperties` | 是否允许 schema 没列出的额外字段；`false` 表示“只准这些字段” | `skill_review/waiver_manifest`、demo 的 item 用了 `false` |
| `anyOf` / `oneOf` / `enum` | 满足其中任一子 schema / 只能匹配枚举值 | `skill_review` schema 里有 `enum` |
| 内嵌 `content_schema` 等 | **不是**标准关键字，只是本仓库自定义字段；其值本身又是一份可交给校验器的小 schema | `run_event_stream_contract.json` 的 `events[].content_schema` |

#### 3.2 校验器怎么用（Python `jsonschema`）

```python
from jsonschema import Draft202012Validator

schema = json.loads(Path("contracts/knowledge_sources.v1.json").read_text())
Draft202012Validator.check_schema(schema)          # 先检查“schema 本身写得合不合法”
validator = Draft202012Validator(schema)
validator.validate(artifact)                       # 校验一份数据；不合法抛 ValidationError
# 想一次收集所有错误：
errors = list(Draft202012Validator(schema).iter_errors(artifact))
```

DeerFlow 里的实际用法（`backend/tests/test_knowledge_contract.py`）：

1. 读取 `contracts/knowledge_sources.v1.json`，先 `Draft202012Validator.check_schema`；
2. 断言 Python `KnowledgeSource` Pydantic 模型序列化出的 schema 里的长度/正则/最大值与 JSON Schema 中的一致（**防止 Pydantic 模型和共享 schema 漂移**）；
3. 断言 `ARTIFACT_VERSION == schema["properties"]["knowledge_sources_version"]["const"]`；
4. 用真实的 `format_result(...)` 生成 artifact，再用 `Draft202012Validator(schema).validate(artifact)` 验证**真实输出**符合 schema。

前端 `frontend/tests/unit/core/citations/knowledge-sources.test.ts` 也会读取同一份 `knowledge_sources.v1.json`，把前端的 `id` 正则、字段长度上限等逐项与 schema 对照——这样“后端产出的 artifact 形状”与“前端解析 artifact 的形状”被同一份 schema 钉死。

`run_event_stream_contract.json` 则是**“元契约 + 内嵌 schema”的混合体**：`record_schema` 是整个事件记录的 schema；`events[]` 里每个事件又有 `content_schema`、`metadata_schema`。`test_run_event_stream_contract.py` 会用 `Draft202012Validator` 校验真实产生的事件内容，并对照 `compatibility` 里的规则（未知事件/字段消费者必须忽略、哪些算加法/破坏性变更）。

`contracts/skill_review/*.schema.json` 同样是标准 schema（带 `$id`），描述 Skill 审核流水线的输入输出产物：package snapshot、review facts、review report、waiver manifest；`test_skill_review_core.py` / `test_skill_review_waivers.py` 用 `Draft202012Validator` 校验生成的报告/清单。

### 类型 B：契约夹具 / 词表 —— 共享“双方都要认识的常量/规则清单”

代表：`slash_skill_contract.json`、`subagent_status_contract.json`、`thread_goal_contract.json`、`thread_origin_contract.json`、`scheduled_goal_notes_contract.json`、`scheduled_task_errors_contract.json`、`ui_locales.v1.json`。

它们**不是 JSON Schema**：没有 `$schema` 字段，不能用 schema 校验器去校验别的数据；本质是普通 JSON 数据字典——把一组跨语言必须保持一致的常量、枚举、正则、错误码、字段名列表写下来，让前后端测试分别读取并断言自己实现与它一致。

| 文件 | 里面装的是什么（字段作用的通俗解释） | 前后端怎么用 |
| --- | --- | --- |
| `slash_skill_contract.json` | `version`（契约版本）、`description`（为什么存在）、`reserved_slash_skill_names`（保留控制命令名单）、`skill_name_pattern`（技能名正则） | 后端 `slash.py` 的集合/正则 == 文件；前端 `slash.ts` 的集合/正则 == 文件（正则用 `new RegExp(pattern).source` 归一化，避免 JS 把 `/` 转义成 `\/` 导致误判） |
| `subagent_status_contract.json` | `valid_status_values`（子代理状态枚举）、`valid_stop_reason_values`（提前结束原因枚举） | 后端子代理状态常量与前端 `subtask-result.ts` 各写测试对照同一份枚举 |
| `thread_goal_contract.json` | `stand_down_reason_codes`、`check_failure_codes`（停止/检查失败原因码）、`goal_outcome`（channel 名与字段顺序）、`history_head_keys`（历史首部投影字段）、`host_reason_texts`（宿主写入的固定英文 reason） | 后端 `worker.py` / `goal_status.py` 产出的 reason 必须在这个集合里；前端根据同一份文件翻译，不显示原始 code |
| `thread_origin_contract.json` | `key`（`deerflow_origin`）与 `kinds`（schedule / extension / im_channel / github / … 来源枚举） | 后端 `runtime/run_origin.py` 打标、前端 `core/threads/origin.ts` 识别来源图标；双方测试都对照这个文件 |
| `scheduled_goal_notes_contract.json` | `version`、`unmet_reason_codes`、`check_failure_codes`、`host_run_errors`（宿主写入的固定错误字符串）、`auto_pause_last_error`、`agent_stop_last_error_prefix`、`lifecycle_events`/`lifecycle_reasons`、`scheduled_origin_key` 等 | 后端 `host_notes.py` 产出的字符串被前端 `core/scheduled-tasks/*` 翻译成可读文案/IM notice；前端测试读取同文件保证能识别所有 code |
| `scheduled_task_errors_contract.json` | `ui_codes`（前端可翻译的 `detail.code` 列表）、`agent_only_codes`（只暴露给模型的错误码） | 后端 `scheduled_task_errors.py` 与前端 `core/scheduled-tasks/errors.ts` 测试共用 |
| `ui_locales.v1.json` | `languages`：语言码 → 显示名（`en-US` / `zh-CN`） | 前端 `locale-contract.test.ts` 与后端配置校验用同一清单 |

这些文件的**通用约定**（仓库内的惯例，不是某个外部标准）：

- 顶层通常有 `version`（语义变化/新增字段时递增）和 `description`（说明为什么存在、谁消费）；
- 内容是可被测试直接读取的**纯数据**：字符串、数字、数组、映射、正则字符串；不放代码；
- 测试写法固定：读取文件 → 取出字段 → 断言本语言的常量/正则/枚举与它一致（前端正则比较时注意 JS 转义差异，用 `new RegExp(pattern).source` 比对）；
- 除了“常量对比测试”，通常还加行为测试：例如 `parseLeadingSkill("/data-analysis help") == "data-analysis"`、`parseLeadingSkill("/help me") is None`；
- 变更时必须三处同步：**契约 JSON + 后端实现/测试 + 前端实现/测试**。

> 为什么 `run_event_stream_contract.json` 归到这一类但其内部又嵌了 schema？因为它整体是“元契约文档 + 事件目录 + 部分内嵌 schema”的混合体：顶层的 `compatibility`、`legacy_event_aliases`、`categories`、`events`（事件目录）、`sequence` 是给人和测试读的规则/夹具，而 `record_schema`、每个事件的 `content_schema` / `metadata_schema` 则是可以真正交给 `Draft202012Validator` 校验的 schema 片段。

## 四、为什么不用别的方案？

| 方案 | 为什么没选它 |
| --- | --- |
| 直接在 Python 和 TS 里各写一份常量，靠人同步 | 没有任何自动检查，必然漂移 |
| Python 代码被 TS 直接 import / 共享一个模块 | 两种语言运行在不同进程/不同运行时（服务器 Python 进程 vs 浏览器 JS / Node），没法共享内存里的同一个变量或函数 |
| 用 Protobuf / OpenAPI / 代码生成器生成两端类型 | 可行，但需要引入生成链路、维护生成产物；DeerFlow 的跨端契约大多是少量常量/枚举/正则和小 schema，用 JSON 文件 + 测试断言最简单、可读性也最好；对外正式 API schema（如 OpenAPI/JSON Contract）和这些内部跨端夹具是不同层次的工具 |
| 全用 JSON Schema | 枚举/保留词/正则/错误码/字段名顺序等属于“词表”，直接存 JSON 数组/字符串最直观；硬套 JSON Schema 反而要绕一圈（schema 是描述数据形状的，不是存常量的）；所以两类并存 |

## 五、可运行 demo：Python + Node 双端同一个契约

位于 `learning-notes/demos/cross-language-contract-demo/`：

```
cross-language-contract-demo/
├── contracts/
│   ├── slash_skill_contract.json          # 类型 B：词表/夹具
│   └── artifact_envelope.v1.schema.json   # 类型 A：JSON Schema（Draft 2020-12）
├── backend/
│   ├── slash.py                           # Python 侧常量/正则/解析函数
│   ├── artifact.py                        # Python 侧构造 envelope 数据
│   └── test_contracts.py                  # Python 契约测试（jsonschema 校验 + 夹具对照）
└── js/
    ├── slash.mjs                          # Node/JS 侧常量/正则/解析函数
    └── slash_contract.test.mjs            # Node 契约测试（读取同一份夹具）
```

### 5.1 运行方式

```powershell
cd learning-notes/demos/cross-language-contract-demo
python -m unittest discover -s backend -p "test_*.py" -v
node --test js/slash_contract.test.mjs
```

`backend/test_contracts.py` 实测 6 个用例通过；`node --test js/slash_contract.test.mjs` 实测 3 个用例通过。

### 5.2 类型 B 示例做了什么

1. `contracts/slash_skill_contract.json` 存保留命令列表和正则；
2. Python `backend/slash.py` 写 `RESERVED_SLASH_SKILL_NAMES` + `SLASH_SKILL_RE`；`backend/test_contracts.py` 读取 JSON 断言两者相等，并测 `parse_leading_skill("/data-analysis 帮我分析") == "data-analysis"`、`parse_leading_skill("/help me") is None`；
3. JS `js/slash.mjs` 写同样的集合和正则；`js/slash_contract.test.mjs` 读取同一份 JSON 断言相等（用 `new RegExp(contract.skill_name_pattern).source` 比对，避免 JS 正则的 `\/` 转义差异），并测同样行为；
4. 故意只改一边（例如只改 Python 的保留列表或正则），对应语言的测试会立即失败——CI 就阻止了双端漂移。

### 5.3 类型 A 示例做了什么

1. `contracts/artifact_envelope.v1.schema.json` 用 JSON Schema 描述 envelope：`schema_version` 必须是 1、`title` 长度 1~50、`items` 最多 3 项且每项 `id` 匹配 `^[a-z0-9]{4}$`、`text` 长度 1~20、不允许额外字段；
2. Python `backend/artifact.py` 构造真实输出数据；`backend/test_contracts.py` 先 `Draft202012Validator.check_schema(schema)` 校验 schema 本身合法，再用 `Draft202012Validator(schema).validate(...)` 校验合法输出通过、非法输出（空 title、大写 id、超长 text、多余字段、超过 3 项）全部失败；
3. 同时测试代码常量 `SCHEMA_VERSION == schema["properties"]["schema_version"]["const"]`，避免“代码写 2、schema 还写 1”这种漂移；
4. 由于 JSON Schema 是标准格式，前端如果也要做同样校验，可以直接用 JS 的 JSON Schema 库读取同一份文件，不需要重写规则。

## 六、怎么在 DeerFlow 里新增/修改一个跨语言契约

1. **判断类型**：
   - 要校验“一份数据/接口输出的形状” → 建 JSON Schema（`$schema: draft/2020-12`，按需 `$defs`/`$ref`）；
   - 要共享常量、枚举、错误码、保留名、正则、字段名列表 → 建词表夹具 JSON（含 `version` + `description`）。
2. **放置位置**：统一放在仓库根 `contracts/`；命名带版本/用途（如 `xxx.v1.json`、`xxx.schema.json`、`xxx_contract.json`）。
3. **写两端测试**：
   - 后端测试（`backend/tests/test_*_contract.py`）：读取文件，用 `Draft202012Validator` 或直接断言常量/行为；
   - 前端测试（`frontend/tests/unit/.../*contract*.test.ts`）：读取同一个文件，用 `node:fs`/`readFileSync` + 断言；
   - 对 schema，尽量同时校验**真实函数产生的输出**，并断言代码里的版本/上下限常量与 schema 一致。
4. **CI 行为**：`scripts/ci_changed_scopes.py` 把 `contracts/` 同时映射到 backend 和 frontend scope——只要动了 `contracts/`，两套 CI 都会跑契约测试兜底。改契约时务必三处同步：契约 JSON、后端代码/测试、前端代码/测试。
5. **不要**：把密钥/业务敏感数据放进契约；不要只改一端；不要用 JSON Schema 去硬编码纯枚举列表（可用 `enum` 描述数据字段取值，但“常量对照”仍用夹具更直接）；注意 Python 正则与 JS 正则语义差异（如 `\/`、仅 Python/JS 各自专属语法）。

## 七、一句话总结

- **跨语言契约测试**：把两端必须一致的规则抽成 `contracts/` 下的 JSON 文件，Python 和 TypeScript 各自写测试断言“我的实现/输出 == 这份文件”，从而把“需要人工同步”变成“CI 自动拦截漂移”。
- **类型 A（JSON Schema）**：标准格式，描述**数据形状**（必填字段/类型/长度/正则/数组上限…），可被各语言校验器直接消费，如 `knowledge_sources.v1.json`、`skill_review/*.schema.json`。
- **类型 B（词表/夹具）**：不是 schema，是双方共同认可的**常量/规则清单**（枚举、保留字、错误码、字段名），如 `slash_skill_contract.json`、`thread_goal_contract.json`；测试直接读取字段做相等断言。
