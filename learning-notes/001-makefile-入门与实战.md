# 001 - Makefile 入门与实战（以 deer-flow 为例）

> 一句话总结：make 是可安装的 GNU 构建/任务工具（Windows 默认没有），Makefile 用「目标: 依赖 + 配方」描述任务依赖图；本文从零讲清语法并用 GNU Make 4.4.1 实际跑通示例，最后解读 deer-flow 的 Makefile。

## 一、make 需要安装吗？

是的，需要安装：

- **Linux**：多数发行版预装（或 `apt install make` / `dnf install make`）。
- **macOS**：`xcode-select --install` 安装 Command Line Tools 后自带。
- **Windows**：系统默认没有 `make`（你本机 PATH 里原本也没有）。安装方式：
  - **conda（本机已验证可用）**：`conda install -y -n py312 -c conda-forge make`。安装后 `make.exe` 位于 `C:\Users\zhilong.zhang\.conda\envs\py312\Library\bin\make.exe`，`conda activate py312` 后直接执行 `make --version`；或者把该 `Library\bin` 加入 PATH。
  - **winget**：`winget install --id GnuWin32.Make -e`（版本 3.81，较老；我试过 `--scope user` 会失败，Inno 安装器需要机器级权限）。
  - **其他**：`choco install make`、`scoop install make`、MSYS2 中 `pacman -S make`。

我已在你的 conda `py312` 环境中安装并验证：`GNU Make 4.4.1`（Built for Windows32）。

补充：本仓库的根 `Makefile` 在 Windows 上会设 `SHELL := cmd.exe`（`Makefile:9-13`），所以配方命令按 cmd 语法执行；仓库文档建议在 **Git Bash** 中调用 `make`。也就是说「谁启动 make」可以是 Git Bash，「recipe 里跑什么 shell」仍是 `cmd.exe`。

## 二、先建立心智模型

### 1. make 是什么

make 有两个身份，理解这两点就理解了大半：

1. **任务运行器**：把一串常用命令（安装、测试、格式化、发布）起个名字，敲 `make test` 就能跑，类比「带依赖关系的脚本清单」。
2. **增量构建工具**：比较文件修改时间，只重新执行「过期」的那部分任务，避免每次全量重做。

Makefile 就是描述「**什么文件（target）依赖什么文件（prerequisites），以及怎么生成它（recipe）**」的说明书。类比：菜谱里每道菜需要哪些原料、先做哪道；或者乐高拼装说明书里的步骤依赖。

### 2. 一条规则的三个要素

```makefile
target: prerequisites
	recipe
```

- **target（目标）**：要生成的文件名或任务名。
- **prerequisites（依赖）**：生成目标前必须最新/必须先完成的文件或其他目标。
- **recipe（配方）**：具体执行的命令。**每一行必须以 Tab 开头**（用空格会报 `missing separator`）。
- 命令前加 `@` 表示不回显这条命令本身；加 `-` 表示忽略该命令失败；加 `+` 表示即便 `-n` 也执行。

### 3. make 如何决定是否执行

伪代码：

```text
如果 target 文件不存在          → 执行 recipe
否则如果任一 prereq 比 target 新 → 执行 recipe
否则                            → 跳过，提示 up to date / Nothing to be done
```

- **默认目标**：Makefile 中第一条不是以 `.` 开头、也不是模式规则的规则。
- **伪目标（phony target）**：不对应真实文件的任务名（如 `clean`、`test`），需要声明 `.PHONY: clean`，否则同名文件存在时会被误判为「已最新」。

## 三、最小可运行示例

```makefile
# 文件名：Makefile
# 运行方式：make -f Makefile
hello:
	@echo Hello from Makefile!
```

执行 `make -f Makefile`（或把文件名改为 `Makefile` 后直接 `make`）输出：

```text
Hello from Makefile!
```

这里的 `@` 只隐藏命令回显，仍会输出 `echo` 的结果。

## 四、变量、自动变量与函数

### 1. 变量赋值方式

| 写法 | 含义 | 类比 |
| --- | --- | --- |
| `VAR = value` | 递归展开，使用时才求值 | 惰性表达式 |
| `VAR := value` | 立即展开，赋值时就求值 | 常量快照 |
| `VAR ?= value` | 只有 VAR 未定义时才赋值 | 默认值 |
| `VAR += value` | 追加（对 `:=` 变量按当前值追加） | 列表追加 |

- 引用：`$(VAR)` 或 `${VAR}`。
- 命令行覆盖：`make VAR=value` 会覆盖 Makefile 中的普通赋值（除非用 `override`）。
- 环境变量在 make 启动时已存在于环境中，也会被当作变量使用。

### 2. 自动变量（只在 recipe 中有意义）

| 变量 | 含义 |
| --- | --- |
| `$@` | 当前目标文件名 |
| `$<` | 第一个普通依赖 |
| `$^` | 所有普通依赖（去重，不包含 order-only 依赖） |
| `$?` | 比目标新的依赖 |
| `$*` | 模式规则中匹配 `%` 的部分（stem） |

### 3. 模式规则与 order-only 依赖

- 模式规则 `$(OUT)/%.out: $(SRC)/%.txt`：匹配同名的任意一对「输入 → 输出」，相当于「模板/批量规则」。
- order-only 依赖 `| $(OUT)`：目标不存在时执行 `$(OUT)` 的规则，但 `$(OUT)` 的修改时间变化**不会**触发目标重建，适合「先保证目录存在」。

### 4. 常用函数

| 函数 | 作用 | 示例 |
| --- | --- | --- |
| `$(wildcard pattern)` | 按通配符列出存在的文件 | `$(wildcard src/*.txt)` |
| `$(patsubst from,to,text)` | 替换模式 | `$(patsubst src/%.txt,build/%.out,$(SOURCES))` |
| `$(filter pat...,text)` | 过滤符合条件的词 | `$(filter %.py,$(FILES))` |
| `$(foreach var,list,body)` | 遍历生成文本 | `$(foreach d,a b,$(d).o)` |
| `$(shell cmd)` | 执行命令并取输出（解析时执行） | `$(shell git rev-parse --short HEAD)` |
| `$(abspath path)` | 转绝对路径 | `$(abspath $(CURDIR)/.venv)` |

### 5. 条件与包含

```makefile
ifeq ($(OS),Windows_NT)
    SHELL := cmd.exe
else
    SHELL := /bin/sh
endif

include common.mk      # 类似 import，把另一个 Makefile 内容拼进来
export PYTHONUTF8=1    # 传给 recipe 子进程的环境变量
```

### 6. 常用命令行参数

| 参数 | 作用 |
| --- | --- |
| `make -n` | dry-run，只打印要执行的命令 |
| `make -B` | 强制重建所有目标 |
| `make -j 4` | 最多 4 个任务并行 |
| `make -k` | 某个目标失败也继续处理其他目标 |
| `make -C dir` | 先切到指定目录（相当于 `cd dir` 再 make） |
| `make -f file.mk` | 指定 Makefile 文件 |
| `make -s` | 静默模式 |
| `make VAR=value` | 从命令行覆盖变量 |

## 五、完整可运行示例（依赖、模式规则、增量构建、并行）

以下 Makefile 已用 GNU Make 4.4.1 在 Windows（cmd.exe）实际跑通。它用 Python 代替 shell 命令来实现跨平台文件操作，方便教学时在任意系统运行：

```makefile
# 文件名：Makefile
# 运行方式：在本目录执行 make seed && make && make info
PYTHON ?= python
SRC := src
OUT := build
SOURCES := $(wildcard $(SRC)/*.txt)
OBJECTS := $(patsubst $(SRC)/%.txt,$(OUT)/%.out,$(SOURCES))

.PHONY: all clean info seed

all: $(OBJECTS)

seed:
	python -c "from pathlib import Path; Path('$(SRC)').mkdir(exist_ok=True); Path('$(SRC)/a.txt').write_text('alpha', encoding='utf-8'); Path('$(SRC)/b.txt').write_text('beta', encoding='utf-8')"

$(OUT):
	python -c "import os; os.makedirs('$(OUT)', exist_ok=True)"

$(OUT)/%.out: $(SRC)/%.txt | $(OUT)
	@echo Building $@ from $<
	python -c "import sys; from pathlib import Path; Path(sys.argv[2]).write_text(Path(sys.argv[1]).read_text(encoding='utf-8').upper(), encoding='utf-8')" "$<" "$@"

info:
	@echo "SOURCES=$(SOURCES)"
	@echo "OBJECTS=$(OBJECTS)"

clean:
	python -c "import shutil; shutil.rmtree('$(OUT)', ignore_errors=True)"
```

实际验证过程与输出（Windows，cmd.exe 作为 recipe shell）：

```text
> make seed
python -c "...创建 src/a.txt 与 src/b.txt..."

> make info
SOURCES=src/a.txt src/b.txt
OBJECTS=build/a.out build/b.out

> make
python -c "import os; os.makedirs('build', exist_ok=True)"
Building build/a.out from src/a.txt
python -c "...把 src/a.txt 转大写写入 build/a.out..."
Building build/b.out from src/b.txt
python -c "...把 src/b.txt 转大写写入 build/b.out..."

> make
make: Nothing to be done for 'all'.

> （修改 src/a.txt 的修改时间后）make
Building build/a.out from src/a.txt
python -c "...只重建了 build/a.out，b.out 没动..."

> make clean
python -c "import shutil; shutil.rmtree('build', ignore_errors=True)"

> make -j2
python -c "import os; os.makedirs('build', exist_ok=True)"
Building build/a.out from src/a.txt
...
Building build/b.out from src/b.txt
...
```

几个值得注意的点：

- 第二次 `make` 输出 `Nothing to be done for 'all'.`，说明时间戳依赖生效。
- `$(OUT)` 作为 order-only 依赖只会在 `build/` 不存在时执行 `makedirs`；目录已存在时即使时间戳变化也不会触发重建。
- 并行构建（`-j2`）下，`build/` 的创建只发生一次，随后两个 `.out` 并行生成。
- Windows 文件时间戳粒度可能较粗，做「touch 后重建」实验时建议隔 2 秒以上再改时间，否则可能出现同一秒内比较不出新旧的情况。

## 六、Windows 下写 Makefile 的注意点

1. **Tab 缩进**：recipe 必须以 Tab 开头，IDE 里别把 Tab 自动转成空格；建议在仓库加 `.editorconfig` 或看编辑器提示。
2. **shell 是 cmd.exe**：Windows 上的 GNU make 默认用 `COMSPEC`（cmd.exe）执行 recipe，所以 `mkdir -p`、`rm -rf`、`&&` 之外的 POSIX 语法要小心；跨平台项目通常设 `SHELL := cmd.exe` 后写 cmd 语法，或用 Python/Node 脚本包一层。
3. **路径分隔符**：`/` 在 cmd 里多数程序可用（包括 `cd backend && ...`），但 `\` 在 Make 里会被当转义，变量路径尽量用 `/`。
4. **判断系统**：`ifeq ($(OS),Windows_NT)` 是标准做法（本仓库正是这么做的）。
5. **Git Bash 与 `RUN_SHELL_SCRIPT`**：仓库里需要跑 `.sh` 时不是直接 `bash xx.sh`，而是 `$(RUN_SHELL_SCRIPT) ./scripts/xx.sh`，Windows 上展开为 `call scripts\run-with-git-bash.cmd`，Linux/macOS 上展开为 `$(BASH)`。
6. **并行与递归 make**：子目录 make 用 `$(MAKE)` 而不是字面 `make`，这样 `-j`、`MAKEFLAGS` 能正确传递，make 也能识别递归层级。

## 七、读懂 deer-flow 的 Makefile

### 1. 根目录 `Makefile` 头部

```makefile
BACKEND_UV_RUN = cd backend && uv run

ifeq ($(OS),Windows_NT)
    SHELL := cmd.exe
    PYTHON ?= python
    RUN_SHELL_SCRIPT = call scripts\run-with-git-bash.cmd
else
    PYTHON ?= python3
    RUN_SHELL_SCRIPT = $(BASH)
endif

FRONTEND_PNPM = $(PYTHON) ../scripts/pnpm.py
```

- `BACKEND_UV_RUN`、`FRONTEND_PNPM` 是「命令片段变量」，用来复用长命令。
- `ifeq` 按平台切换 shell、Python 命令名、脚本启动方式。
- `PYTHON ?= python`：允许 `make PYTHON=C:\...\python.exe install` 覆盖。

### 2. `install` 目标逐行解读

```makefile
install:
	@echo "Installing backend dependencies..."
	@cd backend && uv sync --locked
	@echo "Installing frontend dependencies..."
	@cd frontend && $(FRONTEND_PNPM) install
	@echo "Installing pre-commit hooks..."
	@uv tool install pre-commit
	@uv tool run pre-commit install --overwrite
```

- `@` 抑制命令回显，保留 `echo` 自己的输出。
- `cd backend && uv sync --locked`：cmd.exe 下 `&&` 表示前一条成功才执行后一条；make 每行 recipe 是独立的 shell 调用，所以 `cd` 不会影响下一行。
- `$(FRONTEND_PNPM) install` 展开为 `python ../scripts/pnpm.py install`（`PYTHON` 来自 `?=`）。
- 安装后端 → 前端 → pre-commit 三个独立阶段，无显式 prerequisites，按书写顺序串行执行。

### 3. `backend/Makefile` 里的高阶写法

```makefile
DEER_FLOW_HOME ?= $(CURDIR)/.deer-flow
DEER_FLOW_HOME := $(abspath $(DEER_FLOW_HOME))
BACKEND_SANDBOX_HOME := $(abspath $(CURDIR)/sandbox)
```

- `$(CURDIR)` 是 make 内置变量（当前工作目录）；先 `?=` 允许外部覆盖，再用 `:=` 固化绝对路径。

```makefile
TEST_SHARD_TARGETS := $(addprefix test-shard-,1 2 3 4 5 6 7 8)
test:
	$(MAKE) --no-print-directory -k -j$(TEST_JOBS) $(TEST_SHARD_TARGETS)

$(TEST_SHARD_TARGETS):
	$(MAKE) --no-print-directory test-shard SPLITS=$(words $(TEST_SHARD_TARGETS)) GROUP=$(patsubst test-shard-%,%,$@)
```

- `$(addprefix ...)` 生成 8 个分片目标；`test` 用 `$(MAKE) -j` 并行调用 8 个分片；其中 `$(words ...)` 求个数、`$(patsubst ...)` 从目标名提取分片号、`$@` 是当前分片目标。
- `$(MAKE)` 保持 `-j`、`-k` 等标志向子 make 传递；`--no-print-directory` 减少递归 make 的目录提示噪音。
- `-k` 让某个分片失败后其余分片继续跑完，方便一次看全失败信息。

### 4. 怎么在本机运行仓库的 make

```powershell
conda activate py312
cd D:\projects\ideaProjects\deer-flow
make -n install      # 先 dry-run 看展开后的真实命令
make config          # 生成 config.yaml（不存在时才创建）
make install         # 后端 uv sync + 前端 pnpm install + pre-commit hook
make dev             # 启动全栈（建议在 Git Bash 中执行）
```

`make -n install` 在本机实际展开为：

```bat
echo "Installing backend dependencies..."
cd backend && uv sync --locked
echo "Installing frontend dependencies..."
cd frontend && python ../scripts/pnpm.py install
echo "Installing pre-commit hooks..."
uv tool install pre-commit
uv tool run pre-commit install --overwrite
```

## 八、练习建议

1. 给根 Makefile 加一个 `hello` 目标并把变量改成 `GREETING ?= hello`，用 `make hello GREETING=hi` 验证命令行覆盖。
2. 把示例里的 `clean` 改成 `all` 的依赖，观察 `make -j2` 下并行/顺序的差异。
3. 读 `backend/Makefile` 的 `test-shard` 与 `migrate-rev`，试着解释每个 `$(...)` 展开成什么。
4. 在示例里加一个 `report:` 目标，用 `$(shell ...)` 打印 git 短哈希，体会「解析时求值」与「recipe 运行时求值」的区别。

## 补充说明

- **make 与 Makefile 的关系**：`make` 是 GNU Make 可执行程序，`Makefile`（也支持 `makefile`、`GNUmakefile`）是它读取的规则文件；Windows 上早期 `nmake` 是另一套工具，不是 GNU Make。
- **GNU Make 4.4.1**：本机通过 conda-forge 安装的版本，支持 `$(file)`、`.ONESHELL`、`--output-sync` 等新特性；winget 的 GnuWin32 版本是 3.81，较旧，学习时建议用 4.x。
- **TAB 为什么是铁律**：Make 语法用行首字符区分「规则/变量」与「recipe」；recipe 行首必须是一个真正的制表符 `\t`。如果看到 `Makefile:5: *** missing separator. Stop.`，几乎一定是把 Tab 写成了空格，或从网页复制时 Tab 被转换。
- **`.PHONY` 的常见坑**：如果目录里恰好有个文件叫 `clean` 或 `test`，没声明 `.PHONY` 时 make 会认为「目标已存在且没有依赖」，从而直接跳过 recipe。
- **`-`、`@`、`+` 前缀**：`-rm build/x` 忽略失败；`@echo` 不回显；`+cmd` 在 `make -n` 下仍会真的执行（递归 `$(MAKE)` 自动带 `+` 语义）。
- **`make -n` 的局限**：命令回显的是展开后的文本，但变量里的 `$(shell ...)` 在解析阶段已经执行；dry-run 不会执行 recipe。
- **隐式规则**：GNU make 自带 `%.o: %.c` 等内置规则；`make -r -R` 可禁用内置规则和变量，`make -p -f NUL`（Windows）或 `/dev/null`（POSIX）可以打印 make 的完整规则库来调试。
- **默认 shell 选择**：POSIX 上默认 `/bin/sh`；Windows 上 GNU make 默认用环境变量 `COMSPEC`（通常是 `cmd.exe`），本仓库显式写 `SHELL := cmd.exe`，因此 recipe 里的 `cd ... && ...` 是 cmd 语义；这也是为什么不要以为在 Git Bash 里跑 make，recipe 就会用 bash。
- **`$(MAKE)` 与递归**：用 `$(MAKE)` 调用子 make 时，会带上 `-C` 等标志并设置 `MAKELEVEL`，并行 `-j`、`--no-print-directory` 才能正确继承；字面写 `make` 会丢失这些行为。
- **变量展开时机**：`=` 是递归展开（可能每次引用都重新求值，`$(shell ...)` 会被重复执行），`:=` 是立即展开（只求值一次）；需要避免 shell 命令重复执行时用 `:=`。
- **Windows 中文输出乱码**：Windows 控制台默认代码页（GBK/936）与 UTF-8 源文件不一致时，recipe 中直接 `echo 中文` 可能显示乱码；仓库通常设置 `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8` 并尽量让 Python 脚本负责输出。本文示例因此改用了英文 echo。
- **配套文档**：本项目本地包安装、conda/uv、IDE 配置、启动与排障见 [002 - DeerFlow 本地二次开发环境配置指南](002-deer-flow-本地二次开发环境配置.md)。
