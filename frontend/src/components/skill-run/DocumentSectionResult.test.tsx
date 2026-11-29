import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const { renderToStaticMarkup } = require("react-dom/server") as { renderToStaticMarkup: (value: React.ReactNode) => string };
const previewPath = require.resolve("@/components/knowledge-sources/KnowledgeSourcePreviewDialog");
require.cache[previewPath] = { id: previewPath, filename: previewPath, loaded: true, exports: {
  KnowledgeSourcePreviewDialog: ({ owner, sourceRef, initialPage }: {
    owner: { runId: string }; sourceRef: string; initialPage: number;
  }) => <p>{owner.runId} · {sourceRef} · {initialPage}</p>,
} } as NodeModule;
const { DocumentSectionResult } = require("./DocumentSectionResult") as typeof import("./DocumentSectionResult");
function render(sections: unknown[], page_gaps: unknown[] = []) {
  const html = renderToStaticMarkup(<DocumentSectionResult value={{
    columns: ["内容"], rows: [{ cells: { 内容: "整理正文" }, status: "已核对依据",
      basis: [{ document_name: "资料.pdf", page_no: 2, quote: "逐字原文" }] }],
    completion: { status: "partial" }, sections, page_gaps,
  }} />);
  return new JSDOM(html).window.document;
}

test("段信息显示文件名，未覆盖块逐个显示页码与片段", () => {
  const doc = render([{ document_name: "资料原文件.pdf", document_id: "doc-internal-id", pages: [2],
    status: "partial", needs_manual: true, reason: "structure_gap", row_count: 0,
    gap_units: [{ unit_id: "block-one", page_no: 2, excerpt: "第一块的原文开头" },
      { unit_id: "block-two", page_no: 3, excerpt: "第二块的原文开头" }] }]);
  const cells = doc.querySelectorAll("table")[1].querySelectorAll("tbody td");
  assert.ok(cells[0].textContent?.includes("资料原文件.pdf"));
  assert.ok(!cells[0].textContent?.includes("doc-internal-id"));
  const gaps = cells[3].querySelectorAll("li");
  assert.ok(gaps.length === 2);
  assert.ok(gaps[0].textContent === "block-one（第2页）：第一块的原文开头");
  assert.ok(gaps[1].textContent === "block-two（第3页）：第二块的原文开头");
});

test("无条目段显示声明和原因，真实缺口同时保留人工核对提示", () => {
  const doc = render([{ status: "no_entries_declared", row_count: 0, no_entries_reason: "本段只有标题" },
    { status: "partial", entry_status: "no_entries_declared", row_count: 0, needs_manual: true,
      reason: "structure_gap", no_entries_reason: "可读范围没有条目", gap_units: [{ unit_id: "missing", page_no: 4, excerpt: "待核原文" }] }]);
  const rows = doc.querySelectorAll("table")[1].querySelectorAll("tbody tr");
  assert.ok(rows[0].textContent?.includes("本次回答称没有条目"));
  assert.ok(rows[0].textContent?.includes("本段只有标题"));
  assert.ok(!rows[0].textContent?.includes("需人工核对"));
  assert.ok(rows[1].textContent?.includes("本次回答称可读范围内没有条目；需人工核对"));
  assert.ok(rows[1].textContent?.includes("结构缺口"));
  assert.ok(rows[1].textContent?.includes("待核原文"));
});

test("旧结果缺片段时显式提示，缺文件名时回退文档编号", () => {
  const doc = render([{ document_id: "fallback-id", status: "failed", row_count: 0,
    gap_units: [{ unit_id: "legacy-block" }] }]);
  const text = doc.querySelectorAll("table")[1].textContent ?? "";
  assert.ok(text.includes("fallback-id"));
  assert.ok(text.includes("legacy-block（第?页）：原文片段不可用，须打开原文核对"));
});

test("整理正文与单独出处保留在不同格子", () => {
  const doc = render([]);
  const cells = doc.querySelector("tbody tr")!.querySelectorAll("td");
  assert.ok(cells[0].textContent === "整理正文");
  assert.ok(cells[3].textContent === "《资料.pdf》第2页：逐字原文");
});

test("不可读页单独列出，保留可读段的结果", () => {
  const doc = render([{ status: "complete", pages: [1], row_count: 1 }],
    [{ document_id: "d", page_no: 2, notice: "《资料.pdf》第 2 页识别内容不可靠，请核对原件或上传清晰版。" }]);
  assert.match(doc.querySelector('[aria-label="不可读原文"]')?.textContent ?? "", /第 2 页识别内容不可靠/);
  assert.match(doc.querySelectorAll("table")[1].textContent ?? "", /有行完成/);
  assert.doesNotMatch(doc.querySelectorAll("table")[1].textContent ?? "", /第 2 页识别内容不可靠/);
});

test("打开归并后的出处使用保留行的真实子运行和物理页", () => {
  const dom = new JSDOM("<!doctype html><html><body></body></html>");
  for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document,
    navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Node: dom.window.Node })) {
    Object.defineProperty(globalThis, key, { value, configurable: true });
  }
  const { render, fireEvent } = require("@testing-library/react") as typeof import("@testing-library/react");
  const view = render(<DocumentSectionResult value={{ columns: ["原文"], rows: [{
    cells: { 原文: "已交付原文" }, source_run_id: "kept-child",
    origins: [{ child_run_id: "other-child" }, { child_run_id: "kept-child" }],
    basis: [{ document_name: "资料.pdf", page_no: 7, source_ref: "real-ref", quote: "已交付原文" }],
  }] }} />);
  fireEvent.click(view.getByRole("button", { name: "《资料.pdf》第7页" }));
  assert.ok(view.getByText("kept-child · real-ref · 7"));
  view.unmount();
  dom.window.close();
});
