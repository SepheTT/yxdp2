import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/'});
for (const [key,value] of Object.entries({window:dom.window, self:dom.window, document:dom.window.document,
  navigator:dom.window.navigator, HTMLElement:dom.window.HTMLElement, HTMLInputElement:dom.window.HTMLInputElement, Element:dom.window.Element,
  Node:dom.window.Node, NodeFilter:dom.window.NodeFilter, DocumentFragment:dom.window.DocumentFragment,
  MutationObserver:dom.window.MutationObserver, Event:dom.window.Event, CustomEvent:dom.window.CustomEvent,
  getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const {render, fireEvent, waitFor, cleanup} = require('@testing-library/react') as typeof import('@testing-library/react');
const apiPath = require.resolve('@/lib/api');
const actual = require('@/lib/api');
const queries: Array<Record<string,unknown>> = [];
const creations: Array<Record<string,unknown>> = [];
let reviewFailure = false;
const options={objects:['question','table'].map(id=>({id,available:true,note:''})),table_children:[],batch_children:[],templates:[],operations:[],workflow_available:true};

require.cache[apiPath] = {id:apiPath, filename:apiPath, loaded:true, exports:{...actual,
  getFeatureFlags:async()=>({}),
  getFeatureFlagsResult:async()=>({available:true,statusUnknown:false,flags:{general_workflow_v2:true}}),
  getGeneralAuthoringReadiness:async()=>({authoring_ready:true}),
  getSkillBriefOptions:async()=>options,
  createGeneralAuthoringSession:async(payload:Record<string,unknown>)=>{creations.push(payload);if (reviewFailure) throw new Error("request_failed");return {session_id:'new',request_id:'new',object_type:payload.object_type,operation:'create',
    state:'ready',revision:0,current:null,can_undo:false,validation:{blocking:[]},conversation:[],authoring_route_ready:true,runtime_model_ready:true,
    resources:[],available_resources:[],resource_mode:'editable'};},
  listLibraryFolders:async()=>({folders:[]}),
  getSelectableKb:async()=>[],
  listLibraryFiles:async(query:Record<string,unknown>)=>{queries.push(query);return {items:[],total:0,page:1,page_size:20};},
}} as never;
const {default: EnhancedFilePicker}=require('@/components/skill-editor/EnhancedFilePicker');
const {default: FileBindingPicker}=require('@/components/skill-editor/FileBindingPicker');
const {SkillBriefEditor}=require('./SkillBriefEditor');
const {AuthoringSessionPanel}=require('./AuthoringSessionPanel');
const {AuthoringTableBatchNotice}=require('@/components/skill-editor/AuthoringTableBatchNotice');
const {draftBriefExamples}=require('./skill-brief-examples');

async function main() {
  render(<EnhancedFilePicker open referenceDocumentsOnly onClose={()=>{}} onConfirm={()=>{}} />);
  await waitFor(()=>assert.ok(queries.length));
  assert.ok(queries.every(q=>q.reference_documents_only===true));
  cleanup(); queries.length=0;
  render(<FileBindingPicker open onClose={()=>{}} onSelect={()=>{}} boundFileIds={new Set()} />);
  await waitFor(()=>assert.ok(queries.length));
  assert.ok(queries.every(q=>q.reference_documents_only===true));
  cleanup();queries.length=0;
  render(<FileBindingPicker open bindingRole="sample" onClose={()=>{}} onSelect={()=>{}} boundFileIds={new Set()} />);
  await waitFor(()=>assert.ok(queries.length));
  assert.ok(queries.every(q=>q.reference_documents_only===false), 'samples must remain selectable as samples');
  cleanup();
  const ch={object:'table',source:'runtime',result:'json',multiple_steps:false,batch_child:null};
  let changed: typeof ch | undefined;
  const view=render(<SkillBriefEditor value="逐行审核表格" onChange={()=>{}} choices={ch} onChoicesChange={(v:typeof ch)=>{changed=v;}}
    options={{objects:[{id:'table',available:true,note:''}],table_children:[],batch_children:[],templates:[],operations:[],workflow_available:true}}
    examples={draftBriefExamples} />);
  assert.match(view.getByLabelText('单对象审核者').textContent ?? '', /一起创建单对象审核/);
  assert.match(view.container.textContent ?? '', /无需再次描述需求/);
  fireEvent.change(view.getByLabelText('单对象审核者'),{target:{value:''}});
  assert.equal(changed?.batch_child,null);
  cleanup();
  const pending=render(<AuthoringTableBatchNotice metadata={{table_batch_intent:{}}} />);
  assert.match(pending.container.textContent ?? '', /先试跑、核对并发布/);cleanup();
  const ready=render(<AuthoringTableBatchNotice metadata={{table_batch_intent:{},table_batch_entry:{editor_url:'/skill-studio/flow/batch?version_id=exact'}}} />);
  assert.equal(ready.getByRole('link').getAttribute('href'),'/skill-studio/flow/batch?version_id=exact');cleanup();
  const panel=render(<AuthoringSessionPanel session={{session_id:'s',request_id:'r',object_type:'skill',operation:'create',
    state:'applied_unpublished',revision:1,current:{},can_undo:false,validation:{blocking:[]},conversation:[],
    authoring_route_ready:true,runtime_model_ready:true,resources:[],available_resources:[],resource_mode:'editable',
    bound_resources:[{doc_id:'d',display_name:'已读回指南'}]}} onSessionChange={()=>{}} />);
  assert.match(panel.getByTestId('authoring-bound-resources').textContent ?? '', /已绑定 1 份：已读回指南/);
  cleanup();
  const navPath=require.resolve('next/navigation');
  require.cache[navPath]={id:navPath,filename:navPath,loaded:true,exports:{useRouter:()=>({push:()=>{}}),useSearchParams:()=>new URLSearchParams('kind=skill')}} as never;
  const pickerPath=require.resolve('@/components/skill-editor/EnhancedFilePicker');
  require.cache[pickerPath]={id:pickerPath,filename:pickerPath,loaded:true,exports:{__esModule:true,ROLE_LABELS:{reference:'参考依据'},default:({open,onConfirm}:{open:boolean;onConfirm:(v:unknown[])=>void})=>open ?
    <button onClick={()=>onConfirm([{file:{file_id:'guide',original_name:'已选指南'},role:'reference'}])}>选择合成指南</button> : null}} as never;
  Object.defineProperty(globalThis,'sessionStorage',{value:dom.window.sessionStorage,configurable:true});
  const {CapabilityAuthoringShell}=require('./CapabilityAuthoringShell');
  const shell=render(<CapabilityAuthoringShell />);
  await waitFor(()=>assert.ok(shell.getByRole('button',{name:/资料问答/})));
  fireEvent.click(shell.getByRole('button',{name:/资料问答/}));
  fireEvent.change(shell.getByLabelText('资料从哪里来'),{target:{value:'bound'}});
  fireEvent.change(shell.getByLabelText('写下你的需求'),{target:{value:'按资料核对，不估算。'}});
  fireEvent.click(shell.getByRole('button',{name:'绑定已有资料'}));
  fireEvent.click(shell.getByRole('button',{name:'选择合成指南'}));
  fireEvent.change(shell.getByLabelText('资料从哪里来'),{target:{value:'runtime'}});
  assert.match(shell.container.textContent ?? '', /已选指南/);
  await waitFor(()=>assert.equal((shell.getByRole('button',{name:'整理需求，先核对'}) as HTMLButtonElement).disabled,false));
  fireEvent.click(shell.getByRole('button',{name:'整理需求，先核对'}));
  await waitFor(()=>assert.equal(creations.length,1));
  assert.deepEqual(creations[0].resources,[{file_id:'guide',role:'reference'}], 'switching runtime input must not silently discard selected knowledge');
  cleanup(); dom.window.sessionStorage.clear();
  const tableShell=render(<CapabilityAuthoringShell />);
  fireEvent.click(tableShell.getByRole('button',{name:/独立表格/}));
   fireEvent.click(tableShell.getByRole('button',{name:'绑定已有资料'}));
   fireEvent.click(tableShell.getByRole('button',{name:'选择合成指南'}));
  fireEvent.change(tableShell.getByLabelText('写下你的需求'),{target:{value:'逐行审核表格，无依据需人工。'}});
  await waitFor(()=>assert.equal((tableShell.getByRole('button',{name:'整理需求，先核对'}) as HTMLButtonElement).disabled,false));
  fireEvent.click(tableShell.getByRole('button',{name:'整理需求，先核对'}));
  await waitFor(()=>assert.equal(creations.length,2));
  assert.equal((creations[1].brief_choices as {source: string}).source, 'runtime');
   assert.deepEqual(creations[1].resources, [{file_id:'guide',role:'reference'}]);
   assert.equal(creations[1].object_type,'skill', 'one brief must create its reviewer without a prior published selection');
  cleanup();
  const documentEditor=render(<SkillBriefEditor value="整理儿科条目并导出 Excel" onChange={()=>{}} choices={{object:'document',source:'bound',result:'file',multiple_steps:false}} onChoicesChange={()=>{}} options={options} examples={draftBriefExamples} />);
  assert.match(documentEditor.container.textContent ?? '', /运行时无需上传/);
  assert.match(documentEditor.container.textContent ?? '', /逐行原文依据和 Excel 下载/);
  cleanup();
  console.log('Authoring gaps DOM: formal-reference pickers, sample separation, paired table creation, exact batch link and binding readback passed');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
