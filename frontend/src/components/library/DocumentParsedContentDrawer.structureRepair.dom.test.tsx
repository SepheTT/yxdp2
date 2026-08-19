/**
 * Visual structure repair editor contract.
 * Run with: npx tsx src/components/library/DocumentParsedContentDrawer.structureRepair.dom.test.tsx
 */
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
  HTMLTextAreaElement: dom.window.HTMLTextAreaElement,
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
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "admin-1", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.defineProperty(dom.window, "confirm", { value: () => true, configurable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, {
    value() { return false; },
    configurable: true,
  });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis.URL, "createObjectURL", { value: () => "blob:table-candidate", configurable: true });
Object.defineProperty(globalThis.URL, "revokeObjectURL", { value() {}, configurable: true });

let postMode: "source-error" | "success" = "source-error";
const submittedBodies: Array<Record<string, unknown>> = [];
Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/candidates/") && url.endsWith("/asset")) {
      return new Response(new Blob(["png"]), { status: 200, headers: { "Content-Type": "image/png" } });
    }
    if (url.endsWith("/structure-repairs") && init?.method === "POST") {
      submittedBodies.push(JSON.parse(String(init.body || "{}")) as Record<string, unknown>);
      if (postMode === "source-error") {
        return new Response(JSON.stringify({
          detail: {
            code: "source_text_not_verified",
            location: { field: "matrix", row: 2, column: 1 },
          },
        }), { status: 422, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({
        success: true,
        data: {
          repair_id: "repair-1",
          status: "active",
          request_status: "success",
          base_parse_run_id: "parse-1",
          created_at: "2026-08-19T00:00:00Z",
        },
        error: null,
      }), { status: 202, headers: { "Content-Type": "application/json" } });
    }
    throw new Error(`unexpected fetch: ${url}`);
  },
  configurable: true,
});

async function run() {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { TableStructureRepairSheet } = await import("./DocumentParsedContentDrawer");
  const { DocumentTableMatrixEditor } = await import("./DocumentTableMatrixEditor");

  function MatrixHarness() {
    const [matrix, setMatrix] = React.useState([
      ["危险因素", "预防建议"],
      ["呼吸衰竭", "使用PPIs"],
      ["凝血功能障碍", ""],
    ]);
    return <DocumentTableMatrixEditor matrix={matrix} onChange={setMatrix} />;
  }

  const matrixView = render(<MatrixHarness />);
  const rangeStart = matrixView.getByTestId("matrix-cell-2-2");
  const rangeEnd = matrixView.getByTestId("matrix-cell-3-2");
  fireEvent.mouseDown(rangeStart);
  fireEvent.focus(rangeStart);
  fireEvent.click(rangeStart);
  fireEvent.mouseDown(rangeEnd, { shiftKey: true });
  fireEvent.focus(rangeEnd);
  fireEvent.click(rangeEnd, { shiftKey: true });
  assert.equal(
    matrixView.getByRole("button", { name: "纵向合并" }).hasAttribute("disabled"),
    false,
    "focus before Shift+click must not overwrite the merge-range origin",
  );
  cleanup();

  let repaired = 0;
  const view = render(
    <TableStructureRepairSheet
      fileId="file-1"
      candidate={{
        candidate_kind: "table",
        status: "review_required",
        candidate_hash: "sha256:candidate",
        detector_version: "v1",
        parse_run_id: "parse-1",
        source_item_id: "mineru_p4_i22",
        source_item_type: "code",
        source_item_content_hash: "sha256:item",
        page_no: 4,
        text: "危险因素 预防建议",
        reason_codes: ["mineru_code_in_pdf"],
        derived_blocks: [{ block_id: "block-1" }],
        raw_artifact_hash: "sha256:raw",
        document_ir_hash: "sha256:ir",
      }}
      originalText="危险因素 预防建议"
      open
      onOpenChange={() => {}}
      onRepaired={async () => { repaired += 1; }}
    />,
  );

  assert.equal(view.queryByText(/TSV/), null);
  assert.ok(view.getByRole("button", { name: /新增行/ }));
  assert.ok(view.getByRole("button", { name: /新增列/ }));
  assert.ok(view.getByRole("button", { name: "纵向合并" }));

  fireEvent.change(view.getByTestId("matrix-cell-1-1"), { target: { value: "危险因素" } });
  fireEvent.change(view.getByTestId("matrix-cell-1-2"), { target: { value: "预防建议" } });
  fireEvent.change(view.getByTestId("matrix-cell-2-1"), { target: { value: "错误内容" } });
  fireEvent.change(view.getByTestId("matrix-cell-2-2"), { target: { value: "使用PPIs" } });

  const submit = view.getByRole("button", { name: "生成新的解析版本" });
  assert.equal(submit.hasAttribute("disabled"), false);
  fireEvent.click(submit);
  await waitFor(() => {
    assert.equal(view.getByTestId("matrix-cell-2-1").getAttribute("aria-invalid"), "true");
    assert.match(view.getByText(/第 2 行第 1 列未能/).textContent || "", /PDF 文本层/);
  });

  postMode = "success";
  fireEvent.change(view.getByTestId("matrix-cell-2-1"), { target: { value: "呼吸衰竭" } });
  fireEvent.click(view.getByRole("button", { name: "生成新的解析版本" }));
  await waitFor(() => assert.equal(repaired, 1));

  const lastBody = submittedBodies.at(-1) || {};
  assert.deepEqual(lastBody.matrix, [
    ["危险因素", "预防建议"],
    ["呼吸衰竭", "使用PPIs"],
  ]);
  console.log("DocumentParsedContentDrawer structure repair DOM test: passed");
  cleanup();
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
