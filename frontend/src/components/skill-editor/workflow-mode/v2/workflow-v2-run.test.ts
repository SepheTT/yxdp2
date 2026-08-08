import assert from "node:assert/strict";

import type { WorkflowV2NodeCatalog } from "@/lib/api";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";
import {
  CONTROL_PORT,
  buildCatalogIndex,
  type WorkflowV2Definition,
  type WorkflowV2Node,
  type WorkflowV2NodeType,
} from "./workflow-v2-definition";
import {
  applyRunEvents,
  findRunFailure,
  hasAdoptedSources,
  projectRunStepStatuses,
  readWorkflowV2Trace,
  runPhase,
  stepDetailFields,
  stepDurationText,
  stepRetryCount,
  summarizeRun,
} from "./workflow-v2-run";

buildCatalogIndex(rawCatalog as unknown as WorkflowV2NodeCatalog);

function node(id: string, type: WorkflowV2NodeType, config: Record<string, unknown> = {}): WorkflowV2Node {
  return { id, type, node_version: 1, label: id, position: { x: 0, y: 0 }, config, error_policy: { mode: "stop", max_attempts: 1 } };
}
function edge(source: string, target: string, port = "default") {
  return { id: `${source}__${port}__${target}`, source, source_port: port, target, target_port: CONTROL_PORT as typeof CONTROL_PORT };
}

const condition = node("cond", "condition", {
  cases: [{ case_id: "high", label: "高风险", operator: "equals", right: "high" }],
  else_label: "普通",
});
const definition: WorkflowV2Definition = {
  format: "general_workflow_v2",
  schema_version: 1,
  nodes: [node("start", "start_input"), node("kb", "knowledge_retrieval"), condition, node("high", "skill"), node("plain", "llm"), node("out", "output")],
  edges: [
    edge("start", "kb"),
    edge("kb", "cond"),
    edge("cond", "high", "case:high"),
    edge("cond", "plain", "else"),
    edge("high", "out"),
    edge("plain", "out"),
  ],
  frozen_dependencies: null,
};

// --- trace reading is fail-closed -------------------------------------------
assert.equal(readWorkflowV2Trace(null), null);
assert.equal(readWorkflowV2Trace([{ node_id: "a" }]), null, "a V1 array trace is not a V2 trace");
assert.equal(readWorkflowV2Trace({ nodes: [] }), null, "a trace without the V2 format marker is refused");
const trace = readWorkflowV2Trace({
  format: "general_workflow_v2",
  nodes: [
    { node_id: "start", type: "start_input", label: "开始", status: "success", active_ports: ["default"], duration_ms: 40, attempts: 1, field_keys: ["question"] },
    { node_id: "kb", type: "knowledge_retrieval", label: "知识检索", status: "success", active_ports: ["default"], duration_ms: 600, attempts: 1, hit_count: 5, source_ref_count: 5 },
    { node_id: "cond", type: "condition", label: "条件判断", status: "success", active_ports: ["case:high"], duration_ms: 10, attempts: 1, matched_case: "high", matched: true },
    { node_id: "inner", type: "llm", label: "逐条", status: "success", iteration_index: 0, duration_ms: 5 },
    { missing: true },
  ],
});
assert.ok(trace);
assert.deepEqual(trace?.nodes.map((item) => item.node_id), ["start", "kb", "cond", "inner"], "entries without a step id are dropped");

// --- run phase --------------------------------------------------------------
assert.equal(runPhase(null, false), "idle");
assert.equal(runPhase("running", false), "running");
assert.equal(runPhase("success", false), "success");
assert.equal(runPhase("failed", false), "failed");
assert.equal(runPhase("success", true), "running", "a live stream wins over a stale row");

// --- statuses ---------------------------------------------------------------
// Terminal run: an unopened branch is 未执行, never 失败.
const settled = projectRunStepStatuses(definition, trace, "success");
assert.equal(settled.start, "success");
assert.equal(settled.kb, "success");
assert.equal(settled.cond, "success");
assert.equal(settled.high, "not_executed", "activated but not yet terminal in a settled run");
assert.equal(settled.plain, "not_executed", "the branch the condition never opened");
assert.equal(settled.out, "not_executed");

// Live run: only steps an upstream really activated read as 运行中.
const live = projectRunStepStatuses(definition, trace, "running");
assert.equal(live.high, "running", "the opened branch is running");
assert.equal(live.plain, "waiting", "the unopened branch is only waiting, not running");
assert.equal(live.out, "waiting");

// Idle: nothing has run, so nothing may claim success.
const idle = projectRunStepStatuses(definition, null, "idle");
assert.deepEqual(new Set(Object.values(idle)), new Set(["waiting"]));

// Iteration item entries never overwrite a top-level status.
assert.equal(settled.inner, undefined);

// --- failure ----------------------------------------------------------------
assert.equal(findRunFailure(trace), null);
const failedTrace = readWorkflowV2Trace({
  format: "general_workflow_v2",
  nodes: [
    { node_id: "start", status: "success", active_ports: ["default"], label: "开始" },
    { node_id: "kb", status: "success", active_ports: ["default"], label: "知识检索" },
    { node_id: "cond", status: "failed", label: "条件判断", error_code: "workflow_condition_input_missing", error_message: "raw internal text" },
  ],
});
const failure = findRunFailure(failedTrace);
assert.ok(failure);
assert.equal(failure?.nodeId, "cond");
assert.equal(failure?.code, "workflow_condition_input_missing");
assert.match(String(failure?.message), /判断依据/);
assert.ok(!String(failure?.message).includes("workflow_condition_input_missing"));
assert.ok(!String(failure?.message).includes("raw internal text"), "the raw message never reaches the user");

const failedStatuses = projectRunStepStatuses(definition, failedTrace, "failed");
assert.equal(failedStatuses.cond, "failed");
assert.equal(failedStatuses.high, "not_executed", "downstream of a failure is 未执行, not 失败");
assert.equal(failedStatuses.plain, "not_executed");

// --- summary ----------------------------------------------------------------
const okSummary = summarizeRun("success", trace, 4800);
assert.equal(okSummary.headline, "测试通过");
assert.equal(okSummary.durationText, "4.8 秒");
assert.equal(okSummary.stepCount, 3, "iteration items are not counted as top-level steps");
assert.equal(summarizeRun("failed", failedTrace, 2100, "条件判断").headline, "测试未通过 · 停在条件判断");
assert.equal(summarizeRun("idle", null, null).headline, "尚未测试");
assert.equal(summarizeRun("running", null, null).durationText, null);
assert.equal(summarizeRun("success", trace, 45000).durationText, "45 秒");

// --- step detail ------------------------------------------------------------
const kbEntry = trace?.nodes.find((item) => item.node_id === "kb");
const fields = stepDetailFields(kbEntry);
assert.deepEqual(fields.map((field) => field.label).sort(), ["可引用来源", "找到相关资料"].sort());
assert.ok(fields.every((field) => /[一-龥]/.test(field.label)));
assert.equal(stepDurationText(kbEntry), "0.6 秒");
assert.equal(stepRetryCount(kbEntry), 0);
assert.equal(stepRetryCount({ node_id: "x", attempts: 3 }), 2);
// Unknown projection keys are dropped rather than shown raw.
assert.deepEqual(stepDetailFields({ node_id: "x", internal_secret_key: "value" }), []);
const conditionFields = stepDetailFields(trace?.nodes.find((item) => item.node_id === "cond"));
assert.ok(conditionFields.some((field) => field.label === "命中的分支" && field.value === "high"));
assert.ok(conditionFields.some((field) => field.label === "是否命中" && field.value === "是"));

// --- adopted sources --------------------------------------------------------
assert.equal(hasAdoptedSources(null), false);
assert.equal(hasAdoptedSources({ status: "not_used", scope: "kb", sources: [] }), false);
assert.equal(
  hasAdoptedSources({
    status: "used",
    scope: "kb",
    sources: [{
      source_ref: "ref-1",
      source_kind: "kb",
      document_id: "doc-1",
      document_name: "高风险用药管理制度",
      page_no: 3,
      locator_kind: "page",
      excerpt: "……",
      usage: "citation",
    }],
  }),
  true,
);


// --- incremental (`after_seq`) event folding ---------------------------------
// The workbench reads only events newer than the last seq it saw. Folding them
// must produce the same picture the checkpointed trace would have shown.
{
  const first = applyRunEvents(null, [
    {
      event_type: "workflow_node_finished",
      payload: { node_id: "start", type: "start_input", label: "开始", status: "success", active_ports: ["default"] },
    },
    { event_type: "workflow_node_started", payload: { node_id: "kb" } },
  ]);
  assert.equal(first.nodes.length, 1, "only terminal node events become trace entries");
  const running = projectRunStepStatuses(definition, first, "running");
  assert.equal(running.start, "success");
  assert.equal(running.kb, "running", "the step the open port leads to is running");
  assert.equal(running.cond, "waiting");

  // A second page continues from the first rather than replacing it.
  const second = applyRunEvents(first, [
    {
      event_type: "workflow_node_finished",
      payload: { node_id: "kb", type: "knowledge_retrieval", label: "知识检索", status: "success", active_ports: ["default"], hit_count: 5 },
    },
  ]);
  assert.equal(second.nodes.length, 2);
  assert.equal(projectRunStepStatuses(definition, second, "running").cond, "running");

  // A later event for the same step replaces the earlier one (retry → final).
  const retried = applyRunEvents(second, [
    {
      event_type: "workflow_node_finished",
      payload: { node_id: "kb", type: "knowledge_retrieval", label: "知识检索", status: "failed", error_code: "workflow_retrieval_failed" },
    },
  ]);
  assert.equal(retried.nodes.length, 2, "a repeated node id must not duplicate the step");
  assert.equal(findRunFailure(retried)?.nodeId, "kb");

  // Iteration items keep their own identity instead of overwriting the parent.
  const withItems = applyRunEvents(second, [
    { event_type: "workflow_node_finished", payload: { node_id: "kb", status: "success", iteration_index: 0 } },
  ]);
  assert.equal(withItems.nodes.length, 3);
}

console.log("workflow v2 run projection tests passed");
