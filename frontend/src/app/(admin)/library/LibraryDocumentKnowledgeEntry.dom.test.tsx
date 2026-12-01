/**
 * 资料库页：创建、恢复、核对三类动作各走各的合同.
 * Run with: npx tsx "src/app/(admin)/library/LibraryDocumentKnowledgeEntry.dom.test.tsx"
 *
 * The defect this pins down: every non-open outcome resolved to one vague
 * `intake` value, so 恢复文档知识处理 on a document that already exists opened a
 * 建立 form and asked the user to name a document they had already named. What a
 * click *does* is therefore asserted here at the page level, where the request
 * and the navigation actually happen:
 *
 * * `unlinked` opens the 资料库-specific creation form and posts nothing until it
 *   is submitted.
 * * `recoverable_run / no_run_artifact` posts the file-scoped intake straight
 *   away, and only navigates once the response proves it landed on the *same*
 *   document.
 * * A response that is not that document navigates nowhere and leaves a readable
 *   failure on the file.
 * * Unproven identities post nothing at all.
 *
 * The pending window is owned per file_id: a double click is one request, and a
 * response arriving after the user closed the detail may not drag the view away.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/library" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  KeyboardEvent: dom.window.KeyboardEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "owner-1", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost/api/v1";

// ── module stand-ins ──────────────────────────────────────────────────
const routerPushes: string[] = [];
const fileListQueries: string[] = [];
let duplicateRequests = 0;
let searchParamString = "category=my_files&file_id=file-1&folder_id=synthetic-folder";
let role = "admin";
const navigationPath = require.resolve("next/navigation");
require.cache[navigationPath] = {
  id: navigationPath,
  filename: navigationPath,
  loaded: true,
  exports: {
    useRouter: () => ({
      push: (href: string) => { routerPushes.push(href); },
      replace: () => {}, refresh: () => {}, back: () => {}, forward: () => {}, prefetch: () => {},
    }),
    useSearchParams: () => new URLSearchParams(searchParamString),
    usePathname: () => "/library",
  },
} as never;

const authPath = require.resolve("../../../lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role, user_id: "owner-1" } }) },
} as never;

const toastErrors: string[] = [];
const sonnerPath = require.resolve("sonner");
require.cache[sonnerPath] = {
  id: sonnerPath,
  filename: sonnerPath,
  loaded: true,
  exports: {
    toast: {
      error: (message: string) => { toastErrors.push(message); },
      success: () => {},
    },
  },
} as never;

// The page header drags in the sidebar context, which has nothing to do with the
// 文档知识 entry under test.
const headerPath = require.resolve("../../../components/layout/header");
require.cache[headerPath] = {
  id: headerPath,
  filename: headerPath,
  loaded: true,
  exports: { Header: () => <div data-testid="header-stub" /> },
} as never;

// Next handles CSS imports; the plain tsx runner must not try to parse one.
const cssPath = require.resolve("./library.css");
require.cache[cssPath] = { id: cssPath, filename: cssPath, loaded: true, exports: {} } as never;

// ── backend stand-in ──────────────────────────────────────────────────
type Refs = {
  document_knowledge_count: number;
  document_knowledge_document_id: string | null;
  document_knowledge_relationship_status: string | null;
  document_knowledge_run_id: string | null;
  document_knowledge_run_state: string | null;
};

const UNLINKED: Refs = {
  document_knowledge_count: 0,
  document_knowledge_document_id: null,
  document_knowledge_relationship_status: "unlinked",
  document_knowledge_run_id: null,
  document_knowledge_run_state: null,
};

const NO_RUN_ARTIFACT: Refs = {
  document_knowledge_count: 1,
  document_knowledge_document_id: "doc-1",
  document_knowledge_relationship_status: "recoverable_run",
  document_knowledge_run_id: null,
  document_knowledge_run_state: "no_run_artifact",
};

let currentRefs: Refs = UNLINKED;
const intakeCalls: { url: string; body: Record<string, unknown> }[] = [];
let chatFailureStatus: number | null = null;
let chatCalls = 0;
/** Held open so the in-flight window can be observed before the reply lands. */
let releaseIntake: (() => void) | null = null;
/** What the backend returns when recovery lands on the original document. */
const RECOVERED_RESPONSE = {
  document_id: "doc-1",
  run_id: null,
  stage: "queued",
  next_action: "open_document",
  reused_existing_document: true,
  recovery_action: "created_orphan_recovery_run",
};
let intakeResponse: Record<string, unknown> = { ...RECOVERED_RESPONSE };

const libraryFile = {
  file_id: "file-1",
  original_name: "guideline.pdf",
  file_size_bytes: 100,
  visibility_scope: "user",
  owner_user_id: "owner-1",
  folder_id: null,
  source_channel: "library_upload",
  lifecycle_status: "active",
  created_at: "2026-08-01T00:00:00Z",
  doc_id: "kb-1",
  doc_type: null,
  parse_status: "success",
  index_status: "success",
  is_searchable: true,
  availability_state: "ready",
  graph_status: null,
  stored_file_exists: true,
  document_source_qa_summary: { state: "available", limitations: [], reason: null },
};

// Identity card of file-1, served once per selection and updated by POSTs.
const identityCard = {
  schema_version: 1, source_snapshot: { parse_run_id: "p" },
  proposed_changes: { doc_type: "guideline", version_label: null, effective_date: null },
  publication_year: null, publisher: null, authority_level: "unknown",
  applicable_departments: [], diseases: [], drugs: [], product: {}, issues: [], sections: [], provenance: {},
};
let identityView: Record<string, unknown> = {
  doc_id: "kb-1", revision: 1, state: "pending", source_snapshot: { parse_run_id: "p" },
  card: null, draft: identityCard, formal: identityCard.proposed_changes,
  confirmed_by: null, confirmed_at: null, document_family_key: "family-1", source_version_state: "current",
  replaced_by_doc_id: null, replacement_target_doc_id: null, default_retrieval_excluded: false,
  events: [], preferences: { revision: 0, products: {} },
};
const identityPosts: Record<string, unknown>[] = [];
let detailFetches = 0;
const referenceDetailRequests: URL[] = [];
const referenceIdentityRequests: {url: URL; cache?: RequestCache}[] = [];
const recognizedRequests: {url: URL; cache?: RequestCache}[] = [];
const originalRequests: {url: URL; cache?: RequestCache}[] = [];
let qualityScenario = false;
let ocrScenario = false;
let qualityReviewed = false;
let qualityDetailFetches = 0;
let releaseOldQualityDetail: (() => void) | null = null;
function qualitySummary() {
  return { state: qualityReviewed ? "reviewed_with_limits" : "needs_attention", fingerprint: "a".repeat(64),
    can_mark_reviewed: !qualityReviewed, reviewed_at: qualityReviewed ? "2026-11-18" : null,
    issues: [{code:"table_structure",title:"表格行列待核对",description:"请对照原件核对",action:"content",reviewable:true}] };
}

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    const ok = (data: unknown) => ({
      ok: true,
      status: 200,
      json: async () => ({ success: true, data, error: null }),
    }) as unknown as Response;

    if (url.includes("/library-files/")) {
      intakeCalls.push({ url, body: JSON.parse(String(init?.body || "{}")) });
      await new Promise<void>((resolve) => { releaseIntake = resolve; });
      return ok(intakeResponse);
    }
    if (url.endsWith("/library/files/file-1/chat-session")) {
      chatCalls += 1;
      if (chatFailureStatus !== null) {
        const detail = chatFailureStatus === 403
          ? "DOCUMENT_SOURCE_QA_FORBIDDEN"
          : chatFailureStatus === 404
            ? "FILE_NOT_FOUND"
            : "DOCUMENT_SOURCE_QA_NOT_READY";
        return {
          ok: false,
          status: chatFailureStatus,
          statusText: "request failed",
          json: async () => ({ detail }),
        } as unknown as Response;
      }
      return ok({ session_id: "source-chat-1" });
    }
    if (url.includes("/references")) {
      return ok({ file_id: "file-1", skill_count: 0, chat_count: 0, review_count: 0, ...currentRefs });
    }
    if (url.includes("/library/files/file-1/identity")) {
      const request = new URL(url);
      if (request.searchParams.has("reference_source")) referenceIdentityRequests.push({url: request, cache: init?.cache});
      if (init?.method === "POST") {
        identityPosts.push(JSON.parse(String(init.body)));
        identityView = { ...identityView, revision: Number(identityView.revision) + 1 };
      }
      return ok(identityView);
    }
    if (url.endsWith('/library/files/file-1/quality-review')) {
      qualityReviewed = true;
      return ok(qualitySummary());
    }
    if (/\/library\/files\/file-1\/(parsed-content|document-structure)\?/.test(url)) {
      recognizedRequests.push({url: new URL(url), cache: init?.cache});
      return new Response(JSON.stringify({detail: "FILE_NOT_FOUND"}), {
        status: 404, headers: {"Content-Type": "application/json"},
      });
    }
    if (url.includes("/library/files/file-1/download")) {
      originalRequests.push({url: new URL(url), cache: init?.cache});
      return new Response(JSON.stringify({detail: "FILE_NOT_FOUND"}), {
        status: 404, headers: {"Content-Type": "application/json"},
      });
    }
    const detail = url.match(/\/library\/files\/(file-\d+)(\?|$)/);
    if (detail) {
      if (detail[1] === "file-1") detailFetches += 1;
      const request = new URL(url);
      if (request.searchParams.has("reference_source")) referenceDetailRequests.push(request);
      if (ocrScenario && detail[1] === "file-1") {
        return ok({ ...libraryFile, index_status:"failed", availability_state:"failed", is_searchable:false,
          document_source_qa_summary: undefined,
          ingest_warning_codes:["ocr_quality_rejected"],
          document_quality:{ state:"needs_attention", fingerprint:"ocr-rejected", can_mark_reviewed:false,
            issues:[{code:"ocr_quality_rejected", title:"识别结果有严重错误",
              description:"原件可能模糊、过密或倾斜，请上传清晰的扫描件或电子版。",
              action:"upload_clear_copy", reviewable:false, pages:[2]}] } });
      }
      if (qualityScenario && detail[1] === 'file-1') {
        qualityDetailFetches += 1;
        const captured = { ...libraryFile, original_name: qualityReviewed ? 'after-review.pdf' : 'before-review.pdf', document_quality: qualitySummary() };
        if (qualityDetailFetches === 2) {
          await new Promise<void>(resolve => { releaseOldQualityDetail = resolve; });
        }
        return ok(captured);
      }
      return ok(
        detail[1] === "file-1"
          ? libraryFile
          : { ...libraryFile, file_id: detail[1], original_name: `${detail[1]}.pdf` },
      );
    }
    if (url.endsWith("/library/duplicates")) {
      duplicateRequests += 1;
      return ok({ groups: [], total_groups: 0, total_files: 0, total_duplicate_extras: 0 });
    }
    if (url.includes("/library/files")) { fileListQueries.push(url); return ok({ items: [], total: 0, page: 1, page_size: 20 }); }
    if (url.includes("/library/folders")) return ok({ folders: [] });
    return ok({});
  },
  configurable: true,
});

async function run() {
  const { act, cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { default: LibraryPage } = await import("./page");

  // A real member on 我的文件 still has both actions after their move into 更多.
  {
    const previousSearchParams = searchParamString;
    searchParamString = "category=my_files";
    role = "member";
    const view = render(<LibraryPage />);
    fireEvent.keyDown(view.getByRole("button", { name: "更多" }), { key: "ArrowDown" });
    const approval = await view.findByRole("menuitem", { name: "资料上传审批" });
    assert.equal(approval.getAttribute("href"), "/kb-submissions");
    fireEvent.click(view.getByRole("menuitem", { name: "查找重复文件" }));
    await view.findByTestId("duplicate-file-manager-dialog");
    await view.findByText("当前没有需要处理的重复文件");
    assert.equal(duplicateRequests, 1);
    cleanup();
    searchParamString = previousSearchParams;
    role = "admin";
  }

  {
    const previousSearchParams = searchParamString;
    searchParamString = "category=my_files&file_id=file-1";
    role = "member";
    ocrScenario = true;
    const view = render(<LibraryPage />);
    const upload = await view.findByRole("button", { name: "上传清晰件" });
    assert.ok(view.getByText("第 2 页识别内容不可靠。"));
    assert.equal(view.queryByTestId("file-detail-reprocess-primary"), null);
    fireEvent.click(upload);
    await view.findByRole("heading", { name: "上传文件" });
    assert.ok(view.getByRole("button", { name: "选择文件" }));
    assert.equal(view.queryByTestId("library-file-detail-drawer"), null);
    cleanup();
    ocrScenario = false;
    role = "admin";
    searchParamString = previousSearchParams;
  }

  /** 按目标整理 and its recovery live in the detail's ⋯ menu: open it when closed. */
  function menuAction(view: ReturnType<typeof render>) {
    if (!dom.window.document.querySelector('[data-testid="document-knowledge-action"]')) {
      const trigger = view.queryByRole("button", { name: "更多操作" });
      if (trigger) fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
    }
    return view.getByTestId("document-knowledge-action");
  }
  const isDisabled = (el: HTMLElement) => el.getAttribute("aria-disabled") === "true" || el.hasAttribute("data-disabled");

  async function mount(refs: Refs) {
    currentRefs = refs;
    intakeCalls.length = 0;
    routerPushes.length = 0;
    releaseIntake = null;
    intakeResponse = { ...RECOVERED_RESPONSE };
    chatFailureStatus = null;
    chatCalls = 0;
    toastErrors.length = 0;
    const view = render(<LibraryPage />);
    assert.equal(view.queryByTestId("library-knowledge-query-action"), null);
    await waitFor(() => assert.ok(fileListQueries.some(url => new URL(url).searchParams.get("folder_id") === "synthetic-folder")));
    await waitFor(() => assert.ok(menuAction(view)));
    return view;
  }

  const dialogOpen = () =>
    dom.window.document.querySelector('[data-testid="library-document-organization-dialog"]');

  // ── 1. unlinked：点击打开资料库专用表单，且此时还没有任何请求 ────────
  {
    const view = await mount(UNLINKED);
    const action = view.getByTestId("document-knowledge-action");
    assert.match(action.textContent || "", /开始文档整理/);
    assert.equal(action.getAttribute("data-action-kind"), "create");
    fireEvent.click(action);
    await waitFor(() => assert.ok(dialogOpen()));
    assert.equal(intakeCalls.length, 0, "opening a form must not commit anything");
    // It is the compact 资料库 form, not the upload intake dialog.
    const text = dialogOpen()?.textContent || "";
    assert.match(text, /文档标题/);
    assert.match(text, /来源机构/);
    for (const gone of ["文档类型", "许可范围", "高级设置", "解析方式"]) {
      assert.doesNotMatch(text, new RegExp(gone), `${gone} must not reappear through the page`);
    }

    // Submitting creates the document and keeps the way back to the file it was
    // started from — without that, 返回资料库 lands on an unfiltered list.
    const labels = Array.from(dom.window.document.querySelectorAll("label[for]")) as HTMLLabelElement[];
    fireEvent.change(dom.window.document.getElementById(labels[1].htmlFor)!, { target: { value: "中华医学会" } });
    intakeResponse = {
      document_id: "doc-new",
      run_id: null,
      stage: "queued",
      next_action: "open_document",
      reused_existing_document: false,
    };
    await act(async () => {
      fireEvent.click(view.getByTestId("library-document-organization-submit"));
      await Promise.resolve();
    });
    await act(async () => {
      releaseIntake?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => assert.equal(routerPushes.length, 1));
    assert.equal(
      routerPushes[0],
      "/document-distillation/documents/doc-new?entry=library&library_file_id=file-1",
    );
    assert.equal(intakeCalls.length, 1);
    assert.equal(intakeCalls[0].body.source_title, "guideline");
    assert.equal(intakeCalls[0].body.source_authority, "中华医学会");
    cleanup();
  }

  // ── 2. no_run_artifact：不弹表单，直接 file-scoped 恢复；双击只发一次 ──
  {
    const view = await mount(NO_RUN_ARTIFACT);
    const action = view.getByTestId("document-knowledge-action");
    assert.match(action.textContent || "", /恢复文档知识处理/);
    assert.equal(action.getAttribute("data-action-kind"), "recover");

    await act(async () => {
      fireEvent.click(action);
      fireEvent.click(action);
      await Promise.resolve();
    });
    assert.equal(dialogOpen(), null, "recovery is not a creation and must not ask for metadata");
    assert.equal(intakeCalls.length, 1, "a fast double click must produce exactly one recovery request");
    assert.match(intakeCalls[0].url, /\/document-distillation\/library-files\/file-1\/intake$/);
    // The recovery branch writes neither of these; they exist only because the
    // request DTO still requires them, and they cannot move an exactly-bound
    // file onto another document.
    assert.deepEqual(intakeCalls[0].body, {
      source_title: "guideline.pdf",
      source_authority: "unknown",
      source_doc_type: "other",
      source_clearance: "local_only",
      parse_strategy: "fast",
      ocr_transmission_authorized: false,
    });
    await waitFor(() =>
      assert.equal(
        isDisabled(menuAction(view)),
        true,
        "the action must go busy for this file while its recovery is in flight",
      ),
    );
    assert.equal(routerPushes.length, 0, "nothing may navigate before the response is verified");

    await act(async () => {
      releaseIntake?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => assert.equal(routerPushes.length, 1));
    assert.equal(
      routerPushes[0],
      "/document-distillation/documents/doc-1?entry=library&library_file_id=file-1",
      "recovery lands on the original document, and keeps the way back to 资料库",
    );
    cleanup();
  }

  // ── 3. 恢复没有落回原文档：不导航，留下可读错误 ──────────────────────
  for (const bad of [
    { ...RECOVERED_RESPONSE, document_id: "doc-2" },
    { ...RECOVERED_RESPONSE, reused_existing_document: false },
  ]) {
    const view = await mount(NO_RUN_ARTIFACT);
    intakeResponse = bad;
    await act(async () => {
      fireEvent.click(view.getByTestId("document-knowledge-action"));
      await Promise.resolve();
    });
    await act(async () => {
      releaseIntake?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => assert.ok(view.getByTestId("document-source-recovery-error")));
    assert.equal(routerPushes.length, 0, JSON.stringify(bad));
    assert.match(
      view.getByTestId("document-source-recovery-error").textContent || "",
      /恢复没有落回原来的文档知识/,
      "a creation dressed as a recovery must be reported, not followed",
    );
    // The failure stays on the page instead of a toast that disappears.
    assert.equal(
      isDisabled(menuAction(view)),
      false,
      "the failed attempt releases the action again",
    );
    cleanup();
  }

  // ── 4. 响应在用户离开后才回来：可以完成，但不能把当前视图带走 ────────
  //
  // The close and the response settle in one window: the recovery is released
  // right behind the close, on the same microtask queue, so what the guard is
  // judged against is the selection that was already committed when the reply
  // arrived — asserted here as the detail being gone from the DOM before the
  // reply is let through.
  {
    const view = await mount(NO_RUN_ARTIFACT);
    await act(async () => {
      fireEvent.click(view.getByTestId("document-knowledge-action"));
      await Promise.resolve();
    });
    assert.equal(intakeCalls.length, 1);
    // The whole window is inside `act`, including the recovery's own `finally`
    // state update: leaving that update outside act is what produced the
    // "not wrapped in act" warning, and swallowing the warning instead of the
    // update would be hiding a real unflushed render.
    fireEvent.click(view.getByRole("button", { name: "关闭" }));
    // The close is already committed — the detail is gone from the DOM — so the
    // reply is about to land against the current selection, not a stale one.
    assert.equal(view.queryByTestId("document-knowledge-action"), null);
    // Only the reply is wrapped: the recovery's own `finally` updates state, and
    // leaving that render unflushed is what produced the act warning.
    await act(async () => {
      releaseIntake?.();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    assert.equal(routerPushes.length, 0, "a stale response must not navigate the view the user moved to");
    cleanup();
  }

  // ── 5. 等待中的恢复只占用它自己的文件 ───────────────────────────────
  //
  // A single global "recovering" flag would leave the *other* file's button dead
  // on click while the first request is still open — a silent no-op is worse
  // than the duplicate it was meant to prevent.
  {
    searchParamString = "category=my_files&file_id=file-1";
    const view = await mount(NO_RUN_ARTIFACT);
    await act(async () => {
      fireEvent.click(view.getByTestId("document-knowledge-action"));
      await Promise.resolve();
    });
    const releaseFirst = releaseIntake;
    assert.equal(intakeCalls.length, 1);

    // Switch to another file while the first recovery is still open.
    searchParamString = "category=my_files&file_id=file-2";
    view.rerender(<LibraryPage />);
    await waitFor(() => {
      const action = menuAction(view);
      assert.equal(isDisabled(action), false, "the new file starts with no pending window of its own");
    });
    await act(async () => {
      fireEvent.click(view.getByTestId("document-knowledge-action"));
      await Promise.resolve();
    });
    assert.equal(intakeCalls.length, 2, "another file's recovery must not be swallowed");
    assert.match(intakeCalls[1].url, /\/library-files\/file-2\/intake$/);

    // The first response still lands, and still may not navigate anywhere.
    await act(async () => {
      releaseFirst?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    assert.equal(routerPushes.length, 0, "the file the user left must not pull the view back");
    searchParamString = "category=my_files&file_id=file-1";
    cleanup();
  }

  // ── 6. 身份未证明：既不创建也不恢复 ─────────────────────────────────
  for (const status of ["identity_only_orphan", "identity_unproven", "ambiguous"]) {
    const view = await mount({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: status,
      document_knowledge_run_id: null,
      document_knowledge_run_state: status === "ambiguous" ? "binding_drift" : null,
    });
    fireEvent.click(view.getByTestId("document-knowledge-action"));
    await waitFor(() => assert.equal(routerPushes.length, 1));
    assert.equal(routerPushes[0], "/document-distillation", status);
    assert.equal(intakeCalls.length, 0, `${status} must not create or recover anything`);
    assert.equal(dialogOpen(), null, status);
    cleanup();
  }

  // ── 7. terminal failure：打开原文档读原因，不提交任何恢复 ────────────
  {
    const view = await mount({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "recoverable_run",
      document_knowledge_run_id: "run-1",
      document_knowledge_run_state: "terminal_not_recoverable",
    });
    fireEvent.click(view.getByTestId("document-knowledge-action"));
    await waitFor(() => assert.equal(routerPushes.length, 1));
    assert.equal(routerPushes[0], "/document-distillation/documents/doc-1?entry=library&library_file_id=file-1");
    assert.equal(intakeCalls.length, 0);
    cleanup();
  }

  // ── 8. retryable run：仍走 document-scoped retry，不改成 file-scoped ──
  {
    const view = await mount({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "recoverable_run",
      document_knowledge_run_id: "run-1",
      document_knowledge_run_state: "prepared_no_job",
    });
    await act(async () => {
      fireEvent.click(view.getByTestId("document-knowledge-action"));
      await Promise.resolve();
    });
    await waitFor(() => assert.ok(view.getByTestId("document-source-run-pending")));
    assert.equal(intakeCalls.length, 0, "an exact retryable run must not be recovered through file intake");
    assert.equal(routerPushes.length, 0, "the retry waits in place; it does not navigate");
    cleanup();
  }

  // ── 9. 原文问答失败只显示管理员可理解的状态，不泄漏内部错误码 ─────
  for (const [status, expected] of [
    [403, "文档权限或状态已经变化，请重新从资料库打开。"],
    [404, "文件已不存在或已移出当前资料库，请刷新后重试。"],
    [409, "文档状态刚刚发生变化，请刷新后重试。"],
  ] as const) {
    const view = await mount(UNLINKED);
    chatFailureStatus = status;
    await act(async () => {
      fireEvent.click(view.getByTestId("library-document-ask-primary"));
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => assert.equal(toastErrors.length, 1));
    assert.equal(chatCalls, 1);
    assert.equal(toastErrors[0], expected);
    assert.doesNotMatch(toastErrors[0], /[A-Z_]{4,}/, "internal error codes must stay server-side");
    cleanup();
  }

  // ── 10. 校对身份保存后：刷新列表和详情，但详情不关 ────────────────────
  {
    const view = await mount(UNLINKED);
    await waitFor(() => assert.match(view.getByTestId("file-detail-identity-entry").textContent || "", /待核对/));
    fireEvent.click(view.getByTestId("file-detail-identity-entry"));
    await waitFor(() => assert.ok(view.getByLabelText("核对说明")));
    fireEvent.change(view.getByLabelText("核对说明"), { target: { value: "逐项对照原文" } });
    const detailsBefore = detailFetches;
    const listsBefore = fileListQueries.length;
    await act(async () => {
      fireEvent.click(view.getByRole("button", { name: "保存草稿" }));
      await Promise.resolve();
    });
    await waitFor(() => assert.equal(identityPosts.length, 1));
    await waitFor(() => assert.ok(detailFetches > detailsBefore, "the selected file's detail is re-read"));
    await waitFor(() => assert.ok(fileListQueries.length > listsBefore, "the list is refreshed"));
    assert.equal(view.getByTestId("library-file-detail-drawer").getAttribute("data-state"), "open", "saving keeps the file detail below the identity modal");
    assert.ok(view.getByTestId("document-identity-drawer"), "and keep the admin on the same drawer");
    cleanup();
  }

  // An old same-file hydration response must not overwrite a newer saved review.
  {
    qualityScenario = true; qualityReviewed = false; qualityDetailFetches = 0;
    const view = await mount(UNLINKED);
    await waitFor(() => assert.ok(releaseOldQualityDetail));
    fireEvent.click(view.getByRole('button', {name:'标记已核对'}));
    fireEvent.click(view.getByRole('button', {name:'确认已核对'}));
    await waitFor(() => assert.match(view.getByTestId('library-document-quality').textContent || '', /已核对，仍有限制/));
    await waitFor(() => assert.ok(view.getByTitle('after-review.pdf')));
    await act(async () => { releaseOldQualityDetail!(); await Promise.resolve(); });
    assert.match(view.getByTestId('library-document-quality').textContent || '', /已核对，仍有限制/);
    assert.equal(view.queryByRole('button', {name:'标记已核对'}), null);
    assert.ok(view.getByTitle('after-review.pdf'), 'late hydration cannot overwrite newer same-file details');
    cleanup(); qualityScenario = false;
  }

  {
    const previousSearchParams = searchParamString;
    searchParamString = "file_id=file-1&reference_source=1";
    role = "member";
    originalRequests.length = 0;
    const view = render(<LibraryPage />);
    await waitFor(() => assert.equal(referenceDetailRequests.length, 2));
    await waitFor(() => assert.deepEqual(referenceIdentityRequests.map(({url, cache}) =>
      [url.searchParams.get("reference_source"), cache]), [["true", "no-store"]]));
    fireEvent.keyDown(await view.findByRole("button", {name: "更多操作"}), {key: "ArrowDown"});
    fireEvent.click(await view.findByRole("menuitem", {name: "下载原文件"}));
    fireEvent.click(view.getByRole("button", {name: "预览"}));
    await waitFor(() => assert.equal(originalRequests.length, 2));
    assert.deepEqual(originalRequests.map(({url, cache}) =>
      [url.searchParams.get("reference_source"), url.searchParams.get("inline"), cache]),
    [["true", null, "no-store"], ["true", "1", "no-store"]]);
    fireEvent.click(view.getByRole("button", {name: "关闭"}));
    fireEvent.click(await view.findByRole("button", {name: "查看识别内容"}));
    await waitFor(() => assert.equal(recognizedRequests.length, 2));
    assert.deepEqual(recognizedRequests.map(({url, cache}) =>
      [url.pathname.split("/").at(-1), url.searchParams.get("reference_source"), cache]).sort(),
    [["document-structure", "true", "no-store"], ["parsed-content", "true", "no-store"]]);
    await view.findByText("识别内容暂时无法加载，请重试。");

    cleanup();
    searchParamString = previousSearchParams;
    role = "admin";
  }

  {
    const previousSearchParams = searchParamString;
    searchParamString = "category=my_files&file_id=file-1&reference_source=1";
    const view = render(<LibraryPage />);
    fireEvent.keyDown(await view.findByRole("button", {name: "更多操作"}), {key: "ArrowDown"});
    await view.findByRole("menuitem", {name: "下载原文件"});
    assert.equal(view.queryByTestId("document-knowledge-action"), null);
    assert.equal(view.queryByTestId("document-knowledge-new-target"), null);
    cleanup();
    searchParamString = previousSearchParams;
  }

  // 关闭文件后经同页深链打开另一份，再后退到无 file_id 的地址：详情要跟着关掉，
  // 只有 replaceState 自己引起的那一次同步可以跳过。
  {
    const previousSearchParams = searchParamString;
    searchParamString = "category=my_files&file_id=file-1";
    const view = render(<LibraryPage />);
    await view.findByRole("button", {name: "更多操作"});
    fireEvent.keyDown(view.getByTestId("library-file-detail-drawer"), {key: "Escape"});
    await waitFor(() => assert.equal(view.queryByRole("button", {name: "更多操作"}), null));
    const written = new URLSearchParams(window.location.search).toString();
    assert.equal(written, "category=my_files");
    searchParamString = written;  // Next 把 replaceState 同步进 useSearchParams
    view.rerender(<LibraryPage />);
    searchParamString = "category=my_files&file_id=file-2";
    view.rerender(<LibraryPage />);
    await view.findByTitle("file-2.pdf");
    searchParamString = written;  // 后退
    view.rerender(<LibraryPage />);
    await waitFor(() => assert.equal(view.queryByRole("button", {name: "更多操作"}), null,
      "back to the address without file_id must close the file opened by the deep link"));
    cleanup();
    searchParamString = previousSearchParams;
  }

  console.log("Library document-knowledge entry DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
