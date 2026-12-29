"""运行时：读配置 → 加载 provider → 调用 → 校验/规范化 → 脱敏错误（对应 tools.py / providers.py 的调用链）。"""

from __future__ import annotations

import logging
from typing import Any

from contract import Capabilities, FormatError, SearchResult
from credentials import redact_secret
from loader import ToolConfig, load_provider

logger = logging.getLogger("provider_demo")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def run_search(
    query: str,
    configs: list[ToolConfig],
    *,
    tool_name: str = "web_search",
    secret: str | None = None,
) -> SearchResult:
    """按照 `tools:` 配置里 use 指定的实现执行搜索。

    失败信息统一脱敏：不把查询、URL、凭证或原始 payload 返回给模型。
    """
    cfg = next((c for c in configs if c.name == tool_name), None)
    if cfg is None:
        raise RuntimeError("search tool is not configured")

    try:
        provider = load_provider(cfg)
        capabilities = provider.capabilities
        if not isinstance(capabilities, Capabilities) or not capabilities.supports("search"):
            raise ValueError("search capability unavailable")
        payload: Any = provider.search(query)
        result = SearchResult.validate(payload)
    except FormatError as exc:
        # 只报容器类型（异常文本本身就是类型信息），不打印 payload 值
        safe_message = redact_secret(str(exc), secret)
        logger.warning("search response rejected (%s)", safe_message)
        raise RuntimeError("search provider returned malformed data") from None
    except Exception as exc:
        # 对应 AGENTS.md：诊断里只放异常类型，不打印查询/URL/凭证
        logger.warning("search failed (%s)", type(exc).__name__)
        raise RuntimeError("search failed; check the provider configuration") from None
    return result


def format_result(result: SearchResult) -> str:
    if not result.hits:
        return "No results."
    lines = [f"- {hit.title}: {hit.url}" for hit in result.hits]
    return "\n".join(lines)
