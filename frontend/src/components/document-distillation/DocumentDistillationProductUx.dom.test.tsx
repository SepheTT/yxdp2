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
      return envelope({ run_id: runId, coverage: null, source_coverage: coverage() });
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
              table_id: null,
              row_id: null,
              cell_ids: [],
              cell_header_paths: {},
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
        source_refs: [{ table_id: item.source_table_ids[0], page_no: item.page_numbers[0], quote_text: `原文：${item.statement_text}` }],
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
    useSearchParams: () => new URLSearchParams(),
    useRouter: () => ({ replace: () => {}, push: () => {}, refresh: () => {}, back: () => {}, forward: () => {}, prefetch: () => {} }),
    usePathname: () => "/document-distillation",
  },
} as never;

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
  const { DocumentDistillationWorkspaceList } = await import("./DocumentDistillationWorkspaceList");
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

  const workspace = render(
    <DocumentDistillationWorkspaceList
      documents={[
        {
          document_id: "doc-published",
          title: "已发布共识",
          source_authority: "专业学会",
          current_version_number: 1,
          current_run_id: "run-current",
          active_run: {
            run_id: "run-current",
            parse_strategy: "mineru_table_first",
            source_title: "已发布共识",
            source_authority: "专业学会",
            source_doc_type: "review_consensus",
            artifact_mode: "scope_driven_v1",
            run_kind: "legacy_full",
            stage: "completed",
            status: "completed",
            next_action: "review_content",
            blocking_reasons: [],
            progress_percent: 100,
            candidate_count: 302,
            decided_count: 0,
            accepted_count: 0,
            updated_at: "2026-07-17T00:00:00Z",
            needs_attention: false,
          },
          current_task: "review_content",
          pending_review_count: 302,
          open_feedback_count: 0,
          chat_status: "ready",
          source_status: "ready",
          derivation_status: "published",
          updated_at: "2026-07-17T00:00:00Z",
        },
        {
          document_id: "doc-new-run",
          title: "待审核新版本",
          source_authority: "专业学会",
          current_version_number: 1,
          current_run_id: "run-published",
          active_run: {
            run_id: "run-new",
            parse_strategy: "mineru_table_first",
            source_title: "待审核新版本",
            source_authority: "专业学会",
            source_doc_type: "review_consensus",
            artifact_mode: "scope_driven_v1",
            run_kind: "legacy_full",
            stage: "completed",
            status: "completed",
            next_action: "review_content",
            blocking_reasons: [],
            progress_percent: 100,
            candidate_count: 7,
            decided_count: 0,
            accepted_count: 0,
            updated_at: "2026-07-17T00:00:00Z",
            needs_attention: false,
          },
          current_task: "review_content",
          pending_review_count: 7,
          open_feedback_count: 0,
          chat_status: "ready",
          source_status: "ready",
          derivation_status: "review_pending",
          updated_at: "2026-07-17T00:00:00Z",
        },
      ]}
      unregisteredRuns={[]}
      onRefresh={() => {}}
      onRegistered={() => {}}
    />,
  );
  const publishedRow = workspace.getByText("已发布共识").closest("tr")!;
  assert.ok(within(publishedRow).getByText("已发布"));
  assert.ok(within(publishedRow).getByText("—"), "published current runs must not advertise historical pending work");
  const newRunRow = workspace.getByText("待审核新版本").closest("tr")!;
  assert.match(newRunRow.textContent || "", /待审核\s*7\s*条/, "a newer run must keep its real pending count");
  cleanup();

  decisions = new Map();
  decisionRequests.length = 0;
  decisionRequestSnapshots.length = 0;
  decisionsHash = "sha256:review-snapshot";
  tableConfirmed = true;
  confirmCalls = 0;
  const review = render(
    <DocumentContentReview documentId="doc-1" runId={runId} currentVersionId={null} onChanged={async () => {}} />,
  );
  await waitFor(() => assert.ok(review.getByText("妊娠期用药建议")));
  assert.ok(review.getAllByText("第 5 页").length >= 1);
  assert.ok(review.getAllByText("同文案，条件可能不同").length >= 2);
  assert.ok(review.getAllByText("未审核").length >= 1, "pending is the default review filter");

  fireEvent.click(review.getAllByLabelText("选择候选：妊娠期应优先采用单药治疗")[0]);
  assert.ok(within(review.getByTestId("batch-review-bar")).getByText("已选 1 条"));
  fireEvent.click(review.getByText("清空选择"));
  fireEvent.click(review.getByLabelText("选择妊娠期用药建议全部候选"));
  assert.ok(within(review.getByTestId("batch-review-bar")).getByText("已选 2 条"));
  fireEvent.click(review.getByText("清空选择"));
  fireEvent.click(review.getByText("选择当前结果"));
  assert.ok(within(review.getByTestId("batch-review-bar")).getByText("已选 3 条"));
  fireEvent.change(review.getByPlaceholderText("搜索知识陈述、适用对象或页码"), { target: { value: "妊娠" } });
  assert.equal(review.queryByTestId("batch-review-bar"), null, "search changes clear hidden selections");
  fireEvent.change(review.getByPlaceholderText("搜索知识陈述、适用对象或页码"), { target: { value: "" } });

  fireEvent.click(review.getByLabelText("选择妊娠期用药建议全部候选"));
  assert.ok(within(review.getByTestId("batch-review-bar")).getByText("批量保留已选 2 条"));
  fireEvent.click(within(review.getByTestId("batch-review-bar")).getByText("批量保留已选 2 条"));
  await waitFor(() => assert.equal(confirmCalls, 1));
  await waitFor(() => assert.equal(decisionRequests.length, 1));
  assert.equal(confirmCalls, 1, "batch accept requires the existing explicit confirmation");
  assert.equal(decisionRequests[0].length, 2);
  assert.ok(decisionRequests[0].every((value) => value.action === "accept" && value.pdf_spot_check_passed === true));
  assert.equal(decisionRequestSnapshots[0], "sha256:review-snapshot");
  await waitFor(() => assert.ok(review.getByText("撤销最近操作")));
  fireEvent.click(review.getByText("撤销最近操作"));
  await waitFor(() => assert.equal(decisionRequests.length, 2));
  assert.deepEqual(decisionRequests[1].map((value) => value.action), ["clear", "clear"]);

  const confirmsBeforeSingle = confirmCalls;
  fireEvent.click(review.getByText("妊娠期用药建议"));
  fireEvent.click(review.getAllByLabelText(/保留：妊娠期应优先采用单药治疗/)[0]);
  await waitFor(() => assert.equal(decisionRequests.length, 3));
  assert.equal(confirmCalls, confirmsBeforeSingle, "single accept must not open a browser confirmation");
  cleanup();

  decisions = new Map([
    ["item-table-1", { item_id: "item-table-1", action: "accept" }],
    ["item-table-2", { item_id: "item-table-2", action: "accept" }],
    ["item-page-5", { item_id: "item-page-5", action: "accept" }],
  ]);
  tableConfirmed = false;
  const blocked = render(
    <DocumentContentReview documentId="doc-1" runId={runId} currentVersionId={null} onOpenTable={() => {}} onChanged={async () => {}} />,
  );
  await waitFor(() => assert.ok(blocked.getByText(/还有 1 张引用表格未确认结构/)));
  assert.equal((blocked.getByTestId("review-primary-action") as HTMLButtonElement).disabled, true);
  cleanup();

  tableConfirmed = true;
  decisions = new Map([
    ["item-table-1", { item_id: "item-table-1", action: "accept" }],
    ["item-table-2", { item_id: "item-table-2", action: "accept" }],
    ["item-page-5", { item_id: "item-page-5", action: "revise" }],
  ]);
  const reviseBlocked = render(
    <DocumentContentReview documentId="doc-1" runId={runId} currentVersionId={null} onChanged={async () => {}} />,
  );
  await waitFor(() => assert.ok(reviseBlocked.getByText(/还有 1 条稍后处理项/)));
  assert.equal((reviseBlocked.getByTestId("review-primary-action") as HTMLButtonElement).disabled, true);
  cleanup();

  const published = render(
    <DocumentContentReview documentId="doc-1" runId={runId} currentVersionId="version-1" isCurrentVersion onChanged={async () => {}} />,
  );
  await waitFor(() => assert.ok(published.getAllByLabelText(/保留：妊娠期应优先采用单药治疗/).length));
  assert.ok(published.getByText("当前版本已发布"));
  assert.equal(published.queryByTestId("review-primary-action"), null);
  assert.ok(published.getByText(/当前发布版本仅供查看/));
  assert.equal((published.getByText("选择当前结果") as HTMLButtonElement).disabled, true);
  assert.equal((published.getAllByLabelText(/保留：妊娠期应优先采用单药治疗/)[0] as HTMLButtonElement).disabled, true);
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
  cleanup();

  // ── 文档知识列表: one table, structured filters, real background progress ──
  const { default: DocumentDistillationListPage } = await import("../../app/(admin)/document-distillation/page");
  workspaceListPayload = {
    documents: [
      {
        document_id: "doc-review",
        title: "待审核共识",
        source_authority: "专业学会",
        current_version_number: null,
        derivation_run: workspaceRun({
          run_id: "run-review",
          stage: "completed",
          status: "completed",
          targeted_status: "review_pending",
          objective_text: "整理不良反应处置",
          completed_units: 10,
          total_units: 10,
        }),
        // Deliberately unrelated display copy: filters must not read it.
        current_task: "查看文档",
        pending_review_count: 5,
        open_feedback_count: 0,
        chat_status: "ready",
        source_status: "ready",
        derivation_status: "review_pending",
        updated_at: "2026-07-20T00:00:00Z",
      },
      {
        document_id: "doc-running",
        title: "整理中的共识",
        source_authority: "专业学会",
        current_version_number: null,
        derivation_run: workspaceRun({
          run_id: "run-running",
          objective_text: "提取诊断标准、评估量表、治疗方案与监测要求",
        }),
        current_task: "查看文档",
        pending_review_count: 0,
        open_feedback_count: 0,
        chat_status: "ready",
        source_status: "ready",
        derivation_status: "running",
        updated_at: "2026-07-26T00:00:00Z",
      },
    ],
    unregistered_runs: [],
  };
  pollHandlers.length = 0;
  const listPage = render(<DocumentDistillationListPage />);
  await waitFor(() => assert.ok(listPage.getByText("整理中的共识")));

  // Counts sit on the filters themselves.
  assert.match(listPage.getByTestId("document-workspace-filter-all").textContent || "", /全部\s*2/);
  assert.match(listPage.getByTestId("document-workspace-filter-running").textContent || "", /整理中\s*1/);
  assert.match(listPage.getByTestId("document-workspace-filter-review").textContent || "", /待审核\s*1/);
  assert.match(listPage.getByTestId("document-workspace-filter-attention").textContent || "", /需处理\s*0/);

  // Objective and progress come from the run itself.
  const runningRow = listPage.getByText("整理中的共识").closest("tr")!;
  assert.match(runningRow.textContent || "", /提取诊断标准、评估量表、治疗方案与监测要求/);
  assert.match(runningRow.textContent || "", /已完成 4\/10 个原文单元/);
  assert.match(runningRow.textContent || "", /可问答/);

  // Newest first, regardless of the order the API returned.
  const titles = [...listPage.container.querySelectorAll("tbody tr")].map((row) => row.querySelector("a")?.textContent || "");
  assert.deepEqual(titles, ["整理中的共识", "待审核共识"]);

  fireEvent.click(listPage.getByTestId("document-workspace-filter-running"));
  await waitFor(() => assert.equal(listPage.queryByText("待审核共识"), null));
  assert.ok(listPage.getByText("整理中的共识"));
  fireEvent.click(listPage.getByTestId("document-workspace-filter-all"));
  await waitFor(() => assert.ok(listPage.getByText("待审核共识")));

  // An active stage polls; the refresh is silent, so the rows already on screen
  // never flash back to a full-table loading placeholder.
  const poll = pollHandlers.find((entry) => entry.delay === 5000);
  assert.ok(poll, "an active derivation stage must keep the list refreshing");
  const requestsBeforePoll = workspaceListRequests;
  await act(async () => { poll!.handler(); });
  assert.ok(listPage.getByText("整理中的共识"), "rows stay in the DOM during a silent refresh");
  assert.equal(listPage.queryByText("正在加载文档…"), null);
  await waitFor(() => assert.equal(workspaceListRequests, requestsBeforePoll + 1));
  assert.ok(listPage.getByText("整理中的共识"));
  cleanup();

  // Nothing active: no polling at all.
  workspaceListPayload = {
    documents: [{
      document_id: "doc-prepared",
      title: "等待开始的共识",
      source_authority: "专业学会",
      current_version_number: null,
      // A scoped draft already knows how many units it will cover, so total_units
      // is set here on purpose: 等待开始 must win over 已完成 0/8.
      derivation_run: workspaceRun({ run_id: "run-prepared", stage: "prepared", status: "prepared", targeted_status: "prepared", completed_units: 0, total_units: 8, progress_percent: 0 }),
      current_task: "查看文档",
      pending_review_count: 0,
      open_feedback_count: 0,
      chat_status: "ready",
      source_status: "ready",
      derivation_status: "prepared",
      updated_at: "2026-07-26T00:00:00Z",
    }],
    unregistered_runs: [],
  };
  pollHandlers.length = 0;
  const preparedList = render(<DocumentDistillationListPage />);
  await waitFor(() => assert.ok(preparedList.getByText("等待开始的共识")));
  const preparedRow = preparedList.getByText("等待开始的共识").closest("tr")!;
  assert.match(preparedRow.textContent || "", /等待开始/);
  assert.equal((preparedRow.textContent || "").includes("已完成 0/8"), false, "a run nothing has started must not read as 0 done");
  assert.match(preparedList.getByTestId("document-workspace-filter-running").textContent || "", /整理中\s*1/);
  assert.equal(pollHandlers.some((entry) => entry.delay === 5000), false, "prepared waits for a person, it must not poll");
  cleanup();

  // The real post-enqueue transition: the summary still reports prepared while a
  // worker is already advancing the run, so the stage decides both the copy and
  // the polling. Same total_units as the row above, opposite reading.
  workspaceListPayload = {
    documents: [{
      document_id: "doc-queued",
      title: "刚入队的共识",
      source_authority: "专业学会",
      current_version_number: null,
      derivation_run: workspaceRun({ run_id: "run-queued", stage: "queued", status: "queued", targeted_status: "prepared", completed_units: 0, total_units: 8, progress_percent: 0 }),
      current_task: "查看文档",
      pending_review_count: 0,
      open_feedback_count: 0,
      chat_status: "ready",
      source_status: "ready",
      derivation_status: "prepared",
      updated_at: "2026-07-26T00:00:00Z",
    }],
    unregistered_runs: [],
  };
  pollHandlers.length = 0;
  const queuedList = render(<DocumentDistillationListPage />);
  await waitFor(() => assert.ok(queuedList.getByText("刚入队的共识")));
  const queuedRow = queuedList.getByText("刚入队的共识").closest("tr")!;
  assert.match(queuedRow.textContent || "", /整理中/, "an enqueued run is being worked on, not waiting for a person");
  assert.equal((queuedRow.textContent || "").includes("等待开始"), false);
  assert.match(queuedRow.textContent || "", /已完成 0\/8 个原文单元/, "a running run shows its real counters, 0/N included");
  assert.match(queuedList.getByTestId("document-workspace-filter-running").textContent || "", /整理中\s*1/);
  assert.ok(pollHandlers.some((entry) => entry.delay === 5000), "an active stage must keep the list refreshing");
  cleanup();

  console.log("DocumentDistillationProductUx DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
