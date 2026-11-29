import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost', pretendToBeVisual: true });
for (const key of ['window','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent'] as const)
  Object.defineProperty(globalThis,key,{ value:dom.window[key],configurable:true });
Object.assign(globalThis,{ React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window) });
globalThis.fetch=async()=>{throw new Error('Unexpected live fetch');};
function mock(path:string,exports:unknown){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let child:any, form:any, calls:string[]=[];
mock('next/link',{__esModule:true,default:({href,children,...rest}:any)=><a href={href} {...rest}>{children}</a>});
mock('@/lib/api',{ getUnifiedSkillRunDetail:async(id:string)=>{calls.push('ordinary:'+id);if(child instanceof Error)throw child;return child;}, getSavedVersionPreview:async(id:string)=>{calls.push(id);if(child instanceof Error)throw child;return child;}, getAuthoringForm:async()=>form,
  getLibraryFile:async(id:string)=>({file_id:id,original_name:'样例.txt',inline_context:'仅设计参考'}) });
mock('@/components/skill-run/RunResultRenderer',{RunResultRenderer:({detail}:any)=><div>子运行原结果：{detail.analysis_result.output}{detail.result_view && <p>统一作者结果：{detail.result_view.fields[0].value}</p>}</div>});
mock('@/components/knowledge-sources/AnswerSourcesWithPreview',{AnswerSourcesWithPreview:({grounding}:any)=><div data-sources>{grounding.sources.map((s:any)=>s.title).join(',')}</div>});
mock('@/components/skill-studio/authoring-v3/TrialCompare',{OutputSample:({file}:any)=><div>参考样例内容：{file?.inline_context}</div>});
const {render,screen,fireEvent,cleanup,waitFor,within}=require('@testing-library/react');
const {WorkflowCardRunResults}=require('./WorkflowCardRunResults');
const {WorkflowCardDetail}=require('./WorkflowCardDetail');
const step={step_id:'a',label:'批量初评',skill_name:'初评能力',skill_id:'child',skill_version_id:'pinned-v1',version_label:'固定旧版',node_map:{container:'each',skill:'body',extracts:[],merge:null}};
const snapshot={steps:[step]};
const trace={format:'general_workflow_v2',nodes:[{node_id:'each',label:'逐项处理',status:'success',item_count:2,item_statuses:[{index:0,status:'success'},{index:1,status:'failed'}]},
  {node_id:'body',iteration_index:0,label:'初评',status:'success',child_run_id:'child-old',child_run_purpose:'studio_eval',outputs_summary:{text:{preview:'有界摘要'}}},
  {node_id:'body',iteration_index:1,label:'初评',status:'failed',error_code:'workflow_skill_failed'}]};
afterEach(()=>{cleanup();calls=[];});
test('table mapping from a historical start step is retained only in a closed settings disclosure',()=>{
  const mapping='{"sheet":"Sheet1","column_mapping":{"名称":"A"}}';
  render(<WorkflowCardRunResults trace={{format:'general_workflow_v2',nodes:[{node_id:'start',type:'start_input',label:'开始',status:'success',
    outputs_summary:{mapping:{preview:mapping},file:{preview:'已选表格'}}}]}} status="success" runId="mapping"/>);
  const details=screen.getByText('查看本次表格的列设置').closest('details')!;
  assert.equal(details.open,false);
  assert.equal(screen.getByText(mapping).closest('details'),details);
  assert.ok(screen.getByText('结果：已选表格'));
  assert.equal(screen.queryByText(`结果：${mapping}`),null);
});
test('an ordinary same-named input is still a result; a truncated table-settings preview stays collapsed',()=>{
  const truncated='{"sheet":"Sheet1","column_mapping":{"名称":"A",';
  render(<WorkflowCardRunResults trace={{format:'general_workflow_v2',nodes:[
    {node_id:'ordinary',type:'start_input',status:'success',outputs_summary:{mapping:{preview:'普通作者写的对应说明'}}},
    {node_id:'table',type:'start_input',status:'success',outputs_summary:{mapping:{preview:truncated}}},
  ]}} status="success" runId="mapping"/>);
  assert.ok(screen.getByText('结果：普通作者写的对应说明'));
  assert.equal(screen.getAllByText('查看本次表格的列设置').length,1);
  assert.equal(screen.getByText(truncated).closest('details')?.open,false);
});
test('empty structured outputs collapse into one readable empty state without raw arrays',()=>{
  render(<WorkflowCardRunResults trace={{format:'general_workflow_v2',nodes:[{node_id:'call',label:'摘录',status:'success',outputs_summary:{artifacts:{count:0,preview:'[]'},source_refs:{count:0,preview:'[]'}}}]}} status="success" runId="empty"/>);
  assert.equal(screen.getAllByText('无可展示的结果摘要。').length,1);
  assert.equal(screen.queryByText(/0 条|\[\]/),null);
  assert.ok(screen.getByText(/这里只显示部分结果摘要，本步没有保存输入摘要/));
});
test('nonempty output and recorded step input metadata are both displayed',()=>{
  render(<WorkflowCardRunResults trace={{format:'general_workflow_v2',nodes:[{node_id:'call',status:'success',provided_field_keys:['question'],outputs_summary:{text:{preview:'禁忌摘录'},object:{preview:'{}'}}}]}} status="success" runId="input"/>);
  assert.ok(screen.getByText(/已填写字段：question/)); assert.ok(screen.getByText('文字结果：禁忌摘录'));
  assert.ok(screen.getByText(/这里只显示本次输入和结果的部分摘要/)); assert.equal(screen.queryByText(/本步没有保存输入摘要/),null);
});
test('per card and per object partial warning distinguishes bounded summary and full child result',async()=>{
  child={run_id:'child-old',run_purpose:'studio_eval',skill_version_id:'pinned-v1',status:'success',output:'真实完整输出',skill_version_snapshot:{version_label:'旧版'}};
  render(<WorkflowCardRunResults snapshot={snapshot} trace={trace} status="success" purpose="studio_eval" runId="parent"/>);
  assert.ok(screen.getByText(/批量初评 · 部分对象未完成/)); assert.ok(screen.getByText('对象 2 · 失败'));
  assert.ok(screen.getByText('文字结果：有界摘要')); assert.ok(screen.getByText(/下游可能继续执行/));
  assert.equal(screen.getAllByRole('button',{name:'打开子运行完整结果',hidden:true}).length,1);
  fireEvent.click(screen.getByRole('button',{name:'打开子运行完整结果',hidden:true}));
  await waitFor(()=>assert.ok(screen.queryByText('子运行原结果：真实完整输出')));assert.deepEqual(calls,['child-old']);
  assert.ok(screen.getByText('运行版本：旧版 · pinned-v1'));
});
test('child access failure never substitutes parent or another result',async()=>{
  child=new Error('403');render(<WorkflowCardRunResults snapshot={snapshot} trace={trace} status="success" purpose="studio_eval" runId="parent"/>);
  fireEvent.click(screen.getByRole('button',{name:'打开子运行完整结果',hidden:true}));await waitFor(()=>assert.ok(screen.queryByText(/没有访问权限/)));
  assert.equal(screen.queryByText(/子运行原结果/),null);
});
test('a member opening a failed step sees the projected reason without an error code',()=>{
  const reason = '这一步缺少用于检查的原文。';
  const failedEntry = {node_id:'body', iteration_index:1, label:'初评', status:'failed', error_message:reason};
  render(<WorkflowCardRunResults snapshot={snapshot} trace={{...trace,nodes:[...trace.nodes.slice(0,2),failedEntry]}}
    status="failed" purpose="production_review" runId="parent"/>);
  (screen.getByText(/批量初评 · 部分对象未完成/).closest('details') as HTMLDetailsElement).open=true;
  const failedStep = screen.getByText('对象 2 · 失败').closest('details') as HTMLDetailsElement;
  failedStep.open=true;
  assert.equal(within(failedStep).getByRole('alert').textContent,reason);
  assert.equal(within(failedStep).queryByText(/workflow_skill_failed/),null);
});
test('formal child links target existing exact result route',()=>{
  render(<WorkflowCardRunResults snapshot={snapshot} trace={trace} status="success" purpose="production_review" runId="parent"/>);
  assert.equal(screen.getByRole('link',{name:'打开子运行完整结果',hidden:true}).getAttribute('href'),'/skill-runs/child-old');
});
test('old run has original node label and original trace only',()=>{
  render(<WorkflowCardRunResults trace={{format:'general_workflow_v2',nodes:[{node_id:'old',label:'旧分支原标签',status:'failed'}]}} status="failed" runId="old"/>);
  assert.ok(screen.getByText(/没有卡片映射/));assert.ok(screen.getByText(/旧分支原标签/));assert.equal(screen.queryByText(/批量初评/),null);
});
test('public display works with minimal snapshot, old complex definition preserves all nodes',()=>{
  const view=render(<WorkflowCardDetail snapshot={snapshot}/>);assert.ok(screen.getByText(/pinned-v1/));
  view.rerender(<WorkflowCardDetail definition={{format:'general_workflow_v2',nodes:[{id:'branch',label:'旧分支'},{id:'iter',label:'旧循环',type:'iteration',config:{body:{nodes:[{id:'body',label:'旧体内步骤'}]}}}]}}/>);
  assert.ok(screen.getByText(/旧分支/));assert.ok(screen.getByText(/旧体内步骤/));assert.equal(screen.queryByText(/pinned-v1/),null);
});
test('workflow child popup forwards the author result from that exact child',async()=>{
 child={run_id:'child-old',run_purpose:'studio_eval',status:'success',result_view_source:'author',result_view:{fields:[{value:'子运行作者视图'}]},artifacts:[]};
 render(<WorkflowCardRunResults snapshot={snapshot} trace={trace} status="success" purpose="studio_eval" runId="parent"/>);
 fireEvent.click(screen.getByRole('button',{name:'打开子运行完整结果',hidden:true}));
 await waitFor(()=>assert.ok(screen.queryByText('统一作者结果：子运行作者视图')));
});

 test('trial parent opens production child with the ordinary detail API and exact child completion',async()=>{
  child={run_id:'child-old',run_purpose:'production_review',runner_scope:'general',status:'success',events:[],analysis_result:{output:'生产子运行完整结果'}};
  const productionTrace={...trace,nodes:trace.nodes.map(n=>({...n,child_run_purpose:'production_review',result_completion:{state:'incomplete'}}))};
  render(<WorkflowCardRunResults snapshot={snapshot} trace={productionTrace} status="success" purpose="studio_eval" runId="parent"/>);
  assert.ok(screen.getByText('初评 · 没查完'));
  fireEvent.click(screen.getByRole('button',{name:'打开子运行完整结果',hidden:true}));
  await waitFor(()=>assert.ok(screen.queryByText('子运行原结果：生产子运行完整结果')));
  assert.deepEqual(calls,['ordinary:child-old']);
 });

test('a successful card and all successful iterations still show the least complete check result',()=>{
 const allSuccess={...trace,nodes:trace.nodes.map((n:any,i:number)=>i===0?{...n,item_statuses:[{index:0,status:'success'},{index:1,status:'success'}]}:
  {...n,status:'success',child_run_id:`child-${i}`,error_code:undefined,result_completion:{state:i===1?'complete':'incomplete',can_claim_clear:i===1}})};
 render(<WorkflowCardRunResults snapshot={snapshot} trace={allSuccess} status="success" runId="parent"/>);
 assert.ok(screen.getByText('1. 批量初评 · 没查完'));
 assert.ok(screen.getByText('对象 2 · 没查完'));
 assert.equal(screen.queryByText(/已完成/),null);
});
