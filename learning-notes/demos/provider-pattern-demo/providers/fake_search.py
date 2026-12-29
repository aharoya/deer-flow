"""一个符合契约的 provider（类似 community/tavily/tools.py 的角色）。

工具/provider 只认自己的传输函数 `_request`，测试通过替换它来做离线边界测试
（对应 AGENTS.md：patch the provider's own httpx reference）。
"""

from __future__ import annotations

from typing import Any

from contract import Capabilities, Capability

API_HOST = "https://search.example.invalid/v1/search"

# 模块级单例：模拟真实项目里 `@tool` 装饰后的模块级工具对象
provider = None  # 文件末尾赋值


def _request(*, query: str, api_key: str | None, timeout: float = 10.0) -> dict[str, Any]:
    """真实实现应在这里用 HTTPX 调 API；demo 中测试会替换本函数。"""
    raise RuntimeError("network disabled in demo; patch _request with an offline transport")


class DemoSearchProvider:
    capabilities = Capabilities(frozenset({Capability.SEARCH}))

    def search(self, query: str) -> dict[str, Any]:
        # 运行时配置来自 config（这里模拟 extra 字段）
        api_key = None
        try:
            return _request(query=query, api_key=api_key)
        except Exception as exc:  # 诊断只报类型，不泄露查询/凭证
            raise RuntimeError(f"search request failed: {type(exc).__name__}") from None


provider = DemoSearchProvider()
