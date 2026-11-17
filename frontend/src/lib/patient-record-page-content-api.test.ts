import assert from 'node:assert/strict';
import {test} from 'node:test';
import {getPatientRecordPageContent} from './api';

async function withReads(run:(calls:{url:URL;init:RequestInit}[])=>Promise<void>) {
  const previous=globalThis.fetch;
  const calls:{url:URL;init:RequestInit}[]=[];
  globalThis.fetch=async(input,init={})=>{
    calls.push({url:new URL(String(input),'http://test'),init});
    return new Response(JSON.stringify({success:true,data:{units:[]}}),{status:200,headers:{'content-type':'application/json'}});
  };
  try{await run(calls);}finally{globalThis.fetch=previous;}
}

test('page content keeps omitted and explicit reading view URLs compatible', async()=>{
  await withReads(async calls=>{
    await getPatientRecordPageContent('v/1',26);
    await getPatientRecordPageContent('v/1',26,'frozen/parse');
    await getPatientRecordPageContent('v/1',26,'frozen/parse','reading');
    assert.equal(calls.length,3);
    for(const call of calls){
      assert.ok(call.url.pathname.endsWith('/versions/v%2F1/pages/26/content'));
      assert.equal(call.url.searchParams.has('view'),false);
    }
    assert.equal(calls[0].url.search,'');
    assert.equal(calls[1].url.searchParams.get('parse_run_id'),'frozen/parse');
    assert.equal(calls[2].url.search,calls[1].url.search);
  });
});

test('citation page content requests all units and keeps the frozen parse', async()=>{
  await withReads(async calls=>{
    await getPatientRecordPageContent('v/1',26,'frozen/parse','all');
    await getPatientRecordPageContent('v/1',26,undefined,'all');
    assert.equal(calls.length,2);
    assert.equal(calls[0].url.searchParams.get('parse_run_id'),'frozen/parse');
    assert.equal(calls[0].url.searchParams.get('view'),'all');
    assert.equal(calls[1].url.searchParams.get('view'),'all');
    assert.equal(calls[1].url.searchParams.has('parse_run_id'),false);
  });
});
