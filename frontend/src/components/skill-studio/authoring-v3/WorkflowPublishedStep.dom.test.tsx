import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {AuthorResultView, SavedVersionPreviewDetail} from '@/lib/api';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/skill-studio/create',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLSelectElement','HTMLTextAreaElement','Element','Node','Event','MouseEvent','localStorage'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
function mock(path:string,exports:unknown){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
mock('@/components/skill-run/UserTableReviewSummary',{UserTableReviewSummary:()=>React.createElement('p',null,'逐组结果')});
mock('@/components/skill-run/BatchReportCard',{BatchReportCard:({onConfirmed}:{onConfirmed:()=>void})=>React.createElement('button',{onClick:onConfirmed},'确认汇总')});
type ReactRoot={render(node:React.ReactNode):void;unmount():void};
// `react-dom/client` ships no types in this build.
const {createRoot}=require('react-dom/client') as {createRoot(container:Element):ReactRoot};
const {act}=require('react') as {act:(fn:()=>unknown)=>Promise<void>};
mock('next/navigation', {useRouter: () => ({})});
let pickerProps: any;
mock('@/components/skill-editor/LibraryMaterialPicker', {
  LibraryMaterialPicker: (props: any) => {
    pickerProps = props;
    return props.open ? React.createElement('button', {
      onClick: () => { props.onSelect({file_id: 'library-table', original_name: '样例.csv'}); props.onClose(); },
    }, '选择样例.csv') : null;
  },
});
const ui=require('./workflow-published-step-ui') as typeof import('./workflow-published-step-ui');

let root:ReturnType<typeof createRoot>|null=null;
afterEach(async()=>{await act(()=>root?.unmount());root=null;document.body.innerHTML='';});
async function render(element:React.ReactElement){const host=document.createElement('div');document.body.appendChild(host);root=createRoot(host);await act(()=>root!.render(element));return host;}
function button(host:HTMLElement,text:string){const found=[...host.querySelectorAll('button')].find(b=>b.textContent?.includes(text));assert.ok(found,text);return found as HTMLButtonElement;}
async function click(el:HTMLElement){await act(async()=>{el.dispatchEvent(new dom.window.MouseEvent('click',{bubbles:true}));});}
async function choose(el:HTMLSelectElement|HTMLInputElement,value?:string){await act(async()=>{
  if(value!==undefined){const setter=Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value')!.set!;setter.call(el,value);}
  if(el instanceof dom.window.HTMLInputElement){el.click();return;}
  el.dispatchEvent(new dom.window.Event('change',{bubbles:true}));});}

const options=[
  {skill_id:'s1',version_id:'v1',label:'处方逐行审核',version_label:'V2',private_only:false,policy:null},
  {skill_id:'s2',version_id:'v2',label:'表格检查',version_label:'V1',private_only:true,policy:{grouping:'group',group_key_field:'处方号',group_continuation:'previous',check_fields:{c:['药品']}}},
];

test('author picks a published reviewer and grouping without a free-text report requirement', async()=>{
  const calls:any[]=[];
  const action=async(name:string,payload?:any)=>{calls.push([name,payload]);return name==='available_workflow_table_steps'?{options,preselected:'v1'}:null;};
  const host=await render(React.createElement(ui.TableBatchConfiguration,{data:{kind:'table_batch'},action:action as any,locked:false}));
  await click(button(host,'选择每行使用的已发布技能'));
  const select=host.querySelector('select[aria-label="每行使用的技能"]') as HTMLSelectElement;
  assert.equal(select.value,'v1');
  assert.ok(host.textContent!.includes('表格检查 · V1 · 仅自己可用'));
  assert.ok(!/skill_id|version_id|policy|汇总要求/.test(host.textContent!));
  assert.equal(host.querySelector('textarea'), null);
  await choose(host.querySelector('input[name="table-grouping"]') as HTMLInputElement);
  await click(button(host,'确认技能和分组'));
  assert.deepEqual(calls.at(-1),['confirm_workflow_requirements',{skill_id:'s1',version_id:'v1',grouping:'row'}]);
  await choose(select,'v2');
  assert.ok(host.textContent!.includes('这个技能要求同一编号的多行合为一组'));
  await click(button(host,'确认技能和分组'));
  assert.equal(calls.at(-1)[1].grouping,'group');
});

test('every trial of the current version (repeat, second table) can confirm its summary and recheck review', async()=>{
  const calls:any[]=[];
  const action=async(name:string,payload?:any,base?:any)=>{calls.push([name,payload,base]);return null;};
  const current={version_id:'ver',run_id:'run'};
  const host=await render(React.createElement(ui.TableBatchResult,{preview:{run_id:'repeat-run',skill_version_id:'ver',status:'success'} as any,action:action as any,current}));
  assert.ok(host.textContent!.includes('交审前请生成并确认这次试跑的汇总报告'));
  await click(button(host,'确认汇总'));
  assert.deepEqual(calls.at(-1),['refresh_review_eligibility',{},current]);
  await act(()=>root!.render(React.createElement(ui.TableBatchResult,{preview:{run_id:'old',skill_version_id:'older',status:'success'} as any,action:action as any,current})));
  assert.ok(!host.textContent!.includes('确认汇总'));
  const withheld={run_id:'run',skill_version_id:'ver',status:'success',workspace_result:{kind:'table_batch',report:{items:[{result_unavailable:true},{}]}}};
  await act(()=>root!.render(React.createElement(ui.TableBatchResult,{preview:withheld as any,action:action as any,current})));
  assert.ok(host.textContent!.includes('有 1 组的结果无法核对'));
  assert.ok(!host.textContent!.includes('逐组结果'));
});

test('replacing the step is offered without reading the trial and can start the revision', async()=>{
  const calls:any[]=[];let revised=0;
  const action=async(name:string,payload?:any,base?:any)=>{calls.push([name,payload,base]);return null;};
  const current={version_id:'ver',run_id:'run'};
  const props=(adapter_view:any,impactMessage?:string)=>({workspace:{adapter_view} as any,current,action:action as any,disabled:false,impactMessage,onRevise:()=>{revised+=1;}});
  const host=await render(React.createElement(ui.PublishedStepRevision,props({kind:'table_batch',pinned_step:{label:'处方逐行审核',newer_version_label:'V3'}})));
  assert.ok(host.textContent!.includes('已发布V3，本流程仍用原版本'));
  assert.ok(!host.textContent!.includes('核对换用技能后的试跑'));
  await act(()=>root!.render(React.createElement(ui.PublishedStepRevision,props({kind:'encounter_batch',step_changes:{skill_id:'s2',version_id:'v2'}}))));
  await click(button(host,'核对换用技能后的试跑'));
  await act(()=>root!.render(React.createElement(ui.PublishedStepRevision,props({kind:'encounter_batch',step_changes:{skill_id:'s2',version_id:'v2'}},'从检查起重新执行。'))));
  await click(button(host,'确认换用，再试一次'));
  assert.equal(revised,2);
  await act(()=>root!.render(React.createElement(ui.PublishedStepRevision,props({kind:'step_chain'}))));
  assert.equal(host.textContent,'');
});

test('a revision can replace the reviewer; another trial is not offered the step change', async()=>{
  const calls:any[]=[];
  const action=async(name:string,payload?:any,base?:any)=>{calls.push([name,payload,base]);return name==='available_workflow_table_steps'?{options}:null;};
  const current={version_id:'ver',run_id:'run'};
  const host=await render(React.createElement(ui.StepChange,{data:{kind:'table_batch'},action:action as any,current,kind:'table_batch'}));
  await click(button(host,'查看可换用的技能'));
  await choose(host.querySelector('select[aria-label="换用的技能"]') as HTMLSelectElement,'v2');
  await click(button(host,'换用这个技能'));
  assert.deepEqual(calls.at(-1),['change_workflow_step',{skill_id:'s2',version_id:'v2'},current]);
  await act(()=>root!.render(React.createElement(ui.StepChange,{data:{kind:'table_batch',step_changes:{skill_id:'s2',version_id:'v2'}},action:action as any,current,kind:'table_batch'})));
  await click(button(host,'不换了'));
  assert.deepEqual(calls.at(-1),['cancel_workflow_step_change',{},current]);
});

test('a three-step chain offers private steps and confirms every step', async()=>{
  const {workflowWorkspaceUi}=require('./workflow-workspace-ui') as typeof import('./workflow-workspace-ui');
  const calls:any[]=[];
  const action=async(name:string,payload?:any)=>{calls.push([name,payload]);};
  const draft={workspace:{adapter_view:{kind:'step_chain',steps:[{text:'先整理。'},{text:'再据此检查。'},{text:'再据此写提示。'}]}}};
  const host=await render(React.createElement(workflowWorkspaceUi.Configuration,{draft:draft as any,action:action as any,disabled:false,locked:false,
    shape:undefined,setShape:()=>{},material:null,onMaterial:()=>{}}));
  assert.ok(host.textContent!.includes('第三步'));
  assert.ok(!host.textContent!.includes('使用已发布技能'));
  assert.equal(host.querySelectorAll('input[type="radio"]').length,0);
  await click(button(host,'确认三步和第一步栏目'));
  assert.deepEqual(calls,[['confirm_workflow_requirements',{steps:[{source:'private',text:'先整理。',columns:['要点']},
    {source:'private',text:'再据此检查。'},{source:'private',text:'再据此写提示。'}]}]]);
});

test('unassigned original text is visible and can be assigned in editable steps', async () => {
  const {workflowWorkspaceUi} = require('./workflow-workspace-ui') as typeof import('./workflow-workspace-ui');
  const {fireEvent} = require('@testing-library/react');
  const calls: unknown[] = [];
  const action = async (name: string, payload?: unknown) => { calls.push([name, payload]); };
  const draft = {workspace: {adapter_view: {kind: 'step_chain',
    unassigned_quotes: ['只取第二段摘要。'],
    steps: [{text: '先整理。'}, {text: '再据此检查。'}, {text: '改成短句。'}]}}};
  function Configuration() {
    const [shape, setShape] = React.useState<React.ComponentProps<typeof workflowWorkspaceUi.Configuration>['shape']>();
    return React.createElement(workflowWorkspaceUi.Configuration, {draft: draft as any,
      action: action as any, disabled: false, locked: false, shape, setShape, material: null, onMaterial: () => {}});
  }
  const host = await render(React.createElement(Configuration));
  assert.match(host.querySelector('[role="status"]')!.textContent || '', /只取第二段摘要/);
  const edited = '只取第二段摘要，改成短句。';
  await act(() => fireEvent.change(host.querySelector('[aria-label="第三步要求"]'), {target: {value: edited}}));
  await click(button(host, '确认三步和第一步栏目'));
  assert.deepEqual(calls, [['confirm_workflow_requirements', {steps: [
    {source: 'private', columns: ['要点'], text: '先整理。'}, {source: 'private', text: '再据此检查。'},
    {source: 'private', text: edited},
  ]}]]);
});

test('the last step opens the first step file excerpt through the chain result page', async t => {
  const {workflowWorkspaceUi} = require('./workflow-workspace-ui') as typeof import('./workflow-workspace-ui');
  const ref = 'step_1:file-r';
  const excerpt = '首步文件中的合成原文。';
  const fetchSource = t.mock.method(globalThis, 'fetch', async (_input: RequestInfo | URL) => Response.json({
    success: true, data: {file_unit_ordinal: 1, file_unit_excerpt: excerpt},
  }));
  const resultView: AuthorResultView = {
    schema: 'result_view/v1', source: 'author', kind: 'sections', show: 'all', state: 'done', state_label: '',
    reasons: [], notes: [], conclusion: null, fields: [], revision: 0, stale_edits: [], editable: false,
    sections: ['第一步', '第二步', '第三步'].map((title, index) => ({
      key: `step_${index + 1}`, title, cited: true, text: `${title}结果。`, sources: [ref], unverified: false,
    })),
    refs: {[ref]: {source_ref: ref, locator_kind: 'file_unit', ordinal: 1, document_name: '原始文件.txt'}},
  };
  const preview = {run_id: 'chain-run', workspace_result: {kind: 'step_chain', complete: true}, result_view: resultView};
  const page = workflowWorkspaceUi.renderResult(preview as unknown as SavedVersionPreviewDetail);
  assert.ok(React.isValidElement(page));
  const host = await render(page);
  const lastStep = [...host.querySelectorAll('section')].find(section => section.querySelector('h3')?.textContent === '第三步');
  const citation = lastStep?.querySelector<HTMLButtonElement>('button[data-author-citation]');
  assert.ok(citation);
  await click(citation);
  assert.equal(fetchSource.mock.callCount(), 1);
  assert.match(String(fetchSource.mock.calls[0].arguments[0]), /\/skill-runs\/chain-run\/knowledge-sources\/step_1%3Afile-r\/meta$/);
  const sourcePanel = host.querySelector('aside[aria-label="出处"]');
  assert.ok(sourcePanel?.textContent?.includes('原文第 1 段'));
  assert.ok(sourcePanel?.textContent?.includes(excerpt));
});

test('table batch offers the shared library picker with the authoring read filter', async () => {
  const calls: unknown[] = [];
  const selected: unknown[] = [];
  const mapping = {sheet: 'Sheet1', header_rows: [1], data_start_row: 2, column_mapping: {}};
  const action = async (name: string, payload: unknown) => {
    calls.push([name, payload]);
    if (name === 'inspect_workflow_table') return {sheets: ['Sheet1'], fields: {}, mapping, columns: []};
    if (name === 'preview_workflow_table') return {ready: true, counts: {objects: 2, rows: 2, missing_group_keys: 0},
      samples: [], selection_digest: 'selection'};
    return {material_id: 'material', material_revision: 'selection'};
  };
  const host = await render(React.createElement(ui.TableBatchPicker, {
    data: {kind: 'table_batch', table_settings: {grouping: 'row', policy: null}},
    slot: 'primary', action: action as any, onSelect: value => selected.push(value), onClose: () => {},
  }));
  await click(button(host, '从资料库选择表格'));
  assert.equal(pickerProps.authoringBindableOnly, true);
  assert.deepEqual(pickerProps.extensions, ['.xlsx', '.csv']);
  await click(button(host, '选择样例.csv'));
  assert.match(host.textContent || '', /已选：样例\.csv/);
  await click(button(host, '预览审核对象'));
  await click(button(host, '用这份表试跑'));
  assert.deepEqual(calls.map(call => (call as unknown[])[0]), [
    'inspect_workflow_table', 'preview_workflow_table', 'confirm_workflow_material',
  ]);
  assert.equal((calls[0] as [string, {file_id: string}])[1].file_id, 'library-table');
  assert.deepEqual(selected, [{id: 'material', revision: 'selection', label: '试用表格'}]);
});
