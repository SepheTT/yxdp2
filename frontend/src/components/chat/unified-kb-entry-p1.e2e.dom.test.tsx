import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

import type { LibraryFile } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1:3000/chat",
});
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
for (const name of [
  "HTMLElement", "Element", "Node", "NodeFilter", "Event", "CustomEvent",
  "MutationObserver", "DOMRect", "HTMLInputElement", "HTMLButtonElement",
  "MouseEvent", "KeyboardEvent", "PointerEvent",
]) {
  const value = (dom.window as unknown as Record<string, unknown>)[name];
  if (value) Object.defineProperty(globalThis, name, { value, configurable: true });
}
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => window.clearTimeout(handle),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", {
  value: true,
  configurable: true,
  writable: true,
});
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", {
  value: () => undefined,
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", {
  value: () => false,
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", {
  value: () => undefined,
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", {
  value: () => undefined,
  configurable: true,
});

const documents = Array.from({ length: 6 }, (_, index) => ({
  file_id: `file-${index + 1}`,
  doc_id: `doc-${index + 1}`,
  original_name: `文档${index + 1}.pdf`,
  is_searchable: true,
  storage_status: "available",
  visibility_scope: "user",
})) as LibraryFile[];

Object.defineProperty(globalThis, "fetch", {
  value: async (input: string | URL | Request) => {
    const url = String(input);
    if (url.includes("/features")) {
      return new Response(JSON.stringify({ system_kb_tab: false }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    if (url.includes("/library/files")) {
      return new Response(JSON.stringify({
        success: true,
        data: { items: documents, total: documents.length, page: 1, page_size: 24 },
      }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    throw new Error(`unexpected fixture request: ${url}`);
  },
  configurable: true,
});

async function main() {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { ReferencedFilePicker } = await import("./ReferencedFilePicker");
  const {
    DEEP_HANDOFF_MAX_DOCUMENTS,
    evaluateDeepHandoffScope,
    evaluateFastReferencedFileEligibility,
    fastReferencedFileBlockingMessage,
    requestScopeForFastAnswer,
  } = await import("./kb-answer-routing");

  let deepSessionCalls = 0;
  let messagesCalls = 0;
  let confirmedDeepScope: string[] = [];
  function DeepOverLimitHarness() {
    const [open, setOpen] = React.useState(false);
    const [scope, setScope] = React.useState(documents.map((file) => file.doc_id!));
    const [showConfirmation, setShowConfirmation] = React.useState(false);
    const begin = () => {
      const evaluation = evaluateDeepHandoffScope({
        selectedDocumentIds: scope,
        selectedCollectionIds: [],
      });
      if (evaluation.requiresSelection) {
        setOpen(true);
        return;
      }
      setShowConfirmation(true);
    };
    return (
      <>
        <button type="button" onClick={begin}>深入分析</button>
        {scope.length > DEEP_HANDOFF_MAX_DOCUMENTS ? (
          <p>深入分析当前最多使用5份文档。本问题的知识库范围包含{scope.length}份文档，请先选择最多5份。</p>
        ) : null}
        {showConfirmation ? (
          <button type="button" onClick={() => {
            deepSessionCalls += 1;
            messagesCalls += 1;
            confirmedDeepScope = [...scope];
          }}>
            确认开始深入分析
          </button>
        ) : null}
        <ReferencedFilePicker
          open={open}
          onClose={() => setOpen(false)}
          onConfirm={(files) => {
            setScope(files.map((file) => file.doc_id!));
            setOpen(false);
            setShowConfirmation(true);
          }}
          alreadyReferencedIds={new Set()}
          initialSelectedFiles={documents}
          selectableFileIds={new Set(documents.map((file) => file.file_id))}
          maxSelected={DEEP_HANDOFF_MAX_DOCUMENTS}
          selectionNotice="深入分析当前最多使用5份文档，请主动确认最终范围。"
          requireSearchableDocument
          title="选择知识库范围"
          confirmLabel="确认范围"
        />
      </>
    );
  }

  render(<DeepOverLimitHarness />);
  fireEvent.click(screen.getByRole("button", { name: "深入分析" }));
  await waitFor(() => assert.ok(screen.getByText(/本问题的知识库范围包含6份文档/)));
  assert.equal(deepSessionCalls, 0);
  assert.equal(messagesCalls, 0);
  assert.match(screen.getByTestId("kb-scope-over-limit").textContent || "", /请再移除1份文档/);
  assert.equal(screen.getByRole("button", { name: "确认范围" }).hasAttribute("disabled"), true);
  fireEvent.click(screen.getByRole("button", { name: "移除 文档6.pdf" }));
  assert.equal(screen.getByRole("button", { name: "确认范围" }).hasAttribute("disabled"), false);
  fireEvent.click(screen.getByRole("button", { name: "确认范围" }));
  fireEvent.click(await screen.findByRole("button", { name: "确认开始深入分析" }));
  assert.equal(deepSessionCalls, 1);
  assert.equal(messagesCalls, 1);
  assert.deepEqual(confirmedDeepScope, ["doc-1", "doc-2", "doc-3", "doc-4", "doc-5"]);
  cleanup();

  let activeScope = ["doc-c"];
  let automaticFastCalls = 0;
  let automaticDeepCalls = 0;
  let manualFastBody: string[] = [];
  function SourceConflictHarness() {
    const persistedAnswer = {
      status: "source_conflict" as const,
      rawStatus: "source_conflict",
      answerMode: "fast_answer" as const,
      selectedDocumentIds: ["doc-1", "doc-2"],
      selectedCollectionIds: [],
    };
    const [scope, setScope] = React.useState(activeScope);
    const [open, setOpen] = React.useState(false);
    const selectDocument = () => {
      const restored = requestScopeForFastAnswer(persistedAnswer);
      activeScope = restored.selectedDocumentIds;
      setScope(restored.selectedDocumentIds);
      setOpen(true);
    };
    return (
      <>
        <p data-testid="active-conflict-scope">{scope.join(",")}</p>
        <button type="button" onClick={selectDocument}>选择具体文档</button>
        <button type="button" onClick={() => { manualFastBody = [...scope]; }}>手动重新提问</button>
        <ReferencedFilePicker
          open={open}
          onClose={() => setOpen(false)}
          onConfirm={(files) => {
            const next = files.map((file) => file.doc_id!);
            activeScope = next;
            setScope(next);
            setOpen(false);
          }}
          alreadyReferencedIds={new Set()}
          initialSelectedFiles={documents.slice(0, 2)}
          selectableFileIds={new Set(documents.slice(0, 2).map((file) => file.file_id))}
          maxSelected={1}
          requireSearchableDocument
          title="选择知识库范围"
          selectionNotice="已恢复点击回答的原始范围，请选择1份具体文档；系统不会自动重新发送。"
          confirmLabel="确认范围"
        />
      </>
    );
  }

  render(<SourceConflictHarness />);
  assert.equal(screen.getByTestId("active-conflict-scope").textContent, "doc-c");
  fireEvent.click(screen.getByRole("button", { name: "选择具体文档" }));
  assert.equal(screen.getByTestId("active-conflict-scope").textContent, "doc-1,doc-2");
  assert.equal(automaticFastCalls, 0);
  assert.equal(automaticDeepCalls, 0);
  fireEvent.click(screen.getByRole("button", { name: "移除 文档2.pdf" }));
  fireEvent.click(screen.getByRole("button", { name: "确认范围" }));
  assert.equal(screen.getByTestId("active-conflict-scope").textContent, "doc-1");
  assert.equal(automaticFastCalls, 0);
  assert.equal(automaticDeepCalls, 0);
  fireEvent.click(screen.getByRole("button", { name: "手动重新提问" }));
  assert.deepEqual(manualFastBody, ["doc-1"]);
  cleanup();

  let fastCalls = 0;
  let fallbackMessagesCalls = 0;
  let agentRunCalls = 0;
  function ReadinessHarness() {
    const [files, setFiles] = React.useState([{
      fileId: "internal-file-id",
      documentId: "doc-unindexed",
      displayName: "等待索引资料.pdf",
      isSearchable: false,
      storageStatus: "available",
    }]);
    const [error, setError] = React.useState("");
    return (
      <>
        <p>{error}</p>
        <button type="button" onClick={() => {
          const evaluation = evaluateFastReferencedFileEligibility(files);
          if (!evaluation.eligible) {
            setError(fastReferencedFileBlockingMessage(evaluation) || "");
            return;
          }
          fastCalls += 1;
        }}>
          提交知识库问答
        </button>
        <button type="button" onClick={() => setFiles([])}>移除资料</button>
      </>
    );
  }

  render(<ReadinessHarness />);
  fireEvent.click(screen.getByRole("button", { name: "提交知识库问答" }));
  assert.match(screen.getByText(/等待索引资料\.pdf/).textContent || "", /尚未完成知识库索引/);
  assert.equal(fastCalls, 0);
  assert.equal(fallbackMessagesCalls, 0);
  assert.equal(agentRunCalls, 0);
  assert.equal(document.body.textContent?.includes("internal-file-id"), false);
  fireEvent.click(screen.getByRole("button", { name: "移除资料" }));
  fireEvent.click(screen.getByRole("button", { name: "提交知识库问答" }));
  assert.equal(fastCalls, 1, "removing the unready reference restores whole-KB Fast submission");
  assert.equal(fallbackMessagesCalls, 0);
  assert.equal(agentRunCalls, 0);
  cleanup();

  console.log("unified KB entry P1 controlled UI E2E fixtures passed");
}

void main();
