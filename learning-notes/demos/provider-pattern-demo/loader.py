"""`use: module:Symbol` 的加载与契约校验（对应 reflection/resolvers.py + 各 provider 装配逻辑）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module
from typing import Any

from contract import Capabilities, Capability


@dataclass(frozen=True)
class ToolConfig:
    name: str
    use: str
    extras: dict[str, Any] = field(default_factory=dict)


def resolve_variable(variable_path: str) -> Any:
    """解析 `pkg.mod:symbol`；格式错误统一报 ImportError，缺依赖给出安装提示。"""
    try:
        module_path, variable_name = variable_path.rsplit(":", 1)
    except ValueError:
        raise ImportError(
            f"{variable_path} doesn't look like a variable path. Example: pkg.module:symbol"
        ) from None
    if (
        not module_path
        or not variable_name
        or ":" in module_path
        or module_path.startswith(".")
        or module_path.endswith(".")
        or any(ch.isspace() for ch in module_path)
        or any(ch.isspace() for ch in variable_name)
    ):
        raise ImportError(
            f"{variable_path} doesn't look like a variable path. Example: pkg.module:symbol"
        )
    try:
        module = import_module(module_path)
    except ImportError as exc:
        raise ImportError(f"Could not import module {module_path}: {exc}") from None
    try:
        return getattr(module, variable_name)
    except AttributeError:
        raise ImportError(
            f"Module {module_path} does not define a {variable_name} attribute/class"
        ) from None


def validate_provider(provider: Any) -> None:
    """加载时校验契约：能力声明必须合法且支持所需操作，方法必须可调用。"""
    capabilities = getattr(provider, "capabilities", None)
    if not isinstance(capabilities, Capabilities):
        raise ValueError("provider must declare a Capabilities instance")
    if not capabilities.supports(Capability.SEARCH):
        raise ValueError("provider capabilities must include the 'search' operation")
    if not callable(getattr(provider, "search", None)):
        raise ValueError("provider must implement a callable search(query) method")


def load_provider(cfg: ToolConfig) -> Any:
    provider = resolve_variable(cfg.use)
    validate_provider(provider)
    return provider
