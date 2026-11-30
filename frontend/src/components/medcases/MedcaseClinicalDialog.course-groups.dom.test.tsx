/**
 * 病程页签：入院记录按数据类别显示二级标题（主诉、现病史、体格检查等），
 * 病程记录仍按条显示日期。
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/", pretendToBeVisual: true });
for (const [key, value] of Object.entries({
  window: dom.window, self: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent, PointerEvent: dom.window.MouseEvent, HTMLInputElement: dom.window.HTMLInputElement,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window), React,
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, {
  IS_REACT_ACT_ENVIRONMENT: true,
  requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
  cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window),
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
});
for (const method of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, method, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});

const admission = [
  { detail_id: "a1", visit_date: "2026-09-22", data_source: "ADMISSION_RECORD", data_type: "CHIEF_COMPLAINT",
    source_label: "入院记录", type_label: "主诉", fields: { name: "入院记录", preview: "反复咳嗽、咳痰" } },
  { detail_id: "a2", visit_date: "2026-09-22", data_source: "ADMISSION_RECORD", data_type: "PHYSICAL_EXAMINATION",
    source_label: "入院记录", type_label: "体格检查", fields: { name: "入院记录", preview: "发育正常" } },
  { detail_id: "a3", visit_date: "2026-09-22", data_source: "ADMISSION_RECORD", data_type: "PRESENT_ILLNESS_HISTORY",
    source_label: "入院记录", type_label: "现病史", fields: { name: "入院记录", preview: "2年余前受凉后" } },
];
const progress = [
  { detail_id: "c1", visit_date: "2026-09-21", data_source: "COURSE_RECORD", data_type: "COURSE_INFO",
    source_label: "日常病程记录", type_label: "病程记录", fields: { name: "日常病程记录", preview: "病程内容一" } },
  { detail_id: "c2", visit_date: "2026-09-20", data_source: "COURSE_RECORD", data_type: "COURSE_INFO",
    source_label: "日常病程记录", type_label: "病程记录", fields: { name: "日常病程记录", preview: "病程内容二" } },
];
const asked: string[] = [];
const apiPath = require.resolve("@/lib/hospital-api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  listMedcaseClinicalDetails: async (_id: string, _tab: string, filter: string) => {
    asked.push(filter);
    return { items: filter === "progress" ? progress : filter === "admission" ? admission : [...admission, ...progress], total: 5 };
  },
  getMedcaseDetail: async () => ({ data_content: "原文正文" }),
} } as never;

async function main() {
  const { render, screen, fireEvent, cleanup, waitFor } = await import("@testing-library/react");
  const { MedcaseClinicalDialog } = require("./MedcaseClinicalDialog");
  const headings = () => screen.queryAllByRole("heading", { level: 4 }).map((node) => node.textContent);

  render(<MedcaseClinicalDialog record={{ id: "m1", patient_name: "合成", mc_code: "SYN-1" } as never}
    onClose={() => {}} trigger={{ current: null }} />);
  fireEvent.mouseDown(await screen.findByRole("tab", { name: "病程" }), { button: 0 });
  await waitFor(() => assert.deepEqual(headings(), ["主诉", "现病史", "体格检查", "病程记录"]));
  // 全部：入院记录各节带来源，病程记录两条各自显示日期。
  assert.ok(screen.getAllByText("入院记录").length >= 3);
  assert.ok(screen.getByText("2026-09-21"));
  assert.equal(screen.getAllByRole("button", { name: "查看原文" }).length, 5);

  fireEvent.click(screen.getByRole("button", { name: "入院记录" }));
  await waitFor(() => assert.deepEqual(headings(), ["主诉", "现病史", "体格检查"]));
  assert.equal(asked.at(-1), "admission");
  // 同一天入院记录只在节标题上留一次日期。
  assert.equal(screen.getAllByText("2026-09-22").length, 3);
  assert.ok(screen.getByText("反复咳嗽、咳痰"));

  fireEvent.click(screen.getByRole("button", { name: "病程记录" }));
  await waitFor(() => assert.deepEqual(headings(), ["病程记录"]));
  assert.equal(screen.queryByText("主诉"), null);
  assert.ok(screen.getByText("病程内容二"));
  cleanup();
}

void main();
