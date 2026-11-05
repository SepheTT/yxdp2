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
mock('next/navigation',{useRouter:()=>({push(){},replace(){},refresh(){}}),usePathname:()=>'/chat/existing',useSearchParams:()=>new URLSearchParams()});
mock('../../lib/auth-context',{useAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}})});
const requests:Record<string,unknown>[]=[];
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
    source_qa_preferences:{default:'source-qa/v2'},message_count:1} as never} initialMessages={[{id:'old',role:'user',content:'上一次合成请求'}] as never}
    initialRunProgressByToolCall={{}} models={[]} skills={[{skill_id:'synthetic-skill',skill_name:'合成能力',status:'published'}] as never} onSessionUpdate={()=>{}}/>);
  const input=()=>screen.getByRole('textbox') as HTMLTextAreaElement;
  const choose=async()=>{
    fireEvent.click(screen.getByRole('button',{name:'技能'}));
    await waitFor(()=>assert.ok(screen.getByText('合成能力')));
    fireEvent.click(screen.getByText('合成能力'));
    assert.ok(screen.getByText('技能：合成能力'));
  };
  const send=async(text:string)=>{
    fireEvent.change(input(),{target:{value:text}});
    fireEvent.submit(input().closest('form')!);
    await waitFor(()=>assert.equal(input().value,''));
  };
  fireEvent.change(input(),{target:{value:'整理这段文字'}});
  await choose(); assert.equal(input().value,'整理这段文字');
  await send(input().value);
  await waitFor(()=>assert.equal(requests.length,1));
  assert.equal(requests[0].requested_skill_id,'synthetic-skill');
  assert.equal(requests[0].content,'整理这段文字','selection preserves the exact user text');
  assert.equal(requests[0].source_qa_mode,'enhanced');
  await waitFor(()=>assert.ok(view.getByText('合成结果')));
  await send('下一条普通问题');
  await waitFor(()=>assert.equal(requests.length,2));
  assert.equal(requests[1].requested_skill_id,undefined,'selection is consumed once');
  await choose(); fireEvent.change(input(),{target:{value:''}});
  fireEvent.click(screen.getByRole('button',{name:'取消技能 合成能力'}));
  await send('清空后的普通问题');
  await waitFor(()=>assert.equal(requests.length,3));
  assert.equal(requests[2].requested_skill_id,undefined);
  await choose();
  await send('使用【另一个能力】能力，请输入指令：测试');
  await waitFor(()=>assert.equal(requests.length,4));
  assert.equal(requests[3].requested_skill_id,'synthetic-skill','editing text retains explicit selection');
  await choose();
  await send('使用【合成能力】能力，请改用别的指令：测试');
  await waitFor(()=>assert.equal(requests.length,5));
  assert.equal(requests[4].requested_skill_id,'synthetic-skill','text resembling the old prefix is ordinary user text');
  assert.equal(requests[4].content,'使用【合成能力】能力，请改用别的指令：测试');
  cleanup(); console.log('ChatView skill menu DOM: 5 request cases passed');
}
main().catch(error=>{console.error(error);process.exitCode=1});
