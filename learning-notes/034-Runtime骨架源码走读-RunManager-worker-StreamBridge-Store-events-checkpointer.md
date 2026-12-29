# 034 - Runtime 骨架源码走读：RunManager / worker / StreamBridge / Store / events / checkpointer

> 整理日期：2026-12-29。对应 [004 推荐学习顺序](004-deer-flow-资深agent开发者学习计划.md)中的 **034**（第 4 步：Agent Runtime 源码走读）。
> 目录：`backend/packages/harness/deerflow/runtime/`；权威文档：`runtime/AGENTS.md`、`backend/docs/runtime-guidance-details.md`、`backend/docs/STREAMING.md`、`backend/docs/RUN_EVENT_STREAM.md`、`backend/docs/checkpoint-retention-contract.md`、`docs/guide/agent-service-topology.md`。
> 前置笔记：012（一次完整 Run 链路）、022（Runtime 面试题）、033（Harness/App 边界）、030（事件流契约）。

---

## 目录

1. [Runtime 模块地图](#一runtime-模块地图)
2. [核心数据模型与状态](#二核心数据模型与状态)
3. [RunManager：准入、租约、取消与恢复](#三runmanager准入租约取消与恢复)
4. [worker.run_agent：一次 run 的执行流程](#四workerrun_agent一次-run-的执行流程)
5. [StreamBridge：生产者/消费者解耦与重连](#五streambridge生产者消费者解耦与重连)
6. [Store：LangGraph BaseStore，以及六类“状态/数据”的职责区分](#六storelanggraph-basestore以及六类状态数据的职责区分)
7. [Events / RunJournal / RunEventStore](#七events--runjournal--runeventstore)
8. [Checkpointer 与状态访问](#八checkpointer-与状态访问)
9. [一张图串起来：一次 Run 的生命周期](#九一张图串起来一次-run-的生命周期)
10. [关键不变量与常见陷阱](#十关键不变量与常见陷阱)
11. [实验清单与自测题（附参考答案）](#十一实验清单与自测题附参考答案)

---

## 一、Runtime 模块地图

`runtime/` 是 Harness 里负责“一次 run 如何被接纳、执行、流式输出、持久化、恢复”的骨架层：

| 子目录 / 文件 | 职责 |
| --- | --- |
| `runs/manager.py` | `RunManager`：内存 run 注册表 + 可选 `RunStore` 持久化；准入（`create_or_reject` / `reserve_thread_operation`）、启动状态转换（`try_start`）、lease/heartbeat、取消（`cancel` / `cancel_with_reason`）、孤儿恢复、终态提交屏障 |
| `runs/worker.py` | `run_agent()`：在 `asyncio.Task` 中运行 agent graph，通过 `StreamBridge` 发布事件、写 RunJournal/RunEventStore、处理取消/回滚/goal/HITL/交付校验、最终提交终态并清理 |
| `runs/schemas.py` | `RunStatus`、`ThreadOperationKind`、`DisconnectMode`、`PENDING_INPUT_RUN`、`EVIDENCE_ORIGINS`、`LatestRunStatus` 等状态/协议枚举 |
| `runs/store/` | `RunStore` 抽象（`base.py`）、`MemoryRunStore`（`memory.py`）；持久化 SQL 实现位于 `persistence/` 侧（由 App 注入） |
| `runs/inputs.py` / `runs/input_control.py` / `runs/stream_cleanup.py` / `runs/naming.py` | run 输入/输入审批、运行中输入控制、流关闭清理、root run 命名等辅助 |
| `stream_bridge/` | `StreamBridge` 契约（`base.py`）、`MemoryStreamBridge`、`RedisStreamBridge`、`make_stream_bridge` 工厂（`async_provider.py`）；生产者→SSE 消费者的解耦层 |
| `events/` | Run 事件目录（`catalog.py`）、事件生产者权威/ContextVar（`producer.py`）、终态发布与恢复（`terminal.py`）、证据（`evidence.py`）、消息身份/序号（`message_identity.py`、`message_seq.py`）、事件存储 `store/{base,memory,db,jsonl}.py` 与工厂 `store/__init__.py` |
| `store/` | LangGraph `BaseStore` 工厂：`provider.py`（同步单例/上下文管理器）、`async_provider.py`（异步上下文管理器 `make_store`），后端 memory/sqlite/postgres |
| `checkpointer/` | LangGraph Checkpointer 工厂：`provider.py`（同步）、`async_provider.py`（异步 `make_checkpointer`）、`run_owned_saver.py`（RunOwnedSaver 围栏）、`cached_saver.py`（CachedHistorySaver）、`seed.py`（首 checkpoint 原子发布）、`thread_spans.py`（按写序枚举线程） |
| `checkpoint_cache/` | checkpoint 历史缓存（memory / redis provider） |
| `journal.py` | `RunJournal`：LangChain CallbackHandler，把回调事件标准化为 `RunEvent` 写入 `RunEventStore`，并累计 token usage；还负责历史 seed 事件构造 |
| `checkpoint_mode.py` / `checkpoint_state.py` / `checkpoint_classification.py` / `checkpoint_history.py` | checkpoint 渠道模式（full/delta）、`CheckpointStateAccessor`、状态 schema 读写/分类/历史 |
| `goal.py` / `goal_progress.py` / `goal_synthesis.py` | 对话 goal 状态的读写、自动续跑评估、无进展计数、goal 综合 |
| `user_context.py` / `secret_context.py` / `client_context.py` | 用户 ContextVar/解析（`get_current_user`、`resolve_user_id`、`AUTO`）、密钥上下文、客户端上下文 |
| `context_keys.py` / `context_compaction.py` | 运行时上下文保留键（项目、agent 绑定、MCP、scheduler 等）、上下文压缩辅助 |
| `stream_modes.py` / `serialization.py` / `converters.py` | LangGraph stream_mode 规范化、序列化、消息转换 |
| `cancellation.py` / `keyed_lock.py` / `run_origin.py` | drain/shield 取消辅助、按 key 的异步锁表、run/thread 来源标记 |
| `assembly_evidence.py` / `visible_conversation.py` | 装配证据、可见对话投影 |
| `__init__.py` | 包标记 / re-export |

---

## 二、核心数据模型与状态

### 2.1 `RunStatus` 生命周期状态（`runs/schemas.py`）

| 状态 | 含义 |
| --- | --- |
| `pending` | 已创建、等待 worker 启动（可能已排队） |
| `running` | worker 已 `try_start`，执行中 |
| `success` | 正常完成（可能带 `stop_reason` 或等待审批的 pending input） |
| `waiting_for_input` | 触发 HITL/澄清/接管等，等待人类输入（可恢复） |
| `error` | 执行/启动失败 |
| `timeout` | 超时 |
| `interrupted` | 被取消（`interrupt` 或 `rollback` 后终态） |

终态集合：`success / error / timeout / interrupted / waiting_for_input`（见 `SETTLED_TOKEN_RUN_STATUSES`）。

### 2.2 `ThreadOperationKind`：线程级独占准入

同一个 thread 同时只允许一个改变状态的操作：

- `run`（普通 run，通过 `create_or_reject()`）
- `checkpoint_write`（如 goal 清理/写入、回滚后的标题等）
- `artifact_write`、`artifact_archive`
- `branch`（创建分支）
- `delete`（删除线程）

非 `run` 操作通过 `RunManager.reserve_thread_operation(thread_id, kind=...)` 申请一个短生命周期的 pending 行，与 `create_or_reject` 使用**同一个持久化唯一约束**，从而在跨 Gateway worker 下封住竞态。

### 2.3 `RunRecord`（内存记录，`runs/manager.py`）

`RunRecord` 是单个 run 的可变内存记录，字段可分为：

- 身份：`run_id`、`thread_id`、`assistant_id`、`operation_kind`、`user_id`、`owner_worker_id`、`run_incarnation`、`producer_epoch`、`idempotency_key`/`idempotency_request`；
- 生命周期：`status`、`abort_event`、`abort_action`、`task`、`start_lock`、`created_at`/`updated_at`、`model_name`、`error`、`stop_reason`；
- 策略：`on_disconnect`（`cancel` / `continue`）、`multitask_strategy`（默认 `reject`）、`coordination_shutdown`；
- 检索/展示：`metadata`、`kwargs`、`first_human_message`、`last_ai_message`、`message_count`、`total_*_tokens`、`token_usage_by_model`；
- 终态一致性与租约：`lease_expires_at`、`ownership_lost`、`finalizing`、`terminal_status_persisted`、`terminal_commit_pending`、`rollback_finalization_pending`、`terminal_commit_proof`、`terminal_status_revision`、`paused_worker_terminal_proof`；
- 其他：`final_checkpoint_id`、`human_input_request`、`goal_verdict`、`evidence_origin`/`evidence_agent_id`、`evicted`、`store_only`、`scheduled_goal_cleanup_pending`、`finalizing` 等。

> 读源码时注意：内存里的 `_runs: dict[run_id, RunRecord]` 与 `_runs_by_thread` 二级索引**在同一把 `_lock` 下同步修改**，没有 `await` 夹在中间，保证按 thread 查询 O(runs-in-thread) 且一致。

### 2.4 `DisconnectMode`

SSE 消费者断开时的行为：`cancel`（取消 run）或 `continue`（后台继续跑，消费端之后可重连/读历史）。由 run 创建参数 `on_disconnect` 决定（默认 `cancel`）。

### 2.5 `RunContext`（`runs/worker.py`）

`run_agent()` 的基础设施依赖被打包成 `RunContext`：`checkpointer`、`store`、`event_store`、`run_events_config`、`thread_store`、`mcp_task_repo`、`approval_store`、`app_config`、`extensions`（扩展快照）、`checkpoint_channel_mode`（`full`/`delta`）、`checkpoint_snapshot_frequency`、`on_run_admitted`/`on_run_completed`、`conversation_reader`、`agent_runs`、`scheduler_capability`、`agent_mcp_authority`、`mcp_browser_user`、`scheduled_task_runtime`、`verify_artifacts` 等。App 在 `deps.py` 装配时注入这些对象。

### 2.6 事件记录（RunEvent）

`contracts/run_event_stream_contract.json`（见 030）定义记录 envelope 与类别；`events/catalog.py` 定义事件目录：

- `RunEventDefinition` 固定事件名 + category：`run.start`(trace)、`run.end`(outputs)、`run.error`(error)、`run.terminal`(trace)、`llm.human.input`(message)、`llm.ai.response`(message)、`llm.tool.result`(message)、`llm.error`(trace)、`context:memory`(context)、`subagent.start/step/end`(subagent)、`workspace_changes`(workspace) 等；
- 类别：`trace`、`message`、`outputs`、`error`、`middleware`、`context`、`subagent`、`workspace`；
- 还支持 pattern 事件（如 `middleware:*` 等动态事件模式）；
- `record_schema`、每个事件的 `content_schema`/`metadata_schema` 用来校验真实产生的事件（`test_run_event_stream_contract.py`）。

---

## 三、RunManager：准入、租约、取消与恢复

`RunManager` 的类注释：**“In-memory run registry with optional persistent RunStore backing. All mutations are protected by an asyncio lock.”**

### 3.1 并发控制结构

- `self._lock = asyncio.Lock()`：保护 `_runs` / `_runs_by_thread` / 终态屏障等注册表状态；
- `self._admission_locks = AsyncKeyedLockTable[str]()`：按 `thread_id` 的准入锁；
- `self._snapshot_locks = AsyncKeyedLockTable[str]()`：按 `run_id` 的持久化快照锁；
- `self._pending_admissions`：run 尚未插入 `_runs` 前的预注册表（让预分配 ID 的读者等待发布）；
- `self._pending_operation_releases`：已完成请求体但需重试释放的 operation 持有者账本；
- `_admission_scope(thread_id, run_id)` 组合了 run 预注册 + 线程准入锁；`_run_scope`/`_thread_registry_lock` 等组合锁保证“先拿线程准入，再拿全局注册表锁”。

### 3.2 准入（Admission）

| 方法 | 作用 |
| --- | --- |
| `create_or_reject(thread_id, assistant_id, ..., on_disconnect=DisconnectMode.cancel, metadata, kwargs, multitask_strategy="reject", user_id, evidence_origin, evidence_agent_id)` | **生产入口**：原子创建 pending run；若同 thread 已有活跃 run（或其他冲突）按策略拒绝/冲突；返回 `(record, outcome)`；支持幂等键（`RunIdempotencyConflict` 等） |
| `create(...)` | 非原子 `store.put` 创建；文档提示生产用 `create_or_reject`（并发可能得到裸 `IntegrityError`） |
| `reserve_thread_operation(thread_id, kind=...)` | 非 run 操作（checkpoint_write/artifact_write/branch/delete 等）的独占准入，内部 `_admit_thread_operation` + 生命周期释放账本 |
| `try_start(run_id)` | 把 `pending` 转 `running`（未取消才能成功，否则 `RunStartOutcome.cancelled`）；在持久化 store 下用 `start_run_with_outcome` 带 owner_worker_id 竞争；已 `interrupted` 会 ack 终态并设 abort_event；设 `record.owner_worker_id` 等 |
| `fail_start_if_pending(run_id)` | 启动前失败清理（pending → error） |
| `get` / `aget` / `list_by_thread` / `get_many_by_thread` / `list_successful_regenerate_sources` / `list_edit_replay_visibility` | 查询（用户隔离：`user_id=None` 单用户模式不过滤；有用户时按 owner 过滤） |

准入与持久化要点：

- **持久化快照**：创建/状态变化会把可序列化 metadata 通过 `RunStore` 写入（`_persist_to_store`、`set_status`、`persist_metadata` 等），`PersistenceRetryPolicy` 处理可重试的 SQLite busy/locked 等；唯一约束通过驱动原生错误码（PG `23505`、SQLite `SQLITE_CONSTRAINT_UNIQUE`）识别，不依赖错误文案；
- **终态提交屏障**：worker 在完成前先 `set_finalizing`，终态通过 `_persist_status` + terminal attempt/ack 屏障提交，确保只有一个 owner 写入终态、重试/并发取消不会互相覆盖；`terminal_commit_pending` 期间行仍保持 active、租约继续续期，直到终态确认为止；
- **孤儿恢复**：启动时和周期性调用 `reconcile_orphaned_inflight_runs(error=..., stop_reason="orphan_recovered"/...)`，把 lease 已过期且仍是 pending/running 的持久化 run 标为 error（`STARTUP_ORPHAN_RECOVERY_ERROR` / `LEASE_ORPHAN_RECOVERY_ERROR`）；lease 仍有效的跳过；每行用带 lease 条件的更新 claim，扫描只是优化，心跳续约会赢过恢复。恢复的终态还可能由 `RecoveryTerminalPublisher` 发布缺失的 END。

### 3.3 租约 / 心跳 / 所有权

- `run_ownership_config` 决定 `heartbeat_enabled`、续期间隔、lease/grace 秒数；
- `start_heartbeat()` 启动 `_heartbeat_loop` 后台任务（任务名 `deerflow-run-lease-heartbeat`）；停止时 `stop_heartbeat(timeout=5.0)` 有界排空 lease 检查和 Store I/O；
- `_heartbeat_loop` 对活跃 run 调用 `_renew_leases` → `_renew_one_lease`/`_renew_one_lease_locked`：更新 `lease_expires_at`，处理 store 返回的取消动作（`cancel_action`：durable cancel 由 owner 在心跳时执行）；失去 lease 时 `_mark_ownership_lost(record, reason=...)` 设置 `record.ownership_lost=True` 并 fence 本地记录；
- `owns_active_admission(record, reason=...)`：确认该 run/operation 仍拥有活跃准入——检查内存记录存在且未 `ownership_lost`、store 行 thread/user/owner_worker_id/status 匹配且（若启用心跳）`lease_expires_at > now`；失败会标记 ownership lost。用于：
  - `RunOwnedSaver` 每次写 checkpoint 前检查（详见第八节）；
  - worker 在终态提交/清理前检查；
- `_arm_lease_deadline` / `_lease_deadlines` / `_lease_checks` 等用于在本地对临近过期的 lease 启动监督任务（`_supervise_lease_task`），避免只依赖周期心跳；
- 单实例（无 store / `heartbeat_enabled=False`）时部分租约检查退化为本地检查；多实例依赖 Postgres 持久化 RunStore + 心跳租约。

### 3.4 取消语义（`cancel` / `cancel_with_reason`）

`action` 两种：

- `"interrupt"`：保留 checkpoint，run 终止为 `interrupted`；
- `"rollback"`：回滚到 run 开始前的 checkpoint（并可能重新写标题/清理 goal）。

行为按调用落到哪个 worker 分情况（文档字符串明确说明）：

- **命中当前 owner worker**：本地 `abort_event.set()` + 持久化状态；worker 的收尾流程执行取消/回滚；
- **非 owner（多 worker + heartbeat 开启）**：
  - lease 已过期（超过 grace）→ 当前 worker 接管并把 run 标为 `error`（认为 owner 已死）；
  - lease 仍有效 → 把 `cancel_action` durable 写入 store，owner 在下一次心跳 `_renew_one_lease` 时观察到并执行同样的本地 abort/finalization；
- **单 worker 模式**（`heartbeat_enabled=False`）下，store-only 且不在内存的 run 返回 `not_active_locally`（保留 409 行为）；`CancelOutcome` 枚举（如 `requested` / `not_cancellable` / `not_active_locally` 等）与 `RollbackRejection`（回滚请求被拒绝的原因）区分；
- 取消请求与终态写入之间有 `rollback_owner` 等一致性条件（见 `owns_active_admission` 中 `rollback_owned` 特例：状态为 interrupted + cancel_action=rollback + incarnation/producer_epoch 匹配的 run 仍允许 rollback 收尾）。

### 3.5 生命周期收尾与清理

- `mark_ownership_lost`、`update_run_completion`、`update_run_progress`、`update_finalizing_progress`、`persist_run_durations`、`set_finalizing`、`wait_for_prior_finalizing`、`has_later_run`/`has_later_started_run` 等支持 worker 与 API 查询/收尾；
- `cleanup()` / `discard_thread_runs()` / `_evict_completed_tail` 在延迟后驱逐完成 run；`shutdown()` 停止心跳、取消后台任务、排空。

---

## 四、worker.run_agent：一次 run 的执行流程

`async def run_agent(bridge, run_manager, record, *, ctx: RunContext, agent_factory, graph_input, config, thread_incarnation=..., stream_modes=None, stream_subgraphs=False, interrupt_before=None, interrupt_after=None, knowledge_scope=None)`

它把一次 run 的执行拆成多个阶段（按源码顺序梳理，含异常/取消分支）：

### 4.1 准备阶段

1. **基础设施装配**：从 `RunContext` 取出 checkpointer/store/event_store/run_events_config/thread_store/extensions；
2. **checkpoint 写围栏**：若 `checkpointer is not None and run_manager.heartbeat_enabled`，用 `RunOwnedSaver(checkpointer, run_manager, record)` 包装，保证 graph 每次 checkpoint 写都检查 active lease；
3. **扩展任务生命周期通知**：`notify_task_start(extensions, task_store, TaskInfo(...))`，创建 `ExtensionData("task")` 等（见 027/036）；
4. **预检/回滚点**：捕获 pre-run workspace snapshot、pre-run checkpoint identity（`RollbackPoint`）、预存在 message ids（避免旧 run 的 `deerflow_error_fallback` 标记污染本 run）；初始化失败关闭状态（`snapshot_capture_failed` 初始 True，防止在捕获前取消误删 checkpoint）；
5. **运行时上下文构建**：`_build_runtime_context` + `_install_runtime_context`（合并 `config.configurable`/`config.context`，写入 `thread_id`、`run_id`、server-owned keys 如 project pin、extension snapshot、conversation reader、scheduler capability、agent_runs、mcp browser user、knowledge scope 等；从 `configurable` 中移除客户端不能持有的 capability 键）；
6. **创建 RunJournal**：在 preflight 前就构造（注释说明：为保证每个终态 run 都能发 receipt，同时保持 `persist_completion` 边界）；传入 event_store、admitted messages、token tracking 等；
7. **装配 Agent**：通过 `agent_factory`（注入 AppConfig 能力的工厂，结果兼容 graph 或带 graph 的对象）构建 agent graph；记录装配证据（model name、assembly evidence）；
8. **订阅/发布**：按 `stream_modes` 规范化为 LangGraph stream modes（`stream_modes.py`，如 `messages`/`updates`/`values`/`custom` 等）与 `stream_subgraphs` 设置；准备 `_SubagentEventBuffer`、seq stamper、partial assistant response accumulator、large-file tool chunk batcher 等。

### 4.2 执行阶段

1. `graph.astream(input, config, stream_mode=..., subgraphs=...)`（worker 头部注释说明不使用 `events` mode，因为 gateway 要求同时产出 values 快照）；
2. 每个 stream item 经 `_compose_sse_event` / `_publish_stream_item` 转为 SSE 语义事件并 `await bridge.publish(run_id, event, data)`；消息用 `_MessageSeqStamper` 维护顺序和 message id；子代理事件先缓冲为 batch（`_SubagentEventBuffer`）再持久化（仅在 `RunEventStoreNotCommittedError` 时重试）；
3. **LangChain 回调 → RunJournal**：模型调用/工具结果/链事件进入 `RunJournal`（见第七节），由 journal 批量写入 `RunEventStore`；
4. **Goal 逻辑**：若 run 关联 goal，执行 goal 安装/进度观察（`goal_progress`）、完成后评估（`evaluate_goal_completion`）、必要时准备 continuation 输入触发下一轮；目标清理在终态提交前完成；`GoalEvaluationFormatError` 等错误重试策略受限；
5. **HITL / 等待输入**：遇到中断/审批请求，记录 `human_input_request`、发对应 streaming 事件、保持 `waiting_for_input` 语义；输入通过 `input_control` 处理；
6. **交付校验**：提取 outputs/workspace 变化（`produced_output_paths`），在需要时执行 `present_files` 交付约束（goal run 未呈现产出会 fail）；
7. **异常处理**：记录 `terminal_error_frame` / `run.error` 事件；`_build_error_fallback_message` 等保证错误可见；`GraphRecursionError` 转成固定 `_recursion_capped_message`；
8. **取消处理**：`abort_event` 触发 `_finish_cancellation`（取消 sandbox 执行租约、关闭 stream、按 `rollback` 或 `interrupt` 分支恢复/保留 checkpoint，回滚通过 `_rollback_to_pre_run_checkpoint`、必要时线性化 delta checkpoint 等）；
9. **定时任务/goal 清理**：恢复或结束 scheduled goal 的状态清理。

### 4.3 收尾阶段（finalization）

1. **持久化使用量/耗时/完成数据**：token usage 汇总写回 RunStore（`update_run_completion` / `persist_run_durations` 等）、model name、duration、消息统计、evidence sealing；
2. **交付与终态**：决定终态（`success` / `waiting_for_input` / `interrupted` / `timeout` / `error`），按 `terminal_commit_pending` 先将结果暂存、确认持久化后提交（只有 owner worker 能提交终态）；
3. **Journal 排空**：`RunJournal` flush/close 把所有缓冲事件写入 RunEventStore；失败 fail-open（记录器错误不拖垮 run）；`run.end` 不由 graph 回调发布，而是 **owner worker 在终态提交且 Journal drain 之后 publish 唯一权威的 `run.end`**（paused run 在恢复并 settle 前不发布）；Journal 只保留最新 root output；
4. **Stream 结束**：向 bridge `publish_end(run_id)`（SSE→END sentinel），终态清理（延迟/立即 cleanup stream、journal、graph 引用、sandbox lease 等）；
5. **扩展 task 停止通知**：`notify_task_stop(extensions, task_store, info, outcome)` 合并 task stats；
6. **删除引用/释放内存**：`_release_run_scoped_references`、`_drain_run_finalization` 处理宿主取消时的二次收尾；`record.task`、RunRecord 的延迟驱逐等；
7. **失败/取消安全**：最终清理在 `finally` 中，任何路径都尝试释放 run 级资源；`record.ownership_lost` 后不再做 durable 写。

> `RunJournal` 相关不变量（`runtime/AGENTS.md`）：
> - `RunJournal` 只能在其所属事件循环上修改；recorder 失败 fail-open，慢 recorder 不阻塞 tool state；
> - `run.end` 由 owner worker 发布，不是 graph callback；
> - 子代理事件批只在 `RunEventStoreNotCommittedError`（确定未提交）时重试；其他异常视为结果未知，禁止重放以免重复；
> - usage replay 只能丰富消息，不能增删消息；
> - 同 thread 的 event-store 变更共享一个 fence（asyncio 锁 + Postgres 锁）；
> - JSONL store 单进程、按 LF 分行；in-memory store 在准入时复制调用方内容；
> - 读取事件时带受信 user 身份，RunRecord 的 owner 与持久化行一致。

---

## 五、StreamBridge：生产者/消费者解耦与重连

### 5.1 抽象（`stream_bridge/base.py`）

`StreamBridge` 位于 **agent worker（producer）** 与 **SSE endpoint（consumer）** 之间，对齐 LangGraph Platform 的 Queue + StreamManager 架构：

- `StreamEvent(id, event, data)`：`id` 单调递增，用作 SSE `id:` 字段支持 `Last-Event-ID` 重连；`event` 是 SSE 事件名（如 `metadata`/`updates`/`events`/`error`/`end`）；`data` 为可 JSON 序列化负载；
- `StreamGap(requested_event_id, earliest_available_event_id, latest_available_event_id)`：订阅游标已被淘汰，无法完整重放——**不能当作 run 完成**，调用方应报告 gap 并重新加载持久 state；
- 哨兵：`HEARTBEAT_SENTINEL`（`event="__heartbeat__"`）、`END_SENTINEL`（`event="__end__"`）；`StreamItem = StreamEvent | StreamGap`；
- `StreamProducerLeaseState`：`untracked` / `active` / `expired`（跨进程 producer 存活状态）；
- 接口：`publish(run_id, event, data)`、`publish_end(run_id)`、`subscribe(run_id, *, last_event_id=None, heartbeat_interval=None) -> AsyncIterator[StreamItem]`、`cleanup(run_id, *, delay=0)`、`ping()`、`close()`、`is_replay_cursor(event_id)`、producer lease 相关（`start_producer_lease` 等由具体实现提供，worker 通过 `_declared_bridge_method` 探测）；
- `heartbeat_interval`：默认 15s（`DEFAULT_HEARTBEAT_INTERVAL_SECONDS`），有上限校验。

### 5.2 工厂与配置（`stream_bridge/async_provider.py`、`config/stream_bridge_config.py`）

```python
async with make_stream_bridge(app_config) as bridge:
    app.state.stream_bridge = bridge
```

- `config = app_config.stream_bridge` 或全局 `get_stream_bridge_config()`；都没有时若设置环境变量 `DEER_FLOW_STREAM_BRIDGE_REDIS_URL` 则用 redis，否则 memory；
- `type="memory"` → `MemoryStreamBridge(queue_maxsize, heartbeat_interval)`（仅单进程）；
- `type="redis"` → 懒加载 `RedisStreamBridge`（`redis` 是可选 extra；没装会给出安装提示）；
- `redis_url` 解析顺序：config → `DEER_FLOW_STREAM_BRIDGE_REDIS_URL` → `REDIS_URL` → `redis://localhost:6379/0`；
- `close()` 在 async context 退出时通过 `await_drained` 清理。

### 5.3 `MemoryStreamBridge`（`stream_bridge/memory.py`）

- 每个 run 一个 `_RunStream`：`events: list[StreamEvent]`（有界 `queue_maxsize`）、`asyncio.Condition`、`ended`、`start_offset`、`last_timestamp_ms`、`last_evicted_event_id`、`retired`；
- 事件 ID 形如 `{timestamp_ms}-{seq}`，每个 run 独立计数器；wall clock 回退也强制单调；`is_replay_cursor` 校验格式（防不可信游标）；
- 重连定位用 `seq` 算术 O(1) 找到偏移并验证保留 buffer；若游标早于水位线/已淘汰 → 返回 `StreamGap`（不静默部分重放）；
- `publish` 在 Condition 内再检查 generation 是否 retired/ended，拒绝时**不消耗序号**、不追加；`publish_end` 幂等；
- `close()` 是 generation fence：拒绝入口写入并等待 drains；retired reader 保留 gap，重叠加 close 在全部 drain 退出后才释放；新 generation 在 close 返回后开始；
- 发布前深拷贝 payload，订阅者拿到独立深拷贝，避免生产者复用 payload 或消费者修改互串；心跳与 END sentinel 保持对象身份。

### 5.4 `RedisStreamBridge`（`stream_bridge/redis.py`）

- 基于 Redis Streams，支持跨进程/多 worker：`supports_cross_process=True`；
- 写入/END 用 Lua 脚本原子化：校验 producer token（两个 lease key）、检测是否已有 END（尾部检查 + 可选 `legacy_end_scan_enabled` 全窗口扫描旧格式）、`XADD` 追加；`XADD` 返回值区分 blocked/already ended/stream missing；
- `XREAD` 批量读取（`_XREAD_COUNT=64`），保留 `Last-Event-ID` 语义并减少大重放的 round-trip；短暂 Redis 错误（连接/超时）重试最多 3 次指数退避（上限 heartbeat_interval）；
- **producer lease**：`_PRODUCER_LEASE_SECONDS=30`、`_PRODUCER_LEASE_RENEW_INTERVAL_SECONDS=10`、START/RELEASE 超时、token 用 compare-delete/compare-renew Lua 维护；用于识别生产者是否存活，配合 recovery 在 owner 异常消失时补写 END（`producer_lease_recovery_enabled` 是重启期 activate gate）；
- `stream_ttl_seconds` 滚动 TTL 作为 Redis 内存与故障安全网；`cleanup` / EP 清理；
- 重连/读取按 cursor 检查水位，不完整时返回 gap；
- 多 worker 部署必须用 `redis`（`memory` 只单进程）；切换/重启策略见 `runtime/AGENTS.md` 与 `STREAMING.md`。

### 5.5 消费侧语义（与 Gateway SSE 对应）

- 消费端按 `Last-Event-ID` 传游标；收到 `StreamGap` 时：**gap 不是完成**，先向客户端报告 gap，再重新加载持久 state 并从当前尾部继续；
- `HEARTBEAT_SENTINEL` → 心跳帧保持连接；
- `END_SENTINEL` → 终止订阅；
- `subscribe` 的游标来自不可信客户端输入，`is_replay_cursor`/解析拒绝畸形值；
- 所有订阅者/缓存拿到各自副本，一个消费者不能改另一个消费者的数据。

---

## 六、Store：LangGraph BaseStore，以及六类“状态/数据”的职责区分

`runtime/store/` 是 LangGraph `BaseStore`（命名空间键值）的工厂，**不是**长期记忆系统，也不是 checkpoint / 事件存储：

- `store/provider.py`：同步单例/上下文管理器 `get_store()` / `store_context()`，面向 CLI 和嵌入式 `DeerFlowClient`；
- `store/async_provider.py`：`make_store()` 异步上下文管理器，面向 FastAPI lifespan（`app.state.store`）；
- 后端：`memory`（InMemoryStore）、`sqlite`（AsyncSqliteStore）、`postgres`（AsyncPostgresStore）；
- 配置解析：旧的 `checkpointer` 配置段存在时优先；否则跟随统一的 `database` 配置段（`app_config.database.backend` / `postgres_url` / `postgres_schema` 等），保证 Store 与 Checkpointer 使用同一后端；
- SQLite/Postgres 会先确保父目录/schema（`ensure_postgres_schema` 等），SQLite durability 复用 `persistence/sqlite_durability`；
- 校验安装提示：SQLite/Postgres 驱动的安装指引；Postgres 需要 `connection_string`。

### 6.1 六类存储/状态的正面对照

读 runtime 最容易混淆的是这六样东西，它们属于**不同的数据平面**，不要互相替代：

| 维度 | Thread State（+ Checkpointer） | LangGraph Store（`runtime/store`） | Journal（+ RunEventStore） | 长期记忆（`agents/memory`） | 文件上传 / 产物（`uploads/` 等） | MCP 会话池（`mcp/session_pool.py`） |
| --- | --- | --- | --- | --- | --- | --- |
| 本质 | 一次图执行的**状态快照**：`ThreadState`（messages、sandbox、artifacts、todos、goal、viewed_images、delegations、skill_context 等），通过 LangGraph checkpointer 持久化为 checkpoint/历史/pending writes | LangGraph 风格的**命名空间键值存储**（`BaseStore.put/get/search`），供应用/agent 保存任意自定义键值数据 | **结构化事件历史**：一次 run 中产生的 `RunEvent`（`run.start`、`llm.*`、`subagent.*`、`middleware:*`、`run.end` 等），由 `RunJournal` 捕获写 `RunEventStore` | 跨会话的**用户/Agent 长期记忆**：由 `MemoryManager` 合约 + 可插拔 backend（DeerMem / honcho / mem0 / openviking / noop）管理；DeerMem 里是 Facts、FTS5 索引（`.retrieval/`）、项目/阶段 scope 等 | 用户上传文件与任务产出文件：线程工作区目录、沙箱虚拟路径 `/mnt/user-data/{uploads,workspace,outputs}`、`present_files` 登记的 artifacts、项目文档架 | MCP stdio/HTTP 的**持久连接/会话对象**及其缓存（按 event loop / ownership domain 管理，含 stdio 子进程生命周期） |
| 主要写入方 | 图节点/工具/中间件通过 LangGraph 状态更新写入；**worker 的 `RunOwnedSaver` 在写前校验 run lease** | 需要键值持久化的业务代码（显式通过 `BaseStore` 接口） | `RunJournal`（LangChain 回调批量写入）→ `RunEventStore`；`run.end` 由 owner worker 在终态提交后写 | `MemoryMiddleware` 在 run 过程中提取、`MemoryManager`/backend 写入；也可有工具/管理 API 操作 | 上传入口、工具写文件、`present_files` / artifact 机制 | `mcp/cache.py`、MCP 工具调用与连接生命周期代码 |
| 主要读取方 | 下一次 run 恢复对话/状态、分支、regenerate、回滚（`CheckpointStateAccessor`）；goal/回放也读它 | 业务代码按 namespace/key 查询 | 前端消息投影（`list_messages`）、调试/审计/证据/回放/`RunEvent` 查询、Token/usage 统计 | `MemoryMiddleware` 把记忆注入模型上下文；memory 工具/管理接口 | 模型上传处理、工具读写 `/mnt/user-data/...`、前端 artifact 预览/下载 | MCP 工具发现/调用/取消、任务轮询、连接复用 |
| 存储后端 | `checkpointer`：memory / sqlite / postgres（+ 缓存/seed 辅助） | `runtime/store`：memory / sqlite / postgres（跟随 database/checkpointer 配置） | `run_events.backend`：memory / db / jsonl / 扩展注册的 `RunEventStore` | backend 选择：DeerMem（本地文件 + SQLite FTS5 索引等）/ honcho / mem0 / openviking / noop | 文件系统（线程目录 `DEER_FLOW_HOME` 下、沙箱挂载或远程 mirror）+ 项目文档表/存储 | 进程内池（stdio 子进程）+ 缓存（工具定义缓存可跨进程刷新） |
| 生命周期 | 按 thread 持久化；checkpoint 受保留/清理策略、删除线程影响；可分支/回滚 | 显式写入才存在；无自动过期（由业务清理） | 按 thread/run 持久化，schema 演进受 `contracts/run_event_stream_contract.json` 约束；DB 实现支持 fencing | 长期存在（按用户/agent 作用域）；DeerMem 有 staleness review/consolidation 等生命周期策略 | 随 thread 删除/清理；输出产物可通过 `present_files` 交付校验 | 随连接/会话/进程生命周期；空闲清理/会话池淘汰 |
| 丢失/清空的后果 | Agent 丢失对话上下文、无法恢复/回滚/续跑 | 依赖该键值数据的业务功能失效 | 历史消息/trace/回放/审计缺失；**不应影响当前 run 执行状态**（fail-open） | 新会话没有长期偏好/事实（不影响当前对话历史） | 模型/工具无法访问文件、artifact 无法展示 | 需要重新启动子进程/重建连接，工具调用可能失败或变慢 |
| 典型误用 | 把长期记忆或业务 KV 塞进 ThreadState（导致 checkpoint 膨胀/污染） | 把它当短期会话消息存储或长期记忆库 | 用事件流重建当前执行状态（应该读 checkpoint/state） | 用 Store/State 代替记忆提取与作用域管理 | 把大文件塞进 State/事件（应放文件并只存引用/路径） | 每次工具调用新建 session/子进程（浪费且破坏取消语义） |

### 6.2 一句话区分

- **State + Checkpointer**：Agent 图“现在处于什么状态、历史怎么走”的可恢复快照；
- **Store**：通用的命名空间键值柜子，放业务自定义持久数据；
- **Journal + RunEventStore**：按时间顺序记录“发生了什么”的事件流水账（消息展示、trace、审计、回放）；
- **长期记忆**：跨会话的“用户/Agent 知道什么”，有提取/检索/作用域策略；
- **文件上传/产物**：真正的文件内容与 artifact 引用，不放进 State 本体；
- **MCP 会话池**：外部 MCP 工具的连接/进程资源池，是运行时资源不是数据存储；
- 另有 **RunStore** 存“一次 run 的管理元数据”（状态、owner/lease、token 统计、时间等）与 **StreamBridge** 传“实时 SSE 帧”，同样不要与上述六类混用。

> 回答“新数据该放哪”的自问顺序：它是图执行需要恢复的状态吗？→ State/Checkpointer；是通用业务键值吗？→ Store；是要按时间回看的事件/审计吗？→ RunEventStore；是跨会话记忆吗？→ Memory backend；是文件吗？→ 文件系统/artifact；是外部会话连接吗？→ MCP session pool；是 run 的管理元数据吗？→ RunStore；是实时推送帧吗？→ StreamBridge。

---

## 七、Events / RunJournal / RunEventStore

### 7.1 `RunEventStore`（`events/store/base.py`）

统一事件存储接口，消息（前端展示）与执行 trace（调试/审计）走同一接口，以 `category` 区分。实现：

- `MemoryRunEventStore`（开发/测试；在准入时深拷贝调用方 content）；
- `DbRunEventStore`（SQLAlchemy ORM 持久化，支持 producer fencing / cutover id）；
- `JsonlRunEventStore`（本地/调试 JSONL；单进程；按 LF 分行；水位线先于 run 删除；损坏水位 fail-closed）；
- 扩展实现：`run_events.backend` 名字不是内置（memory/db/jsonl）时，从**当前 app 的 loaded extensions 快照**的 `run_event_store_factories` 解析（见 027 的 `registry.run_event_store`）；不存在或返回非 `RunEventStore` 会报错。

`RunEventStore` 必须保证（接口文档列出的 7 条）：

1. `put()` 的事件在后续查询可读；
2. 同一 thread 内 `seq` 严格递增；
3. `list_messages()` 只返回 `category="message"`；
4. `list_events()` 返回指定 run 的全部事件；
5. 返回 dict 含必需 RunEvent envelope 字段（后端可加有文档的字段如 `user_id`）；
6. `find_latest_ai_message_run_ids()` 仅对请求 ID 返回最新有效 AI message 事件，空输入不做事；
7. 可变输入与返回记录与存储内部状态隔离（修改输入/receipt/返回 dict 不影响存储或后续读取）。

异常语义：

- `RunEventStoreNotCommittedError`：**确定**该批事件一条都没写（可在 Journal 中重试）；其他异常一律视为结果未知/不确定，不重放以免重复；
- `RunEventLifecycleRejected` / `SessionAwareRunEventLifecycleGuard`：受保护的 singleton 写入若 run 不再 live 会被拒绝；DB store 可在同一 session 内检查生命周期。

### 7.2 事件生产者权威（`events/producer.py`）

- `RunEventAuthority`（run_id/thread_id/user_id/run_incarnation/producer_epoch/owner_worker_id/retention_revision/source/event_types）与 `HistorySeedAuthority`（checkpoint/branch 历史 seed，绑定 reservation）；
- ContextVar `_authority`：`current_producer()`、`producer_scope()`、`publisher_scope(event_type)`、`run_producer_context()`（装饰/上下文管理器）、`takeover_authority`、`audit_authority`；
- 设计原则：**host-only authority，绝不从事件 metadata 重建**；谁有权写哪些事件由服务端上下文决定。

### 7.3 终态事件与恢复（`events/terminal.py`）

- `publish_run_end`：发布权威 `run.end`；
- `confirm_terminal_event` / `TerminalEventConfirmation`：确认终态事件；
- `RecoveryTerminalPublisher` / `RecoveryTerminalTarget` / `_RecoveryRunLifecycleGuard`：孤儿恢复/所有者丢失场景下补发终态 END 的协调（配合 Gateway stream terminalization 路径）；
- 目标消费有一次性 claim 状态（`RecoveryTerminalTargetConsumed`）。

### 7.4 `RunJournal`（`journal.py`）

`RunJournal(BaseCallbackHandler)` 是 LangChain 回调到 `RunEventStore` 的适配器：

- **类级约束**：`deerflow_loop_bound = True`（子代理可能在别的线程/持久 loop 上执行，隔离 loop 上下文复制器不能继承它）；`run_inline = True`（回调只在 run 的事件循环线程上做内存更新/调度 async IO，串行化并行工具回调，避免 executor 取消回调竞态）；
- 设计决策（文件头 docstring）：
  - 不实现 `on_llm_new_token` ——只在 `on_llm_end` 收完整消息；
  - `on_chat_model_start` 对账已消费的 middleware tool results，并记录第一条合格 user prompt（若 worker 在首次模型调用前暂停，finalization 时从 admitted input 记录）；还测量渲染请求大小（`_rendered_request_size`，字符数而非序列化字节，`request_tools_chars` 无绑定 tool schema 时为 None）；
  - `on_chain_start`（`parent_run_id is None`）发 `run.start` trace，标记 root invocation；
  - `on_chain_end`（`parent_run_id is None`）捕获最新 root output；**不发布 `run.end`**（由 worker 在终态提交后发布唯一权威的 `run.end`）；
  - `on_llm_end` 发 `llm.ai.response`（checkpoint 对齐的 `AIMessage.model_dump()` 格式）；
  - token usage 在内存累计，run 完成时写入 RunRow；
  - caller 身份通过 tags 注入（`lead_agent` / `subagent:{name}` / `middleware:{name}`）；
  - 其他事件：`llm.tool.result`、`llm.error`、`context:memory`、`middleware:*`、隐藏的 human input 等；
  - writer 批次阈值 `flush_threshold=20`、`progress_flush_interval=5.0`；`close(flush=True/False)` 语义（`flush=False` 先撤销写所有权，防止 close 之后 flush/callback 复活写入）；
  - 历史 seed：`build_checkpoint_history_seed_events` / `build_branch_history_seed_events` 生成 branch/checkpoint 的初始消息事件；
- 回调失败 fail-open（记录器错误不能拖垮 run）；`RunJournal` 由 worker 注入到 graph 的 callbacks 中，异步批量写 `RunEventStore`。

### 7.5 `run.end` vs `run.terminal` vs SSE END

| 名称 | 生产者/位置 | 含义 |
| --- | --- | --- |
| `run.terminal` | 终态确认/恢复流程 | 内部 trace 事件，记录终态确认 |
| `run.end` | owner worker 在终态提交 + Journal drain 后 | 唯一权威的对外 run 结束输出事件（携带最新 root output）；paused run 恢复并 settle 前不发 |
| `END_SENTINEL`（`__end__`） | StreamBridge 的 `publish_end(run_id)` | SSE 传输层的“事件流结束”哨兵（含内存/Redis 实现） |

不要把三者混淆：`run.end` 是持久事件流中的业务事件；`END_SENTINEL` 是连接层的订阅终止信号。

---

## 八、Checkpointer 与状态访问

### 8.1 工厂与后端

- 同步：`checkpointer/provider.py` 的 `get_checkpointer()` / `checkpointer_context()`（CLI/嵌入式）；
- 异步：`checkpointer/async_provider.py` 的 `make_checkpointer()` async context manager（FastAPI lifespan，`app.state.checkpointer`）；
- 后端：`memory`、`sqlite`（`AsyncSqliteSaver` / SQLite）；`postgres`（`AsyncPostgresSaver` + AsyncConnectionPool，TCP keepalive、`check_connection`、search_path 注入 DSN）；
- 配置解析同 Store：legacy `checkpointer` 配置段优先，否则跟随 `database`；Postgres 需要 `connection_string`/`postgres_url`；
- 渠道模式：`CheckpointChannelMode`（`full` / `delta`）进程生命周期内固定；`checkpoint_mode.py` 做兼容性检查（`aensure_checkpoint_mode_compatible`、`inject_checkpoint_mode`）；delta resume/rollback 会重写当前 head，缺失 tuple/pending sends 在写前拒绝。

### 8.2 `RunOwnedSaver`：checkpoint 写租约围栏

`checkpointer/run_owned_saver.py`：

- 包装底层 `BaseCheckpointSaver`；每次 `aput`/`aput_writes` 前 `_assert_owned(config)`：
  - 配置里的 `thread_id` 必须等于 `self._record.thread_id`；
  - `run_manager.owns_active_admission(record, reason="Checkpoint write lost its active run lease.")` 必须为真；
  - 失败抛 `CheckpointOwnershipLostError`；
- **Postgres 特化** `_postgres_writer`：若有 `AsyncPostgresSaver` source，写入在**同一事务**里锁 run 行并检查租约（文档要求：PostgreSQL 写入须在同一事务锁 run 行；保留 source saver 锁使用单连接；用 `clock_timestamp()` 检查租约是否过期；run 行与 checkpoint 表须同一 Postgres URL/schema）；
- 相关不变量：**在终态提交前完成 graph 写 checkpoint**，run 行保持 active 直到 duration 写入完成；rollback 只能在匹配的 rollback 请求和 live lease 下写；goal 清理/中断标题使用新的 `checkpoint_write` reservation 并在完成后再次 fence。

### 8.3 其他 checkpointer 辅助

- `cached_saver.py`（`CachedHistorySaver`）：读穿 delta-history 缓存，关键点是 checkpoint 的 delta history 是 sealed ancestor 链的纯函数，缓存条目按不可变 `(thread, ns, checkpoint_id, channel)` 键，不缓存“latest checkpoint”解析；线程删除/裁剪要清理缓存；
- `seed.py`：线程首个 checkpoint 与删除操作原子发布（Postgres 事务/SQLite 加锁）；
- `thread_spans.py`：按 `checkpoint_id`（UUID6 时间序）枚举线程，不依赖 `ts`（goal 写入会复用旧 ts 但新 id）；SQLite/Postgres 走主键索引，其他 saver 回退全量 list（慢但正确）；
- `checkpoint_state.py`（`CheckpointStateAccessor`）：用线程有效 schema 读写状态、保留 mode/父子关系/pending writes、graph reducer channels/可写 channels 等；worker 用它做 preflight 快照、回滚点、goal 读写、replay baseline（快照捕获失败才用首个 values 帧作 replay 基线）；
- `thread_state.py` 在 `agents/` 中定义业务状态与 reducer（见 035/036）。

### 8.4 保留与清理

- checkpoint 保留契约：`backend/docs/checkpoint-retention-contract.md`、`app/gateway/checkpoint_retention.py`、`runtime/checkpoint_history.py`；Redis 历史清理在 v1→v2 升级需涵盖旧默认命名空间（自定义命名空间需运维迁移）。

---

## 九、一张图串起来：一次 Run 的生命周期

```
Client (SSE)
  │ POST /api/threads/{thread_id}/runs/stream  (app/gateway/routers/thread_runs.py)
  ▼
App routes + deps
  │ RunManager.create_or_reject(...)         ← 准入：线程独占、幂等、持久化 pending
  │ asyncio.create_task(run_agent(...))      ← worker 在后台 Task 中执行
  ▼
run_agent（worker.py）
  ├─ 若启用 ownership：RunOwnedSaver 包装 checkpointer
  ├─ notify_task_start(extensions)
  ├─ preflight：workspace snapshot / pre-run checkpoint / pre-existing message ids
  ├─ _build_runtime_context + _install_runtime_context（server-owned keys）
  ├─ RunJournal(event_store) 创建
  ├─ agent_factory → assemble agent graph（middlewares/tools）
  ├─ run_manager.try_start(run_id)  pending → running，记录 owner_worker_id
  ├─ graph.astream(stream_mode=[...]) ──► 每个 stream item
  │       ├─ 转 SSE event → bridge.publish(run_id, ...) ──► Memory/Redis StreamBridge ──► SSE 消费者
  │       ├─ LangChain callbacks → RunJournal ──► buffer ──► RunEventStore (Memory/Db/Jsonl/extension)
  │       ├─ graph checkpoint 写入 → RunOwnedSaver 校验 lease → Checkpointer(memory/sqlite/postgres)
  │       └─ 每帧/每步更新 RunRecord（token、message、progress）
  ├─ （取消: heartbeat/cancel_action/abort_event）→ _finish_cancellation → interrupt/rollback checkpoint
  ├─ 终态确认：update_run_completion / persist durations / set_finalizing
  ├─ Journal.flush/close → 所有事件落 RunEventStore
  ├─ publish run.end（唯一权威，owner worker）→ bridge.publish_end(run_id)（END_SENTINEL）
  ├─ cleanup stream/journal/graph refs & sandbox lease；RunRecord 延迟驱逐
  └─ notify_task_stop(extensions)
  ▼
RunStore（持久化 run 状态/metadata/owner/lease）
```

多 worker/多实例时：

- 每个 Gateway 进程有自己的 `RunManager`，共享持久化 `RunStore`（SQL）和 `RunEventStore`（Db）与 Redis `StreamBridge`；
- 心跳不断续租 `lease_expires_at`；其他进程可转发取消动作（durable `cancel_action`），lease 过期则可接管/标记 error（孤儿恢复）；
- 只有持有 active admission 的 worker 能写 checkpoint/提交终态（`owns_active_admission` + `RunOwnedSaver` 围栏）。

---

## 十、关键不变量与常见陷阱

来自 `runtime/AGENTS.md` 与源码注释的核心不变量：

1. **replay gap 不是完成**：`StreamGap` 只表示游标已被淘汰，必须报告 gap 并重载持久 state；不要把它当 run 结束；
2. **重连游标是不可信输入**：校验 `Last-Event-ID` 格式（`is_replay_cursor`/解析），畸形直接拒绝；
3. **Redis END 原子**：validate producer token、检测 END、追加在同一个 Lua 事务；保留流在删除过期 tracking 前封口；有未跟踪 producer 可能仍在写；切换 stream mode 要同时重启所有 Gateway；
4. **内存 close 是 generation fence**：拒绝入口与 Condition 内写入；retired/ended 先检查再分配 ID/追加；被拒写入不消耗 seq；END 幂等；retired reader 保留 gap；重叠 close 等所有 drain 退出；
5. **订阅者/缓存各持副本**：一个消费者不能修改另一个的数据；
6. **checkpoint 写跟随 active run lease**：`RunOwnedSaver` 每次写都检查；Postgres 在同一事务锁 run 行；先完成 graph 写 checkpoint 再提交终态；rollback 有独立 reservation 与 lease 条件；
7. **只有拥有 worker 提交终态**：lease 丢失/过期会 fence 后续写，防止恢复覆盖；completion 先注册再 await cleanup（取消安全且幂等可重放）；
8. **终态清理必达**：streams、journals、graph references 的终止清理都要完成；
9. **provider tool-call ID 不是所有权 ID**：registry、轮询、取消、清理用服务端生成的 execution ID；
10. **`RunJournal` 只在所属事件循环修改**；recorder 失败 fail-open；慢 recorder 不拖慢 tool state；`run.end` 由 worker 在终态提交 + Journal drain 之后发；
11. **事件批重试仅限 `RunEventStoreNotCommittedError`**；不确定结果停止写历史，避免重复；同 thread 的 event-store 变更共享 fence；
12. **JSONL 单进程**、按 LF 分行；删除 run 前保存 seq 水位线；损坏水位 fail-closed；
13. **Goal synthesis 只读**，持久化由 Gateway route 负责；goal evaluator 用 PII 脱敏与 oneshot 路径；scheduled goal 使用 fresh thread 并在终态提交前移除；
14. **服务器安装的 capabilities 是 request-scoped**：scheduler、conversation reader、client hints 由宿主安装，调用方伪造的副本在两种上下文载体都被拒绝，checkpoint 恢复不会还原它们；Run metadata/hidden messages 只是展示数据不是权限；
15. **阻塞 I/O**：worker/route 在事件循环里不得做阻塞操作（`make test-blocking-io` 守卫）；
16. **多 worker/多实例前置**：持久化数据库（Postgres）+ Redis StreamBridge（`stream_bridge.type=redis`）+ ownership/lease 配置；`memory` 桥仅单进程。

---

## 十一、实验清单与自测题（附参考答案）

### 实验/验证命令

```bash
cd backend
# 运行时相关测试（runtime/AGENTS.md 推荐）
uv run pytest tests -q -k "run or stream or checkpoint or event_store or journal"
make test-blocking-io

# 按模块聚焦
uv run pytest tests -q -k "run_manager or worker or stream_bridge or checkpoint"
```

建议阅读/跟踪的测试文件（按名字搜索）：`tests/test_run_*`、`tests/test_stream_bridge*`、`tests/test_checkpoint*`、`tests/test_event_store*`、`tests/test_journal*`、`tests/test_extension_*`（中间件/事件扩展联动）。

### 自测题（能脱稿回答即算过，附参考答案）

1. **`RunStatus` 7 个状态之间如何转换？`waiting_for_input` 与 `success`/`interrupted` 的关系？**
   - 参考答案：`pending` 在 `create_or_reject`/`reserve_thread_operation` 时创建；`try_start` 成功即 `pending → running`（若已取消则返回 `cancelled` 并走中断）；运行结束按结果落 `success` / `error` / `timeout` / `interrupted` / `waiting_for_input`。`waiting_for_input` 是“暂停可恢复”的终态：它表示 HITL/澄清/接管中断等待人类输入，仍属于 settled 状态（`SETTLED_TOKEN_RUN_STATUSES`），后续通过新的 run/恢复输入继续，而不是一直占用 running；`interrupted` 是用户/系统取消后的终止；`success` 可带 `stop_reason` 或 pending input 标记（见 `LatestRunStatus.execution_status()` 的映射）。

2. **为什么同一 thread 的 run 必须走 `create_or_reject`？`reserve_thread_operation` 和 `create_or_reject` 如何用同一个持久化唯一约束封住跨进程竞态？**
   - 参考答案：`RunManager.create()` 只是 `store.put` 的 upsert，文档明确只假设“thread 当前没有活跃 run”，并发插入会命中部分唯一索引并抛裸 `IntegrityError`，不是协作式冲突结果；`create_or_reject` 走原子的 `create_thread_operation_atomic` 原语，在持久化层用同一唯一约束判断活跃 operation 并把冲突转成 `ConflictError`/拒绝。`reserve_thread_operation` 对 `checkpoint_write`/`branch`/`delete` 等非 run 操作也插入一条短生命周期的 pending operation 行，同样受该唯一约束保护，因此跨 Gateway worker 的 run 与操作竞态都被同一个数据库约束串行化。

3. **多 worker 下，非 owner 收到取消请求时如何区分“lease 已过期接管”与“lease 有效则写 durable cancel_action 等 owner 心跳处理”？`interrupt` 和 `rollback` 分别怎么收尾？**
   - 参考答案：非 owner 调 `cancel_with_reason` 时（开启 heartbeat）：若 run 的 lease 已超过 grace 过期，认为 owner 已死，接管并把 run 标为 `error`；若 lease 仍有效，则持久化 `cancel_action`，owner 在心跳 `_renew_one_lease` 中看到后执行本地 abort 并走自己的 finalize。`interrupt` 保留当前 checkpoint，run 终态为 `interrupted`；`rollback` 回滚到 run 开始前的 checkpoint（按匹配的 rollback 请求、run incarnation/producer epoch 与 live lease 条件），并做相应 goal/标题清理。local owner 则直接 `abort_event.set()` + 持久化状态。

4. **`owns_active_admission` 检查了哪些条件？为什么 checkpoint 写需要它（`RunOwnedSaver`），Postgres 特化多了什么保证？**
   - 参考答案：检查内存中 `_runs[run_id] is record` 且未 `ownership_lost`；无 store 时直接 True；有 store 时检查行存在、`thread_id`/`user_id`/`owner_worker_id` 匹配、状态属于 `pending`/`running`（或满足匹配的 rollback-owned 特例），并启用心跳时检查 `lease_expires_at > now`；失败调用 `_mark_ownership_lost`。checkpoint 写前必须确认持有 active lease，否则失去所有权的旧 worker 可能覆盖新 worker/恢复流程的 checkpoint（`RunOwnedSaver._assert_owned` 检查线程匹配 + `owns_active_admission`，失败抛 `CheckpointOwnershipLostError`）。Postgres 特化在 `_postgres_writer` 里使用同一 Postgres URL/schema、在同一事务锁 run 行并用 `clock_timestamp()` 检查租约过期，同时保留 source saver 锁且单连接完成写入，确保“锁 run 行 + 写 checkpoint”原子。

5. **`run.start`、`run.end`、`run.terminal`、SSE `END_SENTINEL` 分别由谁产生、在什么时机、语义区别是什么？**
   - 参考答案：`run.start` 由 `RunJournal` 在 `on_chain_start(parent_run_id=None)` 捕获根调用时写入 `RunEventStore`（trace 类别）；`run.end` 由 **owner worker** 在终态提交且 `RunJournal` drain 之后写入唯一权威的 `run.end`（outputs 类别，携带最新 root output），paused run 在恢复并 settle 前不发；`run.terminal` 是终态确认/恢复流程内部 trace 事件（记录终态确认，`Trace` 类别）；SSE `END_SENTINEL`（`__end__`）是 StreamBridge 层 `publish_end(run_id)` 发出的传输层哨兵，用来结束 SSE 订阅流，不是持久 RunEvent 的 `run.end`。

6. **`RunJournal` 为什么只在 `on_llm_end` 而非 `on_llm_new_token` 记录模型输出？`deerflow_loop_bound` 和 `run_inline` 分别解决什么问题？**
   - 参考答案：`on_llm_new_token` 是高频增量 token，记录会把事件数量放大且需要拼装；`on_llm_end` 拿到的完整 `AIMessage` 与 checkpoint 对齐（`AIMessage.model_dump()` 格式），一次记录完整响应即可，token 流式展示由 StreamBridge/SSE 另走 `messages` 流模式。`deerflow_loop_bound = True` 告诉隔离事件循环的上下文复制器不要继承 RunJournal：它拥有 loop-local 的 task 及为父 run 创建的 store/pool，子代理可能在另一线程/持久 loop 执行，继承会跨界操作；`run_inline = True` 让回调在 run 的事件循环线程上只做内存更新/调度异步 IO，串行化并行工具回调，避免 cancelled executor 回调与终端记录/flush 竞态。

7. **`RunEventStoreNotCommittedError` 与其他异常的重试语义有什么区别？为什么不确定结果不能重放？**
   - 参考答案：`RunEventStoreNotCommittedError` 表示 store **能证明**这一批一条都没提交（例如准入前整批被拒），`RunJournal`/子代理事件批可以安全重试；其他异常都视为“结果未知”（可能已经写入但丢 ACK），若重放就会造成重复事件/重复步骤，所以必须隔离/停止该批历史写入而不是重试。`put_batch` 的契约只有在确定未提交时才允许抛这个特定异常。

8. **`MemoryStreamBridge` 的 `close()` 为什么叫 generation fence？事件 ID 如何支持 O(1) 重连定位与 gap 判定？Redis 实现的 END 为什么要 Lua 原子脚本？**
   - 参考答案：`close()` 开始时设置 closing/fence：入口检查和 Condition 内检查拒绝新写入，retired/ended 的 stream 不再分配 ID/追加（被拒写入不消耗 seq）；已存在的订阅者 drain 完后关闭，重叠的 close 要等所有 drain 退出，close 返回后才开始新 generation，所以是“代际围栏”。事件 ID 是 `{ts_ms}-{seq}`，`seq` 每个 run 单调递增且等于事件在该 run 中的绝对偏移，重连时用 `_parse_event_seq` 解析出 seq，直接算术计算 `start_offset` 对应下标并验证，若游标早于保留水位/已淘汰则返回 `StreamGap`（附最早/最晚可用 ID），不需要线性扫描。Redis END 需要原子地“校验 producer token（两个 key）+ 检测是否已有 END + 视情况 XADD 追加/封口”，跨 key 条件判断在普通命令间有竞态（并发重复 END、owner/恢复竞争、ACK 丢失重试），用 Lua 脚本在 Redis 单线程执行保证至多追加一个 END 并拒绝 END 之后的写入。

9. **`runtime/store`、checkpointer、RunStore、RunEventStore、StreamBridge、长期记忆 backend 各自存什么？画一张对照表。**
   - 参考答案：见本文 6.1 对照表——`runtime/store`（LangGraph BaseStore 命名空间 KV，业务自定义数据）；checkpointer（LangGraph checkpoint：图执行状态快照/历史/pending writes）；RunStore（run 管理元数据：状态、owner、lease、token、时间等）；RunEventStore（结构化 RunEvent 历史：消息/trace/子代理/中间件等）；StreamBridge（实时 SSE 事件流的分发/重连 buffer，不持久化业务真相）；长期记忆 backend（跨会话的 memory/facts，MemoryManager 可插拔后端，DeerMem 用 FTS5 等）。另外文件上传/产物在文件系统/artifact，MCP 会话池是外部连接/进程资源池。

10. **如果取消发生时正在写 checkpoint 或提交终态，系统如何保证不会出现“半写/被恢复覆盖”的状态？**
    - 参考答案：取消（`interrupt`/`rollback`）先记录 abort/持久化取消请求；worker 在当前异步边界响应 abort，走 `_finish_cancellation`，先取消 sandbox 执行 lease、关闭 stream，再按 rollback 决定是否恢复 pre-run checkpoint（rollback 是受控的 checkpoint 写，在匹配的 rollback 请求/live lease 条件下进行；`RunOwnedSaver` 与 reservation 继续围栏）。终态提交侧：worker 先把结果暂存（`terminal_commit_pending` / staging status，行保持 active 并继续续租），通过终态 attempt 屏障在持久化层确认/比较状态后提交唯一终态；`terminal_status_revision`、`terminal_commit_proof`、`fence_unconfirmed_terminal` 防止并发取消/恢复覆盖；非 owner 无法写终态，失去 lease 的 worker 被 `ownership_lost`/`owns_active_admission` 围栏。收尾时先注册 completion 再 await cleanup，保证取消安全、幂等重放；rollback 若失败/被拒（如已非 active、lease 丢失）会以 `RollbackRejection` 明确拒绝，不会留下半回滚状态被当成功。

### 与后续笔记的衔接

- **035（中间件链）**：worker 里 `agent_factory` 装配出的 graph 包含 Lead/Subagent 中间件链；RunContext/event 回调会在中间件中触发；`Runtime`/`StreamBridge`/`Journal` 是它们的宿主基础设施。
- **036（子 Agent 差异化 + Reducer）**：子代理在 `run_agent` 的 `task`/`batch_task` 工具中被调度，期间事件通过 `_SubagentEventBuffer` 批量入库，状态共享依赖 `thread_state` reducers。
- **037（治理层）**：guardrails/approvals 作为中间件在 graph 内执行，授权结果写 RunJournal（`middleware:guardrail` 等事件）。
- **038（记忆）**：`MemoryMiddleware`/长期记忆 backend 与 `RunContext`/extensions 快照配合，但存储独立于 `runtime/store`。
- **039（可观测性）**：Tracing 的 span、RunJournal/RunEventStore 事件、SSE/StreamBridge 帧共同构成观测三线。
