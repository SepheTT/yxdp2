import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordPage } from "@/lib/api";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "Event"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window :
    (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
URL.revokeObjectURL = () => {};
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true,
  exports: { patientRecordPageImage: async () => "blob:page" } } as never;
const page: PatientRecordPage = {
  parse_run_id: "r", page_no: 55, status: "success", recognition_method: "ocr", quality_grade: "需核对",
  failure_reason: null, attempts: 1, updated_at: "now", quality_reasons: [],
  geometry: { width: 100, height: 200, display_width: 100, display_height: 200, rotation: 0, rotation_matrix: [1,0,0,1,0,0] },
  quality_signals: [{ code: "uncovered_content", triggered: true, value: { regions: [
    { visual_bbox: [10,40,90,180], coordinate_space: "pymupdf_display_points", basis: "table_line_deficit" },
  ] } }],
};
test("original renders dashed display-coordinate regions, survives zoom, clears stale page hints", async () => {
  const { render, screen, fireEvent, cleanup } = await import("@testing-library/react");
  const { RecordReader } = await import("./RecordReader");
  const props = { versionId: "v", page: 55, pageCount: 62, onPage: () => {}, pageQuality: page };
  const view = render(<RecordReader {...props} />);
  await screen.findByAltText("病历原件第 55 页");
  const box = screen.getByLabelText("可能未识别的区域");
  assert.equal(box.style.left, "10%"); assert.equal(box.style.top, "20%");
  assert.equal(box.style.width, "80%"); assert.equal(box.style.height, "70%");
  assert.match(box.className, /border-dashed/); assert.match(box.className, /dark:/);
  fireEvent.click(screen.getByLabelText("放大原页"));
  assert.equal(screen.getByLabelText("可能未识别的区域").style.width, "80%");
  view.rerender(<RecordReader {...props} page={56} />);
  await screen.findByAltText("病历原件第 56 页");
  assert.equal(screen.queryByLabelText("可能未识别的区域"), null);
  view.rerender(<RecordReader {...props} pageQuality={{ ...page, quality_signals: [{ code: "uncovered_content", triggered: false }] }} />);
  await screen.findByAltText("病历原件第 55 页");
  assert.equal(screen.queryByLabelText("可能未识别的区域"), null);
  cleanup();
});


test("snapshot text highlighter uses code points including emoji and newlines", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 render(<SnapshotText text={"甲😀\n目标"} start={1} end={3} />);
 assert.equal(document.querySelector("mark")?.textContent,"😀\n");
 assert.equal(screen.getByLabelText("冻结原文").textContent,"甲😀\n目标");
 assert.equal(document.querySelectorAll("img").length,0);cleanup();
});
