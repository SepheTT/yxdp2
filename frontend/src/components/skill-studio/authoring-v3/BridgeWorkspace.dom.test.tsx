import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React,{useEffect} from 'react';
import {JSDOM} from 'jsdom';
import {webcrypto} from 'node:crypto';
import {readFileSync} from 'node:fs';
import type {AuthoringBridge,AuthoringFormDraft,BridgeCandidates,BridgeGenerationStatus,BridgePreview,SavedVersionPreviewDetail} from '@/lib/api';
import {blankCore,lightSignature} from '@/lib/authoring-light';
import {bridge,scopeBridge,completeBridge,materialBridge,savedBridge,draft,generated,skillVersion,detail,clone,trialProgress} from './bridge-fixtures.test-support';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/skill-studio/create?draft_id=draft-synthetic',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent','MouseEvent','KeyboardEvent','FocusEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
Object.defineProperty(globalThis,'crypto',{value:webcrypto,configurable:true});dom.window.HTMLElement.prototype.scrollIntoView=()=>{};dom.window.confirm=()=>true;
const api=require('@/lib/api') as typeof import('@/lib/api');
function mock(path:string,exports:unknown){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let versionRows=[skillVersion()],versionWait:Promise<void>|null=null;
let stored:AuthoringBridge=bridge(),run=detail('partial'),saveFailure:unknown=null,generateFailure:unknown=null,saveWait:Promise<void>|null=null,generateWait:Promise<void>|null=null,gateReady=false,gateWaiting=true,publishFailure:Error|null=null,trialMode='success';
let generationStatus:BridgeGenerationStatus|undefined,statusFailure:unknown=null;
const calls:{name:string;payload:any}[]=[],edited:(string|undefined)[]=[],downloads:{blob:Blob;name:string}[]=[];
let runnerProps:any=null,previewResult:BridgePreview|null=null;
let suggestionWait:Promise<void>|null=null,suggestionFailure:unknown=null;
let materialWait:Promise<void>|null=null,materialFailure:unknown=null,materialResult:AuthoringBridge|null=null;
let targetWait:Promise<void>|null=null,targetFailure:unknown=null,targetUnsupported=false;
let delayedSaveReply:AuthoringBridge|null=null,previewWait:Promise<void>|null=null;
mock('@/lib/api',{...api,
  getAuthoringBridge:async(_id:string,sourceId?:string)=>{calls.push({name:'get',payload:sourceId});const result=clone(stored);if(sourceId)result.suggestions.target.source_id=sourceId;return result;},
  saveAuthoringBridge:async(_id:string,payload:any)=>{calls.push({name:'save',payload:clone(payload)});const reply=delayedSaveReply?clone(delayedSaveReply):null;if(saveWait)await saveWait;if(saveFailure)throw saveFailure;if(reply)return reply;stored={...stored,confirmation:clone(payload.confirmation),confirmation_current:true,bridge_revision:stored.bridge_revision+1};
    stored.generations=stored.generations.map(generation=>({...generation,current:lightSignature(generation.confirmation)===lightSignature(stored.confirmation)}));
    stored.generation=[...stored.generations].reverse().find(generation=>generation.current)||null;
    if(Object.prototype.hasOwnProperty.call(payload,'source_id')){stored.target_source_preference=payload.source_id;delete stored.target_scope_proposal;stored.samples=[];stored.selected_name_samples={};}return clone(stored);},
  suggestAuthoringBridgeTarget:async(_id:string,payload:any)=>{
    calls.push({name:'target-suggest',payload:clone(payload)});
    if(targetWait)await targetWait;
    if(targetFailure&&!payload.manual_scope)throw targetFailure;
    const next=scopeBridge();
    const sourceId=payload.manual_scope?.source_id??payload.source_id;
    if(sourceId){
      const source=stored.sources.find(source=>source.id===sourceId)!;
      next.target_scope_proposal={...next.target_scope_proposal!,source_id:source.id,description:source.label+'，逐条检查；拿不准的记录保留。'};
      next.suggestions.target.source_id=source.id;
    }
    if(payload.manual_scope){
      const changed=[stored.target_source_preference,stored.confirmation?.target.source_id,stored.target_scope_proposal?.source_id]
        .some(id=>id!=null&&id!==sourceId);
      stored.target_source_preference=sourceId;
      if(changed){
        stored.confirmation_current=false;
        if(stored.confirmation){
          stored.confirmation.target={source_id:sourceId,mode:null,exact_names:[],sample_version_ids:[]};
          delete stored.confirmation.material_selection;
        }
        delete stored.material_proposal;
        stored.samples=[];
        stored.selected_name_samples={};
      }
    }else if(targetUnsupported){
      next.target_scope_proposal={...next.target_scope_proposal!,status:'unsupported',source_id:null,description:'这段要求包含多个不同的检查范围。',unsupported_conditions:['请让一个技能使用一个共同范围；不同范围可拆成工作流步骤。']};
    }
    stored={...stored,bridge_revision:stored.bridge_revision+1,target_scope_proposal:next.target_scope_proposal,suggestions:{...stored.suggestions,target:clone(next.suggestions.target),object_unit:'source_row'}};
    return clone(stored);
  },
  suggestAuthoringBridgeReferences:async(_id:string,payload:any)=>{calls.push({name:'suggest',payload:clone(payload)});if(suggestionWait)await suggestionWait;if(suggestionFailure)throw suggestionFailure;const next=semanticReferenceBridge();stored={...stored,bridge_revision:stored.bridge_revision+1,reference_scope_proposal:next.reference_scope_proposal,suggestions:{...stored.suggestions,reference_scope:clone(next.suggestions.reference_scope)}};return clone(stored);},
  suggestAuthoringBridgeMaterials:async(_id:string,payload:any)=>{calls.push({name:'material-suggest',payload:clone(payload)});if(materialWait)await materialWait;if(materialFailure&&!payload.manual_item)throw materialFailure;const next=materialResult||materialBridge();stored={...stored,bridge_revision:stored.bridge_revision+1,material_proposal:clone(next.material_proposal)};return clone(stored);},
  listAuthoringBridgeCandidates:async(_id:string,query:any):Promise<BridgeCandidates>=>{calls.push({name:'candidates',payload:query});const names=Array.from({length:24},(_,i)=>({name:`名称${String(i+1).padStart(2,'0')}`,count:i%3+1})).filter(n=>n.name.includes(query.search||''));return {source_revision:7,source_id:query.source_id,version_id:query.version_id,identity:{},sample:null,total:names.length,page:query.page,page_size:20,unknown_rows:0,items:names.slice((query.page-1)*20,query.page*20)};},
  previewAuthoringBridge:async(_id:string,payload:any)=>{calls.push({name:'preview',payload:clone(payload)});const result:BridgePreview=previewResult?clone(previewResult):{source_revision:7,identity:{},object_count:4,check_count:2,item_count:8,background_count:6,unknown_count:0,candidate_count:4,included_count:4,excluded_count:0,selection_samples:[],objects:[],sample:null};if(previewWait)await previewWait;if(result.bridge_revision!==undefined)stored={...stored,bridge_revision:result.bridge_revision};return result;},
  prepareAuthoringForm:async(_id:string,payload:any)=>{calls.push({name:'legacy-prepare',payload});throw Error('unexpected synchronous preparation');},
  generateAuthoringForm:async(_id:string,payload:any)=>{calls.push({name:'legacy-generate',payload});throw Error('unexpected synchronous generation');},
  getAuthoringBridgeGeneration:async()=>{
    calls.push({name:'generation-status',payload:null});if(statusFailure)throw statusFailure;
    if(generationStatus)return clone(generationStatus);
    const generation=stored.generations.at(-1);
    return generation?.current&&generation.apply_result?{status:'succeeded',apply_result:clone(generation.apply_result)}:null;
  },
  startAuthoringBridgeGeneration:async(_id:string,payload:any)=>{
    calls.push({name:'generate',payload});if(generateWait)await generateWait;if(generateFailure)throw generateFailure;
    if(!generationStatus)stored=savedBridge();
    return {status:'queued'};
  },
  getAuthoringForm:async()=>({...draft(),generation:{source_revision:7,checks:[],issues:[],apply_result:generated}}),
  listSkillVersions:async()=>{if(versionWait)await versionWait;return clone(versionRows);},getSkillDetail:async()=>({visibility_scope:'user'}),
  getPatientRecordVersion:async(id:string)=>({version_id:id,encounter_id:id==='record-a'?'encounter-a':'encounter-b',upload_sequence:1,identifier_summary:[],status:'active',processing:{classification:{run_ready:true}}}),
  getSavedVersionPreview:async()=>{calls.push({name:'read-run',payload:run.run_id});return clone(run);},
  cancelSavedVersionPreview:async(id:string)=>{calls.push({name:'cancel',payload:id});return {run_id:id,cancel_requested:true,status:'running',cancelled:false};},
  getDecisionPublishGate:async()=>{calls.push({name:'gate',payload:null});return {ready:gateReady,items:[{code:'record_admin_review',passed:gateReady,message:gateReady?'管理员已核对批准，可以发布。':gateWaiting?'等待管理员核对批准。':'请先完成符合发布要求的试跑。'},{code:'trial_ready',passed:gateReady||gateWaiting,message:'试跑记录已核对。'}]};},
  publishSkillVersion:async(...args:any[])=>{calls.push({name:'publish',payload:args});if(publishFailure)throw publishFailure;return {};},
});
mock('@/components/layout/header',{Header:()=>null});
mock('@/components/chat/PatientRecordPicker',{PatientRecordPicker:({open,onSelect,onClose,title}:any)=>open?<section role="dialog" aria-label={title}><button onClick={()=>{onSelect({encounterId:'encounter-a',versionId:'record-a',label:'样例甲'});onClose();}}>使用样例甲</button><button onClick={()=>{onSelect({encounterId:'encounter-b',versionId:'record-b',label:'样例乙'});onClose();}}>使用样例乙</button></section>:null});
mock('@/components/skill-editor/TestRunner',{__esModule:true,default:(props:any)=>{runnerProps=props;useEffect(()=>{calls.push({name:'runner',payload:{skillId:props.skillId,skillVersionId:props.skillVersionId,inputs:props.inputs}});void props.onSavedVersionRunChange({runId:'run-synthetic',running:trialMode==='running',detail:clone(run)});},[]);return null;}});
mock('@/lib/artifact-export',{downloadBlob:(blob:Blob,name:string)=>downloads.push({blob,name})});
const {BridgeWorkspace}=require('./BridgeWorkspace') as typeof import('./BridgeWorkspace');
const {BridgeGeneratePanel}=require('./BridgeGeneratePanel') as typeof import('./BridgeGeneratePanel');
const {BridgePublishPanel}=require('./BridgePublishPanel') as typeof import('./BridgePublishPanel');
const {render,screen,fireEvent,cleanup,act,within,waitFor}=require('@testing-library/react') as typeof import('@testing-library/react');
async function settle(ms=20){for(const style of document.querySelectorAll('style'))style.textContent=style.textContent?.replace(/[^{}]*:has\([^)]*\)\{[^}]*\}/g,'')||'';await act(async()=>{await new Promise(r=>setTimeout(r,ms));});}
const onDraft=(_d:AuthoringFormDraft)=>{};const onRecordPreview=async(id:string)=>{calls.push({name:'attach',payload:id});};
async function mount(step='draft',data:AuthoringBridge=bridge(),savedDraft=draft()){stored=clone(data);window.history.replaceState(null,'',`/skill-studio/create?draft_id=draft-synthetic&bridge_step=${step}`);render(<BridgeWorkspace draft={savedDraft} returnTo="/skill-studio" onEdit={key=>edited.push(key)} onDraft={onDraft} onRecordPreview={onRecordPreview}/>);await settle();}
async function click(name:string|RegExp){fireEvent.click(screen.getByRole('button',{name}));await settle();}
test('D27 saved requirements dialog cleans readback without editing the stored draft',async()=>{
  const savedDraft=draft();
  const original='共同办法用于：核对 U.S.。、核对分隔符是否为;。。';
  savedDraft.questionnaire={core_questions:[{key:'C9',title:'信息不足时',readback:original}]} as AuthoringFormDraft['questionnaire'];
  const before=clone(savedDraft);
  await mount('draft',bridge(),savedDraft);
  await click('查看已保存内容');
  const dialog=screen.getByRole('dialog',{name:'查看已保存内容'});
  assert.ok(within(dialog).getByText('共同办法用于：核对 U.S.、核对分隔符是否为;。'));
  assert.deepEqual(savedDraft,before);
  assert.equal(calls.some(call=>call.name==='save'),false);
});
test('D23 completed draft card displays both legacy and clean server readbacks',async()=>{
  const example=JSON.parse(readFileSync('../tasks/b1-authoring/d23-readback-fixture.json','utf8'));
  for(const readback of [example.baseline_readbacks.C1,example.display_readbacks.C1]){
    const savedDraft=draft();
    const coreQuestions=[{key:'C1',readback,core_answer:{...blankCore('C1'),aspects:example.aspects}}];
    savedDraft.questionnaire={core_questions:coreQuestions} as AuthoringFormDraft['questionnaire'];
    const savedQuestions=clone(savedDraft.questionnaire);
    await mount('draft',bridge(),savedDraft);
    assert.equal(screen.getByText('检查方面',{selector:'dt'}).nextElementSibling?.textContent,example.display_readbacks.C1);
    assert.deepEqual(savedDraft.questionnaire,savedQuestions);
    assert.equal(calls.some(call=>call.name==='save'),false);
    cleanup();
    calls.length=0;
  }
});
async function adopt(){if(screen.queryByRole('button',{name:'已采用这个范围'}))return;if(!screen.queryByRole('button',{name:'采用这个范围'}))await click('理解检查范围');await click('采用这个范围');}
async function fill(){await adopt();if(screen.queryByText('还没有选择样例')){await click('选择样例');await click('使用样例甲');}for(const [word,category] of [['符合','正常'],['需处理','有问题'],['待核','需人工']]){const group=screen.getByRole('group',{name:`“${word}”`});fireEvent.click(within(group).getByRole('radio',{name:category}));}await settle();}
function controlled(data=bridge()){function Harness(){const [value,setValue]=React.useState(clone(data.suggestions));return <BridgeGeneratePanel draftId="draft-synthetic" data={data} value={value} disabled={false} attempted={false} onChange={setValue} onSuggestTarget={async()=>{}} onEditTarget={()=>{}} onEditWords={()=>{}} onSample={()=>{}}/>;}return render(<Harness/>);}
const drugClassQuote='逐条检查抗菌药物医嘱。';
function drugClassBridge(hasReferences=false):AuthoringBridge {
  const data=materialBridge('not_suggested');
  data.material_has_reference_bindings=hasReferences;
  data.sources[0].label='用药医嘱';
  data.target_scope_proposal!.target_class={class_name:'抗菌药物',author_quote:drugClassQuote};
  data.target_scope_proposal!.author_quote=drugClassQuote;
  data.target_scope_proposal!.description='逐条检查用药医嘱。按已确认资料核实“抗菌药物”类别；不能确认的保留检查。';
  data.object_requirement.note=drugClassQuote;
  data.material_manual_segments=[{key:'C2.note',text:drugClassQuote,aspect_ids:[]},{key:'C3.aspect-a.method',text:'核对抗菌药物疗程。',aspect_ids:['aspect-a']}];
  data.material_manual_source_ids=['source-a'];
  if(!hasReferences){
    delete data.reference_scope_proposal;
    delete data.confirmation!.reference_scope;
    delete data.suggestions.reference_scope;
    data.confirmation!.background_source_ids=[];
  }
  return data;
}
function drugClassResult(data:AuthoringBridge):AuthoringBridge {
  const next=clone(data);
  next.material_proposal={...next.material_proposal!,status:'suggested',items:[{
    id:'material-drug-target',kind:'classification',class_name:'抗菌药物',title:'抗菌药物',purpose:'target',
    definition:drugClassQuote,definition_basis:'drug_label',
    author_spans:[{key:'C2.note',quote:drugClassQuote,text_hash:'d'.repeat(64)}],
    aspect_ids:['aspect-a','aspect-b'],aspect_labels:['方面甲','方面乙'],source_ids:['source-a'],source_labels:['用药医嘱'],guidelines:[],
  }]};
  return next;
}
afterEach(()=>{versionWait=null;versionRows=[skillVersion()];cleanup();calls.length=0;edited.length=0;downloads.length=0;stored=bridge();run=detail('partial');saveFailure=null;generateFailure=null;generationStatus=undefined;statusFailure=null;saveWait=null;delayedSaveReply=null;generateWait=null;suggestionWait=null;suggestionFailure=null;targetWait=null;targetFailure=null;targetUnsupported=false;materialWait=null;materialFailure=null;materialResult=null;gateReady=false;gateWaiting=true;publishFailure=null;runnerProps=null;previewResult=null;previewWait=null;trialMode='success';});
test('zero-guide drug target requests automatic suggestions and still needs adoption and a sample check',async()=>{
  const data=drugClassBridge();
  materialResult=drugClassResult(data);
  await mount('generate',data);
  const target=screen.getByRole('region',{name:'检查哪些记录'});
  const card=screen.getByRole('region',{name:'要识别的类别'});
  assert.match(target.textContent!,/按说明书分类核实“抗菌药物”/);
  assert.doesNotMatch(target.textContent!,/按已确认资料核实/);
  assert.ok(within(card).getByText('类别会按说明书分类核实。范围无法确认的记录会单列，请人工核对。'));
  await click('确认并生成第 1 版');
  assert.ok(within(card).getByText('请核对并采用用于检查范围的类别。'));
  assert.equal(calls.some(call=>call.name==='generate'),false);
  await click('整理类别建议');
  const {payload}=calls.find(call=>call.name==='material-suggest')!;
  assert.equal(payload.manual_item,undefined);
  assert.equal(payload.confirmation.reference_scope,undefined);
  assert.equal(payload.confirmation.target.scope_proposal_hash,data.target_scope_proposal!.proposal_hash);
  const item=within(card).getByRole('heading',{name:'抗菌药物'}).closest('article')!;
  assert.ok(within(item).getByText('按药品说明书分类核实'));
  const use=within(card).getByRole('radio',{name:/本版使用下列建议/}) as HTMLInputElement;
  assert.equal(use.checked,false);
  assert.equal((within(target).getByRole('button',{name:'用这个样例看看会查哪些记录'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(use);await settle();
  assert.equal((within(target).getByRole('button',{name:'用这个样例看看会查哪些记录'}) as HTMLButtonElement).disabled,false);
  await click('确认并生成第 1 版');
  assert.ok(within(target).getByText('请打开样例，看看这次会检查哪些记录。'));
  assert.equal(calls.some(call=>call.name==='generate'),false);
});
test('zero-guide drug target preselects its original quote and source in the existing manual dialog',async()=>{
  const data=drugClassBridge();
  materialResult=drugClassResult(data);
  await mount('generate',data);
  await click('手动填写类别');
  const dialog=within(screen.getByRole('dialog',{name:'手动填写类别'}));
  assert.equal((dialog.getByRole('textbox',{name:'类别名称'}) as HTMLInputElement).value,'抗菌药物');
  assert.equal((dialog.getByRole('textbox',{name:'类别定义原句'}) as HTMLTextAreaElement).value,drugClassQuote);
  assert.equal((dialog.getByRole('checkbox',{name:'用药医嘱'}) as HTMLInputElement).checked,true);
  assert.equal(dialog.queryByRole('group',{name:'使用哪些资料原文'}),null);
  await click('保存类别内容');
  assert.deepEqual(calls.find(call=>call.name==='material-suggest')!.payload.manual_item,{
    kind:'classification',class_name:'抗菌药物',definition_quote:{key:'C2.note',quote:drugClassQuote},
    aspect_ids:['aspect-a','aspect-b'],source_ids:['source-a'],guideline_ids:[],purpose:'target',definition_basis:'drug_label',
  });
  assert.equal((screen.getByRole('radio',{name:/本版使用下列建议/}) as HTMLInputElement).checked,false);
});
for (const [sourceLabel,className,quote] of [
  ['收费明细','可追加费用','可追加费用指出院当天已结算的费用。'],
  ['检验结果','加急检验','加急检验指已注明加急的检验项目。'],
]){
  test(`zero-guide ${sourceLabel} uses the author definition for the adopted target source`,async()=>{
    const data=drugClassBridge();
    delete data.target_scope_proposal!.target_class;
    data.target_scope_proposal!.description=`逐条检查${sourceLabel}。`;
    data.sources[0].label=sourceLabel;
    data.material_manual_source_ids=[];
    data.material_manual_segments=[{key:'C3.aspect-a.method',text:quote,aspect_ids:['aspect-a']}];
    await mount('generate',data);
    await click('手动填写类别');
    const dialog=within(screen.getByRole('dialog',{name:'手动填写类别'}));
    fireEvent.change(dialog.getByRole('textbox',{name:'类别名称'}),{target:{value:className}});
    fireEvent.change(dialog.getByRole('combobox',{name:'类别原话来自哪里'}),{target:{value:'C3.aspect-a.method'}});
    fireEvent.click(dialog.getByRole('checkbox',{name:'方面甲'}));
    fireEvent.click(dialog.getByRole('checkbox',{name:sourceLabel}));
    assert.equal(dialog.queryByRole('checkbox',{name:'类别乙'}),null);
    assert.equal(dialog.queryByRole('group',{name:'使用哪些资料原文'}),null);
    assert.equal(dialog.queryByRole('radio',{name:'按药品说明书分类核实'}),null);
    await click('保存类别内容');
    assert.deepEqual(calls.find(call=>call.name==='material-suggest')!.payload.manual_item,{
      kind:'classification',class_name:className,definition_quote:{key:'C3.aspect-a.method',quote},
      aspect_ids:['aspect-a'],source_ids:['source-a'],guideline_ids:[],definition_basis:'author_definition',
    });
  });
}
test('zero-guide drug reference class can use the drug label or the author definition',async()=>{
  const data=drugClassBridge();
  data.confirmation!.background_source_ids=['source-a'];
  await mount('generate',data);
  await click('手动填写类别');
  const dialog=within(screen.getByRole('dialog',{name:'手动填写类别'}));
  fireEvent.click(dialog.getByRole('checkbox',{name:'用“抗菌药物”确定检查哪些记录'}));
  fireEvent.change(dialog.getByRole('textbox',{name:'类别名称'}),{target:{value:'抗菌药物'}});
  fireEvent.change(dialog.getByRole('combobox',{name:'类别原话来自哪里'}),{target:{value:'C3.aspect-a.method'}});
  fireEvent.click(dialog.getByRole('checkbox',{name:'方面甲'}));
  fireEvent.click(dialog.getByRole('radio',{name:'按药品说明书分类核实'}));
  fireEvent.click(dialog.getByRole('checkbox',{name:'用药医嘱'}));
  await click('保存类别内容');
  assert.deepEqual(calls.find(call=>call.name==='material-suggest')!.payload.manual_item,{
    kind:'classification',class_name:'抗菌药物',definition_quote:{key:'C3.aspect-a.method',quote:'核对抗菌药物疗程。'},
    aspect_ids:['aspect-a'],source_ids:['source-a'],guideline_ids:[],definition_basis:'drug_label',
  });
});
test('target author quote shows each distinct line once',async()=>{
  const data=bridge();
  data.object_requirement={...data.object_requirement,range:'每一条',unit:'每一条',note:'住院病历里的抗菌药物医嘱'};
  await mount('generate',data);
  const statement=screen.getByRole('region',{name:'检查哪些记录'}).querySelector('blockquote');
  assert.equal(statement?.textContent,'每一条\n住院病历里的抗菌药物医嘱');
});
test('manual fallback saves exact target choices after suggestion fails and still requires adoption',async()=>{
  const data:AuthoringBridge={...bridge(),target_manual_options:[
    {id:'source-a',label:'费用记录',classification_supported:false,fields:{state:{label:'结算状态',known_values:['已结算','待结算']}}},
  ]};
  data.object_requirement.range='逐条核对已经结算的费用记录。';
  targetFailure=new api.ApiRequestError(422,'failed','bridge_target_suggestion_failed');
  await mount('generate',data);
  await click('理解检查范围');
  assert.ok(screen.getByText(/助手这次没能给出建议/));
  await click('手动选择检查范围');
  const dialog=screen.getByRole('dialog',{name:'手动选择检查范围'});
  fireEvent.change(within(dialog).getByRole('combobox',{name:'记录类别'}),{target:{value:'source-a'}});
  await click('保存检查范围');
  assert.equal(calls.filter(c=>c.name==='target-suggest').length,1);
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'已结算'}));await click('保存检查范围');
  assert.deepEqual(calls.filter(c=>c.name==='target-suggest').at(-1)!.payload.manual_scope,{
    source_id:'source-a',author_quote:data.object_requirement.range,field_values:{state:['已结算']},
  });
  assert.equal(stored.confirmation,null);
  await click('采用这个范围');await click('选择样例');await click('使用样例甲');
  await click('保存，稍后继续');
  assert.equal(stored.confirmation!.target.mode,'author_scope');
  assert.deepEqual(stored.confirmation!.target.sample_version_ids,['record-a']);
});
test('manual fallback binds a material category only to author text and confirmed references',async()=>{
  const data:AuthoringBridge={
    ...materialBridge('not_suggested'),
    material_manual_segments:[{key:'C3.aspect-a.method',text:'类别甲是费用合同中允许追加的费用。',aspect_ids:['aspect-a']}],
    material_manual_source_ids:['source-a'],
  };
  data.reference_scope_proposal!.aspect_files={'aspect-a':['reference-file']};
  data.reference_scope_proposal!.entries.push({...data.reference_scope_proposal!.entries[0],id:'unselected',title:'尚未确认的出处'});
  materialFailure=new api.ApiRequestError(502,'failed','bridge_material_suggestion_failed');
  await mount('generate',data);
  await click('整理类别建议');
  assert.equal(screen.getByRole('alert').textContent,'助手这次没能给出建议，请按原要求手动填写类别。');
  assert.equal(screen.queryByRole('button',{name:'重试生成'}),null);
  await click('手动填写类别');
  const dialog=screen.getByRole('dialog',{name:'手动填写类别'});
  fireEvent.change(within(dialog).getByRole('textbox',{name:'类别名称'}),{target:{value:'类别甲'}});
  fireEvent.change(within(dialog).getByRole('combobox',{name:'类别原话来自哪里'}),{target:{value:'C3.aspect-a.method'}});
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'方面甲'}));
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'类别甲'}));
  assert.equal(within(dialog).queryByRole('checkbox',{name:'方面乙'}),null);
  assert.equal(within(dialog).queryByRole('checkbox',{name:/尚未确认的出处/}),null);
  await click('保存类别内容');
  assert.ok(within(dialog).getByText('请选择使用此类别的检查方面、记录，以及每个方面的资料原文。'));
  assert.equal(calls.filter(c=>c.name==='material-suggest').length,1);
  fireEvent.click(within(dialog).getByRole('checkbox',{name:/原始定义/}));await click('保存类别内容');
  assert.deepEqual(calls.filter(c=>c.name==='material-suggest').at(-1)!.payload.manual_item,{
    kind:'classification',class_name:'类别甲',definition_quote:{key:'C3.aspect-a.method',quote:'类别甲是费用合同中允许追加的费用。'},
    aspect_ids:['aspect-a'],source_ids:['source-a'],guideline_ids:['reference-entry'],
  });
  assert.equal(stored.confirmation!.material_selection,undefined);
  assert.equal((screen.getByRole('radio',{name:/本版使用下列建议/}) as HTMLInputElement).checked,false);
});
test('a bound guide that cannot be displayed still requires confirmed material quotes',async()=>{
  const data=drugClassBridge(true);
  delete data.reference_scope_proposal;
  delete data.confirmation!.reference_scope;
  delete data.suggestions.reference_scope;
  data.reference_scope_unavailable=true;
  await mount('generate',data);
  assert.match(screen.getByRole('region',{name:'检查哪些记录'}).textContent!,/按已确认资料核实/);
  await click('确认并生成第 1 版');
  assert.ok(screen.getByText('请确认用于检查范围的类别，并为它选择资料原文。'));
  await click('手动填写类别');
  const dialog=within(screen.getByRole('dialog',{name:'手动填写类别'}));
  fireEvent.click(dialog.getByRole('checkbox',{name:'用“抗菌药物”确定检查哪些记录'}));
  fireEvent.change(dialog.getByRole('combobox',{name:'类别原话来自哪里'}),{target:{value:'C2.note'}});
  fireEvent.click(dialog.getByRole('checkbox',{name:'方面甲'}));
  assert.ok(dialog.getByRole('group',{name:'使用哪些资料原文'}));
  await click('保存类别内容');
  assert.equal(calls.some(call=>call.name==='material-suggest'),false);
  assert.ok(dialog.getByText('请选择使用此类别的检查方面、记录，以及每个方面的资料原文。'));
});
test('manual fallback keeps an adopted category pending until material and sample are ready',async()=>{
  const data=materialBridge('not_suggested');
  const quote='核对类别甲范围内的费用。';
  data.object_requirement={...data.object_requirement,range:'每一条',unit:'每一条',note:quote};
  data.target_scope_proposal!.target_class={class_name:'类别甲',author_quote:quote};
  data.target_scope_proposal!.author_quote=quote;
  data.material_manual_segments=[{key:'C2.note',text:quote,aspect_ids:[]}];
  data.material_manual_source_ids=['source-a'];
  data.reference_scope_proposal!.aspect_files={'aspect-a':['reference-file'],'aspect-b':[]};
  data.confirmation!.reference_scope!.by_aspect={'aspect-a':['reference-entry'],'aspect-b':[]};
  data.suggestions.reference_scope=clone(data.confirmation!.reference_scope);
  await mount('generate',data);
  await click('更换样例');await click('使用样例乙');await settle(840);
  assert.equal(calls.some(c=>c.name==='save'),false);
  assert.ok(screen.getByText('请先核对用于检查范围的类别和出处，再查看样例。'));
  await click('手动填写类别');
  const dialog=screen.getByRole('dialog',{name:'手动填写类别'});
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'用“类别甲”确定检查哪些记录'}));
  fireEvent.change(within(dialog).getByRole('combobox',{name:'类别原话来自哪里'}),{target:{value:'C2.note'}});
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'方面甲'}));
  fireEvent.click(within(dialog).getByRole('checkbox',{name:/原始定义/}));
  await click('保存类别内容');
  assert.deepEqual(calls.filter(c=>c.name==='material-suggest').at(-1)!.payload.manual_item,{
    kind:'classification',class_name:'类别甲',definition_quote:{key:'C2.note',quote},
    aspect_ids:['aspect-a'],source_ids:['source-a'],guideline_ids:['reference-entry'],purpose:'target',
  });
  assert.equal(calls.some(c=>c.name==='generate'),false);
  await click('修改检查范围原话');
  assert.deepEqual(edited,['C2']);
  assert.equal(calls.some(c=>c.name==='save'),false);
});
test('sample advice failure retains unresolved rows and offers a different sample without reasking',async()=>{
  const data=completeBridge();
  const preview:BridgePreview={
    source_revision:7,identity:{},sample:data.samples[0],object_count:2,check_count:2,item_count:4,background_count:0,
    unknown_count:2,candidate_count:2,included_count:0,excluded_count:0,objects:[],selection_samples:[],sample_suggestion_failed:true,
  };
  previewResult=preview;
  await mount('generate',data);
  await click('用这个样例看看会查哪些记录');
  const dialog=screen.getByRole('dialog',{name:'这个样例会检查哪些记录'});
  assert.ok(within(dialog).getByText(/助手这次没能给出建议/));
  assert.ok(within(dialog).getByText(/将检查 2 条，其中未确定 2 条/));
  fireEvent.click(within(dialog).getByRole('button',{name:'更换样例'}));await settle();
  assert.ok(screen.getByRole('button',{name:'使用样例乙'}));
  assert.equal(calls.filter(c=>c.name==='preview').length,1);
});
test('material suggestions follow background, expose actual scope and do not adopt or call a model on reading',async()=>{
  await mount('generate',materialBridge());const card=screen.getByRole('region',{name:'要识别的类别'});
  assert.ok(screen.getByRole('region',{name:'还要参考哪些记录'}).compareDocumentPosition(card)&Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(within(card).getAllByRole('radio').some(input=>(input as HTMLInputElement).checked),false);
  const category=within(card).getByRole('heading',{name:'作者类别甲'}).closest('article')!;
  assert.ok(within(category).getByText('方面乙'));assert.equal(within(category).queryByText('方面甲'),null);
  fireEvent.click(within(category).getByText('展开原文与出处'));await settle();
  assert.ok(within(category).getByText('参考资料中已确认的完整原文，不能用建议代替。'));
  assert.equal(within(card).queryByText(/material-class|proposal_hash|canonical_name/),null);
  assert.equal(calls.some(c=>c.name==='material-suggest'),false);assert.equal(Object.prototype.hasOwnProperty.call(stored.confirmation!,'material_selection'),false);
});
test('D27 material correction failure gives the manual next step and every known reason in one sentence',async()=>{
  await mount('generate',materialBridge('not_suggested'));
  const reason='参考记录未从本次可选范围中完整选择，请重新整理';
  const issues=Array.from({length:12},(_,i)=>({item:i+1,field:['items',i,'source_ids'],reason_code:'source_not_available',message:reason+'。'}));
  const reasons=issues.map(issue=>'第 '+issue.item+' 项：'+reason).join('；');
  for(const [model_calls_used,lead] of [[2,'助手这次没能给出建议'],[0,'这次没能整理类别']] as const){
    materialFailure=new api.ApiRequestError(502,'failed','bridge_material_suggestion_failed',undefined,{issues,model_calls_used,message:'raw private-document-uuid'});
    await click('整理类别建议');
    const text=screen.getByRole('alert').textContent!;
    assert.equal(text,lead+'，请按原要求手动填写类别：'+reasons+'。');
    assert.doesNotMatch(text,/。；|source_ids|reason_code|source_not_available|private-document-uuid/);
  }
  materialFailure=new api.ApiRequestError(502,'failed','bridge_material_suggestion_failed',undefined,{model_calls_used:0});
  await click('整理类别建议');
  assert.equal(screen.getByRole('alert').textContent,'这次没能整理类别，请按原要求手动填写类别。');
  assert.equal(calls.some(c=>c.name==='generate'),false);
  assert.equal(stored.confirmation!.target.mode,'author_scope');
});
test('D27 closure 2 shows the required target and reference source reasons together',async()=>{
  await mount('generate',materialBridge('not_suggested'));
  const issues=[
    {item:null,field:['purpose'],reason_code:'target_binding_required',message:'当前检查范围需要确认一个有原文出处的类别，请手动填写或重新整理。'},
    {item:1,field:['items',0,'source_ids'],reason_code:'source_not_available',message:'参考记录未从本次可选范围中完整选择，请重新整理。'},
  ];
  materialFailure=new api.ApiRequestError(502,'failed','bridge_material_suggestion_failed',undefined,{issues,model_calls_used:2});
  await click('整理类别建议');
  const text=screen.getByRole('alert').textContent!;
  assert.equal(text,'助手这次没能给出建议，请按原要求手动填写类别：整理结果：当前检查范围需要确认一个有原文出处的类别，请手动填写或重新整理；第 1 项：参考记录未从本次可选范围中完整选择，请重新整理。');
  assert.doesNotMatch(text,/。；|purpose|target_binding_required|source_ids/);

  issues[0].message='不在白名单的任意后端文字。';
  await click('整理类别建议');
  assert.equal(screen.getByRole('alert').textContent,'助手这次没能给出建议，请按原要求手动填写类别。');
});
test('D27 closure 2 shows the definition basis and guideline conflict reasons',async()=>{
  await mount('generate',materialBridge('not_suggested'));
  const issues=[
    {item:1,field:['items',0,'definition_basis'],reason_code:'definition_basis_not_available',message:'有参考资料时，请选择已确认的资料原文。仅在没有参考资料时可单独使用药品说明书或作者定义。'},
    {item:1,field:['items',0,'guideline_ids'],reason_code:'guideline_basis_conflict',message:'资料出处未从已确认的原文条目中完整选择，请重新整理。'},
  ];
  materialFailure=new api.ApiRequestError(502,'failed','bridge_material_suggestion_failed',undefined,{issues,model_calls_used:0});
  await click('整理类别建议');
  const text=screen.getByRole('alert').textContent!;
  assert.equal(text,'这次没能整理类别，请按原要求手动填写类别：第 1 项：有参考资料时，请选择已确认的资料原文。仅在没有参考资料时可单独使用药品说明书或作者定义；第 1 项：资料出处未从已确认的原文条目中完整选择，请重新整理。');
  assert.doesNotMatch(text,/。；|definition_basis|guideline_basis_conflict|guideline_ids/);
});
test('one use choice, individual removal and the existing bottom action save exact material IDs and restore on refresh',async()=>{
  await mount('generate',materialBridge());fireEvent.click(screen.getByRole('radio',{name:/本版使用下列建议/}));await settle();
  await click('移除作者类别甲');await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.material_selection,{proposal_hash:'f'.repeat(64),selected_ids:['material-class-second']});
  cleanup();await mount('generate',stored);assert.equal(screen.queryByRole('heading',{name:'作者类别甲'}),null);
  assert.ok(screen.getByRole('heading',{name:'作者类别乙'}));
  await click('确认并生成第 1 版');assert.equal(calls.filter(c=>c.name==='generate').length,1);
  assert.deepEqual(calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation.material_selection.selected_ids,['material-class-second']);
  assert.equal(calls.some(c=>c.name==='material-suggest'),false);
});
test('organizing binds pending target background and references without replacing them with the returned server confirmation',async()=>{
  const data=materialBridge('not_suggested');data.reference_scope_proposal!.entries.push({id:'reference-other',file_id:'reference-file',document_id:'reference-document',document_name:'合成核对说明',title:'补充定义',pages:[3],text:'另一处真实原文。'});
  await mount('generate',data);
  await click('更换样例');await click('使用样例乙');
  const background=screen.getByRole('region',{name:'还要参考哪些记录'});fireEvent.click(within(background).getByRole('button',{name:'修改'}));await settle();
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('checkbox',{name:'类别乙'}));await click('保存参考背景');
  await click('添加其他内容');fireEvent.click(screen.getByRole('checkbox',{name:'补充定义（第3页）'}));await settle();
  // The response deliberately still contains the older saved confirmation.
  stored.confirmation=clone(data.confirmation!);await click('整理类别建议');
  const request=calls.find(c=>c.name==='material-suggest')!.payload;
  assert.equal(request.confirmation.target.mode,'author_scope');assert.equal(request.confirmation.target.scope_proposal_hash,data.target_scope_proposal!.proposal_hash);
  assert.deepEqual(request.confirmation.target.sample_version_ids,['record-b']);assert.deepEqual(request.confirmation.background_source_ids,['source-a']);
  assert.deepEqual(request.confirmation.reference_scope.selected_ids,['reference-entry','reference-other']);
  assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));assert.ok(screen.getByText('样例乙'));
  assert.ok(within(background).getByText('同一病历的全部类别甲作为参考背景。'));
  assert.equal((screen.getByRole('checkbox',{name:'补充定义（第3页）'}) as HTMLInputElement).checked,true);
  assert.equal(screen.getAllByRole('radio').filter(input=>(input as HTMLInputElement).name==='bridge-material-use').some(input=>(input as HTMLInputElement).checked),false);
});
test('organizing locks duplicate clicks and an uncertain retry reuses the same request and pending choices',async()=>{
  await mount('generate',materialBridge('not_suggested'));let release!:()=>void;materialWait=new Promise(resolve=>{release=resolve;});materialFailure=Error('synthetic uncertain response');
  const action=screen.getByRole('button',{name:'整理类别建议'});fireEvent.click(action);fireEvent.click(action);await settle();
  assert.equal(calls.filter(c=>c.name==='material-suggest').length,1);assert.equal((screen.getByRole('button',{name:'正在整理类别建议…'}) as HTMLButtonElement).disabled,true);
  await act(async()=>{release();await new Promise(resolve=>setTimeout(resolve,15));});
  materialFailure=null;materialWait=null;await click('整理类别建议');
  const requests=calls.filter(c=>c.name==='material-suggest');assert.equal(requests.length,2);assert.equal(requests[0].payload.request_id,requests[1].payload.request_id);
  assert.deepEqual(requests[0].payload.confirmation,requests[1].payload.confirmation);
  assert.equal(Object.prototype.hasOwnProperty.call(stored.confirmation!,'material_selection'),false);
});
test('selected outdated material blocks generation while removing the selection keeps the original no-declaration path',async()=>{
  const data=materialBridge('outdated');data.confirmation_current=false;data.confirmation!.material_selection={proposal_hash:'f'.repeat(64),selected_ids:['material-class']};
  await mount('generate',data);await adopt();await click('确认并生成第 1 版');assert.equal(calls.some(c=>c.name==='generate'),false);
  assert.ok(screen.getByText(/原要求、资料或记录范围已更新，请重新整理类别建议/));
  await click('移除本次类别建议');await click('确认并生成第 1 版');
  assert.equal(calls.filter(c=>c.name==='generate').length,1);assert.equal(calls.some(c=>c.name==='material-suggest'),false);
  assert.equal(Object.prototype.hasOwnProperty.call(calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation,'material_selection'),false);
});
test('unused material is omitted when its binding changes and the normal autosave keeps all other choices',async()=>{
  await mount('generate',materialBridge());fireEvent.click(screen.getByRole('radio',{name:/本次不使用，沿用原要求/}));await settle();
  assert.equal((screen.getByRole('radio',{name:/本次不使用，沿用原要求/}) as HTMLInputElement).checked,true);
  const background=screen.getByRole('region',{name:'还要参考哪些记录'});fireEvent.click(within(background).getByRole('button',{name:'修改'}));await settle();
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('checkbox',{name:'类别乙'}));await click('保存参考背景');await settle(850);
  const save=calls.filter(c=>c.name==='save').at(-1)!;assert.ok(save);
  assert.equal(Object.prototype.hasOwnProperty.call(save.payload.confirmation,'material_selection'),false);
  assert.deepEqual(save.payload.confirmation.background_source_ids,['source-a']);assert.equal(save.payload.confirmation.target.mode,'author_scope');
  assert.equal(calls.some(c=>c.name==='material-suggest'),false);await click('确认并生成第 1 版');assert.equal(calls.filter(c=>c.name==='generate').length,1);
});
test('reopening an invalidated empty selection leaves the old declaration-free path without restoring a stale empty hash',async()=>{
  const data=materialBridge('outdated');data.confirmation_current=false;data.confirmation!.material_selection={proposal_hash:'d'.repeat(64),selected_ids:[]};
  await mount('generate',data);await adopt();await click('保存，稍后继续');
  assert.equal(Object.prototype.hasOwnProperty.call(calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation,'material_selection'),false);
  await click('确认并生成第 1 版');assert.equal(calls.filter(c=>c.name==='generate').length,1);assert.equal(calls.some(c=>c.name==='material-suggest'),false);
});
test('editing a bound background invalidates used material immediately and a fresh proposal never remaps the old IDs',async()=>{
  const data=materialBridge();data.confirmation!.material_selection={proposal_hash:'f'.repeat(64),selected_ids:['material-class']};
  await mount('generate',data);const background=screen.getByRole('region',{name:'还要参考哪些记录'});
  fireEvent.click(within(background).getByRole('button',{name:'修改'}));await settle();fireEvent.click(within(screen.getByRole('dialog')).getByRole('checkbox',{name:'类别乙'}));await click('保存参考背景');
  assert.ok(screen.getByText(/已取消类别使用的参考记录，旧建议已失效/));await settle(850);assert.equal(calls.some(c=>c.name==='save'),false,'outdated material is not autosaved as valid confirmation');await click('确认并生成第 1 版');assert.equal(calls.some(c=>c.name==='generate'),false);
  materialResult=materialBridge();materialResult.material_proposal!.proposal_hash='a'.repeat(64);await click('重新整理类别建议');
  assert.equal((screen.getByRole('radio',{name:/本版使用下列建议/}) as HTMLInputElement).checked,false);
  fireEvent.click(screen.getByRole('radio',{name:/本次不使用，沿用原要求/}));await settle();await click('确认并生成第 1 版');
  assert.equal(calls.filter(c=>c.name==='generate').length,1);
  assert.deepEqual(calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation.material_selection,{proposal_hash:'a'.repeat(64),selected_ids:[]});
});
test('unadopted gaps do not block the original path or compile an unknown requirement',async()=>{
  const data=materialBridge();data.material_proposal!.gaps=[{id:'gap-one',message:'没有写明类别的定义，无法准确识别。',author_spans:[{key:'C4.facts',quote:'按作者明确的类别识别。',text_hash:'3'.repeat(64)}]}];
  await mount('generate',data);assert.ok(screen.getByText('没有写明类别的定义，无法准确识别。'));
  await click('确认并生成第 1 版');assert.equal(calls.filter(c=>c.name==='generate').length,1);
  assert.equal(calls.some(c=>c.name==='material-suggest'),false);assert.equal(calls.some(c=>c.name==='save'&&c.payload.confirmation.material_selection),false);
});
test('saved material history uses its own author text scope and aspect labels rather than the current draft proposal',async()=>{
  const data=savedBridge();data.generations[0].summary.material_items=clone(materialBridge().material_proposal!.items);
  data.aspects[1].label='当前已改的方面名称';data.material_proposal=clone(materialBridge().material_proposal);data.material_proposal!.items[0].definition='当前草稿的新定义，不属于旧版。';
  await mount('version',data);assert.ok(screen.getByText('本版类别建议（2 项）'));
  assert.ok(screen.getByText('只纳入作者定义的范围甲。'));assert.ok(screen.getByText('评价方面：方面乙'));
  assert.equal(screen.queryByText('当前草稿的新定义，不属于旧版。'),null);assert.equal(screen.queryByText(/当前已改的方面名称/),null);
});
test('D26 saved version joins check labels and saved material aspect names for display',async()=>{
  const labels=['核对 U.S.。','核对分隔符是否为;'];
  const checked=skillVersion();
  checked.output_schema={...checked.output_schema,result_contract:{checks:labels.map(label=>({label}))}};
  versionRows=[checked];
  const data=savedBridge();
  data.generations[0].summary.material_items=clone(materialBridge().material_proposal!.items);
  data.generations[0].summary.material_items[0].aspect_labels=labels;
  await mount('version',data);
  assert.equal(screen.getByText('检查方面',{selector:'dt'}).nextElementSibling?.textContent,'核对 U.S.、核对分隔符是否为;');
  assert.ok(screen.getByText('评价方面：核对 U.S.、核对分隔符是否为;'));
});
test('D26 generation shows the aspect lists for material and preparation columns',async()=>{
  const data=materialBridge();
  data.aspects[0].label='合成方面甲。';
  data.aspects[1].label='合成方面乙。';
  data.confirmation!.columns![0].aspect_ids=data.aspects.map(a=>a.id);
  data.material_proposal!.items[0].aspect_ids=data.aspects.map(a=>a.id);
  data.material_proposal!.items[0].aspect_labels=data.aspects.map(a=>a.label);
  await mount('generate',data);
  assert.ok(screen.getByText('用于：合成方面甲、合成方面乙'));
  const material=screen.getByRole('heading',{name:'作者类别甲'}).closest('article')!;
  assert.ok(within(material).getByText('合成方面甲、合成方面乙'));
});
test('editing a material original returns to the actual indexed author question',async()=>{
  await mount('generate',materialBridge());const category=screen.getByRole('heading',{name:'作者类别甲'}).closest('article')!;
  fireEvent.click(within(category).getByText('展开原文与出处'));await settle();
  fireEvent.click(within(category).getByRole('button',{name:'返回原要求修改'}));await settle();assert.deepEqual(edited,['C3']);
});
test('approved complete draft has one main generation action, no demo switches and no auto generation/run',async()=>{await mount();assert.ok(screen.getByRole('heading',{level:1,name:'草稿已完成，尚未生成版本'}));assert.ok(screen.getByRole('button',{name:'生成可试跑的版本'}));assert.equal(calls.some(c=>['generate','runner'].includes(c.name)),false);assert.equal(screen.queryByText('查看示例'),null);assert.equal(screen.queryByText('查看状态'),null);});
test('four visible sections unless a material role is ambiguous; no default target mode or result category',async()=>{await mount('generate');assert.equal(screen.queryByRole('region',{name:'这份资料怎样用'}),null);assert.equal(Array.from(document.querySelectorAll<HTMLInputElement>('input[name=bridge-mode]')).some(r=>r.checked),false);assert.ok(screen.getByText('已备好 2 / 4 处'));await click('确认并生成第 1 版');assert.ok(screen.getByText('还有 2 处需要选择，其他内容已保留'));assert.equal(calls.some(c=>c.name==='generate'),false);});
test('author range is understood only by explicit action and adopted without selecting source or names',async()=>{
  await mount('generate');assert.equal(calls.some(c=>c.name==='target-suggest'),false);
  assert.equal(screen.queryByRole('combobox',{name:'记录类别'}),null);assert.equal(screen.queryByRole('radio',{name:/从样例中选择名称|这一类记录全部检查/}),null);
  await click('理解检查范围');assert.ok(screen.getByText(scopeBridge().target_scope_proposal!.description));assert.equal(calls.some(c=>c.name==='save'),false);
  assert.equal((screen.getByRole('button',{name:'用这个样例看看会查哪些记录'}) as HTMLButtonElement).disabled,true);
  await click('采用这个范围');assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));
  await click('选择样例');await click('使用样例甲');await click('保存，稍后继续');
  assert.equal(stored.confirmation!.target.mode,'author_scope');assert.equal(stored.confirmation!.target.scope_proposal_hash,stored.target_scope_proposal!.proposal_hash);assert.deepEqual(stored.confirmation!.target.exact_names,[]);
});
test('understanding is single-flight and failed retry preserves local choices and request identity',async()=>{
  await mount('generate');fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'正常'}));
  let release!:()=>void;targetWait=new Promise(r=>{release=r;});targetFailure=Error('synthetic understanding failure');const button=screen.getByRole('button',{name:'理解检查范围'});fireEvent.click(button);fireEvent.click(button);await settle();assert.equal(calls.filter(c=>c.name==='target-suggest').length,1);assert.equal((screen.getByRole('button',{name:'正在理解检查范围…'}) as HTMLButtonElement).disabled,true);
  await act(async()=>{release();});await settle();assert.equal((within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'正常'}) as HTMLInputElement).checked,true);assert.equal(screen.queryByRole('button',{name:'采用这个范围'}),null);
  targetWait=null;targetFailure=null;await click('理解检查范围');const requests=calls.filter(c=>c.name==='target-suggest');assert.equal(requests.length,2);assert.equal(requests[0].payload.request_id,requests[1].payload.request_id);assert.equal(calls.some(c=>c.name==='generate'),false);
});
test('unsupported author range explains the gap, offers editing and never falls back to all records',async()=>{
  targetUnsupported=true;await mount('generate');await click('理解检查范围');assert.ok(screen.getByText('这段要求包含多个不同的检查范围。'));assert.ok(screen.getByText('请让一个技能使用一个共同范围；不同范围可拆成工作流步骤。'));assert.equal(screen.queryByRole('button',{name:'采用这个范围'}),null);assert.equal((screen.getByRole('button',{name:'用这个样例看看会查哪些记录'}) as HTMLButtonElement).disabled,true);await click('修改检查范围原话');assert.deepEqual(edited,['C2']);assert.equal(calls.some(c=>['prepare','generate','preview'].includes(c.name)),false);
});
test('three-state preview uses server counts and source links while unknown objects remain in the checks',async()=>{
  const data=completeBridge(),source={page_no:null,unit_id:'unit-a',char_start:0,char_end:12,citation_eligible:false,locator:{kind:'snapshot_detail' as const,version_id:'record-a',parse_run_id:'parse-a',snapshot_sha256:'s'.repeat(64),manifest_sha256:'m'.repeat(64),record_document_id:null,detail_id:'detail-a',unit_id:'unit-a',segment_index:0,field:'data_content' as const,start:0,end:12,detail_start:0,detail_end:12}};
  previewResult={source_revision:7,identity:{},sample:data.samples[0],object_count:3,check_count:2,item_count:6,background_count:5,unknown_count:1,candidate_count:6,included_count:2,excluded_count:3,objects:[],selection_samples:([
    ['included','记录甲','已有信息符合你写的范围。'],['unknown','记录乙','这条记录的信息不足，保留检查。'],['excluded','记录丙','已有信息明确在范围外。']
  ] as const).map(([status,name,reason],i)=>({object_id:`object-${i}`,name,status,reason,fields:{technical_field:'not-shown'},sources:[source]}))};
  controlled(data);await settle();await click('用这个样例看看会查哪些记录');assert.ok(screen.getByText('本次候选 6 条；将检查 3 条，其中未确定 1 条；范围外 3 条。'));assert.ok(screen.getByText('未确定的记录会保留，继续按你的要求检查，不会直接排除。'));
  for(const label of ['将检查样例','未确定样例','范围外样例'])assert.ok(within(screen.getByRole('region',{name:label})).getByRole('link',{name:/查看原文/}));assert.equal(screen.queryByText(/technical_field|not-shown|scope_proposal_hash/),null);assert.equal(calls.some(c=>c.name==='runner'),false);
});
test('background editor distinguishes an empty list from explicit no additional background',async()=>{controlled();const section=screen.getByRole('region',{name:'还要参考哪些记录'});fireEvent.click(within(section).getByRole('button',{name:'修改'}));await settle();const dialog=screen.getByRole('dialog');fireEvent.click(within(dialog).getByRole('checkbox',{name:'类别甲'}));fireEvent.click(within(dialog).getByRole('checkbox',{name:'类别乙'}));fireEvent.click(within(dialog).getByRole('button',{name:'保存参考背景'}));await settle();assert.ok(screen.getByText('请选择记录类别，或明确选择“不额外参考其他记录”。'));fireEvent.click(within(dialog).getByRole('checkbox',{name:'不额外参考其他记录'}));fireEvent.click(within(dialog).getByRole('button',{name:'保存参考背景'}));await settle();assert.ok(within(section).getByText('不额外参考其他记录。'));});
test('column edit validates title, purpose, unique title and aspect; deleting all never resurrects suggestions',async()=>{controlled();await click('添加栏目');await click('保存栏目');assert.ok(screen.getByText('请填写栏目名称。'));assert.ok(screen.getByText('请说明要整理哪些内容。'));assert.ok(screen.getByText('请至少选择一个使用此栏目的检查方面。'));const dialog=screen.getByRole('dialog');fireEvent.change(within(dialog).getByLabelText('栏目名称'),{target:{value:'方面甲相关记载'}});fireEvent.change(within(dialog).getByLabelText('整理哪些内容'),{target:{value:'核对相关内容'}});fireEvent.click(within(dialog).getByRole('checkbox',{name:'方面甲'}));await click('保存栏目');assert.ok(screen.getByText('已有同名栏目，请换一个容易区分的名称。'));await click('取消');await click('删除方面甲相关记载');assert.ok(screen.getByText('本版不整理病程'));assert.equal(screen.queryByRole('button',{name:'修改方面甲相关记载'}),null);});
test('only ambiguous reference pairs require a role; no whole-form approval buttons are added',async()=>{controlled(bridge(true));assert.ok(screen.getByRole('region',{name:'这份资料怎样用'}));assert.equal(screen.getAllByRole('radio',{name:/作为判断标准|作为补充说明/}).length,2);assert.equal(screen.queryByRole('button',{name:/确认此块|确认资料/}),null);});

function referenceScopeBridge(){
  const data=bridge();data.reference_scope_proposal={proposal_hash:'a'.repeat(64),algorithm:'author_terms/v1',selected_ids:['b'.repeat(64)],entries:[
    {id:'b'.repeat(64),file_id:'file-handbook',document_id:'doc-handbook',document_name:'设备手册',title:'1.1 安装要求',pages:[1,2],text:'安装前核对全部连接，保留原始说明。'},
    {id:'c'.repeat(64),file_id:'file-handbook',document_id:'doc-handbook',document_name:'设备手册',title:'1.2 维护周期',pages:[3],text:'每月维护；表头、全部行和注释一起保留。'}]};
  data.suggestions.reference_scope={proposal_hash:data.reference_scope_proposal.proposal_hash,selected_ids:[...data.reference_scope_proposal.selected_ids]};return data;
}
function semanticReferenceBridge(ready=true){
  const data=referenceScopeBridge(),p=data.reference_scope_proposal!;
  p.algorithm='author_semantic_scope/v1';p.status=ready?'suggested':'not_suggested';
  p.aspect_files={'aspect-a':['file-handbook'],'aspect-b':['file-handbook']};
  if(ready){p.aspects=[
    {aspect_id:'aspect-a',file_ids:['file-handbook'],suggested:[{id:'b'.repeat(64),reason:'说明安装条件',dependency:'definition'}],possible:[{id:'c'.repeat(64),reason:'请核对是否需要同时考虑',dependency:'exception'}]},
    {aspect_id:'aspect-b',file_ids:['file-handbook'],suggested:[{id:'b'.repeat(64),reason:'需要核对原说明',dependency:'none'}],possible:[]}];
    data.suggestions.reference_scope!.by_aspect={'aspect-a':['b'.repeat(64)],'aspect-b':['b'.repeat(64)]};
  }else{p.selected_ids=[];delete data.suggestions.reference_scope;}
  return data;
}
function unreviewedReferenceBridge(){
  const data=semanticReferenceBridge(),p=data.reference_scope_proposal!;
  p.entries.push(
    {id:'d'.repeat(64),file_id:'file-handbook',document_id:'doc-handbook',document_name:'设备手册',title:'1.3 特殊场地条件',pages:[4],text:'潮湿场地安装时，同时核对外壳防护条件。'},
    {id:'e'.repeat(64),file_id:'file-handbook',document_id:'doc-handbook',document_name:'设备手册',title:'1.4 补充说明',pages:[5],text:'补充说明保留完整原文。'},
    {id:'f'.repeat(64),file_id:'file-other',document_id:'doc-other',document_name:'其他资料',title:'不属于本方面的资料',pages:[1],text:'其他资料原文。'});
  Object.assign(p,{unreviewed_ids:['d'.repeat(64),'f'.repeat(64)]});
  Object.assign(p.aspects![0],{unreviewed_ids:['e'.repeat(64)]});
  return data;
}
test('manual reference directories show each aspect’s priority first and open search hits without changing selections',async()=>{
  const data=semanticReferenceBridge(false),p=data.reference_scope_proposal!;
  p.entries.push(
    {...p.entries[0],id:'storage',title:'储存要求',pages:[7],text:'低温避光存放。'},
    {...p.entries[0],id:'outside',file_id:'outside-file',title:'运输说明',text:'范围之外的运输说明。'});
  p.manual_priority_ids={'aspect-a':['storage','b'.repeat(64)],'aspect-b':['c'.repeat(64)]};
  await mount('generate',data);
  const a=within(screen.getByRole('region',{name:'方面甲的参考范围'}));
  const b=within(screen.getByRole('region',{name:'方面乙的参考范围'}));
  const shown=(boxes:HTMLElement[])=>boxes.filter(box=>box.closest('details')?.open!==false).map(box=>box.getAttribute('aria-label'));
  assert.deepEqual(shown(a.getAllByRole('checkbox')),['储存要求（第7页）','1.1 安装要求（第1、2页）']);
  assert.deepEqual(shown(b.getAllByRole('checkbox')),['1.2 维护周期（第3页）']);
  const other=b.getByText('其他目录内容（2 处）').closest('details')!;
  assert.equal(other.open,false);
  fireEvent.click(a.getByRole('checkbox',{name:'储存要求（第7页）'}));await settle();
  const search=screen.getByRole('searchbox',{name:'查找资料内容'});
  fireEvent.change(search,{target:{value:'避光'}});await settle();
  const found=b.getByRole('checkbox',{name:'储存要求（第7页）'}) as HTMLInputElement;
  assert.equal(found.closest('details')!.open,true);
  assert.equal(found.checked,false);
  fireEvent.click(found);await settle();
  fireEvent.change(search,{target:{value:'范围之外'}});await settle();
  assert.ok(screen.getByText(/查找不会取消已选内容/));
  fireEvent.change(search,{target:{value:''}});await settle();
  assert.equal((b.getByRole('checkbox',{name:'储存要求（第7页）'}) as HTMLInputElement).checked,true);
  fireEvent.click(a.getByRole('checkbox',{name:'储存要求（第7页）'}));await settle();
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope,{
    proposal_hash:p.proposal_hash,selected_ids:['storage'],by_aspect:{'aspect-a':[],'aspect-b':['storage']},
  });
});
test('outdated reference directories hide actual page numbers and keep full originals whose title begins with a page number',async()=>{
  const data=semanticReferenceBridge(false),p=data.reference_scope_proposal!;
  p.status='outdated';
  p.aspect_files!['aspect-a'].push('page-file');
  p.entries.push(
    {...p.entries[0],id:'page-number',file_id:'page-file',document_name:'空白附件',title:'２４５',pages:[5],text:' — ２４５ — '},
    {...p.entries[0],id:'numeric-title',title:'１８',pages:[6],text:'１８\n这份说明应整段查看。'},
    {...p.entries[0],id:'numeric-table',title:'７',pages:[9],text:'７',is_page_number:false});
  p.manual_priority_ids={'aspect-a':['page-number','numeric-title','numeric-table'],'aspect-b':[]};
  await mount('generate',data);
  const a=within(screen.getByRole('region',{name:'方面甲的参考范围'}));
  assert.ok(a.getByText('《空白附件》没有可勾选的原文。'));
  assert.equal(a.queryByText('２４５'),null);
  assert.ok(a.getByRole('checkbox',{name:'第 6 页原文'}));
  assert.ok(a.getByRole('checkbox',{name:'第 9 页原文'}));
  assert.ok(a.getByText(/这份说明应整段查看/));
  const search=screen.getByRole('searchbox',{name:'查找资料内容'});
  fireEvent.change(search,{target:{value:'２４５'}});await settle();
  assert.ok(screen.getByText(/查找不会取消已选内容/));
});
test('legacy selected page numbers remain cancellable once without changing other saved reference IDs',async()=>{
  const data=referenceScopeBridge(),p=data.reference_scope_proposal!;
  p.entries.push({...p.entries[0],id:'old-page',title:'第 24 页',pages:[24],text:'２４'});
  data.confirmation=clone(data.suggestions);
  data.confirmation.reference_scope!.selected_ids.push('old-page');
  data.confirmation_current=true;
  await mount('generate',data);
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope!.selected_ids,['b'.repeat(64),'old-page']);
  const page=screen.getByRole('checkbox',{name:'页码条目（第24页）'}) as HTMLInputElement;
  assert.equal(page.checked,true);
  fireEvent.click(page);await settle();
  await click('添加其他内容');
  assert.equal(screen.queryByRole('checkbox',{name:'页码条目（第24页）'}),null);
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope!.selected_ids,['b'.repeat(64)]);
});
test('grouped display keeps a legacy shared choice global even when manual entries are edited',async()=>{
  const data=semanticReferenceBridge(false),p=data.reference_scope_proposal!;
  p.entries.push(
    {...p.entries[0],id:'old-page',title:'24',pages:[24],text:'24'},
    {...p.entries[0],id:'old-page-extra',file_id:'legacy-file',title:'26',pages:[26],text:'26'});
  data.confirmation={...clone(data.suggestions),reference_scope:{proposal_hash:p.proposal_hash,selected_ids:['b'.repeat(64),'old-page','old-page-extra']}};
  data.confirmation_current=true;
  await mount('generate',data);
  assert.ok(screen.getByText(/参考范围由各方面共用/));
  const a=within(screen.getByRole('region',{name:'方面甲的参考范围'}));
  const b=within(screen.getByRole('region',{name:'方面乙的参考范围'}));
  fireEvent.click(a.getByRole('checkbox',{name:'1.2 维护周期（第3页）'}));await settle();
  assert.equal((b.getByRole('checkbox',{name:'1.2 维护周期（第3页）'}) as HTMLInputElement).checked,true);
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope,{proposal_hash:p.proposal_hash,selected_ids:['b'.repeat(64),'c'.repeat(64),'old-page','old-page-extra']});
  fireEvent.click(b.getByRole('checkbox',{name:'页码条目（第24页）'}));await settle();
  assert.equal(a.queryByRole('checkbox',{name:'页码条目（第24页）'}),null);
  const extra=within(screen.getByRole('region',{name:'此前选中的其他资料'}));
  fireEvent.click(extra.getByRole('checkbox',{name:'页码条目（第26页）'}));await settle();
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope,{proposal_hash:p.proposal_hash,selected_ids:['b'.repeat(64),'c'.repeat(64)]});
});
test('small manual reference directories without priority data show all eligible originals directly',async()=>{
  const data=semanticReferenceBridge(false);
  await mount('generate',data);
  const a=within(screen.getByRole('region',{name:'方面甲的参考范围'}));
  assert.ok(!screen.queryByText(/与.*有相同用词/),'没有优先数据时不显示排序说明');
  assert.ok(!a.queryByText(/其他目录内容/));
  assert.ok(!a.getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}).closest('details'));
  assert.ok(!a.getByRole('checkbox',{name:'1.2 维护周期（第3页）'}).closest('details'));
  cleanup();
  data.reference_scope_proposal!.manual_priority_ids={};
  await mount('generate',data);
  const b=within(screen.getByRole('region',{name:'方面乙的参考范围'}));
  assert.equal(b.getByText('其他目录内容（2 处）').closest('details')!.open,false);
});
test('large suggested unreviewed directories start folded and reopen to show only matching original text',async()=>{
  const data=unreviewedReferenceBridge(),p=data.reference_scope_proposal!;
  for(let n=0;n<368;n++){
    const id=`pending-${n}`;
    p.entries.push({...p.entries[0],id,title:`较长附件条款 ${n}`,text:n===367?'查找词只出现在这里。':'没有命中。'});
    p.aspects![0].unreviewed_ids!.push(id);
  }
  await mount('generate',data);
  const a=within(screen.getByRole('region',{name:'方面甲的参考范围'}));
  assert.equal(a.getByText('未审阅（370 处）').closest('details')!.open,false);
  fireEvent.change(screen.getByRole('searchbox',{name:'查找资料内容'}),{target:{value:'查找词'}});await settle();
  assert.equal(a.getByText('未审阅（1 处）').closest('details')!.open,true);
  assert.ok(a.getByRole('checkbox',{name:/较长附件条款 367/}));
  assert.equal(a.queryByRole('checkbox',{name:/较长附件条款 366/}),null);
});
test('unsuggested references expose every eligible original by aspect and document, search without losing choices and generate from manual choices',async()=>{
  const data=semanticReferenceBridge(false),p=data.reference_scope_proposal!;
  p.aspect_files!['aspect-a'].push('file-site');
  p.entries.push({id:'d'.repeat(64),file_id:'file-site',document_id:'doc-site',document_name:'场地说明',title:'2.1 特殊场地条件',pages:[4],text:'潮湿场地安装时，同时核对外壳防护条件。'});
  p.unreviewed_ids=['d'.repeat(64)];
  p.manual_priority_ids={'aspect-a':['b'.repeat(64),'d'.repeat(64)],'aspect-b':['c'.repeat(64)]};
  await mount('generate',data);
  assert.ok(screen.getByText('助手尚未给出建议。你可以按方面和资料逐项勾选，也可以请助手建议。'));
  assert.equal(calls.some(c=>c.name==='suggest'),false);
  assert.equal(screen.queryByRole('button',{name:'查看并采用新的范围建议'}),null);
  let a=screen.getByRole('region',{name:'方面甲的参考范围'}),b=screen.getByRole('region',{name:'方面乙的参考范围'});
  assert.ok(within(a).getAllByRole('heading',{name:'《设备手册》'}).some(heading=>!heading.closest('details')));
  assert.ok(within(a).getByRole('heading',{name:'《场地说明》'}));
  assert.equal(within(b).queryByRole('checkbox',{name:'2.1 特殊场地条件（第4页）'}),null);
  assert.equal(screen.getAllByRole('checkbox').some(input=>(input as HTMLInputElement).checked),false);
  const search=screen.getByRole('searchbox',{name:'查找资料内容'});
  fireEvent.change(search,{target:{value:'潮湿'}});await settle();
  fireEvent.click(within(a).getByRole('checkbox',{name:'2.1 特殊场地条件（第4页）'}));await settle();
  fireEvent.change(search,{target:{value:''}});await settle();
  assert.equal((within(a).getByRole('checkbox',{name:'2.1 特殊场地条件（第4页）'}) as HTMLInputElement).checked,true);
  fireEvent.click(within(a).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}));
  fireEvent.click(within(b).getByRole('checkbox',{name:'1.2 维护周期（第3页）'}));await settle();
  await click('保存，稍后继续');
  const expected={proposal_hash:p.proposal_hash,selected_ids:['b'.repeat(64),'c'.repeat(64),'d'.repeat(64)],by_aspect:{'aspect-a':['b'.repeat(64),'d'.repeat(64)],'aspect-b':['c'.repeat(64)]}};
  assert.deepEqual(stored.confirmation!.reference_scope,expected);
  cleanup();await mount('generate',stored);a=screen.getByRole('region',{name:'方面甲的参考范围'});b=screen.getByRole('region',{name:'方面乙的参考范围'});
  assert.equal((within(a).getByRole('checkbox',{name:'2.1 特殊场地条件（第4页）'}) as HTMLInputElement).checked,true);
  const unselected=within(b).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement;
  assert.equal(unselected.checked,false);assert.equal(unselected.closest('details')!.open,false);
  await fill();await click('确认并生成第 1 版');
  assert.deepEqual(calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation.reference_scope,expected);
  assert.equal(calls.filter(c=>c.name==='generate').length,1);
  assert.equal(calls.some(c=>c.name==='suggest'),false);
});
test('unsuggested reference validation asks for manual choices and outdated catalog never reuses old choices',async()=>{
  const {bridgeMissing}=require('./bridge-model') as typeof import('./bridge-model');
  const data=semanticReferenceBridge(false);
  assert.deepEqual(bridgeMissing(data,data.suggestions).filter(issue=>issue.section==='refscope'),[{section:'refscope',message:'请勾选需要参考的原文内容，也可以请助手建议。'}]);
  data.reference_scope_proposal!.status='outdated';data.confirmation=clone(data.suggestions);data.confirmation_current=false;
  data.reference_scope_proposal!.manual_priority_ids={'aspect-a':['c'.repeat(64)]};
  data.confirmation.reference_scope={proposal_hash:'9'.repeat(64),selected_ids:['b'.repeat(64)],by_aspect:{'aspect-a':['b'.repeat(64)],'aspect-b':['b'.repeat(64)]}};
  await mount('generate',data);
  const a=screen.getByRole('region',{name:'方面甲的参考范围'});
  assert.equal(screen.getAllByRole('checkbox').some(input=>(input as HTMLInputElement).checked),false);
  assert.equal(calls.some(c=>c.name==='save'),false);
  fireEvent.click(within(a).getByRole('checkbox',{name:'1.2 维护周期（第3页）'}));await settle();await click('保存，稍后继续');
  assert.equal(stored.confirmation!.reference_scope!.proposal_hash,data.reference_scope_proposal!.proposal_hash);
  assert.deepEqual(stored.confirmation!.reference_scope!.by_aspect,{'aspect-a':['c'.repeat(64)],'aspect-b':[]});
});
test('searching suggested references includes candidates outside the visible suggestions without adopting them',async()=>{
  const data=semanticReferenceBridge();
  data.reference_scope_proposal!.entries.push({id:'d'.repeat(64),file_id:'file-handbook',document_id:'doc-handbook',document_name:'设备手册',title:'1.3 运输包装',pages:[4],text:'包装回收原文。'});
  delete data.suggestions.reference_scope;await mount('generate',data);
  const a=screen.getByRole('region',{name:'方面甲的参考范围'});
  assert.equal(within(a).queryByRole('checkbox',{name:'1.3 运输包装（第4页）'}),null);
  fireEvent.change(screen.getByRole('searchbox',{name:'查找资料内容'}),{target:{value:'包装'}});await settle();
  assert.equal((within(a).getByRole('checkbox',{name:'1.3 运输包装（第4页）'}) as HTMLInputElement).checked,false);
  assert.equal(calls.some(c=>c.name==='save'),false);
});
test('unreviewed references are visible before adoption, stay distinct from reviewed content and respect each aspect files',async()=>{
  await mount('generate',unreviewedReferenceBridge());
  assert.ok(screen.getByText('请按检查方面查看未审阅的内容，展开原文后决定是否勾选。'));
  const a=screen.getByRole('region',{name:'方面甲的参考范围'}),b=screen.getByRole('region',{name:'方面乙的参考范围'});
  const pending=within(a).getByText('未审阅（2 处）').closest('details')!;
  assert.equal(pending.open,true);assert.ok(within(pending).getByText(/助手尚未审阅这些内容/));
  assert.equal(within(a).queryByRole('checkbox',{name:'不属于本方面的资料（第1页）'}),null);
  assert.ok(within(b).getByText('未审阅（1 处）'));
  assert.equal(screen.getAllByRole('checkbox').some(input=>(input as HTMLInputElement).checked),false);
  assert.ok(within(pending).getByText('潮湿场地安装时，同时核对外壳防护条件。'));
  await click('添加其他内容');
  const reviewed=within(b).getByRole('checkbox',{name:'1.2 维护周期（第3页）'});
  assert.equal(reviewed.closest('details')?.querySelector('summary')?.textContent?.startsWith('未审阅'),undefined);
  assert.equal(screen.queryByRole('checkbox',{name:'不属于本方面的资料（第1页）'}),null);
});
test('manual unreviewed reference selection starts empty, persists exact choices and stays labelled after refresh',async()=>{
  await mount('generate',unreviewedReferenceBridge());
  let a=screen.getByRole('region',{name:'方面甲的参考范围'});
  fireEvent.click(within(a).getByRole('checkbox',{name:'1.3 特殊场地条件（第4页）'}));await settle();
  assert.equal((within(a).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,false);
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope!.selected_ids,['d'.repeat(64)]);
  assert.deepEqual(stored.confirmation!.reference_scope!.by_aspect,{'aspect-a':['d'.repeat(64)],'aspect-b':[]});
  cleanup();await mount('generate',stored);a=screen.getByRole('region',{name:'方面甲的参考范围'});
  const pending=within(a).getByText('未审阅（2 处）').closest('details')!;
  assert.equal((within(pending).getByRole('checkbox',{name:'1.3 特殊场地条件（第4页）'}) as HTMLInputElement).checked,true);
  fireEvent.click(within(pending).getByRole('checkbox',{name:'1.3 特殊场地条件（第4页）'}));await settle();
  await click('保存，稍后继续');assert.deepEqual(stored.confirmation!.reference_scope!.selected_ids,[]);
});
test('adopting reference suggestions never selects unreviewed candidates',async()=>{
  const data=unreviewedReferenceBridge(),p=data.reference_scope_proposal!;
  p.selected_ids.push('d'.repeat(64));p.aspects![0].suggested.push({id:'d'.repeat(64),reason:'旧建议残留',dependency:'none'});
  await mount('generate',data);await click('查看并采用新的范围建议');
  const a=screen.getByRole('region',{name:'方面甲的参考范围'});
  assert.equal((within(a).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,true);
  assert.equal((within(a).getByRole('checkbox',{name:'1.3 特殊场地条件（第4页）'}) as HTMLInputElement).checked,false);
  await click('保存，稍后继续');assert.deepEqual(stored.confirmation!.reference_scope!.selected_ids,['b'.repeat(64)]);
});
test('stale unreviewed reference proposals stay visible and manual selection replaces only the explicitly chosen range',async()=>{
  const data=unreviewedReferenceBridge();data.confirmation=clone(data.suggestions);data.confirmation_current=false;
  data.confirmation!.reference_scope!.proposal_hash='9'.repeat(64);
  await mount('generate',data);
  const a=screen.getByRole('region',{name:'方面甲的参考范围'});
  assert.ok(within(a).getByText('未审阅（2 处）'));assert.ok(screen.getByRole('button',{name:'查看并采用新的范围建议'}));
  assert.equal((within(a).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,false);
  assert.ok(screen.getByText('大约参考 0 处内容（表格和图示保留完整）。'));
  assert.equal(stored.confirmation!.reference_scope!.proposal_hash,'9'.repeat(64));assert.equal(calls.some(c=>c.name==='save'),false);
  fireEvent.click(within(a).getByRole('checkbox',{name:'1.3 特殊场地条件（第4页）'}));await settle();await click('保存，稍后继续');
  assert.equal(stored.confirmation!.reference_scope!.proposal_hash,data.reference_scope_proposal!.proposal_hash);
  assert.deepEqual(stored.confirmation!.reference_scope!.selected_ids,['d'.repeat(64)]);
  assert.deepEqual(stored.confirmation!.reference_scope!.by_aspect,{'aspect-a':['d'.repeat(64)],'aspect-b':[]});
});
test('new reference suggestions and refresh preserve no adoption until the author explicitly chooses',async()=>{
  await mount('generate',semanticReferenceBridge(false));await click('建议参考范围');await settle(850);
  assert.ok(screen.getByRole('button',{name:'查看并采用新的范围建议'}));
  assert.equal(screen.getAllByRole('checkbox').some(input=>(input as HTMLInputElement).checked),false);
  assert.equal(calls.some(c=>c.name==='save'),false);assert.equal(stored.confirmation?.reference_scope,undefined);
  cleanup();await mount('generate',stored);
  assert.ok(screen.getByRole('button',{name:'查看并采用新的范围建议'}));
  assert.equal(screen.getAllByRole('checkbox').some(input=>(input as HTMLInputElement).checked),false);
  await click('查看并采用新的范围建议');await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope!.by_aspect,{'aspect-a':['b'.repeat(64)],'aspect-b':['b'.repeat(64)]});
  cleanup();await mount('generate',stored);
  assert.equal(screen.queryByRole('button',{name:'查看并采用新的范围建议'}),null);
  const a=screen.getByRole('region',{name:'方面甲的参考范围'});
  assert.equal((within(a).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,true);
  assert.equal(calls.filter(c=>c.name==='suggest').length,1);
});
test('semantic suggestions group by aspect, leave possible items collapsed and unchecked, and preserve independent choices',async()=>{
  controlled(semanticReferenceBridge());
  const a=screen.getByRole('region',{name:'方面甲的参考范围'}),b=screen.getByRole('region',{name:'方面乙的参考范围'});
  const possible=within(a).getByText('可能相关（1 处）').closest('details')!;assert.equal(possible.open,false);
  fireEvent.click(within(a).getByText('可能相关（1 处）'));await settle();
  const uncertain=within(a).getByRole('checkbox',{name:'1.2 维护周期（第3页）'}) as HTMLInputElement;
  assert.equal(uncertain.checked,false);assert.ok(within(a).getByText(/需要一起看的适用条件或例外/));
  fireEvent.click(within(a).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}));await settle();
  assert.equal((within(b).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,true);
  assert.ok(screen.getByText('每个方面使用的资料请至少选择一处内容。'));
  fireEvent.click(uncertain);await settle();assert.equal(uncertain.checked,true);
  assert.ok(screen.getByText('大约参考 2 处内容（表格和图示保留完整）。'));
});
test('creation suggestion requires one explicit action and saved result survives refresh without another call',async()=>{
  await mount('generate',semanticReferenceBridge(false));assert.equal(calls.some(c=>c.name==='suggest'),false);
  let release!:()=>void;suggestionWait=new Promise(r=>{release=r;});
  const button=screen.getByRole('button',{name:'建议参考范围'});fireEvent.click(button);fireEvent.click(button);await settle();
  assert.equal(calls.filter(c=>c.name==='suggest').length,1);assert.equal((screen.getByRole('button',{name:'正在建议参考范围…'}) as HTMLButtonElement).disabled,true);
  await act(async()=>{release();});await settle();
  await click('查看并采用新的范围建议');
  const a=screen.getByRole('region',{name:'方面甲的参考范围'});
  fireEvent.click(within(a).getByText('可能相关（1 处）'));await settle();
  fireEvent.click(within(a).getByRole('checkbox',{name:'1.2 维护周期（第3页）'}));await settle();
  await click('保存，稍后继续');assert.deepEqual(stored.confirmation!.reference_scope!.by_aspect?.['aspect-a'],['b'.repeat(64),'c'.repeat(64)]);
  cleanup();await mount('generate',stored);assert.equal(calls.filter(c=>c.name==='suggest').length,1);
  const restored=screen.getByRole('region',{name:'方面甲的参考范围'});fireEvent.click(within(restored).getByText('可能相关（1 处）'));await settle();
  assert.equal((within(restored).getByRole('checkbox',{name:'1.2 维护周期（第3页）'}) as HTMLInputElement).checked,true);
});
test('failed creation suggestion retains other choices and retries only on explicit action',async()=>{
  await mount('generate',semanticReferenceBridge(false));await fill();suggestionFailure=Error('synthetic suggestion failure');
  await click('建议参考范围');assert.equal(calls.filter(c=>c.name==='suggest').length,1);
  assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));
  assert.ok(screen.getByText('助手这次没能给出建议，请按需勾选'));
  assert.ok(screen.getByRole('button',{name:'确认并生成第 1 版'}));
  for(const label of ['方面甲','方面乙'])fireEvent.click(within(screen.getByRole('region',{name:`${label}的参考范围`})).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}));
  await settle();await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope!.by_aspect,{'aspect-a':['b'.repeat(64)],'aspect-b':['b'.repeat(64)]});
  suggestionFailure=null;await click('建议参考范围');assert.equal(calls.filter(c=>c.name==='suggest').length,2);
  assert.ok(screen.getByRole('region',{name:'方面甲的参考范围'}));
});
test('reference scope copies checked originals only to explicitly chosen aspects using the same files',async()=>{
  const data=semanticReferenceBridge(false),proposal=data.reference_scope_proposal!;
  const [installation,maintenance,site,targetOnly,sourcePage,targetPage]=['b','c','d','e','6','7'].map(char=>char.repeat(64));
  data.aspects.push({id:'aspect-c',label:'方面丙'},{id:'aspect-d',label:'方面丁'},{id:'aspect-e',label:'方面戊'});
  proposal.aspect_files={
    'aspect-a':['file-handbook','file-site'],
    'aspect-b':['file-handbook','file-target'],
    'aspect-c':['file-target'],
    'aspect-d':['file-handbook'],
    'aspect-e':['file-handbook'],
  };
  proposal.entries.push(
    {id:site,file_id:'file-site',document_id:'doc-site',document_name:'场地说明',title:'2.1 场地条件',pages:[4],text:'场地核对原文。'},
    {id:targetOnly,file_id:'file-target',document_id:'doc-target',document_name:'补充手册',title:'3.1 补充条件',pages:[5],text:'补充条件原文。'},
    {...proposal.entries[0],id:sourcePage,title:'6',pages:[6],text:'6',is_page_number:true},
    {...proposal.entries[0],id:targetPage,title:'7',pages:[7],text:'7',is_page_number:true},
  );
  proposal.manual_priority_ids={
    'aspect-a':[installation,site], 'aspect-b':[installation,maintenance,targetOnly],
    'aspect-c':[targetOnly], 'aspect-d':[installation], 'aspect-e':[installation],
  };
  data.confirmation={...clone(completeBridge().confirmation!),reference_scope:{
    proposal_hash:proposal.proposal_hash,selected_ids:[sourcePage,targetPage],
    by_aspect:{'aspect-a':[sourcePage],'aspect-b':[targetPage],'aspect-c':[],'aspect-d':[],'aspect-e':[]},
  }};
  data.confirmation_current=true;
  const installationLabel='1.1 安装要求（第1、2页）';
  const maintenanceLabel='1.2 维护周期（第3页）';
  const aspect=(label:string)=>within(screen.getByRole('region',{name:`${label}的参考范围`}));
  const clause=(label:string,title:string)=>aspect(label).getByRole('checkbox',{name:title}) as HTMLInputElement;
  await mount('generate',data);
  fireEvent.click(clause('方面甲',installationLabel));
  fireEvent.click(clause('方面甲','2.1 场地条件（第4页）'));
  fireEvent.click(clause('方面乙','3.1 补充条件（第5页）'));
  await settle();

  const card=within(screen.getByRole('region',{name:'参考资料范围'}));
  fireEvent.click(card.getByText('让几个方面使用相同依据'));
  fireEvent.change(card.getByLabelText('复制哪一个方面的依据？'),{target:{value:'aspect-a'}});
  const targets=within(card.getByRole('group',{name:'逐个勾选目标'}));
  const target=(label:string)=>targets.getByRole('checkbox',{name:label}) as HTMLInputElement;
  assert.equal(target('方面乙').checked,false);
  assert.equal(target('方面丙').checked,false);
  fireEvent.click(target('方面乙'));
  fireEvent.click(target('方面丙'));
  fireEvent.click(target('方面戊'));
  assert.equal(clause('方面乙',installationLabel).checked,false);
  assert.equal(clause('方面戊',installationLabel).checked,false);
  await click('应用到所选方面');

  assert.ok(card.getByText(/方面乙.*跳过.*《场地说明》/));
  assert.ok(card.getByText(/方面丙.*跳过.*《设备手册》.*《场地说明》/));
  assert.equal(clause('方面乙',installationLabel).checked,true);
  assert.equal(clause('方面乙',maintenanceLabel).checked,false);
  assert.equal(clause('方面乙','3.1 补充条件（第5页）').checked,true);
  assert.equal(clause('方面丙','3.1 补充条件（第5页）').checked,false);
  assert.equal(clause('方面丁',installationLabel).checked,false);
  assert.equal(clause('方面戊',installationLabel).checked,true);
  assert.equal(aspect('方面乙').queryByRole('checkbox',{name:'2.1 场地条件（第4页）'}),null);
  assert.equal(clause('方面甲','页码条目（第6页）').checked,true);
  assert.equal(clause('方面乙','页码条目（第7页）').checked,true);
  for(const label of ['方面乙','方面戊'])assert.equal(aspect(label).queryByRole('checkbox',{name:'页码条目（第6页）'}),null);
  await click('应用到所选方面');
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope,{
    proposal_hash:proposal.proposal_hash,
    selected_ids:[installation,site,targetOnly,sourcePage,targetPage],
    by_aspect:{'aspect-a':[installation,site,sourcePage],'aspect-b':[installation,targetOnly,targetPage],'aspect-c':[],'aspect-d':[],'aspect-e':[installation]},
  });
  cleanup();
  await mount('generate',stored);
  assert.equal(clause('方面乙',installationLabel).checked,true);
  assert.equal(clause('方面丁',installationLabel).checked,false);
  assert.equal(clause('方面戊',installationLabel).checked,true);
  assert.equal(calls.some(c=>c.name==='suggest'),false);
});
test('reference range copy does not reinterpret an older global choice as aspect selections',async()=>{
  const data=semanticReferenceBridge();
  delete data.suggestions.reference_scope!.by_aspect;
  data.confirmation=clone(data.suggestions);
  data.confirmation_current=true;
  await mount('generate',data);
  const card=within(screen.getByRole('region',{name:'参考资料范围'}));
  assert.equal(card.queryByText('让几个方面使用相同依据'),null);
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.reference_scope,data.confirmation.reference_scope);
});
test('reference scope defaults to suggested choices and exposes complete original text without technical inputs',async()=>{
  controlled(referenceScopeBridge());const card=screen.getByRole('region',{name:'参考资料范围'});
  assert.equal((within(card).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,true);
  assert.ok(within(card).getByText('大约参考 1 处内容（表格和图示保留完整）。'));
  const original=within(card).getByText('安装前核对全部连接，保留原始说明。');assert.equal(original.closest('details')!.open,false);
  fireEvent.click(within(card).getByText('展开原文'));await settle();assert.equal(original.closest('details')!.open,true);
  assert.equal(within(card).queryByText(/token|chunk_id|projection|段号/i),null);
});
test('reference scope supports adding and removing original groups and searching without losing choices',async()=>{
  controlled(referenceScopeBridge());const card=screen.getByRole('region',{name:'参考资料范围'});
  await click('添加其他内容');fireEvent.click(within(card).getByRole('checkbox',{name:'1.2 维护周期（第3页）'}));await settle();
  fireEvent.click(within(card).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}));await settle();
  fireEvent.change(within(card).getByRole('searchbox',{name:'查找资料内容'}),{target:{value:'没有这个词'}});await settle();
  assert.ok(within(card).getByText(/查找不会取消已选内容/));
  fireEvent.change(within(card).getByRole('searchbox',{name:'查找资料内容'}),{target:{value:''}});await settle();
  assert.equal((within(card).getByRole('checkbox',{name:'1.2 维护周期（第3页）'}) as HTMLInputElement).checked,true);
  assert.equal((within(card).getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,false);
});
test('reference scope saves explicitly adopted choices, restores on refresh and sends the changed selection to generation',async()=>{
  await mount('generate',referenceScopeBridge());await click('查看并采用新的范围建议');await click('添加其他内容');
  fireEvent.click(screen.getByRole('checkbox',{name:'1.2 维护周期（第3页）'}));await settle();
  await click('保存，稍后继续');assert.deepEqual(stored.confirmation!.reference_scope!.selected_ids,['b'.repeat(64),'c'.repeat(64)]);
  cleanup();await mount('generate',stored);
  assert.equal((screen.getByRole('checkbox',{name:'1.2 维护周期（第3页）'}) as HTMLInputElement).checked,true);
  await fill();await click('确认并生成第 1 版');
  assert.deepEqual(calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation.reference_scope.selected_ids,['b'.repeat(64),'c'.repeat(64)]);
  assert.equal(calls.filter(c=>c.name==='generate').length,1);
});
test('updated reference proposal requires reviewing new originals and never remaps saved choices by title',async()=>{
  const data=referenceScopeBridge();data.confirmation=clone(data.suggestions);data.confirmation_current=false;
  data.reference_scope_proposal!.proposal_hash='d'.repeat(64);
  await mount('generate',data);assert.ok(screen.getByText(/资料或判断方法已更新，请重新查看原文并确认范围/));
  assert.equal((screen.getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,false);
  assert.equal(stored.confirmation!.reference_scope!.proposal_hash,'a'.repeat(64));
  await click('查看并采用新的范围建议');assert.equal((screen.getByRole('checkbox',{name:'1.1 安装要求（第1、2页）'}) as HTMLInputElement).checked,true);
});
test('saved version displays its own frozen titles and pages even after the draft has a new proposal',async()=>{
  const data=savedBridge();data.generations[0].summary.reference_clauses=[{document_name:'设备手册',title:'旧版确认的维护范围',pages:[2,3]}];
  data.reference_scope_proposal=referenceScopeBridge().reference_scope_proposal;
  await mount('version',data);assert.ok(screen.getByText('本版参考资料范围（1 处）'));
  assert.ok(screen.getByText('《设备手册》 · 旧版确认的维护范围 · 第 2、3 页'));
  assert.equal(screen.queryByText('1.1 安装要求'),null);
});
test('save persists incomplete choices and read-back proposal without implicitly adopting it',async()=>{await mount('generate');await click('理解检查范围');await click('保存，稍后继续');assert.equal(stored.confirmation!.target.mode,null);cleanup();await mount('generate',stored);assert.ok(screen.getByRole('button',{name:'采用这个范围'}));assert.equal(calls.filter(c=>c.name==='target-suggest').length,1);await click('采用这个范围');await click('选择样例');await click('使用样例甲');await click('保存，稍后继续');cleanup();await mount('generate',stored);assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));});
test('generation saves choices then submits their revision, reads the saved version and does not run automatically',async()=>{
  await mount('generate');await fill();await click('确认并生成第 1 版');
  const writes=calls.filter(call=>['save','generate','legacy-prepare','legacy-generate'].includes(call.name));
  assert.deepEqual(writes.map(call=>call.name),['save','generate']);
  assert.deepEqual(writes[1].payload,{expected_revision:7,expected_bridge_revision:writes[0].payload.expected_bridge_revision+1});
  assert.ok(screen.getByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}));
  assert.equal(calls.some(call=>call.name==='runner'),false);await click('查看这一版内容');
  assert.ok(screen.getByText('这是已经保存的版本原文；当前草稿的修改不能覆盖它。'));
});
test('a dropped generation response recovers the saved version without submitting again',async()=>{
  await mount('generate');await fill();
  let release!:()=>void;generateWait=new Promise(resolve=>{release=resolve;});
  await click('确认并生成第 1 版');
  stored=savedBridge();generateFailure=new TypeError('synthetic network disconnect');
  await act(async()=>{release();});await settle();
  assert.ok(screen.queryByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}),'saved result must win over a lost response');
  assert.equal(screen.queryByRole('button',{name:'重试生成'}),null);
  assert.equal(calls.filter(call=>call.name==='generate').length,1);
});
test('refresh on the generation step opens the already saved version without submitting',async()=>{
  await mount('generate',savedBridge());
  assert.ok(screen.queryByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}),'refresh must restore the version saved by the server');
  assert.equal(calls.filter(call=>['save','legacy-prepare','legacy-generate','generate'].includes(call.name)).length,0);
});
test('rapid repeated clicks submit once; only failed backend state offers generation retry',async()=>{
  await mount('generate');await fill();let release!:()=>void;generateWait=new Promise(resolve=>{release=resolve;});
  const button=screen.getByRole('button',{name:'确认并生成第 1 版'});fireEvent.click(button);fireEvent.click(button);await settle();
  assert.equal(calls.filter(call=>call.name==='generate').length,1);
  assert.equal((screen.getByRole('button',{name:'正在生成第 1 版…'}) as HTMLButtonElement).disabled,true);
  generationStatus={status:'failed',error_code:'generation_failed'};
  await act(async()=>{release();});await settle();
  assert.equal(screen.getByRole('alert').querySelector('p')?.textContent,'操作未完成，草稿和选择已保留，请稍后重试。');
  assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));assert.ok(screen.getByRole('button',{name:'重试生成'}));
  generationStatus=undefined;await click('重试生成');
  assert.equal(calls.filter(call=>call.name==='save').length,1);
  assert.equal(calls.filter(call=>call.name==='generate').length,2);
  assert.ok(screen.getByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}));
});
test('D23 a member blocked by the trial capability can save and sees no generation retry',async()=>{
  await mount('generate');await fill();
  generationStatus={status:'failed',source_revision:7,error_code:'capability_admin_trial_only'};
  await click('确认并生成第 1 版');
  const message='这类病历检查能力目前只开放给管理员试用，你可以先保存草稿，请管理员生成版本。';
  assert.equal(screen.getByRole('alert').textContent,message);
  assert.equal(screen.queryByRole('button',{name:/重试生成|确认并生成/}),null);
  assert.equal(stored.confirmation!.target.mode,'author_scope');
  await click('保存，稍后继续');
  assert.ok(screen.getByRole('alert').textContent?.includes(message));
  assert.equal(calls.filter(call=>call.name==='generate').length,1);
  cleanup();await mount('generate',stored);
  assert.ok(screen.getByRole('alert').textContent?.includes(message));
  assert.equal(screen.queryByRole('button',{name:/重试生成|确认并生成/}),null);
});
test('refresh reads queued state, reconnects through a read failure and opens the finished version',async()=>{
  generationStatus={status:'queued'};await mount('generate',completeBridge());
  assert.equal((screen.getByRole('button',{name:'已提交，等待生成…'}) as HTMLButtonElement).disabled,true);
  assert.equal(screen.queryByRole('button',{name:/重试生成|继续提交/}),null);
  statusFailure=new TypeError('synthetic read disconnect');await settle(1650);
  assert.equal((screen.getByRole('button',{name:'暂时无法连接，正在核对生成状态…'}) as HTMLButtonElement).disabled,true);
  statusFailure=null;generationStatus=undefined;stored=savedBridge();await settle(1650);
  assert.ok(screen.getByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}));
  assert.equal(calls.some(call=>['save','generate'].includes(call.name)),false);
});
test('a submission with no known backend result can resend the same saved revisions without repeating save',async()=>{
  await mount('generate');await fill();generateFailure=new TypeError('synthetic request never reached backend');
  await click('确认并生成第 1 版');
  assert.equal(screen.queryByRole('button',{name:'重试生成'}),null);
  assert.equal(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'有问题'}).matches(':disabled'),true);
  generateFailure=null;await click('继续提交生成');
  const writes=calls.filter(call=>['save','generate'].includes(call.name));
  assert.deepEqual(writes.map(call=>call.name),['save','generate','generate']);
  assert.deepEqual(writes[1].payload,writes[2].payload);
  assert.ok(screen.getByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}));
});
test('continuing an unconfirmed submission reuses a version saved after the first status read',async()=>{
  await mount('generate');await fill();generateFailure=new TypeError('synthetic delayed submit acknowledgement');
  await click('确认并生成第 1 版');
  assert.ok(screen.getByRole('button',{name:'继续提交生成'}));
  stored=savedBridge();await click('继续提交生成');
  assert.ok(screen.getByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}));
  assert.deepEqual(calls.filter(call=>['save','generate'].includes(call.name)).map(call=>call.name),['save','generate']);
});
test('expired generation submission keeps author choices and requires rereading before another submission',async()=>{
  await mount('generate');await fill();generateFailure=new api.ApiRequestError(410,'expired','bridge_prepare_required');
  await click('确认并生成第 1 版');assert.ok(screen.getByText(/生成准备已过期/));
  assert.equal(calls.filter(call=>call.name==='generate').length,1);
  assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));
  assert.equal((screen.getByRole('button',{name:'确认并生成第 1 版'}) as HTMLButtonElement).disabled,true);
});
test('saved partial results restore by exact run/version and remain partial on an outer success response',async()=>{const d=draft();d.generation={source_revision:7,checks:[],issues:[],apply_result:generated,preview_run_id:run.run_id};await mount('result',savedBridge(),d);assert.ok(screen.getByText(/3 项未完成/));assert.ok(screen.getByRole('heading',{name:'发现 1 个问题，另有 1 项需人工确认'}));assert.equal(screen.queryByText(/结果需人工复核/),null);assert.ok(screen.getByRole('button',{name:'查看发布前核对'}));assert.equal(calls.some(c=>c.name==='runner'),false);});
test('saved trial result uses the host completion for two submitted manual checks', async()=>{
  const cases=JSON.parse(readFileSync('../backend/tests/fixtures/check_result_completion.json','utf8'));
  const sample=cases.find((row:{name:string})=>row.name==='manual');
  assert.equal(sample.report.completion.status,'not_completed');
  assert.equal(sample.completion.state,'complete');
  assert.equal(sample.completion.manual_count,2);
  run={...detail('success'),output_object:sample.report,result_completion:sample.completion};
  const d=draft();
  d.generation={source_revision:7,checks:[],issues:[],apply_result:generated,preview_run_id:run.run_id};
  await mount('result',savedBridge(),d);
  const result=within(screen.getByTestId('patient-record-report'));
  assert.ok(result.getByRole('heading',{level:2,name:'未发现问题，2 项需人工确认'}));
  assert.equal(result.getAllByText('部分检查项的出处需要核对，请查看对应项。').length,1);
  const matrix = within(result.getByRole('table',{name:'本次检查的对象'}));
  const findings = within(result.getByRole('region',{name:'需人工确认'}));
  assert.equal(matrix.getAllByRole('button',{name:/需人工$/}).length,2);
  assert.equal(findings.getAllByRole('button',{name:'需人工'}).length,2);
  assert.equal(result.queryByRole('region',{name:'未完成的检查'}),null);
  assert.equal(calls.some(call=>call.name==='read-run' && call.payload===run.run_id),true);
  assert.equal(calls.some(call=>call.name==='runner'),false);
});
test('result download retains denominator, individual unfinished causes, general policy and deduplicated preparation warnings',async()=>{run=detail('partial');const result=run.output_object!;result.items[0].policy_notice='notice';result.items[0].policy_applied=true;result.items[0].preparation_warnings=[{code:'narrative_proposals_discarded',notice:'不能据此认定原文没有相关记载。',discarded_count:1,discarded:[{segment_id:'segment-a',proposal_index:1}]}];const d=draft();d.generation={source_revision:7,checks:[],issues:[],apply_result:generated,preview_run_id:run.run_id};await mount('result',savedBridge(),d);await click('下载本次结果');assert.equal(downloads.length,1);const text=await downloads[0].blob.text();for(const expected of ['已完成 3 项；未完成 3 项','未见问题 1；有问题 1；需人工 1；未完成 3；不涉及 0','资料太多，超出一次能处理的量','病程整理未完成','有 1 项按通用标准判断（未设定本院标准）','有 1 条要点找不回原文','不代表原文没有相关记载'])assert.ok(text.includes(expected),expected);});
test('result download omits the general-policy line when the adopted citations used an author rule',async()=>{run=detail('partial');const result=run.output_object!;result.items[0].policy_notice='notice';result.items[0].policy_applied=true;result.items[0].basis_mode='mixed';const d=draft();d.generation={source_revision:7,checks:[],issues:[],apply_result:generated,preview_run_id:run.run_id};await mount('result',savedBridge(),d);await click('下载本次结果');const text=await downloads[0].blob.text();assert.ok(text.includes('已完成 3 项；未完成 3 项'));assert.equal(text.includes('按通用标准判断（未设定本院标准）'),false);});
test('D26 trial shows the cleaned aspect names and downloads the original labels',async()=>{
  const result=run.output_object!;
  const labels=['核对 U.S.。','核对分隔符是否为;。'];
  labels.forEach((check_label,i)=>Object.assign(result.items[i],{check_label,policy_notice:'通用标准',policy_applied:true}));
  const d=draft();
  d.generation={source_revision:7,checks:[],issues:[],apply_result:generated,preview_run_id:run.run_id};
  await mount('result',savedBridge(),d);
  assert.ok(screen.getByText(/^有 \d 项结论没有引用资料或规则原文，是按通常的判断方法得出的，请核对。$/));
  await click('下载本次结果');
  const text=await downloads[0].blob.text();
  assert.ok(text.includes('涉及方面：核对 U.S.。、核对分隔符是否为;。。'));
});
test('result download replaces handles in reason and suggestion while retaining source text',async()=>{
  run=detail('success');const result=run.output_object!,handle='rs_28f73e2fdcbe44a115c991a0ad96181f';
  result.items[0].object_id=handle;result.items[0].object_name='被引用记录';
  result.coverage_snapshot!.objects=[{object_id:handle,members:[{sources:[{source_date:'2026-05-21'}]}]}];
  result.items[1].reason=`同${handle}，请核对。`;result.items[1].recommendation='请参考rs_28f73e...及E0029。';
  const raw={reason:result.items[1].reason,analysis:'仅供留档的试跑分析'};
  result.items[1].raw_answer=raw;
  result.items[1].basis[0].quote=`原文保留${handle}。`;const before=clone(result);
  const d=draft();d.generation={source_revision:7,checks:[],issues:[],apply_result:generated,preview_run_id:run.run_id};
  await mount('result',savedBridge(),d);
  const findings=within(screen.getByRole('region',{name:'存在问题'}));
  assert.ok(findings.getByText(/同被引用记录（05-21），请核对。/));
  assert.ok(findings.getByText(/请参考被引用记录（05-21）及其他材料。/));
  await click('下载本次结果');assert.equal(downloads.length,1);const text=await downloads[0].blob.text();
  assert.ok(text.includes('\n同被引用记录（05-21），请核对。\n请参考被引用记录（05-21）及其他材料。\n'));
  assert.ok(text.includes(`原文保留${handle}。`));assert.deepEqual(result,before);
  assert.doesNotMatch(text,/仅供留档的试跑分析/);
});
test('result download names cited evidence numbers and label codes the same way as the detail page',async()=>{
  run=detail('success');const result=run.output_object!;
  result.items[1].reason='见E0005，故选manual_required。';result.items[1].recommendation='请核对E0005。';
  result.items[1].basis=[...result.items[1].basis,{source_ref:'bg',excerpt:'背景原文',quote:'背景原文',wire_ref:'E0005',role:'background'}];const before=clone(result);
  const d=draft();d.generation={source_revision:7,checks:[],issues:[],apply_result:generated,preview_run_id:run.run_id};
  await mount('result',savedBridge(),d);await click('下载本次结果');const text=await downloads[0].blob.text();
  assert.ok(text.includes('\n见依据原文第1条，故选待核。\n请核对依据原文第1条。\n'));
  assert.ok(text.includes('原文出处（依据原文第1条）：'));assert.ok(text.includes('背景原文'));
  assert.equal(/E0005|manual_required/.test(text),false);assert.deepEqual(result,before);
});
test('trial is an explicit action bound to saved skill/version and selected encounter; no new version is generated',async()=>{await mount('trial',savedBridge());await click('开始试跑');assert.ok(screen.getByText('请先选择一份病历，再开始试跑。'));await click('选择病历');await click('使用样例甲');await click('开始试跑');assert.deepEqual(calls.find(c=>c.name==='runner')?.payload,{skillId:generated.skill_id,skillVersionId:generated.version_id,inputs:{encounter:{encounter_id:'encounter-a',version_id:'record-a'}}});assert.equal(calls.some(c=>c.name==='generate'),false);assert.equal(calls.filter(c=>c.name==='attach').length,1);});
test('running and disconnected state prevents duplicate trial and keeps a secondary stop action',async()=>{run={...detail('partial'),status:'running',events:[{event_type:'packet_progress'}]};trialMode='running';await mount('trial',savedBridge());await click('选择病历');await click('使用样例甲');await click('开始试跑');assert.equal(screen.queryByRole('button',{name:'开始试跑'}),null);assert.ok(screen.getByRole('button',{name:'停止试跑'}));assert.ok(screen.getByText('正在逐项检查…'));assert.equal(screen.queryByText('已逐项检查'),null);assert.equal(screen.getByRole('button',{name:'修改生成选择'}).hasAttribute('disabled'),true);await act(async()=>{await runnerProps.onSavedVersionRunChange({runId:run.run_id,running:false,detail:clone(run),error:'synthetic connection failure'});});assert.ok(screen.getByText('连接已断开，正在查看后台结果，请勿重复试跑。'));await click('停止试跑');assert.equal(calls.filter(c=>c.name==='cancel').length,1);assert.equal((screen.getByRole('button',{name:'正在停止试跑…'}) as HTMLButtonElement).disabled,true);});
test('a late active response cannot return a saved failed trial to the running page',async()=>{
  run={...detail('partial'),status:'running'};trialMode='running';await mount('trial',savedBridge());
  await click('选择病历');await click('使用样例甲');await click('开始试跑');
  const update=runnerProps.onSavedVersionRunChange;
  await act(async()=>{await update({runId:run.run_id,running:false,detail:{...run,status:'failed'}});});
  assert.ok(screen.getByText(/这次试跑未能全部完成/));
  await act(async()=>{await update({runId:run.run_id,running:true,detail:clone(run)});});
  assert.ok(screen.getByText(/这次试跑未能全部完成/));
  assert.equal(screen.queryByRole('button',{name:'停止试跑'}),null);
  assert.equal(calls.filter(c=>c.name==='attach').length,1);
});
test('publication waiting state uses server gate; author cannot self-approve or fake readiness from a complete report',async()=>{render(<BridgePublishPanel version={generated} versionNumber={1} name="记录核对" detail={detail('success')} stale={false} disabled={false} onBusyChange={()=>{}} onResult={()=>{}} onTrial={()=>{}} onPublished={()=>{}}/>);await settle();assert.ok(screen.getAllByText('等待管理员核对').length);assert.ok(screen.getByRole('button',{name:'刷新核对状态'}));assert.equal(screen.queryByRole('button',{name:'发布第 1 版'}),null);assert.equal(screen.queryByRole('button',{name:'自行批准'}),null);});
test('D27 bridge publish reports one mapped message and retains the version note',async()=>{
  gateReady=true;
  render(<BridgePublishPanel version={generated} versionNumber={1} name="记录核对" detail={detail('success')} stale={false} disabled={false}
    onBusyChange={()=>{}} onResult={()=>{}} onTrial={()=>{}} onPublished={()=>{}}/>);
  await settle();
  await click('发布第 1 版');
  assert.equal((screen.getByRole('button',{name:'确认发布'}) as HTMLButtonElement).disabled,true);
  fireEvent.change(screen.getByLabelText('版本说明（选填）'),{target:{value:'作者的版本说明'}});
  fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'}));
  const dialog=screen.getByRole('dialog',{name:'发布第 1 版'});
  const gateReason='等待管理员核对病历事实与出处并批准用于发布。';
  const reason='请先核对这次试跑使用的材料。';
  const failures=[
    [new Error('synthetic_publish_failure'),'这次未能发布，当前版本和试跑结果已保留，请稍后重试。'],
    [new api.ApiRequestError(403,'forbidden'),'你目前没有发布这项能力的权限，请联系管理员。'],
    [new api.ApiRequestError(422,'gate',undefined,undefined,{publish_gate_readiness:{code:'encounter_trial_fact_check_required',message_zh:gateReason}}),gateReason],
    [new api.ApiRequestError(422,'synthetic_publish_failure','synthetic_publish_failure',undefined,{message:reason}),reason],
  ] as const;
  for(const [failure,message] of failures){
    publishFailure=failure;
    await click('确认发布');
    assert.equal(within(dialog).getByRole('alert').textContent,message);
  }
  assert.equal((screen.getByLabelText('版本说明（选填）') as HTMLTextAreaElement).value,'作者的版本说明');
  assert.equal(calls.filter(c=>c.name==='publish').length,failures.length);
  assert.ok(calls.filter(c=>c.name==='gate').length>=failures.length+1);
});

test('failed save preserves adopted range and retries the same idempotency key',async()=>{await mount('generate');await adopt();saveFailure=Error('synthetic uncertain save');await click('保存，稍后继续');assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));saveFailure=null;await click('保存，稍后继续');const saves=calls.filter(c=>c.name==='save');assert.equal(saves.length,2);assert.equal(saves[0].payload.request_id,saves[1].payload.request_id);assert.equal(stored.confirmation!.target.mode,'author_scope');});
test('capability-blocked generation explains the gate and retains saved choices without exposing raw details',async()=>{
  await mount('generate');await fill();
  generateFailure=new api.ApiRequestError(422,'candidate_invalid','candidate_invalid',undefined,{code:'candidate_invalid',
    blocking:['material_block_unavailable:record.original_pages'],message:'patient prose /private/source.txt'});
  await click('确认并生成第 1 版');
  assert.ok(screen.getByText(/这类检查需要的病历读取能力还没有对普通成员开放，请联系管理员。草稿和选择已保留。/));
  assert.equal(screen.queryByText(/patient prose|\/private\/|material_block_unavailable/),null);
  assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));
  assert.equal(stored.confirmation!.target.mode,'author_scope');assert.ok(screen.getByRole('button',{name:'重试生成'}));
});
test('choosing a sample before understanding retains it and its URL when the range is adopted',async()=>{
  await mount('generate');await click('选择样例');await click('使用样例甲');await adopt();
  assert.ok(screen.getByText('样例甲'));const query=new URL(window.location.href).searchParams;assert.equal(query.get('bridge_record'),'record-a');assert.equal(query.get('bridge_encounter'),'encounter-a');
  await click('保存，稍后继续');assert.deepEqual(stored.confirmation!.target.sample_version_ids,['record-a']);assert.deepEqual(stored.confirmation!.target.exact_names,[]);
});
test('published success appears only after the actual publish response and keeps the existing scope',async()=>{gateReady=true;let published=0;render(<BridgePublishPanel version={generated} versionNumber={1} name="记录核对" detail={detail('success')} stale={false} disabled={false} onBusyChange={()=>{}} onResult={()=>{}} onTrial={()=>{}} onPublished={()=>{published++;}}/>);await settle();await click('发布第 1 版');fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'}));await click('确认发布');assert.equal(published,1);assert.ok(screen.getByRole('heading',{name:'第 1 版已发布。'}));assert.equal(screen.getByRole('link',{name:'查看技能'}).getAttribute('href'),'/skills/skill-synthetic?version_id=version-one');assert.ok(screen.getByText('仅本人'));});

test('refresh restores the chosen trial record from a revalidated pointer without substituting a new record or starting a run',async()=>{
  stored=savedBridge();window.history.replaceState(null,'','/skill-studio/create?draft_id=draft-synthetic&bridge_step=trial&bridge_record=record-b&bridge_encounter=encounter-b');
  const element=<BridgeWorkspace draft={draft()} returnTo="/skill-studio" onEdit={()=>{}} onDraft={onDraft} onRecordPreview={onRecordPreview}/>;render(element);await settle();assert.ok(screen.getByRole('button',{name:'更换病历'}));assert.equal(calls.some(c=>c.name==='runner'),false);
  cleanup();render(element);await settle();assert.equal(calls.some(c=>c.name==='runner'),false);await click('开始试跑');assert.equal(calls.find(c=>c.name==='runner')!.payload.inputs.encounter.version_id,'record-b');assert.equal(calls.find(c=>c.name==='runner')!.payload.inputs.encounter.encounter_id,'encounter-b');
});

function crossSampleBridge() {
  const data=completeBridge();data.confirmation!.target={source_id:'source-a',mode:'exact_names',
    exact_names:['名称01','名称21','共有名称'],sample_version_ids:['record-a','record-b']};
  data.suggestions=clone(data.confirmation!);
  data.samples=[{encounter_id:'encounter-a',version_id:'record-a',label:'样例甲'},
    {encounter_id:'encounter-b',version_id:'record-b',label:'样例乙'}];
  data.selected_name_samples={'名称01':['record-a'],'名称21':['record-b'],'共有名称':['record-a','record-b']};
  return data;
}
test('legacy exact-name scope is read-only, preserves both sample origins and requires a new understanding',async()=>{
  const data=crossSampleBridge();await mount('generate',data);await click('确认并生成第 1 版');
  assert.ok(screen.getByText('旧版检查范围：名称01、名称21、共有名称'));assert.ok(screen.getByText('请先理解检查范围，再采用与你要求一致的范围。'));
  fireEvent.click(screen.getByText('查看旧版名称及样例'));await settle();
  assert.ok(screen.getByText('名称01 · 来自：样例甲'));assert.ok(screen.getByText('名称21 · 来自：样例乙'));assert.ok(screen.getByText('共有名称 · 来自：样例甲、样例乙'));
  assert.equal(screen.queryByRole('searchbox',{name:'查找名称'}),null);assert.equal(calls.some(c=>['candidates','prepare','generate'].includes(c.name)),false);
  await adopt();await click('保存，稍后继续');assert.equal(stored.confirmation!.target.mode,'author_scope');assert.deepEqual(stored.confirmation!.target.exact_names,[]);assert.deepEqual(stored.confirmation!.target.sample_version_ids,['record-a','record-b']);
});
test('historical missing sample origins stay pending and prototype names never invent origins',async()=>{
  const data=crossSampleBridge();data.confirmation!.target.exact_names=['名称01','名称21','__proto__'];data.selected_name_samples={'名称01':['revoked-sample'],'名称21':[]};
  await mount('generate',data);fireEvent.click(screen.getByText('查看旧版名称及样例'));await settle();assert.equal(screen.getAllByText(/名称来源待核对/).length,3);assert.equal(screen.queryByText(/来自：样例/),null);
});
test('historical versions keep frozen all and exact-name summaries after the draft range changes',async()=>{
  for(const mode of ['all','exact_names'] as const){const data=savedBridge();data.generations[0].confirmation!.target.mode=mode;data.generations[0].confirmation!.target.exact_names=['旧名称甲','旧名称乙'];data.generations[0].summary.target_description='不应用于旧模式的新范围';await mount('version',data);assert.ok(screen.getByText(mode==='all'?'类别甲 · 这一类记录全部检查':'类别甲 · 旧名称甲、旧名称乙'));cleanup();}
});
test('zero-match preview keeps the adopted scope and independent sample pointer',async()=>{
  const data=completeBridge();data.samples.push({encounter_id:'encounter-b',version_id:'record-b',label:'样例乙'});data.suggestions.target.sample_version_ids.push('record-b');
  previewResult={source_revision:7,identity:{},sample:data.samples[1],objects:[],object_count:0,check_count:2,item_count:0,background_count:3,unknown_count:0,candidate_count:3,included_count:0,excluded_count:3,selection_samples:[]};
  controlled(data);await settle();await click('用这个样例看看会查哪些记录');const payload=calls.find(c=>c.name==='preview')!.payload;assert.equal(payload.sample_version_id,'record-b');assert.deepEqual(payload.confirmation.target.sample_version_ids,['record-a','record-b']);assert.equal(payload.confirmation.target.scope_proposal_hash,data.target_scope_proposal!.proposal_hash);
  assert.ok(screen.getByText('本次候选 3 条；将检查 0 条，其中未确定 0 条；范围外 3 条。'));assert.ok(screen.getByText('这个样例中没有需要检查的记录。可以更换样例，已采用的检查范围仍保留。'));
});
test('changing preview samples replaces the previous version while preserving the adopted range',async()=>{
  const data=completeBridge();controlled(data);await settle();await click('更换样例');await click('使用样例乙');await click('用这个样例看看会查哪些记录');const payload=calls.find(c=>c.name==='preview')!.payload;assert.equal(payload.sample_version_id,'record-b');assert.deepEqual(payload.confirmation.target.sample_version_ids,['record-b']);assert.equal(payload.confirmation.target.scope_proposal_hash,data.target_scope_proposal!.proposal_hash);
});
test('saving a replacement sample drops the prior version from current choices and preserves frozen generation samples',async()=>{
  const data=savedBridge();data.samples=completeBridge().samples;const frozen=clone(data.generations[0].confirmation!.target);
  await mount('version',data);await click('修改生成选择');await click('更换样例');await click('使用样例乙');await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.target.sample_version_ids,['record-b']);assert.deepEqual(calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation.target.sample_version_ids,['record-b']);assert.deepEqual(stored.generations[0].confirmation!.target,frozen);assert.deepEqual(frozen.sample_version_ids,['record-a']);
});
test('without durable stage projection an active preview remains trial-in-progress with no completed stages',async()=>{
  run={...detail('partial'),status:'running',events:[]};trialMode='running';await mount('trial',savedBridge());
  await click('选择病历');await click('使用样例甲');await click('开始试跑');
  assert.ok(screen.getByText('试跑中'));assert.equal(screen.queryByText('已完成'),null);
  const stages=screen.getByRole('list',{name:'试跑进度'});assert.equal(stages.querySelector('[aria-current="step"]'),null);
});
test('persisted trial stages override legacy events and do not infer earlier completion from the current stage',async()=>{
  const progress=trialProgress('judgement');progress.stages.find(s=>s.code==='source_read')!.state='pending';
  progress.stages.find(s=>s.code==='judgement')!.pages={total:3,completed:1,failed:0,running:1,pending:1};
  run={...detail('partial'),status:'running',packet_progress:progress,events:[{event_type:'report'}]};trialMode='running';
  await mount('trial',savedBridge());await click('选择病历');await click('使用样例甲');await click('开始试跑');
  const stages=screen.getByRole('list',{name:'试跑进度'});
  assert.match(stages.querySelector('[aria-current="step"]')!.textContent!,/正在逐项检查/);
  assert.equal(screen.queryByText('已读取材料'),null);assert.equal(screen.queryByText('已汇总结果'),null);
  assert.ok(screen.getByText('已处理 1 / 3 组'));assert.ok(screen.getByText('阶段结束表示该步骤已返回；检查完成程度以最终报告为准。'));
});
test('narrative segment progress and missing-item followup come from the returned ledger projection',async()=>{
  const progress=trialProgress('narrative');progress.stages.find(s=>s.code==='narrative')!.segments={total:3,completed:1,failed:1,running:1,pending:0};
  run={...detail('partial'),status:'running',packet_progress:progress};trialMode='running';
  await mount('trial',savedBridge());await click('选择病历');await click('使用样例甲');await click('开始试跑');
  assert.ok(screen.getByText('已整理完成 1 / 3 段；1 段未完成'));assert.equal(screen.queryByText('已逐项检查'),null);
  const followup=trialProgress('followup');Object.assign(followup.stages.find(s=>s.code==='followup')!,{requested_pages:2,response_pages:1});
  await act(async()=>{await runnerProps.onSavedVersionRunChange({runId:run.run_id,running:true,detail:{...run,packet_progress:followup}});});
  assert.ok(screen.getByText('正在补充未完成项…'));assert.ok(screen.getByText('已返回 1 / 2 组补充结果'));
  assert.equal(screen.queryByText('已逐项检查'),null);
  assert.match(screen.getByRole('list',{name:'试跑进度'}).querySelector('[aria-current="step"]')!.textContent!,/正在补充未完成项/);
});
test('a restored running trial uses saved stage states and hides a declared unnecessary narrative step',async()=>{
  const data=savedBridge(),d=draft();data.generations[0].preview_run_ids=['run-synthetic'];data.generations[0].preview_run_id='run-synthetic';
  run={...detail('partial'),status:'running',packet_progress:trialProgress('summarizing',false)};
  await mount('trial',data,d);assert.ok(screen.getByText('正在汇总结果…'));
  assert.equal(screen.queryByText('正在整理病程…'),null);assert.equal(screen.queryByText('已整理病程'),null);
  assert.ok(screen.getByText('已逐项检查'));assert.equal(calls.some(c=>c.name==='runner'),false);
});


function changedC4(previousIds:string[]=['source-b'],effective=false){
  const data=completeBridge(),form=draft();
  const c2=blankCore('C2'),c4=blankCore('C4'),c10=blankCore('C10');
  if(c2.key!=='C2'||c4.key!=='C4'||c10.key!=='C10')throw Error('fixture');
  Object.assign(c2,data.object_requirement);Object.assign(c4,{facts:'作者原来只参考类别乙。',limit:'原来的材料限制。'});c10.labels=clone(data.labels);
  const old={checkpoint_id:'checkpoint-one',source_revision:7,created_at:'2026-11-09',valid:false,core_rules:[{key:'C2' as const,core_answer:c2},{key:'C4' as const,core_answer:c4,effective_answer:clone(c4)},{key:'C10' as const,core_answer:c10}]};
  const current=clone(old);current.checkpoint_id='checkpoint-two';current.source_revision=8;current.valid=true;
  const nextC4={...clone(c4),facts:'作者现在还需参考其他记录中的更正。',limit:'概括不能替代原始记录。'};
  if(effective)current.core_rules[1].effective_answer=nextC4;else{current.core_rules[1].core_answer=nextC4;current.core_rules[1].effective_answer=clone(nextC4);}
  form.revision=8;form.authoring_checkpoints=[old,current];form.authoring_checkpoint=current;
  data.source_revision=8;data.checkpoint_id=current.checkpoint_id;data.confirmation_current=false;data.records_requirement={facts:nextC4.facts,limit:nextC4.limit};
  data.confirmation!.background_source_ids=clone(previousIds);data.suggestions=clone(data.confirmation!);data.suggestions.checkpoint_id=current.checkpoint_id;
  // The server's same-target suggestion can be broader than the author's old choice.
  data.suggestions.background_source_ids=[...new Set(['source-a',...previousIds])];
  return {data,form,old,current};
}
function backgroundCard(){return screen.getByRole('region',{name:'还要参考哪些记录'});}
async function openBackground(){fireEvent.click(within(backgroundCard()).getByRole('button',{name:/修改|确认参考记录/}));await settle();return screen.getByRole('dialog');}
function assertBackgroundChecks(dialog:HTMLElement,ids:string[]){for(const [id,label] of [['source-a','类别甲'],['source-b','类别乙']])assert.equal((within(dialog).getByRole('checkbox',{name:label}) as HTMLInputElement).checked,ids.includes(id));assert.equal((within(dialog).getByRole('checkbox',{name:'不额外参考其他记录'}) as HTMLInputElement).checked,ids.length===0);}

test('C4 exact effective changes reopen background while unchanged C4 keeps previous categories',()=>{
  const {rebaseBridgeChoices,bridgeMissing}=require('./bridge-model') as typeof import('./bridge-model');
  for(const effective of [false,true]){const {data,form}=changedC4(['source-b'],effective);const value=rebaseBridgeChoices(data,form);assert.equal(value.background_source_ids,null);assert.equal(bridgeMissing(data,value).some(issue=>issue.section==='background'),true);assert.equal(value.target.mode,'author_scope');}
  const {data,form,old,current}=changedC4();current.core_rules[1]=clone(old.core_rules[1]);
  assert.deepEqual(rebaseBridgeChoices(data,form).background_source_ids,['source-b']);
});

test('C4 changes reopen background across capability changes without restoring the old target scope',async()=>{
  const {rebaseBridgeChoices}=require('./bridge-model') as typeof import('./bridge-model');
  const unchanged=changedC4();unchanged.current.core_rules[1]=clone(unchanged.old.core_rules[1]);unchanged.data.suggestions.capabilities_hash='c'.repeat(64);
  const unchangedValue=rebaseBridgeChoices(unchanged.data,unchanged.form);assert.equal(unchangedValue.target.mode,null);assert.deepEqual(unchangedValue.background_source_ids,unchanged.data.suggestions.background_source_ids);
  const {data,form}=changedC4();data.suggestions.capabilities_hash='c'.repeat(64);const value=rebaseBridgeChoices(data,form);
  assert.equal(value.target.mode,null);assert.equal(value.background_source_ids,null);assert.equal(value.capabilities_hash,'c'.repeat(64));
  await mount('generate',data,form);assert.ok(within(backgroundCard()).getByText('待确认'));assert.ok(screen.getByRole('button',{name:'采用这个范围'}));
  const dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);assert.ok(dialog.textContent?.includes(data.records_requirement.facts));
});

test('C4 pending background requires dialog confirmation beside the new author words and cancel stays blocked',async()=>{
  const {data,form}=changedC4();await mount('generate',data,form);
  assert.ok(within(backgroundCard()).getByText('待确认'));assert.equal(within(backgroundCard()).queryByText('不额外参考其他记录。'),null);
  await click('确认并生成第 1 版');assert.equal(calls.some(call=>call.name==='generate'),false);
  let dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);assert.ok(dialog.textContent?.includes(data.records_requirement.facts));assert.ok(dialog.textContent?.includes(data.records_requirement.limit));
  await click('取消');await click('确认并生成第 1 版');assert.equal(calls.some(call=>call.name==='generate'),false);
  dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);await click('保存参考背景');await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.background_source_ids,['source-b']);assert.equal(stored.confirmation!.checkpoint_id,'checkpoint-two');assert.equal(within(backgroundCard()).queryByText('待确认'),null);
  await click('确认并生成第 1 版');assert.equal(calls.filter(call=>call.name==='generate').length,1);
});

test('C4 pending background pauses autosave and manual save so a real refresh retains exact old prechecks',async()=>{
  const {data,form}=changedC4();await mount('generate',data,form);
  fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'有问题'}));await settle(850);
  assert.equal(calls.some(call=>call.name==='save'),false);await click('保存，稍后继续');assert.equal(calls.some(call=>call.name==='save'),false);
  assert.ok(screen.getByText('请先对照材料要求确认参考记录，再保存这些选择。'));assert.equal(screen.queryByText('已保存，可以稍后继续。'),null);
  assert.deepEqual(stored.confirmation!.background_source_ids,['source-b']);assert.equal(stored.confirmation!.checkpoint_id,'checkpoint-one');
  let dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);await click('取消');
  const server=clone(stored);cleanup();await mount('generate',server,form);assert.ok(within(backgroundCard()).getByText('待确认'));
  dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);assert.ok(dialog.textContent?.includes(data.records_requirement.facts));await click('保存参考背景');await click('保存，稍后继续');
  const confirmed=clone(stored);cleanup();await mount('generate',confirmed,form);assert.equal(within(backgroundCard()).queryByText('待确认'),null);dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);
});

test('C4 pending background preserves explicit old empty choice until the dialog saves it again',async()=>{
  const {data,form}=changedC4([]);await mount('generate',data,form);assert.ok(within(backgroundCard()).getByText('待确认'));
  let dialog=await openBackground();assertBackgroundChecks(dialog,[]);await click('取消');await click('保存，稍后继续');assert.equal(calls.some(call=>call.name==='save'),false);
  cleanup();await mount('generate',clone(stored),form);dialog=await openBackground();assertBackgroundChecks(dialog,[]);await click('保存参考背景');await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.background_source_ids,[]);assert.ok(within(backgroundCard()).getByText('不额外参考其他记录。'));assert.equal(within(backgroundCard()).queryByText('待确认'),null);
});

test('C4 author edit follows the real parent unmount and remount boundary before background is confirmed',async()=>{
  const next=changedC4();const initial=clone(next.data);initial.source_revision=7;initial.checkpoint_id='checkpoint-one';initial.confirmation_current=true;initial.suggestions=clone(initial.confirmation!);initial.records_requirement={facts:'作者原来只参考类别乙。',limit:'原来的材料限制。'};stored=initial;
  const oldForm=clone(next.form);oldForm.revision=7;oldForm.authoring_checkpoint={...clone(next.old),valid:true};
  function Parent(){const [page,setPage]=React.useState(4),[form,setForm]=React.useState(oldForm);return page===4?<BridgeWorkspace draft={form} returnTo="/skill-studio" onEdit={()=>setPage(2)} onDraft={onDraft} onRecordPreview={onRecordPreview}/>:<section aria-label="编辑材料要求"><button onClick={()=>{stored=clone(next.data);setForm(next.form);setPage(4);}}>保存修改后的材料要求</button></section>;}
  window.history.replaceState(null,'','/skill-studio/create?draft_id=draft-synthetic&bridge_step=generate');render(<Parent/>);await settle();
  await click('返回完整草稿');await click('继续修改');assert.ok(screen.getByRole('region',{name:'编辑材料要求'}));assert.equal(screen.queryByRole('region',{name:'还要参考哪些记录'}),null);
  window.history.replaceState(null,'','/skill-studio/create?draft_id=draft-synthetic&bridge_step=generate');await click('保存修改后的材料要求');assert.ok(within(backgroundCard()).getByText('待确认'));
  const dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);assert.ok(dialog.textContent?.includes(next.data.records_requirement.facts));assert.equal(calls.some(call=>call.name==='save'),false);
});

test('C4 delayed save reply stays scoped to the unmounted page',async()=>{
  const next=changedC4(),initial=clone(next.data);initial.source_revision=7;initial.checkpoint_id='checkpoint-one';initial.confirmation_current=true;initial.suggestions=clone(initial.confirmation!);
  const oldForm=clone(next.form);oldForm.revision=7;oldForm.authoring_checkpoint={...clone(next.old),valid:true};await mount('generate',initial,oldForm);
  let release!:()=>void;saveWait=new Promise(resolve=>{release=resolve;});delayedSaveReply=clone(initial);
  fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'有问题'}));await settle(850);assert.equal(calls.filter(call=>call.name==='save').length,1);
  cleanup();await mount('generate',next.data,next.form);assert.ok(backgroundCard().textContent?.includes(next.data.records_requirement.facts));
  await act(async()=>{release();await new Promise(resolve=>setTimeout(resolve,20));});saveWait=null;delayedSaveReply=null;
  assert.ok(backgroundCard().textContent?.includes(next.data.records_requirement.facts));assert.equal(screen.queryByText('已保存，可以稍后继续。'),null);
  const dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);assert.equal(stored.source_revision,8);assert.equal(stored.confirmation!.checkpoint_id,'checkpoint-one');
});

test('C4 save pause does not block first incomplete drafts with no background confirmation yet',async()=>{
  const data=bridge();data.suggestions.background_source_ids=null;await mount('generate',data);
  await click('保存，稍后继续');assert.equal(calls.filter(call=>call.name==='save').length,1);assert.equal(stored.confirmation!.background_source_ids,null);assert.equal(stored.confirmation!.target.mode,null);assert.ok(screen.getByText('已保存，可以稍后继续。'));
  fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'正常'}));await settle(850);
  assert.equal(calls.filter(call=>call.name==='save').length,2);assert.equal(stored.confirmation!.background_source_ids,null);assert.equal(stored.confirmation!.label_categories['label-a'],'no_concern');
});

test('background card shows the exact C4 words beside editable full-course categories',async()=>{
  const data=bridge();data.suggestions.background_source_ids=['source-a'];
  data.records_requirement={facts:'作者原话：001 与空值均保留。\n并需类别乙的更正。',limit:'作者原话：概括不能替代原行。'};
  controlled(data);await settle();const section=screen.getByRole('region',{name:'还要参考哪些记录'});
  assert.ok(within(section).getByText(/作者原话：001 与空值均保留/));
  assert.ok(section.textContent?.includes(data.records_requirement.facts));
  assert.ok(section.textContent?.includes(data.records_requirement.limit));
  fireEvent.click(within(section).getByRole('button',{name:'修改'}));await settle();
  const dialog=screen.getByRole('dialog');assert.equal((within(dialog).getByRole('checkbox',{name:'类别乙'}) as HTMLInputElement).checked,false);
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'类别乙'}));
  fireEvent.click(within(dialog).getByRole('button',{name:'保存参考背景'}));await settle();
  assert.ok(section.textContent?.includes('全部类别甲、类别乙'));
});

test('preview separates whole-record non-target count from this-object background count',async()=>{
  const data=completeBridge();previewResult={source_revision:7,identity:{},sample:data.samples[0]||null,
    object_count:2,check_count:2,item_count:4,background_count:3,unknown_count:0,candidate_count:2,included_count:2,excluded_count:0,selection_samples:[{object_id:'object-one',name:'合成对象',status:'included',reason:'符合范围。',fields:{},sources:[]}],
    objects:[{object_id:'object-one',name:'合成对象',sources:[],issues:[],background_count:4}]};
  controlled(data);await settle();await click('用这个样例看看会查哪些记录');
  const dialog=screen.getByRole('dialog');assert.ok(within(dialog).getByText(/另有 3 条记录只作参考/));
  assert.ok(within(dialog).getByText('这一条还会参考 4 条记录'));
  assert.ok(within(dialog).getByText(/这里只核对记录范围；检查结论以试跑结果为准/));
});

for(const mode of [undefined,'all','author_relevant'] as const)test(`hidden background mode ${mode||'legacy all'} survives category edits, save and reopening`,async()=>{
  const data=completeBridge();if(mode)data.confirmation!.background_mode=mode;
  await mount('generate',data);
  const card=screen.getByRole('region',{name:'还要参考哪些记录'});
  assert.equal(within(card).queryAllByRole('radio').length,0);
  assert.equal(within(card).queryByRole('button',{name:'修改原来的要求'}),null);
  assert.ok(within(card).getByText('这些记录帮助判断，不会多算成检查对象。'));
  assert.ok(within(card).getByText('首次建议参考同类的全部记录。请对照你写的材料要求增减类别，也可以选择不额外参考其他记录。'));
  assert.ok(within(card).getByText('参考背景保留所选类别的全程记录，不随检查范围缩窄。'));
  assert.ok(card.textContent?.includes(`你写的材料要求：${data.records_requirement.facts}`));
  fireEvent.click(within(card).getByRole('button',{name:'修改'}));await settle();
  const dialog=screen.getByRole('dialog');
  assert.ok(within(dialog).getByRole('heading',{name:'还要参考哪些记录'}));
  assert.ok(within(dialog).getByText('同一病历中，这些类别的全部记录会作为背景。'));
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'类别乙'}));
  await click('保存参考背景');await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation,{...data.confirmation,background_source_ids:['source-a']});
  const payload=calls.find(c=>c.name==='save')!.payload.confirmation;
  assert.equal(payload.background_mode,mode);assert.equal(Object.prototype.hasOwnProperty.call(payload,'background_mode'),mode!==undefined);
  cleanup();await mount('generate',stored);
  assert.equal(within(screen.getByRole('region',{name:'还要参考哪些记录'})).queryAllByRole('radio').length,0);
  await click('确认并生成第 1 版');
  assert.ok(screen.getByRole('heading',{level:1,name:'第 1 版已生成，尚未试跑'}));
});

test('preview uses the approved reference count and saved selection progress remains unchanged',async()=>{
  const data=completeBridge();data.suggestions.background_mode='author_relevant';controlled(data);
  await click('用这个样例看看会查哪些记录');assert.ok(screen.getByText(/另有 6 条记录只作参考/));
  cleanup();const progress=trialProgress('judgement');progress.stage='background_select';progress.label='正在挑选参考记录';
  progress.stages.unshift({code:'background_select',label:'正在挑选参考记录',state:'running'});
  run={...detail('partial'),status:'running',packet_progress:progress};trialMode='running';
  await mount('trial',savedBridge());await click('选择病历');await click('使用样例甲');await click('开始试跑');
  assert.match(screen.getByRole('list',{name:'试跑进度'}).querySelector('[aria-current="step"]')!.textContent!,/正在挑选参考记录/);
});

function fourthVersion(published=false,trial=false){
  const data=savedBridge();data.generations[0].version_number=4;data.generations[0].apply_result={...generated,version_number:4};
  if(trial){data.generations[0].preview_run_ids=['run-synthetic'];data.generations[0].preview_run_id='run-synthetic';}
  data.generation=data.generations[0];versionRows=[1,2,3,4].map(number=>({...skillVersion(),skill_version_id:number===4?generated.version_id:`older-${number}`,created_at:`2026-11-0${number}T11:00:00Z`,is_published:number===4&&published}));return data;
}
test('reopening a published draft lands on latest saved version and shows published next steps',async()=>{
  await mount('draft',fourthVersion(true,true));
  assert.ok(screen.getByRole('heading',{level:1,name:'第 4 版已生成'}));
  assert.ok(screen.getByRole('heading',{name:'已发布，大家可以在“能力”里使用'}));
  assert.equal(screen.getByRole('link',{name:'前往能力'}).getAttribute('href'),'/my-skills?presentation=agent');assert.equal(screen.queryByText('接下来，试跑一次'),null);
  assert.doesNotMatch(document.body.textContent||'',/尚未试跑|尚未发布|尚未生成版本/);
  await click('修改生成选择');assert.ok(screen.getByRole('heading',{level:1,name:'当前内容已生成为第 4 版'}));
  assert.ok(screen.getByText('第 4 版已生成 · 已发布'));await click('查看第 4 版');
  assert.equal(calls.some(c=>['generate','runner'].includes(c.name)),false);
});
test('unchanged generated content opens the saved version; edits alone offer the true next ordinal',async()=>{
  await mount('version',fourthVersion());await click('修改生成选择');assert.ok(screen.getByRole('button',{name:'查看第 4 版'}));
  assert.equal(screen.queryByRole('button',{name:'确认并生成第 4 版'}),null);
  await click('删除方面甲相关记载');
  assert.ok(screen.getByRole('button',{name:'确认并生成第 5 版'}));
  assert.ok(screen.getByText('内容已修改，需另生成新版本'));assert.equal(calls.some(c=>c.name==='generate'),false);
  generationStatus={status:'running',phase:'preparing'};await click('确认并生成第 5 版');
  assert.equal((screen.getByRole('button',{name:'正在准备生成所需内容…'}) as HTMLButtonElement).disabled,true);
  assert.equal(calls.filter(call=>call.name==='generate').length,1);
  const result={...generated,version_id:'version-five',version_number:5};
  const older={...stored.generations[0],current:false};
  const latest={...older,current:true,generation_key:'generation-five',apply_result:result,version_number:5,confirmation:stored.confirmation};
  stored={...stored,generation:latest,generations:[older,latest]};
  versionRows.push({...skillVersion(),skill_version_id:result.version_id,created_at:'2026-11-10T11:00:00Z'});
  generationStatus=undefined;await settle(1650);
  assert.ok(screen.getByRole('heading',{level:1,name:'第 5 版已生成，尚未试跑'}));
  assert.equal(calls.filter(call=>call.name==='generate').length,1);
});
test('trial completed but unpublished offers results and publishing; never prompts the first trial',async()=>{
  await mount('version',fourthVersion(false,true));
  assert.ok(screen.getByRole('heading',{name:'已试跑，可以查看结果或去发布'}));
  assert.ok(screen.getByRole('button',{name:'查看试跑结果'}));assert.ok(screen.getByRole('button',{name:'去发布'}));
  assert.equal(screen.queryByText('接下来，试跑一次'),null);assert.equal(calls.some(c=>c.name==='runner'),false);
});
test('generated version without a trial still offers its first trial',async()=>{
  await mount('draft',fourthVersion());assert.ok(screen.getByRole('heading',{name:'接下来，试跑一次'}));
  assert.ok(screen.getByRole('button',{name:'去试跑'}));assert.ok(screen.getByRole('heading',{level:1,name:'第 4 版已生成，尚未试跑'}));
});

test('reopen selects the latest applied version even when an older generation matches current choices',async()=>{
 const data=fourthVersion();const latest=clone(data.generations[0]);latest.current=false;latest.generation_key='latest';
 const older=clone(latest);older.current=true;older.version_number=2;older.apply_result={...generated,version_id:'older-2',version_number:2};
 data.generations=[older,latest];data.generation=older;
 generationStatus={status:'succeeded',apply_result:older.apply_result};
 await mount('draft',data);assert.ok(screen.getByRole('heading',{level:1,name:'第 4 版已生成，尚未试跑'}));
 await click('修改生成选择');assert.ok(screen.getByRole('button',{name:'确认并生成第 5 版'}));
 cleanup();await mount('generate',data);assert.ok(screen.getByRole('button',{name:'确认并生成第 5 版'}));
 assert.equal(screen.queryByRole('heading',{level:1,name:'第 2 版已生成，尚未试跑'}),null);
});

test('pending publication metadata never claims the saved version is unpublished or invites a first trial',async()=>{
 let release!:()=>void;versionWait=new Promise(resolve=>{release=resolve;});
 await mount('draft',fourthVersion(true,true));
 assert.doesNotMatch(document.body.textContent||'',/尚未发布|尚未试跑|尚未生成版本|接下来，试跑一次/);
 assert.ok(screen.getByRole('heading',{name:'正在读取版本状态'}));
 await act(async()=>{release();});await settle();
 assert.ok(screen.getByRole('heading',{name:'已发布，大家可以在“能力”里使用'}));
});

test('generation never guesses the next number before the complete version list is read',async()=>{
 const data=fourthVersion();data.generations[0].current=false;
 let release!:()=>void;versionWait=new Promise(resolve=>{release=resolve;});
 await mount('generate',data);
 assert.ok(screen.getByRole('heading',{level:1,name:'正在读取版本信息'}));
 assert.equal((screen.getByRole('button',{name:'正在读取版本信息…'}) as HTMLButtonElement).disabled,true);
 assert.equal(screen.queryByRole('button',{name:/确认并生成第/}),null);
 await act(async()=>{release();});await settle();
 assert.ok(screen.getByRole('button',{name:'确认并生成第 5 版'}));
});

const savingPartial='正在保存已完成的部分结果，请稍后刷新。';
const partialNeedsAdmin='部分结果尚未保存，请联系管理员处理。';
function recoveryBridge(){const data=savedBridge();data.generations[0].preview_run_ids=[run.run_id];return data;}
for(const status of ['failed','cancelled'] as const)for(const notice of [savingPartial,partialNeedsAdmin]){
  test(`${status} terminal recovery notice is visible in trial and result with the existing reload action: ${notice}`,async()=>{
    run={...detail('partial'),status,output:'',output_object:null,warnings:['packet_result_internal_error',notice]};
    const data=recoveryBridge();await mount('trial',data);
    assert.ok(screen.getByText(notice));assert.ok(screen.getByRole('button',{name:'重新读取结果'}));
    assert.equal(screen.queryByText('packet_result_internal_error'),null);
    assert.equal(screen.queryByText('这次试跑未能全部完成，已完成的结果保留。请查看逐项原因。'),null);
    assert.equal(screen.queryByText('本次试跑已停止，已完成的结果保留。'),null);
    await click('查看结果');assert.ok(screen.getByText(notice));
    assert.ok(screen.getByRole('button',{name:'重新读取结果'}));
    assert.equal(calls.some(c=>c.name==='runner'),false);
  });
}
test('terminal recovery reload in trial reads the saved partial report without starting another run',async()=>{
  run={...detail('partial'),status:'failed',output:'',output_object:null,warnings:[savingPartial]};
  await mount('trial',recoveryBridge());const reads=calls.filter(c=>c.name==='read-run').length;
  run={...detail('partial'),status:'failed'};await click('重新读取结果');
  assert.ok(calls.filter(c=>c.name==='read-run').length>reads);
  assert.equal(screen.queryByText(savingPartial),null);await click('查看结果');
  assert.ok(screen.getByText(/3 项未完成/));
  assert.equal(calls.some(c=>c.name==='runner'),false);
});
test('terminal recovery reload in result replaces the notice with the stored partial report',async()=>{
  run={...detail('partial'),status:'cancelled',output:'',output_object:null,warnings:[partialNeedsAdmin]};
  await mount('result',recoveryBridge());const reads=calls.filter(c=>c.name==='read-run').length;
  run={...detail('partial'),status:'cancelled'};await click('重新读取结果');
  assert.ok(calls.filter(c=>c.name==='read-run').length>reads);
  assert.equal(screen.queryByText(partialNeedsAdmin),null);
  assert.ok(screen.getByText(/3 项未完成/));
  assert.ok(screen.getByRole('button',{name:'下载本次结果'}));
  assert.equal(calls.some(c=>c.name==='runner'),false);
});
test('technical warnings are hidden and an existing report takes precedence over stale recovery notices',async()=>{
  const technical='packet_result_recovery_failed /private/technical-path';
  run={...detail('partial'),status:'failed',output:'',output_object:null,warnings:[technical]};
  await mount('result',recoveryBridge());assert.equal(screen.queryByText(technical),null);
  assert.equal(screen.queryByRole('button',{name:'重新读取结果'}),null);
  cleanup();run={...detail('partial'),status:'failed',warnings:[technical,savingPartial,partialNeedsAdmin]};
  const saved=clone(run.output_object);await mount('result',recoveryBridge());
  assert.equal(screen.queryByText(technical),null);assert.equal(screen.queryByText(savingPartial),null);
  assert.equal(screen.queryByText(partialNeedsAdmin),null);
  assert.ok(screen.getByText(/3 项未完成/));assert.deepEqual(run.output_object,saved);
});


test('target-only sources stay available for the adopted scope but never appear as background choices',async()=>{
  const data=completeBridge();data.sources.push({id:'source-target-only',label:'合成目标记录',unit_label:'每条记录',target_supported:true,background_supported:false});
  data.target_scope_proposal!.source_id='source-target-only';data.confirmation!.target.source_id='source-target-only';data.suggestions=clone(data.confirmation!);
  await mount('generate',data);assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));
  const dialog=await openBackground();assert.equal(Boolean(within(dialog).queryByRole('checkbox',{name:'合成目标记录'})),false);
  assertBackgroundChecks(dialog,['source-a','source-b']);await click('保存参考背景');await click('保存，稍后继续');
  assert.equal(stored.confirmation!.target.source_id,'source-target-only');assert.deepEqual(stored.confirmation!.background_source_ids,['source-a','source-b']);
});
test('target-only old background prechecks are removed while unflagged sources retain legacy support',async()=>{
  const {data,form}=changedC4(['source-b','source-target-only']);data.sources.push({id:'source-target-only',label:'合成目标记录',unit_label:'每条记录',target_supported:true,background_supported:false});
  await mount('generate',data,form);const dialog=await openBackground();
  assert.equal(Boolean(within(dialog).queryByRole('checkbox',{name:'合成目标记录'})),false);assertBackgroundChecks(dialog,['source-b']);
  await click('保存参考背景');await click('保存，稍后继续');assert.deepEqual(stored.confirmation!.background_source_ids,['source-b']);
});
test('target-only invalidated old categories stay pending across capability changes and pause saving',async()=>{
  const {data,form,old,current}=changedC4(['source-b','source-target-only']);current.core_rules[1]=clone(old.core_rules[1]);
  data.sources.push({id:'source-target-only',label:'合成目标记录',unit_label:'每条记录',target_supported:true,background_supported:false});data.suggestions.capabilities_hash='c'.repeat(64);
  await mount('generate',data,form);assert.ok(within(backgroundCard()).getByText('待确认'));
  fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'有问题'}));await settle(850);await click('保存，稍后继续');assert.equal(calls.filter(call=>call.name==='save').length,0);
  const dialog=await openBackground();assertBackgroundChecks(dialog,['source-b']);assert.equal(Boolean(within(dialog).queryByRole('checkbox',{name:'合成目标记录'})),false);
  await click('保存参考背景');await click('保存，稍后继续');assert.deepEqual(stored.confirmation!.background_source_ids,['source-b']);
});
test('target-only ids cannot satisfy background completeness or be restored as background',()=>{
  const {bridgeMissing,bridgeBackground,bridgeBackgroundPending,rebaseBridgeChoices}=require('./bridge-model') as typeof import('./bridge-model');
  const {data,form,old,current}=changedC4(['source-target-only']);data.sources.push({id:'source-target-only',label:'合成目标记录',unit_label:'每条记录',target_supported:true,background_supported:false});
  const choice=clone(data.suggestions);choice.background_source_ids=['source-target-only'];
  assert.equal(bridgeMissing(data,choice).some(issue=>issue.section==='background'),true);assert.equal(bridgeBackground(data,choice),'参考记录待确认，请对照材料要求核对。');
  choice.background_source_ids=null;assert.equal(bridgeBackgroundPending(data,choice),true);
  current.core_rules[1]=clone(old.core_rules[1]);assert.equal(rebaseBridgeChoices(data,form).background_source_ids,null);
  data.suggestions.capabilities_hash='c'.repeat(64);assert.equal(rebaseBridgeChoices(data,form).background_source_ids,null);
  data.confirmation!.checkpoint_id=data.checkpoint_id;assert.equal(bridgeBackgroundPending(data,choice),true);
});


function targetReceiptBridge(){const data=materialBridge();data.material_proposal!.items[0].purpose='target';data.confirmation!.material_selection={proposal_hash:data.material_proposal!.proposal_hash,selected_ids:data.material_proposal!.items.map(item=>item.id)};data.suggestions=clone(data.confirmation!);return data;}
const receiptRef={scope_key:'1'.repeat(64),hash:'2'.repeat(64),receipt_hash:'3'.repeat(64)};
function receiptPreview(revision=1,versionId='record-a'):BridgePreview{return {source_revision:7,identity:{},object_count:1,check_count:2,item_count:2,background_count:0,unknown_count:1,candidate_count:3,included_count:1,excluded_count:1,selection_samples:[],objects:[],sample:null,bridge_revision:revision,scope_receipt_ref:{version_id:versionId,...receiptRef}};}
test('scope receipt preview merges the viewed sample into latest choices and saves its exact returned revision',async()=>{
  const data=targetReceiptBridge();previewResult=receiptPreview();await mount('generate',data);await click('用这个样例看看会查哪些记录');
  assert.ok(screen.getByText('本次候选 3 条；将检查 1 条；范围未能确认 1 条；范围外 1 条。'));fireEvent.click(within(screen.getByRole('dialog',{name:'这个样例会检查哪些记录'})).getByText('关闭',{selector:'button'}));await settle();
  await click('保存，稍后继续');assert.equal(calls.filter(call=>call.name==='save').length,1);const saved=calls.filter(call=>call.name==='save').at(-1)!.payload;
  assert.equal(saved.expected_bridge_revision,1);assert.deepEqual(saved.confirmation.target.scope_receipt_refs,{'record-a':receiptRef});
  assert.deepEqual(saved.confirmation.background_source_ids,data.confirmation!.background_source_ids);assert.deepEqual(saved.confirmation.material_selection,data.confirmation!.material_selection);
  assert.equal(Boolean(screen.queryByText(/旧建议已失效/)),false);
});
test('scope receipt preview waits for issued saves and blocks the queued autosave while preview owns the lock',async()=>{
  const data=targetReceiptBridge();let releaseSave!:()=>void,releasePreview!:()=>void;saveWait=new Promise(resolve=>releaseSave=resolve);previewWait=new Promise(resolve=>releasePreview=resolve);previewResult=receiptPreview(2);
  await mount('generate',data);fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'有问题'}));await settle(850);assert.equal(calls.filter(call=>call.name==='save').length,1);
  fireEvent.click(within(screen.getByRole('group',{name:'“需处理”'})).getByRole('radio',{name:'需人工'}));await settle(850);
  fireEvent.click(screen.getByRole('button',{name:'用这个样例看看会查哪些记录'}));await settle();assert.equal(calls.filter(call=>call.name==='preview').length,0);
  await act(async()=>{releaseSave();await new Promise(resolve=>setTimeout(resolve,20));});saveWait=null;
  assert.equal(calls.filter(call=>call.name==='preview').length,1);await settle(850);assert.equal(calls.filter(call=>call.name==='save').length,1);
  await act(async()=>{releasePreview();await new Promise(resolve=>setTimeout(resolve,20));});previewWait=null;fireEvent.click(within(screen.getByRole('dialog',{name:'这个样例会检查哪些记录'})).getByText('关闭',{selector:'button'}));await settle();await click('保存，稍后继续');
  const saved=calls.filter(call=>call.name==='save').at(-1)!.payload;assert.equal(saved.expected_bridge_revision,2);assert.equal(saved.confirmation.label_categories['label-b'],'manual_required');assert.deepEqual(saved.confirmation.target.scope_receipt_refs,{'record-a':receiptRef});
});
test('scope receipt preview rejects another page revision and a receipt for a different sample',async()=>{
  for(const [revision,versionId] of [[2,'record-a'],[1,'record-b']] as const){previewResult=receiptPreview(revision,versionId);await mount('generate',targetReceiptBridge());await click('用这个样例看看会查哪些记录');
    assert.equal(screen.queryAllByText(/请重新查看/).length>0,true);assert.equal(calls.some(call=>call.name==='save'),false);assert.equal(stored.confirmation!.target.scope_receipt_refs,undefined);cleanup();calls.length=0;
  }
});
test('scope receipt delayed preview cannot overwrite a same-turn material edit or sample change',async()=>{
  for(const change of ['material','sample'] as const){let release!:()=>void;previewWait=new Promise(resolve=>release=resolve);previewResult=receiptPreview();await mount('generate',targetReceiptBridge());
    if(change==='sample')await click('更换样例');
    const previewButton=screen.getByRole('button',{name:'用这个样例看看会查哪些记录'});
    await act(async()=>{fireEvent.click(previewButton);if(change==='material')fireEvent.click(screen.getByRole('radio',{name:/本次不使用，沿用原要求/}));else fireEvent.click(screen.getByRole('button',{name:'使用样例乙'}));});
    await act(async()=>{release();await new Promise(resolve=>setTimeout(resolve,20));});previewWait=null;
    assert.equal(screen.queryAllByText(/请重新查看/).length>0,true);assert.equal(calls.some(call=>call.name==='save'),false);assert.equal(stored.confirmation!.target.scope_receipt_refs,undefined);
    fireEvent.click(within(screen.getByRole('dialog',{name:'这个样例会检查哪些记录'})).getByText('关闭',{selector:'button'}));await settle();if(change==='material')assert.equal((screen.getByRole('radio',{name:/本次不使用，沿用原要求/}) as HTMLInputElement).checked,true);else assert.ok(screen.getByText('样例乙'));
    cleanup();calls.length=0;
  }
});
test('scope receipt delayed preview stays scoped to the unmounted page',async()=>{
  let release!:()=>void;previewWait=new Promise(resolve=>release=resolve);previewResult=receiptPreview();await mount('generate',targetReceiptBridge());fireEvent.click(screen.getByRole('button',{name:'用这个样例看看会查哪些记录'}));await settle();cleanup();
  const next=targetReceiptBridge();next.bridge_revision=7;await mount('generate',next);await act(async()=>{release();await new Promise(resolve=>setTimeout(resolve,20));});previewWait=null;
  fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'有问题'}));await click('保存，稍后继续');
  const saved=calls.filter(call=>call.name==='save').at(-1)!.payload;assert.equal(saved.expected_bridge_revision,7);assert.equal(saved.confirmation.target.scope_receipt_refs,undefined);
});
test('scope receipt saved choices clear changed declarations and retain only selected sample refs',async()=>{
  for(const change of ['sample','material','reference'] as const){
    const data=targetReceiptBridge();data.samples.push({encounter_id:'encounter-b',version_id:'record-b',label:'样例乙'});data.confirmation!.target.sample_version_ids=['record-a','record-b'];data.confirmation!.target.scope_receipt_refs={'record-a':receiptRef,'record-b':{...receiptRef,hash:'4'.repeat(64)}};
    data.reference_scope_proposal!.entries.push({...clone(data.reference_scope_proposal!.entries[0]),id:'reference-other',title:'补充定义',pages:[3]});data.suggestions=clone(data.confirmation!);await mount('generate',data);
    if(change==='sample'){await click('更换样例');await click('使用样例甲');}
    else if(change==='material'){fireEvent.click(screen.getByRole('radio',{name:/本次不使用，沿用原要求/}));await settle();}
    else{await click('添加其他内容');fireEvent.click(screen.getByRole('checkbox',{name:'补充定义（第3页）'}));await settle();}
    await click('保存，稍后继续');assert.equal(calls.filter(call=>call.name==='save').length,1);const saved=calls.filter(call=>call.name==='save').at(-1)!.payload;
    assert.deepEqual(saved.confirmation.target.scope_receipt_refs,change==='sample'?{'record-a':receiptRef}:undefined);
    if(change==='sample')assert.equal(Boolean(screen.queryByText(/旧建议已失效/)),false);cleanup();calls.length=0;
  }
});
test('scope receipt rebase resets a changed target and material keeps its basis when sample metadata changes',()=>{
  const {rebaseBridgeChoices,bridgeMaterialChange}=require('./bridge-model') as typeof import('./bridge-model');
  const fixture=targetReceiptBridge(),previous=fixture.confirmation!;previous.target.sample_version_ids=['record-a','record-b'];previous.target.scope_receipt_refs={'record-a':receiptRef,'record-b':{...receiptRef,hash:'4'.repeat(64)}};
  const onlyA=clone(previous);onlyA.target.sample_version_ids=['record-a'];assert.equal(bridgeMaterialChange(previous,onlyA,fixture.material_proposal!.items),null);
  const without=clone(previous);delete without.target.scope_receipt_refs;assert.equal(bridgeMaterialChange(previous,without,fixture.material_proposal!.items),null);
  const {data,form,current}=changedC4();data.confirmation!.target.scope_receipt_refs={'record-a':receiptRef};data.suggestions=clone(data.confirmation!);data.suggestions.checkpoint_id='checkpoint-two';
  const c2=current.core_rules[0].core_answer;if(c2.key!=='C2')throw Error('fixture');c2.range+='修改范围。';assert.equal(rebaseBridgeChoices(data,form).target.scope_receipt_refs,undefined);
});
test('scope receipt ordinary preview retains the legacy response and saved target shape',async()=>{
  await mount('generate',completeBridge());await click('用这个样例看看会查哪些记录');fireEvent.click(within(screen.getByRole('dialog',{name:'这个样例会检查哪些记录'})).getByText('关闭',{selector:'button'}));await settle();await click('保存，稍后继续');
  assert.equal(stored.confirmation!.target.scope_receipt_refs,undefined);assert.equal(calls.filter(call=>call.name==='preview').length,1);assert.equal(stored.bridge_revision,0);
});

function multipleTargetSources(){
  const data=completeBridge();
  data.sources.push({id:'raw_surgery_entries',label:'首页手术相关记载（条目边界待核）',unit_label:'每条手术相关记载',target_supported:true,background_supported:false},
    {id:'pdf_diagnosis_entries',label:'上传病历中的诊断记载',unit_label:'每条诊断记载',target_supported:true,background_supported:false});
  return data;
}
test('dynamic source preference persists before understanding, clears old consent and freezes the returned source only after adoption',async()=>{
  await mount('generate',multipleTargetSources());
  const select=screen.getByRole('combobox',{name:'要检查哪类记录（可自动理解）'});
  assert.ok(within(select).getByRole('option',{name:'首页手术相关记载（条目边界待核）'}));
  assert.ok(within(select).getByRole('option',{name:'上传病历中的诊断记载'}));
  assert.equal(within(select).queryByRole('option',{name:'类别乙'}),null);
  assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));
  fireEvent.change(select,{target:{value:'raw_surgery_entries'}});await settle();
  const save=calls.find(call=>call.name==='save')!.payload;
  assert.equal(save.source_id,'raw_surgery_entries');assert.equal(save.confirmation.target.source_id,'raw_surgery_entries');
  assert.equal(save.confirmation.target.mode,null);assert.deepEqual(save.confirmation.target.sample_version_ids,[]);
  assert.equal(save.confirmation.target.scope_proposal_hash,undefined);assert.equal(save.confirmation.target.scope_receipt_refs,undefined);
  assert.equal(screen.queryByRole('button',{name:'已采用这个范围'}),null);assert.ok(screen.getByText('还没有选择样例'));
  assert.equal((screen.getByRole('button',{name:'用这个样例看看会查哪些记录'}) as HTMLButtonElement).disabled,true);
  cleanup();await mount('generate',stored);
  assert.equal((screen.getByRole('combobox',{name:'要检查哪类记录（可自动理解）'}) as HTMLSelectElement).value,'raw_surgery_entries');
  assert.equal(screen.queryByRole('button',{name:'已采用这个范围'}),null);
  await click('理解检查范围');assert.equal(calls.filter(call=>call.name==='target-suggest').at(-1)!.payload.source_id,'raw_surgery_entries');
  await click('采用这个范围');await click('保存，稍后继续');
  assert.equal(stored.confirmation!.target.source_id,'raw_surgery_entries');assert.equal(stored.confirmation!.target.mode,'author_scope');
  assert.equal(stored.confirmation!.target.scope_proposal_hash,stored.target_scope_proposal!.proposal_hash);
  assert.equal(calls.some(call=>['candidates','prepare','generate','preview'].includes(call.name)),false);
});
test('manual scope can switch a preferred source without carrying its sample or losing other edits',async()=>{
  const data=targetReceiptBridge();
  const sourceId='raw_surgery_entries';
  data.target_source_preference='source-a';
  data.sources.push({id:sourceId,label:'首页手术相关记载',unit_label:'每条手术相关记载',target_supported:true,background_supported:false});
  data.target_manual_options=[{id:sourceId,label:'首页手术相关记载',fields:{},classification_supported:false}];
  data.confirmation!.target.scope_receipt_refs={'record-a':receiptRef};
  await mount('generate',data);
  await click('更换样例');await click('使用样例甲');
  assert.equal(new URL(window.location.href).searchParams.get('bridge_record'),'record-a');
  fireEvent.click(within(screen.getByRole('group',{name:'“需处理”'})).getByRole('radio',{name:'需人工'}));
  await click('手动选择检查范围');
  const dialog=screen.getByRole('dialog',{name:'手动选择检查范围'});
  fireEvent.change(within(dialog).getByRole('combobox',{name:'记录类别'}),{target:{value:sourceId}});
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'检查这类记录中的每一条'}));
  await click('保存检查范围');
  const request=calls.filter(call=>call.name==='target-suggest').at(-1)!.payload;
  assert.equal(request.manual_scope.source_id,sourceId);
  assert.equal(Object.prototype.hasOwnProperty.call(request,'source_id'),false);
  assert.equal((screen.getByRole('combobox',{name:'要检查哪类记录（可自动理解）'}) as HTMLSelectElement).value,sourceId);
  assert.equal(new URL(window.location.href).searchParams.has('bridge_record'),false);
  assert.ok(screen.getByText('还没有选择样例'));
  assert.equal(screen.queryByRole('button',{name:'已采用这个范围'}),null);
  await click('采用这个范围');await click('保存，稍后继续');
  assert.equal(stored.confirmation!.target.source_id,sourceId);
  assert.equal(stored.confirmation!.target.mode,'author_scope');
  assert.deepEqual(stored.confirmation!.target.sample_version_ids,[]);
  assert.equal(stored.confirmation!.target.scope_receipt_refs,undefined);
  assert.equal(stored.confirmation!.material_selection,undefined);
  assert.equal(stored.confirmation!.label_categories['label-b'],'manual_required');
});
test('PDF preference retry keeps its payload and automatic understanding omits the optional source',async()=>{
  await mount('generate',multipleTargetSources());
  fireEvent.change(screen.getByRole('combobox',{name:'要检查哪类记录（可自动理解）'}),{target:{value:'pdf_diagnosis_entries'}});await settle();
  targetFailure=Error('synthetic suggestion failure');await click('理解检查范围');targetFailure=null;await click('理解检查范围');
  const requests=calls.filter(call=>call.name==='target-suggest');assert.equal(requests.length,2);
  assert.deepEqual(requests[0].payload,requests[1].payload);assert.equal(requests[0].payload.source_id,'pdf_diagnosis_entries');
  await click('采用这个范围');
  fireEvent.change(screen.getByRole('combobox',{name:'要检查哪类记录（可自动理解）'}),{target:{value:''}});await settle();
  assert.equal(stored.target_source_preference,null);assert.equal(stored.confirmation!.target.mode,null);
  await click('理解检查范围');assert.equal(Object.prototype.hasOwnProperty.call(calls.filter(call=>call.name==='target-suggest').at(-1)!.payload,'source_id'),false);
  assert.notEqual(requests[0].payload.request_id,calls.filter(call=>call.name==='target-suggest').at(-1)!.payload.request_id);
});
test('failed preference save retains the previous adopted source instead of showing an unsaved new scope',async()=>{
  await mount('generate',multipleTargetSources());saveFailure=Error('synthetic save failure');
  fireEvent.change(screen.getByRole('combobox',{name:'要检查哪类记录（可自动理解）'}),{target:{value:'pdf_diagnosis_entries'}});await settle();
  assert.equal((screen.getByRole('combobox',{name:'要检查哪类记录（可自动理解）'}) as HTMLSelectElement).value,'');
  assert.ok(screen.getByRole('button',{name:'已采用这个范围'}));assert.equal(stored.confirmation!.target.source_id,'source-a');
  assert.equal(calls.some(call=>call.name==='target-suggest'),false);
});

test('step 4 walkthrough keeps a verified category after unrelated background and saves the preview once',async()=>{
  const data=targetReceiptBridge();
  data.aspects.push({id:'aspect-c',label:'方面丙'},{id:'aspect-d',label:'方面丁'});
  const confirmation=data.confirmation!,scope=data.target_scope_proposal!,proposal=data.material_proposal!;
  scope.target_class={class_name:'作者类别甲',author_quote:scope.author_quote};
  const item={...proposal.items[0],source_ids:['source-a'],source_labels:['类别甲'],aspect_ids:data.aspects.map(a=>a.id),aspect_labels:data.aspects.map(a=>a.label)};
  data.sources.push({id:'independent-source',label:'单独的背景记录',unit_label:'每条记录',target_supported:false});
  confirmation.target.mode=null;delete confirmation.target.scope_proposal_hash;delete confirmation.material_selection;
  data.suggestions=clone(confirmation);
  materialResult={...clone(data),material_proposal:{...proposal,items:[item]}};
  data.material_proposal={...proposal,status:'not_suggested',items:[]};
  previewResult=receiptPreview(2);
  await mount('generate',data);
  const nav=screen.getByRole('navigation',{name:'生成页目录'});
  const marker=(label:string)=>within(nav).getByRole('button',{name:new RegExp(label)}).querySelector('small')!.textContent;
  const stages:unknown[]=[];
  const capture=(name:string)=>stages.push({name,scope:marker('检查哪些记录'),category:marker('要识别的类别'),
    invalid:!!screen.queryByText(/旧建议已失效/)});
  capture('打开');
  await click('采用这个范围');capture('采用检查范围');
  await click('整理类别建议');
  fireEvent.click(screen.getByRole('radio',{name:/本版使用下列建议/}));await settle();capture('采用类别');
  const background=screen.getByRole('region',{name:'还要参考哪些记录'});
  fireEvent.click(within(background).getByRole('button',{name:'修改'}));await settle();
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('checkbox',{name:'单独的背景记录'}));
  await click('保存参考背景');capture('增加无关背景');
  const preview=screen.getByRole('button',{name:'用这个样例看看会查哪些记录'}) as HTMLButtonElement;
  if(preview.disabled){console.info('STEP4UX_STATES',JSON.stringify(stages));}
  assert.equal(preview.disabled,false);
  await click('用这个样例看看会查哪些记录');
  fireEvent.click(within(screen.getByRole('dialog',{name:'这个样例会检查哪些记录'})).getByText('关闭',{selector:'button'}));
  await settle();capture('查看样例');
  await click('确认并生成第 1 版');
  console.info('STEP4UX_STATES',JSON.stringify(stages));
  assert.equal(calls.filter(c=>c.name==='material-suggest').length,1);
  assert.equal(calls.filter(c=>c.name==='preview').length,1);
  assert.equal(calls.filter(c=>c.name==='generate').length,1);
  const save=calls.filter(c=>c.name==='save').at(-1)!.payload;
  assert.ok(save.confirmation.background_source_ids.includes('independent-source'));
  assert.deepEqual(save.confirmation.target.scope_receipt_refs,{'record-a':receiptRef});
  assert.deepEqual(save.confirmation.material_selection,{proposal_hash:proposal.proposal_hash,selected_ids:[item.id]});
  assert.deepEqual(stages,[
    {name:'打开',scope:'待选择',category:'已备好',invalid:false},
    {name:'采用检查范围',scope:'范围已采用 · 待核对类别',category:'待选择',invalid:false},
    {name:'采用类别',scope:'范围已采用 · 待看样例',category:'已备好',invalid:false},
    {name:'增加无关背景',scope:'范围已采用 · 待看样例',category:'已备好',invalid:false},
    {name:'查看样例',scope:'已备好',category:'已备好',invalid:false},
  ]);
});

test('editing background after inspecting a sample preserves the adopted scope and offers a fresh preview',async()=>{
  const data=targetReceiptBridge(),scope=data.target_scope_proposal!;
  scope.target_class={class_name:'作者类别甲',author_quote:scope.author_quote};
  data.confirmation!.target.scope_receipt_refs={'record-a':receiptRef};
  data.sources.push({id:'independent-source',label:'另一个背景记录',unit_label:'每条记录',target_supported:false});
  previewResult=receiptPreview();
  await mount('generate',data);
  const background=screen.getByRole('region',{name:'还要参考哪些记录'});
  fireEvent.click(within(background).getByRole('button',{name:'修改'}));await settle();
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('checkbox',{name:'另一个背景记录'}));await click('保存参考背景');
  assert.ok(screen.getByText('参考背景已更新，已采用的范围保持。请用样例核对更新后的背景。'));
  assert.equal(screen.queryByText(/旧建议已失效/),null);
  await click('用这个样例看看会查哪些记录');
  assert.equal(calls.find(c=>c.name==='preview')!.payload.confirmation.target.scope_receipt_refs,undefined);
  fireEvent.click(within(screen.getByRole('dialog',{name:'这个样例会检查哪些记录'})).getByText('关闭',{selector:'button'}));await settle();
  await click('保存，稍后继续');
  assert.deepEqual(stored.confirmation!.material_selection,data.confirmation!.material_selection);
  assert.equal(stored.confirmation!.target.scope_proposal_hash,scope.proposal_hash);
  assert.equal(calls.filter(c=>c.name==='material-suggest').length,0);
});

test('choosing original PDF surgery and anesthesia documents is saved with its own aspect column',async()=>{
  const data=completeBridge();
  data.sources[0]={...data.sources[0],source_kind:'pdf'};
  data.narrative_scope!.pdf_document_types=['入院记录','日常病程记录','手术记录','麻醉记录','麻醉小结'];
  await mount('generate',data);
  await click('修改方面甲相关记载');
  const dialog=screen.getByRole('dialog',{name:'修改病程栏目'});
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'手术记录'}));
  fireEvent.click(within(dialog).getByRole('checkbox',{name:'麻醉记录'}));
  await click('保存栏目');
  assert.ok(screen.getByText('所用文书：入院记录、日常病程记录、手术记录、麻醉记录'));
  await click('确认并生成第 1 版');
  const saved=calls.filter(c=>c.name==='save').at(-1)!.payload.confirmation;
  assert.deepEqual(saved.columns[0].document_types,['入院记录','日常病程记录','手术记录','麻醉记录']);
  assert.deepEqual(saved.columns[0].aspect_ids,['aspect-a']);
  assert.ok(calls.some(c=>c.name==='generate'));
});

test('changing a column title or result wording after preview only sends the author back to inspect the sample',async()=>{
  for(const edit of ['column','label'] as const){
    const data=targetReceiptBridge(),scope=data.target_scope_proposal!;
    scope.target_class={class_name:'作者类别甲',author_quote:scope.author_quote};
    data.confirmation!.target.scope_receipt_refs={'record-a':receiptRef};
    await mount('generate',data);
    if(edit==='column'){
      await click('修改方面甲相关记载');
      fireEvent.change(screen.getByRole('textbox',{name:'栏目名称'}),{target:{value:'方面甲相关补充记载'}});
      await click('保存栏目');
    }else{
      fireEvent.click(within(screen.getByRole('group',{name:'“符合”'})).getByRole('radio',{name:'需人工'}));await settle();
    }
    const target=screen.getByRole('region',{name:'检查哪些记录'});
    assert.ok(within(target).getByText('范围已采用 · 待看样例'));
    assert.ok(within(target).getByText(edit==='column'?'栏目已更新。已采用的范围保持，请再查看样例。':'结果用词归类已更新。已采用的范围保持，请再查看样例。'));
    assert.ok(within(target).getByRole('button',{name:'用这个样例看看会查哪些记录'}));
    assert.equal(screen.queryByText(/旧建议已失效/),null);
    assert.equal(calls.some(c=>c.name==='material-suggest'||c.name==='preview'),false);
    cleanup();calls.length=0;
  }
});
