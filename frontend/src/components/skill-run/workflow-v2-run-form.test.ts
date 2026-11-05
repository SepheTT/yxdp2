/**
 * The run page's flow projection.
 *
 * The failure this locks down: a published flow whose start step required a
 * 用户问题 was run through the generic Skill form, because run-config carried no
 * format and no fields. Everything here reads the host's projection — never the
 * URL, never the skill name.
 */

import assert from "node:assert/strict";

import type { SkillRunConfigV2 } from "@/lib/api";
import { versionLabelDisplay } from "@/lib/version-label";

import {
  isWorkflowV2RunConfig,
  workflowV2DefaultValues,
  workflowV2FileFields,
  workflowV2InvalidNumberFields,
  workflowV2MissingFields,
  workflowV2RunFields,
  workflowV2RunInput,
  workflowV2UploadPlan,
  workflowV2ValueFields,
} from "./workflow-v2-run-form";

function config(overrides: Partial<SkillRunConfigV2>): SkillRunConfigV2 {
  return {
    skill_id: "s1",
    skill_name: "问答流程",
    skill_code: "flow",
    skill_category: "general",
    skill_scope: "general",
    skill_config_json: {},
    output_schema_json: {},
    ...overrides,
  } as SkillRunConfigV2;
}

const flowConfig = config({
  workflow_format: "general_workflow_v2",
  runtime_mode: "workflow",
  input_schema: {
    source: "workflow_v2_start",
    fields: [
      { key: "question", label: "用户问题", type: "text", required: true, description: "要回答的问题" },
      { key: "count", label: "数量", type: "number", required: false },
      { key: "detailed", label: "是否详细", type: "boolean", required: true },
      { key: "mode", label: "模式", type: "enum", required: false, options: ["快速", "严谨"] },
      { key: "report", label: "报告文件", type: "file", required: true },
      { key: "extras", label: "补充材料", type: "list<file>", required: false },
      { key: "", label: "没有键", type: "text", required: false },
      { key: "unknown_kind", label: "未知类型", type: "matrix", required: false },
    ],
  },
});

// -- only the host decides this is a flow ------------------------------------

assert.equal(isWorkflowV2RunConfig(flowConfig), true);
assert.equal(isWorkflowV2RunConfig(config({ runtime_mode: "workflow" })), false, "runtime mode alone is not a format");
assert.equal(isWorkflowV2RunConfig(config({ workflow_format: "general_workflow_v1" })), false, "V1 is not V2");
assert.equal(isWorkflowV2RunConfig(null), false);
assert.deepEqual(
  workflowV2RunFields(config({ input_schema: { fields: [{ key: "q", label: "问题", type: "text" }] } })),
  [],
  "a Skill's input schema is never read as a flow form",
);

// -- the start step's fields, as projected ------------------------------------

const fields = workflowV2RunFields(flowConfig);
assert.deepEqual(
  fields.map((field) => field.key),
  ["question", "count", "detailed", "mode", "report", "extras"],
  "a field with no key or an unknown type is dropped, never rendered raw",
);
assert.equal(fields[0].label, "用户问题");
assert.equal(fields[0].required, true);
assert.equal(fields[0].description, "要回答的问题");
assert.deepEqual(fields[3].options, ["快速", "严谨"]);

assert.deepEqual(
  workflowV2ValueFields(fields).map((field) => field.key),
  ["question", "count", "detailed", "mode"],
);
assert.deepEqual(
  workflowV2FileFields(fields).map((field) => field.key),
  ["report", "extras"],
);
assert.deepEqual(
  workflowV2FileFields(workflowV2RunFields(config({
    workflow_format: "general_workflow_v2",
    input_schema: { fields: [{ key: "q", label: "问题", type: "text", required: true }] },
  }))),
  [],
  "a flow with no file input shows no upload control",
);

// -- defaults, required and number checks -------------------------------------

assert.deepEqual(workflowV2DefaultValues(fields), {
  question: "",
  count: "",
  detailed: "false",
  mode: "",
});

assert.deepEqual(
  workflowV2MissingFields(fields, workflowV2DefaultValues(fields), {}).map((field) => field.label),
  ["用户问题", "报告文件"],
  "a yes/no field always has an answer; a required file needs a file",
);
assert.deepEqual(
  workflowV2MissingFields(
    fields,
    { ...workflowV2DefaultValues(fields), question: "为什么" },
    { report: [new File(["x"], "a.pdf")] },
  ),
  [],
);
assert.deepEqual(
  workflowV2InvalidNumberFields(fields, { count: "十二" }).map((field) => field.label),
  ["数量"],
);
assert.deepEqual(workflowV2InvalidNumberFields(fields, { count: "12" }), []);

// -- upload plan: each file field owns its own files --------------------------

const report = new File(["r"], "report.pdf");
const extraA = new File(["a"], "a.txt");
const extraB = new File(["b"], "b.txt");
const secondReport = new File(["r2"], "report2.pdf");

assert.throws(() => workflowV2UploadPlan(fields, { report: [report, secondReport] }), /只能放一个文件/);
const plan = workflowV2UploadPlan(fields, { report: [report], extras: [extraA, extraB] });
assert.deepEqual(
  plan.files.map((file) => file.name),
  ["report.pdf", "a.txt", "b.txt"],
  "a single-file field contributes exactly one file",
);
assert.deepEqual(plan.counts, [
  { key: "report", type: "file", count: 1 },
  { key: "extras", type: "list<file>", count: 2 },
]);

// -- the submitted structured input -------------------------------------------

const input = workflowV2RunInput(
  fields,
  { question: " 为什么 ", count: "12", detailed: "true", mode: "严谨" },
  { report: [report], extras: [extraA, extraB] },
  ["file_r", "file_a", "file_b"],
);
assert.deepEqual(input, {
  question: "为什么",
  count: "12",
  detailed: "true",
  mode: "严谨",
  report: "file_r",
  extras: ["file_a", "file_b"],
}, "each file field is bound to the ids its own files were uploaded as");

const emptyInput = workflowV2RunInput(fields, workflowV2DefaultValues(fields), {}, []);
assert.deepEqual(emptyInput, { detailed: "false" }, "an unanswered optional field is not sent");

// -- version labels are shown, never migrated ---------------------------------

assert.equal(versionLabelDisplay("authoring-draft-v1"), "初版");
assert.equal(versionLabelDisplay("authoring-revise"), "修订版");
assert.equal(versionLabelDisplay("v1.2.0"), "v1.2.0", "an unknown label is shown exactly as stored");
assert.equal(versionLabelDisplay(null), "");

console.log("workflow-v2-run-form: ok");
