/**
 * 步骤详情 / start-input validation: the logic behind the workbench panels.
 * Run with: npx tsx "src/components/skill-editor/workflow-mode/v2/workflow-v2-workbench-detail.test.ts"
 *
 * The earlier build rendered 输入 / 输出 / 来源 as three `<span>`s and the test
 * suite asserted only that those three strings appeared in the file — so a
 * purely decorative panel passed. These tests exercise the projections the real
 * tabs are built from, and the pre-run input check, as behaviour:
 *
 * * each tab shows only what the persisted trace can prove, and says nothing at
 *   all when it can prove nothing;
 * * a result is named the way the platform names it, never by its output key;
 * * a source reference the host did not validate is dropped, not shown raw;
 * * a required or badly typed start value is caught before a run is created.
 */
import assert from "node:assert/strict";

import {
  stepInputFields,
  stepOutputEntries,
  stepGrounding,
  stepSourceNames,
  type WorkflowV2TraceNode,
} from "./workflow-v2-run";
import { validateStartInputs } from "./WorkflowV2TestWorkbench";
import { TEST_SCOPE_COPY } from "./workflow-v2-copy";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

const retrieval: WorkflowV2TraceNode = {
  node_id: "kb",
  type: "knowledge_retrieval",
  status: "success",
  scope_count: 2,
  hit_count: 3,
  duration_ms: 1200,
  outputs_summary: {
    text: { preview: "指南建议先评估肾功能", source_refs: ["ref-1", "ref-2"] },
    hits: { preview: "[…]", count: 3, source_refs: ["ref-1"] },
  },
};

// -- 输入 ---------------------------------------------------------------------

test("the 输入 tab shows only the trace's own input facts", () => {
  const labels = stepInputFields(retrieval).map((field) => field.label);
  assert.deepEqual(labels, ["知识范围"]);
  // 找到相关资料 describes what came *out*; it does not belong on 输入.
  assert.ok(!labels.includes("找到相关资料"));
});

test("a step with no recorded input yields nothing rather than a placeholder", () => {
  assert.deepEqual(stepInputFields({ node_id: "x", status: "success" }), []);
  assert.deepEqual(stepInputFields(null), []);
  // The panel then renders the explicit 「无」 sentence.
  assert.match(TEST_SCOPE_COPY.detailEmptyInput, /没有记录/);
});

// -- 输出 ---------------------------------------------------------------------

test("the 输出 tab names each result the way the platform does", () => {
  const named = (key: string) => ({ text: "文本内容", hits: "找到的资料" }[key] ?? "结果");
  const entries = stepOutputEntries(retrieval, named);
  assert.deepEqual(entries.map((item) => item.label), ["文本内容", "找到的资料"]);
  assert.equal(entries[0].preview, "指南建议先评估肾功能");
  assert.equal(entries[1].count, 3, "a list result reports how many items it holds");
  for (const entry of entries) {
    // Never the raw output key.
    assert.ok(!["text", "hits", "source_refs"].includes(entry.label));
  }
});

test("an unmapped output key falls back to a neutral name, never the key", () => {
  const entries = stepOutputEntries(
    { node_id: "n", outputs_summary: { operation_record: { preview: "已提交" } } },
    () => "结果",
  );
  assert.deepEqual(entries, [{ label: "结果", preview: "已提交", count: null }]);
});

test("a step the host recorded no results for shows nothing", () => {
  assert.deepEqual(stepOutputEntries({ node_id: "n", status: "success" }, () => "结果"), []);
  assert.deepEqual(stepOutputEntries(null, () => "结果"), []);
  assert.match(TEST_SCOPE_COPY.detailEmptyOutput, /没有记录/);
});

test("an empty result is not rendered as a fake one", () => {
  const entries = stepOutputEntries(
    { node_id: "n", outputs_summary: { text: { preview: "" } } },
    () => "文本内容",
  );
  assert.deepEqual(entries, [], "an output with neither content nor a count says nothing");
});

// -- 来源 ---------------------------------------------------------------------

test("the 来源 tab lists only sources the host validated", () => {
  const names: Record<string, string> = { "ref-1": "用药指南 2026" };
  const sources = stepSourceNames(retrieval, (ref) => names[ref] ?? null);
  assert.deepEqual(sources, ["用药指南 2026"], "ref-2 could not be named, so it is not listed");
});

test("the same document referenced twice appears once", () => {
  const sources = stepSourceNames(retrieval, () => "用药指南 2026");
  assert.deepEqual(sources, ["用药指南 2026"]);
});

// -- 来源: one step's slice, not the whole run's ------------------------------
// A flow with two retrieval steps used to show both steps' sources under either
// one, because the card was handed the run's whole adopted grounding.
{
  const source = (ref: string, documentId: string, documentName: string) => ({
    source_ref: ref,
    source_kind: "kb",
    document_id: documentId,
    document_name: documentName,
    chunk_id: null,
    page_no: 3,
    locator_kind: "page",
    excerpt: null,
    usage: "adopted",
    runtime_owner: "workflow_v2",
    origin_run_id: null,
  });
  const runGrounding = {
    status: "used",
    scope: "workflow",
    sources: [
      source("ref-guide", "doc-guide", "用药指南 2026"),
      source("ref-policy", "doc-policy", "院内制度 2026"),
    ],
  };
  const guideStep: WorkflowV2TraceNode = {
    node_id: "kb_guide", type: "knowledge_retrieval", status: "success",
    outputs_summary: { text: { preview: "…", source_refs: ["ref-guide"] } },
  };
  const policyStep: WorkflowV2TraceNode = {
    node_id: "kb_policy", type: "knowledge_retrieval", status: "success",
    outputs_summary: { text: { preview: "…", source_refs: ["ref-policy"] } },
  };

  test("each retrieval step shows only the source it actually used", () => {
    const guide = stepGrounding(guideStep, runGrounding);
    const policy = stepGrounding(policyStep, runGrounding);
    assert.deepEqual(guide?.sources.map((item) => item.document_name), ["用药指南 2026"]);
    assert.deepEqual(policy?.sources.map((item) => item.document_name), ["院内制度 2026"]);
    // The run's own grounding is untouched, so the final output still shows both.
    assert.equal(runGrounding.sources.length, 2);
    assert.equal(guide?.status, "used", "the narrowed grounding stays renderable");
    assert.equal(guide?.scope, "workflow");
  });

  test("a step that adopted both sources shows both", () => {
    const both = stepGrounding(
      { node_id: "llm", outputs_summary: { text: { source_refs: ["ref-guide", "ref-policy"] } } },
      runGrounding,
    );
    assert.deepEqual(
      both?.sources.map((item) => item.document_name).sort(),
      ["用药指南 2026", "院内制度 2026"].sort(),
    );
  });

  test("a reference the host never validated is dropped, not shown", () => {
    const unknown = stepGrounding(
      { node_id: "kb", outputs_summary: { text: { source_refs: ["ref-nowhere"] } } },
      runGrounding,
    );
    assert.equal(unknown, null, "an unknown ref yields no source card at all");
  });

  test("an ambiguous reference names no single document, so it is dropped", () => {
    const ambiguous = {
      ...runGrounding,
      sources: [
        source("ref-dup", "doc-a", "文档 A"),
        source("ref-dup", "doc-b", "文档 B"),
      ],
    };
    assert.equal(
      stepGrounding({ node_id: "kb", outputs_summary: { text: { source_refs: ["ref-dup"] } } }, ambiguous),
      null,
    );
  });

  test("a step with no recorded reference shows no source card", () => {
    assert.equal(stepGrounding({ node_id: "x", status: "success" }, runGrounding), null);
    assert.equal(stepGrounding(null, runGrounding), null);
    // And a run with no adopted grounding can never produce one.
    assert.equal(stepGrounding(guideStep, null), null);
    assert.equal(stepGrounding(guideStep, { status: "not_used", scope: "workflow", sources: [] }), null);
  });

  test("the same reference recorded twice yields one source", () => {
    const repeated = stepGrounding(
      {
        node_id: "kb",
        outputs_summary: {
          text: { source_refs: ["ref-guide"] },
          hits: { source_refs: ["ref-guide"] },
        },
      },
      runGrounding,
    );
    assert.equal(repeated?.sources.length, 1);
  });
}

test("a step that adopted nothing says so", () => {
  assert.deepEqual(stepSourceNames({ node_id: "n", status: "success" }, () => "x"), []);
  assert.match(TEST_SCOPE_COPY.detailEmptySource, /没有采用/);
});

// -- start inputs -------------------------------------------------------------

const fields = [
  { key: "field_1", label: "问题", type: "text", required: true },
  { key: "field_2", label: "数量", type: "number", required: false },
];

test("a missing required value is caught before a run is created", () => {
  const errors = validateStartInputs(fields, { field_1: "  ", field_2: "" });
  assert.equal(errors.field_1, TEST_SCOPE_COPY.requiredFieldMissing);
  assert.equal(errors.field_2, undefined, "an empty optional value is fine");
});

test("a non-numeric value in a number field is caught on the field itself", () => {
  const errors = validateStartInputs(fields, { field_1: "指南怎么说", field_2: "很多" });
  assert.equal(errors.field_1, undefined);
  assert.equal(errors.field_2, TEST_SCOPE_COPY.numberFieldInvalid);
});

test("a fully filled form starts the run", () => {
  assert.deepEqual(validateStartInputs(fields, { field_1: "指南怎么说", field_2: "3" }), {});
});

console.log(`workflow v2 workbench detail + input checks: ${passed} passed`);
