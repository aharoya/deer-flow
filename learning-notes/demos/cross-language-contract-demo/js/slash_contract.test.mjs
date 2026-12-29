// 前端契约测试：读取同一份 contracts/slash_skill_contract.json 断言实现与之一致。
// 运行：node --test js/slash_contract.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  RESERVED_SLASH_SKILL_NAMES,
  SLASH_SKILL_RE,
  parseLeadingSkill,
} from "./slash.mjs";

const contract = JSON.parse(
  readFileSync(
    new URL("../contracts/slash_skill_contract.json", import.meta.url),
    "utf-8",
  ),
);

test("reserved names match the shared contract fixture", () => {
  assert.deepEqual(
    [...RESERVED_SLASH_SKILL_NAMES].sort(),
    [...contract.reserved_slash_skill_names].sort(),
  );
});

test("skill-name grammar matches the shared contract fixture", () => {
  // 两边都用 RegExp 构造 normalized source，避免 JS 的 `\/` 转义差异。
  assert.equal(
    SLASH_SKILL_RE.source,
    new RegExp(contract.skill_name_pattern).source,
  );
});

test("behavior matches contract", () => {
  assert.equal(parseLeadingSkill("/data-analysis help"), "data-analysis");
  assert.equal(parseLeadingSkill("/help me"), null);
});
