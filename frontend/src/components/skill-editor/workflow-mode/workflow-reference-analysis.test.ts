/**
 * Run with: npx tsx src/components/skill-editor/workflow-mode/workflow-reference-analysis.test.ts
 */
import {
  createWorkflowCondition,
  createWorkflowStep,
} from "./workflow-definition";
import {
  analyzeWorkflowReferenceUsage,
  mergeStepReferenceConsumers,
} from "./workflow-reference-analysis";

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

console.log("workflow-reference-analysis tests:");

test("tracks downstream node and variable consumers for linear steps", () => {
  const steps = [
    createWorkflowStep({
      nodeId: "skill_1",
      skillId: "alpha",
      skillName: "Alpha",
      outputKey: "summary_json",
    }),
    createWorkflowStep({
      nodeId: "skill_2",
      skillId: "beta",
      skillName: "Beta",
      inputMode: "template",
      inputTemplate: "{{prev_output}}\n{{steps.skill_1.output}}\n{{vars.summary_json}}",
    }),
  ];

  const analysis = analyzeWorkflowReferenceUsage(steps, null);

  assert(analysis.advancedReferenceCountByNodeId.skill_2 === 2, "expected two advanced refs on skill_2");
  assert(analysis.directNodeConsumersByNodeId.skill_1?.[0]?.consumerNodeId === "skill_2", "expected skill_2 to reference skill_1 directly");
  assert(analysis.outputKeyConsumersByOutputKey.summary_json?.[0]?.consumerNodeId === "skill_2", "expected skill_2 to reference summary_json");

  const merged = mergeStepReferenceConsumers(steps[0], analysis);
  assert(merged.length === 1, `expected one merged consumer, got ${merged.length}`);
  assert(merged[0]?.tokens.length === 3, "expected merged consumer to keep prev_output, node, and var tokens");
  assert(merged[0]?.tokens.includes("{{prev_output}}"), "expected prev_output token to be tracked");
});

test("tracks branch consumers with yes/no labels", () => {
  const steps = [
    createWorkflowStep({
      nodeId: "skill_1",
      skillId: "alpha",
      skillName: "Alpha",
      outputKey: "triage_result",
    }),
  ];
  const condition = createWorkflowCondition();
  condition.yesSteps = [
    createWorkflowStep({
      nodeId: "yes_1",
      skillId: "yes",
      skillName: "Yes",
      inputMode: "template",
      inputTemplate: "{{vars.triage_result}}",
    }),
  ];
  condition.noSteps = [
    createWorkflowStep({
      nodeId: "no_1",
      skillId: "no",
      skillName: "No",
      inputMode: "template",
      inputTemplate: "{{steps.skill_1.output}}",
    }),
  ];

  const analysis = analyzeWorkflowReferenceUsage(steps, condition);
  const merged = mergeStepReferenceConsumers(steps[0], analysis);

  assert(merged.length === 2, `expected two downstream consumers, got ${merged.length}`);
  assert(merged.some((item) => item.consumerLabel === "YES 1"), "expected YES branch consumer label");
  assert(merged.some((item) => item.consumerLabel === "NO 1"), "expected NO branch consumer label");
});

test("tracks first branch step prev_output dependency on the last main step", () => {
  const steps = [
    createWorkflowStep({
      nodeId: "skill_1",
      skillId: "alpha",
      skillName: "Alpha",
    }),
  ];
  const condition = createWorkflowCondition();
  condition.yesSteps = [
    createWorkflowStep({
      nodeId: "yes_1",
      skillId: "yes",
      skillName: "Yes",
      inputMode: "prev_output",
    }),
  ];

  const analysis = analyzeWorkflowReferenceUsage(steps, condition);
  const merged = mergeStepReferenceConsumers(steps[0], analysis);

  assert(merged.length === 1, `expected one downstream consumer, got ${merged.length}`);
  assert(merged[0]?.consumerLabel === "YES 1", "expected branch step to depend on the last main step output");
  assert(merged[0]?.tokens.includes("{{prev_output}}"), "expected prev_output token for branch dependency");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
