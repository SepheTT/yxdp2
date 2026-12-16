import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/'});
for (const [key,value] of Object.entries({window:dom.window,self:dom.window,document:dom.window.document,
  navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,
  Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,
  DocumentFragment:dom.window.DocumentFragment,MutationObserver:dom.window.MutationObserver,
  Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) {
  Object.defineProperty(globalThis,key,{value,configurable:true});
}
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const {render,fireEvent,waitFor,cleanup,act} = require('@testing-library/react') as typeof import('@testing-library/react');
const apiPath = require.resolve('@/lib/api');
const actual = require('@/lib/api');

const files = [
  {file_id:'one',doc_id:'d1',original_name:'合成指南.pdf',owner_user_id:'owner',visibility_scope:'user',doc_type:'other',lifecycle_status:'active',source_channel:'library_upload',file_size_bytes:20},
  {file_id:'two',doc_id:'d2',original_name:'合成说明书.pdf',owner_user_id:'owner',visibility_scope:'user',doc_type:'other',lifecycle_status:'active',source_channel:'library_upload',file_size_bytes:20},
  {file_id:'shared',doc_id:'d3',original_name:'共享资料.pdf',owner_user_id:'owner',visibility_scope:'shared',doc_type:'other',lifecycle_status:'active',source_channel:'library_upload',file_size_bytes:20},
];
const requests: any[]=[];
let result:any={batch_id:'synthetic',success_count:1,failed_count:1,results:[
  {file_id:'one',status:'success',old_doc_type:'other',new_doc_type:'guideline'},
  {file_id:'two',status:'failed',reason:'PERMISSION_DENIED'}]};
require.cache[apiPath]={id:apiPath,filename:apiPath,loaded:true,exports:{...actual,
  listLibraryFiles:async()=>({items:files,total:files.length,page:1,page_size:20}),
  batchUpdateLibraryDocType:async(body:any)=>{requests.push(body);files[0].doc_type=body.doc_type;return result;},
}} as never;
const {default:FileTable}=require('./FileTable');
async function main(){
  let view=render(<FileTable currentUserId="owner" category="my_files" folderId="folder" scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
  await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成指南.pdf'})));
  assert.equal((view.getByRole('checkbox',{name:'选择 共享资料.pdf'}) as HTMLInputElement).disabled,false);
  fireEvent.click(view.getByRole('checkbox',{name:'选择 合成指南.pdf'}));
  fireEvent.click(view.getByRole('checkbox',{name:'选择 合成说明书.pdf'}));
  fireEvent.click(view.getByRole('button',{name:'修改资料类型'}));
  fireEvent.keyDown(view.getByRole('combobox',{name:'批量资料类型'}),{key:'ArrowDown'});
  await waitFor(()=>assert.equal(view.getAllByRole('option').length,6));
  fireEvent.click(view.getByRole('option',{name:'指南'}));
  assert.equal((view.getByRole('button',{name:'确认修改'}) as HTMLButtonElement).disabled,true);
  fireEvent.change(view.getByRole('textbox',{name:'修改原因'}),{target:{value:'纠正误标'}});
  fireEvent.click(view.getByRole('button',{name:'确认修改'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 1 个，失败 1 个/));
  assert.match(view.getByRole('status').textContent||'',/合成说明书.pdf：没有修改权限/);
  assert.deepEqual(requests[0].file_ids,['one','two']);
  assert.equal(requests[0].doc_type,'guideline');
  assert.match(requests[0].batch_id,/^[0-9a-f-]{36}$/);
  await waitFor(()=>assert.equal((view.getByRole('checkbox',{name:'选择 合成指南.pdf'}) as HTMLInputElement).checked,false));
  assert.equal((view.getByRole('checkbox',{name:'选择 合成说明书.pdf'}) as HTMLInputElement).checked,true);
  assert.ok(view.getAllByText('指南').length);
  cleanup();
  view=render(<FileTable currentUserId="admin" isAdmin folderId="folder" scope="system" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
  await waitFor(()=>assert.equal((view.getByRole('checkbox',{name:'选择 共享资料.pdf'}) as HTMLInputElement).disabled,false));
  fireEvent.click(view.getByRole('checkbox',{name:'全选本页可修改文件'}));
  assert.match(view.getByText(/已选 3 个文件/).textContent||'',/已选 3/);
  cleanup();
  console.log('Batch doc type DOM: owner/admin selection, types, confirmation, result counts, reason and refreshed type passed.');
}
void main().catch(e=>{console.error(e);process.exitCode=1;});
