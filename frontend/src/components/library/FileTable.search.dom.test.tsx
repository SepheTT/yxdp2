import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const key of ["window", "document", "navigator", "HTMLElement", "HTMLInputElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "CustomEvent", "localStorage"]) {
  Object.defineProperty(globalThis, key, { value: (dom.window as any)[key], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });
const { act, cleanup, fireEvent, render, screen } = require("@testing-library/react") as typeof import("@testing-library/react");
const { default: FileTable } = require("./FileTable");
const { default: LabelLibraryBrowser } = require("./LabelLibraryBrowser");
const { TextSupplementQueue } = require("./text-supplement/TextSupplementQueue");

let now = 0, nextTimer = 0;
const timers = new Map<number, { at: number; run: () => void }>();
dom.window.setTimeout = ((run: () => void, delay = 0) => {
  const id = ++nextTimer;
  timers.set(id, { at: now + delay, run });
  return id;
}) as typeof window.setTimeout;
dom.window.clearTimeout = (id: number) => { timers.delete(id); };
async function advance(ms: number) {
  const end = now + ms;
  for (;;) {
    const next = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
    if (!next) break;
    now = next[1].at; timers.delete(next[0]);
    await act(async () => { next[1].run(); });
  }
  now = end;
}
const requests: { url: URL; resolve: (response: Response) => void }[] = [];
globalThis.fetch = ((input: RequestInfo | URL) => new Promise<Response>((resolve) => {
  const url = new URL(String(input), "http://127.0.0.1");
  assert.ok(["/library/files", "/label-library/labels", "/library/text-supplements"].some(path => url.pathname.endsWith(path)), url.pathname);
  requests.push({ url, resolve });
})) as typeof fetch;
function file(name: string, processing = false) {
  return { file_id: name, original_name: name, file_size_bytes: 10, visibility_scope: "user",
    owner_user_id: "owner", folder_id: null, source_channel: "library_upload", lifecycle_status: "active",
    created_at: "2026-11-11", doc_id: name, doc_type: "other", index_status: processing ? "pending" : "success",
    availability_state: processing ? "processing" : "ready", storage_status: "available", stored_file_exists: true };
}
async function reply(index: number, name: string, processing = false, total = 1) {
  await act(async () => { requests[index].resolve(new Response(JSON.stringify({ success: true,
    data: { items: [file(name, processing)], total, page: 1, page_size: 20 } }), { status: 200 })); });
}
const props = { category: "my_files" as const, folderId: null, scope: "user", selectedFileId: null,
  onSelectFile() {}, refreshKey: 0 };
async function mount(processing = false, total = 1) {
  const view = render(<FileTable {...props} />);
  await reply(0, "初始资料", processing, total);
  return view;
}
afterEach(() => { cleanup(); requests.length = 0; timers.clear(); now = 0; });

test("旧关键词响应晚到不能覆盖新关键词的列表和总数", async () => {
  await mount();
  fireEvent.change(screen.getByLabelText("搜索文件名"), { target: { value: "甲" } });
  await advance(300);
  fireEvent.change(screen.getByLabelText("搜索文件名"), { target: { value: "甲氧氯普胺" } });
  await advance(300);
  assert.deepEqual(requests.slice(1).map(r => r.url.searchParams.get("q")), ["甲", "甲氧氯普胺"]);
  await reply(2, "甲氧氯普胺说明书");
  await reply(1, "甲字旧结果", false, 55);
  assert.ok(screen.getByText("甲氧氯普胺说明书"));
  assert.equal(screen.queryByText("甲字旧结果"), null);
  assert.ok(screen.getByText(/共 1 条/));
});

test("连续输入停顿 300ms 后只请求一次，输入框即时更新", async () => {
  await mount();
  for (const value of ["甲", "甲氧", "甲氧氯普胺"]) {
    fireEvent.change(screen.getByLabelText("搜索文件名"), { target: { value } });
    assert.equal((screen.getByLabelText("搜索文件名") as HTMLInputElement).value, value);
    await advance(100);
  }
  await advance(199);
  assert.equal(requests.length, 1);
  await advance(1);
  assert.equal(requests.length, 2);
  assert.equal(requests[1].url.searchParams.get("q"), "甲氧氯普胺");
});

test("中文组字期间即使停顿也不请求，结束后再防抖", async () => {
  await mount();
  const input = screen.getByLabelText("搜索文件名");
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: "jia" } });
  await advance(1000);
  assert.equal(requests.length, 1);
  fireEvent.change(input, { target: { value: "甲氧氯普胺" } });
  await advance(1000);
  assert.equal(requests.length, 1);
  fireEvent.compositionEnd(input, { data: "甲氧氯普胺" });
  await advance(299);
  assert.equal(requests.length, 1);
  await advance(1);
  assert.equal(requests[1].url.searchParams.get("q"), "甲氧氯普胺");
});

test("旧后台轮询不能覆盖新文件夹筛选，也不在输入等待时轮询", async () => {
  const view = await mount(true);
  await advance(2000);
  assert.equal(requests.length, 2);
  view.rerender(<FileTable {...props} folderId="new-folder" />);
  await reply(2, "新文件夹资料");
  await reply(1, "旧轮询资料", true, 55);
  assert.ok(screen.getByText("新文件夹资料"));
  assert.equal(screen.queryByText("旧轮询资料"), null);
});

test("中文组字中不触发后台轮询", async () => {
  await mount(true);
  const input = screen.getByLabelText("搜索文件名");
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: "jia" } });
  await advance(3000);
  assert.equal(requests.length, 1);
});

test("输入一变就丢弃旧响应，不等防抖结束；刷新和翻页仍请求最新条件", async () => {
  const view = await mount(false, 40);
  fireEvent.click(document.querySelector(".lucide-chevron-right")!.closest("button")!);
  assert.equal(requests[1].url.searchParams.get("page"), "2");
  fireEvent.change(screen.getByLabelText("搜索文件名"), { target: { value: "最终词" } });
  await reply(1, "旧页结果");
  assert.equal(screen.queryByText("旧页结果"), null);
  await advance(300);
  assert.equal(requests.at(-1)!.url.searchParams.get("page"), "1");
  assert.equal(requests.at(-1)!.url.searchParams.get("q"), "最终词");
  await reply(requests.length - 1, "新词结果");
  view.rerender(<FileTable {...props} refreshKey={1} />);
  assert.equal(requests.at(-1)!.url.searchParams.get("q"), "最终词");
});

test("说明书库组字不请求，旧列表响应不覆盖新查询", async () => {
  const info = { available: true, package_version: "test", data_license: "test", source_label: "test", label_count: 1 };
  render(<LabelLibraryBrowser info={info} />);
  const input = screen.getByLabelText("搜索说明书");
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: "jia" } });
  await advance(1000);
  assert.equal(requests.length, 1);
  fireEvent.change(input, { target: { value: "甲氧氯普胺" } });
  fireEvent.compositionEnd(input);
  await advance(300);
  assert.equal(requests.length, 2);
  const entry = (name: string) => ({ label_id: name, generic_name: name, specs: [], approvals: [] });
  for (const [index, name] of [[1, "新说明书"], [0, "旧说明书"]] as const) {
    await act(async () => { requests[index].resolve(new Response(JSON.stringify({ success: true,
      data: { items: [entry(name)], total: 1 } }))); });
  }
  assert.ok(screen.getByText("新说明书"));
  assert.equal(screen.queryByText("旧说明书"), null);
});

test("正文补录组字不请求，旧筛选响应不覆盖新筛选", async () => {
  render(<TextSupplementQueue open onOpenChange={() => {}} />);
  const input = screen.getByPlaceholderText("搜索资料名");
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: "jia" } });
  await advance(1000);
  assert.equal(requests.length, 1);
  fireEvent.change(input, { target: { value: "甲氧氯普胺" } });
  fireEvent.compositionEnd(input);
  await advance(300);
  assert.equal(requests.length, 2);
  fireEvent.click(screen.getByRole("button", { name: "没有生效 0" }));
  assert.equal(requests.length, 3);
  const data = (name: string) => ({ groups: [{ doc_id: name, title: name, counts: {}, can_write: false, items: [] }], counts_by_state: {}, next_cursor: null });
  for (const [index, name] of [[2, "新补录结果"], [1, "旧关键词补录"], [0, "旧补录结果"]] as const) {
    await act(async () => { requests[index].resolve(new Response(JSON.stringify({ success: true, data: data(name) }))); });
  }
  assert.ok(screen.getByText(/新补录结果/));
  assert.equal(screen.queryByText(/旧补录结果/), null);
  assert.equal(screen.queryByText(/旧关键词补录/), null);
});
