# 018 - DeerFlow Sandbox Provider 实现与配置详解

> 回答三个问题：① DeerFlow 的 sandbox 用什么基础组件开发；② 每个 provider 底层用的 SDK / API 是什么；③ 8 个内置 provider 的实现如何整理、源码在哪里；④ `config.yaml` 中 `sandbox:` 段如何配置，各类型 sandbox 各自怎么配。

---

## 概念先导（先懂概念，再看代码与配置）

在看具体 provider 和 YAML 之前，先建立以下几个核心概念：

| 概念 | 是什么 | 在 DeerFlow 里的体现 |
| --- | --- | --- |
| **Sandbox（沙箱）** | 给 Agent 执行命令、读写文件的受控运行环境，隔离宿主机的文件系统与进程 | `Sandbox` 抽象类，提供 `execute_command` / `read_file` / `write_file` / `list_dir` / `glob` / `grep` 等能力 |
| **Provider（提供方）** | 负责“创建、复用、回收、销毁”沙箱实例的管理者；同一套 `Sandbox` 接口可以由不同后端实现 | `SandboxProvider` 抽象类，`config.yaml` 的 `sandbox.use` 选择具体实现 |
| **虚拟路径** | Agent 侧看到的统一路径，与真实宿主机/容器路径解耦 | `/mnt/user-data/{workspace,uploads,outputs}`、`/mnt/skills`、`/mnt/acp-workspace` |
| **容器 / microVM** | 沙箱的两种常见载体：容器共享宿主机内核、启动快；microVM 有独立内核、隔离更强 | AIO 用 Docker/Apple Container；BoxLite / boxd / Tenki / E2B 用 microVM |
| **SDK / API** | 程序访问第三方沙箱服务的客户端库或协议 | `agent_sandbox`、`e2b-code-interpreter`、`opensandbox`、`boxlite`、`boxd`、`tenki_sandbox`；veFaaS 直接调 OpenAPI |
| **Warm pool（预热池）** | 一轮对话结束后不立刻销毁沙箱，留在内存池里，同一 `(user, thread)` 下次可快速复用；空闲超时或容量满时回收 | `WarmPoolLifecycleMixin`（`warm_pool.py`） |
| **Ownership（所有权租约）** | 多个 Gateway 进程共享同一批沙箱时，用共享存储（Redis）记录“谁负责回收”，避免互相误杀 | `sandbox.ownership`（`memory` / `redis`） |
| **Provisioner** | 独立的 FastAPI 服务：Gateway 通过 HTTP 让它去 Kubernetes 里创建/删除沙箱 Pod | `docker/provisioner/` |
| **隔离 Bash** | 是否允许 Agent 在沙箱内执行 shell 命令；本地 provider 默认不允许，必须选隔离 provider | `SandboxCapabilities.supports_isolated_bash` |

---

## 对话回答 1：这个项目的 sandbox 使用的是什么基础组件开发的？

这个项目的 sandbox 并不是在单一基础组件上开发的，而是一套**可插拔的 Provider 抽象层**，具体底层由哪个组件承载，取决于 `config.yaml` 中 `sandbox.use` 选了哪个 provider。

### 架构分层

**1. 核心抽象层（自研）** — `backend/packages/harness/deerflow/sandbox/`
- `Sandbox` / `SandboxProvider` 接口定义（`sandbox.py`、`sandbox_provider.py`）
- 公共能力：身份 `(user_id, thread_id)`、lease（进程内 + 跨实例 Redis 所有权）、环境变量脱敏、路径虚拟化（`/mnt/user-data/{workspace,uploads,outputs}`、`/mnt/skills`）、下载限流、检索过滤等
- `catalog.py` 内置 8 个 provider 描述符：`local`、`aio`、`vefaas`、`opensandbox`、`e2b`、`boxlite`、`boxd`、`tenki`，例如 `catalog.py:124`

**2. 各 provider 的底层组件（`deerflow/community/*`）**

| Provider | 底层基础组件 | 说明 |
| --- | --- | --- |
| `local`（**默认**） | 主机本地文件系统 | 只提供工作区文件工具，**不提供隔离 Bash**（`config.example.yaml:1874`） |
| `aio` | 字节 AIO Sandbox（`all-in-one-sandbox` 镜像，`agent-infra` 生态），通过 `agent_sandbox` Python SDK 调用其 HTTP API | 本地用 **Docker / Apple Container** 起容器；远程通过 **Provisioner（FastAPI + Kubernetes Python client）** 创建 K8s Pod，见 `aio_sandbox/AGENTS.md`、`docker/provisioner/` |
| `vefaas` | BytePlus veFaaS 云函数沙箱 | 自研客户端直连云 API |
| `opensandbox` | 阿里 OpenSandbox（`opensandbox` SDK + execd/服务端） | 支持 K8s runtime、PVC 工作区 |
| `e2b` | E2B 云 microVM（`e2b-code-interpreter` SDK） | 云沙箱 |
| `boxlite` | BoxLite OCI 轻量 VM | 本地 VM 池 |
| `boxd` | boxd 云机器 | 云沙箱 |
| `tenki` | Tenki 云沙箱 | 云沙箱 |

**3. 支撑组件**
- Python 生态：`FastAPI`（Gateway / Provisioner）、`httpx`、Pydantic 配置模型
- 容器/编排：Docker、Apple Container、Kubernetes
- 可选扩展：第三方 provider 可通过 `sandbox: {use: "pkg.mod:Class"}` 独立包接入，不必进主仓库

一句话总结：**核心抽象是项目自己写的 `SandboxProvider` 体系；默认运行在本地文件系统上，需要隔离执行时主要依托 AIO Sandbox（`agent-sandbox` SDK + Docker/Apple Container 或 K8s Provisioner），同时也接入了 E2B、OpenSandbox、veFaaS、BoxLite、boxd、Tenki 等第三方沙箱组件。**

---

## 对话回答 2：sandbox 都是使用什么基础 SDK 或者 API 开发的？

对，核心入口就是 `agent-sandbox` 这个 SDK；项目里其他 sandbox provider 各自依赖不同的底层 SDK 或 API。逐一列出如下：

### 内置 provider 与其底层 SDK / API

| Provider | 依赖的 SDK / API | 运行时/传输方式 | 依赖归属 |
| --- | --- | --- | --- |
| `local` | **无第三方 SDK**，纯 Python 标准库（`subprocess`/`pathlib`/`shutil`） | 本机文件系统 | 核心 |
| `aio` | **`agent_sandbox`**（Fern 生成的 HTTP 客户端，`from agent_sandbox import Sandbox`），底层用 `httpx` 调 AIO Sandbox 容器的 HTTP API（`/v1/bash/exec`、`/v1/file/*` 等） | 本地：`subprocess` 调 **Docker / Apple Container CLI** 起 `all-in-one-sandbox` 镜像；远程：`requests` 调 **Provisioner（FastAPI + `kubernetes` Python client）** 创建 K8s Pod/Service | `agent-sandbox>=0.0.30`（核心依赖） |
| `e2b` | **`e2b-code-interpreter`**（`from e2b_code_interpreter import Sandbox`）+ **`e2b`**（`CommandExitException` 等） | 直连 E2B 云 microVM API | `e2b-code-interpreter>=2.8.0`（核心依赖） |
| `opensandbox` | **`opensandbox`** 同步 Python SDK（`SandboxManagerSync`、`SandboxSync`、`models`） | 连接 OpenSandbox 管理服务 / execd | 可选 extra `opensandbox>=1.1.0` |
| `boxlite` | **`boxlite`** Python SDK（`SimpleBox`、`Boxlite`、`ExecResult`，async 原生，包装在专用 asyncio loop 上） | 本地 microVM（Linux libkrun/KVM、macOS Hypervisor.framework） | 可选 extra `boxlite>=0.9.7` |
| `boxd` | **`boxd`** Python SDK（`from boxd import Boxd`，`machines.fs` 等） | 直连 boxd 云机器 API | 可选 extra `boxd>=0.3.2` |
| `tenki` | **`tenki`** 包里的 `tenki_sandbox` 模块（`Client`、`Sandbox`、`SandboxFS`） | 直连 Tenki 云沙箱 API | 可选 extra `tenki>=1.4.0` |
| `vefaas` | **无第三方云 SDK**，自实现 BytePlus/Volcengine OpenAPI v4 HMAC-SHA256 签名，直接走 `httpx`（API 版本 `2024-06-06`） | 直连 veFaaS 云沙箱 OpenAPI | 核心（仅 httpx） |

关键代码位置：
- 依赖声明：`backend/packages/harness/pyproject.toml:6-67`（核心）、`:94-105`（可选 extras）
- AIO 用 `agent_sandbox`：`community/aio_sandbox/aio_sandbox.py:15`
- 本地容器生命周期用 CLI 子进程：`community/aio_sandbox/local_backend.py:328`
- 远程用 provisioner：`community/aio_sandbox/remote_backend.py`
- Provisioner 用 Kubernetes Python client：`docker/provisioner/app.py:54`
- veFaaS 自研签名客户端：`community/vefaas_sandbox/client.py:1-6`

### 补充说明

1. **`agent-sandbox` 是 AIO 沙箱专用的**，对应容器镜像 `all-in-one-sandbox`（字节 agent-infra 生态）。镜像本身的 Dockerfile 不在本仓库，DeerFlow 把它当作上游运行时，通过 `agent-sandbox` SDK 调它的 HTTP API。
2. **公共传输层**：多数 provider 还用到 `httpx` / `requests`（探活、下载、远程调用）、`pydantic` 配置校验、`asyncio`（网络代理 sidecar、取消与超时）。
3. **自研部分**：`SandboxProvider` 抽象、身份/租约/所有权（Redis 或内存）、路径虚拟化、env 脱敏、受限网络模式的 per-sandbox 代理（`aio_sandbox/network_proxy.py`）都是项目自己基于 asyncio 实现的，不依赖第三方 SDK。
4. 第三方 provider 也可以不修改主仓库，而以独立包形式通过 `sandbox: {use: "pkg.mod:Class"}` 接入。

---

## 对话回答 3：关于这个 sandbox provider 的不同实现都整理一下；另外每种实现都给出源码位置

下面按“抽象层 → 公共机制 → 8 个内置 Provider 实现 → 源码索引”整理，路径均相对仓库根目录，`backend/packages/harness/deerflow/` 简写为 `deerflow/`。

### 一、整体架构与源码位置

| 层次 | 内容 | 源码位置 |
| --- | --- | --- |
| 沙箱接口 | `Sandbox` 抽象类（`execute_command` / `read_file` / `write_file` / `download_file` / `list_dir` / `glob` / `grep`），定义于 `sandbox.py:64` | `deerflow/sandbox/sandbox.py` |
| Provider 接口 | `SandboxProvider` 抽象类（`acquire` / `get` / `release` / `reset` / `acquire_instance` / `sync_agent_skills` 等），定义于 `sandbox_provider.py:22` | `deerflow/sandbox/sandbox_provider.py` |
| 工厂与注册表 | 内置 8 个 provider 描述符（`catalog.py:124`），`get_sandbox_provider()`（`sandbox_provider.py:352`）读取 `sandbox.use` 动态加载 | `deerflow/sandbox/catalog.py`、`deerflow/sandbox/sandbox_provider.py` |
| 公共机制 | 身份 `(user_id, thread_id)`、租约、所有权存储、预热池、环境变量脱敏、路径虚拟化、搜索过滤、下载限流 | `deerflow/sandbox/identity.py`、`lease.py`、`ownership/`、`warm_pool.py`、`env_policy.py`、`search.py`、`download.py` |
| 工具层 | Agent 暴露的 `bash` / `ls` / `read_file` / `write_file` / `str_replace` 等工具 | `deerflow/sandbox/tools.py`、`middleware.py` |
| 本地 Provider | 默认实现 | `deerflow/sandbox/local/` |
| 第三方 Provider | 全部放在 community 目录 | `deerflow/community/{aio_sandbox,e2b_sandbox,opensandbox,boxlite,boxd_sandbox,tenki,vefaas_sandbox}/` |
| K8s 编排 | 远程 AIO 沙箱的 Provisioner 服务 | `docker/provisioner/`（`app.py`、`desktop.py`） |
| 配置示例 | `sandbox:` 段配置与各 provider 注释示例 | `config.example.yaml:1873` 起 |
| 使用文档 | 沙箱模式与能力说明 | `docs/guide/sandbox.md`、`backend/docs/CONFIGURATION.md` |

### 二、8 个内置 Provider 总览

| Provider ID | Provider 类 | Sandbox 实现类 | 底层 SDK / API | 运行形态 | 隔离 Bash | 预热 |
| --- | --- | --- | --- | --- | --- | --- |
| `local` | `LocalSandboxProvider` | `LocalSandbox` | 无（Python 标准库 + 本机文件系统） | 本机工作区 | ❌ | ❌ |
| `aio` | `AioSandboxProvider` | `AioSandbox` | `agent_sandbox` SDK → AIO Sandbox HTTP API | 本机 Docker/Apple Container 或 K8s Pod | ✅ | ✅ |
| `vefaas` | `VeFaaSSandboxProvider` | `_TrackedVeFaaSSandbox`（内部复用 `AioSandbox`） | 自研 `httpx` + BytePlus OpenAPI v4 签名 | BytePlus veFaaS 云沙箱 | ✅ | ✅ |
| `e2b` | `E2BSandboxProvider` | `E2BSandbox` | `e2b-code-interpreter` + `e2b` SDK | E2B 云 microVM | ✅ | ❌ |
| `opensandbox` | `OpenSandboxProvider` | `OpenSandboxSandbox` | `opensandbox` 同步 SDK | OpenSandbox 服务端（Docker/K8s） | ✅ | ❌ |
| `boxlite` | `BoxliteProvider` | `BoxliteBox` | `boxlite` SDK | 本地 microVM（KVM / Hypervisor） | ✅ | ❌ |
| `boxd` | `BoxdSandboxProvider` | `BoxdSandbox` | `boxd` SDK | boxd 云 Ubuntu microVM | ✅ | ❌ |
| `tenki` | `TenkiSandboxProvider` | `TenkiSandbox` | `tenki` 包内 `tenki_sandbox` 模块 | Tenki 云 microVM | ✅ | ❌ |

> 能力矩阵由 `catalog.py:69-121` 的 `SandboxCapabilities` 决定：`local` 为 fail-closed，`aio`/`vefaas` 开启预热，其余为隔离默认能力。

### 三、逐个 Provider 实现说明

#### 1. `local` — 本机工作区

- **定位**：默认 provider（`config.example.yaml:1874`），只提供文件类工具，**不提供隔离 Bash**（`allow_host_bash` 已废弃）。
- **特点**：按 `(user, thread)` 生成独立 `LocalSandbox`，把 `/mnt/user-data/{workspace,uploads,outputs}`、`/mnt/acp-workspace` 映射到本机 `{base_dir}/users/{user}/threads/{thread}/user-data/`；LRU 缓存最多 256 个线程沙箱；纯 `subprocess`、`shutil`、`pathlib` 实现。
- **源码**：
  - `deerflow/sandbox/local/local_sandbox_provider.py:38` — `LocalSandboxProvider`
  - `deerflow/sandbox/local/local_sandbox.py:363` — `LocalSandbox`
  - `deerflow/sandbox/local/local_sandbox.py` — 路径映射、`cmd.exe` 回退、原子写等
  - `deerflow/sandbox/local/list_dir.py` — 目录列举辅助

#### 2. `aio` — AIO Sandbox（主推荐隔离方案）

- **定位**：容器沙箱 provider，组合“生命周期管理 + 可插拔后端”。镜像默认为 `all-in-one-sandbox`（`aio_sandbox_provider.py:87`）。
- **两种部署后端**：
  - `LocalContainerBackend`：本地通过 `docker` / `container` CLI 起容器（`local_backend.py:685`）
  - `RemoteSandboxBackend`：通过 Provisioner 服务创建 K8s Pod + Service（`remote_backend.py:297`），Provisioner 用 Kubernetes Python client（`docker/provisioner/app.py:54`）
- **特性**：`WarmPoolLifecycleMixin` 预热池、跨实例所有权（memory/redis）、隔离/畸形实例 quarantine、受限网络模式 per-sandbox 代理、实例恢复、技能隔离、lark-cli 运行时。
- **源码**：
  - `deerflow/community/aio_sandbox/aio_sandbox_provider.py:215` — `AioSandboxProvider`
  - `deerflow/community/aio_sandbox/aio_sandbox.py:125` — `AioSandbox`（封装 `agent_sandbox.Sandbox`）
  - `deerflow/community/aio_sandbox/backend.py:193` — `SandboxBackend` 抽象
  - `deerflow/community/aio_sandbox/local_backend.py:685` — `LocalContainerBackend`
  - `deerflow/community/aio_sandbox/remote_backend.py:297` — `RemoteSandboxBackend`
  - `deerflow/community/aio_sandbox/network_proxy.py` — 受限网络 sidecar 代理
  - `deerflow/community/aio_sandbox/quarantine.py` — 隔离/销毁记录
  - `deerflow/community/aio_sandbox/ownership/` — 该 provider 的跨实例所有权存储
  - `deerflow/community/aio_sandbox/sandbox_info.py`、`command_cleanup.py` — 沙箱信息与命令清理
  - `docker/provisioner/app.py`、`desktop.py` — Provisioner 服务
  - `docker/provisioner/README.md` — Provisioner 说明

#### 3. `vefaas` — BytePlus veFaaS 云沙箱

- **定位**：每个线程一个 veFaaS Cloud Sandbox 实例，跑 `all-in-one-sandbox` 镜像。
- **特点**：控制面自实现 OpenAPI v4 HMAC-SHA256 签名（`client.py`），数据面复用 `AioSandbox`（通过统一访问域名或实例 URL 模板）；支持快照、暂停/恢复、TOS 挂载、预热、ownership 租约。
- **源码**：
  - `deerflow/community/vefaas_sandbox/provider.py:271` — `VeFaaSSandboxProvider`
  - `deerflow/community/vefaas_sandbox/provider.py:187` — `_TrackedVeFaaSSandbox`
  - `deerflow/community/vefaas_sandbox/client.py:396` — `VeFaaSClient`（OpenAPI 签名与生命周期动作）
  - `deerflow/community/vefaas_sandbox/README.md`

#### 4. `e2b` — E2B 云沙箱

- **定位**：基于 E2B code-interpreter 云 SDK 的远程 sandbox。
- **特点**：`uses_thread_data_mounts = False`（数据需显式上传/恢复）；自带容量控制（`overflow_policy`: wait/reject/burst）、跨实例 Redis 所有权与部署级容量、远程库存对账（reconciliation）、warm pool（自身 `OrderedDict` 实现，未用 `WarmPoolLifecycleMixin`）。
- **源码**：
  - `deerflow/community/e2b_sandbox/e2b_sandbox_provider.py:304` — `E2BSandboxProvider`
  - `deerflow/community/e2b_sandbox/e2b_sandbox.py:46` — `E2BSandbox`（封装 `e2b_code_interpreter.Sandbox`）
  - `deerflow/community/e2b_sandbox/capacity/redis.py` — Redis 共享容量
  - `deerflow/community/e2b_sandbox/AGENTS.md`

#### 5. `opensandbox` — OpenSandbox

- **定位**：运行在 OpenSandbox（`opensandbox-group/OpenSandbox`）上的沙箱。
- **特点**：使用 `opensandbox.sync` 同步 SDK（`SandboxManagerSync`、`SandboxSync`、`RunCommandOpts`）；支持 `thread_workspace`（每线程 PVC 持久化 `/mnt/user-data`）、资源 limits/requests、`secure_access` 访问令牌、`use_server_proxy`、技能视图固定、懒加载技能隔离；opt-in extra `opensandbox`。
- **源码**：
  - `deerflow/community/opensandbox/provider.py:202` — `OpenSandboxProvider`
  - `deerflow/community/opensandbox/sandbox.py:143` — `OpenSandboxSandbox`
  - `deerflow/community/opensandbox/README.md`、`AGENTS.md`

#### 6. `boxlite` — BoxLite microVM

- **定位**：每个沙箱一个 daemonless OCI 原生 microVM（Linux libkrun/KVM，macOS Hypervisor.framework）。
- **特点**：SDK 是 async-native，provider 维护一个私有 asyncio loop 线程做桥接；支持内存/CPU 限制、warm pool、健康检查跳过窗口；仅支持 boxlite 提供 wheel 的平台（Windows 不支持）。
- **源码**：
  - `deerflow/community/boxlite/provider.py:203` — `BoxliteProvider`
  - `deerflow/community/boxlite/box.py:55` — `BoxliteBox`（封装 `boxlite.SimpleBox`）
  - `deerflow/community/boxlite/README.md`、`AGENTS.md`

#### 7. `boxd` — boxd 云机器

- **定位**：每个沙箱一台完整 Ubuntu microVM（带持久盘）。
- **特点**：`boxd` SDK 延迟导入；命令走 `bash -lc` + 结构化 exec 选项；写入用 `machines.fs` 流式 API；释放时把 `/mnt/user-data/outputs` 同步回 Gateway；支持 warm pool、空闲回收、`from_snapshot`、按 vCPU 分档规格。
- **源码**：
  - `deerflow/community/boxd_sandbox/boxd_sandbox_provider.py:130` — `BoxdSandboxProvider`
  - `deerflow/community/boxd_sandbox/boxd_sandbox.py:86` — `BoxdSandbox`
  - `deerflow/community/boxd_sandbox/README.md`、`AGENTS.md`

#### 8. `tenki` — Tenki 云沙箱

- **定位**：每个 `(user, thread)` 一个 Tenki 云 microVM，进程内复用并进 warm pool。
- **特点**：`tenki_sandbox` SDK 延迟导入（可选 extra `tenki`）；默认时长 4 小时（`DEFAULT_MAX_DURATION`）；bootstrap 在 HOME 下建 `/mnt/user-data` 真实目录并尽力 `sudo` 软链，以适配非特权 `tenki` 用户；技能隔离。
- **源码**：
  - `deerflow/community/tenki/provider.py:106` — `TenkiSandboxProvider`
  - `deerflow/community/tenki/sandbox.py:79` — `TenkiSandbox`
  - `deerflow/community/tenki/README.md`

### 四、各 Provider 共享的机制（源码位置）

| 机制 | 作用 | 源码位置 |
| --- | --- | --- |
| `WarmPoolLifecycleMixin` | 预热池、空闲回收、容量淘汰，被 aio / vefaas / opensandbox / boxlite / boxd / tenki 复用（e2b 自行实现） | `deerflow/sandbox/warm_pool.py:17` |
| 身份推导 | 由 `(user_id, thread_id)` 生成确定性 sandbox scope token | `deerflow/sandbox/identity.py` |
| 进程内租约 | `SandboxLeaseManager`，引用计数到 0 才释放 | `deerflow/sandbox/lease.py` |
| 跨实例所有权 | memory / redis 两种存储，防止多 Gateway 互相回收对方沙箱 | `deerflow/sandbox/ownership/`（aio 另有 `aio_sandbox/ownership/`） |
| 获取串行化 | 同一 `(user, thread)` 的 acquire/release 互斥 | `deerflow/sandbox/acquire_serialization.py` |
| 环境变量策略 | 剥离继承的凭据变量，仅保留显式配置 | `deerflow/sandbox/env_policy.py` |
| 路径与搜索 | 虚拟路径、忽略规则、远程 find/grep 解析 | `search.py`、`remote_list_dir.py`、`remote_search.py`、`path_patterns.py` |
| 读取契约 | 行尾保留、切片、失败标记 `ReadFailureText` | `read_file_contract.py`、`read_failure.py` |
| 下载限流 | 读取过程有界截断 | `download.py` |
| 实例恢复 | 失败证据判断与恢复流程 | `recovery.py` |
| 技能隔离 | 受限子 agent 的技能视图挂载 | `skill_view.py`、`deerflow/skills/projection.py` |
| 预热调度 | 首个模型调用并行预热沙箱 | `deerflow/sandbox/prewarm.py` |

### 五、快速定位建议

- 想看**新增/接入 provider 的规范**：`deerflow/sandbox/AGENTS.md`（含 “Adding a provider”）。
- 想看**具体某个 provider 的坑与约束**：对应目录的 `AGENTS.md`（aio、e2b、opensandbox、boxlite、boxd、vefaas、tenki 各自都有 README/AGENTS）。
- 想对比**配置项**：`config.example.yaml:1873` 起各段，以及 `deerflow/config/sandbox_config.py:252` 开始的字段说明。
- 注意：`catalog.py` 支持短 ID（如 `aio`）但 `make docker-start`、`doctor.py` 等脚本目前仍要求完整 `pkg.mod:Class` 路径（见 `docs/guide/sandbox.md:61-69`）。

---

## 对话回答 4（2026-12-28）：config 中关于 sandbox 的配置介绍，以及各类型 sandbox 如何配置

### 1. 配置入口与加载规则

- **位置**：仓库根 `config.yaml` 的顶层 `sandbox:` 段；示例文件是 `config.example.yaml:1873` 起。
- **模型定义**：`backend/packages/harness/deerflow/config/sandbox_config.py:252` 的 `SandboxConfig`（Pydantic `BaseModel`）。
- **必填字段**：`use`，取值为 provider 的完整类路径（`模块路径:类名`），例如 `deerflow.community.aio_sandbox:AioSandboxProvider`。
  - Python 侧 catalog 也认 8 个短 ID（`local`、`aio`、`vefaas`、`opensandbox`、`e2b`、`boxlite`、`boxd`、`tenki`），但 `make docker-start` / `scripts/sandbox-mode.sh`、`doctor.py`、`setup_wizard.py`、provisioner 启动检查目前仍要求完整类路径。
  - `sandbox.use` 改动后**需要重启 Gateway**。
- **宽松字段**：`model_config = ConfigDict(extra="allow")`，所以各 provider 的专属字段（`boxd_api_key`、`vcpu`、`vefaas:`、`thread_workspace:` 等）可以直接写在 `sandbox:` 下面，由各 provider 自己读取。
- **环境变量引用**：`environment` 中（以及各密钥字段）以 `$` 开头的值会在配置加载时从宿主机环境变量解析，例如 `API_KEY: $MY_API_KEY`。
- **`allow_host_bash`**：已废弃，仅为兼容保留；local provider 会忽略它并在为 `true` 时打迁移警告。要执行 Bash 请切换到隔离 provider。
- **输出/超时等通用项**对多个 provider 生效，见下表。

### 2. 公共字段速查

| 字段 | 默认值 | 适用 provider | 说明 |
| --- | --- | --- | --- |
| `use` | 必填 | 全部 | provider 类路径（或短 ID） |
| `image` | 各 provider 不同 | aio、boxlite、opensandbox、tenki、vefaas、e2b（作为 `template` 别名） | 沙箱镜像/模板 |
| `port` | aio 默认 `8080` | aio、vefaas | 本地沙箱基础端口；vefaas 在设置 `image` 或 `vefaas.command` 时必填 |
| `replicas` | 一般 `3` | 除 local 外的隔离 provider | 每 Gateway 进程的活跃 + 预热容量；超出时淘汰预热实例 |
| `idle_timeout` | 一般 `600`（E2B 默认 `1800`） | 隔离 provider | 预热实例空闲多少秒后停止/销毁；`0` 关闭空闲回收 |
| `prewarm` | `false` | 仅 aio、vefaas | 首个模型调用期间并行启动沙箱 |
| `prewarm_max_concurrent` | `1` | 仅 aio、vefaas | 每进程每 provider 的未使用预热上限 |
| `overflow_policy` | `wait` | e2b、opensandbox | 容量耗尽策略：`wait` / `reject` / `burst`（`burst` 仅 E2B） |
| `acquire_timeout` | `30` | e2b（`wait` 策略） | 等待容量的秒数 |
| `burst_limit` | `0` | e2b（`burst` 策略） | 额外临时容量槽位数 |
| `ownership` | `memory` | aio、e2b、vefaas | 跨实例所有权存储：单实例用 `memory`，多 Gateway/多 worker 共享后端必须用 `redis` |
| `mounts` | 空 | local、aio、e2b | `host_path` / `container_path` / `read_only` 列表；local 与 aio 对路径解析视角不同 |
| `environment` | `{}` | 全部（含 local） | 注入沙箱命令/容器的环境变量；`$VAR` 从宿主机解析 |
| `bash_command_timeout` | `600` | local、aio、opensandbox、e2b、boxlite、tenki、boxd | 单条 bash 命令超时秒数 |
| `bash_output_max_chars` | `20000` | 全部 | bash 输出截断上限（中间截断，保留头尾）；`0` 关闭 |
| `read_file_output_max_chars` | `50000` | 全部 | read_file 输出截断上限（头部截断） |
| `ls_output_max_chars` | `20000` | 全部 | ls 输出截断上限 |
| `container_prefix` | `deer-flow-sandbox` | aio | 本地容器名前缀 |
| `auto_restart` | `true` | aio | 复用前检查并替换崩溃的缓存容器；`false` 跳过主动探活 |
| `thread_data_mounts` | 自动探测 | aio | 沙箱是否已通过共享挂载看到线程数据；`true` 跳过显式上传同步 |
| `network` | `mode: open` | aio（本地 Docker） | 出站网络策略：`open` / `isolated` / `allowlist`；`approval: deny/prompt`；`temporary_grant_ttl`（30–3600）；`proxy_image` |
| `health_check_skip_seconds` | `0.0` | boxlite | 刚释放的预热 VM 跳过高耗时健康检查的秒数 |
| `provisioner_url` | 空 | aio | 非空即启用远程 Provisioner 模式；空/`null` 启用本地容器模式 |
| `provisioner_api_key` | 空 | aio | 调 Provisioner 的 `X-API-Key`，必须与 Provisioner 的 `PROVISIONER_API_KEY` 一致 |

**ownership 子字段**（aio / e2b / vefaas 通用）：

```yaml
ownership:
  type: redis                    # memory | redis
  redis_url: redis://redis:6379/0
  redis_mode: standalone         # standalone | cluster
  # redis_cluster_nodes: [redis-1:6379]
  renewal_interval_seconds: 30   # 刷新租约的间隔
  ttl_multiplier: 4              # 租约 TTL = interval × ttl_multiplier（>= 2）
  key_prefix: deerflow:sandbox:owner
```

> 多实例/负载均衡部署共享同一容器/VM 后端时必须用 `redis`；Docker Compose 已设置 `DEER_FLOW_STREAM_BRIDGE_REDIS_URL`，即使不写 `ownership` 也会推断为 redis。Redis 不可用时 fail-closed：拿不到所有权的沙箱不会下发。

**mounts 子字段**：

```yaml
mounts:
  - host_path: /home/user/my-project   # 宿主机绝对路径
    container_path: /mnt/my-project     # 沙箱内虚拟路径（POSIX 风格）
    read_only: true                     # 默认 false
```

> 注意：local provider 是在 Gateway 进程视角检查 `host_path`（`make up` 下是 gateway 容器内路径，需要在 `docker/docker-compose.yaml: services.gateway.volumes` 里同步挂载）；AIO Docker 模式则把路径交给宿主机 Docker daemon（DooD）。

### 3. 各类型 sandbox 的配置方式

#### 3.1 `local` — 本地工作区（默认）

```yaml
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
  # 可选：额外挂载（host_path 从 Gateway 进程视角解析）
  # mounts:
  #   - host_path: /home/user/my-project
  #     container_path: /mnt/my-project
  #     read_only: true
  # environment:
  #   PYTHONUNBUFFERED: "1"
  bash_output_max_chars: 20000
  read_file_output_max_chars: 50000
  ls_output_max_chars: 20000
  bash_command_timeout: 600
```

- 只提供文件工具（`ls` / `read_file` / `write_file` / `str_replace` 等），**不能执行隔离 Bash**；适合本地开发或不需要 shell 的纯文件/知识问答场景。
- 每个线程的 `LocalSandbox` 有 LRU 缓存上限（默认 256 个线程）。
- 需要 Bash 时不要打开已废弃的 `allow_host_bash`，而是切换到下面的隔离 provider。

#### 3.2 `aio` — AIO Sandbox（本地 Docker / Apple Container）

```yaml
sandbox:
  use: deerflow.community.aio_sandbox:AioSandboxProvider
  # 推荐固定版本号，避免旧 latest 镜像缺少 /v1/bash/* 路由
  image: enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:1.11.0
  port: 8080                       # 本地容器基础端口，默认 8080
  replicas: 3                      # 每进程活跃 + 预热容器上限
  container_prefix: deer-flow-sandbox
  auto_restart: true               # 复用前探测并替换崩溃容器
  idle_timeout: 600                # 预热容器空闲秒数；0 关闭
  prewarm: false
  prewarm_max_concurrent: 1
  # thread_data_mounts: true      # 可选覆盖；省略自动探测
  # mounts:
  #   - host_path: /path/on/host
  #     container_path: /home/user/shared
  #     read_only: false
  # environment:
  #   NODE_ENV: production
  #   API_KEY: $MY_API_KEY
  # network:                       # 可选：本机 Docker 沙箱出站网络策略
  #   mode: allowlist              # open | isolated | allowlist（默认 open）
  #   allow_domains:
  #     - pypi.org
  #     - "*.pythonhosted.org"
  #   approval: prompt             # deny | prompt
  #   temporary_grant_ttl: 300     # 30–3600 秒
  #   proxy_image: ghcr.io/bytedance/deer-flow-sandbox-network-proxy:latest
  # ownership:                     # 多 Gateway 共享容器后端时必须 redis
  #   type: redis
  #   redis_url: redis://redis:6379/0
  bash_command_timeout: 600
```

- 本地需要 **Docker** 或 **Apple Container** 运行时；`make up`/Compose 下本地 AIO 会把 Docker socket 挂给 Gateway（DooD），有宿主 root 权限风险。
- 受限网络模式（`isolated` / `allowlist`）需要 Docker Engine 28+，不支持 Apple Container 和 provisioner 模式。
- AIO 1.9.3+（推荐 1.11.0）支持服务端 `hard_timeout`；冻结的 `all-in-one-sandbox:latest` 只会限制宿主侧请求。

#### 3.3 `aio` — Provisioner + Kubernetes Pod（远程模式）

```yaml
sandbox:
  use: deerflow.community.aio_sandbox:AioSandboxProvider
  provisioner_url: http://provisioner:8002
  provisioner_api_key: $PROVISIONER_API_KEY
  # thread_data_mounts: true   # 仅当确认 Gateway 与沙箱 /mnt/user-data 指向同一存储时设置
```

- `provisioner_url` 非空即进入远程模式；`make docker-start` 只在这种模式下启动 `provisioner` 服务（跳过本地 Docker socket 覆盖）。
- `.env` 中设置 `PROVISIONER_API_KEY`（如 `openssl rand -hex 32`），Provisioner 与 Gateway 两侧必须一致，否则所有 `/api/*` 返回 401。
- Provisioner 创建 Pod 使用它自己的 `SANDBOX_IMAGE` 环境变量，**不是** `config.yaml` 里的 `sandbox.image`。
- 远程模式默认显式同步上传/输出文件；只有确认共享存储（PVC/hostPath/NFS 等）后才可设 `thread_data_mounts: true`，误设会导致新上传文件在沙箱内不可见。

#### 3.4 `boxlite` — BoxLite microVM

```yaml
sandbox:
  use: deerflow.community.boxlite:BoxliteProvider
  image: python:3.12-slim
  memory_mib: 1024                 # 每 VM 内存上限
  cpus: 2                          # 每 VM vCPU
  replicas: 3                      # 每进程活跃 + 预热 VM 上限
  idle_timeout: 600                # 预热 VM 空闲秒数
  health_check_skip_seconds: 0.0   # 近期释放 VM 跳过探活的窗口
  environment:
    PYTHONUNBUFFERED: "1"
```

- 需安装 `pip install "deerflow-harness[boxlite]"`；Linux 需 KVM，macOS 需 Hypervisor.framework，**Windows 不支持**。

#### 3.5 `tenki` — Tenki 云沙箱

```yaml
sandbox:
  use: deerflow.community.tenki:TenkiSandboxProvider
  # api_key: $TENKI_API_KEY       # 省略时回退 TENKI_API_KEY / TENKI_AUTH_TOKEN 环境变量
  # base_url: https://tenki.cloud # 省略用 SDK 默认
  # image: my-base-image          # 省略用账号默认基础镜像
  # workspace_id: ws_...          # 账号只有一个 workspace 时可自动选择
  # cpu_cores: 2
  # memory_mb: 2048
  # replicas: 3
  # idle_timeout: 600             # 0 关闭空闲回收
  # max_duration: 14400           # 沙箱生命周期秒数；0 用账号默认
  # sticky: false                 # 固定到宿主机（仅 pause/resume 时有意义）
  # home_dir: /home/tenki         # 支撑 /mnt/user-data 的可写目录
  # environment:
  #   PYTHONUNBUFFERED: "1"
```

- 需安装 `pip install "deerflow-harness[tenki]"`，或在 `UV_EXTRAS` 中加入 `tenki`。
- Tenki 1.x 已移除项目概念，`sandbox.project_id` 不再使用（残留会被忽略并打警告），范围以 `workspace_id` 为准。

#### 3.6 `opensandbox` — OpenSandbox

```yaml
sandbox:
  use: deerflow.community.opensandbox:OpenSandboxProvider
  image: python:3.11
  # api_key: $OPEN_SANDBOX_API_KEY   # 也可用 SDK 环境变量
  # domain: localhost:8080           # 省略回退 OPEN_SANDBOX_DOMAIN
  # protocol: http                   # 非 localhost 远程域名用 https
  # request_timeout: 30
  # ready_timeout: 30
  # use_server_proxy: false
  # secure_access: false             # 需要 Kubernetes + ingress gateway 模式
  # resource: {cpu: "2", memory: 4Gi}            # 省略用 SDK 默认 1 CPU / 2Gi
  # resource_requests: {cpu: "1", memory: 2Gi}   # 仅 Kubernetes runtime 生效
  # thread_workspace: {size: 2Gi}                # 每线程 PVC 持久化 /mnt/user-data；仅 K8s
  # sandbox_timeout: 14400           # 0 表示必须显式清理
  # bash_command_timeout: 600
  # replicas: 3
  # overflow_policy: wait            # reject：进程内硬上限（含创建中）
  # idle_timeout: 600
  # environment:
  #   PYTHONUNBUFFERED: "1"
```

- 需安装可选 SDK：`pip install "deerflow-harness[opensandbox]"`，或在 `UV_EXTRAS` 中加入 `opensandbox`。
- `use_server_proxy` / `secure_access` 只接受 YAML 布尔值（`"false"` 字符串会导致启动报错）。
- `resource_requests` 必须 ≤ `resource`；只写 requests 超过默认 limits（1 CPU / 2Gi）时创建会失败，需同时设置 `resource`。
- `thread_workspace` 需要非池化的 Kubernetes sandbox；OpenSandbox 不会删除 PVC，需自行规划清理任务。

#### 3.7 `boxd` — boxd 云机器

```yaml
sandbox:
  use: deerflow.community.boxd_sandbox:BoxdSandboxProvider
  boxd_api_key: $BOXD_API_KEY      # 省略回退 BOXD_API_KEY 环境变量
  # org: my-org                    # 省略用 key 所属 org
  # region: fra                    # fra 或 nyc
  # vcpu: 2                        # 1 / 2 / 4 / 8（内存跟随 4G/8G/16G/32G）
  # from_snapshot: my-snapshot
  # auto_suspend_timeout: 300      # 空闲转入 standby 的秒数
  # ready_timeout: 120
  # name_prefix: deer-flow-
  # labels:
  #   team: research
  replicas: 3
  idle_timeout: 600
  environment:
    PYTHONUNBUFFERED: "1"
```

- 需安装 `pip install "deerflow-harness[boxd]"`，或在 `UV_EXTRAS` 中加入 `boxd`。

#### 3.8 `vefaas` — BytePlus veFaaS 云沙箱

```yaml
sandbox:
  use: deerflow.community.vefaas_sandbox:VeFaaSSandboxProvider
  # image: enterprise-public-ap-southeast-1.cr.volces.com/vefaas-public/all-in-one-sandbox:1.11.0
  # port: 8080                     # 设置了 image 或 vefaas.command 时必填
  # prewarm: false
  # prewarm_max_concurrent: 1
  # replicas: 3
  # idle_timeout: 600
  # bash_command_timeout: 600
  vefaas:
    region: ap-southeast-1
    endpoint: https://vefaas.ap-southeast-1.byteplusapi.com
    function_id: $BYTEPLUS_VEFAAS_SANDBOX_APP_ID
    sandbox_base_url: $BYTEPLUS_VEFAAS_SANDBOX_BASE_URL
    access_key_env: BYTEPLUS_ACCESS_KEY_ID
    secret_key_env: BYTEPLUS_SECRET_ACCESS_KEY
    # session_token_env: BYTEPLUS_SESSION_TOKEN
    # sandbox_access_token: $BYTEPLUS_VEFAAS_SANDBOX_ACCESS_TOKEN
    # cpu_milli: 1000              # 250..16000
    # memory_mb: 2048              # 512..131072
    # timeout_minutes: 60          # 3..1440
    # ready_timeout: 60
    # snapshot_id: ""
    # pause_on_idle: false
    # auto_pause: false
    # snapshot_on_idle: false
    # snapshot_type: disk          # disk | full
    # snapshot_retention_days: 7
    # snapshot_timeout: 120
    # max_snapshots_per_sandbox: 3
    # precache_images: []
    # precache_on_startup: false
    # tos_mount:
    #   enabled: false
    #   bucket: $BYTEPLUS_TOS_BUCKET
    #   prefix: deerflow-user-data
  # ownership:                     # 多 Gateway 共享一个 veFaaS 应用时必须 redis
  #   type: redis
  environment:
    PYTHONUNBUFFERED: "1"
```

- 不需要额外云 SDK（`httpx` + 自研 SigV4 签名即可）；数据面复用 `agent-sandbox` 调 AIO 沙箱。
- 多 worker 共享 veFaaS 应用时，`ownership.type: redis` 是必需的。

#### 3.9 `e2b` — E2B 云沙箱

```yaml
sandbox:
  use: deerflow.community.e2b_sandbox:E2BSandboxProvider
  api_key: $E2B_API_KEY             # 必填；或通过 E2B_API_KEY 环境变量
  template: code-interpreter-v1      # E2B 模板 id（image 也可作为别名）
  # domain: e2b.dev                 # 自托管 E2B 时指定
  home_dir: /home/user               # /mnt/user-data 映射到该目录下
  idle_timeout: 600                  # 透传给 e2b set_timeout()（provider 默认 1800）
  replicas: 3
  overflow_policy: wait              # wait | reject | burst
  acquire_timeout: 30
  burst_limit: 0
  mount_upload_deadline_seconds: 120
  reconciliation_interval_seconds: 60
  reconciliation_grace_seconds: 120
  reconciliation_orphan_ttl_seconds: 3600
  reconciliation_max_pages: 10
  reconciliation_max_items: 200
  reconciliation_max_seconds: 15
  # ownership:                      # 多 Gateway 共享 E2B 时必须 redis
  #   type: redis
  #   redis_url: $REDIS_URL
  mounts:                            # 沙箱启动时一次性上传，不会实时同步
    - host_path: /path/on/host
      container_path: /home/user/shared
      read_only: false
  environment:                       # 创建沙箱时传入
    OPENAI_API_KEY: $OPENAI_API_KEY
```

- `e2b-code-interpreter` 是核心依赖，无需额外安装；只配 API key 并切换 provider 即可。
- 远程沙箱与 Gateway 无共享文件系统，输出需写到 `/mnt/user-data/outputs/` 或使用 `download_file` 工具带回。
- `mounts` 是启动时一次性上传；沙箱内的修改不会自动反映回宿主机。

### 4. 选择建议与常见坑

1. **只想本地跑通对话/文件工具**：用默认 `local`，不需要 Docker；但需要 `bash` 时必须换隔离 provider。
2. **本机开发且需要 Bash**：`aio` + 本地 Docker（或 Apple Container），建议把镜像固定到 `1.11.0`，不要用冻结的 `:latest`。
3. **多实例 / 负载均衡 Gateway**：只要后端共享（aio / e2b / vefaas），就要配置 `ownership.type: redis`，否则会出现互相回收沙箱导致 502。
4. **生产 K8s 隔离**：`aio` + `provisioner_url` + `provisioner_api_key`，或者选 `opensandbox`（支持 K8s 资源配额和 `thread_workspace` PVC）。
5. **无容器/Docker 的本地隔离**：Linux/macOS 可考虑 `boxlite`（microVM，需要 KVM/HVF）；Windows 只能选云端 provider 或 Docker 容器类 provider。
6. **云端省运维**：`e2b`、`vefaas`、`boxd`、`tenki` 都是云沙箱，按各自 SDK 凭据和配额配置即可。
7. **改完配置记得重启 Gateway**，`sandbox.use`、ownership 拓扑、`auto_restart` 等都是启动时读取的。

---

## 补充说明

### 术语与背景补全

- **`agent-sandbox`（PyPI 包名 `agent-sandbox`，导入名 `agent_sandbox`）**：Fern 生成的 HTTP 客户端。Fern 是一个根据 API 定义自动生成多语言 SDK 的工具；这里 SDK 内部用 `httpx` 与 AIO 容器通信，所以代码里能直接看到 `httpx.Client`、`httpx.TransportError` 等异常。
- **AIO Sandbox / `all-in-one-sandbox`**：ByteDance `agent-infra` 生态下的“一体化沙箱”容器镜像，里面打包了 shell、文件 API、浏览器、代码执行等能力，通过 HTTP API（`/v1/bash/*`、`/v1/file/*` 等）暴露。DeerFlow 只依赖它的 HTTP 接口和 `agent_sandbox` SDK。
- **Docker DooD（Docker outside of Docker）**：在 Docker Compose 中把宿主机的 `/var/run/docker.sock` 挂进 Gateway 容器，让容器内的 `docker` CLI 去操作宿主机 Docker。方便，但等于把宿主机 root 级权限交给 Gateway，生产需评估。
- **Apple Container**：macOS 上的容器运行时，AIO 本地后端在 macOS 会优先探测它，但受限网络模式不支持它。
- **Provisioner**：`docker/provisioner/` 下的 FastAPI 服务，用 `kubernetes` Python 客户端在集群中为每个 `sandbox_id` 创建独立 Pod + Service；Gateway 通过 `provisioner_url` + `X-API-Key` 调用它。
- **microVM**：轻量级虚拟机，有独立内核，隔离性比容器强、启动比传统 VM 快。E2B、BoxLite、boxd、Tenki 都是 microVM 类沙箱。
- **PVC（PersistentVolumeClaim）**：Kubernetes 的持久化存储申请；OpenSandbox 的 `thread_workspace` 用 PVC 在沙箱重建后保留 `/mnt/user-data`。
- **SigV4 / OpenAPI v4 签名**：火山引擎/BytePlus 的云 API 鉴权协议，veFaaS 客户端用 HMAC-SHA256 自行计算签名，不依赖官方云 SDK。
- **`WarmPoolLifecycleMixin`**：混入类（mixin），为 provider 提供统一预热池与空闲回收逻辑，aio / vefaas / opensandbox / boxlite / boxd / tenki 复用；E2B 自己实现了类似逻辑。
- **`ownership` 与 `SandboxLeaseManager` 的区别**：
  - `SandboxLeaseManager`（进程内）负责统计同一 Gateway 进程里多少调用方在用某个沙箱（lead、subagent、请求），计数归零才释放；
  - `ownership`（跨实例）负责决定“哪个 Gateway 有权回收某个远程沙箱”，防止多实例互相误杀。
- **`extra="allow"`**：Pydantic 允许未在模型中声明的字段通过校验并保留，各 provider 常借此把 `sandbox:` 下的专属字段（如 `vcpu`、`memory_mib`、`vefaas:`）读出来；因此写错字段名时可能不会报错，而是静默被忽略或默认处理，排错时要对照各 provider 的 README / 配置示例。

### 可运行示例：不启动任何沙箱，查看内置 provider 与能力

下面这段代码只读 `catalog` 与 `SandboxConfig`，不导入任何第三方沙箱 SDK，也不创建网络连接，适合用来验证配置写法和理解 `use` 的解析规则。

```python
# 运行方式（在 backend 目录下）：将本段保存为 demo.py 后执行
#   .\.venv\Scripts\python.exe demo.py
# 或在 PowerShell 中用管道执行：
#   Get-Content demo.py -Encoding UTF8 | .\.venv\Scripts\python.exe -
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.sandbox.catalog import (
    get_builtin_sandbox_descriptors,
    resolve_sandbox_factory_path,
    resolve_sandbox_capabilities,
)

print("== 内置 provider 目录 ==")
for d in get_builtin_sandbox_descriptors():
    print(f"{d.id:12} {d.display_name:12} {d.factory}")

print("== 短 ID 解析 ==")
print(resolve_sandbox_factory_path("aio"))

print("== 能力解析 ==")
for use in ("local", "aio", "vefaas", "e2b"):
    caps = resolve_sandbox_capabilities(SandboxConfig(use=use))
    print(use, caps)

print("== 配置校验示例 ==")
cfg = SandboxConfig(
    use="deerflow.community.aio_sandbox:AioSandboxProvider",
    replicas=2,
    idle_timeout=600,
    environment={"PYTHONUNBUFFERED": "1"},
)
print(cfg.use, cfg.replicas, cfg.idle_timeout, cfg.environment)
```

实测输出（已在本机 Windows + `backend/.venv` 验证）：

```text
== 内置 provider 目录 ==
local        Local        deerflow.sandbox.local:LocalSandboxProvider
aio          AIO          deerflow.community.aio_sandbox:AioSandboxProvider
vefaas       VeFaaS       deerflow.community.vefaas_sandbox:VeFaaSSandboxProvider
opensandbox  OpenSandbox  deerflow.community.opensandbox:OpenSandboxProvider
e2b          E2B          deerflow.community.e2b_sandbox:E2BSandboxProvider
boxlite      BoxLite      deerflow.community.boxlite:BoxliteProvider
boxd         boxd         deerflow.community.boxd_sandbox:BoxdSandboxProvider
tenki        Tenki        deerflow.community.tenki:TenkiSandboxProvider
== 短 ID 解析 ==
deerflow.community.aio_sandbox:AioSandboxProvider
== 能力解析 ==
local SandboxCapabilities(supports_isolated_bash=False, supports_prewarm=False, lark_cli_runtime_mode='none')
aio SandboxCapabilities(supports_isolated_bash=True, supports_prewarm=True, lark_cli_runtime_mode='local_mount')
vefaas SandboxCapabilities(supports_isolated_bash=True, supports_prewarm=True, lark_cli_runtime_mode='none')
e2b SandboxCapabilities(supports_isolated_bash=True, supports_prewarm=False, lark_cli_runtime_mode='none')
== 配置校验示例 ==
deerflow.community.aio_sandbox:AioSandboxProvider 2 600 {'PYTHONUNBUFFERED': '1'}
```

### 源码对照索引

| 主题 | 文件 |
| --- | --- |
| `SandboxConfig` 及全部通用字段 | [`backend/packages/harness/deerflow/config/sandbox_config.py`](../backend/packages/harness/deerflow/config/sandbox_config.py) |
| catalog 与能力解析 | [`backend/packages/harness/deerflow/sandbox/catalog.py`](../backend/packages/harness/deerflow/sandbox/catalog.py) |
| 配置示例（所有 provider YAML） | [`config.example.yaml`](../config.example.yaml)（`sandbox:` 从 1873 行开始） |
| 配置文档 | [`backend/docs/CONFIGURATION.md`](../backend/docs/CONFIGURATION.md)（### Sandbox 一节） |
| 沙箱使用指南 | [`docs/guide/sandbox.md`](../docs/guide/sandbox.md) |
| Provisioner | [`docker/provisioner/README.md`](../docker/provisioner/README.md) |
| 依赖与 optional extras | [`backend/packages/harness/pyproject.toml`](../backend/packages/harness/pyproject.toml) |

### 自测题

1. `config.yaml` 中把 `sandbox.use` 改成 `deerflow.community.aio_sandbox:AioSandboxProvider` 后，为什么 `sandbox.image` 在 provisioner 模式下可能不生效？应改哪个变量？—— 答：Provisioner 创建 Pod 用的是它自己的 `SANDBOX_IMAGE` 环境变量，不是 `sandbox.image`。
2. 多 Gateway 实例共享同一个 AIO 容器后端，不配置 `ownership` 会出什么问题？—— 答：一个实例可能把另一个实例正在使用的容器当成孤儿回收，后续工具调用出现 502 / connection refused；必须 `ownership.type: redis`。
3. 哪些 provider 支持 `prewarm`？—— 答：仅 `aio` 和 `vefaas`。
4. `local` provider 能否执行 `bash` 工具？—— 答：不能（fail-closed，`supports_isolated_bash=False`）；需要 Bash 要选隔离 provider。
5. E2B 的 `mounts` 修改会实时同步回宿主机吗？—— 答：不会，`mounts` 只在沙箱启动时一次性上传，输出需走 `/mnt/user-data/outputs/` 或 `download_file`。

---

## 补充（2026-12-28）：Sandbox Provider 的实现机制与自定义 Provider 开发指南

### 1. 两个核心契约

#### 1.1 `Sandbox`：一次沙箱会话的操作面

`deerflow/sandbox/sandbox.py:64`。**必须实现的抽象方法**：

| 方法 | 作用 |
| --- | --- |
| `execute_command(command, env=None, timeout=None)` | 在沙箱内执行命令；知道真实退出码时返回 `CommandOutput(str, exit_code)`；`env` 必须先过 `_validate_extra_env` |
| `read_file(path, start_line=None, end_line=None)` | 读文本；读失败若要返回文本，必须返回 `ReadFailureText` 并设 `marks_read_failures = True` |
| `download_file(path, *, max_bytes=None)` | 读二进制；必须支持 `max_bytes` 并在读取过程中强制上限，超限抛 `OSError(errno.EFBIG)` |
| `list_dir(path, max_depth=2)` | 列目录；路径不存在或失败必须抛异常，不能返回 `[]` |
| `write_file(path, content, append=False)` | 写文本，支持追加 |
| `glob(path, pattern, *, include_dirs=False, max_results=200)` | 返回 `(matches, truncated)` |
| `grep(path, pattern, *, glob=None, literal=False, case_sensitive=False, max_results=100)` | 返回 `(list[GrepMatch], truncated)` |
| `update_file(path, content: bytes)` | 写二进制 |

**可选声明/钩子**（有默认值，按需覆盖）：
- `persistent_shell_sessions: bool | None`：是否复用持久 shell；默认 `None` 按 fail-closed 视为不可信。
- `marks_read_failures`、`artifact_root`、`supports_command_cancellation`、`lark_cli_broker`。
- `execute_command_in_scope(...)`、`release_command_scope(...)`、`request_command_cancel(scope_id)`：按执行作用域的 shell 隔离/取消。
- `resolve_access_control_path(path)`：把 provider 内部路径映射回工具层检查用的写法。

#### 1.2 `SandboxProvider`：沙箱实例的生命周期管理面

`deerflow/sandbox/sandbox_provider.py:22`。**必须实现的抽象方法只有三个**：

| 方法 | 作用 |
| --- | --- |
| `acquire(thread_id=None, *, user_id=None) -> str` | 获取（复用或创建）该身份对应的沙箱，返回 `sandbox_id` |
| `get(sandbox_id) -> Sandbox \| None` | 按 ID 取沙箱客户端；**只允许读进程内存，不能做网络 I/O，不能阻塞事件循环** |
| `release(sandbox_id) -> None` | 当没有任何活跃持有者时被调用；通常放入预热池或销毁 |

**推荐覆盖的可选方法**：

| 方法/属性 | 说明 |
| --- | --- |
| `acquire_async(...)` | 默认用 `asyncio.to_thread(self.acquire)`；有更优异步实现时覆盖 |
| `get_scoped(sandbox_id, *, thread_id, user_id)` | 身份感知查找，默认返回 `None`（fail-closed）；实现后避免错用他人沙箱 |
| `reset()` | 单例被丢弃时清理实例级状态 |
| `shutdown()` | 进程退出/Gateway lifespan 关闭时销毁全部资源；必须幂等、失败可重试 |
| `sync_agent_skills(...)` | 上传型 provider 同步技能视图；bind-mount 型可用默认 no-op |
| `delete_thread_upload` / `delete_thread_storage` / `prepare_thread_storage_deletion` | 删除线程时同步清理远端副本；无外部存储可不管 |
| `check_cached_sandbox` / `check_cached_sandbox_async` | 复用前的健康检查钩子，返回 `False` 则重新 acquire |
| 能力标志 | `uses_thread_data_mounts`、`supports_isolated_bash`、`supports_agent_skill_isolation`、`supports_lazy_agent_skill_isolation`、`supports_skill_view_pinning`、`needs_upload_permission_adjustment`、`supports_instance_recovery` |
| 实例恢复 API | `acquire_instance` / `report_failure` / `release_instance`，配合 `supports_instance_recovery = True`（目前只有 AIO 实现） |
| 网络策略钩子 | `sandbox_network_mode`、`consume_network_policy_events`、`deny_pending_network_policy_events`、`decide_network_policy_request`（目前仅 AIO 使用） |

### 2. Provider 的加载与单例机制

`get_sandbox_provider()`（`sandbox_provider.py:352`）的加载链路：

```text
config.yaml 的 sandbox.use
  -> get_app_config().sandbox.use
  -> resolve_sandbox_factory_path(use)       # catalog.py：短 ID/别名 -> 规范 "pkg.mod:Class"
  -> resolve_class(factory_path, SandboxProvider)   # reflection/resolvers.py：动态 import + 校验子类
  -> cls(**kwargs)                            # 实例化 provider
  -> 进程级单例（_provider_lock 保护引用交换，构造/import 在锁外执行避免插件代码死锁）
```

- 构造只做一次；`reset_sandbox_provider()` 清缓存并调用 `provider.reset()`；`shutdown_sandbox_provider()` 调 `provider.shutdown()`，失败时保留实例以便重试。
- Gateway lifespan 通过 `hold_sandbox_shutdown_ownership()` 声明由宿主负责关闭，provider 构造时可检查 `host_owns_sandbox_shutdown()` 决定是否安装 SIGTERM/SIGINT 处理器。

### 3. 一次沙箱工具调用的完整链路

以 `bash` / `read_file` 等工具为例（`deerflow/sandbox/tools.py`）：

```text
Agent 工具调用（bash_tool / read_file 等）
  -> ensure_sandbox_initialized(_async) / sandbox_from_runtime
      1) 授权检查 sandbox:execute（每次复用或新建都要过闸门）
      2) 从 runtime.state 读取已持久化的 sandbox_id
      3) 命中则 provider.get_scoped(...) 或经 SandboxLeaseManager.reuse_or_acquire(...) 复用
      4) 未命中则经 lease manager.acquire(...) -> provider.acquire(thread_id, user_id=user_id)
      5) provider.get(sandbox_id) 拿到 Sandbox 客户端，写回 runtime.state["sandbox"]
  -> 调 Sandbox.execute_command / read_file / write_file / list_files / glob / grep ...
  -> Agent 运行结束（after_agent / run lease 清理）
  -> release_sandbox_execution_lease(_async)
  -> SandboxLeaseManager 引用计数减到 0
  -> 最后一个持有者才调用 provider.release(sandbox_id)
  -> provider 把沙箱放回预热池（不立即销毁），等待空闲超时/容量淘汰/进程 shutdown
```

关键点：
- **进程内引用计数**（`SandboxLeaseManager`，`lease.py`）负责同一 Gateway 中多个并发调用（lead、subagent、请求）共享同一沙箱客户端，计数归零才调 `provider.release()`。
- **跨实例所有权**（`sandbox.ownership`）决定哪个 Gateway 有权回收共享的远程沙箱，这是 provider 内部实现（aio/e2b/vefaas），不是工具层。
- **授权先于一切**：工具在复用或新建沙箱前都先过 `sandbox:execute` 权限检查，provider 不需要自己做授权。
- **取消**：通过 `SandboxLeaseManager.cancel` 调 `sandbox.request_command_cancel(owner_id)`，provider 声明 `supports_command_cancellation = True` 时才会收到取消信号。

### 4. 典型 provider 的内部实现模式

以 `BoxliteProvider`（`community/boxlite/provider.py:203`）为例，几乎所有带预热池的 provider 都遵循同一模式：

1. **状态表**（`__init__` 中初始化，受 `threading.Lock` 保护）：
   - `_boxes: dict[sandbox_id, Sandbox]`：活跃沙箱
   - `_thread_boxes: dict[(user_id, thread_id), sandbox_id]`：身份到活跃沙箱的索引
   - `_warm_pool: dict[sandbox_id, (entry, released_monotonic)]`：预热池
   - 可选 `_active_box_identity` / `_warm_pool_identity` 记录所属身份，防止 ID 碰撞
2. **确定性 ID**：`derive_sandbox_scope_token(user_id=..., thread_id=...)` 生成 16 位十六进制 token；同一 `(user, thread)` 永远映射同一沙箱 ID。**警告**：不能改它的分隔符/编码/长度，否则已有沙箱全部失联。
3. **并发串行化**：用 `AcquireSerializer`（`acquire_serialization.py`）按 scope key 串行化 `acquire`/`release` 的状态迁移；全局 `_lock` 只保护字典读写，**网络/容器 I/O 不持锁**。
4. **acquire 流程**：`_acquire_serializer.hold(scope)` → 查线程表命中活跃沙箱直接返回 → 尝试从预热池按 key 认领（`_reclaim_warm_pool`，通常带健康检查）→ 未命中则创建新沙箱 → 登记到 `_boxes` 与 `_thread_boxes`。
5. **release 流程**：从 `_boxes` 移出、清线程索引，除非正在 shutdown，否则放入 `_warm_pool` 并记录时间戳；VM/容器保持运行，下次同身份直接复用。
6. **预热池维护**：继承 `WarmPoolLifecycleMixin`（`warm_pool.py:17`），只需实现 `_active_count_locked()` 和 `_destroy_warm_entry(sandbox_id, entry, *, reason)`；mixin 提供：
   - `_replica_count()` / `_evict_oldest_warm()`：活跃 + 预热超过 `replicas` 时淘汰最老的预热实例（软上限，活跃实例不淘汰）
   - `_reap_expired_warm()` + 后台 daemon 线程 `_idle_checker_loop()`：每 60 秒清理超过 `idle_timeout` 的预热实例；`idle_timeout <= 0` 时不启动
7. **shutdown**：加锁设置 `_shutdown_called`（拒绝新 acquire）→ 停止空闲检查线程 → 等待在途 acquire 结束 → 关闭所有活跃沙箱和预热池，清空状态表 → 允许失败后重试。
8. **可选增强**：`ownership`（Redis 跨实例租约，防止多 Gateway 互相回收）、`check_cached_sandbox` 健康检查、`supports_instance_recovery` 实例代际恢复、quarantine 记录、受限网络代理等——这些是 AIO/E2B 等复杂 provider 额外实现的，简单 provider 可以先不做。

### 5. 如何新增一个 Sandbox Provider

#### 5.1 先决定放在哪里

按仓库规则（`AGENTS.md` 与 `deerflow/sandbox/AGENTS.md`）：
- **第三方 / 业务专属 provider（推荐）**：做成**独立仓库的 Python 包**，安装进 Gateway 环境，通过 `sandbox.use: "your_pkg.module:YourProvider"` 接入，不进主仓库。
- **内置通用 provider（需要维护者认可）**：放在 `deerflow/community/<name>/`，并在 `catalog.py` 注册、在 `pyproject.toml` 加 optional extra、补测试和文档。

#### 5.2 最小可运行骨架（已实测）

下面这个示例实现了 8 个必需 `Sandbox` 方法与 3 个必需 `Provider` 方法，并接入了 `WarmPoolLifecycleMixin` 和确定性 ID：

```python
# 运行方式（在 backend 目录下）：保存为 demo_provider.py 后执行
#   .\.venv\Scripts\python.exe demo_provider.py
import threading
import time

from deerflow.sandbox.identity import derive_sandbox_scope_token
from deerflow.sandbox.sandbox import CommandOutput, Sandbox, _validate_extra_env
from deerflow.sandbox.sandbox_provider import SandboxProvider
from deerflow.sandbox.warm_pool import WarmPoolLifecycleMixin


class DemoBox(Sandbox):
    persistent_shell_sessions = False
    marks_read_failures = True
    artifact_root = "/mnt/user-data"

    def __init__(self, sid: str):
        super().__init__(sid)
        self._files: dict[str, bytes] = {}

    def execute_command(self, command, env=None, timeout=None):
        _validate_extra_env(env)
        return CommandOutput(f"ran: {command}", exit_code=0)

    def read_file(self, path, start_line=None, end_line=None):
        return self._files.get(path, b"").decode()

    def download_file(self, path, *, max_bytes=None):
        data = self._files.get(path, b"")
        if max_bytes is not None and len(data) > max_bytes:
            import errno
            raise OSError(errno.EFBIG, "file too large")
        return data

    def list_dir(self, path, max_depth=2):
        return []

    def write_file(self, path, content, append=False):
        old = self._files.get(path, b"")
        self._files[path] = old + content.encode() if append else content.encode()

    def glob(self, path, pattern, *, include_dirs=False, max_results=200):
        return [], False

    def grep(self, path, pattern, *, glob=None, literal=False, case_sensitive=False, max_results=100):
        return [], False

    def update_file(self, path, content):
        self._files[path] = bytes(content)


class DemoProvider(WarmPoolLifecycleMixin[DemoBox], SandboxProvider):
    supports_isolated_bash = True
    uses_thread_data_mounts = False

    def __init__(self):
        self._lock = threading.Lock()
        self._boxes: dict[str, DemoBox] = {}
        self._thread_boxes: dict[tuple[str, str], str] = {}
        self._warm_pool: dict[str, tuple[DemoBox, float]] = {}
        self._config = {"replicas": 3, "idle_timeout": 600}

    def _active_count_locked(self):
        return len(self._boxes)

    def _destroy_warm_entry(self, sandbox_id, entry, *, reason):
        pass

    def acquire(self, thread_id=None, *, user_id=None):
        key = (user_id or "", thread_id or "")
        with self._lock:
            sid = self._thread_boxes.get(key)
            if sid and sid in self._boxes:
                return sid
        sid = derive_sandbox_scope_token(user_id=user_id or "", thread_id=thread_id or "")
        box = DemoBox(sid)
        with self._lock:
            self._boxes[sid] = box
            self._thread_boxes[key] = sid
        return sid

    def get(self, sandbox_id):
        with self._lock:
            return self._boxes.get(sandbox_id)

    def release(self, sandbox_id):
        with self._lock:
            box = self._boxes.pop(sandbox_id, None)
            for key, value in list(self._thread_boxes.items()):
                if value == sandbox_id:
                    del self._thread_boxes[key]
            if box is not None:
                self._warm_pool[sandbox_id] = (box, time.monotonic())

    def shutdown(self):
        pass


provider = DemoProvider()
sandbox_id = provider.acquire("t1", user_id="u1")
box = provider.get(sandbox_id)
print(sandbox_id, box.execute_command("echo hi"), box.execute_command("echo hi", env={"A": "1"}))
provider.release(sandbox_id)
print("warm:", list(provider._warm_pool))
```

实测输出：

```text
8294997b3cb95133 ran: echo hi ran: echo hi
warm: ['8294997b3cb95133']
```

#### 5.3 开发步骤清单

1. **建包与继承**：实现 `Sandbox` 子类（如 `MyCloudSandbox`）和 `SandboxProvider` 子类（如 `MyCloudProvider`）。
2. **读配置**：从 `get_app_config().sandbox` 读通用字段与自定义字段（`SandboxConfig` 的 `extra="allow"` 会保留未知字段，用 `getattr(sandbox_config, "my_key", default)` 读取）；`$VAR` 已在配置加载阶段解析，不要再二次展开。
3. **身份与 ID**：用 `derive_sandbox_scope_token(user_id=..., thread_id=...)` 生成确定性 sandbox ID；用 `(user_id, thread_id)` 建索引；注意 `thread_id` 可能为 `None`（直接 `acquire()` 调用）。
4. **路径约定**：工具层只会把 `/mnt/user-data/{workspace,uploads,outputs}`、`/mnt/skills`、`/mnt/acp-workspace` 和配置的 `mounts` 映射到沙箱；报错信息要把内部主机路径翻译回虚拟路径，不能让模型看到宿主机路径；所有文件操作拒绝越界/路径穿越。
5. **错误与返回契约**：
   - `download_file` 必须支持并执行 `max_bytes`，边读边限制，不要读完再判断；
   - 读失败返回文本时用 `ReadFailureText` 并声明 `marks_read_failures = True`；
   - `list_dir`/`glob`/`grep` 失败必须抛异常，不能返回空列表；
   - 命令退出码已知时返回 `CommandOutput(text, exit_code)`。
6. **并发与非阻塞**：
   - `acquire` 按 scope 用 `AcquireSerializer` 串行；不要在持锁时做网络/容器 I/O；
   - `get`、`get_scoped` 只能读内存；
   - 阻塞的 `acquire_async`/release 用 `run_sync_lifecycle_operation` 或 `asyncio.to_thread`；取消时不能让后台线程在外部租约释放后还在写状态。
7. **生命周期**：
   - `release()` 默认语义是“归还到预热池”，不是立刻销毁；继承 `WarmPoolLifecycleMixin` 即可获得 `replicas` 淘汰和 `idle_timeout` 回收；
   - `shutdown()` 幂等、关闭准入（`_shutdown_called`）、清理线程与所有实例，失败后可重试；可 `atexit.register(self.shutdown)`，但注意 Gateway 已声明宿主接管时不要自己装信号处理器；
   - `reset()` 只清实例状态，不要把远端资源变成无人管的孤儿（放进预热池或交给 `shutdown`）。
8. **安全**：
   - 所有子进程/容器启动环境变量走 `build_sandbox_env()`（剥离继承凭据）；
   - `execute_command` 的 `env` 用 `_validate_extra_env` 校验键名；
   - 不要把密钥写日志；网络出站策略只由受信任的代理/服务端执行。
9. **技能同步**：
   - 若远端没有共享 Gateway 文件系统（`uses_thread_data_mounts = False`），实现 `sync_agent_skills` 上传技能视图，并实现 `delete_thread_upload` / `delete_thread_storage`（按需），否则模型看不到技能。
   - 若支持受限子 agent 的技能隔离，声明 `supports_agent_skill_isolation = True` 并按需实现 `supports_lazy_agent_skill_isolation`。
10. **外部 provider 的隔离能力声明**：未在 `catalog.py` 注册的外部类路径，需在 `SandboxProvider` 子类上显式声明：
    ```python
    class MyCloudProvider(SandboxProvider):
        supports_isolated_bash = True   # 或 False；不声明会打过渡警告，未来版本 fail-closed
    ```
    `supports_isolated_bash=False` 会让 `bash` 工具被禁用（fail-closed）；不要在 provider 内悄悄执行未经隔离的宿主机命令。

#### 5.4 配置接入

外部包安装到 Gateway 的 Python 环境后（`pip install` / `uv add` / 自定义镜像），在 `config.yaml` 中：

```yaml
sandbox:
  use: my_cloud_sandbox.provider:MyCloudProvider   # 独立包无需改 catalog
  replicas: 3
  idle_timeout: 600
  environment:
    MY_TOKEN: $MY_TOKEN
  # 自定义字段（extra="allow"）：
  # api_key: $MY_CLOUD_API_KEY
  # region: ap-southeast-1
```

- 未注册的自定义 class path 也会被 `resolve_sandbox_factory_path` 原样放行；但 `make docker-start`、`doctor.py` 等脚本的 provider 识别、prewarm/lark-cli 检测可能不认它（按需在脚本白名单或直接使用完整类路径）。
- 修改 `sandbox.use` 后必须重启 Gateway。

#### 5.5 如果要进主仓库（in-tree）

除上述实现外还需：
1. 建目录 `deerflow/community/<name>/`（`provider.py` + `sandbox.py` + `__init__.py` + `README.md`，有独有陷阱时加 `AGENTS.md`）。
2. 在 `deerflow/sandbox/catalog.py` 的 `_BUILTIN_SANDBOX_DESCRIPTORS` 里加 `SandboxProviderDescriptor`（id、display_name、factory、aliases、resolve_capabilities），必要时新增 `SandboxCapabilities` 解析函数。
3. 在 `backend/packages/harness/pyproject.toml` 增加 optional extra（如 `mycloud = ["mycloud-sdk>=1.0"]`），并懒加载 SDK，保证未安装时其他 provider 不受影响。
4. 在现有测试套件的对应模块补充测试（`backend/tests/`，`-k "<provider name>"`），跑 `make test` 和 `make test-blocking-io`；本地 provider 查找不得在事件循环上做阻塞 I/O。
5. 更新 `config.example.yaml` 的注释示例与 `backend/docs/CONFIGURATION.md` / `docs/guide/sandbox.md`。
6. 遵循 `deerflow/sandbox/AGENTS.md` 的所有约束（身份、租约、shutdown、安全、路径、错误文本等）。

### 6. 常见陷阱

- `get()` 里做健康检查/网络请求 → 它在事件循环热路径上，应放 `check_cached_sandbox` 或 acquire 路径。
- `get_scoped` 未实现 → 默认返回 `None` 是 fail-closed 行为，不会错用别家沙箱，但会多一次 acquire；实现时要先校验 `(user_id, thread_id)`。
- 持大锁做 I/O → 同一 Gateway 其他线程/其他线程会话全部卡住。
- `release()` 里直接删沙箱 → 失去预热复用；且要确认是“最后一个持有者”调用（租约管理器保证），不要自己再计数。
- 忘记 `shutdown()` 停掉后台线程/清理容器 → 进程退出泄漏资源；shutdown 失败要保留可重试状态。
- `download_file` 忽略 `max_bytes` → 图片/大文件内存风险；工具层会传该参数。
- 返回 `"Error: ..."` 纯字符串当读失败 → `str_replace` 等工具无法区分内容与错误，需用 `ReadFailureText` + `marks_read_failures`。
- 误以为 `config.yaml` 改了立即生效 → provider 是进程级单例，需重启 Gateway。
