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
const realApi = require("@/lib/api");
const resolved = require.resolve("@/lib/api");
require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports: { ...realApi,
  getResultViewItems: (_runId: string, { display }: { display: string | null }) => new Promise(resolve => {
    calls.push({ display, finish: () => resolve(view(display)) });
  }),
} } as never;
const { render, cleanup, screen, act } = require("@testing-library/react");
const { BatchResultTable } = require("@/components/result-view/BatchResultTable");

function view(display: string | null): any {
  return { schema: "result_view/v1", source: "batch", run_id: "run-1", total: 1, counts: { 运行中: 1 }, completion_counts: null,
    filtered: 1, offset: 0, rows: [{ item_index: 0, label: display ? "筛选后" : "第 1 行", state: "running", display: "运行中", view: null }],
    shape: null, unfinished: true };
}
afterEach(() => { cleanup(); calls.length = 0; });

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
