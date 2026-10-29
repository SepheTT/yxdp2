import assert from 'node:assert/strict';
import {test} from 'node:test';
import {identifyDecisionRules,draftDecisionRules,proposeDecisionChange,cancelDecisionProposal,answerDecisionRule,skipDecisionQuestion,
  saveDecisionRules,confirmDecisionRules,calculateDecisionRules,getDecisionPublishGate,ApiRequestError,type DecisionRules} from './api';

test('all rules endpoints preserve the exact form revision and encode route identifiers',async()=>{
  const original=globalThis.fetch,calls:{url:string;init:RequestInit}[]=[];
  globalThis.fetch=async(url,init={})=>{calls.push({url:String(url),init});return new Response(JSON.stringify({success:true,data:{status:'done'},error:null}),{status:200,headers:{'content-type':'application/json'}});};
  try {
    const rules={schema_version:'decision/v1'} as DecisionRules;
    await identifyDecisionRules('a/b',3);
    await draftDecisionRules('a/b',3,{source:'text',text:'本院标准',retry_failed:true});
    await proposeDecisionChange('a/b',3,'safety','缺资料待人工判断');
    await answerDecisionRule('a/b',3,'q/1','资料不足时待人工判断');
    await skipDecisionQuestion('a/b',3,'q/1');
    await saveDecisionRules('a/b',3,rules,[]);
    await confirmDecisionRules('a/b',3,'a'.repeat(64));
    await calculateDecisionRules('a/b',3,rules,{score:{status:'incomplete'}});
    await getDecisionPublishGate('s/x','v/x');
    assert.equal(calls.length,9);
    assert.equal(JSON.parse(String(calls[1].init.body)).retry_failed,true);
    for(const call of calls.slice(0,8)) {
      assert.ok(call.url.includes('/forms/a%2Fb/decision'));
      assert.equal(JSON.parse(String(call.init.body)).expected_revision,3);
    }
    assert.ok(calls[3].url.endsWith('/questions/q%2F1/answer'));
    assert.equal(calls[4].init.method,'PUT');assert.equal(calls[5].init.method,'PUT');
    assert.equal(calls[8].init.cache,'no-store');assert.ok(calls[8].url.endsWith('/s%2Fx/versions/v%2Fx/decision/publish-gate'));
  }finally{globalThis.fetch=original;}
});
test('a revision conflict is surfaced without retrying or mutating the author instruction',async()=>{
  const original=globalThis.fetch;let count=0;
  globalThis.fetch=async()=>{count++;return new Response(JSON.stringify({detail:'内容刚有修改，请按最新内容重新整理'}),{status:409});};
  const text='  缺资料待人工判断  ';
  try {await assert.rejects(proposeDecisionChange('d',3,'safety',text),(error:unknown)=>error instanceof ApiRequestError && error.status===409);assert.equal(count,1);assert.equal(text,'  缺资料待人工判断  ');}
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


test('cancel decision suggestion carries revision to the persisted cancellation endpoint',async()=>{
  const original=globalThis.fetch;let request:{url:string;init:RequestInit}|undefined;
  globalThis.fetch=async(url,init={})=>{request={url:String(url),init};return new Response(JSON.stringify({success:true,data:{revision:4,assist:{}}}),{status:200});};
  try {
    const result=await cancelDecisionProposal('a/b',4);
    assert.ok(request?.url.endsWith('/forms/a%2Fb/decision/proposal/cancel'));
    assert.equal(request?.init.method,'POST');assert.deepEqual(JSON.parse(String(request?.init.body)),{expected_revision:4});
    assert.equal(result.revision,4);assert.deepEqual(result.assist,{});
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
