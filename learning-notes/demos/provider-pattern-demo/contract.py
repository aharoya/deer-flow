"""第一层：数据模型 + 能力声明 + Protocol（对应 deerflow/knowledge/contract.py）。

契约只依赖标准库，任何 provider / 调用方都围绕它编程。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from url_safety import safe_public_result_url


class Capability(StrEnum):
    SEARCH = "search"
    IMAGE = "image"


@dataclass(frozen=True)
class Capabilities:
    """Provider 显式声明自己支持哪些操作。"""

    operations: frozenset[str]

    def supports(self, operation: str) -> bool:
        return operation in self.operations


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str


@dataclass(frozen=True)
class SearchResult:
    query: str
    hits: tuple[SearchHit, ...]

    @classmethod
    def validate(cls, payload: Any) -> "SearchResult":
        """校验 provider 返回值，再交给上游使用（对应 RetrievalResult.model_validate）。

        规则与 community/AGENTS.md 一致：容器类型不对是格式错误；
        跳过非对象条目；结果 URL 必须过安全筛查。
        错误信息只说容器类型，不打印查询/凭证/payload 值。
        """
        if not isinstance(payload, dict):
            raise FormatError(f"provider returned {type(payload).__name__}, expected dict")
        raw_results = payload.get("results")
        if raw_results is None:
            results: list[Any] = []
        elif not isinstance(raw_results, list):
            raise FormatError(f"results container is {type(raw_results).__name__}, expected list")
        else:
            results = raw_results
            if results and not any(isinstance(item, dict) for item in results):
                raise FormatError("results is a non-empty list without any object")

        hits: list[SearchHit] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            title = item.get("title")
            url = item.get("url")
            if not isinstance(title, str) or not isinstance(url, str):
                continue
            if safe_public_result_url(url) is None:
                continue
            hits.append(SearchHit(title=title.strip(), url=url))
        query = payload.get("query")
        return cls(query=query if isinstance(query, str) else "", hits=tuple(hits))


class FormatError(ValueError):
    """响应结构不合法。"""


@runtime_checkable
class SearchProvider(Protocol):
    """一个搜索 provider 必须满足的最小契约。"""

    capabilities: Capabilities

    def search(self, query: str) -> dict[str, Any]:
        """返回原始载荷；由契约的 validate() 统一校验/规范化。"""
        ...
