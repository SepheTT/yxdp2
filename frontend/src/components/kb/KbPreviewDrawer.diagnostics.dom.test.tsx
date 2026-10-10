import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: { getItem: () => "admin-1", setItem() {}, removeItem() {}, clear() {} }, configurable: true });
Object.defineProperty(globalThis, "requestAnimationFrame", { value: (callback: FrameRequestCallback) => setTimeout(() => callback(Date.now()), 0), configurable: true });
Object.defineProperty(globalThis, "cancelAnimationFrame", { value: (handle: ReturnType<typeof setTimeout>) => clearTimeout(handle), configurable: true });
Object.defineProperty(globalThis, "ResizeObserver", { value: class { observe() {} disconnect() {} unobserve() {} }, configurable: true });
Object.defineProperty(dom.window, "matchMedia", { value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }), configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });

let previewCalls = 0;
Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    const isPreview = url.endsWith("/retrieval-diagnostics/preview");
    if (isPreview) previewCalls += 1;
    const data = isPreview ? {
      contract_version: "document_retrieval_diagnostics/v1",
      source_document_id: "doc-1", parse_run_id: "parse-1", annotation_id: "ann-1", projection_id: "proj-1",
      query: "1.2.1是什么", query_embedding_status: "remote_ok", semantic_enabled: true,
      candidate_budget: 36, context_token_budget: 3200, display_limit: 12, total_candidates: 1,
      candidates: [{ chunk_id: "chunk-1", chunk_order: 1, page_no: 2, section_path: ["1", "1.2.1"], evidence_text: "检索命中正文" }],
      parents: [], trace: { provider: "linearrag" }, limitations: [], context_truncated: false,
    } : {
      contract_version: "document_retrieval_diagnostics/v1",
      source_document_id: "doc-1", parse_run_id: "parse-1", annotation_id: "ann-1", projection_id: "proj-1",
      document_ir_hash: "ir", annotation_hash: "ann", projection_hash: "proj", doc_title: "指导原则.pdf",
      schema_versions: { ruleset: "document_structure_rules/v5" }, view: "summary",
      metrics: { structure: { resolved_unit_ratio: 0.95 }, projection: { child_count: 8, parent_count: 2 } },
      parity: { status: "matched", local_count: 8, pg_count: 8, qdrant_count: 8, qdrant_enabled: true },
      next_cursor: null,
    };
    assert.equal(isPreview ? init?.method : undefined, isPreview ? "POST" : undefined);
    return { ok: true, status: 200, json: async () => ({ success: true, data, error: null }) };
  },
  configurable: true,
});

async function run() {
  const { fireEvent, render, waitFor } = await import("@testing-library/react");
  const { KbPreviewDrawer } = await import("./KbPreviewDrawer");
  const pending = { availability_state: "processing", latest_ingest_request_status: "running",
    latest_ingest_stage: "request_created", parse_progress: { total_pages: 24, processed_pages: 6, recognized_pages: 6, failed_pages: 0 } };
  const view = render(<KbPreviewDrawer open onOpenChange={() => {}} docId="doc-1" document={pending} />);
  assert.equal(view.getByTestId("kb-preview-parse-progress").textContent?.trim(), "已识别 6/24 页");
  view.rerender(<KbPreviewDrawer open onOpenChange={() => {}} docId="doc-1" document={{ ...pending,
    parse_progress: { ...pending.parse_progress, processed_pages: 12, recognized_pages: 12 } }} />);
  assert.equal(view.getByTestId("kb-preview-parse-progress").textContent?.trim(), "已识别 12/24 页");
  view.rerender(<KbPreviewDrawer open onOpenChange={() => {}} docId="doc-1" document={{
    availability_state: "ready", latest_ingest_request_status: "success", latest_ingest_stage: "activated" }} />);
  assert.equal(view.queryByTestId("kb-preview-parse-progress"), null);
  await waitFor(() => assert.ok(view.getByText("指导原则.pdf")));
  assert.equal(previewCalls, 0, "opening diagnostics must not spend an embedding");

  const previewTab = view.getByRole("tab", { name: "检索预览" });
  fireEvent.pointerDown(previewTab, { button: 0, ctrlKey: false });
  fireEvent.click(previewTab);
  await waitFor(() => assert.ok(view.getByText(/输入问题后才执行真实检索/)));
  assert.equal(previewCalls, 0, "opening the preview tab must remain read-only");

  fireEvent.change(view.getByPlaceholderText("例如：1.2.1 的用药原则是什么？"), { target: { value: "1.2.1是什么" } });
  fireEvent.click(view.getByRole("button", { name: "执行检索" }));
  await waitFor(() => assert.ok(view.getByText("检索命中正文")));
  assert.equal(previewCalls, 1);
  view.unmount();
  console.log("KbPreviewDrawer diagnostics DOM test: passed");
}

void run().catch((error) => { console.error(error); process.exit(1); });
