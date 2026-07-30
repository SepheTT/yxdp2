/**
 * Real DOM coverage-to-publish flow.
 * Run with: npx tsx src/components/document-distillation/DocumentDistillationCoverageFlow.dom.test.tsx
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

const runId = "phase-b-dom-run";
let coverageComplete = false;
let conflictOnce = false;
let putBody: Record<string, unknown> | null = null;

const blockingUnit = {
  coverage_unit_id: "coverage-unit-1",
  unit_type: "block",
  source_ref: { source_type: "document_block", page_no: 2, block_id: "block-1" },
  coverage_status: "pending",
  reason: "",
  reviewed_by: null,
  reviewed_at: null,
  candidate_item_ids_json: [],
  spot_check_decision: null,
  value_tier_override: null,
};

function sourceCoverage() {
  return {
    schema_version: "document_source_coverage/v1",
    parse_run_id: "parse-run-1",
    document_ir_hash: "sha256:ir",
    coverage_state_hash: coverageComplete ? "sha256:coverage-new" : "sha256:coverage-old",
    coverage_complete: coverageComplete,
    blocking_unit_count: coverageComplete ? 0 : 1,
    table_asset_hash: "sha256:tables",
    parse_status: "success",
    metrics: { blocking_unit_count: coverageComplete ? 0 : 1 },
    units: coverageComplete ? [{ ...blockingUnit, coverage_status: "no_eligible_knowledge", reason: "human confirmed" }] : [blockingUnit],
    table_summaries: [],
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
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/status`)) {
      return envelope({
        run_id: runId,
        stage: "completed",
        status: "completed",
        progress_percent: 100,
        next_action: "review_content",
        blocking_reasons: [],
        coverage: { review_ready: true },
        scope_summary: { scope_hash: "sha256:scope" },
        go_qualified: true,
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/coverage`)) {
      if ((init?.method || "GET") === "PUT") {
        if (conflictOnce) {
          conflictOnce = false;
          return new Response(JSON.stringify({
            detail: { code: "coverage_state_conflict", message: "coverage changed" },
          }), {
            status: 409,
            headers: { "Content-Type": "application/json" },
          });
        }
        putBody = JSON.parse(String(init?.body || "{}"));
        coverageComplete = true;
        return envelope({ run_id: runId, source_coverage: sourceCoverage() });
      }
      return envelope({ run_id: runId, coverage: null, source_coverage: sourceCoverage() });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/review-items`)) {
      return envelope({ run_id: runId, items: [{
        item_id: "item-1",
        item_type: "recommendation",
        statement_text: "Use the lowest effective dose.",
        subject: {},
        page_numbers: [2],
        evidence_count: 1,
        has_table_source: false,
        max_execution_class: "support_only",
        candidate_hash: "sha256:item",
      }], decisions_hash: "sha256:decisions" });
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
    throw new Error(`unexpected fetch: ${url.pathname}`);
  },
});

async function run() {
  const { cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { DocumentDistillationOverview } = await import("./DocumentDistillationOverview");
  const { DocumentCoverageReview } = await import("./DocumentCoverageReview");
  const { DocumentContentReview } = await import("./DocumentContentReview");

  const workspaceRun = {
    run_id: runId,
    document_id: "doc-1",
    source_file_id: "file-1",
    parse_strategy: "fast",
    source_title: "Guideline",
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

  let coverageOpened = false;
  const overview = render(
    <DocumentDistillationOverview run={workspaceRun} onChanged={async () => {}} onOpenReview={() => {}} onOpenCoverage={() => { coverageOpened = true; }} />,
  );
  await waitFor(() => assert.ok(overview.getByTestId("source-coverage-blockers")));
  fireEvent.click(overview.getByText("打开原文核对"));
  assert.equal(coverageOpened, true);

  cleanup();
  const coverageReview = render(
    <DocumentCoverageReview
      run={workspaceRun}
      onSelectTable={() => {}}
      onOpenItem={() => {}}
      onChanged={async () => {}}
    />,
  );
  const trigger = await waitFor(() => coverageReview.getByTestId("coverage-action-coverage-unit-1"));
  fireEvent.pointerDown(trigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
  fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
  const option = await waitFor(() => within(document.body).getByText("无可提炼知识"));
  fireEvent.click(option);
  fireEvent.click(coverageReview.getByTestId("save-source-coverage"));
  await waitFor(() => assert.equal(coverageComplete, true));
  assert.deepEqual(putBody, {
    expected_coverage_state_hash: "sha256:coverage-old",
    updates: [{
      coverage_unit_id: "coverage-unit-1",
      coverage_status: "no_eligible_knowledge",
      reason: "",
    }],
  });
  assert.equal(JSON.stringify(putBody).includes("candidate_item_ids_json"), false);

  cleanup();
  coverageComplete = false;
  conflictOnce = true;
  const conflictView = render(
    <DocumentCoverageReview
      run={workspaceRun}
      onSelectTable={() => {}}
      onOpenItem={() => {}}
      onChanged={async () => {}}
    />,
  );
  const conflictTrigger = await waitFor(() => conflictView.getByTestId("coverage-action-coverage-unit-1"));
  fireEvent.pointerDown(conflictTrigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
  fireEvent.keyDown(conflictTrigger, { key: "ArrowDown", code: "ArrowDown" });
  fireEvent.click(await waitFor(() => within(document.body).getByText("无可提炼知识")));
  fireEvent.click(conflictView.getByTestId("save-source-coverage"));
  await waitFor(() => assert.ok(conflictView.getByText("原文核对内容已变化，页面已刷新，请重新选择处理项。")));
  assert.equal((conflictView.getByTestId("save-source-coverage") as HTMLButtonElement).disabled, true);

  cleanup();
  coverageComplete = true;
  const review = render(
    <DocumentContentReview
      runId={runId}
      submit={{ kind: "direct-publish", onDirectPublish: async () => "" }}
    />,
  );
  await waitFor(() => {
    const button = review.getByTestId("review-primary-action") as HTMLButtonElement;
    assert.equal(button.disabled, false);
  });

  console.log("DocumentDistillationCoverageFlow DOM test: passed");
  cleanup();
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
