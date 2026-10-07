import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { CheckItemsReportValue } from "./CheckItemsReport";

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
const report: CheckItemsReportValue = {
  schema_version: 'check_items/v1', record_reading_contract:'bound_document_items_v1',
  encounter_ref:{encounter_id:'e',version_id:'v'}, clinical_review_status:'pending_pharmacist_review',
  completion:{status:'partial',expected_pairs:3,addressed_pairs:3,resolved_pairs:1,model_submitted_pairs:2,host_missing_pairs:1,stop_reason:'max_steps',
    counts:{manual_required:1,not_applicable:1,not_checked:1}},
  items:[{object_id:'o1',check_id:'selection',object_name:'合成药',check_label:'品种选择',conclusion_code:'manual_required',
    conclusion:'需人工核查',proposed_conclusion:'合成品种问题',proposed_conclusion_code:'issue',reason:'规范不足，原问题待核',recommendation:'请药师审核',
    basis:[{source_ref:'record',role:'object_original',quote:'合成对象原文',excerpt:'合成对象原文',page_no:1,unit_id:'u',original_page_url:'/synthetic'}],
    basis_status:{object_original:'verified',reference_original:'not_found'},evidence_floor_verdict:'需人工',gap_reasons:['reference_original_basis_missing'],
    clinical_review_status:'pending_pharmacist_review'},
    {object_id:'o2',check_id:'selection',object_name:'合成范围外药',check_label:'品种选择',conclusion_code:'not_applicable',conclusion:'非目标范围，本检查不适用',
    reason:'合成对象不在本需求范围',recommendation:'',basis:[],basis_status:{object_original:'verified',reference_original:'not_required'},
    evidence_floor_verdict:'已核对依据',gap_reasons:[],clinical_review_status:'pending_pharmacist_review'},
    {object_id:'o3',check_id:'selection',object_name:'合成漏项',check_label:'品种选择',conclusion_code:'not_checked',conclusion:'未检查',reason:'模型未提交该项结果',
    recommendation:'继续读取并检查',basis:[],basis_status:{object_original:'not_found',reference_original:'not_found'},evidence_floor_verdict:'需人工',
    gap_reasons:['result_not_submitted'],clinical_review_status:'pending_pharmacist_review'}]
};
const view=render(<PatientRecordReport report={report}/>);
assert.ok(view.getByRole('region',{name:'逐项检查结果'}));
assert.match(view.container.textContent,/待核原判断：合成品种问题/);
assert.match(view.container.textContent,/病历对象原文/);
assert.match(view.container.textContent,/规范资料依据：未找到/);
assert.match(view.container.textContent,/本检查不适用/);
assert.match(view.container.textContent,/模型未提交该项结果/);
assert.match(view.container.textContent,/已交代 3\/3 组合/);
assert.match(view.container.textContent,/需人工 1 项/);
assert.match(view.container.textContent,/宿主补缺 1/);
assert.doesNotMatch(view.container.textContent,/已阻断/);
cleanup();
const result=render(<RunResultRenderer detail={{run_id:'run',status:'success',runner_scope:'general',events:[],
  analysis_result:{output:'文本回退',output_object:report}} as any}/>);
assert.ok(result.getByRole('region',{name:'逐项检查结果'}));
assert.match(result.container.textContent,/待核原判断：合成品种问题/);
cleanup();
console.log('check_items report and result union passed');
