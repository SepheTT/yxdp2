/**
 * Tests for skillRunStatus helpers.
 * Run with: npx tsx src/components/skill-run/skillRunStatus.test.ts
 */
import assert from "node:assert/strict";
import {
  getCancelSkillRunToastMessage,
  getSkillRunEventStatusMeta,
  getSkillRunStatusMeta,
  isCancellableSkillRunStatus,
  isTerminalSkillRunStatus,
} from "./skillRunStatus";
import { CheckCircle2, CircleSlash2, Clock3, Loader2, ShieldAlert } from "lucide-react";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed += 1;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${error}`);
    failed += 1;
  }
}

console.log("skill-run-status tests:");

test("enqueueing uses queued-style secondary status without throwing", () => {
  const meta = getSkillRunStatusMeta("enqueueing");
  assert.equal(meta.badge, "secondary");
  assert.equal(meta.label, "排队中");
});

test("cancel_requested maps to warning state", () => {
  const meta = getSkillRunStatusMeta("cancel_requested");
  assert.equal(meta.badge, "warning");
  assert.equal(meta.label, "取消中");
  assert.equal(meta.icon, Clock3);
});

test("shared icon mapping follows the frozen visual contract", () => {
  assert.equal(getSkillRunStatusMeta("running").icon, Loader2);
  assert.equal(getSkillRunStatusMeta("success").icon, CheckCircle2);
  assert.equal(getSkillRunStatusMeta("blocked").icon, ShieldAlert);
  assert.equal(getSkillRunStatusMeta("cancelled").icon, CircleSlash2);
});

test("unknown status falls back safely", () => {
  const meta = getSkillRunStatusMeta("mystery");
  assert.equal(meta.badge, "secondary");
  assert.equal(meta.label, "未知状态");
});

test("terminal and cancellable helpers stay in sync with status model", () => {
  assert.equal(isTerminalSkillRunStatus("cancelled"), true);
  assert.equal(isTerminalSkillRunStatus("running"), false);
  assert.equal(isCancellableSkillRunStatus("running"), true);
  assert.equal(isCancellableSkillRunStatus("success"), false);
});

test("cancel toast message matches final and in-flight states", () => {
  assert.equal(getCancelSkillRunToastMessage("cancelled"), "运行已取消");
  assert.equal(getCancelSkillRunToastMessage("cancel_requested"), "已提交取消请求");
});

test("event status helper maps workflow progress labels", () => {
  const meta = getSkillRunEventStatusMeta("start");
  assert.equal(meta.badge, "info");
  assert.equal(meta.label, "开始");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
