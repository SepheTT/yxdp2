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
let confirmations = 0;
let authRole = 'member';
let ledger: Record<string, unknown> = {};
const reviewSaves: {runId: string; body: Record<string, unknown>}[] = [];
const reviews = (index?: number) => {
  if (index !== 4 && index !== 9) return {total:0,items:[]};
  return {total:1,pending_count:1,editable:true,report_hash:'hash-'+index,items:[{
    item_key:`table/${index}/items/0`,item_hash:'item-'+index,status:'pending',note:'',revision:index,title:'核对收费',history:[],
  }]};
};
const items=()=>itemsOverride || [{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',
 result:itemReport ? {findings:[],check_items_report:itemReport} : {verdict:'待核对',check_runner_report:{completion:{technical_incomplete:true}},findings:[{check_label:'检查一',verdict:'待核对',reason:'部分结果',basis_text:'原文一'}]},tool_calls:[],deliveries:[]}];
// The batch table reads one row per object from the result view; rows mirror the same synthetic objects.
function resultView(){
 const rows=items().map((item:any)=>{
    const status=item.execution_status || item.status;
    const running = parentStatus==='running' && ['pending','queued','running'].includes(status);
    const bucket = running ? 'running' : status==='success' ? item.result?.verdict==='有问题' ? 'problem' : 'completed' : 'not_finished';
    return {item_index:item.item_index,label:item.group_key,child_run_id:null,state:running?'running':status==='success'?'legacy':'not_checked',
      display_bucket:bucket,review_scope:'table_item',view:null};
 });
 const displayCounts:Record<string,number>={};for(const row of rows) displayCounts[row.display_bucket]=(displayCounts[row.display_bucket] || 0)+1;
 return {schema:'result_view/v1',source:'batch',run_id:'run',total:rows.length,display_counts:displayCounts,display_total:rows.length,
   filtered:rows.length,offset:0,rows,shape:null,unfinished:rows.some(r=>r.display_bucket==='running')};
}
const authorReport = (runId: string) => ({parent_run_id:runId,report_kind:'author',status:'done',can_confirm:true,can_generate:true});
mock('@/lib/api', {getTableReviewSummary:async()=>({status:parentStatus,can_continue:parentStatus!=='running' && items().some((i:any)=>(i.execution_status || i.status)!=='success'),owner_user_id:'owner',counts:{total:1,technical_failures:1},items:items().map((i:any)=>({...i,retry_available:parentStatus!=='running' && (i.execution_status || i.status)!=='success'})),...ledger}),
 getBatchReport:async(runId:string)=>runId==='run1'?authorReport(runId):{status:'not_supported',can_generate:false},
 confirmBatchReport:async(runId:string)=>{confirmations++;return {...authorReport(runId),confirmed:true};},
 getResultViewItems:async()=>resultView(),
 getItemReviews:async(_runId:string,index?:number)=>reviews(index),
 saveItemReview:async(runId:string,body:Record<string,unknown>)=>{reviewSaves.push({runId,body}); return reviews(body.item_index as number);},
 continueBatchCheck:async()=>{retries++;},rerunFailedTableGroups:async()=>{failedReruns++;},downloadTableReview:async()=>new Blob(),cancelSkillRun:async()=>({})});
const useAuth = () => ({user:{user_id:'owner',role:authRole}});
mock('@/lib/auth-context',{useAuth,useOptionalAuth:useAuth,canExecuteOwnedRun:()=>true});
const {render,fireEvent,waitFor,cleanup,screen,within}=require('@testing-library/react');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
// Clicking an object's row opens its full report in the side sheet.
async function openObject(label:string){fireEvent.click(screen.getByText(label));return await screen.findByRole('dialog');}
void(async()=>{
 const view=render(<UserTableReviewSummary runId="run1"/>);
 await waitFor(()=>assert.ok(view.getByRole('region',{name:'汇总报告'})));
 assert.equal(view.getAllByRole('button',{name:'导出全部明细 Excel'}).length,1);
 fireEvent.click(await view.findByRole('button',{name:'我已核对汇总与明细一致'}));
 assert.ok(await view.findByRole('button',{name:'已核对汇总与明细一致'}));
 assert.equal(confirmations,1);
 await waitFor(()=>assert.ok(view.getByRole('button',{name:/补跑未完成的/})));
 await waitFor(()=>assert.ok(view.getByRole('button',{name:'未完成 1'})));
 fireEvent.click(view.getByRole('button',{name:/补跑未完成的/}));
 await waitFor(()=>assert.equal(failedReruns,1));
 const report=(await openObject('组1')).textContent || '';
 assert.match(report,/部分结果/);
 assert.match(report,/检查一/);
 assert.match(report,/原文一/);
 assert.doesNotMatch(document.body.textContent || '',/check_label|basis_text|not_checked/);
 cleanup(); console.log('Partial report remains visible and failed object is retryable');
 const {item,report:checkReport}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
 const checked = item(1,'issue');
 checked.basis.push({role:'local_rule_original',source_ref:'frozen-rule',quote:'本院合成规则原文。',
  rule_id:'synthetic_rule_id',skill_version_id:'synthetic_rule_version'});
 itemReport = {...checkReport('success'),items:[checked]};
 for (const [role, technicalAccess] of [['member', true], ['admin', false], ['admin', true]] as const) {
  authRole = role;
  itemsOverride = items().map(item => ({...item, error_code:'synthetic_item_error',
    tool_calls:[{step:'synthetic_tool_step'}]}));
  render(<UserTableReviewSummary runId="run-technical" technicalAccess={technicalAccess}/>);
  await screen.findByText('组1');
  const dialog = await openObject('组1');
  const sheet = within(dialog);
  fireEvent.click(sheet.getByRole('button',{name:'本院规则原文'}));
  assert.ok(sheet.getByText('本院合成规则原文。'));
  if (role === 'admin' && technicalAccess) {
   fireEvent.click(sheet.getByText('技术详情（排查用）'));
   assert.ok(await sheet.findByText('技术失败：synthetic_item_error'));
   assert.ok(sheet.getByText(/synthetic_tool_step/));
   fireEvent.click(sheet.getByText('出处技术详情'));
   assert.ok(await sheet.findByText('synthetic_rule_id · 技能版本 synthetic_rule_version'));
  } else {
   assert.equal(sheet.queryByText('技术详情（排查用）'), null);
   assert.equal(sheet.queryByText('出处技术详情'),null);
   assert.doesNotMatch(dialog.textContent || '', /synthetic_item_error|synthetic_tool_step|synthetic_rule_id|synthetic_rule_version/);
  }
  cleanup();
 }
 authRole = 'member';
 itemsOverride = null;
  itemReport={schema_version:'check_items/v1',clinical_review_status:'pending',
    completion:{status:'partial',expected_pairs:2,addressed_pairs:2,resolved_pairs:1,model_submitted_pairs:2,host_missing_pairs:0,stop_reason:null,counts:{no_concern:1,not_checked:1}},
    items:(['no_concern','not_checked'] as const).map(code=>({object_id:code,check_id:'check',object_name:code==='no_concern'?'正常明细不展开':'未查成对象',check_label:'检查项',conclusion_code:code,
      conclusion:'请核对',reason:'合成原因',recommendation:'请核对',basis:[],basis_status:{object_original:'not_found',reference_original:'not_found'},evidence_floor_verdict:'需人工',gap_reasons:[],clinical_review_status:'pending'}))};
  render(<UserTableReviewSummary runId="run-items"/>);
  await waitFor(()=>assert.ok(screen.getByText('组1')));
  const itemsSheet=await openObject('组1');
  await waitFor(()=>assert.ok(within(itemsSheet).getByRole('table',{name:'本次检查的对象'})));
  assert.ok(within(itemsSheet).getByRole('rowheader',{name:/未查成对象/}));
  assert.ok(within(itemsSheet).getByRole('rowheader',{name:/正常明细不展开/}));
  assert.match(itemsSheet.textContent || '',/1 项未完成/);
  cleanup();console.log('Batch summary preserves check_items report and status-only normal rows: passed');
  // A finished parent can still owe queued objects; they rerun until the third attempt.
  parentStatus='failed';itemReport=null;
  itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'合理',execution_status:'success',attempt:1,result:{verdict:'合理',findings:[]},tool_calls:[],deliveries:[]},
    {item_index:1,group_key:'组2',row_indices:[3],status:'pending',execution_status:'pending',attempt:0,tool_calls:[],deliveries:[]}];
  const queued=render(<UserTableReviewSummary runId="run-queued"/>);
  await waitFor(()=>assert.ok(queued.getByRole('button',{name:/补跑未完成的/})));
  await waitFor(()=>assert.ok(queued.getByRole('button',{name:'未完成 1'})));
  assert.ok(queued.getByRole('button',{name:'已完成 1'}));
  fireEvent.click(queued.getByRole('button',{name:/补跑未完成的/}));
  await waitFor(()=>assert.equal(failedReruns,2));
  cleanup();
  itemsOverride=[{...itemsOverride[1],execution_status:'failed',status:'technical_failures',attempt:3}];
  const exhausted=render(<UserTableReviewSummary runId="run-exhausted"/>);
  await waitFor(()=>assert.ok(exhausted.getByRole('button',{name:'未完成 1'})));
  assert.equal((exhausted.getByRole('button',{name:/补跑未完成的/}) as HTMLButtonElement).disabled,false);
  // Exhausted failures can still be re-reviewed on their own, after a confirm that keeps successes.
  const prompts:string[]=[];let answer=false;
  Object.defineProperty(dom.window,'confirm',{value:(text:string)=>{prompts.push(text);return answer;},configurable:true});
  fireEvent.click(exhausted.getByRole('button',{name:/补跑未完成的/}));
  assert.equal(failedReruns,2);assert.match(prompts[0],/1 份未完成的检查/);assert.match(prompts[0],/旧运行和结果保留/);
  answer=true;fireEvent.click(exhausted.getByRole('button',{name:/补跑未完成的/}));
  await waitFor(()=>assert.equal(failedReruns,3));
  cleanup();console.log('Queued objects of a finished parent are rerunnable; exhausted objects are not: passed');
  // No failed group, or a batch still running: no failed-only rerun.
  itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'合理',execution_status:'success',attempt:1,result:{verdict:'合理',findings:[]},tool_calls:[],deliveries:[]}];
  const clean=render(<UserTableReviewSummary runId="run-clean"/>);
  await waitFor(()=>assert.ok(clean.getByRole('button',{name:'已完成 1'})));
  assert.equal(clean.queryByRole('button',{name:/补跑未完成的/}),null);cleanup();
  parentStatus='running';itemsOverride=[{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',attempt:3,tool_calls:[],deliveries:[]}];
  const running=render(<UserTableReviewSummary runId="run-running"/>);
  await waitFor(()=>assert.ok(running.getByRole('button',{name:'停止'})));
  assert.equal(running.queryByRole('button',{name:/补跑未完成的/}),null);cleanup();
  console.log('Failed-only rerun shows only for a finished batch with failed groups and asks first: passed');
  // Actual frozen table shape: one iteration binds a single object, whose own citations may cover two rows.
  function tableObject(index:number,rows:number[]) {
    const saved=checkReport('success');
    delete saved.evidence_policy; delete saved.coverage_snapshot.packet_v2;
    const one={...item(1,'issue'),object_id:`table-object-${index}`,object_name:'床位费',check_label:'核对收费'};
    one.basis=rows.map((row)=>({...one.basis[0],row,source_ref:`row-${row}`,quote:`收费原文 ${row}`}));
    return {item_index:index,group_key:`收费组 ${index}`,row_indices:rows,status:'有问题',execution_status:'success',
     review_scope:'table_item',item_review_report_hash:'hash-'+index,result:{verdict:'有问题',findings:[],check_items_report:{
      ...saved,table_review_contract:'frozen_table_items_v1',table_ref:{file_id:'file',sheet:'收费明细',row_indices:[...rows,999],source_type:'spreadsheet'},
      completion:{...saved.completion,expected_pairs:1,resolved_pairs:1},items:[one]}}};
  }
  itemsOverride=[tableObject(4,[12,19]),tableObject(9,[21]),{item_index:10,group_key:'另一份仍在跑',row_indices:[30],status:'running',execution_status:'running'}];
  render(<UserTableReviewSummary runId="run-table" runStatus="running"/>);
  await screen.findByText('收费组 4');
  const sheet=await openObject('收费组 4');
  const contents=within(sheet);
  const table=within(await contents.findByRole('table',{name:'本次检查的对象'}));
  assert.equal(table.getAllByRole('rowheader').length,1);
  assert.match(table.getByRole('rowheader').textContent,/原表第 12、19 行/);
  assert.doesNotMatch(table.getByRole('rowheader').textContent,/999/);
  assert.equal(contents.queryByRole('heading',{name:/检查中/}),null);
  for(const index of [4,9]) {
   if(index===9) fireEvent.click(contents.getByRole('button',{name:/下一份/}));
   const control=await contents.findByRole('combobox');
   fireEvent.change(control,{target:{value:'resolved'}});
   fireEvent.click(contents.getByRole('button',{name:'保存处理'}));
   await waitFor(()=>assert.deepEqual(reviewSaves.at(-1),{runId:'run-table', body:{
    item_key:`table/${index}/items/0`,item_hash:'item-'+index,expected_revision:index,status:'resolved',note:'',item_index:index,
   }}));
  }
  cleanup();
  console.log('One saved table object owns its cited rows and review key even while another group runs: passed');
  parentStatus = 'success';
  itemsOverride = [{item_index: 0, group_key: '原表待查', row_indices: [2], status: 'failed', execution_status: 'failed'}];
  ledger = {ledger_counts: {unfinished: 1, physical_rows: 1},
    ledger_labels: {issue: '有差异', manual_required: '请复核', not_checked: '仍待检', no_concern: '吻合'}};
  render(<UserTableReviewSummary runId="label-run"/>);
  assert.ok(await screen.findByRole('button',{name:'仍待检 1'}));
  assert.ok(await screen.findByText(/有差异 0 组.*请复核 0 组.*仍待检 1 组.*吻合 0 组/));
  cleanup();
  console.log('Frozen labels appear in the batch overview and its filters: passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
