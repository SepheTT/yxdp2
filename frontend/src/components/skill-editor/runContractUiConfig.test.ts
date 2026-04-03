/**
 * Tests for runContractUiConfig — scope-aware field visibility/editability rules.
 * Run with: npx tsx src/components/skill-editor/runContractUiConfig.test.ts
 */
import assert from "node:assert/strict";
import { getRunContractUiConfig } from "./runContractUiConfig";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${e}`);
    failed++;
  }
}

test("general scope: needs_case is readonly, supports_case_upload is hidden", () => {
  const cfg = getRunContractUiConfig("general");
  assert.equal(cfg.needs_case.readonly, true);
  assert.equal(cfg.supports_case_upload.visible, false);
  assert.equal(cfg.needs_kb_selector.visible, true);
  assert.equal(cfg.needs_kb_selector.readonly, false);
});

test("case scope: needs_case is readonly, supports_case_upload is visible and editable", () => {
  const cfg = getRunContractUiConfig("case");
  assert.equal(cfg.needs_case.readonly, true);
  assert.equal(cfg.supports_case_upload.visible, true);
  assert.equal(cfg.supports_case_upload.readonly, false);
});

test("all 3 always-editable fields are visible and editable in general scope", () => {
  const cfg = getRunContractUiConfig("general");
  assert.equal(cfg.needs_kb_selector.visible, true);
  assert.equal(cfg.needs_kb_selector.readonly, false);
  assert.equal(cfg.needs_rule_selector.visible, true);
  assert.equal(cfg.needs_rule_selector.readonly, false);
  assert.equal(cfg.needs_data_source.visible, true);
  assert.equal(cfg.needs_data_source.readonly, false);
});

test("unknown scope falls back to case-like rules (aligned with backend infer_skill_scope)", () => {
  const cfg = getRunContractUiConfig("unknown_future_scope");
  assert.equal(cfg.needs_case.readonly, true);
  assert.equal(cfg.supports_case_upload.visible, true,
    "unknown scope should behave like case (backend default)");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
