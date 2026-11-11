/** A batch table whose read is slower than the page's poll still appears; the items endpoint is faked, nothing else. */
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment, MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event, CustomEvent: dom.window.CustomEvent, localStorage: dom.window.localStorage,
  requestAnimationFrame: (cb: FrameRequestCallback) => dom.window.setTimeout(() => cb(0), 0),
  cancelAnimationFrame: (id: number) => dom.window.clearTimeout(id), getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  IS_REACT_ACT_ENVIRONMENT: true, React })) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
const calls: { display: string | null; finish: () => void }[] = [];
let responseOverride: any = null;
const exportsCalled: any[] = [];
const realApi = require("@/lib/api");
const resolved = require.resolve("@/lib/api");
require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports: { ...realApi,
  downloadResultView: async (_id: string, query: any) => { exportsCalled.push(query); return new Blob(['xlsx']); },
  getResultViewItems: (_runId: string, { display }: { display: string | null }) => new Promise(resolve => {
    calls.push({ display, finish: () => resolve(responseOverride ? {...responseOverride, rows: responseOverride.rows.filter((r:any) => !display || r.bucket === display), filtered: display ? responseOverride.counts[display] : responseOverride.total} : view(display)) });
  }),
} } as never;
const exportPath = require.resolve('@/lib/artifact-export');
require.cache[exportPath] = { id: exportPath, filename: exportPath, loaded: true, exports: {downloadBlob: () => undefined} } as never;
const { render, cleanup, screen, act, fireEvent } = require("@testing-library/react");
const { BatchResultTable } = require("@/components/result-view/BatchResultTable");

function view(display: string | null): any {
  return { schema: "result_view/v1", source: "batch", run_id: "run-1", total: 1, counts: { 运行中: 1 }, completion_counts: null,
    filtered: 1, offset: 0, rows: [{ item_index: 0, label: display ? "筛选后" : "第 1 行", state: "running", display: "运行中", view: null }],
    shape: null, unfinished: true };
}
afterEach(() => { cleanup(); calls.length = 0; responseOverride = null; exportsCalled.length = 0; });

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


test('four fixed buckets show server summaries and export the selected bucket', async()=>{
  responseOverride = {schema:'result_view/v1',source:'batch',run_id:'b',total:4,
    counts:{problem:1,manual:1,not_finished:1,clear:1},offset:0,unfinished:false,shape:{kind:'row',fields:[{key:'misleading',label:'风险猜测'}]},
    rows:['problem','manual','not_finished','clear'].map((bucket,i)=>({item_index:i,label:`对象${i}`,bucket,state:'done',display:'已保存',
      summary:`服务端摘要${i}`,view:{fields:[{key:'misleading',value:'前端不应选取的字段'}],sections:[]},child_run_id:null}))};
  render(<BatchResultTable runId="b" legacyDetail={()=>null}/>);await act(async()=>calls.at(-1)!.finish());
  assert.ok(screen.getByText('4 份：有问题 1、需人工 1、未完成 1、正常 1'));
  assert.equal(screen.queryByRole('button', {name:'运行中 0'}), null);
  assert.equal(screen.queryByText('前端不应选取的字段'),null);
  for(const [bucket,label,i] of [['problem','有问题',0],['manual','需人工',1],['not_finished','未完成',2],['clear','正常',3]] as const){
    fireEvent.click(screen.getByRole('button',{name:`${label} 1`}));await act(async()=>calls.at(-1)!.finish());
    assert.equal(calls.at(-1)!.display,bucket);assert.equal(document.querySelectorAll('tbody tr').length,1);
    assert.ok(screen.getByText(`服务端摘要${i}`));
    await act(async()=>fireEvent.click(screen.getByRole('button',{name:'导出筛选明细'})));
    assert.deepEqual(exportsCalled.at(-1),{display:bucket});
  }
});

test('active objects are counted and filtered as running, then move to unfinished when stopped', async()=>{
  responseOverride = {schema:'result_view/v1',source:'batch',run_id:'b',total:2,
    counts:{running:2,not_finished:0},offset:0,unfinished:true,shape:null,
    rows:[0,1].map(i=>({item_index:i,label:`对象${i}`,bucket:'running',state:'running',display:'运行中',summary:'',view:null}))};
  const {rerender} = render(<BatchResultTable runId="b" refreshKey={0} legacyDetail={()=>null}/>);
  await act(async()=>calls.at(-1)!.finish());
  assert.ok(screen.getByText('2 份：有问题 0、需人工 0、运行中 2、未完成 0、正常 0'));
  for (const row of document.querySelectorAll('tbody tr')) {
    assert.equal(row.children[1].textContent, '运行中');
    assert.equal(row.children[2].textContent, '');
  }
  fireEvent.click(screen.getByRole('button',{name:'运行中 2'}));
  await act(async()=>calls.at(-1)!.finish());
  assert.equal(calls.at(-1)!.display,'running');
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'导出筛选明细'})));
  assert.deepEqual(exportsCalled.at(-1),{display:'running'});
  responseOverride = {...responseOverride, counts:{running:0,not_finished:2},unfinished:false,
    rows:responseOverride.rows.map((r:any)=>({...r,bucket:'not_finished',state:'not_checked',display:'未完成'}))};
  rerender(<BatchResultTable runId="b" refreshKey={1} legacyDetail={()=>null}/>);
  await act(async()=>calls.at(-1)!.finish());
  assert.equal(screen.queryByRole('button',{name:/运行中/}),null);
  assert.ok(screen.getByText('2 份：有问题 0、需人工 0、未完成 2、正常 0'));
});
