import assert from 'node:assert/strict';
import React from 'react';
import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/chat/existing' });
for (const [key, value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,
  Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,
  HTMLTextAreaElement:dom.window.HTMLTextAreaElement,HTMLInputElement:dom.window.HTMLInputElement,
  DocumentFragment:dom.window.DocumentFragment,DOMRect:dom.window.DOMRect,
  getComputedStyle:dom.window.getComputedStyle.bind(dom.window),localStorage:dom.window.localStorage,sessionStorage:dom.window.sessionStorage}))
  Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,
  ResizeObserver:class {observe(){} unobserve(){} disconnect(){}},
  requestAnimationFrame:(fn:FrameRequestCallback)=>setTimeout(()=>fn(Date.now()),0),cancelAnimationFrame:clearTimeout});
for(const key of ['scrollIntoView','hasPointerCapture','setPointerCapture','releasePointerCapture'])
  Object.defineProperty(dom.window.HTMLElement.prototype,key,{value(){return false},configurable:true});
Object.defineProperty(dom.window,'matchMedia',{value:()=>({matches:false,addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}})});
function mock(path:string,exports:unknown){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
mock('next/navigation',{useRouter:()=>({push(){},replace(){},refresh(){}}),usePathname:()=>'/chat/existing',useSearchParams:()=>new URLSearchParams()});
mock('../../lib/auth-context',{useAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}}), useOptionalAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}})});
const wire = (process.argv[2] ? JSON.parse(readFileSync(process.argv[2], 'utf8')) : require('./__fixtures__/pinned-skill-stream.json')) as {at_ms:number;line:string}[];
const requests: Record<string,unknown>[]=[];
let controller: ReadableStreamDefaultController<Uint8Array>;
let rejectSend = false;
let history: unknown[]=[];
let historyProgress: Record<string,unknown>={};
const encoder = new TextEncoder();
globalThis.fetch=async (url,init)=>{
  if(String(url).includes('/library/files/upload')) return Response.json({success:true,data:{files:[{file_id:'synthetic-file',is_ready:true,progress:100}],skipped:[]}});
  if(init?.method==='POST'){
    requests.push(JSON.parse(String(init.body)));
    if(rejectSend) return Response.json({detail:'synthetic-rejected'}, {status:400});
    return new Response(new ReadableStream({start(c){controller=c}}),{status:200,headers:{'content-type':'text/plain','x-vercel-ai-data-stream':'v1'}});
  }
  return Response.json({success:true,data:{messages:history,runProgressByToolCall:historyProgress,items:[]}});
};
async function main(){
 const {render,fireEvent,screen,waitFor,cleanup,act}=await import('@testing-library/react');
 const {ChatView}=await import('./ChatView');
 const {deriveMessageBlocks}=await import('../../lib/messageBlocks');
 const {deriveAssistantTurnView}=await import('../../lib/assistantTurnView');
 const mounted=()=>{history=[];historyProgress={};return render(<ChatView sessionId="synthetic-pinned" session={{session_id:'synthetic-pinned',session_type:'pinned_skill',pinned_skill_id:'synthetic-skill',runtime_kind:'legacy',message_count:0} as never} initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}}/>);};
 const upload=async(view:ReturnType<typeof mounted>)=>{
  const input=view.container.querySelector('input[type=file]')!;
  const file=new File(['合成病例 FILE-739-UNIQUE'],'synthetic-case.txt',{type:'text/plain'});
  fireEvent.change(input,{target:{files:[file]}});
  await waitFor(()=>assert.ok(screen.getByText('可读取')));
 };
 const submit=()=>{
  const input=screen.getByRole('textbox');fireEvent.change(input,{target:{value:'根据上传的合成病例生成药历'}});
  fireEvent.submit(input.closest('form')!);
 };
 const view=mounted();await upload(view);submit();
 await waitFor(()=>assert.equal(requests.length,1));
 assert.deepEqual(requests[0].file_ids,['synthetic-file']);
 const acceptedChipStillPresent=!!view.queryByText('synthetic-case.txt');
 // Replay the actual SDK wire in order, holding at the child-tool error.
 const split=wire.findIndex(e=>e.line.startsWith('a:'));
 for(const e of wire.slice(0,split)){
  await act(async()=>{controller.enqueue(encoder.encode(e.line+'\n'));});
  if(e.line.includes('tool_call_failed')){
   await waitFor(()=>assert.equal(view.container.querySelector('[data-assistant-turn-status]')?.getAttribute('data-assistant-turn-status'),'running'));
   assert.equal(view.queryByText('未能完成'),null);
  }
 }
 assert.equal(view.container.querySelector('[data-assistant-turn-status]')?.getAttribute('data-assistant-turn-status'),'running');
 for(const e of wire.slice(split)) await act(async()=>{controller.enqueue(encoder.encode(e.line+'\n'));});
 const call=JSON.parse(wire.find(e=>e.line.startsWith('9:'))!.line.slice(2));
 const result=JSON.parse(wire.find(e=>e.line.startsWith('a:'))!.line.slice(2));
 const body=wire.filter(e=>e.line.startsWith('0:')).map(e=>JSON.parse(e.line.slice(2))).join('');
 const events=wire.filter(e=>e.line.startsWith('2:')).flatMap(e=>JSON.parse(e.line.slice(2))).filter(e=>e.type==='run_progress').flatMap(e=>e.events);
 history=[{id:'persisted-synthetic-result',role:'assistant',content:body,parts:[{type:'tool-invocation',toolInvocation:{...call,...result,state:'result'}},{type:'text',text:body}]}];
 historyProgress={[call.toolCallId]:{runId:JSON.parse(result.result).run_id,status:'success',events}};
 await act(async()=>{controller.close()});
 await waitFor(()=>assert.ok(view.container.textContent?.includes('FILE-739-UNIQUE')));
 assert.equal(view.queryByText('未能完成'),null);
 await act(async()=>{await new Promise(resolve=>setTimeout(resolve,600))});
 assert.ok(view.container.textContent?.includes('FILE-739-UNIQUE'),'committed result survives terminal hydration without refresh');
 const finalView=deriveAssistantTurnView({message:history[0] as never,blocks:deriveMessageBlocks({message:history[0] as never,isStreaming:false,chatArtifactsEnabled:true,isLatestAssistantMessage:true,isInitialHistoryMessage:true,runProgressByToolCall:historyProgress as never})});
 assert.equal(finalView.status,'success');
 assert.equal(acceptedChipStillPresent,false,'accepted files clear before long execution finishes');
 cleanup();
 // Real whole-run failure, not an intermediate tool error, remains a failure.
 const failed=mounted();await upload(failed);submit();await waitFor(()=>assert.equal(requests.length,2));
 const toolCallId='pinned-failure';
 const failure=[
  '9:'+JSON.stringify({toolCallId,toolName:'run_skill',args:{}}),
  '2:'+JSON.stringify([{type:'run_progress',toolCallId,runId:'failed-run',events:[{seq:1,event_type:'started',status:'running',label:'开始执行'},{seq:2,event_type:'failed',status:'failed',label:'执行失败'}]}]),
  'd:'+JSON.stringify({finishReason:'error',usage:{promptTokens:0,completionTokens:0}}),
 ];
 await act(async()=>{for(const line of failure)controller.enqueue(encoder.encode(line+'\n'));controller.close()});
 await waitFor(()=>assert.ok(failed.getByText('未能完成')));assert.equal(failed.queryByText('synthetic-case.txt'),null);cleanup();
 // A pinned request with pasted text and no file keeps the same run lifecycle.
 const textOnly=mounted();submit();await waitFor(()=>assert.equal(requests.length,3));
 assert.equal(requests[2].file_ids,undefined);
 const textTool='pinned-text-only';
 await act(async()=>{controller.enqueue(encoder.encode('9:'+JSON.stringify({toolCallId:textTool,toolName:'run_skill',args:{}})+'\n'));});
 await waitFor(()=>assert.equal(textOnly.container.querySelector('[data-assistant-turn-status]')?.getAttribute('data-assistant-turn-status'),'running'));
 await act(async()=>{controller.enqueue(encoder.encode('a:'+JSON.stringify({toolCallId:textTool,result:JSON.stringify({run_id:'text-run',output:'合成纯文字结果',output_format:'text'})})+'\n0:"合成纯文字结果"\nd:{"finishReason":"stop"}\n'));controller.close()});
 await waitFor(()=>assert.ok(textOnly.container.textContent?.includes('合成纯文字结果')));assert.equal(textOnly.queryByText('未能完成'),null);cleanup();
 // HTTP rejection keeps the unsent attachment available to retry.
 rejectSend=true;const rejected=mounted();await upload(rejected);submit();
 await waitFor(()=>assert.equal(requests.length,4));
 await waitFor(()=>assert.ok(rejected.getByText('synthetic-case.txt')));cleanup();
 console.log('Pinned stream DOM: live wire running→success, terminal failure, accepted chip cleanup, rejection retention passed');
}
main().catch(error=>{console.error(error);process.exitCode=1});
