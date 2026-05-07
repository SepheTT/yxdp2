/**
 * Run with: npx tsx src/components/skill-editor/regressionGateUtils.test.ts
 */
import assert from "node:assert/strict";

import {
  buildReleaseNote,
  diffKindLabel,
  evaluateRegressionGate,
  formatSuiteUpdatedAt,
  groupDiffChanges,
  loadedSuiteStatusText,
  chooseRegressionSuiteToLoad,
  mergeRegressionSuiteList,
  planRegressionSuiteAutoLoad,
  shouldClearDeletedRegressionSuiteSelection,
  shouldConfirmRegressionSuiteOverwrite,
  shouldReplaceBatchCasesOnSuiteSwitch,
  sortRegressionSuites,
} from "./regressionGateUtils";

let passed = 0;
let failed = 0;

async function test(name: string, fn: () => void | Promise<void>) {
  try {
    await fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${error}`);
    failed++;
  }
}

console.log("Regression gate utility tests:");

void (async () => {
  await test("release note prepends manual note and preserves automatic summary", () => {
    assert.equal(buildReleaseNote("", "auto"), "auto");
    assert.equal(buildReleaseNote("业务说明", "auto"), "业务说明\nauto");
    assert.equal(buildReleaseNote("  业务说明  ", "auto"), "业务说明\nauto");
  });

  await test("gate is open when no server suite exists", () => {
    const result = evaluateRegressionGate({
      suiteCount: 0,
      selectedSuiteLoaded: false,
      batchResult: null,
      batchStale: false,
      batchResultSnapshot: "",
      batchPayloadSnapshot: "",
    });
    assert.equal(result.required, false);
    assert.equal(result.passed, true);
  });

  await test("gate fails closed while suite list is loading or failed", () => {
    const base = {
      suiteCount: 0,
      selectedSuiteLoaded: false,
      batchResult: null,
      batchStale: false,
      batchResultSnapshot: "",
      batchPayloadSnapshot: "",
    };
    assert.equal(evaluateRegressionGate({ ...base, suiteLoadStatus: "loading" }).passed, false);
    assert.equal(evaluateRegressionGate({ ...base, suiteLoadStatus: "error" }).passed, false);
  });

  await test("gate requires loaded suite, fresh result, zero failures and at least one assertion", () => {
    const base = {
      suiteCount: 1,
      selectedSuiteLoaded: true,
      batchResult: { total: 2, passed: 1, failed: 0 },
      batchStale: false,
      batchResultSnapshot: "snapshot",
      batchPayloadSnapshot: "snapshot",
    };
    assert.equal(evaluateRegressionGate(base).passed, true);
    assert.equal(evaluateRegressionGate({ ...base, selectedSuiteLoaded: false }).passed, false);
    assert.equal(evaluateRegressionGate({ ...base, batchStale: true }).passed, false);
    assert.equal(evaluateRegressionGate({ ...base, batchResultSnapshot: "old" }).passed, false);
    assert.equal(evaluateRegressionGate({ ...base, batchResult: { total: 2, passed: 1, failed: 1 } }).passed, false);
    assert.equal(evaluateRegressionGate({ ...base, batchResult: { total: 2, passed: 0, failed: 0 } }).passed, false);
  });

  await test("suite loaded status distinguishes selected, modified and unloaded suites", () => {
    const suite = {
      suite_id: "suite-1",
      skill_id: "skill-1",
      archetype: "decision_tree" as const,
      suite_name: "Smoke",
      cases: [],
      is_default: false,
    };
    assert.equal(loadedSuiteStatusText(suite, "suite-1", true), "已加载");
    assert.equal(loadedSuiteStatusText(suite, "suite-1", false), "已修改");
    assert.equal(loadedSuiteStatusText(suite, "other", true), "未加载");
  });

  await test("diff grouping keeps added, removed and changed buckets separate", () => {
    const grouped = groupDiffChanges({
      skill_id: "skill-1",
      base_version_id: "base",
      target_version_id: "target",
      archetype: "decision_tree",
      total_changes: 3,
      summary: {},
      changes: [
        { path: "criteria.a", label: "A", before: null, after: "A", kind: "added" },
        { path: "criteria.b", label: "B", before: "B", after: null, kind: "removed" },
        { path: "criteria.c", label: "C", before: "C", after: "C2", kind: "changed" },
      ],
    });
    assert.equal(grouped.added.length, 1);
    assert.equal(grouped.removed.length, 1);
    assert.equal(grouped.changed.length, 1);
  });

  await test("diff grouping treats unknown kind as changed defensively", () => {
    const grouped = groupDiffChanges({
      skill_id: "skill-1",
      base_version_id: "base",
      target_version_id: "target",
      archetype: "decision_tree",
      total_changes: 1,
      summary: {},
      changes: [
        { path: "criteria.unknown", label: "Unknown", before: "A", after: "B", kind: "unexpected" as "changed" },
      ],
    });
    assert.equal(grouped.added.length, 0);
    assert.equal(grouped.removed.length, 0);
    assert.equal(grouped.changed.length, 1);
  });

  await test("diff kind labels map all supported states", () => {
    assert.equal(diffKindLabel("added"), "新增");
    assert.equal(diffKindLabel("removed"), "删除");
    assert.equal(diffKindLabel("changed"), "修改");
  });

  await test("suite updated-at formatter keeps empty and invalid values stable", () => {
    assert.equal(formatSuiteUpdatedAt(), "");
    assert.equal(formatSuiteUpdatedAt("not-a-date"), "not-a-date");
  });

  await test("suite helpers keep default first and choose current before default", () => {
    const suites = [
      {
        suite_id: "suite-old",
        skill_id: "skill-1",
        archetype: "decision_tree" as const,
        suite_name: "Old",
        cases: [],
        is_default: false,
        updated_at: "2026-01-01T00:00:00Z",
      },
      {
        suite_id: "suite-default",
        skill_id: "skill-1",
        archetype: "decision_tree" as const,
        suite_name: "Default",
        cases: [],
        is_default: true,
        updated_at: "2025-01-01T00:00:00Z",
      },
    ];
    assert.equal(sortRegressionSuites(suites)[0].suite_id, "suite-default");
    assert.equal(chooseRegressionSuiteToLoad(suites, "")?.suite_id, "suite-default");
    assert.equal(chooseRegressionSuiteToLoad(suites, "suite-old")?.suite_id, "suite-old");
    const merged = mergeRegressionSuiteList(suites, { ...suites[0], suite_name: "Old updated", is_default: true });
    assert.equal(merged.length, 2);
    assert.equal(merged[0].suite_name, "Old updated");
    assert.equal(merged[1].is_default, false);
  });

  await test("suite auto-load only replaces batch cases when there is no local edit", () => {
    assert.equal(
      shouldReplaceBatchCasesOnSuiteSwitch({ currentSuiteId: "", selectedSuiteLoaded: false }),
      true,
    );
    assert.equal(
      shouldReplaceBatchCasesOnSuiteSwitch({
        currentSuiteId: "",
        hasLocalBatchCasesEdit: true,
        selectedSuiteLoaded: false,
      }),
      false,
    );
    assert.equal(
      shouldReplaceBatchCasesOnSuiteSwitch({ currentSuiteId: "suite-1", selectedSuiteLoaded: true }),
      true,
    );
    assert.equal(
      shouldReplaceBatchCasesOnSuiteSwitch({ currentSuiteId: "suite-1", selectedSuiteLoaded: false }),
      false,
    );
    assert.equal(
      shouldReplaceBatchCasesOnSuiteSwitch({
        currentSuiteId: "suite-1",
        hasLocalBatchCasesEdit: true,
        selectedSuiteLoaded: false,
      }),
      false,
    );
  });

  await test("suite overwrite confirm is required only for dirty update mode", () => {
    assert.equal(
      shouldConfirmRegressionSuiteOverwrite({
        mode: "update",
        hasSelectedSuite: true,
        selectedSuiteLoaded: false,
      }),
      true,
    );
    assert.equal(
      shouldConfirmRegressionSuiteOverwrite({
        mode: "update",
        hasSelectedSuite: true,
        selectedSuiteLoaded: true,
      }),
      false,
    );
    assert.equal(
      shouldConfirmRegressionSuiteOverwrite({
        mode: "create",
        hasSelectedSuite: false,
        selectedSuiteLoaded: false,
      }),
      false,
    );
    assert.equal(
      shouldConfirmRegressionSuiteOverwrite({
        mode: "update",
        hasSelectedSuite: false,
        selectedSuiteLoaded: false,
      }),
      false,
    );
  });

  await test("suite deletion only clears the currently selected suite", () => {
    assert.equal(
      shouldClearDeletedRegressionSuiteSelection({
        currentSuiteId: "suite-1",
        deletedSuiteId: "suite-1",
      }),
      true,
    );
    assert.equal(
      shouldClearDeletedRegressionSuiteSelection({
        currentSuiteId: "suite-2",
        deletedSuiteId: "suite-1",
      }),
      false,
    );
  });

  await test("suite auto-load plan centralizes default fallback and local case preservation", () => {
    const suites = [
      {
        suite_id: "suite-current",
        skill_id: "skill-1",
        archetype: "decision_tree" as const,
        suite_name: "Current",
        cases: [],
        is_default: false,
      },
      {
        suite_id: "suite-default",
        skill_id: "skill-1",
        archetype: "decision_tree" as const,
        suite_name: "Default",
        cases: [],
        is_default: true,
      },
    ];
    assert.deepEqual(
      planRegressionSuiteAutoLoad({
        suites,
        currentSuiteId: "suite-current",
        selectedSuiteLoaded: false,
      }),
      {
        suiteToLoad: suites[0],
        shouldClearSelection: false,
        shouldChangeSelection: false,
        shouldReplaceBatchCases: false,
        shouldPreserveBatchCases: false,
      },
    );
    assert.deepEqual(
      planRegressionSuiteAutoLoad({
        suites,
        currentSuiteId: "suite-current",
        selectedSuiteLoaded: true,
      }),
      {
        suiteToLoad: suites[0],
        shouldClearSelection: false,
        shouldChangeSelection: false,
        shouldReplaceBatchCases: false,
        shouldPreserveBatchCases: false,
      },
    );
    assert.deepEqual(
      planRegressionSuiteAutoLoad({
        suites,
        currentSuiteId: "missing-suite",
        selectedSuiteLoaded: true,
      }),
      {
        suiteToLoad: suites[1],
        shouldClearSelection: false,
        shouldChangeSelection: true,
        shouldReplaceBatchCases: true,
        shouldPreserveBatchCases: false,
      },
    );
    assert.deepEqual(
      planRegressionSuiteAutoLoad({
        suites,
        currentSuiteId: "",
        hasLocalBatchCasesEdit: true,
        selectedSuiteLoaded: false,
      }),
      {
        suiteToLoad: suites[1],
        shouldClearSelection: false,
        shouldChangeSelection: true,
        shouldReplaceBatchCases: false,
        shouldPreserveBatchCases: true,
      },
    );
    assert.deepEqual(
      planRegressionSuiteAutoLoad({
        suites: [],
        currentSuiteId: "",
        selectedSuiteLoaded: false,
      }),
      {
        suiteToLoad: null,
        shouldClearSelection: false,
        shouldChangeSelection: false,
        shouldReplaceBatchCases: false,
        shouldPreserveBatchCases: false,
      },
    );
    assert.deepEqual(
      planRegressionSuiteAutoLoad({
        suites: [suites[0]],
        currentSuiteId: "missing-suite",
        selectedSuiteLoaded: true,
      }),
      {
        suiteToLoad: null,
        shouldClearSelection: true,
        shouldChangeSelection: false,
        shouldReplaceBatchCases: false,
        shouldPreserveBatchCases: false,
      },
    );
    assert.deepEqual(
      planRegressionSuiteAutoLoad({
        suites: [],
        currentSuiteId: "suite-current",
        hasLocalBatchCasesEdit: true,
        selectedSuiteLoaded: true,
      }),
      {
        suiteToLoad: null,
        shouldClearSelection: true,
        shouldChangeSelection: false,
        shouldReplaceBatchCases: false,
        shouldPreserveBatchCases: true,
      },
    );
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed > 0 ? 1 : 0);
})();
