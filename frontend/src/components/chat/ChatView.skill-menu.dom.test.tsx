import assert from 'node:assert/strict';
import React from 'react';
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
const paths:string[]=[];
mock('next/navigation',{useRouter:()=>({push(path:string){paths.push(path);},replace(){},refresh(){}}),usePathname:()=>'/chat/existing',useSearchParams:()=>new URLSearchParams()});
mock('../../lib/auth-context',{useAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}})});
const requests:Record<string,unknown>[]=[];
const api=require('../../lib/api');
const configReads:unknown[][]=[];
mock('../../lib/api',{...api,getSkillRunConfigV2:async(id:string,version?:string)=>{
  configReads.push([id,version]);return {skill_id:id,skill_name:id==='other'?'另一技能':'合成能力',selected_version_id:version||'fixed-v1',selected_version_published:true,skill_scope:'general',can_run:true,input_schema:{fields:[{key:'q',label:'处理要求',type:'text',required:true}]},description:'整理材料'};
}});
globalThis.fetch=async (_url,init)=>{
  if(init?.method==='POST'){
    requests.push(JSON.parse(String(init.body)));
    return new Response('0:"合成结果"\nd:{"finishReason":"stop"}\n',{status:200,headers:{'content-type':'text/plain','x-vercel-ai-data-stream':'v1'}});
  }
  return new Response(JSON.stringify({data:{items:[]}}),{status:200,headers:{'content-type':'application/json'}});
};
async function main(){
  const {render,fireEvent,screen,waitFor,cleanup}=await import('@testing-library/react');
  const {ChatView}=await import('./ChatView');
  const view=render(<ChatView sessionId="existing" session={{session_id:'existing',session_type:'chat',runtime_kind:'pi_v1',source_qa_enabled:true,
    source_qa_preferences:{default:'source-qa/v2'},message_count:1,chat_skill_launch_supported:false} as never} initialMessages={[{id:'old',role:'user',content:'上一次合成请求'}] as never}
    initialRunProgressByToolCall={{}} models={[]} skills={[{skill_id:'synthetic-skill',skill_name:'合成能力',status:'published',runnable_version_id:'fixed-v1'},{skill_id:'other',skill_name:'另一技能',status:'published',runnable_version_id:'other-v2'}] as never} onSessionUpdate={()=>{}}/>);
  const input=()=>screen.getByPlaceholderText('输入消息') as HTMLTextAreaElement;
  const choose=async(name='合成能力')=>{
    fireEvent.click(screen.getByRole('button',{name:'技能'}));
    await waitFor(()=>assert.ok(screen.getByText(name)));
    fireEvent.click(screen.getByText(name));
    await waitFor(()=>assert.ok(screen.getByRole('button',{name:'打开技能运行页'})));
  };
  const original='  整理这段文字，逐字保留  ';
  fireEvent.change(input(),{target:{value:original}});
  await choose(); assert.equal(input().value,original);
  assert.ok(screen.getByTestId('skill-material-checklist'));
  assert.equal((screen.getByRole('button',{name:'发送消息'}) as HTMLButtonElement).disabled,true);
  fireEvent.keyDown(input(),{key:'Enter',code:'Enter'});fireEvent.submit(input().closest('form')!);
  assert.equal(requests.length,0,'B never sends a half-built material task to Pi');
  assert.match(view.container.textContent||'',/还缺：处理要求/);
  fireEvent.click(screen.getByRole('button',{name:'将输入文字用于此项'}));
  assert.equal((screen.getByLabelText('处理要求 *') as HTMLInputElement).value,original);
  fireEvent.click(screen.getByRole('button',{name:'打开技能运行页'}));
  await waitFor(()=>assert.equal(paths.length,1));
  const url=new URL(paths[0],'http://localhost');
  assert.equal(url.searchParams.get('skill_version_id'),'fixed-v1');
  const handoff=JSON.parse(sessionStorage.getItem('skill-material-draft:'+url.searchParams.get('material_draft'))!);
  assert.equal(handoff.values.q,original);assert.equal(handoff.versionId,'fixed-v1');
  await choose('另一技能');
  assert.equal(input().value,original);
  assert.equal((screen.getByLabelText('处理要求 *') as HTMLInputElement).value,'','switch does not copy same-name scalar answers');
  fireEvent.change(input(),{target:{value:'使用【旧前缀】能力，仍是普通文字'}});
  assert.ok(screen.getByTestId('skill-material-checklist'));
  fireEvent.click(screen.getByRole('button',{name:'取消技能 另一技能'}));
  await waitFor(()=>assert.equal(screen.queryByTestId('skill-material-checklist'),null));
  assert.equal(input().value,'使用【旧前缀】能力，仍是普通文字');
  fireEvent.submit(input().closest('form')!);
  await waitFor(()=>assert.equal(requests.length,1));
  assert.equal(requests[0].requested_skill_id,undefined);assert.equal(requests[0].content,'使用【旧前缀】能力，仍是普通文字');
  assert.ok(configReads.some(row=>row[0]==='synthetic-skill'&&row[1]==='fixed-v1'));
  cleanup(); console.log('ChatView materials DOM: selection/switch/cancel preserves text, exact-version handoff, no half-send, normal chat = 5 passed');
}
main().catch(error=>{console.error(error);process.exitCode=1});
