import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,HTMLInputElement:dom.window.HTMLInputElement,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
Object.defineProperty(window,'confirm',{value:()=>true,configurable:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let retries=0;
let failedReruns=0;
let itemReport: Record<string, unknown> | null = null;
let itemsOverride: Record<string, unknown>[] | null = null;
let parentStatus = 'success';
const items=()=>itemsOverride || [{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',
 result:itemReport ? {findings:[],check_items_report:itemReport} : {verdict:'待核对',check_runner_report:{completion:{technical_incomplete:true}},findings:[{check_label:'检查一',verdict:'待核对',reason:'部分结果',basis_text:'原文一'}]},tool_calls:[],deliveries:[]}];
// The batch table reads one row per object from the result view; rows mirror the same synthetic objects.
function display(item:any){const run=item.execution_status || item.status;return ['pending','queued','running'].includes(run) ? '运行中' : run==='success' ? item.result?.verdict : '没查成';}
function resultView(){
 const rows=items().map((item:any)=>({item_index:item.item_index,label:item.group_key,child_run_id:null,state:display(item)==='运行中'?'running':display(item)==='没查成'?'not_checked':'legacy',bucket:display(item)==='合理'?'clear':'not_finished',display:display(item),
   summary:(item.result?.findings || []).map((f:any)=>f.reason).join('；'),view:null}));
 const counts:Record<string,number>={problem:0,manual:0,not_finished:0,clear:0};for(const row of rows) counts[row.bucket]++;
 return {schema:'result_view/v1',source:'batch',run_id:'run',total:rows.length,counts,filtered:rows.length,offset:0,rows,shape:null,unfinished:rows.some(r=>r.display==='运行中')};
}
mock('@/lib/api', {getTableReviewSummary:async()=>({status:parentStatus,can_continue:parentStatus!=='running' && items().some((i:any)=>(i.execution_status || i.status)!=='success'),owner_user_id:'owner',counts:{total:1,technical_failures:1},items:items().map((i:any)=>({...i,retry_available:parentStatus!=='running' && (i.execution_status || i.status)!=='success'}))}),
 getResultViewItems:async()=>resultView(),
 continueBatchCheck:async()=>{retries++;},rerunFailedTableGroups:async()=>{failedReruns++;},downloadTableReview:async()=>new Blob(),cancelSkillRun:async()=>({})});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'member'}}),canExecuteOwnedRun:()=>true});
const {render,fireEvent,waitFor,cleanup,screen,within}=require('@testing-library/react');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
// Clicking an object's row opens its full report in the side sheet.
async function openObject(label:string){fireEvent.click(screen.getByText(label));return await screen.findByRole('dialog');}
void(async()=>{
 const view=render(<UserTableReviewSummary runId="run1"/>);
 await waitFor(()=>assert.ok(view.getByRole('region',{name:'汇总报告'})));
 assert.equal(view.getAllByRole('button',{name:'导出全部明细 Excel'}).length,1);
 await waitFor(()=>assert.ok(view.getByRole('button',{name:/补跑没查完的/})));
 await waitFor(()=>assert.ok(view.getByRole('button',{name:'没查完 1'})));
 assert.match(view.container.textContent || '',/1 份：问题 0、需核对 0、没查完 1、没问题 0/);
 fireEvent.click(view.getByRole('button',{name:/补跑没查完的/}));
 await waitFor(()=>assert.equal(failedReruns,1));
 const report=(await openObject('组1')).textContent || '';
 assert.match(report,/部分结果/);
 assert.match(report,/检查一/);
 assert.match(report,/原文一/);
 assert.doesNotMatch(document.body.textContent || '',/check_label|basis_text|not_checked/);
 cleanup(); console.log('Partial report remains visible and failed object is retryable');
  itemReport={schema_version:'check_items/v1',clinical_review_status:'pending',
    completion:{status:'partial',expected_pairs:2,addressed_pairs:2,resolved_pairs:1,model_submitted_pairs:2,host_missing_pairs:0,stop_reason:null,counts:{no_concern:1,not_checked:1}},
    items:(['no_concern','not_checked'] as const).map(code=>({object_id:code,check_id:'check',object_name:code==='no_concern'?'正常明细不展开':'未查成对象',check_label:'检查项',conclusion_code:code,
      conclusion:'请核对',reason:'合成原因',recommendation:'请核对',basis:[],basis_status:{object_original:'not_found',reference_original:'not_found'},evidence_floor_verdict:'需人工',gap_reasons:[],clinical_review_status:'pending'}))};
  render(<UserTableReviewSummary runId="run-items"/>);
  await waitFor(()=>assert.ok(screen.getByText('组1')));
  const itemsSheet=await openObject('组1');
  await waitFor(()=>assert.ok(within(itemsSheet).getByRole('region',{name:'逐项检查结果'})));
  assert.ok(within(itemsSheet).getByText(/未查成对象/));assert.equal(within(itemsSheet).queryByText(/正常明细不展开/),null);
  assert.match(itemsSheet.textContent || '',/未见可疑 1 项/);
  cleanup();console.log('Batch summary preserves check_items report and shows normal counts only: passed');
  // A finished parent can still owe queued objects; they rerun until the third attempt.
  parentStatus='failed';itemReport=null;
  itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'合理',execution_status:'success',attempt:1,result:{verdict:'合理',findings:[]},tool_calls:[],deliveries:[]},
    {item_index:1,group_key:'组2',row_indices:[3],status:'pending',execution_status:'pending',attempt:0,tool_calls:[],deliveries:[]}];
  const queued=render(<UserTableReviewSummary runId="run-queued"/>);
  await waitFor(()=>assert.ok(queued.getByRole('button',{name:/补跑没查完的/})));
  await waitFor(()=>assert.ok(queued.getByRole('button',{name:'没查完 1'})));
  assert.match(queued.container.textContent || '',/2 份：问题 0、需核对 0、没查完 1、没问题 1/);
  fireEvent.click(queued.getByRole('button',{name:/补跑没查完的/}));
  await waitFor(()=>assert.equal(failedReruns,2));
  cleanup();
  itemsOverride=[{...itemsOverride[1],execution_status:'failed',status:'technical_failures',attempt:3}];
  const exhausted=render(<UserTableReviewSummary runId="run-exhausted"/>);
  await waitFor(()=>assert.ok(exhausted.getByRole('button',{name:'没查完 1'})));
  assert.equal((exhausted.getByRole('button',{name:/补跑没查完的/}) as HTMLButtonElement).disabled,false);
  // Exhausted failures can still be re-reviewed on their own, after a confirm that keeps successes.
  const prompts:string[]=[];let answer=false;
  Object.defineProperty(dom.window,'confirm',{value:(text:string)=>{prompts.push(text);return answer;},configurable:true});
  fireEvent.click(exhausted.getByRole('button',{name:/补跑没查完的/}));
  assert.equal(failedReruns,2);assert.match(prompts[0],/1 份未完成的检查/);assert.match(prompts[0],/旧运行和结果保留/);
  answer=true;fireEvent.click(exhausted.getByRole('button',{name:/补跑没查完的/}));
  await waitFor(()=>assert.equal(failedReruns,3));
  cleanup();console.log('Queued objects of a finished parent are rerunnable; exhausted objects are not: passed');
  // No failed group, or a batch still running: no failed-only rerun.
  itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'合理',execution_status:'success',attempt:1,result:{verdict:'合理',findings:[]},tool_calls:[],deliveries:[]}];
  const clean=render(<UserTableReviewSummary runId="run-clean"/>);
  await waitFor(()=>assert.ok(clean.getByRole('button',{name:'没问题 1'})));
  assert.ok(clean.getByRole('button',{name:'没问题 1'}));
  assert.equal((clean.getByRole('button',{name:/补跑没查完的/}) as HTMLButtonElement).disabled,true);cleanup();
  parentStatus='running';itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',attempt:3,tool_calls:[],deliveries:[]}];
  const running=render(<UserTableReviewSummary runId="run-running"/>);
  await waitFor(()=>assert.ok(running.getByRole('button',{name:'停止'})));
  assert.equal((running.getByRole('button',{name:/补跑没查完的/}) as HTMLButtonElement).disabled,true);cleanup();
  console.log('Failed-only rerun shows only for a finished batch with failed groups and asks first: passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
