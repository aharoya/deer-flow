"""后端契约测试：代码/输出必须与 contracts/ 下的共享文件一致。

运行：python -m unittest discover -s backend -v
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from artifact import SCHEMA_VERSION, build_envelope
from slash import RESERVED_SLASH_SKILL_NAMES, SLASH_SKILL_RE, parse_leading_skill

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"


class SlashFixtureContractTest(unittest.TestCase):
    def test_reserved_names_match_fixture(self) -> None:
        contract = json.loads((CONTRACTS / "slash_skill_contract.json").read_text(encoding="utf-8"))
        self.assertEqual(set(RESERVED_SLASH_SKILL_NAMES), set(contract["reserved_slash_skill_names"]))

    def test_skill_name_pattern_matches_fixture(self) -> None:
        contract = json.loads((CONTRACTS / "slash_skill_contract.json").read_text(encoding="utf-8"))
        self.assertEqual(SLASH_SKILL_RE.pattern, contract["skill_name_pattern"])

    def test_behavior_matches_contract(self) -> None:
        self.assertEqual(parse_leading_skill("/data-analysis 帮我分析"), "data-analysis")
        self.assertIsNone(parse_leading_skill("/help me"))


class ArtifactSchemaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = json.loads((CONTRACTS / "artifact_envelope.v1.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(self.schema)
        self.validator = Draft202012Validator(self.schema)

    def test_valid_envelope(self) -> None:
        envelope = build_envelope("demo", [{"id": "ab12", "text": "hello"}])
        self.validator.validate(envelope)

    def test_version_constant_matches_schema(self) -> None:
        self.assertEqual(SCHEMA_VERSION, self.schema["properties"]["schema_version"]["const"])

    def test_invalid_envelopes_are_rejected(self) -> None:
        for bad in (
            build_envelope("", [{"id": "ab12", "text": "hello"}]),  # title minLength 1
            build_envelope("demo", [{"id": "AB12", "text": "hello"}]),  # id pattern ^[a-z0-9]{4}$
            build_envelope("demo", [{"id": "ab12", "text": "x" * 21}]),  # text maxLength 20
            build_envelope("demo", [{"id": "ab12", "text": "hello", "extra": 1}]),  # additionalProperties false
            build_envelope("demo", [{"id": "ab12", "text": "hello"}] * 4),  # maxItems 3
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(Exception):
                    self.validator.validate(bad)


if __name__ == "__main__":
    unittest.main()
