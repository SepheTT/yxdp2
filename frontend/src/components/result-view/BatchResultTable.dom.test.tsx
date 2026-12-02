/** A batch table whose read is slower than the page's poll still appears; the items endpoint is faked, nothing else. */
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  HTMLInputElement: dom.window.HTMLInputElement, HTMLButtonElement: dom.window.HTMLButtonElement,
  NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment, MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event, CustomEvent: dom.window.CustomEvent, localStorage: dom.window.localStorage,
  requestAnimationFrame: (cb: FrameRequestCallback) => dom.window.setTimeout(() => cb(0), 0),
  cancelAnimationFrame: (id: number) => dom.window.clearTimeout(id), getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  IS_REACT_ACT_ENVIRONMENT: true, React })) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
const calls: { display: string | null; offset: number; only_pending?: boolean; finish: () => void }[] = [];
let responseOverride: any = null;
let responseForQuery: ((query: any) => any) | null = null;
let childReads = 0;
const exportsCalled: any[] = [];
const realApi = require("@/lib/api");
const resolved = require.resolve("@/lib/api");
require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports: { ...realApi,
  getUnifiedSkillRunDetail: () => {childReads++;return new Promise(() => {});},
  downloadResultView: async (_id: string, query: any) => { exportsCalled.push(query); return new Blob(['xlsx']); },
  getResultViewItems: (_runId: string, { display_bucket: display, offset, only_pending }: { display_bucket: string | null; offset: number; only_pending?: boolean }) => new Promise(resolve => {
    calls.push({ display, offset, only_pending, finish: () => {
      const result = responseForQuery ? responseForQuery({display,offset,only_pending}) : responseOverride ? {...responseOverride, rows: responseOverride.rows.filter((r:any) => !display || (r.display_bucket || r.bucket) === display), filtered: display ? responseOverride.counts[display] : responseOverride.total} : view(display);
      resolve({...result, display_total: result.total, display_counts: result.counts,
        rows: result.rows.map((row: any) => ({display_bucket: row.bucket, ...row}))});
    } });
  }),
} } as never;
const exportPath = require.resolve('@/lib/artifact-export');
require.cache[exportPath] = { id: exportPath, filename: exportPath, loaded: true, exports: {downloadBlob: () => undefined} } as never;
const { render, cleanup, screen, act, fireEvent, within } = require("@testing-library/react");
const { BatchResultTable } = require("@/components/result-view/BatchResultTable");

function view(display: string | null): any {
  return { schema: "result_view/v1", source: "batch", run_id: "run-1", total: 1, counts: { 运行中: 1 }, completion_counts: null,
    filtered: 1, offset: 0, rows: [{ item_index: 0, label: display ? "筛选后" : "第 1 行", state: "running", display: "运行中", view: null }],
    shape: null, unfinished: true };
}
afterEach(() => { cleanup(); calls.length = 0; responseOverride = null; responseForQuery = null; childReads = 0; exportsCalled.length = 0; });

test('writing rows and counts use reader labels without technical statistics', async () => {
  const status_labels = {completed: '完成', partial: '部分完成', failed: '失败', not_finished: '未完成'};
  responseOverride = {...view(null), result_kind: 'writing', total: 4, status_labels,
    counts: {completed: 1, partial: 1, failed: 1, not_finished: 1},
    rows: Object.entries(status_labels).map(([bucket, display], item_index) => ({
      item_index, label: `资料 ${item_index + 1}`, bucket, display, result_kind: 'writing', state: 'done',
      summary: '请查看本份结果。', view: {sections: [], fields: [],
        writing_metrics: {section_count: 2, character_count: 300}},
    }))};
  render(<BatchResultTable runId="writing" legacyDetail={() => null}/>);
  await act(async () => calls[0].finish());
  for (const label of Object.values(status_labels)) {
    assert.ok(screen.getByRole('button', {name: `${label} 1`}));
    assert.ok(screen.getByRole('cell', {name: label}));
  }
  assert.ok(screen.getByRole('columnheader', {name: '结果摘要'}));
  assert.equal(screen.queryByText(/共.*节|300 字|字数|节数/), null);
});

test('batch displays per-record and aggregate scope reviews and refreshes after a save', async () => {
  responseOverride = {...view(null), scope_reviews:{reviewed:5,unreviewed:3},
    rows:[{...view(null).rows[0],scope_reviews:{reviewed:1,unreviewed:2}}]};
  render(<BatchResultTable runId="run-1" legacyDetail={() => null}/>);
  await act(async()=>calls.at(-1)!.finish());
  assert.ok(screen.getByText('范围未能确认 · 已复核 5 个 · 未复核 3 个'));
  assert.ok(screen.getByRole('columnheader',{name:'范围未能确认'}));
  assert.ok(screen.getByRole('cell',{name:'已复核 1 个 · 未复核 2 个'}));
  await act(async()=>window.dispatchEvent(new CustomEvent('result-item-review-changed')));
  assert.equal(calls.length,2);
});

test("polls during a slow read wait for it instead of discarding it", async () => {
  const table = (refreshKey: number) => <BatchResultTable runId="run-1" refreshKey={refreshKey} legacyDetail={() => null} />;
  const { rerender } = render(table(0));
  for (const key of [1, 2, 3]) rerender(table(key));
  assert.equal(calls.length, 1);
  await act(async () => calls[0].finish());
  assert.ok(screen.getByText("第 1 行"));
  rerender(table(4));
  assert.equal(calls.length, 2);
});

test('a row with conflicting source references shows the neutral state and only a reader explanation', async () => {
  responseOverride = {...view(null), counts:{completed:1}, rows:[{
    item_index:0,label:'编号冲突对象',state:'not_checked',bucket:'not_finished',display_bucket:'completed',
    result_unverified:true,child_run_id:null,view:null,reasons:['这份检查结果未能核对。'],
  }]};
  let legacyReads = 0;
  render(<BatchResultTable runId="b" legacyDetailAvailable legacyDetail={() => {legacyReads++; return null;}} />);
  await act(async () => calls[0].finish());
  assert.ok(screen.getByText('已完成'));
  assert.ok(screen.getByText('这份检查结果未能核对。'));
  fireEvent.click(screen.getByRole('button', {name:'查看'}));
  assert.ok(within(screen.getByRole('dialog')).getByText('这份检查结果未能核对。'));
  assert.equal(legacyReads,0);
  assert.equal(childReads,0);
});


test('one group filters the four display buckets and exports the same selection', async()=>{
  responseOverride = {schema:'result_view/v1',source:'batch',run_id:'b',total:4,
    counts:{problem:1,manual:1,not_finished:1,clear:1},offset:0,unfinished:false,shape:{kind:'row',fields:[{key:'misleading',label:'风险猜测'}]},
    rows:['problem','manual','not_finished','clear'].map((bucket,i)=>({item_index:i,label:`对象${i}`,bucket,state:'done',display:'已保存',
      summary:`服务端旧摘要${i}`,...(i===0?{representative_issue:'主要问题：合成对象·合成方面'}:{}),
      view:{fields:[{key:'misleading',value:'前端不应选取的字段'}],sections:[]},child_run_id:null}))};
  render(<BatchResultTable runId="b" legacyDetail={()=>null}/>);await act(async()=>calls.at(-1)!.finish());
  assert.equal(screen.getAllByRole('group', {name:'按结果筛选'}).length, 1);
  assert.ok(screen.getByRole('button', {name:'全部 4'}));
  assert.equal(screen.queryByRole('button', {name:'进行中 0'}), null);
  assert.equal(screen.queryByText('前端不应选取的字段'),null);
  for(const [bucket,label,i] of [['problem','有问题',0],['manual','需人工核对',1],['not_finished','未完成',2],['clear','未见问题',3]] as const){
    fireEvent.click(screen.getByRole('button',{name:`${label} 1`}));await act(async()=>calls.at(-1)!.finish());
    assert.equal(calls.at(-1)!.display,bucket);assert.equal(document.querySelectorAll('tbody tr').length,1);
    assert.ok(screen.getByText(`对象${i}`));
    assert.equal(screen.queryByText(`服务端旧摘要${i}`), null);
    assert.equal(Boolean(screen.queryByText('主要问题：合成对象·合成方面')), bucket === 'problem');
    await act(async()=>fireEvent.click(screen.getByRole('button',{name:'导出筛选明细'})));
    assert.deepEqual(exportsCalled.at(-1),{display_bucket:bucket});
  }
});

test('active objects are counted and filtered as running, then move to unfinished when stopped', async()=>{
  responseOverride = {schema:'result_view/v1',source:'batch',run_id:'b',total:2,
    counts:{running:2,not_finished:0},offset:0,unfinished:true,shape:null,
    rows:[0,1].map(i=>({item_index:i,label:`对象${i}`,bucket:'running',state:'running',display:'运行中',summary:'',view:null}))};
  const {rerender} = render(<BatchResultTable runId="b" refreshKey={0} legacyDetail={()=>null}/>);
  await act(async()=>calls.at(-1)!.finish());
  assert.ok(screen.getByRole('button', {name:'全部 2'}));
  for (const row of document.querySelectorAll('tbody tr')) {
    assert.equal(row.children[1].textContent, '进行中');
    assert.equal(row.children[2].textContent, '');
  }
  fireEvent.click(screen.getByRole('button',{name:'进行中 2'}));
  await act(async()=>calls.at(-1)!.finish());
  assert.equal(calls.at(-1)!.display,'running');
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'导出筛选明细'})));
  assert.deepEqual(exportsCalled.at(-1),{display_bucket:'running'});
  responseOverride = {...responseOverride, counts:{running:0,not_finished:2},unfinished:false,
    rows:responseOverride.rows.map((r:any)=>({...r,bucket:'not_finished',state:'not_checked',display:'未完成'}))};
  rerender(<BatchResultTable runId="b" refreshKey={1} legacyDetail={()=>null}/>);
  await act(async()=>calls.at(-1)!.finish());
  assert.equal(screen.getByRole('button',{name:'进行中 0'}).getAttribute('aria-pressed'), 'true');
  assert.ok(screen.getByRole('button',{name:'未完成 2'}));
});

function headerRows() {
  responseOverride = {schema:'result_view/v1',source:'batch',run_id:'b',total:3,counts:{problem:3},offset:0,unfinished:false,shape:null,
    rows:[0,1,2].map(i=>({item_index:i,label:`对象${i}`,bucket:'problem',state:'done',display:'有问题',summary:'摘要',view:null,child_run_id:null}))};
}
async function mountDrawer(refreshKey=0) {
  const view=render(<BatchResultTable runId="b" refreshKey={refreshKey} legacyDetail={(row:any)=><p>明细：{row.label}</p>}/>);
  await act(async()=>calls.at(-1)!.finish());
  fireEvent.click(screen.getByText('对象0'));
  return view;
}
test('drawer header shows position and moves to the next and previous row',async()=>{
  headerRows();await mountDrawer();const drawer=screen.getByRole('dialog');
  assert.ok(within(drawer).getByText('第 1 / 3 份'));assert.ok(within(drawer).getByText('明细：对象0'));
  fireEvent.click(within(drawer).getByRole('button',{name:'下一份 ›'}));assert.ok(within(drawer).getByText('第 2 / 3 份'));assert.ok(within(drawer).getByText('明细：对象1'));
  fireEvent.click(within(drawer).getByRole('button',{name:'‹ 上一份'}));assert.ok(within(drawer).getByText('明细：对象0'));
});
test('prev is disabled on the first row and next on the last row of the page',async()=>{
  headerRows();await mountDrawer();const drawer=screen.getByRole('dialog');
  assert.equal(within(drawer).getByRole('button',{name:'‹ 上一份'}).disabled,true);
  fireEvent.click(within(drawer).getByRole('button',{name:'下一份 ›'}));fireEvent.click(within(drawer).getByRole('button',{name:'下一份 ›'}));
  assert.equal(within(drawer).getByRole('button',{name:'下一份 ›'}).disabled,true);assert.equal(within(drawer).getByRole('button',{name:'‹ 上一份'}).disabled,false);
  assert.ok(within(drawer).getByText('第 3 / 3 份'));
});
test('open-in-new-page links to the child run',async()=>{
  headerRows();responseOverride.rows[0].child_run_id='child/a';await mountDrawer();
  const link=within(screen.getByRole('dialog')).getByRole('link',{name:'在新页面打开'});
  assert.equal(link.getAttribute('href'),'/skill-runs/child%2Fa');assert.equal(link.getAttribute('target'),'_blank');
  fireEvent.click(screen.getByRole('button',{name:'下一份 ›'}));assert.equal(within(screen.getByRole('dialog')).queryByRole('link',{name:'在新页面打开'}),null);
});
test('refresh updates the open row and closes it if no longer readable',async()=>{
  headerRows();const view=await mountDrawer();fireEvent.click(screen.getByRole('button',{name:'下一份 ›'}));
  responseOverride={...responseOverride,rows:[responseOverride.rows[2],{...responseOverride.rows[1],label:'刷新后的当前记录',display:'待人工'},responseOverride.rows[0]]};
  view.rerender(<BatchResultTable runId="b" refreshKey={1} legacyDetail={(row:any)=><p>明细：{row.label}</p>}/>);await act(async()=>calls.at(-1)!.finish());
  const drawer=screen.getByRole('dialog');assert.ok(within(drawer).getByText('明细：刷新后的当前记录'));assert.ok(within(drawer).getByText('第 2 / 3 份'));
  responseOverride={...responseOverride,rows:[responseOverride.rows[0],responseOverride.rows[2]],total:2};
  view.rerender(<BatchResultTable runId="b" refreshKey={2} legacyDetail={(row:any)=><p>明细：{row.label}</p>}/>);await act(async()=>calls.at(-1)!.finish());
  assert.equal(screen.queryByRole('dialog'), null);
});
test('drawer no longer repeats the verdict under the title',async()=>{
  headerRows();await mountDrawer();const drawer=screen.getByRole('dialog');
  const title=within(drawer).getByRole('heading');assert.ok(within(title).getByText('对象0'));assert.ok(within(title).getByText('有问题'));
  assert.equal(within(drawer).getAllByText('有问题').length,1);assert.equal(within(drawer).queryByText('打开结果页'),null);
  assert.equal(drawer.querySelector('[data-slot="sheet-description"]'),null);
});
test('drawer position uses the loaded page offset and filtered total',async()=>{
  headerRows();responseOverride.total=80;responseOverride.counts.problem=52;
  render(<BatchResultTable runId="b" legacyDetail={()=>null}/>);await act(async()=>calls.at(-1)!.finish());
  fireEvent.click(screen.getByRole('button',{name:'有问题 52'}));await act(async()=>calls.at(-1)!.finish());
  responseOverride={...responseOverride,offset:50,rows:responseOverride.rows.slice(0,2).map((r:any,i:number)=>({...r,item_index:50+i,label:`第${51+i}条记录`}))};
  fireEvent.click(screen.getByRole('button',{name:'下一页'}));await act(async()=>calls.at(-1)!.finish());assert.equal(calls.at(-1)!.offset,50);
  fireEvent.click(screen.getByText('第51条记录'));const drawer=screen.getByRole('dialog');
  assert.ok(within(drawer).getByText('第 51 / 52 份'));assert.equal(within(drawer).getByRole('button',{name:'‹ 上一份'}).disabled,true);
  fireEvent.click(within(drawer).getByRole('button',{name:'下一份 ›'}));assert.ok(within(drawer).getByText('第 52 / 52 份'));assert.equal(within(drawer).getByRole('button',{name:'下一份 ›'}).disabled,true);
});


for (const childRunId of [null,'text-child']) test(`a saved table report opens its iteration findings (child=${childRunId})`, async()=>{
  responseOverride={schema:'result_view/v1',source:'batch',run_id:'b',total:1,counts:{problem:1},offset:0,unfinished:false,shape:null,
    rows:[{item_index:0,label:'旧表格对象',bucket:'problem',state:'legacy',display:'有问题',view:null,child_run_id:childRunId,review_scope:'table_item',review_pending_count:2}]};
  render(<BatchResultTable runId="b" legacyDetailAvailable legacyDetail={()=><p>原表格问题和复核入口</p>}/>);
  await act(async()=>calls.at(-1)!.finish());fireEvent.click(screen.getByText('旧表格对象'));
  assert.ok(screen.getByText('原表格问题和复核入口'));assert.equal(childReads,0);
});

test('a saved zero pending count still shows the handling column',async()=>{
  responseOverride={schema:'result_view/v1',source:'batch',run_id:'b',total:1,counts:{problem:1},offset:0,unfinished:false,shape:null,
    rows:[{item_index:0,label:'已复核对象',bucket:'problem',state:'done',display:'有问题',view:null,child_run_id:null,review_pending_count:0}]};
  render(<BatchResultTable runId="b" legacyDetail={()=>null}/>);await act(async()=>calls.at(-1)!.finish());
  assert.ok(screen.getByRole('columnheader',{name:'未处理'}));assert.ok(screen.getByRole('cell',{name:'0 条'}));
});

test('handling the last row on page two returns to the remaining fifty pending records',async()=>{
  let remaining=51;
  responseForQuery=({offset,only_pending})=>({schema:'result_view/v1',source:'batch',run_id:'b',total:51,counts:{problem:51},
    filtered:remaining,offset,unfinished:false,shape:null,rows:Array.from({length:Math.max(0,Math.min(50,remaining-offset))},(_,i)=>({
      item_index:offset+i,label:`待复核对象${offset+i+1}`,bucket:'problem',state:'done',display:'有问题',view:null,child_run_id:null,review_pending_count:1}))});
  render(<BatchResultTable runId="b" legacyDetail={()=>null}/>);await act(async()=>calls.at(-1)!.finish());
  fireEvent.click(screen.getByRole('checkbox',{name:'只看未处理'}));await act(async()=>calls.at(-1)!.finish());
  assert.equal(calls.at(-1)!.only_pending,true);
  fireEvent.click(screen.getByRole('button',{name:'下一页'}));await act(async()=>calls.at(-1)!.finish());
  assert.ok(screen.getByText('待复核对象51'));remaining=50;
  await act(async()=>{window.dispatchEvent(new CustomEvent('result-item-review-changed'));});
  await act(async()=>calls.at(-1)!.finish());
  assert.equal(calls.at(-1)!.offset,0);await act(async()=>calls.at(-1)!.finish());
  assert.ok(screen.getByText('待复核对象1'));
  assert.equal(screen.queryByText('没有待处理的已出结果。检查未完成的项目仍可在全部结果中查看。'),null);
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'导出筛选明细'})));
  assert.deepEqual(exportsCalled.at(-1),{display_bucket:null,only_pending:true});
});
