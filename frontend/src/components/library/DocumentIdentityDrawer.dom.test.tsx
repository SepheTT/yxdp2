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
const card = {schema_version:1,source_snapshot:{parse_run_id:'p',projection_id:'r'},proposed_changes:{doc_type:'drug_label',version_label:null,effective_date:null}, publication_year:null,publisher:null,authority_level:'guideline_body',applicable_departments:[],diseases:[],drugs:[],product:{generic_name:'药片',dosage_form:'片',manufacturer:'甲厂',specifications:['5mg'],approval_number:'国药准字H1'},issues:[],
  provenance:{'product.generic_name':[{page_no:1},{page_no:1}]},
  sections:[
    {section_name:'用法用量',state:'ready',fragments:[{page_no:2,chunk_id:'c',source_unit_id:'u',char_start:1,char_end:10}]},
    {section_name:'注意事项',state:'ready',fragments:[{page_no:1,chunk_id:'c1',source_unit_id:'u1',char_start:1,char_end:10},{page_no:2,chunk_id:'c2',source_unit_id:'u2',char_start:1,char_end:10},{page_no:2,chunk_id:'c3',source_unit_id:'u3',char_start:11,char_end:20}]},
    {section_name:'禁忌',state:'missing',fragments:[]},
  ]};
let current:any={doc_id:'d',source_snapshot:card.source_snapshot,revision:1,state:'pending',draft:card,card:null,formal:card.proposed_changes,confirmed_by:null,confirmed_at:null,events:[],preferences:{revision:0,products:{}},document_family_key:'d',source_version_state:'current',default_retrieval_excluded:false,replaced_by_doc_id:null,replacement_target_doc_id:null};
const urls:string[]=[];
const posts:Array<{body:any,headers:any}>=[];
Object.defineProperty(globalThis,'fetch',{value:async(_input:unknown,init?:RequestInit)=>{
  urls.push(String(_input));
  if (String(_input).includes('/library/files?')) return new Response(JSON.stringify({success:true,data:{items:[],total:0,page:1,page_size:20}}),{status:200,headers:{'Content-Type':'application/json'}});
  if (!String(_input).includes('/identity')) return new Response('',{status:404});
  if(init?.method==='POST') {
    const body=JSON.parse(String(init.body));posts.push({body,headers:init.headers});current={...current,revision:current.revision+1};
    if(body.action==='precheck') current.draft={...current.draft,precheck:{actor:'admin',label:'人工预核对',at:'2026-10-28T02:00:00Z',uncertainties:body.uncertainties}};
    if(body.action==='edit' && !current.draft) current={...current,draft:{...current.card,precheck:undefined},state:'needs_review'};
    if(body.action==='confirm') current={...current,card:current.draft,draft:null,state:'confirmed',confirmed_by:'pharmacist',confirmed_at:'2026-10-28T02:00:00Z'};
    if(body.action==='preference') current.preferences={revision:1,products:{one:{doc_id:'d',hospital_id:body.hospital_id}}};
  }
  return new Response(JSON.stringify({success:true,data:current}),{status:200,headers:{'Content-Type':'application/json'}});
},configurable:true});
const file:any={file_id:'f',original_name:'说明书.txt',file_size_bytes:10,visibility_scope:'system',owner_user_id:'admin',folder_id:null,source_channel:'system_kb_upload',lifecycle_status:'active',created_at:'2026-10-01T00:00:00Z',doc_id:'d',doc_type:'drug_label',parse_status:'success',index_status:'success',is_searchable:true,graph_status:null,stored_file_exists:true};
async function main() {
const {render,fireEvent,waitFor,cleanup,within}=await import('@testing-library/react');
const {DocumentIdentityDrawer}=await import('./DocumentIdentityDrawer');
const {useDocumentIdentity}=await import('./useDocumentIdentity');
let changed=0;
function Harness(){
  const identity=useDocumentIdentity('f',true);
  return <DocumentIdentityDrawer open onOpenChange={()=>{}} file={file} view={identity.view} loadError={identity.error} onApply={identity.apply} onChanged={()=>{changed++;}}/>;
}
const previewPage=()=>document.querySelector('[data-testid="identity-source-preview"] [data-page-number]')!.getAttribute('data-page-number');
const r=render(<Harness/>);
await waitFor(()=>assert.ok(r.getByLabelText('通用名')));
// No authority field, no delegated reviewer option.
assert.equal(r.queryByLabelText('权威类别'),null);
assert.doesNotMatch(document.body.textContent||'',/权威类别|Claude 代核|预核对类型/);
// Field provenance jumps the embedded preview.
fireEvent.click(within(r.getByLabelText('通用名').parentElement!).getByRole('button',{name:'第 1 页'}));
await waitFor(()=>assert.equal(previewPage(),'1'));
// One chip per section: merged page range, missing chapter flagged.
const sections=r.getByRole('list',{name:'说明书章节'});
assert.deepEqual([...sections.querySelectorAll('li')].map(li=>li.textContent),['用法用量 p2','注意事项 p1–2','禁忌 · 缺']);
assert.equal(document.body.textContent?.includes('第 2 页第 2 页'),false);
fireEvent.click(r.getByRole('button',{name:'用法用量 p2'}));
await waitFor(()=>assert.equal(previewPage(),'2'));
fireEvent.click(r.getByRole('button',{name:'注意事项 p1–2'}));
await waitFor(()=>assert.equal(previewPage(),'1'));
assert.ok((r.getByRole('button',{name:'确认身份'}) as HTMLButtonElement).disabled);
fireEvent.change(r.getByLabelText('核对说明'),{target:{value:'逐篇对照原文'}});
fireEvent.change(r.getByLabelText('存疑项'),{target:{value:'批准文号待核实'}});
fireEvent.click(r.getByRole('button',{name:'预核对'}));
await waitFor(()=>assert.ok(r.getByTestId('identity-precheck').textContent?.includes('人工预核对')));
assert.equal(posts[0].body.reviewer_kind,'human');assert.deepEqual(posts[0].body.uncertainties,['批准文号待核实']);assert.equal(posts[0].headers['If-Match'],'1');
assert.equal(changed,1,'each saved step asks the page to refresh while keeping the file open');
// The doubted field is highlighted.
assert.equal(r.getByLabelText('批准文号').closest('[data-doubtful]')?.getAttribute('data-doubtful'),'true');
assert.equal(r.getByLabelText('通用名').closest('[data-doubtful]'),null);
assert.equal(current.card,null);
fireEvent.click(r.getByRole('button',{name:'确认身份'}));
await waitFor(()=>assert.match(r.getByTestId('identity-confirmation').textContent||'',/已由 pharmacist 于 2026-10-28 10:00 确认/));
// The hidden authority value is never sent and so never cleared.
for (const post of posts) assert.equal(Object.prototype.hasOwnProperty.call(post.body.patch??{},'authority_level'),false);
assert.equal(current.card.authority_level,'guideline_body');
fireEvent.change(r.getByLabelText('本院标识'),{target:{value:'hospital-a'}});
fireEvent.click(r.getByRole('button',{name:'设为本院在用厂家'}));
await waitFor(()=>assert.ok(r.getByText('本院在用：hospital-a')));
assert.equal(posts[2].body.preferences_revision,0);
fireEvent.click(r.getByRole('button',{name:'核对记录（0）'}));
assert.ok(r.getByRole('list',{name:'核对记录'}));
fireEvent.click(r.getByRole('button',{name:'修改身份'}));
await waitFor(()=>assert.ok(!(r.getByLabelText('通用名') as HTMLInputElement).disabled));
assert.equal(changed,4);
cleanup();

const {default:FileTable}=await import('./FileTable');
const table=render(<FileTable isAdmin category="my_files" folderId={null} scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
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
// Ordinary members keep the document-type filter; only the governance filters are admin-only.
urls.length=0;
const memberTable=render(<FileTable category="my_files" folderId={null} scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
await waitFor(()=>assert.ok(urls.some(u=>u.includes('/library/files?'))));
fireEvent.keyDown(memberTable.getByTestId('library-doc-type-filter'),{key:'ArrowDown'});
await waitFor(()=>assert.ok(memberTable.getByRole('option',{name:'药品说明书（含候选）'})));
fireEvent.click(memberTable.getByRole('option',{name:'药品说明书（含候选）'}));
await waitFor(()=>assert.ok(urls.some(u=>u.includes('/library/files?') && u.includes('doc_type=drug_label'))));
assert.ok(urls.filter(u=>u.includes('/library/files?')).every(u=>!u.includes('identity_state=')));
cleanup();
current={...current,source_snapshot:{...card.source_snapshot,projection_id:'changed'}};
const stale=render(<Harness/>);
await waitFor(()=>assert.ok(stale.getByRole('status').textContent?.includes('原文已重新识别')));
assert.ok((stale.getByRole('button',{name:'确认身份'}) as HTMLButtonElement).disabled);
assert.ok((stale.getByRole('button',{name:'用法用量 p2'}) as HTMLButtonElement).disabled);
cleanup();
current={...current,source_snapshot:card.source_snapshot,stale_filename_fields:['product.generic_name']};
const renamed=render(<Harness/>);
await waitFor(()=>assert.match(renamed.getByRole('status').textContent||'',/文件名已更改/));
fireEvent.change(renamed.getByLabelText('核对说明'),{target:{value:'核对改名后身份'}});
assert.ok((renamed.getByRole('button',{name:'确认身份'}) as HTMLButtonElement).disabled);
assert.ok(!(renamed.getByRole('button',{name:'用法用量 p2'}) as HTMLButtonElement).disabled);
assert.ok(renamed.getByRole('button',{name:'重新识别'}));
cleanup();
console.log('DocumentIdentityDrawer DOM: precheck, confirm, preferences, merged section pages, embedded preview, no authority/delegate, server filters passed');

}
void main().catch(e=>{console.error(e);process.exitCode=1;});
