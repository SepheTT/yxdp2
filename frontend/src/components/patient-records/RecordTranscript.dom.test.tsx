import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordPageContent, PatientRecordUnit } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "Event", "DOMParser"]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

const table: PatientRecordUnit = {
  unit_id: "1:tables:0", page_no: 1, order_index: 0, unit_type: "table", full_text: "血糖 5",
  table_ref: { raw_structure: { html: "<table><tr><td>血糖</td><td>5</td></tr></table>" } },
  coordinates: null, quality: { structure_quality: "needs_review" },
  usage_restrictions: [], content: { structure_issues: ["原生几何表格候选；行列和合并关系尚未核对", "结构来自 OCR、数值尚未对齐"] },
  structure_defect: false, structure_note: "表格结构由图像识别得到，数值以原文文字为准。",
};
const base: PatientRecordPageContent = {
  version_id: "v", parse_run_id: "run", transcript: null, units: [table],
  page: {
    parse_run_id: "run", page_no: 1, status: "success", recognition_method: "text_layer+ocr",
    quality_grade: "较可靠", failure_reason: null, attempts: 1, updated_at: "now",
    quality_reasons: [], quality_signals: [], geometry: null,
  },
};

test("table notices distinguish numeric alignment from a structural defect", async () => {
  const { cleanup, render, screen } = await import("@testing-library/react");
  const { RecordTranscript } = await import("./RecordTranscript");
  const props = { selectedId: null, onSelect: () => {}, onOriginal: () => {},
    onRetry: () => {}, retrying: false, canRetry: false };
  const view = render(<RecordTranscript {...props} content={base} />);
  assert.ok(screen.getByText("表格结构由图像识别得到，数值以原文文字为准。"));
  assert.equal(screen.queryByText("这张表的行列未能可靠对应，请以原图为准。"), null);
  assert.ok(screen.getByRole("table"));
  view.rerender(<RecordTranscript {...props} content={{
    ...base,
    units: [{ ...table, table_ref: {
      ocr_structure_reference: {
        unit_id: "1:tables:ocr", values_authoritative: false,
        raw_structure: { html: "<table><tr><td>血糖</td><td>5</td></tr></table>" },
      },
    } }],
  }} />);
  assert.ok(screen.getByText("原文文字：血糖 5"));
  assert.ok(screen.getByRole("table"));
  view.rerender(<RecordTranscript {...props} content={{ ...base, page: { ...base.page, recognition_method: "ocr" },
    units: [{ ...table, structure_note: null }] }} />);
  assert.equal(screen.queryByText("表格结构由图像识别得到，数值以原文文字为准。"), null);
  assert.equal(screen.queryByText("这张表的行列未能可靠对应，请以原图为准。"), null);
  view.rerender(<RecordTranscript {...props} content={{
    ...base, units: [{ ...table, structure_defect: true, structure_note: null,
      content: { structure_issues: ["表格没有 HTML 单元格"] } }],
  }} />);
  assert.ok(screen.getByText("这张表的行列未能可靠对应，请以原图为准。"));
  assert.equal(screen.queryByText("表格结构由图像识别得到，数值以原文文字为准。"), null);
  const legacyTable = { ...table };
  delete legacyTable.structure_defect;
  delete legacyTable.structure_note;
  view.rerender(<RecordTranscript {...props} content={{
    ...base, units: [{ ...legacyTable,
      content: { structure_issues: ["表格行列冲突"] } }],
  }} />);
  assert.equal(screen.queryByText("这张表的行列未能可靠对应，请以原图为准。"), null);
  cleanup();
});

test("reading view separates other text and old unit lists still render", async () => {
  const { cleanup, fireEvent, render, screen } = await import("@testing-library/react");
  const { RecordTranscript } = await import("./RecordTranscript");
  const textUnit = { ...table, unit_id: "1:blocks:0", unit_type: "paragraph" as const,
    full_text: "患者主诉", table_ref: null, content: {} };
  const other = { ...textUnit, unit_id: "1:blocks:1", full_text: "水印824" };
  let selected = "";
  const view = render(<RecordTranscript content={{ ...base, units: [textUnit], other_text: [other] }}
    selectedId={null} onSelect={(unit) => { selected = unit.unit_id; }} onOriginal={() => {}}
    onRetry={() => {}} retrying={false} canRetry={false} />);
  assert.equal(screen.getByText("水印824").closest("details")?.open, false);
  assert.equal(view.container.querySelector("li > .border"), null);
  assert.equal(screen.queryByText("定位这段内容"), null);
  fireEvent.click(screen.getByText("患者主诉"));
  assert.equal(selected, "1:blocks:0");
  fireEvent.keyDown(screen.getByRole("button", { name: /患者主诉/ }), { key: "Enter" });
  assert.equal(selected, "1:blocks:0");
  fireEvent.click(screen.getByText("页面上的其他文字（可能是水印或页眉）"));
  assert.equal(screen.getByText("水印824").closest("details")?.open, true);
  view.rerender(<RecordTranscript content={{ ...base, units: [other, textUnit] }}
    selectedId={null} onSelect={() => {}} onOriginal={() => {}}
    onRetry={() => {}} retrying={false} canRetry={false} />);
  assert.ok(screen.getByText("水印824"));
  assert.equal(screen.queryByText("页面上的其他文字（可能是水印或页眉）"), null);
  cleanup();
});

test("coverage hint is gentle, links to original, and disappears on a complete page", async () => {
  const { cleanup, fireEvent, render, screen } = await import("@testing-library/react");
  const { RecordTranscript } = await import("./RecordTranscript");
  let opened = 0;
  const props = { selectedId: null, onSelect: () => {}, onOriginal: () => { opened++; },
    onRetry: () => {}, retrying: false, canRetry: false };
  const reason = "本页可能有内容未识别，请查看原页";
  const view = render(<RecordTranscript {...props} content={{ ...base, page: { ...base.page,
    quality_grade: "需核对", quality_reasons: [reason],
    quality_signals: [{ code: "uncovered_content", triggered: true }] } }} />);
  assert.match(screen.getByRole("status").textContent ?? "", /本页可能有内容未识别/);
  assert.match(screen.getByRole("status").className, /dark:/);
  assert.equal(screen.getAllByText(reason).length, 1);
  fireEvent.click(screen.getByRole("button", { name: "看原页" }));
  assert.equal(opened, 1);
  view.rerender(<RecordTranscript {...props} content={base} />);
  assert.equal(screen.queryByText(reason), null);
  cleanup();
});

test("OCR units on a mixed page share one scan hint above the transcription", async () => {
  const { cleanup, render, screen } = await import("@testing-library/react");
  const { RecordTranscript } = await import("./RecordTranscript");
  const native = { ...table, unit_id: "1:blocks:1", unit_type: "paragraph" as const,
    full_text: "电子文字", table_ref: null, recognition: undefined, content: {} };
  const ocr = { ...native, unit_id: "1:blocks:2", full_text: "图片识别文字", recognition: "ocr" as const, scan_origin: true };
  const units = [native, ...Array.from({length: 9}, (_, index) => ({
    ...ocr, unit_id: `ocr-${index}`, full_text: `图片识别文字 ${index + 1}`,
  }))];
  const props = { selectedId: null, onSelect: () => {}, onOriginal: () => {},
    onRetry: () => {}, retrying: false, canRetry: false };
  const view = render(<RecordTranscript {...props} content={{ ...base, units }} />);
  const hint = "扫描识别，关键内容请看原件";
  assert.equal(screen.getAllByText(hint).length, 1);
  assert.equal(screen.getByText(hint).closest("li"), null);
  assert.ok(screen.getByText("图片识别文字 9"));
  view.rerender(<RecordTranscript {...props} content={{ ...base, page: { ...base.page, page_no: 2 }, units: [native] }} />);
  assert.equal(screen.queryByText(hint), null);
  cleanup();
});

test("existing page handwriting signal is labelled as suspected, not assigned to a unit", async () => {
  const { cleanup, render, screen } = await import("@testing-library/react");
  const { RecordTranscript } = await import("./RecordTranscript");
  render(<RecordTranscript content={{ ...base, page: { ...base.page,
    quality_signals: [{ code: "suspected_handwriting", triggered: true }] } }} selectedId={null}
    onSelect={() => {}} onOriginal={() => {}} onRetry={() => {}} retrying={false} canRetry={false} />);
  assert.ok(screen.getByText("本页疑似手写，关键内容请看原件"));
  cleanup();
});

test("inline image markers are styled annotations and preserve table presentation", async () => {
  const { cleanup, render, screen } = await import("@testing-library/react");
  const { RecordTranscript } = await import("./RecordTranscript");
  const props = { selectedId: null, onSelect: () => {}, onOriginal: () => {},
    onRetry: () => {}, retrying: false, canRetry: false };
  const view = render(<RecordTranscript {...props} content={{ ...base,
    page: { ...base.page, quality_signals: [{ code: "inline_handwriting", triggered: true, reason: "位置提示", value: true }] },
    units: [{ ...table, full_text: "我接受术后疼痛治疗", content: { inline_images: [
      { bbox: [1, 2, 3, 4], char_offset: 1, kind: "handwriting_inline" },
    ] } }],
  }} />);
  assert.ok(screen.getByText("本页含手写内容，关键内容请看原页"));
  const marker = screen.getByText("［手写内容未识别——可能改变本句的肯定或否定（例如“拒绝”），以原页为准］");
  assert.equal(marker.dataset.systemAnnotation, "inline-image");
  assert.equal(marker.parentElement?.textContent, "我［手写内容未识别——可能改变本句的肯定或否定（例如“拒绝”），以原页为准］接受术后疼痛治疗");
  assert.ok(screen.getByRole("table"));
  assert.ok(view.container.querySelector('[data-system-annotation="inline-image"]'));
  cleanup();
});


test("snapshot raw text preserves whitespace and renders literal markup", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 const text="  <script>literal</script>\n😀  ";
 render(<SnapshotText text={text} start={999} end={1000} />);
 assert.equal(screen.getByLabelText("冻结原文").textContent,text);
 assert.equal(document.querySelector("script"),null);assert.equal(document.querySelector("mark"),null);cleanup();
});
