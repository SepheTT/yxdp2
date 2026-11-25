import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
Object.defineProperty(window,'confirm',{value:()=>true,configurable:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const previews:any[]=[];const prepared:any[]=[];const routes:string[]=[];let failure=false;let retries=0;
const savedItem = {item_index:0,group_key:'x',row_indices:[2,3],verdict:'需人工',attempt:1};
mock('next/navigation',{useRouter:()=>({push:(url:string)=>routes.push(url)})});
mock('@/lib/api',{
  uploadCaseFiles:async()=>['file'],
  inspectTableReview:async()=>({sheets:['CSV'],columns:[{column:'A',label:'分组'},{column:'B',label:'名称'}],fields:{分组:'分组',名称:'名称'},mapping:{sheet:'CSV',header_rows:[1],data_start_row:2,column_mapping:{分组:'A',名称:'B'},mapping_version:'user-table-coordinates/v1',group_key_field:null}}),
  previewTableReview:async(p:any)=>{previews.push(p);return {counts:{objects:1,rows:2,missing_group_keys:0},ready:true,material_hash:'hash',samples:[{rows:[2,3],fields:{分组键:'x'},gaps:[],medications:[],object_rows:[{row:2,fields:{分组:'x',名称:'1'},calculations:{supply_days:{status:'gap',reason:'missing_input',terminology_ref:{content_hash:'internal-hash'}}}},{row:3,fields:{分组:'x',名称:'2'}}]}]};},
  startTableReview:async()=>{throw new Error('Studio preparation must not start production');},
  getTableReviewSummary:async()=>({kind:'user_table_review/v1',can_continue:failure,owner_user_id:'test-owner',status:'success',completion:{notice:'已给出结论 1/2 项（已核对 0，需人工 1，未检查 1）。未检查：结果 1 项——本次检查已达到使用限额。需人工：结果 1 项——依据未核实'},counts:{total:1,需人工:1,...(failure?{technical_failures:1}:{})},items:[{...savedItem,status:failure?'technical_failures':'需人工',execution_status:failure?'failed':'success',retry_available:failure}]}),
  getTableReviewItem:async()=>({...savedItem,status:'需人工',execution_status:'success',
    unchecked_checks:[{label:'核对数量',reason:'本次检查已达到使用限额'}],
    result:{findings:[{verdict:'需人工',reason:'依据未核实',用户栏目:'结果',basis:[{kind:'record',row:2,column_name:'名称',value:'1',quote:'1'},{kind:'kb',document_name:'通用标准',page_no:4,source_ref:'source-one',quote:'真实原文'}]}]}}),
  // An older saved finding remains readable in its authorized item detail; it has no verified batch verdict.
  getResultViewItems:async()=>{
    const row = failure
      ? {state:'not_checked',bucket:'not_finished',display_bucket:'not_finished',display:'没查成',reasons:['这一份没有完成']}
      : {state:'legacy',bucket:'manual',display_bucket:'completed',display:'待人工判断',summary:'依据未核实'};
    return {schema:'result_view/v1',source:'batch',run_id:'run',total:1,counts:{[row.bucket]:1},
      display_counts:{[row.display_bucket]:1},display_total:1,filtered:1,offset:0,
      rows:[{...row,item_index:0,label:'x',child_run_id:null,review_scope:'table_item',view:null}],shape:null,unfinished:false};},
  downloadTableReview:async()=>new Blob(['test']),cancelSkillRun:async()=>({}),rerunFailedTableGroups:async()=>{retries++;failure=false;return {status:'queued'};}
});
const { canExecuteOwnedRun } = require('@/lib/auth-context');
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'test-owner', role: 'member' } }), canExecuteOwnedRun });
const {render,fireEvent,waitFor,cleanup,screen,within}=require('@testing-library/react') as typeof import('@testing-library/react');
const {TableReviewPrepare}=require('./TableReviewPrepare');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
void(async()=>{
  const view=render(<TableReviewPrepare generic skillId="skill" versionId="draft" onPrepared={(v:any)=>prepared.push(v)}/>);
  fireEvent.change(view.getByLabelText('上传审核表'),{target:{files:[new File(['分组,名称\nx,1'],'input.csv',{type:'text/csv'})]}});
  await waitFor(()=>assert.ok(view.getByLabelText('用于合并的编号列')));
  fireEvent.change(view.getByLabelText('用于合并的编号列'),{target:{value:'分组'}});
  fireEvent.click(view.getByRole('button',{name:'预览审核对象'}));
  await waitFor(()=>assert.equal(previews.length,1));
  assert.equal(previews[0].mapping.group_key_field,'分组');
  assert.match(view.container.textContent || '',/审核对象 1 个/);
  assert.doesNotMatch(view.container.textContent || '',/calculations|terminology_ref|internal-hash|missing_input/,'object confirmation must not expose runtime JSON');
  const sourceRow = view.getByRole('table', {name:'原行 2'});
  assert.match(sourceRow.textContent || '',/分组x/);
  assert.match(sourceRow.textContent || '',/名称1/);
  assert.doesNotMatch(view.container.textContent || '',/PPI/);
  assert.equal((view.getByRole('button',{name:'确认测试输入'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(view.getByLabelText('我已核对列对应、合并方式和每份材料'));
  fireEvent.click(view.getByRole('button',{name:'确认测试输入'}));
  await waitFor(()=>assert.equal(prepared.at(-1)?.materialHash,'hash'));
  assert.equal(prepared.at(-1)?.fileId,'file'); assert.equal(routes.length,0);
  fireEvent.change(view.getByLabelText('数据起始行'),{target:{value:'3'}});
  assert.equal(prepared.at(-1),null,'mapping edits invalidate confirmation');
  cleanup();
  const rowFlow=render(<TableReviewPrepare requiredGrouping="row" skillId="skill" versionId="row-flow"/>);
  fireEvent.change(rowFlow.getByLabelText('上传审核表'),{target:{files:[new File(['分组,名称\nx,1'],'input.csv',{type:'text/csv'})]}});
  await waitFor(()=>assert.ok(rowFlow.getByLabelText('用于合并的编号列')));
  assert.equal((rowFlow.getByLabelText('用于合并的编号列') as HTMLSelectElement).disabled,true);
  assert.equal((rowFlow.getByLabelText('用于合并的编号列') as HTMLSelectElement).value,'');
  cleanup();
  const groupFlow=render(<TableReviewPrepare requiredGrouping="group" skillId="skill" versionId="group-flow"/>);
  fireEvent.change(groupFlow.getByLabelText('上传审核表'),{target:{files:[new File(['分组,名称\nx,1'],'input.csv',{type:'text/csv'})]}});
  await waitFor(()=>assert.ok(groupFlow.getByLabelText('用于合并的编号列')));
  assert.equal((groupFlow.getByRole('button',{name:'预览审核对象'}) as HTMLButtonElement).disabled,true);
  fireEvent.change(groupFlow.getByLabelText('用于合并的编号列'),{target:{value:'分组'}});
  assert.equal((groupFlow.getByRole('button',{name:'预览审核对象'}) as HTMLButtonElement).disabled,false);
  cleanup();
  const toolInputs=[{tool:'lookup',label:'查找',inputs:[{key:'name',label:'名称',required:true},{key:'detail',label:'补充',required:false}]}];
  const tools=render(<TableReviewPrepare generic skillId="skill" versionId="draft" toolInputs={toolInputs} toolBindings={{lookup:{name:'名称'}}} onPrepared={(v:any)=>prepared.push(v)}/>);
  fireEvent.change(tools.getByLabelText('上传审核表'),{target:{files:[new File(['synthetic'],'table.csv')]}});
  await waitFor(()=>assert.ok(tools.getByLabelText('查找 · 名称')));
  assert.ok(tools.getByText('平台能力需要的列'));
  assert.equal((tools.getByLabelText('查找 · 名称') as HTMLSelectElement).value,'名称');
  assert.equal((tools.getByLabelText('编号为空的行接在上一条有编号的材料后') as HTMLInputElement).disabled,true);
  fireEvent.change(tools.getByLabelText('用于合并的编号列'),{target:{value:'分组'}});
  fireEvent.click(tools.getByLabelText('编号为空的行接在上一条有编号的材料后'));
  fireEvent.click(tools.getByRole('button',{name:'预览审核对象'}));
  await waitFor(()=>assert.equal(previews.length,2));
  assert.equal(previews.at(-1).mapping.group_continuation,'previous');
  assert.deepEqual(previews.at(-1).mapping.tool_inputs,{lookup:{name:'名称'}});
  fireEvent.click(tools.getByLabelText('我已核对列对应、合并方式和每份材料'));
  fireEvent.click(tools.getByRole('button',{name:'确认测试输入'}));
  await waitFor(()=>assert.equal(prepared.at(-1)?.mapping.group_continuation,'previous'));
  fireEvent.change(tools.getByLabelText('查找 · 名称'),{target:{value:''}});
  assert.equal(prepared.at(-1),null);
  assert.equal(tools.queryByRole('button',{name:'确认测试输入'}),null);
  assert.equal((tools.getByRole('button',{name:'预览审核对象'}) as HTMLButtonElement).disabled,true,'required input must be selected');
  fireEvent.change(tools.getByLabelText('查找 · 名称'),{target:{value:'分组'}});
  fireEvent.change(tools.getByLabelText('列对应：分组'),{target:{value:''}});
  assert.equal((tools.getByRole('button',{name:'预览审核对象'}) as HTMLButtonElement).disabled,true,'unmapped columns cannot satisfy inputs');
  fireEvent.change(tools.getByLabelText('列对应：分组'),{target:{value:'A'}});
  fireEvent.click(tools.getByLabelText('编号为空的行接在上一条有编号的材料后'));
  fireEvent.click(tools.getByRole('button',{name:'预览审核对象'}));
  await waitFor(()=>assert.equal(previews.length,3));
  assert.equal(previews.at(-1).mapping.group_continuation,undefined);
  fireEvent.change(tools.getByLabelText('查找 · 补充'),{target:{value:'名称'}});
  assert.equal(prepared.at(-1),null);
  cleanup();
  const inactive=render(<TableReviewPrepare generic skillId="skill" versionId="draft"/>);
  fireEvent.change(inactive.getByLabelText('上传审核表'),{target:{files:[new File(['synthetic'],'table.csv')]}});
  await waitFor(()=>assert.ok(inactive.getByLabelText('用于合并的编号列')));
  assert.equal(inactive.queryByText('平台能力需要的列'),null);
  cleanup();
  const summary=render(<UserTableReviewSummary runId="run"/>);
  await waitFor(()=>assert.ok(summary.getByText('x')));
  const resultRow = within(summary.getByText('x').closest('tr')!);
  assert.deepEqual(resultRow.getAllByRole('cell').slice(0,3).map(cell=>cell.textContent),['x','已完成','']);
  assert.ok(summary.getByRole('button',{name:'已完成 1'}));
  assert.equal(summary.queryByText(/已给出结论 1\/2 项/),null);
  // The object's full report opens in the side sheet.
  fireEvent.click(resultRow.getByRole('button',{name:'查看'}));
  const sheet=await screen.findByRole('dialog');
  const report=()=>sheet.textContent || '';
  await waitFor(()=>assert.match(report(),/需人工 · 依据未核实/));
  const unchecked = within(sheet).getByRole('region',{name:'未完成的检查'});
  assert.equal(within(unchecked).getAllByText('核对数量：本次检查已达到使用限额').length,1);
  fireEvent.click(within(sheet).getByText('查看出处'));
  fireEvent.click(within(sheet).getByText('展开依据（2）'));
  assert.match(report(),/原表第 2 行 · 名称/);
  assert.match(report(),/通用标准 第4页/);
  assert.match(report(),/真实原文/);
  assert.doesNotMatch(report(),/search_skill_kb/);
  cleanup();failure=true;
  const failed=render(<UserTableReviewSummary runId="failed-run"/>);
  await waitFor(()=>assert.ok(failed.getByRole('button',{name:/补跑未完成的/})));
  await waitFor(()=>assert.ok(failed.getByRole('button',{name:'没跑完 1'})));
  fireEvent.click(failed.getByRole('button',{name:/补跑未完成的/}));
  await waitFor(()=>assert.equal(retries,1));
  await waitFor(()=>assert.equal(failed.queryByRole('button',{name:/补跑未完成的/}),null));
  cleanup(); console.log('User table DOM: grouping, preview confirmation, draft inputs, invalidation, result and audit passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
