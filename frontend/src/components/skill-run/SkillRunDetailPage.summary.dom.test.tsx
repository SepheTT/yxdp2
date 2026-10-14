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
import type { TableSummary } from "./table-review-types";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/skill-runs/fixture" });
for (const [key, value] of Object.entries({
  window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element, Node: dom.window.Node,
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
mock("@/components/layout/header", { Header: ({breadcrumbs}: any) => <header aria-label="面包屑">{breadcrumbs.map((b:any,i:number)=><a key={i} href={b.href}>{b.label}</a>)}</header> });
mock("@/components/review-detail/ReviewDetailPageView", { ReviewDetailPageView: ({runControls,breadcrumbs}: any) => <div data-testid="case-detail"><nav aria-label="面包屑">{breadcrumbs.map((b:any,i:number)=><a key={i} href={b.href}>{b.label}</a>)}</nav>{runControls}</div> });
mock("@/components/skill-run/ChartQc0603ResultPanel", { ChartQc0603ResultPanel: () => <div /> });

const batchDetail = batchDetailFixture as SkillRunDetail;
const batchSummary = batchDetail.analysis_result!.batch_check_summary as BatchSummary;
const tableSummary: TableSummary = {
  kind: "ppi_table_review/v1", run_id: "table-fixture", status: "success", unfinished: false,
  completion: {notice: "完成 0/2 项，未完成原因：本次检查时间已用完"},
  counts: { total: 1, ppi_prescriptions: 1, non_ppi_prescriptions: 0, ppi_technical_failures: 0,
    drug_lines: 1, ppi_lines: 1, skipped: 0, 合理: 0, 不合理: 0, 需人工: 1, technical_failures: 0, pending: 0 },
  by_department: [], by_doctor: [], by_issue_type: [],
  items: [{ item_index: 0, fields: { prescription_id: "synthetic-prescription" }, status: "需人工",
    gaps: [], medications: [], attempt: 1, cost: {}, checks: [] }],
};
const tableDetail: SkillRunDetail = { ...batchDetail, run_id: tableSummary.run_id,
  analysis_result: { table_review_summary: tableSummary } };
let detail = batchDetail;
let executionViewEnabled = false;
let flagsAvailable = true;
let denyBatch = false;
const reads: Array<{ kind: string; runId: string }> = [];
const exportsCalled: Array<{ kind: string; runId: string }> = [];
const downloads: Array<{ blob: Blob; filename: string }> = [];
const artifactDownloads: Array<{ runId: string; path: string; name?: string }> = [];
let artifactDownloadError = false;
const blob = new Blob(["offline export fixture"]);
const realApi = require("@/lib/api");
mock("@/lib/api", { ...realApi,
  downloadChatArtifact: async (runId: string, path: string, name?: string) => {
    artifactDownloads.push({ runId, path, name });
    if (artifactDownloadError) throw new Error("文件下载失败");
  },
  getSkillRunControls: async () => ({ status: detail.status, can_stop: false, can_rerun: false, stop_requested: false }),
  getUnifiedSkillRunDetail: async (runId: string) => { assert.equal(runId, detail.run_id); return detail; },
  getUnifiedSkillRunProgress: async () => ({ events: [], event_count: 0, technical_access: false }),
  getFeatureFlagsResult: async () => ({ flags: flagsAvailable ? { execution_view_v1: executionViewEnabled } : {} }),
  getBatchCheckSummary: async (runId: string) => {
    reads.push({ kind: "batch", runId });
    if (denyBatch) throw new Error("access revoked");
    return detail.analysis_result!.batch_check_summary as BatchSummary;
  },
  getTableReviewSummary: async (runId: string) => { reads.push({ kind: "table", runId }); return tableSummary; },
  downloadBatchCheck: async (runId: string) => { exportsCalled.push({ kind: "batch", runId }); return blob; },
  downloadTableReview: async (runId: string) => { exportsCalled.push({ kind: "table", runId }); return blob; },
});
mock("@/lib/artifact-export", { downloadBlob: (blob: Blob, filename: string) => downloads.push({ blob, filename }) });
const { canExecuteOwnedRun } = require('@/lib/auth-context');
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'test-owner', role: 'member' } }), canExecuteOwnedRun });
const { SkillRunDetailPage } = require("./SkillRunDetailPage") as typeof import("./SkillRunDetailPage");
const { render, cleanup, waitFor, fireEvent, within } = require("@testing-library/react") as typeof import("@testing-library/react");

async function batchCase(enabled: boolean, available = true) {
  detail = batchDetail; executionViewEnabled = enabled; flagsAvailable = available;
  reads.length = 0; exportsCalled.length = 0; downloads.length = 0;
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.queryByTestId("batch-check-summary"), "batch summary must mount from the page"));
  const summary = within(view.getByTestId("batch-check-summary"));
  await waitFor(() => assert.equal(summary.getAllByRole("article").length, 3));
  assert.equal(view.getByRole("tab", { name: "工作区" }).getAttribute("aria-selected"), "true");
  assert.ok(summary.getByRole("heading", { name: "逐份检查结果" }));
  assert.match(view.container.textContent || "", /共 3 份/);
  assert.match(view.container.textContent || "", /部分完成 1.*未完成检查 1/);
  assert.match(view.container.textContent || "", /无相关用药\/不适用（检查已完成） 1/);
  assert.match(view.container.textContent || "", /问题提示 5.*已知未检查条目 16/);
  assert.doesNotMatch(view.container.textContent || "", /分析结果包含 1 个字段/);
  const rows = summary.getAllByRole("article");
  for (const [i, item] of batchSummary.items.entries()) {
    assert.equal(within(rows[i]).getByRole("link", { name: "查看子报告" }).getAttribute("href"), item.report_url);
    assert.match(rows[i].textContent || "", new RegExp(`未检查：${item.not_checked_count}`));
  }
  assert.deepEqual(reads, [{ kind: "batch", runId: detail.run_id }]);
  fireEvent.click(summary.getByRole("button", { name: "下载 Excel" }));
  await waitFor(() => assert.equal(downloads.length, 1));
  assert.deepEqual(exportsCalled, [{ kind: "batch", runId: detail.run_id }]);
  assert.deepEqual(downloads, [{ blob, filename: "批量检查.xlsx" }]);
  // The dedicated API's authorization check must still remove old details.
  denyBatch = true;
  fireEvent.click(summary.getByRole("button", { name: "刷新结果" }));
  await waitFor(() => assert.ok(summary.getByRole("alert")));
  assert.equal(summary.queryAllByRole("article").length, 0);
  assert.equal((summary.getByRole("button", { name: "下载 Excel" }) as HTMLButtonElement).disabled, true);
  denyBatch = false;
  cleanup();
  console.log(`PASS batch page: execution_view_v1=${available ? enabled : "missing"}, rows/counts/links/export/revoked access`);
}
async function tableCase(enabled: boolean) {
  detail = tableDetail; executionViewEnabled = enabled; flagsAvailable = true;
  reads.length = 0; exportsCalled.length = 0; downloads.length = 0;
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.queryByTestId("table-review-summary")));
  await waitFor(() => assert.match(view.container.textContent || "", /处方总数 1/));
  assert.match(view.container.textContent || "", /处方 synthetic-prescription · 需人工/);
  assert.match(view.container.textContent || "", /完成 0\/2 项，未完成原因：本次检查时间已用完/);
  assert.ok(view.getByRole("heading", { name: "按科室" }));
  assert.ok(view.getByRole("heading", { name: "按医生工号（原表值）" }));
  assert.equal(view.queryByTestId("batch-check-summary"), null);
  assert.match(view.getByLabelText('面包屑').textContent||'',/运行记录/);
  assert.deepEqual(reads, [{ kind: "table", runId: detail.run_id }]);
  fireEvent.click(view.getByRole("button", { name: "下载 Excel" }));
  await waitFor(() => assert.equal(downloads.length, 1));
  assert.deepEqual(exportsCalled, [{ kind: "table", runId: detail.run_id }]);
  assert.deepEqual(downloads, [{ blob, filename: "PPI处方点评.xlsx" }]);
  cleanup();
  console.log(`PASS PPI page: execution_view_v1=${enabled}, counts/items/groups/export`);
}
async function ordinaryCase(enabled: boolean) {
  executionViewEnabled = enabled; flagsAvailable = true; reads.length = 0;
  detail = { ...batchDetail, analysis_result: { output: "普通工作流结果", batch_check_summary: { kind: "unknown" } } };
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.getByText("普通工作流结果")));
  if (enabled) await waitFor(() => assert.ok(view.queryByTestId("run-workbench-shell")));
  else assert.equal(view.queryByTestId("run-workbench-shell"), null);
  assert.equal(view.queryByTestId("batch-check-summary"), null);
  assert.match(view.getByLabelText('面包屑').textContent||'',/运行记录/);
  assert.equal(view.queryByTestId("table-review-summary"), null);
  assert.deepEqual(reads, []);
  cleanup();
  console.log(`PASS ordinary workflow: execution_view_v1=${enabled}, existing view retained`);
}
async function queuedBatchCase() {
  executionViewEnabled = false; flagsAvailable = true; reads.length = 0;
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
  const section = within(view.getByTestId("batch-check-summary"));
  await waitFor(() => assert.equal(section.getAllByRole("article").length, 3));
  assert.match(view.container.textContent || "", /未运行 3/);
  assert.match(view.container.textContent || "", /批次尚未完成/);
  assert.equal(section.queryAllByRole("link", { name: "查看子报告" }).length, 0);
  assert.deepEqual(reads, [{ kind: "batch", runId: detail.run_id }]);
  cleanup();
  console.log("PASS queued batch: summary visible before child reports/output exist");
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
  assert.equal(warningsView.container.querySelectorAll("details:not([open])").length >= 2, true);
  cleanup();
  console.log("PASS result-page Chinese warnings and historical report status with closed technical details");
  for (const enabled of [false, true]) {
    executionViewEnabled = enabled;
    flagsAvailable = true;
    artifactDownloads.length = 0;
    detail = { ...batchDetail, analysis_result: { output: { rows: [{ status: "已核对依据" }],
      completion: { status: "partial", reason: "output_truncated" } },
      artifacts: [{ name: "整理结果.xlsx", path: "整理结果.xlsx", size_bytes: 1234 }] } };
    const view = render(<SkillRunDetailPage runId={detail.run_id} />);
    await waitFor(() => assert.ok(view.getByRole("button", { name: "下载文件" })));
    fireEvent.click(view.getByRole("button", { name: "下载文件" }));
    await waitFor(() => assert.equal(artifactDownloads.length, 1));
    assert.deepEqual(artifactDownloads[0], { runId: detail.run_id, path: "整理结果.xlsx", name: "整理结果.xlsx" });
    artifactDownloadError = true;
    await waitFor(() => assert.equal(view.getByRole("button", { name: "下载文件" }).hasAttribute("disabled"), false));
    fireEvent.click(view.getByRole("button", { name: "下载文件" }));
    await waitFor(() => assert.equal(view.getByRole("alert").textContent, "文件下载失败"));
    artifactDownloadError = false;
    cleanup();
    console.log(`PASS partial Excel download and retry error: execution_view_v1=${enabled}`);
  }
  await tableCase(false);
  await tableCase(true);
  await batchCase(false);
  await batchCase(true);
  await batchCase(false, false);
  await queuedBatchCase();
  await ordinaryCase(false);
  await ordinaryCase(true);
  detail = { ...batchDetail, runner_scope: "case" };
  const view = render(<SkillRunDetailPage runId={detail.run_id} />);
  await waitFor(() => assert.ok(view.queryByTestId("case-detail")));
  assert.equal(view.queryByTestId("batch-check-summary"), null);
  assert.match(view.getByLabelText('面包屑').textContent||'',/运行记录/);
  assert.ok(view.getByRole("region", {name:"运行操作"}));
  cleanup();
  for(const [returnTo,label] of [['/skill-runs','运行记录'],['/my-skills','我的能力'],['/chat/synthetic','任务'],['/scheduled-tasks','定时任务']]){
    window.history.replaceState(null,'',`/skill-runs/fixture?returnTo=${encodeURIComponent(returnTo)}`);
    const crumbs=render(<SkillRunDetailPage runId={detail.run_id}/>);
    await waitFor(()=>assert.ok(crumbs.queryByTestId('case-detail')));
    assert.match(crumbs.getByLabelText('面包屑').textContent||'',new RegExp(label));cleanup();
  }
  console.log("PASS case run: existing case detail retained");
  console.log("SkillRunDetailPage summary DOM: 12 scenarios passed");
})().catch((error) => { cleanup(); console.error(error); process.exitCode = 1; });
