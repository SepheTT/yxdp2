import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'Element', 'Node', 'MutationObserver', 'Event', 'MouseEvent'] as const)
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
Object.assign(globalThis, { self: dom.window, React, IS_REACT_ACT_ENVIRONMENT: true });
let state: any = { status: 'waiting', can_generate: false };
let notPrepared = false;
let confirmations = 0;
let requested = 0; let downloads: any[] = []; let details = 0;
let tick: (() => void) | undefined;
let reportReads = 0;
let accessDenied = false;
let unreadableMember = false;
let unreadableTable = false;
let missingTable = false;
window.setInterval = ((cb: () => void) => { tick = cb; return 1; }) as any;
window.clearInterval = () => { tick = undefined; };
const apiId = require.resolve("@/lib/api");
require.cache[apiId] = { id: apiId, filename: apiId, loaded: true, exports: {
  getBatchReport: async () => {
    reportReads++;
    if (unreadableMember) throw {error_code: 'batch_report_records_unavailable'};
    if (unreadableTable) throw {error_code: 'batch_report_table_unavailable'};
    if (missingTable) throw {error_code: 'batch_report_table_missing'};
    if (accessDenied) throw new Error('denied');
    if (notPrepared) throw {error_code:'batch_report_not_batch'};
    return { parent_run_id: 'r', ...state };
  },
  regenerateBatchReport: async () => { requested++; return { parent_run_id: 'r', status: 'pending', can_generate: true }; },
  downloadChatArtifact: async (...args: any[]) => { downloads.push(args); },
  confirmBatchReport: async () => { confirmations++; return { parent_run_id: 'r', ...state, confirmed: true }; },
} } as any;
const { BatchReportCard } = require('./BatchReportCard');
const { render, cleanup, screen, fireEvent, waitFor } = require('@testing-library/react');
afterEach(() => {
  cleanup(); requested = 0; downloads = []; details = 0; tick = undefined; notPrepared=false; confirmations=0;
  reportReads = 0; accessDenied = false; unreadableMember = false; unreadableTable = false;
  missingTable = false;
});
test('a reader without access to the original table gets the reason and no report actions', async () => {
  unreadableTable = true;
  render(<BatchReportCard runId="r" runStatus="success" />);
  await screen.findByText(/无法查看这批检查的原表，因此无法生成或下载整批汇总/);
  assert.equal(screen.queryByText(/请刷新/), null);
  assert.equal(screen.queryByRole('button', { name: /生成汇总|下载|导出/ }), null);
});
test('an authorized reader gets a restoration message when the original file is missing', async () => {
  missingTable = true;
  render(<BatchReportCard runId="r" runStatus="success" />);
  await screen.findByText('找不到这批检查的原表。请联系管理员恢复原表后再生成汇总。');
  assert.equal(screen.queryByRole('button', {name: /生成汇总|下载|导出/}), null);
});
test('a saved batch without an authored outline offers first generation', async () => {
  state = { report_kind: 'blueprint', status: 'failed', failure_code: 'not_requested', can_generate: true };
  render(<BatchReportCard runId="r" runStatus="success" />);
  await screen.findByText('尚未生成汇总报告');
  assert.equal(screen.queryByRole('alert'), null);
  assert.equal(requested, 0);
  fireEvent.click(screen.getByRole('button', { name: '生成汇总报告', exact: true }));
  await waitFor(() => assert.equal(requested, 1));
});
test('the report Excel comes from the same saved snapshot as the Word', async () => {
  state = { report_kind: 'blueprint', status: 'done', can_generate: true, can_confirm: true,
    docx_path: 'exports/batch-a.docx', xlsx_path: 'exports/batch-b.xlsx' };
  const view = render(<BatchReportCard runId="r" runStatus="success" onDownloadDetails={async () => { details++; }} />);
  fireEvent.click(await screen.findByRole('button', { name: '导出全部明细 Excel' }));
  await waitFor(() => assert.deepEqual(downloads.map(d => d[1]), ['exports/batch-b.xlsx']));
  assert.equal(details, 0);
  assert.equal(screen.queryByText(/Word 只列出部分条目/), null);
  state = { ...state, word_truncated: true };
  view.rerender(<BatchReportCard runId="r" runStatus="cancelled" />);
  await screen.findByText(/Word 只列出部分条目/);
});
test('a check-items authoring trial can confirm the downloaded summary', async () => {
  state = { report_kind: 'blueprint', status: 'done', can_generate: true, can_confirm: true, docx_path: 'exports/batch-a.docx',
    xlsx_path: 'exports/batch-b.xlsx' };
  let refreshed = 0;
  render(<BatchReportCard runId="trial" onConfirmed={() => { refreshed++; }} />);
  await screen.findByRole('button', { name: '下载汇总 Word' });
  fireEvent.click(screen.getByRole('button', { name: '我已核对汇总与明细一致' }));
  await screen.findByRole('button', { name: '已核对汇总与明细一致' });
  assert.equal(confirmations, 1);
  assert.equal(refreshed, 1);
});
for (const [buttonName, extension] of [['下载汇总 Word', 'docx'], ['导出全部明细 Excel', 'xlsx']]) {
  test(`report GET hides stale links before ${extension} download and restores regenerated links`, async () => {
    const completed = { report_kind: 'blueprint', status: 'done', can_generate: true,
      docx_path: 'exports/batch-a.docx', xlsx_path: 'exports/batch-a.xlsx', word_truncated: true };
    state = completed;
    render(<BatchReportCard runId="r" runStatus="success" />);
    const download = await screen.findByRole('button', { name: buttonName });
    state = { report_kind: 'blueprint', status: 'failed', can_generate: true, failure_code: 'batch_report_stale',
      reason: '报告内容规则已更新，请重新生成', docx_path: null, xlsx_path: null };
    fireEvent.click(download);
    await screen.findByText('报告内容规则已更新，请重新生成');
    assert.deepEqual(downloads, []);
    assert.equal(screen.queryByRole('button', { name: '下载汇总 Word' }), null);
    assert.equal(screen.queryByRole('button', { name: '导出全部明细 Excel' }), null);
    fireEvent.click(screen.getByRole('button', { name: '重新生成汇总报告' }));
    await screen.findByText('生成中，完成后可下载。');
    assert.equal(requested, 1);
    state = { ...completed, docx_path: 'exports/batch-new.docx', xlsx_path: 'exports/batch-new.xlsx' };
    await React.act(async () => { tick?.(); });
    fireEvent.click(await screen.findByRole('button', { name: buttonName }));
    await waitFor(() => assert.deepEqual(downloads.map(d => d[1]), [`exports/batch-new.${extension}`]));
  });
}
test('a reader of an old batch knows who can regenerate the report', async () => {
  state = { report_kind: 'blueprint', status: 'failed', can_generate: false, failure_code: 'batch_report_stale',
    reason: '报告内容规则已更新，请重新生成' };
  render(<BatchReportCard runId="r" runStatus="success" />);
  assert.match((await screen.findByRole('alert')).textContent, /请联系发起这批检查的人重新生成/);
  assert.equal(requested, 0);
  assert.equal(screen.queryByRole('button', { name: '重新生成汇总报告' }), null);
  assert.equal(screen.queryByRole('button', { name: '下载汇总 Word' }), null);
  assert.equal(screen.queryByRole('button', { name: '导出全部明细 Excel' }), null);
});
test('unreadable members block whole-batch exports and explain how to view an individual result', async () => {
  unreadableMember = true;
  render(<BatchReportCard runId="r" runStatus="success" onDownloadDetails={async () => { details++; }} />);
  assert.match((await screen.findByRole('alert')).textContent, /不能生成或下载整批汇总。你仍可查看有权限的单份结果/);
  assert.equal(screen.queryByRole('button', { name: '导出全部明细 Excel' }), null);
  assert.equal(requested, 0);
  assert.equal(details, 0);
});
test('a newly launched batch waits for preparation instead of showing a report error',async()=>{
  notPrepared=true;
  render(<BatchReportCard runId="r" runStatus="running"/>);
  await screen.findByText('逐项检查进行中，结束后生成汇总报告。');
  assert.equal(screen.queryByText('读取汇总报告状态失败，请刷新结果重试。'),null);
  assert.ok(tick,'poll until preparation creates the batch marker');
  notPrepared=false;state={status:'waiting',can_generate:false};
  await React.act(async()=>{tick?.();});
  await screen.findByText('批量跑完后自动生成。');
});
test('older Word-only summary keeps its Word snapshot and live Excel fallback', async () => {
  state = { status: 'pending', can_generate: true };
  render(<BatchReportCard runId="r" onDownloadDetails={async () => { details++; }} />);
  await screen.findByText('生成中，完成后可下载。');
  assert.equal((screen.getByRole('button', { name: '重新生成汇总报告' }) as HTMLButtonElement).disabled, true);
  state = { status: 'done', can_generate: true, row_count: 2, docx_path: 'exports/batch-a.docx' };
  await React.act(async () => { tick?.(); });
  await screen.findByRole('button', { name: '下载汇总 Word' });
  fireEvent.click(screen.getByRole('button', { name: '下载汇总 Word' }));
  await waitFor(() => assert.equal(downloads.length, 1));
  fireEvent.click(screen.getByRole('button', { name: '导出全部明细 Excel' }));
  await waitFor(() => assert.equal(details, 1));
  assert.deepEqual(downloads.map(d => d[1]), ['exports/batch-a.docx']);
});
test('an authoring trial uses its saved Excel and keeps the publish confirmation', async () => {
  state = { report_kind: 'blueprint', status: 'done', can_confirm: true, xlsx_path: 'exports/private-snapshot.xlsx' };
  render(<BatchReportCard runId="trial" onConfirmed={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: '导出全部明细 Excel' }));
  await waitFor(() => assert.deepEqual(downloads, [['trial', 'exports/private-snapshot.xlsx', '汇总明细.xlsx']]));
  assert.ok(screen.getByRole('button', { name: '我已核对汇总与明细一致' }));
});

test('report rechecks access before serving Word and clears stale metadata on denial', async () => {
  state = { report_kind: 'blueprint', status: 'done', can_generate: true,
    docx_path: 'exports/no-longer-readable.docx',
    delivery_scope: { check: '上次的检查信息', summary: '已生成', verification: '待核对' } };
  render(<BatchReportCard runId="r" runStatus="success" />);
  const download = await screen.findByRole('button', { name: '下载汇总 Word' });
  assert.equal(reportReads, 1);
  accessDenied = true;
  fireEvent.click(download);
  await screen.findByRole('alert');
  assert.equal(reportReads, 2);
  assert.deepEqual(downloads, []);
  assert.equal(screen.queryByText('上次的检查信息'), null);
  assert.equal(screen.queryByRole('button', { name: '下载汇总 Word' }), null);
  assert.equal(screen.queryByRole('button', { name: '查看详情' }), null);
});

test('the formal author result uses the same confirmation request for an authorized owner', async () => {
  state = { report_kind: 'blueprint', status: 'done', can_confirm: true, can_generate: true };
  render(<BatchReportCard runId="formal-owner" runStatus="success" />);
  fireEvent.click(await screen.findByRole('button', { name: '我已核对汇总与明细一致' }));
  assert.equal((await screen.findByRole('button', { name: '已核对汇总与明细一致' })).disabled, true);
  assert.equal(confirmations, 1);
  cleanup();
  state = { ...state, can_confirm: false, can_generate: true };
  render(<BatchReportCard runId="formal-reader" runStatus="success" />);
  await screen.findByRole('button', { name: '重新生成汇总报告' });
  assert.equal(screen.queryByRole('button', { name: '我已核对汇总与明细一致' }), null);
});

test('a rules report keeps all three existing delivery explanations', async () => {
  state = { report_kind: 'blueprint', status: 'done', row_count: 4, delivery_scope: {
    check: '实际检查了 4 份资料', summary: '正文仍有一部分没整理全', verification: '两处原文需再核对',
  } };
  render(<BatchReportCard runId="rules" runStatus="success" />);
  await screen.findByText('实际检查了 4 份资料');
  assert.ok(screen.getByText('正文仍有一部分没整理全'));
  assert.ok(screen.getByText('两处原文需再核对'));
  assert.match(screen.getByRole('status').textContent || '', /已生成 · 4 个对象/);
  assert.equal(screen.queryByText('查看详情'), null);
  assert.equal(screen.queryByText(/未记录/), null);
});
test('ended batches explain a missing report and stop waiting polls; retry advice follows permission', async () => {
  for (const runStatus of ['failed', 'cancelled']) {
    for (const canContinue of [true, false]) {
      state = { status: 'waiting', can_generate: false };
      render(<BatchReportCard runId="r" runStatus={runStatus} canContinue={canContinue} />);
      await screen.findByText(canContinue
        ? '批量已结束，未生成汇总报告。可补跑未完成的，再生成汇总。'
        : '批量已结束，未生成汇总报告。请查看每份结果中的未完成原因。');
      assert.equal(screen.queryByText('批量跑完后自动生成。'), null);
      assert.equal(tick, undefined, 'a terminal batch without a report must not keep waiting');
      cleanup();
    }
  }
});
test('running batch switches from waiting copy when the parent ends', async () => {
  state = { status: 'waiting', can_generate: false };
  const view = render(<BatchReportCard runId="r" runStatus="running" />);
  await screen.findByText('批量跑完后自动生成。');
  assert.ok(tick);
  view.rerender(<BatchReportCard runId="r" runStatus="failed" />);
  await screen.findByText('批量已结束，未生成汇总报告。请查看每份结果中的未完成原因。');
  assert.equal(tick, undefined);
});
test('failed says why, and repeated clicks while pending do not regenerate', async () => {
  state = { status: 'failed', reason: '生成中断', can_generate: true };
  render(<BatchReportCard runId="r" />); await screen.findByText('生成中断');
  fireEvent.click(screen.getByRole('button', { name: '重新生成汇总报告' }));
  await screen.findByText('生成中，完成后可下载。');
  fireEvent.click(screen.getByRole('button', { name: '重新生成汇总报告' }));
  assert.equal(requested, 1);
});
test('a trial without a formal report has no generation button; live detail fallback remains available', async () => {
  state = { status: 'not_supported', can_generate: false };
  render(<BatchReportCard runId="r" onDownloadDetails={async () => { details++; }} />);
  await waitFor(()=>assert.equal(screen.queryByRole('region',{name:'汇总报告'}),null));
  assert.equal(screen.queryByText('此版本不支持汇总报告'),null);
  assert.equal(screen.queryByRole('button', { name: '重新生成汇总报告' }), null);
  fireEvent.click(screen.getByRole('button', { name: '导出全部明细 Excel' }));
  await waitFor(() => assert.equal(details, 1));
});
test('standalone detail export keeps failure feedback without restoring the unavailable report card', async () => {
  state = { status: 'not_supported', can_generate: false };
  render(<BatchReportCard runId="r" onDownloadDetails={async () => { throw new Error('denied'); }} />);
  await waitFor(()=>assert.equal(screen.queryByRole('region',{name:'汇总报告'}),null));
  fireEvent.click(screen.getByRole('button', { name: '导出全部明细 Excel' }));
  assert.equal((await screen.findByRole('alert')).textContent,'下载失败，请核对源资料查看权限后重试。');
  assert.equal(screen.queryByRole('region',{name:'汇总报告'}),null);
  assert.equal((screen.getByRole('button', { name: '导出全部明细 Excel' }) as HTMLButtonElement).disabled,false);
});

const completion_counts={total:10,completed:3,manual:2,incomplete:7,processing:0,coverage_unknown:0,label:'合成完成度'};
function endedSummary(){return {completion_counts,items:Array.from({length:10},(_,i)=>({execution_status:i<3?'success':i<9?'cancelled':'failed'}))};}
for(const canContinue of [true,false]) test(`stale children-running reason uses current terminal states; retry permission ${canContinue}`,async()=>{
 state={status:'failed',can_generate:true,failure_code:'batch_report_children_running',reason:'还有检查正在结束，请稍后重新生成汇总报告。'};
 render(<BatchReportCard runId="r" runStatus="success" canContinue={canContinue} batchSummary={endedSummary()}/>);
 const alert=await screen.findByRole('alert');
 assert.match(alert.textContent||'',/有 7 份未完成（按执行状态：已取消 6 份、失败 1 份）/);
 assert.equal(alert.textContent?.includes('点击“补跑未完成的”'),canContinue);
 assert.doesNotMatch(alert.textContent||'',/还有检查正在结束/);
});
test('actual queued/running/cancel-requested children still wait instead of advertising retry',async()=>{
 state={status:'failed',can_generate:true,failure_code:'batch_report_children_running',reason:'还有检查正在结束，请稍后重新生成汇总报告。'};
 render(<BatchReportCard runId="r" runStatus="success" canContinue batchSummary={{
  completion_counts:{...completion_counts,incomplete:4,processing:3},
  items:[{execution_status:'queued'},{execution_status:'running'},{execution_status:'cancel_requested'}]}}/>);
 const alert=await screen.findByRole('alert');
 assert.equal(alert.textContent,'仍有 3 份检查在运行，结束后可重新生成汇总报告。');
 assert.doesNotMatch(alert.textContent||'',/补跑未完成的/);
});
test('settled children without unfinished work replace a stale wait with regeneration advice',async()=>{
 state={status:'failed',can_generate:true,failure_code:'batch_report_children_running',reason:'还有检查正在结束，请稍后重新生成汇总报告。'};
 render(<BatchReportCard runId="r" runStatus="success" batchSummary={{
  completion_counts:{...completion_counts,completed:10,incomplete:0},items:[{execution_status:'success'}]}}/>);
 assert.equal((await screen.findByRole('alert')).textContent,'检查已结束，可重新生成汇总报告。');
});
test('batch process reports coverage independently of manual conclusions',()=>{
 const {batchProcessProgress}=require('./batchCompletionCopy');
 assert.equal(batchProcessProgress('success',{completion_counts:{...completion_counts,completed:10,incomplete:0}}).completion,'10 份全部完成');
 assert.match(batchProcessProgress('success',{completion_counts:{...completion_counts,completed:0,manual:0,incomplete:10}}).completion,/10 份没跑完/);
 assert.match(batchProcessProgress('success',{completion_counts:{...completion_counts,completed:9,incomplete:0,coverage_unknown:1}}).completion,/1 份需核对检查范围/);
 assert.equal(batchProcessProgress('success').completion,'尚未读取完成份数');
});
test('a never-started batch shows its actual execution without rewriting parent status',()=>{
 const {batchProcessProgress,batchReportCompletionMessage}=require('./batchCompletionCopy');
 const summary={status:'success',execution_status:'not_run',safe_reason:'本批病历均未开始检查，请查看逐份原因后重新提交。'};
 assert.equal(batchProcessProgress('success',summary).completion,'这批尚未开始检查');
 assert.equal(batchReportCompletionMessage(summary),summary.safe_reason);
 assert.equal(summary.status,'success');
});
test('a closed parent with a stopped queued item does not imply a running check',()=>{
 const {batchReportCompletionMessage}=require('./batchCompletionCopy');
 const summary={status:'success',items:[{execution_status:'queued',started_at:null,stop_requested:true}]};
 assert.match(batchReportCompletionMessage(summary),/^有 1 份未完成/);
 assert.match(batchReportCompletionMessage({status:'success',items:[{execution_status:'running',started_at:'saved-start',stop_requested:true}]}),/^仍有 1 份检查在运行/);
});
test('a restarted parent without child counts does not claim that checks ended',async()=>{
 state={status:'failed',can_generate:false,failure_code:'batch_report_children_running'};
 render(<BatchReportCard runId="r" runStatus="running" batchSummary={{status:'running',items:[]}}/>);
 assert.equal((await screen.findByRole('alert')).textContent,'逐项检查进行中，结束后可重新生成汇总报告。');
});
test('a cancelled parent with never-started objects does not tell the user to keep waiting',async()=>{
 const summary={status:'cancelled',completion_counts:{...completion_counts,total:2,completed:0,incomplete:0,processing:2},
  items:[{execution_status:'pending'},{execution_status:'pending'}]};
 state={status:'failed',can_generate:true,failure_code:'batch_report_children_running'};
 render(<BatchReportCard runId="r" runStatus="cancelled" canContinue batchSummary={summary}/>);
 assert.match((await screen.findByRole('alert')).textContent||'',/有 2 份未完成/);
});

test('a report shows unknown coverage, completeness and verification independently', async () => {
  state = { report_kind: 'blueprint', status: 'done', delivery_scope: {
    check: '检查范围还未确认', summary: '汇总是否齐全还未确认', verification: '请到逐份结果核对引用',
  } };
  const page = render(<BatchReportCard runId="r" runStatus="success" />);
  await screen.findByText('检查范围还未确认');
  assert.ok(screen.getByText('汇总是否齐全还未确认'));
  assert.ok(screen.getByText('请到逐份结果核对引用'));
  state = { ...state, delivery_scope: { check: '已完成', summary: '齐全', verification: '已核对' } };
  page.rerender(<BatchReportCard runId="r" runStatus="cancelled" />);
  await screen.findByText('已核对', { exact: true });
});
