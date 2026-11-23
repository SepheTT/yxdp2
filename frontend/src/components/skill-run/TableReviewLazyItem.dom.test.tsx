import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const itemReads: number[] = [];
// The list carries headers only (as the real summary endpoint does); the report arrives per object.
mock('@/lib/api', {getTableReviewSummary:async()=>({status:'success',owner_user_id:'owner',counts:{total:1,不合理:1},
  items:[{item_index:0,group_key:'组1',row_indices:[2,3],status:'不合理',execution_status:'success',attempt:1,verdict:'不合理',child_run:{run_id:'child',skill_id:'s',skill_version_id:'v'}}]}),
  // The batch table row for the same object: label and verdict only.
  getResultViewItems:async()=>({schema:'result_view/v1',source:'batch',run_id:'run1',total:1,counts:{problem:1,manual:0,not_finished:0,clear:0},filtered:1,offset:0,
    rows:[{item_index:0,label:'组1',child_run_id:'child',bucket:'problem',state:'legacy',display:'不合理',view:null}],shape:null,unfinished:false}),
  getUnifiedSkillRunDetail:async(id:string)=>{itemReads.push(0);return {run_id:id,runner_scope:'general',status:'success',events:[],result_view_source:'legacy',analysis_result:{output:'合成疗程原因'}};},
  continueBatchCheck:async()=>undefined,rerunFailedTableGroups:async()=>undefined,downloadTableReview:async()=>new Blob(),cancelSkillRun:async()=>({})});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'member'}}),canExecuteOwnedRun:()=>true});
const {render,waitFor,cleanup,fireEvent,screen}=require('@testing-library/react');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
void(async()=>{
  const view=render(<UserTableReviewSummary runId="run1"/>);
  await waitFor(()=>assert.ok(view.getByText('组1')));
  const row=view.getByText('组1').closest('tr') as HTMLTableRowElement;
  assert.deepEqual(Array.from(row.cells).slice(0,3).map(cell=>cell.textContent),['组1','不合理','有问题']);
  assert.ok(view.getByRole('button',{name:'有问题 1'}));
  assert.deepEqual(itemReads,[]);
  assert.doesNotMatch(document.body.textContent || '',/合成疗程原因/);
  fireEvent.click(view.getByText('组1'));
  const sheet=await screen.findByRole('dialog');
  await waitFor(()=>assert.match(sheet.textContent || '',/这是旧版本的结果，已不再显示/));
  assert.ok(screen.getByRole('button',{name:'下载原始结果'}));
  assert.doesNotMatch(sheet.textContent || '',/合成疗程原因/);
  assert.deepEqual(itemReads,[0]);
  cleanup(); console.log('Table review list loads headers only; legacy drawer fetches authorized child for download: passed');
})().catch(error=>{console.error(error);process.exit(1);});
