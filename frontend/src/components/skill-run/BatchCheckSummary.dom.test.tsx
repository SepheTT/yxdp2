import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, HTMLInputElement: dom.window.HTMLInputElement,
  Element: dom.window.Element, Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent, MutationObserver: dom.window.MutationObserver,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
function mock(path: string, exports: object) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}
const summary = { owner_user_id: 'test-owner', kind: "encounter_batch_summary_v1", run_id: "batch", status: "success", unfinished: false,
  counts: { total: 2, success: 0, not_applicable: 1, not_completed: 1, partial: 0, failed: 0, not_run: 0,
    issue_count: 0, blocked_issue_count: 0, not_checked_count: 16, class_confirmation_count: 3, ledger_not_applicable: 0, counts_unknown: 0 },
  items: [
    { item_index: 0, record_label: "1217263", status: "not_applicable", execution_status: "success",
      version_id: "v1", issue_count: 0, blocked_issue_count: 0, not_checked_count: 0, class_confirmation_count: 0,
      ledger_status: "complete", expected_complete: true, report_url: "/skill-runs/na", issues: [],
      summary_notes: ["未见目标用药\n请药师核对", "旧格式说明文本（引用的病历内容未核实到原文）", "  "] },
    { item_index: 1, record_label: "1223249", status: "not_completed", execution_status: "success",
      version_id: "v2", issue_count: 0, blocked_issue_count: 0, not_checked_count: 16, class_confirmation_count: 3,
      ledger_status: "partial", expected_complete: false, report_url: "/skill-runs/unchecked", issues: [] },
  ] };
let denied = false;
// The batch table reads one row per record from the result view; rows mirror the same synthetic records.
const displays: Record<string, string> = { not_applicable: "未见问题", not_completed: "没查成" };
function resultView() {
  const rows = summary.items.map((item) => ({ item_index: item.item_index, label: item.record_label, child_run_id: null,
    state: "legacy", display: displays[item.status], view: null }));
  const counts: Record<string, number> = {};
  for (const row of rows) counts[row.display] = (counts[row.display] || 0) + 1;
  return { schema: "result_view/v1", source: "batch", run_id: "batch", total: rows.length, counts, filtered: rows.length,
    offset: 0, rows, shape: null, unfinished: false };
}
mock("@/lib/api", { getBatchReport: async () => ({status: "not_supported", can_generate: false}), getBatchCheckSummary: async () => { if (denied) throw new Error("revoked"); return summary; },
  getResultViewItems: async () => resultView() });
mock("next/link", { __esModule: true, default: ({ href, children }: any) => <a href={href}>{children}</a> });
const { canExecuteOwnedRun } = require('@/lib/auth-context');
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'test-owner', role: 'member' } }), canExecuteOwnedRun });
const { BatchCheckSummary } = require("./BatchCheckSummary");
const { render, cleanup, waitFor, fireEvent, screen, within } = require("@testing-library/react");
void (async () => {
  const view = render(<BatchCheckSummary runId="batch" />);
  await waitFor(() => assert.ok(view.getByRole("region", { name: "汇总报告" })));
  assert.equal(view.getAllByRole("button", { name: "下载明细总表 Excel" }).length, 1);
  const rows = () => view.container.querySelectorAll("tbody tr").length;
  // Each record's full report opens in the side sheet; the sheet closes before the next one opens.
  async function openRecord(label: string) {
    fireEvent.click(view.getByText(label));
    return (await screen.findByRole("dialog")).querySelector("article")!;
  }
  async function closeRecord() {
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "关闭" }));
    await waitFor(() => assert.equal(screen.queryByRole("dialog"), null));
  }
  await waitFor(() => assert.equal(rows(), 2));
  const text = view.container.textContent ?? "";
  assert.match(text, /已保存 2 \/ 2/);
  assert.ok(view.getByRole("button", { name: "未见问题 1" }));
  assert.ok(view.getByRole("button", { name: "没查成 1" }));
  assert.match(text, /只重跑执行失败或未运行的，已保存的报告保留。/);
  const unchecked = await openRecord("1223249");
  assert.match(unchecked.textContent ?? "", /需人工确认药物类别：3/);
  assert.match(unchecked.textContent ?? "", /未完成检查/);
  assert.match(unchecked.textContent ?? "", /未检查：16/);
  assert.equal(unchecked.querySelector("details"), null);
  await closeRecord();
  const article = await openRecord("1217263");
  assert.match(article.textContent ?? "", /检查已完成/);
  assert.match(article.textContent ?? "", /未检查：0/);
  assert.equal(article.querySelector("a")?.getAttribute("href"), "/skill-runs/na");
  const notes = article.querySelector("details")!;
  assert.equal(notes.open, false);
  assert.equal(notes.querySelector("summary")?.textContent, "说明（2 条）");
  assert.equal(notes.querySelectorAll("li").length, 2);
  fireEvent.click(notes.querySelector("summary"));
  assert.equal(notes.open, true);
  assert.match(notes.textContent ?? "", /未见目标用药\n请药师核对/);
  assert.match(notes.textContent ?? "", /引用的病历内容未核实到原文/);
  assert.doesNotMatch(notes.textContent ?? "", /问题 1/);
  assert.match(article.textContent ?? "", /问题提示：0/);
  await closeRecord();
  summary.items[0].summary_notes = [];
  fireEvent.click(view.getByRole("button", { name: "刷新结果" }));
  await waitFor(() => assert.equal(rows(), 2));
  assert.equal((await openRecord("1217263")).querySelector("details"), null);
  await closeRecord();
  denied = true;
  fireEvent.click(view.getByRole("button", { name: "刷新结果" }));
  await waitFor(() => assert.ok(view.getByRole("alert")));
  assert.equal(view.queryByTestId("batch-result-table"), null);
  assert.equal(rows(), 0);
  cleanup();
  console.log("Batch summary DOM: table counts, per-record sheet links, collapsed notes/toggle, absent/empty notes and revoked-access refresh passed");
})().catch((error) => { cleanup(); console.error(error); process.exitCode = 1; });
