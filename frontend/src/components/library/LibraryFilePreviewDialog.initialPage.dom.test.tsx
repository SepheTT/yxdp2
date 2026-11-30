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
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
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

  cleanup();

  let fetches = 0;
  Object.defineProperty(globalThis, "fetch", { configurable: true, value: async () => {
    fetches++;
    return new Response(new Blob(["%PDF fixture"], { type: "application/pdf" }));
  } });
  const preview = render(<LibraryFilePreviewDialog open libraryMode onOpenChange={onOpenChange} file={file}
    initialPage={3} sidebar={jump => <button onClick={() => jump(2)}>查看第 2 页原件</button>} />);
  const frame = async (page: number) => waitFor(() => {
    const element = preview.getByTitle(file.original_name) as HTMLIFrameElement;
    assert.ok(element.src.endsWith(`#page=${page}&view=FitH`));
    assert.match(element.className, /h-full/);
    return element;
  });
  await frame(3);
  assert.equal(preview.queryByRole("button", { name: "下一页" }), null);
  fireEvent.click(preview.getByText("查看第 2 页原件"));
  const first = await frame(2);
  fireEvent.click(preview.getByText("查看第 2 页原件"));
  const second = await frame(2);
  assert.notEqual(first, second, "the same target remounts the native reader");
  assert.equal(fetches, 1, "jumping retains the original blob");
  console.log("LibraryFilePreviewDialog initialPage and grouped source jump DOM: passed");
  cleanup();

  const reads: URL[] = [];
  Object.defineProperty(globalThis, "fetch", { configurable: true, value: async (url: string) => {
    reads.push(new URL(url, "http://127.0.0.1"));
    return new Response(JSON.stringify({detail: "FILE_NOT_FOUND"}), {
      status: 404, headers: {"Content-Type": "application/json"},
    });
  } });
  for (const original_name of ["source.txt", "source.pdf"]) {
    const source = render(<LibraryFilePreviewDialog open onOpenChange={onOpenChange}
      file={{...file, original_name}} referenceSource />);
    await waitFor(() => assert.ok(reads.length === (original_name.endsWith(".txt") ? 1 : 3)));
    const download = source.getByRole("button", {name: /下载/});
    fireEvent.click(download);
    await waitFor(() => assert.ok(reads.length === (original_name.endsWith(".txt") ? 2 : 4)));
    cleanup();
  }
  assert.deepEqual(reads.map(url => [url.pathname.split("/").pop(), url.searchParams.get("inline"),
    url.searchParams.get("reference_source")]), [
    ["text-preview", null, "true"], ["download", null, "true"],
    ["download", "1", "true"], ["download", null, "true"],
  ]);
  console.log("LibraryFilePreviewDialog scoped source bytes DOM: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
