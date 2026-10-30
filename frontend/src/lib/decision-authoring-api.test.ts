import assert from 'node:assert/strict';
import {test} from 'node:test';
import {importDecisionPackage,waitForDecisionPackage,setDecisionQuestionAnswer,skipDecisionQuestion,
  saveDecisionRules,confirmDecisionRules,calculateDecisionRules,getDecisionPublishGate,ApiRequestError,type DecisionRules} from './api';

test('package import, waiting and deterministic rules endpoints bind revisions and encode IDs',async()=>{
  const original=globalThis.fetch,calls:{url:string;init:RequestInit}[]=[];
  globalThis.fetch=async(url,init={})=>{calls.push({url:String(url),init});return new Response(JSON.stringify({success:true,data:{}}),{status:200});};
  try {
    const rules={schema_version:'decision/v1'} as DecisionRules;
    const pack={...rules,metadata:{source_hash:'optional',tool_version:'test'}};
    await importDecisionPackage('a/b',3,pack,true);
    await waitForDecisionPackage('a/b',3);
    await setDecisionQuestionAnswer('a/b',3,'q/1','已对照规则确认');
    await skipDecisionQuestion('a/b',3,'q/1');
    await saveDecisionRules('a/b',3,rules,[]);
    await confirmDecisionRules('a/b',3,'a'.repeat(64));
    await calculateDecisionRules('a/b',3,rules,{score:{status:'incomplete'}});
    await getDecisionPublishGate('s/x','v/x');
    assert.equal(calls.length,8);
    for(const call of calls.slice(0,7)) {
      assert.ok(call.url.includes('/forms/a%2Fb/decision'));
      assert.equal(JSON.parse(String(call.init.body)).expected_revision,3);
    }
    assert.deepEqual(JSON.parse(String(calls[0].init.body)),{expected_revision:3,package:pack,confirmed_replace:true});
    assert.ok(calls[0].url.endsWith('/import'));assert.ok(calls[1].url.endsWith('/wait'));
    assert.ok(calls[2].url.endsWith('/questions/q%2F1'));assert.equal(calls[2].init.method,'PUT');
    assert.equal(calls[7].init.cache,'no-store');
  }finally{globalThis.fetch=original;}
});
test('a revision conflict is surfaced once without retrying package import',async()=>{
  const original=globalThis.fetch;let count=0;
  globalThis.fetch=async()=>{count++;return new Response(JSON.stringify({detail:'草稿已修改'}),{status:409});};
  try {await assert.rejects(importDecisionPackage('d',3,{}),(error:unknown)=>error instanceof ApiRequestError && error.status===409);assert.equal(count,1);}
  finally{globalThis.fetch=original;}
});

test('rule review, snapshots and comparisons carry the revision/version and encode IDs',async()=>{
  const {getDecisionTrialData,reviewDecisionTrial,saveDecisionExample,recomputeDecisionExamples,acceptDecisionExample}=await import('./api');
  const original=globalThis.fetch,calls:{url:string;init:RequestInit}[]=[];
  globalThis.fetch=async(url,init={})=>{calls.push({url:String(url),init});return new Response(JSON.stringify({success:true,data:{}}),{status:200,headers:{'content-type':'application/json'}});};
  const context={expected_revision:4,version_id:'version-1'};
  try{
    await getDecisionTrialData('a/b',context);await reviewDecisionTrial('a/b','r/1',{...context,action:'complete'});
    await reviewDecisionTrial('a/b','r/1',{...context,action:'feedback',rule_id:'score',kind:'standard',text:'标准不对'});
    await saveDecisionExample('a/b','r/1',{...context,label:'材料',conclusion:'甲级',calculations:{score:94}});
    await recomputeDecisionExamples('a/b',context);await acceptDecisionExample('a/b','e/1',{...context,expected_rules_hash:'a'.repeat(64)});
    assert.equal(calls.length,6);for(const call of calls){const body=JSON.parse(String(call.init.body));assert.equal(body.expected_revision,4);assert.equal(body.version_id,'version-1');assert.equal(call.init.method,'POST');assert.ok(call.url.includes('/forms/a%2Fb/decision/'));}
    assert.ok(calls[1].url.endsWith('/trials/r%2F1/review'));assert.ok(calls[3].url.endsWith('/trials/r%2F1/example'));assert.ok(calls[5].url.endsWith('/examples/e%2F1/accept'));
  }finally{globalThis.fetch=original;}
});


test('chapter review saves exact revision and chapter hash and preserves Chinese chapter names',async()=>{
  const {reviewDecisionChapter}=await import('./api');const original=globalThis.fetch;
  let sent:{url:string;init:RequestInit}|undefined;
  globalThis.fetch=async(url,init={})=>{sent={url:String(url),init};return new Response(JSON.stringify({success:true,data:{revision:8}}),{status:200});};
  try {
    await reviewDecisionChapter('a/b',7,'需要核对的资料','b'.repeat(64),true);
    assert.ok(sent?.url.endsWith('/forms/a%2Fb/decision/chapter-review'));
    assert.equal(sent?.init.method,'PUT');
    assert.deepEqual(JSON.parse(String(sent?.init.body)),{expected_revision:7,chapter_id:'需要核对的资料',content_hash:'b'.repeat(64),reviewed:true});
  }finally{globalThis.fetch=original;}
});


test('PR6 condition and comparison APIs send full input and revisions, and package download surfaces conflicts',async()=>{
  const {getTrialConditions,compareDecisionTrial,previewRuleRequest,downloadRuleRequest}=await import('./api');
  const original=globalThis.fetch,calls:{url:string;init:RequestInit}[]=[];
  globalThis.fetch=async(url,init={})=>{calls.push({url:String(url),init});return new Response(JSON.stringify({success:true,data:{}}),{status:200});};
  const context={expected_revision:4,version_id:'version-1'};
  try{
    await getTrialConditions('a/b',{...context,inputs:{cost:0,flag:false,indication:'中文适应证',nested:{a:1}},input_files:['f1']});
    await compareDecisionTrial('a/b','r/1',context);await previewRuleRequest('a/b',4);
    assert.deepEqual(JSON.parse(String(calls[0].init.body)).inputs,{cost:0,flag:false,indication:'中文适应证',nested:{a:1}});
    assert.ok(calls[1].url.endsWith('/trials/r%2F1/comparison'));assert.ok(calls[2].url.endsWith('/request-package/preview'));
    globalThis.fetch=async()=>new Response(JSON.stringify({detail:'内容刚有修改，请按最新内容重新整理'}),{status:409});
    await assert.rejects(downloadRuleRequest('a/b',{expected_revision:4,files:[],standards:[],privacy_confirmed:true}),
      (e:unknown)=>e instanceof ApiRequestError && e.status===409 && e.detail==='内容刚有修改，请按最新内容重新整理');
  }finally{globalThis.fetch=original;}
});
