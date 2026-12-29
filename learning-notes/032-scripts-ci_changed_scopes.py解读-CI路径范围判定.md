# 032 - `scripts/ci_changed_scopes.py` 解读：CI 路径范围判定（哪些测试需要跑）

> 整理日期：2026-12-29。解读仓库根 `scripts/ci_changed_scopes.py` 的用途、规则、实现细节、防漂移测试与工作流接入。配套文件：`.github/workflows/{backend-unit-tests,frontend-unit-tests,lint-check}.yml`、`backend/tests/test_ci_changed_scopes.py`、`backend/tests/test_deploy_website.py`。

---

## 一、它解决什么问题

CI 有两大测试范围（scope）：

- **backend**：后端单元测试、lint-backend 等；
- **frontend**：前端单元测试、lint-frontend 等。

如果每个 PR 都全量跑前后端，很多只改了文档或只改了前端的 PR 会浪费时间（后端测试分 8 个 shard）；反过来如果只按“改了哪个目录”粗判，又可能漏跑依赖外部文件的测试。这个脚本就是**唯一一处的路径判定规则**：

> 根据 PR 改了哪些文件，输出每个 scope 是否需要运行，供 GitHub Actions 的 `changes` job 写入 `GITHUB_OUTPUT`，其他 job 用 `needs.changes.outputs.<scope> == 'true'` 决定是否执行。

输出格式（stdout）：

```text
backend=true
frontend=false
```

然后 workflow 里：

```yaml
- name: Detect changed scopes
  id: scopes
  run: python3 scripts/ci_changed_scopes.py --event "${{ github.event_name }}" >> "$GITHUB_OUTPUT"
```

stderr 输出一行诊断（例如 `ci_changed_scopes: {'backend': True, 'frontend': False} from pull request diff (1 files)`），不进入 outputs。

---

## 二、两种运行模式

`main()` 用互斥参数组（`required=True`）：

| 模式 | 调用方式 | 作用 |
| --- | --- | --- |
| 事件判定模式 | `--event <github.event_name>` | 输出 `<scope>=true|false` 到 stdout（用于 `>> $GITHUB_OUTPUT`） |
| 前端读取守卫模式 | `--check-frontend-reads` | 静态扫描 `frontend/` 代码读取了哪些 `frontend/` 之外的文件，任何路径若不会触发 frontend scope 就报错退出 1 |

其他函数 `scopes_for()`、`changed_files()`、`frontend_reads_outside_frontend()`、`check_frontend_reads()` 也可以被测试直接 import 调用。

---

## 三、核心原则：**fail-open（宁可多跑，不可漏跑）**

脚本 docstring 明确写了规则是 fail-open：

1. **push 事件 / 非 PR 事件**：不做路径判定，所有 scope 都 `true`（`changed = changed_files() if args.event == "pull_request" else None`）；
2. **CI 配置文件变更**（`RUN_ALL_PREFIXES`：`.github/`、`scripts/ci_changed_scopes.py` 本身）：所有 scope 都 `true`——因为改动可能改变 CI 行为本身；
3. **无法得到变更列表**（diff 失败、路径非 UTF-8、`changed` 为空列表）：所有 scope 都 `true`；
4. 任何不确定因素都倾向于“全部跑”。

```python
def scopes_for(changed: list[str]) -> dict[str, bool]:
    if not changed or any(_matches(path, RUN_ALL_PREFIXES) for path in changed):
        return dict.fromkeys(SCOPES, True)
    return {
        "backend": any(_backend_reads(path) for path in changed),
        "frontend": any(_matches(path, FRONTEND_PREFIXES) for path in changed),
    }
```

---

## 四、如何得到“PR 改了哪些文件”

`changed_files()`：

```python
result = subprocess.run(
    ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD"],
    check=True, capture_output=True, text=True, encoding="utf-8",
)
return [path for path in result.stdout.split("\0") if path]
```

关键点：

- **只比 PR 自己的改动**：GitHub Actions 对 `pull_request` 检出的是 PR 的 merge commit，`HEAD^1` 是 base 分支最新提交（base tip），`HEAD^2` 是 PR head。比较 `HEAD^1..HEAD` 得到“PR 引入的变更”；这样 base 分支在你开 PR 期间前进的提交不会被误算进 PR（测试 `test_script_scopes_only_the_pr_changes_not_base_branch_progress` 专门验证）；
- 因此 workflow 必须 `actions/checkout` 设置 `fetch-depth: 2`（见测试断言）：要拿到 merge commit 和第一父提交；
- `--no-renames`：重命名不折叠成一条 rename，而是按删除+新增路径列出，避免漏判路径；
- `-z`：用 NUL 分隔、不转义路径，能正确处理空格/特殊字符；
- 异常处理 `OSError`（git 不存在）、`CalledProcessError`（如浅克隆没有 `HEAD^1`）、`UnicodeDecodeError`（非 UTF-8 路径）→ 打印诊断并返回 `None` → 走 fail-open 全开。

---

## 五、两个 scope 的判定规则

### 5.1 backend：**跳过名单 / 默认运行**（allow-by-default）

后端测试会读仓库各处文件（scripts、Compose、Helm、examples、contracts、根配置、前端文档等），所以无法用“白名单”穷举；于是反过来定义**后端从不读取的路径**：

```python
BACKEND_SKIP_PREFIXES = ("frontend/src/", "frontend/tests/", "frontend/public/")
BACKEND_READS_UNDER_SKIPPED = (
    "frontend/src/content/",
    "frontend/src/core/api/api-client.ts",
    "frontend/src/core/extensions/bundled-documentation.json",
)
BACKEND_READS_BY_NAME = ("AGENTS.md", "CLAUDE.md")

def _backend_reads(path: str) -> bool:
    return (
        not _matches(path, BACKEND_SKIP_PREFIXES)
        or _matches(path, BACKEND_READS_UNDER_SKIPPED)
        or path.rsplit("/", 1)[-1] in BACKEND_READS_BY_NAME
    )
```

- 改 `backend/`、`docker/`、`scripts/`、`Makefile`、`contracts/`、`examples/`、`skills/public/`、根 `config.yaml` 等 → backend=true；
- 改 `frontend/src/`、`frontend/tests/`、`frontend/public/` 的普通前端源码 → backend **不跑**（skip）；
- 但有**例外**（后端测试实际会读到的前端文件）：
  - `frontend/src/content/`（文档内容，后端文档/契约测试读）；
  - `frontend/src/core/api/api-client.ts`、`frontend/src/core/extensions/bundled-documentation.json`；
  - 任意 `AGENTS.md` / `CLAUDE.md`（guidance 测试会遍历整个仓库）；
- 前端根文件（`package.json`、lockfile、Makefile、`next.config.js`）不在 `frontend/src|tests|public` 下，所以也停留在 backend 范围（版本/Compose/serve 测试会读）；
- 新建未知顶级目录 `brand-new-dir/x.py`：不在 skip 名单 → backend=true（偏保守），frontend=false（不在 include 名单）。

### 5.2 frontend：**包含名单 / 默认不运行**（opt-in）

前端测试和构建读的外部路径是显式的相对路径，所以直接列出需要跑前端 scope 的前缀：

```python
FRONTEND_PREFIXES = (
    "frontend/",
    "scripts/pnpm.py",          # frontend/Makefile 通过它跑 pnpm/make test
    "contracts/",
    "examples/",
    "skills/public/",
    "backend/packages/harness/deerflow/capabilities/builtin.json",
    "backend/packages/harness/deerflow/extensions/documentation.py",
)
```

- 改 `frontend/` 任意文件 → frontend=true；
- 改 `contracts/`（跨语言契约测试两套都会读）、`examples/`、`skills/public/` → frontend=true；
- 改后端内置 `capabilities/builtin.json`（前端测试对照能力目录）或 `extensions/documentation.py`（前端测试对照扩展文档契约）→ frontend=true；
- 改 `scripts/pnpm.py` → frontend=true；
- 改纯 `backend/` 代码（如 `backend/app/gateway/app.py`）→ frontend=false，除非同时命中上面名单。

### 5.3 组合判定

一个 PR 可能同时改前后端文件：两个 scope 独立 `any(...)`，改后端+前端 → 两者都 true。测试用例覆盖了典型组合（见 `backend/tests/test_ci_changed_scopes.py` 的 parametrize 表）：

| 改动文件 | backend | frontend | 原因 |
| --- | --- | --- | --- |
| `backend/app/gateway/app.py` | ✅ | ❌ | 后端代码 |
| `backend/uv.lock` + `docker/nginx/nginx.conf` + `Makefile` | ✅ | ❌ | 后端读这些文件 |
| `frontend/src/app/page.tsx` + 前端测试文件 | ❌ | ✅ | 纯前端 |
| `frontend/package.json` | ✅ | ✅ | 前端根文件 backend 测试也读 |
| `frontend/src/content/en/...mdx` | ✅ | ✅ | 文档内容 backend 读 |
| `frontend/src/core/memory/AGENTS.md` | ✅ | ✅ | AGENTS.md 全仓遍历 |
| `contracts/thread_goal_contract.json` | ✅ | ✅ | 跨语言契约 |
| `examples/...` / `skills/public/...` / `scripts/pnpm.py` | ✅ | ✅ | 两边都读 |
| `backend/.../capabilities/builtin.json` | ✅ | ✅ | 前端测试读能力目录 |
| `backend/.../extensions/documentation.py` | ✅ | ✅ | 前端测试对照扩展文档契约 |
| `scripts/ci_changed_scopes.py` / `.github/...` | ✅ | ✅ | run-all |
| `[]`（空/未知） | ✅ | ✅ | fail-open |

---

## 六、`--check-frontend-reads`：防止前端悄悄读了 scope 外的文件

### 6.1 为什么需要它

假设某次 PR 只改了 `frontend/tests/unit/version.test.ts`，让前端测试去读 `backend/pyproject.toml`。按当前规则，这个 PR 只会触发 frontend scope（因为路径在 `frontend/` 下），backend scope 不会跑；但以后有人改 `backend/pyproject.toml` 时，如果 `backend/pyproject.toml` 不在 `FRONTEND_PREFIXES` 里，frontend 测试就不会被触发。**这是一个会静默漏跑的盲区**。

所以脚本提供一个静态检查，并且 `lint-check.yml` 的 `frontend-scope-reads` job **不按 scope 过滤、每个 PR 都跑**（因为引入新读取的那个 PR 可能只跑前端 scope）。

### 6.2 扫描实现：`frontend_reads_outside_frontend(repo_root)`

扫描对象：

- `frontend/src/**/*.{ts,tsx,js,mjs}`、
- `frontend/tests/unit/**/*.{ts,tsx,js,mjs}`、
- `frontend/*.config.*` 文件、
- `frontend/Makefile` 与 `frontend/package.json`（作为命令脚本）。

识别的读取模式（正则）：

| 正则 | 识别的写法 |
| --- | --- |
| `_RELATIVE_IMPORT` | `from "../x"`、`import("../x")`、`require("../x")` 等只含 `../` 的相对导入 |
| `_DIRNAME_PATH` | `__dirname, "../x"` / `path.join/resolve(__dirname, "../...")` |
| `_IMPORT_META_URL_PATH` | `new URL("../x", import.meta.url)` |
| `_CWD_PATH` | `process.cwd(), "../x"`（路径相对仓库根，因为 cwd 是仓库根） |
| `_COMMAND_PATH` | Makefile/package.json 里的 `../...` 命令路径（命令在 `frontend/` 下执行） |

规则：

- 对源码文件路径：相对 `source.parent` 解析；对 `cwd` 路径：相对 `frontend/` 解析（实际运行时 cwd 是仓库根，所以 `("../contracts")` 从 `frontend/` 解析）；
- `Path.resolve()` 后转成相对仓库根的 POSIX 路径；目录路径末尾加 `/`；
- 只保留**不在 `frontend/` 下**的读取，返回 `{外部路径: {读取它的前端文件集合}}`。

### 6.3 检查逻辑

```python
reads = frontend_reads_outside_frontend(repo_root)
if not reads:
    # 说明扫描正则失效（原本应有 scripts/pnpm.py 等读取），直接报错 exit 1
    return 1
outside = {
    path: sorted(files)
    for path, files in sorted(reads.items())
    if not scopes_for([path])["frontend"]
}
```

- 如果外部路径**不会触发 frontend scope**：打印
  `ci_changed_scopes: <读的源文件> reads <path>, which does not run the frontend scope; add it to FRONTEND_PREFIXES`，exit 1；
- 若扫描器什么都没扫到（正则失效）也 exit 1（防“检查悄悄变成空操作”）；
- 用 `scopes_for([path])["frontend"]` 直接复用主判定，保证“检查规则”和“实际 gate 规则”永远一致。

测试里也验证：`scripts/pnpm.py` 被 `frontend/Makefile` 读到且会跑 frontend scope；对合成的 `__dirname` / `import.meta.url` 新外部读取会正确报错退出 1。

---

## 七、如何保证规则不会漂移：`backend/tests/test_ci_changed_scopes.py`

这个测试文件是把脚本规则钉死的“守卫”，包含几类断言：

1. **判定矩阵**：`test_scopes_follow_what_each_suite_reads` 用 parametrize 覆盖上面表格里的各种路径组合；
2. **后端实际读到的前端文件**：`TRACED_BACKEND_READS_UNDER_FRONTEND` 是在 Linux/PostgreSQL/Redis 下对 6 个 CI shard 跑 `strace -f -e trace=%file` 收集到的真实读取清单（文档、AGENTS.md、api-client、bundled-documentation 等），逐个断言 `scopes_for([path])["backend"] is True`；
3. **静态扫描后端代码是否提到前端路径**：`_frontend_paths_named_in_python` 用 AST 找 `backend/tests/**/*.py`、`scripts/*.py`、`backend/scripts/**/*.py` 里出现的 `frontend/...` 字符串或 Path 拼接链（支持模块级常量/别名，带 `<any>` 动态段）；若某个路径不会触发 backend scope，测试失败并提示加入 `BACKEND_READS_UNDER_SKIPPED`；`NAMED_BUT_NOT_READ` 列出“只在数据里提到、不读取”的例外（如 dockerignore 测试里的文件名）；
4. **真实 git 场景**：用临时 git 仓库构造 PR merge commit（第一父提交是 base tip），验证：
   - 只算 PR 自身改动，不算 base 分支前进的提交；
   - `push` 事件全 true；
   - 没有 `HEAD^1`（浅克隆）时 fail-open 全 true；
   - 非 UTF-8 路径时 fail-open 全 true（用 POSIX stub git 模拟）；
5. **workflow wiring 检查**：
   - 三个 workflow 的 `changes` job 都有 `fetch-depth: 2`、调用脚本的步骤 id 为 `scopes`、outputs 包含 SCOPES；
   - 重任务（`default-install-collection`/`backend-unit-tests`、`frontend-unit-tests`、`lint-backend`/`lint-frontend`）必须 `needs: changes` 且 `if: needs.changes.outputs.<scope> == 'true'`；
   - 便宜且必须每次都跑的 job（如 `agent-guidance`、`frontend-scope-reads`、`label-declarations`）不能有 `needs`/`if`；
   - concurrency group 带 draft 后缀，避免 draft 转 ready 时旧 run 取消新检查；
6. **前端读取检查**：仓库当前扫描出的外部读取（如 `scripts/pnpm.py` 由 `frontend/Makefile` 读取）必须全部在 frontend scope 内；合成新的外部读取必须让 `check_frontend_reads` 返回 1。

---

## 八、在 CI 工作流中的接入方式

以 `backend-unit-tests.yml` 为例：

```yaml
jobs:
  changes:
    if: github.event.pull_request.draft == false
    runs-on: ubuntu-latest
    timeout-minutes: 5
    outputs:
      backend: ${{ steps.scopes.outputs.backend }}
      frontend: ${{ steps.scopes.outputs.frontend }}
    steps:
      - uses: actions/checkout@v6
        with:
          fetch-depth: 2      # 需要 merge commit 和第一父提交
      - name: Detect changed scopes
        id: scopes
        run: python3 scripts/ci_changed_scopes.py --event "${{ github.event_name }}" >> "$GITHUB_OUTPUT"

  default-install-collection:
    needs: changes
    if: needs.changes.outputs.backend == 'true'
    ...
  backend-unit-tests:
    needs: changes
    if: needs.changes.outputs.backend == 'true'
    ...
```

- `frontend-unit-tests.yml`：`frontend-unit-tests` 依赖 `changes.outputs.frontend`；
- `lint-check.yml`：`lint-backend` 依赖 backend、`lint-frontend` 依赖 frontend；而 `agent-guidance`、`frontend-scope-reads`（运行 `python3 scripts/ci_changed_scopes.py --check-frontend-reads`）、`label-declarations` 始终运行（便宜且不依赖 scope）；
- `test_deploy_website.py` 也会加载这个脚本模块（`scopes.FRONTEND_PREFIXES`）做 website deploy 相关检查。

---

## 九、扩充/修改规则时怎么做

| 情况 | 修改位置 |
| --- | --- |
| 前端开始读取一个新的 `frontend/` 外文件/目录 | 加入 `FRONTEND_PREFIXES`（前缀要带 `/` 或精确文件路径），并更新 `test_ci_changed_scopes.py` 相关断言；否则 `--check-frontend-reads` / 测试会失败 |
| 后端开始读取 `frontend/src|tests|public` 下的新文件 | 加入 `BACKEND_READS_UNDER_SKIPPED` 或确保文件名在 `BACKEND_READS_BY_NAME`；静态扫描测试会提示具体路径 |
| 新增会改变整个 CI 行为的配置 | 加入 `RUN_ALL_PREFIXES`（如 `.github/` 已含所有 workflows） |
| 只改业务前端源码 | 不需要动脚本：skip-list 会自动不跑 backend，include-list 自动跑 frontend |
| 修改本脚本自身 | 命中 `RUN_ALL_PREFIXES` → 所有 scope 都跑；同时跑 `test_ci_changed_scopes.py` |

**设计要点总结**：

- **单一规则来源**：三个 workflow 都调用同一脚本，避免各 workflow 各自写 `paths:` 过滤器规则不一致；
- **保守失败（fail-open）**：未知 diff/CI 配置变更/push 全部全量跑，宁可浪费 CI 时间也不漏测；
- **按“测试实际读什么”而非“改了哪类文件”**：backend 默认跑、只跳过真正不读的前端目录；frontend 只对确实会读的外部路径列表跑；
- **双向防漂移**：真实 strace 清单 + AST 静态扫描约束 backend 跳过名单；`--check-frontend-reads` 静态扫描约束 frontend 包含名单；workflow 结构也由测试断言；
- **PR 语义正确**：只 diff PR merge commit 对第一父提交，不受 base 分支进展干扰。
