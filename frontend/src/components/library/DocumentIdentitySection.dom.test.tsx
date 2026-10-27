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
const card = {schema_version:1,source_snapshot:{parse_run_id:'p',projection_id:'r'},proposed_changes:{doc_type:'drug_label',version_label:null,effective_date:null}, publication_year:null,publisher:null,authority_level:'unknown',applicable_departments:[],diseases:[],drugs:[],product:{generic_name:'药片',dosage_form:'片',manufacturer:'甲厂',specifications:['5mg']},issues:[],sections:[{section_name:'用法用量',state:'ready',fragments:[{page_no:2,chunk_id:'c',source_unit_id:'u',char_start:1,char_end:10}]}]};
let current:any={doc_id:'d',source_snapshot:card.source_snapshot,revision:1,state:'pending',draft:card,card:null,formal:card.proposed_changes,confirmed_by:null,confirmed_at:null,events:[],preferences:{revision:0,products:{}}};
const urls:string[]=[];
const posts:Array<{body:any,headers:any}>=[];
Object.defineProperty(globalThis,'fetch',{value:async(_input:unknown,init?:RequestInit)=>{
  urls.push(String(_input));
  if (String(_input).includes('/library/files?')) return new Response(JSON.stringify({success:true,data:{items:[],total:0,page:1,page_size:20}}),{status:200,headers:{'Content-Type':'application/json'}});
  if(init?.method==='POST') {
    const body=JSON.parse(String(init.body));posts.push({body,headers:init.headers});current={...current,revision:current.revision+1};
    if(body.action==='precheck') current.draft={...current.draft,precheck:{actor:'admin',label:'Claude 代核',at:'now',uncertainties:body.uncertainties}};
    if(body.action==='edit' && !current.draft) current={...current,draft:{...current.card,precheck:undefined},state:'needs_review'};
    if(body.action==='confirm') current={...current,card:current.draft,draft:null,state:'confirmed',confirmed_by:'pharmacist',confirmed_at:'now'};
    if(body.action==='preference') current.preferences={revision:1,products:{one:{doc_id:'d',hospital_id:body.hospital_id}}};
  }
  return new Response(JSON.stringify({success:true,data:current}),{status:200,headers:{'Content-Type':'application/json'}});
},configurable:true});
async function main() {
const {render,fireEvent,waitFor,cleanup,within}=await import('@testing-library/react');
const {DocumentIdentitySection}=await import('./DocumentIdentitySection');
let page=0;
const r=render(<DocumentIdentitySection fileId="f" isAdmin onPreviewPage={p=> page=p}/>);
fireEvent.click(r.getByText('文档身份'));
// jsdom's native details toggle runs asynchronously.
await waitFor(()=>assert.ok(r.getByLabelText('通用名')));
fireEvent.click(r.getByText('第 2 页'));assert.equal(page,2);
assert.ok((r.getByText('最终确认') as HTMLButtonElement).disabled);
fireEvent.change(r.getByLabelText('核对依据'),{target:{value:'逐篇对照原文'}});
fireEvent.change(r.getByLabelText('预核对类型'),{target:{value:'claude_delegate'}});
fireEvent.change(r.getByLabelText('存疑项'),{target:{value:'批准文号待核实'}});
fireEvent.click(r.getByRole('button',{name:'预核对'}));
await waitFor(()=>assert.ok(r.getByTestId('identity-precheck').textContent?.includes('Claude 代核')));
assert.equal(posts[0].body.reviewer_kind,'claude_delegate');assert.deepEqual(posts[0].body.uncertainties,['批准文号待核实']);assert.equal(posts[0].headers['If-Match'],'1');
assert.equal(current.card,null);
fireEvent.click(r.getByRole('button',{name:'最终确认'}));
await waitFor(()=>assert.ok(r.getByText('最终确认：pharmacist · now')));
assert.ok(r.getByTestId('identity-precheck').textContent?.includes('Claude 代核'));
fireEvent.change(r.getByLabelText('本院标识'),{target:{value:'hospital-a'}});
fireEvent.click(r.getByRole('button',{name:'设为本院在用厂家'}));
await waitFor(()=>assert.ok(r.getByText('本院在用：hospital-a')));
assert.equal(posts[2].body.preferences_revision,0);
fireEvent.click(r.getByRole('button',{name:'修订身份草稿'}));
await waitFor(()=>assert.ok(!(r.getByLabelText('通用名') as HTMLTextAreaElement).disabled));
cleanup();
const viewer=render(<DocumentIdentitySection fileId="f" isAdmin={false} onPreviewPage={()=>{}}/>);
fireEvent.click(viewer.getByText('文档身份'));
await waitFor(()=>assert.ok(viewer.getByLabelText('通用名')));
assert.equal(viewer.queryByRole('button',{name:'最终确认'}),null);
assert.equal(viewer.queryByRole('button',{name:'设为本院在用厂家'}),null);
assert.ok((viewer.getByLabelText('通用名') as HTMLTextAreaElement).disabled);
cleanup();

const {default:FileTable}=await import('./FileTable');
const table=render(<FileTable category="my_files" folderId={null} scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
await waitFor(()=>assert.ok(urls.some(u=>u.includes('/library/files?'))));
fireEvent.click(table.getByRole('button',{name:'更多筛选'}));
await waitFor(()=>assert.ok(table.getByRole('group',{name:'文档身份'})));
fireEvent.click(within(table.getByRole('group',{name:'文档身份'})).getByRole('button',{name:'待核对'}));
await waitFor(()=>assert.ok(urls.some(u=>u.includes('identity_state=awaiting_review'))));
assert.match(table.getByTestId('library-filter-chip-identity').textContent||'',/身份：待核对/);
fireEvent.click(table.getByRole('button',{name:'完成'}));
fireEvent.keyDown(table.getByTestId('library-doc-type-filter'),{key:'ArrowDown'});
await waitFor(()=>assert.ok(table.getByRole('option',{name:'药品说明书（含候选）'})));
fireEvent.click(table.getByRole('option',{name:'药品说明书（含候选）'}));
await waitFor(()=>assert.ok(urls.some(u=>u.includes('doc_type=drug_label') && u.includes('identity_state=awaiting_review'))));
cleanup();
current={...current,source_snapshot:{...card.source_snapshot,projection_id:'changed'}};
const stale=render(<DocumentIdentitySection fileId="f" isAdmin onPreviewPage={()=>{}}/>);
fireEvent.click(stale.getByText('文档身份'));
await waitFor(()=>assert.ok(stale.getByRole('status').textContent?.includes('快照已改变')));
assert.ok((stale.getByRole('button',{name:'最终确认'}) as HTMLButtonElement).disabled);
assert.ok((stale.getByRole('button',{name:'第 2 页'}) as HTMLButtonElement).disabled);
cleanup();
console.log('DocumentIdentitySection DOM: precheck, confirm, preferences, locators, viewer, server filters passed');

}
void main().catch(e=>{console.error(e);process.exitCode=1;});
