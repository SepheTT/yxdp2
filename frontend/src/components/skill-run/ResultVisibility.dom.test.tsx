import assert from 'node:assert/strict';
import {test, afterEach} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import {readdirSync, readFileSync} from 'node:fs';
import {join} from 'node:path';
import {DEFAULT_RESULT_DISPLAY, resultVisibility, type ResultStatus} from '@/lib/result-visibility';
import {defaultCheckStatusLabel} from '@/lib/run-result-status';
const dom = new JSDOM('<html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for (const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver'] as const) Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
Object.assign(globalThis,{requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
const {render,cleanup,fireEvent}=require('@testing-library/react');
const {CheckRunnerReport}=require('./CheckRunnerReport');
const {CheckItemsReport}=require('./CheckItemsReport');
const {PatientRecordReport}=require('./PatientRecordReport');
afterEach(cleanup);
const displayAll={shown:[...DEFAULT_RESULT_DISPLAY.shown,'no_concern'],counts:['not_applicable','out_of_scope']};
const statuses=['issue','manual_required','not_checked','no_concern','not_applicable','out_of_scope'];
function report(format:string,codes=statuses,all=false):any {
 const display=all?displayAll:undefined;
 if(format==='runner') return {display,schema_version:'check_runner/v1',kind:'object',binding:{run_id:'r',table_ref:{file_id:'f',file_hash:'h',sheet:'s',row_indices:[1]}},group:{label:'组'},checks:[{check_id:'c',label:'检查'}],units:[],basis:[],pairs:[],completion:{technical_incomplete:codes.includes('not_checked')},
 cells:codes.map(code=>({code,code_label:code,target_id:code,target_label:'项目_'+code,check_id:'c',explanation:'原因_'+code,unit_ids:[],basis_ids:[],pair_ids:[]}))};
 if(format==='items') return {display,schema_version:'check_items/v1',items:codes.map(code=>({object_id:code,check_id:'c',object_name:'项目_'+code,check_label:'检查',conclusion_code:code,conclusion:'结论',reason:'原因_'+code,recommendation:'建议',basis:[],basis_status:{object_original:'verified',reference_original:'verified'},gap_reasons:[]})),completion:{status:'complete',resolved_pairs:codes.length,expected_pairs:codes.length,counts:Object.fromEntries(codes.map(c=>[c,1]))}};
 return {display,encounter_ref:{encounter_id:'e',version_id:'v'},record_evidence_status:'verified',basis_status:'verified',clinical_review_status:'pending',facts:[],issues:[],gaps:[],ledger_status:'complete',ledger:codes.map(code=>({entry_id:code,name:'项目_'+code,source_role:'order',verdict:code==='issue'?'issue:I':code==='manual_required'?'class_confirmation_required':code,reason:'原因_'+code}))};
}
const components={runner:CheckRunnerReport,record:PatientRecordReport};
for(const [format,Component] of Object.entries(components)) {
 test(format+' defaults: only meaningful items; unfinished explicit; sources expandable',()=>{
  const view=render(<Component report={report(format)}/>);
  for(const code of ['issue','manual_required','not_checked']) assert.ok(view.container.textContent.includes('项目_'+code));
  for(const code of ['no_concern','not_applicable','out_of_scope']) assert.equal(view.container.textContent.includes('项目_'+code),false);
  assert.ok(view.getAllByText(/没查成/).length>0);
  assert.ok(view.getAllByText('查看出处').some((e:HTMLElement)=>e.tagName==='SUMMARY'));
 });
 test(format+' all normal notice',()=>{
  const saved=report(format,['no_concern']);
  saved.result_completion=require('../../../../backend/tests/fixtures/check_result_completion.json').find((c:any)=>c.name==='complete').completion;
  const view=render(<Component report={saved}/>);
  assert.ok(view.getByText('未发现问题（共 1 项）'));
  assert.equal(view.queryByText('项目_no_concern'),null);
 });
 test(format+' missing completion projection never claims all clear',()=>{
  const view=render(<Component report={report(format,['no_concern'])}/>);
  assert.equal(view.queryByText('未发现问题（共 1 项）'),null);
  assert.ok(view.getByText('检查范围待核对'));
 });
 test(format+' explicit policy lists normal items',()=>{
  const view=render(<Component report={report(format,['no_concern'],true)}/>);
  assert.ok(view.container.textContent.includes('项目_no_concern'));
  assert.ok(view.getByText(/原因_no_concern/));
 });
}
test('items shows normal and excluded cells without listing their reasons, regardless of the saved display option',()=>{
 for (const all of [false,true]) {
  const saved=report('items',statuses,all);
  if (all) saved.display={...saved.display,labels:{no_concern:'作者确认的正常用词'}};
  const view=render(<CheckItemsReport report={saved}/>);
  const table=view.getByRole('table',{name:'本次检查的对象'});
  const clear = all ? '作者确认的正常用词' : '未见问题';
  assert.match(table.textContent,new RegExp(`项目_no_concern.*${clear}`));
  assert.match(table.textContent,/项目_not_applicable.*不适用/);
  assert.equal(view.queryByText(/原因_no_concern/),null);
  fireEvent.click(view.getByRole('button',{name:new RegExp(`项目_no_concern.*${clear}`)}));
  const detail=view.getByRole('complementary',{name:'原文'});
  assert.match(detail.textContent,/原因_no_concern/);
  if (all) assert.match(detail.textContent,/作者确认的正常用词/);
  cleanup();
 }
});
test('visibility preserves full coverage and shows unknown/unfinished states',()=>{
 const rows=[{code:'no_concern'}, {code:'no_concern',completion_state:'not_checked'}, {code:'future'}];
 const before=JSON.stringify(rows), result=resultVisibility(rows);
 assert.equal(result.shown.length,2);assert.equal(result.counts.no_concern,1);assert.equal(JSON.stringify(rows),before);
});
test('every item-status renderer uses the common visibility function',()=>{
 function files(dir:string):string[] {return readdirSync(dir,{withFileTypes:true}).flatMap(e=>e.isDirectory()?files(join(dir,e.name)):[join(dir,e.name)]);}
 const renderers=files('src/components').filter(p=>p.endsWith('.tsx')&&!p.includes('.test.')&&(p.includes('/skill-run/')||/(Report|Summary)\.tsx$/.test(p))&&!p.endsWith('EvidenceFloorPanel.tsx'));
 const checked:string[]=[];
 for(const path of renderers) {
  const source=readFileSync(path,'utf8');
  if(!/\b(conclusion_code|verdict|ledger)\b|\.issues\b/.test(source)||!source.includes('.map('))continue;
  checked.push(path);
  if (path.endsWith('/PacketCheckItemsReport.tsx')) continue; // Its shared model gate is checked below.
  assert.ok(source.includes('resultVisibility('),path+' must use resultVisibility');
 }
 for(const name of ['CheckRunnerReport','PatientRecordReport','UserTableReviewSummary','BatchCheckSummary']) assert.ok(checked.some(p=>p.endsWith(name+'.tsx')));
 const report = readFileSync('src/components/skill-run/PacketCheckItemsReport.tsx','utf8');
 const model = readFileSync('src/components/skill-run/packet-result-model.ts','utf8');
 assert.match(report,/buildPacketResultModel\(/);
 assert.match(model,/resultVisibility\(entries, report.display/);
});

test('record run list without result facts shows neutral completion, no legacy issue count, no hard-coded review status',async()=>{
 const navigationId=require.resolve('next/navigation');
 require.cache[navigationId]={id:navigationId,filename:navigationId,loaded:true,exports:{useRouter:()=>({push:()=>undefined})}} as never;
 const api=require('@/lib/api');
 const apiId=require.resolve('@/lib/api'), original=require.cache[apiId];
 const listPatientRecordRuns=async()=>({total:3,items:[0,2,null].map((issue_count,index)=>({run_id:'r'+index,skill_name:'能力'+index,version_label:'v1',upload_sequence:1,status:'success',created_at:'2026-10-18T00:00:00Z',record_evidence_status:'verified',basis_status:'verified',issue_count}))});
 require.cache[apiId]={...original,exports:{...api,listPatientRecordRuns}} as never;
 try {
  const {RecordRunResults}=require('@/components/patient-records/RecordRunSection');
  const view=render(<RecordRunResults encounterId="e"/>);
  await React.act(async()=>{await Promise.resolve();await Promise.resolve();});
  assert.equal(view.getAllByText('已完成').length,3);assert.equal(view.queryAllByText(/这次没有记录检查结论/).length,0);
  assert.equal(view.queryByText(/问题：/),null);assert.equal(view.queryByText(/待药师审核/),null);
 } finally {require.cache[apiId]=original;}
});

test('generic finding status labels use the same partition',()=>{
 const result=resultVisibility([{verdict:'合理'},{verdict:'不合理'},{verdict:'需人工'}]);
 assert.equal(result.shown.length,2);assert.equal(result.counts.no_concern,1);
});

test('backend and frontend default policy cannot drift',()=>{
 const source=readFileSync('../backend/app/services/result_display.py','utf8');
 for(const [name,values] of [['DEFAULT_SHOWN',DEFAULT_RESULT_DISPLAY.shown],['DEFAULT_COUNTS',DEFAULT_RESULT_DISPLAY.counts]] as const) {
  const definition=source.match(new RegExp(name+' = \\(([^\\n]+)\\)'))?.[1] || '';
  const statuses=[...definition.matchAll(/'([^']+)'/g)].map(m=>m[1]);
  assert.deepEqual(statuses,values,name);
 }
 const words = Object.fromEntries([...source.match(/STATUS_LABELS = dict\(([^)]+)\)/)![1].matchAll(/(\w+)='([^']+)'/g)]
   .map(([,key,word]) => [key,word]));
 assert.deepEqual(Object.fromEntries(statuses.map(status => [status, defaultCheckStatusLabel(status as ResultStatus)])),words);
});
