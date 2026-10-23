import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const itemReads: number[] = [];
// The list carries headers only (as the real summary endpoint does); the report arrives per object.
mock('@/lib/api', {getTableReviewSummary:async()=>({status:'success',owner_user_id:'owner',counts:{total:1,不合理:1},
  items:[{item_index:0,group_key:'组1',row_indices:[2,3],status:'不合理',execution_status:'success',attempt:1,verdict:'不合理',child_run:{run_id:'child',skill_id:'s',skill_version_id:'v'}}]}),
  getTableReviewItem:async(_run:string,index:number)=>{itemReads.push(index);return {item_index:0,group_key:'组1',row_indices:[2,3],status:'不合理',execution_status:'success',
    result:{verdict:'不合理',findings:[{check_label:'疗程',verdict:'不合理',reason:'合成疗程原因',basis_text:'原文'}]},tool_calls:[],deliveries:[]};},
  continueBatchCheck:async()=>undefined,rerunFailedTableGroups:async()=>undefined,downloadTableReview:async()=>new Blob(),cancelSkillRun:async()=>({})});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'member'}}),canExecuteOwnedRun:()=>true});
const {render,waitFor,cleanup}=require('@testing-library/react');
const {act}=require('react');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
void(async()=>{
  const view=render(<UserTableReviewSummary runId="run1"/>);
  await waitFor(()=>assert.match(view.container.textContent || '',/1\. 组1 · 原行 2,3 · 不合理/));
  assert.match(view.container.textContent || '',/不合理 1/);
  assert.deepEqual(itemReads,[]);
  assert.doesNotMatch(view.container.textContent || '',/合成疗程原因/);
  const details=view.container.querySelector('details') as HTMLDetailsElement;
  await act(async()=>{ details.open=true; details.dispatchEvent(new dom.window.Event('toggle')); });
  await waitFor(()=>assert.match(view.container.textContent || '',/合成疗程原因/));
  assert.deepEqual(itemReads,[0]);
  cleanup(); console.log('Table review list loads headers only and fetches one object report when opened: passed');
})().catch(error=>{console.error(error);process.exit(1);});
