import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React,{useState} from 'react';
import {JSDOM} from 'jsdom';
import {webcrypto,createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {gunzipSync} from 'node:zlib';
import type {AbilityAuthoringFormInput,AuthoringFormDraft,AuthoringQuestion,AuthorShapeValue,LibraryFile} from '@/lib/api';
import type {CoreAnswer,CoreKey} from '@/lib/authoring-light';

const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/skill-studio/create',pretendToBeVisual:true});
for(const key of ['self','window','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
Object.defineProperty(globalThis,'crypto',{value:webcrypto,configurable:true});
dom.window.HTMLElement.prototype.scrollIntoView=()=>{};
dom.window.HTMLElement.prototype.hasPointerCapture=()=>false;dom.window.HTMLElement.prototype.setPointerCapture=()=>{};dom.window.HTMLElement.prototype.releasePointerCapture=()=>{};
Object.defineProperty(globalThis,'PointerEvent',{value:dom.window.MouseEvent,configurable:true});
globalThis.fetch=async()=>{throw new Error('Unexpected network or model request in light DOM test');};
dom.window.confirm=()=>true;
const clone=<T,>(v:T):T=>JSON.parse(JSON.stringify(v));
const snapshots=JSON.parse(readFileSync(resolve(process.cwd(),'../tasks/b1-authoring/light-dom-fixtures.json'),'utf8'));
const {bridge}=require('./bridge-fixtures.test-support') as typeof import('./bridge-fixtures.test-support');
const api=require('@/lib/api') as typeof import('@/lib/api');
const model=require('@/lib/authoring-light') as typeof import('@/lib/authoring-light');
const calls:{name:string;args:any[]}[]=[];
const loadCalls:string[]=[];
let stored:AuthoringFormDraft=clone(snapshots.populated),saveFailure=false,loadFailure=false,completeFailure=false,gate:Promise<void>|null=null,useFrozenConfirmations=true;
let otherDraft:AuthoringFormDraft|null=null,loadGate:Promise<void>|null=null;
const original='检查住院病历里所有抗菌药物医嘱，核对每一条的用药疗程是否超过7天，超过的列出来并写明原因和病历出处。';
let suggestionGate:Promise<void>|null=null,suggestionFailure=false;
let referenceFiles:LibraryFile[]=[];
let generationStatusFailure=false;
const suggestionReplies=new Map<string,{data:any;gate:Promise<void>|null}>();
let loadForTest:(id:string)=>Promise<AuthoringFormDraft|undefined>;
function suggestions(){return {original_text:original,name:'检查住院病历里所有抗菌药物医嘱',fallback:false,sources:{C1:'用药疗程',C2:'核对每一条',C3:'用药疗程是否超过7天',C7:'用药疗程是否超过7天'},answers:[
  {...model.blankCore('C1'),aspects:[{id:'a1',label:'用药疗程'}]},
  {...model.blankCore('C2'),range:'住院病历里所有抗菌药物医嘱',unit:'每一条'},
  {...model.blankCore('C3'),standards:[{aspect_id:'a1',mode:'own',parts:[],file_ids:[],method:'用药疗程是否超过7天',note:''}]},
  {...model.blankCore('C7'),mode:'yes'},
],missing:Object.fromEntries(model.coreOrder.map(k=>[k,['C1','C2','C3'].includes(k)?[]:[{field:'missing',message:'请补充。'}]]))};}
const hash=(v:unknown)=>createHash('sha256').update(JSON.stringify(v)).digest('hex');
function mock(path:string,exports:any){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as any;}
const never=(name:string)=>(...args:any[])=>{calls.push({name,args});throw new Error('Forbidden model/runtime entry: '+name);};
mock('@/lib/api',{...api,
  draftAuthoringLightFromText:async(text:string)=>{calls.push({name:'lightSuggest',args:[text]});const reply=suggestionReplies.get(text);if(reply?.gate)await reply.gate;else if(suggestionGate)await suggestionGate;if(suggestionFailure)throw new Error('synthetic suggestion failure');return clone(reply?.data||suggestions());},
  getAuthoringBridge:async()=>bridge(),
  getAuthoringBridgeGeneration:async()=>{if(generationStatusFailure)throw new Error('synthetic generation status failure');return null;},
  getAuthoringForm:async(id:string)=>{
    loadCalls.push(id);
    if(id===otherDraft?.form_draft_id&&loadGate)await loadGate;
    if(loadFailure)throw new Error('synthetic reload failure');
    return clone(id===otherDraft?.form_draft_id?otherDraft:stored);
  },
  listAuthoringForms:async()=>({items:[stored,...(otherDraft?[otherDraft]:[])].map(d=>({...clone(d),name:d.form.name})),
    page:1,page_size:10,total:otherDraft?2:1}),
  draftAuthoringFormFromText:never('describe'),reviewAuthoringRequirement:never('review'),prepareAuthoringForm:never('prepare'),generateAuthoringForm:never('generate'),
  proposeAuthoringShape:never('propose'),beginAuthoringFormAnalysis:never('analysis'),getRuntimeCapabilityCatalog:never('catalog'),getSkillBriefOptions:never('qualification'),requestSavedVersionPreviewStream:never('run'),
  listLibraryFiles:async()=>({items:referenceFiles,total:referenceFiles.length,page:1,page_size:20}),getLibraryFile:async(id:string)=>{
    const file=referenceFiles.find(f=>f.file_id===id);
    if(!file)throw new Error('No matching reference in this fixture');
    return clone(file);
  },
  getLibraryParsedContent:async()=>({state:'ready',document_id:'fixture-doc',parse_run_id:'fixture-parse',
    items:[{id:'first',kind:'text',text:'第一条合成原文',page_no:1},{id:'second',kind:'text',text:'第二条合成原文',page_no:2}],
    next_cursor:null,total:2,capabilities:{},limitations:[]}),
  createAuthoringForm:async(payload:any)=>{calls.push({name:'create',args:[clone(payload)]});if(gate)await gate;if(saveFailure)throw new Error('synthetic save failure');stored={...clone(snapshots.empty),form:{...clone(snapshots.empty.form),...clone(payload.form)}};return clone(stored);},
    updateAuthoringForm:async(id:string,payload:any)=>{calls.push({name:'update',args:[id,clone(payload)]});if(gate)await gate;if(saveFailure)throw new Error('synthetic save failure');if(payload.expected_revision!==stored.revision)throw new api.ApiRequestError(409,'conflict','form_revision_conflict');stored.form=clone(payload.form);stored.revision++;
    for(const edit of payload.questionnaire_edits||[]){
      if(edit.action==='requirement')(stored.form as any).authoring_questions.original_requirement=edit.text;
      if(edit.action==='light_material')stored.questionnaire!.light_material=edit.text;
      if(edit.action==='save_group'){
        const group=stored.questionnaire!.groups!.find(group=>group.group_id===edit.group.group_id)!;
        group.draft=clone(edit.group);
        for(const decision of edit.decisions)stored.questionnaire!.shared_decisions![decision.decision_id]=clone(decision);
      }
      if(edit.action==='core_answer'){
        const row=stored.questionnaire!.core_questions!.find(r=>r.key===edit.core_answer.key)!;
        if(model.lightSignature(row.core_answer)===model.lightSignature(edit.core_answer))continue;
        row.core_answer=clone(edit.core_answer);row.status=row.status.startsWith('confirmed')?'stale':'open';row.confirmation=null;
        const mode='mode' in row.core_answer?row.core_answer.mode:undefined;
        row.answer.requested_disposition=mode!==undefined&&({C5:'all',C6:'exclude',C7:'no',C8:'independent'} as Partial<Record<CoreKey,string>>)[row.core_answer.key]===mode?'not_applicable':'author';
        const aspects=(stored.questionnaire!.core_questions!.find(r=>r.key==='C1')!.core_answer as any).aspects;const labels=(stored.questionnaire!.core_questions!.find(r=>r.key==='C10')!.core_answer as any).labels;
        row.readback=model.renderCore(row.core_answer,aspects,labels,stored.questionnaire!.reference_options||[]);row.answer_hash=hash(row.core_answer);row.readback_hash=hash(row.readback);row.target_before_hash=hash('');row.errors=[];
        if(row.core_answer.key==='C1'&&(!row.core_answer.aspects.length||row.core_answer.aspects.some(x=>!x.label.trim())))row.errors=[{field:'aspects',message:'请至少填写一个检查方面，并补全空着的名称。'}];
        if(row.core_answer.key==='C7'&&row.core_answer.mode==='yes'&&(!row.core_answer.evidence.trim()||!row.core_answer.enough.trim()))row.errors=[{field:'evidence',message:'请写清使用什么时间记录，以及怎样才足够判断。'}];
        if(row.core_answer.key==='C9'&&!row.core_answer.common.mode)row.errors=[{field:'handling',message:'请选择共同办法或差异行的处理方式。'}];
      }
      if(edit.action==='supplement'){const row=stored.questionnaire!.supplements!.find(s=>s.topic===edit.topic)!;row.text=edit.text;row.readback=edit.text;row.status=row.status.startsWith('confirmed')?'stale':'open';row.confirmation=null;row.answer_hash=hash(edit.text);row.readback_hash=hash(edit.text);}
    }return clone(stored);},
  confirmAuthoringQuestion:async(id:string,qid:string,payload:any)=>{calls.push({name:'confirm',args:[id,qid,clone(payload)]});const rows=[...stored.questionnaire!.core_questions!,...stored.questionnaire!.supplements!];const row=rows.find(r=>r.question_id===qid)!;assert.equal(payload.readback_hash,row.readback_hash);assert.equal(payload.expected_revision,stored.revision);
    const n=stored.questionnaire!.core_questions!.filter(r=>r.status.startsWith('confirmed')).length;
    if(useFrozenConfirmations&&'key' in row&&model.coreOrder[n]===row.key){stored=clone(snapshots.confirmations[n]);return clone(stored);}
    row.status=payload.disposition==='not_applicable'?'confirmed_not_applicable':'confirmed_author';row.confirmation={adopted_text:row.readback};stored.revision++;
    stored.questionnaire!.resolved_count=stored.questionnaire!.core_questions!.filter(r=>r.status.startsWith('confirmed')).length;
    stored.questionnaire!.core_complete=stored.questionnaire!.resolved_count===10;
    stored.questionnaire!.requirements_complete=stored.questionnaire!.core_complete;return clone(stored);},
  confirmAuthoringShape:async(id:string,revision:number,shape:AuthorShapeValue)=>{
    assert.equal(id,stored.form_draft_id);assert.equal(revision,stored.revision);
    calls.push({name:'confirm-shape',args:[id,revision,clone(shape)]});
    const adopted={...clone(shape),version:1};
    (stored.form as AbilityAuthoringFormInput).author_shape=adopted;
    stored.questionnaire!.optional_shape_valid=true;
    stored.revision++;
    return clone(stored);
  },
  completeAuthoringQuestionnaire:async(id:string,payload:any)=>{calls.push({name:'complete',args:[id,clone(payload)]});if(completeFailure)throw new Error('synthetic complete failure');assert.equal(stored.questionnaire!.resolved_count,10);stored={...clone(snapshots.complete),form:clone(stored.form)};return clone(stored);},
});
mock('@/components/layout/header',{Header:()=>null});
const {useAuthoringForm}=require('./use-authoring-form') as typeof import('./use-authoring-form');
const {LightQuestionnaireWorkspace}=require('./LightQuestionnaireWorkspace') as typeof import('./LightQuestionnaireWorkspace');
const {LightCoreEditor}=require('./LightCoreEditor') as typeof import('./LightCoreEditor');
const {render,screen,fireEvent,act,cleanup,within}=require('@testing-library/react') as typeof import('@testing-library/react');
async function settle(){for(const style of document.querySelectorAll('style'))style.textContent=style.textContent?.replace(/[^{}]*:has\([^)]*\)\{[^}]*\}/g,'')||'';await act(async()=>{await new Promise(r=>setTimeout(r,30));});}
function Harness({recordOnly=false,onBatch,onSingle,onRevise}:{recordOnly?:boolean;onBatch?:()=>Promise<void>;onSingle?:()=>Promise<void>;onRevise?:()=>Promise<void>}){const state=useAuthoringForm();loadForTest=state.load;if(new URL(window.location.href).searchParams.has('draft_id')&&!state.draft)return <p>正在加载</p>;return <LightQuestionnaireWorkspace state={state} recordOnly={recordOnly} onBatch={onBatch} {...{onSingle}} onReviseRequirement={onRevise} returnTo="/skill-studio" onLoad={id=>void state.load(id)}/>;}
async function mountRecord(simplified=false,words=original){stored=clone(snapshots.empty);stored.form.name='';(stored.form as AbilityAuthoringFormInput).authoring_questions!.original_requirement=words;stored.questionnaire!.light_material='record';
  if(simplified){
    stored.questionnaire!.record_core_defaults=true;
    for(const row of stored.questionnaire!.core_questions!.slice(3)){
      row.status='confirmed_author';
      row.using_general_default=true;
      row.default_readback='适用当前任务的通用做法';
      row.confirmation={adopted_text:row.default_readback};
    }
  }
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness recordOnly/>);await settle();}
async function mount(which:string='populated'){stored=clone(snapshots[which]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();}
async function fresh(){window.history.replaceState(null,'','/skill-studio/create');render(<Harness/>);await settle();}
async function click(name:string|RegExp){for(const style of document.querySelectorAll('style'))style.textContent=style.textContent?.replace(/[^{}]*:has\([^)]*\)\{[^}]*\}/g,'')||'';fireEvent.click(screen.getByRole('button',{name}));await settle();}
async function go(key:CoreKey){if(!screen.queryByRole('button',{name:new RegExp('^'+model.coreCopy[key].title+'，')}))await click(/^② 核对做法/);await click(new RegExp('^'+model.coreCopy[key].title+'，'));}
function change(label:string,value:string){fireEvent.change(screen.getByLabelText(new RegExp('^'+label.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'))),{target:{value}});}
function currentQuestion(){return document.getElementById('light-question-title')!.textContent;}
function progress(){return Number(screen.getByRole('progressbar').getAttribute('aria-valuenow'));}
afterEach(()=>{cleanup();calls.length=0;loadCalls.length=0;stored=clone(snapshots.populated);saveFailure=false;loadFailure=false;completeFailure=false;gate=null;otherDraft=null;loadGate=null;useFrozenConfirmations=true;suggestionGate=null;suggestionFailure=false;generationStatusFailure=false;suggestionReplies.clear();referenceFiles=[];});

test('record name uses the first nonempty clause and retains a decimal point',async()=>{
  suggestionFailure=true;
  const words='？ 检查数值是否超过 1.5：列出命中的记录，附上出处';
  await mountRecord(false,words);
  assert.equal((screen.getByLabelText('给这项工作起个名字') as HTMLInputElement).value,'检查数值是否超过 1.5');
  await click('下一步：核对与补充');
  assert.ok(screen.getByText(/没能整理好建议/));
  await click(/^① 说需求/);
  assert.equal((screen.getByLabelText('给这项工作起个名字') as HTMLInputElement).value,'检查数值是否超过 1.5');
});

test('reference picker and details show a save date without the internal parse run identifier',async()=>{
  referenceFiles=[{file_id:'basis-one',original_name:'合成参考资料.pdf',created_at:'2026-10-09T15:30:12+08:00',active_parse_run_id:'prun_abcd1234'} as LibraryFile];
  await mountRecord();
  await click('选择资料');
  const picker=screen.getByRole('dialog',{name:'选择依据资料'});
  assert.match(picker.textContent||'',/保存于 2026-10-09 15:30:12/);
  assert.doesNotMatch(picker.textContent||'',/prun_/);
  fireEvent.click(within(picker).getByRole('checkbox',{name:/合成参考资料/}));
  await click('选择这些资料');
  await click('查看说明');
  const details=screen.getByRole('dialog',{name:'资料说明'});
  assert.match(details.textContent||'',/保存于 2026-10-09 15:30:12/);
  assert.doesNotMatch(details.textContent||'',/prun_/);
  cleanup();
  stored.form.basis_file_ids=['basis-one'];
  stored.questionnaire!.reference_options=[{file_id:'basis-one',name:'合成参考资料.pdf',category:'guideline',
    version:'prun_abcd1234',version_label:'保存于 2026-10-09 15:30:12 · 版本 prun_abc'}];
  render(<Harness recordOnly/>);await settle();await click('查看说明');
  const reopened=screen.getByRole('dialog',{name:'资料说明'});
  assert.match(reopened.textContent||'',/保存于 2026-10-09 15:30:12/);
  assert.doesNotMatch(reopened.textContent||'',/prun_/);
});

test('new record workflow only confirms three requirements and offers defaults under advanced',async()=>{
  useFrozenConfirmations=false;
  await mountRecord(true);
  await click('下一步：核对与补充');
  assert.equal(screen.getByRole('progressbar').getAttribute('aria-valuemax'),'3');
  assert.equal(progress(),0);
  assert.ok(screen.getByText('核心 0/3 已确认，其余按默认'));
  assert.equal(screen.getAllByText('已按默认处理',{selector:'small'}).length,7);
  assert.equal(screen.queryByRole('button',{name:/^一次性记录，/}),null);
  await click('修改时间与先后');
  assert.ok(screen.getByText('通用做法',{selector:'strong'}));
  await go('C1');
  for(let i=0;i<3;i++)await click('确认这一题');
  assert.equal(calls.filter(c=>c.name==='confirm').length,3);
  assert.ok(screen.getByRole('heading',{name:'已确认的 3 件事和进阶做法'}));
  await click('完成并保存');
  assert.ok(screen.getByRole('heading',{name:'看结果样子',level:1}));
  assert.equal(calls.filter(c=>c.name==='complete').length,1);
});

test('D27 optional preview and default explanation clean saved readback without changing it',async()=>{
  stored=clone(snapshots.populated);
  const questionnaire=stored.questionnaire!;
  questionnaire.record_core_defaults=true;
  questionnaire.light_material='record';
  const row=questionnaire.core_questions!.find(q=>q.key==='C9')!;
  const original='共同办法用于：核对 U.S.。、核对分隔符是否为;。。';
  const displayed='共同办法用于：核对 U.S.、核对分隔符是否为;。';
  row.default_readback=original;
  row.confirmation={adopted_text:original};
  row.using_general_default=true;
  const before=clone(row);
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);
  render(<Harness recordOnly/>);await settle();
  const advanced=screen.getByText('进阶（可选）',{selector:'summary',exact:false}).closest('details')!;
  advanced.open=true;
  assert.ok(within(advanced).getByText(displayed));
  await click('修改信息不足时');
  const defaultSection=screen.getByText('通用做法',{selector:'strong'}).parentElement!;
  assert.ok(within(defaultSection).getByText(displayed));
  assert.deepEqual(row,before);
  assert.equal(calls.some(call=>['update','confirm','complete'].includes(call.name)),false);
});
test('record entry suggests a name and automatically fills source-bound candidates without confirming',async()=>{
  await mountRecord();await click('下一步：核对与补充');
  assert.equal(calls.filter(c=>c.name==='lightSuggest').length,1);
  assert.equal((screen.getByLabelText('检查方面 1') as HTMLInputElement).value,'用药疗程');
  assert.ok(screen.getAllByText('助手建议，待你确认').length);assert.equal(progress(),0);assert.equal(calls.filter(c=>c.name==='confirm').length,0);
  await go('C3');assert.equal((screen.getByLabelText(/^写下主要判断标准/) as HTMLTextAreaElement).value,'用药疗程是否超过7天');
  await go('C5');assert.ok(screen.getByText('原话没提到，需要你补充或选“没有”'));assert.equal(screen.getAllByRole('radio').some(r=>(r as HTMLInputElement).checked),false);
  await click(/^① 说需求/);assert.ok((screen.getByLabelText('给这项工作起个名字') as HTMLInputElement).value.includes('抗菌药物医嘱'));
});

test('batch acceptance uses host confirmations only for complete suggestions and retains missing questions',async()=>{
  useFrozenConfirmations=false;await mountRecord();await click('下一步：核对与补充');await click('确认已补全的建议');await click('确认以上可确认内容');
  assert.equal(calls.filter(c=>c.name==='confirm').length,3);assert.equal(progress(),3);
  assert.ok(calls.filter(c=>c.name==='confirm').every(c=>c.args[2].disposition==='author'));
  await go('C7');assert.ok(screen.getByText('原话已提到这部分，还有内容需要你补充或确认。'));assert.equal((screen.getByRole('radio',{name:/需要判断/}) as HTMLInputElement).checked,true);
});

test('late suggestion cannot overwrite typing and failure permits manual completion without automatic retries',async()=>{
  let release!:()=>void;suggestionGate=new Promise<void>(r=>{release=r;});await mountRecord();await click('下一步：核对与补充');
  await click('添加一个方面');change('检查方面 1','作者自己的方面');await act(async()=>{release();await new Promise(r=>setTimeout(r,30));});
  assert.equal((screen.getByLabelText('检查方面 1') as HTMLInputElement).value,'作者自己的方面');assert.equal(calls.filter(c=>c.name==='lightSuggest').length,1);
  cleanup();calls.length=0;suggestionGate=null;suggestionFailure=true;await mountRecord();await click('下一步：核对与补充');
  assert.ok(screen.getByText(/没能整理好建议/));await go('C2');await go('C1');assert.equal(calls.filter(c=>c.name==='lightSuggest').length,1);await click('添加一个方面');change('检查方面 1','仍可手填');
});

test('saved candidate reload keeps answers pending and does not call the model again',async()=>{
  await mountRecord();await click('下一步：核对与补充');await click('保存草稿');const saved=clone(stored);
  cleanup();calls.length=0;stored=saved;render(<Harness recordOnly/>);await settle();
  assert.equal(calls.filter(c=>c.name==='lightSuggest').length,0);assert.equal(progress(),0);
  assert.equal((screen.getByLabelText('检查方面 1') as HTMLInputElement).value,'用药疗程');assert.ok(screen.getByText('待确认内容'));
});

test('switching draft while suggestions are in flight sends only each drafts own words and never adopts old words',async()=>{
  for(const oldFirst of [true,false]){
    cleanup();calls.length=0;let releaseOld!:()=>void,releaseNew!:()=>void;
    const oldGate=new Promise<void>(r=>{releaseOld=r;}),newGate=new Promise<void>(r=>{releaseNew=r;});
    const newWords='检查收费条目';const newData=suggestions();newData.original_text=newWords;newData.answers=[{...model.blankCore('C1'),aspects:[{id:'b1',label:newWords}]}];newData.sources={C1:newWords} as any;
    suggestionReplies.set(original,{data:suggestions(),gate:oldGate});suggestionReplies.set(newWords,{data:newData,gate:newGate});
    await mountRecord();await click('下一步：核对与补充');stored=clone(snapshots.empty);stored.form_draft_id='new-empty-draft';stored.form.name='新草稿';(stored.form as AbilityAuthoringFormInput).authoring_questions!.original_requirement=newWords;stored.questionnaire!.light_material='record';
    await act(async()=>{await loadForTest('new-empty-draft');});await settle();
    assert.deepEqual(calls.filter(c=>c.name==='lightSuggest').map(c=>c.args[0]),[original,newWords]);
    await act(async()=>{(oldFirst?releaseOld:releaseNew)();});await settle();await act(async()=>{(oldFirst?releaseNew:releaseOld)();});await settle();
    assert.equal((screen.getByLabelText('检查方面 1') as HTMLInputElement).value,newWords);
  }
});

test('a formerly missing answer can be completed by the author and included in batch confirmation',async()=>{
  useFrozenConfirmations=false;await mountRecord();await click('下一步：核对与补充');await go('C7');
  change('用哪些时间记载，分别证明什么？','作者指定时间记录');change('时间记到什么程度才够判断？','作者指定足够条件');
  await click('确认已补全的建议');assert.ok(screen.queryByText('原话没提到，需要你补充或选“没有”')===null);
  await click('确认以上可确认内容');assert.equal(progress(),4);
  assert.equal(stored.questionnaire!.core_questions!.find(r=>r.key==='C5')!.status,'open');
});

test('a source-pending standard remains visible and incomplete advice never offers a nonexistent option',async()=>{
  const data=suggestions();(data.answers.find(a=>a.key==='C3') as any).standards[0].mode='';data.missing.C3=[{field:'standards',message:'请确认标准从哪来。'}];suggestionReplies.set(original,{data,gate:null});
  await mountRecord();await click('下一步：核对与补充');await go('C3');
  assert.equal((screen.getByLabelText(/^已整理的判断标准/) as HTMLTextAreaElement).value,'用药疗程是否超过7天');
  assert.ok(screen.getByText('原话已提到这部分，还有内容需要你补充或确认。'));
  assert.equal(screen.queryByText(/可选择题目中的“不涉及”/),null);assert.ok(screen.getByText('请补充判断依据，或选择要使用的依据资料。'));
});

test('review F1: same-draft conflict reload replaces all metadata before the next save',async()=>{
  await mount();await click(/^① 说需求/);change('给这项工作起个名字','本页未保存名称');
  change('你希望完成什么检查？','本页未保存需求');change('以后会用到什么材料？','record');
  stored.revision++;stored.form.name='远端新名称';
  (stored.form as any).authoring_questions.original_requirement='远端新需求';
  stored.questionnaire!.light_material='report';(stored.form as AbilityAuthoringFormInput).processing='material';stored.form.basis_file_ids=['remote-source'];
  stored.questionnaire!.reference_options=[{file_id:'remote-source',name:'远端新资料',version:'v2',version_label:'远端版本二',category:'依据资料'}];
  await click('保存草稿');assert.ok(screen.getByRole('button',{name:'读取服务器内容以比较'}));
  await click('读取服务器内容以比较');
  assert.equal((screen.getByLabelText('给这项工作起个名字') as HTMLInputElement).value,'远端新名称');
  assert.equal((screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value,'远端新需求');
  assert.equal((screen.getByLabelText('以后会用到什么材料？') as HTMLSelectElement).value,'report');
  assert.ok(screen.getByText('远端新资料'));assert.equal(leaveIsBlocked(),false);
  change('给这项工作起个名字','重读后只改名称');await click('保存草稿');
  assert.equal((stored.form as any).authoring_questions.original_requirement,'远端新需求');
  assert.deepEqual(stored.form.basis_file_ids,['remote-source']);assert.equal(stored.questionnaire!.light_material,'report');
});

test('review F1: failed reload preserves local writing; retry replaces it only on success',async()=>{
  await mount();await go('C2');change('哪些记录在这次检查范围内？','本地待保留范围');
  await click(/^① 说需求/);change('给这项工作起个名字','本地待保留名称');
  stored.revision++;stored.form.name='远端名称';await click('保存草稿');
  loadFailure=true;await click('读取服务器内容以比较');
  assert.equal((screen.getByLabelText('给这项工作起个名字') as HTMLInputElement).value,'本地待保留名称');
  await go('C2');assert.equal((screen.getByLabelText('哪些记录在这次检查范围内？') as HTMLTextAreaElement).value,'本地待保留范围');
  loadFailure=false;await click('重新读取草稿');await click(/^① 说需求/);
  assert.equal((screen.getByLabelText('给这项工作起个名字') as HTMLInputElement).value,'远端名称');assert.equal(leaveIsBlocked(),false);
});

test('review F1: a normal save response preserves metadata typed while the request is pending',async()=>{
  await mount();await click(/^① 说需求/);change('给这项工作起个名字','提交中的名称');
  let release!:()=>void;gate=new Promise<void>(resolve=>{release=resolve;});
  fireEvent.click(screen.getByRole('button',{name:'保存草稿'}));await settle();
  change('给这项工作起个名字','等待期间的新名称');change('你希望完成什么检查？','等待期间的新需求');change('以后会用到什么材料？','report');
  await act(async()=>{release();await new Promise(resolve=>setTimeout(resolve,40));});gate=null;
  assert.equal((screen.getByLabelText('给这项工作起个名字') as HTMLInputElement).value,'等待期间的新名称');
  assert.equal((screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value,'等待期间的新需求');
  assert.equal((screen.getByLabelText('以后会用到什么材料？') as HTMLSelectElement).value,'report');assert.equal(leaveIsBlocked(),true);
  await click('保存草稿');assert.equal(stored.form.name,'等待期间的新名称');
  assert.equal((stored.form as any).authoring_questions.original_requirement,'等待期间的新需求');assert.equal(leaveIsBlocked(),false);
});

test('review F3: reducing two aspects to one keeps the remaining standard editable and confirmable',async()=>{
  useFrozenConfirmations=false;await mount();const original=clone(stored.questionnaire!.core_questions!.find(r=>r.key==='C3')!.core_answer);
  await click('删除检查方面 2');await click('确认这一题');await go('C3');
  assert.equal(document.querySelectorAll('.bl-question .bl-subcard').length,1);
  const card=document.querySelector('.bl-question .bl-subcard')! as HTMLElement;
  fireEvent.click(within(card).getByLabelText('我来写判断标准'));
  fireEvent.change(within(card).getByLabelText(/^写下主要判断标准/),{target:{value:'作者核对后的剩余方面标准'}});
  await click('确认这一题');await go('C3');assert.ok(screen.getByRole('button',{name:'判断标准，已确认'}));
  assert.equal(lastSavedAnswer('C3').standards[0].method,'作者核对后的剩余方面标准');
  assert.equal(original.key,'C3');if(original.key==='C3')assert.deepEqual(lastSavedAnswer('C3').standards[1],original.standards[1]);
});

test('review F3: an unavailable reference used only by a retired aspect cannot make current C3 stale',async()=>{
  stored=clone(snapshots.confirmations[9]);
  const core=stored.questionnaire!.core_questions!;
  const scope=core.find(r=>r.key==='C1')!.core_answer,standard=core.find(r=>r.key==='C3')!.core_answer,gap=core.find(r=>r.key==='C9')!.core_answer;
  assert.equal(scope.key,'C1');assert.equal(standard.key,'C3');assert.equal(gap.key,'C9');
  if(scope.key!=='C1'||standard.key!=='C3'||gap.key!=='C9')return;
  scope.aspects=scope.aspects.slice(0,1);gap.aspect_ids=scope.aspects.map(a=>a.id);
  standard.standards[1]={...standard.standards[1],mode:'reference',file_ids:['retired-reference'],method:''};
  stored.form.basis_file_ids=[];stored.questionnaire!.reference_options=[];
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();
  await go('C3');assert.ok(screen.getByRole('button',{name:'判断标准，已确认'}));assert.equal(progress(),10);
  assert.equal((screen.getByRole('button',{name:'完成并保存'}) as HTMLButtonElement).disabled,false);
});

test('review F5: upgraded drafts explain why incompatible old answers need rechecking',async()=>{
  stored=clone(snapshots.populated);stored.questionnaire!.upgrade_notices=['旧稿中混合了系统处理要求的补充暂按通常的判断方法处理。原文保留在进阶中，请核对业务部分后再采用。'];
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();
  assert.ok(screen.getByText(stored.questionnaire!.upgrade_notices[0]));assert.equal(progress(),0);assert.equal(calls.length,0);
});

test('fresh page uses approved copy, three required inputs and no assistant/demo controls',async()=>{await fresh();assert.ok(screen.getByRole('heading',{level:1,name:'先说说，你想检查什么'}));assert.equal((screen.getByLabelText('以后会用到什么材料？') as HTMLSelectElement).value,'');assert.equal(screen.queryByText('演示：一键填好示例'),null);await click('下一步：核对与补充');assert.ok(screen.getByText('请给这项工作起个名字。'));assert.ok(screen.getByText('请先写一句你希望完成的检查。'));assert.equal(calls.length,0);assert.equal(document.activeElement?.id,'light-intro-name');});

test('save incomplete permits blank input and creates explicit light marker without a model',async()=>{await fresh();await click('保存草稿');assert.equal(calls.find(c=>c.name==='create')!.args[0].form.authoring_questions.schema_version,'authoring_questions/v3');assert.equal(calls.find(c=>c.name==='create')!.args[0].form.authoring_questions.original_requirement,'');assert.equal(screen.queryByText('草稿已完成，尚未生成版本'),null);assert.ok(calls.every(c=>['create','update'].includes(c.name)));});

test('core readback in the UI equals the real backend readback for all ten authored requirements',()=>{const p=snapshots.populated.questionnaire,aspects=p.core_questions.find((r:any)=>r.key==='C1').core_answer.aspects,labels=p.core_questions.find((r:any)=>r.key==='C10').core_answer.labels;for(const row of p.core_questions)assert.equal(model.renderCore(row.core_answer,aspects,labels,p.reference_options),row.readback,row.key);});

test('D22 check-aspect readback joins the phrases without changing the input or save payload',async()=>{
  await mount();await go('C1');
  const labels=['核对收费项目、日期。再核对数量。','核对检验值 1.5。。'];
  labels.forEach((label,index)=>change('检查方面 '+(index+1),label));
  const readback=screen.getByRole('heading',{name:'系统会这样理解你的要求'}).parentElement!;
  assert.equal(within(readback).getByRole('paragraph').textContent,'本次检查：核对收费项目、日期。再核对数量、核对检验值 1.5。');
  await click('保存草稿');
  assert.deepEqual(lastSavedAnswer('C1').aspects.map((aspect:{label:string})=>aspect.label),labels);
  assert.deepEqual(labels.map((_,index)=>(screen.getByLabelText('检查方面 '+(index+1)) as HTMLInputElement).value),labels);
});

test('D22 shared aspect lists use the same display punctuation in C5 and C9',()=>{
  const aspects=[{id:'a',label:'格式、单位。'},{id:'b',label:'项目名称、'},{id:'c',label:'审核记录。'}];
  const render=(answer:CoreAnswer)=>model.renderCore(answer,aspects,[],[]);
  assert.equal(render({key:'C5',advanced_question_ids:[],mode:'partial',aspect_ids:['a','b'],note:''}),
    '一次性记录检查：格式、单位、项目名称；其余已选方面在此情形下不评：审核记录。其他对象仍按各自适用方面检查。');
  assert.match(render({key:'C9',advanced_question_ids:[],aspect_ids:['a','c'],common:model.blankGap(),diffs:[]}),
    /^共同办法用于：格式、单位、审核记录。\n/);
});

test('D23 summary displays both legacy and clean server readbacks without changing author input',async()=>{
  const example=JSON.parse(readFileSync(resolve(process.cwd(),'../tasks/b1-authoring/d23-readback-fixture.json'),'utf8'));
  for(const readbacks of [example.baseline_readbacks,example.display_readbacks]){
    stored=clone(snapshots.confirmations[9]);
    for(const key of ['C1','C5','C9'] as const){
      const row=stored.questionnaire!.core_questions!.find(q=>q.key===key)!;
      const fields=key==='C1'?{aspects:example.aspects}:example.answers[key];
      row.core_answer={...model.blankCore(key),...fields};
      row.readback=readbacks[key];
      row.confirmation=key==='C5'?{...row.confirmation,adopted_text:''}:{...row.confirmation,adopted_text:readbacks[key]};
    }
    window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);
    render(<Harness/>);await settle();
    await click('查看已确认内容');
    for(const key of ['C1','C5','C9'] as const){
      const item=screen.getByRole('heading',{name:new RegExp('^'+model.coreCopy[key].title)}).closest('.bl-summary-item')!;
      assert.equal(within(item as HTMLElement).getByRole('paragraph').textContent,example.display_readbacks[key],key);
    }
    await click('修改检查方面');
    const labels=example.aspects.map((aspect:{label:string})=>aspect.label);
    const inputs=()=>labels.map((_:string,index:number)=>(screen.getByLabelText('检查方面 '+(index+1)) as HTMLInputElement).value);
    assert.deepEqual(inputs(),labels);
    labels[2]+='。';
    change('检查方面 3',labels[2]);
    await click('保存草稿');
    assert.deepEqual(lastSavedAnswer('C1').aspects.map((aspect:{label:string})=>aspect.label),labels);
    assert.deepEqual(inputs(),labels);
    cleanup();
    calls.length=0;
  }
});

test('D22 readback preserves the U.S. abbreviation and a literal semicolon from the author',async()=>{
  await mount();await go('C1');
  const labels=['核对 U.S.。','核对字段分隔符是否为;'];
  labels.forEach((label,index)=>change('检查方面 '+(index+1),label));
  const readback=screen.getByRole('heading',{name:'系统会这样理解你的要求'}).parentElement!;
  assert.equal(within(readback).getByRole('paragraph').textContent,'本次检查：核对 U.S.、核对字段分隔符是否为;。');
  await click('保存草稿');
  assert.deepEqual(lastSavedAnswer('C1').aspects.map((aspect:{label:string})=>aspect.label),labels);
  assert.deepEqual(labels.map((_,index)=>(screen.getByLabelText('检查方面 '+(index+1)) as HTMLInputElement).value),labels);
});

test('help never fills input; ten navigation items and progress are independent from optional ledgers',async()=>{await mount('empty');change('以后会用到什么材料？','other');await click('下一步：核对与补充');calls.length=0;assert.equal(progress(),0);assert.equal(screen.getAllByRole('button',{name:/，待填写$/}).length,10);fireEvent.click(screen.getByText('写法提示'));await settle();assert.equal(document.getElementById('light-question-title')!.closest('section')!.querySelectorAll('input,textarea,select').length,0);assert.ok(screen.queryAllByRole('textbox').every(x=>!(x as HTMLTextAreaElement).value));assert.equal(calls.length,0);assert.equal(screen.getByText('进阶（可选）').closest('details')?.open,false);assert.equal(screen.getByText('系统统一处理（无需填写）').closest('details')?.open,false);});

test('moving between questions retains unconfirmed writing and saving never confirms it',async()=>{await mount();await go('C2');change('哪些记录在这次检查范围内？','作者新写的范围原话');await go('C7');await go('C2');assert.equal((screen.getByLabelText('哪些记录在这次检查范围内？') as HTMLTextAreaElement).value,'作者新写的范围原话');await click('保存草稿');assert.equal(progress(),0);assert.equal(calls.filter(c=>c.name==='confirm').length,0);assert.ok(calls.some(c=>c.name==='update'&&c.args[1].questionnaire_edits.some((e:any)=>e.action==='core_answer'&&e.core_answer.range==='作者新写的范围原话')));});

test('incomplete summary uses the amber guidance, does not jump automatically and can locate first item',async()=>{await mount();await go('C7');await click('查看已确认内容');assert.equal(currentQuestion(),model.coreCopy.C7.question);const hint=screen.getByText('还有 10 件事没确认').closest('[role=status]')!;assert.ok(hint.classList.contains('bl-warning'));assert.equal(hint.querySelector('details')?.open,false);await click('去第一件');assert.equal(currentQuestion(),model.coreCopy.C1.question);assert.equal(document.activeElement?.id,'light-question-title');});

test('four not-involved choices are the first option and do not add progress before confirmation',async()=>{stored=clone(snapshots.confirmations[3]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();for(const key of ['C5','C6','C7','C8'] as CoreKey[]){await go(key);const radios=screen.getAllByRole('radio');assert.match(radios[0].closest('label')!.textContent!,/^不涉及/);assert.equal(radios.length,key==='C7'?2:key==='C6'?5:4);assert.equal(progress(),4);}await click('确认这一题');assert.equal(progress(),5);assert.equal(calls.filter(c=>c.name==='confirm')[0].args[2].disposition,'not_applicable');});

test('exactly ten explicit core actions lead to summary, then server-confirmed complete and reload',async()=>{await mount();for(let i=0;i<10;i++){assert.equal(progress(),i);await click('确认这一题');}assert.ok(screen.getByRole('heading',{level:1,name:'系统会这样理解你的要求'}));assert.equal(calls.filter(c=>c.name==='confirm').length,10);assert.equal(calls.filter(c=>c.name==='complete').length,0);assert.ok(screen.getByText('暂未补充，不影响保存完整草稿。'));await click('完成并保存');assert.ok(screen.getByText('下面是样式示例，还没有开始检查'));await click('下一步：试一试并发布');assert.ok(screen.getByRole('heading',{name:'草稿已完成，尚未生成版本'}));assert.equal(calls.filter(c=>c.name==='complete').length,1);assert.equal(screen.queryByRole('button',{name:/^发布第/}),null);cleanup();render(<Harness/>);await settle();assert.ok(screen.getByRole('heading',{name:'草稿已完成，尚未生成版本'}));await click('查看已保存内容');assert.ok(screen.getByRole('heading',{name:'查看已保存内容'}));});

test('sidebar complete is enabled at ten and confirmed question keeps its disabled confirm button',async()=>{stored=clone(snapshots.confirmations[9]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();assert.equal(progress(),10);assert.equal((screen.getByRole('button',{name:'确认这一题'}) as HTMLButtonElement).disabled,true);assert.equal((screen.getByRole('button',{name:'完成并保存'}) as HTMLButtonElement).disabled,false);await click('完成并保存');assert.ok(screen.getByText('下面是样式示例，还没有开始检查'));await click('下一步：试一试并发布');assert.ok(screen.getByRole('heading',{name:'草稿已完成，尚未生成版本'}));});

test('both completion buttons wait for a retained output requirement to be confirmed',async()=>{
  stored=clone(snapshots.confirmations[9]);
  const output='只列问题并带出处。';
  stored.creation_seed={entry:{original_text:'核对合成记录。',route:'encounter'},sections:{
    purpose:'',input:'',checks:'',steps:'',output,basis:'',notes:''}};
  stored.questionnaire!.requirements_complete=false;
  stored.questionnaire!.output_confirmation_required=true;
  stored.questionnaire!.supplements!.find(s=>s.topic==='T8')!.text=output;
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);
  render(<Harness/>);await settle();
  const complete=()=>screen.getByRole('button',{name:'完成并保存'}) as HTMLButtonElement;
  assert.equal(complete().disabled,true);
  await click('去处理');
  assert.equal(document.activeElement?.id,'light-output-requirement');
  assert.equal(complete().disabled,true);
  assert.equal(calls.some(c=>c.name==='complete'),false);
});

test('complete failure retains summary and never shows success',async()=>{stored=clone(snapshots.confirmations[9]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();await click('查看已确认内容');completeFailure=true;await click('完成并保存');assert.equal(screen.queryByRole('heading',{name:'草稿已完成，尚未生成版本'}),null);assert.ok(screen.getByRole('heading',{level:1,name:'系统会这样理解你的要求'}));assert.ok(screen.getByRole('alert'));});

test('failed save and a late response preserve the latest local input and do not confirm old content',async()=>{await mount();await go('C2');change('哪些记录在这次检查范围内？','失败后要保留的原话');saveFailure=true;await click('保存草稿');assert.equal((screen.getByLabelText('哪些记录在这次检查范围内？') as HTMLTextAreaElement).value,'失败后要保留的原话');saveFailure=false;let release!:()=>void;gate=new Promise<void>(r=>release=r);fireEvent.click(screen.getByRole('button',{name:'确认这一题'}));await settle();change('哪些记录在这次检查范围内？','等待期间继续输入的新原话');await act(async()=>{release();await new Promise(r=>setTimeout(r,40));});gate=null;assert.equal((screen.getByLabelText('哪些记录在这次检查范围内？') as HTMLTextAreaElement).value,'等待期间继续输入的新原话');assert.equal(calls.filter(c=>c.name==='confirm').length,0);});

test('platform disclosure has no author inputs or confirmation controls',async()=>{await mount();const detail=screen.getByText('系统统一处理（无需填写）').closest('details')!;fireEvent.click(detail.querySelector('summary')!);await settle();assert.equal(detail.querySelectorAll('input,textarea,select,button').length,0);assert.equal(detail.querySelectorAll('h3').length,7);assert.equal(progress(),0);assert.ok(within(detail).getByText('系统中断不当成检查结论'));});

test('one reference remains unselected until user chooses its source; checking details is optional',async()=>{const initial:CoreAnswer={key:'C3',advanced_question_ids:[],standards:[]};let latest:CoreAnswer=initial;
  function Editor(){const [a,setA]=useState<CoreAnswer>(initial);return <LightCoreEditor answer={a} onChange={v=>{latest=v;setA(v);}} aspects={[{id:'a',label:'作者方面'}]} labels={[]} files={[{file_id:'f',name:'作者资料',version:'identity-a',version_label:'可辨认版本甲',category:'依据资料'}]} confirmedScopes={[]} onGo={()=>{}} onSources={()=>{}} onAdded={()=>{}} errorId="errors"/>;}
  render(<Editor/>);assert.ok(screen.getAllByRole('radio').every(r=>!(r as HTMLInputElement).checked));assert.deepEqual((latest as any).standards,[]);fireEvent.click(screen.getByLabelText('使用所选资料'));await settle();assert.equal((latest as any).standards[0].file_ids[0],'f');assert.equal((latest as any).standards[0].method,'');
});

test('source choices preserve author text, use exact selected documents and copy only explicit targets',async()=>{let latest:any;function Editor(){const [a,setA]=useState<CoreAnswer>({key:'C3',advanced_question_ids:[],standards:[]});latest=a;return <LightCoreEditor answer={a} onChange={setA} aspects={[{id:'a',label:'甲方面'},{id:'b',label:'乙方面'}]} labels={[]} files={[{file_id:'f',name:'作者资料',version:'v1',version_label:'版本甲',category:'依据资料'}]} confirmedScopes={[]} onGo={()=>{}} onSources={()=>{}} onAdded={()=>{}} errorId="error"/>;}render(<Editor/>);
  const first=screen.getByRole('heading',{name:'甲方面'}).closest('section')!;fireEvent.click(within(first).getByLabelText('使用所选资料'));await settle();assert.equal(latest.standards[0].file_ids[0],'f');assert.equal(latest.standards[0].method,'');assert.ok(within(first).getByText('将使用：《作者资料》'));assert.equal(within(first).getByText('补充说明或例外（选填）').closest('details')!.open,false);const second=screen.getByRole('heading',{name:'乙方面'}).closest('section')!;assert.ok(within(second).getAllByRole('radio').every(r=>!(r as HTMLInputElement).checked));
  fireEvent.click(screen.getByText('让几个方面使用相同依据'));change('复制哪一个方面的依据？','a');fireEvent.click(screen.getByLabelText('乙方面'));await click('应用到所选方面');assert.equal(latest.standards.find((s:any)=>s.aspect_id==='b').file_ids[0],'f');assert.equal(calls.length,0);
});

test('D26 copied standard confirmation joins aspect names and preserves selectable labels',async()=>{
  const aspects=[{id:'a',label:'甲方面'},{id:'b',label:'乙方面。'},{id:'c',label:'丙方面。'}];
  const answer:CoreAnswer={key:'C3',advanced_question_ids:[],standards:[{...model.blankBasis('a'),mode:'own',method:'核对原文。'}]};
  render(<LightCoreEditor answer={answer} onChange={()=>{}} aspects={aspects} labels={[]} files={[]} confirmedScopes={[]}
    onGo={()=>{}} onSources={()=>{}} onAdded={()=>{}} errorId="error"/>);
  fireEvent.click(screen.getByText('让几个方面使用相同依据'));
  change('复制哪一个方面的依据？','a');
  for(const aspect of aspects.slice(1))fireEvent.click(screen.getByLabelText(aspect.label));
  await click('应用到所选方面');
  assert.ok(screen.getByText('已应用到：乙方面、丙方面。请核对后确认这一题。'));
});

test('D26 single-record preview joins only the excluded aspect labels',()=>{
  const aspects=[{id:'a',label:'甲方面'},{id:'b',label:'核对 U.S.。'},{id:'c',label:'核对分隔符是否为;'}];
  const answer:CoreAnswer={key:'C5',advanced_question_ids:[],mode:'partial',aspect_ids:['a'],note:''};
  render(<LightCoreEditor answer={answer} onChange={()=>{}} aspects={aspects} labels={[]} files={[]} confirmedScopes={[]}
    onGo={()=>{}} onSources={()=>{}} onAdded={()=>{}} errorId="error"/>);
  assert.ok(screen.getByText('其余方面在一次性记录中不评：核对 U.S.、核对分隔符是否为;。其他对象仍按各自适用方面检查。'));
});

test('information gap continuation has no label value and sparse differences keep per-aspect scope',async()=>{let latest:any;function Editor(){const [a,setA]=useState<CoreAnswer>({key:'C9',advanced_question_ids:[],aspect_ids:['a','b'],common:model.blankGap(),diffs:[]});latest=a;return <LightCoreEditor answer={a} onChange={setA} aspects={[{id:'a',label:'甲方面'},{id:'b',label:'乙方面'}]} labels={[{id:'label-x',word:'作者结论词'}]} files={[]} confirmedScopes={['C2','C5']} onGo={()=>{}} onSources={()=>{}} onAdded={()=>{}} errorId="error"/>;}render(<Editor/>);change('怎么处理？','continue');change('为什么仍能继续判断？','已有其他记录支持该方面。');assert.equal(latest.common.label_id,'');assert.ok(screen.getByText('继续核对，结论仍按既定标准判断，不代表正常。'));await click('添加差异');change('缺少什么，或有什么矛盾？','作者描述的缺口');fireEvent.click(screen.getByLabelText('乙方面'));assert.deepEqual(latest.diffs[0].aspect_ids,['b']);assert.equal(latest.diffs[0].handling.mode,'');assert.equal(calls.length,0);});

test('boundary display choice never changes participation and no-time mode keeps previously typed evidence',async()=>{let latest:any;function Editor(){const [a,setA]=useState<CoreAnswer>({key:'C6',advanced_question_ids:[],mode:'background',note:'作者原话',separate:false,diffs:[]});latest=a;return <LightCoreEditor answer={a} onChange={setA} aspects={[]} labels={[]} files={[]} confirmedScopes={[]} onGo={()=>{}} onSources={()=>{}} onAdded={()=>{}} errorId="error"/>;}render(<Editor/>);fireEvent.click(screen.getByLabelText('需要单独列出来说明'));assert.equal(latest.mode,'background');assert.equal(latest.separate,true);fireEvent.click(screen.getByLabelText(/^不涉及：范围外记录和计划不参与判断。/));assert.equal(latest.note,'作者原话');assert.equal(screen.queryByLabelText('补充说明'),null);});

test('an optional stale edit is excluded from summary while core completion stays available',async()=>{
  generationStatusFailure=true;
  await mount('optional_stale');
  await click(/^② 核对做法/);
  assert.equal(progress(),10);
  await click('查看已确认内容');
  assert.ok(screen.getByText('有补充改动后未重新采用，本次按通常的判断方法处理；修改文字仍留在草稿中。'));
  assert.equal(within(document.querySelector('.bl-summary')! as HTMLElement).queryByText('修改后的可选原话，未再次采用。'),null);
  assert.equal((screen.getByRole('button',{name:'完成并保存'}) as HTMLButtonElement).disabled,false);
});


test('editing scope immediately marks only its real dependencies and preserves answers before saving',async()=>{
  stored=clone(snapshots.confirmations[9]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();
  await go('C2');change('哪些记录在这次检查范围内？','作者修订的范围');assert.equal(progress(),6);
  assert.ok(screen.getByRole('button',{name:'判断标准，需要重新确认'}));assert.ok(screen.getByRole('button',{name:'范围外与计划，需要重新确认'}));assert.ok(screen.getByRole('button',{name:'多条记录，需要重新确认'}));assert.ok(screen.getByRole('button',{name:'时间与先后，不涉及'}));
  await go('C3');assert.ok(screen.getByText('“对象与范围”改过了，请核对这里引用的做法是否仍适用。原回答已保留。'));assert.equal(calls.length,0);
});

function leaveIsBlocked(){const e=new window.Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented;}
function lastSavedAnswer(key:CoreKey){return calls.filter(c=>c.name==='update').flatMap(c=>c.args[1].questionnaire_edits||[]).filter(e=>e.action==='core_answer'&&e.core_answer.key===key).at(-1)?.core_answer;}

test('mixed source edits confirm the current text once, stay confirmed after same-value save, and leave cleanly',async()=>{
  useFrozenConfirmations=false;stored=clone(snapshots.populated);
  stored.form.basis_file_ids=['source-fix1'];stored.questionnaire!.reference_options=[{file_id:'source-fix1',name:'作者选择的合成资料',version:'source-v1',version_label:'合成版本甲',category:'依据资料'}];
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();await go('C3');
  const rows=stored.questionnaire!.core_questions!,a=rows.find(r=>r.key==='C1')!.core_answer;
  assert.equal(a.key,'C1');if(a.key!=='C1')return;
  const standards=rows.find(r=>r.key==='C3')!.core_answer;assert.equal(standards.key,'C3');if(standards.key!=='C3')return;
  // The final edit is on the first card, after another card was already filled.
  const first=screen.getByRole('heading',{name:a.aspects[0].label}).closest('section')!;
  const second=screen.getByRole('heading',{name:a.aspects[1].label}).closest('section')!;
  fireEvent.click(within(first).getByLabelText('使用所选资料'));
  fireEvent.click(within(first).getByText(/^补充说明或例外（选填）/));
  fireEvent.change(within(first).getByLabelText(/^需要特别说明的核对办法/),{target:{value:'作者补充的例外'}});
  assert.ok(within(first).getByText('例如：哪些情况算、哪些不算'));
  fireEvent.click(within(second).getByLabelText('我来写判断标准'));
  fireEvent.change(within(second).getByLabelText(/^写下主要判断标准/),{target:{value:'作者在第二方面写的判断标准'}});
  fireEvent.change(within(first).getByLabelText(/^需要特别说明的核对办法/),{target:{value:'作者在第一方面最后输入的原话'}});
  assert.equal(leaveIsBlocked(),true);await click('确认这一题');await go('C3');
  assert.ok(screen.getByRole('button',{name:'判断标准，已确认'}));assert.equal(progress(),1);
  assert.equal(lastSavedAnswer('C3').standards.find((s:any)=>s.aspect_id===a.aspects[0].id).method,'作者在第一方面最后输入的原话');
  assert.equal(leaveIsBlocked(),false);await click('保存草稿');
  assert.ok(screen.getByRole('button',{name:'判断标准，已确认'}));assert.equal(progress(),1);assert.equal(leaveIsBlocked(),false);
});

test('ten confirmed requirements can finish with a complete unsaved name; finish saves it before completing',async()=>{
  stored=clone(snapshots.confirmations[9]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();
  await click(/^① 说需求/);change('给这项工作起个名字','作者修改后的名称');await click(/^② 核对做法/);await click('查看已确认内容');
  const complete=screen.getByRole('button',{name:'完成并保存'}) as HTMLButtonElement;
  assert.equal(complete.disabled,false);fireEvent.click(complete);await settle();
  assert.ok(screen.getByText('下面是样式示例，还没有开始检查'));await click('下一步：试一试并发布');
  assert.ok(screen.getByRole('heading',{name:'草稿已完成，尚未生成版本'}));assert.equal(stored.form.name,'作者修改后的名称');assert.equal(leaveIsBlocked(),false);
});

test('all ten question editors submit the last input before confirmation and clear the leave guard after saving',async()=>{
  useFrozenConfirmations=false;await mount();
  const cases:[CoreKey,string,string][]=[['C1','检查方面 1','作者修订方面甲'],['C2','哪些记录在这次检查范围内？','作者修订范围'],
    ['C3','写下主要判断标准','作者修订的判断标准'],['C4','哪些材料或记录，分别能证明什么？','作者修订的材料说明'],
    ['C5','补充说明','作者修订单次办法'],['C6','在什么条件下参与？','作者明确的边界条件'],
    ['C7','用哪些时间记载，分别证明什么？','作者修订的时间记载'],['C8','哪些记录放一起，怎样判断？','作者修订的汇总办法'],
    ['C10','这个结果不能说明什么？','作者修订的结果边界'],['C9','为什么仍能继续判断？','作者说明其他记录足以支持本项判断']];
  for(const [key,label,text] of cases){
    await go(key);
    if(key==='C3'){const section=document.querySelector('.bl-question .bl-subcard')!;fireEvent.click(within(section as HTMLElement).getByLabelText('我来写判断标准'));fireEvent.change(within(section as HTMLElement).getByLabelText(new RegExp('^'+label.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'))),{target:{value:text}});}
    else {
      if(key==='C5')fireEvent.click(screen.getByLabelText('另写处理办法'));
      if(key==='C6')fireEvent.click(screen.getByLabelText('有条件参与'));
      if(key==='C7'){fireEvent.click(screen.getByLabelText('需要判断先后、持续时间或阶段'));change('时间记到什么程度才够判断？','作者要求有完整起止时间');}
      if(key==='C8')fireEvent.click(screen.getByLabelText('相关记录合在一起判断'));
      if(key==='C9')change('怎么处理？','continue');
      change(key==='C5'?'写下处理办法':label,text);
    }
    await click('确认这一题');assert.ok(JSON.stringify(lastSavedAnswer(key)).includes(text),key+' submitted last input');
    await go(key);assert.ok(screen.getByRole('button',{name:new RegExp('^'+model.coreCopy[key].title+'，(已确认|不涉及)$')}),key);
    assert.equal(leaveIsBlocked(),false,key);await click('保存草稿');assert.equal(leaveIsBlocked(),false,key+' same save');
  }
});

test('new rows receive focus in the commit, including consecutive rapid additions',async()=>{
  await mount();
  for(let i=0;i<3;i++){
    fireEvent.click(screen.getByRole('button',{name:'添加一个方面'}));
    const input=screen.getByLabelText('检查方面 '+(i+3));assert.equal(document.activeElement?.id,input.id);
    fireEvent.change(document.activeElement!,{target:{value:'作者新增方面 '+i}});
  }
  await go('C10');
  const original=screen.getAllByLabelText(/^结论用词 \d+$/).length;
  for(let i=0;i<3;i++){
    fireEvent.click(screen.getByRole('button',{name:'添加一个结论词'}));
    const input=screen.getByLabelText('结论用词 '+(original+i+1));assert.equal(document.activeElement?.id,input.id);
    fireEvent.change(document.activeElement!,{target:{value:'作者新增用词 '+i}});
  }
  await go('C6');fireEvent.click(screen.getByLabelText('有条件参与'));fireEvent.click(screen.getByRole('button',{name:'添加不同处理'}));assert.equal(document.activeElement?.id,screen.getByLabelText('是哪种情况？').id);
  await go('C9');fireEvent.click(screen.getByRole('button',{name:'添加差异'}));assert.equal(document.activeElement?.id,screen.getByLabelText('缺少什么，或有什么矛盾？').id);
});

async function mountTransfer(onBatch:()=>Promise<void>,grouped=false,onRevise?:()=>Promise<void>,onSingle?:()=>Promise<void>) {
  stored=clone(snapshots.populated);
  if(grouped)stored.questionnaire!.groups=[];
  stored.questionnaire!.light_material='record';
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);
  render(<Harness recordOnly onBatch={onBatch} onRevise={onRevise} onSingle={onSingle}/>);await settle();
  await go('C2');
}
test('c6 keystrokes arriving during a save still require saving before switching',async()=>{
  let transferred='';
  await mountTransfer(async()=>{transferred=(stored.questionnaire!.core_questions!.find(row=>row.key==='C2')!.core_answer as any).note;});
  change('特殊情况再补一句','原备注');
  let release!:()=>void;gate=new Promise(resolve=>{release=resolve;});
  fireEvent.click(screen.getByRole('button',{name:'保存草稿'}));await settle();
  change('特殊情况再补一句','原备注，按页签字');
  await act(async()=>{release();});gate=null;await settle();
  assert.equal(lastSavedAnswer('C2').note,'原备注');
  await click('改做批量');
  assert.equal(transferred,'');
  await click('保存草稿');
  await click('改做批量');
  const saved=(stored.questionnaire!.core_questions!.find(row=>row.key==='C2')!.core_answer as any).note;
  assert.equal(saved,'原备注，按页签字');
  assert.equal(transferred,saved);
  assert.deepEqual(calls.filter(call=>call.name==='update').flatMap(call=>call.args[1].questionnaire_edits||[])
    .filter(edit=>edit.core_answer?.key==='C2').map(edit=>edit.core_answer.note),['原备注','原备注，按页签字']);
});
test('c4 a failed switch save keeps the text in the questionnaire and creates no draft',async()=>{
  let switched=false;
  await mountTransfer(async()=>{switched=true;});
  change('特殊情况再补一句','继续保留这段文字');
  saveFailure=true;
  await click('保存草稿');await click('改做批量');
  assert.equal(switched,false);
  assert.equal((screen.getByLabelText(/^特殊情况再补一句/) as HTMLTextAreaElement).value,'继续保留这段文字');
  assert.ok(screen.getByText('当前填写没有保存成功，仍在这份问卷里。请重试。'));
});

async function openTransferShape() {
  fireEvent.click(screen.getByText('进阶（可选）',{selector:'summary',exact:false}));await settle();
  const table=screen.getByText('按表格补充细节',{selector:'summary'}).parentElement as HTMLDetailsElement;
  table.open=true;fireEvent(table,new dom.window.Event('toggle',{bubbles:false}));await settle();
  const output=within(table).getByText('结果栏目与排序',{selector:'summary'}).parentElement as HTMLDetailsElement;
  output.open=true;fireEvent(output,new dom.window.Event('toggle',{bubbles:false}));await settle();
}
for(const field of ['展示范围','章节名称'] as const)test('c5 switching waits for an unadopted '+field,async()=>{
  let switched=0;
  await mountTransfer(async()=>{switched++;});
  await openTransferShape();
  assert.equal(leaveIsBlocked(),false);
  if(field==='展示范围'){
    fireEvent.change(screen.getByLabelText('展示范围'),{target:{value:'all'}});
  }else{
    fireEvent.change(screen.getByLabelText('输出结构'),{target:{value:'sections'}});
    await click('添加空白章节');
    change('章节名称 1','按页列出签署日期');
  }
  await click('改做批量');
  assert.equal(switched,0);
  assert.ok(screen.getByRole('alert').textContent?.includes('采用结果样式'));
  assert.equal((screen.getByLabelText(field==='展示范围'?'展示范围':'章节名称 1') as HTMLInputElement).value,
    field==='展示范围'?'all':'按页列出签署日期');
  assert.equal(leaveIsBlocked(),true);
});

test('c5 switching persists advanced registration before it opens the next draft',async()=>{
  let savedBeforeSwitch=false;
  await mountTransfer(async()=>{
    savedBeforeSwitch=calls.some(call=>call.name==='update'&&call.args[1].questionnaire_edits?.some(
      (edit:any)=>edit.action==='register_items'&&edit.registration_rows[0].label==='签署日期'));
  },true);
  await openTransferShape();
  await click('添加空白登记行');
  change('登记项名称','签署日期');
  await click('改做批量');
  assert.equal(savedBeforeSwitch,false);
  await click('保存草稿');await click('改做批量');
  assert.equal(savedBeforeSwitch,true);
});

async function stageSecondClause(onBatch:()=>Promise<void>){
  const fixtures=JSON.parse(gunzipSync(readFileSync('../tasks/b1-authoring/burden-ui-fixtures.json.gz')).toString());
  stored=clone(snapshots.populated);
  stored.questionnaire={...stored.questionnaire!,light_material:'record',
    groups:fixtures.ppi_staged.questionnaire.groups,questions:fixtures.ppi_staged.questionnaire.questions,
    shared_decisions:fixtures.ppi_staged.questionnaire.shared_decisions};
  stored.form.basis_file_ids=['fixture-file'];
  window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);
  render(<Harness recordOnly onBatch={onBatch}/>);await settle();
  await openTransferShape();
  fireEvent.click(screen.getByText('字段与情形缺口',{selector:'summary'}));await settle();
  await click(/^没有记载／未读完／看不清 ·/);
  const group=within(screen.getByRole('heading',{name:'没有记载／未读完／看不清'}).closest('section')!);
  fireEvent.change(group.getByRole('combobox',{name:'回答 1 处理方式'}),{target:{value:'source'}});await settle();
  fireEvent.change(screen.getByLabelText('选择原文资料'),{target:{value:'fixture-file'}});await settle();
  fireEvent.click(screen.getByRole('radio',{name:/第 1 页/}));
  change('此条款适用于本题的范围和前提','第一条适用范围');
  await click('将原条款放入本题候选');
  fireEvent.click(screen.getByRole('radio',{name:/第 2 页/}));
  const premise='仅当原页签署完整时适用';
  change('此条款适用于本题的范围和前提',premise);
  return premise;
}

test('c6 a second staged clause stays in the questionnaire until it is added or cleared',async()=>{
  let switches=0;
  const premise=await stageSecondClause(async()=>{switches++;});
  await click('改做批量');
  assert.equal(switches,0);
  assert.equal((screen.getByLabelText('此条款适用于本题的范围和前提') as HTMLTextAreaElement).value,premise);
  assert.match(screen.getByRole('alert').textContent||'',/放入本题候选/);
  await click('保存草稿');
  assert.equal(leaveIsBlocked(),true,'saving the first candidate must not clear the second premise');
  assert.equal(calls.filter(call=>call.name==='update').some(call=>JSON.stringify(call.args).includes(premise)),false);
  change('此条款适用于本题的范围和前提','');await settle();
  assert.equal(leaveIsBlocked(),false,'clearing the staged premise restores the saved state');
  change('此条款适用于本题的范围和前提',premise);
  await click('将原条款放入本题候选');
  await click('保存草稿');
  assert.ok(calls.some(call=>call.name==='update'&&JSON.stringify(call.args).includes(premise)));
  await click('改做批量');
  assert.equal(switches,1);
});

test('c7 switching topic tables retains a staged premise and resumes once clean',async()=>{
  const premise=await stageSecondClause(async()=>{});
  await click('保存草稿');
  assert.equal(calls.filter(call=>call.name==='update').some(call=>JSON.stringify(call.args).includes(premise)),false);
  await click(/^记载冲突／记录无效／含义不明 ·/);
  assert.ok(screen.getByRole('heading',{name:'没有记载／未读完／看不清'}));
  assert.equal((screen.getByLabelText('此条款适用于本题的范围和前提') as HTMLTextAreaElement).value,premise);
  assert.match(screen.getByRole('alert').textContent||'',/放入本题候选/);
  change('此条款适用于本题的范围和前提','');await settle();
  await click(/^记载冲突／记录无效／含义不明 ·/);
  assert.ok(screen.getByRole('heading',{name:'记载冲突／记录无效／含义不明'}));
  await click(/^没有记载／未读完／看不清 ·/);
  assert.ok(screen.getByRole('heading',{name:'没有记载／未读完／看不清'}));
});

for(const entry of ['改做批量','改做单份','修改我的要求'] as const)test('c7 '+entry+' leaves when shape matches the saved value',async()=>{
  const actions:string[]=[];
  await mountTransfer(async()=>{actions.push('改做批量');},false,async()=>{actions.push('修改我的要求');},
    async()=>{actions.push('改做单份');});
  await click(entry);
  assert.deepEqual(actions,[entry]);
  await openTransferShape();
  const range=screen.getByLabelText('展示范围') as HTMLSelectElement;
  assert.equal(range.value,'');
  fireEvent.change(range,{target:{value:'all'}});
  await click(entry);
  assert.deepEqual(actions,[entry]);
  fireEvent.change(range,{target:{value:''}});
  await click('保存草稿');
  await click(entry);
  assert.deepEqual(actions,[entry,entry]);
  assert.equal(leaveIsBlocked(),false);
});

test('c7 restoring the last saved note releases the leave check without saving again',async()=>{
  let switches=0;
  await mountTransfer(async()=>{switches++;});
  change('特殊情况再补一句','刚保存的备注');await click('保存草稿');
  assert.equal(lastSavedAnswer('C2').note,'刚保存的备注');
  const saves=calls.filter(call=>call.name==='update').length;
  change('特殊情况再补一句','临时追加的备注');await click('改做批量');
  assert.equal(switches,0);
  change('特殊情况再补一句','刚保存的备注');
  assert.equal(leaveIsBlocked(),false);
  await click('改做批量');
  assert.equal(switches,1);
  assert.equal(calls.filter(call=>call.name==='update').length,saves);
});

test('c7 choosing another draft locks the old questionnaire until the read completes',async()=>{
  await mountTransfer(async()=>{});
  otherDraft={...clone(stored),form_draft_id:'another-draft',form:{...stored.form,name:'另一份合成草稿'}};
  let release!:()=>void;
  loadGate=new Promise<void>(resolve=>{release=resolve;});
  await click('继续填写');
  await click(/^另一份合成草稿 ·/);
  const input=screen.getByLabelText(/^特殊情况再补一句/);
  try{
    assert.equal(input.matches(':disabled'),true);
    assert.equal(new URL(window.location.href).searchParams.get('draft_id'),stored.form_draft_id);
  }finally{await act(async()=>{release();});}
  await settle();
  assert.match(window.location.search,/draft_id=another-draft/);
  await go('C2');
  assert.equal(screen.getByLabelText(/^特殊情况再补一句/).matches(':disabled'),false);
});

test('c7 choosing a listed draft checks again before leaving',async()=>{
  await mountTransfer(async()=>{});
  otherDraft={...clone(stored),form_draft_id:'another-draft',form:{...stored.form,name:'另一份合成草稿'}};
  await click('继续填写');
  change('特殊情况再补一句','在草稿列表打开后更新的备注');
  await click(/^另一份合成草稿 ·/);
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'),stored.form_draft_id);
  assert.equal((screen.getByLabelText(/^特殊情况再补一句/) as HTMLTextAreaElement).value,'在草稿列表打开后更新的备注');
  assert.match(screen.getByRole('alert').textContent||'',/先保存草稿/);
});

test('c8 a failed read of another draft allows saving the current note before retrying',async()=>{
  await mountTransfer(async()=>{});
  otherDraft={...clone(stored),form_draft_id:'another-draft',form:{...stored.form,name:'另一份合成草稿'}};
  await click('继续填写');
  loadFailure=true;
  await click(/^另一份合成草稿 ·/);
  const input=screen.getByLabelText(/^特殊情况再补一句/) as HTMLTextAreaElement;
  assert.equal(input.matches(':disabled'),false);
  loadFailure=false;
  const reads=()=>loadCalls.filter(id=>id==='another-draft').length;
  assert.equal(reads(),1);
  change('特殊情况再补一句','读取失败后补写的内容');
  await click('重新读取草稿');
  assert.equal(input.value,'读取失败后补写的内容');
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'),stored.form_draft_id);
  assert.ok(screen.getByText(/请先保存草稿，再离开/));
  assert.equal(reads(),1);
  assert.equal(screen.getByRole('button',{name:'保存草稿'}).matches(':disabled'),false);
  await click('保存草稿');
  assert.equal(lastSavedAnswer('C2').note,'读取失败后补写的内容');
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'),stored.form_draft_id);
  await click('重新读取草稿');
  assert.equal(reads(),2);
  assert.match(window.location.search,/draft_id=another-draft/);
});

test('c8 a failed read of the current draft still prevents saving it',async()=>{
  await mountTransfer(async()=>{});
  loadFailure=true;
  await act(async()=>{await loadForTest(stored.form_draft_id);});await settle();
  change('特殊情况再补一句','当前稿重新读取成功前保留这段');
  const save=screen.getByRole('button',{name:'保存草稿'});
  assert.equal(save.matches(':disabled'),true);
  fireEvent.click(save);await settle();
  assert.equal(calls.some(call=>call.name==='update'||call.name==='create'),false);
  loadFailure=false;
  await click('重新读取草稿');
  assert.equal(screen.getByRole('button',{name:'保存草稿'}).matches(':disabled'),false);
});

for(const saveFirst of [false,true])test('c8 adopting a section shape allows batch transfer'+(saveFirst?' after saving the draft':''),async()=>{
  let switches=0;
  await mountTransfer(async()=>{switches++;});
  await openTransferShape();
  fireEvent.change(screen.getByLabelText('输出结构'),{target:{value:'sections'}});
  fireEvent.change(screen.getByLabelText('展示范围'),{target:{value:'all'}});
  await click('添加空白章节');
  change('章节名称 1','按页列出签署日期');
  await click('采用结果样式');
  assert.equal(calls.filter(call=>call.name==='confirm-shape').length,1);
  if(saveFirst)await click('保存草稿');
  await click('改做批量');
  assert.equal(switches,1);
  assert.equal(leaveIsBlocked(),false);
});

for(const field of ['展示范围','章节名称'] as const)test('c6 revise requirement retains '+field,async()=>{
  let revisions=0;
  await mountTransfer(async()=>{},false,async()=>{revisions++;});
  await openTransferShape();
  if(field==='展示范围')fireEvent.change(screen.getByLabelText('展示范围'),{target:{value:'all'}});
  else{
    fireEvent.change(screen.getByLabelText('输出结构'),{target:{value:'sections'}});
    await click('添加空白章节');
    change('章节名称 1','按页列出签署日期');
  }
  await click('修改我的要求');
  assert.equal(revisions,0);
  assert.match(screen.getByRole('alert').textContent||'',/采用结果样式/);
  assert.equal((screen.getByLabelText(field==='展示范围'?field:'章节名称 1') as HTMLInputElement).value,
    field==='展示范围'?'all':'按页列出签署日期');
});

for(const entry of ['改做批量','改做单份','修改我的要求'] as const)test('c6 '+entry+' requires saving current text and proceeds once saved',async()=>{
  const actions:string[]=[];
  await mountTransfer(async()=>{actions.push('改做批量');},false,async()=>{actions.push('修改我的要求');},
    async()=>{actions.push('改做单份');});
  change('特殊情况再补一句','作者还没保存的问卷备注');
  await click(entry);
  assert.deepEqual(actions,[]);
  assert.match(screen.getByRole('alert').textContent||'',/先保存草稿/);
  await click('保存草稿');
  assert.equal(leaveIsBlocked(),false);
  await click(entry);
  assert.deepEqual(actions,[entry]);
});

test('c6 returning and resuming another draft use the same check',async()=>{
  await mountTransfer(async()=>{});
  const windowsConfirm=dom.window.confirm;
  let confirmations=0;
  dom.window.confirm=()=>{confirmations++;return true;};
  try{
    change('特殊情况再补一句','返回之前的未保存内容');
    assert.equal(fireEvent.click(screen.getByRole('link',{name:'返回'})),false);
    assert.equal(confirmations,0);
    assert.match(screen.getByRole('alert').textContent||'',/先保存草稿/);
    await click('继续填写');
    assert.equal(screen.queryByRole('dialog'),null);
    assert.equal((screen.getByLabelText(/^特殊情况再补一句/) as HTMLTextAreaElement).value,'返回之前的未保存内容');
    await click('保存草稿');
    await click('继续填写');
    assert.ok(screen.getByRole('dialog'));
  }finally{dom.window.confirm=windowsConfirm;}
});

test('c6 the editor is locked while a saved questionnaire opens another draft',async()=>{
  let release!:()=>void;
  const switching=new Promise<void>(resolve=>{release=resolve;});
  await mountTransfer(()=>switching);
  fireEvent.click(screen.getByRole('button',{name:'改做批量'}));await settle();
  const input=screen.getByLabelText(/^特殊情况再补一句/);
  assert.equal(input.matches(':disabled'),true);
  await act(async()=>{release();});
  assert.equal(input.matches(':disabled'),false);
});

test('saving unconfirmed text clears the saved indicator and leave guard; only a real later edit blocks leaving',async()=>{
  await mount();await go('C2');change('哪些记录在这次检查范围内？','作者尚未确认但需要保存的范围');
  assert.equal(leaveIsBlocked(),true);await click('保存草稿');
  assert.equal(leaveIsBlocked(),false);assert.equal(progress(),0);
  assert.equal(document.querySelector('.bl-footer-actions>span')!.textContent,'已保存');
  change('哪些记录在这次检查范围内？','作者在保存后继续填写的范围');assert.equal(leaveIsBlocked(),true);
  assert.equal(document.querySelector('.bl-footer-actions>span')!.textContent,'有更改未保存');
});

test('confirmation waits for the in-flight save and confirms the displayed input only once',async()=>{
  useFrozenConfirmations=false;await mount();await go('C2');change('哪些记录在这次检查范围内？','作者点击确认前的最后输入');
  let release!:()=>void;gate=new Promise<void>(resolve=>{release=resolve;});
  fireEvent.click(screen.getByRole('button',{name:'确认这一题'}));await settle();
  assert.equal(calls.filter(c=>c.name==='confirm').length,0);
  assert.equal((screen.getByRole('button',{name:'确认这一题'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(screen.getByRole('button',{name:'确认这一题'}));
  await act(async()=>{release();await new Promise(resolve=>setTimeout(resolve,40));});gate=null;
  assert.equal(calls.filter(c=>c.name==='confirm').length,1);assert.equal(lastSavedAnswer('C2').range,'作者点击确认前的最后输入');
  await go('C2');assert.ok(screen.getByRole('button',{name:'对象与范围，已确认'}));assert.equal(leaveIsBlocked(),false);
});

test('an incomplete optional row explains the disabled completion and its action opens the place to fix it',async()=>{
  stored=clone(snapshots.confirmations[9]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();
  fireEvent.click(screen.getByText('进阶（可选）'));fireEvent.click(screen.getByText('按表格补充细节'));await settle();
  const register=screen.getByText('表格式登记方面、字段与情形').closest('details');if(register&&!register.open)fireEvent.click(register.querySelector('summary')!);
  await click('添加空白登记行');
  assert.equal((screen.getByRole('button',{name:'完成并保存'}) as HTMLButtonElement).disabled,true);
  assert.ok(screen.getByText('进阶中还有未保存的填写内容，请先保存草稿或回去补全。'));
  (screen.getByText('进阶（可选）').closest('details')!).open=false;
  await click('去处理');assert.equal(document.activeElement?.id,'light-advanced-details');
  assert.equal(screen.getByText('进阶（可选）').closest('details')!.open,true);assert.equal(leaveIsBlocked(),true);
});

test('the footer keeps fixed geometry and the primary action in the rightmost reserved slot',async()=>{
  const original=window.HTMLElement.prototype.getBoundingClientRect;
  window.HTMLElement.prototype.getBoundingClientRect=function(){return this.id==='light-filling'?{left:240,width:1100,right:1340,top:60,bottom:900,height:840,x:240,y:60,toJSON(){}}:original.call(this);};
  try {
    await mount();const main=document.getElementById('light-filling')!;
    assert.equal(main.style.getPropertyValue('--bl-footer-left'),'276px');assert.equal(main.style.getPropertyValue('--bl-footer-width'),'1028px');
    const footer=document.querySelector('.bl-footer')!;
    function slots(){const actions=footer.querySelector('.bl-footer-actions')!;assert.equal(actions.children[1].textContent,'保存草稿');assert.equal(actions.lastElementChild!.textContent,'确认这一题');}
    slots();await go('C6');fireEvent.click(screen.getByLabelText('有条件参与'));await click('添加不同处理');slots();
    assert.equal(window.getComputedStyle(footer).position,'fixed');assert.equal(window.getComputedStyle(footer).bottom,'16px');assert.equal(window.getComputedStyle(footer).height,'96px');
    assert.equal(window.getComputedStyle(footer.querySelector('.bl-footer-actions')!).gridTemplateColumns,'184px 112px 176px');
  } finally {window.HTMLElement.prototype.getBoundingClientRect=original;}
});

test('the summary footer keeps the back button at natural width on the left and save actions on the right',async()=>{
  stored=clone(snapshots.confirmations[9]);window.history.replaceState(null,'','/skill-studio/create?draft_id='+stored.form_draft_id);render(<Harness/>);await settle();
  await click('查看已确认内容');
  assert.ok(screen.getByRole('heading',{level:1,name:'系统会这样理解你的要求'}));
  const back=screen.getByRole('button',{name:'返回核对'}),footer=back.closest('.bl-footer')!;
  assert.equal(footer.firstElementChild,back);
  assert.equal(window.getComputedStyle(back).justifySelf,'start');
  assert.equal(window.getComputedStyle(back).width,'auto');
  assert.equal(window.getComputedStyle(footer).position,'fixed');
  assert.equal(window.getComputedStyle(footer).gridTemplateColumns,'minmax(0,1fr) auto');
  const actions=footer.querySelector('.bl-footer-actions')!;
  assert.equal(window.getComputedStyle(actions).gridTemplateColumns,'184px 112px 176px');
  assert.equal(actions.children[1],within(footer as HTMLElement).getByRole('button',{name:'保存草稿'}));
  assert.equal(actions.lastElementChild,within(footer as HTMLElement).getByRole('button',{name:'完成并保存'}));
  assert.equal(footer.querySelectorAll('button').length,3);
  await click('返回核对');assert.ok(document.getElementById('light-question-title'));
});
