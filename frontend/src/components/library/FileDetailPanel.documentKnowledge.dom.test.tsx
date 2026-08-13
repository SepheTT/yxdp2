/**
 * 资料库文件详情：文档知识区与资料库通用索引的责任边界.
 * Run with: npx tsx src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx
 *
 * The defect this pins down: a file whose 文档知识 is already answerable has no
 * kb_documents row, so the panel reported it purely through what the 资料库
 * generic index lacks — three "未建立资料库索引" rows, a greyed 切片 button and
 * "暂时不能查看" — telling the user the document was never parsed or sliced while
 * its 原文 was in fact parsed, sliced and queryable. Generic 资料库 index state
 * and 文档知识 readiness are two different facts: for a 文档知识 source file the
 * generic ones are not just shown separately, they are not shown at all, because
 * that file is never meant to have them.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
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
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, {
    value() { return false; },
    configurable: true,
  });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});

type Refs = {
  document_knowledge_count: number;
  document_knowledge_document_id: string | null;
  document_knowledge_relationship_status: string | null;
  document_knowledge_run_id: string | null;
  document_knowledge_run_state: string | null;
};

let currentRefs: Refs;

type FetchResult = { ok: boolean; status: number; json: () => Promise<unknown> };

const defaultSourceChunksResponder = (url: string): FetchResult => ({
  ok: true,
  status: 200,
  json: async () => ({
    success: true,
    data: sourceChunkPage(url.includes("offset=20") ? 20 : 0),
    error: null,
  }),
});
/** Overridable per case; receives the requested source-chunks URL. */
let sourceChunksResponder: (url: string) => FetchResult = defaultSourceChunksResponder;
const sourceChunkUrls: string[] = [];

function sourceChunksUrlsReset() {
  sourceChunkUrls.length = 0;
}

function sourceChunkPage(offset: number) {
  return {
    document_id: "doc-1",
    source_run_id: "distill-current",
    parse_run_id: "parse-current",
    total: 25,
    offset,
    limit: 20,
    items: Array.from({ length: offset === 0 ? 20 : 5 }, (_unused, index) => ({
      chunk_id: `docsrc_${offset + index}`,
      page_no: offset + index + 1,
      paragraph_id: `block:b${offset + index}:window:1`,
      chunk_text: `原文第 ${offset + index + 1} 段`,
    })),
  };
}

/** Any file-scoped intake the panel would have sent on its own. */
const intakePosts: string[] = [];

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown) => {
    const url = String(input);
    if (url.includes("/library-files/")) intakePosts.push(url);
    if (url.includes("/source-chunks")) {
      sourceChunkUrls.push(url);
      return sourceChunksResponder(url);
    }
    const body = url.includes("/references")
      ? { file_id: "file-1", skill_count: 0, chat_count: 0, review_count: 0, ...currentRefs }
      : url.includes("/folders")
        ? { folders: [] }
        : {};
    return {
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: body, error: null }),
    };
  },
  configurable: true,
});

// Replace the auth module before anything imports it: FileDetailPanel only needs
// the role, and the real AuthProvider would drag in next/navigation.
const authPath = require.resolve("../../lib/auth-context");
let currentRole = "admin";
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: currentRole, user_id: "owner-1" } }) },
} as never;

function makeFile(overrides: Record<string, unknown> = {}) {
  return {
    file_id: "file-1",
    original_name: "guideline.pdf",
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
    ...overrides,
  };
}

const NO_KNOWLEDGE: Refs = {
  document_knowledge_count: 0,
  document_knowledge_document_id: null,
  document_knowledge_relationship_status: "unlinked",
  document_knowledge_run_id: null,
  document_knowledge_run_state: null,
};

const READY_KNOWLEDGE: Refs = {
  document_knowledge_count: 1,
  document_knowledge_document_id: "doc-1",
  document_knowledge_relationship_status: "ready",
  document_knowledge_run_id: null,
  document_knowledge_run_state: null,
};

async function run() {
  const { cleanup, render, waitFor, fireEvent } = await import("@testing-library/react");
  const { default: FileDetailPanel } = await import("./FileDetailPanel");

  async function mount(file: ReturnType<typeof makeFile>, refs: Refs, category = "my_files") {
    currentRefs = refs;
    const view = render(
      <FileDetailPanel
        file={file as never}
        category={category}
        onClose={() => {}}
        onFileChanged={() => {}}
      />,
    );
    await waitFor(() => {
      assert.ok(view.container.querySelector(".file-detail-panel"));
    });
    return view;
  }

  // ── §8.2.10 — the core defect ────────────────────────────────────────
  {
    const view = await mount(
      makeFile({ document_knowledge_summary: { availability: "available", chat_status: "ready", document_id: "doc-1" } }),
      {
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "ready",
      document_knowledge_run_id: null,
      document_knowledge_run_state: null,
    },
    );
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-open"));
    });
    const text = view.container.textContent || "";

    // An answerable document offers the three real actions, and no longer the
    // generic "one button" that had to stand in for all of them.
    assert.ok(view.getByTestId("document-knowledge-ask"), "问答 is offered on an answerable document");
    assert.ok(view.getByTestId("document-knowledge-new-target"), "按目标整理 is offered too");
    assert.equal(
      view.queryByTestId("document-knowledge-action"),
      null,
      "the recovery/creation action is not shown for a document that can already answer",
    );
    assert.match(text, /查看文档知识/, "an established document must be openable");
    assert.match(
      text,
      /原文已处理，可用于问答和按目标整理。/,
      "the 原文 processing that did happen must be stated, not left implicit",
    );
    assert.doesNotMatch(text, /文档不可检索/, "must never claim the document is unsearchable");
    assert.doesNotMatch(
      text,
      /未建立资料库索引/,
      "the generic index is irrelevant here and reads as 'never sliced'",
    );
    assert.doesNotMatch(text, /资料库解析状态/);
    assert.doesNotMatch(text, /资料库索引状态/);
    assert.doesNotMatch(text, /资料库可检索/);
    // §8.2.11 — this source file's index of record is 文档知识, not kb_documents.
    assert.doesNotMatch(text, /重建资料库索引/);
    // The generic 切片 viewer can never open for this file: offering it greyed
    // out only suggests a missing step the user is supposed to complete.
    assert.doesNotMatch(text, /查看资料库索引切片/);
    assert.doesNotMatch(text, /暂时不能查看/);
    assert.doesNotMatch(text, /预览切片内容/);
    cleanup();
  }

  // ── §8.2.11 — a plain library file keeps the generic rebuild action ──
  {
    const view = await mount(
      makeFile({ source_channel: "library_upload", doc_id: "kb-1", index_status: "success", is_searchable: true }),
      NO_KNOWLEDGE,
    );
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    const text = view.container.textContent || "";
    // Parsing is automatic now, so the action opens the optional derivation
    // workspace and must not promise a build that already happened.
    assert.match(text, /开始文档整理/, "a served unlinked file offers derivation");
    assert.doesNotMatch(text, /建立文档知识/, "the manual build action is gone");
    assert.equal(
      view.getByTestId("document-knowledge-action").getAttribute("data-action-kind"),
      "create",
      "only a file with no document at all may resolve to creation",
    );
    assert.match(text, /重建资料库索引/, "plain library files keep the generic rebuild");
    assert.doesNotMatch(text, /未建立资料库索引/, "this one does have a kb index");
    assert.match(text, /资料库解析状态/);
    assert.match(text, /资料库索引状态/);
    assert.match(text, /资料库可检索/);
    assert.match(text, /查看资料库索引切片/);
    cleanup();
  }

  // The structural parser is reported as product capability, never as an
  // upstream package or internal alias.
  {
    const view = await mount(
      makeFile({
        source_channel: "library_upload",
        doc_id: "kb-structure-1",
        document_structure_summary: {
          status: "ready",
          page_semantics: "logical_partition",
          block_count: 8,
          table_count: 2,
          table_cell_count: 18,
          warning_count: 1,
        },
      }),
      NO_KNOWLEDGE,
    );
    const summary = view.getByTestId("document-structure-summary");
    assert.match(summary.textContent || "", /文件解析/);
    assert.match(summary.textContent || "", /8 个内容块 · 2 张表格 · 18 个单元格/);
    assert.match(summary.textContent || "", /文档 \/ 逻辑分区/);
    assert.doesNotMatch(summary.textContent || "", /LangExtract|AnyDoc|\bLEX\b|\bADX\b/i);
    cleanup();
  }

  // ── a plain library file with no index yet keeps every generic signal ──
  //
  // Hiding those signals is scoped to 文档知识 source files; for an ordinary
  // upload "未建立资料库索引" is the true and actionable state.
  {
    const view = await mount(makeFile({ source_channel: "library_upload" }), NO_KNOWLEDGE);
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    const text = view.container.textContent || "";
    assert.match(text, /资料库解析状态/);
    assert.match(text, /资料库索引状态/);
    assert.match(text, /资料库可检索/);
    assert.match(text, /未建立资料库索引/, "an unindexed plain upload still says so");
    assert.match(text, /该文件还没有建立资料库索引，暂时不能查看资料库索引切片。/);
    const chunkButton = view.getByText("查看资料库索引切片");
    assert.equal(chunkButton.tagName, "BUTTON");
    assert.ok(chunkButton.hasAttribute("disabled"), "no kb doc means nothing to preview");
    cleanup();
  }

  // ── 原文切片: the slices that already exist must be openable ──────────
  //
  // A ready 文档知识 file has parsed, sliced 原文 backing 文档问答, but the panel
  // had no way to look at it: the generic KbPreviewDrawer only accepts a
  // kb_documents doc_id, which such a file never gets.
  {
    sourceChunksUrlsReset();
    const view = await mount(makeFile(), READY_KNOWLEDGE);
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    const entry = view.getByTestId("document-source-chunks-action");
    assert.match(entry.textContent || "", /查看原文切片/);
    assert.ok(!entry.hasAttribute("disabled"), "a ready document's slices are readable");
    assert.match(entry.className, /\bborder\b/, "the source-slice action keeps the standard outlined button affordance");
    assert.doesNotMatch(entry.className, /justify-start/, "the source-slice action is aligned with the other view buttons");
    assert.match(
      view.container.textContent || "",
      /原文切片是文档问答的基础；知识摘要是在原文之上的可选整理结果。/,
      "the user must learn which artefact answers questions and which is optional",
    );
    // The generic 资料库 index entry stays gone for a 文档知识 source file.
    assert.doesNotMatch(view.container.textContent || "", /查看资料库索引切片/);

    fireEvent.click(entry);
    await waitFor(() => {
      assert.equal(view.getAllByTestId("document-source-chunk-item").length, 20);
    });
    assert.equal(sourceChunkUrls.length, 1);
    assert.match(sourceChunkUrls[0], /\/document-distillation\/documents\/doc-1\/source-chunks\?/);
    assert.match(sourceChunkUrls[0], /offset=0/);
    assert.match(sourceChunkUrls[0], /limit=20/);

    const drawer = view.getByTestId("document-source-chunk-drawer");
    assert.match(drawer.textContent || "", /共 25 条/);
    assert.match(view.getByTestId("document-source-chunk-range").textContent || "", /第 1-20 条/);
    assert.match(drawer.textContent || "", /原文第 1 段/, "slice text must be shown");
    assert.match(drawer.textContent || "", /第 1 页/, "page numbers must be shown");
    assert.ok(
      view.getByTestId("document-source-chunk-prev").hasAttribute("disabled"),
      "there is no page before the first one",
    );
    assert.ok(!view.getByTestId("document-source-chunk-next").hasAttribute("disabled"));

    fireEvent.click(view.getByTestId("document-source-chunk-next"));
    await waitFor(() => {
      assert.equal(view.getAllByTestId("document-source-chunk-item").length, 5);
    });
    assert.equal(sourceChunkUrls.length, 2);
    assert.match(sourceChunkUrls[1], /offset=20/);
    assert.match(view.getByTestId("document-source-chunk-range").textContent || "", /第 21-25 条/);
    assert.ok(
      view.getByTestId("document-source-chunk-next").hasAttribute("disabled"),
      "the last page must not offer another one",
    );
    assert.ok(!view.getByTestId("document-source-chunk-prev").hasAttribute("disabled"));
    cleanup();
  }

  // ── 原文切片 follow readiness, not the upload channel ─────────────────
  //
  // A 文档知识 built from an ordinary 资料库 upload has the same 原文切片, and its
  // generic index entry must survive alongside them.
  {
    sourceChunksUrlsReset();
    const view = await mount(
      makeFile({ source_channel: "library_upload", doc_id: "kb-1", index_status: "success", is_searchable: true }),
      READY_KNOWLEDGE,
    );
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    assert.ok(view.getByTestId("document-source-chunks-action"));
    assert.match(
      view.container.textContent || "",
      /查看资料库索引切片/,
      "the generic 资料库 index viewer is a separate index and must stay",
    );
    cleanup();
  }

  // ── a document knowledge that is not ready has no slices to show ──────
  {
    const view = await mount(makeFile(), {
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "recoverable_run",
      document_knowledge_run_id: "run-1",
      document_knowledge_run_state: "prepared_no_job",
    });
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    assert.equal(view.queryByTestId("document-source-chunks-action"), null);
    assert.doesNotMatch(view.container.textContent || "", /查看原文切片/);
    cleanup();

    const unlinked = await mount(makeFile(), NO_KNOWLEDGE);
    await waitFor(() => {
      assert.ok(unlinked.getByTestId("document-knowledge-action"));
    });
    assert.equal(unlinked.queryByTestId("document-source-chunks-action"), null);
    cleanup();
  }

  // ── a fail-closed backend must be readable, not silently empty ────────
  {
    sourceChunksUrlsReset();
    sourceChunksResponder = () => ({
      ok: false,
      status: 409,
      json: async () => ({
        detail: {
          code: "document_source_index_unavailable",
          message: "原文切片索引当前不可用，请先重试原文索引后再查看。",
        },
      }),
    });
    const view = await mount(makeFile(), READY_KNOWLEDGE);
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    fireEvent.click(view.getByTestId("document-source-chunks-action"));
    await waitFor(() => {
      assert.ok(view.getByTestId("document-source-chunk-error"));
    });
    const failure = view.getByTestId("document-source-chunk-error").textContent || "";
    assert.match(failure, /无法加载原文切片/);
    assert.match(failure, /原文切片索引当前不可用/, "the backend's stable reason must reach the user");
    assert.equal(view.queryAllByTestId("document-source-chunk-item").length, 0);
    cleanup();
    sourceChunksResponder = defaultSourceChunksResponder;
  }

  // ── 重试 must retry the page that failed ──────────────────────────────
  //
  // 下一页 failing leaves the viewer showing 第 1-20 条, so a retry driven by the
  // displayed offset would answer the failure by re-loading the page the reader
  // already had, and 第 21-25 条 would be unreachable.
  {
    sourceChunksUrlsReset();
    let secondPageAttempts = 0;
    sourceChunksResponder = (url) => {
      if (url.includes("offset=20") && ++secondPageAttempts === 1) {
        return {
          ok: false,
          status: 503,
          json: async () => ({ detail: { code: "upstream_unavailable", message: "网络中断" } }),
        };
      }
      return defaultSourceChunksResponder(url);
    };
    const requestedOffsets = () => sourceChunkUrls.map((url) => (url.match(/offset=(\d+)/) || [])[1]);

    const view = await mount(makeFile(), READY_KNOWLEDGE);
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    fireEvent.click(view.getByTestId("document-source-chunks-action"));
    await waitFor(() => {
      assert.equal(view.getAllByTestId("document-source-chunk-item").length, 20);
    });

    fireEvent.click(view.getByTestId("document-source-chunk-next"));
    await waitFor(() => {
      assert.ok(view.getByTestId("document-source-chunk-error"));
    });
    assert.deepEqual(requestedOffsets(), ["0", "20"]);

    fireEvent.click(view.getByTestId("document-source-chunk-retry"));
    await waitFor(() => {
      assert.equal(view.getAllByTestId("document-source-chunk-item").length, 5);
    });
    assert.deepEqual(requestedOffsets(), ["0", "20", "20"], "重试 must re-request the failed page");
    assert.match(view.getByTestId("document-source-chunk-range").textContent || "", /第 21-25 条/);
    assert.equal(secondPageAttempts, 2);
    cleanup();
    sourceChunksResponder = defaultSourceChunksResponder;
  }

  // ── §8.2.1 — member must not see an admin-only entry ─────────────────
  {
    currentRole = "member";
    const view = await mount(makeFile({ source_channel: "library_upload" }), NO_KNOWLEDGE);
    assert.equal(view.queryByTestId("document-knowledge-section"), null);
    cleanup();
    currentRole = "admin";
  }

  // ── 文档知识 is scoped to 我的文件, not every category ────────────────
  {
    const view = await mount(makeFile(), NO_KNOWLEDGE, "chat_attachments");
    assert.equal(view.queryByTestId("document-knowledge-section"), null);
    cleanup();
  }

  // ── §8.2.12 — archive/delete must disclose that nothing cascades ─────
  {
    const view = await mount(makeFile(), {
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "ready",
      document_knowledge_run_id: null,
      document_knowledge_run_state: null,
    });
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    fireEvent.click(view.getByText("删除"));
    await waitFor(() => {
      const dialog = dom.window.document.querySelector('[role="alertdialog"]');
      assert.ok(dialog, "delete confirmation should open");
      const copy = dialog?.textContent || "";
      assert.match(copy, /文档知识 1/, "the count must be shown");
      assert.match(copy, /不会删除或停用/, "non-cascade must be stated outright");
    });
    cleanup();
  }

  // ── a terminally failed run must not offer a doomed recovery button ──
  {
    const view = await mount(makeFile(), {
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "recoverable_run",
      document_knowledge_run_id: "run-1",
      document_knowledge_run_state: "terminal_not_recoverable",
    });
    await waitFor(() => {
      assert.ok(view.getByTestId("document-knowledge-action"));
    });
    const label = view.getByTestId("document-knowledge-action").textContent || "";
    assert.match(label, /查看文档知识失败原因/);
    assert.doesNotMatch(label, /建立文档知识/);
    cleanup();
  }

  // ── the click path itself ────────────────────────────────────────────
  //
  // Regression guard for the defect where "恢复文档知识处理" merely navigated to
  // the document instead of re-running intake: the run stayed stalled while the
  // UI claimed recovery. Asserting the rendered label is not enough — what the
  // click resolves to is the part that was wrong.
  {
    const { resolveDocumentKnowledgeNavigation } = await import(
      "../../lib/document-distillation-workbench"
    );
    const seen: { label: string; nav: unknown }[] = [];

    async function clickAction(refs: Refs, fileOverrides: Record<string, unknown> = {}) {
      currentRefs = refs;
      const view = render(
        <FileDetailPanel
          file={makeFile(fileOverrides) as never}
          category="my_files"
          onClose={() => {}}
          onFileChanged={() => {}}
          onOpenDocumentKnowledge={(action, panelRefs) => {
            seen.push({
              label: action.label,
              nav: resolveDocumentKnowledgeNavigation(action, {
                status: panelRefs?.document_knowledge_relationship_status ?? null,
                documentId: panelRefs?.document_knowledge_document_id ?? null,
                runId: panelRefs?.document_knowledge_run_id ?? null,
                runState: panelRefs?.document_knowledge_run_state ?? null,
              }),
            });
          }}
        />,
      );
      // An answerable document exposes 查看文档知识 instead of the generic
      // recovery/creation action; both resolve through the same navigation.
      const actionTestId = await waitFor(() => {
        const found = view.queryByTestId("document-knowledge-action")
          ? "document-knowledge-action"
          : view.queryByTestId("document-knowledge-open")
            ? "document-knowledge-open"
            : null;
        assert.ok(found, "the panel must offer exactly one 文档知识 navigation");
        return found as string;
      });
      fireEvent.click(view.getByTestId(actionTestId));
      await waitFor(() => assert.equal(seen.length, 1));
      cleanup();
      return seen.pop()!;
    }

    // A run with no artefact to retry still recovers onto *this* document
    // through the existing file-scoped intake, never a second document. The
    // outcome carries that document id, so "recovered" and "created another one"
    // cannot be confused at the call site.
    const noRunArtifact = await clickAction({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "recoverable_run",
      document_knowledge_run_id: null,
      document_knowledge_run_state: "no_run_artifact",
    });
    assert.equal(noRunArtifact.label, "恢复文档知识处理");
    assert.deepEqual(noRunArtifact.nav, { kind: "recover_file_source", documentId: "doc-1" });

    // An identity proven only by a content hash is not this file's document:
    // creating would risk a second one and recovering would rebuild a stranger's
    // 原文, so it goes to 核对 like the other unproven identities.
    const orphan = await clickAction({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "identity_only_orphan",
      document_knowledge_run_id: null,
      document_knowledge_run_state: null,
    });
    assert.equal(orphan.label, "需要核对关联");
    assert.deepEqual(orphan.nav, { kind: "inspect", href: "/document-distillation" });

    const terminal = await clickAction({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "recoverable_run",
      document_knowledge_run_id: "run-1",
      document_knowledge_run_state: "terminal_not_recoverable",
    });
    assert.deepEqual(
      terminal.nav,
      { kind: "open", documentId: "doc-1" },
      "a terminal failure opens the document; retrying it would 409",
    );

    // `ready` proves the binding; opening additionally requires the document to
    // be answerable, which only the server-resolved summary can establish.
    const readyRefs = {
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "ready" as const,
      document_knowledge_run_id: null,
      document_knowledge_run_state: null,
    };
    const ready = await clickAction(readyRefs, {
      document_knowledge_summary: { availability: "available", chat_status: "ready", document_id: "doc-1" },
    });
    assert.deepEqual(ready.nav, { kind: "open", documentId: "doc-1" });

    // Fail closed on anything short of `available` — including a detail payload
    // that carries no summary at all, which is how the panel used to offer 问答
    // on a document that errors on click.
    for (const summary of [
      undefined,
      { availability: "none" },
      { availability: "building" },
    ]) {
      const gated = await clickAction(
        readyRefs,
        summary === undefined ? {} : { document_knowledge_summary: summary },
      );
      assert.equal(
        gated.label,
        "查看任务",
        `ready + ${JSON.stringify(summary)} must not offer 打开文档知识`,
      );
      assert.equal((gated.nav as { kind: string }).kind, "inspect");
    }

    // Whatever the state, the panel itself never posts an intake: creation and
    // file-scoped recovery belong to the page, which owns the navigation each of
    // them ends in.
    assert.equal(intakePosts.length, 0);
  }

  console.log("FileDetailPanel document-knowledge DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
