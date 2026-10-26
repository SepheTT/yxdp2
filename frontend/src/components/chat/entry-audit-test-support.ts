import React from 'react';
import { JSDOM } from 'jsdom';

// Every entry-audit case uses synthetic data and fails closed on unexpected fetches.
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/chat/existing' });
// `self` 必须一起定义：next/link 的预取在 JSDOM 下会摸全局 `self`
// （next/client/use-intersection.tsx → request-idle-callback.ts）。缺了就是
// `ReferenceError: self is not defined`，会让整组测试在断言全过之后以非零码收场
// （2026-10-13 PR #914 审查意见第 1 条）。
for (const [key, value] of Object.entries({window:dom.window,self:dom.window,document:dom.window.document,navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,
  Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,
  HTMLTextAreaElement:dom.window.HTMLTextAreaElement,HTMLInputElement:dom.window.HTMLInputElement,
  DocumentFragment:dom.window.DocumentFragment,DOMRect:dom.window.DOMRect,FocusEvent:dom.window.FocusEvent,
  PointerEvent:dom.window.MouseEvent,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),
  localStorage:dom.window.localStorage,sessionStorage:dom.window.sessionStorage}))
  Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,
  ResizeObserver:class {observe(){} unobserve(){} disconnect(){}},
  requestAnimationFrame:(fn:FrameRequestCallback)=>setTimeout(()=>fn(Date.now()),0),cancelAnimationFrame:clearTimeout});
for(const key of ['scrollIntoView','hasPointerCapture','setPointerCapture','releasePointerCapture'])
  Object.defineProperty(dom.window.HTMLElement.prototype,key,{value(){return false},configurable:true});
Object.defineProperty(dom.window,'matchMedia',{value:()=>({matches:false,addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}})});
globalThis.fetch = async () => { throw new Error('Unexpected fetch in offline entry test'); };

export function mock(path:string,exports:unknown) {
  const id=require.resolve(path);
  require.cache[id]={id,filename:id,loaded:true,exports} as never;
}
export const notices:string[]=[];
mock('sonner',{toast:{error:(text:string)=>notices.push(text),success:(text:string)=>notices.push(text),info:(text:string)=>notices.push(text)}});
export let role='admin';
export function setRole(value:string){role=value;}
mock('../../lib/auth-context',{useAuth:()=>({user:{user_id:'synthetic-user',role,access_profile:'chat_first'}})});
mock('next/navigation',{useRouter:()=>({push(){},replace(){},refresh(){}}),useParams:()=>({sessionId:'existing'}),
  usePathname:()=>'/chat/existing',useSearchParams:()=>new URLSearchParams()});
export const skill=(id:string,extra={})=>({skill_id:id,skill_name:'同名合成能力',skill_code:id,skill_category:'general',status:'published',
  execution_profile:'general_flexible',owner_user_id:'synthetic-user',published_version:'v1',updated_at:'2026-10-12T00:00:00Z',...extra});
