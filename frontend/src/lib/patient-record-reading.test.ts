import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import type { PatientRecordUnit } from "./api";
import { safeTableRows, unitBoxPercent, unitBoxPixels } from "./patient-record-reading";

const geometry = {
  width: 100, height: 200, display_width: 100, display_height: 200,
  rotation: 0, rotation_matrix: [1, 0, 0, 1, 0, 0],
};
function unit(space: string, bbox: number[]): PatientRecordUnit {
  return {
    unit_id: "1:blocks:0", page_no: 1, order_index: 0, unit_type: "paragraph",
    full_text: "示例", table_ref: null, usage_restrictions: [], content: {},
    quality: { location_quality: "native" },
    coordinates: { bbox, visual_bbox: null, coordinate_space: space, geometry },
  };
}

test("page coordinates use the 2x PNG scale and keep the same CSS position", () => {
  const native = unit("pymupdf_unrotated_points", [10, 20, 30, 40]);
  const mineru = unit("mineru_normalized_1000", [100, 100, 300, 200]);
  assert.deepEqual(unitBoxPixels(native), [20, 40, 40, 40]);
  assert.deepEqual(unitBoxPixels(mineru), [20, 40, 40, 40]);
  assert.deepEqual(unitBoxPercent(native), [10, 10, 20, 10]);
  assert.deepEqual(unitBoxPercent(mineru), [10, 10, 20, 10]);
  assert.deepEqual(unitBoxPercent(unit("pymupdf_unrotated_points_candidate", [10, 20, 30, 40])), [10, 10, 20, 10]);
  native.quality = { location_quality: "needs_review" };
  assert.equal(unitBoxPixels(native), null);
  native.coordinates!.can_highlight = true;
  assert.deepEqual(unitBoxPercent(native), [10, 10, 20, 10]);
  native.coordinates!.can_highlight = false;
  native.quality = { location_quality: "exact" };
  assert.equal(unitBoxPixels(native), null);
  assert.equal(unitBoxPixels(unit("unknown", [10, 20, 30, 40])), null);
  assert.equal(unitBoxPixels(unit("pymupdf_unrotated_points", [-1, 20, 30, 40])), null);
});

test("table HTML is reduced to escaped cell text and structural spans", () => {
  const dom = new JSDOM("<!doctype html><html><body></body></html>");
  Object.defineProperty(globalThis, "DOMParser", { value: dom.window.DOMParser, configurable: true });
  const rows = safeTableRows(
    '<table><tr><th rowspan="2" onclick="alert(1)">项目<script>alert(2)</script></th>' +
    '<td onmouseover="alert(3)"><img src=x onerror="alert(4)">血糖</td></tr></table>',
  );
  assert.deepEqual(rows, [[
    { text: "项目", rowSpan: 2, colSpan: 1, header: true },
    { text: "血糖", rowSpan: 1, colSpan: 1, header: false },
  ]]);
  assert.equal(safeTableRows("<script>alert(1)</script>"), null);
});
