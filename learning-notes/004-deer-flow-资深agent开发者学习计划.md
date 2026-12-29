# 004 - DeerFlow 学习计划：从资深 Agent 开发者视角掌握项目

> 整理日期：2026-12-23。目标：在本地环境已就绪的基础上，用约 6 周（每天 1.5–3 小时）系统掌握 DeerFlow 的架构、核心模块设计、测试体系、生产部署、第三方认证、典型二次开发场景，以及「一次对话从前端入口到模型返回」的完整调用链路。配套速查：[003 AGENTS.md 中文导航](003-deer-flow-AGENTS-中文导航.md)、[002 本地环境配置](002-deer-flow-本地二次开发环境配置.md)。

---

## 推荐学习顺序：核心机制列表（当前进度与下一步）

> 截至 2026-12-29，已沉淀学习笔记 001–032；下表按依赖关系给出核心机制的学习顺序，并标注当前状态，便于直接看「下一步学什么」。详细源码/产出见文末「补充（2026-12-29）」。

| 顺序 | 核心机制 | 先看笔记 | 状态 | 下一步动作 |
| --- | --- | --- | --- | --- |
| 1 | 环境、工具链与仓库导航（make/uv/AGENTS/CI 范围判定） | 001、002、003、031、032 | ✅ 已完成 | 温习即可 |
| 2 | 设计理念与 Harness/App 分层（契约先行、provider、扩展、包地图） | 025、026、027、028、029、030 | ✅ 概念已学，**033 已产出** | 读完 [033](033-Harness与App边界及包依赖地图.md)，可做依赖地图自测 |
| 3 | 社区能力组件（sandbox、knowledge、tools/skills、MCP/subagents、browser/computer） | 007–010、014、015、018–024 | ✅ 已覆盖主要用法与机制 | 按业务需要回查源码 |
| 4 | Agent Runtime 一次完整 Run 链路与面试级要点 | 012、022 | ✅ 概念已学，**034 已产出** | 读完 [034](034-Runtime骨架源码走读-RunManager-worker-StreamBridge-Store-events-checkpointer.md)，可做实验与自测题 |
| 5 | 中间件链源码：builder + 洋葱执行顺序 + 扩展 Contributions | 012、017、027 §5.1、003 | ⏳ 待深入 | 读 builder 与 `extensions/{placement,injection,anchors,ordering,isolation}.py` + 测试 → **035** |
| 6 | 子 Agent 差异化挂载 + ThreadState Reducer | 015、022 | ⏳ 待深入 | 对比两套 builder + `agents/thread_state.py` reducers → **036** |
| 7 | Guardrails / Authz / Approvals / Sanitization 治理边界 | 017 | ⏳ 待深入 | 读 `GUARDRAILS.md`、`guardrails/`、`authz/`、`approvals/` 与清洗类中间件 → **037** |
| 8 | 记忆与摘要深层数据流（历史 / 压缩 / 长期记忆） | 022 相关问答、007–010 背景 | ⏳ 待深入 | 读 `agents/memory/`、`memory_middleware.py`、`summarization_middleware.py` 与 DeerMem 等后端 → **038** |
| 9 | 可观测性：Tracing + Runtime Journal + Token 计量 | 022、030 | ⏳ 待深入 | 读 `tracing/`、`runtime/journal.py`、`events/*`、token usage 中间件 → **039** |

**下一步建议**：033、034 已完成（见 [033 - Harness / App 边界与包依赖地图](033-Harness与App边界及包依赖地图.md)、[034 - Runtime 骨架源码走读](034-Runtime骨架源码走读-RunManager-worker-StreamBridge-Store-events-checkpointer.md)）；接下来进入 **035（中间件链）** → **036（子 Agent/Reducer）** → **037（治理层）** → **038（记忆）** → **039（可观测性）**。其中 037 与 038 可按兴趣互换（安全优先先 037，记忆质量优先先 038）；039 放最后作为横切视角，把前面学到的 run events / middleware / StreamBridge 串成一张图。

---

## 0. 先明确：什么样算「掌握」

不要以「读完多少文件」为目标，以下面 6 个能力作为达标标准：

1. **讲得清链路**：能脱稿画并讲解「浏览器发一条消息 → Nginx → Gateway → RunManager → worker → Lead Agent → middleware → 模型/工具 → SSE → 前端渲染」的每一步及对应代码/文档。
2. **讲得清边界**：能说明 harness/app 分层、server-owned 数据、单写者/租约、信任边界、配置热重载与启动期字段、扩展信任模型等设计为什么存在。
3. **写得对测试**：能为一个模块写出符合仓库规范的回归测试（走生产路径、只替换最外层边界、on unfixed code fail、并发用 barrier 不用 sleep）。
4. **改得动扩展**：能在独立仓库写一个通过 `check_extension.py` 的扩展/插件，本地安装、重启验证，并理解何时应该改 core 而不是做扩展。
5. **配得出认证**：能配置本地认证 + OIDC SSO（如 Keycloak/Google/Azure AD/Okta），理解 PKCE/state/nonce、JWT session、CSRF、PAT、MCP OAuth 等边界。
6. **落得了生产**：能解释并检查 Docker Compose 生产、Helm、nginx 路由、Postgres/Redis 多实例前置条件、sandbox 模式、可观测性与安全默认值。

学习成果统一沉淀到 `learning-notes/`（建议 005 起按专题编号，例如 `005-调用链路.md`、`006-认证与SSO.md`、`007-测试体系.md`），每篇包含：架构图/时序图、关键文件与函数、实验记录、自测题与答案、遗留问题。

---

## 1. 学习方法论（资深工程师的读码方式）

采用「**四层理解法**」，每个专题按顺序推进：

| 层 | 要回答的问题 | 手段 |
| --- | --- | --- |
| ① 用户/协议层 | 用户看到什么？HTTP/SSE 协议长什么样？ | 跑起来、DevTools、curl、日志 |
| ② 调用链路层 | 请求经过哪些模块/函数？数据如何变形？ | 沿调用链读代码、打断点、看测试 |
| ③ 设计约束层 | 为什么这样设计？不这样会坏什么？ | 读 `AGENTS.md`、`docs/*.md`、设计注释、测试断言 |
| ④ 修改扩展层 | 要改功能应放在哪？如何验证不破坏边界？ | 按仓库规范做最小改动 + 回归测试 + 文档同步 |

三条纪律：

- **先读测试再看实现**：测试是「可执行的契约」，能快速告诉你输入输出和边界条件（例如 `backend/tests/` 中对应模块的测试、`frontend/tests/unit/`）。
- **每个概念必须有实验**：改一行配置/代码、抓一次包、跑一个测试，而不是只看文档。
- **提问驱动**：每次学习带着 1–3 个具体问题（如「`thread_id` 如何防止路径穿越？」「为什么创建 run 不重试？」），学完把答案写进笔记。

---

## 2. 项目全景：模块地图与设计思路

### 2.1 服务拓扑

```text
浏览器 ──> Nginx :2026（唯一入口）
             ├── /api/langgraph/*  → Gateway :8001 的 LangGraph 兼容运行时（rewrite 到 /api/*）
             ├── /api/*            → Gateway :8001 REST API
             └── /*                → Frontend :3000 (Next.js 16 + React 19 + LangGraph SDK + TanStack Query)

Gateway :8001（FastAPI + 内嵌 Agent Runtime）
  ├── app/gateway/            路由、鉴权、CSRF、run admission、线程生命周期
  ├── packages/harness/deerflow/   可独立发布的 agent 框架（deerflow.*）
  └── packages/extension-api/ 公开扩展契约（deerflow_extension_api）
Provisioner :8002（可选，仅 provisioner / K8s sandbox 模式）
```

关键入口文档：

- [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md)（顶层概览）
- [backend/docs/ARCHITECTURE.md](../backend/docs/ARCHITECTURE.md)（后端组件）
- [backend/README.md](../backend/README.md)（Lead Agent / middleware / sandbox / subagent / memory 概览）
- [frontend/AGENTS.md](../frontend/AGENTS.md) 与 [frontend/README.md](../frontend/README.md)

### 2.2 代码分层与设计红线

| 层 | 路径 | 核心职责 | 设计红线 |
| --- | --- | --- | --- |
| Harness | `backend/packages/harness/deerflow/` | agents、运行 runtime、tools、sandbox、models、MCP、skills、memory、persistence、config | **永不 import `app.*`**（`tests/test_harness_boundary.py` 强制）；可独立发布 |
| Extension API | `backend/packages/extension-api/` | 宿主无关扩展契约（`ActionContext`、`AgentRuns`、`ModelInvoker`、`registry.knowledge_provider` 等） | 扩展只能依赖公开契约，不 import 宿主内部模块 |
| App / Gateway | `backend/app/gateway/` | FastAPI REST + 内嵌 runtime 路由、认证/CSRF/authz、run admission、线程生命周期 | 信任边界：server-owned context/state 剥离、owner scoping、thread_id 校验、单写者约束 |
| IM Channels | `backend/app/channels/` | 飞书/Slack/Telegram/Discord/DingTalk/QQ/WeCom/GitHub 等接入，经 Gateway HTTP API 创建 run | 共用 Gateway 事件循环、阻塞调用离循环、流式文本白名单、owner/sender 分离 |
| Frontend | `frontend/src/` | Chat UI、workspace、Capability Center、插件页面、文档站 | `core/` 无框架逻辑、`components/workspace/` UI；生成组件不手改；server state 权威 |
| 扩展示例 | `examples/deerflow-extension-*` | 参考实现（后端示例 / 全栈 bookmarks / 各领域扩展） | 新扩展独立仓库开发，主仓库不新增扩展包 |

### 2.3 核心模块设计思路速览（每个都应深读）

| 模块 | 目录 / 文档 | 设计要点（先记住，后面逐一验证） | 关键 AGENTS |
| --- | --- | --- | --- |
| Run 生命周期 | `runtime/runs/`、`runtime/stream_bridge/`、`runtime/events/`；`backend/docs/STREAMING.md`、`RUN_EVENT_STREAM.md`、`THREAD_LIFECYCLE.md`、`RUN_INTERACTION_POLICY.md` | 一个线程一个写者（`reserve_thread_operation` / `reserve_checkpoint_write`）；worker 拥有 run，lease 失效 fence 后续写入；终态清理必须先完成；SSE replay gap 不等于 run 结束；事件/日志/checkpoint 各自契约 | [runtime](../backend/packages/harness/deerflow/runtime/AGENTS.md) |
| Checkpoint 与事件 | `runtime/checkpointer/`、`runtime/events/`、`runtime/journal.py` | checkpoint channel 模式进程内固定；JSONL event store 单进程、只按 LF 切分；Memory/Redis/DB 事件后端；终态事件 `run.terminal` 与 `run.end` 区分 | 同上 |
| Agent 组装 | `agents/lead_agent/agent.py`（`make_lead_agent` / `assemble_lead_agent`）、`prompt.py`、`thread_state.py` | 工厂是 `langgraph.json` 公开入口；graph 与 assembly descriptor 共享同一 prompt/middleware 对象；框架权威用 system channel，不可信内容走净化后的 HumanMessage；ThreadState reducer 规则（goal 保留、终态不降级） | [agents](../backend/packages/harness/deerflow/agents/AGENTS.md) |
| Middleware 链 | `agents/middlewares/`；`backend/docs/middleware-execution-flow.md`、`summarization.md`、`GUARDRAILS.md`、`LOOP_DETECTION.md` | **顺序即行为**：输入净化在最外层；lead/subagent 链不同；工具 wrapper 嵌套顺序固定；重试/fallback 语义；改写消息必须打 provenance；state/UI 保留原始结果，模型投影按请求生成；压缩前脱敏、durable/dynamic context 分通道 | [middlewares](../backend/packages/harness/deerflow/agents/middlewares/AGENTS.md) |
| 工具系统 | `tools/`；`docs/guide/skills-and-tools.md`、`backend/docs/FILE_UPLOAD.md` | `get_available_tools()` 合并内置/配置/MCP；能力来自服务端不是对话文本；文本永不授权动作；`tool_search` 是 deferred schema 唯一提升路径；不同组装（subagent/bootstrap/embedded）工具子集不同 | [tools](../backend/packages/harness/deerflow/tools/AGENTS.md) |
| Skills | `skills/`（`public/` 提交、`custom/` 本地）；`docs/guide/skills-and-tools.md` | 目录含 `SKILL.md` 即包边界；`frontmatter.py` 唯一解析器；`allowed-tools` 只是兼容元数据不限制工具；原子发布+目录锁；SkillScan 离线确定性扫描；`required-secrets` 只注入激活轮 bash 环境 | [skills](../backend/packages/harness/deerflow/skills/AGENTS.md) |
| Sandbox | `sandbox/`、`community/*_sandbox/`；`docs/guide/sandbox.md` | 虚拟路径 `/mnt/user-data/...`、`/mnt/skills` 只由 provider mount table 映射；身份 `(user_id, thread_id)`；每次调用先 `sandbox:execute` 鉴权；两种 lease；环境变量 scrub 凭据；下载边读边限流；行尾是数据 | [sandbox](../backend/packages/harness/deerflow/sandbox/AGENTS.md) |
| Subagents | `subagents/`、`app/subagent_batches/`；`docs/guide/subagents.md`、`backend/docs/BATCH_CONTINUATION.md` | `task` 内存执行 vs `batch_task` 持久化 lease worker；子代理继承 scope 不继承历史/thinking；验收在代码中判定（`acceptance_checks.py`），「Tests passed」需完整计数；按 message 配对结果 | [subagents](../backend/packages/harness/deerflow/subagents/AGENTS.md) |
| Memory / 上下文 | `agents/memory/`、`agents/task_continuity/`；`docs/guide/memory.md`、`context.md` | DeerMem 默认后端：每 fact 一个 Markdown、`memory.json` 只存摘要+revision、用户锁+revision 并发；tool-call 意图不是记忆；检索索引是可重建派生数据；动态/持久上下文注入边界；`memory.injection_enabled: false` 完全移除注入 | [memory](../backend/packages/harness/deerflow/agents/memory/AGENTS.md) |
| Models | `models/`；`backend/docs/CONFIGURATION.md` | `create_chat_model` 唯一建模入口；reasoning 契约与请求准入（FIFO、429 hint、paced retry）；适配器 wire 规则（tool-call id、空 choices、Claude prompt caching）；managed models 加密 catalog | [models](../backend/packages/harness/deerflow/models/AGENTS.md) |
| MCP | `mcp/`；`docs/guide/mcp.md`、`backend/docs/MCP_SERVER.md`、`mcp-control-leases.md` | stdio session 绑定单事件循环/domain；凭据不回退；结果不把 base64 放文本；durable MCP task 用数据库行+control lease；HTTP API 是不可信输入 | [mcp](../backend/packages/harness/deerflow/mcp/AGENTS.md) |
| 配置系统 | `config/`；`backend/docs/CONFIGURATION.md`、`docs/guide/configuration.md` | `get_app_config()` 按内容签名自动 reload，不缓存到全局；`extensions_config.json` 双锁+原子替换；`plugins`/`middlewares` 只在 `config.yaml`；`$NAME` load 时解析一次；启动期字段登记 `STARTUP_ONLY_FIELDS` | [config](../backend/packages/harness/deerflow/config/AGENTS.md) |
| 持久化/迁移 | `persistence/`、`persistence/migrations/` | SQLite/PostgreSQL 双 dialect；JSON 用 `dumps_json_safe`；lease/claim/Fence 规则；ORM 变更必须带 Alembic revision（`make migrate-rev`）；空库 `create_all` + stamp head | [persistence](../backend/packages/harness/deerflow/persistence/AGENTS.md)、[migrations](../backend/packages/harness/deerflow/persistence/migrations/AGENTS.md) |
| 扩展宿主 | `extensions/`、`backend/packages/extension-api/`；`examples/README.md`、`backend/docs/extension-agent-runs.md`、`extension-model-invocation.md` | 扩展以 Gateway 权限运行（可信非沙箱）；`plugins:` 启动时加载无在线写 API；安装是四件事的原子事务；本地目录安装为快照；每个 run 一份扩展快照；`AgentRuns` 句柄按插件 namespace 隔离 | [extensions](../backend/packages/harness/deerflow/extensions/AGENTS.md) |
| IM Channels | `app/channels/`；`docs/guide/im-channels.md`、`backend/docs/IM_CHANNEL_CONNECTIONS.md`、`GITHUB_AGENTS.md` | 共享 Gateway 事件循环；流式文本白名单；多 worker leader lease + SQL 绑定；`/connect` 先于 allowlist；webhook HMAC 鉴权；平台媒体 URL 含 token 不落日志 | [channels](../backend/app/channels/AGENTS.md) |
| Gateway / 路由 | `app/gateway/`、`routers/`；`backend/docs/API.md` | 先鉴权再工作；5xx 固定文案；异步不阻塞；所有者作用域；单写者；Idempotency-Key 作用域；Content-Location 暴露给 CORS | [gateway](../backend/app/gateway/AGENTS.md)、[routers](../backend/app/gateway/routers/AGENTS.md) |
| Frontend | `frontend/src/`；`frontend/src/AGENTS.md`、`components/workspace/AGENTS.md`、`frontend/DESIGN.md`、`docs/guide/workspace.md`、`docs/capability-center.md`、`docs/full-stack-plugins.md` | 两个 thread 身份；创建 run 不重试；`withGatewaySession` 注入 cookie；stream gap 重载 state 再 rejoin；消息按 ID 合并；工具失败看结构化状态；生成组件不手改；server state 权威 | [src](../frontend/src/AGENTS.md)、[workspace](../frontend/src/components/workspace/AGENTS.md) |

---

## 3. 核心专题：一次 query 从前端入口到模型返回的完整链路

这是必须彻底掌握的「主脉络」。建议边读代码边在笔记里画时序图，并配合 DevTools/日志/断点验证。

### 3.1 链路总览（按时间顺序）

```text
1) 用户在输入框发送消息
   frontend/src/components/workspace/input-box.tsx (InputBox.handleSubmit)
   frontend/src/components/workspace/chats/chat-page.tsx (handleSubmit)
       ↓
2) 前端流式 hook 与 SDK 客户端
   frontend/src/core/threads/hooks.ts (useThreadStream → thread.submit / useStream)
   frontend/src/core/api/api-client.ts (getAPIClient, createCompatibleClient, runs.stream 包装)
   frontend/src/core/api/stream-mode.ts, core/config/index.ts (getLangGraphBaseURL → /api/langgraph)
       ↓  POST /api/langgraph/threads/{thread_id}/runs/stream（或新建会话 /threads）
3) Nginx :2026
   docker/nginx/nginx.local.conf（或 docker/nginx/nginx.conf）
   /api/langgraph/* 重写为 Gateway 原生 /api/*
       ↓
4) Gateway 路由与信任边界
   backend/app/gateway/app.py（中间件：认证、CSRF、CORS、trace）
   backend/app/gateway/routers/thread_runs.py
       POST /api/threads/{thread_id}/runs/stream（等价 stateless: routers/runs.py POST /api/runs/stream）
   做鉴权/authz、Idempotency-Key 作用域、server-owned context 剥离、项目上下文 pin、
   thread_id 校验、写入 run 记录与事件
       ↓
5) Run 准入与执行
   backend/packages/harness/deerflow/runtime/runs/manager.py（RunManager：准入、reserve_thread_operation、
      lease/owner fence、取消/恢复）
   backend/packages/harness/deerflow/runtime/runs/worker.py（run_agent：
      建立 RunContext、绑定 trace ID、组装 agent、调用 graph.astream、收集事件、终态提交/清理）
       ↓
6) Agent 组装与执行
   agents/lead_agent/agent.py（assemble_lead_agent / make_lead_agent）
   agents/lead_agent/prompt.py、agents/lead_agent/thread_state.py
   agents/middlewares/（输入净化 → 上下文/记忆注入 → Summarization → Todo → Title/ViewImage/
      Clarification 等，顺序由 _build_runtime_middlewares/build_middlewares 决定）
       ↓
7) 模型调用与工具循环
   models/（create_chat_model、reasoning 契约、请求准入/重试、provider 适配）
   tools/（get_available_tools：内置 + 配置 + MCP）
   sandbox/（文件/命令工具，虚拟路径映射）
   subagents/（task / batch_task → 子图执行与验收）
   agents/memory/（捕获、检索、注入）
       ↓
8) 流式事件与持久化
   runtime/stream_bridge/（memory / redis / db 桥，订阅与回放、gap 事件）
   runtime/events/（RunJournal / event store，事件契约见 contracts/run_event_stream_contract.json）
   runtime/checkpointer/（LangGraph checkpoint，重启/分支/regenerate 基础）
       ↓
9) SSE 返回前端
   Gateway 以 SSE 输出 LangGraph 协议事件（messages-tuple / values / metadata / updates / end 等，
     见 backend/docs/RUN_EVENT_STREAM.md、STREAMING.md）
       ↓
10) 前端消费与渲染
   SDK useStream 更新状态 → frontend/src/core/threads/stream-state.ts 等状态合并
   frontend/src/core/messages/（按 message ID 合并历史/实时消息、工具状态、run 归属）
   frontend/src/components/workspace/（消息列表、Steps 面板、产物/侧栏）渲染
```

### 3.2 关键实验清单（每个都要实际做）

1. **抓包对照**：打开 DevTools → Network，过滤 `/api/langgraph`，发一条消息，记录请求 URL、请求体关键字段（`input.messages`、`config`、`context`、`stream_mode`、`assistant_id`）、SSE 事件类型及顺序，与 `backend/docs/RUN_EVENT_STREAM.md` 对齐。
2. **日志串联**：在响应头找 `X-Trace-Id`，在 `logs/gateway.log` 搜对应 trace id，观察从准入到终态的日志（前端也可从 `frontend.log` 看请求转发/SSR 行为）。
3. **断点跟踪**：用 IDE 在 `routers/thread_runs.py::stream_run`（或对应函数）、`runtime/runs/worker.py::run_agent`、`agents/lead_agent/agent.py::make_lead_agent`、middleware 链、`models/` 的建模/调用处打断点，跟一次真实请求。
4. **读对应测试**：找到后端 `thread_runs`/`runs`/`run_manager`/`worker`/`stream_bridge` 相关测试，前端 `useThreadStream`/stream-state/消息合并相关测试，对照测试输入输出理解契约。
5. **异常场景**：断网/刷新页面观察 stream gap 与恢复；取消 run 观察 `cancel` 与终态清理；重复提交/Idempotency-Key 行为；`tool_approval` 中断与恢复（如启用 HITL）。

### 3.3 这条链路相关的文档与 AGENTS（建议按顺序读）

- `docs/ARCHITECTURE.md` → `backend/docs/ARCHITECTURE.md` → `backend/README.md`
- `backend/docs/API.md`（run/stream/wait/cancel、PAT scope）
- `backend/docs/STREAMING.md`、`RUN_EVENT_STREAM.md`、`THREAD_LIFECYCLE.md`、`RUN_INTERACTION_POLICY.md`
- `backend/docs/middleware-execution-flow.md`、`summarization.md`
- `frontend/src/AGENTS.md`、`frontend/src/components/workspace/AGENTS.md`
- 相关 `AGENTS.md`：gateway、routers、runtime、agents、middlewares、models、tools、sandbox、subagents、memory

---

## 4. 测试体系专题

### 4.1 测试分层与对应命令

| 层次 | 位置 | 命令 | 说明 |
| --- | --- | --- | --- |
| 后端离线单测 | `backend/tests/` | `cd backend && make test`（8 分片，同 CI） | pytest + pytest-split，`.test_durations` 驱动均衡；`TEST_JOBS=1` 串行；`make test-shard SPLITS=1 GROUP=1` 不分片 |
| 阻塞 I/O 门禁 | `backend/tests/blocking_io/` | `make test-blocking-io` | Blockbuster 在事件循环检测阻塞调用；异步入口碰文件/子进程/同步 SDK 要补用例；`BlockingError` 是 `Exception` 子类，别用宽泛 `except Exception` 吞掉 |
| 打包扩展行为 | `examples/*` + `backend/tests/` | `make test-bundled-extensions` | 带 `pytest.mark.bundled_extension`，核心分片跳过，由扩展 CI 单独跑 |
| 基准脚本 | `backend/scripts/benchmark/` | `make test-benchmark` | `pytest.mark.benchmark` |
| Live 测试 | `backend/tests/` | `DEER_FLOW_RUN_LIVE_TESTS=1 make test-live` | 调真实外部 API，默认套件不需要网络与 key |
| 后端 Lint/格式 | `backend/` | `make lint`、`make format` | CI 跑 `ruff format --check` |
| 前端 Lint/类型 | `frontend/` | `pnpm check` | ESLint + `tsc --noEmit` |
| 前端单测 | `frontend/tests/unit/` | `pnpm test`、`pnpm rstest run <pattern>` | Rstest；`*.test.*` 在 Node（逻辑），`*.dom.test.*` 在 happy-dom（组件/hooks，慢约 3 倍） |
| 前端 E2E | `frontend/tests/e2e/` | `pnpm test:e2e` | Playwright + Chromium，`page.route()` mock 后端；真实后端套件见 `tests/e2e-real-backend` |
| 技能测试 | `tests/skills/`（仓库根） | `cd backend && python -m pytest tests/skills -q -k "data_analysis"` | Skill Review CI 独立运行 |
| 扩展打包校验 | `scripts/check_extension.py` | `uv run --project backend --no-sync python scripts/check_extension.py <path>` | 构建 wheel、校验入口/语法/API 版本/manifest |
| 指南预算检查 | 根 | `make check-agent-guidance` | 约束 `AGENTS.md` 大小预算；新增 scoped AGENTS.md 需登记 `EXPECTED_GUIDANCE_PATHS` |
| 版本一致性 | 根 | `scripts/verify_versions.sh <ver>` | 四处版本字段一致 |

### 4.2 对应 CI 工作流（`.github/workflows/`）

- `backend-unit-tests.yml`、`backend-blocking-io-tests.yml`、`bundled-extension-tests.yml`、`backend-benchmark-tests.yml`
- `frontend-unit-tests.yml`、`e2e-tests.yml`、`replay-e2e.yml`、`lint-check.yml`
- `extension-package-check.yml`、`skill-review-ci.yml`、`verify-versions.yml`、`nightly.yaml`、`sandbox-image-smoke.yml`、`container.yaml`、`chart.yaml` 等

建议亲自打开几个 workflow，理解 CI 与本地命令如何对应（例如分片参数、哪些变更触发哪些 job、有没有额外环境变量）。

### 4.3 写测试必须遵守的规则（摘要自 `backend/tests/AGENTS.md`）

1. **走生产路径**：调用真实 graph/worker/repository/HTTP client，只替换最外层边界（模型响应、网络 transport、时钟）；不要自己 raise 预期错误或直接写结果。
2. **double 放在 SDK 之下**：假 HTTP transport 放在真实 vendor client 下面，验证 DeerFlow 发出的 payload；mock client 方法不算。
3. **回归测试必须在未修复代码上失败**；不要把已知 bug 写成预期行为，不要永久 xfail。
4. **断言结构而非文案**：解码后的 payload、存储行、metadata；不 assert `inspect.getsource` 或 prose；不依赖用户文案除非它是契约。
5. **回归用例进所属模块已有套件**，不新开 one-fix 文件；行为变更同步删除/更新旧测试。
6. **并发/时间**：用 event/barrier 同步，不用 sleep 或时间阈值；lease/expiry/scheduling 用受控时钟；所有资源在 `finally` 释放；worker 线程未处理 warning 当错误；注入的失败要断言确实触发。
7. **可移植性**：用 `support/` helper（`postgres`、`symlinks`、`shell`、`compose`）；POSIX-only 用 `os.name` 保护；fixture 显式编码与换行模式；不 import 其他测试私有 fixture。
8. **测试隔离**：脚本在临时 checkout 副本运行；不读开发者自己的 `config.yaml`/`.env`/runtime home。

### 4.4 学习任务

- 各找 3 个代表性测试文件精读：路由/鉴权、runtime 并发/lease、前端 stream-state 或消息合并，画出测试替身与断言的边界。
- 给自己改的第一处代码补一个回归测试，并验证它在改动前失败、改动后通过。
- 跑一次 `make test-blocking-io`，故意在某个异步路由里读文件观察失败（本地实验后还原，别提交）。

---

## 5. 生产部署专题

### 5.1 启动/部署模式全景

| 模式 | 命令 / 文件 | 特点 |
| --- | --- | --- |
| 本地开发 | `make dev`（`scripts/serve.sh --dev`） | Gateway uvicorn `--reload`（排除 `.deer-flow`/`sandbox`）+ Next dev + 本机 nginx；SQLite + memory bridge；无需 Docker |
| 本地生产 | `make start`（`scripts/serve.sh --prod`） | 前端构建后 `next start`/`pnpm preview`；Gateway 无 reload |
| 本地后台 | `make dev-daemon` / `make start-daemon` | nohup 后台，日志 `logs/*.log`；`make stop` 停止 |
| Docker 开发 | `make docker-init`（可选拉 sandbox 镜像）、`make docker-start` / `make docker-stop` | `docker/docker-compose-dev.yaml`，容器内热重载；nginx 暴露 2026 |
| Docker 生产 | `make up` / `make down` | `docker/docker-compose.yaml`；`docker/deploy.sh` 负责 `.env`/secrets/路径；多服务容器；可选 bundled Postgres（`DEER_FLOW_COMPOSE_POSTGRES=1`） |
| 多实例本地演练 | `make dev-multi` / `make dev-multi-check` / `make dev-multi-down` | 两个 Gateway 共享 Postgres + Redis + `DEER_FLOW_HOME`，自动启用 `database.backend: postgres`、`run_events.backend: db`、`run_ownership.heartbeat_enabled: true`、`stream_bridge.type: redis`；IM channel 默认禁用 |
| Helm / K8s | `deploy/helm/deer-flow/`（`Chart.yaml`、`values.yaml`、`templates/`、`README.md`） | 生产容器编排；`deployment.multi_instance: true` / `DEER_FLOW_MULTI_INSTANCE=1` 由副本数驱动启动门禁；可带 bundled Postgres/Redis；Ingress/nginx 路由与本地一致 |

### 5.2 生产部署必须理解的设计点

1. **Nginx 路由契约**：`/api/langgraph/*` 重写 → Gateway `/api/*`；`/api/*` → REST；`/*` → 前端。浏览器 WebSocket（browser live view）location 必须排在通用 threads location 之前；端口必须显式绑定地址（默认 loopback，生产暴露需配 TLS/认证/防火墙）。读 `docker/AGENTS.md`、`docs/agent-service-topology.md`、`docker/nginx/`。
2. **单 worker 与多实例前置条件**（`docs/guide/deployment.md`、`backend/docs/CONFIGURATION.md`）：
   - 默认 `GATEWAY_WORKERS=1`，浏览器控制/部分 tool 要求单进程；
   - 多 worker / 多实例必须：`database.backend: postgres`、`run_events.backend: db`、`run_ownership.heartbeat_enabled: true`、`stream_bridge.type: redis`（或 `DEER_FLOW_STREAM_BRIDGE_REDIS_URL`）、`deployment.multi_instance: true`/`DEER_FLOW_MULTI_INSTANCE=1`；scheduler 要 `scheduler.multi_instance: true`；sandbox ownership 视 provider 需 Redis 或共享存储；
   - 多实例共享凭据加密密钥 `DEER_FLOW_CREDENTIALS_KEY`（不共享则各自生成的 `DEER_FLOW_HOME/.credentials_key` 无法解密对方数据），需备份；
   - 启动门禁会拒绝不合法组合（如 SQLite + 多 worker、memory/jsonl 事件存储 + 多实例、未配置 redis 等）。
3. **Sandbox 模式**：
   - 默认 `LocalSandboxProvider`（网关本机文件系统，文件工具可用，bash 默认关闭）；
   - `AioSandboxProvider`（Docker 隔离，sandbox HTTP API 无认证，须注意端口绑定与 `DEER_FLOW_SANDBOX_BIND_HOST`）；
   - 云 provider（E2B、boxd、OpenSandbox、veFaaS、Tenki）、`provisioner` / K8s 模式（需 provisioner、`PROVISIONER_API_KEY`、Pod 镜像等）。
4. **配置与密钥管理**：
   - `.env` 不进仓库；`config.yaml` 里用 `$ENV_VAR` 引用；`config.yaml`/`extensions_config.json` 由 operator 管理；
   - `DEER_FLOW_CREDENTIALS_KEY`（Fernet，支持逗号分隔轮换；首把加密全部可解密；丢失即无法读取凭据）；
   - `BETTER_AUTH_SECRET`、`DEER_FLOW_INTERNAL_AUTH_TOKEN`（多 worker 共享内部认证）、`PROVISIONER_API_KEY`、`AUTH_TRUSTED_PROXIES`、`GATEWAY_CORS_ORIGINS`；
   - 首次启动先访问 `/setup` 创建 admin（未创建前不要暴露到网络）；`DEER_FLOW_AUTH_DISABLED=1` 仅用于本地可信环境。
5. **数据库与迁移**：
   - 空库启动自动 `create_all` + stamp head；已有库启动自动执行 Alembic upgrade；未知 revision/多 version 行等 fail closed（见 `docs/database-forward-revision-recovery.md`）；
   - SQLite 不忽略行级锁、仅单实例；生产多实例用 Postgres（`postgres` extra + `DATABASE_URL`），`database.postgres_schema` 统一 `search_path`；
   - 备份需同时包含 PG 数据与 `DEER_FLOW_HOME`（uploads/threads/memory/managed-models 的 catalog+key 等）。
6. **可观测性**：Gateway logs + `X-Trace-Id`/`deerflow_trace_id`；LangSmith / Langfuse / Monocle 通过环境变量；`make doctor`、`make support-bundle`（脱敏）；健康检查 `/health/ready` 会探 Redis stream bridge/provisioner；`docs/guide/observability.md`。
7. **版本与发布**：四处版本字段一致（`backend/pyproject.toml`、`backend/packages/harness/pyproject.toml`、`frontend/package.json`、`deploy/helm/deer-flow/Chart.yaml` 的 `version`/`appVersion`）；`scripts/bump_version.sh`、`scripts/verify_versions.sh`；镜像 UV_IMAGE 钉版本与 CI 一致（`backend/Dockerfile`）；`docker-compose.nightly.yaml` 等。
8. **安全默认值**：`docs/guide/security.md`、`README.md` 安全声明、`SECURITY.md`；默认绑定 loopback；Gateway admin 等价代码执行；外部系统/开发者消息不能由 run input 携带；`GATEWAY_ENABLE_DOCS=false` 可关闭 Swagger；生产启用 TLS/外层代理时注意 `AUTH_TRUSTED_PROXIES`（`X-Real-IP` 信任链）。

### 5.3 学习任务

- 精读 `docs/guide/deployment.md` + `docker/AGENTS.md` + `docker/docker-compose.yaml` / `docker-compose-dev.yaml` / `docker/deploy.sh` / `docker/nginx/` + `deploy/helm/deer-flow/values.yaml` 与 `README.md`。
- 画一张生产部署图（服务、端口、数据卷、网络、健康检查、密钥流）。
- 本地做一次 `make docker-start`（如果机器有 Docker；当前本机未装 Docker，可选装或只读文档/示例渲染 `helm template`）。至少完成一次 `make start` 本地生产模式验证。
- 写一份「上线前检查清单」笔记：密钥、数据库、Redis、sandbox 模式、备份、端口/代理/TLS、版本一致性、扩展来源、镜像版本、可观测性。

---

## 6. 第三方认证（Auth）专题

### 6.1 内置认证体系

文档：`backend/docs/AUTH_DESIGN.md`、`docs/guide/security.md`、`backend/app/gateway/auth/`、`auth_middleware.py`、`csrf_middleware.py`、`authz.py`、`internal_auth.py`、`stream_auth.py`、`backend/docs/API.md`。

- **本地账号**：`/setup` 首次创建 admin；登录后签发 DeerFlow JWT session cookie（HttpOnly）；数据按 `user_id` 隔离（threads/files/projects/memory 等）；密码修改、admin 用户管理、禁用账号、登录限流（`auth.local.throttle_storage: auto/db/memory`，多实例共享 DB 计数）。
- **CSRF**：浏览器请求带 CSRF 校验；无效 Bearer 一律 401 不回退 cookie；Bearer/PAT 请求跳过 CSRF 依赖上述规则。
- **权限模型**：`authz.py` 统一判定路由权限、模型使用、技能可见性；新权限需同步登记两个契约测试（`frontend/tests/e2e-real-backend/auth-disabled-contract.spec.ts`、`backend/tests/test_auth_me_permissions.py`）。
- **Personal Access Token (PAT)**：`/api/v1/auth/pats`，只对 allowlist 路由生效，按 scope 鉴权，属于长期令牌，和会话 cookie 分离。
- **本地免认证模式**：`DEER_FLOW_AUTH_DISABLED=1`（仅限本地可信环境；部分 local-only 能力如 computer_use 依赖此模式提示）。
- **内部认证**：`internal_auth.py` / `DEER_FLOW_INTERNAL_AUTH_TOKEN`，用于多 worker 内部调用/内部可信入口。

### 6.2 OIDC / SSO（第三方 IdP 登录）

文档：`backend/docs/SSO.md`、`backend/packages/harness/deerflow/config/auth_config.py`。

- 支持任何 OIDC 2.0 合规 provider：Keycloak、Google Workspace、Azure AD、Okta 等，无需为每个 IdP 改代码。
- 流程：Authorization Code + PKCE（S256）+ nonce 校验；state（provider、nonce、code_verifier、next）用 JWT secret 签名的 HttpOnly cookie 保存（无需服务端 session store/Redis）。
- 身份与安全：不自动按 email 关联已有本地账号（SSO 与本地账号独立，邮箱冲突返回 409）；默认要求 verified email；登录成功后创建 DeerFlow 自身 JWT session，OIDC provider token 不暴露给浏览器；SSO 用户的密码修改被后端拒绝（返回错误）。
- 配置结构（`config.yaml`）：

```yaml
auth:
  oidc:
    enabled: true
    providers:
      keycloak:                       # provider-id，任意唯一名
        display_name: Keycloak
        issuer: http://localhost:8080/realms/deerflow
        client_id: deerflow
        client_secret: $KEYCLOAK_CLIENT_SECRET
        redirect_uri: http://localhost:2026/api/v1/auth/callback/keycloak
        scopes: [openid, email, profile]
        # 可选：auto_create_users, require_verified_email, pkce_enabled, nonce_enabled,
        # token_endpoint_auth_method (client_secret_post/basic/none), 各 endpoint 覆盖等
```

- 密钥放 `.env`：`KEYCLOAK_CLIENT_SECRET=...`（`redirect_uri` 必须与 IdP 注册值完全一致；本地开发通过 `http://localhost:2026` 访问并让 `frontend_base_url` 留空）。
- 公开端点：
  - `GET /api/v1/auth/providers`：启用的 SSO provider 安全元数据
  - `GET /api/v1/auth/oauth/{provider}`：发起登录，重定向到 IdP（provider 不可达/错误返回 502）
  - `GET /api/v1/auth/callback/{provider}`：回调换 code、创建会话、重定向前端
  - 前端回调页：`/auth/callback`（成功后 `/auth/me` 确认，失败跳 `/login?error=sso_failed`）
- 本地 Keycloak 演练：按 `SSO.md` 用 Docker/Podman 启动 Keycloak（端口 8080），创建 realm/client/test user，配置 `config.yaml`，重启 `make dev` 验证登录与 SSO 账号限制（可写进笔记实验）。

### 6.3 其他第三方认证/授权入口

| 场景 | 机制 | 入口 / 文档 |
| --- | --- | --- |
| 模型 provider 使用 CLI 订阅登录（Claude Code / Codex） | OAuth token / credentials 文件（`CLAUDE_CODE_OAUTH_TOKEN`、`ANTHROPIC_AUTH_TOKEN`、`~/.codex/auth.json` 等） | `models/AGENTS.md`、`backend/docs/CONFIGURATION.md`、`models/credential_loader.py` |
| MCP 服务器用户 OAuth / per-user 凭据 | OAuth refresh token 加密存储、`user_auth`、agent grants 实时复核、个人 MCP 服务器需实时管理员权限 | `mcp/AGENTS.md`、`docs/guide/mcp.md`、`mcp_user_oauth.py`、`mcp_agent_auth.py` |
| GitHub App / Webhook 事件驱动 Agent | Webhook HMAC 校验（`GITHUB_WEBHOOK_SECRET`）、作者授权 allowlist/association；出站只记录日志，由 agent 调 GitHub 工具 | `backend/docs/GITHUB_AGENTS.md`、`routers/github_webhooks.py` |
| IM 渠道（飞书/Slack/Telegram/Discord/DingTalk 等） | 平台 bot 凭据 + DeerFlow 用户连接绑定（`/connect <code>`）；`channel_connections` 表存运行时配置（加密）；leader lease 选主 | `docs/guide/im-channels.md`、`backend/docs/IM_CHANNEL_CONNECTIONS.md`、`app/channels/` |
| Personal Access Token（脚本/外部客户端） | PAT scope + allowlist；`/api/v1/auth/pats` | `backend/docs/API.md` |
| 反向代理前置认证 | `AUTH_TRUSTED_PROXIES` 决定信任哪些代理的 `X-Real-IP`；SSO 走 OIDC；不要把无认证实例暴露公网 | `docs/guide/security.md`、`.env.example` |
| 自定义第三方认证/IdP | 通用 OIDC 优先（零代码）；非 OIDC 协议属于 core auth 边界（`AGENTS.md` 规定认证是少数应进 core 的领域），需要评估扩展钩子/独立方案 | `backend/app/gateway/auth/`、`backend/docs/AUTH_DESIGN.md` |

### 6.4 学习任务

- 精读 `AUTH_DESIGN.md` 与 `SSO.md`，画出 OIDC 时序图（浏览器/Gateway/IdP），标注 state/nonce/PKCE/cookie/JWT 各自存哪里。
- 本地用 Keycloak 容器实测一次 OIDC 登录（可选但强烈推荐），记录 `redirect_uri` 不匹配、邮箱冲突 409 等错误现象。
- 梳理「请求到达路由前经过哪些认证中间件」的调用顺序，并写 3 道自测题。

---

## 7. 特殊场景二次开发专题

### 7.1 决策树：先问「能不能配置/扩展解决」

```text
需求 → 改 config.yaml / .env 能解决？
     → 新建 Skill / MCP 能解决？
     → 做独立 extension（deerflow-extension-api）能解决？
     → 必须改 core？（仅 bug 修复、agent loop、memory、context compaction、auth 等）
```

主仓库 `AGENTS.md` 明确要求：**先评估 extension**；新扩展在独立仓库开发（先开 Extension proposal issue），不要把扩展包塞进主仓库；`plugins:` 是 operator-controlled code。

### 7.2 场景 → 方案对照表

| 需求场景 | 首选方案 | 主要入口/文件 | 必须注意的约束 / 具体做法 |
| --- | --- | --- | --- |
| 接入新模型 / OpenAI 兼容网关 / 本地 Ollama | 优先改 `config.yaml` 的 `models` | `config.example.yaml`、`backend/docs/CONFIGURATION.md`、`models/` | 需新 wire 行为（自定义序列化/推理契约/缓存）才改 `models/` 适配器；`create_chat_model` 是唯一入口；`ChatOpenAI` 用 `base_url`，`Patched*` 视类用 `api_base`；`reasoning.effort.path` 与残留 `reasoning_effort` 检查；敏感 key 用 `$ENV` |
| 新增业务技能（文档/流程/SOP） | 编写 Skill，放 `skills/custom/` 或分发 `.skill` | `skills/`、`docs/guide/skills-and-tools.md`、`skills/AGENTS.md` | `SKILL.md` + frontmatter 用唯一解析器；`allowed-tools` 不限制工具；SkillScan 离线扫描；不把密钥写进 skill；`required-secrets` 每次请求传入 |
| 接入外部系统工具 | MCP server 优先；其次扩展注册 tool | `docs/guide/mcp.md`、`backend/docs/MCP_SERVER.md`、`mcp/`、`examples/deerflow-extension-example` | MCP 凭据不回退他人；结果不内联 base64；stdio session 事件循环/domain 约束；扩展 tool 权限来自服务端，文本不授权 |
| 修改 agent 系统提示/行为偏好 | `lead_prompt_overlay`、自定义 Agent/SOUL、subagent prompt_overlay；必要时配置 middleware/扩展 middleware | `config.yaml`、`agents/AGENTS.md`、`agents/middlewares/`、`agents/lead_agent/prompt.py` | operator overlay 是字面文本不做模板；用户文本必须进净化后的 HumanMessage；middleware 顺序即行为，新增要声明 placement 并被 `IsolatedMiddleware` 隔离；改写消息打 provenance |
| 内容安全/审计/限流/PII 脱敏 | 优先内置配置：`guardrails`、`pii_redaction`、`loop_detection`、`read_before_write`、`hitl_approval`；自定义策略用 extension middleware | 对应 `config/*_config.py`、`backend/docs/GUARDRAILS.md`、`LOOP_DETECTION.md`、`middlewares/AGENTS.md` | 失败按结构分类不看文案；sandbox 审计不是安全边界；失败/取消要 drain；guardrail 决策用 `__` 前缀 server key 防伪造 |
| 长时任务/后台/定时执行 | 内置 `scheduler`（定时任务）、GitHub webhook、`batch_task`、扩展的 `AgentRuns` 工作流 | `docs/guide/scheduled-tasks.md`、`backend/docs/GITHUB_AGENTS.md`、`subagents/`、`examples/deerflow-extension-workflows` | 后台/无人交互运行自动拒绝审批/澄清；多实例 scheduler 需 `scheduler.multi_instance: true` + Postgres/Redis/heartbeat/`run_events.backend: db`；扩展工作流需持久化幂等/恢复，不能把 agent 成功当人工批准 |
| 记忆后端定制 / 外部记忆服务 | 内置 memory 配置（DeerMem 默认，mem0/honcho/openviking 可选）；新后端按契约实现 | `docs/guide/memory.md`、`agents/memory/AGENTS.md`、`backends/` | 身份解析 `resolve_runtime_user_id`；每个 fact 一 Markdown（DeerMem）；用户锁+revision；读策略覆盖所有读路径、未知策略 fail closed；不从 tool-call 内容提取记忆 |
| 新知识库/RAG 数据源 | 独立扩展注册 `registry.knowledge_provider` | `backend/docs/KNOWLEDGE.md`、`examples/deerflow-extension-weknora`、`lightrag`、`knowledge-management` | scope 准入/检索/格式化/citation 证据归核心；缺失绑定/非法选择/上游失败不能变无限制搜索；citation 快照保留发给模型的精确 excerpt；共享证据去重与预算 |
| 新 Sandbox 运行环境（云/容器/K8s） | 实现 `SandboxProvider` 或社区 provider 模式；必要时扩展 | `sandbox/AGENTS.md`、`community/*_sandbox/AGENTS.md`、`docs/guide/sandbox.md`、`docker/provisioner/` | 身份 `(user_id, thread_id)`+ `derive_sandbox_scope_token`；`get/get_scoped` 只读内存；所有权 lease fail closed；`build_sandbox_env()` 清凭据；下载边读限流；错误翻回虚拟路径 |
| 新 IM 平台接入 | 在 `app/channels/` 增加 provider（core 功能）或看是否有扩展渠道 | `app/channels/AGENTS.md`、`docs/guide/im-channels.md`、`IM_CHANNEL_CONNECTIONS.md` | 同步注册 service/provider/credential/config；共用事件循环须 `to_thread`/`_submit_threadsafe_coroutine`；流式文本白名单；`stop()` 可重试；owner/sender 分离；去重 key 在回复之后释放；多实例用 leader lease+SQL |
| 新前端页面/工作区插件 | 全栈插件契约（`ui_manifest.json`、`requestBackend`、Capability Center）；或主仓库前端改动 | `docs/full-stack-plugins.md`、`docs/capability-center.md`、`frontend/src/components/workspace/AGENTS.md`、`examples/deerflow-extension-bookmarks` | 浏览器字段白名单、JS 按内容 hash、插件 action 需认证 session；`src/components/ui` 与 `ai-elements` 不手改；Next 16 文档先读；不把凭据放 browser storage；长任务 CSV 解析放 worker |
| 扩展带自己的数据库表 | 扩展使用私有 `MetaData` + `table_prefix`（在 `plugins:` 记录） | `persistence/migrations/AGENTS.md`、`extensions/AGENTS.md` | 不要注册到 `deerflow.persistence.base.Base`；Gateway 注册前缀（含禁用/失败扩展），Alembic 进程从 config 读取且不 import 扩展代码；迁移 revision 按规则链到 head |
| 审批/人机协同/电脑控制 | `hitl_approval`（Ask/Auto/Full）、`computer_use`、clarification；工具审批卡片支持 allow/reject/edit/会话级 grant | `docs/guide/skills-and-tools.md`、`backend/docs/RUN_INTERACTION_POLICY.md`、`docs/guide/computer-use.md` | 审批默认关闭（启动警告）；无人交互自动拒绝；审批卡片须可回答（先清洗缺失/空/重复 tool-call ID）；根审批可跨重启持久化、子代理审批失效；授权不等于审批，guardrails/permissions 仍生效 |
| 多实例/高可用改造 | Postgres + Redis stream bridge + DB run events + heartbeat + `multi_instance`；sandbox ownership Redis/共享存储；credentials key 共享 | `docs/guide/deployment.md`、`backend/docs/CONFIGURATION.md`（multi-instance/local two-Gateway harness）、`config/run_ownership_config.py`、`config/stream_bridge_config.py` | 启动门禁拒绝不安全组合；`make dev-multi` 本地验证；scheduler/browser/IM 约束；Redis END Lua 事务、gap/replay 语义；备份 key 与数据 |
| 自定义认证/SSO 登录 | 通用 OIDC 配置（零代码）；非 OIDC 需评估 core auth 改动 | `backend/docs/SSO.md`、`config/auth_config.py`、`app/gateway/auth/`、`AUTH_DESIGN.md` | 认证属于 core 领域；PKCE/nonce/state；不做邮箱自动关联；verified email 默认要求；新权限双契约测试登记；不要把 IdP token 暴露浏览器 |

### 7.3 二次开发工程化流程（每次改动都走一遍）

1. **定位归属**：先查 `AGENTS.md`（含中文速查 003）确认目录规则、验证命令和红线。
2. **决定形态**：config / skill / MCP / extension / core 改动。
3. **读契约文档与测试**：对应 `docs/`、模块 `AGENTS.md`、已有测试文件。
4. **最小实现**：遵守分层和信任边界，不绕过检查（例如不要扩大范围、不静默降级、不重试写操作）。
5. **补回归测试**：放进所属模块已有测试套件；按「未修复前失败」验证。
6. **本地验证**：
   - 后端：`cd backend && make test && make test-blocking-io && make format`
   - 前端：`cd frontend && pnpm check && pnpm test`
   - 扩展：`uv run --project backend --no-sync python scripts/check_extension.py <path>` + `make extension-install` + 重启验证
7. **文档同步**：用户可见行为更新 `docs/guide/` 或 `backend/docs/`；README 只做索引链接。
8. **清理提交**：只 `git add` 明确文件；不提交 `config.yaml`、`.env`、`skills/custom/`、本地镜像改动（`backend/pyproject.toml`/`uv.lock`）与无关临时文件。

---

## 8. 六周学习排期（可按时间伸缩）

### 第 1 周：环境、架构地图与主调用链路

| 天 | 任务 | 产出 |
| --- | --- | --- |
| Day 1 | 完成 `make dev` 启动、`/setup` 注册 admin、发消息、上传文件、看产物、抓 SSE、看日志与 `backend/.deer-flow` | 一份「首次使用观察记录」 |
| Day 2 | 读 `README.md`、`docs/ARCHITECTURE.md`、`backend/docs/ARCHITECTURE.md`、`backend/README.md`、`backend/AGENTS.md`、`frontend/AGENTS.md` | `005-架构地图.md`（服务/分层/路由/关键目录图） |
| Day 3–4 | 按第 3 节链路读代码 + 打断点 + 抓包 + 读 `API.md`、`STREAMING.md`、`RUN_EVENT_STREAM.md`、`THREAD_LIFECYCLE.md` | `006-一次对话的完整调用链路.md`（时序图+关键函数+实验记录） |
| Day 5 | 精读网关/routers AGENTS 与相关测试；找一个路由测试和一个 runtime 测试读透 | 测试阅读笔记 + 能复述「一个线程一个写者」 |
| Day 6 | 读 `config/AGENTS.md`、`persistence/AGENTS.md`、`migrations/AGENTS.md`；查看 SQLite 表；实验 `log_level` 热重载 | 配置/持久化笔记 |
| Day 7 | 前端主链路：`frontend/src/AGENTS.md` + `core/threads/hooks.ts`、`core/api/api-client.ts`、`stream-state.ts`、`components/workspace/`；做一个小 UI 改动+测试 | 前端调用链路笔记 |

### 第 2 周：核心机制专题（每天 1 个专题，按上表 2.3 精读）

- **Middleware 与上下文压缩**：读 `middleware-execution-flow.md`、`summarization.md`、`GUARDRAILS.md`、`LOOP_DETECTION.md` + `agents/middlewares/` 与测试；画 middleware 顺序图（lead vs subagent、tool wrapper 嵌套）。
- **Subagents 与批处理**：读 `subagents.md`、`BATCH_CONTINUATION.md`、`subagents/AGENTS.md`、`app/subagent_batches/`；实验：让 agent 并行派发 `task`，观察 SSE 子代理事件与验收结果。
- **Memory / 上下文 / Task Continuity**：读 `memory.md`、`context.md`、`task-continuity.md`、`agents/memory/AGENTS.md`、`agents/task_continuity/AGENTS.md`；实验：多轮对话后检查 `.deer-flow` 中 facts/memory 文件与检索索引。
- **Sandbox 与工具**：读 `sandbox.md`、`sandbox/AGENTS.md`、`tools/AGENTS.md`、`FILE_UPLOAD.md`；实验：对比 LocalSandbox 与 AioSandbox（可选 Docker）虚拟路径、bash 工具默认行为；读 `community/aio_sandbox/AGENTS.md`。
- **MCP**：读 `mcp.md`、`MCP_SERVER.md`、`mcp/AGENTS.md`；配置/接入一个 stdio MCP server（如示例），观察工具发现、deferred schema、tool_search。
- **Models 与请求准入**：读 `models/AGENTS.md`、`CONFIGURATION.md` 模型/重试/准入章节；理解 reasoning 契约、paced retry、Claude prompt caching、managed models。
- **周末复盘**：把本周内容写成专题笔记，并做一次「白板讲解」：不看资料讲清一个专题的数据流与约束。

### 第 3 周：扩展开发专题

| 任务 | 说明 |
| --- | --- |
| 读契约 | `backend/packages/extension-api/`、`backend/docs/extension-agent-runs.md`、`extension-model-invocation.md`、`docs/full-stack-plugins.md`、`examples/README.md` |
| 读示例 | 精读 `examples/deerflow-extension-example`（后端工具/路由）与 `examples/deerflow-extension-bookmarks`（全栈：后端 + 前端插件），再看 `deerflow-extension-workflows` / `knowledge-*` 任一 |
| 校验与安装 | 跑 `scripts/check_extension.py examples/deerflow-extension-bookmarks`；复制示例到仓库外改包名/入口点；`make extension-install SOURCE=...`；重启 Gateway 在 UI 验证 |
| 自建扩展 | 在独立目录/仓库做一个最小扩展（建议：一个只读工具 + 一个设置读取；或一个全栈插件页面），写测试并过 checker |
| 文档与边界 | 整理「扩展能做什么/不能做什么/信任边界/owner-scoped/事务与重启」笔记 |

### 第 4 周：测试体系 + 生产部署 + 第三方认证

- **测试**：逐层精读测试规范；跑 `make test`（可先单个分片 `make test-shard SPLITS=8 GROUP=1`）、`make test-blocking-io`、前端 `pnpm check && pnpm test`；打开 `.github/workflows/` 对照 CI；给一个小改动补规范测试。
- **部署**：精读 `docs/guide/deployment.md`、`docker/AGENTS.md`、Compose 文件、`scripts/docker.sh`、`scripts/deploy.sh`、`deploy/helm/deer-flow/`、`docs/guide/security.md`；完成一次本地 `make start`（及有 Docker 时 `make docker-start`/`make up`）；写「生产上线检查清单」。
- **认证**：精读 `AUTH_DESIGN.md`、`SSO.md`；用 Keycloak 容器跑通 OIDC 登录（可选但推荐）；整理本地账号/SSO/PAT/MCP OAuth/GitHub webhook/IM 绑定/内部认证对照表。

### 第 5 周：特殊场景实战（选 2–3 个 mini-project）

按第 7 节对照表选 2–3 个最贴近你目标的场景做成可演示成果，例如：

1. **配置扩展类**：给本地 DeerFlow 接一个新模型 profile（带 context_window/thinking/pricing）+ 一个新 Skill + 一个 MCP server，验证 `make doctor` 与对话效果。
2. **代码扩展类**：改一个已有模块的小缺陷（如补充边界校验/修复错误处理），带回归测试与文档。
3. **认证/安全类**：在本地开发环境启用 OIDC SSO（Keycloak）并写配置指南；或启用 `hitl_approval` + `guardrails`/`pii_redaction` 观察审批与脱敏链路。
4. **插件类**：完成第 3 周扩展并加一个浏览器插件页面/Capability Center 展示项。
5. **多实例类**：安装 Docker 后跑 `make dev-multi` + `make dev-multi-check`，阅读启动门禁与 Redis stream bridge 行为。

### 第 6 周：Capstone（真实贡献级）

- 从 GitHub issues 找一个小 bug/feature 或自己发现的问题；
- 按 `AGENTS.md` 全流程：读目录规范 → 实现 → 回归测试（所属套件）→ 文档 → 全套验证 → 自审 diff → 提交 PR（或 fork 上演练完整 PR 描述）；
- 复盘：把「我如何定位问题/验证假设/写测试/避开边界」写成案例笔记。

---

## 9. 每周/每日执行模板

**每日（建议 2h）**
1. 10 分钟：写下今天的 1–3 个具体问题（不写「学习 runtime」，写「`reserve_thread_operation` 防止什么并发问题？」）。
2. 40 分钟：读对应文档 + 代码 + 测试（按调用链顺序）。
3. 40 分钟：动手实验（改配置/断点/抓包/小测试/写 demo）。
4. 20 分钟：记录笔记（结论 + 证据文件路径/命令输出 + 未解决问题）。
5. 10 分钟：用 3 个自测题考自己（可让 Claude Code 出题）。

**每个阶段笔记模板**

```markdown
# 00X - 专题名

## 一句话总结
## 架构/时序图（ASCII）
## 关键文件与函数（含路径:行号）
## 设计约束与原因（为什么这样设计，不这样会坏什么）
## 实验记录（命令、观察、输出）
## 自测题与答案
## 遗留问题 / 下一步
```

**资深 Agent 开发自测题（贯穿全程）**

1. 为什么 harness 不能 import `app`？违反后哪个测试会失败？
2. 为什么一个线程同一时间只能有一个写者？`RunManager.reserve_thread_operation()` 与 checkpoint 写入的关系？
3. 为什么创建 run 的请求不能重试，而读取 SSE 流可以重试？Idempotency-Key 的作用域为何是 owner+thread？
4. 为什么中间件顺序决定行为？输入净化为什么必须在最外层？model retry 时 hint/排队状态为什么必须放回？
5. 用户文本为什么永远不能获得框架权威？system channel 与 sanitized HumanMessage 的分工？
6. tool-call ID 为什么不能作为跨响应/跨 run 的唯一标识？
7. 阻塞 I/O 门禁检测什么？为什么 `except Exception` 会隐藏问题？
8. SSE replay gap 为什么不是 run 完成？前端应该怎么恢复？
9. 为什么本地默认 SQLite + memory bridge 足够，而多 worker 必须 Postgres + Redis + DB events + heartbeat？
10. 扩展为什么是「operator-controlled code」？`plugins:` 为什么不能由 API 写入？
11. OIDC 登录为什么不能按邮箱自动关联本地账号？PKCE/nonce/state 各防什么？
12. 新功能先问「能否做成 extension」——哪些属于 core 合理范围？（bug 修复、agent loop、memory、context compaction、auth）

---

## 10. 常见坑与红线（提前熟悉可少踩很多）

- **启动与停止**：用 `make dev`/`make gateway`，别裸跑 `uvicorn --reload`（运行期写 `.deer-flow`/`sandbox` 会触发重启）；改 `.py` 会中断正在执行的 run；后台模式在 Windows 可能需手动清理残留进程（见 002 笔记）。
- **环境/提交**：本地镜像源对 `backend/pyproject.toml`/`uv.lock` 的改动、`config.yaml`、`.env`、`skills/custom/` 不要提交；只 `git add` 明确路径。
- **配置**：启动期字段（`plugins`、`middlewares`、`mcp_tasks`、`scheduler.multi_instance` 等）需重启；`extensions_config.json` 不可靠手改并发写；`config_version` 用 `make config-upgrade` 合并。
- **测试**：不要用 sleep 同步；不要测试私有实现；不要在测试里读开发者真实配置文件/runtime home；Windows 上 POSIX marker 用 `os.name`。
- **扩展**：不要在模块级 import middleware 层；扩展失败必须隔离；不序列化 host capability；不把凭据暴露浏览器；安装后必须重启。
- **前端**：Next.js 16 有破坏性变更，先读 `node_modules/next/dist/docs/`；`src/components/ui/`、`src/components/ai-elements/` 是生成文件；stream gap 不能当 run 结束；创建 run 不重试。
- **安全**：Gateway admin 等于代码执行；默认只绑定 loopback；暴露到网络前完成首次 `/setup`、加 TLS/认证/防火墙；日志/错误不泄密；`sandbox HTTP API` 无认证，注意端口绑定。

---

## 11. 参考文档索引

| 主题 | 文档 |
| --- | --- |
| 总体架构 | [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md)、[backend/docs/ARCHITECTURE.md](../backend/docs/ARCHITECTURE.md)、[backend/README.md](../backend/README.md) |
| 配置 | [docs/guide/configuration.md](../docs/guide/configuration.md)、[backend/docs/CONFIGURATION.md](../backend/docs/CONFIGURATION.md) |
| 部署/上线 | [docs/guide/deployment.md](../docs/guide/deployment.md)、[docker/AGENTS.md](../docker/AGENTS.md)、[deploy/helm/deer-flow/README.md](../deploy/helm/deer-flow/README.md) |
| 安全/认证 | [docs/guide/security.md](../docs/guide/security.md)、[backend/docs/AUTH_DESIGN.md](../backend/docs/AUTH_DESIGN.md)、[backend/docs/SSO.md](../backend/docs/SSO.md) |
| API/客户端 | [backend/docs/API.md](../backend/docs/API.md)、[docs/guide/api-and-client.md](../docs/guide/api-and-client.md) |
| Run/Stream/交互 | [backend/docs/STREAMING.md](../backend/docs/STREAMING.md)、[RUN_EVENT_STREAM.md](../backend/docs/RUN_EVENT_STREAM.md)、[THREAD_LIFECYCLE.md](../backend/docs/THREAD_LIFECYCLE.md)、[RUN_INTERACTION_POLICY.md](../backend/docs/RUN_INTERACTION_POLICY.md)、[middleware-execution-flow.md](../backend/docs/middleware-execution-flow.md) |
| Agent 能力 | [docs/guide/skills-and-tools.md](../docs/guide/skills-and-tools.md)、[subagents.md](../docs/guide/subagents.md)、[memory.md](../docs/guide/memory.md)、[context.md](../docs/guide/context.md)、[sandbox.md](../docs/guide/sandbox.md)、[mcp.md](../docs/guide/mcp.md)、[knowledge-retrieval.md](../docs/guide/knowledge-retrieval.md) |
| 扩展 | [examples/README.md](../examples/README.md)、[backend/docs/extension-agent-runs.md](../backend/docs/extension-agent-runs.md)、[extension-model-invocation.md](../backend/docs/extension-model-invocation.md)、[docs/full-stack-plugins.md](../docs/full-stack-plugins.md) |
| 前端 | [frontend/AGENTS.md](../frontend/AGENTS.md)、[frontend/src/AGENTS.md](../frontend/src/AGENTS.md)、[frontend/DESIGN.md](../frontend/DESIGN.md)、[docs/guide/workspace.md](../docs/guide/workspace.md)、[docs/capability-center.md](../docs/capability-center.md) |
| 测试/CI | [backend/tests/AGENTS.md](../backend/tests/AGENTS.md)、[CONTRIBUTING.md](../CONTRIBUTING.md)、[.github/workflows/](../.github/workflows/) |
| 可观测 | [docs/guide/observability.md](../docs/guide/observability.md)、[backend/docs/TUI.md](../backend/docs/TUI.md)、[docs/guide/tui.md](../docs/guide/tui.md) |
| 学习配套 | [001 Makefile](001-makefile-入门与实战.md)、[002 本地环境配置](002-deer-flow-本地二次开发环境配置.md)、[003 AGENTS.md 中文导航](003-deer-flow-AGENTS-中文导航.md) |

---

## 补充（2026-12-24）：知识库/Auth 之后的后续学习路线与四周节奏

> 背景：已经完成本地环境搭建、项目整体架构/运行链路/测试/部署、Auth 配置与 OIDC 公司桥接、Knowledge/RAG 与百炼知识库接入方案的学习；对知识库和公司认证已掌握“如何配置、如何抉择、扩展机制大致怎么工作”，但两部分源码尚未系统深读。

关于知识库和公司认证，接下来建议做两件事：

1. **对这两部分源码做“够用即可”的针对性深读**（不用逐行通读，目标是能定位、能改、能排错、能讲清设计）；
2. **把主要精力转到 Agent 核心运行链**：runtime / agent 组装 / middleware / tools / subagents / 上下文与记忆 / 流式与持久化。这是转行 Agent 开发最核心、面试最常问、也最能拉开差距的部分。

### 一、知识库和 Auth 的源码要不要深读？要，但按目标读

#### 1. 知识库源码：重点读“契约 → 解析 → 工具 → 证据/引用 + 扩展加载”

建议阅读顺序：

| 顺序 | 文件/目录 | 要掌握的内容 |
| --- | --- | --- |
| 1 | `knowledge/contract.py` | `KnowledgeCapabilities`、`KnowledgeSource`、`RetrievalHit`、`RetrievalResult`、各 Provider Protocol（详见 [009 笔记](009-deerflow知识检索契约contract与Protocol详解.md)） |
| 2 | `knowledge/providers.py` | 能力投影、`validate_provider`、`resolve_knowledge_provider`、`search_provider`、scope 能力校验 |
| 3 | `knowledge/tools.py` | Agent 入口 `knowledge_search_tool`，运行时如何取 scope、调用 provider、包装错误 |
| 4 | `knowledge/sources.py` | 证据校验、`format_result`、citation 链接、预算裁剪、artifact |
| 5 | `knowledge_scope.py` + `app/gateway/routers/knowledge.py` + `knowledge_scope_admission.py` | 前端选库 scope 如何产生、校验、下发与恢复 |
| 6 | `extensions/registry.py` + `extensions/loader.py` + `extensions/manager.py` | `registry.knowledge_provider` 如何注册、扩展如何被安装/加载/回滚 |
| 7 | `community/ragflow/`、`community/lightrag/` | 两个内置适配器如何做请求、配置、scope、规范化、引用、错误处理（作为完整参考） |
| 8 | `examples/deerflow-extension-weknora/` | 完整扩展 provider 的工程结构、权限绑定、测试方式 |
| 9 | 相关测试 | 跑一下：`cd backend && python -m pytest tests -q -k "ragflow or lightrag or knowledge"` |

**验收标准（能做到就算过关）：**

- 从零写一个 search-only 的 `RetrievalProvider` 扩展并能通过 `check_extension.py` 安装；
- 能解释为什么 `KnowledgeSource.excerpt` 必须等于返回文本、为什么 scope 不可访问不能退化全库；
- 能定位 citation 不显示、选库不出现、扩展未加载这三类问题；
- 能讲清 RAGFlow（legacy tool + provider 兼容）和 LightRAG（tool-only）为什么不同。

**实操练习（最佳方式）：** 直接动手把 `deerflow-extension-bailian` 的 search-only 版本写出来（MockTransport 单测 + 本地 install + 用百炼真实检索接口验证），这比看更多代码更有价值。

#### 2. Auth 源码：围绕“一次登录 + 一次请求”两条线读

**登录线（OIDC）：**

- `app/gateway/routers/auth.py`：`/providers`、`/oauth/{provider}`、`/callback/{provider}`、`/login/local`、`/setup-status`、`/initialize`
- `app/gateway/auth/oidc.py`：discovery、authorization URL、token exchange、ID Token 验签、userinfo `sub` 校验
- `app/gateway/auth/oidc_state.py`：签名 state cookie（state/nonce/PKCE/next）
- `app/gateway/auth/user_provisioning.py`：`(provider, sub)` 查找、`email_verified`、域限制、409 邮箱冲突、`admin_emails`
- `app/gateway/auth/jwt.py`、`session_cookie.py`：DeerFlow 自己的会话 JWT/Cookie

**请求线（每次 API 请求）：**

- `app/gateway/auth_middleware.py`：fail-closed 白名单、JWT 验证、`token_version`、写入 `request.state` 与用户 ContextVar
- `app/gateway/csrf_middleware.py`：Double Submit Cookie + Origin 校验
- `app/gateway/authz.py`：路由/模型/技能/沙箱权限统一判定
- `app/gateway/auth/pat.py`：Personal Access Token 与 allowlist
- `internal_auth.py`：Internal Auth（`X-DeerFlow-Internal-Token` + owner）
- `app/gateway/auth/` 下 `local_provider.py`、`password.py`、`login_throttle.py`

**验收标准：**

- 能画出「浏览器 → nginx → 路由 → AuthMiddleware → CSRFMiddleware → ContextVar → repository/文件隔离」的时序；
- 能解释无效 Bearer 为什么不回退 cookie、为什么 OIDC 不能按邮箱自动关联、`token_version` 的作用；
- 能排查 401 / 403 / 409 / `sso_failed` / CSRF 失败；
- 跑通 `cd backend && python -m pytest tests -q -k "auth or oidc or csrf or login"`，并用 Keycloak 或公司桥接做过一遍登录。

> 不需要通读整个 `app/gateway/auth` 每个函数，但上面这些核心文件要能对着代码讲清楚；`docs/AUTH_DESIGN.md` / `SSO.md` 作为对照。

**建议时间：** 知识库源码 1–2 天，Auth 源码 1–2 天（你现在已有文档基础，主要是把文档映射回代码并做实验）。

---

### 二、接下来学什么：优先补 Agent 核心运行链

知识库和认证是“外设/治理”；真正决定你能否做 Agent 开发的是下面这条主线。按优先级：

#### 第 1 优先级：Agent Runtime 与一次 Run 的生命周期

目标：能画出并讲清一次对话从 Gateway 到模型、再到 SSE 的完整执行，并能改运行时行为。

阅读顺序：

1. `backend/docs/ARCHITECTURE.md`、`docs/ARCHITECTURE.md`（回顾）
2. `app/gateway/routers/thread_runs.py` / `runs.py`：run 创建、流式、等待、取消、输入、幂等
3. `runtime/runs/manager.py`：准入、`reserve_thread_operation`、lease/owner、取消/恢复
4. `runtime/runs/worker.py`：`run_agent`、RunContext、组装 agent、`graph.astream`、终态提交/清理
5. `runtime/stream_bridge/`、`runtime/events/`、`runtime/journal.py`：事件契约、重放/gap、内存/Redis 桥
6. `runtime/checkpointer/`、`thread_state.py`：checkpoint、分支/regenerate、ThreadState reducer
7. `agents/lead_agent/agent.py`（`make_lead_agent` / `assemble_lead_agent`）、`prompt.py`
8. `agents/middlewares/`：middleware 链顺序与职责
9. 相关测试：`tests -k "run or stream or checkpoint or run_manager or worker"`

**实验：**

- 抓一次 SSE，对照 `RUN_EVENT_STREAM.md` 列出事件顺序；
- 用 `backend/debug.py` 在 `run_agent`、middleware、`create_chat_model` 打断点；
- 取消 run、刷新断线重连，观察 `cancel`、gap/replay、终态清理；
- 读「一个线程一个写者」「lease fence」相关测试，尝试写一个小的回归测试或修一个小问题。

#### 第 2 优先级：Middleware 与上下文工程

- `agents/middlewares/AGENTS.md`、`backend/docs/middleware-execution-flow.md`、`summarization.md`、`GUARDRAILS.md`、`LOOP_DETECTION.md`
- 逐个看：输入净化、动态上下文/记忆注入、Summarization、HITL/工具审批、错误处理/重试、TodoList、Title、ViewImage、Clarification
- **实验**：用 `extensions.middlewares` 或扩展写一个简单 middleware（例如记录 tool call 耗时/加一条安全规则），跑单测并观察顺序影响；理解「为什么输入净化必须最外层」「重试为什么重入内部 wrapper」。

#### 第 3 优先级：Tools / Skills / MCP / Subagents / Sandbox

这些是把 Agent “落到真实业务”的关键，也和你的光伏项目直接相关：

- **Tools**：`tools/AGENTS.md`、`get_available_tools`、工具装配、`tool_search`/deferred schema、工具权限/approval
- **Skills**：`skills/AGENTS.md`、`SKILL.md` 加载/扫描/版本/技能脚本；写一个自定义 Skill
- **MCP**：`mcp/AGENTS.md`、会话池、凭据/OAuth、durable MCP tasks；接一个 MCP server 实验
- **Subagents**：`subagents/AGENTS.md`、`task` vs `batch_task`、验收检查（acceptance_checks）、父子 scope 继承
- **Sandbox**：`sandbox/AGENTS.md`、虚拟路径映射、lease、环境清洗；对比 LocalSandbox vs AioSandbox
- **实验**：写一个基于扩展的 tool（如把你的经营问数接口接进来），做一次 subagent 并行调用，观察 SSE 和验收结果。

#### 第 4 优先级：Memory / 上下文压缩 / Task Continuity

- `agents/memory/AGENTS.md`、`docs/guide/memory.md`、`docs/guide/context.md`、`backend/docs/summarization.md`
- DeerMem 存储/检索/注入，`DynamicContextMiddleware`，压缩时机，`task_continuity` 的历史检索与偏移语义
- **实验**：多轮长对话观察压缩触发，检查 `.deer-flow` 下 facts/memory 文件；写测试验证 `injection_enabled: false` 的边界。

#### 第 5 优先级：Persistence / 流式多实例 / 生产部署

- `persistence/AGENTS.md`、`migrations/AGENTS.md`、`config/AGENTS.md`
- `docs/guide/deployment.md`、`docs/guide/configuration.md`、`backend/docs/CONFIGURATION.md`
- PostgreSQL/Redis stream bridge、run_events/心跳/多实例、`make dev-multi`
- **实验**：本地 `make dev-multi`（装 Docker 后）验证跨实例行为；写一份部署/备份检查清单。

#### 第 6 优先级：Frontend 与全链路集成

- `frontend/src/AGENTS.md`、`core/threads/hooks.ts`、`core/api/api-client.ts`、`core/threads/stream-state.ts`、`components/workspace/AGENTS.md`
- 重点：thread 双身份、SSE 流消费、stream gap 重连、消息合并、消息渲染
- 若面向简历可做一个「新增前端面板/插件页面」小改动，配合扩展开发。

#### 第 7 优先级：测试、评测与可观测性

- `backend/tests/AGENTS.md`、`CONTRIBUTING.md`、`.github/workflows/`
- `docs/guide/observability.md`：`X-Trace-Id`、Langfuse/LangSmith、日志
- **实验**：为你改的功能补回归测试（走生产路径、用 MockTransport/受控时钟、不 sleep）；建黄金评测集，记录指标。

---

### 三、建议的四周节奏（接在当前进度后）

| 周次 | 重点 | 产出 |
| --- | --- | --- |
| 第 1 周 | 补知识库源码 + 写 `bailian` provider（search-only，MockTransport 测试、安装、引用验证） | 可运行的 `deerflow-extension-bailian` + 测试 |
| 第 2 周 | 补 Auth 源码（登录线 + 请求线）+ 跑相关测试/Keycloak 或公司桥接复现 | Auth 时序图 + 排错清单 |
| 第 3 周 | Runtime / Run 生命周期 / middleware 深读 + 一个小的运行时测试或修复 | 调用链路＋事件流笔记、一个小改动 |
| 第 4 周 | Tools/Skills/Subagents/Sandbox + 把经营问数/政策爬虫接成扩展工具 | 业务工具打通，形成简历项目的第一个完整 vertical slice |

之后进入 006 业务落地（政策问答 + 问数 → 商机评估），边做边补评测、部署与前端。

---

### 四、一句话总结

- **知识库和 Auth 要深读，但按“契约/流程/测试”读，目标是自己能写 provider、能排认证故障，不用逐行背源码；**
- **接下来最重要的是 Runtime/Agent 组装/Middleware 这条 Agent 核心链路**，其次 Tools/Skills/MCP/Subagents/Sandbox、Memory/上下文、持久化与流式、前端集成、测试评测；
- 学习方式继续保持「读一点 → 改一点 → 写测试 → 记笔记 → 做业务 demo」，避免只看不写。

---

## 补充（2026-12-29）：运行时骨架与治理机制专题——覆盖对照与推荐学习顺序

> 背景：已学完 001–032 号笔记（详见 [README](README.md)），对 community provider、sandbox、extensions、契约测试、pytest/CI 等已有系统笔记。下面给出待补专题的覆盖对照、源码核对版核心结论与修订后的学习顺序。**遇到二手总结时以源码、`AGENTS.md` 与测试为准。**

### 1. 已有笔记覆盖对照

| 专题 | 已有笔记 | 还缺什么（建议新写笔记） |
| --- | --- | --- |
| Harness / App 物理分层 | 025（设计理念）、026/028（扩展归属与包地图）、003（AGENTS 导航）、001/002 | 代码级依赖地图：harness/app 包依赖、`test_harness_boundary.py`、`harness/AGENTS.md`、`runtime/user_context.py` 等边界抽象 |
| `runtime/`（RunManager / Store / StreamBridge） | 012（一次完整 Run 链路）、022（Runtime 面试题：Run 状态机、ownership/lease、StreamBridge/SSE/gap、RunJournal/EventStore、checkpoint） | 源码走读：`runtime/AGENTS.md`、`runs/manager.py`、`runs/worker.py`、`stream_bridge/*`、`events/*`、`store/*`、`checkpointer/*`、`journal.py` |
| 中间件链与 Contributions | 012（链装配）、017（middleware/guardrail）、027 §5.1（Placement/锚点/注入/ordering/isolation 很详细）、003 | 当前真实 builder 的完整走读与 hook 执行语义（见下方「关键结论」） |
| Guardrails 独立治理 | 017 部分内容 | **明显缺口**：`GUARDRAILS.md`、`guardrails/*`、`authz/*`、`approvals/*`、sanitization/PII/safety 中间件的职责边界 |
| 记忆与摘要 | 022 问答提到记忆；007–010 是知识库（RAG）而非长期记忆子系统 | **明显缺口**：`agents/memory/AGENTS.md`、`docs/guide/memory.md`、`MemoryMiddleware`、`SummarizationMiddleware`、`MemoryManager` 与 backends（deermem 为主） |
| 可观测性（Tracing + Journal） | 022 有 RunJournal/EventStore 概念、030 讲过事件契约 | **明显缺口**：`tracing/{factory,metadata,monocle,sanitization}.py`、`runtime/journal.py`、`runtime/events/*`、token usage/budget 中间件 |
| 子 Agent 差异化挂载 & Reducer | 015（subagents）、022（runtime 问答） | 源码级对比 `build_lead_runtime_middlewares` vs `build_subagent_runtime_middlewares` vs `lead_agent/agent.py::build_middlewares`，以及 `agents/thread_state.py` 的 `Annotated[..., merge_*]` reducers |

### 2. 关键结论速记（源码核对版）

- **中间件链组成**：共享 `_build_runtime_middlewares()` 分三段构建（outer_wrappers / thread_hooks / tail）→ `build_lead_runtime_middlewares()`；Lead 在 `agents/lead_agent/agent.py::build_middlewares()` 追加 lead 专属中间件（TokenUsage、Summarization、Todo、ViewImage、SubagentLimit、RunInputReplan、TokenBudget、ContextBudget、TerminalResponse、ComputerTakeover、Clarification、RunInput 等），最后 `compose_with_extensions()` 合并扩展贡献。学习时关注 builder 顺序与 `extensions/ordering.py` 的不变量，不要记固定数量。
- **Clarification 位置**：注释约定 `ClarificationMiddleware` 应靠后（用于在模型触发澄清时拦截/移除同批其他工具调用），但之后仍可能按条件追加 `RunInputMiddleware` 和扩展贡献；其位置由 builder 顺序 + 语义锚点（`Placement`、`ordering.py`）约束。
- **扩展 Contributions 与 hook 语义**：贡献位置用 `Placement`（`MODEL_LOGICAL` / `MODEL_PHYSICAL` / `TOOL_VISIBLE` / `TOOL_RAW` / `STANDARD`）+ `AgentScope`；同一位置按 `(order, 注册顺序)` 排序，`order` 越小越在外层。`before_model`/`wrap_tool_call` 等是 LangChain middleware hook；`after_model`/`after_agent` 多为逆序派发，wrap hook 是“外层进入→内层→handler→原路返回”的洋葱模型，具体以 builder 注释、`extensions/{placement,injection,anchors,ordering,isolation}.py` 与测试（`test_extension_ordering.py`、`test_extension_placement_guarantees.py`、`test_extension_injection.py`）为准。
- **Store / 长期记忆 / 文件 / MCP 会话池各司其职**：`runtime/store` 是 LangGraph `BaseStore` 工厂（memory/sqlite/postgres），做命名空间键值存储；长期记忆在 `agents/memory/`（后端 deermem/honcho/mem0/noop/openviking 可插拔）；上传文件在 `uploads/`；Skill 存储/元数据在 `skills/`；MCP 缓存/会话池在 `mcp/cache.py`、`session_pool.py`。
- **StreamBridge**：负责 run 事件流分发、断线重连缓冲和多订阅者 fan-out；`stream_bridge.type=memory` 仅单进程，多 worker 部署需用 `redis`（Redis 端还处理 producer lease / END 恢复）。run 所有权/lease、HITL 审批状态各有独立模块与持久化。
- **Guardrails 职责**：当前 `deerflow/guardrails/` 是 **pre-tool-call 授权中间件**——`GuardrailMiddleware.wrap_tool_call` 调 `GuardrailProvider.evaluate`，返回 `GuardrailDecision(allow, reasons)`，默认 `fail_closed=True`（provider 异常阻断，可配 fail-open 放行并告警），内置 `AllowlistProvider`，可接授权 adapter/自定义/TypeSafe provider，并向 RunJournal 记录授权结果。输入/输出内容清洗在另外的中间件（`InputSanitizationMiddleware`、`ToolResultSanitizationMiddleware`、`PiiRedactionMiddleware`、`SafetyFinishReasonMiddleware`、`ModelLengthFinishReasonMiddleware` 等）；人工审批走 `approvals/` 与 HITL。
- **记忆系统**：`MemoryManager` 契约 backend-agnostic（不假设 facts 模型）；`MemoryMiddleware` 是顶层入口；DeerMem 使用 `.retrieval/` 下的 SQLite FTS5 检索适配器（默认，可换 custom factory 或禁用），facts 是 DeerMem 的存储模型，`scope == "project"` 出现在 DeerMem updater 逻辑中；其他后端（honcho/mem0/openviking/noop）实现不同。三层要分清：对话历史（State/Checkpointer）、上下文压缩（Summarization + durable context）、长期记忆（MemoryMiddleware → Manager → backend）。
- **主/子 Agent 差异化**：`build_subagent_runtime_middlewares` 传 `include_uploads=False`；summarization/todo 等 lead 专属中间件在 `agent.py` 追加；子代理也有自己的专属中间件（SkillActivation、ViewImage、MCP routing/deferred filter、LoopDetection、TokenBudget、ModelLength/Safety、DurableContext 等）。应直接对比两套 builder 源码与 `agents/thread_state.py` 中 `Annotated[..., merge_*]` reducers（sandbox/artifacts/todos/goal/viewed_images/delegations/skill_context/tool_artifacts 等）。
- **Harness/App 分界**：产品入口/HTTP/渠道/CRUD 归 App（`backend/app/`），与入口无关的运行时机制归 Harness（`backend/packages/harness/deerflow/`）；harness 不得 import app，由 `test_harness_boundary.py` 在 CI 强制。harness 内也有 `runtime/user_context.py`、`mcp_scope.py` 等与 HTTP 无关的用户上下文抽象。

### 3. 修订后的学习顺序

建议把「子 Agent 差异化挂载 + Reducer」放在中间件之后（与中间件链、ThreadState 强相关），并把每步与已有笔记衔接：

| 步骤 | 专题 | 已有笔记（先看） | 源码/文档 | 产出 |
| --- | --- | --- | --- | --- |
| 1 | **Harness / App 边界与包结构地图** | 025、026、028、003、`backend/AGENTS.md`、`harness/AGENTS.md` | `test_harness_boundary.py`、`packages/harness/pyproject.toml`、`runtime/user_context.py` | 一页依赖图 + “新功能写 harness 还是 app”判定清单 |
| 2 | **`runtime/` 骨架**（RunManager / worker / StreamBridge / Store / events / checkpointer / leases） | 012、022（先对照概念，避免重复） | `runtime/AGENTS.md`、`runs/manager.py`、`runs/worker.py`、`stream_bridge/{base,memory,redis}.py`、`events/*`、`store/*`、`checkpointer/*`、`journal.py` | 区分 State / Store / Journal & RunEventStore / 长期记忆 / 文件上传 / MCP 会话池；画一次 run 的模块调用图 |
| 3 | **中间件链：builder + 洋葱模型 + 扩展 Contributions** | 012、017、027 §5.1、003 | `tool_error_handling_middleware.py::_build_runtime_middlewares`/`build_lead_runtime_middlewares`/`build_subagent_runtime_middlewares`、`lead_agent/agent.py::build_middlewares`、`extensions/{placement,injection,anchors,ordering,isolation}.py`、`tests/test_extension_ordering.py`、`test_extension_placement_guarantees.py`、`test_extension_injection.py` | Lead/Subagent 中间件差集表 + hook 执行顺序图 + `Placement`/ordering 约束 |
| 4 | **子 Agent 差异化挂载 + Reducer 状态合并**（建议从原路线末尾提前） | 015、022 | 对比两套 builder 与 `agent.py` 追加项；`agents/thread_state.py` 的 `Annotated[..., merge_*]` reducers（sandbox/artifacts/todos/goal/viewed_images/delegations/skill_context/tool_artifacts 等） | “ThreadState 字段—Reducer 合并策略—谁写入”表 |
| 5 | **Guardrails / Authz / Approvals 治理层**（可与 6 互换） | 017 | `backend/docs/GUARDRAILS.md`、`guardrails/{provider,middleware,builtin}.py`、`authz/*`、`approvals/*`、`input_sanitization_middleware.py`/`tool_result_sanitization_middleware.py`/`pii_redaction_middleware.py`/`safety_finish_reason_middleware.py` | guardrails（工具调用前授权）vs approvals（HITL）vs sanitization/PII（内容清洗）vs safety finish reason 边界对照 |
| 6 | **记忆与摘要深层数据流** | 022 相关问答、007–010 背景 | `agents/memory/AGENTS.md`、`docs/guide/memory.md`、`memory_middleware.py`、`summarization_middleware.py`、`agents/memory/manager.py` 与 backends（deermem 为主，另看 honcho/mem0/openviking 的 README/config）；`memory/prescreen`、`memory/signals` 扩展点 | 区分对话历史（State/Checkpointer）、上下文压缩（Summarization + durable context）、长期记忆（MemoryMiddleware → Manager → backend，DeerMem Facts/FTS5/scope）；画数据流图 |
| 7 | **可观测性：Tracing + Runtime Journal + Token 计量**（放最后作为横切视角） | 022、030 | `tracing/AGENTS.md`、`tracing/{factory,metadata,monocle,sanitization}.py`、`runtime/journal.py`、`runtime/events/*`、`contracts/run_event_stream_contract.json`、token usage/budget 中间件、`docs/guide/observability.md` | 一次 run 的 “Trace span + Journal 事件 + SSE 帧”三线对照图 |

**顺序说明**：

- 第 1、2 步决定系统整体架构判断力，必须最前；
- 第 3 步（中间件）与第 4 步（子 Agent 差异 + Reducer）是同一层知识，连续学习能立刻互相验证，避免与前面的中间件/State 知识脱节；
- 第 5、6 步是建立在前述 hook/runtime 之上的治理与数据流专题，顺序可互换（安全优先先学 Guardrails，记忆质量优先先学 Memory）；
- 第 7 步可观测性横跨所有模块，放最后最容易把前面学到的 `run events`、`middleware`、`StreamBridge` 串成一张图。

### 4. 学习方式与验收标准（每个专题统一）

1. 先读对应 `AGENTS.md` + 相关笔记，梳理“设计约束与原因”；
2. 再读关键源码（按上表路径），用调试/测试验证（如 `uv run pytest tests -q -k "..."`）；
3. 每个专题至少产出一页笔记：架构/时序图（ASCII 或 Mermaid）、关键文件与函数（含路径:行号）、设计约束与反例、自测题；
4. 至少做一个最小实验/改一处代码并写测试，避免只看不写；
5. 遇到二手总结（包括本文旧补充）先回源码核对，以 `AGENTS.md` 与测试为准。

**专题建议笔记编号（供后续续写）**：

- `033` Harness/App 边界与包依赖地图
- `034` Runtime 骨架源码走读（RunManager/worker/StreamBridge/Store/events/checkpointer）
- `035` 中间件链 builder、洋葱执行顺序与扩展 Contributions
- `036` 子 Agent 差异化挂载与 ThreadState Reducer
- `037` Guardrails / Authz / Approvals / Sanitization 治理边界
- `038` 记忆系统与摘要数据流（含 DeerMem Facts/FTS5/scope 与可插拔后端）
- `039` 可观测性：Tracing、RunJournal/RunEventStore 与 Token 计量
