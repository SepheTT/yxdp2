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
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const {render,fireEvent,waitFor,cleanup,act} = require('@testing-library/react') as typeof import('@testing-library/react');
// Paging through 247 rendered rows can exceed the default 1s wait on shared CI runners;
// this only raises the upper bound for UI convergence, assertions are unchanged.
(require('@testing-library/react') as typeof import('@testing-library/react')).configure({asyncUtilTimeout:5000});
const apiPath = require.resolve('@/lib/api');
const actual = require('@/lib/api');
const queries: any[] = [];
const folderQueries: any[] = [];
let delayed: ((value: any) => void) | undefined;
const rows = Array.from({length:247},(_,i)=>({file_id:`drug-${i}`,original_name:`合成说明书-${i}.pdf`,
  folder_id:'drugs',visibility_scope:'user',source_channel:'library_upload',doc_type:'drug_label',
  lifecycle_status:'active',index_status:'success',availability_state:'ready_with_warnings',is_searchable:true}));
const guides = Array.from({length:33},(_,i)=>({...rows[0],file_id:`guide-${i}`,folder_id:'guides',original_name:`合成指南-${i}.pdf`,
  doc_type:'guideline',index_status:i<3?'failed':'success',is_searchable:i>=3,availability_state:i<3?'failed':'ready'}));
const system = Array.from({length:24},(_,i)=>({...rows[0],file_id:`system-${i}`,folder_id:'system',visibility_scope:'system'}));
function filtered(q: any) {
  let data = q.category==='system_knowledge_base' || q.scope==='system' ? system : [...rows,...guides];
  if(q.folder_id) data=data.filter(r=>r.folder_id===q.folder_id);
  if(q.q) data=data.filter(r=>r.original_name.includes(q.q));
  return data;
}
require.cache[apiPath] = {id:apiPath,filename:apiPath,loaded:true,exports:{...actual,
  getFeatureFlags:async()=>({system_kb_tab:true}),
  listLibraryFolders:async(scope: any,q: any)=>{
    folderQueries.push({scope,...q});
    return {folders:[['drugs','药品说明书'],['guides','测试用指南'],['system','系统指南']].map(([folder_id,folder_name])=>({
      folder_id,folder_name,parent_folder_id:null,visibility_scope:folder_id==='system'?'system':'user',
      file_count:filtered({...q,scope:scope==='system_kb'?'system':scope,folder_id}).length}))};
  },
  listLibraryFiles:async(q: any)=>{
    queries.push(q);
    if(q.folder_id==='drugs' && q.q==='延迟') return new Promise(resolve=>{delayed=resolve;});
    const data=filtered(q);
    return {items:data.slice((q.page-1)*20,q.page*20),total:data.length,excluded_other_count:q.reference_documents_only && q.folder_id==='guides' && !q.q ? 33 : 0,page:q.page,page_size:20};
  },
}} as never;
const {default: Picker} = require('./EnhancedFilePicker');
async function main() {
  const view=render(<Picker open referenceDocumentsOnly maxFiles={100} onClose={()=>{}} onConfirm={()=>{}} />);
  const folder = (name: string) => view.getByRole('button',{name:new RegExp(name)});
  const pagination=()=>view.getByTestId('picker-pagination');
  await waitFor(()=>assert.ok(folder('药品说明书').textContent?.includes('可选 247')));
  fireEvent.click(folder('药品说明书'));
  await waitFor(()=>assert.equal(pagination().textContent?.includes('共 247 个文件，第 1/13 页'),true));
  assert.equal(view.getByTestId('picker-file-list').querySelectorAll('[data-file-row]').length,20);
  const firstPage=view.getByTestId('picker-file-list').textContent;
  fireEvent.click(view.getByRole('button',{name:'下一页'}));
  await waitFor(()=>assert.match(pagination().textContent ?? '',/第 2\/13 页/));
  assert.notEqual(view.getByTestId('picker-file-list').textContent,firstPage);
  for (let page=3;page<=13;page++) {
    fireEvent.click(view.getByRole('button',{name:'下一页'}));
    await waitFor(()=>assert.match(pagination().textContent ?? '',new RegExp(`第 ${page}/13 页`)));
  }
  assert.equal(view.getByTestId('picker-file-list').querySelectorAll('[data-file-row]').length,7);
  assert.equal((view.getByRole('button',{name:'下一页'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(folder('测试用指南'));
  await waitFor(()=>assert.ok(view.getByRole('link',{name:'33 个文件资料类型为“其他”，去资料库修改类型'})));
  const excludedLink = view.getByRole('link',{name:/去资料库修改类型/});
  const href = new URL(excludedLink.getAttribute('href')!, 'http://localhost');
  assert.equal(href.pathname,'/library');
  assert.equal(href.searchParams.get('folder_id'),'guides');
  assert.equal(href.searchParams.get('scope'),'user');
  await waitFor(()=>assert.match(pagination().textContent ?? '',/共 33 个文件，第 1\/2 页/));
  assert.equal(view.getByTestId('picker-file-list').querySelectorAll('[data-file-row]').length,20);
  fireEvent.click(view.getByRole('button',{name:'下一页'}));
  await waitFor(()=>assert.match(pagination().textContent ?? '',/第 2\/2 页/));
  assert.equal(view.getByTestId('picker-file-list').querySelectorAll('[data-file-row]').length,13);
  assert.equal((view.getByRole('button',{name:'下一页'}) as HTMLButtonElement).disabled,true);
  fireEvent.change(view.getByPlaceholderText('搜索文件名...'),{target:{value:'指南-32'}});
  fireEvent.click(view.getByRole('button',{name:'搜索'}));
  await waitFor(()=>assert.match(pagination().textContent ?? '',/共 1 个文件，第 1\/1 页/));
  await waitFor(()=>assert.match(folder('测试用指南').textContent ?? '',/可选 1/));
  fireEvent.click(view.getByRole('button',{name:'我的文件'}));
  await waitFor(()=>assert.equal(queries.at(-1).category,'my_files'));
  await waitFor(()=>assert.equal(folderQueries.at(-1).category,'my_files'));
  fireEvent.click(view.getByRole('button',{name:'系统知识库'}));
  await waitFor(()=>assert.match(pagination().textContent ?? '',/共 24 个文件，第 1\/2 页/));
  await waitFor(()=>assert.equal(folderQueries.at(-1).category,'system_knowledge_base'));
  fireEvent.click(view.getByRole('button',{name:'全部'}));
  await waitFor(()=>assert.equal(queries.at(-1).category,undefined));
  fireEvent.click(folder('药品说明书'));
  await waitFor(()=>assert.match(pagination().textContent ?? '',/共 247/));
  fireEvent.change(view.getByPlaceholderText('搜索文件名...'),{target:{value:'延迟'}});
  fireEvent.click(view.getByRole('button',{name:'搜索'}));
  await waitFor(()=>assert.ok(delayed));
  fireEvent.click(folder('测试用指南'));
  await waitFor(()=>assert.match(pagination().textContent ?? '',/共 33/));
  await act(async()=>{delayed!({items:[],total:0,page:1,page_size:20});});
  assert.match(pagination().textContent ?? '',/共 33/,'old folder response must not overwrite current folder');
  assert.match(view.getByTestId('picker-file-list').className,/min-h-0/);
  assert.match(view.getByTestId('picker-file-list').className,/overflow-y-auto/);
  assert.match(pagination().className,/shrink-0/);
  assert.match(view.getByTestId('picker-file-list').parentElement!.className,/min-h-0/);
  assert.ok(queries.every(q=>q.reference_documents_only===true));
  assert.ok(folderQueries.every(q=>q.reference_documents_only===true));
  assert.ok(queries.every(q=>!q.authoring_bindable_only) && folderQueries.every(q=>!q.authoring_bindable_only));
  cleanup();
  // Authoring basis pickers list only what resource binding accepts, counts included.
  queries.length=0; folderQueries.length=0;
  const bindable=render(<Picker open referenceDocumentsOnly authoringBindableOnly maxFiles={100} onClose={()=>{}} onConfirm={()=>{}} />);
  await waitFor(()=>assert.ok(queries.length && folderQueries.length));
  assert.ok(queries.every(q=>q.authoring_bindable_only===true && q.reference_documents_only===true));
  assert.ok(folderQueries.every(q=>q.authoring_bindable_only===true));
  assert.ok(bindable.getByText(/他人的私有文件不能绑定，不会出现在这里/));
  cleanup();
  queries.length=0; folderQueries.length=0;
  const workflow=render(<Picker open maxFiles={100} onClose={()=>{}} onConfirm={()=>{}} />);
  await waitFor(()=>assert.ok(queries.length && folderQueries.length));
  assert.ok(queries.every(q=>q.reference_documents_only===false));
  assert.equal(document.querySelector('a[href*=folder_id]'),null);
  assert.ok(folderQueries.every(q=>q.reference_documents_only===false));
  fireEvent.click(workflow.getByRole('button',{name:/药品说明书/}));
  await waitFor(()=>assert.match(workflow.getByTestId('picker-pagination').textContent ?? '',/共 247 个文件，第 1\/13 页/));
  cleanup();
  console.log('Picker DOM passed: folder counts, 247/33 pagination, search, three categories, stale response and scroll constraints.');
}
main().catch(error=>{console.error(error);cleanup();process.exitCode=1;});
