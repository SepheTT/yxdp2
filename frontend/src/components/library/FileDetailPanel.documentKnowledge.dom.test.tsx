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

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown) => {
    const url = String(input);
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
    const text = view.container.textContent || "";

    assert.match(text, /打开文档知识/, "an established document must be openable");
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
    assert.match(text, /建立文档知识/, "an unlinked file offers creation");
    assert.match(text, /重建资料库索引/, "plain library files keep the generic rebuild");
    assert.doesNotMatch(text, /未建立资料库索引/, "this one does have a kb index");
    assert.match(text, /资料库解析状态/);
    assert.match(text, /资料库索引状态/);
    assert.match(text, /资料库可检索/);
    assert.match(text, /查看资料库索引切片/);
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

    async function clickAction(refs: Refs) {
      currentRefs = refs;
      const view = render(
        <FileDetailPanel
          file={makeFile() as never}
          category="my_files"
          onClose={() => {}}
          onFileChanged={() => {}}
          onOpenDocumentKnowledge={(action, panelRefs) => {
            seen.push({
              label: action.label,
              nav: resolveDocumentKnowledgeNavigation(
                action,
                panelRefs?.document_knowledge_document_id ?? null,
              ),
            });
          }}
        />,
      );
      await waitFor(() => {
        assert.ok(view.getByTestId("document-knowledge-action"));
      });
      fireEvent.click(view.getByTestId("document-knowledge-action"));
      await waitFor(() => assert.equal(seen.length, 1));
      cleanup();
      return seen.pop()!;
    }

    const recoverable = await clickAction({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "recoverable_run",
      document_knowledge_run_id: "run-1",
      document_knowledge_run_state: "prepared_no_job",
    });
    assert.equal(recoverable.label, "恢复文档知识处理");
    assert.deepEqual(
      recoverable.nav,
      { kind: "intake" },
      "a stalled run must be re-enqueued through intake, not just navigated to",
    );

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

    const ready = await clickAction({
      document_knowledge_count: 1,
      document_knowledge_document_id: "doc-1",
      document_knowledge_relationship_status: "ready",
      document_knowledge_run_id: null,
      document_knowledge_run_state: null,
    });
    assert.deepEqual(ready.nav, { kind: "open", documentId: "doc-1" });
  }

  console.log("FileDetailPanel document-knowledge DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
