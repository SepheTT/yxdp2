import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordReportValue } from "./PatientRecordReport";

const dom = new JSDOM("<html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, MutationObserver: dom.window.MutationObserver,
  localStorage: dom.window.localStorage, sessionStorage: dom.window.sessionStorage,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
const { render, cleanup, within } = require("@testing-library/react");
const { PatientRecordReport } = require("./PatientRecordReport");
const { RunResultRenderer } = require("./RunResultRenderer");
const status = { record_evidence_status: "partial", basis_status: "not_found",
  clinical_review_status: "pending_pharmacist_review" };
const issue = { ...status, issue_id: "I1", problem: "合成用药问题", trigger: "合成触发条件",
  reasoning: "合成推理", recommendation: "请药师核对", fact_ids: [], basis_refs: [], unreferenced_mentions: [] };
const report: PatientRecordReportValue = { ...status, encounter_ref: { encounter_id: "e", version_id: "v" },
  facts: [], issues: [issue], gaps: [], summary_notes: [
    { text: "缺少体重\n请核对原文", unverified_fact_ids: ["f1"] },
    { issue: { ...issue, problem: "旧说明 {fact:missing}", trigger: "", reasoning: "旧推理", recommendation: "" } },
    { text: "  " },
  ] };

// The reading notice text is built by the backend projection (reading_notice in
// patient_record_report_presentation.py, applied on every result read); the
// component shows it verbatim and no longer derives it from material_coverage.
const unread = render(<PatientRecordReport report={{ ...report, reading_notice: "未读取病历原文。预整理条目 3 条，本次交付 0 条，还有 3 条未交付。",
  material_coverage: { expected_count: 3, delivered_count: 0, pending_count: 3, question_scoped: true, original_read_count: 0 } }} />);
assert.match(unread.container.textContent, /未读取病历原文。预整理条目 3 条，本次交付 0 条，还有 3 条未交付。/);
assert.doesNotMatch(unread.container.textContent, /已全部读取/);
cleanup();
const noNotice = render(<PatientRecordReport report={{ ...report, material_coverage: {
  expected_count: 0, delivered_count: 0, pending_count: 0, question_scoped: true,
} }} />);
assert.doesNotMatch(noNotice.container.textContent, /病历条目：预先整理|已全部读取/);
cleanup();

// Model explanations are explicitly non-evidence; older and host gaps keep their labels.
const gaps = render(<PatientRecordReport report={{ ...report, gaps: [
  { code: 'record_evidence_missing', fact_ids: [], detail: '治疗开始时间', detail_origin: 'model', citation_eligible: false },
  { code: 'record_evidence_missing', fact_ids: [] },
  { code: 'basis_not_found', fact_ids: [], detail: '剂量依据', detail_origin: 'model', citation_eligible: false },
  { code: 'coverage_incomplete', fact_ids: [], detail: '宿主说明' },
] }} />);
assert.ok(gaps.getByText('信息缺口：病历未记载：治疗开始时间（回答自述，不能作为引用依据）'));
assert.ok(gaps.getByText('信息缺口：本次回答提示：病历中未找到所需记载，需人工核对'));
assert.ok(gaps.getByText('信息缺口：剂量依据（回答自述，不能作为引用依据）'));
assert.ok(gaps.getByText('信息缺口：宿主说明'));
cleanup();

// A run with no usable result shows no gap diagnostics (fact ids, internal codes); the page's one sentence says it.
const noResult = render(<PatientRecordReport report={{ ...report, gaps: [
  { code: 'coverage_incomplete', fact_ids: [], detail: '事实 f1 的病历原文引用未通过核对，已移除，需人工复核' },
  { code: 'record_evidence_missing', fact_ids: [], detail: '指定页原文未随首条交付，准备时有缺口（original_navigation_only、material_pending）' },
], result_completion: { state: 'incomplete', label: '未完成', coverage_known: false, expected: null, checked: 0, manual_count: 0,
  issue_count: 0, pending: [{ label: '本次运行', reason: '这次没能生成结果，请稍后重新运行', next_step: '重新运行' }], manual: [],
  stop_reasons: [], can_claim_clear: false, no_usable_result: true } }} />);
assert.doesNotMatch(noResult.container.textContent, /信息缺口|事实 f1|original_navigation_only|material_pending/);
cleanup();

// Both persisted formats remain visible, after issues, without issue numbers.
const view = render(<PatientRecordReport report={report} />);
const notes = view.getByRole("region", { name: "说明" });
assert.equal(notes.querySelectorAll("li").length, 2);
assert.match(notes.textContent, /缺少体重\n请核对原文（引用的病历内容未核实到原文）/);
assert.match(notes.textContent, /旧说明 【未核实】；旧推理/);
assert.doesNotMatch(notes.textContent, /问题 I|问题 1/);
assert.equal(view.container.querySelectorAll('[id^="patient-record-issue-"]').length, 1);
assert.ok(view.getByRole("region", { name: "发现的问题" })
  .compareDocumentPosition(notes) & dom.window.Node.DOCUMENT_POSITION_FOLLOWING);
cleanup();

// Absent, empty and blank notes all omit the section for older reports.
for (const summary_notes of [undefined, [], [{ text: " \n " }]]) {
  const empty = render(<PatientRecordReport report={{ ...report, summary_notes }} />);
  assert.equal(empty.queryByRole("region", { name: "说明" }), null);
  cleanup();
}

// A note-only report does not create a problem.
const noteOnly = render(<PatientRecordReport report={{ ...report, issues: [] }} />);
assert.ok(noteOnly.getByRole("region", { name: "说明" }));
assert.equal(noteOnly.container.querySelectorAll('[id^="patient-record-issue-"]').length, 0);
cleanup();

// The actual result entry point prefers the structured view and keeps its notes.
const result = render(<RunResultRenderer detail={{ run_id: "run", status: "success", runner_scope: "general", events: [],
  analysis_result: { patient_record_report: true, output: "后端文本回退",
    output_object: { ...report, summary_notes: [] }, patient_record_report_view: report } }} />);
assert.match(within(result.getByRole("region", { name: "说明" })).getAllByRole("listitem")[0].textContent,
  /缺少体重/);
assert.equal(result.queryByText("后端文本回退"), null);
cleanup();
const savedPolicy = "平台底线规则变化：缺少本次已核对依据的判断改为需人工。";
const textReport = render(<RunResultRenderer detail={{run_id:"text",status:"success",runner_scope:"general",events:[],
  analysis_result:{output:`病历分析报告\n\n合成结果仍保留。\n${savedPolicy}`}}} />);
assert.ok(textReport.getByText(/合成结果仍保留/));
assert.equal(textReport.queryByText(new RegExp(savedPolicy)),null);
cleanup();
console.log("Patient report notes DOM: 6 cases passed (formats/order/numbering, absent/empty/blank, note-only, result entry)");

// Persisted item reports are recognized by their own schema at the real result entry.
const itemReport = {schema_version: 'check_items/v1' as const, clinical_review_status: 'pending',
 completion: {status:'partial',expected_pairs:2,addressed_pairs:2,resolved_pairs:1,model_submitted_pairs:2,host_missing_pairs:0,stop_reason:null,counts:{no_concern:1,manual_required:1}},
 items: (['no_concern','manual_required'] as const).map(code => ({object_id:code,check_id:'check',object_name:code === 'no_concern' ? '正常对象不展开' : '需要人工的对象',check_label:'检查项',conclusion_code:code,
 conclusion:'请核对',reason:'合成原因',recommendation:'请药师核对',basis:[],basis_status:{object_original:'verified',reference_original:'not_found'},evidence_floor_verdict:'需人工',gap_reasons:[],clinical_review_status:'pending'}))};
const itemResult=render(<RunResultRenderer detail={{run_id:'items',status:'success',runner_scope:'general',events:[],
 analysis_result:{output:'文字回退不应显示',output_object:itemReport}}}/>);
assert.ok(itemResult.getByRole('table',{name:'本次检查的对象'}));
assert.ok(itemResult.getByRole('rowheader',{name:/需要人工的对象/}));
assert.ok(itemResult.getByRole('rowheader',{name:/正常对象不展开/}));
assert.equal(itemResult.queryByText('文字回退不应显示'),null);
cleanup();console.log('Persisted check_items report uses structured result entry: passed');
