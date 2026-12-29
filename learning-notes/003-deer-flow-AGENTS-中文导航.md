# 003 - DeerFlow AGENTS.md 中文速查表（65 篇导航）

> 整理日期：2026-12-22。覆盖仓库内全部 65 个 `AGENTS.md`。本表是**导航与要点速记**，不是逐字翻译；规则冲突时以英文原文为准。上游更新后可以让 Claude Code 重新扫描并增量修订本文件。

## 怎么用这份速查表

- **Claude Code 加载机制**（本机 Claude Code 2.1.355）：
  - 根目录 `CLAUDE.md` 通过 `@AGENTS.md` 导入根规范；
  - `backend/CLAUDE.md`、`frontend/CLAUDE.md` 同理；
  - 其余 62 个子目录 `AGENTS.md` 在 Claude 读取该目录文件时按需自动加载（v2.1.277+，目录内不能有 CLAUDE.md 系列文件）。
- **改代码前**：读目标目录到仓库根路径上的所有 `AGENTS.md`；也可直接让 Claude Code「先读相关 AGENTS.md，用中文总结约束再动手」。
- **按任务快速定位**：

| 我要改什么 | 先读 |
| --- | --- |
| API 路由 / 鉴权 / run 生命周期 | [gateway](#gateway-与-routers)、[routers](#gateway-与-routers)、[runtime](#runtime) |
| Lead Agent、prompt、middleware 顺序 | [agents](#agents-与-lead-agent)、[middlewares](#middlewares) |
| 工具、Skill、Sandbox、MCP | [tools](#tools)、[skills-1](#harness-skills)、[sandbox](#sandbox)、[mcp](#mcp) |
| Subagent / 记忆 / 上下文压缩 | [subagents](#subagents)、[memory](#memory)、[task_continuity](#task_continuity) |
| 数据库表结构 / migration | [persistence](#persistence)、[migrations](#migrations) |
| 配置项 / 密钥 / 扩展加载 | [config](#config)、[extensions](#extensions) |
| 前端聊天 / 工作区 / 设置 | [frontend/src](#frontend-源码)、[workspace 组件](#workspace-组件)、[core/models](#coremodels) |
| 写扩展 | [examples/README](../examples/README.md) + 下面的 [示例扩展](#示例扩展) |
| 测试怎么写 | [backend/tests](#backendtests) |

---

## 顶层与全局

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [AGENTS.md](../AGENTS.md) | 项目总纲 | 服务拓扑（Nginx 2026 / Gateway 8001 / Frontend 3000 / Provisioner 8002）；**先评估能否做成 extension**；新扩展放独立仓库；扩展是 operator-controlled code，`plugins:` 只放 `config.yaml`，改动后重启 Gateway；行为变更补进所属模块已有测试套件；文档随改动更新到 `docs/guide/` 或 `backend/docs/`；四处版本号一致；`config.yaml`、`extensions_config.json` 不提交 |
| [backend/AGENTS.md](../backend/AGENTS.md) | 后端总纲 | **harness 永不 import `app`**（`test_harness_boundary.py` 强制）；用 `make dev`/`make gateway` 启动（裸 uvicorn --reload 会因运行期写文件重启）；根目录跑后端工具用 `uv run --no-sync --project backend`；`backend/` 内向 `uv run` 不加 `--no-sync`；Windows 测试的 POSIX marker 用 `os.name` 保护；schema 变更用 `make migrate-rev` |
| [docker/AGENTS.md](../docker/AGENTS.md) | Docker/nginx/provisioner | browser-stream WebSocket location 要放在通用 threads location 之前；端口必须显式绑定地址（默认 127.0.0.1）；dev `environment:` 优先级高于 `env_file`；root `PORT` 只影响 Docker 入口，不影响本地 3000 |
| [scripts/AGENTS.md](../scripts/AGENTS.md) | 根目录编排脚本 | Makefile 通过 `RUN_SHELL_SCRIPT` 调 `.sh`；宿主机 pnpm 走 `scripts/pnpm.py`（版本不匹配时回退 Corepack，无 Corepack 直接报错）；**绝不 source dotenv**，解析它；`deploy.sh` 让 Compose 解析 `.env`；`make clean` 会删运行数据目录；浏览器会话要求单 Gateway worker；`deploy_website.py` 只用标准库 |
| [skills/AGENTS.md](../skills/AGENTS.md) | Skills 目录 | `public/` 提交，`custom/` 本地忽略；`skill-reviewer/` 是只读评审器，waiver 只认 base revision 且 blocker 不可豁免；读 `SKILL.md` 用 `utf-8-sig`，写文本用 `utf-8`；技能脚本测试离线、mock HTTP；CLI 失败非零退出、stderr 诊断、stdout 输出结果 |

---

## Gateway 与 routers

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [backend/app/gateway/AGENTS.md](../backend/app/gateway/AGENTS.md) | FastAPI Gateway | 信任边界：server-owned run context 从 `body.context` 和 `body.config` 都剥离；拒绝客户端写 server-owned state（sandbox、thread data、viewed images、goal outcome）；thread_id 必须用 `deerflow.utils.thread_id` 校验；权限/模型/技能可见性决策统一走 `authz.py`；无效 Bearer 直接 401 不回退 cookie；**一个线程同时只能有一个写者**（`RunManager.reserve_thread_operation()` / `services.reserve_checkpoint_write()`）；多 worker 需 `run_events.backend: db`；Idempotency-Key 要按 owner+thread 作用域；run event 契约变更需同步 producer、`constants.py`、catalog、`contracts/run_event_stream_contract.json`、`docs/RUN_EVENT_STREAM.md`；关闭顺序：先 drain runs/extensions → MCP → sandbox；持久写入用 `run_drained_write` |
| [backend/app/gateway/routers/AGENTS.md](../backend/app/gateway/routers/AGENTS.md) | 路由处理器 | **先鉴权再做工作**（读凭据/解析上传/外部请求前）；5xx 返回固定文案，异常只写日志（防泄露主机路径）；事件循环上禁止阻塞调用，`get_app_config()` 和存储走 `asyncio.to_thread`；持久写入包 `run_drained_write`；目录响应只给展示字段，不泄露 provider 路径/凭据/原始配置；provenance（如 `ActionContext.interaction`）只从 session 取；配置不可读时跳过可选清理，不可当默认策略；导入不覆盖（重名 409）；出站请求有超时/大小限制、不跟随重定向、错误脱敏；路径般名字校验含 Windows 保留设备名 |
| [backend/app/channels/AGENTS.md](../backend/app/channels/AGENTS.md) | IM 渠道（飞书/Slack/Telegram/Discord/DingTalk 等） | 与 Gateway 共用事件循环，阻塞 SDK/文件 I/O/teardown 走 `asyncio.to_thread`，SDK 回调线程用 `_submit_threadsafe_coroutine()`；**流式文本用白名单**，只发 assistant 类型，避免泄露隐藏 HumanMessage；多 worker 用 leader lease + SQL 绑定；`stop()` 必须可重试且安全；先发最终回复再释放入站去重 key；owner 是 run `user_id`，`channel_user_id` 只放 runtime context（不可进 checkpointed configurable）；上传/产物同一存储 owner，输出路径走 `resolve_outputs_confined_path`；`/connect <code>` 在 allowlist 之前处理且 code 不回显；出站日志不含凭据/消息内容/响应体；新增 provider 同步注册 service/provider/credential/config |

---

## Harness 核心

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [backend/packages/harness/deerflow/AGENTS.md](../backend/packages/harness/deerflow/AGENTS.md) | harness 包根模块 | 请求 trace ID 是 `X-Trace-Id` / `deerflow_trace_id`（不是 Langfuse trace ID，也不是 run_id）；**ContextVar 是唯一来源**，每个入口先 bind，以「一个工作单元」为界，不要跨 poller loop；`DeerFlowClient.stream()` 每步 bind，不能跨 `yield`；每个 entry point 绑定后不要继承环境里的旧 ID；`DeerFlowClient` 镜像 Gateway route 必须返回同一 schema（加方法要更新 `TestGatewayConformance`）；客户端不删线程数据目录；环境变量都是字符串，传 SDK 前解析 boolean |
| [backend/packages/harness/deerflow/agents/AGENTS.md](../backend/packages/harness/deerflow/agents/AGENTS.md) | Agents / Lead Agent | `make_lead_agent(config)` 是 `langgraph.json` 公开入口，保持签名和裸 graph 返回类型；Gateway 调 `assemble_lead_agent`；**框架权威用 system channel，用户/模型可影响文本放净化后的 HumanMessage**；`lead_prompt_overlay` 是 operator 原文、不做模板格式化、不来自 run context；locale 是请求级 human data；reducer 规则不能改成普通覆盖（goal 保留、终态不降级）；`deerflow.agents`/`deerflow.subagents` 包根懒加载 |
| [backend/packages/harness/deerflow/agents/middlewares/AGENTS.md](../backend/packages/harness/deerflow/agents/middlewares/AGENTS.md) | 中间件链 | **顺序即行为**：第一个 middleware 是最外层 model wrapper，输入净化必须最前；lead/subagent 链故意不同，配置声明的 middleware 要显式 scope；工具 wrapper 嵌套顺序固定（receipt 包 auth/audit/write，progress 包 error handling）；模型重试会再次走内部 wrapper，排队 hint 要放回；model fallback 只用于 provider 故障；改写消息要打 `provenance_kwargs()`，改工具结果记 `append_tool_transform`；移除 tool call 用 `clone_ai_message_with_tool_calls`；**state/UI 保留原始结果**，模型投影按请求生成；改写历史要清 Responses API 的 chain ID；持久化元数据不可信；用户文本永远不能获得框架权威；失败分类看结构不看文案；授权身份来自服务端；sandbox 审计不是安全边界；tool-call id 只在单次响应内唯一（按 run+call id+AIMessage 配对）；压缩不保留 reasoning/媒体，PII 先脱敏，durable/dynamic context 分通道；I/O 离事件循环，取消后 drain |
| [backend/packages/harness/deerflow/agents/memory/AGENTS.md](../backend/packages/harness/deerflow/agents/memory/AGENTS.md) | 记忆系统 | 身份用 `resolve_runtime_user_id(runtime)`，排队时捕获身份；agent-scoped 需 backend 显式 `supports_agent_scoped_management`，否则 501；**tool-call 意图不是记忆**，checkpoint 消息永不修改；不良抽取输出逐条丢弃；确认计数需人类证据；淘汰统一走 `deermem/core/eviction.py`；DeerMem 中每个 fact 一个 Markdown，`memory.json` 只放摘要+revision；写用户锁+校验 revision（冲突 409）；不可读文件是 corruption 而非不存在；重建索引不遍历整个 runtime home；sidecar 不改 canonical 文件；远程 backend 读策略覆盖所有读路径、未知策略 fail closed，诊断脱敏，不按文本去重；`injection_enabled: false` 时完全移除注入块 |
| [backend/packages/harness/deerflow/agents/task_continuity/AGENTS.md](../backend/packages/harness/deerflow/agents/task_continuity/AGENTS.md) | 任务笔记与历史检索 | 并行笔记调用靠预留协调（reservation），不能在快照上锁；预留与执行用同一套参数解析；畸形兄弟调用不破坏有效 receipt；历史检索 role filter 只属于 `history_search`（`history_read` 无 role）；先过滤归档再排序，保留排名/来源/隔离；excerpt 是 0-based 半开字符偏移，`source_text[start:end] == excerpt`；同 ID 活跃文本优先于归档；无法精确匹配时返回开头并标记未匹配 |
| [backend/packages/harness/deerflow/runtime/AGENTS.md](../backend/packages/harness/deerflow/runtime/AGENTS.md) | 运行时核心 | replay gap 不等于 run 结束（报告 gap 并重载 state）；重连 cursor 视为不可信输入；Redis END 单个 Lua 事务；memory close 是 generation fence；checkpoint channel mode 进程内固定；只有 owning worker 能提交终态，lease 失效 fence 后续写入；终态清理必须完成；provider tool-call ID 不是 ownership ID（用服务端 execution ID）；`RunJournal` 只在其事件循环改；子代理 event batch 只在 `RunEventStoreNotCommittedError` 时重试；usage replay 只能丰富消息不能增删；JSONL event store 单进程、只按 LF 切分；goal synthesis 只读，Gateway 负责持久化；server-installed capabilities 按请求安装，客户端提供的副本拒绝 |
| [backend/packages/harness/deerflow/config/AGENTS.md](../backend/packages/harness/deerflow/config/AGENTS.md) | 配置加载 | 路径解析唯一入口 `AppConfig.resolve_config_path` / `ExtensionsConfig.resolve_config_path`；显式路径不存在即报错；每个请求通过 `get_app_config()` 读取（自动 reload），不要缓存到 `app.state` 或全局；异步路径读配置走 worker；新增启动期字段登记到 `STARTUP_ONLY_FIELDS`；reload 失败保留上次有效版本；`$NAME` 只在 load 时解析一次；运行中 run 保留自己的配置快照；`extensions_config.json` 读改写同时持进程锁+文件锁、原子替换；`plugins`/`middlewares` 只放 `config.yaml`；`DEER_FLOW_CREDENTIALS_KEY` 只来自环境；新加字段要更新 `config.example.yaml` 并考虑 raise `config_version` |
| [backend/packages/harness/deerflow/extensions/AGENTS.md](../backend/packages/harness/deerflow/extensions/AGENTS.md) | Python 扩展宿主 | 扩展代码拥有 Gateway 权限（可信但非沙箱），`plugins:` 只在启动时读且无在线写 API；必需插件加载失败停止启动，可选插件 fail-open 并诊断；安装/升级/删除是 pyproject+uv.lock+plugins 块+源码快照的单一事务（`.deer-flow/extension-manager.lock`），失败全回滚；本地目录安装为快照到 `backend/extensions/sources/`；只有 manager 更新 `backend/uv.lock`；每次变更需重启 Gateway；`extensions/` 位于 `agents/` 之下，不要在模块级 import middleware；`IsolatedMiddleware` 隔离失败，真取消透传；每个 run 一份扩展快照；assembly descriptor 指纹化模型/prompt/工具/middleware/策略；`AgentRuns` 句柄按插件命名空间隔离，不给全局 RunManager；`configuration_revision` 只返回 HMAC；全栈插件浏览器字段白名单、JS 按内容 hash 提供、action 需登录 |
| [backend/packages/harness/deerflow/models/AGENTS.md](../backend/packages/harness/deerflow/models/AGENTS.md) | 模型适配层 | `create_chat_model` 是唯一建模入口；`reasoning.effort.path` 是唯一序列化路径，残留 `reasoning_effort` 会被拒绝；别名只是展示元数据；请求准入 FIFO、跨线程/事件循环、单锁决策；本地 `AdmissionError` 永不重试；有准入的 paced model 只在中间件层重试；`Retry-After` 统一走 `utils.retry_after`；非空 tool-call ID 逐字节不变；空 `choices` 转 `EmptyModelResponseError`；流式终态错误不返回部分输出；Claude prompt caching 复制后再标记、thinking/redacted_thinking 不加 cache marker、OAuth betas 置前；CLI 凭据每次建模重读（兼容 BOM）；managed models 的加密 catalog+key 在 `runtime_home()/managed-models`，YAML 同名优先，只有可信管理员可创建/探测 |

---

## Harness 能力模块

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [backend/packages/harness/deerflow/tools/AGENTS.md](../backend/packages/harness/deerflow/tools/AGENTS.md) | 工具组装与内置工具 | 能力来自服务端而非对话/持久化消息（不要把 Gateway router import 进 harness）；文本永不授权动作；不同组装（subagent/bootstrap/embedded）工具列表不同；`setup_agent` 不写 agent 名会写部署级 `SOUL.md`，仅管理员可用；定时后台 run 无 clarification；**只有 `tool_search` 能提升 deferred schema**，正则搜索有预算、不用部分排名；超大工具描述不写日志；子代理循环拿不到 journal/event store；`skill_manage` 写 UTF-8 `newline=""` 并扫描将发布的字节；hostname 校验走 `url_safety`，异步经 `asyncio.to_thread`；ACP 排空 stderr、与进程退出竞速、超时外做 teardown、Windows spawn 前解析命令；`inspect_run_status` 快照不含消息/todo 文本；web search `time_range` 映射各 provider 不同 |
| [backend/packages/harness/deerflow/skills/AGENTS.md](../backend/packages/harness/deerflow/skills/AGENTS.md) | Skill 加载/扫描/演化 | 有 `SKILL.md` 的目录是包边界；`frontmatter.py` 是唯一 frontmatter 解析器；存储不缓存 catalog，prompt 层缓存由变更路由 reset；`allowed-tools` 只是兼容元数据、不限制工具；发布用同目录临时文件+replace；读写历史共享 `custom_skill_mutation` 锁；技能名是各平台目录名，创建时拒绝 Windows 保留名，读取/删除保持宽松；archive 安装坏包抛 `ValueError`（路由 400）；历史 JSONL 只按 LF 切分、整条记录加 LF 在 `locked_history_file` 下追加；SkillScan 确定性离线、规则正反用例都测；review core 只读不执行技能脚本、不 import app；`required-secrets` 只注入激活轮 bash 环境，不进消息/工具参数/checkpoint/日志，每次模型调用重算 |
| [backend/packages/harness/deerflow/subagents/AGENTS.md](../backend/packages/harness/deerflow/subagents/AGENTS.md) | 子代理与批处理 | 终态「首次写入胜出」；先清理再通知；取消下也要 drain 清理；cap 走 additive `stop_reason`（有可用结果仍是 completed）；判断模型失败读 middleware marker 而非文案；每个 batch item 一个执行 lease，每次写入校验 owner+active；持久化数据不持久化 live capability；PostgreSQL 锁顺序 parent 先于 item；组装后对 middleware tools 应用 name policy 并在 `create_agent` 前审计；子代理继承 scope 不继承消息历史；thinking 设置不继承；registry override 复制不修改 `BUILTIN_SUBAGENTS`；sandbox 按 task 派生 lease owner/command scope；验收在代码中判定（`acceptance_checks.py`），未验证是安全默认；「Tests passed」需完整统计且至少跑一个测试；按 message 配对结果（call ID 会复用）；知识来源随压缩保留 |
| [backend/packages/harness/deerflow/sandbox/AGENTS.md](../backend/packages/harness/deerflow/sandbox/AGENTS.md) | Sandbox 抽象与本机 provider | 虚拟路径 `/mnt/user-data/{workspace,uploads,outputs}`、`/mnt/skills`，只有 provider mount table 做映射；错误消息把 host 路径翻回虚拟路径；sandbox 身份 `(user_id, thread_id)`，`derive_sandbox_scope_token` 输出变更会导致容器孤儿；每次工具调用先过 `sandbox:execute` 鉴权；跨实例 ownership lease 与进程内 `SandboxLeaseManager` 两种 lease；`get()`/`get_scoped()` 不阻塞、只读内存；`build_sandbox_env()` 清除继承的凭据变量，新子进程都走它；网络审批需人类，无人交互自动拒绝；下载边读边限流（`sandbox/download.py`）；shell 命令需单独执行 provider；读只开普通文件（FIFO 会永久阻塞）；行尾是数据，`str_replace` 按文件行尾匹配；遍历不完整要报错；搜索根决定忽略规则；同路径写串行按 `(sandbox.id, path)` 作用域；新 provider 复用共享组件并设置 `marks_read_failures`/`ReadFailureText` |
| [backend/packages/harness/deerflow/uploads/AGENTS.md](../backend/packages/harness/deerflow/uploads/AGENTS.md) | 上传文件 | 新文件名永不覆盖已有上传（原子 no-replace link 是并发边界），冲突加后缀；先 stage 再 publish；源只捕获打开一次并复用；不复制源权限位到上传文件；publish 后再应用源时间戳；link 前后校验绑定打开的 staging fd；先校验目标路径再派生后缀；移除 capture 前完成转换 worker；`.part` 多硬链视为已发布别名立即清理，单个年轻 `.part` 保留；companion 归属看记录身份不看同名；legacy 身份 fail closed；列表扫描容忍消失文件，其他权限错误抛出；处理函数 FS 工作走 `utils.file_io.run_file_io` |
| [backend/packages/harness/deerflow/mcp/AGENTS.md](../backend/packages/harness/deerflow/mcp/AGENTS.md) | MCP 集成 | stdio session 属于单一事件循环+ownership domain（pool key 含 server/scope/loop/domain）；`loop.close()` 前 drain；删线程用 `close_thread_scope` 关闭所有 incarnation；staleness 用解析后配置内容签名而非 mtime；discovery 错误不触发第二次 discovery；`mcp_tasks` 启动时读取；凭据 header 大小写不敏感（`apply_header_overrides`），从 `request.runtime` 读 context；缺凭据失败不回退他人/部署凭据；OAuth store 只存加密 refresh token；agent grants 每次调用实时复核；结果不把 base64 放文本，`ResourceLink` 不转 file block；stdio 路径仅当在 thread user-data 树内才翻译；durable task 是数据库行，poll/cancel 受 control lease 保护；HTTP API 是不可信输入（含 admin），个人 MCP 私网需实时管理员权限，公网客户端 `trust_env=False` + DNS 审查 |
| [backend/packages/harness/deerflow/persistence/AGENTS.md](../backend/packages/harness/deerflow/persistence/AGENTS.md) | 持久化层 | 兼容 SQLite/PostgreSQL：JSON 列写用 `dumps_json_safe`（PG jsonb 拒绝 NaN/Infinity）；JSON 过滤三处语义一致；`BEGIN IMMEDIATE` 锁整个 SQLite，慢操作放事务外；SQLite 上 claim 先占写者；create-or-update 要抗两个首写者；schema search_path 一致；URL 规范化不丢认证/TLS 要求；仅有 SQLSTATE `3D000` 才创建数据库；bootstrap advisory lock 要轮询并 drain；扫描不授权，取锁后重查状态/过期时间（用 DB 时钟）；owned write 需 owner+活 lease；heartbeat store 显式声明 owner-fenced 方法；租约续期只改 expiry 不动 `updated_at`；定时任务重激活唯一入口 `ScheduledTaskRepository.update`；每任务最多一个 active occurrence；MCP 任务以 DB 为准，通知失败用独立计数；paused batch 只协调不推进 |
| [backend/packages/harness/deerflow/persistence/migrations/AGENTS.md](../backend/packages/harness/deerflow/persistence/migrations/AGENTS.md) | Alembic 迁移 | 每个 ORM 变更同一变更附 revision；接到当前 head（按 down_revision 链，不按数字前缀插队）；使用 `_helpers.py` 幂等 helper；新列默认 nullable 且无 server default（除非回填）；加唯一索引前先去重；fresh DB 路径的 guard 在 revision 与 metadata `after_create` 各装一次；没有 `make migrate`/`make migrate-stamp`（启动自动升级）；空库 `create_all` 后 stamp 到 head；未知 revision/空 version 表/多行 version 表阻止启动，不自动重 stamp；并发 Gateway 用 PG advisory lock 串行；扩展表由独立 MetaData + `table_prefix` 管理，Alembic 进程不 import 扩展代码 |
| [backend/packages/harness/deerflow/persistence/user/AGENTS.md](../backend/packages/harness/deerflow/persistence/user/AGENTS.md) | 用户偏好与 IM 通知 | 偏好按 user+key 一行，PATCH 单事务只写传入 key；只接受固定 UI 设置集合，不存 agent context/凭据；`X-Expected-User-Id` 是过期标签页保护不是鉴权；IM 通知表无 users 外键（owner 可为合成 `default`）；opt-out 与取消 pending outbox 在同一事务，再开启不复活已取消行 |
| [backend/packages/harness/deerflow/storage/AGENTS.md](../backend/packages/harness/deerflow/storage/AGENTS.md) | Blob 存储 | 默认关闭，`get_blob_store_if_enabled()` 返回 None 时保留本地路径逻辑；store 失败是操作失败，不静默降级；使用 checkpointed ref 前校验 kind/digest/size/content type；HTTP fallback 读取限定在已授权 thread 与精确虚拟路径并校验字节；改 root 需要迁移方案；backend 名/目录名/config 值一致，通过 `storage/backends/` + `STORE_CLASS` 发现；backend 只 import `BlobStore` 契约；读时校验 digest；原子 publish 并接受并发同内容写入；大小限制归 backend；sidecar 只是元数据不是引用计数、不负责 GC |
| [backend/packages/harness/deerflow/tracing/AGENTS.md](../backend/packages/harness/deerflow/tracing/AGENTS.md) | LangSmith / Langfuse / Monocle | 回调挂在 graph invocation 根而非 model（一 run 一 trace）；三个合并 trace metadata 的入口：run worker、`DeerFlowClient.stream`、subagent executor，新入口也要做；subagent trace 用父 `thread_id` 作 session；Langfuse 关闭时 `build_langfuse_trace_metadata()` 返回 `{}`；Monocle 是进程级 OTel `TracerProvider`，只在 Gateway lifespan 调用 setup；嵌入客户端/TUI 不自动 instrument；Monocle 忽略 `additional_kwargs`，需 guard；Monocle 与 Langfuse 共享全局 provider |
| [backend/packages/harness/deerflow/tui/AGENTS.md](../backend/packages/harness/deerflow/tui/AGENTS.md) | 终端 TUI | 逻辑放纯层（`view_state.reduce`、`runtime.translate`），`app.py` 只做 marshalling；`cli.py` 懒加载 client；assistant delta 按原样追加；provider 失败是带标记消息，headless 模式退出码 1；斜杠命令注册排除 agent 保留名；worker callback 校验 run identity+thread ID；中断 worker 在下一事件前继续流式输出，期间拒绝该线程新发送；run 期间切换线程双重拒绝；run worker 用 daemon thread 非 Textual worker；`persistence.py` 给 default user 写 `threads_meta` 行（best effort）；全部 DB 工作在一个长生命周期后台 loop；composer 历史返回 None 时不动光标/undo；斜杠参数保留空白 |
| [backend/packages/harness/deerflow/typesafe/AGENTS.md](../backend/packages/harness/deerflow/typesafe/AGENTS.md) | TypeSafe 客户端 | 传输/认证/重试/截止时间/解析/错误分类归本层，策略归各消费者；`sharing_key()` 含凭据指纹、连接、输入上限、传输身份；每评估一个 client，无缓存无 pool；请求级失败抛 `TypeSafeError`，问题级失败放 `AnswerSet.errors_by_question`；响应按字节上限读取且不解码非 identity `Content-Encoding`；deadline 覆盖 body 读取；HTTPX client 在事件循环外构造并在取消时关闭；凭据不出现在日志/错误/策略身份/repr，只比较 SHA-256 指纹；传输异常不链式保留原异常；dialect 只改 provider_label 与 endpoint_path |
| [backend/packages/harness/deerflow/utils/AGENTS.md](../backend/packages/harness/deerflow/utils/AGENTS.md) | 共享工具 | 原子发布用 `publish_bytes_atomically`，失败/丢弃临时文件用 `cleanup_failed_atomic_write`；不要读 umask 通过修改它；文件锁只在竞争时重试 `retry_until_locked`；所有平台拒绝 Windows 设备名（路径会跨平台）；`extended_length_path()` 只是拼写不是安全校验；模型/工具/agent 组装走 `assembly_io.run_assembly`；组装取消不得开始推理；agent factory 在准入前解析；文档转换总离循环且取消时 drain；消息内容可能是 None/str/list，用共享提取 helper；只剥离格式正确的 reasoning 标签；outline/preview 用 `utf-8-sig`；`http_policy.control_plane_trust_env` 决定代理继承（内网绕过，公网保留，无第三方 import）；`retry_after` 有界；`PortAllocator` 不探测 >65535 |
| [backend/scripts/benchmark/AGENTS.md](../backend/scripts/benchmark/AGENTS.md) | 基准测试脚本 | 数据集固定不可变 revision+SHA-256，路径由调用者给，benchmark 不下载数据；凭据/端点用命名环境变量，版本模型 ID/参数/prompt/重试/时钟/seed；固定时钟与确定性离线顺序并记录配置/manifest/prompt/dataset/git revision；公开原始结果只含 case ID/判定/分级/非敏感元数据；sandbox benchmark 用生产生命周期且清理失败要报错；内存对比分开报告原 thread 与 fresh thread；DeerMem 淘汰只比较 confidence 与 hybrid-v1；并发 benchmark 用独立进程 + 一次性 PG schema |
| [backend/tests/AGENTS.md](../backend/tests/AGENTS.md) | 后端测试规范 | 走生产路径，只替换最外层边界（模型响应/网络传输/时钟）；double 放在 SDK 之下；回归测试必须在未修复代码上失败；断言结构而非文案；回归用例进所属模块已有套件；测试脚本在临时 checkout 的副本运行，不读开发者 `config.yaml`/`.env`/runtime home；用 event/barrier 同步、受控时钟、`finally` 释放一切；worker 线程未处理 warning 当错误；注入失败必须证明触发；用 `support/` helper（postgres/symlinks/shell/compose）；POSIX-only 用 `os.name` 保护；fixture 显式换行模式与编码；不 import 其他测试私有 fixture（共享放 `support/` 或 `conftest.py`）；`blocking_io/` 的 `BlockingError` 是 `Exception` 子类，捕获 `Exception` 会隐藏它；新增 scoped AGENTS.md 要同步 `EXPECTED_GUIDANCE_PATHS` |

---

## Community providers

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [backend/packages/harness/deerflow/community/AGENTS.md](../backend/packages/harness/deerflow/community/AGENTS.md) | 社区 provider 通用规则 | 成功响应规范化前先校验结构（类型错误/空 list 语义不同）；**绝不把 raw payload 当 fallback**（绕过 result URL 检查）；结果 URL 用 `url_safety.safe_public_result_url`（IDNA 点号先规范化，返回原始 URL）；DeepSeek 引用配对 excerpt，校验 offset 并先 PII 脱敏；诊断只写畸形容器及类型，不含 query/URL/凭据/值；API key 走 `provider_credentials.resolve_api_key`；HTTPX client 在循环外构造；测试 patch provider 自己的 httpx 引用+离线 transport |
| [aio_sandbox/AGENTS.md](../backend/packages/harness/deerflow/community/aio_sandbox/AGENTS.md) | AIO 容器 sandbox | ownership lease 回答「谁回收」不是「谁可用」；store 双向 fail closed；delete marker 覆盖整个 stop；进程内排除靠 local teardown reservation+acquire epoch；`get()` 不做存储 I/O；只有确认不存在才退休记录；quarantine 绑定 container ID/Pod UID 且不会被清除；命令永不重试；持久 shell 是 PTY，fresh bash 加 `exec < /dev/null`；`read_file` 走下载路由（`/v1/file/read` 会篡改换行）；restricted 网络模式拒绝策略拒绝的 host 且不 DNS；approval 不重放；`shutdown()` 先关准入永不重开；Gateway 下不装 SIGTERM/SIGINT handler（lifespan 在 drain 后关闭）；readiness client 在循环外构造 |
| [boxd_sandbox/AGENTS.md](../backend/packages/harness/deerflow/community/boxd_sandbox/AGENTS.md) | boxd 机器 sandbox | 按 id 寻址不用 name；所有机器 `isolated=True`；停止的机器返回 conflict，可重启并重试文件调用但**永不重试 command**；每个 SDK 调用有 deadline，命令包 coreutils `timeout`（exit 124）；release copies 共享 deadline；failed-create cleanup 归 reaper/shutdown；`read_file` >100MB 抛 `EFBIG`，非 UTF-8 重抛 `UnicodeDecodeError`，其他返回标记 `ReadFailureText`；claim 决定取消 acquire 何时释放；sandbox ID 含 machine generation |
| [boxlite/AGENTS.md](../backend/packages/harness/deerflow/community/boxlite/AGENTS.md) | BoxLite provider | provider 拥有一个私有 asyncio loop，新/恢复 box 都在该 loop 上执行；不要用 greenlet sync SDK 或 `asyncio.run()` 处理 recovered handle；启动恢复只查找已有 box，不用 `reuse_existing=True` 创建；adapter 保持 `SimpleBox.exec` 语义（bytes、部分流失败、drain stdout/stderr）；SDK import 保持 lazy |
| [browser_automation/AGENTS.md](../backend/packages/harness/deerflow/community/browser_automation/AGENTS.md) | 浏览器自动化 | 页面文本是不可信远程内容，返回页面文本的工具必须加入 `_REMOTE_CONTENT_TOOL_NAMES`；SOCKS DNS 用专用有界 executor；自动进度帧 JPEG，`browser_screenshot` PNG；截图不覆盖 `outputs/` 已有文件（取第一个空编号）；context 拥有 cookies/存储，page 关闭后保留 context；managed-page 恢复先把页面置前再标 active |
| [ddg_search/AGENTS.md](../backend/packages/harness/deerflow/community/ddg_search/AGENTS.md) | DuckDuckGo 搜索 | 区分「搜索无结果」与「搜索未运行」三态；错误保留异常类型与消息供分类器读取；client 构造在同一 `try` 中；测试替换 `sys.modules["ddgs"]` 或用假 SDK；（若测试其它）必须调用真实 `web_search_tool` 与规范化路径，不 patch normalizer/输出 |
| [e2b_sandbox/AGENTS.md](../backend/packages/harness/deerflow/community/e2b_sandbox/AGENTS.md) | E2B sandbox | 新 VM 注册前从 Gateway 可见 `Paths` 恢复线程文件；复用 VM 保留现场，不重放持久文件；恢复失败丢弃 VM 并保持容量计费直到销毁确认；目录扫描失败传播，超限必报错不截断；拒绝 symlink 资源根；错误只报逻辑树不给 host 路径；VM 有两类锁 `timeout`/`ownership` 不可同时持有，锁顺序 thread→lifecycle→`_lock`；确认销毁失败保留 slot 但让出 turn；reuse 用独立池；shutdown 检查线程退出后才清注册表；文件搜索引用整个 `--include`、`grep --null`、只按 `\n` 切分；上传 deadline 协作式；skill 投影更新为临界区 |
| [groundroute/AGENTS.md](../backend/packages/harness/deerflow/community/groundroute/AGENTS.md) | GroundRoute 搜索 | 两个工具都是 coroutine 且用 `httpx.AsyncClient`（不要 sync client 占 executor 线程）；配置读取离事件循环；测试断言使用的 client factory；每次调用只读一次配置；`web_search` 返回结构化错误对象，`web_fetch` 返回 `Error: ...` 字符串 |
| [jina_ai/AGENTS.md](../backend/packages/harness/deerflow/community/jina_ai/AGENTS.md) | Jina web fetch | 默认不重试，单单调预算覆盖尝试+等待；只有带有效 `Retry-After` 的 429 才重试，认证/付费错误终止；响应上限按解码字节在保留块前计数；`request_admission.py` 进程级策略首次启用后冻结到重启；`_CleanupStream` 依赖 httpx 0.28 关闭顺序；诊断只发枚举/数字；`max_chars` 默认 4096，非法回落 4096，截断产生 notes 与 `deerflow_fetch_signals` artifact 元数据且不隐式启浏览器 |
| [opensandbox/AGENTS.md](../backend/packages/harness/deerflow/community/opensandbox/AGENTS.md) | OpenSandbox provider | 启动时校验 `use_server_proxy`/`secure_access`（布尔，null/missing 当 false，拒绝字符串）、resource 等字段；`thread_workspace` claim 名派生自 sandbox scope token 不用 raw thread id，创建前终止旧 holder；上传副本删除持线程上传锁；远端无法删除副本要退役不复用；命令 timeout 仅当 execd 证明（exit 124 规则）；skill view 签名安装前清、成功后设，安装中发布 `_installing_skill_views`；输出同步释放前镜像到 host、NUL 帧+base64、先检查别名冲突、独占临时文件+原子 replace、best effort |
| [ragflow/AGENTS.md](../backend/packages/harness/deerflow/community/ragflow/AGENTS.md) | RAGFlow 知识库 | 模型看 citation link，artifact 存证据快照；快照保留发给模型的精确 excerpt 并标截断，不重新拉取；预算按整条丢弃+omit 提示，不缩短已有 ID；省略计数计算得到不信任输入；source dialog 只读存储的线程消息，不加未鉴权代理；`knowledge_search()` 保持字符串 API；RAGFlow ID 语法在 client 请求前校验；选中文档分批校验，任一失败整个 scope 拒绝 |
| [serper/AGENTS.md](../backend/packages/harness/deerflow/community/serper/AGENTS.md) | Serper 搜索 | 域名过滤是选源不是 fetch 策略/事实校验，`site:` 尽力而为所以本地 URL host 过滤总执行，deny 优先 allow，不截断限制/不补结果/不放宽范围并报告剩余数；非法过滤或 endpoint 在 HTTP 前拒绝，日志不含配置值或查询；每次调用解析一次 endpoint+config 并跨重试复用；key 只放 `X-API-KEY`；默认不重试，单预算，重试 connect 失败/502/503/504 和带 hint 的 429 |
| [tavily/AGENTS.md](../backend/packages/harness/deerflow/community/tavily/AGENTS.md) | Tavily 搜索 | 无 key 时给 SDK 空字符串防它读 raw env；每个工具单次调用拥有 client，构造在线程中 shield，取消时等构造完成并在循环上关闭；域名过滤来自 `web_search` tool config，模型可见签名只有 `query`/`time_range`，显式空列表保留；非空 include 发 `include_domains_mode="filter"`；search 返回结构化错误、fetch 返回 `Error: ...`；测试用真实工具+真实 SDK+离线 transport |
| [vefaas_sandbox/AGENTS.md](../backend/packages/harness/deerflow/community/vefaas_sandbox/AGENTS.md) | veFaaS 云 sandbox | SigV4 用 raw `sk.encode("utf-8")`（不预加 AWS4/V4）；`get()`/`get_scoped()` 严格内存；`DescribeSandbox` 确认不存在才清 quarantine；输出镜像 teardown 期间保持 client/lease；传输前检查全量 listing 别名冲突；凭据用 `provider_credentials` helper；TOS mount 用 `derive_sandbox_scope_token` 不用 raw user/thread；pause/snapshot/resume 用 ownership lease fence；启动 precache 用后台 daemon thread 并由 `shutdown()` join |

---

## 前端

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [frontend/AGENTS.md](../frontend/AGENTS.md) | 前端总纲 | 文件名决定测试环境：`*.test.*` 跑 Node（逻辑），`*.dom.test.*` 跑 happy-dom（组件/hooks，慢约 3 倍）；用真实 React+DOM 测 effect 顺序/unmount/store 重渲染；动画放 Playwright；E2E 用 `page.route()` mock 后端；新权限要登记到 `tests/e2e-real-backend/auth-disabled-contract.spec.ts` 和 `backend/tests/test_auth_me_permissions.py`；public shares 在工作区 auth 布局之外；**`src/components/ui/` 和 `src/components/ai-elements/` 是生成代码**，不要手改；开发打包器是 webpack（`DEER_FLOW_DEV_BUNDLER=turbo` 仅诊断）；`cn()` 和 inline type import；`NEXT_PUBLIC_*` 默认不设；跨主机访问需 `DEER_FLOW_DEV_ALLOWED_ORIGINS`（否则 `/_next/*` 403 不 hydrate/登录失效）；Windows 绑 127.0.0.1；Next.js 16 有破坏性变更，写码前读 `node_modules/next/dist/docs/` |
| [frontend/src/AGENTS.md](../frontend/src/AGENTS.md) | 前端源码数据流 | 两个 thread 身份（display ID 与 SDK `threadId`），本地 turn 状态按展示对话 key；创建 run 不重试（只有首个 `POST /runs/stream` 关闭重试）；每个 LangGraph SDK client 的 `onRequest` 用 `withGatewaySession`；stream gap 不是 run 结束，重载持久 state 再 rejoin，不取消后端；不 rejoin 已完成 run；不支持的 stream mode 在请求前失败；stream 更新用 SDK `throttle: true`；render 中不放 timer；`onFinish` 异常要捕获；Queue/Steer 仅在 HTTP 409 且无 receipt 时释放；消息按 message ID 合并；一个消息两种渲染器顺序一致；tool 错误用结构化状态；tool 参数用 `stringArg` 防对象渲染崩溃；导出读所有持久页；server state 权威；preview 截断内容不能作为编辑基线；账户偏好按账户隔离，凭据不进 browser storage；外链过 `isSafeHref`/`UnsafeLink`；Knowledge 来源只来自 tool artifact；Maps 用 own properties；默认 Server Components；路径用 `pathOfThread()`；三个右侧面板共享一个 `ResizablePanelGroup`；composer 权限检查在 `InputBox.handleSubmit` |
| [frontend/src/components/workspace/AGENTS.md](../frontend/src/components/workspace/AGENTS.md) | 工作区组件 | 弹窗关闭中止其请求并忽略旧回调；**写操作不自动重试**；连接目标变更清空凭据草稿；线程删除 dialog 放虚拟列表外并保留快照/重试状态；项目记忆升级在有未保存修改时禁用；下载 handoff 不等于已保存；错误体按 unknown 解析；Capability Center 四状态（已安装/启用/已配置凭据/已授权验证）分开；provider 身份看 catalog 元数据不从显示名推断；catalog 源是 harness 的 `capabilities/builtin.json`；plugin 选择用安装 ID（`null`=全部，`[]`=无），只提交变更项；MCP secrets/原始设置只留管理员编辑器；插件图标只允许受限 PNG data URL，不渲染远程 URL/SVG；`pluginPages` 只列已启用运行时条目；sidebar `nav-registry.ts` 唯一入口，稳定 key 不重命名，布局由 `nav-layout.ts` 管；跨组拖拽保持两个 SortableContext 固定；composer 标签不授权、按 DOM 文本渲染、discovery 未完成不折叠、先提交 mention 文本再恢复焦点；artifact 改写状态存活于 panel 外，Markdown 改写先验证源区间；CSV 只在 worker 解析且显式记录分隔符；历史消息窗口与实时流分离 |
| [frontend/src/components/workspace/browser-view/AGENTS.md](../frontend/src/components/workspace/browser-view/AGENTS.md) | 浏览器实时视图 | 每次 socket 尝试有独立握手 deadline，超时退休并走有界 backoff；退休 attempt 回调无副作用；`closedReason` 只有 `handshake_timeout`/`connection_failed`；失败原因在重试期间保持可见，open/disable/thread 切换时清除 |
| [frontend/src/core/auth/AGENTS.md](../frontend/src/core/auth/AGENTS.md) | 前端认证状态 | `AuthProvider` 在 `QueryClientProvider` 外发布 query owner；owner 变化 remount 消费者、清缓存、取消旧 query；确认登出立即 unmount；仅 online 不认证；wakeup single-flight；`isLoading` 留在 effect deps；`account_disabled` 在三处映射为带原因登录跳转；登录 bounce 保留 path/query/fragment，用 `WorkspaceLoginRedirect` 不 `redirect()`；admin users 页用 `userSchema` 解析两个端点，只发 `{disabled}`；表单 trim email 不改密码 |
| [frontend/src/core/background-tasks/AGENTS.md](../frontend/src/core/background-tasks/AGENTS.md) | 后台任务查询 | 取消成功后先 await 精确 list 和 target detail query 取消，再写缓存，只 invalidate 精确 list；GET 传 TanStack Query `AbortSignal`，无 signal 调用者保持单参数 fetch；缓存顺序与 `core/memory` 一致 |
| [frontend/src/core/memory/AGENTS.md](../frontend/src/core/memory/AGENTS.md) | 记忆查询 | 成功 mutation 先取消精确 `["memory"]` query 再缓存响应，防止旧读取覆盖已确认编辑；用真实 `QueryClient` 测试 |
| [frontend/src/core/models/AGENTS.md](../frontend/src/core/models/AGENTS.md) | 模型目录 | 只显示已授权模型，最近选择按用户+浏览器存储；`reasoning.ts` 是 reasoning 契约唯一读取者（含旧 Gateway fallback）；effort 是开放字符串；required-thinking 模型不能解析为无思考模式；`management.ts` 只允许固定可编辑字段，YAML 条目只读；草稿凭据只在 editor state，不进 query cache/storage；provider 表单元数据来自后端；保存/切换后 invalidate admin catalog 与 `MODELS_QUERY_KEY`；静态 demo/非管理员不查管理 API，关闭编辑器中止探测并忽略晚到回调 |
| [frontend/tests/e2e/AGENTS.md](../frontend/tests/e2e/AGENTS.md) | Playwright E2E | 收集测试前安装 Office fixture 依赖（已迁至独立仓库的 `office-preview` 示例里 `npm ci --ignore-scripts`）；虚拟列表不要断言全部行挂载，先断言分页请求再滚动/过滤；消息顺序用单个原子 DOM 比较轮询；扩展目录计数跟随 `extensionCatalog.length` 并保留本地化断言 |

---

## 示例扩展（examples/）

> 注：当前仓库 `examples/` 仅保留 `deerflow-extension-example` 与 `deerflow-extension-bookmarks`；下表其余扩展示例已迁至独立仓库（链接已改为对应 GitHub 仓库，见 `examples/README.md` 的已发布扩展列表）。

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [deerflow-extension-agent-teams](https://github.com/deer-flow/deerflow-extension-agent-teams)（已迁至独立仓库） | Agent Teams 扩展 | 只 import `deerflow_extension_api` 和声明依赖，host 内部模块私有；API 版本在包依赖和 install marker 两处声明同步 raise；不序列化 host capability，不暴露 frozen input/resume payload；所有公开读写 owner-scoped；身份来自 Gateway stamped runtime identity；共享线程不共享 team；公共状态是任务数据不是共识/指令；stale writer 比 revision 同事务写；响应按 UTF-8 字节有界，cursor 锚定 record ID；先持久化输入和幂等 key 再 admission，未知结果保留所有权不重试；终态结果与 follow-up receipt 同事务；调度锁只用于簿记不跨 host 调用；thread 内顺序 first-unfinished-first；artifact 绑定认证成员的执行 job，重试复用捕获版本；PG 用专用 schema + 单 service-lock session，连接丢失失效并停止准入 |
| [deerflow-extension-knowledge-center](https://github.com/deer-flow/deerflow-extension-knowledge-center)（已迁至独立仓库） | Knowledge Center 示例 | 纯浏览器扩展，经 host `requestBackend` 访问平台，不 import host、不复制 Provider 逻辑、不在浏览器存凭据/内容；能力不等于授权/实际执行，不编造目录/task ID/百分比/trace；读在写前排序并可在写前失效；写不重试；外部文本用 `textContent`；每个资产更新 `ui_manifest.json` 并校验 wheel；遵循语义 token、系统 UI 字体、中英文案、375px 布局 |
| [deerflow-extension-knowledge-management](https://github.com/deer-flow/deerflow-extension-knowledge-management)（已迁至独立仓库） | Knowledge Management 示例 | 可选独立安装扩展；管理需对精确 user/base/operation 显式授权+host admin floor+上游授权，检索绑定不给写权限；身份来自 session，不接受客户端身份、不扩大选择、不跟随带凭据重定向、不回退其他凭据；变更前检查文档/base 成员；`routes_enabled: false` 保留 namespace 不挂路由/Provider；写不自动重试/清理；未知状态保持 unknown；WeKnora 映射钉死上游版本，parent-child base 拒绝 chunk size/overlap 覆盖；请求体不带凭据/模型/解析配置；本地凭据失败在 HTTP 前 503；日志只含异常类型/状态码/固定类别 |
| [deerflow-extension-knowledge-platform](https://github.com/deer-flow/deerflow-extension-knowledge-platform)（已迁至独立仓库） | Knowledge Platform 示例 | 分离平台连接/逻辑空间/上游租户；策略写需 host admin floor+平台写授权；space 路由管理请求还要 4 项检查（管理 namespace 授权、显式 space 成员、资源操作策略、Provider 对精确 user/base/operation 授权）；配置/默认值/引用不是授权，子集不超过祖先；不创建管理员、不接受客户端身份、不扩大过滤、不替换凭据、不重试变更；grants 不跨请求缓存，在一个 policy snapshot 内逐级解析祖先；Provider 工厂/配置仅 operator；FS/SQLite 离请求循环；Provider HTTP 调用期间不持有 DB 事务；SQLite 失败映射脱敏 503，重载策略后才重试；资源身份按 provider+connection+native base 限定 |
| [deerflow-extension-lightrag](https://github.com/deer-flow/deerflow-extension-lightrag)（已迁至独立仓库） | LightRAG 检索示例 | 实体/边摘要不是文档 excerpt，只通过 `source_id`→`chunk_id` 关联，不推断边/多跳，不用 `file_path` 当证据；拒绝非法 scope/缺失绑定/HTTP 错误/重定向，不用更宽凭据重试；共享证据 chunk 在第一处引用边前只输出一次，每条边指出证据在结果中的位置；命中上限时区分「省略」与「未检索」；SSL client 在事件循环外构造 |
| [deerflow-extension-weknora](https://github.com/deer-flow/deerflow-extension-weknora)（已迁至独立仓库） | WeKnora 只读示例 | 通过 `registry.knowledge_provider` 和公开 `deerflow.knowledge` 契约注册，核心负责 scope 准入/格式化/预算/citation；缺失绑定/非法选择/空 allowlist/上游失败永不变无限制搜索；搜索走 KB 绑定 endpoint 不扩大凭据，验证命中属于请求 base；`access_mode: users` 需精确 user ID，`authenticated` 需非空且等于 user ID 的 host 用户，不从默认/存储 ID/序列化 context 推断登录；共享检索不给管理权限；dataset ID 来自 endpoint+tenant+native base；畸形 total/detail 是 provider error；Wiki 搜索只覆盖已发布页并校验 base，拒绝文档过滤在 HTTP 前；只有成功空页才同 base 重试 keywords，非空 phrase 结果保持原样；搜索前校验选中文档，搜索后只校验返回命中，出错/取消 drain 兄弟任务 |
| [deerflow-extension-workflows](https://github.com/deer-flow/deerflow-extension-workflows)（已迁至独立仓库） | Script Workflow 扩展 | 只 import `deerflow_extension_api`、stdlib、声明的 QuickJS 依赖；生成脚本只在 worker 隔离 JS context 运行，不能传 host callable/capability/凭据/env，`Date`/随机不可用；parent kill+reap worker，IPC/存储/公开 payload 有界；不序列化 capability handle，不根据存储 user ID 重建权限，恢复需新认证 session；所有公开读写 owner-scoped；admission 前持久化子线程/输入消息/attempt/idempotency；超时或未知 admission 结果协调不重试，证明拒绝才释放容量；workflow cancel 是发给 supervisor 的信号，不取消 admission task；Agent 成功不等于人工批准，人工决定绑定输出 hash/step/attempt/session；thread 最新 state 不是不可变输出；supervisor outcome 在子任务和 fenced cleanup 完成前保持私有；不声称硬货币限制/冻结外部状态；replay 前持久化 bridge intent 与 response；重启后 replay 需认证恢复动作；捕获文件按 step+version 读取；兼容性检查含 worker source/supervisor source/engine version；SQLite 模式进程锁存活到 service 结束；PG 模式与 host 共享数据库/schema，全部 supervisor 写/文件捕获/子 admission/取消由 DB 时钟 lease epoch fence；lease 丢失只杀本地 worker；SQLite 写经重复取消 drain 后释放锁 |

---

## Skills 公共示例

| 文件 | 主题 | 关键约束速记 |
| --- | --- | --- |
| [skills/public/data-analysis/AGENTS.md](../skills/public/data-analysis/AGENTS.md) | data-analysis 技能 | 测试用真实 DuckDB，默认不下载 spatial 扩展；XLSX 集成测试需 `DEERFLOW_TEST_SPATIAL_DIRECTORY`；别名与 SQL 表名一起分配且不大小写重名，建表后才保留名字；路径/sheet 名绑定 SQL 值，生成标识符加引号；用户 SQL 不用正则改写，用 connection-local temp views（只读 cache 命中时也如此）；cache identity 含输入顺序/文件名/内容 digest，语义变更时 bump namespace version；`open_analysis_cache()` 私有目录构建→关 writer→只读重开→原子替换 manifest；复用前校验 manifest 与物理表；可能发布成功时保留 generation；无自动 GC/断电保证；缺 DuckDB/openpyxl 打印安装指引不自动安装；导出路径相对调用者 cwd；Markdown 转义表头/值、换行转 `<br>`；JSON 导出 DECIMAL 无损才写数字，嵌套值同规则，MAP 键先转换为 JSON 文本并检查重复，MAP 键类型可被 fetchall 合并时拒绝并提示 `map_entries`/CAST，重复列名拒绝，CSV/Markdown 保留重复；DuckDB 拒绝的 CSV 用 UTF-8 字节重查；CLI `ValueError` 变短 stderr+非零退出；导出目标不得引用输入文件（含符号/硬链接） |
| [skills/public/video-generation/AGENTS.md](../skills/public/video-generation/AGENTS.md) | video-generation 技能 | 统一扩展名→MIME 查询服务 Gemini/MiniMax/BytePlus，未知后缀报错含文件名和支持扩展名，不解码/转码；MIME 识别与 provider 接受格式分离；MiniMax/BytePlus 空分辨率/时长覆盖从请求省略，非法时长提交前报错；测试 mock HTTP 并检查请求元数据与精确输入字节，离线 fixture 清除所有 override 变量；`scripts/preflight.py` 只用 stdlib 且确定性，校验 6 段 beat-synced 文本格式，非法 `--image-count`/`--duration` 先拒绝；`scripts/stitch.sh` 用 POSIX bash 包 ffmpeg（Python 脚本不 subprocess 以符合 SkillScan）；validate 参数/片段/扩展名/工具后才建目录，写同目录临时目录并原子移动验证后输出 |

---

## 跨模块红线 Top 10

1. **harness 不 import `app`**（`test_harness_boundary.py`）。
2. **不要让阻塞 I/O 跑到事件循环上**；所有异步入口涉及文件/子进程/同步 SDK 都要配 `blocking_io` 测试。
3. **信任边界**：用户文本不能获得框架权威；server-owned context/state 不接受客户端；身份永远来自 session；写操作不自动重试；错误响应不泄露主机路径/凭据。
4. **一个线程一个写者**：run、checkpoint、artifact、branch、delete 共享持久化唯一约束 / lease fence。
5. **测试走生产路径**，只替换最外层边界；回归测试必须在未修复代码上失败。
6. **前端：server state 权威；生成组件不手改；写不重试；错误按 unknown 解析；不把凭据放 browser storage**。
7. **配置**：`config.yaml` 由 operator 拥有、`plugins`/`middlewares` 不进 API 可写文件；`extensions_config.json` 原子写+双锁；不提交 `config.yaml` / `extensions_config.json`。
8. **扩展优先**：新能力先评估 extension；扩展只在 `config.yaml` 的 `plugins:` 加载，安装/升级/删除后重启 Gateway。
9. **模式与取消**：取消要 drain；终态清理必须完成；锁不吃网络 I/O；错误分类看结构不看文案。
10. **文档与测试同步**：行为变更进所属模块测试套件；用户可见文档更新到 `docs/guide/` 或 `backend/docs/`；新增 scoped `AGENTS.md` 要同步 `EXPECTED_GUIDANCE_PATHS`。

## 常用验证命令速查

```bash
# 后端
cd backend
make test                  # 8 个离线分片
make test-blocking-io      # 严格阻塞 I/O 门禁
make test-bundled-extensions
make lint && make format
python -m pytest tests/path/test_x.py::test_name -q

# 根目录
make check-agent-guidance
make migrate-rev MSG="add foo column to runs"

# 前端
cd frontend
pnpm check                 # ESLint + tsc
pnpm test                  # Rstest
pnpm rstest run <pattern>
pnpm test:e2e              # Playwright
pnpm catalog:sync          # 改 capability catalog 后

# 技能测试
cd backend && python -m pytest tests/skills -q -k "data_analysis"

# 扩展
uv run --project backend --no-sync python scripts/check_extension.py D:\path\to\extension
make extension-install SOURCE=...
make extension-list
```

## 维护说明

- 本表是 2026-12-22 对仓库 65 个 `AGENTS.md` 的快照摘要。
- 上游更新后，可让 Claude Code 执行：「重新扫描所有 AGENTS.md，与本速查表对比，只更新变化或新增的条目」。
- 新增 `AGENTS.md` 时记得在 `backend/tests/test_agent_guidance_check.py` 的 `EXPECTED_GUIDANCE_PATHS` 登记路径（原规范要求），并同步更新本表。
