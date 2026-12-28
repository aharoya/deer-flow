# 019 - BoxLite Sandbox Provider 深读

> 以 `deerflow/community/boxlite/` 为样本，逐段走读一个“小而全”的 `SandboxProvider` 实现：私有 asyncio 事件循环桥接、确定性 ID、预热池认领与健康检查、终态失败失活、启动孤儿接管、优雅关闭，以及 `BoxliteBox` 的 8 个 `Sandbox` 方法如何用 shell 命令实现。

---

## 概念先导（先懂概念，再看代码）

| 概念 | 是什么 | 在 BoxLite 里的体现 |
| --- | --- | --- |
| **microVM** | 带独立内核的轻量虚拟机，隔离强于容器、启动快于传统 VM；通过 virtio/vsock 等与宿主机通信 | BoxLite 在 Linux 走 libkrun/KVM，macOS 走 Hypervisor.framework |
| **daemonless / OCI-native** | 不需要常驻守护进程，直接运行标准 OCI 镜像 | `SimpleBox(name=..., image=...)` 直接指定任意 OCI 镜像 |
| **event-loop-affine（事件循环绑定）** | 异步对象只能在创建它的事件循环上使用；换线程/换 loop 调用会报错 | `SimpleBox` 是 async-native，必须在 provider 唯一的私有 loop 上运行 |
| **私有事件循环桥接** | 同步代码需要调异步 API 时，起一个专属后台线程跑事件循环，再用 `run_coroutine_threadsafe` 把协程投过去并同步等结果 | `_EventLoopThread` + `provider._loop.run(...)` |
| **确定性沙箱 ID** | 同一 `(user_id, thread_id)` 永远得到同一个 ID，便于复用、定位和接管 | `derive_sandbox_scope_token` 生成 16 位十六进制 |
| **预热池（warm pool）** | `release()` 不销毁实例，放回池中保持运行；同身份下次 `acquire()` 直接认领 | `_warm_pool: dict[id, (BoxliteBox, 时间戳)]` |
| **健康检查跳过窗口** | 刚释放不久的 VM 认为大概率存活，可选跳过 `echo ok` 探活以降低延迟 | `health_check_skip_seconds` + `_skip_health_check_warm_ids` |
| **终态失败（terminal failure）** | vsock 断开、连接被拒等无法恢复的传输错误，说明 VM 已不可用，应主动失活 | `TERMINAL_ERROR_MARKERS` 与 `_invalidate_box` |
| **bootstrap** | 新实例启动后先执行的初始化命令，让虚拟路径在实例内真实存在 | 启动后 `mkdir -p /mnt/user-data/{workspace,uploads,outputs} /mnt/skills` |
| **busybox-portable** | 只用 busybox 和 GNU 都支持的 shell 工具参数，保证任何 OCI 镜像都能跑 | `find -H ...`、`grep -r -H -n -I -E/-F`，不用 `--include`/`-m` |
| **管道状态标记** | POSIX `sh` 默认没有 `pipefail`，`cmd | head` 的退出码会掩盖 cmd 失败；在输出末尾写一段状态标记来还原真实结果 | `__DF_SEARCH_STATUS__:`、`__DF_READ_STATUS__:` |

---

## 选型建议：为什么先读 BoxLite 再读 AIO（上一轮回答原文）

推荐分两种目标来看：

- **学习 Provider 实现机制**：最推荐读 `boxlite`
- **要改生产默认隔离方案**：读 `aio`（但要挑重点看，它太庞大）

### 候选对比

| Provider | 核心代码量 | 覆盖的机制 | 上手难度 | 适合谁 |
| --- | --- | --- | --- | --- |
| `boxlite` | ~1100 行（`provider.py` 672 + `box.py` 426） | 确定性 ID、预热池、`AcquireSerializer`、锁与并发、健康检查、shutdown、虚拟路径、环境变量校验 | ★★ 最清晰 | **首选精读**，学架构和写新 provider |
| `tenki` | ~965 行（488 + 477） | 同上 + 云端 bootstrap、HOME 路径重映射 | ★★ | 想看云沙箱 SDK 集成 |
| `boxd` | ~1330 行（850 + 479） | 同上 + 输出回传、流式写入 | ★★★ | 想看云机器细节 |
| `opensandbox` | ~1830 行（1338 + 492） | 同上 + K8s PVC 工作区、资源配额、server proxy | ★★★ | 需要 K8s 沙箱 |
| `local` | ~2000 行（1466 + 541） | 8 个 Sandbox 方法、线程路径映射、LRU 缓存；无预热池/外部 SDK | ★ | 先看接口契约和文件工具契约 |
| `e2b` | ~3500 行 | 云 VM、容量控制、远程对账（reconciliation） | ★★★★ | 需要多实例容量治理 |
| `aio` | ~8700 行（含两个 backend） | 全部机制：预热池、ownership 租约、quarantine、网络代理、实例恢复、双后端、Provisioner | ★★★★★ | 生产环境改造、排障 |
| `vefaas` | ~3800 行 | SigV4 自研客户端、快照、TOS 挂载 | ★★★★ | 云厂商集成 |

### 为什么首选 `boxlite`

1. **小而全**：它把“一个合格 provider 必须会的事”都写全了，而且代码只有 ~1100 行，没有 ownership/quarantine/网络代理等旁支干扰。
2. **结构最标准**：`__init__` 状态表 → `acquire` → `_reclaim_warm_pool` → `release` → `shutdown`，可以一竿子顺下来。
3. **能看到关键细节**：确定性 ID（`derive_sandbox_scope_token`）、异步 SDK 的专用 event loop 桥接、健康检查跳过窗口、身份碰撞保护 `SandboxIdentityCollisionError`、`WarmPoolLifecycleMixin` 两个钩子怎么用。
4. **有配套文档**：`backend/packages/harness/deerflow/community/boxlite/README.md` 和 `AGENTS.md`，读完代码可对照。

注意：BoxLite 是 microVM，**Windows 上跑不起来**（需 Linux KVM 或 macOS Hypervisor.framework），所以适合“读代码”，不适合动手跑。

### 如果目标是动手跑 + 改本项目的生产沙箱

那读 **`aio`** 更直接，因为它是默认推荐的隔离方案，Windows 上通过 Docker Desktop 就能跑。但不要通读 8700 行，建议按顺序只看这几个切片：

1. `aio_sandbox_provider.py`：只读 `acquire` / `release` / `get` / `shutdown` 和预热池、ownership 相关方法（跳过 lark-cli、quarantine 细节第一遍）
2. `backend.py`：`SandboxBackend` 抽象，理解本地/远程如何切换
3. `local_backend.py`：Docker/Apple Container CLI 怎么起容器、端口分配
4. `remote_backend.py`：Provisioner 模式的 HTTP 调用
5. `aio_sandbox.py`：`execute_command` / `read_file` / `download_file` 怎么调 `agent_sandbox` SDK

### 建议的阅读顺序

1. 先花 10 分钟看 `deerflow/sandbox/sandbox.py`（8 个抽象方法）和 `sandbox_provider.py`（`acquire`/`get`/`release` 三个核心方法 + `get_sandbox_provider`）
2. 精读 `boxlite/provider.py` + `box.py`，对照 `warm_pool.py` 看 mixin 的两个钩子
3. 再看 `local` 或 `opensandbox` 加深文件操作/远端 API 的处理
4. 最后挑 `aio` 的上述切片看生产级增强

---

## 第一部分：BoxLite 的代码地图

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `deerflow/community/boxlite/provider.py` | 672 | `BoxliteProvider`：配置、状态表、acquire/get/release、预热池认领、健康检查、孤儿接管、失活、reset/shutdown；私有事件循环桥接 `_EventLoopThread`；恢复句柄适配器 `_AsyncBoxAdapter` |
| `deerflow/community/boxlite/box.py` | 426 | `BoxliteBox`：`Sandbox` 适配器，8 个抽象方法（`execute_command` / `read_file` / `write_file` / `update_file` / `download_file` / `list_dir` / `glob` / `grep`）以及桥接辅助 `_exec`/`_sh`、路径校验、错误分类 |
| `deerflow/community/boxlite/__init__.py` | 41 | 包文档 + 导出 `BoxliteBox`、`BoxliteProvider` |
| `deerflow/community/boxlite/README.md` | 101 | 配置、宿主机要求、设计、契约覆盖、测试说明、状态 |
| `deerflow/community/boxlite/AGENTS.md` | 18 | 开发约束（私有 loop、只接管不创建、恢复语义、懒导入） |
| `backend/tests/test_boxlite_provider.py` | 2100+ | 不依赖 BoxLite SDK 的单元测试（假 SDK） |
| `backend/tests/test_boxlite_recovery_sdk.py` | — | 安装 SDK 后对原生运行时边界的契约测试 |
| `deerflow/sandbox/acquire_serialization.py` | 249 | `AcquireSerializer`：按 key 串行化 acquire/release |
| `deerflow/sandbox/warm_pool.py` | 136 | `WarmPoolLifecycleMixin`：`replicas` 淘汰与 `idle_timeout` 回收 |
| `deerflow/sandbox/identity.py` | — | `derive_sandbox_scope_token` |
| `deerflow/sandbox/remote_search.py` / `remote_list_dir.py` | — | 远程 `find`/`grep` 命令包装与 stdout 解析（状态标记） |
| `deerflow/sandbox/download.py` | 40 | `download_limit`：取调用方/provider 上限的较小值 |

---

## 第二部分：`BoxliteProvider` 逐段走读

### 2.1 模块级常量与懒导入

`provider.py:44-92`：
- `DEFAULT_IMAGE = "python:3.12-slim"`
- `_BOX_NAME_PREFIX = "deer-flow-boxlite-"`：给 BoxLite 实例起名 `<prefix><sandbox_id>`，启动接管时靠前缀识别“自家实例”。
- `_VIRTUAL_DIRS`：启动后要建的 4 个目录 `/mnt/user-data/{workspace,uploads,outputs}` 和 `/mnt/skills`。
- `_import_simplebox()` / `_import_boxlite_runtime()`：**懒导入** `boxlite` 包。未安装时其他 provider 和默认 harness 安装完全不受影响；只有选中本 provider 并在 acquire/启动接管时才触发 `ImportError`，报错信息给出 `pip install "deerflow-harness[boxlite]"` 提示。

### 2.2 `_EventLoopThread`：同步到异步的桥

`provider.py:95-147`。问题：DeerFlow 的 `Sandbox` 接口是同步的，可能被任意 `asyncio.to_thread` 线程调用；BoxLite SDK 是 async-native 且句柄绑定事件循环。方案：

- 构造时起一个名为 `boxlite-loop` 的 **daemon 线程**，线程内 `asyncio.new_event_loop()` + `run_forever()`，用 `threading.Event` 等 loop 就绪（最多 5 秒）。
- `run(coro, timeout=None)`：`asyncio.run_coroutine_threadsafe(coro, self._loop)` 投递协程，调用 `future.result(timeout)` 阻塞当前线程等结果。
- **超时处理**：若桥接等待本身超时（builtin `TimeoutError`，区别于 SDK 自己的 `boxlite.TimeoutError`），且 `future` 尚未完成，则 `future.cancel()`，避免同步调用方已经返回超时后协程还在后台改沙箱状态。
- `close()`：`call_soon_threadsafe(loop.stop)` + `_write_to_self()` 唤醒 loop（某些平台 `stop()` 需要唤醒 selector）+ join 5 秒；线程仍未退出则抛 `_BoxliteLoopShutdownTimeout`（shutdown 可重试），否则关闭 loop。

> 为什么不直接用 SDK 的同步门面？README 说明：BoxLite 的 greenlet 同步 API 在已有 async 上下文中会拒绝运行且线程绑定，不如自己持有单一 loop 稳定。

### 2.3 `_AsyncBoxAdapter`：接管旧实例的命令适配

`provider.py:150-200`。启动接管时用 `runtime.get(name)` 拿到的是原生 async Box（不是 `SimpleBox`），它没有 `SimpleBox.exec` 的聚合语义。适配器 `exec(...)`：
- 调 `self._box.exec(cmd, list(args) or None, env_items, user=..., timeout_secs=..., cwd=...)` 得到 execution；
- 并发收集 `stdout()` / `stderr()` 两个异步流（`asyncio.gather`，单个流收集失败只记日志、保留已收部分）；
- 再 `await execution.wait()` 取 `exit_code` / `error_message`；`wait()` 失败记日志并把 `exit_code` 设为 `-1`；
- 返回 `ExecResult(exit_code, stdout, stderr, error_message)`，与 `SimpleBox.exec` 的返回结构对齐。
- `stop()` 直接 `await self._box.stop()`。

### 2.4 `BoxliteProvider.__init__`：状态表与启动顺序

`provider.py:203-245`。类声明 `class BoxliteProvider(WarmPoolLifecycleMixin[BoxliteBox], SandboxProvider)`，能力标志：
- `uses_thread_data_mounts = False`：远端 VM 不共享 Gateway 文件系统，上传/输出需显式同步；
- `needs_upload_permission_adjustment = True`；
- `_idle_checker_thread_name = "boxlite-idle-reaper"`。

初始化顺序很关键：

```text
_lock / _acquire_condition / _pending_acquires
_boxes: dict[sandbox_id, BoxliteBox]              # 活跃
_thread_boxes: dict[(user_id, thread_id), id]      # 身份索引
_warm_pool: dict[id, (BoxliteBox, monotonic)]      # 预热池（mixin 约定）
_active_box_identity / _warm_pool_identity         # 归属身份，防 ID 碰撞
_skip_health_check_warm_ids: set[id]               # 跳过探活集合
_acquire_serializer = AcquireSerializer[str](...)  # 按 sandbox_id 串行
_idle_checker_stop / _idle_checker_thread
_shutdown_called / _loop_cleanup_pending
_config = self._load_config()                      # 读 config.yaml 的 sandbox 段
_loop = _EventLoopThread()                         # 私有事件循环
atexit.register(self.shutdown)
_reconcile_orphans()                               # 启动接管上次遗留实例
_start_idle_checker()                              # idle_timeout <= 0 时不启动
```

**配置加载 `_load_config`（247-266）**：从 `get_app_config().sandbox` 用 `getattr(..., default)` 读 `image`、`memory_mib`、`cpus`、`environment`、`replicas`、`idle_timeout`、`health_check_skip_seconds`；`replicas`/`idle_timeout` 缺省用 mixin 的 `DEFAULT_REPLICAS=3` / `DEFAULT_IDLE_TIMEOUT=600`；`$VAR` 在 `AppConfig` 加载时已解析，这里直接用。注意 `health_check_skip_seconds` 在配置模型里校验为非负有限数，这里再 `float(...)`。

**身份 key**：`_thread_key` 返回 `(user_id or "", thread_id)`，即 user 为空时也占一个独立桶；`thread_id=None` 时走无 scope 的随机 ID 分支（见 acquire）。

### 2.5 预热池 mixin 的两个钩子

- `_active_count_locked()`（289-291）：返回 `len(self._boxes)`，供 mixin 计算“活跃 + 预热”总数。
- `_destroy_warm_entry(sandbox_id, entry, *, reason)`（293-313）：预热池条目被移出后调用；先清理残留的 `_skip_health_check_warm_ids` / `_warm_pool_identity`（防止条目已被他人认领误删），再 `entry.close()`，按 `reason`（`idle_timeout` / `replica_enforcement` / `health_check_failed`）打日志，异常只告警不抛出。

`WarmPoolLifecycleMixin`（`warm_pool.py:17-128`）提供：
- `_replica_count()`：`replicas` 和 `len(_boxes) + len(_warm_pool)`；
- `_evict_oldest_warm()`：挑时间戳最小的预热条目移除并 `_destroy_warm_entry(reason="replica_enforcement")`；
- `_reap_expired_warm()`：用 `time.monotonic()` 判断 `now - timestamp > idle_timeout` 的条目，移除并销毁（reason=`idle_timeout`）；`idle_timeout <= 0` 直接返回；
- `_idle_checker_loop()`：daemon 线程每 `IDLE_CHECK_INTERVAL=60` 秒调一次 `_cleanup_idle_resources`；
- `_stop_idle_checker()`：设置停止事件，join 5 秒，仍存活抛 `RuntimeError`。

### 2.6 `acquire`：核心生命周期入口

`provider.py:410-501`：

1. **准入与在途计数**：在 `_acquire_condition`（基于 `_lock` 的 Condition）下检查 `_shutdown_called`，拒绝新 acquire；`_pending_acquires += 1`。`finally` 中减一并 `notify_all()`（shutdown 靠这个等所有在途 acquire 结束）。
2. **`thread_id is None` 分支**（417-428）：生成随机 8 位 UUID 当 ID，`_create_box(sandbox_id)` 新建；登记 `_boxes[id] = box` 与 `_active_box_identity[id] = None`（归属未知）。若登记时发现已在 shutdown，则立即关闭新 box 并抛错，防止泄漏。
3. **正常 scope 分支**（430-433）：
   - `key = (user_id or "", thread_id)`；
   - `sandbox_id = derive_sandbox_scope_token(user_id=user_id, thread_id=thread_id)`（16 位小写十六进制 SHA-256 截断）；
   - `with self._acquire_serializer.hold(sandbox_id): return self._acquire_scope_locked(key, sandbox_id)` —— 按 **sandbox_id** 串行，保证同一身份并发 acquire 只建一个 VM。
4. `_acquire_scope_locked(key, sandbox_id)`（451-501）：
   - 加 `_lock`：仍检查 `_shutdown_called`；`_thread_boxes[key]` 命中且仍在 `_boxes` → 直接返回（幂等）。
   - 若 `sandbox_id in _boxes`：检查 `_active_box_identity[sandbox_id]` 是否等于 `key`；不等 → 抛 `SandboxIdentityCollisionError`（理论上哈希碰撞或不同身份同 ID）；相等则补写 `_thread_boxes[key]` 后返回（例如另一线程已为该 key 建好箱）。
   - `_reclaim_warm_pool(sandbox_id, key)` 返回非 None → 加锁再检查 shutdown 后写 `_thread_boxes[key]`，返回。**注意此时 `_reclaim_warm_pool` 内部已把 box 放回 `_boxes` 并填了 `_active_box_identity`**。
   - 否则 `_create_box(sandbox_id)`：
     - 先 `replicas, total = self._replica_count()`；`total >= replicas` 时 `_evict_oldest_warm()` 淘汰最老预热实例（活跃实例不会淘汰，全部活跃时会超过软上限并告警 `_log_replicas_soft_cap`）。
     - 调 `_import_simplebox()`，在私有 loop 上运行 `_make()`：`SimpleBox(name=_box_name(id), image=..., memory_mib=..., cpus=...)` → `await box.start()` → `await box.exec("sh", "-lc", "mkdir -p /mnt/user-data/workspace /mnt/user-data/uploads /mnt/user-data/outputs /mnt/skills")`。`_make` 失败时异常直接上抛（包装为 BoxliteBox 已来不及），不会登记。
     - 返回 `_wrap_box(sandbox_id, box)`：构造 `BoxliteBox(id, box, self._loop.run, default_env=config["environment"], on_terminal_failure=lambda ...: self._invalidate_box(...))`。lambda 引用闭包里的 `wrapped`，用于识别“这个失败是否来自当前这一代实例”。
   - 创建后登记（479-500）：检查 shutdown（是则 `box.close()` 并抛错）；若 `box.id in _boxes` 且归属同为 key → 复用已有（同时关闭刚创建的多余 box）；归属不同 → 关闭并抛 `SandboxIdentityCollisionError`；否则登记 `_boxes`/`_active_box_identity`/`_thread_boxes`。
5. `acquire_async`（439-449）：把整个同步 `acquire`（含 serializer 等待）交给 `self._acquire_serializer.run_on_executor(...)`（serializer 自己的有界线程池，而不是默认 executor）。await 方被取消时，后台 worker 仍会把 acquire 跑完并释放 serializer 锁，重试者会排在它后面而不是并发重叠；`run_on_executor` 还手动 `contextvars.copy_context()` 保留 trace id 等请求上下文。

### 2.7 `_reclaim_warm_pool`：认领、跳过探活与健康检查

`provider.py:563-692`，是 BoxLite 里最细的一段：

1. 加锁查 `_warm_pool`，不存在返回 `None`；读 `_warm_pool_identity[sandbox_id]`，**非 None 且不等于当前 key** → 抛 `SandboxIdentityCollisionError`（防止跨身份认领；启动接管来的条目 identity 为 `None`，首次认领时允许）。
2. 记录 `skip_eligible = id in _skip_health_check_warm_ids`（仅本 provider 通过 `release()` 放进池的才会加入该集合；启动接管的不会）。
3. **快速路径**：`skip_eligible and health_check_skip_seconds > 0 and 距释放时间 < skip_seconds`。
   - 加锁再次校验 shutdown、identity、池中条目仍是同一个 box（防竞态被换掉）。
   - 从池中 pop，清 skip 集合与 identity，若 `box.is_closed` 则销毁后返回 `None`；否则放入 `_boxes`、写 `_active_box_identity = expected_key`，返回 id。
4. **健康检查路径**：`result = box.execute_command("echo ok", timeout=5)`，要求 `"ok" in result`。
   - 失败（返回不含 ok 或抛异常）：加锁校验当前池中条目仍是这个 box 且 identity 匹配（否则抛碰撞错），pop 掉，调用 `_destroy_warm_entry(reason="health_check_failed")`，返回 `None`（调用方随后会新建）。
   - **注意**：健康检查期间没有持有 `_lock`，所以用“current is box”二次校验处理并发。
5. **晋升路径**：加锁再校验 shutdown/identity/current 仍匹配，pop 出 `_warm_pool`、清 skip 集合和 identity，放入 `_boxes`、写 `_active_box_identity`，返回 id。

设计要点：所有错误路径都尽量“销毁并返回 None 让上层重建”，只有身份冲突显式抛出；健康检查在锁外执行避免阻塞其他会话。

### 2.8 `get` 与 `release`

- `get(sandbox_id)`（528-530）：只加锁查 `_boxes.get(sandbox_id)`，纯内存、不阻塞。
- `release(sandbox_id)`（532-561）：加锁 `_boxes.pop`，清理所有指向该 id 的 `_thread_boxes` 项，取 `active_identity`；若不在 `_boxes` 直接返回（幂等）。若已 shutdown → 记下稍后关闭并清 skip/identity；否则：
  - `_warm_pool[sandbox_id] = (box, time.monotonic())`
  - `_warm_pool_identity[sandbox_id] = released_keys[0] if released_keys else active_identity`
  - `_skip_health_check_warm_ids.add(sandbox_id)`（表示这是本 provider 刚放回的实例）
  - 锁外关闭或打日志。VM 保持运行，等待下次 `_reclaim_warm_pool` 或空闲回收。

### 2.9 终态失败失活 `_invalidate_box`

`provider.py:326-354`，与 `BoxliteBox._exec` 的 `on_terminal_failure` 回调配合：
- 加锁取当前该 id 的活跃实例或预热实例 `current`；如果调用方传了 `expected_box` 且 `current is not expected_box`，说明失败来自已被替换的旧适配器（迟到失败），直接忽略并 debug 日志。
- 否则从 `_boxes`/`_warm_pool` 弹出，清理身份表、skip 集合、`_thread_boxes` 中所有指向该 id 的项；
- 锁外 `box_to_close.close()`，日志 warning。下次 acquire 会重建。

**终态判定**在 `BoxliteBox._is_terminal_box_failure`（`box.py:110-119`）：
- `BrokenPipeError` / `ConnectionError` / `EOFError` 直接算终态；
- 其他只对 `RuntimeError | OSError` 检查消息：先命中 `RETRYABLE_ERROR_MARKERS`（`transport not ready`、`retry later`、`temporarily unavailable`、`resource busy`）则返回 False；再命中 `TERMINAL_ERROR_MARKERS`（`vsock`、`disconnected`、`broken pipe`、`connection reset`、`connection refused`、`no such box`、`box has been stopped`、`engine reported an error`）才返回 True。

### 2.10 启动接管 `_reconcile_orphans` / `_adopt_existing_boxes`

`provider.py:356-406`：
- 启动时调用；`ImportError`（未装 SDK）静默 debug 跳过，其他异常 warning 不阻塞启动。
- 在私有 loop 上运行 `adopt()`：`runtime = Boxlite.from_default()` → `infos = await runtime.list_info()`；
- 对每个 `info.name` 用 `_sandbox_id_from_box_name` 过滤前缀 `deer-flow-boxlite-`；
- 已在本进程 `_boxes`/`_warm_pool` 的跳过；`await runtime.get(name)` 失败或返回 None 跳过（不创建替代实例，创建归正常 acquire 管）；
- 成功则 `_wrap_box(sandbox_id, _AsyncBoxAdapter(box))`，放入 `_warm_pool`（时间戳 now），`_warm_pool_identity[sandbox_id] = None`（身份未知，首次认领时验证），**不加入 skip 集合**，所以复活后首次认领一定会先做健康检查。

### 2.11 `reset` 与 `shutdown`

- `reset()`（694-712）：`reset_sandbox_provider()` 丢弃单例时调用。把 `_boxes` 中所有活跃 box 放进 `_warm_pool`（`setdefault` 不覆盖已有预热项），保留 identity、清 skip 集合，清空 `_boxes`/identity/`_thread_boxes`，关闭 serializer。**不销毁 VM**，继续由该实例的空闲回收和 atexit `shutdown` 管理，避免成孤儿。
- `shutdown()`（724-766）：
  1. 加锁：已调用过则仅在 `_loop_cleanup_pending` 为真时重试关闭 loop（上次 loop 线程 join 超时的情况）；首次则设 `_shutdown_called = True`。
  2. `_stop_idle_checker()`；在 `_acquire_condition` 上 `wait_for(_pending_acquires == 0, timeout=5)`，超时抛 `RuntimeError` 并把 `_shutdown_called` 回滚为 False（失败可重试）。
  3. 加锁收集活跃 + 预热所有 box 并清空所有表、关闭 serializer、清 skip 集合；锁外逐个 `box.close()`（异常 warning 不中断）。
  4. `_close_loop_for_shutdown()`：`self._loop.close()`；若抛 `_BoxliteLoopShutdownTimeout`，置 `_loop_cleanup_pending = True` 并继续向上抛，供下次 `shutdown()` 重试。

---

## 第三部分：`BoxliteBox` 逐段走读（`box.py`）

### 3.1 类声明与桥接辅助

`box.py:55-141`：
- `persistent_shell_sessions = False`（每次 `sh -lc` 全新 shell，无状态残留）；
- `artifact_root = "/mnt/user-data"`；
- `marks_read_failures = True`（`read_file` 失败抛异常，返回的字符串一定是文件内容）。
- `_exec(*argv, env=None, timeout=None)`：加锁检查 `_closed`（已关闭抛 `RuntimeError("sandbox has been closed")`）→ `self._run(box.exec(*argv, env=env, timeout=timeout), timeout=timeout)`；捕获异常时先判断是否终态失败并回调 `on_terminal_failure`，再重新抛出。
- `_sh(script, ...)` = `_exec("sh", "-lc", script, ...)`。
- `close()`：加锁幂等标记 `_closed`，再 `self._run(self._box.stop())`，失败只 warning。`is_closed` 属性加锁读标志。

### 3.2 `execute_command`

`box.py:185-230`：
- `_validate_extra_env(env)` 校验 POSIX 变量名；
- 已关闭直接返回 `"Error: sandbox has been closed"`（不抛异常）；
- 合并环境：`{**self._default_env, **(env or {})} or None`（单次 env 覆盖默认配置环境）；
- 调 `_exec("sh", "-lc", command, env=merged_env, timeout=timeout)`；
- **两层超时**：超时同时传给 SDK（VM 内终止命令）和 `_EventLoopThread.run` 的 `future.result(timeout)`（防止 SDK future 永不返回把调用线程挂死）。桥接层 `TimeoutError` → 返回 `"Error: command timed out\nExit Code: 124"`；SDK 的等待失败被 `SimpleBox.exec` 转成 `ExecResult(exit_code=-1)` 时保留 `-1`。
- 其他异常记日志并返回 `f"Error: {e}"`；
- 输出拼接：`stdout` 与 `stderr` 都有时 `stdout + "\n" + stderr`，否则取非空的；`exit_code not in (0, None)` 时在末尾追加 `Exit Code: <code>`（有输出）或返回 `Command exited with code <code>`（无输出）；全空返回 `"(no output)"`。

### 3.3 `read_file`：base64 优先、cat 回退、严格 UTF-8

`box.py:234-312`：
- `_resolve_path` = `_guard_traversal(path)`：反斜杠转 `/`，任何段为 `..` 抛 `PermissionError`；**不做其他映射**，因为 provider 已在 box 里 `mkdir -p` 出虚拟前缀，路径原样使用。
- 读取内容 `_read_text`：
  1. 优先 `base64 -- <path>`：`SimpleBox.exec` 用 `errors="replace"` 解码 stdout，直接 `cat` 会丢字节；base64 保留原始字节。成功后用 `translate` 一次去掉换行/空白再 `b64decode(validate=True)`，然后严格 `data.decode("utf-8")`（非法字节抛 `UnicodeDecodeError` 交给工具层/写前读检查，而不是变成有损字符串）。
  2. 命令不存在或退出码非 0 → 回退 `cat -- <path>`：exec 抛异常或退出码非 0 → 走 `_read_failure` 分类；stdout 里出现 `U+FFFD` 说明原始字节不是合法 UTF-8 → 抛 `UnicodeDecodeError`。
- `_read_failure(resolved, detail)`（290-305）：
  - 先从诊断文本中删除回显的路径（避免文件名本身含 `permission denied` 之类的词造成误判，有专门测试 `test_read_file_missing_path_containing_permission_denied_is_creatable`）；
  - 含 `permission denied` → `PermissionError(EACCES)`；含 `is a directory` → `IsADirectoryError`；
  - 若 `_path_missing(resolved)`（`sh -lc "test -e <path>"` 退出码为 1）→ `FileNotFoundError`；
  - 否则 `OSError(EIO)`。
- 行范围（242-249）：未指定 start/end 返回全文；否则用共享 `split_file_lines(content)`（只按换行切）切片：`start = max(start_line or 1, 1)`，`end = max(end_line, 0) if end_line is not None else len(lines)`，`"\n".join(...)`。注释强调负数 start 会触发 Python 负索引回绕，所以 clamp 到 1。

### 3.4 写文件：分块 base64

`box.py:314-341`：
- `write_file` → `content.encode("utf-8")`；`update_file` → 原始 bytes；都走 `_write_bytes`，append 由参数决定。
- 先 `mkdir -p` 父目录；空内容用 `: > path` / `: >> path` 创建/截断。
- 非空：整段 base64 编码后按 `_B64_CHUNK = 60000` 字符分块（< Linux `MAX_ARG_STRLEN` 128 KiB，且 60000 是 4 的倍数保证每块是独立合法 base64 单元，拼接解码无损）；第一块用 `>`，后续或 append 用 `>>`，命令形如 `printf %s <chunk> | base64 -d >> <path>`；每块检查退出码非 0 抛 `OSError`。

### 3.5 `download_file`：有界下载与状态标记

`box.py:343-367`：
- `limit = download_limit(max_bytes, _MAX_DOWNLOAD_SIZE)`（默认上限 100 MiB，调用方只能收紧不能放宽；非法 `max_bytes` 抛 `ValueError`）。
- 路径校验：先 `_guard_traversal`，再限制必须位于 `/mnt/user-data` 前缀下（`stripped == allowed or stripped.startswith(allowed + "/")`），否则 `PermissionError`。
- 远程命令：`{ head -c <limit+1> '<path>'; printf '\n__DF_READ_STATUS__:%s\n' "$?"; } | base64`
  - 多读 1 字节作为超限探针；
  - `sh` 没有 `pipefail`，把 `head` 的退出码编码进输出，避免 `base64` 成功掩盖读失败；
  - 解码后用 `rpartition` 拆出标记，要求 `status == b"0\n"`，否则抛 `OSError`；
  - `len(data) > limit` → `OSError(errno.EFBIG)`。

### 3.6 `list_dir` / `glob` / `grep`

- `list_dir`（369-373）：`_resolve_path` → 判断是否用户数据路径 `is_user_data_path` → 调共享 `remote_list_dir_command(resolved, max_depth, user_data=...)` 经 `_sh` 执行 → `parse_remote_list_dir_output(..., pipeline_exit_code=r.exit_code, user_data=...)`。失败必须抛异常而不是返回空。
- `glob`（375-415）：
  - `find -H '<root>' ( -type f [-o -type d] ) -print 2>/dev/null`，`-H` 跟随符号链接根（与 `list_dir` 一致），`hard_limit = max(max_results*4, max_results+50)`；
  - 用 `remote_search_command(search, resolved, limit=hard_limit)` 包一层状态标记，再 `parse_remote_search_output` 解析（根缺失抛 `FileNotFoundError`，find 退出码 1 表示读取不完整抛 `OSError`）；
  - Python 侧逐行（只按 `\n` 切，不 strip 以保留文件名尾随空格）过滤：必须在 root 下、遵守忽略规则 `should_ignore_path_under_root`、`path_matches(pattern, rel_path)`；
  - 多收一条再判断 `len(matches) > max_results`：能区分“刚好等于上限”与“确实超过”，超过返回 `(matches[:max_results], True)`；否则返回 `(matches, output.truncated)`。
- `grep`（417-478）：
  - 非 literal 先用 Python `re.compile` 校验 regex 大致合法（真正执行仍用 POSIX ERE）；
  - flags：`-r -H -n -I`（递归/总打印文件名/行号/跳过二进制），非大小写敏感加 `-i`，literal 用 `-F` 否则 `-E`；不用 `--include`/`-m` 以兼容 busybox；结果过滤和上限在 Python 做；
  - 同样经 `remote_search_command` + `parse_remote_search_output`；
  - 每行按 `split(":", 2)` 解析 `file:line:text`，过滤忽略路径；若调用方给了 `glob`，按相对 root 的路径匹配（单文件 root 时用 basename）；`GrepMatch(path, line_number, truncate_line(line_text))`；同样多收一条判断截断。

---

## 第四部分：测试覆盖地图（`backend/tests/test_boxlite_provider.py`）

这些测试用 `_FakeBox` 假 SDK，**不需要安装 BoxLite 或 KVM/HVF**，可在 CI/Windows 运行：

| 主题 | 代表性用例 |
| --- | --- |
| 懒导入与错误提示 | `test_import_simplebox_missing_raises_actionable`、`test_acquire_without_boxlite_raises_and_shuts_down_cleanly` |
| 路径安全 | `test_guard_traversal`、`test_download_file_guards_reject_before_touching_box` |
| 命令、env、超时、退出码 | `test_execute_command_rejects_invalid_env_key`、`test_execute_command_forwards_timeout_to_sdk_and_loop_runner`、`test_execute_command_bridge_timeout_appends_exit_marker` |
| 读取契约/错误分类 | `test_read_file_raises_on_non_utf8_bytes`、`test_read_file_falls_back_to_cat_when_base64_is_missing`、`test_read_file_maps_permission_denied_to_permission_error` 等 |
| 终态失败/失活 | `test_execute_command_invalidates_box_on_terminal_transport_error`、`test_execute_command_does_not_invalidate_on_retryable_transport_message`、`test_late_terminal_failure_from_replaced_box_keeps_replacement` |
| 确定性 ID/碰撞 | `test_sandbox_id_deterministic`、`test_wider_id_separates_known_legacy_collision`、`test_forced_collision_never_overwrites_active_tenant` |
| 预热池/健康检查 | `test_release_parks_in_warm_pool`、`test_acquire_reclaims_from_warm_pool`、`test_explicit_recent_reclaim_skip_avoids_health_check`、`test_dead_active_box_invalidation_closes_adapter` |
| 启动接管 | `test_startup_reconciliation_adopts_prefixed_existing_boxes`、`test_adopted_warm_pool_box_still_health_checks` |
| 容量与空闲回收 | `test_idle_reaper_destroys_expired_warm_boxes`、`test_replica_enforcement_evicts_oldest_warm`、`test_replica_enforcement_counts_active_and_warm` |
| 并发 | `test_concurrent_same_thread_acquire_creates_one_box`、`test_acquire_different_threads_dont_reclaim_each_other` |
| reset/shutdown | `test_reset_parks_running_resources_for_later_cleanup`、`test_shutdown_rejects_and_closes_box_created_by_inflight_acquire`、`test_shutdown_retries_only_private_loop_cleanup_after_join_timeout` |
| 搜索契约 | `test_list_dir_uses_find_H_to_dereference_start_point`、`test_grep_glob_keeps_its_directory_prefix`、`test_list_dir_classifies_empty_failure` 等 |

运行方式：

```powershell
cd backend
python -m pytest tests/test_boxlite_provider.py -q
```

---

## 第五部分：设计亮点与可借鉴写法

1. **同步接口适配异步 SDK 的标准做法**：一个专属 daemon 线程 + 私有 loop + `run_coroutine_threadsafe`，并对桥接超时做 `future.cancel()`，避免同步调用方超时后协程继续改状态。对比 AIO 用 `asyncio.to_thread` 调同步 SDK，正好相反。
2. **按 scope 串行 + 短临界区**：`AcquireSerializer` 锁住同身份的状态迁移；`_lock` 只保护内存字典；健康检查、创建 VM、关闭 VM 全在锁外。
3. **“代际”防迟到失败**：`_wrap_box` 的闭包把 `wrapped` 传给 `_invalidate_box(expected_box=...)`，老适配器的迟到终态错误不会误杀新重建的实例（`test_late_terminal_failure_from_replaced_box_keeps_replacement`）。
4. **预热池 + 身份双表**：`_active_box_identity` / `_warm_pool_identity` 让哈希碰撞或跨身份认领 fail-closed。
5. **fail-closed 的语义**：`_read_failure` 区分 `PermissionError` / `IsADirectoryError` / `FileNotFoundError` / `OSError` 以配合写前读检查；非法 UTF-8 抛 `UnicodeDecodeError`；搜索失败抛异常而非返回空。
6. **shutdown 可重试**：在途 acquire 等待超时、loop 线程 join 超时都保留状态，下次 `shutdown()` 只重试未完成部分。
7. **可测试性**：所有外部依赖通过懒导入 + 模块级函数 + 注入回调隔离，单测无需真实虚拟化环境。

---

## 第六部分：可运行示例（假 SDK，验证预热池与复用）

不需要安装 BoxLite，也不需要 KVM，直接体验 `BoxliteProvider` 的 `acquire → execute_command → release → 预热池认领 → shutdown`：

```python
# 运行方式（在 backend 目录下）：保存为 boxlite_demo.py 后执行
#   .\.venv\Scripts\python.exe boxlite_demo.py
import sys
import types

import deerflow.community.boxlite.provider as bp


class FakeResult:
    def __init__(self, stdout="", stderr="", exit_code=0):
        self.stdout = stdout
        self.stderr = stderr
        self.exit_code = exit_code


class FakeSimpleBox:
    def __init__(self, name=None, image=None, memory_mib=None, cpus=None):
        self.id = name
        self.started = False
        self.stopped = False

    async def start(self):
        self.started = True

    async def exec(self, *argv, env=None, timeout=None):
        if argv[:2] == ("sh", "-lc") and argv[2] == "echo ok":
            return FakeResult(stdout="ok\n")
        return FakeResult(stdout=f"ran: {argv[-1]}\n")

    async def stop(self):
        self.stopped = True


class FakeRuntime:
    @staticmethod
    def default():
        return FakeRuntime()

    async def list_info(self):
        return []


fake_sdk = types.ModuleType("boxlite")
fake_sdk.SimpleBox = FakeSimpleBox
fake_sdk.ExecResult = FakeResult
fake_sdk.Boxlite = FakeRuntime
sys.modules["boxlite"] = fake_sdk


class FakeConfig:
    sandbox = types.SimpleNamespace(
        image=None, memory_mib=None, cpus=None, environment={},
        replicas=2, idle_timeout=600, health_check_skip_seconds=0.0,
    )


bp.get_app_config = lambda: FakeConfig()

provider = bp.BoxliteProvider()
sid = provider.acquire("t1", user_id="u1")
box = provider.get(sid)
print("id:", sid)
print("exec:", box.execute_command("echo hi").strip())
provider.release(sid)
print("active:", list(provider._boxes), "warm:", list(provider._warm_pool))
sid2 = provider.acquire("t1", user_id="u1")
print("reused:", sid2 == sid)
provider.shutdown()
print("shutdown ok")
```

实测输出（Windows + `backend/.venv`）：

```text
id: 8294997b3cb95133
exec: ran: echo hi
active: [] warm: ['8294997b3cb95133']
reused: True
shutdown ok
```

> 输出里 `8294997b3cb95133` 就是 `derive_sandbox_scope_token(user_id="u1", thread_id="t1")` 的结果：稳定 16 位十六进制。

---

## 自测题

1. 为什么 BoxLite provider 不直接在调用线程里 `asyncio.run(...)` 或使用 SDK 的 greenlet 同步接口？—— 答：`SimpleBox` 句柄绑定事件循环（loop-affine），工具层可能从任意 `asyncio.to_thread` 线程调用；同步门面在已有 async 上下文会拒绝运行且线程绑定。私有 loop + `run_coroutine_threadsafe` 保证所有操作都在同一个 loop 上执行。
2. `health_check_skip_seconds` 默认 `0.0` 意味着什么？—— 答：每次从预热池认领都先执行 `echo ok` 健康检查，可靠性优先；大于 0 时，仅本 provider `release()` 放回且距释放时间小于该值的实例跳过探活；启动接管的实例始终检查。
3. 如果两个不同 `(user_id, thread_id)` 意外映射到同一个 `sandbox_id`，会发生什么？—— 答：`_acquire_scope_locked` / `_reclaim_warm_pool` 比较 `_active_box_identity` / `_warm_pool_identity`，不一致抛 `SandboxIdentityCollisionError`，不会覆盖或共享对方的实例。
4. `release()` 之后 VM 立刻销毁吗？—— 答：不，放入 `_warm_pool` 保持运行；销毁只发生在空闲超时、`replicas` 淘汰（仅淘汰预热实例）、健康检查失败、终态失败失活、shutdown 或 reset 后由回收处理。
5. `download_file` 为什么要在 shell 脚本里拼 `__DF_READ_STATUS__` 标记，而不是看命令退出码？—— 答：POSIX `sh` 默认没有 `pipefail`，`head ... | base64` 的退出码是最后一个命令的，会掩盖 `head`/文件读取失败；标记把真实退出码编进 stdout，解析时校验。
6. `read_file` 优先用 `base64` 而不是 `cat` 的原因？—— 答：`SimpleBox.exec` 解码 stdout 时用 `errors="replace"`，普通 `cat` 会把非 UTF-8 字节有损替换；base64 能保留原始字节并严格解码，非法 UTF-8 则抛 `UnicodeDecodeError`。
7. `reset()` 和 `shutdown()` 的区别？—— 答：`reset()` 把活跃实例挪进预热池但不销毁，留给空闲回收/atexit；`shutdown()` 拒绝新 acquire、等待在途 acquire、关闭并清空全部活跃与预热实例、关闭私有事件循环（失败可重试）。
