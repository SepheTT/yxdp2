import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordUnit } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "getComputedStyle", "Event", "MouseEvent", "CustomEvent", "NodeFilter", "HTMLInputElement"]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true,
  exports: { patientRecordTableImage: async () => "blob:table", patientRecordPageImage: async () => "blob:page" } } as never;

const base: PatientRecordUnit = {
  unit_id: "1:tables:0", page_no: 1, order_index: 0, unit_type: "table", full_text: "原始识别文字",
  table_ref: null, coordinates: null, quality: null, usage_restrictions: [], content: {},
  structure_defect: true, raw_table_text: "原始识别文字",
};

test("defective tables show original text; sound tables show merged, blank and unknown cells", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordTableViewer } = await import("./RecordTableViewer");
  let closed = 0;
  const view = render(<RecordTableViewer versionId="v" unit={base} onClose={() => { closed++; }} />);
  await waitFor(() => assert.ok(screen.getByAltText("第 1 页的表格原图")));
  assert.ok(screen.getByText(/行列未能可靠对应/));
  assert.equal(screen.queryByRole("table"), null);
  assert.equal(screen.getAllByText("原始识别文字").length, 2);
  assert.equal(screen.queryByText("扫描识别，关键内容请看原件"), null);
  assert.equal(document.activeElement?.textContent, "关闭表格");
  view.rerender(<RecordTableViewer versionId="v" unit={{ ...base, structure_defect: false, table_scan_origin: true,
    table_rows: [[{ text: "项目", row_span: 1, col_span: 2, header: true, state: "text" }],
      [{ text: "", row_span: 1, col_span: 1, header: false, state: "blank" },
       { text: "无法识别", row_span: 1, col_span: 1, header: false, state: "unrecognized" }]] }}
    onClose={() => { closed++; }} />);
  assert.ok(screen.getByRole("table"));
  assert.ok(screen.getByText("扫描识别，关键内容请看原件"));
  assert.equal(screen.getByRole("columnheader", { name: "项目" }).getAttribute("colspan"), "2");
  assert.ok(screen.getByText("空白"));
  assert.ok(screen.getByText("无法识别"));
  fireEvent.keyDown(screen.getByRole("button", { name: "关闭表格" }), { key: "Tab", shiftKey: true });
  assert.equal(document.activeElement?.getAttribute("aria-label"), "放大表格原图");
  fireEvent.click(screen.getByRole("button", { name: "放大表格原图" }));
  assert.ok(screen.getByText("125%"));
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  assert.equal(closed, 1);
  cleanup();
});
