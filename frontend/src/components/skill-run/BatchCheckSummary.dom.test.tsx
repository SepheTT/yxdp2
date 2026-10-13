import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, MutationObserver: dom.window.MutationObserver,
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
mock("@/lib/api", { getBatchCheckSummary: async () => { if (denied) throw new Error("revoked"); return summary; } });
mock("next/link", { __esModule: true, default: ({ href, children }: any) => <a href={href}>{children}</a> });
const { canExecuteOwnedRun } = require('@/lib/auth-context');
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'test-owner', role: 'member' } }), canExecuteOwnedRun });
const { BatchCheckSummary } = require("./BatchCheckSummary");
const { render, cleanup, waitFor, fireEvent } = require("@testing-library/react");
void (async () => {
  const view = render(<BatchCheckSummary runId="batch" />);
  await waitFor(() => assert.equal(view.container.querySelectorAll("article").length, 2));
  const text = view.container.textContent ?? "";
  assert.match(text, /无相关用药\/不适用（检查已完成） 1/);
  assert.match(text, /未完成检查 1/);
  assert.match(text, /材料全部交付、台账全部不适用且无问题/);
  const articles = [...view.container.querySelectorAll("article")];
  assert.match(articles[0].textContent ?? "", /检查已完成/);
  assert.match(articles[0].textContent ?? "", /未检查：0/);
  assert.match(articles[1].textContent ?? "", /需人工确认药物类别：3/);
  assert.match(text, /需人工确认药物类别 3/);
  assert.match(articles[1].textContent ?? "", /未完成检查/);
  assert.match(articles[1].textContent ?? "", /未检查：16/);
  assert.equal(articles[0].querySelector("a")?.getAttribute("href"), "/skill-runs/na");
  const notes = articles[0].querySelector("details")!;
  assert.equal(notes.open, false);
  assert.equal(notes.querySelector("summary")?.textContent, "说明（2 条）");
  assert.equal(notes.querySelectorAll("li").length, 2);
  fireEvent.click(notes.querySelector("summary"));
  assert.equal(notes.open, true);
  assert.match(notes.textContent ?? "", /未见目标用药\n请药师核对/);
  assert.match(notes.textContent ?? "", /引用的病历内容未核实到原文/);
  assert.doesNotMatch(notes.textContent ?? "", /问题 1/);
  assert.match(text, /问题提示 0/);
  assert.match(articles[0].textContent ?? "", /问题提示：0/);
  assert.equal(articles[1].querySelector("details"), null);
  summary.items[0].summary_notes = [];
  fireEvent.click(view.getByRole("button", { name: "刷新结果" }));
  await waitFor(() => assert.equal(view.container.querySelectorAll("article").length, 2));
  assert.equal(view.container.querySelector("details"), null);
  denied = true;
  fireEvent.click(view.getByRole("button", { name: "刷新结果" }));
  await waitFor(() => assert.ok(view.getByRole("alert")));
  assert.equal(view.container.querySelectorAll("article").length, 0);
  cleanup();
  console.log("Batch summary DOM: counts, links, collapsed notes/toggle, absent/empty notes and revoked-access refresh passed");
})().catch((error) => { cleanup(); console.error(error); process.exitCode = 1; });
