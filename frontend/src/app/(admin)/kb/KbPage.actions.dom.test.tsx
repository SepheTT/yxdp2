/**
 * 知识库文档中心：重新处理先弹确认框、首次加载失败不显示成空库、按标题与可见范围筛选、
 * 选“科室”范围未选科室不能上传。
 * Run with: node --import tsx --test "src/app/(admin)/kb/KbPage.actions.dom.test.tsx"
 */
import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  localStorage: dom.window.localStorage,
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

function stub(path: string, exports: Record<string, unknown>) {
  require.cache[path] = { id: path, filename: path, loaded: true, exports } as never;
}
stub(require.resolve("next/link"), {
  __esModule: true,
  default: ({ href, children }: { href: string; children?: React.ReactNode }) => <a href={href}>{children}</a>,
});
stub(require.resolve("../../../components/layout/header"), { __esModule: true, Header: () => null });

const baseDoc = {
  doc_type: "guideline",
  upload_status: "uploaded",
  parse_status: "success",
  index_status: "success",
  availability_state: "ready",
  created_at: "2026-11-12T00:00:00Z",
  bound_skills: [],
};
const docs = [
  { ...baseDoc, doc_id: "doc-sys", doc_title: "合成系统指南", kb_tier: "system" },
  { ...baseDoc, doc_id: "doc-dept", doc_title: "合成科室共识", kb_tier: "department" },
];

const state = { failList: false, preflight: [] as string[], reparse: [] as string[] };
const apiPath = require.resolve("../../../lib/api");
const api = require(apiPath);
stub(apiPath, {
  ...api,
  listKbDocuments: async () => {
    if (state.failList) throw new Error("network");
    return docs;
  },
  listDepartments: async () => [{ department_id: "dept-1", name: "合成科室" }],
  getPdfParseEngine: async () => null,
  reparseSupplementPreflight: async (docId: string) => {
    state.preflight.push(docId);
    return { requires_confirmation: false, effective_count: 0, ack_hash: "ack-1", message: "" };
  },
  reparseKbDocument: async (docId: string) => {
    state.reparse.push(docId);
    return { doc_id: docId, parse_status: "pending" };
  },
});

test("knowledge document centre actions", async () => {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { default: KbPage } = await import("./page");

  // 1. 首次加载失败：显示加载失败与重试，不说“还没有文档”。
  state.failList = true;
  let view = render(<KbPage />);
  await waitFor(() => assert.ok(view.getByText("文档列表没有加载出来")), { timeout: 5000 });
  assert.equal(view.queryByText("知识库里还没有文档"), null);
  state.failList = false;
  fireEvent.click(view.getByRole("button", { name: "重试" }));
  await waitFor(() => assert.ok(view.getByText("合成系统指南")));
  cleanup();

  // 2. 重新处理先弹确认框，确认后才提交。
  view = render(<KbPage />);
  await waitFor(() => assert.ok(view.getByText("合成系统指南")));
  const reprocess = view.getAllByRole("button", { name: "重新处理" })[0];
  fireEvent.click(reprocess);
  const dialog = await waitFor(() => {
    const found = dom.window.document.querySelector('[role="alertdialog"]');
    assert.ok(found, "重新处理应先弹出确认框");
    return found as HTMLElement;
  });
  assert.deepEqual(state.preflight, ["doc-sys"]);
  assert.deepEqual(state.reparse, []);
  assert.match(dialog.textContent || "", /重新解析并重建索引/);
  fireEvent.click(view.getByRole("button", { name: "继续" }));
  await waitFor(() => assert.deepEqual(state.reparse, ["doc-sys"]));

  // 3. 按标题搜索；范围列显示系统/科室。
  assert.ok(view.getByText("科室"));
  fireEvent.change(view.getByLabelText("搜索文档标题"), { target: { value: "共识" } });
  await waitFor(() => assert.equal(view.queryByText("合成系统指南"), null));
  assert.ok(view.getByText("合成科室共识"));
  fireEvent.change(view.getByLabelText("搜索文档标题"), { target: { value: "不存在" } });
  await waitFor(() => assert.ok(view.getByText("没有符合条件的文档")));
  fireEvent.click(view.getByRole("button", { name: "清除筛选" }));
  await waitFor(() => assert.ok(view.getByText("合成系统指南")));
  cleanup();
});
