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
const timers = new Map<number, () => void>();
const timerDelays = new Map<number, number>();
let timerNumber = 0;
window.setInterval = ((callback: () => void, delay: number) => {
  timers.set(++timerNumber, callback);
  timerDelays.set(timerNumber, delay);
  return timerNumber;
}) as typeof window.setInterval;
window.clearInterval = ((id: number) => { timers.delete(id); timerDelays.delete(id); }) as typeof window.clearInterval;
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
let holdReads = false;
const pendingReads: { runId: string; resolve: (value: typeof summary) => void; reject: (error: Error) => void }[] = [];
const resultReads: (string | null | undefined)[] = [];
// The batch table reads one row per record from the result view; rows mirror the same synthetic records.
function resultView(runId: string, displayBucket?: string | null) {
  resultReads.push(displayBucket);
  const rows = summary.items.map((item) => ({ item_index: item.item_index, label: item.record_label, child_run_id: null, view: null,
    ...(item.status === "not_completed"
      ? { state: "not_checked", bucket: "not_finished", display_bucket: "not_finished", display: "没查成",
          result_completion: { reader_attention: [{group:"coverage", text:"这份病历没有全部查完", sources:["coverage_gap"]}] } }
      : { state: "legacy", bucket: "clear", display_bucket: "completed", display: "未见问题" }) }));
  const picked = rows.filter(row => !displayBucket || row.display_bucket === displayBucket);
  return { schema: "result_view/v1", source: "batch", run_id: runId, total: rows.length,
    counts: { problem: 0, manual: 0, not_finished: 1, clear: 1 },
    display_counts: { not_finished: 1, completed: 1 }, display_total: rows.length, filtered: picked.length,
    offset: 0, rows: picked, shape: null, unfinished: false };
}
mock("@/lib/api", { getBatchReport: async () => ({status: "not_supported", can_generate: false}), getBatchCheckSummary: async (runId: string) => {
  if (holdReads) return new Promise<typeof summary>((resolve, reject) => pendingReads.push({runId, resolve, reject}));
  if (denied) throw new Error("revoked"); return summary;
},
  getResultViewItems: async (runId: string, query: {display_bucket?: string | null}) => resultView(runId, query.display_bucket) });
mock("next/link", { __esModule: true, default: ({ href, children }: any) => <a href={href}>{children}</a> });
const { canExecuteOwnedRun } = require('@/lib/auth-context');
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'test-owner', role: 'member' } }), canExecuteOwnedRun });
const { BatchCheckSummary } = require("./BatchCheckSummary");
const { render, cleanup, waitFor, fireEvent, screen, within, act } = require("@testing-library/react");
void (async () => {
  const view = render(<BatchCheckSummary runId="batch" />);
  await waitFor(() => assert.ok(view.getByRole("region", { name: "汇总报告" })));
  assert.equal(view.getAllByRole("button", { name: "导出全部明细 Excel" }).length, 1);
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
  const overview = within(view.getByRole("group", { name: "按结果筛选" }));
  assert.deepEqual(overview.getAllByRole("button").map((button: HTMLElement) => button.textContent), ["全部 2", "未完成 1", "已完成 1"]);
  const completed = within(view.getByText("1217263").closest("tr")!);
  assert.ok(completed.getByText("已完成"));
  const unfinished = within(view.getByText("1223249").closest("tr")!);
  assert.match(unfinished.getAllByRole("cell")[1].textContent ?? "", /未完成.*这份病历没有全部查完/);

  const unchecked = await openRecord("1223249");
  assert.match(unchecked.textContent ?? "", /需人工确认药物类别：3/);

  assert.match(unchecked.textContent ?? "", /未检查：16/);
  assert.equal(unchecked.querySelector("details"), null);
  await closeRecord();
  fireEvent.click(view.getByText('1217263'));
  const legacy = await screen.findByRole('dialog');
  assert.match(legacy.textContent ?? '', /这是旧版本的结果，已不再显示/);
  assert.equal((within(legacy).getByRole('button', {name:'下载原始结果'}) as HTMLButtonElement).disabled, true);
  await closeRecord();
  denied = true;
  fireEvent.click(view.getByRole("button", { name: "刷新结果" }));
  await waitFor(() => assert.ok(view.getByRole("alert")));
  assert.equal(view.queryByTestId("batch-result-table"), null);
  assert.equal(rows(), 0);
  cleanup();

  denied = false; summary.status = 'running';
  const ready: boolean[] = [];
  const onReady = (value: boolean) => ready.push(value);
  const running = render(<BatchCheckSummary runId="batch" onReady={onReady} />);
  await waitFor(() => assert.ok(running.getByTestId('batch-result-table')));
  await waitFor(() => assert.equal(timers.size, 1));
  assert.deepEqual([...timerDelays.values()], [4000]);
  const table = running.getByTestId('batch-result-table');
  fireEvent.click(running.getByRole('button', {name: '未完成 1'}));
  await waitFor(() => assert.equal(running.container.querySelectorAll('tbody tr').length, 1));
  assert.equal(resultReads.at(-1), 'not_finished');
  assert.ok(running.getByText('1223249'));
  const readyBeforePoll = ready.length;
  holdReads = true;
  await act(async () => { timers.values().next().value!(); });
  assert.equal(pendingReads.length, 1);
  assert.ok(!running.queryByText('正在读取批次…'), 'background reads retain the summary');
  assert.ok(!running.queryByText('正在读取结果…'));
  assert.ok(running.getByTestId('batch-result-table') === table, 'polling must not unmount the table');
  assert.equal(ready.length, readyBeforePoll, 'polling must not hide the parent result area');
  await act(async () => pendingReads.shift()!.resolve({...summary}));
  assert.ok(running.getByTestId('batch-result-table') === table);
  assert.equal(running.container.querySelectorAll('tbody tr').length, 1, 'selected filter survives polling');
  assert.equal(resultReads.at(-1), 'not_finished');

  // The existing request sequence discards an older response even during background reads.
  await act(async () => { timers.values().next().value!(); });
  await act(async () => { timers.values().next().value!(); });
  const older = pendingReads.shift()!, newer = pendingReads.shift()!;
  await act(async () => newer.resolve({...summary}));
  await act(async () => older.reject(new Error('outdated denial')));
  assert.ok(!running.queryByRole('alert'));
  assert.ok(running.getByTestId('batch-result-table') === table);

  // A current authorization failure still clears results and notifies the parent.
  await act(async () => { timers.values().next().value!(); });
  await act(async () => pendingReads.shift()!.reject(new Error('revoked')));
  assert.equal(running.getByRole('alert').textContent, '无法读取批次详情，请核对当前病历访问权限。');
  assert.equal(running.queryByTestId('batch-result-table'), null);
  assert.equal(ready.at(-1), false);

  holdReads = false;
  fireEvent.click(running.getByRole('button', {name: '刷新结果'}));
  await waitFor(() => assert.ok(running.getByTestId('batch-result-table')));
  holdReads = true;
  fireEvent.click(running.getByRole('button', {name: '刷新结果'}));
  assert.ok(running.getByText('正在读取批次…'), 'manual refresh retains its existing reset behavior');
  assert.equal(running.queryByTestId('batch-result-table'), null);
  await act(async () => pendingReads.shift()!.resolve({...summary}));
  await waitFor(() => assert.ok(running.getByTestId('batch-result-table')));

  await act(async () => { timers.values().next().value!(); });
  const previousRun = pendingReads.shift()!;
  running.rerender(<BatchCheckSummary runId="other-batch" onReady={onReady} />);
  assert.ok(running.getByText('正在读取批次…'), 'a new run clears the previous results');
  assert.equal(running.queryByTestId('batch-result-table'), null);
  assert.equal(pendingReads[0].runId, 'other-batch');
  await act(async () => previousRun.resolve({...summary, status: 'success'}));
  assert.equal(running.queryByTestId('batch-result-table'), null, 'the previous run response is ignored');
  await act(async () => pendingReads.shift()!.resolve({...summary, status: 'success'}));
  await waitFor(() => assert.ok(running.getByTestId('batch-result-table')));
  await waitFor(() => assert.equal(timers.size, 0));
  cleanup();
  console.log("Batch summary DOM: table counts, per-record sheet links, collapsed notes/toggle, absent/empty notes and revoked-access refresh passed");
})().catch((error) => { cleanup(); console.error(error); process.exitCode = 1; });
