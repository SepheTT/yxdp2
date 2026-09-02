/**
 * Run with: npx tsx src/components/knowledge-sources/AnswerSources.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/chat/session-1" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLInputElement", { value: dom.window.HTMLInputElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "DocumentFragment", { value: dom.window.DocumentFragment, configurable: true });
Object.defineProperty(globalThis, "NodeFilter", { value: dom.window.NodeFilter, configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "CustomEvent", { value: dom.window.CustomEvent, configurable: true });
Object.defineProperty(globalThis, "FocusEvent", { value: dom.window.FocusEvent, configurable: true });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", { value: dom.window.getComputedStyle.bind(dom.window), configurable: true });
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", { value() { return false; }, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", { value() {}, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", { value() {}, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let passed = 0;
let failed = 0;

async function run() {
  const { cleanup, fireEvent, render } = await import("@testing-library/react");
  const { AnswerSources } = await import("./AnswerSources");
  type Grounding = React.ComponentProps<typeof AnswerSources>["grounding"];

  async function test(name: string, fn: () => void | Promise<void>) {
    cleanup();
    try {
      await fn();
      console.log(`  ✓ ${name}`);
      passed += 1;
    } catch (error) {
      console.error(`  ✗ ${name}`);
      console.error(error);
      failed += 1;
    }
  }

  const source = (over: Record<string, unknown>) => ({
    source_ref: "src-1",
    source_kind: "kb",
    document_id: "doc-1",
    document_name: "抗菌药物临床应用指导原则",
    chunk_id: "chunk-abc",
    page_no: 12,
    locator_kind: "chunk",
    excerpt: "围手术期预防用药一般不超过 24 小时。",
    usage: "citation",
    runtime_owner: "chat",
    origin_run_id: null,
    ...over,
  });

  const used = {
    status: "used",
    scope: "system_kb",
    sources: [
      source({}),
      source({
        source_ref: "src-2",
        document_id: "doc-2",
        document_name: "头孢曲松说明书",
        chunk_id: null,
        page_no: null,
        locator_kind: "reference_file",
        excerpt: null,
      }),
    ],
  } as unknown as Grounding;

  /** Open a chip's popover and return the portalled detail node. */
  function openChip(view: ReturnType<typeof render>, index = 0) {
    fireEvent.click(view.getAllByTestId("answer-source-chip")[index]);
    return view.getByTestId("answer-source-detail");
  }

  console.log("AnswerSources component tests:");

  await test("renders one compact 参考来源 line of document chips", () => {
    const view = render(<AnswerSources grounding={used} />);
    assert.ok(view.getByTestId("answer-sources"));
    assert.ok(view.getByText("参考来源"));
    const chips = view.getAllByTestId("answer-source-chip");
    assert.equal(chips.length, 2);
    assert.equal(chips[0].textContent, "抗菌药物临床应用指导原则");
    assert.equal(chips[1].textContent, "头孢曲松说明书");
    // Collapsed: no locator, excerpt or action until a chip is opened.
    assert.equal(view.queryByTestId("answer-source-detail"), null);
    assert.equal(view.queryByText("第 12 页"), null);
    assert.equal(view.queryByTestId("answer-sources-overflow"), null);
  });

  await test("a chip popover shows name, locator, at most two excerpts and 查看原文", () => {
    const view = render(<AnswerSources grounding={{
      status: "used",
      scope: "system_kb",
      sources: [
        source({ excerpt: "摘录一" }),
        source({ source_ref: "src-1b", chunk_id: "chunk-b", page_no: 13, excerpt: "摘录二" }),
        source({ source_ref: "src-1c", chunk_id: "chunk-c", page_no: 14, excerpt: "摘录三" }),
      ],
    } as unknown as Grounding} onOpenSource={() => {}} />);

    const detail = openChip(view);
    assert.match(detail.className, /max-h-\[min\(36rem,var\(--radix-popover-content-available-height\)\)\]/);
    assert.match(detail.className, /overflow-y-auto/);
    assert.match(detail.className, /overscroll-contain/);
    assert.match(detail.textContent || "", /抗菌药物临床应用指导原则/);
    assert.match(detail.textContent || "", /第 12 页 · 第 13 页 · 第 14 页/);
    assert.equal(detail.querySelectorAll("blockquote").length, 2);
    assert.match(detail.textContent || "", /摘录一/);
    assert.match(detail.textContent || "", /摘录二/);
    assert.doesNotMatch(detail.textContent || "", /摘录三/);
    assert.match(detail.querySelector("p")?.className || "", /break-words/);
    assert.match(detail.querySelector("blockquote")?.className || "", /break-words/);
    assert.equal(view.getByTestId("answer-source-open").textContent, "查看原文");
  });

  await test("a document without an excerpt still shows its locator", () => {
    const view = render(<AnswerSources grounding={used} />);
    const detail = openChip(view, 1);
    assert.match(detail.textContent || "", /头孢曲松说明书/);
    assert.match(detail.textContent || "", /参考文件（未定位页码）/);
    assert.equal(detail.querySelectorAll("blockquote").length, 0);
  });

  await test("beyond two documents the rest collapse into +N", () => {
    const view = render(<AnswerSources grounding={{
      status: "used",
      scope: "system_kb",
      sources: [
        source({}),
        source({ source_ref: "src-2", document_id: "doc-2", document_name: "头孢曲松说明书" }),
        source({ source_ref: "src-3", document_id: "doc-3", document_name: "万古霉素临床应用指导原则" }),
        source({ source_ref: "src-4", document_id: "doc-4", document_name: "外科手术部位感染预防指南" }),
      ],
    } as unknown as Grounding} />);

    assert.equal(view.getAllByTestId("answer-source-chip").length, 2);
    assert.equal(view.getByTestId("answer-sources-overflow").textContent, "+2");
    assert.equal(view.queryByText("万古霉素临床应用指导原则"), null);
    assert.equal(view.queryByText("外科手术部位感染预防指南"), null);
  });

  await test("查看原文 hands the host the source_ref of the opened document", () => {
    const opened: string[] = [];
    const view = render(<AnswerSources grounding={used} onOpenSource={(ref) => opened.push(ref)} />);

    openChip(view, 1);
    fireEvent.click(view.getByTestId("answer-source-open"));
    assert.deepEqual(opened, ["src-2"]);
  });

  await test("without a callback the action is disabled and says 原文不可打开", () => {
    const view = render(<AnswerSources grounding={used} />);
    openChip(view);
    const action = view.getByTestId("answer-source-open") as HTMLButtonElement;
    assert.equal(action.textContent, "原文不可打开");
    assert.equal(action.disabled, true);
    assert.equal(view.queryByText("查看原文"), null);
  });

  await test("a source the display layer dropped never becomes openable", () => {
    const opened: string[] = [];
    const view = render(<AnswerSources grounding={{
      status: "used",
      scope: "system_kb",
      sources: [
        // Same document, but an unknown locator kind — dropped, so its ref must not be used.
        source({ source_ref: "src-bad", locator_kind: "guessed" }),
        source({ source_ref: "", chunk_id: "chunk-b", page_no: 13 }),
      ],
    } as unknown as Grounding} onOpenSource={(ref) => opened.push(ref)} />);

    openChip(view);
    const action = view.getByTestId("answer-source-open") as HTMLButtonElement;
    assert.equal(action.disabled, true);
    assert.equal(action.textContent, "原文不可打开");
    fireEvent.click(action);
    assert.deepEqual(opened, []);
  });

  await test("no internal identifier reaches the DOM, popover included", () => {
    const view = render(<AnswerSources grounding={used} onOpenSource={() => {}} />);
    openChip(view);
    openChip(view, 1);
    // Portalled popover content lives outside the root node, so scan the document.
    const html = dom.window.document.body.innerHTML;
    assert.ok(html.includes("查看原文"), "popover content should be in the scanned markup");
    for (const secret of ["src-1", "src-2", "chunk-abc", "doc-1", "doc-2", "source_ref"]) {
      assert.equal(html.includes(secret), false, `leaked ${secret}`);
    }
  });

  await test("nothing renders without sources, or when the answer adopted none", () => {
    for (const grounding of [
      null,
      undefined,
      { status: "not_used", scope: "system_kb", sources: [] } as unknown as Grounding,
      { status: "error", scope: "system_kb", sources: [] } as unknown as Grounding,
      { status: "unavailable", scope: "system_kb", sources: [] } as unknown as Grounding,
      { status: "used", scope: "system_kb", sources: [] } as unknown as Grounding,
      { status: "used", scope: "system_kb", sources: [source({ locator_kind: "guessed" })] } as unknown as Grounding,
    ]) {
      const view = render(<AnswerSources grounding={grounding} onOpenSource={() => {}} />);
      assert.equal(view.queryByTestId("answer-sources"), null);
      cleanup();
    }
  });
}

run().then(() => {
  if (failed > 0) process.exit(1);
  console.log(`${passed} passed, ${failed} failed`);
});
