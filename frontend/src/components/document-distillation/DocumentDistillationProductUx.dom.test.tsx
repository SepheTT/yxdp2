/**
 * Product wording, upload defaults, grouped review, safe bulk decisions, and undo.
 * Run with: npx tsx src/components/document-distillation/DocumentDistillationProductUx.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLInputElement", { value: dom.window.HTMLInputElement, configurable: true });
Object.defineProperty(globalThis, "HTMLTextAreaElement", { value: dom.window.HTMLTextAreaElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "NodeFilter", { value: dom.window.NodeFilter, configurable: true });
Object.defineProperty(globalThis, "DocumentFragment", { value: dom.window.DocumentFragment, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", { value: dom.window.getComputedStyle.bind(dom.window), configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "CustomEvent", { value: dom.window.CustomEvent, configurable: true });
Object.defineProperty(globalThis, "FocusEvent", { value: dom.window.FocusEvent, configurable: true });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(globalThis, "File", { value: dom.window.File, configurable: true });
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem() { return null; }, setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
// Next compiles JSX with the automatic runtime; this harness uses the classic
// one, so shared components that do not import React need it in scope here.
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

// Intervals the list page registers, plus their handlers, so background polling
// is observable instead of timing-dependent.
const pollHandlers: Array<{ delay: number; handler: () => void }> = [];
const realSetInterval = dom.window.setInterval.bind(dom.window);
Object.defineProperty(dom.window, "setInterval", {
  value: (handler: TimerHandler, delay?: number, ...rest: unknown[]) => {
    if (typeof handler === "function") pollHandlers.push({ delay: Number(delay || 0), handler: handler as () => void });
    return realSetInterval(handler as never, delay as never, ...(rest as never[]));
  },
  configurable: true,
});

Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "focus", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", { value() { return false; }, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});

const runId = "product-ux-run";
const decisionRequests: Array<Array<Record<string, unknown>>> = [];
const decisionRequestSnapshots: string[] = [];
let decisions = new Map<string, Record<string, unknown>>();
let decisionsHash = "sha256:review-snapshot";
let tableConfirmed = true;
let confirmCalls = 0;
Object.defineProperty(dom.window, "confirm", {
  value: () => { confirmCalls += 1; return true; },
  configurable: true,
});

const reviewItems = [
  {
    item_id: "item-table-1",
    item_type: "recommendation",
    statement_text: "妊娠期应优先采用单药治疗",
    subject: { population: "妊娠期患者" },
    page_numbers: [3],
    evidence_count: 1,
    has_table_source: true,
    source_table_ids: ["table-1"],
    group_label: "治疗建议",
    max_execution_class: "support_only",
    candidate_hash: "sha256:item-1",
  },
  {
    item_id: "item-table-2",
    item_type: "monitoring",
    statement_text: "妊娠期应优先采用单药治疗",
    subject: { population: "计划妊娠患者" },
    page_numbers: [3, 4],
    evidence_count: 2,
    has_table_source: true,
    source_table_ids: ["table-1"],
    group_label: "监测建议",
    max_execution_class: "support_only",
    candidate_hash: "sha256:item-2",
  },
  {
    item_id: "item-page-5",
    item_type: "contraindication",
    statement_text: "避免突然停用抗癫痫药",
    subject: {},
    page_numbers: [5],
    evidence_count: 0,
    has_table_source: false,
    source_table_ids: [],
    group_label: "用药禁忌",
    max_execution_class: "support_only",
    candidate_hash: "sha256:item-3",
  },
];

// A second run, wide enough to exercise the 10-per-page candidate table: pages
// 1..12 give a deterministic order under "smallest page, then item_id".
const pagingRunId = "product-ux-paging-run";
const pagingItems = Array.from({ length: 12 }, (_, index) => {
  const label = String(index + 1).padStart(2, "0");
  return {
    item_id: `paging-item-${label}`,
    item_type: "recommendation",
    statement_text: `分页候选 ${label}`,
    subject: {},
    page_numbers: [index + 1],
    evidence_count: 1,
    has_table_source: false,
    source_table_ids: [] as string[],
    group_label: "分页",
    max_execution_class: "support_only",
    candidate_hash: `sha256:paging-${label}`,
  };
});

function envelope(data: unknown): Response {
  return new Response(JSON.stringify({ success: true, data }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function coverage() {
  return {
    schema_version: "document_source_coverage/v1",
    parse_run_id: "parse-product-ux",
    coverage_state_hash: "sha256:coverage",
    coverage_complete: true,
    blocking_unit_count: 0,
    table_asset_hash: "sha256:tables",
    parse_status: "success",
    metrics: { blocking_unit_count: 0 },
    table_summaries: [{
      table_id: "table-1",
      page_no: 3,
      page_numbers: [3, 4],
      caption: ["妊娠期用药建议"],
      headers: [["人群", "建议"]],
      structure_status: "structured",
    }],
    units: [
      {
        coverage_unit_id: "table-parent",
        unit_type: "table",
        source_ref: { source_type: "document_table", table_id: "table-1", page_no: 3 },
        coverage_status: "extracted",
        reason: "",
        reviewed_by: tableConfirmed ? "reviewer-1" : null,
        reviewed_at: tableConfirmed ? "2026-07-17T00:00:00Z" : null,
        candidate_item_ids_json: ["item-table-1", "item-table-2"],
        spot_check_decision: tableConfirmed ? "confirmed" : null,
        value_tier_override: "high",
      },
    ],
  };
}

function workspaceRun(overrides: Record<string, unknown> = {}) {
  return {
    run_id: "run-1",
    parse_strategy: "mineru_table_first",
    source_title: "文档",
    source_authority: "专业学会",
    source_doc_type: "review_consensus",
    artifact_mode: "targeted_derivation_v1",
    run_kind: "targeted_derivation",
    stage: "distilling",
    status: "running",
    next_action: "refresh",
    blocking_reasons: [],
    progress_percent: 40,
    completed_units: 4,
    total_units: 10,
    candidate_count: 0,
    decided_count: 0,
    accepted_count: 0,
    updated_at: "2026-07-26T00:00:00Z",
    needs_attention: false,
    ...overrides,
  };
}

/**
 * The required per-document target counts.
 *
 * Required, never optional: an optional shape reads as zero the moment a caller
 * forgets it, which is how a document with three running targets reported 未创建.
 */
function targetSummary(overrides: Record<string, unknown> = {}) {
  return {
    running_count: 0,
    prepared_count: 0,
    review_pending_count: 0,
    saved_count: 0,
    stale_count: 0,
    failed_count: 0,
    target_count: 0,
    updated_since_current_count: 0,
    latest_updated_at: null,
    ...overrides,
  };
}

let listSearch = "";
const routerReplaces: string[] = [];
const routerPushes: string[] = [];

let workspaceListPayload: Record<string, unknown> = { documents: [], unregistered_runs: [] };
let workspaceListRequests = 0;

Object.defineProperty(globalThis, "fetch", {
  configurable: true,
  value: async (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url);
    if (url.pathname.endsWith("/document-distillation/workspace")) {
      workspaceListRequests += 1;
      return envelope(workspaceListPayload);
    }
    if (url.pathname.endsWith("/document-distillation/models")) {
      return envelope({ models: [{ model_id: "model-1", model_alias: "strong-model", display_name: "高质量模型" }] });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${pagingRunId}/review-items`)) {
      return envelope({ run_id: pagingRunId, items: pagingItems, decisions_hash: "sha256:paging-snapshot" });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${pagingRunId}/review-progress`)) {
      return envelope({
        candidate_count: pagingItems.length,
        decided_count: 0,
        accepted_count: 0,
        revise_count: 0,
        rejected_count: 0,
        merge_count: 0,
        pending_count: pagingItems.length,
        complete: false,
        decisions: [],
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${pagingRunId}/status`)) {
      return envelope({
        run_id: pagingRunId,
        stage: "completed",
        status: "completed",
        run_kind: "targeted_derivation",
        progress_percent: 100,
        next_action: "review_content",
        blocking_reasons: [],
        coverage: { review_ready: true },
        go_qualified: false,
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${pagingRunId}/coverage`)) {
      return envelope({ run_id: pagingRunId, coverage: null, source_coverage: { ...coverage(), table_summaries: [], units: [] } });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/review-items`)) {
      return envelope({ run_id: runId, items: reviewItems, decisions_hash: decisionsHash });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/review-progress`)) {
      const values = [...decisions.values()];
      const accepted = values.filter((value) => value.action === "accept").length;
      const revise = values.filter((value) => value.action === "revise").length;
      const rejected = values.filter((value) => value.action === "reject").length;
      return envelope({
        candidate_count: reviewItems.length,
        decided_count: values.length,
        accepted_count: accepted,
        revise_count: revise,
        rejected_count: rejected,
        merge_count: 0,
        pending_count: reviewItems.length - values.length,
        complete: values.length === reviewItems.length,
        decisions: values,
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/status`)) {
      return envelope({
        run_id: runId,
        stage: "completed",
        status: "completed",
        progress_percent: 100,
        next_action: "review_content",
        blocking_reasons: [],
        coverage: { review_ready: true },
        go_qualified: decisions.size === reviewItems.length && ![...decisions.values()].some((value) => value.action === "revise"),
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/coverage`)) {
      return envelope({
        run_id: runId,
        coverage: {
          grounded_extraction: {
            coverage: { eligible_units: 6, processed_units: 6, failed_units: 0, complete: true },
            fact_count: 4,
            verified_fact_count: 3,
            review_required_fact_count: 1,
            extractor: "internal-candidate",
          },
        },
        source_coverage: coverage(),
      });
    }
    if (url.pathname.endsWith("/document-distillation/documents/doc-1/current-derived")) {
      return envelope({
        document_id: "doc-1",
        document_title: "妊娠期用药共识",
        current_version: {
          version_id: "version-1",
          version_number: 1,
          collection_id: "collection-1",
          published_at: "2026-07-17T00:00:00Z",
        },
        objective: {
          text: "整理妊娠期用药建议",
          hash: "sha256:objective",
        },
        source: {
          source_run_id: "source-1",
          parse_run_id: "parse-1",
          document_ir_hash: "sha256:ir",
          source_file_id: "file-1",
          source_file_sha256: "sha256:file",
        },
        item_count: 1,
        sections: [{
          section: "治疗建议",
          page_numbers: [3],
          items: [{
            item_id: "published-item-1",
            item_type: "recommendation",
            original_statement_text: "妊娠期应优先采用单药治疗",
            statement_text: "妊娠期应优先采用单药治疗",
            review_action: "accept",
            was_edited: false,
            page_numbers: [3],
            evidence: [{
              page_no: 3,
              quote_text: "原文：妊娠期应优先采用单药治疗",
              quote_hash: "sha256:quote",
              paragraph_id: "paragraph-1",
              source_chunk_id: "chunk-1",
              document_block_id: "block-1",
              table_id: "table-1",
              row_id: "row-1",
              cell_ids: ["cell-1", "cell-2"],
              // Published payloads carry object path nodes; nodes without
              // readable text must be dropped, never stringified.
              cell_header_paths: {
                "cell-1": [
                  "分层诊断",
                  { axis: "row", cell_id: "c-2", text: "诊断标准" },
                  { axis: "row", cell_id: "c-3" },
                ],
              },
            }],
          }],
        }],
      });
    }
    const evidenceMatch = url.pathname.match(/\/review-items\/([^/]+)\/evidence$/);
    if (evidenceMatch) {
      const itemId = decodeURIComponent(evidenceMatch[1]);
      const item = reviewItems.find((value) => value.item_id === itemId)!;
      return envelope({
        item_id: itemId,
        item_type: item.item_type,
        subject: item.subject,
        claim_text: item.statement_text,
        condition_expression: {},
        required_facts: [],
        source_refs: [{
          table_id: item.source_table_ids[0],
          page_no: item.page_numbers[0],
          quote_text: `原文：${item.statement_text}`,
          // The API sends header path nodes as objects, with a legacy
          // string form still in older payloads.
          cell_header_paths: {
            "cell-1": [
              { axis: "column", cell_id: "c-1", column_index: 1, row_index: 0, text: "分层诊断" },
              { axis: "row", cell_id: "c-2", column_index: 0, row_index: 1, text: "诊断标准" },
            ],
            "cell-2": ["用药建议", { axis: "row", cell_id: "c-3" }],
          },
        }],
      });
    }
    if (url.pathname.endsWith(`/document-distillation/runs/${runId}/content-decisions`) && init?.method === "PATCH") {
      const body = JSON.parse(String(init.body || "{}"));
      // The server refuses a batch decided against an older snapshot.
      if (String(body.expected_decisions_hash) !== decisionsHash) {
        return new Response(
          JSON.stringify({ detail: { code: "human_decisions_snapshot_stale", message: "stale" } }),
          { status: 409, headers: { "Content-Type": "application/json" } },
        );
      }
      decisionRequests.push(body.decisions);
      decisionRequestSnapshots.push(body.expected_decisions_hash);
      for (const decision of body.decisions as Array<Record<string, unknown>>) {
        const itemId = String(decision.item_id);
        if (decision.action === "clear") decisions.delete(itemId);
        else decisions.set(itemId, decision);
      }
      decisionsHash = `sha256:decisions-${decisionRequests.length}`;
      return envelope({ run_id: runId, decisions_hash: decisionsHash });
    }
    throw new Error(`unexpected fetch: ${init?.method || "GET"} ${url.pathname}`);
  },
});

// The list page only needs the admin role and a router; the real providers drag
// in the app router and a SidebarProvider this page never renders.
const authPath = require.resolve("../../lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: "admin", user_id: "admin-1" } }) },
} as never;

const headerPath = require.resolve("../layout/header");
require.cache[headerPath] = {
  id: headerPath,
  filename: headerPath,
  loaded: true,
  exports: { Header: ({ children }: { children?: React.ReactNode }) => <div>{children}</div> },
} as never;

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    default: ({ href, children, ...rest }: { href: string; children?: React.ReactNode }) =>
      <a href={href} {...rest}>{children}</a>,
  },
} as never;

const navigationPath = require.resolve("next/navigation");
require.cache[navigationPath] = {
  id: navigationPath,
  filename: navigationPath,
  loaded: true,
  exports: {
    useParams: () => ({}),
    useSearchParams: () => new URLSearchParams(listSearch),
    useRouter: () => ({
      replace: (href: string) => { routerReplaces.push(href); listSearch = href.includes("?") ? href.split("?")[1] : ""; },
      push: (href: string) => { routerPushes.push(href); },
      refresh: () => {}, back: () => {}, forward: () => {}, prefetch: () => {},
    }),
    usePathname: () => "/document-distillation",
  },
} as never;

// Next handles CSS imports; the plain tsx runner must not try to parse one.
for (const cssPath of ["../../app/(admin)/document-distillation/tasks.css"]) {
  const resolved = require.resolve(cssPath);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports: {} } as never;
}

async function chooseSelectOption(trigger: HTMLElement, label: string) {
  const { fireEvent, waitFor, within } = await import("@testing-library/react");
  fireEvent.pointerDown(trigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
  fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
  fireEvent.click(await waitFor(() => within(document.body).getByText(label)));
}

async function run() {
  const { act, cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { DocumentDistillationIntakeDialog } = await import("./DocumentDistillationIntakeDialog");
  const { DocumentContentReview } = await import("./DocumentContentReview");
  const { CurrentDerivedDocumentView } = await import("./CurrentDerivedDocumentView");
  const { DocumentDistillationOverview } = await import("./DocumentDistillationOverview");
  const { caseStatusLabel } = await import("./DocumentRepairWorkspace");

  assert.equal(caseStatusLabel({ status: "open", triage_action: null } as Parameters<typeof caseStatusLabel>[0]), "待处理");
  assert.equal(caseStatusLabel({ status: "triaged", triage_action: null } as Parameters<typeof caseStatusLabel>[0]), "已分诊");
  assert.equal(caseStatusLabel({ status: "deferred_for_repair", triage_action: "knowledge_repair" } as Parameters<typeof caseStatusLabel>[0]), "修复处理中");
  assert.equal(caseStatusLabel({ status: "resolved", triage_action: null } as Parameters<typeof caseStatusLabel>[0]), "已关闭");

  const intake = render(<DocumentDistillationIntakeDialog documents={[]} onCreated={() => {}} />);
  // Uploading here establishes 文档知识, not merely a file — the label says so.
  fireEvent.click(intake.getByText("上传并建立文档知识"));
  const fileInput = await waitFor(() => {
    const input = document.querySelector('input[type="file"]');
    assert.ok(input);
    return input as HTMLInputElement;
  });
  fireEvent.change(fileInput, { target: { files: [new File(["pdf"], "consensus.pdf", { type: "application/pdf" })] } });
  fireEvent.click(intake.getByText("高级设置"));
  const recommendedText = await waitFor(() => intake.getByText("完整识别（推荐）"));
  assert.equal(intake.container.textContent?.includes("mineru_table_first"), false);
  await chooseSelectOption(recommendedText.closest("button")!, "快速提取文字");
  assert.ok(intake.getByText("快速提取文字"));
  intake.rerender(<DocumentDistillationIntakeDialog documents={[]} onCreated={() => {}} />);
  assert.ok(intake.getByText("快速提取文字"), "ordinary rerender must preserve a manual choice");
  fireEvent.change(fileInput, { target: { files: [new File(["text"], "notes.txt", { type: "text/plain" })] } });
  assert.ok(intake.getByText("快速提取文字"));
  fireEvent.change(fileInput, { target: { files: [new File(["pdf2"], "second.pdf", { type: "application/pdf" })] } });
  await waitFor(() => assert.ok(intake.getByText("完整识别（推荐）")));
  cleanup();

  const publishedOverview = render(
    <DocumentDistillationOverview
      run={{
        run_id: runId,
        document_id: "doc-1",
        source_file_id: "file-1",
        parse_strategy: "mineru_table_first",
        source_title: "妊娠期用药共识",
        source_authority: "专业学会",
        source_doc_type: "review_consensus",
        artifact_mode: "scope_driven_v1",
        run_kind: "legacy_full",
        stage: "staging_ready",
        status: "completed",
        next_action: "review_content",
        blocking_reasons: [],
        progress_percent: 100,
        candidate_count: 3,
        decided_count: 3,
        accepted_count: 2,
        updated_at: "2026-07-17T00:00:00Z",
        needs_attention: false,
      }}
      currentVersionRunId={runId}
      onChanged={async () => {}}
      onOpenReview={() => {}}
      onOpenCoverage={() => {}}
    />,
  );
  await waitFor(() => assert.ok(publishedOverview.getByText("已发布")));
  assert.equal(publishedOverview.queryByTestId("primary-action"), null);
  assert.equal(publishedOverview.container.textContent?.includes("staging_ready"), false);
  cleanup();

  // ── 审核工作台：扁平候选表 + 唯一证据检查器 ──
  decisions = new Map();
  decisionRequests.length = 0;
  decisionRequestSnapshots.length = 0;
  decisionsHash = "sha256:review-snapshot";
  tableConfirmed = true;
  confirmCalls = 0;
  const review = render(
    <DocumentContentReview
      runId={runId}
      submit={{ kind: "save-target", expectedResultRevision: null, onSaveResult: async () => "" }}
      onOpenTable={() => {}}
    />,
  );
  await waitFor(() => assert.ok(review.getByTestId("review-row-item-page-5")));

  // A flat, semantic table replaced the per-page collapsible cards.
  assert.equal(review.container.querySelector('[data-testid^="review-group-"]'), null, "grouped cards must be gone from the review view");
  const candidateTable = review.getByTestId("review-candidate-table");
  assert.equal(candidateTable.tagName, "TABLE");
  assert.deepEqual(
    [...candidateTable.querySelectorAll("thead th")].map((cell) => (cell.textContent || "").trim()).filter(Boolean),
    ["状态", "类型", "候选内容", "依据", "原文位置"],
  );
  // Sorted by smallest usable page, then item_id — not by statement text.
  assert.deepEqual(
    [...candidateTable.querySelectorAll("tbody tr")].map((row) => row.getAttribute("data-testid")),
    ["review-row-item-table-1", "review-row-item-table-2", "review-row-item-page-5"],
  );
  assert.ok(review.getAllByText("待决定").length >= 1, "待决定 is the default review filter");
  assert.ok(review.getByText("第 5 页"));
  const groundedSummary = review.getByTestId("grounded-coverage-summary");
  assert.match(groundedSummary.textContent || "", /原文覆盖完整/);
  assert.match(groundedSummary.textContent || "", /已处理 6\/6 个来源单元/);
  assert.match(groundedSummary.textContent || "", /精确候选 3 条 · 待复核 1 条/);
  assert.doesNotMatch(groundedSummary.textContent || "", /internal-candidate|LangExtract|AnyDoc|\bLEX\b|\bADX\b/i);

  // Only fields the API really has; no fabricated evidence tiers.
  const evidencelessRow = review.getByTestId("review-row-item-page-5");
  assert.ok(within(evidencelessRow).getByText("原文依据 0 条"));
  assert.equal(within(evidencelessRow).queryByText("表格依据"), null);
  assert.ok(within(review.getByTestId("review-row-item-table-1")).getByText("表格依据"));
  for (const forbidden of ["强依据", "中等依据", "弱依据"]) {
    assert.equal((review.container.textContent || "").includes(forbidden), false, `${forbidden} is not a real backend field`);
  }

  // One inspector, and its position is not the selection count.
  const inspector = review.getByTestId("review-evidence-inspector");
  await waitFor(() => assert.ok(within(inspector).getByText("当前查看 1/3（筛选结果）")));
  assert.equal(within(inspector).queryByText("撤销最近操作"), null, "undo belongs to the table toolbar only");

  // Header paths read out the node text, never a stringified object.
  await waitFor(() => assert.ok(within(inspector).getByText("表头路径：分层诊断 › 诊断标准；用药建议")));
  assert.equal((review.container.textContent || "").includes("[object Object]"), false, "header paths must stay readable");
  fireEvent.click(review.getByLabelText("下一条候选"));
  await waitFor(() => assert.ok(within(inspector).getByText("当前查看 2/3（筛选结果）")));
  fireEvent.click(review.getByLabelText("上一条候选"));
  await waitFor(() => assert.ok(within(inspector).getByText("当前查看 1/3（筛选结果）")));

  // Header selection covers this page only, and says so.
  fireEvent.click(review.getByLabelText("选择本页 3 条"));
  assert.ok(review.getByTestId("review-selection-count").textContent?.includes("已选 3 条"));
  await waitFor(() => assert.ok(within(inspector).getByText("当前查看 1/3（已选）")));

  // 批量保留 stays blocked while one candidate has no source; 批量排除 does not
  // borrow that gate, and neither bypasses the decisions snapshot.
  assert.equal((review.getByTestId("batch-accept") as HTMLButtonElement).disabled, true);
  assert.match(review.getByTestId("batch-accept-blocked").textContent || "", /1 条候选缺少原文依据/);
  assert.equal((review.getByTestId("batch-reject") as HTMLButtonElement).disabled, false);
  fireEvent.click(review.getByTestId("batch-reject"));
  await waitFor(() => assert.equal(decisionRequests.length, 1));
  assert.equal(decisionRequests[0].length, 3);
  assert.ok(decisionRequests[0].every((value) => value.action === "reject"));
  assert.equal(decisionRequestSnapshots[0], "sha256:review-snapshot");
  assert.equal(confirmCalls, 0, "批量排除 must not borrow the batch-accept confirmation");

  // Undo lives in the candidate-table toolbar and restores the saved snapshot.
  await waitFor(() => assert.ok(review.getByTestId("review-undo")));
  assert.ok(within(review.getByTestId("review-table-toolbar")).getByTestId("review-undo"));
  fireEvent.click(review.getByTestId("review-undo"));
  await waitFor(() => assert.equal(decisionRequests.length, 2));
  assert.deepEqual(decisionRequests[1].map((value) => value.action), ["clear", "clear", "clear"]);
  assert.equal(decisionRequestSnapshots[1], "sha256:decisions-1");

  // Labels stay unique even when two candidates repeat the same sentence.
  const keepLabels = ["选择候选：第 1 条 妊娠期应优先采用单药治疗", "选择候选：第 2 条 妊娠期应优先采用单药治疗"];
  for (const label of keepLabels) assert.equal(review.getAllByLabelText(label).length, 1);
  await waitFor(() => assert.equal((review.getByLabelText(keepLabels[0]) as HTMLButtonElement).disabled, false));
  for (const label of keepLabels) fireEvent.click(review.getByLabelText(label));
  await waitFor(() => assert.ok(review.getByTestId("review-selection-count").textContent?.includes("已选 2 条")));
  assert.equal((review.getByTestId("batch-accept") as HTMLButtonElement).disabled, false);
  assert.equal(review.queryByTestId("batch-accept-blocked"), null);
  fireEvent.click(review.getByTestId("batch-accept"));
  await waitFor(() => assert.equal(decisionRequests.length, 3));
  assert.equal(confirmCalls, 1, "batch accept requires the existing explicit confirmation");
  assert.equal(decisionRequests[2].length, 2);
  assert.ok(decisionRequests[2].every((value) => value.action === "accept" && value.pdf_spot_check_passed === true));

  // A single decision is taken in the inspector and writes the real action.
  await waitFor(() => assert.ok(within(inspector).getByText("当前查看 3/3（筛选结果）")));
  // The secondary decisions survive this redesign.
  assert.ok(within(inspector).getByLabelText(/^编辑后保留：/));
  assert.ok(within(inspector).getByLabelText(/^稍后处理：/));
  const confirmsBeforeSingle = confirmCalls;
  fireEvent.click(review.getByLabelText("排除：第 3 条 避免突然停用抗癫痫药"));
  await waitFor(() => assert.equal(decisionRequests.length, 4));
  assert.deepEqual(decisionRequests[3].map((value) => value.action), ["reject"]);
  assert.equal(confirmCalls, confirmsBeforeSingle, "a single decision must not open a browser confirmation");



  // N = A + R + S and P = M − N, from the server counters.
  await waitFor(() => assert.match(
    review.getByTestId("review-progress-summary").textContent || "",
    /已审核 3\/3.*待处理 0.*保留 2.*排除 1.*稍后处理 0/,
  ));
  cleanup();

  // ── 分页、跨页选择与检查器跟随翻页 ──
  const paging = render(
    <DocumentContentReview
      runId={pagingRunId}
      submit={{ kind: "save-target", expectedResultRevision: null, onSaveResult: async () => "" }}
    />,
  );
  await waitFor(() => assert.ok(paging.getByTestId("review-row-paging-item-01")));
  const pagingRows = () => [...paging.getByTestId("review-candidate-table").querySelectorAll("tbody tr")]
    .map((row) => row.getAttribute("data-testid"));
  assert.equal(pagingRows().length, 10, "the client pages 10 candidates at a time");
  assert.equal(pagingRows()[0], "review-row-paging-item-01");
  assert.match(paging.getByTestId("review-table-pager").textContent || "", /第 1\/2 页 · 共 12 条/);

  fireEvent.click(paging.getByLabelText("选择本页 10 条"));
  await waitFor(() => assert.ok(paging.getByTestId("review-selection-count").textContent?.includes("已选 10 条")));
  fireEvent.click(paging.getByLabelText("下一页候选"));
  await waitFor(() => assert.equal(pagingRows().length, 2));
  assert.deepEqual(pagingRows(), ["review-row-paging-item-11", "review-row-paging-item-12"]);
  assert.ok(paging.getByTestId("review-selection-count").textContent?.includes("已选 10 条"), "paging must not drop the selection");
  assert.ok(paging.getByLabelText("选择本页 2 条"), "the header checkbox only ever covers this page");
  fireEvent.click(paging.getByLabelText("选择候选：第 11 条 分页候选 11"));
  fireEvent.click(paging.getByLabelText("选择候选：第 12 条 分页候选 12"));
  await waitFor(() => assert.ok(paging.getByTestId("review-selection-count").textContent?.includes("已选 12 条")));
  const pagingInspector = paging.getByTestId("review-evidence-inspector");
  // "已选 12 条" and "当前查看 1/12" are different facts, shown at the same time.
  assert.ok(within(pagingInspector).getByText("当前查看 1/12（已选）"));

  fireEvent.click(paging.getByText("清空选择"));
  await waitFor(() => assert.ok(within(pagingInspector).getByText("当前查看 1/12（筛选结果）")));
  for (let step = 0; step < 10; step += 1) {
    fireEvent.click(paging.getByLabelText("下一条候选"));
    await waitFor(() => assert.ok(within(pagingInspector).getByText(`当前查看 ${step + 2}/12（筛选结果）`)));
  }
  // The inspector reached a candidate on page 2, so the table followed it.
  await waitFor(() => assert.match(paging.getByTestId("review-table-pager").textContent || "", /第 2\/2 页/));
  assert.ok(paging.getByTestId("review-row-paging-item-11").getAttribute("data-inspected"));

  // Filters are the only thing that clears the selection: page 1 again, and the
  // inspector re-points at the first row of the new result.
  fireEvent.click(paging.getByLabelText("选择本页 2 条"));
  await waitFor(() => assert.ok(paging.getByTestId("review-selection-count")));
  fireEvent.change(paging.getByPlaceholderText("搜索知识陈述、适用对象或页码"), { target: { value: "分页候选 1" } });
  await waitFor(() => assert.equal(paging.queryByTestId("review-selection-count"), null));
  assert.match(paging.getByTestId("review-table-pager").textContent || "", /第 1\/1 页 · 共 3 条/);
  assert.deepEqual(pagingRows(), ["review-row-paging-item-10", "review-row-paging-item-11", "review-row-paging-item-12"]);
  await waitFor(() => assert.ok(within(pagingInspector).getByText("当前查看 1/3（筛选结果）")));
  cleanup();

  decisions = new Map([["item-table-1", { item_id: "item-table-1", action: "accept" }]]);
  tableConfirmed = true;
  const undecided = render(
    <DocumentContentReview
      runId={runId}
      submit={{ kind: "save-target", expectedResultRevision: null, onSaveResult: async () => "" }}
    />,
  );
  await waitFor(() => assert.match(
    undecided.getByTestId("review-progress-summary").textContent || "",
    /已审核 1\/3.*待处理 2.*保留 1.*排除 0.*稍后处理 0/,
  ));
  assert.match(undecided.getByTestId("review-publish-hint").textContent || "", /还有 2 条候选未决定/);
  assert.equal((undecided.getByTestId("review-primary-action") as HTMLButtonElement).disabled, true);
  cleanup();

  decisions = new Map([
    ["item-table-1", { item_id: "item-table-1", action: "accept" }],
    ["item-table-2", { item_id: "item-table-2", action: "accept" }],
    ["item-page-5", { item_id: "item-page-5", action: "accept" }],
  ]);
  tableConfirmed = false;
  const blocked = render(
    <DocumentContentReview
      runId={runId}
      submit={{ kind: "direct-publish", onDirectPublish: async () => "" }}
      onOpenTable={() => {}}
    />,
  );
  await waitFor(() => assert.ok(blocked.getByText(/还有 1 张引用表格未确认结构/)));
  assert.equal((blocked.getByTestId("review-primary-action") as HTMLButtonElement).disabled, true);
  assert.ok(within(blocked.getByTestId("review-row-item-table-1")).getByText("表格待核对"));
  cleanup();

  tableConfirmed = true;
  decisions = new Map([
    ["item-table-1", { item_id: "item-table-1", action: "accept" }],
    ["item-table-2", { item_id: "item-table-2", action: "accept" }],
    ["item-page-5", { item_id: "item-page-5", action: "revise" }],
  ]);
  const reviseBlocked = render(
    <DocumentContentReview
      runId={runId}
      submit={{ kind: "direct-publish", onDirectPublish: async () => "" }}
    />,
  );
  await waitFor(() => assert.ok(reviseBlocked.getByText(/还有 1 条稍后处理项/)));
  const reviseAction = reviseBlocked.getByTestId("review-primary-action") as HTMLButtonElement;
  assert.equal(reviseAction.disabled, true);
  assert.match(reviseAction.textContent || "", /发布 2 条保留内容/);
  assert.match(
    reviseBlocked.getByTestId("review-progress-summary").textContent || "",
    /已审核 3\/3.*待处理 0.*保留 2.*排除 0.*稍后处理 1/,
  );
  cleanup();

  const published = render(
    <DocumentContentReview
      runId={runId}
      submit={{ kind: "direct-publish", onDirectPublish: async () => "" }}
      isCurrentVersion
    />,
  );
  await waitFor(() => assert.ok(published.getByLabelText("保留：第 1 条 妊娠期应优先采用单药治疗")));
  assert.ok(published.getByText("当前版本已发布"));
  assert.equal(published.queryByTestId("review-primary-action"), null);
  assert.ok(published.getByText(/当前发布版本仅供查看/));
  assert.equal((published.getByLabelText("选择本页 3 条") as HTMLButtonElement).disabled, true);
  assert.equal((published.getByLabelText("保留：第 1 条 妊娠期应优先采用单药治疗") as HTMLButtonElement).disabled, true);
  assert.equal((published.getByLabelText("排除：第 1 条 妊娠期应优先采用单药治疗") as HTMLButtonElement).disabled, true);
  cleanup();

  const currentDerived = render(
    <CurrentDerivedDocumentView documentId="doc-1" onOpenPdf={() => {}} />,
  );
  await waitFor(() => assert.ok(currentDerived.getByText("妊娠期应优先采用单药治疗")));
  assert.ok(currentDerived.getByText("当前 v1"));
  assert.equal(currentDerived.queryByText("保留"), null);
  assert.equal(currentDerived.queryByText("不采用"), null);
  assert.equal(currentDerived.queryByText("稍后处理"), null);
  assert.equal(currentDerived.queryByText("编辑后保留"), null);
  fireEvent.click(currentDerived.getByText("妊娠期应优先采用单药治疗"));
  await waitFor(() =>
    assert.ok(currentDerived.getByText("表头路径：分层诊断 › 诊断标准")),
  );
  assert.ok(!(currentDerived.container.textContent || "").includes("[object Object]"));
  cleanup();

  // ── 文档知识任务：三栏、真实分页、复合选择键、按任务类型的阶段线 ──
  const { default: DocumentKnowledgeTaskPage } = await import("../../app/(admin)/document-distillation/page");

  const REVIEW_TASK = {
    task_kind: "target",
    document_id: "doc-review",
    document_title: "待审核共识",
    run_id: "run-review",
    queue_tab: "review",
    queue_reason: "review_pending",
    stage: "awaiting_human_review",
    progress_percent: 100,
    objective_text: "目标 A",
    updated_at: "2026-07-20T00:00:00Z",
    created_at: "2026-07-19T02:03:00Z",
    created_at_source: "manifest",
  };
  const SOURCE_TASK = {
    task_kind: "source",
    document_id: "doc-building",
    document_title: "构建中的共识",
    run_id: "run-source",
    queue_tab: "running",
    queue_reason: "source_building",
    stage: "parsing",
    progress_percent: 40,
    objective_text: null,
    updated_at: "2026-07-21T00:00:00Z",
    created_at: "2026-07-21T09:15:00Z",
    created_at_source: "manifest",
  };

  listSearch = "";
  routerReplaces.length = 0;
  routerPushes.length = 0;
  // A saved-and-unchanged target and a fully answerable document produce no
  // rows at all — they belong to 资料库, not to the queue.
  workspaceListPayload = {
    tasks: [REVIEW_TASK, SOURCE_TASK],
    counts: { running: 1, review: 1, attention: 0 },
    total: 2,
  };
  pollHandlers.length = 0;
  const queue = render(<DocumentKnowledgeTaskPage />);
  await waitFor(() => assert.ok(queue.getByTestId("document-task-table")));

  // The top bar owns the status tabs. Active tasks keep a list and a detail pane.
  assert.equal(queue.queryByTestId("document-task-overview"), null);
  assert.ok(queue.getByTestId("document-task-main"));
  // The detail pane renders after the first task is selected; wait instead of racing it under load.
  await waitFor(() => assert.ok(queue.getByTestId("document-task-detail")));
  assert.ok(queue.getByTestId("document-task-back-to-library"));

  // Default tab is 进行中, so only the source task shows.
  assert.ok(queue.queryByTestId("document-task-row-doc-building"), "running tab shows the building source");
  assert.equal(queue.queryByTestId("document-task-row-doc-review"), null, "a review task must not leak into 进行中");
  const taskTabs = within(queue.getByTestId("document-task-topbar"));
  assert.equal(taskTabs.getAllByRole("tab").length, 3);
  assert.ok(taskTabs.getByRole("tab", { name: "等待审核 1" }));
  assert.equal(taskTabs.getByRole("tab", { name: "进行中 1" }).getAttribute("aria-selected"), "true");
  assert.ok(taskTabs.getByRole("tab", { name: "需要处理" }));

  // The queue is not a document index: no search, no source filter, no 问答, and
  // — as of this change — no upload entry either.
  assert.equal(queue.container.querySelector('[data-testid="document-workspace-filter-all"]'), null);
  assert.equal(queue.container.querySelector('[data-testid^="document-objective-"]'), null);
  assert.match(queue.getByTestId("document-task-table").textContent || "", /原文构建中/);
  assert.doesNotMatch(queue.getByTestId("document-task-table").textContent || "", /问这份文档/);
  assert.doesNotMatch(queue.container.textContent || "", /上传并建立文档知识/, "intake belongs to 资料库");
  assert.ok(pollHandlers.some((entry) => entry.delay === 5000), "a running task keeps the queue refreshing");

  // The first row of the tab is selected by default and its detail is real.
  await waitFor(() => assert.ok(queue.getByTestId("document-task-detail-id")));
  {
    const detail = queue.getByTestId("document-task-detail");
    assert.match(within(detail).getByTestId("document-task-detail-kind").textContent || "", /构建文档知识/);
    assert.equal(within(detail).getByTestId("document-task-detail-id").textContent, "run-source");
    // Real creation time, never `updated_at`.
    const createdAt = within(detail).getByTestId("document-task-detail-created-at").textContent || "";
    // Compact `MM/DD HH:mm`, from the manifest's own creation time.
    assert.match(createdAt, /^\d{2}\/\d{2}\s+\d{2}:\d{2}/);
    assert.doesNotMatch(createdAt, /文档创建时间/, "a manifest time must not be labelled a fallback");
    // A 原文 task uses the 原文 stage model — never a spliced pipeline that runs
    // on into 生成候选/等待审核.
    const stages = [...within(detail).getByTestId("document-task-stages").querySelectorAll("li")]
      .map((item) => (item.querySelector(".task-stage-label")?.textContent || "").trim());
    assert.deepEqual(stages, ["已创建", "解析原文", "建立切片索引", "原文可用"]);
    assert.equal(
      within(detail).getByTestId("document-task-stage-created").getAttribute("data-stage-state"),
      "done",
    );
    assert.equal(
      within(detail).getByTestId("document-task-stage-parse").getAttribute("data-stage-state"),
      "current",
    );
    assert.equal(
      within(detail).getByTestId("document-task-stage-ready").getAttribute("data-stage-state"),
      "waiting",
    );
    // 取消任务 has no safe backend contract and must not be rendered.
    assert.doesNotMatch(detail.textContent || "", /取消任务/);
  }
  cleanup();

  // 等待审核 tab shows the review task, its own stage model, and opens the
  // workbench for that run.
  listSearch = "tab=review";
  pollHandlers.length = 0;
  routerPushes.length = 0;
  const reviewQueue = render(<DocumentKnowledgeTaskPage />);
  await waitFor(() => assert.ok(reviewQueue.getByTestId("document-task-row-doc-review")));
  assert.equal(reviewQueue.queryByTestId("document-task-row-doc-building"), null);
  assert.match(reviewQueue.getByTestId("document-task-open-doc-review").textContent || "", /打开审核/);
  {
    const detail = reviewQueue.getByTestId("document-task-detail");
    const stages = [...within(detail).getByTestId("document-task-stages").querySelectorAll("li")]
      .map((item) => (item.querySelector(".task-stage-label")?.textContent || "").trim());
    assert.deepEqual(stages, ["已创建", "定位范围", "生成候选结果", "等待审核", "独立保存"]);
    assert.equal(
      within(detail).getByTestId("document-task-stage-review").getAttribute("data-stage-state"),
      "current",
    );
  }
  fireEvent.click(reviewQueue.getByTestId("document-task-open-doc-review"));
  assert.ok(
    routerPushes.some((url) => url.includes("/document-distillation/documents/doc-review") && url.includes("run=run-review")),
    "opening a review task deep-links to that document and run",
  );
  assert.ok(
    !pollHandlers.some((entry) => entry.delay === 5000),
    "等待审核 waits for a person, so it must not poll",
  );
  cleanup();

  // A source task with no run falls back to its document id rather than
  // inventing an id, and its creation time is labelled as the document's.
  listSearch = "tab=attention";
  workspaceListPayload = {
    tasks: [{
      task_kind: "source",
      document_id: "doc-norun",
      document_title: "没有运行记录的文档",
      run_id: null,
      queue_tab: "attention",
      queue_reason: "source_run_not_ready",
      stage: "prepared",
      progress_percent: 0,
      objective_text: null,
      updated_at: "2026-07-22T00:00:00Z",
      created_at: "2026-07-01T00:00:00Z",
      created_at_source: "document_fallback",
    }],
    counts: { running: 0, review: 0, attention: 1 },
    total: 1,
  };
  const noRunQueue = render(<DocumentKnowledgeTaskPage />);
  await waitFor(() => assert.ok(noRunQueue.getByTestId("document-task-row-doc-norun")));
  assert.equal(noRunQueue.getByTestId("document-task-detail-id").textContent, "doc-norun");
  assert.match(
    noRunQueue.getByTestId("document-task-detail-created-at").textContent || "",
    /文档创建时间/,
    "a fallback creation time must say so",
  );
  assert.match(noRunQueue.getByTestId("document-task-open-doc-norun").textContent || "", /处理/);
  cleanup();

  // ── 真实前端分页：25 条 running 任务 ────────────────────────────────
  const many = Array.from({ length: 25 }, (_unused, index) => ({
    task_kind: "target",
    document_id: `doc-${String(index).padStart(2, "0")}`,
    document_title: `文档 ${index}`,
    run_id: `run-${String(index).padStart(2, "0")}`,
    queue_tab: "running",
    queue_reason: "running",
    stage: "distilling",
    progress_percent: 10 + index,
    objective_text: `目标 ${index}`,
    // Descending time, so index 0 is first and index 24 is last.
    updated_at: `2026-07-${String(25 - index).padStart(2, "0")}T00:00:00Z`,
    created_at: `2026-07-01T00:00:00Z`,
    created_at_source: "manifest",
  }));
  listSearch = "tab=running";
  workspaceListPayload = { tasks: many, counts: { running: 25, review: 0, attention: 0 }, total: 25 };
  pollHandlers.length = 0;
  const paged = render(<DocumentKnowledgeTaskPage />);
  await waitFor(() => assert.ok(paged.getByTestId("document-task-table")));
  const rowIds = () =>
    [...paged.getByTestId("document-task-table").querySelectorAll("tbody tr")].map((row) =>
      row.getAttribute("data-testid"),
    );
  assert.equal(rowIds().length, 20, "default page size is 20");
  assert.match(paged.getByTestId("document-task-pager").textContent || "", /共 25 条/);
  assert.equal(paged.getByTestId("document-task-page-indicator").textContent, "1/2");
  assert.equal((paged.getByTestId("document-task-page-prev") as HTMLButtonElement).disabled, true);
  assert.equal((paged.getByTestId("document-task-page-next") as HTMLButtonElement).disabled, false);

  fireEvent.click(paged.getByTestId("document-task-page-next"));
  await waitFor(() => assert.equal(rowIds().length, 5));
  assert.equal(paged.getByTestId("document-task-page-indicator").textContent, "2/2");
  assert.equal((paged.getByTestId("document-task-page-next") as HTMLButtonElement).disabled, true);

  // Selecting on page 2 and then losing that task must clamp *and* re-select,
  // not strand the user on a page that no longer exists.
  fireEvent.click(paged.getByTestId("document-task-row-doc-22"));
  await waitFor(() =>
    assert.equal(paged.getByTestId("document-task-detail-id").textContent, "run-22"),
  );

  // A silent refresh that removes the last five tasks: the page clamps to 1 and
  // the selection moves to a task that still exists.
  workspaceListPayload = {
    tasks: many.slice(0, 20),
    counts: { running: 20, review: 0, attention: 0 },
    total: 20,
  };
  await act(async () => {
    for (const entry of pollHandlers.filter((item) => item.delay === 5000)) entry.handler();
    await Promise.resolve();
  });
  await waitFor(() => assert.equal(paged.getByTestId("document-task-page-indicator").textContent, "1/1"));
  assert.notEqual(paged.getByTestId("document-task-detail-id").textContent, "run-22");
  assert.equal(rowIds().length, 20);
  cleanup();

  // Empty tabs show one panel and keep both library destinations.
  workspaceListPayload = { tasks: [], counts: { running: 0, review: 0, attention: 0 }, total: 0 };
  listSearch = "";
  routerPushes.length = 0;
  const emptyQueue = render(<DocumentKnowledgeTaskPage />);
  await waitFor(() => assert.ok(emptyQueue.getByTestId("document-task-empty")));
  assert.equal(emptyQueue.getByTestId("document-task-empty").textContent?.trim(), "暂无进行中的任务。");
  assert.equal(emptyQueue.container.querySelector(".task-workspace--single")?.children.length, 1);
  assert.equal(emptyQueue.queryByTestId("document-task-overview"), null);
  assert.equal(emptyQueue.queryByTestId("document-task-detail"), null);
  assert.equal(emptyQueue.queryByTestId("document-task-page-indicator"), null);
  fireEvent.click(emptyQueue.getByRole("button", { name: "返回资料库" }));
  fireEvent.click(emptyQueue.getByRole("button", { name: "查看可用资料" }));
  assert.deepEqual(routerPushes, ["/library", "/library?document_knowledge=available"]);
  cleanup();

  // The retired `?filter=running` URL still resolves to the running tab.
  workspaceListPayload = {
    tasks: [REVIEW_TASK, SOURCE_TASK],
    counts: { running: 1, review: 1, attention: 0 },
    total: 2,
  };
  listSearch = "filter=running";
  const legacyUrlQueue = render(<DocumentKnowledgeTaskPage />);
  await waitFor(() => assert.ok(legacyUrlQueue.getByTestId("document-task-row-doc-building")));
  assert.equal(legacyUrlQueue.getByRole("tab", { name: "进行中 1" }).getAttribute("aria-selected"), "true");
  cleanup();

  console.log("DocumentDistillationProductUx DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
