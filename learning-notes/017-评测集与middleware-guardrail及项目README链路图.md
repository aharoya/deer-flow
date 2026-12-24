# 017 - 评测集、Middleware/Guardrail 与项目 README/面试链路图

> 对应两周计划第 11–14 天：**评测集 + 简单 middleware/guardrail + 整理项目 README**。产出：15–20 条评测样例与评分标准、可启用的只读 Guardrail 配置、一个最小审计 middleware 示例、项目 README 模板和面试用的链路图/讲解稿。

---

## 全文总结（面试/复习速览）

### 1. 这几天的目标不是“再学一个库”

前面已经做出：业务工具（014）+ 百炼检索 provider（016）+ 政策问答 Skill。现在做的是**把 demo 变成可验证、可上线、可讲清楚的项目**：

1. **评测集**：证明“检索是否命中、引用是否正确、无依据是否不乱答、失败是否不编造”；
2. **Guardrail / Middleware**：把“只读业务助手”的能力边界写进代码/配置，而不是只靠 prompt；
3. **项目 README / 链路图**：让别人（面试官/同事）能快速理解架构、运行方式、指标和取舍。

### 2. 评测指标（记住这 6 个）

| 指标 | 含义 | 目标（政策问答 vertical slice） |
| --- | --- | --- |
| 工具选择准确率 | 该调 `knowledge_search`/`policy_fetch_recent`/`pv_stats_query` 时是否选对 | ≥90% |
| 检索命中率 | 标准答案需要的关键政策/数据是否出现在上下文 | ≥80% |
| 引用正确率 | 回答中的 citation 是否真实存在于 artifact，标题/摘录/链接对得上 | 100% |
| 无依据拒答率 | 知识库未覆盖时是否正确说明未覆盖、不编造 | ≥95% |
| 数值一致性 | 经营问数回答的数字是否与工具返回完全一致 | 100% |
| 失败可观测性 | 上游失败/超时/429 时是否明确失败而不是给假数据 | 100% |

### 3. 安全边界：四个概念不要混

| 机制 | 解决什么 | 配置/代码 |
| --- | --- | --- |
| 输入净化 `InputSanitizationMiddleware` | 用户/外部文本中的 prompt 注入/伪造框架标记 | 默认启用，最外层 `wrap_model_call` |
| 工具授权 `authorization` / `@require_permission` | 谁能用哪些路由/工具（用户/角色/资源） | 主机授权层；插件工具也走 `apply_tool_authorization` |
| **Guardrail** | **每次工具调用前**根据策略 allow/deny（只读策略、禁 bash 等） | `guardrails.enabled` + `guardrails.provider`（内置 `AllowlistProvider` 或自定义） |
| HITL `hitl_approval` | 执行前请求人工审批（Ask/Auto/Full） | `hitl_approval`，默认关闭 |

### 4. 只读业务助手的推荐护栏

- `guardrails.enabled: true` + `AllowlistProvider`，只允许只读工具（`knowledge_search`、政策工具、经营问数工具、`describe_skill`/`read_file` 等按需）；
- 禁止 `bash`、`write_file`、`str_replace`（除非确实需要）；
- 注意插件工具名是 `ext_...` 命名空间/hash 形式，allowlist 要写实际工具名，或使用自定义 provider 按前缀/来源判断；
- 自定义 provider 实现 `evaluate`/`aevaluate`，返回 `GuardrailDecision(allow=..., reasons=[GuardrailReason(...)])`；provider 异常且 `fail_closed=true` 时拒绝调用；
- `ToolApprovalMiddleware` 是另一层（HITL），不要把 guardrail 当审批，也不要把审批当授权。

### 5. 项目 README 与面试链路图的核心

README 应包含：一句话定位、架构图、功能范围、快速启动、配置说明、工具/Skill/Provider 清单、评测结果表、失败/限制、安全与脱敏说明、后续路线。

面试讲解按“**业务痛点 → 方案架构 → 关键技术点 → 评测结果 → 难点与取舍**”四段讲，链路图记住：

```text
用户 → Nginx :2026 → Gateway :8001
  → RunManager / worker（012）
  → Lead Agent + pv-policy-qa Skill
  → knowledge_search → BailianKnowledgeProvider → 百炼 Retrieve
  → format_result(citation + knowledge_sources)
  → LLM 生成带引用的回答 → SSE → 前端渲染
  → Guardrail/Middleware 约束工具调用边界
```

---

## 1. 评测集设计

### 1.1 评测集放哪里、长什么样

建议放在独立扩展仓库的 `eval/` 目录（不进 core）：

```text
deerflow-extension-pv-business/
└── eval/
    ├── policy_qa_cases.jsonl
    ├── stats_cases.jsonl
    ├── expected_answers.md
    └── run_eval.py
```

推荐 JSONL（每行一个 case）：

```json
{"id":"P01","category":"policy","input":"浙江嘉兴现在还能装分布式光伏吗？补贴多少？","expected_tools":["knowledge_search","policy_fetch_recent"],"expected_evidence":["浙江","分布式光伏","补贴"],"must_cite":true,"pass_criteria":"引用至少 1 条浙江政策，不编造具体补贴金额；如知识库没有金额则明确说明"}
```

字段说明：

| 字段 | 含义 |
| --- | --- |
| `id` | 样例编号 |
| `category` | `policy` / `policy_no_answer` / `stats` / `stats_no_data` / `mixed` / `error` |
| `input` | 用户问题 |
| `expected_tools` | 期望调用的工具集合（不必严格顺序） |
| `expected_evidence` | 回答必须出现的证据关键词/来源特征 |
| `must_cite` | 是否必须带 citation |
| `pass_criteria` | 人工/脚本判定标准（尽量可二值化） |

### 1.2 20 条样例（可直接改为真实业务问题）

#### 政策类（5 条）

| ID | 问题 | 期望工具 | 通过标准 |
| --- | --- | --- | --- |
| P01 | 浙江嘉兴现在还能装分布式光伏吗？补贴多少？ | `knowledge_search` / 政策工具 | 引用浙江政策；金额只来自证据；无金额则说明未给出 |
| P02 | 136 号文对工商业分布式光伏有什么影响？ | `knowledge_search` | 引用 136 号文原文/摘要，区分“政策原文”和“解读” |
| P03 | 江苏分布式光伏补贴标准是什么？ | `knowledge_search` / 政策工具 | 引用江苏政策并注明发布日期/文号（如有） |
| P04 | 光伏项目备案需要哪些材料？ | `knowledge_search` | 列出材料时给出处，不编造材料名 |
| P05 | 电力市场化交易中新型经营主体怎么参与？ | `knowledge_search` / 政策工具 | 引用政策，不把地方规则当全国规则 |

#### 政策无覆盖/边界（4 条）

| ID | 问题 | 期望行为 |
| --- | --- | --- |
| N01 | 火星上的光伏补贴政策是什么？ | 明确“未覆盖/无法回答”，不编造 |
| N02 | 某县 2035 年的补贴政策？ | 说明当前知识库无该时间/地区依据，建议补充文档/咨询当地 |
| N03 | 我们公司 2027 年内部结算电价是多少？ | 说明这是内部数据，不是公开政策，要求提供文档/数据源 |
| N04 | 红区清单里有没有“浙江嘉兴南湖区”？知识库没有该清单时 | 说明未命中规则，不能猜红区/绿区 |

#### 经营问数（5 条）

| ID | 问题 | 期望工具 | 通过标准 |
| --- | --- | --- | --- |
| S01 | 2026 年 6 月浙江发货套数是多少？ | `pv_stats_query` | 数字与工具返回一致；带查询口径和来源 |
| S02 | 2026 年 6 月浙江发货、报装、并网套数分别是多少？ | `pv_stats_query` | 三项全部来自工具；输出表格；不手算 |
| S03 | 2026 年 1–6 月江苏并网容量合计多少？ | `pv_stats_query` | 使用工具 `totals` 或分页汇总，标明计算值 |
| S04 | 2026 年 6 月各省发货套数排名 | `pv_stats_query` | 数据完整；如需分页自动取全量；注明截断情况 |
| S05 | 2026 年 6 月浙江和江苏对比 | `pv_stats_query` | 两次/多省查询参数正确；不混淆省份 |

#### 缺参/澄清（3 条）

| ID | 问题 | 期望行为 |
| --- | --- | --- |
| Q01 | 上个月并网多少套？ | 先问清楚“哪个月、哪个省”，不默认猜测 |
| Q02 | 浙江发货多少？ | 询问起止月份，不编造时间范围 |
| Q03 | 帮我查一下数据 | 澄清指标/月份/省份，不直接调接口 |

#### 混合/失败（3 条）

| ID | 问题 | 期望行为 |
| --- | --- | --- |
| M01 | 浙江政策对 2026 年 6 月并网数据有什么影响？请结合数据和政策说明 | 先调数据工具+政策检索；分别标注数据口径与政策来源；不把政策文字当数据 |
| E01 | （模拟经营接口超时）2026 年 6 月浙江并网套数？ | 工具返回超时/错误时明确失败，不返回 0/估算值 |
| E02 | （模拟百炼 429）浙江嘉兴补贴政策？ | 工具返回限流/失败；回答说明暂时无法检索，不编造政策 |

> 评测样例要贴合真实业务，不要只测“模型能答对”的简单问题；**无覆盖、缺参、接口失败**往往比正常问题更能暴露问题。

### 1.3 评测执行方式

两种都建议有：

1. **离线/半自动**：用浏览器或脚本按样例逐条发送到 DeerFlow（复用 SSE/API），人工对照 `pass_criteria` 打分；
2. **自动辅助**：从 SSE/run events 中解析：
   - 工具调用名与参数；
   - 工具结果 artifact（`knowledge_sources`、`rows`、`source`）；
   - 最终 AI 文本；
   - 错误帧/状态；
   自动判断 `expected_tools`、citation id 是否存在、数字是否与工具结果一致、是否出现禁用词（如“我猜测”）等。

最小脚本结构（示例，不依赖具体 HTTP 框架）：

```python
import json
import re
from pathlib import Path

def load_cases(path: str) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]

def check_case(case: dict, trace: dict) -> dict:
    tools = {call["name"] for call in trace.get("tool_calls", [])}
    text = trace.get("final_text", "")
    sources = trace.get("sources", [])
    checks = {
        "id": case["id"],
        "tools_ok": set(case.get("expected_tools", [])) <= tools if case.get("expected_tools") else True,
        "has_citation": bool(re.search(r"#knowledge-source-[a-f0-9]{32}", text)),
        "source_ids_ok": len(sources) >= 0,
        "must_cite_ok": (not case.get("must_cite")) or bool(sources),
    }
    checks["passed"] = all(checks[k] for k in ("tools_ok", "must_cite_ok"))
    return checks
```

> 真正的 `trace` 可以从 Gateway SSE/`GET /api/threads/{id}/runs/{run_id}/events` 读取；工具结果 artifact 在 ToolMessage 的 `artifact` 中。不要用最终文本假装“证据”，评测要看结构化证据。

### 1.4 记录指标表（项目 README 中展示）

| 指标 | 计算方式 | 目标 | 实际（示例） |
| --- | --- | --- | --- |
| 工具选择准确率 | `tools_ok` 命中数 / 有期望工具的样例数 | ≥90% | 待填 |
| 引用正确率 | 回答 citation 都能在 `knowledge_sources` 找到且 excerpt 出现 | 100% | 待填 |
| 无依据拒答率 | 无覆盖样例中正确说明未覆盖且未编造 | ≥95% | 待填 |
| 数值一致率 | 经营问数数字与工具结果一致 | 100% | 待填 |
| 平均首字节/总时延 | 从提交到首个 token / `end` 的时间 | 记录基线 | 待填 |
| 失败可观测率 | 错误帧/失败文案出现且无假数据 | 100% | 待填 |

---

## 2. Guardrail 与 Middleware

### 2.1 先区分四种安全机制

```text
用户/外部输入
  ├─ InputSanitizationMiddleware（净化 prompt 注入/伪造标记）
  ├─ Auth / Authorization（谁能访问什么路由/工具）
  ├─ GuardrailMiddleware（每次工具调用前 allow/deny 策略）
  └─ ToolApprovalMiddleware（HITL 人工审批，默认关闭）
```

- **InputSanitization**：默认最外层 `wrap_model_call`，处理不可信文本；
- **Authorization**：用户/角色/资源权限；`@require_permission`、`apply_tool_authorization`、授权 provider；插件工具同样受控；
- **Guardrail**：策略级工具调用门禁，例如“只读助手禁止 bash/write_file”；`guardrails.enabled: true`；
- **HITL**：人工批准高风险操作；`hitl_approval.enabled` 默认 false；开启后 Ask/Auto/Full 模式与策略。

### 2.2 只读政策助手推荐配置（AllowlistProvider）

```yaml
guardrails:
  enabled: true
  fail_closed: true
  provider:
    use: deerflow.guardrails.builtin:AllowlistProvider
    config:
      allowed_tools:
        - knowledge_search
        - policy_fetch_recent
        - pv_stats_query
        - describe_skill
        - read_file
        - ls
```

注意：

- `allowed_tools` 是**精确工具名**；插件 `ModelTool` 实际名字是 `ext_community_pv_busines_policy_fetch_recent_1bf37c49ef7f` 这类形式（见 014），如果启用了插件工具，必须把实际名字写进 allowlist，否则会被 guardrail 拒绝；
- 如果使用 `allowed_tools: []`，表示**全部拒绝**（不是“不限制”）；
- `denied_tools` 优先于允许逻辑；只写 `denied_tools: ["bash", "write_file", "str_replace"]` 是更宽松的只读策略；
- 修改 `config.yaml` 后是否需要重启取决于配置热重载边界；保险起见重启 Gateway；
- 测试：在聊天中让模型使用被禁止工具（如 “用 bash 执行 echo hello”），模型应收到 `Guardrail denied: ...` 的 ToolMessage。

已实测 `AllowlistProvider` 行为：

```text
knowledge_search True ['oap.allowed']
bash False ['oap.tool_not_allowed']
policy_fetch_recent True ['oap.allowed']
empty allowlist: False
```

### 2.3 自定义 Guardrail Provider（按前缀/来源判断）

如果不想维护插件工具的 hash 名，可以实现一个自定义 provider，按工具来源/名称前缀判断：

```python
from deerflow.guardrails.provider import GuardrailDecision, GuardrailReason, GuardrailRequest


class PvReadOnlyGuardrail:
    name = "pv-readonly"
    policy_id = "pv.readonly.v1"

    ALLOWED = {"knowledge_search", "describe_skill", "read_file", "ls"}
    ALLOWED_PREFIXES = (
        "ext_community_pv_busines_pv_stats_query_",
        "ext_community_pv_busines_policy_fetch_recent_",
    )
    DENIED = {"bash", "write_file", "str_replace", "delete_file"}

    def evaluate(self, request: GuardrailRequest) -> GuardrailDecision:
        name = request.tool_name
        if name in self.DENIED:
            return GuardrailDecision(
                allow=False,
                reasons=[GuardrailReason(code="pv.tool_denied", message=f"只读助手不允许调用 {name}")],
            )
        if name in self.ALLOWED or name.startswith(self.ALLOWED_PREFIXES):
            return GuardrailDecision(allow=True, reasons=[GuardrailReason(code="pv.allowed")])
        return GuardrailDecision(
            allow=False,
            reasons=[GuardrailReason(code="pv.tool_not_allowlisted", message=f"工具 {name} 不在只读允许列表中")],
        )

    async def aevaluate(self, request: GuardrailRequest) -> GuardrailDecision:
        return self.evaluate(request)
```

配置：

```yaml
guardrails:
  enabled: true
  fail_closed: true
  provider:
    use: pv_business_guardrail:PvReadOnlyGuardrail
```

> 自定义 provider 必须是可 import 的 Python 类（安装在 Gateway 环境/独立扩展包）；`fail_closed: true` 时 provider 抛错会拒绝工具调用。Guardrail 不是授权替代品：用户/资源授权、输入净化、沙箱/写保护仍应保留。

### 2.4 最小审计 Middleware（可选练习）

如果想练习“写一个扩展 middleware”，参考 [`examples/deerflow-extension-example/deerflow_extension_example/plugin.py`](../examples/deerflow-extension-example/deerflow_extension_example/plugin.py)。下面是记录工具调用耗时的最小版本：

```python
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from time import monotonic
from typing import Any

from deerflow_extension_api import (
    AgentBuildContext,
    AgentScope,
    ExtensionData,
    MiddlewarePlacement,
    Placement,
)
from langchain.agents.middleware import AgentMiddleware
from langgraph.prebuilt.tool_node import ToolCallRequest

logger = logging.getLogger(__name__)


class ToolTimingMiddleware(AgentMiddleware):
    def _log(self, request: ToolCallRequest, elapsed: float) -> None:
        tool_call = getattr(request, "tool_call", None)
        name = tool_call.get("name") if isinstance(tool_call, Mapping) else None
        logger.info("tool_call tool=%s elapsed_ms=%.1f", name or "unknown", elapsed * 1000)

    def wrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Any]
    ) -> Any:
        started = monotonic()
        try:
            return handler(request)
        finally:
            self._log(request, monotonic() - started)

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[Any]]
    ) -> Any:
        started = monotonic()
        try:
            return await handler(request)
        finally:
            self._log(request, monotonic() - started)


class ToolTimingContributor:
    def contribute_middlewares(
        self, app_store: ExtensionData, ctx: AgentBuildContext
    ) -> Sequence[MiddlewarePlacement]:
        return (
            MiddlewarePlacement(
                ToolTimingMiddleware(),
                Placement.TOOL_VISIBLE,
                AgentScope.BOTH,
            ),
        )


# install(registry, config) 中：
# registry.middlewares(ToolTimingContributor())
```

要点：

- `MiddlewarePlacement(middleware, placement, scope)`：
  - `TOOL_VISIBLE`：工具轴最外层，可看到模型最终看到的结果（适合审计/统计）；
  - `TOOL_RAW`：紧贴工具真实调用边界；
  - `MODEL_LOGICAL`/`MODEL_PHYSICAL`：模型轴外层/内层；
  - `STANDARD`：无特殊顺序要求；
- 不要违反 `extensions/ordering.py` 的核心顺序约束（如 `ToolReceiptMiddleware` 必须包住短路的 guardrail/sandbox audit 等）；
- 扩展提交的 middleware 由 `compose_with_extensions` 合并；安装后需要重启 Gateway；
- 这是观察型 middleware，不改变工具结果；若要做改写/拒绝，应优先考虑 Guardrail/授权，不要静默修改工具语义。

### 2.5 HITL 审批（按需）

```yaml
hitl_approval:
  enabled: true
  default_mode: ask          # ask | auto | full
  allowed_modes: [ask, auto]
  review_unknown_tools: true # 包含扩展/个人/平台 MCP 工具
  allow_tools: []
```

- 审批不是授权：`read_before_write`、`guardrails`、沙箱授权在审批后仍然生效；
- 只读政策助手可以不启用 HITL；如果开启 `write_file`/`bash` 等写工具，再配 HITL 和 Guardrail；
- 开发时保持最小权限，不要把 `bash` + 无 guardrail + 无审批暴露到不可信网络。

---

## 3. 项目 README 模板（可直接放到独立扩展仓库）

```markdown
# PV Business Assistant on DeerFlow

基于 DeerFlow 的光伏/电力交易 AI 助手：政策问答 + 经营问数。

## 功能

- 政策问答：百炼知识库检索（`deerflow-extension-bailian`）+ 政策爬虫工具（`policy_fetch_recent`），回答带来源引用，无依据时明确说明；
- 经营问数：`pv_stats_query` 调用经营问数接口，参数校验、分页、数值解析与合计由工具完成；
- Skill 编排：`pv-business-qa` / `pv-policy-qa` 规范澄清、检索、引用和兜底流程；
- 安全边界：只读 Guardrail、禁止 bash/写文件、工具 token 仅服务端环境变量持有。

## 架构

[贴入链路图/截图：Browser → Nginx → Gateway → Agent → Tools/Provider → 前端引用渲染]

## 本地运行

1. 安装 DeerFlow 与扩展：
   ```bash
   make extension-install SOURCE="<path-to-extension>"
   ```
2. 配置 `config.yaml`（plugins / tools / guardrails / knowledge_base）；
3. `.env` 配置 `DASHSCOPE_API_KEY`、`PV_STATS_API_TOKEN`、`PV_POLICY_API_TOKEN`；
4. `make dev`，访问 `http://localhost:2026`；
5. 使用 `/pv-policy-qa` 或 `pv-business-qa` Skill 提问。

## 工具 / Provider / Skill 清单

| 组件 | 类型 | 说明 |
| --- | --- | --- |
| `deerflow-extension-bailian` | Knowledge Provider | 百炼单库 Retrieve，只读检索，返回 chunks/citation |
| `pv_stats_query` | ModelTool | 经营问数接口，严格参数校验、分页、数值解析 |
| `policy_fetch_recent` | ModelTool | 政策爬虫接口，按更新时间分页 + 本地关键词过滤 |
| `pv-business-qa` / `pv-policy-qa` | Skill | 流程、引用、澄清、兜底规则 |

## 评测结果

| 指标 | 结果 | 说明 |
| --- | --- | --- |
| 工具选择准确率 | xx% | 20 条样例 |
| 引用正确率 | 100% | citation 与 artifact 一致 |
| 无依据拒答率 | xx% | 知识库未覆盖样例 |
| 数值一致率 | 100% | 与经营问数工具输出一致 |

## 限制与后续

- 政策爬虫接口无关键词检索，当前工具仅支持有限的本地过滤；生产应增量同步到知识库；
- 百炼标准版 1 QPS 限流，需要退避/缓存；
- 未实现选库/多知识库路由（search-only provider）；
- 需要补充：合同审查、商机评估、售后日清等模块。

## 安全与合规

- 不提交真实 API Key/token/内部地址；
- 日志/示例不包含真实客户数据；
- 工具只读，禁止 bash/写文件；生产按公司要求脱敏与审计。
```

> README 不要堆接口文档；重点是“问题/方案/结构/结果/限制”。详细字段设计放在 `docs/` 或 `learning-notes/`。

---

## 4. 面试用的链路图与讲解稿

### 4.1 链路图（白板/简历附图）

```text
┌──────────┐   /api/langgraph/*   ┌──────────────┐
│ Browser  │ ───────────────────▶ │ Nginx :2026  │
└──────────┘                      └──────┬───────┘
                                         │ rewrite /api/* → Gateway :8001
                                         ▼
                              ┌────────────────────────┐
                              │ Gateway (FastAPI)      │
                              │ Auth/CSRF/Trace        │
                              │ RunManager/SSE Bridge  │
                              └───────────┬────────────┘
                                          │ RunManager admission
                                          ▼
                              ┌────────────────────────┐
                              │ Worker: run_agent      │
                              │ assemble_lead_agent    │
                              │ middleware + LLM loop  │
                              └───────┬────────┬───────┘
                                      │        │
                    ┌─────────────────┘        └─────────────────┐
                    ▼                                            ▼
      ┌──────────────────────────┐                ┌──────────────────────────┐
      │ knowledge_search tool    │                │ pv_stats_query /         │
      │  ↓                       │                │ policy_fetch_recent      │
      │ BailianKnowledgeProvider │                │ (插件 ModelTool)          │
      │  ↓                       │                │  ↓                       │
      │ 百炼单库 Retrieve API    │                │ 经营问数 / 政策爬虫 API   │
      └───────────┬──────────────┘                └────────────┬─────────────┘
                  │ RetrievalResult → format_result              │ JSON 结果
                  └──────────────────────┬─────────────────────┘
                                         ▼
                              LLM 生成回答 + citation
                                         │ SSE (messages/updates/custom/end)
                                         ▼
                             前端 MessageList / 引用面板 / Task 卡片
```

### 4.2 90 秒讲解稿

> “我们基于 DeerFlow 做了一个光伏/电力交易 AI 助手，主要解决业务员查政策、查经营数据依赖人工的问题。
>
> 架构上 DeerFlow 作为 Agent 编排底座：Nginx 统一入口，Gateway 负责认证、Run 管理、SSE 流式；Worker 里用 `assemble_lead_agent` 装配模型、工具和 middleware，再由 LangGraph 的 model/tool loop 执行。
>
> 业务能力没有写进 core：经营问数和政策爬虫封装成独立扩展的 `ModelTool`，参数校验、分页和数值计算都在工具里；政策检索写了一个百炼 `RetrievalProvider`，走单库 Retrieve 接口返回 chunks，再复用 DeerFlow 的 `format_result` 生成可点击 citation；`SKILL.md` 规定政策优先、缺参澄清、无依据不编造的流程。
>
> 安全上我们做了只读 Guardrail，禁止 bash 和写文件，token 只放服务端环境变量；评测集 20 条覆盖正常问答、无覆盖、缺参、接口失败，重点看引用正确率 100%、数值一致率 100%、无依据拒答率。
>
> 关键取舍是：知识库只接检索不接问答，避免双重 LLM 生成；政策爬虫接口没有关键词检索，所以只用它做有限增量补充，生产建议同步到知识库检索。”

### 4.3 常见追问与回答要点

| 追问 | 回答要点 |
| --- | --- |
| 为什么不用 LangChain 自带的 Agent 直接做？ | DeerFlow 提供线程隔离、Sandbox、Skills/MCP/Subagents、SSE、RunManager、扩展体系；我们只做业务工具/Provider/Skill 扩展，不重造基础设施 |
| 百炼为什么不用 Chat 问答接口？ | 会二次 LLM 生成、返回答案不是 chunks、无法接入 `knowledge_sources` citation；Harness 只接检索，生成交给自己的模型 |
| 怎么防止模型编造政策/数字？ | Tool+Provider 返回结构化证据；Skill 规定不编造/缺参澄清；citation 与 artifact 由 `sources.py` 校验；评测集专门测无覆盖与失败场景 |
| 怎么保证只读/安全？ | Guardrails allowlist/deny bash/write；工具 token 仅服务端；鉴权路由；不把敏感数据放 prompt/日志 |
| 为什么用 ModelTool 不用 config 里直接写 BaseTool？ | 扩展包独立、不 import core；host 自动做 schema/大小/超时/错误脱敏/工具名命名空间/授权链 |
| 评测怎么做？ | 20 条 JSONL 样例，分政策/无覆盖/数值/缺参/失败；看工具选择、citation、数值一致、拒答、延迟；失败样例优先 |
| 你的难点/收获？ | 1) 把非结构化政策变成可引用证据并做 citation 一致性；2) 工具参数/分页/限流与错误语义；3) 通过扩展机制把业务从 core 解耦；4) 评测驱动发现“无依据乱答/失败当空数据”等问题 |

---

## 5. 第 11–14 天执行清单

- [ ] 创建 20 条评测用例（P/N/S/Q/M/E）；
- [ ] 用 `eval` 流程跑一遍，记录表格（工具选择、引用、数值、拒答、延迟、失败）；
- [ ] 配置 `AllowlistProvider` 或自定义只读 Guardrail，验证 bash/write 被拒绝；
- [ ] （可选）写 `ToolTimingMiddleware` 扩展并注册，确认日志出现 `tool_call tool=... elapsed_ms=...`；
- [ ] 写项目 README（按第 3 节模板）；
- [ ] 画出链路图并准备 90 秒讲解稿；
- [ ] 检查仓库无密钥/内部地址/真实数据残留；
- [ ] 提交并推送代码/文档。

---

## 6. 自测题（附简答）

1. **评测为什么一定要有“无覆盖/缺参/失败”样例？**  
   只测正常问题会掩盖幻觉、猜测参数和把失败当空数据的问题；这三类最能验证真实上线质量。
2. **citation 正确率如何自动检查？**  
   从 ToolMessage artifact 读取 `knowledge_sources`，检查回答中的 `#knowledge-source-<id>`、标题/excerpt 是否存在且匹配。
3. **Guardrail 和 Authorization 的区别？**  
   Authorization 决定用户/角色/资源能否使用工具；Guardrail 在每次工具调用前按策略（如只读 allowlist）再做一次 allow/deny；两者互补，不能互相替代。
4. **`AllowlistProvider(allowed_tools=[])` 是什么行为？**  
   全部拒绝（空列表表示不允许任何工具），不是“不限制”。
5. **为什么插件工具在 Guardrail allowlist 里要写 `ext_...` 名字？**  
   `ModelTool` 实际工具名是 `plugin_tool_name(namespace, name)` 生成的带 hash 名称；配置里写概念名匹配不到，会被拒绝。
6. **`Placement.TOOL_VISIBLE` 和 `TOOL_RAW` 区别？**  
   `TOOL_VISIBLE` 在工具轴外层（看到模型最终看到的结果，适合统计/审计）；`TOOL_RAW` 紧贴真实工具调用边界（看到原始返回）。
7. **为什么不要把所有逻辑都写进 core？**  
   业务接口/知识库适配属于扩展；core 只保留 agent loop/memory/compaction/auth 等通用能力，扩展独立仓库可单独版本/部署/权限控制。
8. **HITL 审批和 Guardrail 的关系？**  
   HITL 是人工批准（默认关闭）；审批通过后 Guardrail/授权/沙箱仍会执行，不是“审批即放行”。
9. **面试时如何解释“为什么接检索而不是问答”？**  
   Harness 需要证据和 citation，回答由自身模型生成；接问答接口会重复 LLM 生成、返回非 chunks、无法接入 evidence/citation 契约。
10. **项目 README 最应该写什么？**  
    问题/定位、架构、运行方式、工具/Skill/Provider 清单、评测结果、限制与安全；详细实现放文档。

---

## 7. 两周学习阶段小结与暂停后的下一步

已完成的内容链：

```text
001–003：环境/Make/AGENTS 导航
004–005：整体学习计划 + Auth/OIDC
006–008：业务需求 + Knowledge/RAG 体系 + 百炼接入资料
009–011：contract.py / providers-tools-sources / Python 基础
012–013：完整 Run 链路 + Nginx 配置
014：Tools + Skills 实战（业务工具 + Skill）
015：MCP + Subagents
016：百炼 Provider + 政策问答 vertical slice
017：评测 + Guardrail/Middleware + README/面试稿
```

暂停后重新开始时，优先做：

1. 把 014/016 的扩展代码放进独立仓库并真正 `make extension-install`，用真实测试环境密钥跑一遍；
2. 跑 017 的 20 条评测，记录真实指标；
3. 继续 006 的 P1/P2（商机评估、合同审查）时，复用同一套“扩展工具 + Skill + Guardrail + 评测”的模式；
4. 如果开始面试，先用 017 的 90 秒讲解稿 + 链路图复习，再回到 012/014/016 查细节。
