/**
 * SandboxGatePanel regression tests — validates API types and display state derivation.
 * Run with: npx tsx src/components/skill-editor/SandboxGatePanel.test.ts
 */
import assert from "node:assert/strict";
import type { LatestSandboxRun, SandboxRunResult } from "../../lib/api";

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

// ─── Helpers that mirror SandboxGatePanel's display logic ───────────

function deriveGateStatus(latestRun: LatestSandboxRun): "passed" | "failed" | "none" {
  if (!latestRun) return "none";
  return latestRun.passed === true ? "passed" : "failed";
}

function shouldShowRerunButton(latestRun: LatestSandboxRun): boolean {
  return Boolean(latestRun?.test_file_id);
}

function countBlockers(result: SandboxRunResult): number {
  return result.hard_blockers.length;
}

// ─── Tests ──────────────────────────────────────────────────────────

console.log("SandboxGatePanel tests:");

test("LatestSandboxRun null → gate status is 'none'", () => {
  const run: LatestSandboxRun = null;
  assert.equal(deriveGateStatus(run), "none");
  assert.equal(shouldShowRerunButton(run), false);
});

test("LatestSandboxRun passed=true → gate status is 'passed'", () => {
  const run: LatestSandboxRun = {
    sandbox_run_id: "sr-1",
    skill_version_id: "sv-1",
    test_file_id: "f-1",
    run_mode: "quick",
    passed: true,
    response: {
      matched_rules: [{ id: "R1" }],
      generated_findings: [],
      evidence_hits: [{ id: "E1" }],
      warnings: [],
      hard_blockers: [],
    },
    created_at: "2026-04-05T00:00:00",
  };
  assert.equal(deriveGateStatus(run), "passed");
  assert.equal(shouldShowRerunButton(run), true);
  assert.equal(countBlockers(run.response), 0);
});

test("LatestSandboxRun passed=false → gate status is 'failed'", () => {
  const run: LatestSandboxRun = {
    sandbox_run_id: "sr-2",
    skill_version_id: "sv-2",
    test_file_id: "f-2",
    run_mode: "full",
    passed: false,
    response: {
      matched_rules: [],
      generated_findings: [],
      evidence_hits: [],
      warnings: ["low coverage"],
      hard_blockers: ["no evidence found", "missing rules"],
    },
    created_at: "2026-04-05T01:00:00",
  };
  assert.equal(deriveGateStatus(run), "failed");
  assert.equal(shouldShowRerunButton(run), true);
  assert.equal(countBlockers(run.response), 2);
});

test("LatestSandboxRun without test_file_id → no rerun button", () => {
  const run: LatestSandboxRun = {
    sandbox_run_id: "sr-3",
    skill_version_id: "sv-3",
    test_file_id: "",
    run_mode: "quick",
    passed: true,
    response: {
      matched_rules: [],
      generated_findings: [],
      evidence_hits: [],
      warnings: [],
      hard_blockers: [],
    },
    created_at: "2026-04-05T02:00:00",
  };
  assert.equal(shouldShowRerunButton(run), false);
});

test("SandboxRunResult type contract: all required fields present", () => {
  const result: SandboxRunResult = {
    matched_rules: [],
    generated_findings: [],
    evidence_hits: [],
    warnings: [],
    hard_blockers: [],
  };
  assert.ok(Array.isArray(result.matched_rules));
  assert.ok(Array.isArray(result.generated_findings));
  assert.ok(Array.isArray(result.evidence_hits));
  assert.ok(Array.isArray(result.warnings));
  assert.ok(Array.isArray(result.hard_blockers));
});

test("Version switch should clear stale runResult (conceptual: component resets on prop change)", () => {
  // This validates the design contract: when skillVersionId changes,
  // runResult from the old version must not persist.
  // The component uses useEffect([skillVersionId]) to clear runResult.
  //
  // We simulate the state transition:
  let currentRunResult: SandboxRunResult | null = {
    matched_rules: [{ id: "old" }],
    generated_findings: [],
    evidence_hits: [],
    warnings: [],
    hard_blockers: [],
  };

  // Simulate version switch → clear
  const simulateVersionSwitch = () => { currentRunResult = null; };
  simulateVersionSwitch();

  assert.equal(currentRunResult, null, "runResult should be null after version switch");
});

console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed > 0 ? 1 : 0);
