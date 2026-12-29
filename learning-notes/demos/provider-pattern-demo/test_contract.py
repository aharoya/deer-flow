"""离线边界测试：替换 provider 自己的 `_request` 传输层，不 mock 规范化逻辑或最终输出。

运行：python -m unittest test_contract.py -v
"""

from __future__ import annotations

import unittest

import credentials
import providers.fake_search as fake_search
from contract import FormatError, SearchResult
from loader import ToolConfig, load_provider
from runtime import format_result, run_search
from url_safety import safe_public_result_url


class OfflineTransportTest(unittest.TestCase):
    def setUp(self) -> None:
        self._original_request = fake_search._request

    def tearDown(self) -> None:
        fake_search._request = self._original_request

    def _patch(self, payload: dict) -> None:
        # 修改 provider 模块自己的引用（等价于 patch provider 的 httpx）
        fake_search._request = lambda **kwargs: payload

    def test_valid_payload_is_normalized_and_unsafe_urls_are_screened(self) -> None:
        self._patch(
            {
                "query": "deer-flow",
                "results": [
                    {"title": "Docs", "url": "https://docs.example.com/a"},
                    "not-an-object",  # 非对象条目跳过
                    {"title": "Evil", "url": "http://localhost/admin"},  # 私有地址被筛掉
                    {"title": "NoCreds", "url": "https://user:pass@example.com/x"},  # 内嵌凭证被筛掉
                    {"title": "BadTitle", "url": 123},  # 字段类型错误跳过
                ],
            }
        )
        result = run_search("deer-flow", [ToolConfig(name="web_search", use="providers.fake_search:provider")])
        self.assertEqual(result.query, "deer-flow")
        self.assertEqual([(h.title, h.url) for h in result.hits], [("Docs", "https://docs.example.com/a")])
        self.assertIn("Docs: https://docs.example.com/a", format_result(result))

    def test_malformed_container_is_rejected_without_leaking_payload(self) -> None:
        self._patch({"query": "secret-query", "results": "not-a-list"})
        with self.assertRaises(RuntimeError) as ctx:
            run_search("secret-query", [ToolConfig(name="web_search", use="providers.fake_search:provider")])
        self.assertNotIn("secret-query", str(ctx.exception))
        self.assertNotIn("not-a-list", str(ctx.exception))

    def test_empty_results_is_empty_search_not_error(self) -> None:
        self._patch({"query": "q", "results": []})
        result = run_search("q", [ToolConfig(name="web_search", use="providers.fake_search:provider")])
        self.assertEqual(result.hits, ())
        self.assertEqual(format_result(result), "No results.")

    def test_missing_results_or_non_object_list_is_format_error(self) -> None:
        with self.assertRaises(FormatError):
            SearchResult.validate({"results": [1, 2, 3]})
        with self.assertRaises(FormatError):
            SearchResult.validate(["not", "a", "dict"])

    def test_provider_missing_capabilities_is_rejected_at_load(self) -> None:
        with self.assertRaises(ValueError):
            load_provider(ToolConfig(name="web_search", use="providers.raw_passthrough:MissingCapabilities"))

    def test_provider_returning_non_dict_is_rejected_at_runtime(self) -> None:
        with self.assertRaises(RuntimeError):
            run_search(
                "q",
                [ToolConfig(name="web_search", use="providers.raw_passthrough:GoodDeclarationBadPayload")],
            )

    def test_bad_use_path_is_rejected_with_format_error(self) -> None:
        with self.assertRaises(RuntimeError):
            run_search("q", [ToolConfig(name="web_search", use="not.a.path")])

    def test_redaction_and_url_safety(self) -> None:
        self.assertEqual(credentials.redact_secret("token=abc123 failed", "abc123"), "token=*** failed")
        self.assertIsNotNone(safe_public_result_url("https://example.com/ok"))
        self.assertIsNone(safe_public_result_url("javascript:alert(1)"))
        self.assertIsNone(safe_public_result_url("http://169.254.169.254/latest/meta-data/"))


if __name__ == "__main__":
    unittest.main()
