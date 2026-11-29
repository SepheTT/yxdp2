import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const timers = new Map<number, () => void>(); let timerNumber=0; const delays:number[]=[];
window.setInterval=((fn:()=>void,delay:number)=>{delays.push(delay);timers.set(++timerNumber,fn);return timerNumber;}) as typeof window.setInterval;
window.clearInterval=((id:number | undefined)=>{if(id !== undefined) timers.delete(id);}) as typeof window.clearInterval;
let currentStatus='queued'; let reads=0; let failRead=false; let slowRead=false; let releaseRead:(()=>void)|undefined;
let inspection:any={sheets:['CSV'],columns:[{column:'A',label:'处方号'},{column:'B',label:'订单ID'},{column:'C',label:'规格'},{column:'D',label:'给药频次'},{column:'E',label:'药品名称'},{column:'F',label:'给药途径'},{column:'G',label:'每次剂量甲'},{column:'H',label:'每次剂量乙'}],fields:{处方号:'处方号',订单ID:'订单ID',规格:'规格',给药频次:'给药频次',药品名称:'药品名称',给药途径:'给药途径',每次剂量甲:'每次剂量甲',每次剂量乙:'每次剂量乙'},mapping:{sheet:'CSV',header_rows:[1],data_start_row:2,column_mapping:{处方号:'A',订单ID:'B',规格:'C',给药频次:'D',药品名称:'E',给药途径:'F',每次剂量甲:'G',每次剂量乙:'H'},mapping_version:'user-table-coordinates/v1',group_key_field:null},group_suggestion:{column:'A',value:'SYN-002',rows:[3,4],continuation:false}};
let downloaded=''; let backendFilename:string|undefined; let authorExport=false; let viewReads=0;
Object.assign(URL,{createObjectURL:()=> 'blob:synthetic',revokeObjectURL:()=>{}});
dom.window.HTMLAnchorElement.prototype.click=function(){downloaded=this.download;};
mock('next/navigation',{useRouter:()=>({push:()=>{}})});
const summaryItems=()=>[{item_index:0,group_key:'SYN-001',row_indices:[2],status:'合理',execution_status:'success',result:{verdict:'合理',findings:[]},child_run:{run_id:'child',skill_version_id:'version'},tool_calls:[],deliveries:[]},{item_index:1,group_key:'SYN-002',row_indices:[3],status:'pending',execution_status:currentStatus==='success'?'failed':'running',tool_calls:[],deliveries:[]},{item_index:2,group_key:null,row_indices:[4],status:'pending',execution_status:'pending',tool_calls:[],deliveries:[]}];
mock('@/lib/api',{
 getBatchReport:async()=>({status:'not_supported',can_generate:false}),
 uploadCaseFiles:async()=>['file'],inspectTableReview:async()=>inspection,
 getTableReviewSummary:async()=>{reads++;if(slowRead) await new Promise<void>(resolve=>{releaseRead=resolve;});if(failRead) throw new Error('temporary');return {owner_user_id:'test-owner',status:currentStatus,counts:{total:3},completion:{notice:'已给出结论 0/16 项（已核对 0，需人工 0，未检查 16）。未检查：审核结果 16 项——该检查项尚未交付结论'},items:summaryItems()};},
 // The batch table's rows come from the result view; they mirror the same synthetic objects.
 getResultViewItems:async()=>{viewReads++;const rows=summaryItems().map(i=>{
    const bucket=i.execution_status==='success' ? 'completed' : currentStatus==='success' ? 'not_finished' : 'running';
    return {item_index:i.item_index,label:i.group_key || `第${i.row_indices[0]}行`,child_run_id:null,state:'legacy',
      display_bucket:bucket,display:i.result?.verdict,view:null};
   });
   const displayCounts={completed:1,running:currentStatus==='success'?0:2,not_finished:currentStatus==='success'?2:0};
   return {schema:'result_view/v1',source:'batch',run_id:'run',total:rows.length,display_counts:displayCounts,display_total:rows.length,
     filtered:rows.length,offset:0,rows,shape:null,unfinished:currentStatus!=='success'};},
 // An older result has no author export, so the page falls back to the table workbook.
 downloadResultView:async()=>{if(!authorExport) throw new Error('no author shape');return Object.assign(new Blob(['author']),{downloadFilename:'作者结果.xlsx'});},
 downloadTableReview:async()=>Object.assign(new Blob(['test']),{downloadFilename:backendFilename}),cancelSkillRun:async()=>({}),continueBatchCheck:async()=>({}),
});
const { canExecuteOwnedRun } = require('@/lib/auth-context');
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'test-owner', role: 'member' } }), canExecuteOwnedRun });
const {render,fireEvent,waitFor,cleanup,act,screen,within}=require('@testing-library/react') as typeof import('@testing-library/react');
const {TableReviewPrepare}=require('./TableReviewPrepare');
const {UserTableReviewSummary,tableReviewDownloadName}=require('./UserTableReviewSummary');
const {WorkflowCardDetail}=require('../skill-studio/authoring/workflow-cards/WorkflowCardDetail');
const {matchCalculationColumns}=require('./table-review-preparation');
void(async()=>{
 const prepare=render(<TableReviewPrepare generic skillId="skill" versionId="version"/>);
 fireEvent.change(prepare.getByLabelText('上传审核表'),{target:{files:[new File(['synthetic'],'synthetic.csv')]}});
 const proposal=await prepare.findByRole('button',{name:'按「处方号」分组'});
 assert.equal((prepare.getByLabelText('用于合并的编号列') as HTMLSelectElement).value,'');
 fireEvent.click(proposal);
 assert.equal(prepare.queryByLabelText('之前的运行ID'),null);
 assert.equal(prepare.queryByRole('button',{name:'复用列对应'}),null);
 assert.equal(prepare.queryByRole('button',{name:'按「订单ID」分组'}),null);
 assert.equal((prepare.getByLabelText('用于合并的编号列') as HTMLSelectElement).value,'处方号');
 fireEvent.click(prepare.getByText('可选：供药天数与每日剂量计算列对应'));
 for(const [label,value] of [['规格','规格'],['频次','给药频次'],['名称','药品名称'],['途径','给药途径'],['每次剂量','']]) assert.equal((prepare.getByLabelText(`计算列：${label}`) as HTMLSelectElement).value,value);
 fireEvent.change(prepare.getByLabelText('计算列：频次'),{target:{value:''}});
 assert.equal((prepare.getByLabelText('计算列：频次') as HTMLSelectElement).value,'');
 assert.equal((prepare.getByLabelText('用于合并的编号列') as HTMLSelectElement).value,'处方号');
 assert.equal(prepare.queryByRole('button',{name:'按「处方号」分组'}),null);
 fireEvent.change(prepare.getByLabelText('用于合并的编号列'),{target:{value:'订单ID'}});
 assert.equal(prepare.queryByRole('note'),null,'a grouping the user chose is not second-guessed');
 fireEvent.change(prepare.getByLabelText('用于合并的编号列'),{target:{value:''}});
 assert.ok(prepare.getByRole('button',{name:'按「处方号」分组'}));
 fireEvent.change(prepare.getByLabelText('数据起始行'),{target:{value:'4'}});
 assert.equal(prepare.queryByRole('button',{name:'按「处方号」分组'}),null,'only active data rows count');
 cleanup();
 // Blank continuation rows: taking the hint also folds them into the row above.
 const contiguous=inspection; inspection={...inspection,group_suggestion:{column:'A',value:'SYN-002',rows:[3,4],continuation:true}};
 const continued=render(<TableReviewPrepare generic skillId="skill" versionId="version"/>);
 fireEvent.change(continued.getByLabelText('上传审核表'),{target:{files:[new File(['synthetic'],'synthetic.csv')]}});
 const continuation=await continued.findByRole('button',{name:'按「处方号」分组'});
 assert.equal((continued.getByLabelText('用于合并的编号列') as HTMLSelectElement).value,'');
 assert.equal((continued.getByLabelText('编号为空的行接在上一条有编号的材料后') as HTMLInputElement).checked,false);
 fireEvent.click(continuation);
 assert.equal((continued.getByLabelText('用于合并的编号列') as HTMLSelectElement).value,'处方号');
 assert.equal((continued.getByLabelText('编号为空的行接在上一条有编号的材料后') as HTMLInputElement).checked,true);
 cleanup(); inspection=contiguous;
 const exact={...inspection,fields:{每次剂量:'每次剂量',甲:'每次剂量甲'},mapping:{...inspection.mapping,column_mapping:{每次剂量:'G',甲:'H'}}};
 assert.equal(matchCalculationColumns(exact).supply_days_mapping.dose,'每次剂量');
 const view=render(<UserTableReviewSummary runId="run"/>);
 await waitFor(()=>assert.match(view.container.textContent || '',/自动刷新中 · 上次更新 \d\d:\d\d:\d\d/));
 // The report card now polls while its initial batch status is loading, then
 // stops for not_supported. Only the table's live timer must remain.
 await waitFor(()=>assert.equal(timers.size,1));
 assert.ok(delays.length >= 1); assert.ok(delays.every(delay=>delay===5000));
 await waitFor(()=>assert.ok(view.getByRole('button',{name:'已完成 1'})));
 for(const name of ['全部 3','进行中 2']) assert.ok(view.getByRole('button',{name}));
 assert.match(view.getByText('第4行').closest('tr')?.textContent || '',/第4行进行中.*查看/);
 assert.doesNotMatch(view.container.textContent || '',/已给出结论|pending|technical_failures/);
 // Each page refresh reloads the table; the table adds no timer of its own.
 const viewReadsBefore=viewReads;
 currentStatus='running'; await act(async()=>{timers.values().next().value!();});
 await waitFor(()=>assert.equal(reads,2)); assert.equal(timers.size,1);
 await waitFor(()=>assert.ok(viewReads>viewReadsBefore));
 failRead=true; await act(async()=>{timers.values().next().value!();});
 await waitFor(()=>assert.ok(view.getByRole('alert')));assert.equal(timers.size,1);assert.ok(view.getByRole('button',{name:'已完成 1'}));
 failRead=false; slowRead=true;
 const tableBeforeSlowPoll=view.getByTestId('batch-result-table');
 await act(async()=>{timers.values().next().value!();});
 assert.ok(view.getByTestId('batch-result-table')===tableBeforeSlowPoll,'table polling preserves the mounted result table');
 assert.ok(!view.queryByText('正在读取结果…'));
 const beforeSlowTick=reads; await act(async()=>{timers.values().next().value!();});
 assert.equal(reads,beforeSlowTick,'slow reads must not overlap at the next 5-second tick');
 slowRead=false; await act(async()=>{releaseRead!();});
 currentStatus='success'; await act(async()=>{timers.values().next().value!();});
 await waitFor(()=>assert.equal(timers.size,0));
 assert.equal(view.queryByText(/自动刷新中/),null);
 assert.equal(view.queryByText(/已给出结论/),null);
 assert.equal(view.getAllByText('请查看这份结果的未完成原因。').length,2);
 await waitFor(()=>assert.ok(view.getByRole('button',{name:'没跑完 2'})));
 fireEvent.click(view.getByRole('button',{name:'导出全部明细 Excel'}));
 await waitFor(()=>assert.match(downloaded,/^明细总表-\d{8}-\d{4}\.xlsx$/));
 backendFilename='后端文件.xlsx'; fireEvent.click(view.getByRole('button',{name:'导出全部明细 Excel'}));
 await waitFor(()=>assert.equal(downloaded,'后端文件.xlsx'));
 authorExport=true; fireEvent.click(view.getByRole('button',{name:'导出全部明细 Excel'}));
 await waitFor(()=>assert.equal(downloaded,'作者结果.xlsx'));
 assert.equal(tableReviewDownloadName(new Date(2026,9,12,1,5)),'明细总表-20261012-0105.xlsx');
 // An object's report opens in the side sheet with its technical details collapsed.
 fireEvent.click(view.getByText('SYN-001'));
 const sheet=await screen.findByRole('dialog');
 assert.equal((within(sheet).getByRole('button',{name:'下载原始结果'}) as HTMLButtonElement).disabled,true);
 assert.ok(within(sheet).getByText('未记录子运行编号，无法读取原始结果。'));
 cleanup();
  currentStatus='queued'; const unmount=render(<UserTableReviewSummary runId="other"/>);
  await waitFor(()=>assert.equal(timers.size,1));unmount.unmount();assert.equal(timers.size,0);
  failRead=true; const initialError=render(<UserTableReviewSummary runId="starting" runStatus="queued"/>);
  await waitFor(()=>assert.ok(initialError.getByRole('alert')));assert.equal(timers.size,1,'queued run polls even when its first projection is not ready');
  assert.ok(initialError.getByText('自动刷新中 · 正在读取首个结果'));
  failRead=false;currentStatus='success';await act(async()=>{timers.values().next().value!();});
  await waitFor(()=>assert.equal(timers.size,0));cleanup();
 const cards=render(<WorkflowCardDetail definition={{format:'general_workflow_v2',nodes:[{id:'start',type:'start_input'},{id:'prepare',type:'table_prepare'},{id:'loop',type:'iteration',config:{body:{nodes:[{id:'judge',type:'skill'},{id:'result',type:'table_review_result'}]}}},{id:'out',type:'output'}]}}/>);
 for(const label of ['开始输入','读取表格','逐对象审核','调用审核能力','核对审核结果','汇总结果']) assert.ok(cards.getByText(new RegExp(label)));
 cleanup();console.log('Batch review UX DOM: grouping, calculation mapping, polling start/stop/error/unmount, Chinese progress, download filename and fallback node labels passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
