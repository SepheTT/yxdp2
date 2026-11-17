/** The author-shaped result as people see and correct it; the edit endpoint is faked, nothing else. */
import assert from "node:assert/strict";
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
const realApi = require("@/lib/api");
const resolved = require.resolve("@/lib/api");
require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports: { ...realApi,
  editResultView: async (runId: string, body: any) => { edits.push({ runId, body }); return { ...view(), state: "done", state_label: "",
    revision: 1, conclusion: { ...view().conclusion, value: body.value, display: body.value } }; },
} } as never;
const downloads: { blob: Blob; name: string }[] = [];
const exportPath = require.resolve("@/lib/artifact-export");
require.cache[exportPath] = { id: exportPath, filename: exportPath, loaded: true, exports: { ...require("@/lib/artifact-export"),
  downloadBlob: (blob: Blob, name: string) => downloads.push({ blob, name }) } } as never;
const { render, cleanup, fireEvent, screen, within, act } = require("@testing-library/react");
const { AuthorResult } = require("@/components/result-view/AuthorResult");

function view(): any {
  return { schema: "result_view/v1", source: "author", kind: "row", show: "problems_only", state: "manual_required",
    state_label: "待人工判断", reasons: ["部分内容未能找到对应的已核实原文，请人工核对。"], notes: [],
    conclusion: { label: "结论", options: ["合理", "不合理"], value: "不合理", display: "待人工判断" },
    fields: [], sections: [], refs: {}, revision: 0, stale_edits: [], editable: true,
    attention: [{text: '部分内容未能找到对应的已核实原文，请人工核对。', sources: ['reasons'], group: 'manual'}] };
}
afterEach(() => { cleanup(); edits.length = 0; downloads.length = 0; });

test("all-manual result shows an explicit undecided conclusion and its reason on screen and Word", () => {
  const result = { ...view(), kind: "sections", reasons: ["查出的问题都需人工确认，结论待人工判断"],
    conclusion: { label: "综合评价", options: ["合理", "部分合理", "不合理"], value: "待人工判断", display: "待人工判断" },
    attention: [{ text: "查出的问题都需人工确认，结论待人工判断", sources: ["reasons"], group: "manual" }] };
  render(<AuthorResult runId="trial" view={result} />);
  assert.ok(screen.getByText("综合评价"));
  assert.ok(screen.getByText("待人工判断"));
  assert.ok(screen.getByText(result.reasons[0]));
  const { sectionsWordHtml } = require("@/components/result-view/AuthorResult");
  const html = sectionsWordHtml(result);
  assert.ok(html.includes("综合评价：</b>待人工判断"));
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

test("a written result exports as a Word document of what is shown", async () => {
  render(<AuthorResult runId="run-1" view={written()} />);
  fireEvent.click(screen.getByRole("button", { name: "导出 Word" }));
  assert.deepEqual(downloads.map(d => [d.name, d.blob.type]), [["结果.doc", "application/msword"]]);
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
  render(<AuthorResult runId="run-1" view={record} />);
  fireEvent.click(screen.getByRole("button", { name: "导出 Word" }));
  const recordHtml = await downloads[0].blob.text();
  assert.match(recordHtml, /出处：病历事实：入院后行胃镜检查（病历原文：2026-10-01 胃镜：慢性非萎缩性胃炎）/);
  cleanup();
  render(<AuthorResult runId="run-1" view={view()} />);
  assert.equal(screen.queryByRole("button", { name: "导出 Word" }), null, "a table result exports as Excel elsewhere");
});

test("a manual result shows the platform state once and keeps the arranged conclusion beside it", () => {
  render(<AuthorResult runId="run-1" view={view()} />);
  const box = screen.getByTestId("author-result");
  assert.equal((box.textContent!.match(/待人工判断/g) || []).length, 1);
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
  assert.ok(screen.getByText('unknown_warning').closest('details'));
});


test("a report keeps prose and tables intact and collects manual reasons after its last section and in Word", () => {
  const report = written();
  report.sections[0].unverified = true;
  report.sections[0].text = "| 方面 | 评价 |\n|---|---|\n| 有效性 | 合理 |";
  report.sections.push({ key: "s2", title: "总结", text: "最后一段原文", sources: [], unverified: false });
  report.attention = [{text: '申诉理由：未能找到对应的已核实原文，请人工核对。', sources: ['unverified'], group: 'manual'}];
  const box = render(<AuthorResult runId="run-1" view={report} />);
  const footer = box.getByRole("region", { name: "需人工核实" });
  const body = box.getByText(report.sections[0].text, { exact: true, normalizer: (s: string) => s });
  assert.equal(body.textContent, report.sections[0].text);
  assert.ok(body.closest("section")!.querySelector("h3")!.parentElement!.textContent!.includes("待人工判断"));
  assert.ok(box.getByText("最后一段原文").compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING);
  assert.ok(footer.textContent!.includes("申诉理由：未能找到对应的已核实原文，请人工核对。"));
  const { sectionsWordHtml } = require("./AuthorResult");
  const html = sectionsWordHtml(report);
  assert.ok(html.indexOf("需人工核实") > html.indexOf("最后一段原文"));
  assert.ok(html.includes("申诉理由 · 待人工判断"));
});

test("source chips number distinct originals and hide empty blocks while edit controls remain focusable", () => {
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
  assert.equal(first.textContent, '1'); assert.equal(second.textContent, '2');
  assert.equal(second.title, '病历原文 · 第2页');
  fireEvent.click(second);
  assert.ok(within(screen.getByRole('complementary', {name: '出处'})).getByText('第二处'));
  for (const name of ['改这一格', '改结论']) {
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
  assert.equal(screen.getAllByRole('button', {name: '指南.pdf 第6页'}).length, 2);
  assert.ok(text.includes('（出处未核实）'));
  assert.ok(text.includes('【出处：见说明书第3页】'));
});

test("text floor reasons are shown in a separate manual review footer", () => {
  const { EvidenceFloorPanel } = require("@/components/skill-run/EvidenceFloorPanel");
  const box = render(<><p>表格后的最后一段</p><EvidenceFloorPanel value={{ findings: [
    { conclusion: "有效性", verdict: "已核对依据", gap_reasons: [] },
    { conclusion: "安全性", verdict: "需人工", gap_reasons: ["basis_missing"], review_reasons: ["缺少原文依据"] }
  ] }} /></>);
  const footer = box.getByRole("region", { name: "需人工核实" });
  assert.ok(footer.textContent!.includes("待人工判断 · 安全性"));
  assert.ok(footer.textContent!.includes("缺少原文依据"));
  assert.equal(footer.textContent!.includes("有效性"), false);
});
