import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordDirectory, PatientRecordPage, PatientRecordPageContent, PatientRecordUnit } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "getComputedStyle", "Event", "MouseEvent", "KeyboardEvent", "CustomEvent", "NodeFilter", "HTMLInputElement", "DOMParser"]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
Object.defineProperty(dom.window, "innerWidth", { value: 1366, configurable: true });

const page1: PatientRecordPage = {
  parse_run_id: "run", page_no: 1, status: "success", recognition_method: "text_layer",
  quality_grade: "需核对", failure_reason: null, attempts: 1, updated_at: "t1",
  quality_reasons: ["手写较多，内容可能有误"], quality_signals: [], geometry: null,
};
const failedPage2: PatientRecordPage = {
  ...page1, page_no: 2, status: "failed", quality_grade: "识别失败",
  failure_reason: "识别服务暂时无响应", quality_reasons: [],
};
let page2 = failedPage2;
const page3 = { ...page1, page_no: 3, quality_grade: "较可靠", quality_reasons: [] };
const page4 = { ...page1, page_no: 4, quality_grade: "低可信度", status: "low_confidence" };
const page5 = { ...page1, page_no: 5, quality_grade: "疑似空白", status: "suspected_blank" };
const paragraph: PatientRecordUnit = {
  unit_id: "1:blocks:0", page_no: 1, order_index: 0, unit_type: "paragraph",
  full_text: "血常规结果", table_ref: null, coordinates: null,
  quality: null, usage_restrictions: [], content: {},
};
const table: PatientRecordUnit = {
  ...paragraph, unit_id: "1:tables:0", order_index: 1, unit_type: "table",
  table_ref: { raw_structure: { html: '<table><tr><td onclick="evil()">血糖<script>evil()</script></td></tr></table>' } },
  content: { structure_issues: ["表格行列冲突"] },
  structure_defect: true, structure_note: "表格结构由图像识别得到，数值以原文文字为准。",
};
const watermark = { ...paragraph, unit_id: "1:blocks:watermark", full_text: "水印824", order_index: 2 };
const content1: PatientRecordPageContent = {
  version_id: "v", parse_run_id: "run", page: page1, units: [paragraph, table],
  other_text: [watermark], transcript: null,
};
let retried = 0;
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath, filename: apiPath, loaded: true,
  exports: {
    getPatientRecordDirectory: async () => ({ items: [{ document_id: "d1", document_type: "检验报告",
      start_page: 1, end_page: 1, start_unit_id: "1:blocks:0", end_unit_id: "1:tables:0",
      unit_ids: ["1:blocks:0", "1:tables:0"], boundary_status: "待核对", boundary_source: "model",
      type_status: "待核对" }],
      total: 1, document_structure: { status: "complete", label: "整理文书目录", completed_windows: 1, total_windows: 1 } }),
    searchPatientRecord: async (_id: string, query: string) => {
      if (query === "失败") throw new Error("查询暂不可用");
      return { version_id: "v", query, page: 1, page_size: 20,
      total: query === "血常规" ? 2 : 0, items: query === "血常规" ? [
        { unit_id: "1:blocks:0", page_no: 1, match_start: 0, match_end: 3,
          snippet: { before: "", match: "血常规", after: "结果" }, can_highlight: true, quality_grade: "需核对",
          recognition: "ocr", scan_origin: true,
          document: { document_id: "d1", document_type: "检验报告", start_page: 1, end_page: 1 } },
        { unit_id: "1:tables:0", page_no: 1, match_start: 0, match_end: 3,
          snippet: { before: "", match: "血常规", after: "表" }, can_highlight: false, quality_grade: "需核对",
          document: { document_id: "d1", document_type: "检验报告", start_page: 1, end_page: 1 } },
      ] : [], completeness: { failed_pages: 1, processing_pages: 0, directory_complete: true } };
    },
    listPatientRecordPages: async () => ({ items: [page1, page2, page3, page4, page5], total: 5 }),
    getPatientRecordPageContent: async (_id: string, page: number) =>
      page === 1 ? content1 : { ...content1, page: page2, units: [], other_text: [] },
    retryPatientRecordPages: async () => {
      retried++;
      page2 = { ...page2, status: "retry_pending", failure_reason: null };
      return { scheduled_pages: [2] };
    },
    getPatientRecordFactsSummary: async () => ({
      version_id: "v", parse_run_id: "run", voided: false, has_published: true,
      dimensions: { basic_info: { count: 1, needs_review: 0 }, diagnosis: { count: 0, needs_review: 0 },
        medication_order: { count: 0, needs_review: 0 }, lab_result: { count: 0, needs_review: 0 },
        exam_report: { count: 0, needs_review: 0 }, vital_sign: { count: 0, needs_review: 0 },
        procedure: { count: 0, needs_review: 0 } },
      facts: { status: "published", completed: 1, total: 1, failed: 0 }, failures: [],
    }),
    getPatientRecordProgress: async () => ({ document_structure: { status: "complete" } }),
    listPatientRecordFacts: async (version_id: string) => ({ version_id, items: [{
      fact_id: "f1", dimension: "basic_info", fields: { name: "血型", value: "A型", date: null },
      normalized: {}, quality: "confirmed", combination_unclear: false,
      sources: [{ source_id: "s1", version_id: "v", parse_run_id: "run", unit_id: "1:blocks:0",
        page_no: 1, row_no: null, excerpt: "A型", can_highlight: true },
      { source_id: "s2", version_id: "v", parse_run_id: "run", unit_id: "2:blocks:0",
        page_no: 2, row_no: null, excerpt: "A型", can_highlight: false }],
    }], total: 1, page: 1, page_size: 200 }),
  },
} as never;
const readerPath = require.resolve("./RecordReader");
require.cache[readerPath] = {
  id: readerPath, filename: readerPath, loaded: true,
  exports: { RecordReader: ({ page, selectedUnit }: { page: number; selectedUnit?: PatientRecordUnit | null }) => (
    <div aria-label="病历原件">原页 {page} · {selectedUnit?.unit_id ?? "未选中"}</div>
  ) },
} as never;

test("reading modes retain page and selected block; unsafe table markup stays inert; failed page retries", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordWorkspace } = await import("./RecordWorkspace");
  const props = { versionId: "v", pageCount: 5, filter: "all" as const,
    onFilter: () => {}, onPage: () => {}, canRetry: true };
  const view = render(<RecordWorkspace {...props} explicitPage page={1} />);
  assert.equal(screen.getByRole("button", { name: "展开目录" }).getAttribute("aria-expanded"), "false");
  await waitFor(() => assert.ok(screen.getAllByText("血常规结果")[0]));
  assert.equal(screen.queryByText("定位这段内容"), null);
  assert.equal(view.container.querySelector("li > .border"), null);
  assert.equal(screen.getByText("水印824").closest("details")?.open, false);
  assert.ok(screen.getByText("手写较多，内容可能有误"));
  assert.ok(screen.getByText("这张表的行列未能可靠对应，请以原图为准。"));
  assert.ok(screen.getByText("表格结构由图像识别得到，数值以原文文字为准。"));
  assert.equal(view.container.querySelector("script"), null);
  assert.equal(view.container.querySelector("[onclick]"), null);
  fireEvent.click(screen.getAllByText("血常规结果")[0]);
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:blocks:0/);
  assert.match(screen.getByLabelText("原件与转录对照").className, /xl:grid-cols-2/);
  assert.match(screen.getByLabelText("如实转录").className, /overflow-y-auto/);
  fireEvent.click(screen.getByRole("button", { name: "原件" }));
  assert.equal(screen.queryByText("血常规结果"), null);
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:blocks:0/);
  fireEvent.click(screen.getByRole("button", { name: "转录" }));
  assert.ok(screen.getAllByText("血常规结果")[0]);
  assert.equal(screen.queryByLabelText("病历原件"), null);
  fireEvent.click(screen.getByRole("button", { name: "展开目录" }));
  fireEvent.click(screen.getAllByText("血常规结果")[0]);
  assert.ok(screen.getByLabelText("病历原件"));
  assert.equal(screen.getByRole("button", { name: "展开目录" }).getAttribute("aria-expanded"), "false");
  view.rerender(<RecordWorkspace {...props} explicitPage page={1} originalRequest={1} />);
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:blocks:0/);
  fireEvent.click(screen.getByRole("button", { name: "对照" }));
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:blocks:0/);
  fireEvent.click(screen.getByRole("button", { name: "展开目录" }));
  fireEvent.click(screen.getByRole("tab", { name: "页面" }));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "需核对 1 页" })));
  assert.ok(screen.getByRole("button", { name: "低可信度 1 页" }));
  assert.ok(screen.getByRole("button", { name: "识别失败 1 页" }));
  assert.ok(screen.getByRole("button", { name: "疑似空白 1 页" }));
  assert.equal(screen.getByRole("button", { name: "第 3 页" }).textContent, "第 3 页");
  fireEvent.click(screen.getByRole("button", { name: "原件" }));
  fireEvent.click(screen.getByRole("button", { name: "对照" }));
  assert.equal(screen.getByRole("button", { name: "展开目录" }).getAttribute("aria-expanded"), "false");
  view.rerender(<RecordWorkspace {...props} explicitPage page={2} />);
  await waitFor(() => assert.ok(screen.getByText(/这一页识别失败/)));
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /原页 2/);
  fireEvent.click(screen.getByRole("button", { name: "重试识别" }));
  await waitFor(() => assert.equal(retried, 1));
  await waitFor(() => assert.ok(screen.getByText(/这一页还在处理/)));
  cleanup();
  Object.defineProperty(dom.window, "innerWidth", { value: 1440, configurable: true });
  render(<RecordWorkspace {...props} explicitPage page={1} />);
  assert.equal(screen.getByRole("button", { name: "展开目录" }).getAttribute("aria-expanded"), "false");
  assert.match(screen.getByLabelText("原件与转录对照").className, /xl:grid-cols-2/);
  cleanup();
});

test("quality summary filters the page list without labelling reliable pages", async () => {
  page2 = failedPage2;
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordWorkspace } = await import("./RecordWorkspace");
  let chosen = "all";
  const props = { versionId: "v", page: 1, pageCount: 5, canRetry: false,
    onPage: () => {}, onFilter: (value: string) => { chosen = value; } };
  const view = render(<RecordWorkspace {...props} explicitPage filter="all" />);
  fireEvent.click(screen.getByRole("button", { name: "展开目录" }));
  fireEvent.click(screen.getByRole("tab", { name: "页面" }));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "需核对 1 页" })));
  fireEvent.click(screen.getByRole("button", { name: "需核对 1 页" }));
  assert.equal(chosen, "needs_review");
  view.rerender(<RecordWorkspace {...props} explicitPage filter="needs_review" />);
  await waitFor(() => assert.equal(screen.getByRole("button", { name: "第 1 页 · 需核对" }).getAttribute("aria-current"), "page"));
  assert.equal(screen.queryByRole("button", { name: "第 3 页" }), null);
  cleanup();
});

test("PDF facts open the same-version source in comparison and restore the origin focus", async () => {
  const { cleanup, fireEvent, render, screen, waitFor, within } = await import("@testing-library/react");
  const { RecordWorkspace } = await import("./RecordWorkspace");
  render(<RecordWorkspace versionId="v" page={1} pageCount={5} filter="all" hasPublished
    onFilter={() => {}} onPage={() => assert.fail("preview should not navigate the parent")}
    onLocateUnit={() => assert.fail("preview should not change the parent selection")} canRetry={false} />);
  assert.equal(screen.queryByLabelText("病历原件"), null);
  fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
  await screen.findByText("A型");
  const first = screen.getByRole("button", { name: "来源文书 · 第 1 页" });
  first.focus();
  fireEvent.click(first);
  const dialog = await screen.findByRole("dialog");
  assert.equal(within(dialog).getByRole("button", { name: "对照" }).getAttribute("aria-pressed"), "true");
  await waitFor(() => assert.match(within(dialog).getByLabelText("病历原件").textContent || "", /1:blocks:0/));
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => assert.ok(document.activeElement === first, "关闭原文后还原触发按钮焦点"));
  fireEvent.click(screen.getByText("其他出处"));
  fireEvent.click(screen.getByRole("button", { name: /第 2 页 · 只能定位到页/ }));
  const fallback = await screen.findByRole("dialog");
  assert.match(within(fallback).getByLabelText("病历原件").textContent || "", /原页 2 · 未选中/);
  cleanup();
});

test("directory starts at its first block; search stays open across hits and separates empty from failure", async () => {
  const { cleanup, fireEvent, render, screen, waitFor, within } = await import("@testing-library/react");
  const { RecordWorkspace } = await import("./RecordWorkspace");
  const props = { versionId: "v", page: 1, pageCount: 5, filter: "all" as const,
    onFilter: () => {}, onPage: () => {}, canRetry: false };
  render(<RecordWorkspace {...props} explicitPage />);
  fireEvent.click(screen.getByRole("button", { name: "展开目录" }));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: /检验报告.*边界待核对/ })));
  assert.ok(screen.getByText("类型待核对"));
  fireEvent.click(screen.getByRole("button", { name: /检验报告.*边界待核对/ }));
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:blocks:0/);
  // Directory stays open after a jump so the next document is one click away.
  assert.equal(screen.getByRole("button", { name: "收起目录" }).getAttribute("aria-expanded"), "true");

  fireEvent.change(screen.getByLabelText("在本版原文中搜索"), { target: { value: "血常规" } });
  fireEvent.click(within(screen.getByRole("search")).getByRole("button", { name: "查找" }));
  await waitFor(() => assert.ok(screen.getByText("找到 2 处")));
  const panel = screen.getByLabelText("搜索结果");
  assert.ok(within(panel).getByText(/另有 1 页尚未识别/));
  const hits = within(panel).getAllByRole("button", { name: /血常规/ });
  assert.match(hits[0].textContent ?? "", /扫描识别，关键内容请看原件/);
  assert.doesNotMatch(hits[1].textContent ?? "", /扫描识别/);
  fireEvent.click(hits[0]);
  assert.equal(panel.getAttribute("aria-hidden"), "false");
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:blocks:0/);
  fireEvent.click(hits[1]);
  assert.equal(panel.getAttribute("aria-hidden"), "false");
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:tables:0/);
  panel.scrollTop = 37;
  fireEvent.click(screen.getByRole("button", { name: "关闭搜索结果" }));
  assert.match(screen.getByLabelText("病历原件").textContent ?? "", /1:tables:0/);
  fireEvent.click(screen.getByRole("button", { name: "查看搜索结果" }));
  assert.equal(panel.scrollTop, 37);
  Object.defineProperty(dom.window, "innerWidth", { value: 390, configurable: true });
  fireEvent.resize(window);
  assert.equal(panel.getAttribute("role"), "dialog");
  assert.ok(within(panel).getByLabelText("更换搜索词"));
  fireEvent.change(within(panel).getByLabelText("更换搜索词"), { target: { value: "不存在" } });
  fireEvent.click(within(panel).getByRole("button", { name: "查找" }));
  await waitFor(() => assert.ok(screen.getByText("没有找到匹配文字")));
  assert.ok(screen.getByText(/未识别页面中的内容可能无法搜到/));
  fireEvent.change(within(panel).getByLabelText("更换搜索词"), { target: { value: "失败" } });
  fireEvent.click(within(panel).getByRole("button", { name: "查找" }));
  await waitFor(() => assert.ok(screen.getByRole("alert", { name: "" })));
  assert.ok(screen.getByText(/搜索失败/));
  assert.equal(screen.queryByText("没有找到匹配文字"), null);
  cleanup();
  Object.defineProperty(dom.window, "innerWidth", { value: 1366, configurable: true });
});


test("page list uses coverage grade and the reading view shows its hint", async () => {
  const { cleanup, render, screen, fireEvent } = await import("@testing-library/react");
  const { RecordWorkspace } = await import("./RecordWorkspace");
  const previous = { ...page1 };
  page1.quality_reasons = ["本页可能有内容未识别，请查看原页"];
  page1.quality_signals = [{ code: "uncovered_content", triggered: true }];
  try {
    render(<RecordWorkspace versionId="v" explicitPage page={1} pageCount={5} filter="all" onFilter={() => {}} onPage={() => {}} canRetry={false} />);
    await screen.findByText("本页可能有内容未识别，请查看原页");
    fireEvent.click(screen.getByRole("button", { name: "展开目录" }));
    fireEvent.click(screen.getByRole("tab", { name: "页面" }));
    assert.ok(screen.getByRole("button", { name: /第 1 页.*需核对/ }));
  } finally { Object.assign(page1, previous); cleanup(); }
});

test("comparison and transcription both show the scan origin of a selected text block", async () => {
  const { cleanup, fireEvent, render, screen } = await import("@testing-library/react");
  const { RecordWorkspace } = await import("./RecordWorkspace");
  const prior = content1.units[0].scan_origin;
  content1.units[0].scan_origin = true;
  try {
    render(<RecordWorkspace versionId="v" explicitPage page={1} pageCount={5} filter="all"
      onFilter={() => {}} onPage={() => {}} canRetry={false} />);
    await screen.findAllByText("血常规结果");
    assert.match(screen.getByLabelText("原件与转录对照").textContent ?? "", /扫描识别，关键内容请看原件/);
    fireEvent.click(screen.getByRole("button", { name: "转录" }));
    assert.match(screen.getByLabelText("如实转录").textContent ?? "", /扫描识别，关键内容请看原件/);
  } finally {
    cleanup();
    content1.units[0].scan_origin = prior;
  }
});


test("snapshot workspace never mounts PDF page hooks or reader", async () => {
 const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
 const { RecordWorkspace } = await import("./RecordWorkspace");
 render(<RecordWorkspace sourceKind="mda_medcase" versionId="snapshot" page={1} pageCount={0}
  filter="all" onFilter={()=>{}} onPage={()=>{}} canRetry={false} />);
 await waitFor(()=>assert.ok(screen.getByLabelText("院内病案阅读区")));
 assert.equal(screen.queryByLabelText("页面列表"),null);
 assert.equal(screen.queryByRole("group",{name:"阅读方式"}),null);
 cleanup();
});

test("rebuilding directory keeps previous documents usable and switches after publication", async () => {
  const { render, screen, fireEvent, cleanup } = await import("@testing-library/react");
  const { RecordDirectory } = await import("./RecordDirectory");
  const directory: PatientRecordDirectory = { version_id: "v", parse_run_id: "run", total: 1,
    document_structure: { status: "complete", rebuilding: true, label: "整理文书目录", completed_windows: 0, total_windows: 1 },
    items: [{ document_id: "old:0", document_type: "检验报告", start_page: 1, end_page: 1,
      start_unit_id: "1:blocks:0", end_unit_id: "1:blocks:0", unit_ids: ["1:blocks:0"],
      boundary_status: "确定", boundary_source: "document_start" }] };
  const selected: string[] = [];
  const onLocate = (doc: PatientRecordDirectory["items"][number]) => selected.push(doc.document_id);
  try {
    const view = render(<RecordDirectory directory={directory} loading={false} error="" onLocate={onLocate} />);
    assert.ok(screen.getByText("正在按新规则重新整理，暂显示上一版"));
    fireEvent.click(screen.getByRole("button", { name: /检验报告/ }));
    const next = { ...directory, document_structure: { ...directory.document_structure, rebuilding: false },
      items: [{ ...directory.items[0], document_id: "new:0" }] };
    view.rerender(<RecordDirectory directory={next} loading={false} error="" onLocate={onLocate} />);
    assert.equal(screen.queryByText("正在按新规则重新整理，暂显示上一版"), null);
    fireEvent.click(screen.getByRole("button", { name: /检验报告/ }));
    assert.deepEqual(selected, ["old:0", "new:0"]);
  } finally { cleanup(); }
});
