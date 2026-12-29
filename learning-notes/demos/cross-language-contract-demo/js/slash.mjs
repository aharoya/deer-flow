// 前端侧实现（对应 frontend/src/core/skills/slash.ts）。
export const RESERVED_SLASH_SKILL_NAMES = new Set([
  "agent",
  "help",
  "memory",
  "new",
  "status",
]);

export const SLASH_SKILL_RE = /^\/([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s+|$)/;

export function parseLeadingSkill(text) {
  const match = SLASH_SKILL_RE.exec(text);
  if (!match) return null;
  return RESERVED_SLASH_SKILL_NAMES.has(match[1]) ? null : match[1];
}
