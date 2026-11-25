import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/',pretendToBeVisual:true});
for (const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
Object.assign(globalThis,{requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
function mock(path:string,exports:object) { const id=require.resolve(path); require.cache[id]={id,filename:id,loaded:true,exports} as never; }
mock('@/components/knowledge-sources/KnowledgeSourcePreviewDialog',{KnowledgeSourcePreviewDialog:({open,sourceRef}:any)=>open ? <p>授权原文 {sourceRef}</p> : null});
const {render,fireEvent,cleanup}=require('@testing-library/react');
const {CheckRunnerReport}=require('./CheckRunnerReport');
const report = {
 schema_version:'check_runner/v1', kind:'object', binding:{run_id:'run1',table_ref:{file_id:'file1',file_hash:'hash1',sheet:'表1',row_indices:[2]}},
 group:{label:'组1'}, checks:[{check_id:'c1',label:'检查一'}],
 units:[{unit_id:'u1',text:'名称一',scope_ids:['s1'],status:'decided',reason_label:'纳入',reason:'在范围内',source:{file_id:'file1',file_hash:'hash1',sheet:'表1',row:2}}],
 cells:[{check_id:'c1',target_id:'u1',target_label:'名称一',code:'manual_required',code_label:'需人工',explanation:'【待人工核对】请核对',gap:'source_unresolved',gap_label:'出处未对上',unit_ids:['u1'],basis_ids:['b1'],pair_ids:[]}],
 basis:[{basis_id:'b1',title:'资料一〔匹配说明〕',text:'实际交付正文',source_ref:'ref1',locator:{provider:'skill_kb'},page_no:1}],
 basis_gap_details:[{module_label:'资料模块一',unit_id:'u1',reason_label:'其他原因',reason_code:'future_reason'}], pairs:[], completion:{technical_incomplete:false}
};
const view=render(<CheckRunnerReport report={report}/>);
assert.ok(view.getByRole('tab',{name:'报告'}));
assert.match(view.container.textContent || '',/请核对/);
assert.doesNotMatch(view.container.textContent || '',/【待人工核对】/);
fireEvent.mouseDown(view.getByRole('tab',{name:'核查清单'}),{button:0,ctrlKey:false});
assert.ok(view.getByRole('table'));
assert.doesNotMatch(view.container.textContent || '',/【待人工核对】/);
assert.equal(report.cells[0].explanation,'【待人工核对】请核对');
assert.match(view.container.textContent || '',/其他原因.*future_reason/);
fireEvent.click(view.getByText('查看出处'));
assert.match(view.container.textContent || '',/资料一〔匹配说明〕/);
assert.match(view.container.textContent || '',/实际交付正文/);
assert.match(view.container.textContent || '',/表1.*第2行/);
assert.match(view.container.textContent || '',/未能找到对应原文，请人工核对/);
fireEvent.click(view.getByRole('button',{name:'查看更多原文'}));
assert.match(view.container.textContent || '',/授权原文 ref1/);
cleanup();
const changed=structuredClone(report); changed.units[0].source.file_hash='other';
const invalid=render(<CheckRunnerReport report={changed}/>);
fireEvent.click(invalid.getByText('查看出处'));
assert.match(invalid.container.textContent || '',/原表行未对上/);
assert.doesNotMatch(invalid.container.textContent || '',/表1 · 第2行/);
cleanup();
const longLabel='一'.repeat(60);
const long=structuredClone(report); long.cells[0].target_label=longLabel;
const shortened=render(<CheckRunnerReport report={long}/>);
assert.ok(shortened.getByTitle(longLabel), 'the full object text stays available as a tooltip');
assert.doesNotMatch(shortened.container.textContent || '', new RegExp(longLabel));
assert.match(shortened.container.textContent || '', /一{40}…/);
cleanup();
const split = {...structuredClone(report),
 units: report.units.map(u=>({...u, source:{...u.source,item_index:1,quote:u.text}})),
 completion:{technical_incomplete:false,item_split:{column:'清单',accepted:1,discarded:2,reason:null}}};
const splitView=render(<CheckRunnerReport report={split}/>);
fireEvent.click(splitView.getByText('查看出处'));
assert.match(splitView.container.textContent || '',/第2行 · 识别出的第 1 条/);
assert.match(splitView.container.textContent || '',/识别出 1 条，丢弃 2 条/);
cleanup();
console.log('Check runner report: tabs, saved text, host gap labels, authorized original, source mismatch, long labels and split provenance passed');
