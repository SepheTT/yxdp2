/**
 * Phase C structured-table review flow.
 * Run with: npx tsx src/components/document-distillation/DocumentDistillationPhaseC.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "DocumentFragment", { value: dom.window.DocumentFragment, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", { value: dom.window.getComputedStyle.bind(dom.window), configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "CustomEvent", { value: dom.window.CustomEvent, configurable: true });
Object.defineProperty(globalThis, "FocusEvent", { value: dom.window.FocusEvent, configurable: true });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem() { return null; }, setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", { value() { return false; }, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(dom.window, "confirm", { value: () => true, configurable: true });

const runId = "phase-c-table-run";
let confirmed = false;
let childrenResolved = false;
let falseTableMode = false;
let notATableMarked = false;
const putBodies: Array<Record<string, unknown>> = [];

function sourceCoverage() {
  if (falseTableMode) {
    return {
      schema_version: "document_source_coverage/v1",
      parse_run_id: "parse-table-1",
      coverage_state_hash: notATableMarked ? "sha256:not-table-done" : "sha256:not-table",
      coverage_complete: notATableMarked,
      blocking_unit_count: notATableMarked ? 0 : 2,
      table_asset_hash: "sha256:table-assets",
      parse_status: "success",
      metrics: { blocking_unit_count: notATableMarked ? 0 : 2 },
      table_summaries: [{
        table_id: "table-1",
        page_no: 3,
        page_numbers: [3],
        caption: ["疑似表格"],
        headers: [],
        structure_status: "needs_human_review",
      }],
      units: [
        {
          coverage_unit_id: "table-parent",
          unit_type: "table",
          source_ref: { source_type: "document_table", table_id: "table-1", page_no: 3 },
          coverage_status: notATableMarked ? "excluded_with_reason" : "needs_human_review",
          reason: notATableMarked ? "not_a_table" : "table_structure_unproven",
          reviewed_by: notATableMarked ? "reviewer-1" : null,
          reviewed_at: notATableMarked ? "2026-07-16T00:02:00Z" : null,
          candidate_item_ids_json: [],
          spot_check_decision: null,
          value_tier_override: "high",
        },
        {
          coverage_unit_id: "table-row",
          unit_type: "table_row",
          source_ref: { source_type: "document_table_row", table_id: "table-1", row_id: "row-1", page_no: 3 },
          coverage_status: notATableMarked ? "excluded_with_reason" : "pending",
          reason: notATableMarked ? "not_a_table" : "",
          reviewed_by: notATableMarked ? "reviewer-1" : null,
          reviewed_at: notATableMarked ? "2026-07-16T00:02:00Z" : null,
          candidate_item_ids_json: [],
          spot_check_decision: null,
          value_tier_override: "high",
        },
      ],
    };
  }
  return {
    schema_version: "document_source_coverage/v1",
    parse_run_id: "parse-table-1",
    coverage_state_hash: childrenResolved ? "sha256:done" : confirmed ? "sha256:confirmed" : "sha256:initial",
    coverage_complete: childrenResolved,
    blocking_unit_count: childrenResolved ? 0 : confirmed ? 2 : 2,
    table_asset_hash: "sha256:table-assets",
    parse_status: "success",
    metrics: { blocking_unit_count: childrenResolved ? 0 : 2 },
    table_summaries: [{
      table_id: "table-1",
      page_no: 3,
      page_numbers: [3],
      caption: ["妊娠期 ASM 推荐"],
      headers: [["人群", "建议"]],
      structure_status: "structured",
    }],
    units: [
      {
        coverage_unit_id: "table-parent",
        unit_type: "table",
        source_ref: { source_type: "document_table", table_id: "table-1", page_no: 3 },
        coverage_status: childrenResolved ? "extracted" : "pending",
        reason: childrenResolved ? "derived_from_child_coverage" : "",
        reviewed_by: confirmed ? "reviewer-1" : null,
        reviewed_at: confirmed ? "2026-07-16T00:00:00Z" : null,
        candidate_item_ids_json: childrenResolved ? ["item-1"] : [],
        spot_check_decision: confirmed ? "confirmed" : null,
        value_tier_override: "high",
      },
      {
        coverage_unit_id: "table-row",
        unit_type: "table_row",
        source_ref: { source_type: "document_table_row", table_id: "table-1", row_id: "row-1", page_no: 3 },
        coverage_status: childrenResolved ? "no_eligible_knowledge" : "pending",
        reason: "",
        reviewed_by: childrenResolved ? "reviewer-1" : null,
        reviewed_at: childrenResolved ? "2026-07-16T00:01:00Z" : null,
        candidate_item_ids_json: [],
        spot_check_decision: null,
        value_tier_override: "high",
      },
      {
        coverage_unit_id: "table-cell",
        unit_type: "table_cell",
        source_ref: { source_type: "document_table_cell", table_id: "table-1", cell_ids: ["cell-2"], page_no: 3 },
        coverage_status: "extracted",
        reason: "",
        reviewed_by: null,
        reviewed_at: null,
        candidate_item_ids_json: ["item-1"],
        spot_check_decision: null,
        value_tier_override: "high",
      },
    ],
  };
}

function tablePreview() {
  return {
    table_id: "table-1",
    page_no: 3,
    page_numbers: [3],
    caption: [falseTableMode ? "疑似表格" : "妊娠期 ASM 推荐"],
    footnote: ["使用最低有效剂量。"],
    headers: [["人群", "建议"]],
    structure_status: falseTableMode ? "needs_human_review" : "structured",
    cells: [
      { row_id: "row-0", cell_id: "cell-1", row_index: 0, column_index: 0, rowspan: 1, colspan: 1, is_header: true, header_path: ["人群"], text: "人群" },
      { row_id: "row-0", cell_id: "cell-2", row_index: 0, column_index: 1, rowspan: 1, colspan: 1, is_header: true, header_path: ["建议"], text: "建议" },
      { row_id: "row-1", cell_id: "cell-3", row_index: 1, column_index: 0, rowspan: 1, colspan: 1, is_header: false, header_path: ["人群"], text: "妊娠期" },
      { row_id: "row-1", cell_id: "cell-4", row_index: 1, column_index: 1, rowspan: 1, colspan: 1, is_header: false, header_path: ["建议"], text: "优先单药" },
    ],
  };
}

function envelope(data: unknown): Response {
  return new Response(JSON.stringify({ success: true, data }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

Object.defineProperty(globalThis, "fetch", {
  configurable: true,
  value: async (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url);
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/review-items/item-1/evidence`)) {
      return envelope({
        item_id: "item-1",
        item_type: "recommendation",
        subject: {},
        claim_text: "优先单药",
        condition_expression: {},
        required_facts: [],
        source_refs: [{ table_id: "table-1", row_id: "row-1", cell_ids: ["cell-4"], page_no: 3 }],
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/status`)) {
      return envelope({
        run_id: runId,
        stage: "completed",
        status: "completed",
        progress_percent: 100,
        next_action: "review_content",
        blocking_reasons: [],
        coverage: { review_ready: true },
        go_qualified: true,
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/review-items`)) {
      return envelope({
        run_id: runId,
        items: [{
          item_id: "item-1",
          item_type: "recommendation",
          statement_text: "优先单药",
          subject: {},
          page_numbers: [3],
          evidence_count: 1,
          has_table_source: true,
          max_execution_class: "support_only",
          candidate_hash: "sha256:item",
        }],
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/review-progress`)) {
      return envelope({
        candidate_count: 1,
        decided_count: 1,
        accepted_count: 1,
        revise_count: 0,
        rejected_count: 0,
        merge_count: 0,
        pending_count: 0,
        complete: true,
        decisions: [{ item_id: "item-1", action: "accept" }],
      });
    }
    if (!url.pathname.endsWith(`/document-distillation/runs/${runId}/coverage`)) {
      throw new Error(`unexpected fetch: ${url.pathname}`);
    }
    if ((init?.method || "GET") === "PUT") {
      const body = JSON.parse(String(init?.body || "{}")) as Record<string, unknown>;
      putBodies.push(body);
      const updates = body.updates as Array<Record<string, unknown>>;
      if (updates.some((update) => update.spot_check_decision === "confirmed")) confirmed = true;
      if (updates.some((update) => update.reason === "not_a_table")) notATableMarked = true;
      if (updates.some((update) => update.coverage_unit_id === "table-row" && update.coverage_status === "no_eligible_knowledge")) {
        childrenResolved = true;
      }
      return envelope({ run_id: runId, source_coverage: sourceCoverage() });
    }
    return envelope({
      run_id: runId,
      coverage: null,
      source_coverage: sourceCoverage(),
      table_preview: tablePreview(),
    });
  },
});

async function run() {
  const { cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { DocumentCoverageReview } = await import("./DocumentCoverageReview");
  const workspaceRun = {
    run_id: runId,
    document_id: "doc-1",
    source_file_id: "file-1",
    parse_strategy: "mineru_table_first",
    source_title: "ASM guideline",
    source_authority: "Authority",
    source_doc_type: "guideline",
    artifact_mode: "scope_driven_v1",
    run_kind: "legacy_full" as const,
    stage: "completed",
    status: "completed",
    next_action: "review_content",
    blocking_reasons: [],
    progress_percent: 100,
    candidate_count: 1,
    decided_count: 1,
    accepted_count: 1,
    updated_at: "2026-07-16T00:00:00Z",
    needs_attention: false,
  };

  const view = render(
    <DocumentCoverageReview
      run={workspaceRun}
      initialTableId="table-1"
      initialItemId="item-1"
      onSelectTable={() => {}}
      onOpenItem={() => {}}
      onOpenPdf={() => {}}
      onChanged={async () => {}}
    />,
  );
  await waitFor(() => assert.ok(view.getByTestId("document-table-viewer")));
  assert.ok(view.getByText("优先单药"));
  await waitFor(() => assert.match(view.getByText("优先单药").className, /bg-warning-bg/));

  fireEvent.click(view.getByText("确认结构"));
  await waitFor(() => assert.equal(confirmed, true));
  assert.deepEqual(putBodies[0], {
    expected_coverage_state_hash: "sha256:initial",
    updates: [{ coverage_unit_id: "table-parent", spot_check_decision: "confirmed" }],
  });

  const childAction = await waitFor(() => view.getByTestId("table-child-action"));
  fireEvent.pointerDown(childAction, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
  fireEvent.keyDown(childAction, { key: "ArrowDown", code: "ArrowDown" });
  fireEvent.click(await waitFor(() => within(document.body).getByText("无可提炼知识")));
  fireEvent.click(view.getByTestId("resolve-table-children"));
  await waitFor(() => assert.equal(childrenResolved, true));
  assert.deepEqual(putBodies[1], {
    expected_coverage_state_hash: "sha256:confirmed",
    updates: [{ coverage_unit_id: "table-row", coverage_status: "no_eligible_knowledge", reason: "" }],
  });
  await waitFor(() => assert.ok(view.getByText("原文已全部处理")));

  cleanup();

  const { DocumentTableViewer } = await import("./DocumentTableViewer");
  const largeTable = tablePreview();
  largeTable.cells = Array.from({ length: 201 }, (_, index) => ({
    row_id: `large-row-${index}`,
    cell_id: `large-cell-${index}`,
    row_index: index,
    column_index: 0,
    rowspan: index === 0 ? 2 : 1,
    colspan: 1,
    is_header: index === 0,
    header_path: index === 0 ? ["标题"] : ["标题"],
    text: index === 200 ? "最后一行" : `第 ${index + 1} 行`,
  }));
  const largeView = render(<DocumentTableViewer table={largeTable} />);
  assert.ok(largeView.getByText("表格已识别"));
  assert.equal(largeView.container.textContent?.includes("structured"), false);
  assert.ok(largeView.getByText("显示完整表格"));
  assert.equal(largeView.queryByText("最后一行"), null);
  fireEvent.click(largeView.getByText("显示完整表格"));
  await waitFor(() => assert.ok(largeView.getByText("最后一行")));
  assert.equal(largeView.getByText("第 1 行").getAttribute("rowspan"), "2");
  cleanup();

  falseTableMode = true;
  notATableMarked = false;
  const falseTableView = render(
    <DocumentCoverageReview
      run={{ ...workspaceRun, parse_strategy: "fast" }}
      initialTableId="table-1"
      onSelectTable={() => {}}
      onOpenItem={() => {}}
      onChanged={async () => {}}
    />,
  );
  fireEvent.click(await waitFor(() => falseTableView.getByText("这不是表格")));
  await waitFor(() => assert.equal(notATableMarked, true));
  assert.deepEqual(putBodies.at(-1), {
    expected_coverage_state_hash: "sha256:not-table",
    updates: [{
      coverage_unit_id: "table-parent",
      coverage_status: "excluded_with_reason",
      reason: "not_a_table",
    }],
  });
  cleanup();

  falseTableMode = false;
  confirmed = false;
  childrenResolved = true;
  const { DocumentContentReview } = await import("./DocumentContentReview");
  const reviewView = render(
    <DocumentContentReview
      documentId="doc-1"
      runId={runId}
      currentVersionId={null}
      onChanged={async () => {}}
    />,
  );
  await waitFor(() => {
    const publishButton = reviewView.getByTestId("review-primary-action") as HTMLButtonElement;
    assert.equal(publishButton.disabled, true);
    assert.ok(reviewView.getByText(/引用表格未确认结构/));
  });

  console.log("DocumentDistillationPhaseC DOM test: passed");
  cleanup();
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
