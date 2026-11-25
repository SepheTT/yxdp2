import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
import {test, afterEach} from 'node:test';
import type {CheckCompletionValue} from '@/lib/check-result-completion';
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,
 HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver}))
 Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
Object.defineProperty(globalThis,'localStorage',{value:{getItem:()=>null},configurable:true});
globalThis.fetch=async()=>{throw new Error('Unexpected live network');};
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const fixtures:Record<string,any>={};const calls:string[]=[];
mock('@/lib/api',{...require('@/lib/api'),getUnifiedSkillRunDetail:async(id:string)=>{calls.push(`ordinary:${id}`);if(!fixtures[id])throw new Error('403');return fixtures[id];},
 getSavedVersionPreview:async(id:string)=>{calls.push(`preview:${id}`);if(!fixtures[id])throw new Error('404');return fixtures[id];}});
mock('next/link',{__esModule:true,default:({children,...props}:any)=><a {...props}>{children}</a>});
const {render,screen,cleanup,waitFor,within}=require('@testing-library/react');
const {RunResultRenderer}=require('./RunResultRenderer');
const {PatientRecordReport}=require('./PatientRecordReport');
const {EvidenceFloorPanel}=require('./EvidenceFloorPanel');
const {checkCompletionLabel}=require('@/lib/check-result-completion');
const completion=(overrides:Partial<CheckCompletionValue>={}):CheckCompletionValue=>({state:'complete',label:'已完成',coverage_known:true,
 expected:2,checked:2,manual_count:0,issue_count:0,pending:[],manual:[],stop_reasons:[],can_claim_clear:true,...overrides});
const legacy=(c:CheckCompletionValue)=>({encounter_ref:{encounter_id:'synthetic-e',version_id:'synthetic-v'},facts:[],issues:[],ledger:[],
 ledger_status:'not_applicable',gaps:[{code:'coverage_incomplete',detail:'合成检查尚有范围未完成'}],record_evidence_status:'verified',basis_status:'not_found',clinical_review_status:'pending',result_completion:c});
const node=(id:string,c:CheckCompletionValue)=>({node_id:id,type:'skill',label:id==='a'?'逐项部分':'整体部分',status:'success',child_run_id:id,
 child_run_purpose:'production_review',result_completion:c,outputs_summary:{object:{preview:JSON.stringify({child_run_id:id,status:'success'})}}});
afterEach(()=>{cleanup();calls.length=0;for(const key of Object.keys(fixtures))delete fixtures[key];});

test('five outcomes, unknown history and completion are separate from lifecycle',()=>{
 for(const [c,label] of [[undefined,'检查范围待核对'],[completion({state:'coverage_unknown'}),'检查范围待核对'],
 [completion({state:'incomplete',can_claim_clear:false}),'没查完'],
 [completion({state:'incomplete',label:'部分完成',record_writing:{partial_delivery:true},can_claim_clear:false}),'没查完'],
 [completion({manual_count:1}),'需人工'],
 [completion({issue_count:1}),'有问题'],[completion(),'未见需要处理的问题'],[completion({expected:0,checked:0}),'没有符合的对象']] as const)
 assert.equal(checkCompletionLabel(c),label);
});

test('parent shows both saved reports, separate denominators, unfinished reason and no child index JSON',async()=>{
 const a=completion({expected:2,issue_count:1,can_claim_clear:false});
 const b=completion({state:'incomplete',expected:32,checked:0,can_claim_clear:false,pending:[{label:'检查范围',reason:'已达到使用限额，尚有32项未查',next_step:'补查'}]});
 fixtures.a={run_id:'a',runner_scope:'general',status:'success',events:[],result_completion:a,analysis_result:{output:'合成已核结果'}};
 fixtures.b={run_id:'b',runner_scope:'general',status:'success',events:[],result_completion:b,analysis_result:{output_object:legacy(b),patient_record_report:{}}};
 render(<RunResultRenderer detail={{run_id:'parent',runner_scope:'general',status:'success',events:[],result_completion:completion({state:'incomplete',can_claim_clear:false}),
  workflow_trace:{format:'general_workflow_v2',nodes:[node('a',a),node('b',b)]},analysis_result:{output:'{"child_run_id":"raw-secret-index"}',output_object:{report:{a:{child_run_id:'raw-secret-index'}}}}} as any}/>);
 await waitFor(()=>assert.ok(screen.queryByText('合成已核结果')));
 const text=screen.getByRole('region',{name:'各部分检查结果'}).textContent;
 assert.match(text,/应查 2 项、完成 2 项/);assert.match(text,/应查 32 项、完成 0 项/);
 assert.match(text,/已达到使用限额/);assert.doesNotMatch(text,/应查 34|暂无可展示的分析结果/);
 assert.doesNotMatch(document.body.textContent||'',/child_run_id|raw-secret-index/);
 assert.equal(screen.getAllByRole('link',{name:'打开该部分完整结果'}).length,2);
 assert.equal(screen.getByRole('region',{name:'各部分检查结果'}).querySelector('section.rounded-md')?.getAttribute('aria-label'),'整体部分');
 assert.deepEqual(calls.sort(),['ordinary:a','ordinary:b']);
});

test('zero objects uses a proven denominator; failed child read stays explicit',async()=>{
 const zero=completion({expected:0,checked:0});fixtures.a={run_id:'a',runner_scope:'general',status:'success',events:[],result_completion:zero,analysis_result:{output:'合成零对象结果'}};
 render(<RunResultRenderer detail={{run_id:'parent',runner_scope:'general',status:'success',events:[],workflow_trace:{format:'general_workflow_v2',nodes:[node('a',zero),node('b',completion({state:'coverage_unknown',expected:null}))]},analysis_result:{output_object:{}}} as any}/>);
 await waitFor(()=>assert.ok(screen.queryByRole('alert')));
 assert.equal(screen.getAllByText('范围内未找到符合条件的记录').length,1);
 assert.match(screen.getByRole('alert').textContent,/无法读取/);
});

test('empty issues show incomplete/manual gaps and never the empty analysis claim',()=>{
 render(<PatientRecordReport report={legacy(completion({state:'incomplete',can_claim_clear:false}))}/>);
 assert.ok(screen.getByText(/合成检查尚有范围未完成/));assert.equal(screen.queryByText('暂无可展示的分析结果。'),null);
 cleanup();render(<PatientRecordReport report={legacy(completion({label:'已完成，需人工 1 项',manual_count:1,can_claim_clear:false,
  manual:[{label:'合成条目',reason:'合成原因',next_step:'请对照原文'}]}))}/>);
 assert.ok(screen.getByText('已完成，需人工 1 项'));assert.ok(screen.getByText(/合成条目：合成原因/));
 assert.equal(screen.queryByText('暂无可展示的分析结果。'),null);
});

test('adopted record evidence reuses frozen original links, table evidence stays a row citation',()=>{
 render(<EvidenceFloorPanel value={{findings:[{conclusion:'合成待核条目',verdict:'需人工',basis:[{
  kind:'record',source_ref:'sealed-source',excerpt:'合成原文',encounter_id:'synthetic-e',version_id:'frozen-v',page_no:3,unit_id:'u'
 },{kind:'record',row:2,column_name:'数量',value:'合成数量'}]}]}}/>);
 const a=screen.getByRole('link',{name:/查看原页/});assert.equal(a.getAttribute('href'),'/patient-records/synthetic-e?version=frozen-v&page=3');
 assert.ok(screen.getByText(/原表第 2 行/));
});

test('two embedded reports isolate source selection; the full child uses its own review envelope',async()=>{
 const {item,report}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
 const {fireEvent}=require('@testing-library/react');
 const api=require('@/lib/api'), patches:{runId:string;body:unknown}[]=[];
 const reads:string[]=[];
 const originalGet=api.getItemReviews, originalSave=api.saveItemReview;
 api.getItemReviews=async(runId:string)=>{
  reads.push(runId);
  return {report_hash:'hash-'+runId,total:1,pending_count:1,editable:true,items:[{
   item_key:'items/0',item_hash:'item-'+runId,revision:7,status:'pending',note:'',title:'合成检查',history:[],
  }]};
 };
 api.saveItemReview=async(runId:string,body:unknown)=>{patches.push({runId,body});return api.getItemReviews(runId);};
 const c=completion({expected:2,issue_count:2,can_claim_clear:false});
 for (const id of ['parent','a','b']) {
  const saved=report('success');
  saved.items=[1,2].map(n=>({...item(n,'issue'),object_name:`对象 ${id} ${n}`,
   basis:[{...item(n,'issue').basis[0],quote:`摘录 ${id} ${n}`}]}));
  saved.completion.expected_pairs=2;
  fixtures[id]={run_id:id,runner_scope:'general',status:'success',events:[],item_review_report_hash:'hash-'+id,
   result_completion:c,analysis_result:{output_object:saved}};
 }
 try {
  const view=render(<RunResultRenderer detail={{...fixtures.parent,workflow_trace:{format:'general_workflow_v2',nodes:[node('a',c),node('b',c)]}}}/>);
  await waitFor(()=>assert.equal(screen.getAllByRole('complementary',{name:'原文'}).length,2));
  const a=within(screen.getByRole('region',{name:'逐项部分'}));
  const b=within(screen.getByRole('region',{name:'整体部分'}));
  const secondFinding=within(b.getByRole('region',{name:'存在问题'})).getAllByRole('listitem')[1];
  fireEvent.click(within(secondFinding).getByRole('button',{name:'本条原文'}));
  assert.ok(within(a.getByRole('complementary')).getByText('摘录 a 1'));
  assert.ok(within(b.getByRole('complementary')).getByText('摘录 b 2'));
  assert.equal(screen.queryByRole('combobox'),null);
  assert.equal(patches.length,0);
  assert.equal(b.getByRole('link',{name:'打开该部分完整结果'}).getAttribute('href'),'/skill-runs/b');
  assert.deepEqual(reads,['parent']);
  view.unmount();

  render(<RunResultRenderer detail={fixtures.b}/>);
  const control=await screen.findByRole('combobox');
  fireEvent.change(control,{target:{value:'resolved'}});
  fireEvent.click(screen.getByRole('button',{name:'保存处理'}));
  await waitFor(()=>assert.deepEqual(patches,[{runId:'b',body:{item_key:'items/0',item_hash:'item-b',
   expected_revision:7,status:'resolved',note:'',item_index:undefined}}]));
 } finally {api.getItemReviews=originalGet;api.saveItemReview=originalSave;}
});
