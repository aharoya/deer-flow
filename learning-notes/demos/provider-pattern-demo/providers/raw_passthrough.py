"""反面示例：结构合法但返回原始载荷、不带能力声明 / 不是正确形状的 provider。"""

from __future__ import annotations

from typing import Any

from contract import Capabilities, Capability


class GoodDeclarationBadPayload:
    """有 capabilities，但 search 返回的内容不经过 validate 直接透传（由调用方校验拦住）。"""

    capabilities = Capabilities(frozenset({Capability.SEARCH}))

    def search(self, query: str) -> Any:
        # 返回的不是 dict（比如字符串），契约校验会拒绝，而不是原样回给模型
        return "RAW-PAYLOAD-SHOULD-NEVER-REACH-MODEL"


class MissingCapabilities:
    """没有 capabilities 声明的 provider：加载阶段就拒绝。"""

    def search(self, query: str) -> dict[str, Any]:
        return {"query": query, "results": []}
