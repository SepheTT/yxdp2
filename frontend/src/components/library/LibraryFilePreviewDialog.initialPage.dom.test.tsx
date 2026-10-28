/**
 * Library preview initial-page reset contract.
 * Run with: npx tsx src/components/library/LibraryFilePreviewDialog.initialPage.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLInputElement", { value: dom.window.HTMLInputElement, configurable: true });
Object.defineProperty(globalThis, "HTMLTextAreaElement", { value: dom.window.HTMLTextAreaElement, configurable: true });
Object.defineProperty(globalThis, "HTMLSelectElement", { value: dom.window.HTMLSelectElement, configurable: true });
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
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem() { return null; }, setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", { value() { return false; }, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "fetch", {
  value: () => new Promise<Response>(() => {}),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    disconnect() {}
  },
  configurable: true,
});

async function run() {
  const { cleanup, render, waitFor } = await import("@testing-library/react");
  const { LibraryFilePreviewDialog } = await import("./LibraryFilePreviewDialog");
  const file = {
    file_id: "file-preview-1",
    original_name: "guideline.pdf",
    file_size_bytes: 100,
    visibility_scope: "system" as const,
    owner_user_id: "admin",
    folder_id: null,
    source_channel: "document_distillation",
    lifecycle_status: "active" as const,
    created_at: "2026-07-16T00:00:00Z",
    doc_id: null,
    doc_type: "guideline",
    parse_status: "success",
    index_status: null,
    is_searchable: false,
    graph_status: null,
    stored_file_exists: true,
  };
  const onOpenChange = () => {};

  const view = render(
    <LibraryFilePreviewDialog open onOpenChange={onOpenChange} file={file} initialPage={3} />,
  );
  await waitFor(() => {
    const dialog = view.getByTestId("library-file-preview-dialog").querySelector("[data-page-number]")!;
    assert.equal(dialog.getAttribute("data-page-number"), "3");
    assert.equal(dialog.getAttribute("data-page-input"), "3");
  });

  view.rerender(
    <LibraryFilePreviewDialog open={false} onOpenChange={onOpenChange} file={file} initialPage={5} />,
  );
  view.rerender(
    <LibraryFilePreviewDialog open onOpenChange={onOpenChange} file={file} initialPage={5} />,
  );
  await waitFor(() => {
    const dialog = view.getByTestId("library-file-preview-dialog").querySelector("[data-page-number]")!;
    assert.equal(dialog.getAttribute("data-page-number"), "5");
    assert.equal(dialog.getAttribute("data-page-input"), "5");
  });

  console.log("LibraryFilePreviewDialog initialPage DOM test: passed");
  cleanup();
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
