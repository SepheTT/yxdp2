import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import type { CheckItemsReportValue } from './CheckItemsReport';
import type { SkillBrief } from '@/lib/api';
const dom=new JSDOM('<html><body></body></html>',{url:'http://127.0.0.1/'});
for (const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,
 HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,
 localStorage:dom.window.localStorage,sessionStorage:dom.window.sessionStorage,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)}))
 Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true,React});
const {render,cleanup,fireEvent}=require('@testing-library/react');
const {RunResultRenderer}=require('./RunResultRenderer');
const {SkillBriefReview}=require('../skill-studio/authoring/SkillBriefReview');
const report:CheckItemsReportValue={schema_version:'check_items/v1',table_review_contract:'frozen_table_items_v1',
 table_ref:{file_id:'input-file',sheet:'合成原表',row_indices:[2,3],source_type:'spreadsheet'},overall_verdict:'需人工',
 clinical_review_status:'pending_pharmacist_review',completion:{status:'partial',expected_pairs:2,addressed_pairs:2,resolved_pairs:1,
 model_submitted_pairs:1,host_missing_pairs:1,stop_reason:null,counts:{no_concern:1,not_checked:1}},
 items:[{object_id:'one',object_name:'合成对象',check_id:'dup',check_label:'重复检查',conclusion_code:'no_concern',conclusion:'未发现重复',
 reason:'按清单核对',recommendation:'',basis:[{source_ref:'table-ref',quote:'药名：合成药；剂量：10mg',excerpt:'药名：合成药；剂量：10mg',
 role:'object_original',document_name:'合成原表'}],basis_status:{object_original:'verified',reference_original:'not_required'},
 evidence_floor_verdict:'已核对依据',gap_reasons:[],clinical_review_status:'pending_pharmacist_review'},
 {object_id:'one',object_name:'合成对象',check_id:'dose',check_label:'剂量检查',conclusion_code:'not_checked',conclusion:'未检查',reason:'模型未提交该项结果',
 recommendation:'继续检查',basis:[],basis_status:{object_original:'not_found',reference_original:'not_required'},evidence_floor_verdict:'需人工',
 gap_reasons:['result_not_submitted'],clinical_review_status:'pending_pharmacist_review'}]};
const single=render(<RunResultRenderer detail={{run_id:'run',status:'success',runner_scope:'general',events:[],
 analysis_result:{output:'总体结论：合理，正文不应参与展示判断',output_object:report}} as any}/>);
assert.match(single.container.textContent,/总体结论：需人工/);
assert.match(single.container.textContent,/表格对象原文/);
assert.match(single.container.textContent,/原行 2、3/);
assert.match(single.container.textContent,/宿主补缺 1/);
assert.match(single.container.textContent,/剂量检查/);
assert.doesNotMatch(single.container.textContent,/病案号未确认|病历对象原文|正文不应参与/);
cleanup();
const brief:SkillBrief={schema_version:'skill_brief_v1',revision:2,raw_text:'检查同类重复与剂量。输出Excel。',original_text:'检查同类重复与剂量。输出Excel。',
 raw_text_hash:'raw',content_hash:'hash',choices:{object:'table',source:'runtime',result:'json',multiple_steps:false},
 table_checks:[{check_id:'dup',label:'同类重复',instruction:'检查同类重复',source_quote:'检查同类重复与剂量。'},
 {check_id:'dose',label:'剂量',instruction:'检查剂量',source_quote:'检查同类重复与剂量。'}],points:[],notices:[],platform_gaps:[],
 route:{object_type:'skill',catalog_revision:'catalog',exact_entry_refs:[],binding_refs:[]}};
let saved:SkillBrief['table_checks'];
const card=render(<SkillBriefReview brief={brief} busy={false} onSave={async (_text:string,checks:SkillBrief['table_checks'])=>{saved=checks;}}
 onConfirm={()=>undefined} onChangePath={()=>undefined}/>);
assert.equal(card.getAllByLabelText(/检查说明/).length,2);
const toggles=card.getAllByLabelText('判“未发现问题”时也必须引用资料原文');
assert.equal(toggles[0].checked,false);assert.equal(toggles[1].checked,false);
fireEvent.click(toggles[1]);assert.equal(toggles[0].checked,false);assert.equal(toggles[1].checked,true);
fireEvent.change(card.getByLabelText('检查项 1'),{target:{value:'重复用药核查'}});
assert.equal(card.getByRole('button',{name:'确认这些要求并生成草稿'}).disabled,true);
fireEvent.click(card.getByRole('button',{name:'保存清单，重新核对'}));
assert.equal(saved?.[0].label,'重复用药核查');assert.equal(saved?.[0].check_id,'dup');
assert.deepEqual(saved?.[1].no_concern_basis_roles,['object_original','reference_original']);
fireEvent.click(toggles[1]);fireEvent.click(card.getByRole('button',{name:'保存清单，重新核对'}));
assert.deepEqual(saved?.[1].no_concern_basis_roles,['object_original']);
cleanup();
console.log('table items page projection and editable requirement checklist passed');
