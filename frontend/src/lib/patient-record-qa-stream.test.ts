import assert from 'node:assert/strict';
import { sendPatientRecordOperation, getPatientRecordRun, cancelPatientRecordRun } from './patient-record-chat';
async function main(){
  const requests:Array<{url:string;body:Record<string,unknown>}> = [];const seen:string[]=[];
  const text='2:'+JSON.stringify([{type:'patient_record_progress',qa_run_id:'r',message_id:'m',step:1,label:'展开',calls:1}])+'\n2:'+JSON.stringify([{type:'patient_record_result',message_id:'m',content:'已核对',result:{qa_run_id:'r',facts:[]}}])+'\nd:{"finishReason":"stop"}\n';
  const bytes=new TextEncoder().encode(text);
  globalThis.fetch=async(input,init)=>{
    requests.push({url:String(input),body:JSON.parse(String(init?.body||'{}'))});
    if(init?.method==='POST'&&String(input).endsWith('/messages'))return new Response(new ReadableStream({start(controller){
      for(let i=0;i<bytes.length;i+=7)controller.enqueue(bytes.slice(i,i+7));controller.close();
    }}));
    return new Response(JSON.stringify({status:'complete'}));
  };
  const answer=await sendPatientRecordOperation('session','问题',undefined,{revision:3,focus:['重点'],clientMessageId:'fixed',onProgress:p=>seen.push(p.label)});
  assert.deepEqual(seen,['展开']);assert.equal(answer.message_id,'m');
  assert.equal(requests[0].body.client_message_id,'fixed');assert.equal(requests[0].body.patient_record_binding_revision,3);
  assert.deepEqual(requests[0].body.patient_record_focus,['重点']);
  await getPatientRecordRun('session','r');await cancelPatientRecordRun('session','r');
  assert.ok(requests[1].url.endsWith('/runs/r'));assert.ok(requests[2].url.endsWith('/runs/r/cancel'));
  globalThis.fetch=async()=>new Response('2:'+JSON.stringify([{type:'patient_record_progress',qa_run_id:'r'}])+'\n');
  await assert.rejects(sendPatientRecordOperation('s','问题',undefined,{revision:1,focus:[],clientMessageId:'fixed',onProgress:()=>{}}),/连接已中断/);
  console.log('PatientRecord QA stream: 8 assertions passed');
}
void main();
