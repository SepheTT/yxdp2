/**
 * Pure function tests for skill-launch helpers.
 * Run with: npx tsx src/lib/skill-launch.test.ts
 */
import { getSkillEntryShellLabel, getSkillPrimaryRunHref } from "./skill-launch";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`  ✗ ${name}`);
    console.log(`    ${error}`);
  }
}

function assert(condition: boolean, message = "assertion failed") {
  if (!condition) {
    throw new Error(message);
  }
}

console.log("skill-launch tests:");

test("chat shell resolves to run entry href", () => {
  assert(getSkillPrimaryRunHref("skill-1", "chat") === "/skills/skill-1/run");
});

test("case shell resolves to case entry href", () => {
  assert(getSkillPrimaryRunHref("skill-1", "case_workspace") === "/skills/skill-1/case");
});

test("legacy general run shell resolves to run entry href", () => {
  assert(getSkillPrimaryRunHref("skill-1", "general_run") === "/skills/skill-1/run");
});

test("launch contract fallback resolves non-case skills to run and case skills to case", () => {
  assert(
    getSkillPrimaryRunHref(
      "skill-1",
      null,
      { mode: "chat", result_surface: "chat_session", entry_label: "开始对话", supports_inline_edit: false, export_formats: [], history_mode: "session" },
    ) === "/skills/skill-1/run",
  );
  assert(
    getSkillPrimaryRunHref(
      "skill-1",
      { mode: "workspace", result_surface: "workspace_editor", entry_label: "打开工作台", supports_inline_edit: true, export_formats: [], history_mode: "session" },
    ) === "/skills/skill-1/case",
  );
  assert(getSkillPrimaryRunHref("skill-1", null) === "/skills/skill-1/run");
});

test("entry shell label normalizes legacy shell and can fall back to launch contract", () => {
  assert(getSkillEntryShellLabel("chat") === null);
  assert(getSkillEntryShellLabel("case_workspace") === "病历处理");
  assert(getSkillEntryShellLabel("general_run") === null);
  assert(
    getSkillEntryShellLabel(
      null,
      { mode: "chat", result_surface: "chat_session", entry_label: "开始对话", supports_inline_edit: false, export_formats: [], history_mode: "session" },
    ) === null,
  );
});

test("default assistant opens ordinary chat", () => {
  assert(getSkillPrimaryRunHref("platform-default-agent-chat", "chat") === "/chat");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
