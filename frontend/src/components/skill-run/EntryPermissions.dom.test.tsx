import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const [key,value] of Object.entries({ window:dom.window, document:dom.window.document, navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement, Element:dom.window.Element, Node:dom.window.Node, MutationObserver:dom.window.MutationObserver,
  getComputedStyle:dom.window.getComputedStyle.bind(dom.window) })) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
Object.defineProperty(window,'confirm',{value:()=>true,configurable:true});
function mock(path:string,exports:object) { const id=require.resolve(path); require.cache[id]={id,filename:id,loaded:true,exports} as never; }
const timers = new Map<number,()=>void>(); let timer=0;
window.setInterval=((fn:()=>void)=>{timers.set(++timer,fn);return timer;}) as typeof window.setInterval;
window.clearInterval=((id:number)=>timers.delete(id)) as typeof window.clearInterval;
let user:any={user_id:'owner',role:'member',access_profile:'standard'};
const {canExecuteOwnedRun}=require('@/lib/auth-context');
mock('@/lib/auth-context',{useAuth:()=>({user}),canExecuteOwnedRun});
let status='running', cancelCalls=0, retryCalls=0, failCancel=false, failRetry=false, releaseCancel:()=>void=()=>{};
let reads=0, owner='owner', failDownload=false;
mock('@/lib/api',{
  getBatchReport:async()=>({status:'not_supported',can_generate:false}),
  getTableReviewSummary:async()=>{reads++;return {can_continue:['success','failed','cancelled'].includes(status),owner_user_id:owner,status,counts:{total:1,technical_failures:1},items:[{item_index:0,group_key:'组1',row_indices:[2],status:'technical_failures',execution_status:'failed',retry_available:true,attempt:1,tool_calls:[],deliveries:[]}]};},
  getBatchCheckSummary:async()=>({can_continue:true,owner_user_id:owner,status:'failed',counts:{total:1},items:[{item_index:0,status:'failed',execution_status:'failed',retry_available:true,issues:[]}]}),
  cancelSkillRun:async()=>{cancelCalls++;await new Promise<void>(resolve=>releaseCancel=resolve);if(failCancel)throw Error('network');return {status:'running'};},
  rerunFailedTableGroups:async()=>{retryCalls++;if(failRetry)throw Error('denied');return {status:'queued'};},
  continueBatchCheck:async()=>{retryCalls++;if(failRetry)throw Error('denied');return {status:'queued'};},
  // The batch tables read their rows from the result view: the failed table object, and a retryable record batch.
  getResultViewItems:async(runId:string)=>{const rows=runId==='batch' ? [] : [{item_index:0,label:'组1',child_run_id:null,state:'not_checked',display:'没查成',reasons:['这一份没有完成'],view:null}];
    return {schema:'result_view/v1',source:'batch',run_id:runId,total:rows.length,counts:rows.length ? {没查成:1} : {},filtered:rows.length,offset:0,rows,shape:null,unfinished:false};},
  // Older results have no author export, so downloads fall back to the original workbook.
  downloadResultView:async()=>{throw Error('no author shape');},
  downloadTableReview:async()=>{if(failDownload)throw Error('download');return new Blob(['synthetic']);},downloadBatchCheck:async()=>new Blob(['synthetic']),
});
mock('next/link',{__esModule:true,default:({children,href}:any)=><a href={href}>{children}</a>});
const {render,fireEvent,waitFor,cleanup,act}=require('@testing-library/react') as typeof import('@testing-library/react');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
const {BatchCheckSummary}=require('./BatchCheckSummary');
void(async()=>{
  assert.equal(canExecuteOwnedRun({...user,role:'viewer'},'owner'),false);
  assert.equal(canExecuteOwnedRun(user,'other'),false);
  assert.equal(canExecuteOwnedRun(user,undefined),false);
  assert.equal(canExecuteOwnedRun({...user,role:'admin'},'other'),true);
  const view=render(<UserTableReviewSummary runId="run"/>);
  await waitFor(()=>assert.equal((view.getByRole('button',{name:'停止'}) as HTMLButtonElement).disabled,false));
  fireEvent.click(view.getByRole('button',{name:'停止'}));
  const stopping=view.getByRole('button',{name:'停止中…'}) as HTMLButtonElement;
  assert.equal(stopping.disabled,true);fireEvent.click(stopping);assert.equal(cancelCalls,1);
  await act(async()=>releaseCancel());
  await waitFor(()=>assert.ok(view.getByText(/已请求停止/)));
  assert.equal((view.getByRole('button',{name:'停止中…'}) as HTMLButtonElement).disabled,true);
  assert.equal(timers.size,1,'keep polling after acknowledgement');
  status='cancelled';await act(async()=>{timers.values().next().value!();});
  await waitFor(()=>assert.equal(timers.size,0));assert.equal(view.queryByText(/已请求停止/),null);
  assert.ok(view.getByRole('button',{name:/补跑未完成的/}));cleanup();
  status='cancel_requested';
  const pending=render(<UserTableReviewSummary runId="pending"/>);
  await waitFor(()=>assert.equal((pending.getByRole('button',{name:'停止中…'}) as HTMLButtonElement).disabled,true));
  assert.equal(timers.size,1);cleanup();
  status='running';failCancel=true;
  const failure=render(<UserTableReviewSummary runId="failure"/>);
  await waitFor(()=>assert.equal((failure.getByRole('button',{name:'停止'}) as HTMLButtonElement).disabled,false));
  fireEvent.click(failure.getByRole('button',{name:'停止'}));await act(async()=>releaseCancel());
  await waitFor(()=>assert.match(failure.getByText(/停止审核没成功.*重试/).textContent || '',/停止审核没成功.*重试/));
  assert.equal((failure.getByRole('button',{name:'停止'}) as HTMLButtonElement).disabled,false);
  const before=reads;await act(async()=>{timers.values().next().value!();});
  assert.ok(reads>before);assert.match(failure.getByText(/停止审核没成功/).textContent || '',/停止审核没成功/);
  failDownload=true;fireEvent.click(failure.getByRole('button',{name:'导出全部明细 Excel'}));
  await waitFor(()=>assert.match(failure.getByText(/导出失败.*重试/).textContent || '',/导出失败.*重试/));
  failDownload=false;cleanup();
  for (const [role,actor] of [['viewer','owner'],['member','other']] as const) {
    user={...user,role,user_id:actor};status='running';
    const readOnly=render(<UserTableReviewSummary runId="readonly"/>);
    await waitFor(()=>assert.ok(readOnly.getByText(/只能查看和下载/)));
    const calls: number=cancelCalls;fireEvent.click(readOnly.getByRole('button',{name:'停止'}));assert.equal(cancelCalls,calls);
    assert.equal((readOnly.getByRole('button',{name:'停止'}) as HTMLButtonElement).disabled,true);
    assert.equal((readOnly.getByRole('button',{name:'导出全部明细 Excel'}) as HTMLButtonElement).disabled,false);cleanup();
    status='failed';const terminal=render(<UserTableReviewSummary runId="readonly-failed"/>);
    await waitFor(()=>assert.equal((terminal.getByRole('button',{name:/补跑未完成的/}) as HTMLButtonElement).disabled,true));
    const retries=retryCalls;fireEvent.click(terminal.getByRole('button',{name:/补跑未完成的/}));assert.equal(retryCalls,retries);cleanup();
    const batch=render(<BatchCheckSummary runId="batch"/>);
    await waitFor(()=>assert.ok(batch.getByText(/只能查看和下载/)));
    assert.equal((batch.getByRole('button',{name:/补跑未完成的/}) as HTMLButtonElement).disabled,true);
    assert.equal((batch.getByRole('button',{name:'导出全部明细 Excel'}) as HTMLButtonElement).disabled,false);cleanup();
  }
  user={...user,role:'admin'};status='failed';failRetry=true;
  const admin=render(<UserTableReviewSummary runId="admin"/>);
  await waitFor(()=>assert.equal((admin.getByRole('button',{name:/补跑未完成的/}) as HTMLButtonElement).disabled,false));
  fireEvent.click(admin.getByRole('button',{name:/补跑未完成的/}));
  await waitFor(()=>assert.match(admin.getByText(/重跑失败的没成功/).textContent || '',/重跑失败的没成功/));cleanup();
  user={...user,role:'member',user_id:'owner'};
  const batch=render(<BatchCheckSummary runId="batch"/>);
  await waitFor(()=>assert.equal((batch.getByRole('button',{name:/补跑未完成的/}) as HTMLButtonElement).disabled,false));
  fireEvent.click(batch.getByRole('button',{name:/补跑未完成的/}));
  await waitFor(()=>assert.match(batch.getByText(/继续检查没成功/).textContent || '',/继续检查没成功/));cleanup();
  assert.equal(timers.size,0);
  console.log('Entry permissions DOM: stop duplicate/failure/terminal polling, viewer/non-owner read-only, admin and retry/continue failure passed');
})().catch(e=>{cleanup();console.error(e);process.exitCode=1;});
