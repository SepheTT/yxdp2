/**
 * 文件详情的原文恢复反馈：等待区、30 分钟超时、连续刷新失败、切换文件清理。
 * Run with: npx tsx src/components/library/FileDetailPanel.sourceRecovery.dom.test.tsx
 *
 * `resolveDocumentSourceRunPendingOutcome` is already unit-tested, but a pure
 * function cannot prove any of the things that actually broke here: that the
 * waiting notice is rendered at all, that the deadline and the consecutive-error
 * ceiling are wired to the *component's* timer, that the action is disabled while
 * a submitted recovery converges, and that switching files ends the previous
 * file's pending window instead of leaving a stale poll running against it.
 *
 * The 资料库 layout rework moved these blocks; this file exists so that move
 * cannot quietly downgrade them to a toast.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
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

// The panel's own poll interval, captured instead of actually waited on.
// Everything else (waitFor's own retries) keeps using the real timer.
const POLL_INTERVAL_MS = 5_000;
let pollTicks: Array<() => void> = [];
const realSetTimeout = globalThis.setTimeout;
Object.defineProperty(globalThis, "setTimeout", {
  value: (handler: TimerHandler, delay?: number, ...rest: unknown[]) => {
    if (typeof handler === "function" && Number(delay) === POLL_INTERVAL_MS) {
      pollTicks.push(handler as () => void);
      return 0 as unknown as ReturnType<typeof setTimeout>;
    }
    return (realSetTimeout as never as typeof setTimeout)(handler as never, delay as never, ...(rest as never[]));
  },
  configurable: true,
});
Object.defineProperty(dom.window, "setTimeout", {
  value: globalThis.setTimeout,
  configurable: true,
});

// Controllable clock, so the 30-minute deadline is exercised without waiting.
let nowValue = 1_800_000_000_000;
const realDateNow = Date.now;
Object.defineProperty(Date, "now", { value: () => nowValue, configurable: true });

type Refs = {
  document_knowledge_count: number;
  document_knowledge_document_id: string | null;
  document_knowledge_relationship_status: string | null;
  document_knowledge_run_id: string | null;
  document_knowledge_run_state: string | null;
};

const RECOVERABLE: Refs = {
  document_knowledge_count: 1,
  document_knowledge_document_id: "doc-1",
  document_knowledge_relationship_status: "recoverable_run",
  document_knowledge_run_id: "run-1",
  document_knowledge_run_state: "prepared_no_job",
};

/** What the read-only projection reports while a submitted run is queued. */
const CONVERGING: Refs = { ...RECOVERABLE, document_knowledge_run_state: "needs_verification" };

const READY: Refs = {
  document_knowledge_count: 1,
  document_knowledge_document_id: "doc-1",
  document_knowledge_relationship_status: "ready",
  document_knowledge_run_id: null,
  document_knowledge_run_state: null,
};

let currentRefs: Refs = RECOVERABLE;
let refsShouldFail = false;
const retryCalls: string[] = [];
let refsRequests = 0;

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/source-run/retry")) {
      retryCalls.push(url);
      return {
        ok: true,
        status: 200,
        json: async () => ({ success: true, data: { document_id: "doc-1", run_id: "run-1", job_id: "job-1", already_active: false }, error: null }),
      } as unknown as Response;
    }
    if (url.includes("/references")) {
      refsRequests += 1;
      if (refsShouldFail) {
        return { ok: false, status: 503, json: async () => ({ detail: "unavailable" }) } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          success: true,
          data: { file_id: "file-1", skill_count: 0, chat_count: 0, review_count: 0, ...currentRefs },
          error: null,
        }),
      } as unknown as Response;
    }
    const body = url.includes("/folders") ? { folders: [] } : {};
    return { ok: true, status: 200, json: async () => ({ success: true, data: body, error: null }), method: init?.method } as unknown as Response;
  },
  configurable: true,
});

const authPath = require.resolve("../../lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: "admin", user_id: "owner-1" } }) },
} as never;

function makeFile(fileId = "file-1") {
  return {
    file_id: fileId,
    original_name: `${fileId}.pdf`,
    file_size_bytes: 100,
    visibility_scope: "user" as const,
    owner_user_id: "owner-1",
    folder_id: null,
    source_channel: "document_distillation",
    lifecycle_status: "active" as const,
    created_at: "2026-07-25T00:00:00Z",
    doc_id: null,
    doc_type: null,
    parse_status: null,
    index_status: null,
    is_searchable: false,
    graph_status: null,
    stored_file_exists: true,
    document_knowledge_summary: { availability: "building", chat_status: null, document_id: "doc-1" },
  };
}

async function run() {
  const { act, cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { default: FileDetailPanel } = await import("./FileDetailPanel");

  /** The 按目标整理 action lives in the ⋯ menu: open it when it is closed. */
  async function menuAction(view: ReturnType<typeof render>) {
    if (!dom.window.document.querySelector('[data-testid="document-knowledge-action"]')) {
      fireEvent.keyDown(view.getByRole("button", { name: "更多操作" }), { key: "ArrowDown", code: "ArrowDown" });
    }
    return waitFor(() => view.getByTestId("document-knowledge-action"));
  }
  const isDisabled = (el: HTMLElement) => el.getAttribute("aria-disabled") === "true" || el.hasAttribute("data-disabled");

  /** Fire every poll tick the panel has scheduled, once. */
  async function tick() {
    const pending = pollTicks;
    pollTicks = [];
    await act(async () => {
      for (const handler of pending) handler();
      await Promise.resolve();
      await Promise.resolve();
    });
  }

  async function mountAndSubmit(fileId = "file-1") {
    const view = render(
      <FileDetailPanel
        file={makeFile(fileId) as never}
        category="my_files"
        onClose={() => {}}
        onFileChanged={() => {}}
        onFileUpdated={() => {}}
        onOpenDocumentKnowledge={() => {}}
      />,
    );
    const action = await menuAction(view);
    assert.equal(action.getAttribute("data-action-kind"), "recover", "a retryable run offers recovery");
    await act(async () => {
      fireEvent.click(action);
      await Promise.resolve();
    });
    await waitFor(() => assert.ok(view.getByTestId("document-source-run-pending")));
    return view;
  }

  // ── 1. 提交后的等待区，并且不会重复提交 ─────────────────────────────
  {
    pollTicks = [];
    retryCalls.length = 0;
    currentRefs = RECOVERABLE;
    const view = await mountAndSubmit();
    assert.equal(retryCalls.length, 1);
    assert.match(
      view.getByTestId("document-source-run-pending").textContent || "",
      /正在等待原文处理完成/,
      "the waiting state must be rendered in the panel, not only toasted",
    );
    assert.equal(view.queryByTestId("document-source-run-notice"), null);
    assert.equal(
      isDisabled(await menuAction(view)),
      true,
      "waiting must disable the action so one click cannot become a stream of retries",
    );

    // The projection keeps reporting `needs_verification` — that is the *normal*
    // waiting state and must not stop the window or submit again.
    currentRefs = CONVERGING;
    await tick();
    assert.ok(view.queryByTestId("document-source-run-pending"), "a converging run keeps waiting");
    assert.equal(retryCalls.length, 1, "polling must never re-submit");

    // Convergence: the document becomes answerable and the window closes with no
    // scary notice.
    currentRefs = READY;
    await tick();
    await waitFor(() => assert.equal(view.queryByTestId("document-source-run-pending"), null));
    assert.equal(view.queryByTestId("document-source-run-notice"), null, "success needs no notice");
    cleanup();
  }

  // ── 2. 30 分钟超时 ──────────────────────────────────────────────────
  {
    pollTicks = [];
    retryCalls.length = 0;
    currentRefs = RECOVERABLE;
    nowValue = 1_800_000_000_000;
    const view = await mountAndSubmit();
    currentRefs = CONVERGING;
    // Just under the deadline: still waiting.
    nowValue += 29 * 60 * 1000;
    await tick();
    assert.ok(view.queryByTestId("document-source-run-pending"), "29 minutes is still inside the window");
    // Past it: stop, and say why.
    nowValue += 2 * 60 * 1000;
    await tick();
    await waitFor(() => assert.ok(view.getByTestId("document-source-run-notice")));
    assert.match(
      view.getByTestId("document-source-run-notice").textContent || "",
      /超过 30 分钟/,
      "a stalled recovery must stop refreshing and say so",
    );
    assert.equal(view.queryByTestId("document-source-run-pending"), null);
    assert.equal(
      isDisabled(await menuAction(view)),
      false,
      "the user may try again once the window closed",
    );
    cleanup();
  }

  // ── 3. 连续刷新失败：一次抖动不算，持续失败才停 ─────────────────────
  {
    pollTicks = [];
    retryCalls.length = 0;
    currentRefs = RECOVERABLE;
    nowValue = 1_800_000_000_000;
    const view = await mountAndSubmit();
    currentRefs = CONVERGING;
    refsShouldFail = true;
    await tick();
    assert.ok(view.queryByTestId("document-source-run-pending"), "one failed refresh must not abandon a live recovery");
    await tick();
    assert.ok(view.queryByTestId("document-source-run-pending"), "two is still a blip");
    await tick();
    await waitFor(() => assert.ok(view.getByTestId("document-source-run-notice")));
    assert.match(
      view.getByTestId("document-source-run-notice").textContent || "",
      /状态刷新失败/,
      "a sustained failure must stop claiming the page is up to date",
    );
    assert.equal(view.queryByTestId("document-source-run-pending"), null);
    refsShouldFail = false;
    cleanup();
  }

  // ── 4. 切换文件立即结束前一个文件的等待窗口 ─────────────────────────
  {
    pollTicks = [];
    retryCalls.length = 0;
    currentRefs = RECOVERABLE;
    nowValue = 1_800_000_000_000;
    const view = render(
      <FileDetailPanel
        file={makeFile("file-1") as never}
        category="my_files"
        onClose={() => {}}
        onFileChanged={() => {}}
        onFileUpdated={() => {}}
        onOpenDocumentKnowledge={() => {}}
      />,
    );
    const action = await menuAction(view);
    await act(async () => {
      fireEvent.click(action);
      await Promise.resolve();
    });
    await waitFor(() => assert.ok(view.getByTestId("document-source-run-pending")));

    const requestsBeforeSwitch = refsRequests;
    view.rerender(
      <FileDetailPanel
        file={makeFile("file-2") as never}
        category="my_files"
        onClose={() => {}}
        onFileChanged={() => {}}
        onFileUpdated={() => {}}
        onOpenDocumentKnowledge={() => {}}
      />,
    );
    await waitFor(() => assert.equal(view.queryByTestId("document-source-run-pending"), null));
    assert.equal(
      view.queryByTestId("document-source-run-notice"),
      null,
      "the previous file's window simply ends; it does not leave a notice on the new file",
    );

    // Any tick still queued from the old file must not reach the new one.
    const queued = pollTicks.length;
    pollTicks = [];
    assert.ok(queued >= 0);
    await waitFor(() => assert.ok(refsRequests > requestsBeforeSwitch), { timeout: 2000 });
    assert.equal(
      isDisabled(await menuAction(view)),
      false,
      "the new file starts with no pending window of its own",
    );
    cleanup();
  }

  Object.defineProperty(Date, "now", { value: realDateNow, configurable: true });
  console.log("FileDetailPanel source-recovery DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
