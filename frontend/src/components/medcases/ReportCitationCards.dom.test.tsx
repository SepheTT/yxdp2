import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true });
Object.assign(dom.window.HTMLElement.prototype, { scrollIntoView() {} });
const { act } = require("react");
const { createRoot } = require("react-dom/client");
const { ReportMarkdown } = require("./ReportCitationCards");

const content = "## 发现的问题\n理由：缺乏适应证依据。 [S1]\n\n## 引用原文\n[S1] 病历原文（医嘱单（长期） 2026-09-11）\n- 药品名称: 注射用艾司奥美拉唑钠";
const locator = { kind: "snapshot_detail", detail_id: "d1", unit_id: "detail:x:0", version_id: "v1", parse_run_id: "p1",
  detail_start: 0, detail_end: 30, segment_index: 0 };

test("expanded citation shows the original quote and opens the record at that detail", async () => {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(<ReportMarkdown content={content} sources={{ S1: {
    source_kind: null, document_name: "医嘱单（长期）", page_no: null, quote: "- 药品名称: 注射用艾司奥美拉唑钠",
    source_ref: "r1", version_id: "v1", encounter_id: "e1", locator, start: 0, end: 30 } as never }} />));
  const row = [...host.querySelectorAll("button")].find((b) => b.textContent?.includes("S1"))!;
  await act(async () => row.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true })));
  assert.match(host.textContent || "", /注射用艾司奥美拉唑钠/);
  const link = host.querySelector("a[href^='/patient-records/e1']");
  assert.ok(link, "has a link to the original record");
  assert.match(link!.getAttribute("href")!, /detail=d1/);
  await act(async () => root.unmount());
});

test("citation without a record identity shows the quote but no link", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<ReportMarkdown content={content} sources={{ S1: {
    source_kind: "record", document_name: null, page_no: null, quote: "x" } as never }} />));
  const row = [...host.querySelectorAll("button")].find((b) => b.textContent?.includes("S1"))!;
  await act(async () => row.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true })));
  assert.equal(host.querySelector("a[href^='/patient-records/']"), null);
  await act(async () => root.unmount());
});
