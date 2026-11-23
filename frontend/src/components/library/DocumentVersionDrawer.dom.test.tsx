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
  const url = new URL(String(input), 'http://localhost');
  if (url.pathname.endsWith('/library/files') && url.searchParams.get('q')) {
    assert.equal(url.searchParams.get('q'), '指南');
    return Response.json({ success: true, data: { items: [
      { file_id: 'new-file', doc_id: 'new', original_name: '新指南.pdf' },
      { file_id: 'old-file', doc_id: 'old', original_name: '旧指南.pdf', doc_type: 'guideline', created_at: '2021-02-01' },
      { file_id: 'other-file', doc_id: 'other', original_name: '旧指南.pdf', doc_type: 'guideline', created_at: '2022-01-01' },
    ], total: 3 } });
  }
  if(init?.method==='POST') {
    const body=JSON.parse(String(init.body));posts.push({body,headers:init.headers});
    if (reject) {
      current = { ...current, revision: 8 };
      return Response.json({ detail: 'IDENTITY_REVISION_CONFLICT' }, { status: 409 });
    }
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
  const {DocumentVersionDrawer}=await import('./DocumentVersionDrawer');
  const {useDocumentIdentity}=await import('./useDocumentIdentity');
  let changed=0;
  function Harness(){
    const identity=useDocumentIdentity('new-file',true);
    return <DocumentVersionDrawer open onOpenChange={()=>{}} fileId="new-file" fileName="新指南.pdf" view={identity.view} loadError={identity.error} onApply={identity.apply} onChanged={()=>{changed++;}}/>;
  }
  const r=render(<Harness/>);
  await waitFor(()=>assert.ok(r.getByTestId('source-version-status')));
  assert.doesNotMatch(document.body.textContent || '', /文档系列编号/);
  assert.ok((r.getByRole('button',{name:'设为新版，替代它…'}) as HTMLButtonElement).disabled);
  fireEvent.change(r.getByLabelText('核对说明'),{target:{value:'核对同一系列与适用范围'}});
  fireEvent.change(r.getByLabelText('搜索另一份文件'), { target: { value: '指南' } });
  const selectOld = async () => {
    const candidate = await r.findByRole('button', { name: /旧指南\.pdf.*2021/ });
    fireEvent.click(candidate);
  };
  await selectOld();
  await waitFor(()=>assert.ok(r.getByTestId('version-target').textContent?.includes('旧指南')));
  assert.ok(r.getByTestId('version-target').textContent?.includes('同一学会'));
  // Plain words, not raw state or type codes.
  assert.doesNotMatch(r.getByTestId('version-target').textContent||'',/current|guideline/);
  fireEvent.click(r.getByRole('button',{name:'设为新版，替代它…'}));
  await waitFor(()=>assert.ok(r.getByTestId('source-version-status').textContent?.includes('待发布新版')));
  assert.equal(posts[0].body.target_revision,4);assert.equal(posts[0].body.target_file_id,'old-file');assert.equal(posts[0].headers['If-Match'],'2');
  assert.equal(changed,1);
  assert.ok((r.getByRole('button',{name:'发布新版并替代旧版'}) as HTMLButtonElement).disabled);
  await selectOld();
  await waitFor(()=>assert.ok(!(r.getByRole('button',{name:'发布新版并替代旧版'}) as HTMLButtonElement).disabled));
  assert.ok(r.getByTestId('version-impact').textContent?.includes('旧文档 1 篇退出'));
  assert.ok(r.getByTestId('version-impact').textContent?.includes('新文档 1 篇进入'));
  reject=true;
  fireEvent.click(r.getByRole('button',{name:'发布新版并替代旧版'}));
  await waitFor(()=>assert.ok(r.getByRole('alert')));
  assert.ok(r.getByTestId('source-version-status').textContent?.includes('待发布新版'));
  assert.equal(changed,2,'a conflict refreshes the selected version');
  assert.equal(r.queryByTestId('version-target'), null);
  reject=false;
  await selectOld();
  await waitFor(() => assert.ok(r.getByTestId('version-target')));
  fireEvent.click(r.getByRole('button',{name:'发布新版并替代旧版'}));
  await waitFor(() => assert.equal(posts[2]?.headers['If-Match'], '8'));
  await waitFor(()=>assert.ok(r.getByTestId('source-version-status').textContent?.includes('当前原文')));
  fireEvent.click(r.getByRole('button',{name:'不参与默认检索'}));
  await waitFor(()=>assert.ok(r.getByTestId('source-version-status').textContent?.includes('不参与默认检索')));
  assert.equal(posts.at(-1)!.body.action,'exclude');
  assert.ok(r.getByRole('button',{name:'恢复默认检索'}));
  assert.ok(r.getByRole('button',{name:'设为重复副本'}));
  cleanup();
  current={...current,source_version_state:'superseded',replaced_by_doc_id:'next',replacement_file_id:'next-file'};
  const old=render(<Harness/>);
  await waitFor(()=>assert.ok(old.getByTestId('source-version-status').textContent?.includes('已被替代')));
  assert.equal(old.getByRole('link',{name:'查看新版'}).getAttribute('href'),'/library?file_id=next-file');
  assert.doesNotMatch(document.body.textContent||'',/next(?!-file)/);
  cleanup();
  console.log('DocumentVersionDrawer DOM passed: target preview, CAS, stage, publish conflict, exclusion, superseded banner/link');
}
void main().catch(e=>{console.error(e);process.exitCode=1;});
