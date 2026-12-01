/**
 * Page-level regression using the real page, workbench and summary renderers.
 * batch-check-detail.json: sanitized local API response on 2026-10-06 from
 * 71f417c5-58da-4ebb-bc25-728bba05dde3; identifiers/free text are synthetic.
 * PPI uses the table_review_service.summary/table_review_projection contract;
 * local historical PPI summaries return 403, so it is a contract fixture.
 * Run: node --import tsx src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import batchDetailFixture from "./__fixtures__/batch-check-detail.json";
import type { SkillRunDetail } from "@/lib/api";
import type { BatchSummary } from "./batch-check-types";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/skill-runs/fixture" });
for (const [key, value] of Object.entries({
  window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement, Element: dom.window.Element, Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  MutationObserver: dom.window.MutationObserver,
  localStorage: dom.window.localStorage,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React,
  fetch: async () => { throw new Error("Unexpected network request in offline DOM test"); },
});
function mock(path: string, exports: object) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}
mock("next/link", { __esModule: true, default: React.forwardRef<HTMLAnchorElement, React.ComponentProps<"a">>(
  ({ children, ...props }, ref) => <a ref={ref} {...props}>{children}</a>,
) });
mock('next/navigation', {useRouter: () => ({push() {}})});
mock("@/components/layout/header", { Header: () => <header /> });

const batchDetail = batchDetailFixture as SkillRunDetail;
const batchSummary = batchDetail.analysis_result!.batch_check_summary as BatchSummary;
let detail = batchDetail;
let denyBatch = false;
let wordView: SkillRunDetail["result_view"];
const reads: Array<{ kind: string; runId: string }> = [];
const exportsCalled: Array<{ kind: string; runId: string }> = [];
const downloads: Array<{ blob: Blob; filename: string }> = [];
const artifactDownloads: Array<{ runId: string; path: string; name?: string }> = [];
let artifactDownloadError = false;
const blob = new Blob(["offline export fixture"]);
// The batch table reads one row per record from the result view; rows mirror the fixture's records.
const displays: Record<string, string> = { partial: "发现问题", not_applicable: "未见问题", not_completed: "没查成", not_run: "运行中" };
// The server puts each row in exactly one bucket; counts are by bucket.
const buckets: Record<string, string> = { partial: "problem", not_applicable: "clear", not_completed: "not_finished", not_run: "not_finished" };
function resultView(runId: string) {
  const items = (detail.analysis_result!.batch_check_summary as BatchSummary).items;
  const rows = items.map((item) => ({ item_index: item.item_index, label: item.record_label || "", child_run_id: null,
    state: item.status === "not_run" ? "running" : "legacy", display: displays[item.status], bucket: buckets[item.status],
    display_bucket: buckets[item.status], summary: "", view: null }));
  const counts: Record<string, number> = { problem: 0, manual: 0, not_finished: 0, clear: 0 };
  for (const row of rows) counts[row.bucket] += 1;
  return { schema: "result_view/v1", source: "batch", run_id: runId, total: rows.length, counts, filtered: rows.length,
    display_counts: counts, display_total: rows.length,
    offset: 0, rows, shape: null, unfinished: rows.some((row) => row.state === "running") };
}
const realApi = require("@/lib/api");
mock("@/lib/api", { ...realApi,
  downloadChatArtifact: async (runId: string, path: string, name?: string) => {
    artifactDownloads.push({ runId, path, name });
    if (artifactDownloadError) throw new Error("文件下载失败");
  },
  getSkillRunControls: async () => ({ status: detail.status, can_stop: false, can_rerun: false, stop_requested: false }),
  getUnifiedSkillRunDetail: async (runId: string) => { assert.equal(runId, detail.run_id); return detail; },
  getUnifiedSkillRunProgress: async () => ({ events: [], event_count: 0, technical_access: false }),
  getBatchCheckSummary: async (runId: string) => {
    reads.push({ kind: "batch", runId });
    if (denyBatch) throw new Error("access revoked");
    return detail.analysis_result!.batch_check_summary as BatchSummary;
  },
  getResultViewItems: async (runId: string) => resultView(runId),
  getResultView: async (runId: string) => {
    reads.push({ kind: "word", runId });
    if (!wordView) throw new Error("access revoked");
    return wordView;
  },
  getTableReviewSummary: async (runId: string) => { reads.push({ kind: "table", runId }); return {}; },
  // An older batch has no author export; the page falls back to the batch workbook.
  downloadResultView: async (runId: string) => { exportsCalled.push({ kind: "result-view", runId }); throw new Error("no author shape"); },
  downloadBatchCheck: async (runId: string) => { exportsCalled.push({ kind: "batch", runId }); return blob; },
  downloadTableReview: async (runId: string) => { exportsCalled.push({ kind: "table", runId }); return blob; },
});
mock("@/lib/artifact-export", { ...require("@/lib/artifact-export"),
  downloadBlob: (blob: Blob, filename: string) => downloads.push({ blob, filename }) });
const { canExecuteOwnedRun } = require('@/lib/auth-context');
const memberAuth = () => ({ user: { user_id: 'test-owner', role: 'member' } });
mock('@/lib/auth-context', { useAuth: memberAuth, useOptionalAuth: memberAuth, canExecuteOwnedRun });
const { SkillRunDetailPage } = require("./SkillRunDetailPage") as typeof import("./SkillRunDetailPage");
const { render, cleanup, waitFor, fireEvent, within, screen } = require("@testing-library/react") as typeof import("@testing-library/react");

// A record's full report opens in the side sheet; it closes before the next one opens.
async function openRecord(row: Element) {
  fireEvent.click(row);
  return await screen.findByRole("dialog");
}
async function closeRecord() {
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "关闭" }));
  await waitFor(() => assert.equal(screen.queryByRole("dialog"), null));
}
async function wordExportCase() {
  const cached: NonNullable<SkillRunDetail["result_view"]> = {
    schema: "result_view/v1", source: "author", kind: "sections", show: "all",
    state: "done", state_label: "", reasons: [], notes: [], conclusion: null, fields: [],
    sections: [{key: "body", title: "小标题", cited: true, text: "缓存正文", sources: ["s"], unverified: false}],
    refs: {s: {quote: "缓存出处"}}, revision: 0, stale_edits: [], editable: false,
  };
  detail = {...batchDetail, status: "success", analysis_result: {output: "缓存正文"}, result_view: cached};
  reads.length = 0;
  downloads.length = 0;
  const page = render(<SkillRunDetailPage runId={detail.run_id} />);
  const button = await page.findByRole("button", {name: "导出 Word"});
  assert.ok(within(page.getByTestId("author-result")).getByText("缓存正文"));
  fireEvent.click(button);
  await page.findByText("导出失败，请核对权限后重试。");
  assert.equal(downloads.length, 0);
  wordView = {...cached, item_review_report_hash: null,
    sections: [{...cached.sections[0], text: "复核后正文", sources: []}], refs: {}};
  fireEvent.click(button);
  await waitFor(() => assert.equal(downloads.length, 1));
  const html = await downloads[0].blob.text();
  assert.match(html, /复核后正文/);
  assert.doesNotMatch(html, /缓存正文|缓存出处/);
  assert.deepEqual(reads, Array.from({length: 2}, () => ({kind: "word", runId: detail.run_id})));
  cleanup();
  console.log("PASS Word export uses authorized fresh result and refuses a revoked run");
}
async function batchCase() {
  detail = batchDetail;
  reads.length = 0; exportsCalled.length = 0; downloads.length = 0;
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.queryByTestId("batch-check-summary"), "batch summary must mount from the page"));
  const section = view.getByTestId("batch-check-summary");
  const summary = within(section);
  const rows = () => [...section.querySelectorAll("tbody tr")];
  await waitFor(() => assert.equal(rows().length, 3));
  assert.equal(view.getByRole("tab", { name: "结果" }).getAttribute("aria-selected"), "true");
  await view.findByRole("group", { name: "按结果筛选" });
  for (const name of ["全部 3", "有问题 1", "未完成 1", "未见问题 1"]) assert.ok(view.getByRole("button", { name }));
  assert.doesNotMatch(view.container.textContent || "", /分析结果包含 1 个字段/);
  for (const [i, item] of batchSummary.items.entries()) {
    const sheet = await openRecord(rows()[i]);
    // An old batch row without a recorded child run is history: one line, and nothing to download.
    assert.ok(within(sheet).getByText(/这是旧版本的结果，已不再显示/), item.record_label ?? undefined);
    assert.equal((within(sheet).getByRole("button", { name: "下载原始结果" }) as HTMLButtonElement).disabled, true);
    await closeRecord();
  }
  assert.deepEqual(reads, [{ kind: "batch", runId: detail.run_id }]);
  fireEvent.click(view.getByRole("button", { name: "导出 Excel" }));
  await waitFor(() => assert.equal(downloads.length, 1));
  assert.deepEqual(exportsCalled, [{ kind: "result-view", runId: detail.run_id }, { kind: "batch", runId: detail.run_id }]);
  assert.deepEqual(downloads, [{ blob, filename: "批量检查.xlsx" }]);
  // The dedicated API's authorization check must still remove old details.
  denyBatch = true;
  fireEvent.click(summary.getByRole("button", { name: "刷新结果" }));
  await waitFor(() => assert.ok(summary.getByRole("alert")));
  assert.equal(summary.queryByTestId("batch-result-table"), null);
  assert.equal(rows().length, 0);
  assert.equal((view.getByRole("button", { name: "导出 Excel" }) as HTMLButtonElement).disabled, true);
  denyBatch = false;
  cleanup();
  console.log("PASS batch page: workbench, table rows/counts, per-record sheet links, export fallback, revoked access");
}
async function ordinaryCase() {
  reads.length = 0;
  detail = { ...batchDetail, status: "success", capability_name: "meeting-minutes-generator", capability_version_number: 3,
    task_display_name: "科室会议纪要", result_status_facts: { kind: "unknown", state: "unknown" },
    analysis_result: { output: "普通工作流结果", batch_check_summary: { kind: "unknown" } },
  };
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.getByText("普通工作流结果")));
  await waitFor(() => assert.ok(view.queryByTestId("run-workbench-shell")));
  assert.equal(view.queryByTestId("batch-check-summary"), null);
  const breadcrumb = within(view.getByRole('navigation', { name: '面包屑' }));
  assert.equal(breadcrumb.getByRole('link', { name: '运行记录' }).getAttribute('href'), '/skill-runs');
  assert.equal(within(breadcrumb.getByRole('list')).getByRole('listitem', { current: 'page' }).textContent, '运行详情');
  assert.equal(view.queryByTestId("table-review-summary"), null);
  const header=within(view.getByTestId("run-result-header"));
  assert.ok(header.getByRole("heading", {name:"科室会议纪要"}));
  assert.ok(header.getByText("第 3 版"));
  assert.ok(header.getByText("已完成"));
  assert.equal(header.queryByText(/检查范围/), null);
  assert.equal(header.queryByText("这次没有记录检查结论"), null);
  assert.deepEqual(reads, []);
  cleanup();
  console.log("PASS ordinary workflow: workbench view retained");
}
// A result that could not be arranged into the author's shape: the run's own record opens under it.
async function unarrangedCase() {
  const view = (organized: boolean) => ({ schema: "result_view/v1", source: "author", kind: "row", show: "problems_only",
    state: "manual_required", state_label: "待人工判断", reasons: ["没能整理成作者的结果样子，请看原始记录"], notes: [],
    conclusion: { label: "结论", options: ["合理", "不合理"], value: null, display: "待人工判断" }, fields: [], sections: [],
    refs: {}, revision: 0, stale_edits: [], editable: false, organized });
  for (const organized of [false, true]) {
    detail = { ...batchDetail, analysis_result: { output: "原始的完整结论正文" }, result_view: view(organized) } as typeof detail;
    const page = render(<SkillRunDetailPage runId={detail.run_id} />);
    await waitFor(() => assert.ok(page.getByTestId("author-result")));
    const original = page.getByTestId("original-record") as HTMLDetailsElement;
    assert.equal(original.open, !organized);
    assert.ok(within(original).getByText("原始的完整结论正文"));
    cleanup();
  }
  console.log("PASS unarranged author result keeps the original record open");
}
async function queuedBatchCase() {
  reads.length = 0;
  const summary: BatchSummary = { ...batchSummary, status: "queued", unfinished: true,
    counts: Object.fromEntries(Object.keys(batchSummary.counts).map((key) => [key, ["total", "not_run"].includes(key) ? 3 : 0])),
    items: batchSummary.items.map((item) => ({ ...item, child_run_id: null, report_url: null,
      execution_status: "not_run", status: "not_run", issue_count: null, blocked_issue_count: null,
      not_checked_count: null, issues: [], analysis_completion: null, ledger_status: null,
      expected_complete: null, record_evidence_status: null, basis_status: null, clinical_review_status: null })),
  };
  detail = { ...batchDetail, status: "queued", analysis_result: { batch_check_summary: summary } };
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.queryByTestId("batch-check-summary")));
  const section = view.getByTestId("batch-check-summary");
  await waitFor(() => assert.equal(section.querySelectorAll("tbody tr").length, 3));
  await view.findByRole("button", { name: "未完成 3" });
  assert.match(view.container.textContent || "", /正在逐份处理/);
  for (const row of [...section.querySelectorAll("tbody tr")]) {
    assert.equal(within(await openRecord(row)).queryAllByRole("link", { name: "查看子报告" }).length, 0);
    await closeRecord();
  }
  assert.deepEqual(reads, [{ kind: "batch", runId: detail.run_id }]);
  cleanup();
  console.log("PASS queued batch: summary visible before child reports/output exist");
}
async function terminalBatchTimingCase() {
  for (const status of ['failed', 'cancelled', 'success'] as const) {
    detail = { ...batchDetail, status, started_at: '2026-11-16T00:00:00Z',
      ended_at: '2026-11-16T00:01:05Z', duration_ms: null,
      analysis_result: { batch_check_summary: { ...batchSummary, status } } };
    const view = render(<SkillRunDetailPage runId={detail.run_id} />);
    await waitFor(() => assert.ok(view.queryByTestId('run-result-header')));
    const header = within(view.getByTestId('run-result-header'));
    assert.equal(header.getByText('用时').nextElementSibling?.textContent, '1 分 5 秒');
    cleanup();
  }
  detail = { ...batchDetail, status: 'cancelled', started_at: null, duration_ms: null,
    ended_at: '2026-11-16T00:01:05Z', analysis_result: null };
  const unstarted = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(unstarted.queryByTestId('run-result-header')));
  assert.equal(within(unstarted.getByTestId('run-result-header')).getByText('用时').nextElementSibling?.textContent, '—');
  cleanup();
  console.log('PASS terminal batch timing: elapsed timestamps for ended runs, unknown before start');
}
async function batchProgressCase() {
  const summary: BatchSummary = { ...batchSummary, status: "success", completion_counts: {
    total: 3, completed: 2, manual: 0, incomplete: 1, processing: 0, coverage_unknown: 0, label: "",
  }, items: batchSummary.items.map(item => ({ ...item, execution_status: "success" })) };
  detail = { ...batchDetail, status: "success", duration_ms: 50000,
    result_status_facts: {kind:"check", state:"incomplete", has_issues:true, needs_manual:true},
    analysis_result: { batch_check_summary: summary } };
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  const resultTab = await view.findByRole("tab", { name: "结果" });
  const processTab = view.getByRole("tab", { name: "执行过程" });
  fireEvent.click(processTab);
  const process = within(view.getByTestId("run-workbench-records"));
  await waitFor(() => assert.ok(process.getByText("共用时 50 秒，2 份完成，1 份没跑完。")));
  assert.equal(view.getByTestId("run-workbench-workspace").hidden, true);
  assert.ok(within(view.getByTestId("run-result-header")).getByText("有问题"));
  assert.ok(view.getByText("部分未完成、部分需人工核对。"));
  fireEvent.click(resultTab);
  fireEvent.click(processTab);
  assert.ok(within(view.getByTestId("run-workbench-records")).getByText("共用时 50 秒，2 份完成，1 份没跑完。"));
  cleanup();
}
void (async () => {
  detail = { ...batchDetail, analysis_result: {
    output: "病历分析报告\n病历引用状态：not_found",
    warnings: ["tool_runtime_file_operations_unavailable", "patient_record_items_repaired_or_omitted"],
  } };
  const warningsView = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(warningsView.getByText("本次运行无法使用文件操作工具。")));
  assert.ok(warningsView.getByText("部分病历报告条目已修正或省略，请结合原文核对。"));
  assert.match(warningsView.container.textContent || "", /病历引用状态：未找到/);
  assert.equal(warningsView.queryByText(/技术详情/), null);
  cleanup();
  console.log("PASS result-page Chinese warnings and historical report status without member technical details");
  artifactDownloads.length = 0;
  detail = { ...batchDetail, capability_name: '科室/核对\\用药:*?"<>|\u0000',
    started_at:"2026-11-19T16:30:00Z", analysis_result: { output: { rows: [{ status: "已核对依据" }],
    completion: { status: "partial", reason: "output_truncated" } },
    artifacts: [{ name: "整理结果.xlsx", path: "整理结果.xlsx", size_bytes: 1234 }] } };
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.getByRole("button", { name: "下载文件" })));
  fireEvent.click(view.getByRole("button", { name: "下载文件" }));
  await waitFor(() => assert.equal(artifactDownloads.length, 1));
  const expectedFilename = "科室 核对 用药结果 · 2026-11-20.xlsx";
  assert.ok(view.getByText(expectedFilename));
  assert.deepEqual(artifactDownloads[0], { runId: detail.run_id, path: "整理结果.xlsx", name: expectedFilename });
  artifactDownloadError = true;
  await waitFor(() => assert.equal(view.getByRole("button", { name: "下载文件" }).hasAttribute("disabled"), false));
  fireEvent.click(view.getByRole("button", { name: "下载文件" }));
  await waitFor(() => assert.equal(view.getByRole("alert").textContent, "文件下载失败"));
  artifactDownloadError = false;
  cleanup();
  console.log("PASS partial Excel download and retry error");
  detail={...batchDetail,status:'failed',error:'服务重启或进程中断，运行已终止，可重新运行',analysis_result:null};
  const interruptedView=render(<SkillRunDetailPage runId={detail.run_id}/>);
  await waitFor(()=>assert.ok(interruptedView.getByText('服务中断，已结束，可重新运行')));
  assert.ok(interruptedView.getByRole('button',{name:'重跑'}));
  assert.equal(interruptedView.queryByRole('link',{name:'用这份材料再跑一次'}),null);
  assert.equal(interruptedView.queryByText('正在准备材料'),null);
  cleanup();
  console.log('PASS interrupted terminal page exposes original-input rerun and no active spinner');
  detail={...batchDetail,status:'success',analysis_result:{output:'合成未完报告'},
    result_status_facts:{kind:'check',state:'incomplete'},
    result_completion:{state:'incomplete',label:'未完成',can_claim_clear:false,coverage_known:true,expected:2,checked:0,manual_count:0,issue_count:0,pending:[],manual:[],stop_reasons:[]}};
  const unfinishedView=render(<SkillRunDetailPage runId={detail.run_id}/>);
  const unfinishedHeader=within(await unfinishedView.findByTestId('run-result-header'));
  assert.match(unfinishedHeader.getByText('未完成').className,/bg-warning-bg/);
  assert.equal(unfinishedHeader.queryByText('已完成'),null);
  cleanup();
  console.log('PASS successful execution with unfinished check never has a completed page header');
  detail = { ...detail, result_status_facts: undefined };
  const recordedExecution = render(<SkillRunDetailPage runId={detail.run_id} />);
  const neutralHeader = within(await recordedExecution.findByTestId('run-result-header'));
  assert.match(neutralHeader.getByText('已完成').className, /bg-surface-subtle/);
  assert.equal(neutralHeader.queryByText('这次没有记录检查结论'), null);
  cleanup();
  detail = { ...detail, status: 'not_a_known_state' as SkillRunDetail['status'],
    result_status_facts: { kind: 'check', state: 'complete', has_issues: true } };
  const unknownExecution = render(<SkillRunDetailPage runId={detail.run_id} />);
  const unknownHeader = await unknownExecution.findByTestId('run-result-header');
  assert.doesNotMatch(unknownHeader.textContent || '', /not_a_known_state|有问题|进行中|未完成|已完成|这次没有记录检查结论|正在准备材料/);
  cleanup();
  detail = { ...detail, status: 'cancelled', result_status_facts: undefined };
  const cancelledExecution = render(<SkillRunDetailPage runId={detail.run_id} />);
  const cancelledHeader = within(await cancelledExecution.findByTestId('run-result-header'));
  assert.match(cancelledHeader.getByText('未完成').className, /bg-warning-bg/);
  assert.equal(cancelledHeader.getByText('已取消').tagName, 'P');
  cleanup();
  console.log('PASS neutral success without result facts, unknown execution without a conclusion, and cancellation reason');
  await batchCase();
  await terminalBatchTimingCase();
  await queuedBatchCase();
  await ordinaryCase();
  await wordExportCase();
  await batchProgressCase();
  await unarrangedCase();
  console.log("SkillRunDetailPage summary DOM: current general and batch scenarios passed");
})().catch((error) => { cleanup(); console.error(error); process.exitCode = 1; });
