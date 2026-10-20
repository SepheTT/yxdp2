import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let retries=0;
let failedReruns=0;
let itemReport: Record<string, unknown> | null = null;
let itemsOverride: Record<string, unknown>[] | null = null;
let parentStatus = 'success';
mock('@/lib/api', {getTableReviewSummary:async()=>({status:parentStatus,owner_user_id:'owner',counts:{total:1,technical_failures:1},
 items:itemsOverride || [{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',
 result:itemReport ? {findings:[],check_items_report:itemReport} : {verdict:'待核对',check_runner_report:{completion:{technical_incomplete:true}},findings:[{check_label:'检查一',verdict:'待核对',reason:'部分结果',basis_text:'原文一'}]},tool_calls:[],deliveries:[]}]}),
 continueBatchCheck:async()=>{retries++;},rerunFailedTableGroups:async()=>{failedReruns++;},downloadTableReview:async()=>new Blob(),cancelSkillRun:async()=>({})});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'member'}}),canExecuteOwnedRun:()=>true});
const {render,fireEvent,waitFor,cleanup}=require('@testing-library/react');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
void(async()=>{
 const view=render(<UserTableReviewSummary runId="run1"/>);
 await waitFor(()=>assert.ok(view.getByRole('button',{name:'重跑未完成对象'})));
 assert.match(view.container.textContent || '',/已完成 0 \/ 1 个对象/);
 assert.match(view.container.textContent || '',/技术失败 1/);
 assert.match(view.container.textContent || '',/部分结果/);
 assert.match(view.container.textContent || '',/检查一/);
 assert.match(view.container.textContent || '',/原文一/);
 assert.doesNotMatch(view.container.textContent || '',/check_label|basis_text|not_checked/);
 fireEvent.click(view.getByRole('button',{name:'重跑未完成对象'}));
 await waitFor(()=>assert.equal(retries,1));
 cleanup(); console.log('Partial report remains visible and failed object is retryable');
  itemReport={schema_version:'check_items/v1',clinical_review_status:'pending',
    completion:{status:'partial',expected_pairs:2,addressed_pairs:2,resolved_pairs:1,model_submitted_pairs:2,host_missing_pairs:0,stop_reason:null,counts:{no_concern:1,not_checked:1}},
    items:(['no_concern','not_checked'] as const).map(code=>({object_id:code,check_id:'check',object_name:code==='no_concern'?'正常明细不展开':'未查成对象',check_label:'检查项',conclusion_code:code,
      conclusion:'请核对',reason:'合成原因',recommendation:'请核对',basis:[],basis_status:{object_original:'not_found',reference_original:'not_found'},evidence_floor_verdict:'需人工',gap_reasons:[],clinical_review_status:'pending'}))};
  const items=render(<UserTableReviewSummary runId="run-items"/>);
  await waitFor(()=>assert.ok(items.getByRole('region',{name:'逐项检查结果'})));
  assert.ok(items.getByText(/未查成对象/));assert.equal(items.queryByText(/正常明细不展开/),null);
  assert.match(items.container.textContent || '',/未见可疑 1 项/);
  cleanup();console.log('Batch summary preserves check_items report and shows normal counts only: passed');
  // A finished parent can still owe queued objects; they rerun until the third attempt.
  parentStatus='failed';itemReport=null;
  itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'合理',execution_status:'success',attempt:1,result:{verdict:'合理',findings:[]},tool_calls:[],deliveries:[]},
    {item_index:1,group_key:'组2',row_indices:[3],status:'pending',execution_status:'pending',attempt:0,tool_calls:[],deliveries:[]}];
  const queued=render(<UserTableReviewSummary runId="run-queued"/>);
  await waitFor(()=>assert.ok(queued.getByRole('button',{name:'重跑未完成对象'})));
  assert.match(queued.container.textContent || '',/排队中 1/);
  fireEvent.click(queued.getByRole('button',{name:'重跑未完成对象'}));
  await waitFor(()=>assert.equal(retries,2));
  cleanup();
  itemsOverride=[{...itemsOverride[1],execution_status:'failed',status:'technical_failures',attempt:3}];
  const exhausted=render(<UserTableReviewSummary runId="run-exhausted"/>);
  await waitFor(()=>assert.match(exhausted.container.textContent || '',/技术失败 1/));
  assert.equal(exhausted.queryByRole('button',{name:'重跑未完成对象'}),null);
  // Exhausted failures can still be re-reviewed on their own, after a confirm that keeps successes.
  const prompts:string[]=[];let answer=false;
  Object.defineProperty(dom.window,'confirm',{value:(text:string)=>{prompts.push(text);return answer;},configurable:true});
  fireEvent.click(exhausted.getByRole('button',{name:'只重审失败组（1 组）'}));
  assert.equal(failedReruns,0);assert.match(prompts[0],/1 个失败组/);assert.match(prompts[0],/已成功的组保留原结果/);
  answer=true;fireEvent.click(exhausted.getByRole('button',{name:'只重审失败组（1 组）'}));
  await waitFor(()=>assert.equal(failedReruns,1));
  cleanup();console.log('Queued objects of a finished parent are rerunnable; exhausted objects are not: passed');
  // No failed group, or a batch still running: no failed-only rerun.
  itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'合理',execution_status:'success',attempt:1,result:{verdict:'合理',findings:[]},tool_calls:[],deliveries:[]}];
  const clean=render(<UserTableReviewSummary runId="run-clean"/>);
  await waitFor(()=>assert.match(clean.container.textContent || '',/已完成 1 \/ 1 个对象/));
  assert.equal(clean.queryByRole('button',{name:/只重审失败组/}),null);cleanup();
  parentStatus='running';itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',attempt:3,tool_calls:[],deliveries:[]}];
  const running=render(<UserTableReviewSummary runId="run-running"/>);
  await waitFor(()=>assert.ok(running.getByRole('button',{name:'停止审核'})));
  assert.equal(running.queryByRole('button',{name:/只重审失败组/}),null);cleanup();
  console.log('Failed-only rerun shows only for a finished batch with failed groups and asks first: passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
