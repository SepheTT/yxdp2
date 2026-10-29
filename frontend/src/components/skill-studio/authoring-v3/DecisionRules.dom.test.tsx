import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {test,afterEach} from 'node:test';
import React,{useState} from 'react';
import {JSDOM} from 'jsdom';
import type {AuthoringFormDraft,AbilityAuthoringFormInput,DecisionRules,DecisionPublishGate} from '@/lib/api';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/skill-studio/create?draft_id=d',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
dom.window.HTMLElement.prototype.scrollIntoView=()=>undefined;
dom.window.HTMLElement.prototype.focus=()=>undefined;
dom.window.HTMLElement.prototype.hasPointerCapture=()=>false;
dom.window.HTMLElement.prototype.setPointerCapture=()=>undefined;
dom.window.HTMLElement.prototype.releasePointerCapture=()=>undefined;
globalThis.fetch=async()=>{throw new Error('No real network in rules DOM tests');};
const api=require('@/lib/api');
const {render,screen,fireEvent,cleanup,waitFor,within}=require('@testing-library/react');
let saved:AuthoringFormDraft, calls:{name:string;args:any[]}[]=[],fail=false;
let listedFiles:any[]=[], unavailableFile=false;
let gate:DecisionPublishGate={ready:true,items:[]};
function rule():DecisionRules {
  return {schema_version:'decision/v1',title:'本院评分',inputs:[{id:'score',label:'总分',instruction:'填写医院已核对的总分',type:'number',domain:{min:0,max:100},group:'评分资料',missing:{action:'unknown'},basis:{quote:'总分达到70分为通过'}}],
    calculations:[{id:'total',label:'计入的总分',op:'sum',terms:[{ref:'score'}],init:0,max:100,group:'评分办法',basis:{quote:'满分100分'}}],checks:[],manual:[],
    conclusion:{label:'建议',mode:'disjoint',unmatched:'manual',options:[{id:'yes',label:'通过'},{id:'no',label:'不通过'}],rows:[
      {id:'low',label:'较低分数',when:{op:'lt',left:{ref:'total'},right:{literal:70}},result:'no'},
      {id:'high',label:'较高分数',when:{op:'gte',left:{ref:'total'},right:{literal:70}},result:'yes'}]}};
}
function draft(pending=true):AuthoringFormDraft {
  return projectChapters({form_draft_id:'d',schema_version:'authoring_form_v1',revision:1,state:'editing',created_at:'',updated_at:'',decision_hash:'a'.repeat(64),decision_confirmed:false,
    decision_validation:{valid:true,errors:[],hints:[]},assist:{},form:{name:'评分',purpose:'评分',input:'',checks:'本院标准',steps:'',output:'建议',basis:'',notes:'',assets:[],basis_file_ids:[],decision:rule(),
      questions:pending?[{id:'missing_score',rule_id:'score',question:'找不到总分时怎么算？',quote:'本院标准',options:['资料不足时待人工判断','按本院办法计分'],status:'open'}]:[]}});
}
function projectChapters(d:AuthoringFormDraft):AuthoringFormDraft {
  const r=(d.form as AbilityAuthoringFormInput).decision!;
  const groups:Record<string,any[]>={};
  const lookup:Record<string,any>={};
  for(const key of ['inputs','calculations','checks','manual'] as const) for(const n of r[key]) {
    const group=n.group || (key==='inputs'?'需要核对的资料':key==='manual'?'哪些情况需要人工判断':'评分办法');
    (groups[group] ||= []).push(n);lookup[n.id]=n;
  }
  groups['哪些情况需要人工判断'] ||= [];
  (groups['最后怎样给建议'] ||= []).push(r.conclusion);
  function refs(v:any):string[]{return Array.isArray(v)?v.flatMap(refs):v && typeof v==='object'?Object.entries(v).flatMap(([k,c])=>k==='ref' && typeof c==='string'?[c.split('.')[0]]:refs(c)):[];}
  return {...d,decision_chapters:Object.entries(groups).map(([id,nodes])=>{
    const deps:Record<string,any>={},pending=refs(nodes);
    while(pending.length){const key=pending.pop()!;if(lookup[key] && !deps[key]){deps[key]=lookup[key];pending.push(...refs(lookup[key]));}}
    const content_hash=createHash('sha256').update(JSON.stringify([nodes,deps])).digest('hex');
    return {id,content_hash,reviewed:d.decision_chapters?.some(c=>c.id===id && c.content_hash===content_hash && c.reviewed) || false};
  })};
}
async function checkAllChapters(){
  for(const box of screen.getAllByRole('checkbox',{name:/我已对照原文核对这一章/})){
    if(!(box as HTMLInputElement).checked){fireEvent.click(box);await waitFor(()=>assert.equal((box as HTMLInputElement).checked,true));}
  }
}
const clone=<T,>(value:T):T=>structuredClone(value);
function record(name:string,args:any[]){calls.push({name,args});}
const standardFile={file_id:'guide',original_name:'中国医疗机构药品评价与遴选快速指南(第三版)',lifecycle_status:'active',doc_type:'guideline',availability_state:'ready',is_searchable:true};
const fakeApi={...api,
  getFeatureFlags:async()=>({system_kb_tab:false}),listLibraryFolders:async()=>({folders:[]}),
  listLibraryFiles:async()=>({items:listedFiles,total:listedFiles.length,page:1,page_size:20}),
  getLibraryFile:async(id:string)=>{record('file',[id]);if(unavailableFile)throw new Error('access revoked');return {...standardFile,file_id:id};},
  identifyDecisionRules:async(...args:any[])=>{record('identify',args);return {status:'done',revision:1,has_fixed_rules:false,assist:{decision_identification:{status:'done',revision:1,has_fixed_rules:false}}};},
  draftDecisionRules:async(...args:any[])=>{record('draft',args);return {status:'done',draft:saved};},
  getAuthoringForm:async()=>saved,
  saveDecisionRules:async(...args:any[])=>{record('save',args);if(fail)throw new api.ApiRequestError(409,'changed');saved=projectChapters({...saved,revision:saved.revision+1,form:{...(saved.form as AbilityAuthoringFormInput),decision:args[2],questions:args[3]},assist:{decision_edited_ids:['score','total']}});return clone(saved);},
  skipDecisionQuestion:async(...args:any[])=>{record('skip',args);const f=saved.form as AbilityAuthoringFormInput;saved={...saved,revision:saved.revision+1,form:{...f,questions:f.questions?.map(q=>q.id===args[2]?{...q,status:'skipped'}:q)}};return clone(saved);},
  answerDecisionRule:async(...args:any[])=>{record('answer',args);if(args[3]==='改成医院确认的总分')return {...await fakeApi.proposeDecisionChange('d',args[1],'score',args[3]),question_id:args[2]};const f=saved.form as AbilityAuthoringFormInput;saved={...saved,revision:saved.revision+1,form:{...f,questions:f.questions?.map(q=>q.id===args[2]?{...q,status:'answered',answer:args[3]}:q)}};return {status:'applied',draft:clone(saved)};},
  proposeDecisionChange:async(...args:any[])=>{record('proposal',args);if(fail)throw new api.ApiRequestError(409,'changed');const decision=clone((saved.form as AbilityAuthoringFormInput).decision!);decision.inputs[0].instruction='按本院已确认的总分填写';
    return {status:'done',revision:saved.revision,target_id:args[2],instruction:args[3],decision,before:['原先填写总分'],after:['按本院已确认的总分填写'],affected_examples:null,validation:{valid:true,errors:[],hints:[]}};},
  cancelDecisionProposal:async(...args:any[])=>{record('cancel-proposal',args);if(fail)throw new api.ApiRequestError(409,'changed');saved=clone(saved);delete saved.assist?.decision_proposal;return clone(saved);},
  reviewDecisionChapter:async(...args:any[])=>{record('chapter',args);if(fail)throw new api.ApiRequestError(409,'changed');saved={...saved,revision:saved.revision+1,decision_chapters:saved.decision_chapters?.map(c=>c.id===args[2]?{...c,reviewed:args[4]}:c)};return clone(saved);},
  confirmDecisionRules:async(...args:any[])=>{record('confirm',args);return {...saved,decision_confirmed:true};},
  calculateDecisionRules:async(...args:any[])=>{record('calculate',args);if(args[2].calculations[0]?.op==='ratio') return {conclusion:{id:'low',label:'未达满分',reasons:[]},scores:[{label:'经济性得分',value:1.5}],explanation:'最低治疗费用 ÷ 评价药品治疗费用 × 3，最高 3 分；本次结果 1.5'};return {conclusion:{id:args[3].score.status==='value'?'yes':'manual',label:args[3].score.status==='value'?'通过':'待人工判断',reasons:[]},scores:[{label:'总分',value:args[3].score.status==='value'?args[3].score.value:null}],explanation:'总分达到或超过70'};},
  getSkillDetail:async()=>({visibility_scope:'user'}),listSkillVersions:async()=>[],getDecisionPublishGate:async(...args:any[])=>{record('gate',args);return clone(gate);},
  publishSkillVersion:async(...args:any[])=>{record('publish',args);return {};},
};
require.cache[require.resolve('@/lib/api')]={id:require.resolve('@/lib/api'),filename:require.resolve('@/lib/api'),loaded:true,exports:fakeApi} as any;
const {DecisionRules:RulesView}=require('./DecisionRules');
const {DecisionSource}=require('./DecisionSource');
const {StepNav}=require('./AbilitySteps');
const {PublishControls}=require('./PublishControls');
function Harness({pending=true,shapeConfirmed=true}:{pending?:boolean;shapeConfirmed?:boolean}) {
  const [value,setValue]=useState(()=>{saved=draft(pending);return saved;});
  return <RulesView draft={value} disabled={false} dirty={false} shapeConfirmed={shapeConfirmed} onSaved={async(v:AuthoringFormDraft)=>{saved=v;setValue(v);}} onNext={()=>record('next',[])}/>;
}
afterEach(()=>{cleanup();calls=[];fail=false;listedFiles=[];unavailableFile=false;gate={ready:true,items:[]};});
test('ordinary work retains the original step names and has no scoring UI',async()=>{
  const value=draft(false);delete (value.form as AbilityAuthoringFormInput).decision;
  render(<><StepNav step={2} states={{1:'done',2:'todo',3:'todo',4:'todo'}} notes={{}} onOpen={()=>{}}/>
    <DecisionSource draft={value} form={value.form} assist={{decision_identification:{status:'done',revision:1,has_fixed_rules:false}}} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/></>);
  assert.ok(screen.getByText('③ 确认结果样子'));assert.equal(screen.queryByText('评分标准从哪里来？'),null);assert.equal(screen.queryByText('评分规则'),null);
});
test('step ② lets the author choose a standard and drafts only after a choice',async()=>{
  saved=draft();const value=clone(saved);delete (value.form as AbilityAuthoringFormInput).decision;
  render(<DecisionSource draft={value} form={value.form} assist={{decision_identification:{status:'done',revision:1,has_fixed_rules:true,reason:'有固定的总分标准'}}} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>record('loaded',[])} onNext={()=>record('next',[])}/>);
  assert.equal(calls.length,0);assert.equal(screen.getAllByRole('radio').some((r:any)=>r.checked),false);
  fireEvent.click(screen.getByLabelText('我直接写本院的标准'));
  fireEvent.change(screen.getByLabelText('本院的评分标准'),{target:{value:'70分及以上通过'}});
  fireEvent.click(screen.getByRole('button',{name:'整理评分规则'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='loaded')));
  assert.equal(calls.find(c=>c.name==='draft')?.args[2].text,'70分及以上通过');
});
test('step ② lets the author declare no rule table is needed, bound to this revision',async()=>{
  saved=draft();const value=clone(saved);delete (value.form as AbilityAuthoringFormInput).decision;let assist:any=null;
  const view=render(<DecisionSource draft={value} form={value.form} assist={{decision_identification:{status:'done',revision:1,has_fixed_rules:true,reason:'结论三选一'}}} dirty={false} disabled={false} names={{}} onAssist={(a:any)=>{assist=a;}} onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'这个技能不需要规则表（按我的描述判断）'}));
  await waitFor(()=>assert.ok(assist));
  const call=calls.find(c=>c.name==='identify');assert.deepEqual(call?.args,['d',1,true]);
  view.rerender(<DecisionSource draft={value} form={value.form} assist={{decision_identification:{status:'done',revision:1,has_fixed_rules:false,author_declined:true,reason:'你选择了不用规则表，按描述判断。'}}} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.ok(screen.getByText('你选择了不用规则表，按描述判断。'));assert.equal(screen.queryByText('评分标准从哪里来？'),null);
  calls=[];fireEvent.click(screen.getByRole('button',{name:'请助手重新识别'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='identify')));assert.deepEqual(calls.find(c=>c.name==='identify')?.args,['d',1,false]);
});
test('saved rules can choose a new source, cancel replacement, then explicitly redraft',async()=>{
  saved=draft();const value=clone(saved);
  render(<DecisionSource draft={value} form={value.form} assist={{}} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>record('loaded',[])} onNext={()=>record('next',[])}/>);
  fireEvent.click(screen.getByRole('button',{name:'重新整理评分规则'}));
  fireEvent.click(screen.getByLabelText('我直接写本院的标准'));
  fireEvent.change(screen.getByLabelText('本院的评分标准'),{target:{value:'新版标准'}});
  fireEvent.click(screen.getByRole('button',{name:'整理评分规则'}));
  assert.ok(screen.getByText('会替换当前评分规则，已回答的问题和已存的对照例子需要重新核对。'));
  assert.equal(calls.some(c=>c.name==='draft'),false);
  fireEvent.click(screen.getByRole('button',{name:'取消'}));
  assert.equal(calls.some(c=>c.name==='draft'),false);
  fireEvent.click(screen.getByRole('button',{name:'整理评分规则'}));
  fireEvent.click(screen.getByRole('button',{name:'确认重新整理'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='loaded')));
  assert.deepEqual(calls.find(c=>c.name==='draft')!.args,['d',1,{source:'text',text:'新版标准',file_ids:[]}]);
});
function identifiedSource() {
  const value=draft();delete (value.form as AbilityAuthoringFormInput).decision;
  value.assist={decision_identification:{status:'done',revision:1,has_fixed_rules:true,source_file_ids:['guide'],
    sources:[{file_id:'guide',source:'library',name:standardFile.original_name}]}};
  return value;
}
test('assistant-found standard drafts in one click without opening the picker',async()=>{
  const value=identifiedSource();saved=draft(false);
  render(<DecisionSource draft={value} form={value.form} assist={value.assist} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>record('loaded',[])} onNext={()=>{}}/>);
  assert.ok(screen.getByText(`助手找到：《${standardFile.original_name}》`));
  fireEvent.click(screen.getByRole('button',{name:'用这份'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='loaded')));
  assert.deepEqual(calls.find(c=>c.name==='draft')!.args[2],{source:'library',file_ids:['guide'],text:''});
  assert.equal(screen.queryByRole('dialog'),null);
});
for(const entry of ['换一份','从资料库选择']) test(`${entry} preselects the found standard even outside the current page`,async()=>{
  const value=identifiedSource();saved=draft(false);
  render(<DecisionSource draft={value} form={value.form} assist={value.assist} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(entry==='换一份'?screen.getByRole('button',{name:entry}):screen.getByLabelText(entry));
  const dialog=await screen.findByRole('dialog');
  await waitFor(()=>assert.ok(within(dialog).getByText(/已选 1/)));
  assert.ok(within(dialog).getByText(standardFile.original_name));
  assert.equal(calls.some(c=>c.name==='draft'),false);
  fireEvent.click(within(dialog).getByRole('button',{name:'确认附加'}));
  fireEvent.click(screen.getByRole('button',{name:'整理评分规则'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='draft')));
  assert.deepEqual(calls.find(c=>c.name==='draft')!.args[2].file_ids,['guide']);
});
test('preselected row can be unchecked and replaced without reselecting the found file',async()=>{
  const value=identifiedSource();saved=draft(false);
  listedFiles=[standardFile,{...standardFile,file_id:'new-guide',original_name:'新版标准'}];
  render(<DecisionSource draft={value} form={value.form} assist={value.assist} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'换一份'}));
  const dialog=await screen.findByRole('dialog');
  const list=within(dialog).getByTestId('picker-file-list');
  const row=await within(list).findByRole('button',{name:new RegExp(standardFile.original_name.replace(/[()]/g,'.'))});
  await waitFor(()=>assert.ok(row.textContent.includes('✓')));
  fireEvent.click(row);
  assert.equal(row.textContent.includes('✓'),false);
  fireEvent.click(within(list).getByRole('button',{name:/新版标准/}));
  fireEvent.click(within(dialog).getByRole('button',{name:'确认附加'}));
  fireEvent.click(screen.getByRole('button',{name:'整理评分规则'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='draft')));
  assert.deepEqual(calls.find(c=>c.name==='draft')!.args[2].file_ids,['new-guide']);
});
test('unavailable preselected file is reported and cannot be silently confirmed',async()=>{
  const value=identifiedSource();unavailableFile=true;
  render(<DecisionSource draft={value} form={value.form} assist={value.assist} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'换一份'}));
  const dialog=await screen.findByRole('dialog');
  await within(dialog).findByText('部分预选文件当前无法读取，请重新选择标准文件。');
  assert.equal(within(dialog).getByRole('button',{name:'确认附加'}).disabled,true);
  assert.equal(calls.some(c=>c.name==='draft'),false);
});
test('collapsed rule content has no empty frame, while editing still renders',async()=>{
  render(<Harness pending={false}/>);
  fireEvent.click(screen.getByRole('button',{name:'评分资料 展开'}));
  const card=document.getElementById('decision-score')!;
  assert.equal(card.querySelector('[data-slot="card-content"]'),null);
  fireEvent.click(within(card).getByRole('button',{name:'修改'}));
  assert.ok(card.querySelector('[data-slot="card-content"]'));
  assert.ok(within(card).getByText('标准原文'));
});
test('outline failure explains plainly, hides technical details and retries the saved request',async()=>{
  const value=identifiedSource();value.assist!.decision_draft={status:'failed',revision:1,source:'text',text:'冻结的标准',stage:'outline',
    message:'标准大纲未整理完成。返回的评分办法或原文依据未核对通过。',outline_detail:'总分 70 同时符合“高档”和“低档”两种情况'};
  saved=draft(false);
  render(<DecisionSource draft={value} form={value.form} assist={value.assist} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.ok(screen.getByText('助手把最后怎样给建议的分数范围写重了，请重试。'));
  const details=screen.getByText('技术详情').closest('details')!;
  assert.equal(details.open,false);fireEvent.click(screen.getByText('技术详情'));
  assert.ok(within(details).getByText('总分 70 同时符合“高档”和“低档”两种情况'));
  fireEvent.click(screen.getByRole('button',{name:'重试',exact:true}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='draft')));
  assert.deepEqual(calls.find(c=>c.name==='draft')!.args[2],{source:'text',text:'冻结的标准',file_ids:undefined,retry_failed:true});
});
test('step ③ expands the right question, never preselects, and skipped questions still block',async()=>{
  render(<Harness/>);const next=screen.getByRole('button',{name:'确认，下一步：试跑与发布'});
  assert.equal(next.disabled,true);fireEvent.click(screen.getByRole('button',{name:'去确认'}));
  assert.ok(screen.getByText('你的原话：“本院标准”'));assert.equal(screen.getAllByRole('radio').some((r:any)=>r.checked),false);
  fireEvent.click(screen.getByRole('button',{name:'先跳过'}));await screen.findByText('已先跳过，仍需要确认。');assert.equal(next.disabled,true);
  fireEvent.click(screen.getByLabelText('资料不足时待人工判断'));fireEvent.click(screen.getByRole('button',{name:'确定'}));
  await waitFor(()=>assert.equal((saved.form as AbilityAuthoringFormInput).questions?.[0].status,'answered'));assert.equal(next.disabled,true);await checkAllChapters();
  await waitFor(()=>assert.equal(next.disabled,false));fireEvent.click(next);await waitFor(()=>assert.ok(calls.some(c=>c.name==='confirm')));
  assert.equal(calls.find(c=>c.name==='confirm')?.args[2],'a'.repeat(64));
});
test('pending and changed filters, search, and inline typed editing preserve the selected block',async()=>{
  render(<Harness/>);fireEvent.change(screen.getByLabelText('筛选规则'),{target:{value:'pending'}});
  assert.equal(screen.queryByRole('region',{name:'评分办法'}),null);assert.ok(screen.getByRole('region',{name:'评分资料'}));
  fireEvent.change(screen.getByLabelText('筛选规则'),{target:{value:'all'}});
  fireEvent.change(screen.getByLabelText('搜索规则'),{target:{value:'计入的总分'}});
  assert.equal(screen.queryByRole('region',{name:'评分资料'}),null);fireEvent.click(screen.getByRole('button',{name:'评分办法 展开'}));
  fireEvent.click(screen.getByRole('button',{name:'修改'}));assert.ok(screen.getByText('标准原文'));
  fireEvent.change(screen.getByLabelText('计入的总分的最高分'),{target:{value:'95'}});fireEvent.click(screen.getByRole('button',{name:'保存修改'}));
  await waitFor(()=>assert.equal((saved.form as AbilityAuthoringFormInput).decision?.calculations[0].max,95));
  fireEvent.change(screen.getByLabelText('筛选规则'),{target:{value:'edited'}});assert.ok(screen.getByRole('region',{name:'评分办法'}));
  assert.equal((saved.form as AbilityAuthoringFormInput).decision?.inputs[0].label,'总分');
});
test('one-sentence change displays a diff and writes only after author confirmation',async()=>{
  render(<Harness pending={false}/>);fireEvent.click(screen.getByRole('button',{name:'评分资料 展开'}));fireEvent.click(screen.getByRole('button',{name:'修改'}));
  fireEvent.change(screen.getByLabelText('一句话改规则'),{target:{value:'按本院已确认的总分填写'}});fireEvent.click(screen.getByRole('button',{name:'照这样改'}));
  await screen.findByRole('region',{name:'助手建议这样改'});assert.ok(screen.getByText('原来'));assert.ok(screen.getByText('改后'));assert.equal(calls.filter(c=>c.name==='save').length,0);
  fireEvent.click(screen.getByRole('button',{name:'确认修改'}));await waitFor(()=>assert.equal(calls.filter(c=>c.name==='save').length,1));
  assert.equal((saved.form as AbilityAuthoringFormInput).decision?.inputs[0].instruction,'按本院已确认的总分填写');
});
test('free-text question answers show a proposal and remain unanswered until it is accepted',async()=>{
  render(<Harness/>);fireEvent.click(screen.getByRole('button',{name:'去确认'}));fireEvent.click(screen.getByLabelText('都不对，我来说明'));
  fireEvent.change(screen.getByLabelText('说明本院口径'),{target:{value:'改成医院确认的总分'}});fireEvent.click(screen.getByRole('button',{name:'确定'}));
  await screen.findByRole('region',{name:'助手建议这样改'});assert.equal((saved.form as AbilityAuthoringFormInput).questions?.[0].status,'open');
  fireEvent.click(screen.getByRole('button',{name:'确认修改'}));await waitFor(()=>assert.equal((saved.form as AbilityAuthoringFormInput).questions?.[0].status,'answered'));
});
test('hundreds of conditions stay collapsed and search finds a condition beyond the summary',()=>{
  const value=draft(false),rules=(value.form as AbilityAuthoringFormInput).decision!;
  rules.calculations[0]={id:'score_table',label:'评分标准',group:'第一章',op:'select',mode:'disjoint',rows:Array.from({length:120},(_,i)=>({id:`r${i}`,label:`检查内容${i}`,value:i,when:{op:'eq',left:{ref:'score'},right:{literal:i}}}))};
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.equal(screen.queryByText(/检查内容119/),null);fireEvent.change(screen.getByLabelText('搜索规则'),{target:{value:'检查内容119'}});
  fireEvent.click(screen.getByRole('button',{name:'第一章 展开'}));assert.ok(screen.getByText(/检查内容119：/));
});
test('revision conflicts keep the author sentence and do not apply a suggestion',async()=>{
  render(<Harness pending={false}/>);fireEvent.click(screen.getByRole('button',{name:'评分资料 展开'}));fireEvent.click(screen.getByRole('button',{name:'修改'}));
  fireEvent.change(screen.getByLabelText('一句话改规则'),{target:{value:'缺资料待人工判断'}});fail=true;fireEvent.click(screen.getByRole('button',{name:'照这样改'}));
  await screen.findByText('内容刚有修改，请按最新内容重新整理');assert.equal(screen.getByLabelText('一句话改规则').value,'缺资料待人工判断');assert.equal(calls.filter(c=>c.name==='save').length,0);
  saved={...saved,revision:2};fireEvent.click(screen.getByRole('button',{name:'读取最新内容，保留我写的那句话'}));
  await waitFor(()=>assert.equal(screen.queryByText('内容刚有修改，请按最新内容重新整理'),null));
  assert.equal(screen.getByLabelText('一句话改规则').value,'缺资料待人工判断');
});
test('calculator labels example data and sends explicit unknown state to the readonly endpoint',async()=>{
  render(<Harness pending={false}/>);fireEvent.click(screen.getByText('用几个数看看怎么算（可选）'));
  assert.ok(screen.getByText(/当前为示例数据/));fireEvent.change(screen.getByRole('spinbutton',{name:'总分'}),{target:{value:'70'}});fireEvent.click(screen.getByRole('button',{name:'试算'}));
  await screen.findByText('试算结果 · 通过');fireEvent.change(screen.getByLabelText('总分的资料状态'),{target:{value:'incomplete'}});fireEvent.click(screen.getByRole('button',{name:'试算'}));
  await screen.findByText('试算结果 · 待人工判断');assert.equal(calls.filter(c=>c.name==='calculate').slice(-1)[0]?.args[3].score.status,'incomplete');assert.equal(calls.filter(c=>c.name==='save').length,0);
});
test('unanswered questions, validator errors and unconfirmed result shape each block confirmation',()=>{
  const value=draft(false);value.decision_validation={valid:false,errors:[{id:'conclusion',path:'conclusion',code:'gap',message:'70分时没有写怎么处理'}],hints:[]};
  const view=render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.equal(screen.getByRole('button',{name:'确认，下一步：试跑与发布'}).disabled,true);view.unmount();
  render(<Harness pending={false} shapeConfirmed={false}/>);assert.equal(screen.getByRole('button',{name:'确认，下一步：试跑与发布'}).disabled,true);
});
test('calculator generates choices, booleans, times and repeatable records with explicit unknown states',async()=>{
  const value=draft(false),rules=(value.form as AbilityAuthoringFormInput).decision!;
  rules.inputs.push({id:'purpose',label:'评价用途',type:'choice',options:[{id:'in',label:'引进'},{id:'out',label:'调出'}]},
    {id:'warning',label:'黑框警告',type:'boolean'}, {id:'start',label:'入院时间',type:'datetime',meaning:'正式办理入院的时刻',precision:'minute'},
    {id:'records',label:'病程记录',type:'events',items:[{id:'hours',label:'延迟小时数',type:'number'}]});
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByText('用几个数看看怎么算（可选）'));
  assert.ok(screen.getByRole('combobox',{name:'评价用途'}));assert.ok(screen.getByRole('combobox',{name:'黑框警告'}));
  assert.equal(screen.getByRole('combobox',{name:'入院时间的资料状态'}).value,'incomplete');
  fireEvent.change(screen.getByRole('combobox',{name:'入院时间的资料状态'}),{target:{value:'value'}});
  fireEvent.change(screen.getByLabelText('入院时间',{selector:'input'}),{target:{value:'2026-10-29T08:30'}});
  fireEvent.change(screen.getByRole('combobox',{name:'病程记录的资料状态'}),{target:{value:'value'}});fireEvent.click(screen.getByRole('button',{name:'添加一次记录'}));
  fireEvent.change(screen.getByRole('combobox',{name:'延迟小时数的资料状态'}),{target:{value:'value'}});
  fireEvent.change(screen.getByRole('spinbutton',{name:'延迟小时数'}),{target:{value:'3'}});fireEvent.click(screen.getByRole('button',{name:'试算'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='calculate')));
  const facts=calls.find(c=>c.name==='calculate')!.args[3];assert.equal(facts.start.value,'2026-10-29T08:30');assert.equal(facts.records.value[0].value.hours.value,3);
});
test('publish window expands blockers, folds completed items and provides direct actions',async()=>{
  gate={ready:false,items:[{code:'rules_valid',passed:true,message:'评分范围没有重复或遗漏'},{code:'rules_confirmed',passed:false,message:'请先确认当前评分规则'},
    {code:'record_admin_review',passed:false,message:'还需要管理员核对病历内容和原文'}]};
  render(<PublishControls version={{skill_id:'s',version_id:'v',editor_url:''}} name="本院评分" detail={null} noSample stale={false} disabled={false}/>);
  fireEvent.click(screen.getByRole('button',{name:'发布能力'}));await screen.findByText('还有 2 件事要处理才能发布');assert.ok(screen.getByText('已完成 1 项'));
  assert.equal(screen.getByRole('link',{name:'去看'}).getAttribute('href'),'/skill-studio/create?draft_id=d&authoring_step=3#authoring-rules');
  fireEvent.click(screen.getByRole('button',{name:'提醒管理员'}));await screen.findByText(/请将“本院评分”/);
  fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'}));assert.equal(screen.getByRole('button',{name:'确认发布'}).disabled,true);
});
test('publish hints do not block, and gate is checked again immediately before publishing',async()=>{
  gate={ready:true,items:[{code:'suggestion',passed:false,blocking:false,message:'建议多试跑几份'}]};
  render(<PublishControls version={{skill_id:'s',version_id:'v',editor_url:''}} name="本院评分" detail={null} noSample stale={false} disabled={false}/>);
  fireEvent.click(screen.getByRole('button',{name:'发布能力'}));await screen.findByText('提示：建议多试跑几份');fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'}));
  assert.equal(screen.getByRole('button',{name:'确认发布'}).disabled,false);
  gate={ready:false,items:[{code:'actual_trial_confirmed',passed:false,message:'请重新核对实际材料'}]};fireEvent.click(screen.getByRole('button',{name:'确认发布'}));
  await screen.findByText('请重新核对实际材料');assert.equal(calls.filter(c=>c.name==='publish').length,0);assert.equal(calls.filter(c=>c.name==='gate').length,2);
});
test('background draft shows persisted part progress, polls after returning, and opens scoring rules on completion',async()=>{
  const value=draft();delete (value.form as AbilityAuthoringFormInput).decision;
  value.assist={decision_draft:{status:'running',revision:1,source:'text',text:'本院标准',stage:'parts',done:1,total:3,current_index:2,current_part:'安全性',updated_at:new Date().toISOString()}};
  saved=clone(value);
  const originalSet=window.setInterval,originalClear=window.clearInterval;
  let tick:()=>void=()=>{};
  window.setInterval=((fn:()=>void)=>{tick=fn;return 123;}) as any;
  window.clearInterval=(()=>{}) as any;
  try {
    render(<DecisionSource draft={value} form={value.form} assist={value.assist} dirty={false} disabled={false} names={{}}
      onAssist={(a:any)=>record('progress',[a])} onSaved={async(v:AuthoringFormDraft)=>{record('polledSaved',[v]);}} onNext={()=>record('rulesNext',[])}/>);
    assert.ok(screen.getByText(/正在整理第 2\/3 部分：安全性/));assert.equal(calls.some(c=>c.name==='identify'),false);
    tick();await waitFor(()=>assert.ok(calls.some(c=>c.name==='progress')));
    saved=draft(false);saved.revision=2;saved.assist={decision_draft:{status:'done',revision:2,done:3,total:3}};
    tick();await waitFor(()=>assert.ok(calls.some(c=>c.name==='rulesNext')));
    assert.equal(calls.find(c=>c.name==='polledSaved')?.args[0].revision,2);
  } finally {window.setInterval=originalSet;window.clearInterval=originalClear;}
});
test('failed draft names failed parts and retries using the saved source snapshot',async()=>{
  const value=draft();delete (value.form as AbilityAuthoringFormInput).decision;
  value.assist={decision_identification:{status:'done',revision:1,has_fixed_rules:true},decision_draft:{status:'failed',revision:1,source:'text',text:'原标准',stage:'parts',done:1,total:2,
    failed_parts:[{prefix:'s_',name:'安全性',message:'这一部分还没整理完成',detail:'synthetic part detail'}],message:'已完成部分已保存'}};
  saved=draft(false);
  render(<DecisionSource draft={value} form={value.form} assist={value.assist} dirty={false} disabled={false} names={{}} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.ok(screen.getByText('安全性：这一部分还没整理完成'));
  assert.equal(screen.getByText('技术详情').closest('details')!.open,false);assert.ok(screen.getByText('synthetic part detail'));
  fireEvent.change(screen.getByLabelText('本院的评分标准'),{target:{value:'本页另外输入的标准'}});
  fireEvent.click(screen.getByRole('button',{name:'重试失败的部分'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='draft')));
  const source=calls.find(c=>c.name==='draft')!.args[2];assert.equal(source.retry_failed,true);assert.equal(source.text,'原标准');
});

test('equal scoring choices submit their ids in calculator, conditions and missing defaults',async()=>{
  saved=draft(false);const d=clone(saved);const r=(d.form as AbilityAuthoringFormInput).decision!;
  r.inputs=[{id:'score',label:'证据类型',type:'choice',instruction:'核对证据',group:'评分资料',options:[{id:'trial',label:'临床试验',value:2},{id:'experience',label:'人用经验',value:2}],missing:{action:'unknown'}}];
  render(<RulesView draft={d} disabled={false} dirty={false} shapeConfirmed={true} onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByText('用几个数看看怎么算（可选）'));
  const choice=screen.getByRole('combobox',{name:'证据类型'});
  assert.deepEqual(within(choice).getAllByRole('option').map((o:HTMLOptionElement)=>o.value),['trial','experience']);
  fireEvent.change(choice,{target:{value:'experience'}});fireEvent.click(screen.getByRole('button',{name:'试算'}));
  await waitFor(()=>assert.ok(calls.some(c=>c.name==='calculate')));
  assert.equal(calls.find(c=>c.name==='calculate')!.args[3].score.value,'experience');
  fireEvent.click(screen.getByRole('button',{name:'评分资料 展开'}));
  const section=screen.getByRole('region',{name:'评分资料'});fireEvent.click(within(section).getByRole('button',{name:'修改'}));
  fireEvent.change(screen.getByLabelText('证据类型找不到判断依据时'),{target:{value:'use_value'}});
  const missing=screen.getByLabelText('证据类型缺资料时采用的内容');
  assert.deepEqual(within(missing).getAllByRole('option').map((o:HTMLOptionElement)=>o.value),['trial','experience']);
});

test('technical adjustments are separate from confirmations and jump to the affected rule',()=>{
  const d=draft(false);d.decision_validation={valid:false,errors:[{id:'total',path:'total',code:'type',message:'求和只能引用单个数值'}],hints:[]};
  render(<RulesView draft={d} disabled={false} dirty={false} shapeConfirmed={true} onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.equal(screen.queryByRole('button',{name:'去确认'}),null);
  const adjustments=screen.getByRole('region',{name:'需要调整的地方'});assert.match(adjustments.textContent,/1 处/);
  fireEvent.click(within(adjustments).getByRole('button',{name:'调整这里'}));
  assert.ok(screen.getByLabelText('计入的总分的最高分'));
  assert.equal(screen.getByRole('button',{name:'确认，下一步：试跑与发布'}).disabled,true);
});

test('more than twenty independent business decisions fold without dropping or preanswering any',()=>{
  const d=draft(false);const f=d.form as AbilityAuthoringFormInput;
  f.questions=Array.from({length:25},(_,i)=>({id:`q${i}`,rule_id:'score',question:`业务口径${i}`,quote:'本院标准',options:['高档','低档'],status:'open'}));
  render(<RulesView draft={d} disabled={false} dirty={false} shapeConfirmed={true} onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.ok(screen.getByText('共 25 处需要确认，按章节查看（每组先显示 20 处）'));
  fireEvent.click(screen.getByRole('button',{name:'去确认'}));
  assert.ok(screen.getByText('其余 5 处需要确认'));
  const hidden=screen.getByText('其余 5 处需要确认').parentElement!;
  assert.equal(hidden.tagName,'DETAILS');assert.equal(hidden.open,false);
  assert.equal(within(hidden).getAllByRole('radio',{hidden:true}).some((r:HTMLInputElement)=>r.checked),false);
  assert.equal(screen.getByRole('button',{name:'确认，下一步：试跑与发布'}).disabled,true);
});

test('a shared business question appears once with links from its other affected rules',()=>{
  const d=draft(false);const f=d.form as AbilityAuthoringFormInput;const r=f.decision!;
  r.inputs.push({...structuredClone(r.inputs[0]),id:'score2',label:'第二项总分'});
  f.questions=[{id:'shared',rule_id:'score',related_rule_ids:['score2'],topic:'same_boundary',question:'共同的分界怎样处理？',quote:'本院标准',options:['高档','低档'],status:'open'}];
  render(<RulesView draft={d} disabled={false} dirty={false} shapeConfirmed={true} onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'去确认'}));
  assert.equal(screen.getAllByText('共同的分界怎样处理？').length,1);
  assert.ok(screen.getByRole('button',{name:'与总分一起确认：共同的分界怎样处理？'}));
});

test('ratio trial submits both raw costs and displays the host calculation and formula',async()=>{
  const d=draft(false);const r=require('../../../../../backend/tests/fixtures/decision_rules/economy_ratio.json') as DecisionRules;
  (d.form as AbilityAuthoringFormInput).decision=r;
  render(<RulesView draft={d} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByText('用几个数看看怎么算（可选）'));
  fireEvent.change(screen.getByRole('spinbutton',{name:'最低治疗费用'}),{target:{value:'100'}});
  fireEvent.change(screen.getByRole('spinbutton',{name:'评价药品治疗费用'}),{target:{value:'200'}});
  fireEvent.click(screen.getByRole('button',{name:'试算'}));
  await screen.findByText('试算结果 · 未达满分');
  assert.ok(screen.getByText('经济性得分：1.5'));
  assert.ok(screen.getByText(/依据：最低治疗费用 ÷ 评价药品治疗费用 × 3，最高 3 分/));
  const sent=calls.find(c=>c.name==='calculate')!.args;
  assert.equal(sent[2].calculations[0].op,'ratio');assert.equal(sent[3].lowest_cost.value,100);assert.equal(sent[3].drug_cost.value,200);
  assert.equal(calls.some(c=>c.name==='save'),false);
});

test('walkthrough chapters order material, scoring and subtotal and show sum and ratio descriptions',()=>{
  const value=draft(false),r=(value.form as AbilityAuthoringFormInput).decision!;
  r.inputs[0].group='有效性';r.calculations[0].group='有效性';
  r.calculations[0].label='有效性小计';r.calculations.push({id:'formula',label:'费用得分',group:'有效性',op:'ratio',numerator:{ref:'score'},denominator:{literal:100},scale:3,max:3,unit:'分'});
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'有效性 展开'}));
  const chapter=screen.getByRole('region',{name:'有效性'});
  assert.deepEqual([...chapter.querySelectorAll('h4')].map(n=>n.textContent),['要核对的内容','怎么给分','小计']);
  assert.match(chapter.textContent || '',/总分 ÷ 100 × 3，最高 3 分/);
  assert.match(chapter.textContent || '',/由 总分 相加/);
});
test('walkthrough conclusion heading, legacy option values and equivalent rows are readable',()=>{
  const value=draft(false),r=(value.form as AbilityAuthoringFormInput).decision!;
  r.inputs.push({id:'purpose',label:'评价用途',type:'choice',options:[{id:'p1',label:'引进',value:'intro'},{id:'p2',label:'调出',value:'remove'}]});
  r.conclusion.rows[0].label='引进';r.conclusion.rows[0].when={op:'eq',left:{ref:'purpose'},right:{literal:'intro'}};
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'最后怎样给建议 展开'}));
  const chapter=screen.getByRole('region',{name:'最后怎样给建议'});
  assert.equal(chapter.querySelectorAll('th')[1].textContent,'建议');
  assert.equal(chapter.querySelector('tbody td')?.textContent,'引进');
  assert.doesNotMatch(chapter.textContent || '',/intro|评价用途为引进/);
});
test('walkthrough missing author quote is omitted and inline editing shows both origins once per block',()=>{
  const value=draft(),form=value.form as AbilityAuthoringFormInput,r=form.decision!;
  form.questions![0].quote='编造的句子';
  form.questions![0].rule_id='total';
  r.calculations[0]={id:'total',label:'计分',group:'评分办法',op:'select',mode:'disjoint',basis:{quote:'标准规定70分',author_text:'本院按70分'},rows:[
    {id:'compound1',label:'较高',value:5,when:{all:[{op:'gte',left:{ref:'score'},right:{literal:70}},{op:'lte',left:{ref:'score'},right:{literal:100}}]}},
    {id:'compound2',label:'较低',value:0,when:{all:[{op:'lt',left:{ref:'score'},right:{literal:70}},{op:'gte',left:{ref:'score'},right:{literal:0}}]}}]};
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'去确认'}));
  assert.equal(screen.queryByText(/你的原话：/),null);
  fireEvent.click(screen.getByRole('button',{name:'修改'}));
  assert.ok(screen.getByText('标准原文'));assert.ok(screen.getByText('你的原话'));
  assert.ok(screen.getByText('标准规定70分'));assert.ok(screen.getByText('本院按70分'));
  assert.equal(screen.getAllByText('多个条件可在下方用一句话说明改法。').length,1);
  assert.equal(screen.queryByText(/这部分有多个条件，可在下方用一句话说明改法/),null);
});
test('walkthrough restored proposals show changed lines with highlights and collapse unchanged rows',async()=>{
  const value=draft(false),r=(value.form as AbilityAuthoringFormInput).decision!;
  value.assist={decision_proposal:{status:'done',revision:1,target_id:'score',instruction:'改为3分',decision:r,validation:{valid:true,errors:[],hints:[]},
    before:['不变的行','得分：5分','删除的行'],after:['不变的行','得分：3分','新增的行'],affected_examples:null}};
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  const proposal=await screen.findByRole('region',{name:'助手建议这样改'});
  const unchanged=screen.getByText('其他 1 行未变').closest('details');assert.equal(unchanged?.open,false);
  assert.equal(proposal.querySelectorAll('mark').length,4);
  assert.match(proposal.textContent || '',/删除的行/);assert.match(proposal.textContent || '',/新增的行/);
  assert.equal([...proposal.querySelectorAll('p')].filter(n=>n.textContent==='不变的行').length,1);
});
test('walkthrough question waits explain model work and an applied answer has no comparison',async()=>{
  const original=fakeApi.answerDecisionRule;let release!:()=>void;
  fakeApi.answerDecisionRule=async(...args:any[])=>{await new Promise<void>(resolve=>{release=resolve;});return original(...args);};
  try {
    render(<Harness/>);fireEvent.click(screen.getByRole('button',{name:'去确认'}));
    fireEvent.click(screen.getByLabelText('资料不足时待人工判断'));fireEvent.click(screen.getByRole('button',{name:'确定'}));
    await screen.findByText('助手正在整理改法…');release();
    await waitFor(()=>assert.ok(!screen.queryByText('助手正在整理改法…')));
    assert.equal(screen.queryByRole('region',{name:'助手建议这样改'}),null);
  } finally {fakeApi.answerDecisionRule=original;}
});


test('third walkthrough cancels the persisted suggestion with revision and it stays gone after remount',async()=>{
  saved=draft();saved.assist={decision_proposal:await fakeApi.proposeDecisionChange('d',1,'score','调整说明')};
  function Persisted(){const [value,setValue]=useState(saved);return <RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async(v:AuthoringFormDraft)=>{saved=v;setValue(v);}} onNext={()=>{}}/>;}
  const mounted=render(<Persisted/>);
  assert.ok(await screen.findByRole('region',{name:'助手建议这样改'}));
  fireEvent.click(screen.getByRole('button',{name:'取消建议'}));
  await waitFor(()=>assert.ok(!screen.queryByRole('region',{name:'助手建议这样改'})));
  assert.deepEqual(calls.find(c=>c.name==='cancel-proposal')?.args,['d',1]);
  mounted.unmount();render(<Persisted/>);
  assert.equal(screen.queryByRole('region',{name:'助手建议这样改'}),null);
  assert.equal(saved.revision,1);
});
test('third walkthrough cancel revision conflict retains the suggestion',async()=>{
  saved=draft();saved.assist={decision_proposal:await fakeApi.proposeDecisionChange('d',1,'score','调整说明')};fail=true;
  render(<RulesView draft={saved} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(await screen.findByRole('button',{name:'取消建议'}));
  await screen.findByText('内容刚有修改，请按最新内容重新整理');
  assert.ok(screen.getByRole('region',{name:'助手建议这样改'}));
});
test('third walkthrough applied answer clears an older suggestion and updates the header immediately',async()=>{
  saved=draft();saved.assist={decision_proposal:await fakeApi.proposeDecisionChange('d',1,'score','旧建议')};
  function Persisted(){const [value,setValue]=useState(saved);return <RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async(v:AuthoringFormDraft)=>{saved=v;setValue(v);}} onNext={()=>{}}/>;}
  render(<Persisted/>);
  await screen.findByRole('region',{name:'助手建议这样改'});
  fireEvent.click(screen.getByLabelText('资料不足时待人工判断'));fireEvent.click(screen.getByRole('button',{name:'确定'}));
  await screen.findByText('评分规则中的问题已处理，请核对结果样子后继续。');
  assert.equal(screen.queryByRole('region',{name:'助手建议这样改'}),null);
  assert.equal(screen.queryByText(/还有 1 处/),null);assert.equal(saved.revision,2);
});
test('third walkthrough question counts belong to the primary chapter and pending filter hides related and clear chapters',()=>{
  const value=draft(),f=value.form as AbilityAuthoringFormInput;
  f.questions![0].related_rule_ids=['total','low'];
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  const chapters=screen.getAllByRole('region');
  assert.equal(chapters.filter((n:any)=>n.textContent.includes('1 处待确认')).length,1);
  assert.match(screen.getByRole('region',{name:'评分资料'}).textContent,/1 处待确认/);
  assert.ok(screen.getAllByText('相关问题见评分资料').length===2);
  fireEvent.change(screen.getByLabelText('筛选规则'),{target:{value:'pending'}});
  assert.ok(screen.getByRole('region',{name:'评分资料'}));
  assert.equal(screen.queryByRole('region',{name:'评分办法'}),null);
  assert.equal(screen.queryByRole('region',{name:'最后怎样给建议'}),null);
  fireEvent.click(screen.getByRole('button',{name:'评分资料 1 处待确认 · 展开'}));
  assert.equal(screen.getAllByText('找不到总分时怎么算？').length,1);
});
test('third walkthrough selected standard filename survives reload without parent names',async()=>{
  saved=draft();saved.assist={decision_draft:{status:'done',revision:1,source:'library',file_ids:['guide'],updated_at:'2026-10-29T01:02:03Z'}};
  render(<DecisionSource draft={saved} form={saved.form} assist={saved.assist} names={{}} dirty={false} disabled={false} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'重新整理评分规则'}));
  assert.ok(await screen.findByText(standardFile.original_name));
  assert.equal(screen.queryByText('已选择标准文件'),null);assert.deepEqual(calls.find(c=>c.name==='file')?.args,['guide']);
});
test('third walkthrough failed reorganization names the saved rules time and latest failure with retry',()=>{
  saved=draft();saved.assist={decision_draft:{status:'failed',revision:1,source:'text',text:'新标准',stage:'outline',message:'超时',saved_at:'2026-10-29T01:02:03Z'}};
  render(<DecisionSource draft={saved} form={saved.form} assist={saved.assist} names={{}} dirty={false} disabled={false} onAssist={()=>{}} onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.ok(screen.getByText(/当前使用的是 .*2026.*整理好的规则；最近一次重新整理没有完成/));
  assert.ok(screen.getByText('整理评分章节用时过长，请重试。'));
  assert.equal(screen.queryByText('评分规则已保存，可以在第③步继续核对。'),null);
  assert.ok(screen.getByRole('button',{name:'重试'}));
});
test('select references display named scores in author rows and editing without object text or numeric inputs',()=>{
  const value=draft(false),f=value.form as AbilityAuthoringFormInput;
  f.decision=require('../../../../../backend/tests/fixtures/decision_rules/select_branch_score.json');
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  fireEvent.click(screen.getByRole('button',{name:'评分办法 展开'}));
  assert.ok(screen.getByText('取 药剂学与使用方法(静脉)得分'));
  const card=screen.getByText('药剂学与使用方法得分').closest('[id]')!;
  fireEvent.click(within(card).getByRole('button',{name:'修改'}));
  assert.match(card.textContent,/取 药剂学与使用方法\(静脉\)得分/);
  assert.equal(screen.queryByText(/\[object Object\]/),null);
  assert.equal(within(card).queryByRole('spinbutton'),null);
});

test('chapter reviews persist on remount and edits invalidate the changed and dependent chapters',async()=>{
  const view=render(<Harness pending={false}/>);
  const next=screen.getByRole('button',{name:'确认，下一步：试跑与发布'});
  assert.equal(next.disabled,true);assert.equal(screen.getAllByRole('checkbox',{name:/我已对照原文核对这一章/}).length,4);
  assert.ok(screen.getByText('助手整理的规则可能有漏译或理解偏差，请逐章对照原文核对后勾选。'));
  await checkAllChapters();assert.equal(next.disabled,false);
  const frozen=clone(saved);view.unmount();
  const loaded=render(<RulesView draft={frozen} disabled={false} dirty={false} shapeConfirmed onSaved={async(v:AuthoringFormDraft)=>{saved=v;}} onNext={()=>{}}/>);
  assert.equal(screen.getAllByRole('checkbox',{name:/我已对照原文核对这一章/}).every((n:any)=>n.checked),true);loaded.unmount();
  render(<Harness pending={false}/>);await checkAllChapters();
  fireEvent.click(screen.getByRole('button',{name:'评分资料 展开'}));fireEvent.click(within(screen.getByRole('region',{name:'评分资料'})).getByRole('button',{name:'修改'}));
  fireEvent.change(screen.getByLabelText('一句话改规则'),{target:{value:'修改取总分的说明'}});fireEvent.click(screen.getByRole('button',{name:'照这样改'}));
  await screen.findByRole('region',{name:'助手建议这样改'});fireEvent.click(screen.getByRole('button',{name:'确认修改'}));
  await waitFor(()=>assert.equal((screen.getByLabelText('评分资料：我已对照原文核对这一章') as HTMLInputElement).checked,false));
  assert.equal((screen.getByLabelText('最后怎样给建议：我已对照原文核对这一章') as HTMLInputElement).checked,false);
  assert.equal((screen.getByLabelText('哪些情况需要人工判断：我已对照原文核对这一章') as HTMLInputElement).checked,true);
  assert.equal(screen.getByRole('button',{name:'确认，下一步：试跑与发布'}).disabled,true);
});
test('chapter review conflict does not check a box and technical hints stay out of the author view',async()=>{
  const value=draft(false);saved=value;
  value.decision_validation!.hints=[{id:'total',path:'total',code:'coverage_unproved',message:'未能证明：4096种组合'}, {id:'decision',path:'decision',code:'author_meaning_unproved',message:'请对照原文核对每条规则'}];
  render(<RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.equal(screen.queryByText(/4096/),null);fireEvent.click(screen.getByRole('button',{name:'评分办法 展开'}));assert.equal(screen.queryByText(/4096/),null);
  fail=true;fireEvent.click(screen.getByLabelText('评分资料：我已对照原文核对这一章'));
  await screen.findByRole('alert');assert.equal((screen.getByLabelText('评分资料：我已对照原文核对这一章') as HTMLInputElement).checked,false);
});

test('direct editing immediately clears that chapter and saving leaves unchanged chapters checked',async()=>{
  render(<Harness pending={false}/>);await checkAllChapters();
  fireEvent.click(screen.getByRole('button',{name:'评分办法 展开'}));
  fireEvent.click(within(screen.getByRole('region',{name:'评分办法'})).getByRole('button',{name:'修改'}));
  fireEvent.change(screen.getByLabelText('计入的总分的最高分'),{target:{value:'95'}});
  assert.equal((screen.getByLabelText('评分办法：我已对照原文核对这一章') as HTMLInputElement).checked,false);
  fireEvent.click(screen.getByRole('button',{name:'保存修改'}));
  await waitFor(()=>assert.equal((saved.form as AbilityAuthoringFormInput).decision!.calculations[0].max,95));
  assert.equal((screen.getByLabelText('评分办法：我已对照原文核对这一章') as HTMLInputElement).checked,false);
  assert.equal((screen.getByLabelText('评分资料：我已对照原文核对这一章') as HTMLInputElement).checked,true);
  assert.equal((screen.getByLabelText('最后怎样给建议：我已对照原文核对这一章') as HTMLInputElement).checked,false);
});

test('unchanged answer proposal stays pending until explicit acceptance and keeps the original rules',async()=>{
  saved=draft();const original=clone((saved.form as AbilityAuthoringFormInput).decision!);
  const proposal=await fakeApi.proposeDecisionChange('d',1,'score','确认现有规则');
  saved.assist={decision_proposal:{...proposal,question_id:'missing_score',unchanged:true,decision:original,
    before:['找不到总分时：待人工判断'],after:['找不到总分时：待人工判断']}};
  function Review(){const [value,setValue]=useState(saved);return <RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async(v:AuthoringFormDraft)=>{saved=v;setValue(v);}} onNext={()=>{}}/>;}
  render(<Review/>);
  const region=await screen.findByRole('region',{name:'助手建议这样改'});
  assert.ok(within(region).getByText('助手认为现有规则已经符合你的回答，请核对：'));
  assert.ok(within(region).getByText('找不到总分时：待人工判断'));
  assert.equal(within(region).queryByText('原来'),null);assert.equal(within(region).queryByText('其他 1 行未变'),null);
  assert.equal((saved.form as AbilityAuthoringFormInput).questions![0].status,'open');
  assert.equal(calls.filter(c=>c.name==='save').length,0);
  fireEvent.click(within(region).getByRole('button',{name:'对，就是这样'}));
  await waitFor(()=>assert.equal((saved.form as AbilityAuthoringFormInput).questions![0].status,'answered'));
  assert.equal((saved.form as AbilityAuthoringFormInput).questions![0].answer,'确认现有规则');
  assert.deepEqual((saved.form as AbilityAuthoringFormInput).decision,original);
  assert.equal(screen.queryByRole('region',{name:'助手建议这样改'}),null);
});

test('rejecting an unchanged answer cancels the stored proposal and keeps the question open after remount',async()=>{
  saved=draft();const original=clone((saved.form as AbilityAuthoringFormInput).decision!);
  saved.assist={decision_proposal:{...await fakeApi.proposeDecisionChange('d',1,'score','确认现有规则'),
    question_id:'missing_score',unchanged:true,decision:original,before:['资料不足时待人工判断'],after:['资料不足时待人工判断']}};
  function Review(){const [value,setValue]=useState(saved);return <RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async(v:AuthoringFormDraft)=>{saved=v;setValue(v);}} onNext={()=>{}}/>;}
  const view=render(<Review/>);await screen.findByRole('region',{name:'助手建议这样改'});
  fireEvent.click(screen.getByRole('button',{name:'不对，取消'}));
  await waitFor(()=>assert.equal(!!screen.queryByRole('region',{name:'助手建议这样改'}),false));
  assert.equal((saved.form as AbilityAuthoringFormInput).questions![0].status,'open');assert.equal(saved.revision,1);
  assert.deepEqual((saved.form as AbilityAuthoringFormInput).decision,original);
  assert.equal(calls.filter(c=>c.name==='save').length,0);assert.equal(calls.filter(c=>c.name==='cancel-proposal').length,1);
  view.unmount();render(<Review/>);assert.equal(screen.queryByRole('region',{name:'助手建议这样改'}),null);
  assert.ok(screen.getByText('还有 1 处需要确认，确认完才能去试跑'));
});

test('chapter maximum hint reuses known item maxima and does not guess when a branch refers to another score',()=>{
  const value=draft(false),r=(value.form as AbilityAuthoringFormInput).decision!;
  r.inputs.push({id:'choice',label:'项目一',type:'choice',group:'有效性',options:[{id:'a',label:'高档',value:3},{id:'b',label:'低档',value:0}]});
  r.calculations=[{id:'item',label:'项目二',group:'有效性',op:'select',mode:'disjoint',rows:[
    {id:'item_a',label:'高档',when:{op:'gte',left:{ref:'score'},right:{literal:70}},value:4},
    {id:'item_b',label:'低档',when:{op:'lt',left:{ref:'score'},right:{literal:70}},value:0}]},
    {id:'subtotal',label:'有效性小计',group:'有效性',op:'sum',terms:[{ref:'choice.value'},{ref:'item'}],max:5}];
  const renderRules=()=>render(<RulesView draft={clone(value)} disabled={false} dirty={false} shapeConfirmed onSaved={async()=>{}} onNext={()=>{}}/>);
  let view=renderRules();
  assert.ok(within(screen.getByRole('region',{name:'有效性'})).getByText('本章各项满分合计 7 分，超过本章满分 5 分，可能有二选一的条目，请核对'));
  view.unmount();r.calculations[1].max=8;view=renderRules();assert.equal(screen.queryByText(/本章各项满分合计/),null);
  view.unmount();r.calculations[1].max=5;r.calculations[0].rows![0].value={ref:'score'};view=renderRules();
  assert.equal(screen.queryByText(/本章各项满分合计/),null);assert.doesNotMatch(document.body.textContent || '',/NaN/);
});

test('removed manual placeholder appears only in the before column and is saved only on acceptance',async()=>{
  saved=draft();const original=(saved.form as AbilityAuthoringFormInput).decision!;
  original.manual=[{id:'global_manual_mid_range',label:'中间档临时转人工',when:{op:'lt',left:{ref:'score'},right:{literal:70}},reason:'待作者说明替代药口径'}];
  const changed=clone(original);changed.manual=[];
  saved.assist={decision_proposal:{status:'done',revision:1,target_id:'conclusion',question_id:'missing_score',instruction:'有替代药时不推荐',
    decision:changed,before:['中间档临时转人工：待作者说明替代药口径'],after:['有替代药时不推荐'],affected_examples:null,validation:{valid:true,errors:[],hints:[]}}};
  function Review(){const [value,setValue]=useState(saved);return <RulesView draft={value} disabled={false} dirty={false} shapeConfirmed onSaved={async(v:AuthoringFormDraft)=>{saved=v;setValue(v);}} onNext={()=>{}}/>;}
  render(<Review/>);const region=await screen.findByRole('region',{name:'助手建议这样改'});
  assert.match(within(region).getByText('原来').parentElement!.textContent || '',/中间档临时转人工/);
  assert.doesNotMatch(within(region).getByText('改后').parentElement!.textContent || '',/中间档临时转人工/);
  assert.equal(original.manual.length,1);assert.equal(calls.filter(c=>c.name==='save').length,0);
  fireEvent.click(within(region).getByRole('button',{name:'确认修改'}));
  await waitFor(()=>assert.equal((saved.form as AbilityAuthoringFormInput).decision!.manual.length,0));
  assert.equal((saved.form as AbilityAuthoringFormInput).questions![0].answer,'有替代药时不推荐');
});
