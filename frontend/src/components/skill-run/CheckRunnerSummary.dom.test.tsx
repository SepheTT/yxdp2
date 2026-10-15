import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const {render,cleanup,fireEvent}=require('@testing-library/react');
const {CheckRunnerSummary}=require('./CheckRunnerSummary');
const summary={rows:{total:8,included:2,reference:1,unassigned:1,scope_pending:1,unchecked:3},
 cells:{expected:2,judged:1,manual_required:0,not_checked:1,technical_incomplete:1},
 pending_scope:{objects:4,rows:4},zero_cell_objects:1,source_unresolved:1,status:'partial',
 pairs:{total:5,counts:{hit:1,not_listed:1,unmapped:1,out_of_library:1,db_unavailable:1},sources:['资料集一 · 许可一 · v1']},
 row_details:[{item_index:0,row:2,category:'unassigned',reason:'缺少分组号'}],trial_status:null};
const view=render(<CheckRunnerSummary summary={summary}/>);
const text=view.container.textContent || '';
assert.match(text,/共 8 行.*纳入检查 2.*作参考 1.*没归属 1.*没判出来 1.*尚未检查 3/);
assert.match(text,/应查 2 格.*已判断 1.*需人工 0.*未检查 1.*技术未完成 1/);
assert.match(text,/每个结论都能点开看原表哪一行、依据哪段原文.*1 条.*待人工核对/);
assert.match(text,/核对 5 对.*命中 1.*已查未收录 1.*名称未映射 1.*库内无此条目 1/);
assert.match(text,/资料集一 · 许可一 · v1/);
assert.match(text,/对照库未接入 1/);
assert.match(text,/无需检查的组 1 个/);
assert.match(text,/尚待范围判断.*4 个对象.*4 行/);
assert.match(text,/这个能力还没用样例试做过，首次使用请核对结果/);
fireEvent.click(view.getAllByText('查看')[0]);
assert.match(view.container.textContent || '',/缺少分组号/);
cleanup();
for(const label of ['列过清单','试填完成']) {
 const tested=render(<CheckRunnerSummary summary={{...summary,trial_status:{label}}}/>);
 assert.match(tested.container.textContent || '',new RegExp(label));
 assert.doesNotMatch(tested.container.textContent || '',/还没用样例试做过/);
 cleanup();
}
console.log('Check runner summary: guarantees, details, pair source, pending range and trial states passed');
