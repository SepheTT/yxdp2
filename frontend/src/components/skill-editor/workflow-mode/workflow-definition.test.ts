/**
 * Run with: npx tsx src/components/skill-editor/workflow-mode/workflow-definition.test.ts
 */
import {
  buildLinearWorkflowDefinition,
  canonicalizeLinearWorkflowDefinition,
  createWorkflowCondition,
  createWorkflowStep,
  extractWorkflowTemplateReferences,
  formatWorkflowDefinitionText,
  isValidWorkflowOutputKey,
  parseLinearWorkflowDefinition,
  parseWorkflowDefinitionText,
  parseWorkflowDiagnostics,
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
    Boolean(parsed.reason?.includes("共享节点") || parsed.reason?.includes("上游") || parsed.reason?.includes("shared_skill")),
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

test("parseWorkflowDefinitionText accepts generic workflow DSL for raw mode editing", () => {
  const parsed = parseWorkflowDefinitionText(JSON.stringify({
    format: "workflow_v1",
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "shared_skill", type: "skill", data: { skill_id: "alpha", skill_name: "Alpha" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "shared_skill" },
      { source: "condition_1", sourceHandle: "no", target: "shared_skill" },
      { source: "shared_skill", target: "end_1" },
    ],
  }, null, 2));

  assert(parsed.error === null, parsed.error || "expected raw workflow parse to succeed");
  assert(parsed.definition?.nodes.length === 4, "expected generic raw workflow to be preserved");
});

test("multi-end: condition branches each terminating at their own end node", () => {
  const multiEndWorkflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "skill_1", type: "skill", data: { skill_id: "alpha", skill_name: "Alpha", input_mode: "prev_output" } },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "skill_yes_1", type: "skill", data: { skill_id: "yes-1", skill_name: "Yes one", input_mode: "prev_output" } },
      { id: "skill_no_1", type: "skill", data: { skill_id: "no-1", skill_name: "No one", input_mode: "prev_output" } },
      { id: "end_yes", type: "end" },
      { id: "end_no", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "skill_1" },
      { source: "skill_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "skill_yes_1" },
      { source: "condition_1", sourceHandle: "no", target: "skill_no_1" },
      { source: "skill_yes_1", target: "end_yes" },
      { source: "skill_no_1", target: "end_no" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(multiEndWorkflow);
  assert(parsed.supported, `expected multi-end workflow to be supported, got reason: ${parsed.reason}`);
  assert(parsed.steps.length === 1, `expected 1 main step, got ${parsed.steps.length}`);
  assert(parsed.condition !== null, "expected a condition");
  assert(parsed.condition?.yesSteps.length === 1, `expected 1 yes step, got ${parsed.condition?.yesSteps.length}`);
  assert(parsed.condition?.noSteps.length === 1, `expected 1 no step, got ${parsed.condition?.noSteps.length}`);
});

test("multi-end: one branch empty (direct to end), other branch has steps to different end", () => {
  const multiEndWorkflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "skill_yes_1", type: "skill", data: { skill_id: "yes-1", skill_name: "Yes one", input_mode: "prev_output" } },
      { id: "end_yes", type: "end" },
      { id: "end_no", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "skill_yes_1" },
      { source: "condition_1", sourceHandle: "no", target: "end_no" },
      { source: "skill_yes_1", target: "end_yes" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(multiEndWorkflow);
  assert(parsed.supported, `expected multi-end workflow to be supported, got reason: ${parsed.reason}`);
  assert(parsed.steps.length === 0, `expected 0 main steps, got ${parsed.steps.length}`);
  assert(parsed.condition !== null, "expected a condition");
  assert(parsed.condition?.yesSteps.length === 1, `expected 1 yes step, got ${parsed.condition?.yesSteps.length}`);
  assert(parsed.condition?.noSteps.length === 0, `expected 0 no steps, got ${parsed.condition?.noSteps.length}`);
});

test("multi-end: both branches share same end node (original single-end behavior)", () => {
  const steps = [
    createWorkflowStep({ nodeId: "skill_1", skillId: "alpha", skillName: "Alpha" }),
  ];
  const condition = createWorkflowCondition();
  condition.yesSteps = [
    createWorkflowStep({ nodeId: "skill_yes_1", skillId: "yes-1", skillName: "Yes one" }),
  ];
  condition.noSteps = [
    createWorkflowStep({ nodeId: "skill_no_1", skillId: "no-1", skillName: "No one" }),
  ];

  // buildLinearWorkflowDefinition uses single end_1 — this must still work
  const workflow = buildLinearWorkflowDefinition(steps, condition);
  const endNodes = workflow.nodes.filter((n) => n.type === "end");
  assert(endNodes.length === 1, `expected single end node from build, got ${endNodes.length}`);

  const parsed = parseLinearWorkflowDefinition(workflow);
  assert(parsed.supported, `expected single-end condition workflow to still be supported, got reason: ${parsed.reason}`);
  assert(parsed.condition?.yesSteps.length === 1, "expected 1 yes step");
  assert(parsed.condition?.noSteps.length === 1, "expected 1 no step");
});

test("multi-end: round-trip multi-end through canonicalize collapses to single end", () => {
  const multiEndWorkflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "contains", condition_value: "ok" } },
      { id: "skill_yes_1", type: "skill", data: { skill_id: "yes-1", skill_name: "Yes one", input_mode: "prev_output" } },
      { id: "end_yes", type: "end" },
      { id: "end_no", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "skill_yes_1" },
      { source: "condition_1", sourceHandle: "no", target: "end_no" },
      { source: "skill_yes_1", target: "end_yes" },
    ],
  };

  const canonical = canonicalizeLinearWorkflowDefinition(multiEndWorkflow);
  assert(canonical !== null, "expected canonical workflow from multi-end input");
  const endNodes = canonical!.nodes.filter((n) => n.type === "end");
  // After canonicalize (build), it collapses back to single end_1
  assert(endNodes.length === 1, `expected single end after canonicalize, got ${endNodes.length}`);
  assert(endNodes[0]?.id === "end_1", `expected end_1, got ${endNodes[0]?.id}`);
});

test("multi-end: rejects linear workflow with multiple end nodes (no condition)", () => {
  const badWorkflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "skill_1", type: "skill", data: { skill_id: "alpha", skill_name: "Alpha", input_mode: "prev_output" } },
      { id: "end_1", type: "end" },
      { id: "end_2", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "skill_1" },
      { source: "skill_1", target: "end_1" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(badWorkflow);
  assert(!parsed.supported, "expected linear multi-end to be unsupported");
});

test("multi-end: rejects workflow with more than 3 end nodes", () => {
  const tooManyEnds: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "end_1", type: "end" },
      { id: "end_2", type: "end" },
      { id: "end_3", type: "end" },
      { id: "end_4", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "end_1" },
      { source: "condition_1", sourceHandle: "no", target: "end_2" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(tooManyEnds);
  assert(!parsed.supported, "expected >3 end nodes to be unsupported");
  assert(Boolean(parsed.reason?.includes("3")), `expected reason to mention 3, got: ${parsed.reason}`);
});

test("formatWorkflowDefinitionText normalizes missing workflow structure", () => {
  const formatted = formatWorkflowDefinitionText({ nodes: [], edges: [] });
  const reparsed = parseWorkflowDefinitionText(formatted);

  assert(reparsed.error === null, reparsed.error || "expected normalized text to be parseable");
  assert(reparsed.definition?.format === "workflow_v1", "expected workflow_v1 format");
});

// --- parseWorkflowDiagnostics tests ---

test("parseWorkflowDiagnostics: multi-condition workflow reports correct count", () => {
  const workflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "condition_2", type: "condition", data: { condition_type: "contains" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "condition_2" },
      { source: "condition_1", sourceHandle: "no", target: "end_1" },
      { source: "condition_2", sourceHandle: "yes", target: "end_1" },
      { source: "condition_2", sourceHandle: "no", target: "end_1" },
    ],
  };

  const diag = parseWorkflowDiagnostics(workflow);
  assert(diag.conditionNodes.length === 2, `expected 2 condition nodes, got ${diag.conditionNodes.length}`);
  assert(diag.blockers.length > 0, "expected blockers");
  assert(
    Boolean(diag.blockers.some((b) => b.includes("2") && b.includes("condition"))),
    `expected blocker mentioning 2 condition nodes, got: ${diag.blockers.join("; ")}`,
  );
  assert(diag.reason !== null, "expected a combined reason string");
});

test("parseWorkflowDiagnostics: cycle detection names the cycle nodes", () => {
  const workflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "skill_a", type: "skill", data: { skill_id: "a", skill_name: "A", input_mode: "prev_output" } },
      { id: "skill_b", type: "skill", data: { skill_id: "b", skill_name: "B", input_mode: "prev_output" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "skill_a" },
      { source: "skill_a", target: "skill_b" },
      { source: "skill_b", target: "skill_a" },  // cycle!
    ],
  };

  const diag = parseWorkflowDiagnostics(workflow);
  assert(diag.hasCycles, "expected hasCycles to be true");
  assert(diag.cycleNodes.length >= 2, `expected at least 2 cycle nodes, got ${diag.cycleNodes.length}`);
  assert(
    diag.cycleNodes.includes("skill_a") && diag.cycleNodes.includes("skill_b"),
    `expected cycle to mention skill_a and skill_b, got: ${diag.cycleNodes.join(", ")}`,
  );
  assert(
    Boolean(diag.blockers.some((b) => b.includes("循环"))),
    `expected a cycle blocker, got: ${diag.blockers.join("; ")}`,
  );
});

test("parseWorkflowDiagnostics: merge point detection names the merge node", () => {
  const workflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "shared_skill", type: "skill", data: { skill_id: "shared", skill_name: "Shared", input_mode: "prev_output" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "shared_skill" },
      { source: "condition_1", sourceHandle: "no", target: "shared_skill" },
      { source: "shared_skill", target: "end_1" },
    ],
  };

  const diag = parseWorkflowDiagnostics(workflow);
  assert(diag.mergePoints.length === 1, `expected 1 merge point, got ${diag.mergePoints.length}`);
  assert(diag.mergePoints[0] === "shared_skill", `expected shared_skill as merge, got ${diag.mergePoints[0]}`);
  assert(
    Boolean(diag.blockers.some((b) => b.includes("合并点") && b.includes("shared_skill"))),
    `expected blocker mentioning merge point, got: ${diag.blockers.join("; ")}`,
  );
});

test("parseWorkflowDiagnostics: simple linear workflow shows clean state", () => {
  const steps = [
    createWorkflowStep({ nodeId: "skill_1", skillId: "alpha", skillName: "Alpha" }),
    createWorkflowStep({ nodeId: "skill_2", skillId: "beta", skillName: "Beta" }),
  ];
  const workflow = buildLinearWorkflowDefinition(steps, null);
  const diag = parseWorkflowDiagnostics(workflow);

  assert(diag.nodeCount === 4, `expected 4 nodes (start + 2 skill + end), got ${diag.nodeCount}`);
  assert(diag.edgeCount === 3, `expected 3 edges, got ${diag.edgeCount}`);
  assert(diag.startNodes.length === 1, "expected 1 start");
  assert(diag.endNodes.length === 1, "expected 1 end");
  assert(diag.conditionNodes.length === 0, "expected 0 conditions");
  assert(!diag.hasCycles, "expected no cycles");
  assert(diag.mergePoints.length === 0, "expected no merge points");
  assert(diag.blockers.length === 0, `expected no blockers, got: ${diag.blockers.join("; ")}`);
  assert(diag.reason === null, "expected null reason for clean workflow");
});

test("parseWorkflowDiagnostics: returns correct node/edge counts for complex workflow", () => {
  const workflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "skill_1", type: "skill", data: { skill_id: "a", skill_name: "A", input_mode: "prev_output" } },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "skill_yes", type: "skill", data: { skill_id: "y", skill_name: "Y", input_mode: "prev_output" } },
      { id: "skill_no", type: "skill", data: { skill_id: "n", skill_name: "N", input_mode: "prev_output" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "skill_1" },
      { source: "skill_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "skill_yes" },
      { source: "condition_1", sourceHandle: "no", target: "skill_no" },
      { source: "skill_yes", target: "end_1" },
      { source: "skill_no", target: "end_1" },
    ],
  };

  const diag = parseWorkflowDiagnostics(workflow);
  assert(diag.nodeCount === 6, `expected 6 nodes, got ${diag.nodeCount}`);
  assert(diag.edgeCount === 6, `expected 6 edges, got ${diag.edgeCount}`);
  assert(diag.conditionNodes.length === 1, `expected 1 condition, got ${diag.conditionNodes.length}`);
  assert(!diag.hasCycles, "expected no cycles");
});

test("parseLinearWorkflowDefinition: multi-condition reason mentions count", () => {
  const workflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "cond_a", type: "condition", data: { condition_type: "is_success" } },
      { id: "cond_b", type: "condition", data: { condition_type: "is_success" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "cond_a" },
      { source: "cond_a", sourceHandle: "yes", target: "cond_b" },
      { source: "cond_a", sourceHandle: "no", target: "end_1" },
      { source: "cond_b", sourceHandle: "yes", target: "end_1" },
      { source: "cond_b", sourceHandle: "no", target: "end_1" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(workflow);
  assert(!parsed.supported, "expected unsupported");
  assert(
    Boolean(parsed.reason?.includes("2") && parsed.reason?.includes("condition")),
    `expected reason to mention '2' and 'condition', got: ${parsed.reason}`,
  );
});

test("parseLinearWorkflowDefinition: cycle reason mentions the problematic node", () => {
  // In a cycle with back-edges, the parser hits the multiple-incoming check first.
  // Either way the reason should name the node causing the issue.
  const workflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "skill_x", type: "skill", data: { skill_id: "x", skill_name: "X", input_mode: "prev_output" } },
      { id: "skill_y", type: "skill", data: { skill_id: "y", skill_name: "Y", input_mode: "prev_output" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "skill_x" },
      { source: "skill_x", target: "skill_y" },
      { source: "skill_y", target: "skill_x" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(workflow);
  assert(!parsed.supported, "expected unsupported");
  // Cycle creates multiple incoming on skill_x, so reason mentions the node id
  assert(
    Boolean(parsed.reason?.includes("skill_x")),
    `expected reason to mention skill_x, got: ${parsed.reason}`,
  );
});

test("parseLinearWorkflowDefinition: merge node reason mentions the node id", () => {
  const workflow: WorkflowDefinition = {
    format: "workflow_v1",
    frozen_versions: null,
    nodes: [
      { id: "start_1", type: "start" },
      { id: "condition_1", type: "condition", data: { condition_type: "is_success" } },
      { id: "shared_skill", type: "skill", data: { skill_id: "shared", skill_name: "Shared", input_mode: "prev_output" } },
      { id: "end_1", type: "end" },
    ],
    edges: [
      { source: "start_1", target: "condition_1" },
      { source: "condition_1", sourceHandle: "yes", target: "shared_skill" },
      { source: "condition_1", sourceHandle: "no", target: "shared_skill" },
      { source: "shared_skill", target: "end_1" },
    ],
  };

  const parsed = parseLinearWorkflowDefinition(workflow);
  assert(!parsed.supported, "expected unsupported");
  assert(
    Boolean(parsed.reason?.includes("shared_skill")),
    `expected reason to mention shared_skill, got: ${parsed.reason}`,
  );
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
