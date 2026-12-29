# 031 - Python 测试基础教学：unittest 与 pytest

> 整理日期：2026-12-29。面向 Python 测试零基础读者：先讲 unittest（标准库、xUnit 风格），再讲 pytest（现代流行的测试框架），最后结合 DeerFlow 后端的真实约定（`backend/tests`、markers、fixtures、blocking I/O 测试、`python -m unittest` 的使用场景）说明怎么选、怎么写、怎么跑。

---

## 一、先搞清楚两者是什么关系

| | `unittest` | `pytest` |
| --- | --- | --- |
| 来源 | Python **标准库**，安装即用 | 第三方包（需 `pip install pytest`，DeerFlow 已声明为 dev 依赖） |
| 风格 | xUnit / JUnit 风格：写类继承 `unittest.TestCase`，用 `self.assertEqual` 等方法 | 函数风格：普通 `def test_xxx():` + 原生 `assert`，靠 fixture/插件扩展 |
| 命名发现 | 测试文件 `test*.py`、类继承 `TestCase`、方法 `test_*` | 文件 `test_*.py` / `*_test.py`、函数 `test_*`、类 `Test*`（不一定继承任何基类） |
| 依赖 | 零依赖 | 需要安装（DeerFlow 后端用 `pytest` + `pytest-asyncio` + `pytest-split`） |
| 能否互相运行 | pytest **可以直接运行 unittest 写的 `TestCase`**；unittest 不能运行 pytest 的 fixture/parametrize | — |

**结论**：新项目/新测试通常用 pytest；需要“零依赖标准库可跑”（比如本仓库的学习 demo）时用 unittest；两者不是互斥的，pytest 会兼容收集 `unittest.TestCase`。

---

## 二、unittest 入门

### 2.1 最小例子

```python
# test_math_demo.py
import unittest


class TestMath(unittest.TestCase):
    def test_add(self):
        self.assertEqual(1 + 1, 2)

    def test_true(self):
        self.assertTrue("abc".startswith("a"))

    def test_raises(self):
        with self.assertRaises(ValueError):
            int("not-a-number")


if __name__ == "__main__":
    unittest.main()
```

运行：

```bash
python test_math_demo.py
# 或自动发现（在工作目录下递归找 test*.py）
python -m unittest discover -s . -p "test_*.py" -v
```

### 2.2 `TestCase` 生命周期

```python
class TestWithSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):      # 整个类开始前一次（如建临时目录、启动服务）
        cls.shared = "shared"

    def setUp(self):          # 每个测试方法前一次
        self.items = []

    def tearDown(self):       # 每个测试方法后一次（即使失败通常也会调用）
        self.items.clear()

    @classmethod
    def tearDownClass(cls):   # 整个类结束后一次（清理 setUpClass 的资源）
        pass
```

注意：`setUpClass` 里的资源通常要用 `addClassCleanup` / `tearDownClass` 清理；失败时若 `setUp` 抛异常，对应测试会记为 error，`tearDown` 仍会执行（除非 `setUpClass` 失败）。

### 2.3 常用断言方法

| 方法 | 含义 |
| --- | --- |
| `assertEqual(a, b)` / `assertNotEqual(a, b)` | 相等 / 不等 |
| `assertTrue(x)` / `assertFalse(x)` | 真 / 假 |
| `assertIs(a, b)` / `assertIsNot(a, b)` | 同一对象（`is`）/ 不是同一对象 |
| `assertIsNone(x)` / `assertIsNotNone(x)` | 是否为 `None` |
| `assertIn(a, container)` / `assertNotIn` | 成员包含 |
| `assertIsInstance(a, T)` / `assertNotIsInstance` | 类型判断 |
| `assertAlmostEqual(a, b, places=7)` | 浮点近似相等 |
| `assertRaises(Exc[, callable, ...])` | 上下文管理器或传 callable 断言抛异常 |
| `assertRaisesRegex(Exc, pattern)` | 抛指定异常且消息匹配正则 |
| `assertDictEqual(a, b)` / `assertListEqual` / `assertSetEqual` | 更具体的结构比较，失败信息更友好 |
| `assertCountEqual(a, b)` | 忽略顺序比较元素出现次数 |
| `assertGreater` / `assertGreaterEqual` / `assertLess` / `assertLessEqual` | 大小比较 |
| `assertRegex(text, pattern)` | 文本匹配正则 |

### 2.4 子测试、跳过与预期失败

```python
class TestExtras(unittest.TestCase):
    def test_many_inputs(self):
        for n in range(5):
            with self.subTest(n=n):       # 每个子用例独立报告，不会第一个失败就中断
                self.assertEqual(n * n, n ** 2)

    @unittest.skip("还没实现")
    def test_skipped(self):
        pass

    @unittest.skipIf(1 > 2, "条件成立才跳过")
    def test_conditional(self):
        pass

    @unittest.expectedFailure
    def test_known_bug(self):
        self.assertEqual(1, 2)
```

### 2.5 `unittest.mock`（打桩/替换依赖）

DeerFlow 测试里大量使用 `unittest.mock`，pytest 测试同样可以用：

```python
from unittest.mock import MagicMock, patch

class TestMock(unittest.TestCase):
    @patch("my_module.some_function")
    def test_patch(self, mock_fn):
        mock_fn.return_value = {"ok": True}
        self.assertEqual(my_module.some_function(), {"ok": True})
        mock_fn.assert_called_once()

    def test_magicmock(self):
        client = MagicMock()
        client.get.return_value.status_code = 200
        self.assertEqual(client.get("/x").status_code, 200)
        client.get.assert_called_once_with("/x")
```

常用：

- `patch("a.b.c")` / `@patch(...)`：临时替换属性（测试结束自动还原）；
- `patch.object(obj, "attr", return/new_callable)`；
- `MagicMock()`：自动生成属性和方法的假对象；
- `mocker`（pytest 插件 `pytest-mock` 提供 `mocker.patch(...)`，DeerFlow 用的是 `monkeypatch`/`unittest.mock` 居多）。

### 2.6 运行与发现规则

- `python -m unittest discover -s tests -p "test_*.py" -v`：在 `tests` 下按模式发现；
- 单个测试：`python -m unittest tests.test_contracts.SlashFixtureContractTest.test_behavior_matches_contract`；
- 本仓库学习笔记里的 demo 就是 unittest（如 `learning-notes/demos/provider-pattern-demo/test_contract.py`、`demos/cross-language-contract-demo/backend/test_contracts.py`），因为只用标准库、复制即跑，不依赖 pytest 安装。

---

## 三、pytest 入门

### 3.1 最小例子与“断言重写”

```python
# test_math_pytest.py
import pytest


def test_add():
    assert 1 + 1 == 2


def test_raises():
    with pytest.raises(ValueError, match="invalid literal"):
        int("abc")


def test_approx():
    assert 0.1 + 0.2 == pytest.approx(0.3)
```

- 直接用 `assert`，失败时 pytest 会自动展示两边表达式值（断言重写，比 unittest 的 `assertEqual` 报错更直观）；
- `pytest.raises(Exc, match=...)` 断言异常及消息正则；
- `pytest.approx` 处理浮点误差。

### 3.2 Fixture：pytest 最核心的概念（详细版）

#### 3.2.1 为什么需要 fixture

写测试经常要重复“准备 → 执行 → 清理”：

```python
def test_a():
    db = create_db()          # 准备
    try:
        ...
    finally:
        db.close()            # 清理

def test_b():
    db = create_db()          # 又写一遍
    try:
        ...
    finally:
        db.close()
```

fixture 把这件事抽出来：**测试函数只声明“我需要什么”（在参数列表写名字），pytest 负责调用准备函数、把结果注入进来、测试结束后执行清理**。好处：

- 消除重复的 setup/teardown；
- 资源清理集中管理（即使测试失败也会执行）；
- 可以按作用域复用代价高的资源（如启动一个服务只跑一次）；
- 可以依赖其他 fixture 组合出测试环境；
- 可被 `conftest.py` 共享给整个目录树，不需要 import。

#### 3.2.2 最基本写法与注入规则

```python
import pytest

@pytest.fixture
def sample_items():
    return ["a", "b"]

def test_len(sample_items):       # 参数名 == fixture 名
    assert len(sample_items) == 2
```

规则：

- `@pytest.fixture` 装饰的函数**不是测试**，pytest 不会直接执行它；只有当某个测试（或其他 fixture）在参数里请求它时才会执行；
- 参数名就是 fixture 名（也可以写 `sample_items` 这种查询参数），pytest 按名字查找：先找当前模块，再逐级向上找 `conftest.py`；
- fixture 返回值直接作为测试函数对应参数的值；
- 同一个测试里对同一个 fixture 的多次请求（例如测试显式写了 `db`，另一个依赖的 fixture 也请求 `db`）**拿到的是同一个实例**（默认 function scope 下，在该测试内缓存一次），不是每次新建。

#### 3.2.3 `return` vs `yield` vs `request.addfinalizer`

fixture 有三种典型形态：

**（1）只准备，不清理：用 `return`**

```python
@pytest.fixture
def api_client():
    return FakeClient(base_url="http://test.local")

def test_get(api_client):
    assert api_client.get("/health").status_code == 200
```

**（2）准备 + 清理：用 `yield`（推荐）**

```python
@pytest.fixture
def temp_db(tmp_path):
    db = create_db(tmp_path / "test.db")   # yield 之前：setup
    try:
        yield db                            # 把 db 注入给测试
    finally:
        db.close()                          # yield 之后：teardown（必执行）
```

要点：

- `yield` 把值交给测试；测试执行完（无论 pass/fail/error）pytest 回到 `yield` 下一行继续执行清理；
- 清理代码建议放 `try/finally`，即使测试代码里异常或清理前有异常也能保证执行；
- 一个 fixture 只能 `yield` 一次（生成器 fixture 的生命周期就是一次 setup + 一次 teardown）；
- 如果 fixture 用 `yield`，不要同时 `return` 一个值（`return` 在生成器里会终止迭代，语义混乱）。

**（3）较少用：`request.addfinalizer`**

```python
@pytest.fixture
def resource(request):
    r = start()
    request.addfinalizer(r.stop)
    return r
```

等价于 yield 的显式清理注册方式；一般优先用 `yield`，更直观。

> **所以 fixture 不一定要有 `yield`**：只返回数据就用 `return`；需要“测试后还原/关闭”才用 `yield`。如果清理工作已经由依赖的 fixture 完成（例如 `monkeypatch` 会自动还原它改过的属性/环境变量，`tmp_path` 会自己清理），当前 fixture 直接 `return` 即可。

#### 3.2.4 作用域（scope）与执行/清理顺序

```python
@pytest.fixture(scope="module")
def expensive_resource():
    resource = start_resource()
    yield resource
    resource.stop()
```

| scope | 创建时机 | 复用范围 | 清理时机 |
| --- | --- | --- | --- |
| `function`（默认） | 每个测试函数第一次请求时 | 一个测试函数内 | 该测试结束后 |
| `class` | 测试类第一个测试请求时 | 同一 `TestClass` 内 | 该类最后一个测试结束后 |
| `module` | 模块第一个测试请求时 | 同一 `.py` 文件内 | 该文件最后一个测试结束后 |
| `package` | 包第一个测试请求时 | 同一包内 | 该包最后一个测试结束后 |
| `session` | 整个测试会话第一次请求时 | 所有测试 | 整个 pytest 运行结束时 |

**依赖与顺序**：如果 fixture A 依赖 fixture B（`def a(b):`）：

```
setup 顺序：B 先创建 → A 再创建 → 测试函数
teardown 顺序：A 先清理 → B 后清理（后进先出 LIFO）
```

**作用域限制**：高作用域（如 `session`）的 fixture **不能依赖**低作用域（如 `function`）的 fixture，否则 pytest 报 `ScopeMismatch`（否则低作用域的每个测试资源会被错误复用）。

**注意事项**：

- `module`/`session` 作用域的 fixture 会被多个测试共享，**不要在测试里修改它内部的全局/可变状态**，否则测试顺序会影响结果；需要可变状态时保持默认 `function` scope，或在测试里复制一份；
- `tmp_path` 是 function scope；如果需要 session 级临时目录，用 `tmp_path_factory`。

#### 3.2.5 `conftest.py`：共享 fixture 的自动发现

`conftest.py` 是 pytest 的特殊文件：

- 放在某个目录下，fixture/hook 自动对该目录及所有子目录的测试生效，**不需要在测试文件里 import**；
- pytest 支持嵌套 `conftest.py`，子目录的同名 fixture 可以覆盖上层同名 fixture（就近优先）；
- 根 `conftest.py` 通常放公共配置、路径设置、全局 autouse 清理、通用 fixture；具体子目录的 `conftest.py` 放该目录专用 fixture。

DeerFlow 后端 `backend/tests/conftest.py` 的实际用法：

- 模块顶部做 `sys.path` 调整、提前 mock 循环导入模块；
- `run_lease_clock(monkeypatch)`：用 `return Clock`，没有 `yield`——它通过 `monkeypatch.setattr` 替换多个模块里的 `datetime`，测试结束时 **`monkeypatch` fixture 自动还原**；
- `set_launch_db_time(monkeypatch)`：`return set_time`，同样依赖 `monkeypatch` 的自动清理；
- `provisioner_module()`：`yield module`，`finally` 里还原 `sys.modules`（自己申请的资源自己 `yield` 清理）；
- `isolated_extensions_config(tmp_path, monkeypatch)`：`yield path`，`finally` 里 `reset_extensions_config()`，清理缓存的旧配置；
- `autouse=True` 的 `_reset_sandbox_authz_config_state()` 等：在 `yield` 前后各重置一次全局状态（不返回值）；
- `ci_pytest_markers` / `ci_marked_modules`：`scope="session"`，整个测试会话读一次文件供多个测试共享。

#### 3.2.6 `autouse=True`：不写参数也自动生效

```python
@pytest.fixture(autouse=True)
def reset_state():
    state.reset()
    yield
    state.reset()
```

- 对该目录树下的每个测试自动执行（即使测试函数参数里没写它）；
- 常见用途：重置全局单例/缓存/contextvar、屏蔽环境差异、隔离日志/trace 上下文；
- 需要给个别测试“关掉”autouse fixture 时，pytest 里的常见做法是配合 marker 在 fixture 里读取 `request`：

```python
@pytest.fixture(autouse=True)
def auto_user(request):
    if "no_auto_user" in request.keywords:   # 测试被 @pytest.mark.no_auto_user 标记
        yield
        return
    with set_user("test-user"):
        yield
```

DeerFlow 的 `_auto_user_context(request)` 就类似这样，用 `@pytest.mark.no_auto_user` 允许个别测试跳过默认用户上下文。autouse fixture 要尽量轻，不要做大量耗时或强副作用的操作。

#### 3.2.7 fixture 之间组合与覆盖

```python
@pytest.fixture
def config(tmp_path):
    return {"root": tmp_path}

@pytest.fixture
def client(config):
    return FakeClient(config["root"])

def test_health(client):
    assert client.ping() is True
```

- fixture 依赖写在它自己的参数里；
- 子目录 `conftest.py` 可以覆盖父目录同名 fixture；测试模块里定义同名 fixture 也可以覆盖 `conftest.py` 里的；
- 注意：覆盖后若想在实现里调用被覆盖的旧 fixture，需要起不同的名字（同名参数会解析回新 fixture），所以一般推荐用不同名字而不是覆盖。

#### 3.2.8 常用内置 fixture（展开）

| fixture | 作用 | 常用 API / 示例 |
| --- | --- | --- |
| `tmp_path` | 每个测试独立临时目录（`pathlib.Path`），function scope，自动清理 | `p = tmp_path / "a.txt"` |
| `tmp_path_factory` | 手动创建临时目录（可用于 session/module scope）、`mktemp()`/`getbasetemp()` | `dir = tmp_path_factory.mktemp("data")` |
| `monkeypatch` | 临时修改环境变量、对象属性、字典项、`sys.path`、当前目录等，测试后自动还原 | `setattr(obj, name, value)`、`setenv(name, value)`、`delenv(name)`、`setitem(mapping, key, value)`、`delitem`、`setpath`、`syspath_prepend`、`chdir` |
| `capsys` | 捕获 Python 层 `sys.stdout`/`sys.stderr`（`readouterr()` 返回 `CaptureResult(out, err)`） | `out, err = capsys.readouterr()` |
| `capfd` | 捕获文件描述符级输出（含 C 扩展/子进程的 stdout） | 同上 |
| `caplog` | 捕获 logging 记录；可 `set_level`/`at_level` 设置级别 | `assert "failed" in caplog.text`、`caplog.records` |
| `request` | 当前测试/节点信息与动态能力 | `request.node.name`、`request.param`、`request.keywords`、`request.addfinalizer()`、`request.getfixturevalue("name")` |
| `pytestconfig` | 访问 pytest 配置、命令行参数、rootpath/ini 选项 | `pytestconfig.getoption("--maxfail")` |

示例：

```python
def test_tmp_path(tmp_path):
    p = tmp_path / "data.txt"
    p.write_text("hello", encoding="utf-8")
    assert p.read_text(encoding="utf-8") == "hello"


def test_monkeypatch(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "test-key")
    monkeypatch.setattr("my_module.TIMEOUT", 1)
    monkeypatch.setitem(SETTINGS, "mode", "fast")
    assert os.environ["MY_API_KEY"] == "test-key"


def test_capsys(capsys):
    print("hello")
    captured = capsys.readouterr()
    assert captured.out == "hello\n"


def test_caplog(caplog):
    import logging
    logging.getLogger("demo").warning("disk almost full")
    assert "disk almost full" in caplog.text
```

#### 3.2.9 fixture 参数化与间接参数化

（1）**fixture 自身参数化**：一个 fixture 有多个参数值，请求它的每个测试都会对所有值各跑一遍，通过 `request.param` 读取当前值：

```python
@pytest.fixture(params=["sqlite", "memory"])
def backend(request):
    return make_store(request.param)

def test_store(backend):     # 会跑两次：sqlite / memory
    assert backend.ping()
```

（2）**`@pytest.mark.parametrize`**：给测试函数参数传多组值，每组是独立测试用例：

```python
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1+1", 2),
        ("2*3", 6),
        ("10-4", 6),
    ],
)
def test_eval(text, expected):
    assert eval(text) == expected
```

- 失败只影响对应参数组合；用例 ID 默认带参数值；
- `pytest.param(..., id="case-name")` 自定义名字，`pytest.param(..., marks=pytest.mark.skip)` 单独标记某个组合；
- `indirect=True`（间接参数化）：参数名对应 fixture，参数值不直接传给测试，而是传给 fixture 的 `request.param`——适合参数化“配置/连接方式”并由 fixture 负责构造资源：

```python
@pytest.fixture
def db(request):
    return connect(request.param)

@pytest.mark.parametrize("db", ["memory", "file"], indirect=True)
def test_db(db):
    assert db.ok
```

#### 3.2.10 常见坑

1. **把 `fixture` 当成普通测试写**：fixture 函数名不要以 `test_` 开头，否则 pytest 可能把 fixture 本身也当测试收集/报错；fixture 名通常用名词（`db`、`client`、`config`），测试函数才用 `test_` 前缀。
2. **yield fixture 的清理要放 `finally`**：`yield db; db.close()` 如果测试里抛异常，pytest 仍会执行 teardown（通常没问题），但若清理前代码出错或需要释放多层资源，`try/finally` 更稳。
3. **scope 误用**：`session` fixture 里放可变列表、再在测试里 `append`，会造成测试互相污染；高 scope fixture 依赖低 scope fixture 会 `ScopeMismatch`。
4. **fixture 返回可变对象被测试改动**：默认 function scope 每次新建没问题；如果共享（module/session），测试里要 copy 或保持只读。
5. **依赖隐藏**：用 `request.getfixturevalue("x")` 动态获取 fixture 时，依赖关系对静态分析不可见、顺序不可控，除非确有必要，优先写在参数里。
6. **autouse fixture 太重**：每个测试都运行，避免做磁盘/网络/大计算；只在需要全局前后置时用。
7. **在 fixture 里直接 `assert`**：setup 失败会显示为 error（不是 failed）；有时这是预期的（前置条件不满足），但报错信息要清楚。
8. **conftest 里的 fixture 忘记 `autouse` 也要显式请求**：conftest 只负责“可发现”，不会自动执行（除了 `autouse=True` 的 fixture）。

### 3.3 Markers（标记）

```python
import pytest

@pytest.mark.skip(reason="未实现")
def test_skipped():
    pass

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")
def test_posix_only():
    pass

@pytest.mark.xfail(reason="已知 bug", strict=False)
def test_known_bug():
    assert 1 == 2
```

- `xfail` 预期失败（失败记 xfailed，不挂；若严格 `strict=True` 而意外通过会报错）；
- 自定义 marker 要在配置里声明（否则 `--strict-markers` 会报错），例如 DeerFlow `backend/pyproject.toml`：

```toml
[tool.pytest.ini_options]
markers = [
    "no_auto_user: disable the conftest autouse contextvar fixture for this test",
    "allow_blocking_io: opt out of the strict Blockbuster gate in tests/blocking_io/",
    "integration: tests that require an external service (e.g. Redis); skipped when unavailable",
    "live: tests that call real external APIs and require explicit opt-in",
    "bundled_extension: behavior tests owned by a bundled extension example; excluded from the core shards and run by the bundled extension CI job",
    "benchmark: tests for offline benchmark scripts under backend/scripts/benchmark/; excluded from the core shards and run by the benchmark CI job",
]
```

对应运行筛选：`pytest -m "live"`、`pytest -m "bundled_extension and not live"`、`pytest -m "not live"`。

### 3.4 异步测试

DeerFlow 使用 `pytest-asyncio`：

```python
import pytest

@pytest.mark.asyncio
async def test_async_fetch():
    result = await some_async_fn()
    assert result == "ok"
```

- 需要装饰 `@pytest.mark.asyncio`（或配置 `asyncio_mode = "auto"` 后自动识别，本项目是显式 marker 风格）；
- 可以装 `pytest-asyncio` + `pytest-split`（分片并行跑，配合 `make test-shard-N`）；
- 异步测试里注意用 `pytest.raises` 包 `await`，不要漏 `await`。

### 3.5 配置与常用命令行参数

配置文件优先级：`pytest.ini` → `pyproject.toml` 的 `[tool.pytest.ini_options]` → `tox.ini` → `setup.cfg`。常用选项：

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q"
markers = ["live: real API tests", "integration: needs external service"]
# asyncio_mode = "auto"   # 如需自动识别 async 测试
```

常用命令：

| 命令 | 作用 |
| --- | --- |
| `pytest` | 跑当前目录下测试 |
| `pytest tests/test_x.py` | 跑指定文件 |
| `pytest tests/test_x.py::test_name` | 跑单个测试函数 |
| `pytest -k "keyword"` | 按名称子串/表达式筛选用例 |
| `pytest -m "slow or integration"` / `-m "not live"` | 按 marker 筛选 |
| `pytest -x` | 第一个失败即停止 |
| `pytest --maxfail=2` | 失败 2 个停止 |
| `pytest -s` | 不捕获输出（看 print） |
| `pytest -v` / `-q` | 详细 / 简洁输出 |
| `pytest --lf` / `--ff` | 只跑上次失败 / 上次失败优先 |
| `pytest --collect-only -q` | 只收集用例不执行（看会发现哪些测试） |
| `pytest --durations=10` | 显示最慢的 10 个测试 |
| `pytest --tb=short` / `--tb=line` | 控制 traceback 详细程度 |
| `pytest --strict-markers` | 未声明的 marker 直接报错（防拼写错误） |

### 3.6 与 `unittest` 互操作

pytest 会自动发现并运行 `unittest.TestCase` 子类；但 `unittest.TestCase` 方法内不能直接使用 pytest fixture 参数注入（fixture 注入是 pytest 函数测试机制）。混合项目里可以逐步迁移：新测试用 pytest 函数 + fixture，老的 `TestCase` 保持能跑。

---

## 四、该选 unittest 还是 pytest？

| 场景 | 推荐 |
| --- | --- |
| 正常 Python 项目 / 本仓库 `backend/tests` | **pytest**：断言直观、fixture/parametrize/marker 强大，DeerFlow 的测试基础设施（`pytest-asyncio`、markers、`conftest.py`、分片）都围绕它 |
| 只依赖标准库、希望零安装即可运行（如学习 demo、脚本自检） | `unittest`（标准库，`python -m unittest` 即可） |
| 已有 unittest 测试 | 不必强行重写，pytest 可以一起跑；新增测试优先 pytest 风格 |

一个实用判断：如果代码需要复现本仓库 demo（`learning-notes/demos/`），我们用 unittest 保证无第三方依赖；进入 `backend/` 开发则用 pytest。

---

## 五、DeerFlow 后端的测试约定（实战速览）

从 `backend/AGENTS.md`、`backend/tests/AGENTS.md`、`backend/Makefile`、`backend/pyproject.toml` 可以总结：

1. **默认离线，不依赖网络/API key**：`make test` 跑离线套件；真实 API 测试用 `live` marker 且必须显式 `DEER_FLOW_RUN_LIVE_TESTS=1`（`make test-live`）。
2. **专门的 blocking-I/O 套件**：`make test-blocking-io` 跑 `tests/blocking_io`，用严格 gate 保证事件循环里不做阻塞 I/O；个别用例需用 `@pytest.mark.allow_blocking_io` 显式豁免。
3. **测试按模块归属**：行为变更要补进拥有该模块的既有测试套件，而不是每个 bug 新建文件；新增/删除行为时更新或删除过期测试（见 `AGENTS.md`）。
4. **markers**：`no_auto_user`、`allow_blocking_io`、`integration`、`live`、`bundled_extension`、`benchmark` 都在 `backend/pyproject.toml` 声明；核心 shard 排除 `bundled_extension` 与 `benchmark`，分别由独立 CI job 跑。
5. **异步测试**：`@pytest.mark.asyncio` + `pytest-asyncio`；分片用 `pytest-split` / 自定义 `scripts.pytest_file_shards`（`make test-shard-N`）。
6. **共享 fixture 放 `conftest.py`**：例如 `backend/tests/conftest.py` 设置 `sys.path`、mock 循环导入、提供 `run_lease_clock`；还有 autouse 的用户上下文 fixture（`no_auto_user` 可关闭）。
7. **mock 边界**：对 provider 的测试替换其**自己的传输层**（如 provider 自己的 `httpx` 引用/`_request`），不要 mock 规范化函数或最终输出——这样才真正验证边界行为（见 `community/AGENTS.md`）。
8. **在仓库根目录跑 backend 工具**用 `uv run --no-sync --project backend ...`；在 `backend/` 内用 `uv run pytest ...`；Windows 上 POSIX-only marker 要用 `os.name` 守卫。
9. **常用验证命令**：
   ```bash
   cd backend
   make test                       # 离线全量
   make test-blocking-io           # 阻塞 I/O 专项
   python -m pytest tests/path/test_x.py::test_name -q
   uv run pytest -m "bundled_extension and not live" tests/ -q
   ```

---

## 六、常见坑与建议

1. **测试文件/函数命名**：pytest 默认只收集 `test_*.py` 或 `*_test.py` 中的 `test_*` 函数/`Test*` 类；unittest 要求类继承 `TestCase`，否则 `discover` 不会跑。
2. **断言别写 `assert x` 不检查错误信息**：`assert result == expected` 比 `assert result` 更能定位；pytest 会自动显示两边值。
3. **`setUp`/`tearDown` 与 fixture 清理要成对**：临时文件优先用 `tmp_path`/`tmp_path_factory`，环境变量/属性修改优先用 `monkeypatch`；`yield` fixture 的清理代码在 `yield` 后且确保会被执行（不要 swallow 异常或忘记 `try/finally` 场景）。
4. **fixture 作用域不要滥用 session**：session 级可变状态会跨测试泄漏，导致测试顺序相关；默认 function scope 最安全。
5. **异步测试别忘记 `@pytest.mark.asyncio`**（除非开启 asyncio_mode=auto），否则 `async def test_...` 会被跳过/警告。
6. **测试别依赖执行顺序**：pytest 默认按文件/收集顺序执行，测试间不得共享可变全局状态；需要共享用 fixture 并把可变状态隔离。
7. **mock 别过深**：mock 内部私有实现会让测试变脆；mock 外部边界（HTTP transport、子进程、时间、随机数、环境变量）更稳。
8. **不要吞异常/宽泛 `except Exception: pass`**：会掩盖真实失败；断言异常用 `pytest.raises(ExpectedError)` / `assertRaises`，并尽量 `match=`。
9. **参数化命名**：用 `ids=` 或 `pytest.param(..., id=...)` 让失败信息可读；避免把巨大字典当参数 ID。
10. **flaky 测试**：避免真实 sleep/网络/时间依赖；使用可控时钟 fixture（如 `run_lease_clock`）或注入 transport。
11. **unittest 的 `expectedFailure` 是装饰器**：写在方法上 `@unittest.expectedFailure`，不是函数调用。
12. **pytest 运行 unittest 类时**：可以运行，但无法通过参数注入使用 pytest fixture；需要 fixture 就用普通 pytest 函数重写。

---

## 七、速查表

| 需求 | unittest | pytest |
| --- | --- | --- |
| 断言相等 | `self.assertEqual(a, b)` | `assert a == b` |
| 断言抛异常 | `with self.assertRaises(E):` | `with pytest.raises(E, match="..."):` |
| 浮点近似 | `self.assertAlmostEqual(a, b)` | `assert a == pytest.approx(b)` |
| 前置/后置 | `setUp` / `tearDown` | `@pytest.fixture`（`yield` 前后） |
| 类级准备 | `setUpClass` / `tearDownClass` | `@pytest.fixture(scope="class")` |
| 参数化 | 手写循环 + `self.subTest` | `@pytest.mark.parametrize` |
| 跳过 | `@unittest.skip` / `@unittest.skipIf` | `@pytest.mark.skip` / `@pytest.mark.skipif` |
| 预期失败 | `@unittest.expectedFailure` | `@pytest.mark.xfail` |
| 临时目录 | `tempfile.TemporaryDirectory()` 手动管理 | `tmp_path` fixture |
| 临时改环境/属性 | `unittest.mock.patch` + 手动还原 | `monkeypatch` / `monkeypatch.setattr` |
| 捕获输出 | `contextlib.redirect_stdout` / `capsys`（pytest 下） | `capsys` / `caplog` |
| Mock | `unittest.mock` | 同样可用 `unittest.mock`（或 `pytest-mock`） |
| 异步测试 | `IsolatedAsyncioTestCase`（3.8+） | `@pytest.mark.asyncio`（pytest-asyncio） |
| 运行方式 | `python -m unittest discover -s tests -v` | `pytest tests -q` / `pytest -k "xxx"` / `pytest -m "not live"` |

---

## 八、一句话总结

- `unittest` 是 Python 自带的 xUnit 测试框架：类 + `TestCase` 断言 + `setUp/tearDown`，零依赖但写法啰嗦；
- `pytest` 是事实标准测试框架：普通函数 + `assert`，核心是 **fixture（依赖注入/清理）+ parametrize（参数化）+ markers（分类筛选）**，支持异步与丰富插件，也能运行 unittest 用例；
- DeerFlow 后端以 pytest 为主（离线默认、markers、`conftest.py`、blocking-IO 专项、异步测试、分片），学习 demo 为了零依赖使用 unittest；两者测试思想相同，按场景选择即可。
