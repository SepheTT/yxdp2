/** The author-shaped result as people see and correct it; the edit endpoint is faked, nothing else. */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment, MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event, CustomEvent: dom.window.CustomEvent, localStorage: dom.window.localStorage,
  requestAnimationFrame: (cb: FrameRequestCallback) => dom.window.setTimeout(() => cb(0), 0),
  cancelAnimationFrame: (id: number) => dom.window.clearTimeout(id), getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  IS_REACT_ACT_ENVIRONMENT: true, React })) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
const edits: any[] = [];
let exportView: any;
let trialView: any;
let exportReviews: any;
const reads: string[] = [];
const excerptReads: string[] = [];
const realApi = require("@/lib/api");
const resolved = require.resolve("@/lib/api");
require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports: { ...realApi,
  getResultView: async (runId: string) => {
    reads.push(runId);
    if (!exportView) throw new Error("access denied");
    return exportView;
  },
  getItemReviews: async () => exportReviews,
  getSavedVersionPreview: async () => ({run_id: "run-g2", skill_id: "skill-g2", skill_version_id: "v1",
    status: "success", run_purpose: "studio_eval", output: "已整理", result_view: trialView}),
  listSkillVersions: async () => [{skill_version_id: "v1"}],
  getSkillDetail: async () => ({skill_id: "skill-g2", skill_name: "合成技能/甲"}),
  getPatientRecordUnitExcerpt: async (version: string, unit: string, parse: string, start: number, end: number, hash: string) => {
    excerptReads.push([version, unit, parse, start, end, hash].join("|"));
    if (unit === "missing") throw new Error("gone");
    return { text: "合成定位原文" };
  },
  editResultView: async (runId: string, body: any) => { edits.push({ runId, body }); return { ...view(), state: "done", state_label: "",
    revision: 1, conclusion: { ...view().conclusion, value: body.value, display: body.value } }; },
} } as never;
const downloads: { blob: Blob; name: string }[] = [];
const exportPath = require.resolve("@/lib/artifact-export");
require.cache[exportPath] = { id: exportPath, filename: exportPath, loaded: true, exports: { ...require("@/lib/artifact-export"),
  downloadBlob: (blob: Blob, name: string) => downloads.push({ blob, name }) } } as never;
const { render, cleanup, fireEvent, screen, within, act } = require("@testing-library/react");
let role = "member";
const authPath = require.resolve("@/lib/auth-context");
require.cache[authPath] = { id: authPath, filename: authPath, loaded: true, exports: {
  ...require("@/lib/auth-context"), useOptionalAuth: () => ({user: {role}, loading: false}),
  useAuth: () => ({user: {role, user_id: "test"}, loading: false}),
} } as never;
const { AuthorResult } = require("@/components/result-view/AuthorResult");

function view(): any {
  return { schema: "result_view/v1", source: "author", kind: "row", show: "problems_only", state: "manual_required",
    state_label: "待人工判断", reasons: ["部分内容未能找到对应的已核实原文，请人工核对。"], notes: [],
    conclusion: { label: "结论", options: ["合理", "不合理"], value: "不合理", display: "待人工判断" },
    fields: [], sections: [], refs: {}, revision: 0, stale_edits: [], editable: true,
    attention: [{text: '部分内容未能找到对应的已核实原文，请人工核对。', sources: ['reasons'], group: 'manual'}] };
}
afterEach(() => { cleanup(); edits.length = 0; downloads.length = 0; reads.length = 0; exportView = undefined; exportReviews = undefined; role = "member"; });

test("all-manual result shows an explicit undecided conclusion and its reason on screen and Word", () => {
  const result = { ...view(), kind: "sections", reasons: ["请逐条核对列出的问题。"],
    conclusion: { label: "综合评价", options: ["合理", "部分合理", "不合理"], value: "待人工判断", display: "待人工判断" },
    attention: [{ text: "请逐条核对列出的问题。", sources: ["reasons"], group: "manual" }] };
  render(<AuthorResult runId="trial" view={result} />);
  assert.ok(screen.getByText("综合评价"));
  assert.ok(screen.getByText("需人工"));
  assert.ok(screen.getByText(result.reasons[0]));
  const { sectionsWordHtml } = require("@/components/result-view/AuthorResult");
  const html = sectionsWordHtml(result);
  assert.ok(html.includes("综合评价：</b>需人工"));
  assert.ok(html.includes(result.reasons[0]));
});

function written(): any {
  return { ...view(), kind: "sections", state: "done", state_label: "", reasons: [],
    conclusion: { label: "申诉结论", options: ["成立", "不成立"], value: "成立", display: "成立" },
    sections: [{ key: "s1", title: "申诉理由", cited: true, text: "已行胃镜<检查>", sources: ["S1"], unverified: false }],
    refs: { S1: { source_kind: "receipt", source_ref: "r_1", document_name: "诊疗规范.pdf", page_no: 7, quote: "胃镜检查适用于……" } } };
}

test("a text source names its document and page and shows the excerpt it was checked against", () => {
  render(<AuthorResult runId="run-1" view={written()} />);
  fireEvent.click(screen.getByRole("button", { name: "诊疗规范.pdf 第7页" }));
  assert.ok(within(screen.getByRole("complementary", { name: "出处" })).getByText("胃镜检查适用于……"));
});

test("a skill result points to its own cited PDF and warns before opening the original", async () => {
  const result = written();
  result.refs.S1.document_id = "synthetic-doc";
  const requests: string[] = [];
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async input => {
    const url = String(input);
    requests.push(url);
    if (url.endsWith("/citation-location")) return Response.json({suggest_review:true,citation_location:null});
    if (url.endsWith("/meta")) return Response.json({data:{preview_supported:"download",original_name:"诊疗规范.pdf"}});
    throw Error("unexpected request");
  };
  try {
    render(<AuthorResult runId="run-1" view={result} />);
    assert.ok(screen.getByText("建议核对原文"));
    await act(async () => {});
    assert.equal(requests.length,1);
    assert.match(requests[0],/skill-runs\/run-1\/knowledge-sources\/r_1\/citation-location$/);
    fireEvent.click(screen.getByRole("button", {name:"诊疗规范.pdf 第7页"}));
    await screen.findByText("该资料不支持 PDF 原页预览。");
    assert.ok(requests.some(url=>url.endsWith("/r_1/meta")));
    assert.ok(!requests.some(url=>url.endsWith("/download")));
  } finally { globalThis.fetch = previousFetch; }
});

test("a chapter with many sources keeps its title, every source and the last source preview", () => {
  const result = written();
  const ids = Array.from({length: 60}, (_, index) => `R${index + 1}`);
  result.sections[0] = {...result.sections[0], title: '材料整理经过', sources: ids};
  result.refs = Object.fromEntries(ids.map((id, index) => [id, {source_kind:'record', quote:`第${index + 1}条合成原文`} ]));
  render(<AuthorResult runId="run-1" view={result} />);
  assert.ok(screen.getByRole('heading', {name:'材料整理经过'}));
  const sources = screen.getAllByRole('button', {name:'病历原文'});
  assert.equal(sources.length, 60);
  fireEvent.click(sources[59]);
  assert.ok(within(screen.getByRole('complementary', {name:'出处'})).getByText('第60条合成原文'));
});

test("writing deduplicates each paragraph and keeps its originals in the panel and Word appendix", async () => {
  const result = written();
  const ids = Array.from({length: 48}, (_, index) => `R${1000 + index}`);
  result.writing_metrics = {section_count: 1};
  result.sections[0] = {...result.sections[0], sources: ids,
    text: `第一句含编号R1000。【出处：${ids.join("、")}】第二句。【出处：${ids[0]}】\n\n另起一段。【出处：${ids[0]}】（待核：未找到原文中的数量）`};
  result.refs = Object.fromEntries(ids.map((id, index) => [id, {
    source_kind: "record", quote: `合成摘录 ${index + 1}`,
  }]));
  render(<AuthorResult runId="r" view={result} />);
  const heading = screen.getByRole("heading", {name: "申诉理由"});
  assert.equal(heading.parentElement!.querySelectorAll("button[aria-pressed]").length, 0);
  const section: HTMLElement = heading.closest("section")!;
  assert.deepEqual(Array.from(section.querySelectorAll("button[aria-pressed]")).map(n => n.textContent), ["病历原文 48 处", "病历原文"]);
  fireEvent.click(within(section).getByRole("button", {name: "查看本句 48 处原文"}));
  const panel = within(screen.getByRole("complementary", {name: "出处"}));
  assert.equal(panel.getAllByRole("listitem").length, 48);
  assert.ok(panel.getByText("合成摘录 48"));
  fireEvent.click(panel.getAllByRole("button", {name: "查看完整原文"})[47]);
  assert.equal(panel.getByRole("button", {name: "收起完整原文"}).getAttribute("aria-expanded"), "true");
  assert.ok(within(section).getByText(/未找到原文中的数量/));
  exportView = {...result, item_review_report_hash: null};
  await act(async () => { fireEvent.click(screen.getByRole("button", {name: "导出 Word"})); });
  const word = new JSDOM(await downloads[0].blob.text()).window.document;
  const link = word.querySelector<HTMLAnchorElement>("p a")!;
  assert.equal(link.textContent, "（病历原文 48 处）");
  const destination = word.querySelector(link.hash)!;
  assert.equal(destination.nextElementSibling!.querySelectorAll("li").length, 48);
  assert.match(destination.nextElementSibling!.lastElementChild!.textContent!, /合成摘录 48/);
  assert.ok(!word.querySelector("p")?.textContent?.includes("合成摘录"));
  assert.match(word.body.textContent!, /未找到原文中的数量/);
});

test("a written result exports as a Word document of what is shown", async () => {
  exportView = { ...written(), item_review_report_hash: null };
  render(<AuthorResult runId="run-1" view={written()} />);
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "导出 Word" })); });
  assert.deepEqual(downloads.map(d => d.blob.type), ["application/msword"]);
  assert.match(downloads[0].name, /^结果-\d{8}\.doc$/);
  const html = await downloads[0].blob.text();
  assert.match(html, /<b>申诉结论：<\/b>成立/);
  assert.match(html, /<h2>申诉理由<\/h2>\s*<p>已行胃镜&lt;检查&gt;<\/p>/);
  assert.match(html, /出处：诊疗规范.pdf 第7页：胃镜检查适用于……/);
  // A record fact exports as what it is, with the record's own words it links to.
  cleanup(); downloads.length = 0;
  const record = written();
  record.sections[0].sources = ["F1"];
  record.refs = { F1: { source_kind: "record_fact", quote: "入院后行胃镜检查", refs: ["R1"] },
    R1: { source_kind: "record", quote: "2026-10-01 胃镜：慢性非萎缩性胃炎" } };
  exportView = { ...record, item_review_report_hash: null };
  render(<AuthorResult runId="run-1" view={record} />);
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "导出 Word" })); });
  const recordHtml = await downloads[0].blob.text();
  assert.match(recordHtml, /出处：病历事实：入院后行胃镜检查（病历原文：2026-10-01 胃镜：慢性非萎缩性胃炎）/);
  cleanup();
  render(<AuthorResult runId="run-1" view={view()} />);
  assert.equal(screen.queryByRole("button", { name: "导出 Word" }), null, "a table result exports as Excel elsewhere");
});

test("in-result Word export refuses a cached body after live read access is revoked", async () => {
  render(<AuthorResult runId="visible-run" view={written()} />);
  await act(async () => { fireEvent.click(screen.getByRole("button", {name: "导出 Word"})); });
  assert.deepEqual(reads, ["visible-run"]);
  assert.equal(downloads.length, 0);
  assert.ok(screen.getByRole("alert").textContent.includes("导出失败"));
});

test("in-result Word pairs the current view with its own reviews", async () => {
  const cached = {...written(), item_review_report_hash: "prior"};
  exportView = {...cached, item_review_report_hash: "fresh",
    sections: [{...cached.sections[0], text: "本次读回正文"}]};
  exportReviews = {report_hash: "fresh", total: 1, items: [{
    scope: {}, title: "本次复核条目", status: "confirmed", note: "本次复核意见",
  }]};
  render(<AuthorResult runId="visible-run" view={cached} />);
  await act(async () => { fireEvent.click(screen.getByRole("button", {name: "导出 Word"})); });
  assert.equal(downloads.length, 1);
  const html = await downloads[0].blob.text();
  assert.match(html, /本次读回正文/);
  assert.match(html, /本次复核意见/);
});

test("in-result Word rejects different review identities even when the new report has zero review items", async () => {
  exportView = {...written(), item_review_report_hash: "fresh"};
  exportReviews = {report_hash: "different", total: 0, items: []};
  render(<AuthorResult runId="visible-run" view={exportView} />);
  await act(async () => { fireEvent.click(screen.getByRole("button", {name: "导出 Word"})); });
  assert.equal(downloads.length, 0);
  assert.ok(screen.getByRole("alert").textContent.includes("导出失败"));
});

test("an author-declared not-found row displays coverage as its source", () => {
  const result = {...view(), fields: [{key: "value", label: "原文"}],
    table_rows: [{id: "row", values: {value: "未标注"}, sources: [], state: "done",
      coverage_note: "在本次已查范围内未找到。已读完全部可核原文（3/3）。"}]};
  render(<AuthorResult runId="visible-run" view={result} />);
  assert.ok(screen.getByText("未标注"));
  assert.ok(screen.getByText(result.table_rows[0].coverage_note));
});

test("a file result keeps its values and all citations beside the original-location note", () => {
  const sources = Array.from({length: 19}, (_, i) => `src${i + 1}-file`);
  const refs = Object.fromEntries(sources.map((id, i) => [id, {document_name: "原件", page_no: i + 1}]));
  const note = "所引原句在原文多处出现，出处定位到本次读到的第一处。请对照所标位置核对上下文。";
  const rejected = "第二栏：所引原句未在本次读到的原文中逐字找到，请重新试跑核对出处。";
  render(<AuthorResult runId="visible-run" view={{...view(), refs,
    fields: [{key: "a", label: "第一栏"}, {key: "b", label: "第二栏"}, {key: "c", label: "第三栏"}],
    table_rows: [
      {id: "complete", values: {a: "第一项", b: "第二项", c: "第三项"}, sources, state: "done", citation_notes: [note]},
      {id: "partial", values: {a: "保留第一项", c: "保留第三项"}, sources: sources.slice(0, 2),
        state: "manual_required", citation_notes: [rejected]},
    ]}} />);
  const table = screen.getByRole("table", {name: "整理结果"});
  const [, complete, partial] = within(table).getAllByRole("row");
  for (const text of ["第一项", "第二项", "第三项", note]) assert.ok(within(complete).getByText(text));
  const details = within(complete).getByText("查看其余 4 条出处").closest("details")!;
  assert.equal(details.open, false);
  assert.equal(complete.querySelectorAll("[data-author-citation]").length, 19);
  assert.equal(details.querySelectorAll("[data-author-citation]").length, 4);
  for (const text of ["保留第一项", "保留第三项", "待人工核对", rejected]) assert.ok(within(partial).getByText(text));
  assert.equal(partial.querySelectorAll("[data-author-citation]").length, 2);
});

test("a manual result shows the platform state once and keeps the arranged conclusion beside it", () => {
  render(<AuthorResult runId="run-1" view={view()} />);
  const box = screen.getByTestId("author-result");
  assert.equal((box.textContent!.match(/需人工/g) || []).length, 1);
  assert.ok(within(box).getByText("整理时给的：不合理"));
});

test("confirming the arranged conclusion is a real edit that starts from what people see", async () => {
  const changed: any[] = [];
  render(<AuthorResult runId="run-1" view={view()} onChange={(next: any) => changed.push(next)} />);
  fireEvent.click(screen.getByRole("button", { name: "改结论" }));
  const group = screen.getByRole("group", { name: "选择" });
  assert.equal(within(group).getByRole("button", { name: "待人工判断" }).className.includes("bg-primary"), true,
    "the editor starts from the displayed value");
  fireEvent.click(within(group).getByRole("button", { name: "不合理" }));
  fireEvent.change(screen.getByLabelText("修改理由"), { target: { value: "药师确认" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "保存" })); });
  assert.deepEqual(edits.map(e => [e.runId, e.body.path, e.body.value, e.body.reason, e.body.expected_revision]),
    [["run-1", "conclusion", "不合理", "药师确认", 0]]);
  assert.equal(changed.at(-1).conclusion.display, "不合理");
});

test('the authored manual label and the reserved platform value remain distinct edit choices', async () => {
  const original = view();
  original.conclusion.options = ['需人工'];
  for (const option of ['需人工', '待人工判断']) {
    const page = render(<AuthorResult runId="trial" view={original} />);
    fireEvent.click(page.getByRole('button', {name:'改结论'}));
    const choices = within(page.getByRole('group', {name:'选择'}));
    assert.deepEqual(choices.getAllByRole('button').map((button: HTMLElement)=>button.textContent), ['需人工','待人工判断']);
    fireEvent.click(choices.getByRole('button', {name:option}));
    await act(async()=>{fireEvent.click(page.getByRole('button', {name:'保存'}));});
    assert.equal(edits.at(-1)?.body.value, option);
    page.unmount();
  }
});

test("backend attention is authoritative and raw warnings never regenerate a frontend notice", () => {
  const { resultAttention } = require("@/components/result-view/resultAttention");
  const done = { ...view(), state: "done", state_label: "", reasons: [], attention: [] };
  assert.deepEqual(resultAttention(done, ["tool_runtime_protocol_error:tool_call_incomplete_finish_reason",
    "tool_call_protocol_recovered", "tool_loop_cumulative_input_cap_reached"]), []);
  assert.deepEqual(resultAttention(done, ["tool_runtime_protocol_error:tool_call_incomplete_finish_reason"]), []);
  const projected = { ...done, attention: [{text: '本次有一条提醒未能说明具体原因，请联系管理员查看详情；使用结果前请核对原文。', sources: ['warnings'], group: 'manual'}],
    attention_technical: ['unknown_warning'] };
  render(<AuthorResult runId="r" view={projected} warnings={['unknown_warning']} />);
  assert.equal(screen.getAllByText('本次有一条提醒未能说明具体原因，请联系管理员查看详情；使用结果前请核对原文。').length, 1);
  assert.equal(screen.queryByText('unknown_warning'), null);
});


test("a report keeps prose and tables intact and locates the first section needing review", () => {
  const report = written();
  report.sections[0].unverified = true;
  report.sections[0].text = "| 方面 | 评价 |\n|---|---|\n| 有效性 | 合理 |";
  report.sections.push({ key: "s2", title: "总结", text: "最后一段原文", sources: [], unverified: false });
  report.sections.push({ key: "s3", title: "金额", text: "待核对金额", sources: [], unverified: true });
  report.attention = [
    {text: '申诉理由：未能找到对应的已核实原文，请人工核对。', sources: ['unverified'], group: 'manual'},
    {text: '金额：发票金额与记录不一致。', sources: ['manual'], group: 'manual'},
  ];
  const box = render(<AuthorResult runId="run-1" view={report} />);
  const footer = box.getByRole("region", { name: "需人工核实" });
  const body = box.getByRole("table");
  assert.equal(within(body).getByRole("cell", { name: "有效性" }).textContent, "有效性");
  assert.equal(box.getAllByRole("button", {name: "查看待核内容"}).length, 1);
  assert.ok(box.getByText("成立").compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING);
  assert.ok(footer.compareDocumentPosition(box.getByText("最后一段原文")) & Node.DOCUMENT_POSITION_FOLLOWING);
  fireEvent.click(within(footer).getByRole("button", {name: "查看待核内容"}));
  assert.equal(document.activeElement, body.closest("section"));
  assert.ok(within(body.closest("section")!).getByText("待核"));
  assert.ok(within(box.getByText("待核对金额").closest("section")!).getByText("发票金额与记录不一致。"));
  const { sectionsWordHtml } = require("./AuthorResult");
  const html = sectionsWordHtml(report);
  assert.ok(html.indexOf("需人工核实") > html.indexOf("最后一段原文"));
  assert.ok(html.includes("申诉理由 · 待核"));
  assert.match(html, /<table>[\s\S]*<td>有效性<\/td>[\s\S]*<\/table>/);
});

test("written Markdown keeps emphasis, ordered and nested lists on the page and in Word", () => {
  const report = written();
  report.sections[0].text = "**患者基本情况**\n\n1. **抗感染治疗监护**\n   * **疗效监测**：观察*症状*。\n   * 复查检验。\n2. 其他建议。\n\n范围 1~3、5~8，$8.5 \\times 3$。";
  const box = render(<AuthorResult runId="run-1" view={report} />);
  const section: HTMLElement = screen.getByText("申诉理由").closest("section")!;
  assert.deepEqual(Array.from(section.querySelectorAll("strong")).map(n => n.textContent),
    ["患者基本情况", "抗感染治疗监护", "疗效监测"]);
  assert.equal(section.querySelector("ol > li > ul > li > strong")?.textContent, "疗效监测");
  assert.equal(section.querySelector("em")?.textContent, "症状");
  assert.equal(section.querySelectorAll("ol > li").length, 2);
  assert.ok(section.textContent!.includes("范围 1~3、5~8，8.5 × 3。"));
  assert.equal(section.querySelector("del"), null);
  assert.equal(section.querySelector("p > div, p > ul, p > ol"), null);
  const { sectionsWordHtml } = require("./AuthorResult");
  const word = new JSDOM(sectionsWordHtml(report)).window.document;
  for (const selector of ["strong", "em", "ol > li", "ol > li > ul > li"]) {
    assert.deepEqual(Array.from(word.querySelectorAll(selector)).map(n => n.textContent),
      Array.from(section.querySelectorAll(selector)).map(n => n.textContent));
  }
  assert.equal(word.querySelector("del, button"), null);
  assert.ok(word.body.textContent!.includes("范围 1~3、5~8，8.5 × 3。"));
  assert.equal(box.container.textContent!.includes("**"), false);
});

test("Markdown citations keep emphasis intact, source controls clickable and near ids plain", () => {
  const report = written();
  report.sections[0].sources = [];
  report.sections[0].text = "**已行检查【出处：R1】。**\n\n* 参考B1、F1；R1x、AR1、R1234、X9保持原文。\n* 未知【出处：R9】。";
  report.refs = { R1: { source_kind: "record", page_no: 1, quote: "已行胃镜" },
    B1: { source_kind: "reference", document_name: "检查指南.pdf", page_no: 6, quote: "宜行检查" },
    F1: { source_kind: "record_fact", quote: "已行检查" } };
  const box = render(<AuthorResult runId="r" view={report} />);
  const section = screen.getByText("申诉理由").closest("section")!;
  assert.equal(section.querySelector("strong > button")?.textContent, "病历原文 · 第1页");
  const record = within(section).getByRole("button", { name: "病历原文 · 第1页" });
  fireEvent.click(record);
  assert.equal(within(section).getByRole("button", { name: "病历原文 · 第1页" }).getAttribute("aria-pressed"), "true");
  assert.ok(within(screen.getByRole("complementary", { name: "出处" })).getByText("已行胃镜"));
  fireEvent.click(within(section).getByRole("button", { name: "检查指南.pdf 第6页" }));
  assert.ok(within(screen.getByRole("complementary", { name: "出处" })).getByText("宜行检查"));
  assert.equal(section.querySelectorAll("button[aria-pressed]").length, 3);
  assert.match(section.textContent!, /R1x、AR1、R1234、X9保持原文/);
  assert.ok(section.textContent!.includes("（出处未核实）"));
  assert.equal(section.textContent!.includes("【出处：R1】"), false);
  assert.equal(section.textContent!.includes("R9"), false);
  const { sectionsWordHtml } = require("./AuthorResult");
  const html = sectionsWordHtml(report);
  assert.match(html, /<strong>已行检查<span[^>]*>（病历原文 · 第1页）<\/span>。<\/strong>/);
  assert.equal(new JSDOM(html).window.document.querySelector("button"), null);
  assert.equal(box.container.querySelectorAll("strong").length, 1);
});

test("the same frozen citation appears once per paragraph and distinct originals keep their readable labels", () => {
  const report = written();
  report.sections[0].text = "资料说明【出处：R1、R2】。另有同名记录【出处：R3】。";
  report.sections[0].sources = ["R1", "R2", "R3", "R4"];
  const base = {source_kind:"record", document_name:"病程记录", version_id:"v1", parse_run_id:"p1", unit_id:"u1",
    source_date:"2026-04-08", start:2, end:7, quote:"同一段原文"};
  report.refs = {
    R1: {...base, source_ref:"r1"},
    R2: {...base, source_ref:"r2"},
    R3: {...base, source_ref:"r3", version_id:"v2", source_date:"2025-04-08", quote:"同名异份原文"},
    R4: {...base, source_ref:"r4", start:10, end:16, quote:"另一个位置的原文"},
  };
  const page = render(<AuthorResult runId="r" view={report} />);
  assert.deepEqual(screen.getAllByRole("button", {name:/病程记录/}).map((button: HTMLElement) => button.textContent),
    ["病程记录 · 2026-04-08", "病程记录 · 2025-04-08", "病程记录 · 2026-04-08"]);
  assert.equal(screen.queryByText("另一个位置的原文"), null);
  fireEvent.click(screen.getAllByRole("button", {name:"病程记录 · 2026-04-08"})[1]);
  assert.ok(screen.getByText("另一个位置的原文"));
  page.rerender(<AuthorResult runId="r" view={{...report, refs: {...report.refs, R4: undefined},
    reader_source_labels: {R3: "保存时的资料标题 · 2025-04-08"}}} />);
  assert.equal(screen.queryByText("另一个位置的原文"), null);
  assert.ok(screen.getByRole("button", {name: "保存时的资料标题 · 2025-04-08"}));
  assert.equal(report.refs.R3.document_name, "病程记录");
});

test("Markdown leaves citations inside links, code and raw HTML inert on page and Word", () => {
  const report = written();
  report.sections[0].sources = [];
  report.sections[0].text = '[R1](https://example.test/R1)；`B1`\n\n```text\nR1 **保留星号**\n```\n\n<script>R1</script>\n<img src=x onerror="alert(1)">';
  report.refs = { R1: { source_kind: "record", quote: "原文" }, B1: { source_kind: "reference", quote: "资料" } };
  render(<AuthorResult runId="r" view={report} />);
  const section = screen.getByText("申诉理由").closest("section")!;
  assert.equal(section.querySelectorAll("button[aria-pressed]").length, 0);
  assert.equal(within(section).getByRole("link", { name: "R1" }).getAttribute("href"), "https://example.test/R1");
  assert.equal(section.querySelector("pre code")?.textContent?.trimEnd(), "R1 **保留星号**");
  assert.equal(section.querySelector("script, img"), null);
  assert.ok(section.textContent!.includes('<script>R1</script>'));
  const { sectionsWordHtml } = require("./AuthorResult");
  const word = new JSDOM(sectionsWordHtml(report)).window.document;
  assert.equal(word.querySelector("script, img, button"), null);
  assert.equal(word.querySelector("pre code")?.textContent, "R1 **保留星号**\n");
  assert.ok(word.body.textContent!.includes('<script>R1</script>'));
});

test("edited written text uses the same Markdown and sources when exported", () => {
  const report = written();
  report.sections[0].text = "**人工修订**\n\n* 复查检验【出处：S1】。";
  report.sections[0].edit = { original: "旧段落", at: "2026-11-17T10:00:00Z", reason: "核对后修改" };
  render(<AuthorResult runId="r" view={report} />);
  const section = screen.getByText("申诉理由").closest("section")!;
  assert.equal(section.querySelector("strong")?.textContent, "人工修订");
  assert.ok(section.textContent!.includes("复查检验"));
  const { sectionsWordHtml } = require("./AuthorResult");
  const html = sectionsWordHtml(report);
  assert.match(html, /<strong>人工修订<\/strong>/);
  assert.match(html, /<li>复查检验<span[^>]*>（诊疗规范.pdf 第7页）<\/span>。<\/li>/);
  assert.ok(html.includes("出处：诊疗规范.pdf 第7页：胃镜检查适用于……"));
  assert.equal(html.includes("旧段落"), false);
});

test("Word export works in an independent process without global React", () => {
  const report = written();
  report.sections[0].text = "**独立导出**\n\n* 正文【出处：S1】。";
  const source = `
    if (typeof globalThis.React !== "undefined") throw new Error("unexpected global React");
    const {sectionsWordHtml} = require("./src/components/result-view/AuthorResult.tsx");
    process.stdout.write(sectionsWordHtml(JSON.parse(require("node:fs").readFileSync(0, "utf8"))));
    if (typeof globalThis.React !== "undefined") throw new Error("global React was installed");`;
  const child = spawnSync(process.execPath, ["--import", "tsx", "-e", source], {
    cwd: resolve(__dirname, "../../.."), input: JSON.stringify(report), encoding: "utf8", timeout: 30000,
  });
  assert.equal(child.status, 0, child.stderr);
  assert.match(child.stdout, /<strong>独立导出<\/strong>/);
  assert.match(child.stdout, /<li>正文<span>（诊疗规范.pdf 第7页）<\/span>。<\/li>/);
  assert.ok(child.stdout.includes("出处：诊疗规范.pdf 第7页：胃镜检查适用于……"));
});

test("writing keeps each structured review marker and drops the count banner in page and Word", () => {
  const report = written();
  report.sections[0].text = "**纯小标题**\n\n保留普通括号（待核：作者原字）。核对这句（待核：缺出处）。";
  report.sections[0].reader_parts = [
    {text:"**纯小标题**\n\n保留普通括号（待核：作者原字）。核对这句", reason:"缺出处"},
    {text:"。"},
  ];
  report.result_completion = {record_writing:{subheading_count:3, segments:{source_checked:2, flagged:1, unreviewed:0, blocked:0}}};
  const {sectionsWordHtml} = require("./AuthorResult");
  const page = render(<AuthorResult runId="r" view={report} />);
  const word = new JSDOM(sectionsWordHtml(report)).window.document.body;
  for (const body of [page.container, word]) {
    assert.match(body.textContent || "", /作者原字.*核对这句（待核）/);
    assert.doesNotMatch(body.textContent || "", /待核：缺出处|正文 \d+ 句，其中/);
    assert.equal(body.querySelector("strong")?.textContent, "纯小标题");
  }
});

test("a written table row keeps its source and review mark inside the last cell, on page and in Word", () => {
  const report = {...written(), writing_metrics: {section_count: 1}};
  report.refs = {R1: {source_kind: "record", source_ref: "r1", quote: "合成原文"},
    B1: {source_kind: "run_input", source_ref: "run_input:answers", document_name: "使用者填写", quote: "补充：甲"}};
  report.sections[0] = {...report.sections[0], sources: ["R1", "B1"], text: "", reader_parts: [
    {text: "| 名称 | 数量 |\n| :--- | --- |\n"},
    {text: "| 甲 | 1【出处：R1】", source_ids: ["R1"], reason: "所引原文中没有找到 1"},
    {text: " |\n"},
    {text: "| 乙 | 2【出处：B1】", source_ids: ["B1"]},
    {text: " |\n"},
  ]};
  report.sections[0].text = report.sections[0].reader_parts.map((part: any) => part.text).join("");
  const {sectionsWordHtml} = require("./AuthorResult");
  const page = render(<AuthorResult runId="r" view={report} />);
  const word = new JSDOM(sectionsWordHtml(report)).window.document.body;
  for (const body of [page.container, word]) {
    const rows = [...body.querySelectorAll("table tbody tr")];
    assert.equal(rows.length, 2);
    assert.match(rows[0].querySelectorAll("td")[1].textContent || "", /1.*（待核）/);
    assert.doesNotMatch(body.textContent || "", /\|/);
  }
  assert.ok(within(page.container.querySelector("table")!).getByRole("button", {name: "使用者填写"}));
});

test("writing shows the original page order note once, outside manual review", () => {
  const note = '原文类别无法可靠识别，本次按原页序读取。';
  const result = {...written(), writing_metrics: {section_count: 1}, result_completion: {scope_note: note}};
  const page = render(<AuthorResult runId="r" view={result} />);
  const {sectionsWordHtml} = require('./AuthorResult');
  assert.equal(screen.getAllByText(note).length, 1);
  assert.equal(within(screen.getByRole('region', {name: '需人工核实'})).queryByText(note), null);
  assert.equal(sectionsWordHtml(result).split(note).length - 1, 1);
  for (const view of [{...result, result_completion: {}}, {...result, writing_metrics: undefined}]) {
    page.rerender(<AuthorResult runId="r" view={view} />);
    assert.equal(screen.queryByText(note), null);
    assert.ok(!sectionsWordHtml(view).includes(note));
  }
});

test("source chips name distinct originals and hide empty blocks while edit controls remain focusable", () => {
  const v = { ...written(), kind: 'row', fields: [
    {key: 'empty', label: '空文字', type: 'text', value: '', sources: []},
    {key: 'blank', label: '空选项', type: 'choice', value: [], sources: []},
    {key: 'full', label: '问题', type: 'text', value: '同一格', sources: ['R1', 'R2']}],
    sections: [{key: 'empty', title: '空段落', text: '', sources: []}],
    refs: {R1: {source_kind: 'record', page_no: 1, quote: '第一处'}, R2: {source_kind: 'record', page_no: 2, quote: '第二处'}} };
  const page = render(<AuthorResult runId="r" view={v} />);
  for (const label of ['空文字', '空选项', '空段落', '—']) assert.equal(screen.queryByText(label), null);
  const first = screen.getByRole('button', {name: '病历原文 · 第1页'});
  const second = screen.getByRole('button', {name: '病历原文 · 第2页'});
  assert.equal(first.textContent, '病历原文 · 第1页'); assert.equal(second.textContent, '病历原文 · 第2页');
  assert.equal(second.title, '病历原文 · 第2页');
  fireEvent.click(second);
  assert.ok(within(screen.getByRole('complementary', {name: '出处'})).getByText('第二处'));
  for (const name of ['修改此段', '改结论']) {
    const button = screen.getByRole('button', {name});
    assert.match(button.className, /group-hover:opacity-100/);
    assert.match(button.className, /group-focus-within:opacity-100/);
    button.focus(); assert.equal(document.activeElement, button);
    assert.equal(button.tabIndex, 0);
  }
  assert.equal(page.container.querySelectorAll('button[aria-pressed]').length, 2);
});

test("source ids written in prose open the source; unknown ids stay plain text", () => {
  const v = { ...written(), kind: 'row', fields: [
    {key: 'full', label: '问题', type: 'text', value: '按B1，F1显示已口服；X9不是出处', sources: []}],
    sections: [], refs: {F1: {source_kind: 'record_fact', quote: '口服阿司匹林'}, B1: {source_kind: 'reference', document_name: '指南.pdf', page_no: 6, quote: '应口服序贯'}} };
  render(<AuthorResult runId="r" view={v} />);
  fireEvent.click(screen.getByRole('button', {name: '指南.pdf 第6页'}));
  assert.ok(within(screen.getByRole('complementary', {name: '出处'})).getByText('应口服序贯'));
  assert.equal(screen.getAllByRole('button', {name: /病历原文|指南/}).length, 2);
  assert.ok(screen.getByText(/X9不是出处/));
});

test("a 【出处：…】 marker shows only the source chip; uncited ids read as unverified; prose brackets stay", () => {
  const v = { ...written(), kind: 'row', fields: [
    {key: 'full', label: '问题', type: 'text', value: '应口服序贯【出处：B1】。另见【出处：B1、R9】；【出处：见说明书第3页】', sources: []}],
    sections: [], refs: {B1: {source_kind: 'reference', document_name: '指南.pdf', page_no: 6, quote: '应口服序贯'}} };
  const page = render(<AuthorResult runId="r" view={v} />);
  const text = page.container.textContent!;
  assert.equal(text.includes('【出处：B1】'), false);
  assert.equal(/\bB1\b|\bR9\b/.test(text), false);
  assert.equal(screen.getAllByRole('button', {name: '指南.pdf 第6页'}).length, 1);
  assert.ok(text.includes('（出处未核实）'));
  assert.ok(text.includes('【出处：见说明书第3页】'));
});

test("prefixed source groups keep their bound originals and degrade missing ids without remnants", () => {
  const result = view();
  result.fields = [{key:"why",label:"理由",type:"cited_text",options:[],multi:false,unverified:false,
    value:"第一句（见事实F1、F2、F3）。第二句依据E3。无来源（见事实F9）。", sources:["R1","F1","F2"]}];
  result.refs = {F1:{source_kind:"record_fact",quote:"第一处事实",refs:["R1"]},
    F2:{source_kind:"record_fact",quote:"第二处事实"},
    R1:{source_kind:"record",document_name:"合成病程",quote:"可找到的原文"},
    E3:{source_kind:"reference",document_name:"合成指引",quote:"指南原文"}};
  const page = render(<AuthorResult runId="r" view={result}/>);
  const section = screen.getByRole("heading",{name:"理由"}).closest("section")!;
  assert.doesNotMatch(section.textContent || "",/见事实|、、|[FE][1-9]|（\s*）/);
  assert.equal(section.querySelectorAll("[data-author-citation]").length,2);
  assert.equal((section.textContent?.match(/出处未核实/g) || []).length,2);
  fireEvent.click(within(section).getByRole("button",{name:"查看本句 2 处原文"}));
  const aside = within(screen.getByRole("complementary",{name:"出处"}));
  assert.ok(aside.getByText("第一处事实"));
  assert.ok(aside.getByText("第二处事实"));
  fireEvent.click(within(section).getByRole("button",{name:"合成指引"}));
  assert.ok(aside.getByText("指南原文"));
  assert.equal(page.container.querySelectorAll("aside").length,1);
  page.rerender(<AuthorResult runId="r" view={{...result,refs:{...result.refs,F3:{source_kind:"record_fact",quote:"第三处事实"}}}}/>);
  fireEvent.click(within(section).getByRole("button",{name:"查看本句 3 处原文"}));
  assert.ok(aside.getByText("第三处事实"));
});

test("ordinary clinical wording with unbound ids stays verbatim outside citation delimiters", () => {
  const result = written();
  const clinical = "依据B12缺乏。依据E2水平。依据R1切除。依据S1神经根受压。";
  result.sections[0].text = clinical + "另有（见原文E9）和【出处：B99】。";
  result.sections[0].sources = [];
  result.refs = {};
  const page = render(<AuthorResult runId="r" view={result}/>);
  assert.ok(within(page.container).getByText(clinical + "另有（出处未核实）和（出处未核实）。"));
  assert.equal(page.container.querySelector("[data-author-citation]"),null);
});

test("mixed-case citations in author prose and supplements bind to the saved source without repeated wrappers", () => {
  const result = written();
  result.sections[0].text = "正文（见事实f2、f1）。整理序号（见事实F2）。\n\n同一出处：[R1][r2]。\n\n同页不同原文：[R1][R3]。";
  result.sections[0].sources = [];
  const pageSource = {source_kind:"record", source_ref:"same", document_name:"甲文书", page_no:4, quote:"合成同一原文"};
  result.refs = {F1:{source_kind:"record_fact",fact_id:"f2",quote:"合成事实甲",refs:["R1"]},
    F2:{source_kind:"record_fact",fact_id:"f3",quote:"合成事实乙",refs:["R4"]},
    R1:pageSource,R2:{...pageSource},R3:{...pageSource,source_ref:"same-page",quote:"合成同页另一段"},
    R4:{...pageSource,source_ref:"different",document_name:"乙文书",quote:"合成另一原文"},
    B1:{source_kind:"reference",document_name:"合成指引"}};
  result.supplementary_notes = ["依据见事实f2、F3。", "（见事实f3、f2）", "原报告序号（事实F2）。", "缺出处（事实f1）。", "普通用语：维生素b1、依据B12缺乏、[B12]。"];
  const page = render(<AuthorResult runId="r" view={result}/>);
  const supplementary = screen.getByRole("region",{name:"补充说明"});
  assert.doesNotMatch(supplementary.textContent || "", /见事实|事实病历|[Ff]\d|、{2}|\[病历/);
  assert.match(supplementary.textContent || "",/依据病历原文 2 处/);
  assert.ok(within(supplementary).getByText("普通用语：维生素b1、依据B12缺乏、[B12]。"));
  assert.ok(within(supplementary).getByText(/缺出处（出处未核实）/));
  const groups=within(supplementary).getAllByRole("button",{name:"查看本句 2 处原文"});
  assert.equal(groups.length,2);
  fireEvent.click(groups[0]);
  const sources=within(screen.getByRole("complementary",{name:"出处"}));
  assert.ok(sources.getByText("合成事实甲"));
  assert.ok(sources.getByText("合成事实乙"));
  const authored = within(page.container).getByText(/正文/);
  assert.match(authored.textContent || "", /正文甲文书 · 第4页 · 1（出处未核实）。整理序号乙文书 · 第4页。/);
  fireEvent.click(within(authored).getByRole("button", {name:"甲文书 · 第4页 · 1"}));
  assert.ok(sources.getByText(/合成事实甲/));
  assert.equal(sources.queryByText(/合成事实乙/), null);
  const same = within(page.container).getByText(/同一出处/);
  assert.doesNotMatch(same.textContent || "", /\[|\]/);
  assert.equal(within(same).getAllByRole("button", {name:"甲文书 · 第4页 · 1"}).length,1);
  const different = within(page.container).getByText(/同页不同原文/);
  assert.doesNotMatch(different.textContent || "", /\[|\]/);
  const excerpts = within(different).getAllByRole("button", {name:/^甲文书 · 第4页 · [12]$/});
  assert.equal(excerpts.length,2);
  fireEvent.click(excerpts[0]);
  assert.ok(sources.getByText("合成同一原文"));
  fireEvent.click(within(different).getByRole("button", {name:"甲文书 · 第4页 · 2"}));
  assert.ok(sources.getByText("合成同页另一段"));

  const {sectionsWordHtml} = require("./AuthorResult") as typeof import("./AuthorResult");
  const word = new JSDOM(sectionsWordHtml(result)).window.document;
  assert.match(word.body.textContent || "", /正文（甲文书 · 第4页 · 1）（出处未核实）。整理序号（乙文书 · 第4页）。/);
  const wordNotes = [...word.querySelectorAll("h2")].find(h=>h.textContent === "补充说明")?.nextElementSibling;
  assert.ok(wordNotes);
  assert.match(wordNotes.textContent || "", /原报告序号（甲文书 · 第4页 · 1）。缺出处（出处未核实）。普通用语：维生素b1、依据B12缺乏、\[B12\]。/);
});

test("naked lowercase clinical terms and unbound square brackets stay verbatim beside bound sources", () => {
  const result = written();
  const clinical = "维生素b1、心音s1、雌二醇e2、r1切除、编号p1。[B12]、[E9]、[S9]、[P9]。";
  result.sections[0].text = `${clinical}\n\n已核对【出处：b1】与[r1、B12]。`;
  result.sections[0].sources = [];
  result.refs = Object.fromEntries(["B1","S1","E2","R1","P1"].map(id=>[id,{source_kind:"reference",document_name:`合成来源 ${id}`} ]));
  const page = render(<AuthorResult runId="r" view={result}/>);
  assert.equal(within(page.container).getByText(clinical).querySelector("[data-author-citation]"),null);
  const cited = within(page.container).getByText(/已核对/);
  assert.equal(cited.querySelectorAll("[data-author-citation]").length,2);
  assert.match(cited.textContent || "", /合成来源 R1（出处未核实）/);
});

test("every explicit single source opens in both paragraphs and bare references keep their wording", () => {
  const result = written();
  result.sections[0].text = [
    "第一句（见事实F1）。第二句（见事实F1）。同源（见事实F1、F2）。先看E3。依据E3，建议停药。",
    "另一段（见事实F1）。依据E3，建议核对。",
  ].join("\n\n");
  result.sections[0].sources = [];
  const fact = {source_kind:"record_fact",quote:"合成病历事实",refs:["R1"]};
  result.refs = {F1:fact,F2:{...fact},R1:{source_kind:"record",quote:"合成冻结原文"},
    E3:{source_kind:"reference",document_name:"合成依据",quote:"合成参考原文"}};
  const page = render(<AuthorResult runId="r" view={result}/>);
  const body: HTMLElement = page.container;
  const factButtons = "button[data-author-citation]:not([aria-label='合成依据'])";
  assert.equal(body.querySelectorAll(factButtons).length,4);
  for (let index = 0; index < 4; index++) {
    fireEvent.click(body.querySelectorAll(factButtons)[index]);
    assert.ok(within(screen.getByRole("complementary",{name:"出处"})).getByText(/合成病历事实/));
  }
  assert.match(page.container.textContent || "",/依据合成依据，建议停药。/);
  assert.match(page.container.textContent || "",/依据合成依据，建议核对。/);
});

test("the right source rail is absent for orphan ids in code and empty results", () => {
  const result = written();
  result.sections[0].text = "`R1`";
  result.sections[0].sources = [];
  result.refs = {R1:{source_kind:"record",quote:"合成未引用的原文"}};
  const page = render(<AuthorResult runId="r" view={result}/>);
  assert.equal(page.queryByRole("complementary",{name:"出处"}),null);
  page.rerender(<AuthorResult runId="r" view={{...result,refs:{}}}/>);
  assert.equal(page.queryByText(/点结果里任何一个蓝色出处/),null);
});

test("the review disclosure groups a cause once and opens only the selected safe excerpt", () => {
  const result = {...written(), evidence_review:[
    {number:1,text:"| **合成项目** | 原文<br>下一行 |",reasons:["缺少原文","缺少原文"]},
    {number:2,text:"合成句子",reasons:["缺少原文"]},
    {number:3,text:"",reasons:["缺少原文"]},
  ]};
  const page = render(<AuthorResult runId="r" view={result}/>);
  const disclosure = screen.getByText("查看待核内容",{selector:"summary"}).closest("details")!;
  disclosure.open = true;
  const reason = within(disclosure).getByText("缺少原文（3 处）");
  reason.closest("details")!.open = true;
  assert.equal(within(disclosure).getAllByText("缺少原文（3 处）").length,1);
  assert.equal(within(disclosure).queryByRole("table"),null);
  fireEvent.click(within(disclosure).getByRole("button",{name:/第 1 处 · 合成项目/}));
  const preview = within(disclosure).getByRole("region",{name:"待核内容"});
  assert.equal(document.activeElement,preview);
  assert.equal(preview.querySelectorAll("td").length,2);
  assert.equal(preview.querySelectorAll("td br").length,1);
  assert.doesNotMatch(preview.textContent || "",/\|\s|\*\*|<br>/);
  fireEvent.click(within(disclosure).getByRole("button",{name:"第 3 处 · 未列入结果"}));
  assert.ok(within(disclosure).getByText("原文未核实，这段文字未列入结果。"));
  assert.doesNotMatch(page.container.textContent || "",/待核 · 出处待核/);
});

test("a review item without a reason appears in the disclosure and Word", () => {
  const result = {...written(), evidence_review:[
    {number:1,text:"仍需人工查看的原句",reasons:[]},
  ]};
  render(<AuthorResult runId="r" view={result}/>);
  const disclosure = screen.getByText("查看待核内容",{selector:"summary"}).closest("details")!;
  disclosure.open = true;
  within(disclosure).getByText("需要人工核对（1 处）").closest("details")!.open = true;
  fireEvent.click(within(disclosure).getByRole("button",{name:"第 1 处 · 仍需人工查看的原句"}));
  assert.ok(within(screen.getByRole("region",{name:"待核内容"})).getByText("仍需人工查看的原句"));
  const {sectionsWordHtml} = require("./AuthorResult") as typeof import("./AuthorResult");
  const word = new JSDOM(sectionsWordHtml(result)).window.document;
  assert.match(word.body.textContent || "",/需要人工核对（1 处）/);
  assert.match(word.body.textContent || "",/仍需人工查看的原句/);
});

test("text floor reasons are shown in a separate manual review footer", () => {
  const { EvidenceFloorPanel } = require("@/components/skill-run/EvidenceFloorPanel");
  const box = render(<><p>表格后的最后一段</p><EvidenceFloorPanel value={{ findings: [
    { conclusion: "有效性", verdict: "已核对依据", gap_reasons: [] },
    { conclusion: "安全性", verdict: "需人工", gap_reasons: ["basis_missing"], review_reasons: ["缺少原文依据"] }
  ] }} /></>);
  const footer = box.getByRole("region", { name: "需人工核实" });
  assert.ok(/第 1 处 · 待核.*安全性/s.test(footer.textContent!));
  assert.ok(footer.textContent!.includes("缺少原文依据"));
  assert.equal(footer.textContent!.includes("有效性"), false);
});

test("supplementary notes appear in results and Word under a neutral heading", () => {
  const note = "合成记录另附一份材料。";
  const result = {...written(), supplementary_notes: [note]};
  render(<AuthorResult runId="synthetic" view={result} />);
  const supplement = screen.getByRole("region", {name: "补充说明"});
  const review = screen.getByRole("region", {name: "需人工核实"});
  assert.ok(within(supplement).getByText(note));
  assert.equal(within(review).queryByText(note), null);
  assert.ok(within(review).getByText(result.attention[0].text));
  const { sectionsWordHtml } = require("@/components/result-view/AuthorResult");
  const html = new JSDOM(sectionsWordHtml(result)).window.document;
  assert.ok(html.body.lastElementChild?.textContent?.includes(note));
  assert.equal(html.querySelector("h2:last-of-type")?.textContent, "补充说明");
});

test("only an administrator with explicit access can open technical details", async () => {
  const result = {...written(), attention: [], supplementary_notes: [],
    attention_technical: ["tool_call_protocol_recovered"]};
  const page = render(<AuthorResult runId="synthetic" view={result} technicalAccess />);
  assert.equal(screen.queryByText("技术详情"), null);
  role = "admin";
  page.rerender(<AuthorResult runId="synthetic" view={result} technicalAccess={false} />);
  assert.equal(screen.queryByText("技术详情"), null);
  page.rerender(<AuthorResult runId="synthetic" view={result} technicalAccess />);
  const details = screen.getByText("技术详情").closest("details")!;
  assert.equal(details.open, false);
  assert.doesNotMatch(details.textContent || "", /tool_call_protocol_recovered/);
  details.open = true;
  await act(async () => { fireEvent(details, new dom.window.Event("toggle")); });
  assert.match(details.textContent || "", /tool_call_protocol_recovered/);
  assert.equal(screen.queryByRole("region", {name: "需人工核实"}), null);
  assert.equal(screen.queryByRole("region", {name: "补充说明"}), null);
});

test("the coverage and evidence summaries are independently visible", () => {
  const view = {...written(), attention: [
    {text:"有些资料没有读完。", group:"coverage" as const, sources:["runtime_limits"]},
    {text:"这份结果还有引用需要对照原文核对。", group:"manual" as const, sources:["evidence"]},
    {text:"资料范围见逐项记录。", group:"coverage" as const, sources:["pending"]},
  ]};
  render(<AuthorResult runId="r" view={view} />);
  const summary = screen.getByRole("region",{name:"需人工核实"});
  for (const text of view.attention.slice(0,2).map((item: {text:string}) => item.text)) {
    assert.equal(within(summary).getByText(text).closest("details"), null);
  }
  assert.equal(within(summary).getByText(view.attention[2].text).closest("details")?.open, false);
});

test("result Markdown allows table breaks and repairs only unedited host headings", () => {
  const body = "【需人工】## 评价结果总览\n\n|方面|结论|\n|---|---|\n|范围|第一项<br />第二项<img src=x onerror=alert(1)>|\n\n```text\n【需人工】## 围栏里的原字\n```";
  const view = {...written(), evidence_review:[{number:1,text:"需要核对的内容",reasons:[]}],
    sections:[{...written().sections[0],text:body,sources:[]}]};
  const page = render(<AuthorResult runId="r" view={view} />);
  assert.ok(screen.getByRole("heading",{name:"评价结果总览 （待核）"}));
  assert.equal(page.container.querySelectorAll("td br").length,1);
  assert.equal(page.container.querySelector("td img"),null);
  assert.match(page.container.querySelector("pre code")?.textContent || "", /【需人工】## 围栏里的原字/);
  page.rerender(<AuthorResult runId="r" view={{...view,sections:[{...view.sections[0],
    edit:{user_id:"synthetic",at:"2026-11-25",original:"旧内容"}}]}} />);
  assert.equal(screen.queryByRole("heading",{name:/评价结果总览/}),null);
  assert.match(page.container.textContent || "", /【需人工】## 评价结果总览/);
});

test("a string array deduplicates only the fallback references across items", () => {
  const result = view();
  result.fields = [{key:"review", label:"需人工核对", type:"cited_text", options:[], multi:false,
    unverified:false, value:JSON.stringify(["第一项（F2/F5）","第二项（病历原文/）【出处：F3】","第三项（F2/F5）"]),
    sources:["F2","F3","F5","R6"]}];
  const first = {source_kind:"record", document_name:"合成医嘱单", source_ref:"first", quote:"第一处原文", page_no:1};
  result.refs = {F2:first, F3:{...first}, F5:{...first, source_ref:"second", quote:"第二处原文", page_no:2},
    R6:{...first, source_ref:"third", document_name:"合成护理单", quote:"第三处原文", page_no:3}};
  render(<AuthorResult runId="r" view={result} />);
  const field = screen.getByRole("heading",{name:"需人工核对"}).closest("section")!;
  const list = within(field).getByRole("list");
  assert.equal(within(list).getAllByRole("listitem").length,3);
  assert.doesNotMatch(field.textContent || "", /病历原文\/|F2|F3|F5/);
  assert.equal(within(field).getAllByRole("button",{pressed:false}).length,4);
  fireEvent.click(within(within(list).getAllByRole("listitem")[0]).getByRole("button",{name:"查看本句 2 处原文"}));
  const sources = within(screen.getByRole("complementary",{name:"出处"}));
  assert.ok(sources.getByText("第一处原文"));
  assert.ok(sources.queryByRole("heading",{name:/合成医嘱单.*第2页/}));
});

test("an array item opens its entire source group even when a prior item used one of the sources", () => {
  const result = view();
  result.fields = [{key:"review", label:"需人工核对", type:"cited_text", options:[], multi:false,
    unverified:false, value:JSON.stringify(["第一项（F2）【出处：F3】", "第二项（F2/F5）\n\n复述（F5/F2）"]),
    sources:["F2","F3","F5","R6"]}];
  const first = {source_kind:"record", document_name:"合成医嘱单", source_ref:"first", quote:"第一处原文", page_no:1};
  result.refs = {F2:first, F3:{...first}, F5:{...first, source_ref:"second", quote:"第二处原文", page_no:2},
    R6:{...first, source_ref:"third", document_name:"合成护理单", quote:"第三处原文", page_no:3}};
  render(<AuthorResult runId="r" view={result} />);
  const field = screen.getByRole("heading",{name:"需人工核对"}).closest("section")!;
  const [firstItem, secondItem] = within(field).getAllByRole("listitem");
  assert.equal(within(firstItem).getAllByRole("button").length,1);
  fireEvent.click(within(secondItem).getByRole("button",{name:"查看本句 2 处原文"}));
  const sources = within(screen.getByRole("complementary",{name:"出处"}));
  assert.ok(sources.getByText("第一处原文"));
  assert.ok(sources.getByText("第二处原文"));
  assert.equal(field.querySelectorAll("button[aria-pressed]").length,3);
});

test("a non-writing section groups the parenthesized references and removes an empty record wrapper", () => {
  const result = written();
  result.sections[0].text = "正文（F2/F5）\n\n说明（病历原文/）";
  result.sections[0].sources = ["F2","F5"];
  result.refs = {F2:{source_kind:"record", document_name:"合成医嘱单", quote:"第一项"},
    F5:{source_kind:"record", document_name:"合成病程", quote:"第二项"}};
  const page = render(<AuthorResult runId="r" view={result} />);
  assert.doesNotMatch(page.container.textContent || "", /病历原文\/|F2|F5/);
  const group = screen.getByRole("button",{name:"查看本句 2 处原文"});
  fireEvent.click(group);
  assert.ok(screen.getByRole("button",{name:"查看本句 2 处原文",pressed:true}));
});

test("grouped check targets are escaped and exported alongside their reminder", () => {
  const result = written();
  result.attention = [{text:"以下项目缺少依据，请逐项确认。",group:"manual",sources:["check_review"],
    targets:["给药途径","<b>费用说明</b>"]}];
  const {sectionsWordHtml} = require("./AuthorResult") as typeof import("./AuthorResult");
  const word = new JSDOM(sectionsWordHtml(result)).window.document;
  assert.deepEqual([...word.querySelectorAll("li > ul > li")].map(item=>item.textContent),["给药途径","<b>费用说明</b>"]);
  assert.equal(word.querySelector("li > ul > li > b"),null);
});

test("four organized rows preserve column order and open each row's exact excerpt", () => {
  const labels = ["项目", "原文写法", "原文位置"];
  const rows = ["文本甲", "文本乙", "文本丙", "文本丁"];
  const refs = Object.fromEntries(rows.map((value, i) => [`s${i}`, {
    source_kind: "receipt", source_ref: `ref-${i}`, document_name: "资料.pdf", page_no: i+1, quote: value + "摘句",
  }]));
  render(<AuthorResult runId="document-run" view={{
    ...view(), show: "all", state: "done", state_label: "", reasons: [], attention: [], editable: false,
    conclusion: null, refs,
    fields: labels.map((label, i) => ({key: `c${i}`, label, type: "cited_text", options: [], multi: false, value: "", sources: [], unverified: false})),
    table_rows: rows.map((value, i) => ({id: `row-${i}`, values: {c0: String(i+1), c1: value, c2: `第${i+1}页`},
      sources: [`s${i}`], state: "done"})),
  }} />);
  const table = within(screen.getByRole("table", {name: "整理结果"}));
  assert.deepEqual(table.getAllByRole("columnheader").map((cell: HTMLElement) => cell.textContent), [...labels, "出处"]);
  assert.deepEqual(table.getAllByRole("row").slice(1).map((row: HTMLElement) =>
    within(row).getAllByRole("cell")[1].textContent), rows);
  rows.forEach((value, i) => {
    const row = table.getAllByRole("row")[i+1];
    fireEvent.click(within(row).getByRole("button", {name: `资料.pdf 第${i+1}页`}));
    assert.ok(within(screen.getByRole("complementary", {name: "出处"})).getByText(value + "摘句"));
  });
});


test("walkthrough G2: Word export names the skill and date and carries text of locator-only sources", async () => {
  const locator = (unit: string) => ({ source_kind: "record", quote: "", checkpoint_locator_only: true, representation: "full_text",
    locator: { kind: "snapshot_detail" }, version_id: "v", parse_run_id: "p", unit_id: unit, start: 0, end: 6, excerpt_sha256: "h" });
  const result = { ...view(), kind: "sections", writing_metrics: { section_count: 1 }, conclusion: null, attention: [], reasons: [],
    sections: [{ key: "s", title: "第一部分", text: "一句话。【出处：R1】另一句。【出处：R2】", sources: ["R1", "R2"], cited: true, unverified: false, edit: null }],
    refs: { R1: locator("u1"), R2: locator("missing") } };
  exportView = { ...result, item_review_report_hash: null };
  trialView = result;
  function stub(path: string, exports: object) {
    const id = require.resolve(path);
    require.cache[id] = {id, filename: id, loaded: true, exports} as never;
  }
  stub("next/navigation", {...require("next/navigation"), useSearchParams: () => new URLSearchParams({version_id: "v1"})});
  stub("@/components/layout/header", {Header: () => null});
  stub("@/components/layout/main", {Main: ({children}: {children: React.ReactNode}) => <main>{children}</main>});
  const {default: SkillTrialPage} = require("@/app/skills/[skillId]/trials/[runId]/page");
  render(<SkillTrialPage params={{skillId: "skill-g2", runId: "run-g2"}} />);
  const button = await screen.findByRole("button", {name: "导出 Word"});
  await act(async () => { fireEvent.click(button); });
  assert.match(downloads[0].name, /^合成技能 甲-\d{8}\.doc$/);
  const html = await downloads[0].blob.text();
  assert.match(html, /<h1>合成技能\/甲<\/h1>/);
  assert.match(html, /合成定位原文/);
  assert.match(html, /这段原文暂时无法读取，请在系统中打开出处查看/);
  assert.deepEqual(excerptReads.sort(), ["v|missing|p|0|6|h", "v|u1|p|0|6|h"]);
});

test("readOnly hides in-place editing without copying the view", () => {
  const done = { ...view(), state: "done", conclusion: { ...view().conclusion, display: "不合理" } };
  const { unmount } = render(<AuthorResult runId="r" view={done} />);
  assert.ok(screen.getByRole("button", { name: "改结论" }));
  unmount();
  render(<AuthorResult runId="r" view={done} readOnly />);
  assert.equal(screen.queryByRole("button", { name: "改结论" }), null);
});
