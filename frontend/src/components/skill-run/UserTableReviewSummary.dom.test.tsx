import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let retries=0;
mock('@/lib/api', {getTableReviewSummary:async()=>({status:'success',owner_user_id:'owner',counts:{total:1,technical_failures:1},
 items:[{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',
 result:{verdict:'待核对',check_runner_report:{completion:{technical_incomplete:true}},findings:[{check_label:'检查一',verdict:'待核对',reason:'部分结果',basis_text:'原文一'}]},tool_calls:[],deliveries:[]}]}),
 continueBatchCheck:async()=>{retries++;},downloadTableReview:async()=>new Blob(),cancelSkillRun:async()=>({})});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'member'}}),canExecuteOwnedRun:()=>true});
const {render,fireEvent,waitFor,cleanup}=require('@testing-library/react');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
void(async()=>{
 const view=render(<UserTableReviewSummary runId="run1"/>);
 await waitFor(()=>assert.ok(view.getByRole('button',{name:'重跑失败对象'})));
 assert.match(view.container.textContent || '',/已完成 0 \/ 1 个对象/);
 assert.match(view.container.textContent || '',/技术失败 1/);
 assert.match(view.container.textContent || '',/部分结果/);
 assert.match(view.container.textContent || '',/检查一/);
 assert.match(view.container.textContent || '',/原文一/);
 assert.doesNotMatch(view.container.textContent || '',/check_label|basis_text|not_checked/);
 fireEvent.click(view.getByRole('button',{name:'重跑失败对象'}));
 await waitFor(()=>assert.equal(retries,1));
 cleanup(); console.log('Partial report remains visible and failed object is retryable');
})().catch(e=>{console.error(e);process.exitCode=1;});
