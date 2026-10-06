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

// Both persisted formats remain visible, after issues, without issue numbers.
const view = render(<PatientRecordReport report={report} />);
const notes = view.getByRole("region", { name: "说明" });
assert.equal(notes.querySelectorAll("li").length, 2);
assert.match(notes.textContent, /缺少体重\n请核对原文（引用的病历内容未核实到原文）/);
assert.match(notes.textContent, /旧说明 【未核实】；旧推理/);
assert.doesNotMatch(notes.textContent, /问题 I|问题 1/);
assert.equal(view.container.querySelectorAll('[id^="patient-record-issue-"]').length, 1);
assert.ok(view.getByRole("region", { name: "模型分析（待药师审核）" })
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
console.log("Patient report notes DOM: 6 cases passed (formats/order/numbering, absent/empty/blank, note-only, result entry)");
