/**
 * Run with: npx tsx src/components/skill-editor/workflow-mode/workflow-canvas-focus.test.ts
 */
import {
  collectBranchEdgeIds,
  collectMainPathEdgeIds,
  formatFocusControlMeta,
  getCanvasFocusState,
  getFocusControlMeta,
  getFocusModeForEdge,
  getFocusPathLanes,
  type NodeFeedbackSummary,
} from "./workflow-canvas-focus";
import { createWorkflowCondition, createWorkflowStep } from "./workflow-definition";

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

function assert(condition: boolean, msg = "assertion failed") {
  if (!condition) {
    throw new Error(msg);
  }
}

const mainSteps = [
  createWorkflowStep({ nodeId: "skill_1", skillId: "a", skillName: "Main one" }),
  createWorkflowStep({ nodeId: "skill_2", skillId: "b", skillName: "Main two" }),
];
const condition = createWorkflowCondition();
condition.yesSteps = [
  createWorkflowStep({ nodeId: "yes_1", skillId: "yes-1", skillName: "Yes one" }),
];
condition.noSteps = [
  createWorkflowStep({ nodeId: "no_1", skillId: "no-1", skillName: "No one" }),
  createWorkflowStep({ nodeId: "no_2", skillId: "no-2", skillName: "No two" }),
];
const feedback: NodeFeedbackSummary = {
  skill_1: { issueCount: 1, warningCount: 0 },
  yes_1: { issueCount: 0, warningCount: 2 },
  no_1: { issueCount: 0, warningCount: 1 },
  no_2: { issueCount: 1, warningCount: 0 },
  condition_1: { issueCount: 0, warningCount: 1 },
};

console.log("workflow-canvas-focus tests:");

test("getCanvasFocusState auto-focuses main path for selected main step", () => {
  const focus = getCanvasFocusState("skill_2", mainSteps, condition, "auto");
  assert(focus.label === "聚焦主流程", `unexpected label: ${focus.label}`);
  assert(focus.activeEdgeIds.has("start_1__skill_1"), "expected main path to include first edge");
  assert(focus.dimmedNodeIds.has("yes_1"), "expected yes branch nodes to dim in main focus");
  assert(focus.dimmedNodeIds.has("no_1"), "expected no branch nodes to dim in main focus");
});

test("getCanvasFocusState auto-focuses selected yes branch and dims opposite branch", () => {
  const focus = getCanvasFocusState("yes_1", mainSteps, condition, "auto");
  assert(focus.label === "聚焦 YES 分支", `unexpected label: ${focus.label}`);
  assert(focus.activeEdgeIds.has("condition_1__yes__yes_1"), "expected yes edge to be active");
  assert(focus.dimmedNodeIds.has("no_1"), "expected no branch node to dim");
  assert(focus.dimmedActionIds.has("action_no_terminal"), "expected opposite branch action to dim");
});

test("getFocusPathLanes returns dual lanes for condition focus", () => {
  const lanes = getFocusPathLanes("condition_1", mainSteps, condition, "auto");
  assert(lanes.length === 2, `expected 2 lanes, got ${lanes.length}`);
  assert(lanes[0]?.label === "YES 路径", `unexpected first lane: ${lanes[0]?.label}`);
  assert(lanes[1]?.label === "NO 路径", `unexpected second lane: ${lanes[1]?.label}`);
  assert(lanes[0]?.nodes.at(-1)?.label === "End", "expected yes lane to end with End");
  assert(lanes[1]?.nodes.at(-1)?.label === "End", "expected no lane to end with End");
});

test("getFocusModeForEdge distinguishes main, yes, no, and condition edges", () => {
  const mainEdge = collectMainPathEdgeIds(mainSteps, condition)[0]!;
  const yesEdge = collectBranchEdgeIds("yes", condition)[0]!;
  const noEdge = collectBranchEdgeIds("no", condition)[0]!;

  assert(getFocusModeForEdge(mainEdge, mainSteps, condition) === "main", "expected main edge focus");
  assert(getFocusModeForEdge(yesEdge, mainSteps, condition) === "yes", "expected yes edge focus");
  assert(getFocusModeForEdge(noEdge, mainSteps, condition) === "no", "expected no edge focus");
  assert(getFocusModeForEdge("condition_1__mystery__end_1", mainSteps, condition) === "condition", "expected fallback condition focus");
});

test("focus control meta and formatting summarize step counts and issues", () => {
  const mainMeta = getFocusControlMeta("main", mainSteps, condition, feedback);
  const yesMeta = getFocusControlMeta("yes", mainSteps, condition, feedback);
  const conditionMeta = getFocusControlMeta("condition", mainSteps, condition, feedback);

  assert(mainMeta.stepCount === 2, `expected 2 main steps, got ${mainMeta.stepCount}`);
  assert(mainMeta.issueCount === 1, `expected 1 main issue, got ${mainMeta.issueCount}`);
  assert(yesMeta.warningCount === 2, `expected 2 yes warnings, got ${yesMeta.warningCount}`);
  assert(conditionMeta.warningCount === 1, `expected condition warning count 1, got ${conditionMeta.warningCount}`);
  assert(formatFocusControlMeta(yesMeta) === "1 步 · 2 提醒", `unexpected formatted meta: ${formatFocusControlMeta(yesMeta)}`);
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
