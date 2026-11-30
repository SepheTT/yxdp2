import assert from 'node:assert/strict';
import {test} from 'node:test';
import {previewAuthoringBridge,ApiRequestError,type SaveAuthoringBridgeRequest} from './api';
import {bridge,completeBridge,materialBridge,generated,detail} from '@/components/skill-studio/authoring-v3/bridge-fixtures.test-support';
import {bridgeError} from '@/components/skill-studio/authoring-v3/bridge-model';
async function transport(body:unknown,status:number,fn:(calls:{url:string;init:RequestInit}[])=>Promise<void>){const previous=globalThis.fetch,calls:{url:string;init:RequestInit}[]=[];globalThis.fetch=async(url,init={})=>{calls.push({url:String(url),init});return new Response(JSON.stringify(body),{status,headers:{'content-type':'application/json'}});};try{await fn(calls);}finally{globalThis.fetch=previous;}}
test('material errors preserve every host item beyond 240 characters without displaying technical values',()=>{
  const issues=Array.from({length:12},(_,i)=>({item:i+1,field:['items',i,'source_ids'],reason_code:'source_not_available',message:'参考记录未从本次可选范围中完整选择，请重新整理。'}));
  const error=new ApiRequestError(502,'failed','bridge_material_suggestion_failed',undefined,{issues,model_calls_used:2,message:'raw private-document-uuid source_lookup'});
  const text=bridgeError(error);assert.ok(text.length>240);assert.ok(text.includes('第 12 项'));assert.ok(text.includes(issues[0].message));
  assert.equal(/source_ids|source_lookup|private-document|reason_code/.test(text),false);
  const invalid=structuredClone(issues);invalid[0].message='原始病历 private-document-uuid';
  const rejected=bridgeError(new ApiRequestError(502,'failed','bridge_material_suggestion_failed',undefined,{issues:invalid,model_calls_used:2}));
  assert.equal(/private-document|原始病历/.test(rejected),false);
});
test('manual zero-guide errors identify the affected field without asking for guide pages',()=>{
  const detail={message:'请核对类别原话、检查方面、记录和资料出处。',issues:[{
    item:1,field:['items',0,'source_ids'],reason_code:'source_binding_mismatch',message:'参考记录未从本次可选范围中完整选择，请重新整理。',
  }]};
  const error=new ApiRequestError(422,'failed','bridge_manual_material_invalid',undefined,detail);
  assert.equal(bridgeError(error,'drug_label'),'所选记录的说明书核实方式不同，请只选一种记录类别。');
  assert.equal(bridgeError(error),detail.message);
});
test('deterministic material suggestion failure can explain an unmatched author quote',()=>{
  const error=new ApiRequestError(502,'failed','bridge_material_suggestion_failed',undefined,{model_calls_used:0,issues:[{
    item:null,field:['quote'],reason_code:'author_quote_invalid',message:'引用的作者原句无法逐字唯一对应，请重新整理。',
  }]});
  const text=bridgeError(error);
  assert.match(text,/引用的作者原句无法逐字唯一对应/);
  assert.doesNotMatch(text,/助手|author_quote_invalid/);
});
test('F5 preview is a read-only request using author confirmation and current form revision',async()=>{const confirmation=completeBridge().confirmation!;await transport({success:true,data:{object_count:2,check_count:2,item_count:4}},200,async calls=>{await previewAuthoringBridge('draft',{expected_revision:7,confirmation});assert.equal(calls[0].init.method,'POST');assert.match(calls[0].url,/\/bridge\/preview$/);assert.deepEqual(JSON.parse(String(calls[0].init.body)),{expected_revision:7,confirmation});});});
test('F5 preview serializes the independent sample pointer without shrinking global name evidence',async()=>{
  const confirmation=completeBridge().confirmation!;confirmation.target={source_id:'source-a',mode:'exact_names',exact_names:['名称甲','名称乙'],sample_version_ids:['sample-a','sample-b']};
  const payload={expected_revision:7,confirmation,sample_version_id:'sample-b'};
  await transport({success:true,data:{object_count:0,check_count:2,item_count:0,objects:[]}},200,async calls=>{
    assert.equal((await previewAuthoringBridge('draft',payload)).object_count,0);
    assert.deepEqual(JSON.parse(String(calls[0].init.body)),payload);assert.deepEqual(confirmation.target.sample_version_ids,['sample-a','sample-b']);
  });
});
test('F4 synthetic successful, partial and wholly unfinished payloads preserve completion separately from outer status',()=>{for(const mode of ['success','partial','not_completed'] as const){const result=detail(mode);assert.equal(result.status,'success');assert.equal(result.output_object!.completion.status,mode==='success'?'complete':mode);assert.equal(result.output_object!.completion.expected_pairs,result.output_object!.items.length);}});

test('new complete checkpoint retains only unchanged author label mappings; changing one meaning reopens that word alone',async()=>{
  const {rebaseBridgeChoices}=await import('@/components/skill-studio/authoring-v3/bridge-model');
  const {draft,clone}=await import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const data=completeBridge(),form=draft();data.confirmation_current=false;data.suggestions.checkpoint_id='checkpoint-two';
  const old={checkpoint_id:'checkpoint-one',source_revision:7,created_at:'2026-11-09',valid:false,core_rules:[{key:'C10' as const,core_answer:{key:'C10' as const,advanced_question_ids:[],labels:clone(data.labels),limit:'范围不变'}}]};
  const current=clone(old);current.checkpoint_id='checkpoint-two';current.valid=true;current.core_rules[0].core_answer.labels[1].meaning='作者改变了这个词的含义';form.authoring_checkpoints=[old,current];form.authoring_checkpoint=current;
  const choices=rebaseBridgeChoices(data,form);assert.equal(choices.checkpoint_id,'checkpoint-two');assert.equal(choices.label_categories['label-a'],'no_concern');assert.equal(choices.label_categories['label-c'],'manual_required');assert.equal(choices.label_categories['label-b'],undefined);
});
test('explicitly empty narrative columns stay empty when the author changes unrelated requirements',async()=>{
  const {rebaseBridgeChoices}=await import('@/components/skill-studio/authoring-v3/bridge-model');const {draft,clone}=await import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const data=completeBridge(),form=draft();data.confirmation!.columns=[];data.confirmation_current=false;data.suggestions.checkpoint_id='checkpoint-two';
  const old={checkpoint_id:'checkpoint-one',source_revision:7,created_at:'2026-11-09',valid:false,core_rules:[]};const current={...clone(old),checkpoint_id:'checkpoint-two',valid:true};form.authoring_checkpoints=[old,current];form.authoring_checkpoint=current;
  assert.deepEqual(rebaseBridgeChoices(data,form).columns,[]);
});

test('changing one aspect re-proposes only its column and retains author edits for the unaffected aspect',async()=>{
  const {rebaseBridgeChoices}=await import('@/components/skill-studio/authoring-v3/bridge-model');const {draft,clone}=await import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const {blankCore}=await import('@/lib/authoring-light');const data=completeBridge(),form=draft();data.confirmation_current=false;data.suggestions.checkpoint_id='checkpoint-two';
  data.confirmation!.columns=[{id:'shared-column',title:'作者改过的栏目',purpose:'作者写下的整理用途',aspect_ids:['aspect-a','aspect-b']}];
  const aspects=blankCore('C1'),standards=blankCore('C3');if(aspects.key!=='C1'||standards.key!=='C3')throw Error('fixture');aspects.aspects=clone(data.aspects);standards.standards=data.aspects.map(a=>({aspect_id:a.id,mode:'own',parts:[],file_ids:[],method:'作者原标准',note:''}));
  const old={checkpoint_id:'checkpoint-one',source_revision:7,created_at:'2026-11-09',valid:false,core_rules:[{key:'C1' as const,core_answer:aspects},{key:'C3' as const,core_answer:standards},{key:'C4' as const,core_answer:blankCore('C4')}]};
  const current=clone(old);current.checkpoint_id='checkpoint-two';const changed=current.core_rules[1].core_answer;if(changed.key==='C3')changed.standards[0].method='作者修改了方面甲的标准';form.authoring_checkpoints=[old,current];form.authoring_checkpoint=current;
  const result=rebaseBridgeChoices(data,form);assert.equal(result.columns!.find(c=>c.id==='shared-column')?.title,'作者改过的栏目');assert.deepEqual(result.columns!.find(c=>c.id==='shared-column')?.aspect_ids,['aspect-b']);assert.ok(result.columns!.some(c=>c.aspect_ids.includes('aspect-a')&&c.title==='方面甲相关记载'));
});


test('new proposals are not adopted on read and old all or exact names are never rebased as new author confirmation',async()=>{
  const {rebaseBridgeChoices,bridgeMissing}=await import('@/components/skill-studio/authoring-v3/bridge-model');const {draft,scopeBridge}=await import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const proposed=scopeBridge();assert.equal(rebaseBridgeChoices(proposed,draft()).target.mode,null);
  for(const mode of ['all','exact_names'] as const){const data=completeBridge();data.confirmation!.target.mode=mode;data.confirmation!.target.exact_names=['旧名'];data.confirmation_current=false;const value=rebaseBridgeChoices(data,draft());assert.equal(value.target.mode,null);assert.deepEqual(value.target.exact_names,[]);assert.equal(bridgeMissing(data,value).some(e=>e.section==='target'),true);}
});
test('C2 changes and proposal identity changes reopen the range while unchanged anchored scope can survive unrelated edits',async()=>{
  const {rebaseBridgeChoices}=await import('@/components/skill-studio/authoring-v3/bridge-model');const {draft,clone}=await import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const data=completeBridge(),form=draft();data.confirmation_current=false;data.suggestions.checkpoint_id='checkpoint-two';
  const old={checkpoint_id:'checkpoint-one',source_revision:7,created_at:'2026-11-09',valid:false,core_rules:[{key:'C2' as const,core_answer:{key:'C2' as const,advanced_question_ids:[],range:'作者范围',unit:'每条记录',note:''}}]};const current=clone(old);current.checkpoint_id='checkpoint-two';current.valid=true;form.authoring_checkpoints=[old,current];form.authoring_checkpoint=current;
  assert.equal(rebaseBridgeChoices(data,form).target.mode,'author_scope');
  current.core_rules[0].core_answer.range='作者修改范围';assert.equal(rebaseBridgeChoices(data,form).target.mode,null);
  current.core_rules[0].core_answer.range='作者范围';data.target_scope_proposal!.proposal_hash='c'.repeat(64);assert.equal(rebaseBridgeChoices(data,form).target.mode,null);
});
