import assert from 'node:assert/strict';
import {test} from 'node:test';
import {identifyDecisionRules,draftDecisionRules,proposeDecisionChange,answerDecisionRule,skipDecisionQuestion,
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
