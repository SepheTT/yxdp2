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
let searchParamString = "category=my_files&file_id=file-1&folder_id=synthetic-folder";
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
  exports: { useAuth: () => ({ user: { role: "admin", user_id: "owner-1" } }) },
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

// 2026-09-29：知识库页的顶栏已删（用户口径"知识库页面头部栏去掉"），改成在页面里
// 渲染 ProductMobileNavTrigger 补手机端导航入口 —— 它内部是 SidebarTrigger，同样要求
// SidebarProvider，所以这里跟上面那个 header 桩一样把它打掉（这一页的文档知识入口与
// 侧边栏上下文无关）。顶栏模块的桩保留：页面仍可能间接用到，删掉反而容易在下一次改动里踩坑。
const mobileTriggerPath = require.resolve("../../../components/layout/product-mobile-nav-trigger");
require.cache[mobileTriggerPath] = {
  id: mobileTriggerPath,
  filename: mobileTriggerPath,
  loaded: true,
  exports: { ProductMobileNavTrigger: () => <div data-testid="mobile-nav-trigger-stub" /> },
} as never;

// Next handles CSS imports; the plain tsx runner must not try to parse one.
const cssPath = require.resolve("./library.css");
require.cache[cssPath] = { id: cssPath, filename: cssPath, loaded: true, exports: {} } as never;

// 切片预览面板与这个测试无关，但它一挂载就 `import("react-pdf")`，而 pdfjs 在**模块求值**时
// 就 `new DOMMatrix()` —— jsdom 里没有，整份测试会炸在这里（本轮同步后发现）。
// 注意别去挡 "react-pdf" 本身：那条是动态 import，不走 require.cache；直接挡面板这个模块边界
// （页面是静态 import 它），与 DocumentSourceWorkspace.dom.test.tsx 挡 SourcePdfCanvas 同一思路。
const panelPath = require.resolve("../../../components/library/LibrarySlicePreviewPanel");
require.cache[panelPath] = {
  id: panelPath,
  filename: panelPath,
  loaded: true,
  exports: { LibrarySlicePreviewPanel: () => null },
} as never;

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
    const detail = url.match(/\/library\/files\/(file-\d+)(\?|$)/);
    if (detail) {
      return ok(
        detail[1] === "file-1"
          ? libraryFile
          : { ...libraryFile, file_id: detail[1], original_name: `${detail[1]}.pdf` },
      );
    }
    // 列表返回两行：本地布局没有常驻的「文件详情」右栏，必须点行尾 ⋮ 才能打开面板，
    // 所以桩要给出行（上游这份测试原来返回空列表，那是配它自己的常驻右栏用的）；
    // file-2 是第 5 段「切文件」场景要用的。
    if (url.includes("/library/files")) {
      fileListQueries.push(url);
      return ok({
        items: [
          { ...libraryFile, file_id: "file-1", original_name: "guideline.pdf" },
          { ...libraryFile, file_id: "file-2", original_name: "file-2.pdf" },
        ],
        total: 2,
        page: 1,
        page_size: 20,
      });
    }
    if (url.includes("/library/folders")) return ok({ folders: [] });
    return ok({});
  },
  configurable: true,
});

async function run() {
  const { act, cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { default: LibraryPage } = await import("./page");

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
    await waitFor(() => assert.ok(fileListQueries.some(url => new URL(url).searchParams.get("folder_id") === "synthetic-folder")));
    await openDetail(view, "file-1", "guideline.pdf");
    return view;
  }

  /**
   * 本地布局入口（用户口径 2026-09-29："文件详情模块儿隐藏掉"）：桌面右栏那一栏已经删掉，
   * 「文件详情」只能从行尾 ⋮ →「文件详情」打开。上游这份测试默认它常驻，所以这里按本地入口
   * 显式打开一次，再等 document-knowledge-action（它就在 FileDetailPanel 里）。
   */
  async function openDetail(
    view: Awaited<ReturnType<typeof render>>,
    fileId: string,
    name: string,
  ) {
    await waitFor(() => assert.ok(view.getByTestId(`library-file-row-${fileId}`)));
    const trigger = view.getByLabelText(`操作 ${name}`);
    fireEvent.pointerDown(trigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
    fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
    await waitFor(() => assert.ok(view.getByTestId("library-file-action-detail")));
    fireEvent.click(view.getByTestId("library-file-action-detail"));
    await waitFor(() => assert.ok(view.getByTestId("document-knowledge-action")));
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
        (view.getByTestId("document-knowledge-action") as HTMLButtonElement).disabled,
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
      (view.getByTestId("document-knowledge-action") as HTMLButtonElement).disabled,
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
    fireEvent.click(view.getByLabelText("关闭详情"));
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
    // 本地入口：切文件后面板不会自己跟着走（没有常驻右栏），按本地流程重新打开一次。
    await openDetail(view, "file-2", "file-2.pdf");
    await waitFor(() => {
      const action = view.getByTestId("document-knowledge-action") as HTMLButtonElement;
      assert.equal(action.disabled, false, "the new file starts with no pending window of its own");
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

  // ── 5b. 换文件之后，上一份文件的「文件详情」面板必须自己关掉 ──────────
  //
  // 面板是模态的，里面装的是上一份文件的解析内容；文件换了（file_id 变了）还留着它，
  // 就会出现"地址栏/列表已经是 B 文件、面板里还是 A 文件"的错位（2026-10-12 用户反馈）。
  {
    searchParamString = "category=my_files&file_id=file-1&folder_id=synthetic-folder";
    const view = await mount(NO_RUN_ARTIFACT);
    await waitFor(() => assert.ok(view.getByTestId("document-knowledge-action")));

    searchParamString = "category=my_files&file_id=file-2&folder_id=synthetic-folder";
    view.rerender(<LibraryPage />);
    await waitFor(() =>
      assert.equal(
        view.queryByTestId("document-knowledge-action"),
        null,
        "换了文件之后，上一份文件的「文件详情」面板必须自己关掉",
      ),
    );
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

  console.log("Library document-knowledge entry DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
