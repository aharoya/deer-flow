# 002 - DeerFlow 本地二次开发环境配置指南

> 本文整理 deer-flow 在本机（Windows + PowerShell + miniconda）进行本地包安装、环境配置、IDE 配置与日常二次开发的完整步骤。整理日期：2026-12-22。

## 1. 项目结构与服务拓扑

| 路径 | 内容 | 语言/工具 |
| --- | --- | --- |
| [`backend/packages/harness/`](../backend/packages/harness/) | `deerflow-harness`，导入名 `deerflow.*`，agent 框架 | Python / uv |
| [`backend/packages/extension-api/`](../backend/packages/extension-api/) | `deerflow-extension-api`，公开扩展契约 | Python / uv |
| [`backend/app/`](../backend/app/) | Gateway（FastAPI）与 IM channels，导入名 `app.*` | Python / uv |
| [`frontend/`](../frontend/) | Next.js 前端 | Node / pnpm |
| [`docker/`](../docker/)、[`deploy/helm/`](../deploy/helm/) | Compose、nginx、provisioner、Helm | Docker |
| [`skills/public/`](../skills/public/)、[`skills/custom/`](../skills/custom/) | 技能 | — |
| [`contracts/`](../contracts/) | 跨组件 JSON 契约 | — |

服务拓扑（本地开发）：

| 服务 | 端口 | 角色 |
| --- | --- | --- |
| Nginx | 2026 | 唯一入口，浏览器访问 `http://localhost:2026` |
| Gateway | 8001 | FastAPI REST API + 内嵌 agent runtime |
| Frontend | 3000 | Next.js Web 界面 |
| Provisioner | 8002 | 可选，仅 provisioner 或 Kubernetes sandbox 使用 |

Nginx 提供前端静态/代理，把 `/api/*` 转发给 Gateway，并把 `/api/langgraph/*` 改写为 Gateway 的原生路由。

## 2. 本机环境现状（2026-12-22 核查）

| 项目 | 现状 | 结论 |
| --- | --- | --- |
| 系统 | Windows 11 Pro 10.0.26100，PowerShell 7+ | — |
| conda | `base`（3.12.9）、`py312`（3.12.15）、`python311`（3.11.11，当前默认） | 用 `py312` 提供 Python 3.12 |
| uv | 0.8.2（`C:\Users\zhilong.zhang\.local\bin\uv.exe`） | 建议 `uv self update` |
| Node | v24.11.0（`D:\node-v24.11.0-win-x64\node.exe`） | 满足 `node >= 22` |
| pnpm | 全局 11.21.0 | 与 `packageManager: pnpm@10.26.2` 不一致，需对齐 |
| make | 已安装到 `py312`：`C:\Users\zhilong.zhang\.conda\envs\py312\Library\bin\make.exe`（GNU Make 4.4.1） | `conda activate py312` 后可用 |
| Git / Git Bash | 目前 `git` 来自 conda `python311\Library\mingw64\bin\git.exe`，**没有 Git for Windows 的 `bin\bash.exe`** | 仓库 `scripts/run-with-git-bash.cmd` 会找不到 Git Bash，建议安装 Git for Windows |
| `backend/.venv` | 不存在 | 需 `uv sync` 创建 |
| `frontend/node_modules` | 已存在（pnpm 安装过） | 对齐 pnpm 版本后建议重装 |
| `config.yaml` | 不存在 | 需 `make config` 生成 |
| 根目录未跟踪文件 | `node_modules/`、`package.json`、`package-lock.json` | 不属于仓库，建议删除，避免 IDE 解析到根目录版本 | 

## 3. 工具链准备

### 3.1 Git for Windows（建议安装）

仓库在 Windows 上通过 `scripts/run-with-git-bash.cmd` 把 `.sh` 脚本交给 Git for Windows 的 bash 执行（脚本会在 `git.exe` 所在目录向上寻找 `bin\bash.exe`）。当前 `git` 来自 conda，找不到 `bin\bash.exe`，会导致 `make dev`、`make config-upgrade`、`make setup-sandbox`、`make up` 等目标失败。

```powershell
winget install --id Git.Git -e
```

安装后确认 `where.exe git` 优先指向 `C:\Program Files\Git\cmd\git.exe`，且存在 `C:\Program Files\Git\bin\bash.exe`。如 PATH 顺序不对，把 `C:\Program Files\Git\cmd` 放到 PATH 前面。安装 Git Bash 后可用它作为执行 `make` 的终端。

### 3.2 make

已安装在 conda `py312`：

```powershell
conda activate py312
make --version          # GNU Make 4.4.1
```

不激活环境时也可以临时加入 PATH：

```powershell
$env:Path = "C:\Users\zhilong.zhang\.conda\envs\py312\Library\bin;$env:Path"
```

### 3.3 pnpm 对齐 10.26.2

`frontend/package.json` 的 `packageManager` 固定为 `pnpm@10.26.2`，`scripts/pnpm.py` 检测到本机 pnpm 版本不一致时：有 Corepack 则走 Corepack，没有则直接报错退出。

```powershell
# 方式 A：Corepack（仓库脚本支持该回退）
corepack enable
corepack prepare pnpm@10.26.2 --activate

# 方式 B：全局安装指定版本
npm i -g pnpm@10.26.2

pnpm --version          # 应为 10.26.2
```

### 3.4 uv 升级

`backend/uv.lock` 的 lockfile revision 较新，而本机 uv 是 0.8.2，建议先升级，否则 `uv sync --locked` 可能因 lockfile 版本不兼容失败：

```powershell
uv self update
uv --version
```

## 4. 后端环境（Python / uv / conda）

### 4.1 为什么不要把 conda 环境直接当项目环境

仓库所有脚本、`Makefile`、CI 都通过 `uv run` 执行，默认使用 `backend/.venv`。如果把依赖装进 conda 环境，会出现两套环境：命令行 `uv run` 用 `.venv`，IDE 用 conda，互相看不到对方装的包。正确做法是：**conda 只提供 Python 3.12 解释器，项目虚拟环境仍由 uv 创建在 `backend/.venv`。**

### 4.2 初始化后端虚拟环境

```powershell
conda activate py312
cd D:\projects\ideaProjects\deer-flow\backend
uv sync --locked --python C:\Users\zhilong.zhang\.conda\envs\py312\python.exe
```

`--python` 显式指定 conda 的 py312（3.12.15），避免 uv 去下载托管 Python。`backend/.python-version` 固定为 `3.12`，`requires-python = ">=3.12"`。

验证：

```powershell
.\.venv\Scripts\python.exe --version
uv run python -c "import deerflow, fastapi, uvicorn; print('ok')"
```

### 4.3 可选依赖（extras）

`backend/pyproject.toml` 定义了可选组：`postgres`、`redis`、`discord`、`buzz`、`monocle`、`ollama`、`browser`、`memory-zh`、`opensandbox`、`boxd`、`tenki`。需要时：

```powershell
cd backend
uv sync --locked --extra browser
uv sync --locked --extra memory-zh
```

注意：仓库规范建议从仓库根执行后端工具时用 `uv run --no-sync --project backend ...`，`--no-sync` 用于保留手动安装的 extras（`--no-sync` 不会同步/卸载环境）。

### 4.4 配置 `config.yaml`

```powershell
cd D:\projects\ideaProjects\deer-flow
conda activate py312
make config          # 调用 python ./scripts/configure.py，从 config.example.yaml 生成
```

- `config.yaml`、`extensions_config.json` 被 `.gitignore` 忽略，不要提交。
- 在 `config.yaml` 的 `models` 下至少配置一个模型和对应 API Key 环境变量（如 `$OPENAI_API_KEY`）。
- 不要从 `.env.example` 直接复制生产配置；本地仅按需创建 `.env`。

## 5. 前端环境（Node / pnpm）

```powershell
cd D:\projects\ideaProjects\deer-flow\frontend
pnpm install
pnpm check          # ESLint + tsc
pnpm test           # Rstest 单测
pnpm rstest run <pattern>   # 运行单个单测
```

环境变量：

- `frontend/.env` 中 `NEXT_PUBLIC_BACKEND_BASE_URL`、`NEXT_PUBLIC_LANGGRAPH_BASE_URL` **保持不设置**（`make dev` 和 Docker 通过 nginx 转发）。
- 仅当需要直连 Gateway 时才设置。
- 其他主机访问开发服务器需设置 `DEER_FLOW_DEV_ALLOWED_ORIGINS`，否则 `/_next/*` 返回 403，页面不 hydrate、登录看起来失效。
- Windows 上 `pnpm dev` 绑定 `127.0.0.1`（Hyper-V 端口保留会导致通配绑定失败）；局域网访问才用 `pnpm dev -- --hostname 0.0.0.0`。

清理根目录误装的 npm 产物（确认后执行）：

```powershell
Remove-Item -Recurse -Force D:\projects\ideaProjects\deer-flow\node_modules
Remove-Item -Force D:\projects\ideaProjects\deer-flow\package.json, D:\projects\ideaProjects\deer-flow\package-lock.json
```

## 6. IDE 配置

### 6.1 后端（PyCharm / IntelliJ IDEA Python 插件）

1. **Python Interpreter**：Add Interpreter → Existing environment → `D:\projects\ideaProjects\deer-flow\backend\.venv\Scripts\python.exe`（不要选 conda 的 py312）。
2. **Content Root / Source Roots**：
   - `backend` 设为模块/content root
   - Sources Root：`backend/app`、`backend/packages/harness/deerflow`、`backend/packages/extension-api`
   - Excluded：`backend/.venv`、`backend/.deer-flow`、`backend/sandbox`
3. **Run Configuration 通用环境**：
   - Working directory：`backend`
   - `PYTHONPATH=.`
   - `PYTHONUTF8=1`
   - `PYTHONIOENCODING=utf-8`
4. **Ruff**：使用 `backend\ruff.toml`；executable 指向 `backend\.venv\Scripts\ruff.exe`；开启 format on save / organize imports（与 `backend/.vscode/settings.json` 一致）。
5. **pytest**：测试解释器用 `backend\.venv`，工作目录 `backend`，加 `PYTHONPATH=.`。
6. **Gateway 调试运行配置**（可选；推荐直接用 `make dev`）：
   - Module：`uvicorn`
   - Parameters：`app.gateway.app:app --host 127.0.0.1 --port 8001 --reload --reload-include=*.yaml --reload-include=.env --reload-exclude=*.pyc --reload-exclude=__pycache__ --reload-exclude=<backend\sandbox> --reload-exclude=<backend\.deer-flow>`
   - Environment：`DEER_FLOW_HOME=<backend\.deer-flow>`，其余同上
   - 必须排除 `DEER_FLOW_HOME` 和 `backend/sandbox`，否则 agent 运行写入文件会触发 uvicorn 重启。
   - 或使用仓库自带调试入口 `backend/debug.py`（`deer-flow.code-workspace` 中有现成的 debugpy launch 配置可参考）。

### 6.2 前端（WebStorm / IntelliJ / VS Code）

1. **Node.js**：`D:\node-v24.11.0-win-x64\node.exe`。
2. **Package manager**：pnpm（指向 pnpm.cmd 或 corepack 提供的 pnpm，版本 10.26.2）。
3. **TypeScript**：选择 workspace 版本 `frontend\node_modules\typescript`。
4. **ESLint**：`frontend\eslint.config.js`；**Prettier**：`frontend\prettier.config.js`。
5. **Run Configuration**：npm script `dev`，工作目录 `frontend`，包管理器 pnpm。
6. **VS Code**：仓库根有 [`deer-flow.code-workspace`](../deer-flow.code-workspace)，内置 TS SDK 路径、Python 环境和 `Debug Lead Agent` launch 配置；后端 `.vscode/settings.json` 已配置 Ruff 保存时格式化；扩展推荐见 `backend/.vscode/extensions.json`。

## 7. 启动与停止

```bash
# 在 Git Bash 中执行（Windows 本地流程要求）
cd /d/projects/ideaProjects/deer-flow
make config          # 首次生成 config.yaml
make check           # 检查 Node 22+、pnpm、uv、nginx 等
make install         # 后端 uv sync --locked + 前端 pnpm install + pre-commit hook
make dev             # 启动 Gateway + Frontend + Nginx，访问 http://localhost:2026
```

- 日志：`logs/gateway.log`、`logs/frontend.log`。
- 停止：`make stop`。
- 后台启动：`make dev-daemon`。
- Gateway 冷启动超时：`DEER_FLOW_GATEWAY_STARTUP_TIMEOUT=240 make dev`（或在根 `.env` 设置）。
- `make install` 不会创建 `config.yaml`、不会拉取 sandbox 镜像（`make setup-sandbox`）、不会启动服务。
- 无 `make` 时的等价手动步骤：

```powershell
cd backend; uv sync --locked --python C:\Users\zhilong.zhang\.conda\envs\py312\python.exe
cd ..\frontend; pnpm install
uv tool install pre-commit
uv tool run pre-commit install --overwrite
```

## 8. 日常二次开发命令

### 后端

```bash
cd backend
make test               # 离线测试（8 分片并行）
make test-blocking-io   # 严格阻塞 I/O 测试
make test-bundled-extensions
make lint               # uv run ruff check . && ruff format --check .
make format             # ruff check --fix + ruff format
make migrate-rev MSG="add foo column to runs"   # 生成 alembic migration
make test-live          # 调用真实 API，需 DEER_FLOW_RUN_LIVE_TESTS=1
python -m pytest tests/path/test_x.py::test_name -q   # 单个测试
```

从仓库根执行后端工具：

```bash
uv run --no-sync --project backend python backend/scripts/xxx.py
```

### 前端

```bash
cd frontend
pnpm check              # ESLint + TypeScript，提交前必跑
pnpm test               # Rstest
pnpm rstest run <pattern>
pnpm lint
pnpm format
pnpm test:e2e           # Playwright + Chromium
```

### pre-commit hooks

`make install` 会执行 `uv tool install pre-commit` 与 `uv tool run pre-commit install --overwrite`，写入 `.git/hooks/pre-commit`。提交时按 `.pre-commit-config.yaml` 运行：后端 ruff check/format、`uv lock --check`，前端 eslint/prettier。hook 中使用了 `bash -c ...`，需要 PATH 中的 `bash` 可正常执行（安装 Git for Windows 后更稳）。

## 9. 二次开发关键约束

- **harness 不导入 `app`**：`app.*` 可导入 `deerflow.*`，反向禁止；`backend/tests/test_harness_boundary.py` 在 CI 校验。
- **启动 Gateway 用 `make dev` 或 `make gateway`**：不要裸跑 `uvicorn --reload`。
- **配置不提交**：`config.yaml`、`extensions_config.json` 被 gitignore；`extensions_config.json` 可由 API 写入，`plugins:` 只放 `config.yaml` 且由运维控制。
- **版本字段保持一致**：`backend/pyproject.toml`、`backend/packages/harness/pyproject.toml`、`frontend/package.json`、`deploy/helm/deer-flow/Chart.yaml` 的 `version`/`appVersion` 要一致；用 `scripts/bump_version.sh <ver>` 与 `scripts/verify_versions.sh <ver>`。
- **测试落位**：行为变更的回归用例放进所属模块已有测试套件，不新开「一修一文件」。
- **Windows 测试**：POSIX-only 测试 marker 要用 `os.name` 保护，Windows 会收集同一批测试文件。
- **扩展开发**：新扩展优先独立仓库，不在主仓库新增扩展包；扩展通过 `config.yaml` 的 `plugins:` 加载，变更后需重启 Gateway。
- **Git 提交**：只 `git add` 本次改动的明确路径，禁止 `git add -A` / `git commit -a`。

## 10. 故障排查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `make` 不是可识别的命令 | 未激活 py312 或 PATH 无 make | `conda activate py312`，或把 `...\envs\py312\Library\bin` 加入 PATH |
| `Could not locate Git for Windows Bash` | 当前 git 来自 conda，没有 `bin\bash.exe` | 安装 Git for Windows（`winget install Git.Git`），确保 `git` 指向 `C:\Program Files\Git\cmd\git.exe` |
| `uv sync --locked` 报 lockfile 需更新 | uv 版本过旧 | `uv self update` |
| `--locked` 提示索引不匹配 | 使用了镜像源（如清华源） | 贡献代码保持默认 PyPI 索引；镜像需重建 lock，用 `--locked` 前先确认 |
| `pnpm.py` 报 pnpm 版本不匹配 | 本机 pnpm 11.21.0，非 pin 的 10.26.2 | `corepack enable && corepack prepare pnpm@10.26.2 --activate`，或 `npm i -g pnpm@10.26.2` |
| 后端依赖装到 conda py312 里了 | 误用 `pip install` 或直接选 conda 解释器 | 改用 `uv sync` 生成 `backend/.venv`，IDE 指向 `.venv\Scripts\python.exe` |
| 前端页面能打开但不 hydrate / 登录无反应 | 非 localhost 访问未配 `DEER_FLOW_DEV_ALLOWED_ORIGINS` | 开发模式设置该变量（逗号分隔主机名） |
| Gateway 运行中被重启 | 裸 `uvicorn --reload` 未排除 `DEER_FLOW_HOME` / `sandbox` | 用 `make dev` 或补齐 `--reload-exclude` |
| Windows 端口绑定失败 | Hyper-V 保留端口导致通配绑定失败 | 保持绑定 `127.0.0.1` |
| `pre-commit` 提交时找不到 `bash` | PATH 中 bash 不可用或指向 conda MSYS bash | 安装 Git for Windows，把 Git `bin` 放在 PATH 前部 |
| 根目录解析到错误的 `@langchain/*` | 根目录误运行 npm install 产生未跟踪 `node_modules`/`package.json` | 删除根目录这三项，依赖只在 `frontend/` 用 pnpm 安装 |

## 11. 参考资料

- [AGENTS.md](../AGENTS.md)：仓库总则、服务拓扑、常用命令
- [backend/AGENTS.md](../backend/AGENTS.md)：后端验证命令与规则
- [frontend/AGENTS.md](../frontend/AGENTS.md)：前端验证命令、环境变量约定
- [docs/guide/deployment.md](../docs/guide/deployment.md)：本地/ Docker 部署、Windows 说明
- [Makefile](../Makefile)、[backend/Makefile](../backend/Makefile)：所有 make 目标
- [scripts/pnpm.py](../scripts/pnpm.py)：pnpm 版本校验与 Corepack 回退逻辑
- [Makefile 学习笔记](001-makefile-入门与实战.md)

## 补充（2026-12-22）：换清华源后 `make install` 报 lockfile needs to be updated

### 报错现象

把 `backend/pyproject.toml` 的 `[tool.uv] index-url` 改为清华源后再次执行 `make install`：

```text
(python311) PS D:\projects\ideaProjects\deer-flow> make install
"Installing backend dependencies..."
Resolved 258 packages in 2m 07s
The lockfile at `uv.lock` needs to be updated, but `--locked` was provided. To update the lockfile, run `uv lock`.
make: *** [Makefile:108: install] Error 1
```

### 报错原因

这不是网速超时，而是 `--locked` 机制挡下的：

- `make install` 执行的是 `cd backend && uv sync --locked`（`Makefile:108`）。
- `uv.lock` 里每个包都记录了来源索引：共 255 处 `source = { registry = "https://pypi.org/simple" }`，下载 URL 也都指向 `files.pythonhosted.org`。
- 把 `backend/pyproject.toml` 的 `[tool.uv] index-url` 改成清华源后，uv 在解析后发现「当前配置和 lockfile 记录的索引不一致」，认为 lockfile 需要更新。
- 但 `--locked` 的含义是「lockfile 必须原样不改，否则报错退出」，所以它花 2 分钟解析完之后直接拒绝写入，报出上述错误。`backend/pyproject.toml` 的这处修改当时还在工作区里（`git diff` 可见）。

仓库文档 `docs/guide/deployment.md:59` 专门写过这个坑：lockfile 固定了 `pypi.org`，用镜像源时 `--locked` 必然失败；镜像只适合本地（需要同步改 lock），提交回上游要保持默认源。

实测：用 uv 0.8.2 执行 `uv lock` 会把 255 个来源改为清华源，但顺带把 lockfile 的 `revision = 5` 降级成了 `revision = 2`（因为 uv 0.8.2 太旧）。之后已把 `uv.lock` 恢复原样，工作区只剩对 `pyproject.toml` 的那一处修改。

### 解决方案

#### 方案 A：本地开发用镜像，重新生成 lock（推荐，记得别提交）

```powershell
# 1. 升级 uv（0.8.2 太旧，会把 lock revision 降级）
conda activate py312
pip install -U uv -i https://pypi.tuna.tsinghua.edu.cn/simple
uv --version

# 2. 用清华源重新锁定（只影响本地 uv.lock）
cd D:\projects\ideaProjects\deer-flow\backend
uv lock

# 3. 回到仓库根，设置后续步骤的镜像，再安装
cd ..
$env:UV_DEFAULT_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"    # uv tool install pre-commit 走清华源
$env:COREPACK_NPM_REGISTRY = "https://registry.npmmirror.com"         # corepack 下载 pnpm 10.26.2 走淘宝源
$env:npm_config_registry = "https://registry.npmmirror.com"          # pnpm install 走淘宝源
make install
```

说明：

- 第 2 步之后 `uv.lock` 的 registry 和 wheel URL 都会指向清华源，`uv sync --locked` 就与 `pyproject.toml` 一致了。
- 第 3 步的 `UV_DEFAULT_INDEX` 是为了让 `make install` 里不在项目目录执行的 `uv tool install pre-commit` 也走镜像；前端 `scripts/pnpm.py` 检测到本机 pnpm 11.21.0 与 pin 的 10.26.2 不一致，会回退到 Corepack，所以给 Corepack 和 pnpm 都配了镜像。
- **不要提交这两个文件的镜像改动**：`backend/pyproject.toml`（已改）和 `backend/uv.lock`（重新 lock 后会变）。准备提 PR / 给上游代码前还原：

```powershell
git checkout -- backend/pyproject.toml backend/uv.lock
```

- 还原后 `backend/.venv` 里已经装好的包仍在，后续 `uv run --locked` 一般不会重新下载；如果某次拉代码后 lock 变了，再按 A 走一遍即可。
- 用新版 uv 执行 `uv lock` 时 diff 仍然会很多（每个包的 URL 换源），但 revision 会保持 5，不会降级格式。

#### 方案 B：保持仓库干净，不改 lock

```powershell
git checkout -- backend/pyproject.toml   # 恢复 pypi.org
```

然后通过代理/稳定的网络访问 PyPI，或调大 uv 超时后重试：

```powershell
$env:UV_HTTP_TIMEOUT = "300"
make install
```

这条路线不需要改任何跟踪文件，但网络慢时下载仍然慢；如果 PyPI 不通，就只能走方案 A。

### 一句话总结

`--locked` 要求「pyproject 的索引配置」和「uv.lock 里记录的索引」一致；换镜像源就必须像方案 A 那样重新 `uv lock`（本地用，提交前还原），不能只改 `pyproject.toml` 一个文件。

### 补充说明

- **`--locked` 与 `--frozen` 的区别**：`--locked` 会校验 lockfile 与 `pyproject.toml`/uv 配置一致，不一致就报错且不写文件；`--frozen` 跳过校验直接按现有 lockfile 安装，但 lockfile 里记录的下载 URL 仍是 `files.pythonhosted.org`，所以换镜像源时 `--frozen` 并不会让下载走清华源，只是绕过了报错。
- **为什么换索引会触发 lock 失效**：uv 的 lockfile 记录了每个包解析时的 registry 和具体 wheel/sdist 的 URL + hash，索引是锁文件内容的一部分；配置里的 `index-url` 是解析输入之一，输入变了，uv 认为旧 lock 不可信。
- **为什么 `uv lock` 会把 revision 降级**：`revision` 是 lockfile 格式版本，新版 uv 写新 revision，旧版 uv 只认识旧格式，重写时按自己支持的格式输出。所以改 lock 前先升级 uv，避免降级格式导致后续 CI/同事的新版 uv 再改一次。
- **`UV_DEFAULT_INDEX`、`UV_INDEX_URL` 与 `[tool.uv] index-url`**：三者都是指定默认索引，`index-url` 是 pyproject 写法（旧写法，推荐 `[[tool.uv.index]]` + `default = true`），`UV_DEFAULT_INDEX` 是环境变量（uv 0.8.2 已支持，`--help` 里可见 `[env: UV_DEFAULT_INDEX=]`），`UV_INDEX_URL` 是废弃别名。
- **镜像环境变量的作用范围**：在 PowerShell 里 `$env:XXX = ...` 只对当前会话及其子进程生效，`make install` 拉起的 `uv`、`python scripts/pnpm.py`、`corepack pnpm`、`pnpm` 都会继承；新开终端需重新设置，或写进 PowerShell 配置文件。
- **淘宝 npm 镜像的几个环境变量**：`COREPACK_NPM_REGISTRY` 控制 Corepack 下载 pnpm 本体；`npm_config_registry` 控制 pnpm/npm 安装项目依赖；也可以执行 `pnpm config set registry https://registry.npmmirror.com` 持久化到用户配置。
- **`uv lock` 本身不会下载安装包**：它只解析元数据并生成 lockfile；真正下载发生在 `uv sync`。因此方案 A 第 2 步很快（缓存命中时约 1–10 秒），耗时主要在 `make install` 的 sync 阶段。
- **截图/错误行号**：`make: *** [Makefile:108: install] Error 1` 中 `Makefile:108` 对应 `cd backend && uv sync --locked` 这一行，说明失败在第一个阶段，前端和 pre-commit 阶段还没执行。

## 补充（2026-12-22）：启动、热重载与二次开发能力清单

### 一、启动前确认与本地启动方式

环境配好之后可以启动。用 `make dev` 启动；日常改代码时，本地开发模式下的 Gateway 和前端都带有热重载（HMR），但有几类改动需要手动重启或重新安装依赖。

#### 1. 启动前确认清单

```powershell
conda activate py312
cd D:\projects\ideaProjects\deer-flow

# 1) 配置文件必须存在，且 config.yaml 里至少配了一个可用模型和 API Key
Test-Path config.yaml          # 没有就执行 make config

# 2) 依赖已安装
make check
make install                   # 成功后 backend/.venv、frontend/node_modules、pre-commit 就绪

# 3) Windows 上建议安装 Git for Windows（serve.sh 通过 Git Bash 执行）
winget install --id Git.Git -e
```

#### 2. 本地启动方式

推荐在 Git Bash 中执行（`Makefile` 在 Windows 下通过 `run-with-git-bash.cmd` 调 `scripts/serve.sh`）：

```bash
cd /d/projects/ideaProjects/deer-flow
make dev
```

`make dev` 实际做两件事：`python ./scripts/check.py` 检查依赖，然后 `scripts/serve.sh --dev` 依次启动三个服务：

| 服务 | 端口 | 启动命令（`serve.sh` 内） |
| --- | --- | --- |
| Gateway | 8001 | `cd backend && PYTHONPATH=. uv run --no-sync uvicorn app.gateway.app:app --host 127.0.0.1 --port 8001 --reload --reload-include=*.yaml --reload-include=.env --reload-exclude=...sandbox --reload-exclude=...DEER_FLOW_HOME` |
| Frontend | 3000 | `pnpm run dev --hostname 127.0.0.1`（Next.js dev server） |
| Nginx | 2026 | `nginx -g 'daemon off;' -c <local conf>` |

- 浏览器访问：`http://localhost:2026`（唯一入口，Nginx 代理 `/api/*` 和 `/api/langgraph/*`）
- 日志：`logs/gateway.log`、`logs/frontend.log`、`logs/nginx.log`
- 停止：前台按 `Ctrl+C`，或在另一个终端执行 `make stop`
- 后台运行：`make dev-daemon`
- 重启：`make stop && make dev`，或 Git Bash 中 `bash ./scripts/serve.sh --restart --dev`
- 首次启动等待 Gateway 端口最多 30 秒；慢机器可设 `DEER_FLOW_GATEWAY_STARTUP_TIMEOUT=240 make dev`

#### 3. 改代码之后是否需要手动重启？

本地开发模式（`--dev`）下多数改动会自动生效：

| 你改了什么 | 是否自动生效 | 说明 / 需要做什么 |
| --- | --- | --- |
| `backend/**/*.py`（含 `packages/harness/deerflow`） | ✅ 自动重载 | uvicorn `--reload` 监听 backend 目录，保存后 worker 自动重启；看 `logs/gateway.log` 出现 `Application startup complete` 即可 |
| `frontend/src/**/*.{ts,tsx,css}` | ✅ HMR | Next.js dev server 热更新，浏览器即时刷新 |
| `config.yaml`、backend 下 `.yaml` / `.env` | ✅ 自动 | 在 uvicorn reload 监听范围内；此外 `get_app_config()` 每次请求也会按文件内容签名自动 reload |
| `backend/.deer-flow`、`backend/sandbox` 下的文件 | 不应触发重载 | `serve.sh` 特意排除了这两个目录，否则 agent 运行时写 Python 文件会导致 Gateway 反复重启——这也是必须用 `make dev` 而不能裸跑 `uvicorn --reload` 的原因 |
| 安装 Python 新依赖 / 改 `pyproject.toml`、`uv.lock` | ❌ 需手动 | `cd backend && uv sync --locked`（或 `make install`），然后重启。`serve.sh` 用 `uv run --no-sync`，不会自动装新依赖 |
| 安装前端新依赖 / 改 `package.json` | ❌ 需手动 | `cd frontend && pnpm install`，然后重启前端（`make stop && make dev`） |
| 修改 `frontend/.env`、`next.config.js` | ❌ 需手动 | 重启前端：`make stop && make dev` |
| 修改根目录 `.env` | ⚠️ 建议手动重启 | 根 `.env` 由 `serve.sh` 启动时解析导出，改完最稳妥是 `make stop && make dev`（或 `make dev-daemon` 重启） |
| 改 `nginx` 配置 / `docker/nginx/*.conf` | ❌ 需手动 | 重启 Nginx（`make stop && make dev`） |
| 改数据库模型并新增 migration | ❌ 需跳过/重启 | Gateway 启动时 `bootstrap_schema` 自动跑 Alembic；生成 revision 用 `make migrate-rev MSG="..."`，之后重启 Gateway |
| 安装/升级/启停扩展（`plugins:` / `make extension-install`） | ❌ 必须重启 Gateway | 扩展只在启动时加载；改 `config.yaml` 的 `plugins:` 或执行扩展管理命令后重启 Gateway |
| 改 `.py` 时正好有 agent run 在执行 | ⚠️ 会中断当前 run | 热重载会重启 worker，正在跑的 turn 会被打断；调试核心逻辑时尽量在空闲时改，或只跑单测 |

结论：**改业务 Python 代码和前端页面代码，保存后基本不用手动重启**；改依赖、配置里的启动期字段、扩展、nginx、前端环境变量时，用 `make stop && make dev` 做一次完整重启最可靠。

#### 4. 只启动部分服务（可选）

- 只调后端：`cd backend && make dev`（或 `make -C backend dev`，Git Bash 下），等价于带 reload 排除项的 uvicorn；Gateway 地址 `http://localhost:8001`，此时前端可以单独跑或直连 8001。
- 只调前端：`cd frontend && pnpm dev --hostname 127.0.0.1`（需后端已启动；不设 `NEXT_PUBLIC_*` 时通过 SSR/rewrites 访问 8001）。
- 完整前端调试与真实接口联调仍推荐 `make dev` + 访问 2026，这样路由、cookie、SSE 行为和生产一致。

#### 5. 验证“最新逻辑已加载”

1. 改完 Python 后看 `logs/gateway.log` 是否有 reload/startup 日志：
   ```powershell
   Get-Content logs\gateway.log -Tail 30 -Wait
   ```
2. 或在浏览器/接口上触发对应功能；必要时 `make stop && make dev` 做干净重启排除热重载遗漏。
3. 每次提交前按规范验证：`cd backend && make test && make test-blocking-io && make format`；`cd frontend && pnpm check && pnpm test`。

### 二、从二次开发角度还需要熟悉或掌握的内容

启动只是第一步。要具备稳定二次开发能力，建议按下面这张能力清单逐项补齐（每项给出入口和「掌握标准」）。

#### 1. 二次开发五条路线与选择原则

仓库总纲（[AGENTS.md](../AGENTS.md)）规定：**先评估能否做成 extension，core 只放 bug 修复和 agent loop、memory、context compaction、auth 等核心变更**。

| 路线 | 能做什么 | 主要入口 | 掌握标准 |
| --- | --- | --- | --- |
| 配置与 Skill（改得最少） | 加模型、工具开关、MCP、自定义 Skill、自定义 Agent 指令 | `config.yaml`、`skills/custom/`、`docs/guide/configuration.md`、`docs/guide/skills-and-tools.md` | 能不改源码完成一个新 Skill 和新模型/工具的接入 |
| 独立扩展（推荐优先） | 新工具、新后端路由、新 UI 插件、知识源、工作流 | `backend/packages/extension-api/`、`examples/README.md`、`examples/deerflow-extension-example`、`examples/deerflow-extension-bookmarks` | 能独立仓库开发扩展并通过 `check_extension.py`，本地安装后生效 |
| Agent 核心（harness） | middleware、prompt、工具、subagent、memory、runtime | `backend/packages/harness/deerflow/`、`docs/ARCHITECTURE.md`、`backend/docs/ARCHITECTURE.md` | 能沿一次 run 讲清入口→组装→middleware→模型/工具→流式输出，并写回归测试 |
| Gateway / IM 渠道 | REST API、鉴权、run 生命周期、飞书/Slack/Telegram 等渠道 | `backend/app/gateway/`、`backend/app/channels/`、`backend/docs/API.md`（实际路由定义以 `backend/app/gateway/routers/` 和 `/docs` OpenAPI 为准） | 能把一个新路由或一个渠道接入做完整并满足信任边界 |
| 前端 | 聊天界面、工作区、设置、Capability Center、插件 UI | `frontend/src/`、`frontend/src/AGENTS.md`、`frontend/DESIGN.md`、`docs/capability-center.md`、`docs/full-stack-plugins.md` | 能完成一个带逻辑测试和 DOM 测试的小功能 |

#### 2. 必须理解的核心架构与运行时概念

- **服务拓扑与路由**：Nginx 2026 唯一入口；`/api/langgraph/*` → Gateway 的 LangGraph 兼容运行时；`/api/*` → REST；其余 → Frontend 3000；Gateway 内嵌 runtime（`run_agent` + `RunManager` + `StreamBridge`）。读 [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md)、[backend/docs/ARCHITECTURE.md](../backend/docs/ARCHITECTURE.md)。
- **harness / app 严格分层**：`app.*` 可 import `deerflow.*`，反之禁止，CI 用 `backend/tests/test_harness_boundary.py` 强制；单独发布的 `deerflow-harness` 是整个 agent 框架。
- **Agent 组装主线**：`app.gateway.routers`（run 请求）→ `runtime/runs`（准入/worker/lease）→ `run_agent()` → `assemble_lead_agent()` → `build_middlewares()` 中间件链 → 模型（`models/`）+ 工具（`tools/`）+ sandbox（`sandbox/`）→ SSE 事件（`stream_bridge`）→ 前端消费。对应文档：`backend/docs/STREAMING.md`、`RUN_EVENT_STREAM.md`、`RUN_INTERACTION_POLICY.md`、`THREAD_LIFECYCLE.md`、`middleware-execution-flow.md`。
- **ThreadState 与 reducer**：`agents/lead_agent/thread_state.py`，`merge_message_writes`、goal 保留、终态不降级等 reducer 规则不能随意改为覆盖。
- **Thread 数据目录布局**：`DEER_FLOW_HOME`（本地默认 `backend/.deer-flow`）下按 `threads/{thread_id}/` 隔离 workspace/uploads/outputs；sandbox 虚拟路径 `/mnt/user-data/...`、`/mnt/skills`。
- **Sandbox 两种常见模式**：`LocalSandboxProvider`（本机文件操作，默认；bash 默认关闭）与 `AioSandboxProvider`（Docker 隔离，需 `make setup-sandbox` 拉镜像）；理解 provider 抽象、lease 和虚拟路径映射。
- **Subagent 机制**：`task`（内存执行）与 `batch_task`（持久化批处理 + lease worker）；验收在代码中判定（`acceptance_checks.py`），不是信任子代理自述。读 `docs/guide/subagents.md`、`backend/docs/BATCH_CONTINUATION.md`。
- **Memory 与上下文**：`memory.injection_enabled`、动态上下文（`DynamicContextMiddleware`）、压缩（`SUMMARIZATION`、`context_compaction`）、任务笔记与历史检索（`task_continuity`）、goal 状态。读 `docs/guide/context.md`、`docs/guide/memory.md`。
- **Checkpoint / 持久化 / 迁移**：run/thread 记录、durable MCP task、scheduled task、batch lease；Gateway 启动自动 `alembic upgrade`；ORM 变更必须用 `make migrate-rev` 附带 revision，测试 upgrade/downgrade；JSON 列写用 `dumps_json_safe`（PostgreSQL jsonb 拒绝 NaN/Infinity）。
- **配置系统**：`config.yaml`（operator 拥有，`get_app_config()` 按文件签名自动 reload）vs `extensions_config.json`（MCP/skill 状态，Gateway API 可写，原子写+双锁）vs `.env`（环境变量）vs `DEER_FLOW_HOME`（运行数据）；`plugins:`、`middlewares:`、`mcp_tasks` 等启动期配置只在启动加载；`$NAME` 环境变量替换只在 load 时解析一次；`DEER_FLOW_CREDENTIALS_KEY` 只来自环境。读 [backend/docs/CONFIGURATION.md](../backend/docs/CONFIGURATION.md) 与 [docs/guide/configuration.md](../docs/guide/configuration.md)。
- **模型适配层**：所有模型统一走 `create_chat_model`，理解 reasoning effort、request admission、重试/fallback、Claude prompt caching、OpenAI 兼容适配等规则（`models/AGENTS.md`）。

#### 3. 扩展开发必须掌握的技能

- **`deerflow-extension-api` 契约**：只能 import 公开 API（`ActionContext`、`AgentRuns`、`ModelInvoker`、`registry.knowledge_provider`、`requestBackend` 等），不能 import 宿主 `app.*`/`deerflow.*` 私有模块。
- **扩展形态**：
  - 后端扩展：工具、middleware、Gateway router、lifecycle observer、知识 provider；
  - 全栈插件：后端 + 浏览器原生模块（`ui_manifest.json`、`deerflow-extension.json`、`pluginPages`、Capability Center 展示）；
  - 工作流/Agent 编排类：通过 `AgentRuns` 句柄创建/启动/等待/取消 run、`ModelInvoker` 做单次模型调用。
- **扩展打包与校验**：`deerflow-extension.json` 描述文件、`ui_manifest.json` 资源声明、入口点、`deerflow.extensions` entry point；`scripts/check_extension.py` 校验 wheel、入口、语法、API 版本；示例包可跑 `make test-bundled-extensions`。
- **安装与生命周期**：`make extension-install SOURCE=...` / `deerflow extensions install` 会以事务方式改 `pyproject.toml`、`uv.lock`、`plugins:` 块和源码快照；本地目录是快照安装，修改后需重新 install/upgrade；**任何变更后重启 Gateway**。
- **扩展安全与边界**：扩展代码以 Gateway 权限运行（可信但非沙箱），来源自担；owner-scoped 读写；不对客户端暴露凭据/原始配置；写操作不自动重试；输出大小有界；重启后状态可从持久化恢复。
- **推荐学习顺序**：先读 `examples/README.md` 和 `backend/packages/extension-api/`，跑通 `check_extension.py` 检查示例，再复制 `examples/deerflow-extension-example`（后端）或 `examples/deerflow-extension-bookmarks`（全栈）到仓库外改造。
- **规范要求**：新扩展先在 GitHub 开 Extension proposal issue 讨论，再在独立仓库开发；不要往主仓库新增扩展包。

#### 4. 测试、质量门禁与验证体系

| 层次 | 命令 / 文件 | 关键约定 |
| --- | --- | --- |
| 后端离线单测 | `cd backend && make test`（8 分片）、`python -m pytest tests/...::test_x -q` | 走生产路径，只替换最外层边界；回归用例进所属模块已有套件；POSIX-only 用 `os.name` 保护 |
| 阻塞 I/O 门禁 | `cd backend && make test-blocking-io` | 异步入口碰文件/子进程/同步 SDK 要加 `tests/blocking_io/` 用例；捕获 `Exception` 会隐藏 `BlockingError` |
| 打包扩展测试 | `make test-bundled-extensions` | 行为测试带 `pytest.mark.bundled_extension` |
| 基准脚本测试 | `make test-benchmark` | 带 `pytest.mark.benchmark` |
| Live 测试 | `DEER_FLOW_RUN_LIVE_TESTS=1` | 默认套件不需要网络和 API key |
| 前端逻辑/组件测试 | `cd frontend && pnpm check && pnpm test`、`pnpm rstest run <pattern>` | `*.test.*` 在 Node，`*.dom.test.*` 在 happy-dom；用真实 React + DOM 测 effect/unmount |
| 前端 E2E | `cd frontend && pnpm test:e2e` | Playwright，用 `page.route()` mock 后端；新权限需同步两个契约测试文件 |
| 格式化/Lint | `cd backend && make format`、`make lint`；前端 `pnpm check` | pre-commit hook 会自动跑 ruff、eslint、prettier、`uv lock --check` |
| 指南预算检查 | `make check-agent-guidance` | 新增 scoped `AGENTS.md` 要登记 `EXPECTED_GUIDANCE_PATHS` |

写测试的原则（见 [backend/AGENTS.md](../backend/AGENTS.md) 与 `backend/tests/AGENTS.md`）：回归测试必须在未修复代码上失败；断言数据结构不是文案；用 event/barrier 不用 sleep；受控时钟；`finally` 清理；测试脚本在临时 checkout 副本跑，不读本机 `config.yaml`/`.env`/runtime home。

#### 5. 调试与可观测性

- **日志**：`logs/gateway.log`、`logs/frontend.log`、`logs/nginx.log`；IDE 断点可用 `backend/debug.py`（`deer-flow.code-workspace` 有 debugpy launch 配置）。
- **SSE/网络**：浏览器 DevTools → Network 查看 `/api/langgraph/*` 的 SSE 事件流，对照 `runtime/stream_bridge` 与 `docs/RUN_EVENT_STREAM.md` 理解 chunk/values/gap/subgraph namespace。
- **诊断命令**：`make doctor` 检查配置与依赖（不会回显模型凭据，明显占位 key 判定为未配置）；`make support-bundle` 生成脱敏问题摘要；`make detect-blocking-io` 静态盘点阻塞 I/O（严格门禁仍以 `make test-blocking-io` 为准）。
- **追踪**：LangSmith / Langfuse / Monocle 通过环境变量开启，回调挂在 graph invocation 根；trace ID 是 `X-Trace-Id` / `deerflow_trace_id`（不是 run_id、不是 Langfuse trace ID）。读 [docs/guide/observability.md](../docs/guide/observability.md)。
- **LangGraph Studio / langgraph CLI**：`langgraph.json` 保留 `deerflow.agents:make_lead_agent` 入口，可用于工具或兼容调试；默认服务入口仍是 Gateway 内嵌 runtime（`docs/guide/deployment.md` 有 `uv run langgraph dev --allow-blocking` 的说明）。
- **单测/局部调试**：优先写或跑单个 pytest/rstest 用例，比反复重启整个栈更快；调试核心链路时注意热重载会中断正在执行的 run。

#### 6. 安全与信任边界（做二次开发最容易踩坑）

- **身份与授权**：web 路由权限、模型使用、技能可见性统一在 `authz.py` 判定；身份只来自 session/认证上下文，不接受客户端传入的 `user_id`；无效 Bearer 直接 401 不回退 cookie；CSRF 中间件跳过 Bearer 请求的前提是上述行为。
- **server-owned 数据**：客户端在 `body.context` / `body.config` 发的 server-owned key 会被剥离；请求输入不能携带 system/developer 消息；thread state 的 sandbox/thread_data/viewed_images/goal outcome、保留 metadata 拒绝客户端写入；新增 server-owned key 要同步加到剥离列表。
- **不信任输入**：MCP 通知、网页文本、工具步骤里的链接、用户消息、上传文件名、插件 mention、外部字符串 key（`__proto__`、`constructor`）都按不可信处理；页面文本类工具要加入 `_REMOTE_CONTENT_TOOL_NAMES`；外链过 `isSafeHref`。
- **不泄露秘密**：5xx 返回固定文案；出站错误脱敏；日志不写凭据/消息内容/provider 响应体；凭据不进 browser storage/query cache；`required-secrets` 只注入激活轮 bash 环境变量；上传/导出/诊断都按脱敏规则执行。
- **工具审批 / 网络审批**：HITL approval 默认关闭，开启后支持 Ask/Auto/Full；无人交互运行（定时、webhook、subagent）自动拒绝审批请求；工具调用 ID 缺失/空/重复要在创建 pause/result 前清洗。
- **写操作与并发**：前端写不自动重试；后端需要幂等的接口用 `Idempotency-Key`（按 owner+thread 作用域）；一个线程同时只有一个写者；多 worker/多实例需要共享锁/DB fence，不能靠进程内锁。
- **扩展信任模型**：扩展是高权限代码，不从不可信来源安装；`plugins:` 无在线写 API；扩展加载失败/卸载/升级需重启。

#### 7. 前端二次开发要点

- Next.js 16 有破坏性变更，写前端代码前读 `frontend/node_modules/next/dist/docs/` 对应指南（`frontend/AGENTS.md` 明确要求）。
- 状态划分：`core/` 是无框架逻辑（threads/messages/api/settings 等），`components/workspace/` 是已登录工作区 UI，`app/` 是 App Router 路由；server state 权威，sessionStorage 只放面板 UI 状态。
- 流式与重连：两个 thread 身份（display ID / SDK `threadId`）、创建 run 不重试、`withGatewaySession` 作为 SDK `onRequest`、stream gap 重载 state 再 rejoin、不 rejoin 已完成 run。
- 生成代码禁止手改：`src/components/ui/`、`src/components/ai-elements/`；用 `cn()`、inline type import；开发打包器是 webpack（`turbo` 仅诊断）。
- 测试环境由文件名决定（Node vs happy-dom）；动画用 Playwright；新权限登记两个契约测试。

#### 8. 数据库与迁移专项

- 所有 ORM 字段改动必须带 Alembic revision：`cd backend && make migrate-rev MSG="..."`；测试同时验证 upgrade 和 downgrade；`TEST_POSTGRES_URI` 存在时跑 PostgreSQL 用例。
- 迁移规则：接当前 head（按 `down_revision` 链）、用 `_helpers.py` 幂等 helper、新列 nullable 无 server default（除非回填）、先删重再加唯一索引、扩展表用独立 MetaData + `table_prefix`、Alembic 进程不导入扩展代码。
- SQLite/PostgreSQL 双 dialect 兼容：JSON 写 `dumps_json_safe`、JSON 过滤语义一致、`BEGIN IMMEDIATE` 慢操作放事务外、lease 过期按 DB 时钟判断、owned write 需 owner + 活 lease。

#### 9. 运维、部署与版本规范（做完整功能会用到）

- 本地/Docker 启动命令区别：`make dev`（本地热重载）、`make start`（本地 prod，预构建前端）、`make docker-start` / `make docker-init`（Docker dev）、`make up` / `make down`（Docker prod）；Windows 本地脚本要求 Git Bash。
- Compose/nginx 规则：端口显式绑定地址（默认 127.0.0.1）、browser-stream WebSocket location 必须在通用 threads location 之前、root `PORT` 只影响 Docker 入口、provisioner 只在 provisioner/K8s sandbox 模式启用。
- 版本号四处一致：`backend/pyproject.toml`、`backend/packages/harness/pyproject.toml`、`frontend/package.json`、`deploy/helm/deer-flow/Chart.yaml`（`version` 与 `appVersion`）；用 `scripts/bump_version.sh` / `scripts/verify_versions.sh`。
- 文档同步：用户可见行为改 `docs/guide/` 或 `backend/docs/`，`README.md` 只做索引链接调整；扩展说明更新 `examples/README.md` 与相关 `docs/`。
- 提交纪律：只 `git add` 本次改动的明确路径，禁止 `git add -A` / `git commit -a`；不提交 `config.yaml`、`extensions_config.json`、`skills/custom/`、本地镜像改造后的 `pyproject.toml`/`uv.lock`。

#### 10. 建议的掌握顺序与自测标准

1. **第 1 周**：能独立 `make dev` 启动、修改一个后端 Python 文件验证热重载、修改一个前端组件验证 HMR、跑通 `backend/tests` 与 `frontend` 单测；能讲清 Nginx → Gateway → Runtime → Lead Agent → Middleware → Model/Tools → SSE → Frontend 的完整链路。
2. **第 2 周**：能在不改源码的情况下新增自定义 Skill 和 MCP 工具，并用 `config.yaml` 切换模型；能说出 `config.yaml` / `extensions_config.json` / `.env` / `DEER_FLOW_HOME` 的职责和哪些字段需重启。
3. **第 3 周**：能对照 `examples/README.md` 写一个独立仓库扩展，通过 `check_extension.py`，本地 `make extension-install` 安装、重启 Gateway 后验证；理解扩展的信任边界和 owner-scoped 读写。
4. **第 4 周**：能选一个模块（如 runtime、subagents、memory、sandbox、routes、frontend workspace）跟读源码与 AGENTS.md，修一个真实小问题并补回归测试，通过 `make test`、`make test-blocking-io`、`pnpm check && pnpm test` 和 pre-commit。

配套速查：[001 - Makefile 入门与实战](001-makefile-入门与实战.md)、[003 - DeerFlow AGENTS.md 中文速查表](003-deer-flow-AGENTS-中文导航.md)。更多模块级规则以各目录 `AGENTS.md` 英文原文为准。

## 补充（2026-12-22）：`make dev` 需要预装数据库等组件吗？

### 结论与组件清单

默认的本地 `make dev` **不需要预先安装数据库、Redis 或 Docker**。默认配置使用的是 SQLite 文件库 + 内存事件流 + 本地 sandbox，Gateway 启动时会自动建库建表。但它**不会自动安装宿主机上的工具**，其中 nginx 是必须的。

#### 1. `make dev` 实际启动哪些组件

`make dev` → `scripts/check.py` + `scripts/serve.sh --dev`，只启动三个进程：

| 进程 | 是什么 | 数据/依赖 |
| --- | --- | --- |
| Gateway (8001) | FastAPI + 内嵌 agent runtime，`uvicorn --reload` | SQLite 内嵌，无需数据库服务 |
| Frontend (3000) | Next.js dev server | `frontend/node_modules`，由 `make install` / serve.sh 安装 |
| Nginx (2026) | 本机反向代理，唯一浏览器入口 | **需要宿主机已安装 nginx 并能在 PATH 中找到** |

`serve.sh` 会自动做这些事：

- 创建运行目录：`backend/.deer-flow/`、`backend/sandbox/`（`DEER_FLOW_HOME` 默认是 `backend/.deer-flow`）
- Gateway 首次启动时通过 `bootstrap_schema` 自动执行 Alembic 迁移，在 `backend/.deer-flow/data/deerflow.db` 创建/升级 SQLite 库（`sqlite_dir` 相对启动目录 `backend/` 解析）
- 写日志到 `logs/gateway.log`、`logs/frontend.log`、`logs/nginx.log`
- 前台运行时用 `Ctrl+C` 停止，或 `make stop` 清理这三个进程

#### 2. 默认配置下“不需要”的组件

对照 `config.example.yaml` 默认值：

| 组件 | 默认状态 | 是否需要安装 |
| --- | --- | --- |
| 数据库 | `database.backend: sqlite`，文件在 `{sqlite_dir}/deerflow.db`（即 `backend/.deer-flow/data/deerflow.db`） | ❌ 不需要单独装数据库服务 |
| Run 事件存储 | `run_events.backend: memory` | ❌ 内存即可 |
| Stream bridge | 默认内存实现 | ❌ 不需要 Redis |
| 调度器 | `scheduler.enabled: false` | ❌ 默认不启后台 poller |
| 记忆（DeerMem） | 本地 Markdown + SQLite FTS 索引，存于 `backend/.deer-flow/` | ❌ 不需要外部服务 |
| Sandbox | 默认 `sandbox.use: deerflow.sandbox.local:LocalSandboxProvider` | ❌ 不需要 Docker；文件操作直接走本机文件系统（`bash` 工具在 LocalSandbox 下默认关闭） |
| Provisioner (8002) | 只在 provisioner / Kubernetes sandbox 模式启用 | ❌ 不需要 |
| 认证 | 本地模式默认（首次访问会走本地初始化/登录流程，见配置文档） | ❌ 不需要外部 IdP |

所以默认 `make dev` 唯一的“基础设施”就是：**Node 22+、pnpm、uv、Python 3.12 环境、nginx**，外加已执行 `make install`。在 Windows 上还需要 Git for Windows 的 Git Bash（`serve.sh` 通过它执行）。

#### 3. 本机检查结果与需要额外装的组件

检查结果：

- ❌ **nginx 未安装**（PATH 里没有 `nginx`）—— `make dev` 会启动失败，`make check` 也会报 nginx 缺失
- ❌ `config.yaml` 还不存在 —— 需要先 `make config`，或者完成 `make install` 后生成配置并填写模型 Key
- ❌ 没有 Docker（默认本地模式不需要；只有用容器 sandbox 或 Docker 模式才需要）

nginx 安装方式（Windows 任选其一）：`winget search nginx` 安装对应包、`choco install nginx`、`scoop install nginx`，或从 nginx 官网下载 Windows 版解压后把目录加入 PATH；装完确认 `nginx -v` 有输出。

#### 4. 什么时候才需要 Postgres / Redis / Docker

这些是**可选组件**，只在切换对应模式时才需要：

| 想做什么 | 需要安装/配置 |
| --- | --- |
| 生产隔离的容器 sandbox | Docker；`sandbox.use: deerflow.community.aio_sandbox:AioSandboxProvider`；`make setup-sandbox` 拉取镜像；后端装对应 extras 视功能而定 |
| Docker 方式开发/生产 | Docker Desktop + Compose v2.24+；`make docker-start` / `make up` |
| 多 Gateway 实例 / 多 worker | PostgreSQL（`database.backend: postgres`）+ Redis（`stream_bridge.type: redis`）+ `run_events.backend: db` + 安装 `postgres`/`redis` extras；本地可用 `make dev-multi`（会起共享 Postgres + Redis 的双 Gateway 测试环境） |
| 体验 `make dev-multi` / `make dev-multi-check` | Docker（Compose 提供 Postgres + Redis）+ 对应 extras |
| 定时任务 | 不需要外部服务；设 `scheduler.enabled: true` 即可（单实例用 SQLite） |
| 浏览器自动化 | 可选 `cd backend && uv sync --locked --extra browser && uv run playwright install chromium` |
| MCP / 模型 / 搜索 | 不需要本地服务；通过 `config.yaml` 配远端 API 或让 MCP 以 stdio 子进程按需启动 |

#### 5. 数据持久化与清理

- SQLite 数据库、线程 workspace/uploads/outputs、记忆事实文件都保存在 `backend/.deer-flow/`，重启 `make dev` 数据仍在。
- `make clean` 会先检查运行中的容器、停止服务，然后删除 `backend/.deer-flow`（database、users、threads、uploads、memory、secrets）和 `logs/*.log`——**会清空数据**，慎用。想彻底重置开发数据时再用。
- 首次启动 Gateway 会自动建表和迁移，无需手动执行 Alembic（`make migrate-rev` 只在改 ORM 模型、生成迁移脚本时用）。

一句话：**`make dev` 不会自动启动数据库或 Docker 等基础服务；默认 SQLite/内存模式也不需要它们。你必须先准备好 Node/pnpm/uv/nginx（Windows 再加 Git Bash）并完成 `make install`、`make config`，之后 `make dev` 会自动拉起 Gateway + Frontend + Nginx 并自动初始化本地 SQLite 数据。**

### 补充说明

- **`DEER_FLOW_HOME`**：`scripts/serve.sh` 默认设为绝对路径 `backend/.deer-flow`（并导出给 Gateway）；如需放到其他磁盘可设置环境变量 `DEER_FLOW_HOME`。SQLite 路径由 `database.sqlite_dir`（默认 `.deer-flow/data`）相对 Gateway 启动目录 `backend/` 解析；应用数据和 LangGraph checkpointer 共用 `{sqlite_dir}/deerflow.db`（WAL 模式）。
- **为什么默认用 SQLite 而不是 Postgres**：单机开发/单实例部署足够；多 worker（`GATEWAY_WORKERS > 1`）或多实例必须切换 Postgres，因为 SQLite 会忽略行级锁，且 memory/JSONL 事件存储是进程内的，启动门禁会拒绝不安全组合（见 `backend/docs/CONFIGURATION.md` 的 multi-instance 章节）。
- **`make dev` 与 Docker 模式区别**：`make docker-start` 用 `docker/docker-compose-dev.yaml` 启动 nginx/gateway/frontend 等容器；`make up` 为生产 Compose；这些模式才依赖 Docker，且本地 nginx 配置在 `docker/nginx/nginx.local.conf` 由 `scripts/nginx-local-conf.sh` 渲染，临时文件写在仓库根 `temp/` 目录。
- **nginx 校验细节**：`scripts/check.py` 检查 `node >= 22`、pnpm（通过 `scripts/pnpm.py`，版本不一致回退 Corepack）、uv、nginx 四项；Windows 上 `make check` 会调用 `nginx -v`，需要 nginx 可执行文件在 PATH 中。若 `make dev` 不依赖 `make check` 直接运行，缺少 nginx 会在 `serve.sh` 的 Nginx 启动阶段失败，日志在 `logs/nginx.log`。
- **`backend/sandbox` 目录**：本地 `LocalSandboxProvider` 下作为 sandbox 根目录存在并被 `serve.sh` 创建；uvicorn reload 显式排除它和 `DEER_FLOW_HOME`，避免 Agent 运行期写入触发重载。
- **常见问题**：如果首次启动 Gateway 30 秒内没就绪，`serve.sh` 会报错并提示查看 `logs/gateway.log`，可用 `DEER_FLOW_GATEWAY_STARTUP_TIMEOUT=240 make dev` 延长（或在根 `.env` 设置）；若端口被占用，`serve.sh` 的 preflight 会回收本仓库（含 worktree）遗留的 Gateway/Frontend/Nginx 进程，但不会杀无关进程。
- **可选组件安装提示**：PostgreSQL/Redis 的 Python 驱动通过后端 extras 安装（`cd backend && uv sync --locked --extra postgres` / `--extra redis`；`uv sync --all-packages` 形式见配置文档）；启动时 `--no-sync` 会保留已装的 extras，这是为什么 `serve.sh` 用 `uv run --no-sync` 的原因之一。

## 补充（2026-12-22）：`make config` 后 config.yaml 与 .env 需要配置什么

### 基础结论

`make config` 只是把 `config.example.yaml` 复制成 `config.yaml`、把 `.env.example` 复制成 `.env`（同时还生成 `frontend/.env`）。当前生成的 `config.yaml` 里 `models:` 下的示例**全部是注释状态**，`.env` 里的 API Key 也全是注释，所以现在还缺最核心的一步：**至少配一个可用的模型及其 API Key**，否则 Gateway 能启动但无法对话，`make doctor` 也会报 `models configured: fail (no models found)`。

#### 1. 必改项：`config.yaml` 的 `models`

在 `config.yaml` 的 `models:` 下添加一个未注释的模型条目（可放在示例注释前面或后面），以 DeepSeek 为例：

```yaml
models:
  - name: deepseek-v4
    display_name: DeepSeek V4
    use: deerflow.models.patched_deepseek:PatchedChatDeepSeek
    model: deepseek-v4-pro          # 以服务商当前提供的模型 ID 为准
    api_key: $DEEPSEEK_API_KEY      # 引用 .env 中的环境变量
    timeout: 600.0
    max_retries: 2
    context_window: 128000          # 可选；用于上下文档位显示与按比例压缩
    supports_thinking: true         # 可选
    supports_reasoning_effort: true # 可选
```

其他常见 provider 写法（均来自 `config.example.yaml` / `backend/docs/CONFIGURATION.md`）：

```yaml
# OpenAI
models:
  - name: gpt-4o
    display_name: GPT-4o
    use: langchain_openai:ChatOpenAI
    model: gpt-4o
    api_key: $OPENAI_API_KEY

# OpenAI 兼容网关（OpenRouter、vLLM 等）
# 注意 ChatOpenAI 的端点字段是 base_url；PatchedChatDeepSeek 等用 api_base
  - name: my-gateway
    use: langchain_openai:ChatOpenAI
    model: openai/gpt-4o
    api_key: $OPENAI_API_KEY
    base_url: https://openrouter.ai/api/v1

# Ollama 本地模型（无需 API Key，需另装 ollama extra 并启动 Ollama）
  - name: qwen3-local
    use: langchain_ollama:ChatOllama
    model: qwen3:32b
```

要点：

- `name` 是 DeerFlow 内部模型标识（UI/API 选择用）；`model` 是发给服务商的模型 ID；`use` 是 LangChain 类路径，**必须和你的 provider 匹配**。
- `api_key` 推荐写成 `$ENV_VAR`，实际密钥放 `.env`（`config.yaml` 也可以直接写明文 key，但不推荐）。
- `PatchedChatDeepSeek` / `ChatDeepSeek` 的端点字段是 `api_base`；`langchain_openai:ChatOpenAI` 是 `base_url`（写成 `api_base` 会被自动归一化但可能产生 warning）。
- 如果使用 Claude Code / Codex CLI 订阅登录的 provider，可不填 `api_key`（走 CLI 凭据，见 `backend/docs/CONFIGURATION.md`）。

#### 2. 必改项：`.env` 里的 API Key

在根目录 `.env` 中取消注释并填入真实 key，例如：

```dotenv
DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxx
# OPENAI_API_KEY=sk-xxxxxxxxxxxxxxxx
# 可选：搜索服务 key（默认 web_search 用 DDG 不需要 key，Jina fetch 可选 key）
# TAVILY_API_KEY=tvly-xxxx
# SERPER_API_KEY=xxxx
```

- `.env` 由 `scripts/serve.sh` 启动时解析并导出给 Gateway；`config.yaml` 里的 `$DEEPSEEK_API_KEY` 从这里解析（解析只在配置加载时做一次）。
- `.env` 里已有的 `SERPER_BASE_URL`、`EXA_BASE_URL` 保持默认即可。
- `.env` 只在启动时读取，修改后需要重启（`make stop && make dev`）。
- `config.yaml` 和 `.env` 都被 `.gitignore` 忽略，不要提交；`.env` 含真实密钥，注意不要外传。

#### 3. `frontend/.env` 和其余配置项

- `make config` 也会生成 `frontend/.env`，本地 `make dev` 下保持全部注释即可（`NEXT_PUBLIC_BACKEND_BASE_URL` / `NEXT_PUBLIC_LANGGRAPH_BASE_URL` 留空，走 Nginx 代理）。
- `config.yaml` 其余默认值对本地启动已经可用，不需要改：
  - `database.backend: sqlite`（文件自动创建在 `backend/.deer-flow/data/deerflow.db`）
  - `sandbox.use: deerflow.sandbox.local:LocalSandboxProvider`（不需要 Docker）
  - `run_events.backend: memory`、`memory.enabled: true`、`scheduler.enabled: false`
  - 默认工具列表包含 DDG `web_search`、Jina `web_fetch`、本地文件读写工具等
- 可选调整：`log_level: debug`（排查问题）、`hitl_approval.enabled: true`（工具审批）、`scheduler.enabled: true`（定时任务）、搜索/抓取 provider、sandbox 换成容器模式等，按需要改。

#### 4. 更省事的方式：交互式 `make setup`

如果不想手改，也可以运行交互式向导（需要在终端里交互执行；已有 `config.yaml` 时会询问是否 reconfigure）：

```bash
make setup
```

它会引导你选择 LLM provider、输入 API Key、可选的 web search provider，以及 sandbox/bash/写文件工具偏好，生成一个最小可用的 `config.yaml` 并把 key 写入 `.env`。

#### 5. 配置完后的验证与启动

```powershell
conda activate py312
cd D:\projects\ideaProjects\deer-flow

make doctor        # 检查配置可加载、模型数量、API key 是否非占位、依赖/nginx 等；全部 ok/合理的 warn 再启动
make dev           # 启动 Gateway(8001) + Frontend(3000) + Nginx(2026)
```

浏览器打开 `http://localhost:2026`：

- 首次启动数据库里没有账号，访问 `/setup` 创建管理员账号（认证配置不在 `config.yaml` 里，账号存 SQLite；`backend/docs/AUTH_DESIGN.md`）。
- 登录后新建对话，在模型选择器里确认能看到你配置的 `display_name`，发一条消息验证能正常返回。

#### 6. 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `make doctor` 报 `models configured: fail` | `config.yaml` 里 `models:` 仍全是注释 | 按上面添加至少一个模型条目 |
| 报 `LLM API key` fail / placeholder | `.env` 里还是 `your-xxx-api-key` 或没填 | 填真实 key，注意去掉 `your-...` 占位值 |
| 模型调用报 404 / model not found | `model` 字段和 provider 实际模型 ID 不一致 | 以服务商文档/控制台为准改 `model` |
| 报缺少某个 provider 包 | 对应的可选依赖没装（如 Ollama） | `cd backend && uv sync --locked --extra ollama` 后重启 |
| 改完 `.env` 不生效 | 根 `.env` 只在 `serve.sh` 启动时加载 | `make stop && make dev` |
| 无法访问 2026 | 本机没装 nginx | 先安装 nginx 并确保在 PATH，`make check` 通过 |

如果使用的是本地模型（Ollama / llama.cpp），还应确保对应服务已在本机启动并可访问。

### 补充说明

- **`make config` 实际做的事**：`scripts/configure.py` 只做 `copy_if_missing` 三个文件——`config.example.yaml → config.yaml`、`.env.example → .env`、`frontend/.env.example → frontend/.env`；如果 `config.yaml` 已存在会直接报错退出（`Error: configuration file already exists ... Aborting.`），所以生成后必须手动编辑或改用 `make setup`。
- **`$NAME` 解析规则**：配置文件里的 `$VAR` 在 `load` 阶段解析一次，之后消费者按解析结果原样使用；因此密钥本身即使以 `$` 开头也不会被二次展开。环境变量来源包括 shell 和 `serve.sh` 导出的根 `.env`。配置项读取通过 `get_app_config()` 按文件签名热重载，但更改 API key 后是否立即生效还取决于模型实例是否重新创建（模型每次 run 重建；根 `.env` 修改需要重启进程）。
- **`make doctor` 的关键检查项**（`scripts/doctor.py`）：Python、Node、pnpm、uv、nginx；`config.yaml` 存在/版本与示例一致/可加载；`models configured` 至少一个模型；LLM API key（按 `credential_loader.py` 规则判断，明显占位值如 `your-...-api-key` 会失败）；对应 provider 的 Python 包是否可用；CLI-backed provider（Codex/Claude）的凭据文件/环境变量；web search/fetch/image search 配置；frontend env。它不会回显模型凭据。
- **默认模型为空为什么会失败**：`models` 为 `[]` 时启动也许能拉起 HTTP 服务，但 UI 无模型可选、agent 无法构建模型、`make doctor` 直接判 fail；因此必须至少配置一个模型。
- **DeepSeek 的额外注意**：如果用 DeepSeek 的 `PatchedChatDeepSeek`，默认走 DeepSeek 官方端点；若用火山引擎/硅基流动等 OpenAI 兼容网关，按对应示例设置 `api_base`/`base_url` 和密钥变量（如 `$VOLCENGINE_API_KEY`），不要混用。DeepSeek Web Search（`deerflow.community.deepseek.tools:web_search_tool`）同样读取 `DEEPSEEK_API_KEY`，但它与主模型独立配置，默认 `web_search` 用的是 DDG（无需 key）。
- **认证与首次初始化**：登录体系不放在 `config.yaml`/`.env` 中，账号与密码哈希存于 SQLite（`backend/.deer-flow/data/deerflow.db`）；首次没有 admin 时只记录日志提示访问 `/setup`，不会自动创建账号。`DEER_FLOW_AUTH_DISABLED=1` 可禁用认证（仅限本地可信环境，不要把无认证实例暴露到网络）。
- **前端 `frontend/.env`**：只有直连 Gateway 或跨主机访问才需要设置 `NEXT_PUBLIC_BACKEND_BASE_URL`/`NEXT_PUBLIC_LANGGRAPH_BASE_URL` 或 `DEER_FLOW_DEV_ALLOWED_ORIGINS`；本地 `make dev` 走 Nginx 同源入口（`localhost:2026`），保持默认注释即可。`NEXT_PUBLIC_*` 在 Next.js 构建/启动时注入，修改后必须重启前端。
- **可选环境变量**：`BIND_HOST`（默认 127.0.0.1；设为 0.0.0.0 会暴露到局域网，需自担安全风险）、`PORT`（默认 2026，只影响 Docker 入口；本地 Next 仍是 3000）、`DEER_FLOW_GATEWAY_STARTUP_TIMEOUT`（默认 30 秒）、`GATEWAY_CORS_ORIGINS`（拆分域名/端口转发时使用）、`DEER_FLOW_CREDENTIALS_KEY`（单实例未设置时会在 `DEER_FLOW_HOME/.credentials_key` 自动生成，多实例必须共享同一值且备份）。
- **`config_version` 不要乱改**：当前为 70，与 `config.example.yaml` 一致；升级上游后若版本落后，用 `make config-upgrade` 合并新字段，而不是直接覆盖。
- **配置加载与启动期字段**：改 `models`、`tools`、`sandbox`、`memory`、`log_level` 等大多通过 `get_app_config()` 按请求重载（`config.yaml` 在 uvicorn reload 的 `.yaml` 监听范围内也会触发重启）；但 `plugins`、`middlewares`、`mcp_tasks`、`scheduler.multi_instance`、`auth.local.throttle_storage` 等启动期字段需要重启 Gateway，且部署多实例时启动门禁会强制校验组合合法性。
- **验证示例（不产生模型费用的轻量检查）**：`make doctor` 通过后先看 `logs/gateway.log` 确认启动完成；在 UI 里发一句简短问候即可验证模型连通性，无需运行 `make test-live`。

## 补充（2026-12-23）：winget 安装方式、PortableGit/nginx 路径与本机就绪验证

### 一、winget 安装软件方式（Windows）

winget 是 Windows 官方包管理器（Windows 10/11 自带或从 Microsoft Store 安装 "应用安装程序"）。常用命令：

```powershell
# 搜索软件包（不确定 ID 时先用搜索）
winget search nginx
winget search git

# 按精确 ID 安装（-e 精确匹配，--silent 静默安装）
winget install --id nginxinc.nginx -e --accept-source-agreements --accept-package-agreements
winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements

# 查看已安装 / 可升级 / 升级 / 卸载
winget list
winget list --name nginx
winget upgrade
winget upgrade --id nginxinc.nginx -e
winget uninstall --id nginxinc.nginx -e
```
静默/无人值守安装（适用于脚本或自动化部署）：
如果你希望安装过程全程无提示，可以添加 --silent 和自动接受协议的参数:

```powershell
winget install -e --id nginxinc.nginx --silent --accept-package-agreements --accept-source-agreements
```
指定版本安装：
如果需要固定使用某个特定版本（例如用于保证团队环境一致），可以这样操作:

```powershell
winget install -e --id nginxinc.nginx --version 1.31.1
```
仅为当前用户安装（无需管理员权限）：
如果你的账户没有管理员权限，可以尝试加上 --scope user 参数。但请注意，如果某个包未提供用户级安装程序，此命令可能会失败，届时仍需管理员权限。

```powershell
winget install -e --id nginxinc.nginx --scope user
```
注意点：

- 部分包（如 nginx）**winget 安装后不会自动加入 PATH**，也不一定生成命令行 shim。可通过 `winget list --name nginx` 找到包名，再到 `%LOCALAPPDATA%\Microsoft\WinGet\Packages\` 下定位可执行文件，把所在目录加入用户 PATH。
- 本机 nginx 实际路径：
  `C:\Users\zhilong.zhang\AppData\Local\Microsoft\WinGet\Packages\nginxinc.nginx_Microsoft.Winget.Source_8wekyb3d8bbwe\nginx-1.31.11`
  已将该目录加入用户 PATH；验证：
  ```powershell
  where.exe nginx
  nginx -v          # nginx version: nginx/1.31.11
  ```
  以后升级 nginx 后目录中的版本号会变化，需要同步更新 PATH。
- 修改用户 PATH（PowerShell 持久化，不影响系统级 PATH）示例：

```powershell
$dir = 'C:\Users\zhilong.zhang\AppData\Local\Microsoft\WinGet\Packages\nginxinc.nginx_Microsoft.Winget.Source_8wekyb3d8bbwe\nginx-1.31.11'
$old = [Environment]::GetEnvironmentVariable('Path', 'User')
[Environment]::SetEnvironmentVariable('Path', "$dir;$old", 'User')
# 当前窗口立即生效：
$env:Path = "$dir;$env:Path"
```

- PATH 修改对已经打开的终端/IDE 不生效，需要**新开终端**（或重启 IDE）才会继承；在当前窗口可用 `$env:Path = "...;$env:Path"` 临时生效。
- `winget` 安装需要网络访问 Microsoft 源/GitHub releases，国内网络可能较慢；失败的包可改用官网下载 portable 版（如 PortableGit）手动解压并配置 PATH。

### 二、Git 使用 PortableGit（D:\PortableGit）

本机环境变量里的 conda git 损坏，实际可用的是 PortableGit：

- `D:\PortableGit\cmd\git.exe`（git 命令行入口）
- `D:\PortableGit\bin\bash.exe`（Git Bash，仓库 `scripts/run-with-git-bash.cmd` 通过 `git.exe` 所在目录向上寻找 `..\bin\bash.exe`，正好匹配）
- `D:\PortableGit\git-bash.exe` / `git-cmd.exe`（可交互启动的 shell）

修复方法：把 `D:\PortableGit\cmd` 和 `D:\PortableGit\bin` 放到用户 PATH 最前面，让 `git`、`bash` 优先解析到 PortableGit，而不是 conda 下的旧 git/bash：

```powershell
$gitCmd = 'D:\PortableGit\cmd'
$gitBin = 'D:\PortableGit\bin'
$old = [Environment]::GetEnvironmentVariable('Path', 'User')
$parts = $old -split ';' | Where-Object { $_ -and $_ -notin @($gitCmd, $gitBin) }
[Environment]::SetEnvironmentVariable('Path', (@($gitCmd, $gitBin) + $parts) -join ';', 'User')
# 当前窗口临时生效
$env:Path = "$gitCmd;$gitBin;$env:Path"
```

验证（输出顺序应为 PortableGit 优先）：

```powershell
where.exe git     # 第一行应为 D:\PortableGit\cmd\git.exe
git --version     # git version 2.55.0.windows.3
where.exe bash    # 第一行应为 D:\PortableGit\bin\bash.exe
```

这样 `make dev` 内部的 `scripts/run-with-git-bash.cmd` 能找到 Git Bash，pre-commit hook 里的 `bash -c ...` 也能正常执行。无需卸载 conda 里的 git，只要 PATH 顺序正确即可；如果某些工具仍受 conda `Library\mingw64\bin` 干扰，可把该目录从 PATH 中移除或继续前置 PortableGit。

> **本机额外处理（重要）**：Windows 新终端的 PATH 顺序是「系统 PATH + 用户 PATH」，而本机**系统 PATH** 里存在损坏的 `D:\Git\cmd`（`git.exe` 报 `error launching git: %1 Win32`），只改用户 PATH 还不够——新终端里 `git` 仍然先命中它。两种处理方式：
>
> 1. （管理员方式，推荐）用管理员身份打开 PowerShell，把 `D:\Git\cmd` 从系统 PATH 移除：
>    ```powershell
>    $m = [Environment]::GetEnvironmentVariable('Path','Machine')
>    $new = ($m -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne 'D:\Git\cmd' }) -join ';'
>    [Environment]::SetEnvironmentVariable('Path', $new, 'Machine')
>    ```
> 2. （本机已采用，无需管理员）把损坏的 `D:\Git\cmd\git.exe` 重命名为 `D:\Git\cmd\git.exe.broken-20261223`（之后 `where git` 会跳过它，命中 PortableGit；`D:\Git\bin\bash.exe` 仍然可用）。恢复时把文件名改回 `git.exe` 即可。
>
> 处理后模拟全新终端验证：`where git` → `D:\PortableGit\cmd\git.exe`，`git --version` → `git version 2.55.0.windows.3`，`where bash` → `D:\PortableGit\bin\bash.exe`，`scripts\run-with-git-bash.cmd` 输出 `Detected Windows - using Git Bash...`。

### 三、使用当前 Claude Code 会话的模型与 API Key 配置 DeerFlow

当前会话使用的配置（来自环境变量/Claude Code settings）：

- `ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic`（Claude Code 走 DeepSeek 的 Anthropic 兼容端点）
- `ANTHROPIC_MODEL=deepseek-v4-flash[1m]`（主/子代理模型）
- `ANTHROPIC_AUTH_TOKEN` / `OPENAI_API_KEY` 使用同一把 DeepSeek API Key（`sk-...5179`，文档不记录明文密钥）

DeerFlow 的 `PatchedChatDeepSeek` 走的是 DeepSeek 的 OpenAI 兼容 API，因此把 Claude Code 别名去掉 `[1m]` 后缀后对应 DeepSeek 官方模型 ID：

- 通过 `GET https://api.deepseek.com/models` 查询可用模型：`deepseek-flash`、`deepseek-v4-pro`
- 用当前 key 实测 `https://api.deepseek.com/chat/completions`：`deepseek-v4-flash` 可用（返回 `model=deepseek-flash`），`deepseek-v4-pro` 也可用
- 所以 `config.yaml` 配置：

```yaml
models:
  - name: deepseek-v4-flash
    display_name: DeepSeek V4 Flash
    use: deerflow.models.patched_deepseek:PatchedChatDeepSeek
    model: deepseek-v4-flash
    api_key: $DEEPSEEK_API_KEY
    timeout: 600.0
    max_retries: 2
    supports_thinking: true
```

- `.env` 中新增（值不写入文档/不提交）：

```dotenv
DEEPSEEK_API_KEY=<当前会话的 DeepSeek API Key>
```

- 说明：Claude Code 的 `ANTHROPIC_BASE_URL` 是 `/anthropic` 端点（Anthropic Messages 协议），而 DeerFlow 的 `PatchedChatDeepSeek` 使用 DeepSeek 原生 OpenAI 兼容端点（默认 `https://api.deepseek.com`），两者共用同一把 API Key；不需要把 `/anthropic` 地址填进 `api_base`。如果需要在 DeerFlow 中使用 pro 模型，可再加一条 `model: deepseek-v4-pro` 的条目。

### 四、本机就绪验证结果（2026-12-23）

完成上述配置后实测：

```text
make check  → OK All dependencies are installed!
              Node.js 24.11.0 / pnpm 10.26.2 / uv 0.14.0 / nginx 1.31.11
make doctor → Status: Ready (2 warning(s))
              ✓ config.yaml found / version v70 / loadable
              ✓ models configured (1 model(s))
              ✓ DEEPSEEK_API_KEY set (model: deepseek-v4-flash)
              ✓ deerflow installed / Local sandbox / DuckDuckGo web search
```

`make doctor` 的两个 warning 都是可选的：`web capture configured`（没有配置 `web_capture` 工具）和 `bash compatibility`（LocalSandbox 只提供工作区文件工具，需要 shell 时再切换为 `AioSandboxProvider`，需要 Docker）。

启动冒烟测试（`make dev-daemon`）：

- 端口监听正常：Nginx `2026`、Gateway `8001`、Frontend `3000`
- `http://127.0.0.1:2026/`、`http://127.0.0.1:8001/health`、`http://127.0.0.1:3000/` 均返回 200
- `logs/gateway.log` 出现 `Application startup complete`，`logs/frontend.log` 出现 `✓ Ready in ...`

注意：在 Windows 上通过后台方式启动后，`make stop` 有时可能残留 Gateway/Next 子进程（本次实测残留了 `uvicorn` 和 `next` 的 node 进程），如遇端口仍被占用，可手动检查并结束：

```powershell
Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in 2026,8001,3000 } | Select-Object LocalPort,OwningProcess
# 确认是对应进程后：
Stop-Process -Id <OwningProcess> -Force
```

日常学习建议直接用前台 `make dev`（`Ctrl+C` 停止最干净）。

### 五、下一步

环境已经就绪，可以开始学习：访问 `http://localhost:2026` 首次进入 `/setup` 创建管理员账号 → 登录后选择 `DeepSeek V4 Flash` 模型发消息验证 → 按 [003 速查表](003-deer-flow-AGENTS-中文导航.md) 和之前的学习路线开始读代码/做练习。

补充：本机当前还有未提交的 `backend/pyproject.toml`、`backend/uv.lock`（清华源镜像改动）以及根目录误装的 `node_modules/`、`package.json`、`package-lock.json`；`config.yaml` 与 `.env` 为 gitignore 文件，不会被提交。

## 补充（2026-12-23）：IDEA 中从 conda python311 切换为 uv 管理的 backend/.venv

### 核心结论与路径

关键点：**uv 不是一种需要在 IDE 里直接选择的「环境类型」，它只是一个创建和维护普通虚拟环境（`backend\.venv`）的工具**。所以 IDEA 里要选的是这个 venv 里的 Python 解释器，而不是 `uv.exe`。

| 项目 | 路径 |
| --- | --- |
| 项目实际使用的解释器（uv 管理的 venv） | `D:\projects\ideaProjects\deer-flow\backend\.venv\Scripts\python.exe`（Python 3.12.9） |
| uv 可执行文件（当前 PATH 实际命中的新版） | `C:\Users\zhilong.zhang\.conda\envs\python311\Scripts\uv.exe`（uv 0.14.0） |
| uv 原始安装位置（旧版 0.8.2） | `C:\Users\zhilong.zhang\.local\bin\uv.exe` |
| 该 venv 内 ruff / pytest | `backend\.venv\Scripts\ruff.exe`、`backend\.venv\Scripts\pytest.exe` |

可以用命令确认当前 uv：

```powershell
where.exe uv
(Get-Command uv).Source
uv --version
```

`backend\.venv\pyvenv.cfg` 显示它是用 uv 基于 miniconda base（Python 3.12.9）创建的标准 venv，`include-system-site-packages = false`，和 conda 的 `python311` 完全无关。

### 1. IntelliJ IDEA / PyCharm 切换步骤

1. 打开项目根目录 `D:\projects\ideaProjects\deer-flow`。
2. 打开 **Settings（Ctrl+Alt+S）** → **Project: deer-flow** → **Python Interpreter**（旧版可能是 `Languages & Frameworks` → `Python` → `Python Interpreter`；或 File → Project Structure → SDKs）。
3. 点击当前解释器旁边的 **Add Interpreter / Add Local Interpreter**。
4. 选择 **Existing environment** / **Select Existing**（不要选 Create New / Virtualenv Environment 新建）。
5. Interpreter path 填：
   ```text
   D:\projects\ideaProjects\deer-flow\backend\.venv\Scripts\python.exe
   ```
   OK → Apply。
6. 确认项目解释器显示为 `Python 3.12 (.venv)`，状态栏右下角也能看到该解释器。
7. 验证：打开 IDE 的 Python Console 或新建临时脚本执行：
   ```python
   import deerflow, fastapi, uvicorn, pytest
   print("ok")
   ```
   能正常 import 即切换成功。

> 如果你的 JetBrains 版本菜单里有 **uv** 选项：它本质上是让 IDE 调用 `uv.exe` 并指定项目 venv，你可以把 uv 路径填 `C:\Users\zhilong.zhang\.conda\envs\python311\Scripts\uv.exe`，但环境目录仍要指向 `backend\.venv`（或 `backend\pyproject.toml` 对应的现有 venv），不要让它新建到别处。普通使用直接选 Existing environment 最简单、最不容易出错。

### 2. 切换到新的解释器后，顺带检查这些 IDE 配置

- **Sources/Content Root**：
  - 把 `backend` 设为模块/content root；
  - Sources Root：`backend\app`、`backend\packages\harness\deerflow`、`backend\packages\extension-api`；
  - Excluded：`backend\.venv`、`backend\.deer-flow`、`backend\sandbox`。
- **Run Configuration（Gateway 调试用）**：
  - Working directory：`backend`
  - Environment variables：`PYTHONPATH=.`、`PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`
  - Python interpreter：选 `backend\.venv\Scripts\python.exe`（或 Module：`uvicorn`，参数按 002 文档配）
- **pytest**：Settings → Tools → Python Integrated Tools / Testing，默认测试运行器选 pytest，使用项目解释器即可。
- **Ruff**：Settings → Tools → Ruff，可执行文件填 `backend\.venv\Scripts\ruff.exe`，配置文件使用 `backend\ruff.toml`（或让项目自动识别）。
- 如果旧的 conda `python311` 解释器还留在项目里的 SDK 列表中，可以在 Python Interpreter 列表里移除它，避免误选。

### 3. 终端里怎么用

- IDE 里切换解释器只影响编辑器补全、运行配置和 IDE 内置终端。命令行仍然照常：
  - 在 `backend` 目录内：直接 `uv run pytest ...`（自动使用 `backend\.venv`）；
  - 在仓库根目录：`uv run --no-sync --project backend python ...`；
  - `make dev` / `make test` 等仓库脚本本来就走 `uv run` / `uv sync`，不依赖你 IDE 的解释器。
- 不需要再 `conda activate`；`uv` 自己会选中 `backend\.venv`（由 `backend\.pyproject.toml` / `uv.lock` / `.venv` 决定）。

如果切换后 IDE 显示包未解析，执行一次 **Invalidate Caches / Restart** 或重新指定一次解释器即可；底层环境本身已经验证 `deerflow`、`fastapi`、`uvicorn`、`pytest`、`ruff` 都可用。

### 补充说明

- **uv 与 venv 的关系**：`uv sync` 在 `backend/` 下依据 `pyproject.toml` + `uv.lock` 创建/同步 `backend/.venv`；IDE 选的就是这个标准 venv 的 `python.exe`。`uv.exe` 本身只是包管理/命令运行器，不是 Python 解释器，不能作为 Interpreter 填入。
- **为什么找不到「uv 安装路径」**：本机有两份 uv：`C:\Users\zhilong.zhang\.local\bin\uv.exe` 是早期独立安装的 0.8.2；后来在 conda `python311` 中用 pip 升级安装了 0.14.0 到 `...\.conda\envs\python311\Scripts\uv.exe`，当前 PATH 优先命中新版。两者都可以用来管理项目，但建议固定使用 0.14.0（`where.exe uv` 第一行）。IDE 切换解释器并不需要用到 uv 路径。
- **`.venv` 的来源**：该 venv 由 uv 0.8.2 基于 `D:\ProgramData\miniconda3` 的 Python 3.12.9 创建（`pyvenv.cfg` 可见 `uv = 0.8.2`、`home = D:\ProgramData\miniconda3`），之后 `uv sync`/`uv run` 始终复用它；不需要重新 `uv venv`，否则可能丢失已装 extras。
- **何时需要重新同步环境**：改了 `backend/pyproject.toml` 或 `uv.lock`、切换 extras（如 `--extra browser`）后，在 `backend` 下执行 `uv sync --locked`；IDE 解释器路径不变。若遇到包未解析，先确认 IDE 选的是 `backend\.venv\Scripts\python.exe`，再重启 IDE / 清除缓存。
- **运行配置与调试**：IDEA 的 Python Run Configuration 里不要选「Use SDK of module」之外的 conda SDK；Gateway 调试用 `backend\debug.py` 或 uvicorn module，务必把 Working Directory 设为 `backend` 并带 `PYTHONPATH=.`，否则相对配置路径解析会出错。
- **Windows 注意**：路径中 `Scripts\python.exe` 大小写通常无影响；选文件时如果 IDE 隐藏了 `.venv` 目录，可直接在路径框粘贴完整路径或右键「选择其他」手动输入。
