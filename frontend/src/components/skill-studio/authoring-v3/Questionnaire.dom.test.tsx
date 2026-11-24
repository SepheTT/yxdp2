import assert from 'node:assert/strict';
import {test,afterEach} from 'node:test';
import React from 'react';
import {webcrypto} from 'node:crypto';
import {JSDOM} from 'jsdom';
import type {AuthoringFormDraft,AuthoringQuestion,QuestionAnswer} from '@/lib/api';

const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/skill-studio/create',pretendToBeVisual:true});
for(const key of ['self','window','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent','localStorage'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
Object.defineProperty(globalThis,'crypto',{value:webcrypto,configurable:true});
dom.window.HTMLElement.prototype.scrollIntoView=()=>{};
dom.window.confirm=()=>true;
globalThis.fetch=async()=>{throw new Error('Unexpected network/model request');};
const api=require('@/lib/api') as typeof import('@/lib/api');
const {blankAnswer}=require('./questionnaire-model') as typeof import('./questionnaire-model');
const {emptyForm}=require('./form-content') as typeof import('./form-content');
const clone=<T,>(v:T):T=>JSON.parse(JSON.stringify(v));
const calls:{name:string;args:any[]}[]=[];
let stored=fixture();
let failConfirm=false;
let editDelay:Promise<void>|null=null;
let createDelay:Promise<void>|null=null;
let sourceFailure=false;
const never=(name:string)=>(...args:any[])=>{calls.push({name,args});throw new Error('Forbidden assistant entry: '+name);};
function mock(path:string,exports:any){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as any;}
function fixture(ready=false):AuthoringFormDraft{
  const first=['G1.aspects','G1.unit','G1.include','G8.labels','G8.structure','G8.quote','G8.raw_derived','G8.order'];
  const questions:AuthoringQuestion[]=Array.from({length:69},(_,i)=>{
    const template=first[i]||'G'+(2+i%6)+'.fixture_'+i;
    const answer=ready?{...blankAnswer(),text:template==='G8.labels'?'仅示意已核对':'作者逐字原话：仅核对，不推断。',scope:'示意范围',premise:'示意前提',
      labels:template==='G8.labels'?['示意已核对']:[],sources:[{kind:'author_text' as const,fragment:'作者逐字原话：仅核对，不推断。',original_text:'作者逐字原话：仅核对，不推断。'}]}:blankAnswer();
    return {question_id:'question-'+i,template_id:template,prompt:'固定问题 '+(i+1)+'：'+(i===0?'确认任务和方面清单':i===1?'什么算独立判断对象':'明确本项决定'),
      fingerprint:'a'.repeat(64),bindings:['aspect-one'],status:ready?'confirmed_author':'open',destination:first.slice(4).includes(template)?'output_shape':'body_section',unexpanded:false,answer,
      readback:'适用条件：对【示意范围】，在【示意前提】时，【作者逐字原话】。\n例外：例外尚未核对。\n缺失处理：缺失处理待定。',
      candidate_text:ready?answer.text:'',answer_hash:'a'.repeat(64),readback_hash:'a'.repeat(64),source_hash:'a'.repeat(64),target_before_hash:'a'.repeat(64),
      target_binding:{section:'checks',anchor:'question-'+i,current_hash:'a'.repeat(64)},affected_question_ids:[]};
  });
  return {form_draft_id:'draft-b1',schema_version:'authoring_form_v1',revision:0,state:'editing',created_at:'2026-11-08T00:00:00Z',updated_at:'2026-11-08T00:00:00Z',
    authoring_flow:'questions_v1',authoring_status:'incomplete',form:{...emptyForm,authoring_questions:{schema_version:'authoring_questions/v1',original_requirement:'示意原始需求'}},
    registered_items:[{id:'aspect-one',kind:'aspect',label:'示意方面',aspect_ids:[],scenario_ids:[],field_ids:[],related_ids:[]}],
    questionnaire:{questions,total:69,resolved_count:ready?69:0,unresolved_count:ready?0:69,unresolved_question_ids:ready?[]:questions.map(q=>q.question_id),
      requirements_complete:false,shape_valid:false,body_hash:'a'.repeat(64),readback_hash:'a'.repeat(64),sections:{purpose:'',input:'',checks:'',steps:'',output:'',basis:'',notes:''}},
    authoring_checkpoint:null,authoring_checkpoints:[],confirmation_history:[],assist:{}};
}
mock('@/lib/api',{...api,
  getAuthoringBridgeAvailability:async()=>{calls.push({name:'bridge-availability',args:[]});return {available:true};},
  adoptRecordQuestionnaire:never('adopt-record'),
  draftAuthoringFormFromText:never('describe'),reviewAuthoringRequirement:never('review'),prepareAuthoringForm:never('prepare'),
  generateAuthoringForm:never('generate'),proposeAuthoringShape:never('propose'),beginAuthoringFormAnalysis:never('analysis'),
  getRuntimeCapabilityCatalog:never('qualification'),requestSavedVersionPreviewStream:never('run'),
  // Blank manual entry reads only directory metadata before record selection.
  getSkillBriefOptions:async(...args:any[])=>{calls.push({name:'brief-metadata',args});return {objects:[],operations:[]};},
  createAuthoringForm:async(payload:any)=>{calls.push({name:'create',args:[clone(payload)]});if(createDelay)await createDelay;stored={...stored,form:{...emptyForm,...clone(payload.form)}};return clone(stored);},
  getAuthoringForm:async(id:string)=>{calls.push({name:'get',args:[id]});return clone(stored);},
  updateAuthoringForm:async(id:string,payload:any)=>{
    calls.push({name:'update',args:[id,clone(payload)]});if(editDelay)await editDelay;
    assert.equal(payload.expected_revision,stored.revision);
    stored.form=clone(payload.form);stored.revision++;
    for(const edit of payload.questionnaire_edits||[]){
      if(edit.action==='answer'){
        const q=stored.questionnaire!.questions.find(q=>q.question_id===edit.question_id)!;
        q.answer=clone(edit.answer);q.status=edit.answer.requested_disposition==='pending'?'pending':'draft';
        q.readback_hash='b'.repeat(64);q.candidate_text=edit.answer.text;q.readback='适用条件：'+edit.answer.text+'\n例外：例外尚未核对。\n缺失处理：缺失处理待定。';
      }else if(edit.action==='add_item'){
        stored.registered_items!.push({id:'item-'+stored.revision,aspect_ids:[],scenario_ids:[],field_ids:[],related_ids:[],...edit});
      }else if(edit.action==='requirement'){
        (stored.form as any).authoring_questions.original_requirement=edit.text;
      }
    }
    return clone(stored);
  },
  confirmAuthoringQuestion:async(id:string,qid:string,payload:any)=>{
    calls.push({name:'confirm',args:[id,qid,clone(payload)]});if(failConfirm)throw new api.ApiRequestError(409,'form_revision_conflict');
    const q=stored.questionnaire!.questions.find(q=>q.question_id===qid)!;
    assert.equal(payload.readback_hash,q.readback_hash);
    q.status='confirmed_author';stored.questionnaire!.sections.checks=q.answer.text;(stored.form as any).checks=q.answer.text;stored.revision++;
    return clone(stored);
  },
  confirmAuthoringShape:async(id:string,revision:number,shape:any)=>{
    calls.push({name:'shape-confirm',args:[id,revision,clone(shape)]});stored.revision++;(stored.form as any).author_shape=shape;
    stored.questionnaire!.shape_valid=true;stored.questionnaire!.requirements_complete=true;return clone(stored);
  },
  completeAuthoringQuestionnaire:async(id:string,payload:any)=>{
    calls.push({name:'complete',args:[id,clone(payload)]});assert.equal(payload.expected_revision,stored.revision);
    stored.authoring_status='complete';stored.authoring_checkpoint={checkpoint_id:'checkpoint-one',source_revision:stored.revision,created_at:'2026-11-08T01:00:00Z',valid:true,body:clone(stored.questionnaire!.sections)};
    stored.authoring_checkpoints=[stored.authoring_checkpoint];return clone(stored);
  },
  listAuthoringForms:async()=>({items:[stored],total:1,page:1,page_size:10}),
  getLibraryFile:async()=>({file_id:'source-one',original_name:'合成资料',lifecycle_status:'active'}),
  getLibraryParsedContent:async()=>{
    if(sourceFailure)throw new api.ApiRequestError(403,'source_not_accessible');
    return {source_kind:'generic_kb',source_document_id:'doc-one',document_id:'doc-one',parse_run_id:null,document_ir_hash:null,state:'ready',
      items:[{id:'clause',kind:'text',text:'原条款：仅在合成前提成立时采用，例外交人工。',page_no:1}],next_cursor:null,total:1,capabilities:{},limitations:[]};
  },
});
mock('next/navigation',{useSearchParams:()=>new URL(window.location.href).searchParams,useRouter:()=>({push:()=>{}})});
mock('@/components/layout/header',{Header:()=> <header>现有页头</header>});
mock('@/lib/auth-context',{useAuth:()=>({user:{role:'member',access_profile:'standard'}})});
mock('@/components/skill-editor/EnhancedFilePicker',{__esModule:true,default:()=>null});
const {render,screen,within,cleanup,fireEvent,waitFor}=require('@testing-library/react') as typeof import('@testing-library/react');
const {FormPage}=require('./FormPage') as typeof import('./FormPage');
const {QuestionSource}=require('./QuestionSource') as typeof import('./QuestionSource');
const {QuestionRegistration}=require('./QuestionChecklist') as typeof import('./QuestionChecklist');
const {DescribeFirst}=require('./DescribeFirst') as typeof import('./DescribeFirst');
async function settle(){await React.act(async()=>{await new Promise(resolve=>setImmediate(resolve));});}
async function click(name:string|RegExp){fireEvent.click(screen.getByRole('button',{name}));await settle();}
async function open(saved=false){
  window.history.replaceState(null,'',saved?'/skill-studio/create?draft_id=draft-b1':'/skill-studio/create');
  render(<FormPage/>);await settle();
  if(!saved){
    await click('自己填写');
    fireEvent.click(screen.getByRole('radio',{name:/一次住院病历/}));await settle();await settle();
  }
}
function forbiddenCalls(){return calls.filter(c=>['describe','review','prepare','generate','propose','analysis','qualification','run'].includes(c.name));}
afterEach(()=>{cleanup();calls.length=0;stored=fixture();failConfirm=false;editDelay=null;createDelay=null;sourceFailure=false;window.history.replaceState(null,'','/skill-studio/create');});

test('new root preserves the raw requirement and advances with no model or ingestion entry',async()=>{
  await open();
  assert.equal(calls.some(c=>c.name==='adopt-record'),false);
  const raw='  一句话原文\r\n可能、不、仅、除外都保留。 ';
  fireEvent.change(screen.getByLabelText('你希望完成什么检查？'),{target:{value:raw}});
  // HTML textareas normalize CRLF; the API receives exactly the control's current value.
  const control=(screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value;
  fireEvent.change(screen.getByLabelText('给这项工作起个名字'),{target:{value:'作者任务'}});
  assert.equal((screen.getByLabelText('以后会用到什么材料？') as HTMLSelectElement).value,'record');
  await click('下一步：核对与补充');await new Promise(resolve=>setTimeout(resolve,15));await settle();
  assert.equal(calls.filter(c=>c.name==='create'&&c.args[0].form.authoring_questions).length,1);
  const create=calls.find(c=>c.name==='create'&&c.args[0].form.authoring_questions)!.args[0];
  assert.equal(create.authoring_flow,'questions_v1');
  assert.equal((stored.form as any).authoring_questions.original_requirement,control);
  for(const key of ['purpose','checks','notes','output'])assert.equal(create.form[key],'');
  assert.equal(create.form.authoring_questions.schema_version,'authoring_questions/v3');assert.ok(screen.getByRole('button',{name:/② 核对做法/}));
  assert.equal(screen.queryByRole('button',{name:'生成试跑版本'}),null);
  assert.equal(screen.queryByRole('button',{name:'上传要处理的材料'}),null);
  assert.ok(calls.some(c=>c.name==='brief-metadata'));
  assert.deepEqual(forbiddenCalls(),[]);
});

test('all questions remain in the directory while only one answer is edited and no disposition is preselected',async()=>{
  await open(true);
  const directory=screen.getByRole('navigation',{name:'全部问题目录'});
  assert.equal(within(directory).getAllByRole('button',{hidden:true}).length,69);
  const panel=document.getElementById('question-question-0')!;
  assert.equal(within(panel).getByLabelText('本题怎样处理').getAttribute('value'),null);
  assert.equal((within(panel).getByLabelText('本题怎样处理') as HTMLSelectElement).value,'');
  assert.equal(screen.queryAllByLabelText('本次决定').length,0);
  assert.ok(screen.getByText(/固定清单共 69 项/));
  fireEvent.click(within(directory).getByRole('button',{name:/固定问题 2：/,hidden:true}));await settle();
  assert.equal(document.getElementById('question-question-1')?.tagName,'DIV');
  assert.deepEqual(forbiddenCalls(),[]);
});

test('D26 impact list formats its aspect names and retains other registered labels',async()=>{
  const aspect=stored.registered_items![0];
  aspect.label='核对 U.S.。';
  stored.registered_items!.push({...aspect,id:'another-aspect',label:'核对分隔符是否为;。'},
    {...aspect,id:'field-one',kind:'field',label:'字段原名。',aspect_ids:[aspect.id]});
  stored.questionnaire!.questions[0].bindings=[aspect.id,'another-aspect','field-one'];
  await open(true);
  assert.ok(screen.getByText('影响项：核对 U.S.、核对分隔符是否为;、字段原名。。确认只处理本题；不代表院方批准。'));
});
test('D27 question preview cleans readback and keeps the quoted source verbatim',async()=>{
  const question=stored.questionnaire!.questions[0];
  const raw='核对 U.S.。、核对分隔符是否为;。。';
  question.readback='本题回读：'+raw;
  question.answer.sources=[{kind:'author_text',fragment:raw,original_text:raw}];
  await open(true);
  const preview=within(document.getElementById('question-question-0')!).getByLabelText('本题回读');
  assert.ok(within(preview).getByText('本题回读：核对 U.S.、核对分隔符是否为;。'));
  assert.ok(within(preview).getByText(raw));
  assert.equal(calls.some(call=>['update','confirm','complete'].includes(call.name)),false);
});
test('candidate save is separate from confirmation and preserves negation and newer typing during save',async()=>{
  await open(true);
  const panel=()=>within(document.getElementById('question-question-0')!);
  fireEvent.change(panel().getByLabelText('本题怎样处理'),{target:{value:'author'}});
  fireEvent.change(panel().getByLabelText('本次决定'),{target:{value:'原文：仅在甲成立时核对，不推断乙；可能的例外另记。'}});
  fireEvent.change(panel().getByLabelText('适用对象与范围'),{target:{value:'合成对象'}});
  fireEvent.change(panel().getByLabelText('适用前提'),{target:{value:'甲前提'}});
  assert.equal((panel().getByRole('button',{name:'确认并写入'}) as HTMLButtonElement).disabled,true);
  let release!:()=>void;editDelay=new Promise<void>(resolve=>{release=resolve;});
  fireEvent.click(panel().getByRole('button',{name:'保存本题候选，查看回读'}));await settle();
  fireEvent.change(panel().getByLabelText('本次决定'),{target:{value:'更新输入：仅在丙成立时核对，不推断丁。'}});
  await React.act(async()=>{release();await editDelay;});editDelay=null;await settle();
  assert.equal((panel().getByLabelText('本次决定') as HTMLTextAreaElement).value,'更新输入：仅在丙成立时核对，不推断丁。');
  assert.equal((panel().getByRole('button',{name:'确认并写入'}) as HTMLButtonElement).disabled,true);
  assert.equal(stored.form.checks,'');
  await click('保存本题候选，查看回读');
  assert.equal(stored.form.checks,'');
  await click('确认并写入');
  assert.equal(stored.form.checks,'更新输入：仅在丙成立时核对，不推断丁。');
  assert.equal(calls.filter(c=>c.name==='confirm').length,1);
  assert.deepEqual(forbiddenCalls(),[]);
});

test('CAS conflict keeps local input and presents an explicit reload choice',async()=>{
  stored=fixture(true);await open(true);failConfirm=true;
  const directory=screen.getByRole('navigation',{name:'全部问题目录'});
  fireEvent.click(within(directory).getByRole('button',{name:/固定问题 2：/,hidden:true}));await settle();
  await click('确认并写入');
  assert.match(screen.getByRole('alert').textContent||'',/服务器/);
  assert.ok(screen.getByRole('button',{name:'读取服务器内容以比较'}));
  assert.equal((within(document.getElementById('question-question-1')!).getByLabelText('本次决定') as HTMLTextAreaElement).value,'作者逐字原话：仅核对，不推断。');
});

test('manual blank output structure confirms independently, completes and reopens the same checkpoint',async()=>{
  stored=fixture(true);await open(true);
  await click(/③ 看结果样子/);
  assert.equal((screen.getByLabelText('输出结构') as HTMLSelectElement).value,'');
  assert.equal((screen.getByLabelText('展示范围') as HTMLSelectElement).value,'');
  fireEvent.change(screen.getByLabelText('输出结构'),{target:{value:'row'}});
  fireEvent.change(screen.getByLabelText('展示范围'),{target:{value:'all'}});
  await click('添加空白栏目');
  fireEvent.change(screen.getByLabelText('栏目名称 1'),{target:{value:'示意字段与出处'}});
  assert.match(screen.getByLabelText('格式示意').textContent||'',/无患者结论/);
  await click('确认输出结构与已保存的输出问题');
  await click(/④ 试一试并发布/);
  await click('保存完整草稿');
  assert.ok(screen.getByText('完整创建草稿已保存，尚未生成运行版本'));
  assert.equal(calls.find(c=>c.name==='complete')!.args[1].expected_revision,stored.revision);
  cleanup();await open(true);
  assert.ok(screen.getByText('完整创建草稿已保存，尚未生成运行版本'));
  assert.deepEqual(forbiddenCalls(),[]);
});

test('manual source UI reads the authorized clause and preserves context attestation; denied source has no cached excerpt',async()=>{
  const chosen:any[]=[];
  render(<QuestionSource fileIds={['source-one']} names={{'source-one':'合成资料'}} onSelect={s=>chosen.push(s)}/>);
  fireEvent.change(screen.getByLabelText('选择原文资料'),{target:{value:'source-one'}});await settle();
  assert.ok(screen.getByText('原条款：仅在合成前提成立时采用，例外交人工。'));
  fireEvent.click(screen.getByRole('radio'));
  fireEvent.change(screen.getByLabelText('此条款适用于本题的范围和前提'),{target:{value:'只用于本合成示意'}});
  fireEvent.click(screen.getByLabelText(/我已核对所需前提/));
  await click('将原条款放入本题候选');await waitFor(()=>assert.equal(chosen.length,1));
  assert.equal(chosen[0].kind,'source_text');
  assert.equal(chosen[0].original_text,'原条款：仅在合成前提成立时采用，例外交人工。');
  assert.match(chosen[0].document_ir_hash,/^[0-9a-f]{64}$/);
  cleanup();sourceFailure=true;
  render(<QuestionSource fileIds={['source-one']} names={{}} onSelect={()=>assert.fail('denied source adopted')}/>);
  fireEvent.change(screen.getByLabelText('选择原文资料'),{target:{value:'source-one'}});await settle();
  assert.ok(screen.getByRole('alert'));
  assert.equal(screen.queryByText('原条款：仅在合成前提成立时采用，例外交人工。'),null);
});

test('controlled describe saves the author words without a model call',async()=>{
  let raw='';
  function Input(){const [text,setText]=React.useState('');return <DescribeFirst text={text} onText={setText} disabled={false}
    onFill={()=>assert.fail('model fill')} onSkip={()=>{}} onSave={async()=>{raw=text;return true;}}
    onResume={()=>{}} saveStatus="尚未保存" materials={<p>已有资料稍后选择</p>}/>;}
  render(<Input/>);
  fireEvent.change(screen.getByLabelText('你想让助手帮你做什么？'),{target:{value:'自己填写，不等助手。'}});
  assert.equal((screen.getByLabelText('你想让助手帮你做什么？') as HTMLTextAreaElement).readOnly,false);
  await click('保存，稍后继续');assert.equal(raw,'自己填写，不等助手。');assert.deepEqual(forbiddenCalls(),[]);
});

test('a late first save cannot change the URL or inputs of the page opened after leaving',async()=>{
  let release!:()=>void;createDelay=new Promise<void>(resolve=>{release=resolve;});
  window.history.replaceState(null,'','/skill-studio/create');render(<FormPage/>);await settle();
  fireEvent.change(screen.getByLabelText('你想让助手帮你做什么？'),{target:{value:'先保存这份合成需求。'}});
  await click('保存，稍后继续');await new Promise(resolve=>setTimeout(resolve,10));await settle();
  assert.equal(calls.filter(c=>c.name==='create').length,1);
  cleanup();window.history.replaceState(null,'','/other-work?keep=this');
  await React.act(async()=>{release();await createDelay;});await settle();
  assert.equal(window.location.pathname,'/other-work');
  assert.equal(window.location.search,'?keep=this');
  assert.deepEqual(forbiddenCalls(),[]);
});

test('time field roles are explicit author registrations and are sent as typed edits',async()=>{
  const edits:any[]=[];
  render(<QuestionRegistration draft={stored} busy={false} actions={{editQuestions:async value=>{edits.push(...value);return stored;},confirmQuestion:async()=>stored}}/>);
  fireEvent.change(screen.getByLabelText('登记类型'),{target:{value:'field'}});
  const role=screen.getByLabelText('这是时间字段，分别核对其含义和使用窗口') as HTMLInputElement;
  assert.equal(role.checked,false);
  fireEvent.click(role);fireEvent.click(screen.getByLabelText('示意方面'));
  fireEvent.change(screen.getByLabelText('登记项名称'),{target:{value:'合成实际发生时间'}});
  await click('登记并展开固定问题');
  assert.deepEqual(edits[0].roles,['time']);
  assert.deepEqual(edits[0].aspect_ids,['aspect-one']);
  assert.deepEqual(forbiddenCalls(),[]);
});
