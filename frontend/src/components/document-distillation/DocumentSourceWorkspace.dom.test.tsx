/**
 * 原文优先工作区 and the single-document page it is the default view of.
 * Run with: npx tsx src/components/document-distillation/DocumentSourceWorkspace.dom.test.tsx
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
// Next compiles JSX with the automatic runtime; this harness compiles it with
// the classic one, so components that do not import React themselves (the
// shared PdfPageViewer) need it in scope here.
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", { value() {}, configurable: true });
// jsdom computes no layout, so its own `scrollTop` always reads back 0 and could
// never tell "the list was reset to the top" from "it was never scrolled".
Object.defineProperty(dom.window.HTMLElement.prototype, "scrollTop", {
  configurable: true,
  get(this: HTMLElement & { __scrollTop?: number }) { return this.__scrollTop || 0; },
  set(this: HTMLElement & { __scrollTop?: number }, value: number) { this.__scrollTop = value; },
});
Object.defineProperty(dom.window.HTMLElement.prototype, "focus", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", { value() { return false; }, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(dom.window, "confirm", { value: () => true, configurable: true });
// jsdom has no layout engine, so `LibraryFilePreviewDialog`'s own resize
// tracking (unrelated to this file's slice workspace) needs a stub, not a
// real observer, to mount at all.
class StubResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
Object.defineProperty(globalThis, "ResizeObserver", { value: StubResizeObserver, configurable: true });
Object.defineProperty(dom.window, "ResizeObserver", { value: StubResizeObserver, configurable: true });

let blobUrlSeq = 0;
const revokedUrls: string[] = [];
Object.defineProperty(dom.window.URL, "createObjectURL", { value: () => `blob:mock-${++blobUrlSeq}`, configurable: true });
Object.defineProperty(dom.window.URL, "revokeObjectURL", { value: (url: string) => { revokedUrls.push(url); }, configurable: true });
Object.defineProperty(globalThis, "URL", { value: dom.window.URL, configurable: true });

// Every interval the pages register, so "does this state poll?" is a fact and
// not a guess.
const registeredIntervals: number[] = [];
const realSetInterval = dom.window.setInterval.bind(dom.window);
Object.defineProperty(dom.window, "setInterval", {
  value: (handler: TimerHandler, delay?: number, ...rest: unknown[]) => {
    registeredIntervals.push(Number(delay || 0));
    return realSetInterval(handler as never, delay as never, ...(rest as never[]));
  },
  configurable: true,
});

type Chunk = { chunk_id: string; page_no: number | null; paragraph_id: string; chunk_text: string };

const SOURCE_CHUNKS: Chunk[] = [
  { chunk_id: "c1", page_no: 1, paragraph_id: "block:b1:window:1", chunk_text: "妊娠期癫痫的诊断标准与评估量表。" },
  { chunk_id: "c3", page_no: 3, paragraph_id: "block:b3:window:1", chunk_text: "第三页：治疗方案与剂量调整。" },
  { chunk_id: "c2", page_no: 12, paragraph_id: "block:b2:window:1", chunk_text: "监测要求：每 3 个月复查血药浓度。" },
  { chunk_id: "c9", page_no: null, paragraph_id: "block:b9:window:1", chunk_text: "页码未知的补充说明。" },
];
let sourceChunksOverride: Chunk[] | null = null;

const sourceChunkRequests: string[] = [];
let sourceChunkFailure: "none" | "index_unavailable" = "none";

let workspaceDetail: Record<string, unknown> = {};
let currentDerived: Record<string, unknown> = {};
let createCalls = 0;
let createBodies: Array<Record<string, unknown>> = [];
let scopePreviewSourceRunId: string | null = "source-run-1";
let startCalls: string[] = [];
// `run:start` vs `run:retry`, so "did it retry the same run?" is a fact and not
// an inference from the run id alone.
let startEndpoints: string[] = [];
let startShouldFail = false;
let createdRunIds: string[] = [];
let modelReauthorizationCalls: string[] = [];
let sourceIndexRetryCalls = 0;
let sourceRunRetryCalls = 0;
let sourceRunRetryAlreadyActive = false;
let sourceRunRetryShouldFail = false;

function envelope(data: unknown): Response {
  return new Response(JSON.stringify({ success: true, data }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function errorResponse(status: number, code: string): Response {
  return new Response(JSON.stringify({ detail: { code, message: code } }), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function sourceRun(overrides: Record<string, unknown> = {}) {
  return {
    run_id: "source-run-1",
    document_id: "doc-1",
    source_file_id: "file-1",
    parse_strategy: "mineru_table_first",
    source_title: "妊娠期用药共识",
    source_authority: "专业学会",
    source_doc_type: "review_consensus",
    artifact_mode: "source_first_v1",
    run_kind: "source_ingest",
    stage: "source_ready",
    status: "completed",
    next_action: "source_grounding_ready",
    blocking_reasons: [],
    progress_percent: 100,
    completed_units: 314,
    total_units: 314,
    candidate_count: 0,
    decided_count: 0,
    accepted_count: 0,
    updated_at: "2026-07-26T00:00:00Z",
    needs_attention: false,
    ...overrides,
  };
}

function derivationRun(overrides: Record<string, unknown> = {}) {
  return {
    ...sourceRun(),
    run_id: "targeted-run-1",
    run_kind: "targeted_derivation",
    artifact_mode: "targeted_derivation_v1",
    // The target's own source anchor. Only a mismatch here stales it — never the
    // document's current 整理结果.
    source_run_id: "source-run-1",
    source_parse_run_id: "parse-run-1",
    source_document_ir_hash: "sha256:ir",
    objective_text: "提取诊断标准、评估量表、治疗方案与监测要求",
    stage: "distilling",
    status: "running",
    next_action: "refresh",
    targeted_status: "running",
    completed_units: 4,
    total_units: 10,
    progress_percent: 40,
    review_ready: false,
    ...overrides,
  };
}

/** The per-document target counts the detail response always carries. */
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

function detail(overrides: Record<string, unknown> = {}) {
  const runs = (overrides.runs as Array<Record<string, unknown>> | undefined) || [sourceRun()];
  const derivations = runs.filter((run) => run.run_kind === "targeted_derivation");
  return {
    document: { document_id: "doc-1", title: "妊娠期用药共识", source_authority: "专业学会", status: "active" },
    current_version: null,
    versions: [],
    runs: [sourceRun()],
    active_run: sourceRun(),
    source_run: sourceRun(),
    current_source: {
      document_id: "doc-1",
      source_run_id: "source-run-1",
      parse_run_id: "parse-run-1",
      document_ir_hash: "sha256:ir",
      source_file_id: "file-1",
      source_file_sha256: "sha256:file",
      parse_status: "success",
      source_index_status: "ready",
      source_chunk_count: 314,
    },
    derivation_run: null,
    // `{ run, target_result }` pairs: the run says what the pipeline did, the
    // result says whether a person saved it. Tests that need a saved target
    // override `targets` explicitly.
    targets: derivations.map((run) => ({ run, target_result: null })),
    target_summary: targetSummary({ target_count: derivations.length }),
    updated_since_current_target_result_ids: [],
    current_version_merge: null,
    chat_status: "ready",
    source_status: "ready",
    source_readiness: "ready",
    source_reason: "ready",
    source_run_retryable: false,
    remediation_cases: [],
    current_task: "问这份文档",
    ...overrides,
  };
}

function scopePreview() {
  return {
    document_id: "doc-1",
    source_run_id: scopePreviewSourceRunId,
    parse_run_id: "parse-run-1",
    document_ir_hash: "sha256:ir",
    source_file_id: "file-1",
    source_file_sha256: "sha256:file",
    parse_status: "success",
    source_index_status: "ready",
    source_chunk_count: 314,
    objective_text: "提取诊断标准、评估量表、治疗方案与监测要求",
    objective_hash: "sha256:objective",
    expected_current_version_id: null,
    suggested_structure_node_ids: ["node-1"],
    estimated_unit_count: 6,
    maximum_model_calls: 12,
    suggestions: [],
    full_directory: [
      {
        structure_node_id: "node-1",
        label: "诊断与评估",
        role: "section",
        page_numbers: [3],
        matched: true,
        preview: "诊断标准与评估量表",
        table_ids: [],
        eligible: true,
        estimated_unit_count: 4,
        blocked: false,
        blocking_reason: "",
        untrusted_table_ids: [],
      },
      {
        structure_node_id: "node-2",
        label: "附录：参考文献",
        role: "section",
        page_numbers: [40],
        matched: false,
        preview: "参考文献列表",
        table_ids: [],
        eligible: true,
        estimated_unit_count: 2,
        blocked: false,
        blocking_reason: "",
        untrusted_table_ids: [],
      },
    ],
  };
}

let currentChatFailure = false;
let currentChatCalls = 0;
Object.defineProperty(globalThis, "fetch", {
  configurable: true,
  value: async (input: string | URL | Request, init?: RequestInit) => {
    const raw = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const url = new URL(raw, "http://127.0.0.1/");
    const method = (init?.method || "GET").toUpperCase();
    if (url.pathname.endsWith("/documents/doc-1/chat-session")) {
      currentChatCalls += 1;
      return currentChatFailure ? errorResponse(403, "FORBIDDEN") : envelope({ session_id: "recovered-chat" });
    }


    if (url.pathname.endsWith("/documents/doc-1/source-chunks")) {
      sourceChunkRequests.push(url.search);
      if (sourceChunkFailure === "index_unavailable") {
        return errorResponse(409, "document_source_index_unavailable");
      }
      const q = url.searchParams.get("q") || "";
      const rawPageNo = url.searchParams.get("page_no");
      // Mirrors the backend contract: a search is cross-page and drops the page
      // filter; without a search the page filter selects one printed page and a
      // chunk whose page is unknown belongs to none of them.
      const sourceChunks = sourceChunksOverride || SOURCE_CHUNKS;
      const matched = q
        ? sourceChunks.filter((chunk) => chunk.chunk_text.includes(q))
        : rawPageNo
          ? sourceChunks.filter((chunk) => String(chunk.page_no) === rawPageNo)
          : sourceChunks;
      const filtered = Boolean(q || rawPageNo);
      const offset = Number(url.searchParams.get("offset") || 0);
      const limit = Number(url.searchParams.get("limit") || 20);
      return envelope({
        document_id: "doc-1",
        source_run_id: "source-run-1",
        parse_run_id: "parse-run-1",
        source_total: 314,
        matched_total: filtered ? matched.length : 314,
        total: filtered ? matched.length : 314,
        offset,
        limit,
        page_no: rawPageNo ? Number(rawPageNo) : null,
        items: matched.slice(offset, offset + limit),
      });
    }
    if (url.pathname.endsWith("/library/files/file-1/download")) {
      return new Response("%PDF-1.4", { status: 200, headers: { "Content-Type": "application/pdf" } });
    }
    if (url.pathname.endsWith("/library/files/file-2")) {
      return envelope({
        file_id: "file-2",
        original_name: "protocol.docx",
        file_size_bytes: 1024,
        visibility_scope: "user",
        owner_user_id: "admin-1",
        folder_id: null,
        source_channel: "document_distillation",
        lifecycle_status: "active",
        created_at: "2026-07-26T00:00:00Z",
        doc_id: null,
        doc_type: null,
        parse_status: "success",
        index_status: "indexed",
        is_searchable: true,
        graph_status: null,
        stored_file_exists: true,
      });
    }
    if (url.pathname.endsWith("/library/files/file-1")) {
      return envelope({
        file_id: "file-1",
        original_name: "consensus.pdf",
        file_size_bytes: 1024,
        visibility_scope: "user",
        owner_user_id: "admin-1",
        folder_id: null,
        source_channel: "document_distillation",
        lifecycle_status: "active",
        created_at: "2026-07-26T00:00:00Z",
        doc_id: null,
        doc_type: null,
        parse_status: "success",
        index_status: "indexed",
        is_searchable: true,
        graph_status: null,
        stored_file_exists: true,
      });
    }
    if (url.pathname.endsWith("/documents/doc-1/workspace")) {
      return envelope(workspaceDetail);
    }
    if (url.pathname.endsWith("/documents/doc-1/source-index/retry") && method === "POST") {
      sourceIndexRetryCalls += 1;
      return envelope({
        document_id: "doc-1",
        source_run_id: "source-run-1",
        parse_run_id: "parse-run-1",
        document_ir_hash: "sha256:ir",
        source_readiness: { status: "ready" },
      });
    }
    if (url.pathname.endsWith("/documents/doc-1/source-run/retry") && method === "POST") {
      sourceRunRetryCalls += 1;
      if (sourceRunRetryShouldFail) {
        return errorResponse(409, "document_source_run_not_retryable");
      }
      return envelope({
        document_id: "doc-1",
        run_state: "retryable_failed",
        recovery_action: "retried_existing_run",
        run_id: "source-run-1",
        job_id: "job-1",
        attempt_no: 2,
        status: "queued",
        already_active: sourceRunRetryAlreadyActive,
      });
    }
    if (url.pathname.endsWith("/documents/doc-1/current-derived")) {
      return envelope(currentDerived);
    }
    if (url.pathname.endsWith("/documents/doc-1/targeted-scope-preview")) {
      return envelope(scopePreview());
    }
    if (url.pathname.endsWith("/documents/doc-1/targeted-derivations") && method === "POST") {
      createCalls += 1;
      createBodies.push(JSON.parse(String(init?.body || "{}")) as Record<string, unknown>);
      const runId = `targeted-run-${createCalls}`;
      createdRunIds.push(runId);
      return envelope({ run_id: runId, document_id: "doc-1", targeted_status: "prepared" });
    }
    const reauthorizeMatch = url.pathname.match(/\/documents\/doc-1\/targeted-derivations\/([^/]+)\/reauthorize-model$/);
    if (reauthorizeMatch && method === "POST") {
      modelReauthorizationCalls.push(reauthorizeMatch[1]);
      return envelope({
        document_id: "doc-1",
        run_id: reauthorizeMatch[1],
        reauthorization_id: "model-reauthorization-1",
        failed_unit_count: 2,
        preserved_completed_unit_count: 7,
        resolved_model: { model_alias: "qwen3.6-35b" },
      });
    }
    const startMatch = url.pathname.match(/\/document-distillation\/runs\/([^/]+)\/(start|retry)$/);
    if (startMatch && method === "POST") {
      startCalls.push(startMatch[1]);
      startEndpoints.push(`${startMatch[1]}:${startMatch[2]}`);
      if (startShouldFail) return errorResponse(503, "queue_unavailable");
      return envelope({ run_id: startMatch[1], stage: "queued", status: "running", next_action: "refresh" });
    }
    if (url.pathname.endsWith("/document-distillation/runs/source-run-1/status")) {
      return envelope({
        run_id: "source-run-1",
        stage: "preflighted",
        status: "preflighted",
        progress_percent: 20,
        next_action: "confirm_scope",
        blocking_reasons: [],
        coverage: null,
        go_qualified: null,
      });
    }
    if (url.pathname.endsWith("/document-distillation/runs/source-run-1/structure")) {
      return envelope({
        run_id: "source-run-1",
        structure: {
          schema_version: "document_structure/v1",
          source_id: "source-run-1",
          structure_map_hash: "sha256:structure",
          metrics: {},
          nodes: [{
            structure_node_id: "node-1",
            role: "section",
            label: "诊断与评估",
            page_numbers: [3],
            eligible_for_distillation: true,
            status: "eligible",
          }],
        },
      });
    }
    if (url.pathname.endsWith("/feature-flags")) {
      return envelope({ flags: {} });
    }
    throw new Error(`unexpected fetch: ${method} ${url.pathname}`);
  },
});

// The workbench's own PDF surface. `react-pdf`/`pdfjs-dist` need a real browser
// (DOMMatrix, canvas, a worker) and cannot be loaded under jsdom at all, so the
// renderer is stubbed at its module boundary. Everything this workspace owns —
// which page is shown, what the page count is, what the chunk list asks for —
// stays real production code.
const REPORTED_PAGE_COUNT = 24;
const canvasPath = require.resolve("./SourcePdfCanvas");
require.cache[canvasPath] = {
  id: canvasPath,
  filename: canvasPath,
  loaded: true,
  exports: {
    __esModule: true,
    SourcePdfCanvas: ({
      url,
      pageNumber,
      fitHeight,
      zoom,
      onLoadSuccess,
    }: { url: string; pageNumber: number; fitHeight: number; zoom: number; onLoadSuccess: (n: number) => void }) => {
      // A real document reports its length once, when it loads.
      React.useEffect(() => { onLoadSuccess(REPORTED_PAGE_COUNT); }, []); // eslint-disable-line react-hooks/exhaustive-deps
      return (
        <div
          data-testid="source-pdf-canvas"
          data-page={String(pageNumber)}
          data-url={url}
          data-fit-height={String(fitHeight)}
          data-zoom={String(zoom)}
        />
      );
    },
  },
} as never;

/** The single page the app is showing, as the viewer actually received it. */
function renderedPdfPage(view: { getByTestId: (id: string) => HTMLElement }): string {
  return view.getByTestId("source-pdf-canvas").getAttribute("data-page") || "";
}

function renderedPdfZoom(view: { getByTestId: (id: string) => HTMLElement }): string {
  return view.getByTestId("source-pdf-canvas").getAttribute("data-zoom") || "";
}

/**
 * "this node is not on screen", stated so a failure prints a sentence.
 *
 * `assert.equal(node, null)` hands the jsdom element to node's strict-mode diff,
 * which inspects it with `depth: 1000` and `getters: true`; walking a live DOM
 * that way exhausts the heap and the process is killed before the assertion is
 * ever printed. Every absence check in this file goes through here.
 */
function assertAbsent(node: Element | null, why: string) {
  assert.ok(node === null, why);
}

// The page only needs the admin role; the real provider would drag in the app
// router, and Header would need a SidebarProvider that this page never renders.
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

let currentQuery = new URLSearchParams("entry=library&library_file_id=file-1");
const replacedUrls: string[] = [];
const pushedUrls: string[] = [];
const navigationPath = require.resolve("next/navigation");
require.cache[navigationPath] = {
  id: navigationPath,
  filename: navigationPath,
  loaded: true,
  exports: {
    useParams: () => ({ documentId: "doc-1" }),
    useSearchParams: () => currentQuery,
    useRouter: () => ({
      replace: (url: string) => {
        replacedUrls.push(url);
        currentQuery = new URLSearchParams(url.split("?")[1] || "");
      },
      push: (url: string) => { pushedUrls.push(url); },
      refresh: () => {},
      back: () => {},
      forward: () => {},
      prefetch: () => {},
    }),
    usePathname: () => "/document-distillation/documents/doc-1",
  },
} as never;

function resetPageState() {
  currentQuery = new URLSearchParams("entry=library&library_file_id=file-1");
  replacedUrls.length = 0;
  pushedUrls.length = 0;
  registeredIntervals.length = 0;
  sourceChunkRequests.length = 0;
  startCalls = [];
  startEndpoints = [];
  createdRunIds = [];
  modelReauthorizationCalls = [];
  createCalls = 0;
  createBodies = [];
  scopePreviewSourceRunId = "source-run-1";
  startShouldFail = false;
  sourceChunkFailure = "none";
  sourceIndexRetryCalls = 0;
  sourceRunRetryCalls = 0;
  sourceRunRetryAlreadyActive = false;
  sourceRunRetryShouldFail = false;
  sourceChunksOverride = null;
  currentDerived = { document_id: "doc-1", document_title: "妊娠期用药共识", current_version: null, objective: null, source: null, item_count: 0, sections: [] };
}

async function run() {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { DocumentSourceWorkspace } = await import("./DocumentSourceWorkspace");
  const { default: DocumentPage } = await import("../../app/(admin)/document-distillation/documents/[documentId]/page");

  function tabLabels(container: HTMLElement): string[] {
    return [...container.querySelectorAll('nav[aria-label="文档工作台页面"] button')].map(
      (node) => (node.textContent || "").trim(),
    );
  }

  // ── 原文工作区: real slices, no old full-coverage ledger ──────────────
  resetPageState();
  {
    const view = render(
      <DocumentSourceWorkspace
        documentId="doc-1"
        sourceFileId="file-1"
        documentTitle="妊娠期用药共识"
        onRebuildSourceIndex={() => {}}
        onOpenFilePreview={() => {}}
      />,
    );
    await waitFor(() => assert.ok(view.getByText("妊娠期癫痫的诊断标准与评估量表。")));
    assert.ok(view.getByText("314 个原文切片已可检索"));
    const text = view.container.textContent || "";
    for (const forbidden of ["207 项待处理", "等待人工判断", "剩余表格内容", "原文结构"]) {
      assert.equal(text.includes(forbidden), false, `原文页 must not show 旧覆盖账本 copy: ${forbidden}`);
    }

    // The very first chunk read is already bound to the page the source opens
    // on — the list never starts as an unfiltered whole-document dump.
    assert.equal(sourceChunkRequests.length, 1, "the list must not be read once unfiltered and again per page");
    assert.ok(sourceChunkRequests[0].includes("page_no=1"), sourceChunkRequests[0]);
    assert.ok(sourceChunkRequests[0].includes("offset=0"));
    assert.equal((view.container.textContent || "").includes("第三页：治疗方案"), false, "another page's slices must not be listed");
    assert.ok(view.getByText("正在显示第 1 页的原文切片"));
    assert.ok(view.getByText("本页共 1 条原文切片"), "a short page must explain that no second slice group exists");
    assertAbsent(view.queryByTestId("document-source-chunk-next"), "the slice pager must not impersonate document paging when this page has one chunk group");

    // Typing alone must not query the backend; only the explicit search does.
    const requestsBeforeTyping = sourceChunkRequests.length;
    fireEvent.change(view.getByLabelText("搜索原文切片"), { target: { value: "监测要求" } });
    assert.equal(sourceChunkRequests.length, requestsBeforeTyping);
    fireEvent.click(view.getByText("搜索"));
    await waitFor(() => assert.ok(view.getByText("监测要求：每 3 个月复查血药浓度。")));
    assert.ok(sourceChunkRequests.at(-1)?.includes("q=%E7%9B%91%E6%B5%8B%E8%A6%81%E6%B1%82"));
    // A search is full-text and cross-page: page 12's slice is reachable from
    // page 1 only because the page filter was dropped.
    assert.equal(sourceChunkRequests.at(-1)?.includes("page_no"), false, "a search must not be narrowed to the current page");
    assert.equal((view.container.textContent || "").includes("妊娠期癫痫的诊断标准"), false);
    assert.ok(view.getByText("命中 1 条"));
    assert.ok(view.getByText("314 个原文切片已可检索"), "the source count is the run's, not the query's");
    assert.ok(view.getByText(/全文搜索结果，跨所有页面/));

    // A query that matches nothing is an empty page, never "rebuild the index".
    fireEvent.change(view.getByLabelText("搜索原文切片"), { target: { value: "不存在的词" } });
    fireEvent.click(view.getByText("搜索"));
    await waitFor(() => assert.ok(view.getByTestId("document-source-chunk-empty")));
    assertAbsent(view.queryByTestId("document-source-chunk-rebuild"), "an empty result set is not a broken index");
    assert.ok(view.getByText("314 个原文切片已可检索"));

    // Clearing the search returns the list to the page the source is on.
    fireEvent.change(view.getByLabelText("搜索原文切片"), { target: { value: "" } });
    fireEvent.click(view.getByText("搜索"));
    await waitFor(() => assert.ok(view.getByTestId("document-source-locate-c1")));
    assert.ok(sourceChunkRequests.at(-1)?.includes("page_no=1"), sourceChunkRequests.at(-1));
    assert.equal(sourceChunkRequests.at(-1)?.includes("q="), false);

    // ── The application owns the current page ──────────────────────────
    await waitFor(() => assert.equal(renderedPdfPage(view), "1"));
    assert.equal(view.container.querySelector("iframe"), null, "no browser PDF frame may hold a second, invisible page state");
    // The count is the document's, not an invention of the workspace.
    assert.equal((view.getByTestId("document-source-pdf-page").textContent || "").trim(), `第 1 页 / 共 ${REPORTED_PAGE_COUNT} 页`);
    assert.equal((view.getByTestId("document-source-pdf-prev") as HTMLButtonElement).disabled, true, "page 1 has no previous page");
    assert.equal(renderedPdfZoom(view), "1.5", "the reading view must start larger than a full-page thumbnail");
    fireEvent.click(view.getByTestId("document-source-pdf-zoom-out"));
    await waitFor(() => assert.equal(renderedPdfZoom(view), "1.25"));
    assert.equal((view.getByTestId("document-source-pdf-zoom").textContent || "").trim(), "125%");
    fireEvent.click(view.getByTestId("document-source-pdf-zoom-fit"));
    await waitFor(() => assert.equal(renderedPdfZoom(view), "1"));
    fireEvent.click(view.getByTestId("document-source-pdf-zoom-in"));
    await waitFor(() => assert.equal(renderedPdfZoom(view), "1.25"));

    // 下一页: the viewer and the list move together, from the top.
    const listBox = view.getByTestId("document-source-chunk-scroll");
    listBox.scrollTop = 640;
    fireEvent.click(view.getByTestId("document-source-pdf-next"));
    await waitFor(() => assert.equal(renderedPdfPage(view), "2"));
    await waitFor(() => assert.ok(sourceChunkRequests.at(-1)?.includes("page_no=2")));
    assert.ok(sourceChunkRequests.at(-1)?.includes("offset=0"), "a new page starts at the first slice");
    await waitFor(() => assert.ok(view.getByTestId("document-source-chunk-empty")));
    assert.equal(view.getByTestId("document-source-chunk-scroll").scrollTop, 0, "the list must return to its top");
    assert.ok(view.getByText("正在显示第 2 页的原文切片"));

    // The page box is the same app-owned state, not a third one.
    fireEvent.change(view.getByLabelText("跳转到原文页码"), { target: { value: "3" } });
    fireEvent.submit(view.getByLabelText("跳转到原文页码").closest("form") as HTMLFormElement);
    await waitFor(() => assert.equal(renderedPdfPage(view), "3"));
    await waitFor(() => assert.ok(view.getByText("第三页：治疗方案与剂量调整。")));
    assert.ok(sourceChunkRequests.at(-1)?.includes("page_no=3"));

    // 定位原文 drives that same state: the source moves to the slice's page and
    // the list follows it.
    fireEvent.click(view.getByTestId("document-source-locate-c3"));
    await waitFor(() => assert.equal(renderedPdfPage(view), "3"));
    fireEvent.change(view.getByLabelText("跳转到原文页码"), { target: { value: "12" } });
    fireEvent.submit(view.getByLabelText("跳转到原文页码").closest("form") as HTMLFormElement);
    await waitFor(() => assert.ok(view.getByTestId("document-source-locate-c2")));
    fireEvent.click(view.getByTestId("document-source-locate-c2"));
    await waitFor(() => assert.equal(renderedPdfPage(view), "12"));
    assert.equal((view.getByTestId("document-source-pdf-page").textContent || "").trim(), `第 12 页 / 共 ${REPORTED_PAGE_COUNT} 页`);

    // A page beyond the document cannot be reached at all.
    fireEvent.change(view.getByLabelText("跳转到原文页码"), { target: { value: "9999" } });
    fireEvent.submit(view.getByLabelText("跳转到原文页码").closest("form") as HTMLFormElement);
    await waitFor(() => assert.equal(renderedPdfPage(view), String(REPORTED_PAGE_COUNT)));
    assert.equal((view.getByTestId("document-source-pdf-next") as HTMLButtonElement).disabled, true);

    // ── One bounded surface: each side scrolls inside its own box ───────
    const root = view.getByTestId("document-source-workspace");
    assert.match(root.className, /lg:h-\[var\(--source-workspace-height\)\]/);
    assert.match(root.className, /lg:overflow-hidden/);
    const measured = Number((root.getAttribute("style") || "").match(/--source-workspace-height:\s*(\d+(?:\.\d+)?)px/)?.[1]);
    assert.ok(measured > 0, `the surface must be given a measured height, got ${root.getAttribute("style")}`);

    const scrollRegion = view.getByTestId("document-source-chunk-scroll");
    assert.match(scrollRegion.className, /overflow-y-auto/);
    assert.equal(scrollRegion.getAttribute("tabindex"), "0", "the slice list needs its own focusable scroll region");
    assert.ok(scrollRegion.getAttribute("aria-label"));
    // The source pane is a sibling of that region, so scrolling slices can
    // never scroll it away.
    const surface = view.getByTestId("document-source-pdf-surface");
    assert.equal(scrollRegion.contains(surface), false);
    // Header, search and the current-page context stay outside the scroller.
    assert.equal(scrollRegion.contains(view.getByLabelText("搜索原文切片")), false);
    assert.equal(scrollRegion.contains(view.getByTestId("document-source-chunk-total")), false);
    assert.equal(scrollRegion.contains(view.getByTestId("document-source-chunk-scope")), false);

    // The surface's height comes from the viewport, not from the slice list: the
    // empty page 24 and the populated page 1 measure exactly the same.
    const styleOnEmptyPage = root.getAttribute("style");
    fireEvent.change(view.getByLabelText("跳转到原文页码"), { target: { value: "1" } });
    fireEvent.submit(view.getByLabelText("跳转到原文页码").closest("form") as HTMLFormElement);
    await waitFor(() => assert.ok(view.getByText("妊娠期癫痫的诊断标准与评估量表。")));
    assert.equal(view.getByTestId("document-source-workspace").getAttribute("style"), styleOnEmptyPage);

    cleanup();
  }

  // A printed page can legitimately contain more than 20 source chunks. Those
  // controls stay available, but are explicitly groups *within this page*, not
  // a second way to turn the PDF page.
  resetPageState();
  sourceChunksOverride = Array.from({ length: 21 }, (_, index) => ({
    chunk_id: `page-1-${index + 1}`,
    page_no: 1,
    paragraph_id: `block:page-1:window:${index + 1}`,
    chunk_text: `第 1 页切片 ${index + 1}`,
  }));
  {
    const view = render(
      <DocumentSourceWorkspace documentId="doc-1" sourceFileId="file-1" documentTitle="妊娠期用药共识" />,
    );
    await waitFor(() => assert.equal(view.getAllByTestId("document-source-chunk-item").length, 20));
    assert.equal((view.getByTestId("document-source-chunk-range").textContent || "").trim(), "本页切片第 1-20 条 / 共 21 条");
    assert.equal((view.getByTestId("document-source-chunk-prev") as HTMLButtonElement).disabled, true);
    assert.equal((view.getByTestId("document-source-chunk-next") as HTMLButtonElement).disabled, false);
    assert.equal((view.getByTestId("document-source-chunk-next").textContent || "").trim(), "下一组切片");

    fireEvent.click(view.getByTestId("document-source-chunk-next"));
    await waitFor(() => assert.ok(sourceChunkRequests.at(-1)?.includes("offset=20")));
    await waitFor(() => assert.equal((view.getByTestId("document-source-chunk-range").textContent || "").trim(), "本页切片第 21-21 条 / 共 21 条"));
    assert.equal((view.getByTestId("document-source-chunk-prev") as HTMLButtonElement).disabled, false);
    assert.equal((view.getByTestId("document-source-chunk-next") as HTMLButtonElement).disabled, true);
    cleanup();
  }

  // ── A search survives moving the source page; clearing it comes back ──
  resetPageState();
  {
    const view = render(
      <DocumentSourceWorkspace documentId="doc-1" sourceFileId="file-1" documentTitle="妊娠期用药共识" />,
    );
    await waitFor(() => assert.ok(view.getByTestId("document-source-locate-c1")));
    fireEvent.change(view.getByLabelText("搜索原文切片"), { target: { value: "监测要求" } });
    fireEvent.click(view.getByText("搜索"));
    await waitFor(() => assert.ok(view.getByText("监测要求：每 3 个月复查血药浓度。")));

    // Reading a cross-page hit next to its source page is the whole point of
    // this surface: moving the viewer must not silently discard the hits.
    const requestsBeforeLocate = sourceChunkRequests.length;
    fireEvent.click(view.getByTestId("document-source-locate-c2"));
    await waitFor(() => assert.equal(renderedPdfPage(view), "12"));
    assert.equal(sourceChunkRequests.length, requestsBeforeLocate, "moving the page must not re-read while a search owns the list");
    assert.ok(view.getByText("监测要求：每 3 个月复查血药浓度。"));

    // Clearing the search returns the list to the page the source is now on.
    fireEvent.change(view.getByLabelText("搜索原文切片"), { target: { value: "" } });
    fireEvent.click(view.getByText("搜索"));
    await waitFor(() => assert.ok(view.getByText("正在显示第 12 页的原文切片")));
    assert.ok(sourceChunkRequests.at(-1)?.includes("page_no=12"), sourceChunkRequests.at(-1));
    cleanup();
  }

  // ── No inline source: the list must not be trapped on a page ──────────
  resetPageState();
  {
    let previewPages: number[] = [];
    const view = render(
      <DocumentSourceWorkspace
        documentId="doc-1"
        sourceFileId="file-2"
        documentTitle="妊娠期用药共识"
        onOpenFilePreview={(page) => previewPages.push(page)}
      />,
    );
    await waitFor(() => assert.ok(view.getByTestId("document-source-file-fallback")));
    await waitFor(() => assert.ok(view.getByText("妊娠期癫痫的诊断标准与评估量表。")));
    // Nothing on screen owns a page, so filtering by one could only hide
    // slices the user has no control to reach.
    assert.equal(sourceChunkRequests.length, 1);
    assert.equal(sourceChunkRequests[0].includes("page_no"), false, sourceChunkRequests[0]);
    assert.ok(view.getByText("正在显示全文的原文切片"));
    assert.ok(view.getByText("页码未知的补充说明。"), "unknown-page slices stay reachable");
    // 定位原文 keeps its existing external fallback.
    fireEvent.click(view.getByTestId("document-source-locate-c2"));
    assert.deepEqual(previewPages, [12]);
    assert.equal(sourceChunkRequests.length, 1);
    cleanup();
  }

  // ── A genuinely missing index still offers the existing rebuild ───────
  resetPageState();
  {
    sourceChunkFailure = "index_unavailable";
    let rebuilds = 0;
    const view = render(
      <DocumentSourceWorkspace
        documentId="doc-1"
        sourceFileId="file-1"
        documentTitle="妊娠期用药共识"
        onRebuildSourceIndex={async () => {
          rebuilds += 1;
          // The real rebuild is synchronous: when it resolves, the index is back.
          sourceChunkFailure = "none";
        }}
      />,
    );
    await waitFor(() => assert.ok(view.getByTestId("document-source-chunk-error")));
    fireEvent.click(view.getByTestId("document-source-chunk-rebuild"));
    assert.equal(rebuilds, 1);
    // A succeeded rebuild re-reads by itself; the user must not have to press 重试.
    await waitFor(() => assert.ok(view.getByText("妊娠期癫痫的诊断标准与评估量表。")));
    assert.ok(view.queryByTestId("document-source-chunk-error") === null, "the stale index error must be gone");
    assert.ok(view.queryByTestId("document-source-chunk-retry") === null, "no second click on 重试 may be required");
    cleanup();
  }

  // B06: header chat failure has feedback; retry uses the same document.
  resetPageState();
  {
    workspaceDetail = detail(); currentChatFailure = true; currentChatCalls = 0;
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByRole("button", { name: "问这份文档" })));
    fireEvent.click(view.getByRole("button", { name: "问这份文档" }));
    await waitFor(() => assert.ok(view.getByText(/创建文档问答失败/)));
    assert.equal(pushedUrls.length, 0);
    currentChatFailure = false;
    fireEvent.click(view.getByRole("button", { name: "问这份文档" }));
    await waitFor(() => assert.ok(pushedUrls.includes("/chat/recovered-chat")));
    assert.equal(currentChatCalls, 2);
    cleanup();
  }

  // ── Page: source-only document keeps 当前整理结果 discoverable ─────────
  resetPageState();
  {
    workspaceDetail = detail();
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("document-source-workspace")));
    assert.deepEqual(tabLabels(view.container), ["原文", "当前整理结果", "问题反馈"]);
    await waitFor(() => assert.ok(view.getByText("妊娠期癫痫的诊断标准与评估量表。")));
    assert.equal(view.queryByTestId("targeted-progress-banner"), null);
    assert.equal(registeredIntervals.includes(3000), false, "a settled document must not poll");
    // The legacy full-run entry belongs to legacy runs only.
    assert.equal(view.queryByTestId("open-legacy-tab"), null);

    // Entry provenance survives ordinary tab navigation.
    fireEvent.click(view.getByText("问题反馈"));
    assert.ok(replacedUrls.at(-1)?.includes("entry=library"));
    assert.ok(replacedUrls.at(-1)?.includes("library_file_id=file-1"));
    cleanup();
  }

  // ── Page: enqueue succeeds — drawer closes, 原文 stays usable ─────────
  resetPageState();
  {
    scopePreviewSourceRunId = null;
    workspaceDetail = detail();
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("targeted-derivation-trigger")));
    assert.equal((view.getByTestId("targeted-derivation-trigger").textContent || "").trim(), "按目标整理");
    fireEvent.click(view.getByTestId("targeted-derivation-trigger"));
    await waitFor(() => assert.ok(view.getByLabelText("这次要整理什么？")));
    fireEvent.change(view.getByLabelText("这次要整理什么？"), {
      target: { value: "提取诊断标准、评估量表、治疗方案与监测要求" },
    });
    fireEvent.click(view.getByText("定位相关范围"));
    // Suggested scope first; the full table of contents is opt-in.
    await waitFor(() => assert.ok(view.getByText("诊断与评估")));
    assert.equal(view.queryByText("附录：参考文献"), null);
    fireEvent.click(view.getByTestId("targeted-directory-toggle"));
    await waitFor(() => assert.ok(view.getByText("附录：参考文献")));
    fireEvent.click(view.getByText("确认范围并继续"));
    fireEvent.click(await waitFor(() => view.getByText("确认允许平台配置的摘取模型接收本次选中范围。")));
    // The real transition a successful enqueue leaves behind: the pipeline stage
    // is already `queued`, while the targeted manifest still says `prepared`
    // until a worker picks the run up.
    const justEnqueued = derivationRun({
      run_id: "targeted-run-1",
      stage: "queued",
      status: "queued",
      targeted_status: "prepared",
      completed_units: 0,
      progress_percent: 1,
    });
    workspaceDetail = detail({
      derivation_run: justEnqueued,
      runs: [sourceRun(), justEnqueued],
      active_run: justEnqueued,
    });
    fireEvent.click(view.getByText("开始整理"));

    await waitFor(() => assert.equal(startCalls.length, 1));
    assert.deepEqual(createdRunIds, ["targeted-run-1"]);
    await waitFor(() => assert.ok(view.getByTestId("document-notice")));
    assert.equal(view.queryByTestId("targeted-derivation-drawer"), null, "an enqueued run must not leave a drawer over the page");
    // prepared + queued must read as one state, not as "running" and "not started".
    await waitFor(() => assert.ok(view.getByTestId("targeted-progress-banner")));
    assert.ok(view.getByText("已完成 0/10 个原文单元"));
    // `assert.ok(... === null)` rather than `assert.equal(node, null)`: a failure
    // here must print a sentence, not a serialized DOM tree.
    assert.ok(view.queryByTestId("resume-prepared-run") === null, "a run a worker is already moving must not still offer 开始整理");
    assert.equal(createCalls, 1);
    assert.equal(
      Object.prototype.hasOwnProperty.call(createBodies[0], "source_run_id"),
      false,
      "canonical source previews must omit source_run_id instead of sending JSON null",
    );
    // Never navigated to an empty review page.
    assert.equal(replacedUrls.some((url) => url.includes("tab=review")), false);
    assert.ok(view.getByTestId("document-source-workspace"), "原文 stays rendered and operable");
    // Where the user came from survives the state change too.
    fireEvent.click(view.getByText("问题反馈"));
    assert.ok(replacedUrls.at(-1)?.includes("entry=library"));
    assert.ok(replacedUrls.at(-1)?.includes("library_file_id=file-1"));
    cleanup();
  }

  // ── Page: create succeeded, enqueue failed — one run, recoverable ─────
  resetPageState();
  {
    workspaceDetail = detail();
    startShouldFail = true;
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("targeted-derivation-trigger")));
    fireEvent.click(view.getByTestId("targeted-derivation-trigger"));
    await waitFor(() => assert.ok(view.getByLabelText("这次要整理什么？")));
    fireEvent.change(view.getByLabelText("这次要整理什么？"), { target: { value: "提取监测要求" } });
    fireEvent.click(view.getByText("定位相关范围"));
    await waitFor(() => assert.ok(view.getByText("诊断与评估")));
    fireEvent.click(view.getByText("确认范围并继续"));
    fireEvent.click(await waitFor(() => view.getByText("确认允许平台配置的摘取模型接收本次选中范围。")));
    // The parent's refresh has to see the draft that was created.
    workspaceDetail = detail({
      derivation_run: derivationRun({
        run_id: "targeted-run-1",
        stage: "prepared",
        status: "prepared",
        targeted_status: "prepared",
        completed_units: 0,
        progress_percent: 0,
      }),
    });
    fireEvent.click(view.getByText("开始整理"));

    await waitFor(() => assert.ok(view.getByTestId("resume-prepared-run")));
    assert.equal(view.queryByTestId("targeted-derivation-drawer"), null, "the drawer must unmount so it cannot create a second draft");
    assert.equal(createCalls, 1);
    assert.equal(startCalls.length, 1);
    // `prepared` waits for a person: it shows an action, it does not poll.
    assert.equal(registeredIntervals.includes(3000), false);

    // Recovery reuses the same run and never creates another draft.
    startShouldFail = false;
    fireEvent.click(view.getByTestId("resume-prepared-run"));
    await waitFor(() => assert.equal(startCalls.length, 2));
    assert.equal(createCalls, 1);
    assert.deepEqual(startCalls, ["targeted-run-1", "targeted-run-1"]);
    await waitFor(() => assert.ok(view.getByTestId("document-notice")));
    // resumeDraft keeps the user on 原文 rather than a review page with nothing in it.
    assert.ok(view.getByTestId("document-source-workspace"));
    assert.equal(replacedUrls.some((url) => url.includes("tab=review")), false);
    cleanup();
  }

  // ── Page: a partial failure retries the same run, never creates a new one ──
  resetPageState();
  {
    // What a partially failed targeted run really looks like: the pipeline
    // stopped at `coverage_blocked`, a stage no worker is advancing.
    const failedRun = derivationRun({
      stage: "coverage_blocked",
      status: "blocked",
      targeted_status: "partially_failed",
      completed_units: 7,
      progress_percent: 65,
    });
    workspaceDetail = detail({ derivation_run: failedRun, runs: [sourceRun(), failedRun], active_run: failedRun });
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("retry-failed-scope")));
    assertAbsent(view.queryByTestId("targeted-progress-banner"), "a blocked target must not show the running banner");
    assert.equal(registeredIntervals.includes(3000), false, "a blocked run waits for a person, it does not poll");
    const createTargetTrigger = view.getByTestId("targeted-derivation-trigger") as HTMLButtonElement;
    assert.equal(createTargetTrigger.disabled, true, "the existing failed target must block creating a second target");

    // Retry leaves behind the same transient state a fresh enqueue does: the
    // pipeline stage is already `queued` while the targeted manifest still says
    // `partially_failed` until a worker rewrites it.
    const retriedRun = derivationRun({
      stage: "queued",
      status: "queued",
      targeted_status: "partially_failed",
      completed_units: 7,
      progress_percent: 65,
    });
    workspaceDetail = detail({ derivation_run: retriedRun, runs: [sourceRun(), retriedRun], active_run: retriedRun });
    fireEvent.click(view.getByTestId("retry-failed-scope"));

    // The retry endpoint of the run that already exists — not a new draft.
    await waitFor(() => assert.deepEqual(startEndpoints, ["targeted-run-1:retry"]));
    assert.equal(createCalls, 0);
    assert.deepEqual(createdRunIds, []);
    // partially_failed + queued must read as one state, not as "running" and
    // "not started".
    const banner = await waitFor(() => view.getByTestId("targeted-progress-banner"));
    assert.ok(view.queryByTestId("retry-failed-scope") === null, "a run a worker is already moving must not still offer 只重试失败范围");
    assert.ok((banner.textContent || "").includes("已完成 7/10 个原文单元"));
    assert.ok((banner.textContent || "").includes("任务会在后台继续"));
    assert.ok(view.getByTestId("document-source-workspace"), "原文 stays rendered and operable");
    await waitFor(() => assert.ok(view.getByText("妊娠期癫痫的诊断标准与评估量表。")));
    // Never navigated to a review page that has nothing in it.
    assert.equal(replacedUrls.some((url) => url.includes("tab=review")), false);
    cleanup();
  }

  // ── Page: model-route reauthorization retains completed work before retry ──
  resetPageState();
  {
    const failedRun = derivationRun({
      stage: "coverage_blocked",
      status: "blocked",
      targeted_status: "partially_failed",
      completed_units: 7,
      progress_percent: 65,
    });
    workspaceDetail = detail({ derivation_run: failedRun, runs: [sourceRun(), failedRun], active_run: failedRun });
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("reauthorize-failed-scope")));
    const queuedRun = derivationRun({
      stage: "queued",
      status: "queued",
      targeted_status: "partially_failed",
      completed_units: 7,
      progress_percent: 65,
    });
    workspaceDetail = detail({ derivation_run: queuedRun, runs: [sourceRun(), queuedRun], active_run: queuedRun });
    fireEvent.click(view.getByTestId("reauthorize-failed-scope"));

    await waitFor(() => assert.deepEqual(modelReauthorizationCalls, ["targeted-run-1"]));
    await waitFor(() => assert.deepEqual(startEndpoints, ["targeted-run-1:retry"]));
    await waitFor(() => assert.ok(view.getByTestId("document-notice")));
    assert.ok((view.getByTestId("document-notice").textContent || "").includes("保留 7 个已完成单元"));
    cleanup();
  }

  // ── Page: running is non-blocking and polls only while really active ──
  resetPageState();
  {
    workspaceDetail = detail({ derivation_run: derivationRun(), runs: [sourceRun(), derivationRun()] });
    const view = render(<DocumentPage />);
    const banner = await waitFor(() => view.getByTestId("targeted-progress-banner"));
    assert.equal(banner.getAttribute("aria-live"), "polite");
    assert.ok(view.getByText("已完成 4/10 个原文单元"));
    assert.ok(view.getByText(/任务会在后台继续/));
    assert.ok(registeredIntervals.includes(3000), "an active stage polls the workspace");
    // 原文, 切片 and 问这份文档 all stay available underneath it.
    assert.ok(view.getByTestId("document-source-workspace"));
    await waitFor(() => assert.ok(view.getByText("妊娠期癫痫的诊断标准与评估量表。")));
    assert.equal((view.getByText("问这份文档").closest("button") as HTMLButtonElement).disabled, false);
    assert.deepEqual(tabLabels(view.container), ["原文", "当前整理结果", "问题反馈"]);
    fireEvent.click(view.getByTestId("targeted-progress-toggle"));
    assert.ok((view.getByTestId("targeted-progress-detail").textContent || "").includes("提取诊断标准、评估量表、治疗方案与监测要求"));
    cleanup();
  }

  // ── Page: review and published states keep a stable result entry ─────
  resetPageState();
  {
    workspaceDetail = detail({
      derivation_run: derivationRun({
        stage: "completed",
        status: "completed",
        targeted_status: "review_pending",
        review_ready: true,
      }),
    });
    const view = render(<DocumentPage />);
    await waitFor(() => assert.deepEqual(tabLabels(view.container), ["原文", "待审核整理", "当前整理结果", "问题反馈"]));
    assert.ok(view.getByText("审核整理结果"));
    cleanup();
  }

  resetPageState();
  {
    workspaceDetail = detail({
      current_version: { version_id: "version-1", version_number: 2, run_id: "targeted-run-1" },
      versions: [{ version_id: "version-1", version_number: 2 }],
    });
    currentDerived = { document_id: "doc-1", document_title: "妊娠期用药共识", current_version: { version_id: "version-1", version_number: 2, collection_id: "collection-1", published_at: "2026-07-26T00:00:00Z" }, objective: null, source: null, item_count: 3, sections: [] };
    const view = render(<DocumentPage />);
    await waitFor(() => assert.deepEqual(tabLabels(view.container), ["原文", "当前整理结果", "问题反馈"]));
    assert.equal((view.getByTestId("targeted-derivation-trigger").textContent || "").trim(), "重新按目标整理");
    cleanup();
  }

  // ── Deep links: hidden tabs still render, invalid ones fall back ──────
  resetPageState();
  {
    workspaceDetail = detail({
      runs: [sourceRun({ run_kind: "legacy_full", next_action: "confirm_scope", stage: "preflighted" })],
      active_run: sourceRun({ run_kind: "legacy_full", next_action: "confirm_scope", stage: "preflighted" }),
      source_run: sourceRun({ run_kind: "legacy_full", next_action: "confirm_scope", stage: "preflighted" }),
    });
    currentQuery = new URLSearchParams("entry=workspace&tab=legacy");
    const view = render(<DocumentPage />);
    await waitFor(() => assert.equal(view.queryByTestId("document-source-workspace"), null));
    // The old full-run screen still works behind its hidden link, with its own
    // real preflight/scope actions intact…
    await waitFor(() => assert.ok(view.getByText("当前状态")));
    await waitFor(() => assert.ok(view.getByTestId("primary-action")));
    assert.equal((view.getByTestId("primary-action").textContent || "").trim(), "确认提炼范围");
    assert.ok(view.getByText("全文有价值内容"), "the legacy scope form is still usable");
    // …while normal navigation stays source-first.
    assert.deepEqual(tabLabels(view.container), ["原文", "当前整理结果", "问题反馈"]);
    assert.ok(view.getByTestId("open-legacy-tab"), "an actionable legacy run keeps a secondary entry");
    cleanup();
  }

  resetPageState();
  {
    workspaceDetail = detail();
    currentQuery = new URLSearchParams("entry=workspace&tab=review");
    const view = render(<DocumentPage />);
    // No draft exists, so a stale review link lands on 原文 instead of a dead page.
    await waitFor(() => assert.ok(view.getByTestId("document-source-workspace")));
    cleanup();
  }

  // ── Page: no current source, retryable — 重试原文解析 only, zero chunk reads ──
  resetPageState();
  {
    workspaceDetail = detail({
      current_source: null,
      source_readiness: "unavailable",
      source_reason: "source_run_not_ready",
      source_run_retryable: true,
      chat_status: "source_index_failed",
      source_status: "processing",
      source_run: sourceRun({ stage: "queued", status: "queued" }),
      current_task: "等待原文解析完成",
    });
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("document-source-not-ready-panel")));
    assertAbsent(view.queryByTestId("document-source-workspace"), "no current source must never mount the chunk workspace");
    assert.equal(sourceChunkRequests.length, 0, "an unmounted workspace must issue zero /source-chunks reads");
    // The header must say 尚未就绪, never claim a queued run is 原文解析中.
    assert.ok(view.getByText("原文尚未就绪"));
    assert.equal(view.queryByText("原文解析中"), null);
    // The header aux copy must state unavailability plus the real recovery
    // exits, never echo current_task's 等待原文解析完成 liveness claim.
    {
      const headerCopy = (view.getByTestId("document-header-status-copy").textContent || "").trim();
      assert.ok(headerCopy.includes("尚未就绪"), `header copy must state the source is not ready: ${headerCopy}`);
      assert.ok(headerCopy.includes("重试") && headerCopy.includes("任务"), `header copy must point at retry/tasks: ${headerCopy}`);
      assert.ok(!headerCopy.includes("等待原文解析完成"), "header copy must not claim a parse is being waited on");
      assert.ok(!headerCopy.includes("正在解析"), "header copy must not claim a parse is running");
    }
    assert.equal(view.queryByText("等待原文解析完成"), null, "no header element may render the liveness label");
    assertAbsent(view.queryByTestId("document-source-not-ready-rebuild-index"), "an unparsed source has no index to rebuild");
    assertAbsent(view.queryByTestId("document-source-not-ready-view-tasks"), "a retryable run offers 重试, not just an exit");
    // 有 source_file_id 时可预览原文件.
    assert.ok(view.getByTestId("document-source-not-ready-preview"));
    assertAbsent(view.queryByTestId("document-redistill-action"), "a not-ready source must not offer a full reparse bypass");

    fireEvent.click(view.getByTestId("document-source-not-ready-retry-run"));
    await waitFor(() => assert.equal(sourceRunRetryCalls, 1));
    assert.equal(sourceIndexRetryCalls, 0, "a source-run retry must never call the index-retry endpoint");
    await waitFor(() => assert.ok(view.getByTestId("document-notice")));
    assert.ok((view.getByTestId("document-notice").textContent || "").includes("已重新提交原文解析"));
    assert.equal(sourceChunkRequests.length, 0);

    // A live job already queued gets its own message, not the same one as a
    // freshly-started attempt.
    sourceRunRetryAlreadyActive = true;
    fireEvent.click(view.getByTestId("document-source-not-ready-retry-run"));
    await waitFor(() => assert.equal(sourceRunRetryCalls, 2));
    await waitFor(() => assert.ok((view.getByTestId("document-notice").textContent || "").includes("已经在处理中")));
    cleanup();
  }

  // ── Page: parsed source, index unavailable — 重新建立索引 only ─────────
  resetPageState();
  {
    workspaceDetail = detail({
      source_readiness: "unavailable",
      source_reason: "document_source_index_unavailable",
      source_run_retryable: false,
      chat_status: "source_index_failed",
    });
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("document-source-not-ready-panel")));
    assertAbsent(view.queryByTestId("document-source-workspace"), "an unavailable index must never mount the chunk workspace");
    assert.equal(sourceChunkRequests.length, 0);
    assert.ok(view.getByText("原文处理失败"));
    // A successful parse whose slice index is missing must be said as exactly
    // that — not as a parse that is still running or being waited on.
    {
      const headerCopy = (view.getByTestId("document-header-status-copy").textContent || "").trim();
      assert.ok(headerCopy.includes("原文已解析成功"), `header copy must credit the successful parse: ${headerCopy}`);
      assert.ok(headerCopy.includes("切片索引不可用"), `header copy must name the unavailable slice index: ${headerCopy}`);
      assert.ok(!headerCopy.includes("等待原文解析完成"), "header copy must not claim a parse is being waited on");
      assert.ok(!headerCopy.includes("正在解析"), "header copy must not claim a parse is running");
    }
    assertAbsent(view.queryByTestId("document-source-not-ready-retry-run"), "an existing parse is never retried by re-ingesting");
    assertAbsent(view.queryByTestId("document-source-not-ready-view-tasks"), "an available retry/rebuild path is not a dead end needing an exit");
    assert.ok(view.getByTestId("document-source-not-ready-preview"));
    assertAbsent(view.queryByTestId("document-redistill-action"), "an index-unavailable source must not offer a full reparse bypass");

    fireEvent.click(view.getByTestId("document-source-not-ready-rebuild-index"));
    await waitFor(() => assert.equal(sourceIndexRetryCalls, 1));
    assert.equal(sourceRunRetryCalls, 0, "an index rebuild must never call the source-run retry endpoint");
    assert.equal(sourceChunkRequests.length, 0);
    cleanup();
  }

  // ── Page: no current source, not retryable — exits only, no retry ─────
  resetPageState();
  {
    workspaceDetail = detail({
      current_source: null,
      source_readiness: "unavailable",
      source_reason: "source_run_not_ready",
      source_run_retryable: false,
      chat_status: "source_index_failed",
      source_status: "failed",
      source_run: sourceRun({ stage: "failed", status: "failed" }),
    });
    const view = render(<DocumentPage />);
    await waitFor(() => assert.ok(view.getByTestId("document-source-not-ready-panel")));
    assertAbsent(view.queryByTestId("document-source-workspace"), "no current source must never mount the chunk workspace");
    assert.equal(sourceChunkRequests.length, 0);
    assert.ok(view.getByText("原文尚未就绪"));
    assertAbsent(view.queryByTestId("document-source-not-ready-retry-run"), "a non-retryable run must not offer 重试原文解析");
    assertAbsent(view.queryByTestId("document-source-not-ready-rebuild-index"), "an unparsed source has no index to rebuild");
    assert.ok(view.getByTestId("document-source-not-ready-view-tasks"));
    assert.ok(view.getByTestId("document-source-not-ready-back"));
    assert.ok(view.getByTestId("document-source-not-ready-preview"), "有 source_file_id 时可预览原文件");
    assertAbsent(view.queryByTestId("document-redistill-action"), "a non-retryable source run must not offer a full reparse bypass");

    fireEvent.click(view.getByTestId("document-source-not-ready-preview"));
    await waitFor(() => assert.ok(view.getByText("consensus.pdf")));
    assert.equal(sourceChunkRequests.length, 0, "previewing the original file must never read /source-chunks");
    assert.equal(sourceRunRetryCalls, 0);
    assert.equal(sourceIndexRetryCalls, 0);
    cleanup();
  }

  console.log("DocumentSourceWorkspace DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
