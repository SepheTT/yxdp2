import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost/'});
for (const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,Element:dom.window.Element,DocumentFragment:dom.window.DocumentFragment,CustomEvent:dom.window.CustomEvent,NodeFilter:dom.window.NodeFilter,PointerEvent:dom.window.MouseEvent,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,Event:dom.window.Event, getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
for (const name of ['scrollIntoView','hasPointerCapture','setPointerCapture','releasePointerCapture']) Object.defineProperty(dom.window.HTMLElement.prototype,name,{value(){return false;}, configurable:true});
Object.defineProperty(globalThis,'ResizeObserver',{value:class {observe(){} disconnect(){} unobserve(){}},configurable:true});
Object.defineProperty(globalThis,'requestAnimationFrame',{value:(cb:FrameRequestCallback)=>setTimeout(()=>cb(Date.now()),0),configurable:true});
Object.defineProperty(globalThis,'cancelAnimationFrame',{value:(id:number)=>clearTimeout(id),configurable:true});

Object.defineProperty(globalThis,'localStorage',{value:{getItem:()=> 'admin',setItem(){},removeItem(){}}, configurable:true});
Object.defineProperty(globalThis,'crypto',{value:{randomUUID:()=> `op-${Math.random()}`},configurable:true});

const card:any={schema_version:1,source_snapshot:{parse_run_id:'p',projection_id:'r'},proposed_changes:{doc_type:'guideline',version_label:'2026',effective_date:null},publication_year:2026,publisher:'同一学会',authority_level:'unknown',applicable_departments:['内科'],diseases:['肺炎'],drugs:[],product:{},issues:[],sections:[],provenance:{}};
let current:any={doc_id:'new',doc_title:'新指南',source_snapshot:card.source_snapshot,revision:2,state:'confirmed',draft:null,card,formal:card.proposed_changes,confirmed_by:'admin',confirmed_at:'today',events:[],preferences:{revision:0,products:{}},document_family_key:'new',source_version_state:'current',default_retrieval_excluded:false,replaced_by_doc_id:null,replacement_target_doc_id:null};
const target:any={...current,doc_id:'old',doc_title:'旧指南',revision:4,formal:{...card.proposed_changes,version_label:'2021'}};
const posts:Array<{body:any,headers:any}>=[];
let reject=false;
Object.defineProperty(globalThis,'fetch',{value:async(input:unknown,init?:RequestInit)=>{
  if(init?.method==='POST') {
    const body=JSON.parse(String(init.body));posts.push({body,headers:init.headers});
    if(reject) return new Response(JSON.stringify({detail:'VERSION_TARGET_REVISION_CONFLICT'}),{status:409});
    current={...current,revision:current.revision+1};target.revision++;
    if(body.action==='stage') current={...current,source_version_state:'staged',replacement_target_doc_id:'old'};
    if(body.action==='publish') current={...current,source_version_state:'current'};
    if(body.action==='exclude') current={...current,default_retrieval_excluded:body.enabled};
  }
  const data=String(input).includes('/files/old-file/') ? target : current;
  return new Response(JSON.stringify({success:true,data}),{status:200,headers:{'Content-Type':'application/json'}});
},configurable:true});
async function main(){
  const {render,fireEvent,waitFor,cleanup}=await import('@testing-library/react');
  const {DocumentIdentitySection}=await import('./DocumentIdentitySection');
  const r=render(<DocumentIdentitySection fileId="new-file" isAdmin onPreviewPage={()=>{}}/>);
  fireEvent.click(r.getByText('文档身份'));
  await waitFor(()=>assert.ok(r.getByText('原文版本与重复副本')));
  fireEvent.click(r.getByText('原文版本与重复副本'));
  assert.ok((r.getByRole('button',{name:'作为新版替代…'}) as HTMLButtonElement).disabled);
  fireEvent.change(r.getByLabelText('核对依据'),{target:{value:'核对同一系列与适用范围'}});
  fireEvent.change(r.getByLabelText('替代目标文件编号'),{target:{value:'old-file'}});
  fireEvent.click(r.getByRole('button',{name:'核对目标身份卡'}));
  await waitFor(()=>assert.ok(r.getByTestId('version-target').textContent?.includes('旧指南')));
  assert.ok(r.getByTestId('version-target').textContent?.includes('同一学会'));
  fireEvent.click(r.getByRole('button',{name:'作为新版替代…'}));
  await waitFor(()=>assert.ok(r.getByTestId('source-version-status').textContent?.includes('待发布新版')));
  assert.equal(posts[0].body.target_revision,4);assert.equal(posts[0].body.target_file_id,'old-file');assert.equal(posts[0].headers['If-Match'],'2');
  assert.ok((r.getByRole('button',{name:'发布新版并替代旧版'}) as HTMLButtonElement).disabled);
  fireEvent.click(r.getByRole('button',{name:'核对目标身份卡'}));
  await waitFor(()=>assert.ok(!(r.getByRole('button',{name:'发布新版并替代旧版'}) as HTMLButtonElement).disabled));
  assert.ok(r.getByTestId('version-impact').textContent?.includes('旧文档 1 篇退出'));
  assert.ok(r.getByTestId('version-impact').textContent?.includes('新文档 1 篇进入'));
  reject=true;
  fireEvent.click(r.getByRole('button',{name:'发布新版并替代旧版'}));
  await waitFor(()=>assert.ok(r.getByRole('alert')));
  assert.ok(r.getByTestId('source-version-status').textContent?.includes('待发布新版'));
  reject=false;
  fireEvent.click(r.getByRole('button',{name:'发布新版并替代旧版'}));
  await waitFor(()=>assert.ok(r.getByTestId('source-version-status').textContent?.includes('当前原文')));
  fireEvent.click(r.getByRole('button',{name:'重复副本 / 内部资料，默认不检索'}));
  await waitFor(()=>assert.ok(r.getByTestId('source-version-status').textContent?.includes('默认不检索')));
  assert.equal(posts.at(-1)!.body.action,'exclude');
  cleanup();
  current={...current,source_version_state:'superseded',replaced_by_doc_id:'next',replacement_file_id:'next-file'};
  const viewer=render(<DocumentIdentitySection fileId="new-file" isAdmin={false} onPreviewPage={()=>{}}/>);
  fireEvent.click(viewer.getByText('文档身份'));
  await waitFor(()=>assert.ok(viewer.getByTestId('source-version-status').textContent?.includes('已替代')));
  assert.equal(viewer.getByRole('link',{name:'查看新版'}).getAttribute('href'),'/library?file_id=next-file');
  assert.equal(viewer.queryByText('原文版本与重复副本'),null);
  cleanup();
  console.log('Document source version DOM passed: target preview, CAS, stage, publish conflict, exclusion, historical banner/link, viewer gate');
}
void main().catch(e=>{console.error(e);process.exitCode=1;});
