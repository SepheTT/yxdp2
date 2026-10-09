import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('',{url:'http://127.0.0.1/'});
Object.assign(globalThis,{window:dom.window,localStorage:dom.window.localStorage});
const {runContentGeneralValidation,runContentWorkflowValidation,prepareContentGeneralBatch}=require('./api');
let mode='success';let started=0;let polled=0;let payload:any;const ids:string[]=[];
globalThis.fetch=async(url:any,init:any)=>{
  if(String(url).endsWith('/prepare-batch')) return new Response(JSON.stringify({success:true,data:{status:'validation_required'}}));
  if(String(url).includes('preview-stream')) {
    started++;payload=JSON.parse(init.body);
    const body=mode==='stuck-stream'?new ReadableStream({start(){}}):new ReadableStream({start(c){c.close();}});
    return new Response(body,{status:200,headers:mode==='no-id'?{}:{'X-Run-Id':'target-run'}});
  }
  polled++;return new Response(JSON.stringify({success:true,data:{status:mode==='failed'?'failed':mode==='pending'?'running':'success',error_text:mode==='failed'?'原证据校验未通过':null}}));
};
afterEach(()=>{mode='success';started=0;polled=0;payload=null;ids.length=0;});
test('single uses exact version, user inputs and target files without route/budget overrides',async()=>{
  assert.equal(await runContentGeneralValidation('s','v',{input:' 原文\n '},{inputFiles:['file'],onRunId:(id:string)=>ids.push(id)}),'target-run');
  assert.deepEqual(payload,{inputs:{input:' 原文\n '},input_files:['file'],runtime_options:{}});assert.deepEqual(ids,['target-run']);
});
test('stuck stream does not block persisted proof or lose run ID',async()=>{
  mode='stuck-stream';assert.equal(await runContentGeneralValidation('s','v',{input:'材料'},{onRunId:(id:string)=>ids.push(id)}),'target-run');assert.equal(polled,1);
});
test('missing run ID and persisted failure cannot become proof',async()=>{
  mode='no-id';await assert.rejects(runContentGeneralValidation('s','v',{input:'材料'}),/运行编号/);
  mode='failed';await assert.rejects(runContentGeneralValidation('s','v',{input:'材料'}),/原证据校验未通过/);
});
test('timeout preserves ID; retry polls that ID without a second POST',async()=>{
  mode='pending';await assert.rejects(runContentGeneralValidation('s','v',{input:'材料'},{timeoutMs:0,onRunId:(id:string)=>ids.push(id)}),/不会重新试跑/);
  assert.equal(ids[0],'target-run');mode='success';await runContentGeneralValidation('s','v',{}, {runId:ids[0]});assert.equal(started,1);
});
test('workflow accepts prepared file and mapping; cancellation only stops waiting',async()=>{
  await runContentWorkflowValidation('batch','pin',{file:'target-file',mapping:'{"group_key_field":"编号"}'},{inputFiles:['target-file']});
  assert.deepEqual(payload.input_files,['target-file']);const controller=new AbortController();controller.abort();
  await assert.rejects(runContentGeneralValidation('batch','pin',{}, {runId:'existing',signal:controller.signal}),/已停止等待/);assert.equal(started,1);
});
test('batch preparation uses existing official deployment endpoint',async()=>{
  assert.equal((await prepareContentGeneralBatch('deployment')).status,'validation_required');
});
