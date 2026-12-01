import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent", "KeyboardEvent", "CustomEvent", "NodeFilter", "HTMLInputElement", "getComputedStyle"])
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
let calls: string[] = [];
let empty = false;
const node = { source_kind: "mda_medcase", document_id: "sid:0", document_type: "日常病程记录", source_code: "COURSE_RECORD",
  group_kind: "detail", date_raw: "2026-01-01", order_index: 0, detail_ids: ["detail:1", "empty:2"], unit_ids: ["unit:1"], detail_labels:{"detail:1":{title:"甲药",date:"2026-01-01"},"empty:2":{title:"空明细",date:null}},
  start_unit_id: "unit:1", end_unit_id: "unit:1", start_page: null, end_page: null, boundary_status: "确定", boundary_source: "source_rows" };
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  listPatientRecordFacts: async (v: string) => ({ version_id: v, total: 1, items: [{
    fact_id: "f1", dimension: "medication_order", fields: { name: "示例药", dose: "1", unit: "mg" },
    normalized: {}, quality: "confirmed", combination_unclear: false, sources: [{
      version_id: v, parse_run_id: "r", unit_id: "unit:1", page_no: null, document_type: "医嘱单",
      locator: { version_id: v, parse_run_id: "r", detail_id: "detail:1", detail_start: 2, detail_end: 4, segment_index: 0 },
      ...(v === "fact-details" ? {
        document_type:"医嘱单（临时）",date_raw:"2026-02-23",
        field_sources:{ dose:{locator:{version_id:v, parse_run_id:"r", detail_id:"detail:1",
          record_document_id:"doc:1", segment_index:0, detail_start:2, detail_end:4}} },
      } : {}),
    }],
  }] }),
  getPatientRecordDirectory: async (v: string, parse?: string) => {
    calls.push(`directory:${v}${parse ? "@" + parse : ""}`);
    return { version_id: v, parse_run_id: parse || "r", items: empty ? [] : [node],
      total: empty ? 0 : 1, document_structure: { status: "complete" } };
  },
  getPatientRecordDocument: async (v: string, id: string) => { calls.push(`document:${v}:${id}`); return { document: node }; },
  getPatientRecordSnapshotDetail: async (v: string, id: string, parse?: string) => { calls.push(`detail:${v}:${id}${parse ? "@" + parse : ""}`); return { version_id: v, parse_run_id: parse || "r", detail_id: id,
    data_content: "前😀目标\n后", raw: { data_content: "前😀目标\n后", data_json: "{\"x\":1}" }, status: id === "empty:2" ? "empty" : "transcribed" }; },
  getPatientRecordUnitContent: async (v: string, u: string) => { calls.push(`unit:${v}:${u}`); return { units: [{ source: { locator: { detail_id: "detail:1" } } }] }; },
  downloadPatientRecordOriginal: async (v: string) => { calls.push(`download:${v}`); },
  getPatientRecordIdentitySource: async () => ({ json_pointer: "/info/example", value: "合成原始字段" }),
  searchPatientRecord: async () => { throw new Error("search not requested"); },
  listPatientRecordPages: async () => { throw new Error("PDF pages forbidden"); },
  getPatientRecordPageContent: async () => { throw new Error("PDF content forbidden"); },
  getPatientRecordPageImage: () => { throw new Error("PNG forbidden"); },
} } as never;

let role = "member";
const authPath = require.resolve("@/lib/auth-context");
require.cache[authPath] = { id: authPath, filename: authPath, loaded: true,
  exports: { useOptionalAuth: () => ({ user: { role }, loading: false }) } } as never;

test("member identity verification shows the source field without a JSON download", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotIdentityOriginal } = await import("./SnapshotIdentityOriginal");
 render(<SnapshotIdentityOriginal versionId="v" canReadRaw={false}
   candidate={{candidate_id:"candidate"} as import("@/lib/patient-records").IdentityCandidate} />);
 await screen.findByText("合成原始字段");
 assert.equal(screen.queryByRole("button", { name:"下载 JSON 原件" }), null);
 cleanup();
});

for (const name of ["RecordReader", "RecordTranscript", "RecordTableViewer"]) {
 const path = require.resolve(`./${name}`);
 require.cache[path] = { id: path, filename: path, loaded: true, exports: { [name]: () => { throw new Error("PDF component forbidden"); } } } as never;
}

test("snapshot workspace reads exact version text/raw JSON, highlights code points and has zero PDF calls", async () => {
 const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
 const { RecordWorkspace } = await import("./RecordWorkspace");
 calls = []; role = "admin";
 const props = { canReadRaw: true, versionId: "old:v", sourceKind: "mda_medcase" as const, page: 1, pageCount: 1, filter: "all" as const,
  onFilter() {}, onPage() {}, canRetry: false, detailId: "detail:1", highlightStart: 2, highlightEnd: 4 };
 const view = render(<RecordWorkspace {...props} />);
 await waitFor(() => assert.equal(screen.getByLabelText("冻结原文").textContent, "前😀目标\n后"));
 assert.equal(document.querySelector("mark")?.textContent, "目标");
 view.rerender(<RecordWorkspace {...props} highlightEnd={99} />);
 await waitFor(() => assert.equal(screen.getByLabelText("冻结原文").querySelector("mark"),null));
 view.rerender(<RecordWorkspace {...props} />);
 await waitFor(() => assert.equal(screen.getByLabelText("冻结原文").querySelector("mark")?.textContent,"目标"));
 assert.doesNotMatch(document.body.textContent ?? "", /尚未开放/);
 assert.ok(screen.getByRole("button",{name:/明细 1 · 甲药 · 2026-01-01/}));
 assert.equal(screen.queryByText(/第 1 页/), null);
 assert.equal(document.querySelectorAll("img").length, 0);
 assert.equal(screen.queryByLabelText("原始 JSON"), null);
 fireEvent.click(screen.getByText("明细技术详情"));
 assert.match((await screen.findByLabelText("原始 JSON")).textContent ?? "", /data_json/);
 assert.equal(document.querySelector("mark")?.textContent, "目标");
 fireEvent.click(screen.getByText("原件技术详情"));
 fireEvent.click(await screen.findByRole("button", { name: "下载 JSON 原件" }));
 await waitFor(() => assert.ok(calls.includes("download:old:v")));
 fireEvent.click(screen.getByRole("button", { name: /明细 2 · 空明细/ }));
 await waitFor(() => assert.ok(screen.getByText("这条明细原文为空。")));
 assert.equal(calls.filter(c => c === "directory:old:v").length, 1);
 view.rerender(<RecordWorkspace {...props} versionId="new:v" detailId={null} initialUnitId="unit:1" />);
 await waitFor(() => assert.ok(calls.includes("unit:new:v:unit:1")));
 await waitFor(() => assert.ok(calls.includes("detail:new:v:detail:1")));
 assert.equal(screen.queryByText(/只能定位到页/), null);
 cleanup();
});

test("empty snapshot is explicit; stale detail URL does not jump to first detail", async () => {
 const { render, fireEvent, screen, waitFor, cleanup } = await import("@testing-library/react");
 const { RecordSnapshotReader } = await import("./RecordSnapshotReader");
 empty = true; role = "member";
 render(<RecordSnapshotReader versionId="empty" />);
 fireEvent.click(screen.getByText("文书原文"));
 assert.equal(screen.queryByRole("button", { name: "下载 JSON 原件" }), null);
 await waitFor(() => assert.ok(screen.getByText("HIS 中这次就诊没有病历内容")));
 cleanup(); empty = false; calls = [];
 render(<RecordSnapshotReader versionId="old:v" detailId="other-version-detail" />);
 await waitFor(() => assert.ok(screen.getAllByRole("alert").length>0));
 assert.equal(calls.filter(c => c.startsWith("detail:")).length, 0);
 cleanup();
});

test("bound original link reads both directory and detail from the named parse", async () => {
 const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
 const { RecordSnapshotReader } = await import("./RecordSnapshotReader");
 role = "member"; calls = [];
 render(<RecordSnapshotReader versionId="v" parseRunId="frozen-parse" detailId="detail:1" />);
 await waitFor(() => assert.equal(screen.getByLabelText("冻结原文").textContent, "前😀目标\n后"));
 assert.deepEqual(calls, ["directory:v@frozen-parse", "detail:v:detail:1@frozen-parse"]);
 cleanup();
});


test("opened with a located detail, the page scrolls to the cited text once", async () => {
 const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
 const { RecordSnapshotReader } = await import("./RecordSnapshotReader");
 role = "member"; calls = [];
 const scrolled: string[] = [];
 const proto = dom.window.HTMLElement.prototype as unknown as { scrollIntoView?: unknown };
 const previous = proto.scrollIntoView;
 proto.scrollIntoView = function (this: HTMLElement) { scrolled.push(this.tagName); };
 try {
  const view = render(<RecordSnapshotReader versionId="v" detailId="detail:1" highlightStart={1} highlightEnd={3} />);
  await waitFor(() => assert.ok(screen.getByLabelText("冻结原文")));
  await waitFor(() => assert.deepEqual(scrolled, ["MARK"]));
  view.rerender(<RecordSnapshotReader versionId="v" detailId="detail:1" highlightStart={1} highlightEnd={3} />);
  assert.deepEqual(scrolled, ["MARK"], "no further scroll for the same location");
 } finally {
  proto.scrollIntoView = previous;
  cleanup();
 }
});

test("legacy JSON-shaped text shows known fields and verifies a Unicode source highlight", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 const text = '{"department":"前😀科室","debug":"不向读者展示"}';
 const start = Array.from(text.slice(0, text.indexOf("科室"))).length;
 render(<SnapshotText text={text} start={start} end={start + 2} />);
 const body = screen.getByLabelText("冻结原文");
 assert.equal(body.querySelector("mark")?.textContent, "科室");
 assert.doesNotMatch(body.textContent ?? "", /[{}]|debug|不向读者展示/);
 cleanup();
});

test("clinical text that starts like JSON retains its exact source highlight", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 try {
   const view = render(<SnapshotText text="" />);
   for (const text of ["[1] 会诊😀记录", "[2025-12-15] 查房😀记录", "{备注} 留观😀记录"]) {
     const start = Array.from(text.slice(0, text.indexOf("记录"))).length;
     view.rerender(<SnapshotText text={text} start={start} end={start + 2} />);
     const body = screen.getByLabelText("冻结原文");
     assert.equal(body.textContent, text);
     assert.equal(body.querySelector("mark")?.textContent, "记录");
   }
   for (const text of ['["内部值"]', '{}']) {
     view.rerender(<SnapshotText text={text} />);
     assert.ok(screen.getByText("这段原文暂无法直接阅读。"));
     assert.doesNotMatch(view.container.textContent ?? "", /内部值|[{}]/);
   }
 } finally { cleanup(); }
});

test("HIS medication facts load first and open a pinpointed source without reading the directory", async () => {
 const { render, screen, fireEvent, waitFor, cleanup, within } = await import("@testing-library/react");
 const { RecordSnapshotReader } = await import("./RecordSnapshotReader");
 calls = []; role = "member";
 render(<RecordSnapshotReader versionId="v" hasPublished />);
 await screen.findByText("示例药");
 assert.deepEqual(calls, []);
 const origin = screen.getByRole("button", { name: /医嘱单 · 第 1 段/ });
 origin.focus();
 fireEvent.click(origin);
 const dialog = await screen.findByRole("dialog");
 await within(dialog).findByLabelText("冻结原文");
 assert.deepEqual(calls, ["detail:v:detail:1@r"]);
 assert.equal(dialog.querySelector("mark")?.textContent, "目标");
 assert.equal(within(dialog).queryByText("明细技术详情"), null);
 fireEvent.keyDown(dialog, { key: "Escape" });
 await waitFor(() => assert.ok(document.activeElement === origin, "关闭原文后还原触发按钮焦点"));
 cleanup();
});

test("a grouped field opens its original document title, date and exact excerpt", async () => {
 const { render, screen, fireEvent, cleanup, within } = await import("@testing-library/react");
 const { RecordSnapshotReader } = await import("./RecordSnapshotReader");
 calls = []; role = "member";
 render(<RecordSnapshotReader versionId="fact-details" hasPublished />);
 try {
   await screen.findByText("示例药");
   const details = screen.getByText("明细与核对").closest("details")!;
   details.open = true;
   const document = within(details).getByText("医嘱单（临时） · 2026-02-23");
   document.closest("details")!.open = true;
   fireEvent.click(within(details).getByRole("button",{name:"剂量"}));
   const dialog = within(await screen.findByRole("dialog"));
   assert.ok(dialog.getByRole("heading",{name:"医嘱单（临时）"}));
   assert.ok(dialog.getByText("2026-02-23"));
   assert.equal((await dialog.findByLabelText("冻结原文")).querySelector("mark")?.textContent,"目标");
   assert.deepEqual(calls,["detail:fact-details:detail:1@r"]);
 } finally { cleanup(); }
});

test("HIS headings, fields with spaces and continuations render with cross-line highlights", async () => {
 const { render, screen, cleanup, within } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 const text = "# 医嘱内容\n- 给药 途径: 😀静滴\n  继续观察\n# 补充说明\n- 备注: 已记录\n> 5\n<script>原字</script>";
 try {
   const view = render(<SnapshotText text={text} start={0} end={Array.from(text).length} />);
   const check = () => {
     const body = screen.getByLabelText("冻结原文");
     assert.deepEqual(within(body).getAllByRole("heading").map(heading=>heading.textContent),["医嘱内容","补充说明"]);
     const fields = within(body).getAllByRole("listitem");
     assert.match(fields[0].textContent || "",/给药 途径: 😀静滴\n  继续观察/);
     assert.ok([...body.querySelectorAll("mark")].some(mark=>mark.textContent==="  继续观察"));
     assert.doesNotMatch(body.textContent || "", /# |- 给药|- 备注/);
     assert.match(body.textContent || "", /> 5/);
     assert.equal(body.querySelector("script"),null);
   };
   check();
   const wrapped = JSON.stringify(text);
   view.rerender(<SnapshotText text={wrapped} start={1} end={Array.from(wrapped).length-1} />);
   check();
   view.rerender(<SnapshotText text={"# 单标题\n普通行与负值 -5"} />);
   assert.ok(screen.getByRole("heading",{name:"单标题"}));
   assert.match(view.container.textContent || "", /普通行与负值 -5/);
 } finally { cleanup(); }
});

test("a HIS highlight includes the newline and the matching characters on both sides", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 const text = "# 医嘱内容\n- 字段 名：甲😀\n  乙丙\n- 备注：尾";
 const start = Array.from(text.slice(0,text.indexOf("😀"))).length;
 try {
   const page = render(<SnapshotText text={text} start={start} end={start + 5} />);
   const body = screen.getByLabelText("冻结原文");
   assert.deepEqual([...body.querySelectorAll("mark")].map(mark=>mark.textContent),["😀\n","  乙"]);
   page.rerender(<SnapshotText text={text} start={start} end={Array.from(text).length} />);
   assert.deepEqual([...body.querySelectorAll("mark")].map(mark=>mark.textContent),["😀\n","  乙丙","\n","备注：尾"]);
 } finally { cleanup(); }
});

test("snapshot rejects invalid ranges before unwrapping or splitting the original", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 const raw = "甲😀\n乙";
 try {
   const page = render(<SnapshotText text="" />);
   for (const text of [raw, JSON.stringify(raw)]) {
     for (const [start,end] of [[1,99],[-1,3],[1.5,4],[2,2],[3,1]]) {
       page.rerender(<SnapshotText text={text} start={start} end={end} />);
       const body = screen.getByLabelText("冻结原文");
       assert.equal(body.textContent,raw);
       assert.equal(body.querySelector("mark"),null);
     }
   }
 } finally { cleanup(); }
});

test("signed values with reference ranges keep the original sign", async () => {
 const { render, screen, cleanup } = await import("@testing-library/react");
 const { SnapshotText } = await import("./RecordSnapshotReader");
 const text = "- 2 mmol/L（参考：0～1）\n+ .2 mmol/L（参考：0～1）";
 try {
   render(<SnapshotText text={text} start={0} end={3} />);
   const body = screen.getByLabelText("冻结原文");
   assert.equal(body.textContent,text);
   assert.equal(body.querySelector("mark")?.textContent,"- 2");
   assert.equal(body.querySelector("li"),null);
 } finally { cleanup(); }
});
