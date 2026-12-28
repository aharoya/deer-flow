# 020 - AIO Sandbox Provider 深读（生产级实现）

> 在读完 [019 - BoxLite Provider 深读](019-boxlite-provider深读.md) 之后，继续拆解生产默认隔离方案 `AioSandboxProvider`（约 8700 行）：双后端（本地容器 / Provisioner Pod）、进程内串行 + 跨进程文件锁 + 跨实例所有权租约三层并发防护、预热池与租约续期、隔离区（quarantine）与实例恢复（instance recovery）、受限网络代理，以及 `AioSandbox` 通过 `agent_sandbox` SDK 对 AIO HTTP API 的完整封装。

---

## 概念先导（先懂概念，再看代码）

| 概念 | 是什么 | 在 AIO 里的体现 |
| --- | --- | --- |
| **AIO Sandbox / all-in-one-sandbox** | 字节 `agent-infra` 生态的一体化沙箱容器镜像，内置 shell（持久 PTY）、bash、文件接口、浏览器等，通过 HTTP API 暴露 | 默认镜像 `.../all-in-one-sandbox:latest`；推荐固定 `1.11.0` |
| **`agent_sandbox` SDK** | Fern 生成的 HTTP 客户端，封装 AIO 的 `/v1/shell/*`、`/v1/bash/*`、`/v1/file/*`、`/v1/sandbox` 等接口；底层是 `httpx.Client` | `AioSandbox` 通过 `AioSandboxClient` 调用 |
| **Backend 抽象** | 把“如何拿到一个沙箱”和“沙箱怎么用”分开：Provider 管缓存/预热/租约，Backend 管创建/销毁/发现/探活 | `SandboxBackend` → `LocalContainerBackend` / `RemoteSandboxBackend` |
| **Provisioner** | 独立 FastAPI 服务，按 `sandbox_id` 在 Kubernetes 里创建/删除沙箱 Pod + Service，Gateway 只是它的 HTTP 客户端 | `docker/provisioner/app.py` |
| **DooD（Docker outside of Docker）** | 容器内通过挂载宿主 `/var/run/docker.sock` 调宿主机 Docker；Compose 下本地 AIO 沙箱的容器实际跑在宿主机 | `local_backend` 用 `docker` CLI 子进程；沙箱 URL 用 `DEER_FLOW_SANDBOX_HOST`（默认 `host.docker.internal`） |
| **所有权租约（ownership lease）** | 跨 Gateway 实例的共享状态：回答“哪个实例负责回收这个确定性容器”，不是“谁能使用”；使用 `take()`/`claim()` 两种语义 | `SandboxOwnershipStore`（memory / redis），带 `own:` / `del:` 两种状态 |
| **`take` vs `claim`** | `take`：acquire 路径接手归属，会抢占其他活实例的普通租约，但拒绝正在销毁（`del:`）的容器；`claim`：回收/销毁路径专用，只能拿到无主或自己的租约，绝不允许抢走别的活实例 | `_publish_ownership` 用 `take`；销毁/接管孤儿用 `claim` |
| **recovery grace（恢复宽限期）** | 跨进程 store（Redis）可能整体丢状态；发现无主容器时不能立刻认领/销毁，要等待一个完整租约 TTL，确认真的没有活主人 | `_grace_decision`、`_confirmed_unowned` |
| **本地 teardown 预留（local teardown reservation）** | 所有权 store 只排他其他进程，不排自己进程的 reaper 线程；用 `_local_teardown` 集合与本进程 acquire 互斥 | `_reserve_local_teardown` + `still_reapable` 谓词在同一临界区 |
| **quarantine（隔离区）** | 持久化在 Gateway 共享目录的“不确定状态”记录：命令结果未知、shell 会话创建结果未知、删除失败等，绑定容器代际（generation），不随租约过期 | `SandboxQuarantine`（`quarantine.py`） |
| **实例代际（generation）** | 物理运行实例的不可变标识：Docker 容器 ID / Pod UID / Apple Container 启动标签；逻辑 `sandbox_id` 可能被不同代际复用 | `SandboxInfo.generation`、`compare_generation` |
| **实例恢复（instance recovery）** | 工具层持有具体客户端引用 `SandboxInstanceRef`，失败时上报证据、封存客户端、下一次 acquire 时探测代际后决定复用/替换 | `supports_instance_recovery = True`、`acquire_instance` / `report_failure` / `release_instance` |
| **跨进程文件锁（flock）** | 同一宿主机上多个 Gateway 进程共享确定性容器名时，用线程目录下的 `<sandbox_id>.lock` 文件串行化 discover/create | `_discover_or_create_with_lock` |
| **持久 shell 会话 / bash 会话** | AIO 容器内 `/v1/shell` 是持久 PTY（状态跨命令保留，并发调用会互相破坏）；`/v1/bash` 是独立子进程会话，支持 per-command `env` | `persistent_shell_sessions = True`；有 env 的命令走 `bash.exec` |
| **受限网络模式** | `isolated` / `allowlist` 下沙箱只连 Docker 内部网络，出站必须经一个受信任 sidecar 代理（支持 HTTP 代理与 HTTPS CONNECT，策略与审批记录存 SQLite） | `network_proxy.py` + 每个沙箱独立的内部网络/出口网络/代理容器 |

---

## 第一部分：代码地图

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `aio_sandbox_provider.py` | 3310 | `AioSandboxProvider`：配置、状态表、缓存/预热池、acquire/get/release/destroy/shutdown、ownership 租约与续期、grace、quarantine 协调、实例恢复、预热池钩子、跨进程锁、Docker 代际清理 |
| `aio_sandbox.py` | 1791 | `AioSandbox`：`Sandbox` 适配器；SDK 客户端生命周期、admission/sealing、shell/bash 会话管理、命令执行与超时、取消作用域、文件读写、glob/grep、download |
| `backend.py` | 271 | `SandboxBackend` 抽象；就绪探测（sync/async）；`SandboxCreationError`；`compare_generation` / `probe_endpoint` |
| `local_backend.py` | 2813 | `LocalContainerBackend`：Docker / Apple Container 检测；端口分配；容器 `run/start/stop/rm`；安全选项；受限网络（内部网络 + 出口网络 + 代理容器）；发现/枚举/探活/代际清理；端口预留账本 |
| `remote_backend.py` | 815 | `RemoteSandboxBackend`：Provisioner HTTP 客户端（create/destroy/list/discover/status/presence/recovery）；错误脱敏；shell/bash 容量校验 |
| `ownership/`（本目录） | — | 该 provider 附带的 ownership 实现目录（实际 provider 主要使用 `deerflow/sandbox/ownership/` 的 memory/redis store） |
| `quarantine.py` | — | 持久化隔离记录与 Docker teardown 意图日志（原子写 + 文件锁 + fsync 目录） |
| `network_proxy.py` | — | 被复制到 sidecar 容器运行的 HTTP(S) 策略代理源码（asyncio + SQLite，无第三方依赖） |
| `sandbox_info.py` | 87 | `SandboxInfo`（跨进程发现的元数据）、`PendingRecovery` |
| `command_cleanup.py` | — | 取消作用域时按环境变量标记清理进程的 shell 脚本（pidfd + SIGINT/SIGTERM） |
| `AGENTS.md` | 110 | 该 provider 的开发约束与陷阱清单 |

共享组件：
- `deerflow/sandbox/ownership/{base,factory,memory,redis}.py` — 跨实例所有权 store（`SandboxOwnershipStore`、`take`/`claim`/`renew`/`release`/`owner`）
- `deerflow/sandbox/acquire_serialization.py` — `AcquireSerializer`
- `deerflow/sandbox/lease.py` — 进程内 `SandboxLeaseManager`、`reserve_idle_teardown`、`SandboxInstanceRef`
- `deerflow/sandbox/recovery.py` — `SandboxFailureEvidence`、`SandboxInstanceRef`、`supports_instance_recovery`
- `deerflow/sandbox/warm_pool.py` — `WarmPoolLifecycleMixin`
- `docker/provisioner/app.py` — Provisioner FastAPI 实现

测试文件：`backend/tests/test_aio_sandbox_provider.py`（131 个用例）、`test_aio_sandbox.py`、`test_aio_sandbox_local_backend.py`、`test_aio_sandbox_auto_restart.py`、`test_aio_sandbox_network_proxy.py`、`test_aio_sandbox_readiness.py`、`test_aio_sandbox_recovery_errors.py`、`test_aio_sandbox_restricted_creation_ports.py`、`test_aio_sandbox_spawn_ports.py`、`test_remote_sandbox_backend.py`、`test_sandbox_ownership_store.py`、`test_sandbox_provider_lifecycle.py` 等。

---

## 第二部分：整体分层架构

```text
工具层 deerflow/sandbox/tools.py
  └─ SandboxLeaseManager（进程内 lease，按 (user, thread) 串行）
       └─ AioSandboxProvider（本文件：缓存/预热/租约/恢复/关闭）
            ├─ 内存状态：_sandboxes / _sandbox_infos / _thread_sandboxes / _warm_pool
            ├─ 跨进程：ownership store (memory/redis) + 每线程 flock 文件锁
            ├─ 持久化：SandboxQuarantine（Gateway home 下）+ 端口预留账本
            ├─ SandboxBackend
            │    ├─ LocalContainerBackend ── docker/container CLI 子进程
            │    └─ RemoteSandboxBackend  ── HTTP ──> Provisioner ──> K8s Pod
            └─ AioSandbox（每次连接创建一个客户端）
                 └─ agent_sandbox.Sandbox（Fern SDK）── httpx ──> AIO 容器 HTTP API
```

与 BoxLite 的关键差异：
1. **同步/异步方向相反**：BoxLite SDK 是 async-native，Provider 用私有 loop 桥接；AIO SDK 是同步的，Provider 在 `async` 路径上大量用 `asyncio.to_thread` / `run_sync_lifecycle_operation` / 专用 `_acquire_worker_executor` 把阻塞调用移出事件循环。
2. **规模**：AIO 额外处理了多进程/多实例（文件锁、ownership、grace）、物理代际（generation）、删除期（`del:` 租约 + 心跳）、不确定状态（quarantine）、会话级并发与取消，因此体量大一个数量级。

---

## 第三部分：`AioSandboxProvider` 生命周期详解

### 3.1 初始化顺序与状态表（`aio_sandbox_provider.py:262-342`）

能力标志：`supports_instance_recovery = True`、`supports_agent_skill_isolation = True`、`supports_lazy_agent_skill_isolation = True`；`uses_thread_data_mounts` 是 **property**：配置有 `thread_data_mounts` 用配置，否则 `isinstance(self._backend, LocalContainerBackend)`（本地 bind-mount 可见，远程需同步）。

关键状态（除特别说明均由 `self._lock` 保护）：
- `_sandboxes: dict[id, AioSandbox]`（活跃客户端）、`_sandbox_infos: dict[id, SandboxInfo]`（元数据）
- `_thread_sandboxes: dict[(user, thread), id]`
- `_timeout` 相关：`_last_activity: dict[id, monotonic]`（空闲回收用）
- `_warm_pool: dict[id, (SandboxInfo, release_ts)]`、`_active_sandbox_identity` / `_warm_pool_identity`
- `_acquire_serializer = AcquireSerializer[tuple[str, str]]`（按 `(user, thread)` 串行）
- `_acquire_worker_executor = ThreadPoolExecutor(...)`：**独立于 serializer 默认线程池**，避免锁等待者占满 worker 后持有者提交任务互相阻塞
- `_unowned_since: dict[id, (first_seen, generation)]`、`_grace_epoch` / `_grace_epoch_counter` / `_grace_inflight`：恢复宽限期状态机
- `_local_teardown: set[id]`、`_acquire_epoch: dict[id, int]`、`_acquire_inflight: dict[id, int]`：本进程排他 + 过期判定
- `_shutdown_called` 与 `_admission_closed`（**`_admission_closed` 一旦关闭绝不重开**，删除失败后也不能再接收新 acquire）、`_cleanup_retry_ids`
- `_docker_shutdown_targets: set[(sid, container_id)] | None`：Docker 关闭时先快照，重试不再按名字重新发现
- `_idle_checker_*`、`_renewal_*`：空闲回收与租约续期两个独立线程
- `_owner_id = generate_owner_id()`（`hostname:uuid`）

启动顺序：
1. `_load_config()`
2. `resolve_ownership_config(...)` → `make_sandbox_ownership_store(...)`；若 `not supports_cross_process`（memory）打印 `#4206` 警告
3. `_create_backend()`
4. `atexit.register(self.shutdown)`；`_register_or_defer_signal_handlers()`（宿主接管时跳过 SIGTERM/SIGINT，保留 SIGHUP）
5. `_reconcile_orphans()`（启动接管）
6. `_start_lease_renewal()`（**与 idle_timeout 无关**，保证 `idle_timeout: 0` 时租约仍续期）
7. `idle_timeout > 0` 时 `_start_idle_checker()`

### 3.2 配置加载 `_load_config`（408-481）

- `image` 默认 `DEFAULT_IMAGE`（`all-in-one-sandbox:latest`），`port` 默认 8080，`container_prefix` 默认 `deer-flow-sandbox`
- `idle_timeout` 缺省 `DEFAULT_IDLE_TIMEOUT=600`，`replicas` 缺省 `DEFAULT_REPLICAS=3`，`auto_restart` 默认 `True`
- `bash_command_timeout` 经 `_positive_float` 校验（默认 `AioSandbox._DEFAULT_HARD_TIMEOUT=600`）
- **shell/bash 会话容量推导**：
  - `required_shell_sessions = subagent_runtime.max_running + 1`（`_SHELL_SESSION_HEADROOM`）
  - `AIO_BASH_MAX_SESSIONS` 从 `environment` 读取（默认 50），校验正整数后写回 environment（保证客户端准入与容器端一致）
  - `MAX_SHELL_SESSIONS`：未配置时，若 `required > 10`（AIO 镜像默认值）则注入 `required`；显式配置时解析为整数且必须 ≥ required，否则抛错
- `network` = `sandbox_config.network.model_dump()`
- `ownership`、`stream_bridge`（用于推断多实例部署 → redis ownership）
- `provisioner_url` / `provisioner_api_key`（空字符串归一）
- `skills_container_path` 归一化

### 3.3 后端选择 `_create_backend`（360-404）

1. `provisioner_url` 非空 → `RemoteSandboxBackend`（若 `network.mode != "open"` 直接抛错：受限网络只支持本地 Docker 后端）；若 `provisioner_api_key` 有值但 `provisioner_url` 为空 → 警告并按本地后端。
2. 否则 → `LocalContainerBackend`，传入 image、base_port、prefix、config mounts、environment、network、required_shell_sessions。

### 3.4 确定性 ID 的三种形态（1896-1917）

`sandbox_id` 由 `(thread_id, effective_user_id)` 推导（`user_id` 为空时用 `get_effective_user_id()`）：
- `thread_id` 为空 → 随机 8 位 UUID（匿名调用不复用）；
- 线程技能投影激活（存在 `thread_skills_view_dir`）→ `_policy_scoped_sandbox_id`：`sha256("agent-skills-v2\0" + user + "\0" + thread + "\0" + skills_root)[:16]`，带域分隔；
- `skills.container_path` 不是默认 `/mnt/skills` → `_custom_root_sandbox_id`：`sha256("skills-root-v1\0...")[:16]`，避免改挂载根后复用旧容器；
- 否则沿用 `derive_sandbox_scope_token`（兼容历史）。

`_assert_active_identity_available_locked` / `_assert_warm_identity_available_locked` 在 acquire 各阶段检查身份归属，不一致抛 `SandboxIdentityCollisionError`。

### 3.5 `acquire` 与三级查找（2692-2826）

同步 `acquire(thread_id, user_id)` 和异步 `acquire_async` 结构相同：
1. `_raise_if_shutting_down()`：`_admission_closed` 为真抛 `SandboxCapacityExceededError(reason="shutdown")`；
2. `key = _thread_key(thread_id, effective_user_id)`，有 thread 时用 `_acquire_serializer.hold(key)`（或 `hold_async`）串行；无 thread 不串行；
3. `_acquire_internal` 三级查找：
   - `_ensure_skills_projection(user_id)`
   - **Layer 1：进程内复用** `_reuse_in_process_sandbox`（1919-2050）：
     - 线程表命中 → 若因 skills 根变化成了 stale_id，尝试 `_destroy_tracked` 回收旧容器；
     - 若本地 teardown 正在处理该 id → 不复用；
     - 有 `pending_recovery` → `_check_reusable_instance`（见 3.9）；`requires_replacement` → `_recycle_fenced_tracked_sandbox` 或抛 `SandboxPolicyReplacementDeferredError`；
     - `requires_container_recycle`（会话不确定/清理失败）→ inline recycle；
     - 通过后更新 `_last_activity`，`_publish_ownership(existing_id)`（失败 fail-closed 或对端正在销毁则丢弃转冷启动），再次加锁校验没有在发布期间被 teardown/丢失；
     - 返回 id。
   - 推导 `sandbox_id`（`_sandbox_id_for_thread`），检查身份碰撞；
   - **Layer 1.5：预热池认领** `_reclaim_warm_pool_sandbox`（2116-2206）：
     - 预热池不存在返回 None；校验 `_being_torn_down_locally`；`_check_reusable_instance`；`_check_sandbox_reuse_policy`；
     - `_publish_ownership`（先于 warm→active 迁移，失败时保持 warm 状态）；
     - 新建 `AioSandbox` 客户端（`_new_client`），带 `rollback` 在失败时关闭 transport；再次校验 teardown/identity/shutdown/池中条目仍是同一 `info`；
     - 从 `_warm_pool` 弹出、写 active 表、identity、`_last_activity`、`_thread_sandboxes`，返回 id。
   - **Layer 2：跨进程互斥的 discover/create**：
     - `_discover_or_create_with_lock(_async)`（2828-2925）：确保线程目录存在；`lock_path = thread_dir(sandbox_data_thread_id(thread_id)) / f"{sandbox_id}.lock"`；`_lock_file_exclusive`（Windows 用 `msvcrt`，Linux 用 `fcntl.flock`）；
       - 持锁后 `_recheck_cached_sandbox`（进程内缓存/预热池再次检查，防同进程线程抢先）；
       - `_resume_docker_teardowns`（恢复未完成的 Docker 清理目标）；
       - `backend.discover(sandbox_id)`：发现已有容器 → 检查策略/兼容性 → `_register_discovered_sandbox`（发布 ownership、写表、清 warm 中的同一 id）；
       - 没有 → `_create_sandbox(_async)`；
     - `_create_sandbox`（3072-3190）：
       - `_retire_absent_quarantine(sandbox_id)`（清理已确认消失的隔离记录）
       - 计算 `extra_mounts = _get_extra_mounts`（线程数据、技能、用户技能、lark-cli）
       - `lark_cli_runtime` / `lark_cli_broker` 开关
       - replicas 软上限：`total >= replicas` 时 `_evict_oldest_warm`
       - `backend.create(...)`（捕获 `SandboxCreationError` 时 `_destroy_unready_sandbox` 后重抛）
       - `wait_for_sandbox_ready(_async)(url, timeout=60, headers)`；超时 → `_destroy_unready_sandbox` 并抛 `RuntimeError`
       - `_register_created_sandbox`：先 `_publish_ownership`，再在锁内检查 shutdown、清 warm 中同 id、写 active 表；失败则关客户端 + `_destroy_unready_sandbox` 回滚。

异步路径特点：几乎所有阻塞步骤都包在 `run_sync_lifecycle_operation(...)` 里（可取消但会 drain 完成，不让清理被取消打断）；`_discover_or_create_with_lock_async` 用轮询 `_try_lock_file_exclusive` + `asyncio.sleep(0.02)`，并且把整个 `_create_sandbox_async` 包在 `await_drained(...)` 里，保证取消不会在持 flock 期间丢掉尚未注册的确定性容器。

### 3.6 预热池回收与过期（1768-1850，2577-2675）

- `_cleanup_idle_resources` 每 60 秒：`_reconcile_orphans()` + `_cleanup_idle_sandboxes(idle_timeout)`。
- 活跃沙箱：按 `_last_activity` 判断；销毁前把 `still_idle` 谓词交给 `_destroy_tracked`，在本地预留的同一临界区复验，避免“刚被重新 acquire 就被停掉”。
- 预热池：`_reap_expired_warm` 先快照过期条目，然后逐个 `_destroy_warm_entry(..., reason="idle_timeout")`；**条目直到销毁成功才 pop**（销毁失败仍保留跟踪以便重试/回收）。
- `_evict_oldest_warm`：按时间排序候选，逐个尝试 `_destroy_warm_entry(reason="replica_enforcement")`，成功一个即返回。
- `_destroy_warm_entry`（2581-2675）：
  1. `_reserve_local_teardown(sandbox_id, still_reapable)` 本进程预留；失败说明被本进程认领走；
  2. 有 `pending_recovery` → `_retire_failed_runtime(entry, destroy_ready=True)`；
  3. `_claim_ownership(sandbox_id, for_destroy=True)` 抢跨实例销毁租约（对端持有则拒绝）；
  4. 在 `_held_teardown_lease(sandbox_id)` 心跳保护下 `backend.destroy(entry)`；失败时 shutdown 的 reason 会 `_remember_failed_teardown` 持久化隔离记录并移除跟踪；
  5. 成功后在本进程预留内 pop 出预热池（关闭“已停但还在池里”的窗口），最后 `_finish_local_teardown`。

### 3.7 租约续期线程（1637-1703）

- 独立 daemon 线程 `sandbox-lease-renewal`，每 `renewal_interval_seconds` 调 `_renew_owned_leases()`；
- 范围 = `_sandboxes` + `_warm_pool`（预热容器仍属于我们）；
- 对每个 id 先记 `epoch = _acquire_epoch_of(id)`，`_refresh_ownership(id)` 返回 False（`LOST`）→ `_forget_lost_sandbox(id, expected_epoch=epoch)`：**只删除本进程跟踪并关闭宿主侧客户端，绝不停容器**（容器已属于对端）；内部保护：本进程 teardown 中、acquire 在途、或 epoch 已更新则忽略；
- `_refresh_ownership`（652-686）：`RENEWED` → True；`LAPSED` → 尝试 `claim` 重新建立（Redis 重启清空 key 时不至于让全集群沙箱被驱逐）；`LOST` → False；后端异常视为 unknown，保持并下轮重试。

### 3.8 跨实例所有权与销毁围栏（506-772）

- **`take`/`claim` 双语义**（见 `sandbox/ownership/base.py`）：
  - `take(sandbox_id)`：acquire 路径调用；若对端正在 `del:` 销毁则返回 False → 抛 `SandboxBeingDestroyedError`；否则接手所有权（对端下次 renew 会得到 `LOST` 并放手）。
  - `claim(sandbox_id, for_destroy=False)`：只能拿到无主或自己的；`for_destroy=True` 写入 `del:` 标记，阻止并发 `take`；非销毁 claim 遇到自己的 `del:` 也拒绝（不撤销正在进行的销毁）。
  - `renew` 返回三态 `RENEWED` / `LAPSED` / `LOST`（必须区分：lapsed 可重建，lost 不可抢回）。
- `_publish_ownership`（506-560）顺序：`_acquire_inflight[id] += 1` → `store.take(id)` → 成功则 `_acquire_epoch[id] = ++counter`、清 grace。intent 标记（in-flight）覆盖“acquire 进行中”，epoch 覆盖“acquire 已完成”，二者配合防 `_forget_lost_sandbox` 的过期决策。
- **同进程排他**（store 不管自己进程）：reaper 路径销毁/认领前用 `_reserve_local_teardown(id, still_reapable)`（在 `_lock` 同一临界区检查并登记 `_local_teardown`）。谓词在持锁下执行，**必须只做内存读取、不能再拿 `_lock`**（否则死锁）。所有 promote 路径（reuse/warm reclaim/register discovered/register created/孤儿接管）都检查 `_being_torn_down_locally`。
- **删除期心跳 `_held_teardown_lease`**（688-771）：`claim(for_destroy=True)` 的 `del:` 标记也有 TTL；销毁容器可能很慢，用 daemon 线程每隔 `renewal_interval_seconds` 重新 `claim(for_destroy=True)` 续期，退出时由该线程最后 `release`（保证不会有迟到的刷新落在 release 之后写回标记）；join 超时 12 秒则留给心跳线程释放。
- **恢复宽限期 `_grace_decision`**（820-927）：仅当 `supports_cross_process`（Redis）；发现无主容器时，先 `_confirmed_unowned` 读 store，确认 owner 为 None 才计时；`_unowned_since[id] = (first_seen, generation)`（代际变化重新计时）；持续满 `compute_lease_ttl(ownership_config)` 才允许 adopt/destroy，期间用 `_grace_epoch` / `_grace_inflight` 防止并发决策和 reset 后使用过期决策；`_replace_incompatible_sandbox` 也走这套。

### 3.9 孤儿接管与启动对账（1013-1139）

`_reconcile_orphans()`（启动时 + 空闲回收每轮）：
1. `backend.list_running()`；失败 → `_refresh_grace_after_failed_enumeration()`（防止失败期间计时窗口被错误消费）并返回；成功才清理已消失 id 的 grace 计时。
2. 对每个 `info`：
   - 若有待完成的 Docker teardown 目标匹配 → 在 grace 决策通过后 `_resume_docker_teardowns`；
   - `quarantine.contains(info)` → `requires_replacement = True`；
   - `requires_replacement` 或策略不兼容 → `_replace_incompatible_sandbox`（双围栏：grace + 本地预留 + 跨实例 teardown 租约）；
   - 否则在 `_grace_decision` 通过后 `_claim_ownership(id)`（抢不到说明是活对端，跳过）；锁内原子检查不在 active/warm、非本地 teardown，然后放入 `_warm_pool`（timestamp=now，identity=None），等待正常回收/下次认领。

### 3.10 隔离区、失败恢复与实例恢复

**SandboxQuarantine（`quarantine.py`）**：
- 记录存放在 Gateway 共享 home（非沙箱可见挂载），绑定运行实例代际；
- `mark(info)` / `contains(info)` / `retire(info)`、`retire_replaced_generations(current)`；
- 另存 **Docker teardown 意图日志**：`DockerTeardownTarget(sandbox_id, container_id, proxy_id, network_ids, resources_captured)`，`save_teardown` 原子写 + 文件锁 + 目录 fsync，`pending_teardowns` 重放，`retire_teardown` 确认消失后清记录；
- 用途：命令结果未知、shell session 创建结果未知、销毁失败等“不能靠租约过期消除的不确定性”。

**失败证据与恢复（`recovery.py` / provider 2392-2575）**：
- `AioSandbox._report_client_failure` 在连接/网关错误时调用 `provider.report_failure(ref, SUSPECT)`；`report_failure` 只记录 `PendingRecovery`（保留更严重的 `GONE`），不做 I/O（可能在事件循环上）。
- `_check_reusable_instance(info)`（2415-2450）：
  - 无 `pending_recovery`：`_check_tracked_sandbox_alive`（backend.is_alive）；`auto_restart=False` 且非受限网络时跳过主动探活；远程 backend 返回 unknown 也容忍（“indeterminate status alone does not suspend a running client”）；
  - 有 `pending_recovery`：尊重 `retry_after`；`recovery_teardown_started` 则直接 `_drop_unhealthy_sandbox`；先 `_claim_ownership`，再 `_probe_instance` 调 `backend.probe_instance`（Docker/Apple/Provisioner 检查代际、状态、网络策略、HTTP `/v1/sandbox`）；结果 `ready` 且证据非 `GONE` → 继续复用；`gone/replaced/stopped/incompatible` → `_drop_unhealthy_sandbox`；否则 defer 1 秒再试。
- `_retire_failed_runtime` 在双围栏（本地预留 + teardown 租约）下：再次探测 generation，`try_seal_for_recovery()` 封存客户端（确保没有未完成操作），若运行态仍可读则 `store.mark(info)` 写 quarantine，`_complete_quarantined_teardown` 循环确认 `is_absent` 后才 retire 记录并移除跟踪。
- **实例恢复 API**：`acquire_instance` 返回 `SandboxInstanceRef(sandbox_id, client)`；`check_cached_sandbox(_async)` 在工具复用前经 serializer + `_probe_cached_sandbox` 检查；`report_failure` 记录；`SandboxRecoveryDrainRequired` 让 lease 层等待持有者排空后替换；`release_instance(ref)` 只释放这一代。

### 3.11 `get` / `get_scoped` / `release` / `destroy` / `shutdown`

- `get(sandbox_id)`（3191-3214）：纯内存，返回前检查 `pending_recovery` / `_cleanup_retry_ids`，更新 `_last_activity`；**不碰 ownership store**（可能在事件循环上调用）。
- `get_scoped(sandbox_id, *, thread_id, user_id)`：同时校验 `_thread_sandboxes[key] == id` 与 `_active_sandbox_identity[id] == key`，否则 None。
- `release(sandbox_id)`（3238-3345）：经 `reserve_idle_teardown`（无执行持有者才放行）→ `_release_idle_sandbox`：
  - 有 `pending_recovery`：如有待定会话创建/需回收 → quarantine mark，否则直接返回（不放回预热池）；
  - 有待定会话创建/需容器回收 → 记录 warning 并 `_destroy_tracked` 回收；
  - 正常：从 active 表移除、清线程表和 identity、把 `(info, now)` 放进 `_warm_pool`（记 `_warm_pool_identity`）、`sandbox.close()`；然后 `_refresh_ownership` 保持预热期间的租约，若对端已持有则 `_forget_lost_sandbox(expected_epoch)`。
- `destroy(sandbox_id, expected_container_id=None)`（3347-3548）：Docker 后端按不可变容器 ID 建 `DockerTeardownTarget`，经 `_destroy_docker_target` 走“本地预留 → 排队/销毁许可 `reserve_for_teardown` → 保存 teardown 日志 → 摘除客户端 → claim(for_destroy) → 心跳下 capture + destroy_generation → retire_teardown”；非 Docker 后端走 `_destroy_tracked` → `_destroy_reserved`（隔离/重试/代际移除）。
- `reset()`：丢弃 lease manager、关闭 serializer 与 worker executor（不销毁容器，交给 shutdown/回收）。
- `shutdown()`（3556-3710）：锁内置 `_admission_closed = True`（不可撤销），首次置 `_shutdown_called`；停 idle checker 和 lease renewal（join 失败 fail-closed 可重试）；Docker 后端 `_shutdown_docker_sandboxes`（先快照 targets，重试不重新发现，逐个 force 销毁，失败收集后抛错）；其他后端 `_shutdown_tracked_sandboxes`（活跃 + 失败重试 + 预热池逐個销毁，失败保留记录可重试）；关闭 ownership store、lease manager、serializer、executor。

---

## 第四部分：两个 Backend

### 4.1 `LocalContainerBackend`（`local_backend.py`）

- **运行时检测** `_detect_runtime`（1010-1041）：macOS 且 `network.mode == "open"` 时优先 `container --version`（Apple Container）；但如果该 prefix 下还有托管的 Docker 沙箱（`_docker_has_managed_sandboxes`，用 label `deerflow.role=sandbox` 筛选），继续用 Docker 以便启动对账；受限网络模式（non-open）强制 Docker 且要求 Engine 28+。
- **命名与标签**：容器名 `{container_prefix}-{sandbox_id}`；Docker labels：`deerflow.sandbox_id`、`deerflow.role=sandbox`、`deerflow.network_mode`；标签用于发现/对账时区分自家沙箱与同名冲突/代理容器。
- **受限网络模式**（`create` → `_start_restricted_sandbox`，1377-1636）：为每个沙箱创建 1) 内部网络（`--internal`，gateway-mode isolated）2) 出口网络（`enable_icc=false`）3) 代理容器 `deer-flow-netproxy-{digest}`（`--cap-drop=ALL`、只读 rootfs、16MiB /tmp tmpfs、非 root 65532、只暴露端口给宿主、写入 `HTTP_PROXY` 等环境变量）4) 沙箱容器不 publish 端口，接到内部网络。代理源码 `network_proxy.py` 在建好后通过 stdin 拷进容器再启动。`_network_policy_digest` 把策略、allowed domains、代理镜像和代理源码 sha256 打进 label，策略变更后旧实例标记 `requires_replacement`。
- **`create`**（1045-1206）：开放模式下最多重试 10 个端口（`get_free_port`），记录 `_unknown_cleanup_ports` / `_pending_cleanup_ports[generation] = (sid, port)` 端口账本；遇到 "port is already allocated" 换下一个端口；遇到容器名冲突则 `discover` 已有实例并采用；最终返回 `SandboxInfo(sandbox_id, sandbox_url, container_name, container_id/apple_generation, request_headers)`，URL host 取 `DEER_FLOW_SANDBOX_HOST`（默认 localhost；DooD 下为 host.docker.internal）。
- **容器启动安全选项** `_start_container`（2736-3011）：Docker-only——`--cap-drop=ALL` + 仅保留 `CHOWN/FOWNER/SETUID/SETGID/DAC_OVERRIDE`（可用 `DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS=0` 全部去掉）、`--security-opt no-new-privileges`、`seccomp=unconfined`（默认，因为 Chromium；可 `DEER_FLOW_SANDBOX_SECCOMP_PROFILE` 或 `..._SECCOMP_UNCONFINED=0` 改 builtin）、内存/CPU/PID 上限（`DEER_FLOW_SANDBOX_MEMORY/CPUS/PIDS_LIMIT`）、可选 `--user`、可选 `--network`（拒绝 `host`/`none`/`container:`）、`-p <bind_host>:<port>:8080`、`--rm -d`、环境变量、配置 mounts（支持 policy-scoped 排除根）、额外 mounts、镜像。启动 timeout 600s；超时时异常只保留 `[runtime, "run"]`，避免把含 host 路径的命令泄露到持久化错误。
- **发现/探活**：`probe_instance` 比较 `generation`（Docker `Id` / Apple launch label），检查容器状态、`deerflow.network_mode` 标签是否一致、代理/网络策略是否 compatible，最后 `probe_endpoint` 请求 `/v1/sandbox`；`inspect_runtime` 不要求 running/ready，仅供代际清理；`is_absent` 仅在 inspect 明确为空时为真；`discover` 找运行中容器、校验标签/模式/会话容量/网络策略、等待就绪（5 秒）；`list_running` 用 `docker ps` + 批量 `inspect`（开放 2 次子进程、受限至多 3 次），枚举失败必须 raise，不能当成空列表。
- **销毁**：`destroy`（1774-1835）对受限/需替换实例先删代理、按 `container_id`（代际）停容器、释放端口预留、清理网络资源；`destroy_generation`（1729-1772）只按捕获的不可变 ID 清理容器/代理/网络，释放端口前确认原始代际已消失；`capture_docker_resources` / `generation_absent` / `teardown_complete` 支持失败重试与代际校验。
- **退出清理**：`_cleanup_restricted_resources`、`_discard_sandbox_attempt_by_start_token` 等按 start token 区分“本次尝试创建的残留”与对端资源。

### 4.2 `RemoteSandboxBackend`（`remote_backend.py`）

只是 Provisioner 的 HTTP 客户端（`requests`，`X-API-Key` 头）：
- `create` → `POST /api/sandboxes`，payload：`sandbox_id`、`thread_id`（可空）、`user_id`、`include_legacy_skills`、`skills_container_path`、`provision_lark_cli_runtime/broker`、可选 `max_shell_sessions`、`max_bash_sessions`、`environment`、`extra_mounts`。成功响应校验：2xx、JSON 对象、合法 `sandbox_url`、shell/bash 容量满足、lark broker 模式匹配；若已确认 2xx 但响应体不可用 → 抛 `SandboxCreationError(info=...)` 让 provider 带所有权围栏回滚；传输失败则保留给 Provisioner 幂等创建/孤儿清理。
- `destroy` → `DELETE /api/sandboxes/{id}`；`destroy_generation` → `DELETE /api/sandboxes/{id}/recovery?pod_uid=<generation>`（404 表示 Provisioner 未升级，409 表示 Pod/Service 身份变化）。
- `is_alive` → 状态接口；`inspect_runtime` → `GET /api/sandboxes/{id}/presence`（独立于 Service 就绪，返回 Pod 存在性和 Pod UID）；`is_absent` 基于它；`wait_for_pod_removal` 轮询至 35 秒。
- `discover` → `GET /api/sandboxes/{id}`；`list_running` → `GET /api/sandboxes`（枚举失败必须 raise，不能当空列表）。
- 错误文本经 `_safe_error_text` 对 API key 的多种编码形式做脱敏（URL 编码、HTML 转义、JSON 转义等），避免密钥进入日志/模型输出。
- `operator_provisioner_environment` 过滤掉 provider 自己管理的 key，只转发放给 Pod 的 operator 环境变量。

### 4.3 就绪探测（`backend.py`）

- `wait_for_sandbox_ready`（同步）/`wait_for_sandbox_ready_async`（异步）：轮询 `GET {url}/v1/sandbox`，200 视为就绪；用 `time.monotonic()` / `loop.time()` 计算截止时间，单次探测和退避都 clamp 到剩余预算，避免时钟跳变或单次慢请求超时；
- `_open_client`：`httpx.AsyncClient` 构造会同步加载 TLS trust store，放到线程里并作为 task shield；若构造期间被取消，等构造完成后关闭返回的 client，不泄漏；
- `compare_generation` 只比较不可变代际，缺失标识返回 `"unknown"`；`probe_endpoint` 用 `requests` 3 秒超时、禁止重定向访问 `/v1/sandbox`。

---

## 第五部分：`AioSandbox` 客户端（`aio_sandbox.py`）

### 5.1 初始化与 SDK 客户端（125-306）

- 类标志：`persistent_shell_sessions = True`、`artifact_root = "/mnt/user-data"`、`marks_read_failures = True`、`supports_command_cancellation = True`。
- 参数：`id`、`base_url`、`home_dir`、`request_headers`（受信任控制面中继头，**不注入命令**）、`default_command_timeout`、`lark_cli_broker`（`None` = 未证明，fail-closed）、`max_bash_sessions`（建立 `threading.BoundedSemaphore` 做 bash 并发准入）、`on_failure` 回调。
- 客户端：若 `sandbox_http_trust_env(base_url)` 为真直接构造 `agent_sandbox.Sandbox(base_url, timeout=600)`；否则自建 `httpx.Client(trust_env=False, follow_redirects=True)` 传入。`request_headers` 写入 SDK headers（中继鉴权）。
- **关闭 SDK 客户端**（289-...）：Fern 生成的 `agent_sandbox.Sandbox` 没有 `close()`/`__exit__`，所以沿属性链 `client._client_wrapper.httpx_client.httpx_client`（Fern wrapper → 真正的 `httpx.Client`）找到 socket 持有者关闭，释放连接池。
- **admission / sealing / teardown**：
  - `_admit_operation` 上下文：计数活跃操作，已封存/预留 teardown 时拒绝新操作；
  - `reserve_for_teardown`：仅当 `_active_operations == 0` 时授予“暂停直接 SDK 操作”许可；
  - `try_seal_for_recovery`：无在途操作时封存，之后该客户端不能再被使用；
  - `_sdk_operation` 装饰器统一包裹方法（计数 + 失败证据上报 + 状态检查）。

### 5.2 会话管理与执行作用域（405-1000）

- AIO 有两个会话平面：`shell`（`/v1/shell`，持久 PTY）和 `bash`（`/v1/bash`，独立子进程，支持 env）。
- 会话创建状态机 `_SessionCreationState(pending, ambiguous)`：
  - `_begin_session_creation`：若该平面已有 ambiguous 会话 → 抛错要求回收容器；
  - 创建成功 `_resolve_session_creation`；失败分为“确定失败”（`httpx.ConnectError` 或 4xx）直接抛出，和“结果未知” → `_mark_session_creation_ambiguous` + 尽力清理；清理成功**不**清除 ambiguous 墓碑（原创建请求可能稍后才提交）。
  - `has_pending_session_creates` / `requires_container_recycle`：后者包含默认 shell 损坏、命令清理失败、任一平面存在 ambiguous 会话。
- 默认 shell（隐式持久 PTY）损坏或停止后会创建 `_recovery_session_id` 替代；一旦默认 shell 被标记损坏，后续不再回退到隐式会话。
- **命令执行作用域**：`execute_command_in_scope(command, env, timeout, scope_id=...)`（778+）由子代理等带 `scope_id` 的调用使用：
  - 每个 scope 有独立 `_ScopedShellSession`（自己的锁、取消事件、清理状态）；
  - shell 执行时在命令前 `export DEERFLOW_COMMAND_OWNER=<token>;` 并以 `async_mode=True` 提交，轮询 `wait_for_process` / `view`，从 console 找到匹配 `prepared` 的那条输出（避免并发会话互相污染输出）；超时 kill 进程返回 `exit_code 124, status hard_timeout`；取消时 `_stop_owned_processes` 用 `command_cleanup.py` 的脚本按环境变量标记找到属于该 scope 的进程并 SIGINT/SIGTERM；
  - 未带 scope 的调用用共享 `command_lock(self._lock, scope)` 串行在隐式 shell 上（AIO 隐式持久 shell 并发会返回 `ErrorObservation`）。
- **`execute_command` 两条路径**（1082-1428）：
  1. **无 env**（`env` 为 None/空）：走旧的 `shell.exec_command` 持久 shell 路径，参数 `no_change_timeout = max(600, ceil(T+5))`、`hard_timeout=T`、`request_options={timeout_in_seconds: ceil(T+5), max_retries: 0}`；对传输错误/网关 5xx/`_UnknownCommandOutcome` 标记默认会话损坏并按需重建；返回 `_render_shell_output`（处理 `Exit Code`、超时、`ErrorObservation` 等）。
  2. **有 env**：走 `/v1/bash/exec`（`_execute_with_env` → `_run_bash_exec`），每次命令创建新的显式 bash 会话，命令前加 `exec < /dev/null` 关闭 stdin；env 以结构化字段传递，绝不拼进命令字符串；bash 并发受 `BoundedSemaphore(max_bash_sessions)` 限制；命令结束后尽力 `bash.close_session`。若镜像不支持 `/v1/bash/*`（404）则记住 `_bash_exec_unsupported` 并返回明确错误（建议升级镜像到 ≥1.9.3）。
- **不确定结果处理**：`_UnknownCommandOutcome` 表示提交后状态丢失，绝不重试；`_command_cleanup_failed = True` 会让客户端 `requires_container_recycle`，release 时直接回收容器而不是放回预热池。
- **超时**：`_DEFAULT_HARD_TIMEOUT = 600`（provider 的 `bash_command_timeout` 覆盖）；`_REQUEST_TIMEOUT_GRACE_SECONDS = 5`；清理/会话创建请求固定 `timeout_in_seconds=5`，避免清理挂死。

### 5.3 文件与搜索接口（1431-1956）

- `read_file`（1431-1504）：走 `file.with_raw_response.download_file(path)` 的下载通道（不是 `/v1/file/read`，后者会把所有换行变 `\n`、按裸 `\r`/Unicode 分隔符切行，破坏 `str_replace` 的 CRLF 保留）；`read_download_stream` 限制 100 MiB；400/404、非 UTF-8、远程协议中断返回 `ReadFailureText(...)`（`marks_read_failures=True`）；超过 100 MiB 抛 `OSError(EFBIG)`（写前读门禁必须靠异常阻止覆盖）；成功则按 `start_line/end_line` 用 `slice_file_lines` 切。
- `download_file`（1507-1543）：`download_limit(max_bytes, 100MiB)`；先做 `..` 路径穿越检查 + 必须位于 `/mnt/user-data` 前缀；持 `self._lock` 遍历流（避免 close() 并发关闭连接池），`read_download_stream` 有界读取。
- `list_dir`（1546-1635）：用默认 shell 执行 `remote_list_dir_command`，超时固定 60 秒（不复用 600 秒的 bash 超时，避免挂死的 find 长期持锁）；传输错误/非终止状态标记 shell 代际损坏并抛 `OSError`/`TimeoutError`；只接受完整列举结果，解析失败不返回部分列表。
- `write_file` / `update_file`（1638-1655, 1942-1956）：`file.write_file(...)` 支持 append；`update_file` 用 base64 编码内容 + `encoding="base64"` 写二进制。
- `glob`（1657-1864）：`include_dirs=True` 或 `/v1/file/glob` 返回 404 时，回退到沙箱内 `find`（`_glob_via_find`，经 `remote_list_dir_command` + `parse_remote_find_output`）；正常路径调 `file.glob_files`（把无 `/` 的 pattern 改写成 `**/` 以递归），结果再用共享 `path_matches` / `should_ignore_path_under_root` 过滤，多收一条判断截断。
- `grep`（1866-1939）：先本地 `re.compile` 校验（非法正则抛 `re.error` 交给工具层），调 `file.grep_files`（`max_file_size="1M"`、`recursive=True`、`fixed_strings`、`case_insensitive`；有 glob 时把 basename 作为 `include` 粗过滤），结果在 Python 再按目录范围/ignore 规则/glob 过滤，`GrepMatch` 截断预览。

---

## 第六部分：测试覆盖地图（代表性文件）

| 文件 | 覆盖内容 |
| --- | --- |
| `test_aio_sandbox_provider.py`（131 用例） | acquire/release/reset/shutdown、预热池、身份碰撞、ownership 租约与 grace、孤儿对账、quarantine、恢复、Docker teardown 重试、skills 隔离、lark-cli 等 |
| `test_aio_sandbox.py` | `AioSandbox` 客户端：shell/bash 路径、env、超时、取消、读写、glob/grep、错误渲染 |
| `test_aio_sandbox_local_backend.py` | 本地容器后端：运行时检测、端口、创建/销毁、发现/枚举/探活、受限网络资源 |
| `test_aio_sandbox_auto_restart.py` | `auto_restart` 与缓存容器健康检查 |
| `test_aio_sandbox_network_proxy.py` | 受限网络代理：allowlist、isolated、审批事件、策略 DB 边界 |
| `test_aio_sandbox_readiness.py` / `tests/blocking_io/test_aio_sandbox_readiness_ssl.py` | 就绪轮询与异步客户端构造不阻塞事件循环 |
| `test_aio_sandbox_recovery_errors.py` | 恢复错误证据与 defer 行为 |
| `test_aio_sandbox_restricted_creation_ports.py` / `test_aio_sandbox_spawn_ports.py` | 端口预留与启动失败回滚 |
| `test_remote_sandbox_backend.py` | Provisioner HTTP 客户端契约、错误脱敏、容量拒绝 |
| `test_sandbox_ownership_store.py` | memory/redis ownership store 契约（take/claim/renew 三态、TTL、for_destroy） |
| `test_sandbox_provider_lifecycle.py` / `test_sandbox_leases.py` | 跨 provider 生命周期与租约管理 |

运行方式：

```powershell
cd backend
python -m pytest tests/test_aio_sandbox_provider.py tests/test_aio_sandbox.py -q
python -m pytest tests/test_aio_sandbox_local_backend.py tests/test_remote_sandbox_backend.py tests/test_sandbox_ownership_store.py -q
```

---

## 第七部分：与 BoxLite 的对照总结

| 维度 | BoxLite（019） | AIO（本篇） |
| --- | --- | --- |
| SDK 形态 | async-native，私有 loop 桥接 | 同步 `agent_sandbox`（Fern + httpx），阻塞操作 offload 到线程 |
| 后端抽象 | 无（直接 `SimpleBox`） | `SandboxBackend`：本地容器 vs Provisioner Pod |
| 并发/多实例 | 单进程锁 + `AcquireSerializer` | 进程内 `AcquireSerializer` + 跨进程 flock + 跨实例 ownership 租约 + 本地 teardown 预留 + epoch |
| 预热池 | `WarmPoolLifecycleMixin` 两钩子 | 覆写 `_reap_expired_warm` / `_evict_oldest_warm` / `_destroy_warm_entry`，额外做租约 claim、心跳、隔离检查 |
| 销毁安全 | 终态失败失活 + 适配器代际保护 | `del:` 租约 + 心跳续期 + generation 绑定 + Docker teardown 日志 + 双重确认 | 
| 不确定状态 | 读失败抛异常/标记 closed | quarantine 持久记录 + ambiguous session 墓碑 + 回收容器而非放回预热池 |
| 会话 | 每条命令 `sh -lc` 全新 | 持久 shell（串行）+ bash 会话（并发/带 env）+ scope 级隔离与取消 |
| 文件实现 | `cat`/base64/`find`/`grep` 命令行 | HTTP 文件 API（download/write/glob/grep）+ `find` 回退 |
| 网络隔离 | 无 | 本地 Docker 受限模式：内部网络 + 代理 sidecar + allowlist/审批 |

> 阅读建议：先掌握 [019](019-boxlite-provider深读.md) 的“状态表 + 预热池 + 混入类”基础模型，再按本笔记第三～五部分的顺序看 AIO：**先看 Provider 生命周期与三层并发防护，再看两个 Backend，最后看 AioSandbox 的会话与文件 API**。第一遍可以跳过 lark-cli、ownership/grace 的边界注释、Docker teardown 日志细节，第二遍再补。

---

## 可运行示例：ownership 租约的 take / claim / renew 三态

不启动任何容器，直接体验 `MemoryOwnershipStore` 的语义（与 AIO 生产用的 Redis store 共用同一契约）：

```python
# 运行方式（在 backend 目录下）：保存为 ownership_demo.py 后执行
#   .\.venv\Scripts\python.exe ownership_demo.py
from deerflow.sandbox.ownership.base import RenewOutcome
from deerflow.sandbox.ownership.memory import MemoryOwnershipStore

store = MemoryOwnershipStore(owner_id="gateway-a", ttl_seconds=60)

print("1) take:", store.take("sbx-1"), "owner:", store.owner("sbx-1"))
print("2) renew:", store.renew("sbx-1").value)
print("3) claim for_destroy:", store.claim("sbx-1", for_destroy=True))
print("4) take during teardown:", store.take("sbx-1"))
print("5) renew during teardown:", store.renew("sbx-1").value, "(LOST = peer/teardown, do not retake)")
store.release("sbx-1")
print("6) owner after release:", store.owner("sbx-1"))
print("7) renew after release:", store.renew("sbx-1").value, "(LAPSED = free to re-claim)")
```

实测输出（Windows + `backend/.venv`）：

```text
1) take: True owner: gateway-a
2) renew: renewed
3) claim for_destroy: True
4) take during teardown: False
5) renew during teardown: lost (LOST = peer/teardown, do not retake)
6) owner after release: None
7) renew after release: lapsed (LAPSED = free to re-claim)
```

---

## 自测题

1. `take()` 和 `claim()` 的区别是什么？为什么销毁路径必须用 `claim(for_destroy=True)`？—— 答：`take` 用于 acquire 接手，允许抢占活对端的普通租约但拒绝正在销毁（`del:`）的容器；`claim` 只拿到无主或自己的租约，绝不允许抢走活对端负责的容器。销毁路径用 `claim(for_destroy=True)` 既保证不误杀对端，又写入 `del:` 标记阻止并发 `take` 接手即将被销毁的容器。
2. `renew()` 为什么必须区分 `LAPSED` 和 `LOST`？—— 答：`LAPSED` 表示租约不存在（过期或 Redis 重启丢数据），重新 `claim` 是安全的，可以避免全集群沙箱因 Redis 重启被驱逐；`LOST` 表示对端持有租约，重新抢占会导致对端正在服务的容器被误回收（#4206）。
3. 为什么发现无主容器时不能立刻接管/销毁，而要等一个租约 TTL 的恢复宽限期？—— 答：Redis 可能在所有 owner 存活时整体丢状态，此时无主只是假象；等一个完整 TTL，活 owner 会在这期间续期重新发布租约，只有真正没有主人的容器才跨过宽限期。宽限期绑定容器 generation，防止同一逻辑 ID 的新代际继承旧计时。
4. 所有权 store 已经排他其他进程了，为什么还需要 `_local_teardown` 和 `_acquire_epoch`？—— 答：store 的 `claim()` 对自己的租约也会成功，不排自己进程的 reaper 线程；reaper 的决定在 `_lock` 外做出后可能被同进程的 acquire 失效。`_local_teardown` 在锁内与 `still_reapable` 谓词原子登记，封住 reaper 方向；`_acquire_epoch` 让“丢失租约”的过期判定在 acquire 已重新接手后失效，封住 forget 方向。
5. 为什么 `execute_command` 有 env 时不能走持久 shell，而要新开 `/v1/bash` 会话？—— 答：`/v1/shell` 的 `exec_command` 没有 env 参数；若把 env 拼进命令字符串会泄露请求级密钥并可能被 shell 解析污染。`/v1/bash/exec` 支持结构化 env，且每次临时会话用完关闭，确保密钥不跨命令驻留。
6. `AioSandbox.read_file` 为什么不走 `/v1/file/read`？—— 答：该接口会把所有换行归一成 `\n`，并按裸 `\r` 等字符切行，导致 CRLF 文件被 `str_replace` 写回成 LF、行号范围也不一致；下载通道保留原始字节，超限由 `read_download_stream` 在读取过程中截断。
7. `sandbox.ownership.type: memory` 在多 Gateway 实例下有什么风险？—— 答：memory 只存在本进程，`supports_cross_process = False`，对端看不到租约，会把所有容器当成孤儿接管并空闲销毁，工具调用出现 502 / connection refused；多实例必须用 `redis`（或通过 stream_bridge 自动推断）。
