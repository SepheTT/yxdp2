import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
// Event types/order replay the sanitized local API capture. Clinical text is synthetic.
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event','localStorage','sessionStorage'] as const)
 Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const router={push:()=>{}};mock('next/navigation',{useRouter:()=>router});
const actual=require('@/lib/patient-record-chat') as typeof import('@/lib/patient-record-chat');
let blockHistory=false;let history:any[]=[];let polls=0;let reads=0;let pendingPoll:((state:any)=>void)|null=null;
const answer={kind:'patient_record_qa',engine:'source_qa',status:'partial',qa_run_id:'r',version_id:'v',binding_revision:1,answer_body:'合成回答 [S1]',answer_segments:[{segment_id:'segment-1',text:'合成回答 [S1]'}]};
mock('@/lib/patient-record-chat',{...actual,
 getPatientRecordBinding:async()=>({revision:1,encounter_id:'e',version_id:'v',latest_version_id:'v',upload_sequence:1,status:'active',source_kind:'mda_medcase'}),
 getPatientRecordMessages:async()=>{reads++;if(blockHistory)return new Promise(()=>{});return {items:[...history]};},
 getPatientRecordRun:async()=>{polls++;return new Promise(resolve=>{pendingPoll=resolve;});},
});
const api=require('@/lib/api');mock('@/lib/api',{...api,refreshPatientRecordBeforeRun:async()=>({status:'fresh',version_id:'v'})});
let controller:ReadableStreamDefaultController<Uint8Array>;let cancelled=false;
const requestedBodies: {patient_record_focus?: string[]}[] = [];
const encoder=new TextEncoder();
globalThis.fetch=async(_url, init)=>{
 requestedBodies.push(JSON.parse(String(init?.body || '{}')));
 return new Response(new ReadableStream<Uint8Array>({start(c){controller=c;},cancel(){cancelled=true;}}));
};
function emit(part:unknown){controller.enqueue(encoder.encode('2:'+JSON.stringify([part])+'\n'));}
async function main(){
 const {render,screen,fireEvent,waitFor,act,cleanup}=await import('@testing-library/react');
 const {PatientRecordChat}=await import('./PatientRecordChat');
 const view=render(<PatientRecordChat sessionId="synthetic"/>);
 await screen.findByRole('button',{name:'发送'});
 const terms=Array.from({length:25},(_,i)=>`测试词${i+1}`);
 const search=screen.getByLabelText('在病历里找词');
 fireEvent.change(search,{target:{value:terms.join('，')}});
 fireEvent.click(screen.getByRole('button',{name:'搜索'}));
 assert.match(screen.getByRole('alert').textContent || '',/一次最多搜索 24 个词/);
 assert.equal(requestedBodies.length,0);
 const focus=screen.getByLabelText('希望重点查看的内容');
 fireEvent.change(focus,{target:{value:terms.join(',')}});
 fireEvent.change(screen.getByLabelText('病历问题'),{target:{value:'合成问题'}});
 fireEvent.click(screen.getByRole('button',{name:'发送'}));
 assert.match(screen.getByRole('alert').textContent || '',/一次最多填写 24 个关注点/);
 assert.equal(requestedBodies.length,0);
 assert.equal((screen.getByLabelText('病历问题') as HTMLInputElement).value,'合成问题');
 fireEvent.change(focus,{target:{value:terms.slice(0,24).join('， ,')}});
 fireEvent.click(screen.getByRole('button',{name:'发送'}));
 // Before binding check, preflight or backend acceptance resolves.
 assert.ok(screen.getByText('你：合成问题'));
 await waitFor(()=>assert.ok(controller!));
 assert.deepEqual(requestedBodies[0]?.patient_record_focus,terms.slice(0,24));
 await act(async()=>emit({type:'patient_record_progress',qa_run_id:'r',message_id:'a',step:1,label:'校验来源与准备发布',calls:2,read_count:3}));
 assert.match(screen.getByRole('status').textContent || '',/核对引用是否出自这份病历 · 已读 3 处原文/);
 assert.equal(screen.queryByText(/已调用|展开 →/),null);
 assert.ok(screen.getByRole('button',{name:'取消本次问答'}));
 // Poll begins while stream is running; its cached running response arrives AFTER terminal result.
 await waitFor(()=>assert.equal(polls,1),{timeout:3000});
 history=[{message_id:'u',role:'user',content:'合成问题'},{message_id:'a',role:'assistant',content:'合成回答',result:answer}];
 blockHistory=true;
 await act(async()=>emit({type:'patient_record_result',qa_run_id:'r',message_id:'a',content:'合成回答',result:answer}));
 await waitFor(()=>assert.ok(screen.getByText(/合成回答/)));
 assert.equal(screen.queryByRole('button',{name:'取消本次问答'}),null);
 assert.equal((screen.getByRole('button',{name:'发送'}) as HTMLButtonElement).disabled,false);
 assert.equal(screen.getAllByText('你：合成问题').length,1);
 assert.equal(cancelled,true,'terminal result settles before transport EOF');
 await act(async()=>pendingPoll!({status:'running',message_id:'a',progress:{label:'迟到进度',step:1,calls:2}}));
 assert.equal(screen.queryByText(/迟到进度/),null);
 assert.equal(screen.queryByRole('button',{name:'取消本次问答'}),null);
 assert.ok(reads>=2);cleanup();
 // Replay actual poll-terminal-before-stream-terminal order from api-sequence.json.
 blockHistory=false;history=[];pendingPoll=null;polls=0;cancelled=false;controller=undefined as never;
 render(<PatientRecordChat sessionId="synthetic-poll-first"/>);await screen.findByRole('button',{name:'发送'});
 fireEvent.change(screen.getByLabelText('病历问题'),{target:{value:'合成问题'}});fireEvent.click(screen.getByRole('button',{name:'发送'}));
 await waitFor(()=>assert.ok(controller!));
 await act(async()=>emit({type:'patient_record_progress',qa_run_id:'r',message_id:'a',step:1,label:'校验来源与准备发布',calls:2}));
 await waitFor(()=>assert.equal(polls,1),{timeout:3000});
 history=[{message_id:'u',role:'user',content:'合成问题'},{message_id:'a',role:'assistant',content:'合成回答',result:answer}];
 await act(async()=>pendingPoll!({status:'partial',message_id:'a',progress:{label:'校验来源与准备发布',step:1,calls:2},result:answer}));
 await waitFor(()=>assert.ok(screen.getByText(/合成回答/)));
 await act(async()=>emit({type:'patient_record_progress',qa_run_id:'r',message_id:'a',step:1,label:'迟到进度',calls:2}));
 assert.equal(screen.queryByRole('button',{name:'取消本次问答'}),null);
 await act(async()=>emit({type:'patient_record_result',qa_run_id:'r',message_id:'a',content:'合成回答',result:answer}));
 await waitFor(()=>assert.equal((screen.getByRole('button',{name:'发送'}) as HTMLButtonElement).disabled,false));
 assert.equal(screen.getAllByText('你：合成问题').length,1);cleanup();
 console.log('PatientRecordChat live DOM: 2 terminal-order replays passed; immediate question, terminal answer, no refresh, no late progress resurrection');
}
main().catch(e=>{console.error(e);process.exitCode=1});
