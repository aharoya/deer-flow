# 021 - DeerFlow Sandbox 面试题与回答

> 面向 DeerFlow 项目面试的 Sandbox 专项题库：覆盖概念/架构、配置选型、生命周期与并发、安全隔离、可靠性恢复、AIO/BoxLite 实现细节、测试排障与开放题；每题给出「考什么 → 参考回答 → 加分点/追问」，并附 60 秒介绍稿、白板图和源码速查表。

---

## 0. 面试速览

### 0.1 一句话定位

> DeerFlow 的 Sandbox 是一套**可插拔的沙箱抽象层**：`Sandbox` 定义一次会话能做什么（执行命令、读写文件、搜索），`SandboxProvider` 管理实例生命周期（创建、复用、回收、销毁）；默认 `LocalSandboxProvider` 只提供本地文件工具，需要隔离 Bash 时可切换 8 个内置 provider（AIO、E2B、OpenSandbox、BoxLite、boxd、Tenki、VeFaaS 等）或自定义外部包。

### 0.2 白板架构图

```text
Agent 工具调用 (bash / read_file / write_file / glob / grep ...)
        │  先过 sandbox:execute 授权
        ▼
ensure_sandbox_initialized
        │  runtime.state["sandbox"] 命中复活；否则 acquire
        ▼
SandboxLeaseManager（进程内租约，按 (user, thread) 串行）
        │  引用计数归零的最后一个持有者才 release
        ▼
SandboxProvider（配置驱动单例 get_sandbox_provider）
   ├─ 进程内缓存 _sandboxes / _thread_sandboxes
   ├─ 预热池 _warm_pool
   ├─ 跨实例所有权 ownership（memory / redis）
   ├─ 持久化 quarantine / 端口账本
   └─ SandboxBackend
        ├─ LocalContainerBackend → Docker/Apple Container CLI
        └─ RemoteSandboxBackend  → HTTP → Provisioner → K8s Pod
        ▼
Sandbox 实现（AioSandbox / BoxliteBox / E2BSandbox ...）
        ▼
底层 SDK / API（agent_sandbox / boxlite / e2b-code-interpreter ...）
```

### 0.3 核心五件事

1. **抽象解耦**：`Sandbox` + `SandboxProvider` 两个抽象类；配置 `sandbox.use` 选 provider，`catalog.py` 支持短 ID，外部 provider 可用 `pkg.mod:Class` 独立包接入。
2. **生命周期**：确定性 ID = `(user_id, thread_id)` → `derive_sandbox_scope_token`（16 位十六进制）；`acquire` 复用/认领预热池/发现或创建；`release` 放回预热池而非销毁；`shutdown` 幂等可重试。
3. **隔离与安全**：虚拟路径（`/mnt/user-data/...`）、路径穿越拒绝、环境变量脱敏、下载有界、授权闸门、Docker 安全加固、可选受限网络代理。
4. **并发与多实例**：`AcquireSerializer` 按 key 串行；进程内 `SandboxLeaseManager`；跨进程文件锁；跨实例 `ownership` 租约（`take`/`claim`/`renew` 三态）；本地 teardown 预留 + epoch。
5. **可靠性与恢复**：预热池健康检查、quarantine 持久隔离记录、物理代际（generation）校验、`supports_instance_recovery` 实例恢复（目前 AIO 实现）、孤儿对账与恢复宽限期、shutdown 失败可重试。

### 0.4 高频名词速记

| 名词 | 一句话解释 |
| --- | --- |
| 8 个内置 provider | `local`、`aio`、`vefaas`、`opensandbox`、`e2b`、`boxlite`、`boxd`、`tenki` |
| 隔离 Bash | `supports_isolated_bash`；`local` 为 false（fail-closed） |
| 预热（prewarm） | 仅 `aio`、`vefaas` 支持，首个模型调用时并行启动沙箱 |
| 预热池 | `release` 后保持实例运行，`idle_timeout` 过期或 `replicas` 淘汰最老预热实例（不淘汰活跃实例） |
| ownership | 跨 Gateway 实例“谁负责回收”的租约；单实例 memory，多实例必须 redis |
| `take` vs `claim` | acquire 接手用 `take`（拒绝 `del:` 销毁中）；回收用 `claim`（不抢活对端） |
| LAPSED vs LOST | 租约不存在可重建 vs 被对端持有不可抢 |
| recovery grace | 跨进程发现无主后等一个租约 TTL 再认领/销毁，防 Redis 丢状态误杀 |
| quarantine | 绑定 generation 的持久“不确定状态”记录（命令结果未知、会话创建未知、删除失败） |
| 实例恢复 | 工具持 `SandboxInstanceRef`，失败上报证据，下次 acquire 探测 generation 后复用或替换（目前仅 AIO） |
| 受限网络 | 本地 Docker AIO：内部网络 + 出口网络 + 代理 sidecar；`open`/`isolated`/`allowlist`；需 Docker 28+ |

### 0.5 60 秒项目介绍稿

> “DeerFlow 的沙箱分成两层：`Sandbox` 管操作面，`SandboxProvider` 管生命周期。配置里 `sandbox.use` 决定具体实现，默认是本地文件系统 provider，只给文件工具；需要跑 Bash 就切隔离 provider，比如 AIO 容器、BoxLite microVM 或云沙箱。每个线程用 `(user_id, thread_id)` 生成确定性沙箱 ID，工具调用前先过 `sandbox:execute` 授权，再通过进程内租约管理器 acquire；最后一个使用者释放后，provider 把沙箱放回预热池而不是立刻销毁。多 Gateway 实例共享容器时，用 Redis ownership 租约区分‘谁负责回收’，配合 `take`/`claim`、销毁期心跳和恢复宽限期防止互相误杀。可靠性上还有 quarantine 持久记录、generation 代际校验和 AIO 的实例恢复；安全上做了虚拟路径、env 脱敏、下载限流、容器权限收敛以及可选的 RESTRICTED 网络代理。”

### 0.6 回答方法论

- **结构**：先给结论（一句话），再讲机制（2~3 点），再举例子/源码模块，最后补一个权衡或坑。
- **不要**：背源码行号（除非面试官追问）；把 AIO 的复杂机制说成所有 provider 都有；把“租约”概念混用（进程内 lease 与跨实例 ownership 是两回事）。
- **不会时**：说清“我知道它在哪一层、解决什么问题，具体实现细节我回去查”，比硬编强。

---

## 一、基础概念与架构

### Q1：介绍下 DeerFlow 的 Sandbox 是什么？为什么需要它？

**考什么**：能否一句话讲清定位和价值。

**参考回答**：
- 沙箱是给 Agent 执行代码/命令、读写文件的受控运行环境。DeerFlow 里它不只是“起个 Docker”，而是把**能力接口**（`Sandbox`：`execute_command`、`read_file`、`write_file`、`download_file`、`list_dir`、`glob`、`grep`、`update_file`）和**生命周期管理**（`SandboxProvider`：`acquire`/`get`/`release`）分开。
- 需要它的原因：
  1. **隔离**：模型生成的命令不能直接跑在 Gateway/宿主机上；本地 provider 默认禁用 Bash。
  2. **可插拔**：同一个 Agent 工具层可以对接 Docker 容器、KVM microVM、云沙箱，不绑定厂商。
  3. **状态与路径统一**：统一虚拟路径 `/mnt/user-data/{workspace,uploads,outputs}`、`/mnt/skills`，让工具和 Skill 跨 provider 行为一致。
  4. **多用户/多线程隔离**：按 `(user_id, thread_id)` 确定作用域，避免串租户。

**加分点**：提到默认 `local` 是 fail-closed（`supports_isolated_bash=False`），"文件工具能用 ≠ 能执行 Bash"。

### Q2：`Sandbox` 和 `SandboxProvider` 各自的职责是什么？为什么要拆成两个抽象？

**参考回答**：
- `Sandbox`（`deerflow/sandbox/sandbox.py:64`）：**一次沙箱会话的操作面**，必须实现 8 个抽象方法。可选声明包括 `persistent_shell_sessions`、`marks_read_failures`、`artifact_root`、`supports_command_cancellation`、`execute_command_in_scope` / `request_command_cancel` 等。
- `SandboxProvider`（`sandbox_provider.py:22`）：**实例生命周期管理面**，核心只有 3 个抽象方法 `acquire` / `get` / `release`；可选覆盖 `acquire_async`、`get_scoped`、`reset`、`shutdown`、`check_cached_sandbox`、`sync_agent_skills`、`delete_thread_*`、实例恢复 API、网络策略钩子等。
- 拆分的意义：操作面是“同步、无状态/轻状态”的接口，生命周期面管缓存、预热池、并发与清理；工具层只依赖 `Sandbox`，provider 可以独立演进（例如本地容器 vs 云 API）。
- 关键约束：`get()` / `get_scoped()` 必须纯内存、非阻塞，因为异步工具路径会在事件循环上直接调用它们；网络 I/O 只能放在 `acquire`、`release` 或后台线程。

**追问：`acquire` 为什么返回字符串 ID 而不是对象？**
答：ID 更稳定、可持久化和跨进程发现；客户端对象由 `provider.get(id)` 取得，且可能因代际恢复被替换。租约管理器也按 ID/实例引用做绑定，避免直接持有过期 client。

### Q3：一个普通工具调用（如 `bash`）从 Agent 到沙箱执行，完整链路是什么？

**参考回答**：
1. Agent 调用 `bash`/`read_file` 等工具（`sandbox/tools.py`）。
2. `ensure_sandbox_initialized(_async)`：先做 `sandbox:execute` 授权检查（每次复用或新建都检查），再从 `runtime.state["sandbox"]` 读取 `sandbox_id`；命中则 `provider.get_scoped(...)` 或经 `SandboxLeaseManager` 复用；否则 `lease manager.acquire(...)` → `provider.acquire(thread_id, user_id=...)`，拿到客户端后写回 runtime state。
3. 调 `Sandbox.execute_command` / `read_file` 等。
4. Agent/run 结束 → `release_sandbox_execution_lease(_async)` → `SandboxLeaseManager` 引用计数归零 → 最后一个持有者调用 `provider.release(sandbox_id)`。
5. Provider 把实例放回预热池（不立即销毁），之后由 `idle_timeout` 回收、`replicas` 淘汰或 `shutdown` 清理。

**加分点**：提到并发工具调用共享同一客户端由租约管理器计数；取消时通过 `sandbox.request_command_cancel(owner_id)`（AIO 还会跑命令清理脚本）。

### Q4：配置怎么选 Provider？支持哪些 provider？怎么区分能力？

**参考回答**：
- `config.yaml` 的 `sandbox.use` 选 provider，支持完整类路径 `pkg.mod:Class`；Python 侧 `catalog.py` 还支持 8 个短 ID（`local`、`aio`、`vefaas`、`opensandbox`、`e2b`、`boxlite`、`boxd`、`tenki`），但 `make docker-start` 等脚本目前仍要求完整路径。
- 加载：`get_sandbox_provider()` → `resolve_sandbox_factory_path(use)` → `resolve_class(factory_path, SandboxProvider)` → 实例化为进程级单例（构造在锁外，单例引用交换加锁）。
- 能力：`catalog.py` 的 `SandboxCapabilities` 决定 `supports_isolated_bash`、`supports_prewarm`、`lark_cli_runtime_mode`；`local` fail-closed，`aio`/`vefaas` 支持预热，其余隔离默认能力。未注册外部 provider 要在子类显式声明 `supports_isolated_bash = True/False`（未声明会打过渡警告，未来 fail-closed）。
- 修改 `sandbox.use` 需要重启 Gateway。

### Q5：`Sandbox` 的 8 个抽象方法和关键契约是什么？

**参考回答**：`execute_command`、`read_file`、`download_file`、`list_dir`、`write_file`、`glob`、`grep`、`update_file`。几个容易踩的契约：
- `execute_command`：知道退出码时返回 `CommandOutput(text, exit_code)`；`env` 键必须是 POSIX 变量名，经 `_validate_extra_env` 校验。
- `download_file`：必须支持 `max_bytes`，边读边限，超限抛 `OSError(errno.EFBIG)`，调用方只能收紧不能放宽（`download_limit`）。
- `read_file`：读失败返回文本时用 `ReadFailureText` 并设 `marks_read_failures=True`，否则 `str_replace` 无法区分内容与错误。
- `list_dir`/`glob`/`grep`：失败/缺失必须抛异常，不能返回 `[]`（否则模型误以为文件不存在）；返回 `(matches, truncated)`，截断标志要区分“可能不完整”。
- 路径不能越界，不能把 host 路径返回给模型。

### Q6：为什么需要“虚拟路径”？本地 provider 和远程 provider 对路径处理有什么不同？

**参考回答**：
- 模型和 Skill 统一看到 `/mnt/user-data/{workspace,uploads,outputs}`、`/mnt/skills`、`/mnt/acp-workspace`，屏蔽底层差异（本机目录、容器挂载、云沙箱 HOME）。
- 本地 `LocalSandbox` 用 `PathMapping` 把虚拟路径映射到 `{base_dir}/users/{user}/threads/{thread}/user-data/`，并做反解（输出里把 host 路径翻译回虚拟路径，`mask_local_paths_in_output`）。
- 容器/云 provider 通过挂载、bootstrap 目录（如 BoxLite 启动后 `mkdir -p /mnt/user-data/...`）、或 home 重映射（E2B/Tenki）让虚拟路径真实存在；下载/搜索场景还要防止路径穿越和越界访问。
- 错误信息在边界翻译回虚拟路径，模型不应看到宿主机路径。

---

## 二、配置与选型

### Q7：8 个 provider 各自底层用的是什么 SDK/API？怎么选？

**参考回答**：

| Provider | 底层 | 适用场景 |
| --- | --- | --- |
| `local` | 本机文件系统（纯标准库） | 开发、纯文件/知识问答，无 Bash |
| `aio` | `agent_sandbox` SDK + AIO HTTP API；本地 Docker/Apple Container 或 Provisioner K8s Pod | 默认推荐隔离方案，需要 Bash、浏览器等完整能力 |
| `vefaas` | 自研 httpx + BytePlus OpenAPI v4 签名；数据面复用 `AioSandbox` | BytePlus 云上无服务器沙箱 |
| `e2b` | `e2b-code-interpreter` + `e2b` SDK | 云端托管 microVM |
| `opensandbox` | `opensandbox` 同步 SDK | OpenSandbox 服务端，支持 K8s PVC 工作区 |
| `boxlite` | `boxlite` SDK | 本地 KVM/HVF microVM，强隔离低开销 |
| `boxd` | `boxd` SDK | boxd 云 Ubuntu microVM |
| `tenki` | `tenki_sandbox` 模块 | Tenki 云 microVM |

选型要点：本地开发 + Bash → AIO；多实例生产 → AIO+Provisioner 或 OpenSandbox/E2B/veFaaS（必须配 `ownership.type: redis`）；无 Docker 的本地强隔离 → BoxLite（Linux/macOS）；云端免运维 → E2B/veFaaS/boxd/Tenki。

**追问：为什么 AIO 是默认推荐隔离方案？**
答：镜像内置能力最全（shell、文件、浏览器、代码执行），本地 Docker 与 K8s Provisioner 双后端，生态成熟；其他 provider 各有平台/成本/隔离取舍。

### Q8：`aio` 本地模式和 Provisioner 模式怎么选？配置区别是什么？

**参考回答**：
- `sandbox.use: deerflow.community.aio_sandbox:AioSandboxProvider`；`provisioner_url` 为空 → `LocalContainerBackend`（Docker/Apple Container，本地 DooD 挂 docker socket）；非空 → `RemoteSandboxBackend`（HTTP 调 Provisioner，由它在 K8s 创建 Pod + Service）。
- Provisioner 模式需要 `PROVISIONER_API_KEY`（两侧一致），Pod 镜像取 Provisioner 的 `SANDBOX_IMAGE`，不是 `sandbox.image`。
- 受限网络模式只支持本地 Docker 后端（Docker 28+），不支持 Apple Container 和 provisioner。
- 本地模式 `uses_thread_data_mounts` 自动探测为 True（bind mount 共享）；远程模式默认 False（需显式同步），确认共享存储后才可设 `thread_data_mounts: true`。

### Q9：多 Gateway 实例部署，sandbox 配置最容易踩什么坑？

**参考回答**：
- 共享同一容器/VM 后端时**必须配置 `sandbox.ownership.type: redis`**（或 stream bridge 用 Redis 会自动推断）。否则每个实例只看到自己的内存租约，会把对端正在用的确定性容器当孤儿接管并空闲销毁（issue #4206），表现为工具调用 502 / connection refused。
- 还要保证多实例共享 `DEER_FLOW_HOME`（quarantine 与线程 lock 文件），以及 Redis 带 HA/重启策略；ownership 是 fail-closed 的：发布不了所有权就不下发沙箱。

### Q10：`replicas` 和 `idle_timeout` 的语义是什么？活跃实例会被淘汰吗？

**参考回答**：
- 预热池默认 `replicas=3`、`idle_timeout=600`（E2B 默认 idle 1800），空闲检查线程每 60 秒运行。
- 容量是**软上限**：活跃 + 预热达到 replicas 时，创建新实例前只淘汰最老的**预热**实例；活跃实例正在被 Agent 使用，不淘汰；如果全部活跃会超过软上限并打警告。
- `idle_timeout: 0` 关闭空闲回收（AIO 仍会启动租约续期线程，因为 liveness 与 reaping 解耦）。
- 超过 idle 的活跃实例（AIO 按 `_last_activity`）会被回收；销毁前会在同一临界区复验是否仍空闲/仍在池中，避免刚被复用就被停掉。

### Q11：`prewarm` 是干什么的？默认开吗？

**参考回答**：
- 仅 `aio`/`vefaas` 支持，默认 `false`，`prewarm_max_concurrent` 默认 1。
- 当用户输入包含强沙箱使用信号（代码块、显式 shell 命令）时，在首个模型调用期间并行启动沙箱，降低首个工具调用等待；授权先检查，工具使用时再检查一次；误判产生的未使用沙箱走正常预热池/空闲清理。
- 仅适用于带无条件外层执行租约清理的异步运行（Gateway/embedded worker、native subagent）；直接 `create_deerflow_agent(...).ainvoke()` 仍走普通懒加载。

### Q12：修改配置后需要重启吗？`$VAR` 怎么解析？

**参考回答**：
- Provider 是进程级单例，`sandbox.use`、ownership 拓扑、`auto_restart` 等启动时读取，修改后需重启 Gateway。
- `environment` 等值中 `$VAR` 由 `AppConfig` 加载时从宿主机环境解析（缺失会报错）；provider 不再二次展开，避免密钥本身以 `$` 开头被误解析。

---

## 三、生命周期与并发

### Q13：描述下 `acquire` 的查找顺序（以 AIO 为例）

**参考回答**：
1. 检查 `_admission_closed`（shutdown 后拒绝）；
2. 按 `(user_id, thread_id)` 用 `AcquireSerializer` 串行；
3. Layer 1 进程内缓存：`_reuse_in_process_sandbox`（命中活跃实例，做可用性/策略/恢复检查，发布 ownership）；
4. Layer 1.5 预热池：`_reclaim_warm_pool_sandbox`（健康检查、策略检查、发布 ownership，warm→active）；
5. Layer 2 跨进程锁下 `discover` 或 `create`：线程目录下 `<sandbox_id>.lock` flock；持锁后复查缓存、恢复 Docker teardown、`backend.discover` 发现已有容器；没有则 `backend.create` → 等待就绪（AIO 60 秒）→ 发布 ownership 并登记；失败回滚清理。
- 无 `thread_id` 时用随机 UUID，不进线程表。

**追问：BoxLite 的 acquire 有什么不同？**
答：没有 backend 抽象和跨进程 flock/ownership；直接查线程表 → 尝试认领预热池（健康检查/跳过窗口）→ 创建 `SimpleBox` 并 `mkdir` 虚拟目录；按 `(user, thread)` 用 `AcquireSerializer` 串行；创建前按 replicas 淘汰最老预热。

### Q14：确定性 ID 有什么意义？为什么是 `(user_id, thread_id)`？

**参考回答**：
- 同一个用户线程跨多轮、跨进程、跨 Gateway 都应映射到同一个物理沙箱（便于复用、发现、接管、恢复），无需额外的共享映射表；`derive_sandbox_scope_token` 取 `sha256("{user_id}:{thread_id}")[:16]`。
- 包含 `user_id` 防止不同用户同 `thread_id` 串用/误回收；AIO 还细分了带 skills 根域分隔的 policy-scoped ID 和 custom-root ID，避免改技能挂载根后复用旧容器。
- 警告：token 算法（分隔符/编码/长度）不能改，否则已有容器全部失联，是 breaking migration。

### Q15：`release` 之后沙箱会立刻销毁吗？预热池怎么维护？

**参考回答**：
- 不会。`release` 通常把实例从活跃表移到预热池，容器/VM 保持运行，下次同身份 acquire 直接认领，避免冷启动。
- 销毁发生在：`idle_timeout` 过期、`replicas` 淘汰最老预热、健康检查失败、终态失败失活、quarantine 回收、`shutdown`、`reset` 后的回收。
- AIO 的销毁还多了跨实例 `claim(for_destroy=True)` + `del:` 心跳 + generation 校验 + quarantine；BoxLite 相对简单，只是 close 适配器。

### Q16：进程内租约（`SandboxLeaseManager`）解决什么问题？和 ownership 有什么区别？

**参考回答**：
- `SandboxLeaseManager` 在**同一 Gateway 进程内**统计一个沙箱被多少个并发调用方使用（lead、subagent、上传同步、多个工具调用），引用计数归零才调用 `provider.release()`；同时做按 `(user, thread)` 的 acquire/release 串行化、取消/释放的 drain 以及 `reserve_idle_teardown` 预留。
- `ownership` 是**跨 Gateway 实例**的租约，回答“哪个实例有权回收这个共享容器”，不是“谁能使用”。两者解决的是不同维度的问题，不能互相替代。
- 还有取消逻辑：取消执行时通过 `sandbox.request_command_cancel(owner_id)` 只停属于该执行的进程/作用域。

### Q17：多个并发调用同时 acquire 同一个 `(user, thread)` 会不会建两个沙箱？怎么保证？

**参考回答**：
- 进程内用 `AcquireSerializer` 按 key（AIO/E2B 是 `(user, thread)`，BoxLite/Tenki/OpenSandbox 是 sandbox_id）串行；async 路径用 `hold_async` 把阻塞加锁放到专用有界线程池，取消时 worker 会接手释放。
- 跨进程用线程目录下的 `<sandbox_id>.lock` 文件锁（flock/msvcrt），AIO 在持锁后再次 `_recheck_cached_sandbox` 并 `discover`，后到进程会采用先到进程创建的容器而不是撞名失败。
- 结果：同身份并发只创建一个物理实例；重复创建也会通过确定性命名冲突 → discover 回退处理。

### Q18：异步路径如何避免阻塞事件循环？

**参考回答**：
- Provider 接口是同步的（因为 Docker CLI/K8s 操作是阻塞的）；`acquire_async` 等异步钩子默认用 `asyncio.to_thread`。
- AIO：几乎所有阻塞步骤包在 `run_sync_lifecycle_operation`（`asyncio.to_thread` + shield，取消时会 drain 完成，不让清理被取消打断）；`_acquire_worker_executor` 独立于 serializer 线程池，避免热点 key 的等待者占满 worker 导致持有者无法提交任务。
- `get()`/`get_scoped()` 明确只读内存；准备就绪的异步探测用 `httpx.AsyncClient`，构造客户端因同步加载 TLS 信任库也放线程里，并在取消时关闭返回的 client。
- BoxLite 正好相反：SDK 是 async-native，provider 自建一个私有 asyncio loop 线程，同步接口通过 `run_coroutine_threadsafe(...).result(timeout)` 桥接，超时会 cancel 未完成 coroutine。

**追问：`run_sync_lifecycle_operation` 和 `asyncio.to_thread` 的区别？**
答：前者用 `asyncio.shield` 持有任务，调用方被取消时不会直接丢失工作线程，而是等待它结束（必要时把取消再抛出），保证租约/清理不被放弃；简单 to_thread 被取消后线程还在后台跑。

### Q19：锁的粒度是怎么设计的？为什么不在持锁时做网络 I/O？

**参考回答**：
- 三层：`AcquireSerializer` 按 scope 串行生命周期迁移；provider `self._lock` 只保护内存字典（状态表、候选快照）；跨进程靠 ownership / flock。
- 所有网络/容器 I/O（创建、探活、destroy、store 往返）都在锁外执行；用“快照 → 锁外 I/O → 再加锁校验快照仍有效（身份/对象身份/代际/epoch）”模式处理并发变更，例如 AIO 的 `_remove_tracked_sandbox(expected_info=...)`、BoxLite 的 `current is box` 校验、`_reclaim_warm_pool` 的二次校验。
- 持锁做 I/O 会卡住同进程所有其他会话，且锁表容易死锁（AIO 的 `still_reapable` 谓词要求只读内存，就是为这个约束）。

### Q20：AIO 的 `take`/`claim` 和 `renew` 三态是怎么回事？为什么要把它们分开？

**参考回答**：
- 租约两种状态：`own:`（我负责回收）和 `del:`（我正在销毁）。
- `take(id)` 用于 acquire 接手：允许从活对端手里夺走普通 `own:` 租约（同一线程的下一轮可能路由到另一实例），但遇到 `del:` 返回 False（不能接管正在销毁的容器）。
- `claim(id, for_destroy=False)` 用于回收/销毁/接管孤儿：只能拿到无主或自己的租约，绝不允许抢走活对端的；`for_destroy=True` 写入 `del:` 标记并阻止并发 `take`；非销毁 claim 遇到自己的 `del:` 也拒绝。
- `renew` 返回 `RENEWED` / `LAPSED`（租约不存在，可安全重建，防 Redis 重启清 key 导致全集群误驱逐）/ `LOST`（对端持有或正在销毁，不可抢回，本实例只清本地跟踪与客户端，绝不停容器）。
- 销毁期还可能超过 TTL，所以有 `_held_teardown_lease` 心跳线程不断 `claim(for_destroy=True)` 续期，退出时由心跳线程最后 release，避免迟到刷新写回标记。

### Q21：AIO 的“本地 teardown 预留”和 acquire epoch 是干什么的？

**参考回答**：
- 所有权 store 的 `claim` 对自己进程的租约也会成功，**不排自己进程的 reaper 线程**（idle checker、eviction、renewal）。reaper 在锁外做决定后，可能被同进程的 acquire 使决定过期。
- `_local_teardown`（`_reserve_local_teardown(id, still_reapable)`）：在 `self._lock` 同一临界区检查 `still_reapable` 并登记 id，所有 promote 路径（复用/认领/注册/孤儿接管）都检查它；`still_reapable` 谓词必须只读内存（持非重入锁）。
- `_acquire_epoch` + `_acquire_inflight`：在 `_publish_ownership` 中先记 in-flight，再 `take`，成功后递增 epoch；`_forget_lost_sandbox` 做“丢失租约”决策时发现 in-flight 或 epoch 已变化就不丢弃，封住“对端/自身刚接手，旧决定却把客户端关掉”的窗口。

### Q22：多实例下为什么还需要恢复宽限期（recovery grace）？

**参考回答**：
- 原因是跨进程 store（Redis）可能在所有 owner 存活时整体丢状态（未持久化重启、maxmemory 驱逐）。此时所有租约都看起来“无主”，如果发现即接管/销毁，会重演 #4206。
- `_grace_decision`：发现无主后先 `_confirmed_unowned` 读 store，确认 owner 为 None 才开始计时；计时绑定 `generation`（同一逻辑 ID 换了新容器要重新计时）；持续满一个租约 TTL（`renewal_interval_seconds * ttl_multiplier`）才允许 adopt/destroy。活 owner 会在一个 renewal 间隔内重新发布租约从而清掉计时。`_grace_epoch` / `_grace_inflight` 防止并发决策和 reset 后的过期决策。
- 单实例 memory store 不需要 grace（`supports_cross_process=False`），保持即时清理。

---

## 四、安全与隔离

### Q23：为什么 `local` provider 不能执行 Bash？如果用户配置里写了 `allow_host_bash: true` 会怎样？

**参考回答**：
- 本地 provider 直接操作 Gateway 宿主机文件/进程，执行模型生成的 shell 命令等于把宿主控制权交给模型；所以 `LocalSandboxProvider` 声明 `supports_isolated_bash=False`，catalog 对 `local` 命名空间 fail-closed，`bash` 工具被禁用。
- `allow_host_bash` 已废弃，仅为兼容保留：local provider 加载时忽略并打迁移警告；要执行 Bash 必须切换到隔离 provider（如 AIO）。
- 未注册外部 provider 若未声明 `supports_isolated_bash` 会打一次过渡警告并按隔离默认放行，未来版本会 fail-closed；所以自定义 provider 应显式声明布尔值。

### Q24：Bash 执行前的授权/能力检查是怎么做的？

**参考回答**：
- 工具层 `ensure_sandbox_initialized` 每次复用或新建沙箱前都做 `sandbox:execute` 授权检查（权限变化下一轮调用即生效，不依赖沙箱 ID 的生命周期）。
- provider 能力层由 `resolve_sandbox_capabilities` 根据 `sandbox.use` 判断是否支持隔离 Bash，决定 `bash` 工具是否装配/允许；`local` namespace fail-closed。
- 网络审批场景还要求“必须有人类交互”：定时任务、webhook、自主运行、subagent 等无交互应答者自动拒绝，不展示没人能回答的审批卡。

### Q25：沙箱里的环境变量安全是怎么处理的？

**参考回答**：
- 子进程/容器启动环境走 `build_sandbox_env()`（`env_policy.py`）：剥离从 Gateway 继承的凭据变量，再注入 `sandbox.environment` 与每请求 secrets（显式配置视为 operator 授权）。
- `execute_command` 的每次调用 `env` 用 `_validate_extra_env` 校验键名符合 POSIX 变量名规则，防止未来某实现拼接 shell 时被注入；AIO 有 env 时走结构化 `bash.exec` 的 `env` 字段，不拼进命令字符串。
- 敏感值不写日志；返回给模型前对注入 env 做掩码；AIO 对 Provisioner 错误文本做多编码脱敏（防止 API key 泄漏到日志/工具结果）。

### Q26：路径安全有哪些措施？

**参考回答**：
- 统一虚拟路径前缀（`/mnt/user-data`、`/mnt/skills`、`/mnt/acp-workspace`、配置 mounts）；工具层校验用户数据路径并防路径穿越（`_reject_path_traversal`、`validate_local_tool_path`）。
- Provider 实现侧再防一层：BoxLite 的 `_guard_traversal` 拒绝 `..`，`download_file` 只允许 `/mnt/user-data` 下；AIO `download_file` 同样检查 `..` 和前缀；E2B/Tenki 有 home 重映射与权限调整。
- 报错信息把 host 路径翻译回虚拟路径；本地输出还会 `mask_local_paths_in_output` 掩蔽宿主机路径。
- 符号链接风险：E2B 恢复时拒绝 symlink 资源根/祖先，跳过嵌套 symlink 和特殊文件。

### Q27：本地 AIO 容器的安全加固做了哪些？为什么默认 `seccomp=unconfined`？

**参考回答**：
- Docker 启动参数（`local_backend.py:_start_container`）：`--cap-drop=ALL`，仅保留 AIO 镜像启动/运行需要的 `CHOWN/FOWNER/SETUID/SETGID/DAC_OVERRIDE`（可用 `DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS=0` 全去掉）；`--security-opt no-new-privileges`；默认内存/CPU/PID 限制（可环境变量调整）；可选 `--user`；网络模式拒绝 `host`/`none`/`container:` 避免绕过端口绑定与隔离。
- `seccomp=unconfined` 是因为默认 AIO 镜像里的 Chromium 在 Docker 默认 seccomp 下起不来，而且 CI 回归要求官方镜像行为；提供两个收紧开关：`DEER_FLOW_SANDBOX_SECCOMP_PROFILE=/path/profile.json` 或 `DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED=0`（显式 `seccomp=builtin`，不继承 daemon 宽松默认）。
- 另外还有受限网络模式（见下题），以及 `DEER_FLOW_SANDBOX_NETWORK` 可指向专用出口控制网络。

### Q28：受限网络模式（`sandbox.network`）怎么实现的？有什么限制？

**参考回答**：
- 仅本地 Docker AIO 支持，`mode: open | isolated | allowlist`，`approval: deny | prompt`，`temporary_grant_ttl: 30–3600`。
- 实现：每个沙箱建一个 internal 网络（gateway-mode isolated）+ 一个非 internal 的出口网络（`enable_icc=false`）+ 受信任代理 sidecar 容器；沙箱容器不 publish 端口，只接内部网络，所有出站 `HTTP_PROXY/HTTPS_PROXY` 指向代理。代理源码 `network_proxy.py` 被复制进只读 rootfs、16 MiB /tmp tmpfs 的 sidecar，支持 HTTP 绝对 URI 和 HTTPS CONNECT，策略数据库 SQLite，拒绝事件和审批事件有界存储。
- 限制：需要 Docker Engine 28+；不支持 Apple Container 和 provisioner；代理只处理 HTTP/HTTPS；被拒绝的公网域名可在 allowlist+prompt 模式下经人类审批临时/沙箱生命周期放行（审批不重放工具调用，无交互运行自动拒绝）。
- 策略签名（allowed domains、代理镜像和源码 hash 等）写进 label，策略变化后旧容器发现为 incompatible，走所有权围栏替换。

### Q29：什么是 DooD 风险？DeerFlow 怎么暴露这个风险的？

**参考回答**：
- DooD（Docker outside of Docker）：Docker Compose 下把宿主机 `/var/run/docker.sock` 挂进 Gateway，让 Gateway 里的 `docker` CLI 操作宿主机 Docker。拥有 socket 等于拥有宿主机 root 级权限。
- 本地 AIO 模式需要启动容器，所以默认走 DooD；Provisioner 模式不需要（不在 Gateway 挂 socket），文档明确提示安全风险并建议生产用 Provisioner 或受限网络/独立节点。
- `local provider` 永远不会启用 Docker socket overlay。

### Q30：沙箱下载/读取文件怎么防止 OOM 或超时？

**参考回答**：
- `download_limit(max_bytes, provider_limit)` 取较小值（默认 100 MiB，图片读取 20 MiB），调用方只能收紧；`read_download_stream` 边读边累加，超过第一块超限 chunk 立即抛 `OSError(EFBIG)` 并关闭流，不读完再判断。
- `read_file` 超限抛异常（不是返回错误文本），保证写前读门禁能阻止覆盖；AIO `read_file` 也受 100 MiB 限制并读取过程中截断。
- 文件读取只打开普通文件，FIFO 会永久阻塞；`list_dir`/`find` 有独立 60 秒超时；命令/请求超时分层传递（SDK、请求、客户端侧）。

### Q31：技能（Skill）隔离和沙箱是什么关系？

**参考回答**：
- 每个用户/线程的技能按 `skills` 投影挂载到沙箱 `/mnt/skills`（或配置的 `skills.container_path`）；受限子 agent 需要独立技能视图时，provider 声明 `supports_agent_skill_isolation` 并在首次使用时挂载/同步独立视图，避免绕过技能访问策略。
- AIO 支持延迟挂载/技能视图固定（`supports_lazy_agent_skill_isolation`、`supports_skill_view_pinning`），上传型 provider 通过 `sync_agent_skills` 同步投影，删除线程时清理远端副本（`delete_thread_upload` / `delete_thread_storage`）。
- AIO 对 policy-scoped 技能视图使用带域分隔的独立 sandbox ID，配置级 mounts 也不能覆盖该子树（`config_mount_exclusion_root`）。

---

## 五、可靠性与恢复

### Q32：命令执行结果“未知”时怎么办？为什么不能自动重试？

**参考回答**：
- 命令可能已经写完文件或触发了外部副作用，断线/超时只知道“请求可能已发出”，重试会产生重复副作用。
- AIO 用 `_UnknownCommandOutcome` 表示提交后状态丢失，绝不重试，返回带解释的错误文本；同时把客户端标记为 `_command_cleanup_failed` 或 `requires_container_recycle`，release 时回收容器而不是放回预热池。
- 会话创建也有同样问题：明确失败（ConnectError/4xx）直接抛；结果未知则写 `ambiguous` 墓碑并尽力清理，但清理成功不清墓碑（原创建可能稍后提交），该容器必须回收。
- 更原则上：只有确定性结果才能复用；不确定状态用 quarantine 持久记录，靠 generation 绑定隔离。

### Q33：quarantine（隔离区）是什么？存在哪里？解决什么问题？

**参考回答**：
- 持久化在 Gateway 共享 home（不在沙箱可见挂载）的记录，绑定物理运行代际（Docker 容器 ID / Pod UID / Apple launch label），不随 ownership 租约过期而消失。
- 解决“租约会过期/丢失，但命令、会话创建、删除的不确定性不会”的问题：
  - `pending_recovery` 相关的失败状态；
  - `requires_replacement` 隔离标记，阻止复用到坏/不兼容实例；
  - Docker teardown 意图日志（`DockerTeardownTarget`：容器/代理/网络 ID 的不可变快照），失败后重试只按原始 ID 清理，不会误删同名新代际；
  - 只有确认 `is_absent`（运行态确实消失）后才 retire 记录。
- 写入用原子替换 + 文件锁 + 目录 fsync，避免记录本身被半写破坏。

### Q34：什么是物理代际（generation）？为什么逻辑 ID 不够？

**参考回答**：
- 逻辑 `sandbox_id` 是 `(user, thread)` 的哈希，容器可能被销毁后在同一 ID 下重建（例如崩溃恢复、策略替换）。只按名字/ID 清理或探活会误伤新实例。
- `SandboxInfo.generation` = Docker 容器 ID / Pod UID / Apple launch generation；所有探测/清理都先 `compare_generation`，不匹配返回 `replaced`/`unknown`，不执行停止操作。
- Docker 销毁走 `DockerTeardownTarget` 记 immutable ID；Provisioner 删除 Service 时只删绑定该 Pod UID 的 Service；AIO 恢复宽限期的计时也绑定 generation。

### Q35：AIO 的实例恢复（instance recovery）是怎么工作的？

**参考回答**：
- 能力开关 `supports_instance_recovery = True`（目前只有 AIO 实现，其他 provider 默认抛 `NotImplementedError`，框架按标志选旧路径）。
- 流程：
  1. 工具调用期使用 `SandboxInstanceRef(sandbox_id, client)`，客户端 `_on_failure` 在连接错误/网关错误时 `report_failure(ref, SUSPECT)`（只记录，不做 I/O，因为可能在事件循环上）。
  2. 下次 acquire 或 `check_cached_sandbox`：`_check_reusable_instance` 检查 `pending_recovery`；按 `auto_restart` 决定是否主动 `backend.is_alive`；有怀疑时 `_claim_ownership` 后 `backend.probe_instance` 检查代际/状态/网络策略/HTTP `/v1/sandbox`。
  3. `ready` 且非 `GONE` → 复用；`gone/replaced/stopped/incompatible` → `_drop_unhealthy_sandbox` / `_retire_failed_runtime`：在双围栏下 `try_seal_for_recovery()` 封存客户端（无在途操作）、写 quarantine、按代际完成清理、确认 absent 后移除跟踪。
  4. 若工具执行中还持有旧客户端，恢复由 `SandboxRecoveryDrainRequired` 让租约管理层等待持有者排空后再替换，不强行在运行中停止。
- `auto_restart=false` 时跳过主动探活，但已报告的失败仍会走恢复流程。

### Q36：Gateway 进程崩溃/重启后，残留的沙箱怎么办？

**参考回答**：
- 启动时 `_reconcile_orphans`（AIO）/`_reconcile_orphans`（BoxLite）：
  - 枚举运行中的容器/Pod（`list_running`），失败必须 raise（不能当空列表）；
  - 对 AIO：先过 `_grace_decision` + `_confirmed_unowned` + `_claim_ownership` + 本地 teardown 检查，才把真孤儿放入预热池；`requires_replacement`/quarantine 命中的走替换路径；有未完成 Docker teardown 的恢复清理；
  - 空闲检查线程也会周期性调用 `_reconcile_orphans`，清理对端崩溃后租约过期的容器；
  - BoxLite 只按前缀 `deer-flow-boxlite-` 接管已有箱，放入预热池且不跳过健康检查，不创建替代实例。
- 残留实例随后由 `idle_timeout` 回收或下次同身份 acquire 认领。

### Q37：`shutdown()` 为什么设计成可重试？怎么做的？

**参考回答**：
- 清理可能部分失败（容器停不掉、网络/代理没删净、loop 线程没退出），如果把失败状态丢掉就永远泄漏资源；所以失败的 provider 仍保留在注册表/保留失败记录，下次 `shutdown()` 继续处理。
- AIO：先关闭 admission（`_admission_closed=True` 不可重开），停 idle checker 和 lease renewal（join 失败 fail-closed 可重试）；Docker 后端第一次快照 `_docker_shutdown_targets`（sid, container_id），重试只针对快照不重新按名字发现；失败收集后抛错；`_cleanup_retry_ids` 保留失败记录。
- BoxLite：`_shutdown_called` + `_loop_cleanup_pending`；停止线程/等在途 acquire 失败时回滚 `_shutdown_called`；loop 线程 join 超时置 pending，下次只重试关闭 loop。
- Gateway lifespan 里用 `hold_sandbox_shutdown_ownership()` 声明由宿主负责关闭，provider 就不自己装 SIGTERM/SIGINT 处理器，避免在事件循环线程上先于 run drain 销毁沙箱。

### Q38：如果看到工具调用返回 502 / connection refused，怎么排查？

**参考回答**：
- 常见原因：
  1. 多 Gateway 实例没配 `ownership.type: redis`，对端把本实例正在用的容器当孤儿回收（#4206）→ 检查配置与日志里的 ownership 警告、`Lost sandbox ownership lease`；
  2. 容器/Pod 崩溃或处于 `pending_recovery`、被 quarantine；
  3. 预热池健康检查失败后重建，旧客户端仍在用；
  4. 端口冲突/代理 sidecar 异常/受限网络策略不匹配。
- 排查步骤：看 Gateway 日志的 sandbox 生命周期日志（acquire/release/destroy/retire/orphan 对账、ownership renew）；`docker ps` / `kubectl get pod` 看容器状态与代际；检查 `sandbox.ownership`、`DEER_FLOW_HOME` 共享、Redis 可用性；检查 quarantine 目录与 `requires_replacement`；必要时重启 Gateway 触发孤儿对账/重建。
- 根因是 fail-closed 设计：所有权不可确认时不下发沙箱，宁可报错也不让对端误杀。

### Q39：`reset` 和 `shutdown` 的区别？

**参考回答**：
- `reset_sandbox_provider()` 清单例缓存并调用 `provider.reset()`：AIO 丢弃 lease manager、关闭 serializer/executor，但**不销毁容器**（释放进程内状态以便配置变化生效，避免孤儿）；BoxLite 把活跃箱挪进预热池留给空闲回收/atexit。
- `shutdown_sandbox_provider()` 是真正的终止清理：拒绝新 acquire、等在途操作/acquire 结束、销毁所有活跃 + 预热实例、关闭后台线程/连接池/ownership store 与私有 loop，失败可重试。

---

## 六、AIO 实现细节

### Q40：AIO 的本地后端和远程后端分别怎么创建/销毁沙箱？

**参考回答**：
- 本地 `LocalContainerBackend`：用 `subprocess` 调 `docker`/`container` CLI（非 Docker SDK）。`create` 分配空闲端口（最多重试 10 次端口），`docker run -d --rm` 带安全参数/mounts/env/labels，端口账本记录预留，name 冲突时 `discover` 回退；销毁按不可变 `container_id` 停容器/删代理/删网络并释放端口；受限网络模式额外建内部网络、出口网络、代理容器。
- 远程 `RemoteSandboxBackend`：纯 `requests` 客户端调 Provisioner HTTP API：`POST /api/sandboxes` 创建 Pod+Service（校验响应里的 URL/容量/lark 模式），`DELETE /api/sandboxes/{id}`，`GET /api/sandboxes/{id}/presence` 查 Pod 存在性，`GET /api/sandboxes` 枚举，`delete .../recovery?pod_uid=` 做代际围栏删除。
- 两者都实现 `SandboxBackend` 的 `create/destroy/is_alive/discover/list_running`，可选 `probe_instance`/`inspect_runtime`/`is_absent`/`destroy_generation`/`complete_absent_teardown`。

### Q41：AIO 为什么分持久 shell 和 bash 两种执行路径？

**参考回答**：
- `/v1/shell` 是持久 PTY，跨命令保留 cwd/env/函数，但**不支持每命令 env**，且并发调用会污染隐式 shell（返回 `ErrorObservation`）；所以无 env 的命令走持久 shell（用 `command_lock` 串行在默认会话上），有 env 的命令走 `/v1/bash/exec`。
- `/v1/bash` 是独立子进程会话，支持结构化 `env`，每次命令新建显式会话、命令前加 `exec < /dev/null`（非交互），结束后尽力关会话；这样请求级密钥只属于本次命令，不驻留，也不占用服务端会话容量。
- 子代理等带执行作用域的调用用独立 scoped shell session，命令前 export owner 标记，取消时按标记清理进程，避免多个子代理互相干扰 shell 状态。
- 镜像版本限制：`/v1/bash/*` 路由从 1.9.3+ 才有，旧镜像（冻结的 latest）返回 404，代码 fail-fast 给出升级提示。

### Q42：AIO 的会话容量为什么会成为配置问题？

**参考回答**：
- AIO 镜像默认 `MAX_SHELL_SESSIONS=10`，而子代理并发（`subagent_runtime.max_running`）加上 lead 可能超过它；DeerFlow 在 `_load_config` 中计算 `required_shell_sessions = max_running + 1`，超过 10 时自动注入 `MAX_SHELL_SESSIONS`；显式配置必须 ≥ required，否则报错。
- Bash 侧有独立会话池 `AIO_BASH_MAX_SESSIONS`（默认 50），代码把该值显式写进 environment，保证客户端 `BoundedSemaphore` 服务端一致。
- 复用的旧容器如果实际会话容量小于当前要求，会被标记 `requires_replacement`（`_has_compatible_shell_capacity`），不会用大准入预算去接小容量容器。

### Q43：AIO 的 `read_file` 为什么不用 `/v1/file/read`？

**参考回答**：
- `/v1/file/read` 会把所有行尾统一成 `\n`，且行范围按裸 `\r`、换页符、Unicode 分隔符切行；这会让 `str_replace` 把 CRLF 写回成 LF，行号也与本地不一致。
- 所以 `read_file` 走 `file.with_raw_response.download_file` 下载通道（原始字节，100 MiB 上限），用 `slice_file_lines` 按 `\n` 切行；非 UTF-8 返回 `ReadFailureText`；超限抛 `OSError(EFBIG)`（否则写前读门禁会 fail-open）。

### Q44：AIO 的 `glob` 遇到 `/v1/file/glob` 404 或 `include_dirs` 时怎么办？为什么？

**参考回答**：
- `/v1/file/list` 没有 pattern 且会在忽略规则前静默截断到 10000 条，大目录树（node_modules）会把匹配挤掉后返回空且不报告截断；`/v1/file/glob` 不支持目录/旧镜像可能 404。
- 因此 `include_dirs=True` 或 glob 接口 404 时，回退到沙箱内 `find`（`_glob_via_find`，用 `remote_list_dir_command` + `parse_remote_find_output`），`find` 在遍历时做 basename 粗过滤和 ignore prune，`head` 多要一行报告截断（通过 SIGPIPE/状态标记），客户端再用共享 `path_matches`/ignore 规则二次过滤。

### Q45：AIO 命令超时是怎么设置的？为什么要多层超时？

**参考回答**：
- `bash_command_timeout`（默认 600）作为默认命令超时；服务端 `hard_timeout` 和 `no_change_timeout = max(600, ceil(T+5))`，请求 `request_options={timeout_in_seconds: ceil(T+5), max_retries: 0}`，给响应路径 5 秒宽限且不自动重试请求。
- 清理/会话创建请求单独固定 5 秒超时，避免清理挂死。
- 仓库文档指出：AIO 新版本镜像（1.9.3+）支持服务端 `hard_timeout`；冻结的 legacy `latest` 镜像只限制宿主侧请求。list_dir 用独立 60 秒超时（不能复用 600 秒，否则挂死 find 长期持锁）。
- 超时结果不重放；返回 `Exit Code: 124` 等可识别标记。

### Q46：AIO 本地后端的容器发现和后端对账在做什么？为什么枚举失败不能返回空列表？

**参考回答**：
- `list_running` 用一次 `docker ps` 按前缀过滤，再批量 `docker inspect` 拿创建时间/端口/模式/标签；受限模式还需 inspect 代理与网络；结果供 `_reconcile_orphans` 判断哪些容器可接管、哪些需要替换。
- 枚举失败（daemon 不可用、重启中、解析失败）抛 `RuntimeError`；如果返回空列表，启动对账会误以为“所有容器都消失了”，清理 grace 计时或丢失对账机会，后续可能导致漏清理或误接管；同理 `discover` 失败返回 None（不采用无法验证的容器），由调用方走创建但保持可恢复。
- 发现还校验 `deerflow.*` 标签/网络策略/会话容量，未标记的容器不碰（避免误管同名无关容器）。

### Q47：AIO 怎么保证一个请求失败后不会留下“孤儿容器”？

**参考回答**：
- 创建后、注册前失败：`SandboxCreationError`/就绪超时 → `_destroy_unready_sandbox`，先在本地 teardown 预留并 `claim(for_destroy=True)` 拿销毁租约，再销毁，防止对端对账把这未拥有但已运行的 Pod/容器接管走（#4248）。
- 注册失败：`_register_created_sandbox` 捕获异常后关闭客户端并 ownership-fenced 清理；`_register_discovered_sandbox` 失败同样关闭宿主客户端。
- 销毁失败：持久化 quarantine / Docker teardown target + `_cleanup_retry_ids`，后续 idle/shutdown/显式 destroy 重试；必须确认 `is_absent` 才 retire 记录。
- 预热池销毁：entry 保留在池中直到 stop 成功，避免“已停但还在池里被再次认领”。

---

## 七、BoxLite、其他 Provider 与自定义开发

### Q48：BoxLite 的核心设计点是什么？

**参考回答**：
- BoxLite 是 daemonless、OCI-native microVM（Linux libkrun/KVM，macOS Hypervisor.framework）；provider 只做进程内缓存、预热池、按 `(user, thread)` 确定性 ID，没有跨进程 ownership/后端抽象。
- 关键点：
  1. BoxLite SDK async-native、句柄事件循环绑定，而 `Sandbox` 接口是同步的 → 自建 `_EventLoopThread` 私有 loop 线程，`run_coroutine_threadsafe` 桥接；桥接超时会 cancel 未完成 coroutine，避免超时后后台继续改状态。
  2. `acquire`：线程表命中 → 认领预热池（`health_check_skip_seconds` 窗口内可跳过 `echo ok` 探活，启动接管的实例必须检查）→ 创建 `SimpleBox` 并 `mkdir` 虚拟目录；`replicas` 只淘汰预热实例。
  3. `release`：放回预热池并标记可跳过探活；`shutdown` 等在途 acquire、关闭全部实例与 loop，可重试。
  4. `BoxliteBox` 文件操作全部走 shell：base64 读（避免 `errors="replace"` 有损）、分块 base64 写、`head -c limit+1` + 状态标记 download、`find`/`grep` busybox-portable flags + 共享搜索解析；通过 `TERMINAL_ERROR_MARKERS` 判断终态失败回调 provider 失活（带 expected_box 代际保护）。

### Q49：E2B / OpenSandbox / boxd / Tenki / VeFaaS 各自有什么特殊处理？

**参考回答**：
- E2B：`uses_thread_data_mounts=False`，创建后恢复线程文件；容量策略 `overflow_policy: wait/reject/burst`；跨实例 Redis 共享容量和 ownership；远程库存对账（reconciliation 分页/时限）；idle 用服务端 `set_timeout`；`mounts` 是启动时一次性上传，修改不同步回。
- OpenSandbox：`opensandbox` 同步 SDK；支持 `thread_workspace`（每线程 PVC 持久化 `/mnt/user-data`，同一 claim 只允许一个 holder）；`resource`/`resource_requests` K8s 资源配额；`replicas` 默认软上限，`overflow_policy: reject` 变进程内硬上限；`use_server_proxy`/`secure_access`；不支持多进程发现/ownership 协调。
- boxd：完整 Ubuntu microVM；创建时同步线程文件/技能投影；释放时把 `/mnt/user-data/outputs` 回传 Gateway（有数量/字节/120 秒预算）；`isolated: true` 不加入私有网络不持有凭据；`bash -lc` + 结构化 env；超时返回 `Exit Code: 124`。
- Tenki：非特权 `tenki` 用户，`/mnt` root-owned，bootstrap 在 HOME 下建目录并尽力 sudo 软链；默认 `max_duration` 4 小时覆盖账号默认约 30 分钟；失败终止句柄保留重试。
- VeFaaS：无第三方云 SDK，自研 httpx + OpenAPI v4 HMAC-SHA256（API 版本 `2024-06-06`）；数据面复用 `AioSandbox`；支持快照/暂停自动恢复/TOS 挂载/预热；多 worker 需要 ownership redis。

### Q50：如何新增一个自定义 Sandbox Provider？

**参考回答**：
1. **放哪**：第三方/业务专属做成独立 Python 包安装到 Gateway 环境（`sandbox.use: "pkg.mod:Class"`），不建议进主仓库；通用内置 provider 才进 `deerflow/community/` 并注册 `catalog.py` + optional extra。
2. **实现两个类**：
   - `Sandbox` 子类：实现 8 个抽象方法；`execute_command` 处理 env/timeout；文件操作遵守异常/截断/路径契约。
   - `SandboxProvider` 子类：至少 `acquire`/`get`/`release`；推荐覆盖 `acquire_async`、`get_scoped`、`reset`、`shutdown`、`check_cached_sandbox`、`sync_agent_skills`（上传型）、删除钩子；显式声明 `supports_isolated_bash`（外部未注册 provider 未声明会警告并在未来 fail-closed）。
3. **读配置**：`get_app_config().sandbox`，`SandboxConfig` 的 `extra="allow"` 保留自定义字段；`$VAR` 已由配置层解析。
4. **身份与并发**：用 `derive_sandbox_scope_token` 生成 ID；按 scope 用 `AcquireSerializer`；`_lock` 只保护内存表；I/O 不持锁；`get`/`get_scoped` 只读内存。
5. **生命周期**：可继承 `WarmPoolLifecycleMixin`（实现 `_active_count_locked`、`_destroy_warm_entry`）获得预热池淘汰/空闲回收；`release` 放回预热池；`shutdown` 幂等可重试、拒绝新 acquire。
6. **安全**：环境变量走 `build_sandbox_env`；env key 过 `_validate_extra_env`；路径拒绝穿越和越界；不泄露 host 路径/密钥；下载边读边限。
7. **测试**：在 `backend/tests/` 现有套件补单测（假 SDK 不依赖真实运行时），跑 `make test` 和 `make test-blocking-io`；必要时补原生 Windows 实测。

### Q51：如果要让新 provider 支持多实例，需要额外做什么？

**参考回答**：
- 使用跨实例 ownership store（memory/redis，最好复用 `deerflow/sandbox/ownership` 契约：take/claim/renew/release/owner，三态 renew）；
- 使用确定性 ID + 跨进程发现（backend `discover`/`list_running`）或共享存储记录；
- 销毁路径用 `claim(for_destroy=True)` 加 teardown 心跳，防止 TTL 过期被对端接手；
- 处理 store 状态丢失的恢复宽限期（或明确只在单实例 memory 下支持并打警告）；
- 后台线程续期租约，且 liveness 与 idle reaper 解耦（`idle_timeout: 0` 仍要续期）；
- 若需要实例恢复，实现 `supports_instance_recovery=True` 及 `acquire_instance`/`report_failure`/`release_instance`（遵守 `SandboxInstanceRef` 代际语义）。

### Q52：Provider 抽象里为什么 `get()` 和 `get_scoped()` 不能做 I/O？

**参考回答**：
- 它们运行在工具热路径上（异步工具初始化会在事件循环直接调用），如果里面做 Docker inspect、HTTP 探活、Redis 读取会阻塞整个 Gateway 的事件循环，影响所有并发会话。
- 所以设计上：`get` 只查内存；需要探活的场景放到显式钩子 `check_cached_sandbox(_async)`（由租约管理器在复用前调用，可 offload 到线程），ownership 往返放在 acquire/release 路径和续期线程。
- `get_scoped` 默认返回 `None`（fail-closed），实现时只做内存身份校验。

### Q53：为什么 `Sandbox` 接口设计成同步的，而底层很多 SDK 是异步的？

**参考回答**：
- 项目历史与工具实现（LangChain tool 同步接口）以及本地 Docker/K8s 操作天然阻塞；异步运行路径通过 provider 的 `acquire_async`/异步工具包装和线程 offload 处理。
- 两种适配策略：同步 SDK（AIO）→ 在异步路径用 `to_thread` / `run_sync_lifecycle_operation`；异步 SDK（BoxLite）→ provider 维护私有事件循环线程，用 `run_coroutine_threadsafe` 桥接同步调用。核心是“让正确的 loop/线程执行，不阻塞事件循环”。

### Q54：`catalog.py` 的 `support_isolated_bash` 能力判断为什么不能 import provider 模块？

**参考回答**：
- 能力判断在工具/子代理装配时运行在 asyncio 事件循环上，要求零 I/O、纯内存；动态 import 第三方 provider 可能触发 SDK 导入、初始化甚至网络/文件系统开销，还会带来循环依赖。
- 所以 `catalog.py` 设计为 SDK-free：内置 provider 用描述符里的纯函数能力解析；外部 `pkg.mod:Class` 只有在模块已加载/provider 已初始化时读取 `supports_isolated_bash` 声明，否则给出过渡警告（默认隔离能力，prewarm/lark 关闭）；`deerflow.sandbox.local` 命名空间识别不 import 直接 fail-closed。

---

## 八、测试、排障与开放题

### Q55：没有 Docker/KVM/云账号，怎么测试 provider？

**参考回答**：
- 仓库单测大量使用假 SDK/假 backend：例如 `test_boxlite_provider.py` 用 `_FakeBox` 注入 `sys.modules["boxlite"]` 并 stub `get_app_config`，覆盖懒导入、路径守卫、超时、读取失败分类、终态失活、预热池/健康检查/启动接管/并发/shutdown 等，不启动真实 VM。
- AIO 测试拆分 provider/local backend/remote backend/network proxy/readiness 等文件，用 mock/假 CLI 输出；`tests/blocking_io/` 专门检测“事件循环上是否做了阻塞 I/O”。
- 命令：`cd backend && python -m pytest tests -q -k "sandbox or ..."`，以及 `make test-blocking-io`；改动 shell 引号/编码/路径映射还需要原生 Windows 实测，不能只靠便携字符串断言。

### Q56：第一轮工具调用很慢，可能有哪些原因？怎么优化？

**参考回答**：
- 冷启动：容器/VM 创建 + 拉镜像 + 就绪等待（AIO 最长 60 秒）；优化：预热池复用、`prewarm: true` 在首模型调用期间并行启动（仅 aio/vefaas）、预热基础镜像（veFaaS `precache_images`）、用更轻量的 provider（BoxLite microVM/OpenSandbox 等）。
- 首次 acquire 等待跨进程 flock/ownership 往返、技能投影同步、上传文件恢复；检查是否有多个并发 acquire 同一 key 排队（serializer）。
- 工具本身执行慢（网络代理、命令超时设置过大）；查看日志里的 acquire/create/readiness 时间戳和 benchmark（`backend/scripts/benchmark/sandbox/`）。

### Q57：什么时候该用 `bash` 工具 vs 文件工具？工具层怎么决定？

**参考回答**：
- 文件工具有路径校验/截断/写前读保护，适合精确读写；Bash 提供完整 shell 能力但只在隔离 provider 下允许。
- `local` provider 只给文件工具；隔离 provider 同时暴露 `bash`。工具装配时会根据 `sandbox.use` 的能力决定是否提供 `bash`；子代理、权限策略（`sandbox:execute`）也可限制。
- 文件读取有截断（`bash_output_max_chars=20000`、`read_file_output_max_chars=50000`、`ls_output_max_chars=20000`），大文件引导用 `read_file` 分段或 bash；工具输出中行尾/编码行为跨 provider 保持一致。

### Q58：如果让你改进这套 Sandbox，你会做什么？

**参考回答**（开放题，展示理解深度，可选 1–2 点）：
- **实例恢复推广**：目前只有 AIO 实现 `supports_instance_recovery`，其他 provider 还是旧路径；可以基于 `SandboxBackend.probe_instance`/`generation` 抽象推广到 BoxLite/OpenSandbox/E2B。
- **可观测性**：统一 acquire 延迟/预热命中率/恢复次数/租约丢失指标与 trace 关联（代码已有 `get_current_trace_id` 和部分日志，但可进一步做指标）。
- **简化复杂度**：AIO 的 ownership + grace + quarantine + teardown journal 逻辑非常稠密，可抽成共享的 lifecycle 组件/状态机，降低其他 provider 实现多实例安全的门槛。
- **测试**：更多契约测试覆盖跨实例竞态（fake Redis/store 模拟丢状态、超时、乱序 renew）。
- **资源治理**：按租户/线程的配额与成本统计，防止单用户占满 replicas/预热池。

### Q59：DeerFlow 的 sandbox 和 LangChain/LangGraph 的 sandbox 概念有什么区别？

**参考回答**：
- DeerFlow 的 sandbox 是运行在 Gateway 内的一套 provider 抽象与生命周期管理（`deerflow/sandbox`），服务于 Agent 工具（文件、bash、skills、artifact），并处理多用户/多线程/多实例/安全/恢复等运营问题；不是 LangChain 官方概念，但工具调用集成在 LangGraph 的 agent runtime/tool 流程里（`ToolRuntime`、state 中的 sandbox id）。
- 与纯代码执行沙箱（只跑 Python 片段）相比，DeerFlow sandbox 还有文件系统/技能挂载/上传下载/搜索/网络策略等完整工作区语义。

### Q60：设计一个自定义需求：公司内部有一个“远程执行服务 HTTP API”，如何接入 DeerFlow？

**参考回答**：
- 写独立包 `deerflow_sandbox_internal`：`InternalSandbox(Sandbox)` 封装 HTTP API 实现 8 个方法（超时/错误/截断契约）；`InternalProvider(SandboxProvider)` 从 `get_app_config().sandbox` 读 `api_url`/`api_key` 等额外字段，按 `(user, thread)` 用 `derive_sandbox_scope_token` 分配 ID，继承 `WarmPoolLifecycleMixin` 做预热池，必要时实现 `sync_agent_skills`/`delete_thread_storage`。
- `supports_isolated_bash = True`（确认服务端真正隔离）；配置 `sandbox.use: "deerflow_sandbox_internal:InternalProvider"`，安装包到 Gateway 环境，重启 Gateway。
- 安全：env 走 `build_sandbox_env`、校验 env key、下载 `max_bytes`、路径虚拟化/穿越检查、错误不泄露 host；补充假 HTTP server 单测和 `make test-blocking-io`。
- 若服务端本身不隔离（只是同机执行），应声明 `supports_isolated_bash = False` 并只提供文件工具，不能伪造隔离。

### Q61：解释“预热池”“预热（prewarm）”“缓存容器”三个词的区别

**参考回答**：
- **预热（prewarm）**：配置项，在第一个模型调用期间提前发起一次沙箱 acquire（仅 aio/vefaas），减少首工具等待；可能产生未使用的推测性沙箱。
- **预热池（warm pool）**：`release()` 后仍保持运行的实例集合，同一 `(user, thread)` 下次 acquire 可以认领；受 `replicas`（只淘汰预热）和 `idle_timeout` 管理。
- **缓存容器/进程内缓存**：`_sandboxes` / `_thread_sandboxes` 里当前活跃的客户端映射，`auto_restart` 指复用前检查/替换崩溃的缓存容器。

### Q62：如果面试官让你现场读一段 sandbox 代码并解释，怎么快速定位？

**参考回答**：
- 先确认文件：
  - 接口：`deerflow/sandbox/sandbox.py`、`sandbox_provider.py`、`catalog.py`；
  - 公共机制：`warm_pool.py`、`lease.py`、`ownership/`、`identity.py`、`acquire_serialization.py`、`security.py`、`env_policy.py`、`search.py`、`download.py`；
  - AIO：`community/aio_sandbox/{aio_sandbox_provider.py,aio_sandbox.py,local_backend.py,remote_backend.py,backend.py}`；
  - 较简单的参考实现：`community/boxlite/{provider.py,box.py}`；本地：`sandbox/local/`。
- 读法：先找 `class ...Provider` 的状态表 → `acquire` → 预热池认领/创建 → `release` → `shutdown`；再看 `Sandbox` 实现里 `execute_command` 和 `read_file/download_file`；最后对照该目录 `AGENTS.md` 的陷阱列表。

---

## 九、连环追问压力测试

面试官常用“为什么→那如果→怎么处理”的追问链，提前练习：

1. **问：沙箱 ID 怎么生成？**
   → `derive_sandbox_scope_token(user_id, thread_id)`，16 位 hex。
   → **追问：如果改了算法会怎样？**
   → 已有容器/VM 失联，是 breaking migration；AIO 还为不同 skills 根做了独立域分隔 ID，避免策略变化后复用旧容器。
   → **追问：如果两个不同身份哈希碰撞了？**
   → AIO/BoxLite 都有 `_active_sandbox_identity`/`_warm_pool_identity`，发现归属不一致抛 `SandboxIdentityCollisionError`，fail-closed 不共享实例。

2. **问：多实例怎么不互相杀容器？**
   → ownership 租约（take/claim/renew）+ 销毁期心跳 + 恢复宽限期 + 本地 teardown 预留 + epoch。
   → **追问：Redis 挂了怎么办？**
   → ownership 操作抛 `OwnershipBackendError`，调用方 fail-closed：发布不了所有权就不下发沙箱；续期异常视为 unknown 保留并重试；宽限期防止 Redis 重启丢 key 时把活实例当孤儿。
   → **追问：Redis 短时超时超过 TTL 会怎样？**
   → 理论上对端可接管过期租约，所以文档建议 Redis HA/重启策略，`ttl_multiplier >= 2` 容忍连续丢失，`renewal_interval_seconds` 默认 30、TTL 120 秒。

3. **问：任务跑一半容器挂了怎么恢复？**
   → 客户端报告 `SUSPECT` → 下次 acquire `_check_reusable_instance` 探测 generation/状态 → `gone/replaced/stopped` → quarantine + 代际校验清理 → 重建新容器 → 工具重新绑定新客户端；执行中的旧客户端要等持有者 drain 才替换。
   → **追问：那正在跑的命令会重试吗？**
   → 不会；命令结果未知绝不重试，只返回部分输出和明确状态，避免重复副作用；文件靠本地挂载/已持久化内容保留。

4. **问：为什么要预热池，直接用缓存不行吗？**
   → 缓存是进程内活跃客户端，`release` 后若不保留则下轮冷启动；预热池让容器保持运行、下次低成本认领，同时有 `idle_timeout`/`replicas` 控制资源；还需要健康检查和身份校验防止认领到死实例或他人实例。
   → **追问：active 和 warm 能同时存在同一个 ID 吗？**
   → 不能。AIO 的注册/发现/认领路径会 `_warm_pool.pop(id)`，否则同一容器会被两个回收器（活跃活动超时和预热超时）管，出现“正在使用时被停”。

5. **问：环境变量里的密钥怎么保证不被命令注入？**
   → `_validate_extra_env` 校验 key；AIO 用 `/v1/bash/exec` 的结构化 `env` 字段 + 临时会话；不拼 shell 字符串；env 走 `build_sandbox_env` 剥离继承凭据；日志/错误脱敏。
   → **追问：子代理怎么办？**
   → 子代理可以带 per-request secrets，通过 `sandbox_command_scope` 隔离会话/取消；每个命令环境独立，不污染后续命令；无交互审批自动拒绝。

6. **问：如果让你给一个已有 provider 加一个功能，比如“支持自定义环境变量”，你会改哪些地方？**
   → 配置模型（`sandbox_config.py` 字段或 extra）→ provider `_load_config` → `Sandbox.execute_command` 环境合并与校验 → 各后端/沙箱调用处 → 单测（配置解析、env 校验、透传、脱敏）→ 文档/config 示例 → 涉及事件循环的走 `make test-blocking-io`。

---

## 十、源码速查表

| 主题 | 文件 |
| --- | --- |
| `Sandbox` 抽象与契约 | `backend/packages/harness/deerflow/sandbox/sandbox.py` |
| `SandboxProvider` 抽象、工厂单例 | `backend/packages/harness/deerflow/sandbox/sandbox_provider.py` |
| provider 目录、能力解析 | `backend/packages/harness/deerflow/sandbox/catalog.py` |
| 身份 token | `backend/packages/harness/deerflow/sandbox/identity.py` |
| 进程内租约/预留 | `backend/packages/harness/deerflow/sandbox/lease.py` |
| 跨实例 ownership | `backend/packages/harness/deerflow/sandbox/ownership/` |
| 预热池 mixin | `backend/packages/harness/deerflow/sandbox/warm_pool.py` |
| 按 key 串行器 | `backend/packages/harness/deerflow/sandbox/acquire_serialization.py` |
| 环境变量策略/校验 | `backend/packages/harness/deerflow/sandbox/env_policy.py`、`sandbox.py:_validate_extra_env` |
| 下载限流 | `backend/packages/harness/deerflow/sandbox/download.py` |
| 路径/搜索/读取契约 | `backend/packages/harness/deerflow/sandbox/{search.py,remote_search.py,remote_list_dir.py,read_file_contract.py,read_failure.py,path_patterns.py}` |
| 安全与授权 | `backend/packages/harness/deerflow/sandbox/security.py`、`tools.py` |
| 工具实现 | `backend/packages/harness/deerflow/sandbox/tools.py`、`middleware.py` |
| 配置模型 | `backend/packages/harness/deerflow/config/sandbox_config.py` |
| 本地 provider | `backend/packages/harness/deerflow/sandbox/local/` |
| AIO provider | `backend/packages/harness/deerflow/community/aio_sandbox/` |
| BoxLite provider | `backend/packages/harness/deerflow/community/boxlite/` |
| 其他 provider | `backend/packages/harness/deerflow/community/{e2b_sandbox,opensandbox,boxd_sandbox,tenki,vefaas_sandbox}/` |
| Provisioner | `docker/provisioner/app.py` |
| 开发约束文档 | `backend/packages/harness/deerflow/sandbox/AGENTS.md`、各 provider 的 `AGENTS.md` / `README.md` |
| 学习笔记 | `learning-notes/018`（总览与配置）、`019`（BoxLite 深读）、`020`（AIO 深读） |

### 可作为“项目亮点”主动抛出的点

1. **可插拔 Provider 架构**：统一接口支持 8 种异构后端 + 外部独立包扩展。
2. **确定性 ID + 预热池**：`(user, thread)` 哈希复用，避免冷启动，兼顾隔离。
3. **多实例正确性**：ownership 租约 `take/claim` 双语义、销毁心跳、恢复宽限期、本地预留 + epoch，解决分布式共享沙箱的互相误杀问题。
4. **可靠性与恢复**：quarantine 持久记录、generation 代际围栏、实例恢复证据链、可重试 shutdown。
5. **安全纵深**：路径虚拟化与穿越防护、env 脱敏、下载边读边限、容器权限收敛（cap drop/no-new-privileges/seccomp 可调）、受限网络代理与人工审批。
6. **可测试性**：假 SDK/离线契约测试、blocking-io 专项检查、跨 provider 搜索/读取契约统一。

---

## 十一、模拟面试练习清单

按以下顺序自测，能脱稿讲清每题为“掌握”：

1. [ ] 用 60 秒介绍 DeerFlow sandbox 架构（0.5 节）。
2. [ ] 画出工具调用 → 租约 → provider → backend → SDK 的链路。
3. [ ] 说清 `Sandbox` 与 `SandboxProvider` 的职责、关键契约和 `get()` 不能阻塞的原因。
4. [ ] 说清 AIO `acquire` 的三级查找与跨进程 flock 的作用。
5. [ ] 说清进程内 lease 与跨实例 ownership 的区别，以及 `take`/`claim`/`renew` 三态。
6. [ ] 说清 recovery grace 和本地 teardown 预留/epoch 各自防的是什么竞态。
7. [ ] 说清 quarantine、generation、instance recovery 三者的关系。
8. [ ] 说清 AIO 本地/远程后端差异、容器安全参数和受限网络模式。
9. [ ] 说清 AIO 持久 shell 与 bash 会话的取舍、read_file 为什么走下载通道。
10. [ ] 说清 BoxLite 私有事件循环桥接与预热池/健康检查实现。
11. [ ] 能说出新增 provider 的步骤和外部 provider 的声明要求。
12. [ ] 能回答“302/502/慢/结果未知/多实例误杀”的排障思路。

### 可以向面试官反问的问题

- 团队当前沙箱主要面向什么负载（单租户 or 多租户、单实例 or 多实例、国内 or 海外云）？
- 对沙箱隔离等级（容器 / microVM / 云端 / 独立节点）和冷启动延迟的核心取舍是什么？
- 沙箱生命周期中，最常遇到的线上问题是什么（资源泄漏、租约、镜像、网络策略）？
- 是否有自研或内部的 Sandbox Provider 需要接入？扩展机制是否了解？

---

## 十二、专项：什么情况下会启动 Sandbox？（高频追问）

> 面试官问“什么情况下会启动沙箱”，往往是在考你是否真正理解**懒加载、预热、同步、复用**这几条路径的边界。回答时先区分“**启动/新建**”和“**获取/复用**”，再按场景展开。

### 12.1 先分清三个层次

| 说法 | 准确含义 | 是否新起物理实例 |
| --- | --- | --- |
| **启动 / 新建（create）** | `provider.acquire` 找不到可复用的活跃实例、预热实例或后端已有实例，调用 `backend.create` 创建容器/VM | ✅ 会 |
| **获取 / 复用 / 认领（acquire & reuse）** | 同一 `(user, thread)` 命中进程内活跃实例、预热池、或通过 `discover` 接管上一个进程留下的容器/Pod | ❌ 通常不会（除非实例健康检查失败或已失效而重建） |
| **绑定 / 租约（lease）** | 工具层或 Gateway 请求对沙箱客户端登记一个使用持有者，引用计数归零才 `release` | ❌ 不会 |

> 注意 `local` provider：`ensure_sandbox_initialized` 也会调用它的 `acquire`，但那只是创建一个本地 `LocalSandbox` 对象并建立路径映射，**不会启动任何容器/VM**；面试中讨论“启动沙箱”通常指隔离 provider 的物理实例。

### 12.2 会触发 Sandbox 获取/启动的场景总览

| # | 触发场景 | 触发点（源码） | 前置条件 | 新建还是复用 |
| --- | --- | --- | --- | --- |
| 1 | **首次调用沙箱工具**（默认懒加载主路径） | `ensure_sandbox_initialized(_async)`，`tools.py` 的 `bash` / `ls` / `glob` / `grep` / `read_file` / `write_file` / `str_replace`，以及 `read_before_write` 门禁的 `read_current_file_content` | 默认 `SandboxMiddleware(lazy_init=True)`；有 `thread_id`、通过 `sandbox:execute` 授权 | 先复用/认领，找不到才新建或 `discover` |
| 2 | **上一轮已创建过沙箱，本轮首次碰沙箱** | `ensure_sandbox_initialized` → `provider.get_scoped` / `reuse_or_acquire`；或 `middleware.before_agent` 的 `_retain_existing_sandbox`（仅非延迟路径） | `state["sandbox"]` 或 `runtime.context["sandbox_id"]` 有持久化 ID；若是 fork 恢复的只借用父沙箱 | 进程内命中/预热池认领/`discover` 接管；已失效则新建 |
| 3 | **Agent 启动时 eager acquire** | `SandboxMiddleware.before_agent` / `abefore_agent` 的 `_acquire_sandbox` | `lazy_init=False`（自定义中间件/嵌入场景）；或存在技能投影且 provider 不支持 lazy 技能隔离 / 需要 eager `sync_agent_skills`；或策略绑定要求复用前同步技能视图 | 复用/认领/新建，并同步 `agent skills` |
| 4 | **推测式预热 `prewarm`** | `abefore_model` → `start_sandbox_prewarm` → `SandboxPrewarm.acquire`（`sandbox/prewarm.py`） | `sandbox.prewarm: true`；provider 是 `aio`/`vefaas`（`supports_prewarm`）；`lazy_init=True` 且 `isolate_skill_files=False`；`state` 里还没有 sandbox；运行上下文已注册 prewarm cleanup（Gateway/embedded worker、native subagent 等异步运行）；最新一条 `HumanMessage` 含强信号：代码围栏 ```` ``` ````、路径（`/...`、`~/...`、`C:\`）、命令（`python`/`pip`/`git`/`npm`/`pnpm`/`uv`/`pytest`/`make`/`docker`/`kubectl`）或 `Traceback` | 提前 acquire；首个沙箱工具通过 `claim_sandbox_prewarm` 认领；未使用则随 run 结束回收（关掉推测任务、释放租约） |
| 5 | **上传 / 附件同步（非共享挂载 provider）** | `upload_ingestion.open` → `try_acquire_sandbox_for_request`；`publish_input_files`；Feishu/DingTalk 渠道 `sync_file_to_thread_sandbox`；artifact 更新/快照 `snapshot_sandbox` | `provider.uses_thread_data_mounts == False`（本地 AIO bind-mount 为 True，会跳过）；调用者通过 `sandbox:execute`（被拒绝时上传仍成功，但跳过同步）；`release_on_last` 常见为 True（同步完若无执行持有者则回预热池） | 可能提前新建/认领（甚至发生在首次对话之前） |
| 6 | **文件类验收检查** | 子代理 `acceptance_checks` 的 size/readable/content 探测；durable batch `batch_acceptance` 有 `file:*`/`file_written:*` 类标准 | 需要读取沙箱内文件；`is_local_sandbox` 为真时走本地文件系统，不 acquire；batch acceptance 仅当条件里有文件类 criterion 才 acquire | 复用/新建；只做 `tests_passed` 等已有 bash 证据判定时不必新起 |
| 7 | **超长工具输出外置到沙箱 outputs** | `ToolOutputBudgetMiddleware` 的 `_resolve_output_storage` → `ensure_sandbox_initialized(_async)` | 输出超过 `tool_output` 预算；线程已有 `sandbox_id`；provider 非 thread-data-mount；当前没有活跃客户端；provider 支持实例恢复；结果需要外置 | 重新获取（可能从预热池/后端复活或新建），把内容写入 `/mnt/user-data/outputs/...` |
| 8 | **子代理 / 分支线程首次使用沙箱** | 子代理执行器、`subagents/executor.py`、`branch_thread` 等 | 子代理共享父沙箱视图时通过 lease 借用父实例（引用计数保护）；否则按自己的线程 scope 走 `acquire`；fork/branch 恢复的沙箱通常延迟到首次工具调用才绑定 | 共享父实例或新建/认领自己的实例 |
| 9 | **线程删除时清理远端存储（特殊）** | `threads.py` → `prepare_thread_storage_deletion` / `delete_thread_storage` | 仅上传型/外部存储 provider（如 OpenSandbox 的 `thread_workspace` PVC 清空可能临时起短生命周期沙箱）；多数 provider 无需新起 | 特殊场景新建临时实例用于清理 |
| 10 | **实例失效后的恢复** | `ensure_sandbox_initialized` / `check_cached_sandbox` / `_check_reusable_instance` 发现 `pending_recovery`、代际不符、预热池/缓存失效 | AIO 已上报失败或探活失败；清理确认后重新 acquire | 新建替换实例 |

### 12.3 默认主流程（最常见）

```text
用户发消息
  └─ Agent 启动：SandboxMiddleware(lazy_init=True)
       └─ before_agent：仅准备技能投影/记录 shared view；不 acquire
       └─ before_model：若 prewarm 开启且命中信号，才会并行预启动
       └─ 模型决定调用工具：
            ├─ 普通对话工具（web_search、task 等）→ 不启动沙箱
            └─ 沙箱工具（bash/ls/glob/grep/read_file/write_file/str_replace）
                 └─ 通过 sandbox:execute 授权
                 └─ ensure_sandbox_initialized(_async)
                      ├─ 有持久化 sandbox_id → get_scoped / reuse_or_acquire
                      ├─ 无 → provider.acquire
                      │     ├─ 进程内活跃实例 → 直接复用
                      │     ├─ 预热池 → 认领（健康检查/跳过窗口）
                      │     ├─ 后端 discover → 接管旧进程留下的实例
                      │     └─ 都没有 → backend.create 新建容器/VM
                      └─ 写入 runtime.state["sandbox"]，由中间件持久化到 graph state
       └─ after_agent / run 结束 → 释放执行 lease → 最后一个持有者 release → 进预热池
```

**关键结论**：默认情况下，Agent 跑一轮**不一定启动沙箱**；只有真正需要沙箱能力（工具、上传同步、预热命中、验收等）才会触发。这正是 `lazy_init=True` 的设计目的——纯问答/搜索类对话不浪费容器资源。

### 12.4 不会启动 Sandbox 的情况

1. **普通对话 / 只调用非沙箱工具**（`web_search`、`web_fetch`、`task` 派发但不触发文件操作等），且 `prewarm: false`：默认懒加载下不会 acquire。
2. **`prewarm: false`（默认）**：没有任何推测性启动。
3. **provider 不是 `aio`/`vefaas`**：即使配了 `prewarm: true` 也会被忽略（`supports_prewarm=False`）。
4. **`local` provider 且只做本地文件操作**：会创建 `LocalSandbox` 映射对象，但**不启动容器/VM**。
5. **本地 AIO（`uses_thread_data_mounts=True`）上传文件**：文件通过 bind mount 直接可见，上传路径跳过 `try_acquire_sandbox_for_request`。
6. **`sandbox:execute` 被拒绝**：eager 路径/预热/上传同步/验收都会跳过 acquire（上传本身仍成功、文件留在 uploads 目录）。
7. **`view_image`**：只有当前已有沙箱客户端时才从沙箱 `download_file`，否则读宿主机镜像/元数据，**不会主动 acquire**。
8. **`sync invoke` / 直接调用 `create_deerflow_agent(...).ainvoke()`**：不注册 prewarm cleanup，不会进入预热路径（仍按工具懒加载）。
9. **shutdown 后**：`_admission_closed`/`_shutdown_called` 拒绝新 acquire（`SandboxCapacityExceededError`），不会再启动。

### 12.5 面试答题模板

**30 秒版**：
> “默认是懒加载：Agent 启动时不会立刻起沙箱，只有真正调用沙箱工具——比如 bash、read_file、write_file——或者上传附件需要同步到非共享挂载的 provider、触发文件类验收检查时，才会通过 `ensure_sandbox_initialized` 去 acquire。acquire 会按顺序检查进程内活跃实例、预热池、后端 discover，都没有才新建。另外配置 `prewarm: true` 时，AIO/veFaas 会在第一个模型调用前根据用户输入里的代码/命令/路径信号提前并行启动，供首个工具直接认领。所以纯聊天或只用 web_search 的对话不会启动沙箱。”

**加分补充**：
- “如果线程上一轮已经有 `sandbox_id`，本轮首次工具调用会先尝试复用活跃实例/认领预热池/`discover` 接管旧容器，而不是重新创建。”
- “上传同步和 artifact 编辑只在 `uses_thread_data_mounts=False` 的远程 provider 上才会额外 acquire；本地 AIO 和 local 通过共享挂载不需要。”
- “如果 `sandbox:execute` 权限被拒绝，本轮的预热、eager acquire 和上传同步都会跳过，但普通上传仍然成功。”
- “子代理和分支线程按自己的线程身份走同样路径，只有共享同一技能视图时才通过 lease 借用父沙箱，引用计数防止提前释放。”

### 12.6 可能的追问

- **追问：为什么默认懒加载而不是跑 Agent 前就起沙箱？**
  → 大量请求根本不用沙箱，提前起会浪费容器/VM、拉镜像和内存；懒加载让冷启动与第一次工具调用耦合，配合预热和预热池优化延迟。
- **追问：什么情况下会变成 eager（启动前就 acquire）？**
  → 有技能投影且 provider 不支持懒技能隔离或需要 eager 同步、或者 `lazy_init=False` 的自定义中间件、或者策略要求复用前替换技能视图时，`before_agent` 会直接 acquire 并 `sync_agent_skills`。
- **追问：prewarm 的沙箱没被工具用到会怎样？**
  → `close_sandbox_prewarm` 在 `after_agent`/run 结束或取消时关闭推测任务并释放其租约（由 lease manager 对 provider 结果做 reconcile）；没有其他持有者时走正常 `release` 进入预热池，随后受 `idle_timeout`/`replicas` 管理。
- **追问：上传文件为什么在对话开始前就起了沙箱？**
  → 因为远程 provider 不与 Gateway 共享文件系统（`uses_thread_data_mounts=False`），上传接口需要在沙箱里调用 `update_file` 同步副本，所以会短暂 acquire 一个 lease；如果上传前还没有对话、也没有活跃 run，`release_on_last=True` 会在同步完成后把它放回预热池（或等空闲超时回收）。

---

## 十三、专项：Sandbox 执行 Python 代码用哪个 Tool？（高频细节题）

### 13.1 一句话回答

> DeerFlow **没有独立的 `python` / `code_execution` / `run_code` 工具**；执行 Python 代码统一走 **`bash` 工具**，由模型在沙箱 shell 中运行 `python xxx.py` 或 `python -c "..."`。

### 13.2 为什么是 `bash` 而不是单独的 Python 工具

1. **`Sandbox` 抽象只有 `execute_command`**：`deerflow/sandbox/sandbox.py` 的命令接口是通用的 `execute_command(command, env=None, timeout=None)`，所有语言/脚本执行都复用这一条通道，避免为每种语言单独定义工具和 provider 接口。
2. **`bash_tool` 的 docstring 直接引导模型使用 Python**（`sandbox/tools.py:3150-3166`）：
   - `Use python to run Python code.`
   - `Prefer a thread-local virtual environment in /mnt/user-data/workspace/.venv.`
   - `Use python -m pip (inside the virtual environment) to install Python packages.`
   - 长驻进程（如 web server）必须后台运行并重定向输出，否则前台阻塞到命令超时。
3. **各 provider 镜像都自带 Python 运行时**：AIO 默认镜像（`all-in-one-sandbox`）自带 Python；OpenSandbox 示例镜像 `python:3.11`；BoxLite 默认 `python:3.12-slim`；E2B 默认 `code-interpreter-v1`；VeFaaS 复用 AIO 镜像。所以 bash 里直接调 `python` 即可。
4. **E2B 虽然底层有 `e2b_code_interpreter` SDK**，DeerFlow 的 `E2BSandbox` 也只把它当作 `execute_command` 等统一接口的客户端，**没有把 E2B 的 `run_code` 单独暴露成工具**，保证跨 provider 行为一致。

### 13.3 完整调用链

```text
模型发起 bash tool call
  │ command = "python /mnt/user-data/workspace/analyze.py"
  ▼
bash_tool(runtime, command, description)             sandbox/tools.py:3150
  ├─ ensure_sandbox_initialized(runtime)             # 懒加载/复用/认领沙箱（见第十二节）
  ├─ 检查 LocalSandbox / is_local_sandbox            # 本地 provider 直接返回禁用错误
  ├─ 收集注入 env：read_active_secrets + 渠道身份前缀 + lark-cli
  ├─ ensure_thread_directories_exist(runtime)        # 确保 workspace/uploads/outputs 存在
  ├─ 命令前自动拼接：`cd /mnt/user-data/workspace; <command>`
  ├─ 读取 sandbox.bash_command_timeout / bash_output_max_chars
  ├─ _execute_bash_command(sandbox, command, env=..., timeout=...)
  │    └─ sandbox.execute_command(command, env=..., timeout=...)
  │         ├─ AIO：默认持久 shell `/v1/shell`；有 env 时走 `/v1/bash/exec` 临时会话
  │         ├─ BoxLite：`sh -lc <command>`
  │         ├─ E2B / OpenSandbox / boxd / Tenki / VeFaaS：各自 SDK 的命令执行接口
  │         └─ 返回输出（结构化的 provider 返回 CommandOutput，保留 exit_code）
  ├─ mask_secret_values(output, injected_env)        # 注入密钥在输出中脱敏
  └─ _truncate_bash_output(output, max_chars)        # 默认 20000 字符，中间截断保留头尾
```

关键源码：
- `bash_tool` 定义：`backend/packages/harness/deerflow/sandbox/tools.py:3150`
- `ensure_sandbox_initialized`：`tools.py:2370`；异步包装：`tools.py:2483` / `_run_sync_tool_after_async_sandbox_init`（`tools.py:2606`）
- 命令超时/输出截断配置：`backend/packages/harness/deerflow/config/sandbox_config.py` 的 `bash_command_timeout`（默认 600）、`bash_output_max_chars`（默认 20000）
- 工具配置示例：`config.example.yaml:1501-1504`
  ```yaml
  # Bash execution tool. Select an isolated sandbox provider to use it.
  - name: bash
    group: bash
    use: deerflow.sandbox.tools:bash_tool
  ```

### 13.4 模型常用的 Python 执行方式

1. **直接跑已写好的脚本**（最常见，先用 `write_file` 写入 `/mnt/user-data/workspace/xxx.py`，再 bash 执行）：
   ```bash
   python /mnt/user-data/workspace/analyze.py
   ```
2. **内联一行代码**：
   ```bash
   python -c "import sys; print(sys.version)"
   python -c "import json; print(json.dumps({'ok': True}))"
   ```
3. **线程级虚拟环境安装依赖并运行**（推荐模式；Skill/官方提示要求尽量把 setup 和运行折叠在**同一条命令**里）：
   ```bash
   python -m venv /mnt/user-data/workspace/.venv \
     && /mnt/user-data/workspace/.venv/bin/python -m pip install -q pandas \
     && /mnt/user-data/workspace/.venv/bin/python /mnt/user-data/workspace/report.py
   ```
   或单条命令内 `cd /mnt/user-data/workspace && source .venv/bin/activate && python report.py`。
4. **长驻后台进程**（如调试服务）：
   ```bash
   python /mnt/user-data/workspace/server.py > /mnt/user-data/workspace/server.log 2>&1 &
   ```
5. **输出产物**：生成 Excel/图片等写到 `/mnt/user-data/outputs/`，框架通过 artifact 机制把它展示给用户（最终回答用虚拟路径如 `![图表](/mnt/user-data/outputs/chart.png)`）。

### 13.5 重要细节与常见坑

| 点 | 说明 |
| --- | --- |
| **必须隔离 provider** | `local` provider 不提供 Bash（`supports_isolated_bash=False`），`bash_tool` 会返回 `LOCAL_HOST_BASH_DISABLED_MESSAGE`；需要 Python 执行要选 `aio`、`boxlite`、`e2b`、`opensandbox`、`boxd`、`tenki`、`vefaas` 等隔离 provider。 |
| **授权闸门** | 调用前必须通过 `sandbox:execute` 授权；被拒时 bash 不执行。 |
| **工作目录** | `bash_tool` 前自动加 `cd /mnt/user-data/workspace;`，所以相对路径在 workspace 下；文档建议文件/目录仍用绝对路径。 |
| **shell 状态是否保留** | 取决于 provider 与执行路径：AIO 默认无 env 命令走持久 PTY（状态可跨调用保留，但并发会串行化/隔离）；有注入 env 的命令走新 `/v1/bash/exec` 临时会话；BoxLite 每次 `sh -lc` 全新 shell；E2B 等服务多为逐次执行。**不要依赖跨调用的 `export`/`cd`/`activate`**，把 setup 和运行写在同一条命令更稳。 |
| **子代理并行** | AIO 给带执行作用域的子代理分配独立 shell session，避免共享隐式 shell 互相污染；取消时只清理该 scope 的进程组（按环境变量标记），不会误杀其他子代理。 |
| **超时** | `sandbox.bash_command_timeout`（默认 600 秒）；超时一般返回 `Exit Code: 124` 并保留部分输出；长驻进程必须后台运行。 |
| **退出码与错误判定** | 能提供结构化退出码的 provider 返回 `CommandOutput(text, exit_code)`，`bash_tool` 会写成 `ToolMessage(status="error")`；纯文本 provider 依赖输出内容判断（如出现 `Error:`）。 |
| **输出截断与脱敏** | 超过 `bash_output_max_chars`（20000）做中间截断（保留头尾）；注入的 secrets 会在输出中被掩码。文件读写类输出限制分别是 `read_file_output_max_chars=50000`、`ls_output_max_chars=20000`。 |
| **env 注入** | 请求级 secret（如 Skill 的 `required-secrets`）、渠道身份前缀、lark-cli 环境变量通过 `execute_command(env=...)` 结构化传递，不拼进命令字符串；AIO 走 `/v1/bash/exec` 结构化 `env` 字段。 |
| **Python 包安装** | 镜像自带 `pip`，但每轮/每 provider 环境可能隔离；建议按 docstring 用 workspace 下 `.venv` + `python -m pip`。默认镜像可能不含偏门第三方包，需要装或换自定义镜像。 |
| **工具名与配置** | 工具只注册为 `bash`（不是 `python`），`group: bash`；agent/权限配置里限制 `/` 允许工具时写 `bash`，不是 `python`。 |
| **`view_image` 等辅助工具** | 不负责执行 Python；它们只在已有沙箱上读文件或读宿主机。 |

### 13.6 面试答题模板

**30 秒版**：
> “没有独立的 Python 工具，统一用 `bash` 工具。模型在 `bash` 里写 `python /mnt/user-data/workspace/xxx.py` 或 `python -c ...`，底层走 `sandbox.execute_command`。因为各 provider 镜像——AIO、BoxLite 的 `python:3.12-slim`、OpenSandbox、E2B 的 code-interpreter——都自带 Python，工具提示也建议优先在 workspace 下建 `.venv` 并用 `python -m pip` 装依赖。前提是必须选隔离 provider 并通过 `sandbox:execute` 授权，`local` 是禁用 Bash 的。”

**加分补充**：
- “`bash_tool` 会自动 `cd /mnt/user-data/workspace;`，并限制超时 `bash_command_timeout` 和输出长度 `bash_output_max_chars`，注入的 secrets 会脱敏。”
- “shell 状态跨调用是否保留取决于 provider：AIO 默认走持久 shell，有 env 时走新的 `/v1/bash/exec` 会话，BoxLite 每次都是新的 `sh -lc`；所以不要依赖上一条命令的 activate/export，最好把 venv 激活、pip install 和 python 运行写在同一条命令里。”
- “E2B 的 SDK 虽然有 code interpreter 的 `run_code`，但 DeerFlow 统一通过 `execute_command` 封装，不单独暴露 Python 工具，保证 8 个 provider 行为一致。”

### 13.7 可能的追问

1. **追问：那模型怎么知道用 `python` 而不是 `python3`？**
   → 工具 docstring 明确写 `Use python to run Python code.`；主流镜像均提供 `python` 命令（部分镜像同时有 `python3`）。若自定义镜像只有 `python3`，模型通常会在 bash 里尝试或报错后改用 `python3`；也可在自定义镜像里建软链。
2. **追问：执行 Python 时沙箱怎么被启动？**
   → 和普通 bash 工具一样：`bash_tool` 里调 `ensure_sandbox_initialized(runtime)`，按第十二节的懒加载流程复用/认领/新建沙箱；如果配置了 `prewarm: true`，且用户消息里出现代码围栏/命令/路径信号，AIO/veFaaS 可能已经提前预热好，首次 bash 调用直接认领。
3. **追问：输出的 Excel/图片怎么返回给用户？**
   → 让 Python 把文件写到 `/mnt/user-data/outputs/`，框架的 artifact 机制会把 outputs 里的文件暴露给前端；回答中引用虚拟路径即可，不需要把二进制内容塞进 stdout。
4. **追问：能不能隔离到禁止任意命令、只允许 Python？**
   → 当前没有这种细粒度沙箱策略；`bash` 是通用 shell 工具。要限制能力需在 agent 层通过工具 allowlist/denylist（例如只给特定工作流开放 `bash` 或换自定义工具/扩展）或在网络/容器层做限制，不能只靠工具名字区分 Python。

---

## 十四、专项：输出的 Excel / 图片如何返回给用户？——Artifact 机制详解

> 面试中这句回答容易说得太笼统（“写到 outputs 里就能看到”）。实际上有两层要分清：**文件写进 `/mnt/user-data/outputs`** 是前提（Gateway 能从宿主路径读到它），**调用 `present_files` 工具**才是把文件登记为“用户可交付 artifact”的关键一步。下面按全链路拆解。

### 14.1 全链路总览（从 Python 生成到前端展示）

```text
① 沙箱内 Python 生成文件
   /mnt/user-data/outputs/chart.png
   /mnt/user-data/outputs/sales_report.xlsx
        │
        ▼
② 模型调用 present_files 工具
   present_files(filepaths=["/mnt/user-data/outputs/chart.png",
                            "/mnt/user-data/outputs/sales_report.xlsx"])
        │ present_file_tool（tools/builtins/present_file_tool.py）
        │ 校验/归一化路径：只允许当前线程的 /mnt/user-data/outputs/...
        ▼
③ 返回 Command(update={"artifacts": [路径...], "messages": [ToolMessage(...)]})
        │ LangGraph 状态 reducer：thread_state.merge_artifacts（合并去重、保留顺序）
        ▼
④ 持久化到 ThreadState.artifacts（随 checkpoint 保存，通过 values/state 流推给前端）
        │
        ├─► 前端：侧边栏 artifact 面板 / 文件卡片 / 预览 / 下载 / 编辑 / 打包
        ├─► 前端 Markdown：![图表](/mnt/user-data/outputs/chart.png)
        │       → 解析为 artifact URL → <img>
        ├─► Run 结束：run.delivery 事件 + outputs 快照校验（是否呈现了产出）
        ├─► IM 渠道：扫描本轮 present_files 调用，上传附件发送
        └─► 归档：POST /api/threads/{thread_id}/runs/{run_id}/artifacts/archive
        │
        ▼
⑤ 浏览器请求文件
   GET /api/threads/{thread_id}/artifacts/mnt/user-data/outputs/chart.png
        │ threads:read 权限 + owner 校验 + 虚拟路径解析/防穿越
        ▼
⑥ Gateway 从宿主线程目录读取真实文件
   {base_dir}/users/{user_id}/threads/{thread_id}/user-data/outputs/...
   （本地/绑定挂载直接可读；纯远程 provider 在 release 时 mirror 回宿主）
        │ FileResponse：支持 Range、ETag、inline/download、活跃内容强制下载
        ▼
⑦ 前端渲染图片/预览 Excel（或下载原文件）
```

**一句话回答**：Python 把产物写到 `/mnt/user-data/outputs/`；模型调用 `present_files` 把这些虚拟路径登记进线程状态 `artifacts`；前端据此展示 artifact 卡片/面板，并通过 `/api/threads/{thread_id}/artifacts/{虚拟路径}` 从 Gateway 读取文件；Markdown 里用完整虚拟路径引用图片即可内联渲染。

### 14.2 先区分两个“artifact”概念（面试容易混淆）

| 名称 | 状态字段 | 内容 | 用途 |
| --- | --- | --- | --- |
| **用户可交付 artifact** | `ThreadState.artifacts: list[str]`（`deerflow/agents/thread_state.py`） | 虚拟路径列表，如 `/mnt/user-data/outputs/report.md` | 驱动前端 artifact 面板/卡片、run 归档、IM 附件、交付校验、Markdown 相对引用解析 |
| **工具引用句柄（artifact registry）** | `ThreadState.tool_artifacts: list[ArtifactEntry]`（`tools/artifact_registry.py`、`ArtifactCaptureMiddleware` / `ArtifactResolutionMiddleware`） | 形如 `art_xxxxxxxx` 的短句柄，映射 `real_ref`（路径/URL/task id） | 防止上下文压缩总结后模型丢失工具输出中的结构化引用；工具参数里写 handle，调用前解析回真实路径；由 `tool_artifacts.enabled` 控制（默认开启） |

此外还有：
- `sandbox/artifact_snapshot.py`：对远程沙箱的 uploads/outputs 做有界、描述符隔离的快照读写（用于扩展导入 artifact 等），不是前端展示列表。
- `docs/guide/file-previews.md` + 可选 `artifactPreviews` 插件：前端预览能力（含 Office 预览扩展）。

### 14.3 `present_files` 工具做了什么？

源码：`backend/packages/harness/deerflow/tools/builtins/present_file_tool.py:89-127`
- **只有 `present_files` 和 `present_shared_artifact` 两个呈现工具**被计入交付（`constants.py` 的 `DELIVERY_PRESENTATION_TOOL_NAMES`），`present_files` 属于 `BUILTIN_TOOLS`，lead agent 默认可用（子代理通常 disallowed）。
- 路径归一化 `_normalize_presented_filepath`：
  - 接受虚拟路径 `/mnt/user-data/outputs/xxx`，也兼容宿主机路径（当前线程 outputs 目录下的路径）；
  - 必须位于当前线程的 `/mnt/user-data/outputs` 之下，否则抛 `ValueError`，工具返回错误 `ToolMessage` 且**不更新 artifacts**；
  - 返回统一的 `/mnt/user-data/outputs/<相对路径>`。
- 成功时返回：
  ```python
  Command(update={
      "artifacts": normalized_paths,      # 被 merge_artifacts reducer 合并去重
      "messages": [ToolMessage("Successfully presented files", tool_call_id=...)],
  })
  ```
- 可并发调用，由 reducer `merge_artifacts`（`thread_state.py:125-139`）合并：按首次出现顺序去重、过滤非字符串条目。
- **Prompt 约束**：
  - lead 系统提示明确：“Final deliverables must be copied to `/mnt/user-data/outputs` and presented using `present_files` tool”；
  - 图片：“To render an output image in a final response, use its complete virtual artifact path, for example `![Chart](/mnt/user-data/outputs/chart.png)`，Never use a bare or workspace-relative filename，Call `present_files` for the image before referencing it”；
  - 循环检测的 wrap-up 提示也会提醒模型在结束前用一次 `present_files` 呈现 outputs 里已创建的文件，避免产出后未呈现导致交付检查失败。
- 除 `present_files` 外，有些工具直接往 artifacts 写路径：`browser_screenshot` / `browser_automation`（截图）、`web_capture`（Browserless 截图）、`review_skill_package`、`present_shared_artifact`（带 `sha256` 校验的跨会话交接）。

### 14.4 文件是怎么从沙箱到达 Gateway 的（物理路径）

Gateway 的 artifact HTTP 路由读取的是**宿主线程目录** `{base_dir}/users/{user_id}/threads/{thread_id}/user-data/outputs/`，所以不同 provider 需要保证 outputs 写回宿主：

1. **`local` provider**：`LocalSandbox` 通过 `PathMapping` 把 `/mnt/user-data/outputs` 映射到宿主 thread outputs 目录，Python 写入即落在宿主路径。
2. **AIO 本地 Docker / Provisioner**：`_get_thread_mounts` 把 `host_sandbox_outputs_dir(...)` 作为 volume/hostPath 挂载到容器 `/mnt/user-data/outputs`，容器内写入等于写宿主目录。`uses_thread_data_mounts` 对远程 Provisioner 默认 False（上传走显式同步），但 outputs 目录本身由挂载共享。
3. **纯远程 provider（OpenSandbox / E2B / boxd / Tenki / VeFaaS）**：`/mnt/user-data` 不在宿主挂载上，因此在**最后一个持有者 release（turn 结束）时**，provider 会把 `/mnt/user-data/outputs` 有界地 mirror 回 Gateway 的 thread outputs 目录（如 `_sync_outputs_to_host`），再做预热池回收；mirror 有大小/文件数/别名冲突/大小写与 Unicode 等价名等安全约束，失败只 warning，不阻塞 release。veFaaS 还支持可选 TOS mount 或自动镜像。
4. 因此“写进 outputs → Gateway 能看到”依赖 provider 的共享挂载或 release mirror；`/mnt/user-data/workspace` 是临时工作区，不会被当作交付目录。

### 14.5 Gateway artifact HTTP 路由

源码：`backend/app/gateway/routers/artifacts.py`
- **读取/下载**：`GET /api/threads/{thread_id}/artifacts/{path:path}`（`get_artifact`）
  - 权限：`@require_permission("threads", "read", owner_check=True)`；
  - `resolve_thread_virtual_path(thread_id, path, user_id=...)` 把虚拟路径解析到线程目录，含路径穿越/符号链接防护；非 outputs/虚拟路径不允许；
  - 响应类型判断 `_read_artifact_payload`：
    - **active content**（HTML/XHTML/SVG/XML 等）强制 `Content-Disposition: attachment` 下载，避免在本站 origin 执行脚本；
    - 文本文件按 MIME 内联返回；
    - 二进制文件用 `FileResponse` 内联展示并带下载头；
  - `?download=true`：强制以附件下载（`Content-Disposition: attachment; filename*=UTF-8''...`）；`X-Content-Type-Options: nosniff`；
  - 支持 `Range` 字节范围请求、`ETag`（基于文件 stat/sha256，供前端校验和乐观并发编辑）；
  - 特殊能力：`.skill` ZIP 归档内部成员（如 `xxx.skill/SKILL.md`）可直接预览；checkpoint 里的 viewed image blob 可在文件缺失时回退读取。
- **编辑保存**：`PUT /api/threads/{thread_id}/artifacts/{path:path}`（`update_artifact`）
  - 仅允许 `/mnt/user-data/outputs` 下的普通文件，最大 2 MiB，必须是合法 UTF-8 文本、不能含 NUL、不能是 symlink/技能归档；
  - 必须带 `expected_sha256`，不匹配返回 412（乐观并发，避免覆盖别人改动）；
  - 原子替换写回宿主（保留属主/权限、fsync、清 sha256 缓存）；若 provider 不是共享挂载，还会把新内容 `update_file` 同步到仍存活的远程沙箱，失败回滚；
  - 注意：编辑写前会先 `reserve_artifact_write` 与 run/thread 变更互斥，避免和运行中的写入竞争。
- **Run 归档下载**：`GET/POST /api/threads/{thread_id}/runs/{run_id}/artifacts/archive`
  - 只打包该 run 终态 `run.delivery` 事件里**已验证呈现过**的路径（`present_files` / `present_shared_artifact`），最多 50 个文件；未结束或无交付记录返回 409；排除 `.tool-results` 等内部目录。

### 14.6 Run 结束时的交付记录与校验（面试加分点）

- `RunJournal.on_tool_end`（`runtime/journal.py:891-922`）监听工具返回的 `Command`：若 `update["artifacts"]` 非空，记录 `(path, tool_name)` 到 `_produced_artifacts`，通过 `_record_produced_artifacts` 去重；同时把消息写入 journal。
- 终态时 worker 写一条幂等 `run.delivery` 事件（category=`outputs`），内容为 `{"presented": n, "paths": [...], "by_tool": {...}}`；崩溃恢复时若缺失会 backfill `presented: 0`。
- 同时 worker 在 run 开始前/结束后做 `capture_workspace_snapshot`，`get_changed_output_paths` 得到本轮**新增或修改的 outputs 文件**（`produced_output_paths`，排除 `tool_output.storage_subdir` 如 `.tool-results`）。
- `_delivery_content_with_outputs` 比较：
  - `presented_paths`：`present_files` / `present_shared_artifact` 记录的路径；
  - `matched_paths`：被 presented 路径覆盖（同文件或目录前缀）的 produced outputs；
  - `stage`：`presented`（满足）/ `mismatched`（呈现了别的东西）/ `not_started`（产出但没 present）。
- 执行策略：
  - 普通 run：advisory，只记录交付事实，不因未 present 失败（工作文件/外部写入也算合法结果）；
  - **goal run**：required，若产出 outputs 但未 present，run 终态变成 error（`DELIVERY_INCOMPLETE_ERROR`）；
  - 达到 step/recursion 上限时，错误消息会列出 “Created but not presented: ...” 告诉用户有文件没呈现；
  - 这解释了为什么模型被反复提醒：写完 outputs 后一定要调用 `present_files`。

### 14.7 前端如何展示与渲染

- **状态来源**：
  - `extractArtifactsFromThread(thread)` 读 `thread.values.artifacts`；
  - 兼容回退 `collectThreadArtifactPaths(stateArtifacts, messages)`：从消息历史里 `present_files` 的 tool call 和成功结果提取路径（被后端拒绝的调用不算），`present_shared_artifact` 还需要校验成功回执与 `sha256`；去重后作为 `artifactPaths` 传入消息列表（`MessageArtifactPathsContext`），供 Markdown 链接/相对路径解析使用。
- **侧边栏 artifact 面板/文件卡片**：
  - 展示文件列表、格式图标、扩展名保留；点击打开预览或下载；
  - 文本/Markdown/代码/CSV/图片等可直接预览；HTML 用 sandbox iframe，SVG 按图片展示；HTML/SVG 可 “Open in new window”，下载保留原文件；
  - 预览先请求 `Range: bytes=0-1048575`（1 MiB）读前 1 MiB（`core/artifacts/loader.ts:loadArtifactContent`），确认是否需要 “Load full file”；ETag 转 SHA-256 用于编辑基线；
  - **Office 预览（xlsx/docx/pptx）**：核心只提供原始文件下载回退，需要安装可选的 `deerflow-extension-office-preview`（`artifactPreviews` 浏览器插件契约），它用 Worker 在预算内解析 ZIP/XML 并限制大小；未安装时 Excel 只能下载，或在本地打开；
  - 编辑：Markdown/文本输出可在面板内编辑并保存（PUT + expected_sha256），支持选区引用/侧边对话改写，保存前不落盘。
- **Markdown 内联渲染**：
  - 回答里写 `![图表](/mnt/user-data/outputs/chart.png)`：
    - 前端 `resolveMessageImageURL`：以 `/mnt/` 开头 → `resolveMarkdownArtifactURL` → `resolveArtifactURL` → `/api/threads/{thread_id}/artifacts/mnt/user-data/outputs/chart.png`；
    - 普通链接通过 `MessageArtifactPathsContext` 解析；相对路径（如 `chart.png`）只有在 `artifactPaths` 中**唯一后缀匹配**时才解析，否则保持原样/不跳转；
    - 所以 Prompt 要求写**完整虚拟路径**，不要只用裸文件名或 workspace 相对路径。
  - 图片也可用 `view_image` 工具让视觉模型读图（不直接给用户看）；给用户看仍需 outputs + present_files/Markdown 引用。
- **IM 渠道（飞书/钉钉等）**：
  - `app/channels/manager.py:_extract_artifacts` 只扫描**最后一个 human 消息之后**的 AI 消息里的 `present_files` 调用参数 `filepaths`，去重后格式化为 “Created File: 📎 xxx” 并上传附件；
  - 因此 IM 场景下不调用 `present_files`，用户收不到文件。
- **发送附件（用户上传）**：与产出 artifact 类似走文件卡片，发送后可在右侧 artifact 面板打开；uploads 与 outputs 是线程 `user-data` 的两个子目录。

### 14.8 面试答题模板

**30 秒版**：
> “在 DeerFlow 里，Python 把 Excel/图片写到沙箱的 `/mnt/user-data/outputs/`，然后模型调用 `present_files` 把这些虚拟路径登记到 `ThreadState.artifacts`。前端从线程状态里拿到这个列表，在侧边栏 artifact 面板展示卡片和预览，通过 `/api/threads/{thread_id}/artifacts/{虚拟路径}` 从 Gateway 读取真实文件；Markdown 里用完整虚拟路径写 `![...](/mnt/user-data/outputs/chart.png)` 会由前端解析成同一个 artifact URL 内联渲染。本地 provider 和 AIO 通过挂载直接让 Gateway 看到 outputs；纯远程 provider 会在 release 时把 outputs mirror 回宿主。run 结束时还会用 outputs 快照和 `present_files` 记录做交付校验，goal run 产出未呈现会直接失败，所以 `present_files` 不是可选的。”

**加分补充**：
- “Gateway 的 artifact 下载接口做了权限和 owner 校验、路径穿越防护；HTML/SVG 等活跃内容强制以附件下载，避免 XSS；支持 Range、ETag；输出文本可以在面板里编辑，用 `expected_sha256` 做乐观并发，并同步回远程沙箱。”
- “另外有个容易混淆的 `tool_artifacts` 注册表，它给工具输出里的文件路径/URL 分配 `art_xxxxxxxx` 句柄，防止上下文压缩后引用丢失，它不是用户可见的 artifact 列表。”
- “远程沙箱 provider 的 outputs 要 mirror 回 Gateway 宿主目录，失败只警告；ZIP 归档只包含该 run 经 `run.delivery` 验证呈现过的文件。”

### 14.9 常见追问

1. **追问：只把文件写到 outputs，不调用 `present_files` 会怎样？**
   → Gateway 仍可能通过直接 URL 或 Markdown 虚拟路径访问到文件（宿主路径存在、路由可解析），但 artifact 列表/侧边栏卡片、run 归档、IM 附件、交付校验都拿不到它；goal run 的交付校验会失败，步数用尽时的错误也会提示 outputs 有文件未 present。正确做法是写完 outputs 后 `present_files`。
2. **追问：为什么 Excel 默认是下载而不是在线预览？**
   → 核心前端内置预览主要覆盖文本/JSON/CSV/Markdown/HTML/SVG/图片；xlsx/docx/pptx 等 Office 预览依赖可选的 `deerflow-extension-office-preview` 插件包（基于 `artifactPreviews` 契约，在 Worker 里预算内解析），未安装时回退原始文件下载。
3. **追问：图片在回答里直接显示，是否必须调用 `present_files`？**
   → 前端解析图片 `src` 时只看 `/mnt/...` 虚拟路径并拼成 artifact URL，所以图片可能不依赖 `artifacts` 列表也能加载；但 Prompt 明确要求先 `present_files`，因为 artifact 面板/卡片、归档、渠道下发和交付校验都依赖它，且不一致的行为在部分场景会丢交付。
4. **追问：远程沙箱里生成的文件为什么在 Gateway 能下载？**
   → AIO/本地通过 thread data 挂载共享宿主目录；OpenSandbox/E2B/boxd/Tenki/VeFaaS 在 release（最后一个 lease 释放）时把 `/mnt/user-data/outputs` 有界 mirror 回 Gateway 的 thread outputs 目录（有大小、文件名、别名冲突与安全校验），随后 Gateway 路由从宿主路径读取。
5. **追问：artifact 能是目录或 output 之外的文件吗？**
   → `present_files` 只接受 `/mnt/user-data/outputs` 下的文件路径；目录可被 presented 覆盖其下文件（交付校验支持目录前缀匹配），但 artifact 面板/下载按文件处理；output 之外的 workspace 文件会被拒绝（返回错误 ToolMessage，不更新 `artifacts`）。
6. **追问：用户在前端编辑 artifact 后端发生了什么？**
   → `PUT /api/threads/{thread_id}/artifacts/{path}`：`reserve_artifact_write` 与运行互斥 → 读文件校验大小（≤2MiB）、UTF-8、非 symlink、NUL → 比对 `expected_sha256` → 非共享挂载 provider 先把新内容 `update_file` 同步到沙箱 → 宿主原子替换写回（保留权限、fsync、清 sha 缓存）；任一步失败回滚远程副本，返回 412/413/415 等明确错误。
7. **追问：`tool_artifacts` 和 `artifacts` 有什么本质区别？**
   → `artifacts` 是给用户看的交付物路径列表；`tool_artifacts` 是给模型用的工具结果引用句柄表（`art_xxxxxxxx` → 真实路径/URL/task id），解决上下文压缩后工具输出引用丢失问题，由 `ArtifactCaptureMiddleware` 抓取、`ArtifactResolutionMiddleware` 在工具调用前还原。
