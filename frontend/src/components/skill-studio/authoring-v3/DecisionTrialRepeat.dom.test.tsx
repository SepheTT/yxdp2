import assert from 'node:assert/strict';
import {test,beforeEach,afterEach} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {SkillRunDetail,TrialConditions,TrialComparison} from '@/lib/api';
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
dom.window.HTMLElement.prototype.scrollIntoView=()=>undefined;
globalThis.fetch=async()=>{throw Error('No real network');};
const api=require('@/lib/api');
const calls:{name:string;args:any[]}[]=[],starts:any[]=[];
const record=(name:string,args:any[])=>calls.push({name,args});
let conditions:TrialConditions,comparison:TrialComparison,previewDetail:any,streamResponse:Response|undefined;
const fake={...api,
  getTrialConditions:async(...args:any[])=>{record('conditions',args);return conditions;},
  compareDecisionTrial:async()=>comparison,
  getSavedVersionPreview:async(...args:any[])=>{record('preview',args);if(previewDetail instanceof Error)throw previewDetail;return previewDetail;},
  saveTrialRounds:async(_:string,rounds:unknown)=>({assist:{trial_rounds:rounds}}),
  recomputeDecisionExamples:async()=>undefined,
  listSkillVersions:async()=>[],listAuthoringExamples:async()=>({examples:[]}),
  requestSavedVersionPreviewStream:async(...args:any[])=>{record('stream',args);return streamResponse;},
};
const ap=require.resolve('@/lib/api');require.cache[ap]={id:ap,filename:ap,loaded:true,exports:fake} as any;
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as any;}
mock('@/components/skill-editor/TestRunner',{__esModule:true,default:(props:any)=>{
  React.useEffect(()=>{if(props.autoRunToken)starts.push(props);},[props.autoRunToken]);return null;
}});
mock('./PublishControls',{PublishControls:()=>null});
mock('./DecisionExamples',{DecisionExamples:()=>null});
mock('@/components/decision-rules/DecisionResultView',{DecisionResultView:()=>null});
let renderedResult:SkillRunDetail|undefined;
const {RunStageSummary}=require('@/components/skill-run/RunStageSummary');
mock('@/components/skill-run/RunResultRenderer',{RunResultRenderer:({detail}:{detail:SkillRunDetail})=>{
  renderedResult=detail;
  return detail.status==='running'?<RunStageSummary packet={detail.packet_progress} stages={detail.business_stages}/>:null;
}});
const {render,screen,fireEvent,cleanup,waitFor,act}=require('@testing-library/react');
const {TrialCompare}=require('./TrialCompare');
const {TrialRounds}=require('./TrialRounds');
const {DecisionTrialReview}=require('./DecisionTrialReview');
const {serviceInterrupted}=require('@/lib/run-interruption');
const h=React.createElement;
const rules={schema_version:'decision/v1',inputs:[],calculations:[],checks:[],manual:[],conclusion:{options:[],rows:[]}};
const form={name:'规则',processing:'material',assets:[],basis_file_ids:[],decision:rules};
const version={skill_id:'s',version_id:'version-1'};
const noop=()=>{};
const compareProps={version,form,files:{},formDraftId:'d',revision:1,stale:false,disabled:false,previewRunId:null,recordPreview:async()=>{},regenerate:{ready:true,blocked:false,run:async()=>{}},onTrialStarted:noop};
beforeEach(()=>{
  calls.length=0;starts.length=0;previewDetail=undefined;streamResponse=undefined;renderedResult=undefined;
  comparison={status:'unknown',message:'无法确认同条件'};
  conditions={identity:'hash',matches:[{run_id:'old',status:'success',label:'已有材料'}],unknown:[]};
});
afterEach(cleanup);

test('saved Studio comparison forwards administrator access and the separate patient display view',async()=>{
  const original={encounter_ref:{encounter_id:'e',version_id:'v'},facts:[{fact_id:'original'}],issues:[]};
  const view={...original,facts:[]};
  previewDetail={run_id:'old',skill_id:'s',skill_version_id:'version-1',run_purpose:'studio_eval',
    status:'success',result_view_source:'legacy',technical_access:true,output_object:original,
    patient_record_report_view:view,item_review_report_hash:'synthetic-saved-report',artifacts:[]};
  render(h(TrialCompare,{...compareProps,form:{...form,decision:undefined},previewRunId:'old'}));
  await waitFor(()=>assert.ok(renderedResult));
  assert.equal(renderedResult?.technical_access,true);
  assert.equal(renderedResult?.item_review_report_hash,'synthetic-saved-report');
  assert.equal(renderedResult?.analysis_result?.output_object,original);
  assert.equal(renderedResult?.analysis_result?.patient_record_report_view,view);
});

test('running Studio trial shows its stages before any output is saved',async()=>{
  conditions={identity:'h',matches:[],unknown:[]};
  previewDetail={run_id:'old',skill_id:'s',skill_version_id:'version-1',run_purpose:'studio_eval',status:'running',
    business_stages:[{code:'analyze',label:'分析与检查',state:'running'}],artifacts:[],warnings:[]};
  render(h(TrialCompare,{...compareProps,form:{...form,decision:undefined}}));
  fireEvent.change(screen.getByRole('textbox',{name:'本次输入文字'}),{target:{value:'合成材料'}});
  fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));
  await waitFor(()=>assert.equal(starts.length,1));
  await act(async()=>starts[0].onSavedVersionRunChange({runId:'old',running:true,detail:previewDetail}));
  await screen.findByText('分析与检查 · 进行中');
  await act(async()=>starts[0].onSavedVersionRunChange({runId:'old',running:true,detail:{
    ...previewDetail,business_stages:[{code:'read',label:'读取材料原文',state:'running'}],
  }}));
  await screen.findByText('读取材料原文 · 进行中');
});

test('same conditions prompt, viewing and intentional repeat; immediate double click creates one request',async()=>{
  render(h(TrialCompare,compareProps));fireEvent.change(screen.getByRole('textbox',{name:'本次输入文字'}),{target:{value:'合成材料'}});
  fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await screen.findByText('已有同条件试跑，可查看或再跑一次核对稳定性');
  assert.equal(screen.getByRole('link',{name:'查看已有材料'}).getAttribute('href'),'#trial-old');assert.equal(starts.length,0);
  const repeat=screen.getByRole('button',{name:'再跑一次核对稳定性'});fireEvent.click(repeat);fireEvent.click(repeat);
  await waitFor(()=>assert.equal(starts.length,1));
  assert.equal(calls.filter(c=>c.name==='conditions').length,2);
  assert.equal(starts[0].runtimeOptions.authoring_trial.identity,'hash');
});

test('a running matching trial cannot be repeated; old snapshots say unknown',async()=>{
  conditions={identity:'h',matches:[{run_id:'old',status:'running',label:'已有材料'}],unknown:['legacy']};
  render(h(TrialCompare,compareProps));fireEvent.change(screen.getByRole('textbox',{name:'本次输入文字'}),{target:{value:'合成材料'}});fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));
  await screen.findByText('同条件试跑仍在运行，请等待完成后查看。');assert.equal(screen.getByRole('button',{name:'再跑一次核对稳定性'}).disabled,true);
  assert.ok(screen.getByText('旧运行缺少完整快照，无法确认同条件。'));assert.equal(starts.length,0);
});

test('terminal interruption stops polling and reruns original structured values as a new run',async()=>{
  const input={inputs:{input:'原材料',cost:0,flag:false},input_files:['f']};const run={run_id:'old',label:'合成材料',input,verdict:null};
  previewDetail={run_id:'old',status:'failed',error_text:'服务重启或进程中断，运行已终止，可重新运行',output_object:{decision:{schema_version:'decision_result/v1',rules,conclusion:{label:'未完成'},calculations:{}}}};
  conditions={identity:'h',matches:[],unknown:['old']};
  streamResponse=new Response('',{headers:{'X-Run-Id':'new-run'}});
  render(h(TrialRounds,{formDraftId:'d',revision:1,versionId:'version-1',skillId:'s',assist:{trial_rounds:[{version_id:'version-1',runs:[run]}]},decision:rules,shape:null,stale:false,disabled:false,onAssist:noop,onApplyEdit:()=>false,onRegenerate:async()=>null,onGoReview:noop,onGoShape:noop,onOpenPicker:noop,register:noop}));
  await screen.findByText(/服务中断，已结束，可重新运行/);assert.equal(screen.queryByText(/正在读取试跑结果/),null);
  fireEvent.click(screen.getByRole('button',{name:'用原输入重新试跑'}));await waitFor(()=>assert.equal(calls.filter(c=>c.name==='stream').length,1));
  const request=calls.find(c=>c.name==='stream')!;
  assert.deepEqual(request.args[2].inputs,input.inputs);assert.deepEqual(request.args[2].input_files,['f']);
  assert.equal(serviceInterrupted('running','服务重启或进程中断'),false);
});

test('semantic comparison shows five fact differences then score impact and conclusion',async()=>{
  comparison={status:'compared',facts:Array.from({length:5},(_,i)=>({id:`f${i}`,label:`差异项${i}`,before:{status:'incomplete'},after:{status:'value',value:false}})),scores:[{id:'score',label:'总分',before:70,after:73}],conclusion_changed:true,before_conclusion:'乙级',after_conclusion:'甲级'};
  render(h(DecisionTrialReview,{formDraftId:'d',revision:1,versionId:'version-1',run:{run_id:'r',label:'合成输入'},detail:{status:'success',output_object:{decision:{schema_version:'decision_result/v1',rules,conclusion:{label:'甲级'},calculations:{}}}},disabled:false,onAssist:noop,onGoRule:noop,onExampleSaved:noop}));
  await screen.findByText(/差异项4/);assert.ok(screen.getByText('总分：70 → 73（变化 3）'));assert.ok(screen.getByText('结论：乙级 → 甲级'));
});

test('persisted failed detail overrides a still-open stream, and old callbacks cannot overwrite a new trial',async()=>{
  conditions={identity:'h',matches:[],unknown:[]};
  render(h(TrialCompare,compareProps));fireEvent.change(screen.getByRole('textbox',{name:'本次输入文字'}),{target:{value:'合成材料'}});
  fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await waitFor(()=>assert.equal(starts.length,1));
  const old=starts[0];
  await act(async()=>old.onSavedVersionRunChange({runId:'old',running:true,detail:{run_id:'old',skill_id:'s',skill_version_id:'version-1',run_purpose:'studio_eval',status:'failed',error_text:'服务重启或进程中断，运行已终止，可重新运行',artifacts:[]}}));
  await screen.findByText(/服务中断，已结束，可重新运行/);assert.equal(screen.queryByRole('button',{name:'停止试跑'}),null);
  fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await waitFor(()=>assert.equal(starts.length,2));
  await act(async()=>old.onSavedVersionRunChange({runId:'old',running:true,detail:null}));
  assert.equal(screen.queryByText(/服务中断，已结束，可重新运行/),null);
});

test('missing ID ends safely; a known run ID reconciles without remounting its automatic token',async()=>{
  conditions={identity:'h',matches:[],unknown:[]};
  render(h(TrialCompare,compareProps));fireEvent.change(screen.getByRole('textbox',{name:'本次输入文字'}),{target:{value:'合成材料'}});
  fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await waitFor(()=>assert.equal(starts.length,1));
  const first=starts[0];
  await act(async()=>first.onSavedVersionRunChange({runId:null,running:false,detail:null,error:'没有运行编号'}));
  assert.equal(starts.length,1);
  assert.ok(screen.getByText(/服务中断，已结束，可重新运行/));
  assert.equal(calls.filter(c=>c.name==='preview').length,0);
  fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await waitFor(()=>assert.equal(starts.length,2));
  assert.equal(starts[1].autoRunToken,first.autoRunToken+1);
  previewDetail=new Error('temporary read failure');
  await act(async()=>starts[1].onSavedVersionRunChange({runId:'known',running:false,detail:null,error:'连接断开'}));
  assert.ok(screen.getByText(/正在核对后台试跑结果/));
  assert.equal(screen.queryByRole('button',{name:'开始试跑'}),null);
  assert.equal(starts.length,2);
});

test('EX-003 pending or temporarily unreadable runs keep reconciling until the persisted terminal',async()=>{
  for(const status of ['running','queued','unavailable']) {
    cleanup();calls.length=0;starts.length=0;
    conditions={identity:'h',matches:[],unknown:[]};
    const pending={run_id:'pending',skill_id:'s',skill_version_id:'version-1',run_purpose:'studio_eval',status:status==='queued'?'queued':'running',artifacts:[]};
    previewDetail=status==='unavailable'?new Error('disconnected'):pending;
    render(h(TrialCompare,compareProps));fireEvent.change(screen.getByRole('textbox',{name:'本次输入文字'}),{target:{value:'合成材料'}});
    fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await waitFor(()=>assert.equal(starts.length,1));
    await act(async()=>starts[0].onSavedVersionRunChange({runId:'pending',running:false,detail:pending}));
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,2200));});
    assert.ok(calls.filter(c=>c.name==='preview').length>=2);
    assert.ok(screen.getByText(/正在核对后台试跑结果/));
    assert.equal(screen.queryByText(/服务中断，已结束，可重新运行/),null);
    assert.equal(starts.length,1);
    previewDetail={...pending,status:'success',output:'后台实际完成'};
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,1100));});
    assert.equal(screen.queryByText(/正在核对后台试跑结果/),null);
    assert.equal((screen.getByRole('button',{name:/^(开始试跑|重新试跑)$/}) as HTMLButtonElement).disabled,false);
    assert.equal(starts.length,1,'terminal recovery never starts a duplicate trial');
  }
});
