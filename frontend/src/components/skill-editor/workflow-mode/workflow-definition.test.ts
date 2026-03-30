/**
 * Run with: npx tsx src/components/skill-editor/workflow-mode/workflow-definition.test.ts
 */
import {
  buildLinearWorkflowDefinition,
  canonicalizeLinearWorkflowDefinition,
  createWorkflowCondition,
  createWorkflowStep,
  extractWorkflowTemplateReferences,
  isValidWorkflowOutputKey,
  parseLinearWorkflowDefinition,
  type WorkflowDefinition,
} from "./workflow-definition";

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

console.log("workflow-definition tests:");

test("linear workflow round-trips through parseLinearWorkflowDefinition", () => {
  const steps = [
    createWorkflowStep({ nodeId: "skill_1", skillId: "alpha", skillName: "Alpha", outputKey: "summary_json" }),
    createWorkflowStep({ nodeId: "skill_2", skillId: "beta", skillName: "Beta", inputMode: "template", inputTemplate: "{{prev_output}}" }),
  ];

  const workflow = buildLinearWorkflowDefinition(steps, null);
  const parsed = parseLinearWorkflowDefinition(workflow);

  assert(parsed.supported, parsed.reason);
  assert(parsed.condition === null, "expected no condition");
  assert(parsed.steps.length === 2, "expected two steps");
  assert(parsed.steps[0]?.outputKey === "summary_json", "expected output key to survive parse");
  assert(parsed.steps[1]?.inputMode === "template", "expected template step to survive parse");
  assert(parsed.steps[1]?.inputTemplate === "{{prev_output}}", "expected template content to survive parse");
});

test("conditional workflow round-trips with yes/no branches", () => {
  const steps = [
    createWorkflowStep({ nodeId: "skill_1", skillId: "alpha", skillName: "Alpha" }),
  ];
  const condition = createWorkflowCondition();
  condition.conditionType = "contains";
  condition.conditionValue = "approved";
  condition.yesSteps = [
    createWorkflowStep({ nodeId: "skill_yes_1", skillId: "yes-1", skillName: "Yes one" }),
  ];
  condition.noSteps = [
    createWorkflowStep({ nodeId: "skill_no_1", skillId: "no-1", skillName: "No one" }),
    createWorkflowStep({ nodeId: "skill_no_2", skillId: "no-2", skillName: "No two" }),
  ];

  const workflow = buildLinearWorkflowDefinition(steps, condition);
  const parsed = parseLinearWorkflowDefinition(workflow);

  assert(parsed.supported, parsed.reason);
  assert(parsed.condition?.conditionType === "contains", "expected condition type");
  assert(parsed.condition?.conditionValue === "approved", "expected condition value");
  assert(parsed.condition?.yesSteps.length === 1, "expected one yes step");
  assert(parsed.condition?.noSteps.length === 2, "expected two no steps");
});

test("canonicalizeLinearWorkflowDefinition drops frozen_versions and rebuilds canonical shape", () => {
  const workflow = buildLinearWorkflowDefinition([
    createWorkflowStep({ nodeId: "skill_1", skillId: "alpha", skillName: "Alpha" }),
  ], null);
  const raw: WorkflowDefinition = {
    ...workflow,
    frozen_versions: { foo: "bar" },
  };

  const canonical = canonicalizeLinearWorkflowDefinition(raw);
  assert(canonical !== null, "expected canonical workflow");
  assert(canonical?.frozen_versions === null, "expected canonical frozen_versions to be null");
  assert(Boolean(canonical?.edges.every((edge) => typeof edge.id === "string" && edge.id.length > 0)), "expected canonical edge ids");
});

test("parseLinearWorkflowDefinition rejects merged condition branches", () => {
  const mergedWorkflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "shared_skill", type: "skill", data: { skill_id: "shared", skill_name: "Shared", input_mode: "prev_output" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { id: "start_1__condition_1", source: "start_1", target: "condition_1" },
      { id: "condition_1__yes__shared_skill", source: "condition_1", sourceHandle: "yes", target: "shared_skill" },
      { id: "condition_1__no__shared_skill", source: "condition_1", sourceHandle: "no", target: "shared_skill" },
      { id: "shared_skill__end_1", source: "shared_skill", target: "end_1" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(mergedWorkflow);
  assert(!parsed.supported, "expected merged workflow to be unsupported");
  assert(
    Boolean(parsed.reason?.includes("共享节点") || parsed.reason?.includes("一个上游")),
    `unexpected reason: ${parsed.reason}`,
  );
});

test("createWorkflowStep generates unique node ids against existing steps", () => {
  const existing = [
    createWorkflowStep({ nodeId: "skill_1", skillId: "a", skillName: "A" }),
    createWorkflowStep({ nodeId: "skill_2", skillId: "b", skillName: "B" }),
  ];
  const created = createWorkflowStep({}, existing);
  assert(created.nodeId === "skill_3", `expected skill_3, got ${created.nodeId}`);
});

test("extractWorkflowTemplateReferences parses supported workflow template tokens", () => {
  const references = extractWorkflowTemplateReferences(
    "{{prev_output}}\n{{steps.skill_1.output}}\n{{steps.skill_1.json.patient.name}}\n{{vars.summary_json}}\n{{vars.summary_json.json.medications.0.name}}",
  );

  assert(references.length === 5, `expected 5 references, got ${references.length}`);
  assert(references[0]?.kind === "prev_output", "expected prev_output reference");
  assert(references[1]?.kind === "step" && references[1]?.nodeId === "skill_1", "expected step output reference");
  assert(references[2]?.kind === "step_json" && references[2]?.path.join(".") === "patient.name", "expected step json reference");
  assert(references[3]?.kind === "var" && references[3]?.outputKey === "summary_json", "expected named var reference");
  assert(references[4]?.kind === "var_json" && references[4]?.path.join(".") === "medications.0.name", "expected named var json reference");
});

test("extractWorkflowTemplateReferences flags unsupported references", () => {
  const references = extractWorkflowTemplateReferences("{{foo.bar}}");
  assert(references[0]?.kind === "invalid", "expected invalid reference");
});

test("isValidWorkflowOutputKey validates allowed alias format", () => {
  assert(isValidWorkflowOutputKey("summary_json"), "expected valid output key");
  assert(!isValidWorkflowOutputKey("1_summary"), "expected numeric prefix to be invalid");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
