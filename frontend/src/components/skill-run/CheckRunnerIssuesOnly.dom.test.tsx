/** F17 synthetic reports at the shared report, table summary and Chat summary surfaces. */
import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/',pretendToBeVisual:true});
for (const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,Element:dom.window.Element,Node:dom.window.Node,
  NodeFilter:dom.window.NodeFilter,Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,
  getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,
  requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
mock('@/components/knowledge-sources/KnowledgeSourcePreviewDialog',{KnowledgeSourcePreviewDialog:()=>null});
const reviewHash='a'.repeat(64);
const getItemReviews=async()=>({report_hash:reviewHash,editable:true,total:2,pending_count:2,
 items:['合成问题','合成人工'].map((title,index)=>({item_key:`cells/${index}`,item_hash:'b'.repeat(64),title,
  conclusion:index===0?'问题提示':'需人工',reason:'合成原因',status:'pending',note:'',revision:0,user_label:null,updated_at:null,history:[]}))});
// Reports import the shared review context too, so install its read stub before loading them.
mock('@/lib/api',{...require('@/lib/api'),getItemReviews});
const {render,fireEvent,cleanup,waitFor,screen}=require('@testing-library/react');
const {CheckRunnerReport}=require('./CheckRunnerReport');
const {CheckRunnerSummary}=require('./CheckRunnerSummary');
const {checkRunnerReportSummary}=require('@/lib/run-skill-artifacts');
const baseCell={target_id:'u1',target_label:'合成条目',unit_ids:[],basis_ids:[],pair_ids:[],gap:null,gap_label:''};
const report={schema_version:'check_runner/v1',kind:'object',result_scope:'issues',
 binding:{run_id:'r1',table_ref:{file_id:'f1',file_hash:'h1',sheet:'合成表',row_indices:[2]}},group:{label:'合成组'},
 units:[{unit_id:'u1',text:'合成条目',scope_ids:['s1'],status:'decided',reason_label:'纳入',reason:'合成范围',
   source:{file_id:'f1',file_hash:'h1',sheet:'合成表',row:2}}],
 checks:[{check_id:'c1',label:'合成问题'},{check_id:'c2',label:'合成人工'},{check_id:'c3',label:'合成通过'},
  {check_id:'c4',label:'合成不适用'},{check_id:'c5',label:'合成未完成'}],
 cells:[{...baseCell,check_id:'c1',code:'issue',code_label:'问题提示',explanation:'数量超出合成范围'},
  {...baseCell,check_id:'c2',code:'manual_required',code_label:'需人工',explanation:'缺少合成条件'},
  {...baseCell,check_id:'c3',code:'no_concern',code_label:'未见可疑',explanation:'通过理由不显示'},
  {...baseCell,check_id:'c4',code:'not_applicable',code_label:'不适用',explanation:'不适用理由不显示'},
  {...baseCell,check_id:'c5',code:'not_checked',code_label:'未检查',explanation:''}],
 basis:[],pairs:[],completion:{technical_incomplete:true},verdict:'不合理'};
// The display policy decides what is listed; the execution scope no longer does.
const showNormal={shown:['issue','manual_required','not_checked','no_concern'],counts:['not_applicable','out_of_scope']};
for (const [mode,display] of [['issues',undefined],['all',undefined],[undefined,undefined],['all',showNormal]] as const) {
 const value={...report,result_scope:mode,display};
 const normal=display===showNormal;
 const view=render(<CheckRunnerReport report={value}/>);
 const check=()=>{
  const text=view.container.textContent || '';
  assert.match(text,/数量超出合成范围/);assert.match(text,/缺少合成条件/);assert.match(text,/合成未完成/);
  assert.match(text,/部分检查未完成/);
  assert.match(text,/未见问题 1 项 · 不适用\/范围外 1 项/);
  assert.equal(text.includes('合成通过'),normal);
  assert.equal(text.includes('通过理由不显示'),normal);
  assert.doesNotMatch(text,/不适用理由不显示/);
 };
 check();
 assert.equal(view.container.querySelectorAll('article').length,normal?4:3);
 fireEvent.mouseDown(view.getByRole('tab',{name:'核查清单'}),{button:0,ctrlKey:false});
 check();
 assert.equal(view.getAllByRole('row').length,normal?5:4);
 const summary=checkRunnerReportSummary(value);
 assert.equal(summary.includes('未见可疑'),normal);
 cleanup();
}
const clearReport={...report,cells:report.cells.slice(2,3),completion:{technical_incomplete:false},verdict:'合理'};
const clearView=render(<CheckRunnerReport report={clearReport}/>);
assert.ok(clearView.getByText('检查范围待核对'));
assert.doesNotMatch(clearView.container.textContent || '',/未发现问题（共 1 项）/);
assert.equal(clearView.container.querySelectorAll('article').length,0);
assert.doesNotMatch(clearView.container.textContent || '',/尚无应查格/);
cleanup();
const summary={rows:{total:1,included:1,reference:0,unassigned:0,scope_pending:0,unchecked:0},
 cells:{expected:5,judged:3,manual_required:1,not_checked:1,technical_incomplete:1},clear_count:2,
 pending_scope:{objects:0,rows:0},zero_cell_objects:0,source_unresolved:0,status:'partial',
 pairs:{total:0,counts:{},sources:[]},row_details:[]};
const s=render(<CheckRunnerSummary summary={summary}/>);
assert.match(s.container.textContent || '',/其余 2 项未见问题/);
assert.match(s.container.textContent || '',/未检查 1/);
cleanup();
mock('@/lib/api',{...require('@/lib/api'),getBatchReport:async()=>({status:'not_supported',can_generate:false}),
 getTableReviewSummary:async()=>({status:'success',owner_user_id:'owner',counts:{total:1,technical_failures:1},
 check_runner_summary:summary,items:[{item_index:0,group_key:'合成组',row_indices:[2],status:'technical_failures',execution_status:'failed',
 child_run:{run_id:'r1',skill_id:'skill',skill_version_id:'version'}}]}),
 getResultViewItems:async()=>({schema:'result_view/v1',source:'batch',run_id:'batch',total:1,counts:{problem:1},filtered:1,offset:0,
  display_counts:{problem:1},display_total:1,rows:[{item_index:0,label:'合成组',child_run_id:'r1',state:'not_checked',bucket:'problem',
   display:'有问题',display_bucket:'problem',representative_issue:'合成组 · 合成问题',view:null,review_scope:'run',review_pending_count:2,
   result_completion:{state:'incomplete',manual_count:1,reader_attention:[{group:'coverage',text:'合成未完成',sources:['pending']}]}}],shape:null,unfinished:false}),
 getUnifiedSkillRunDetail:async(runId:string)=>({run_id:runId,status:'failed',events:[],item_review_report_hash:reviewHash,
  analysis_result:{output_object:report}}),
 getItemReviews,
 downloadTableReview:async()=>new Blob(),cancelSkillRun:async()=>({}),continueBatchCheck:async()=>({})});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'member'}}),canExecuteOwnedRun:()=>true});
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
void(async()=>{
 const table=render(<UserTableReviewSummary runId="batch"/>);
 await waitFor(()=>assert.ok(table.getByText('合成组')));
 const rowText=table.getByText('合成组').closest('tr')?.textContent || '';
 assert.match(rowText,/有问题.*另有内容没跑完.*另有内容需人工核对.*合成组 · 合成问题/);
 assert.doesNotMatch(rowText,/数量超出合成范围/);
 assert.match(table.container.textContent || '',/其余 2 项未见问题/);
 // Saved table findings now open in place so each issue/manual item can be reviewed.
 fireEvent.click(table.getByText('合成组'));
 const sheet=await screen.findByRole('dialog');
 await waitFor(()=>assert.equal(sheet.querySelectorAll('select').length,2));
 assert.match(sheet.textContent || '',/数量超出合成范围/);
 assert.match(sheet.textContent || '',/待处理 2 条 \/ 共 2 条/);
 assert.equal(sheet.querySelectorAll('[data-testid=legacy-run-result]').length,0);
 assert.doesNotMatch(document.body.textContent || '',/通过理由不显示|不适用理由不显示/);
 cleanup();console.log('F17 issues/all/legacy report, checklist, table summary and Chat summary passed');
})().catch(error=>{console.error(error);process.exitCode=1});
