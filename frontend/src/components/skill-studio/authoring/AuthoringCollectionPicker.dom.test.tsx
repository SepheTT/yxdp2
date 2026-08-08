/**
 * 资料库 selection, on real DOM.
 * Run with: npx tsx "src/components/skill-studio/authoring/AuthoringCollectionPicker.dom.test.tsx"
 *
 * Two halves of the same promise:
 *  - step 2 offers the host's member-safe folder catalog and hands back ids;
 *  - step 3 shows what the host resolved — name, usability, document count —
 *    and never re-derives any of it in the browser.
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
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const { act } = React;
// `react-dom/client` ships no types in this build, so the two members this test
// uses are declared here rather than pulling in a dependency for one import.
type ReactRoot = { render(node: React.ReactNode): void; unmount(): void };
const { createRoot } = require("react-dom/client") as {
  createRoot(container: Element | DocumentFragment): ReactRoot;
};
const { AuthoringCollectionPicker } = require("./AuthoringCollectionPicker") as
  typeof import("./AuthoringCollectionPicker");
const { AuthoringSessionPanel } = require("./AuthoringSessionPanel") as
  typeof import("./AuthoringSessionPanel");
const { MAX_AUTHORING_COLLECTIONS } = require("./authoring-collection-selection") as
  typeof import("./authoring-collection-selection");

type Catalog = { collections: Array<Record<string, unknown>> };

const CATALOG: Catalog = {
  collections: [
    { id: "fold_policy", display_name: "制度库", ready: true, reason_code: null, document_count: 12 },
    { id: "fold_draft", display_name: "临时库", ready: false, reason_code: "workflow_knowledge_not_indexed", document_count: 0 },
    { id: "fold_faq", display_name: "问答库", ready: true, reason_code: null, document_count: 3 },
  ],
};

let container: HTMLElement;
let root: ReturnType<typeof createRoot>;

function mount(element: React.ReactElement) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => { root.render(element); });
}

function rerender(element: React.ReactElement) {
  act(() => { root.render(element); });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
}

let passed = 0;
const queue: Array<() => Promise<void>> = [];
function test(name: string, fn: () => void | Promise<void>) {
  queue.push(async () => {
    await fn();
    cleanup();
    passed += 1;
    console.log(`  ✓ ${name}`);
  });
}

/** Let the injected catalog promise — and the state update it schedules — land. */
async function settle() {
  await act(async () => { await Promise.resolve(); });
}

function picker(props: Partial<Parameters<typeof AuthoringCollectionPicker>[0]> = {}) {
  return React.createElement(AuthoringCollectionPicker, {
    selected: [],
    onChange: () => undefined,
    loadCatalog: async () => CATALOG as never,
    ...props,
  } as Parameters<typeof AuthoringCollectionPicker>[0]);
}

function options(): HTMLButtonElement[] {
  return [...container.querySelectorAll<HTMLButtonElement>("button[data-collection-id]")];
}

function optionFor(id: string): HTMLButtonElement {
  const found = options().find((item) => item.dataset.collectionId === id);
  assert.ok(found, `option ${id} is rendered`);
  return found as HTMLButtonElement;
}

test("the folder list comes from the host catalog, with its own readiness", async () => {
  mount(picker());
  await settle();
  assert.deepEqual(options().map((item) => item.dataset.collectionId), [
    "fold_policy",
    "fold_draft",
    "fold_faq",
  ]);
  assert.match(optionFor("fold_policy").textContent ?? "", /制度库/);
  assert.match(optionFor("fold_policy").textContent ?? "", /12 份文档/);
  // A folder that is not usable says so instead of showing a count.
  assert.match(optionFor("fold_draft").textContent ?? "", /建立索引/);
  assert.ok(!(optionFor("fold_draft").textContent ?? "").includes("workflow_knowledge_not_indexed"));
});

test("ticking a folder reports the id, and only the id", async () => {
  const seen: string[][] = [];
  mount(picker({ onChange: (next: string[]) => seen.push(next) }));
  await settle();
  act(() => { optionFor("fold_faq").click(); });
  assert.deepEqual(seen, [["fold_faq"]]);
  // The parent owns the selection, so the tick only shows after it comes back.
  assert.equal(optionFor("fold_faq").dataset.picked, "false");
  rerender(picker({ selected: ["fold_faq"], onChange: (next: string[]) => seen.push(next) }));
  await settle();
  assert.equal(optionFor("fold_faq").dataset.picked, "true");
  act(() => { optionFor("fold_faq").click(); });
  assert.deepEqual(seen[1], [], "clicking a ticked folder unticks it");
});

test("an unready folder can still be picked — the server is the gate", async () => {
  const seen: string[][] = [];
  mount(picker({ onChange: (next: string[]) => seen.push(next) }));
  await settle();
  assert.equal(optionFor("fold_draft").disabled, false);
  act(() => { optionFor("fold_draft").click(); });
  assert.deepEqual(seen, [["fold_draft"]]);
});

test("at the ceiling, unpicked folders are refused and picked ones still untick", async () => {
  const full = Array.from({ length: MAX_AUTHORING_COLLECTIONS }, (_, index) => `other_${index}`);
  mount(picker({ selected: full }));
  await settle();
  assert.equal(optionFor("fold_policy").disabled, true);
  assert.ok(container.querySelector('[data-testid="authoring-collection-limit"]'));

  const seen: string[][] = [];
  const partial = [...full.slice(1), "fold_policy"];
  rerender(picker({ selected: partial, onChange: (next: string[]) => seen.push(next) }));
  await settle();
  assert.equal(optionFor("fold_policy").disabled, false, "an already-picked folder can be released");
  act(() => { optionFor("fold_policy").click(); });
  assert.deepEqual(seen[0], full.slice(1));
});

test("a catalog that cannot be read blocks nothing and says what to do", async () => {
  mount(picker({ loadCatalog: async () => { throw new Error("boom"); } }));
  await settle();
  const error = container.querySelector('[data-testid="authoring-collection-error"]');
  assert.ok(error, "the failure is visible");
  assert.match(error?.textContent ?? "", /读不到资料库列表/);
  assert.equal(options().length, 0);
});

test("no folders is a plain sentence, not an empty box", async () => {
  mount(picker({ loadCatalog: async () => ({ collections: [] } as never) }));
  await settle();
  assert.ok(container.querySelector('[data-testid="authoring-collection-empty"]'));
});

// --- step 3: what the host resolved -----------------------------------------
type Session = Parameters<typeof AuthoringSessionPanel>[0]["session"];

function session(overrides: Partial<Session> = {}): Session {
  return {
    session_id: "sess_1",
    request_id: "req_1",
    object_type: "workflow",
    operation: "create",
    state: "ready",
    revision: 1,
    current: { display_name: "流程" },
    can_undo: false,
    validation: { blocking: [] },
    workflow_format: "general_workflow_v2",
    conversation: [],
    authoring_route_ready: true,
    runtime_model_ready: true,
    resources: [],
    available_resources: [],
    resource_mode: "editable",
    ...overrides,
  } as unknown as Session;
}

function panel(overrides: Partial<Session> = {}) {
  return React.createElement(AuthoringSessionPanel, {
    session: session(overrides),
    onSessionChange: () => undefined,
  } as Parameters<typeof AuthoringSessionPanel>[0]);
}

test("step 3 lists the resolved folders apart from the attached files", () => {
  mount(panel({
    collections: [
      { collection_id: "fold_policy", display_name: "制度库", ready: true, document_count: 12 },
    ],
  } as Partial<Session>));
  const list = container.querySelector('[data-testid="authoring-collections"]');
  assert.ok(list, "the folder list is rendered");
  assert.match(list?.textContent ?? "", /制度库/);
  assert.match(list?.textContent ?? "", /12 份文档/);
  // The scope is a snapshot taken at Apply, not a live subscription, and the
  // wording has to say so — that is the audit boundary, not a nicety.
  assert.match(container.textContent ?? "", /应用这一版时/, "when the folder is captured is stated");
  assert.match(container.textContent ?? "", /整批纳入检索/);
  assert.ok(
    !/(之后|以后)[^。；]{0,20}自动(包含|加入|纳入)/.test(container.textContent ?? ""),
    "and live membership is never promised",
  );
  assert.ok(!(container.textContent ?? "").includes("fold_policy"), "the internal id is never shown");
});

test("a session with no folders shows no folder list at all", () => {
  mount(panel());
  assert.equal(container.querySelector('[data-testid="authoring-collections"]'), null);
});

test("an unready folder is marked, and named next to the server's blocking item", () => {
  mount(panel({
    collections: [
      { collection_id: "fold_draft", display_name: "临时库", ready: false, reason_code: "workflow_knowledge_not_indexed" },
      { collection_id: "fold_policy", display_name: "制度库", ready: true, document_count: 12 },
    ],
    validation: { blocking: [{ code: "workflow_knowledge_not_indexed", message: "所选知识资料还在建立索引，完成后才能测试或发布。" }] },
  } as Partial<Session>));
  const rows = [...container.querySelectorAll("[data-collection-ready]")];
  assert.deepEqual(rows.map((row) => row.getAttribute("data-collection-ready")), ["false", "true"]);
  const hints = container.querySelector('[data-testid="authoring-collection-blockers"]');
  assert.ok(hints, "the blocked folder is named");
  assert.match(hints?.textContent ?? "", /临时库/);
  assert.ok(!(hints?.textContent ?? "").includes("制度库"), "a usable folder is not blamed");

  // Apply stays disabled while the server reports a blocking item.
  const apply = [...container.querySelectorAll("button")].find(
    (item) => (item.textContent ?? "").trim() === "应用草稿",
  );
  assert.ok(apply, "the apply action exists");
  assert.equal((apply as HTMLButtonElement).disabled, true);
});

test("with nothing blocking, the folder hint is not shown and apply is available", () => {
  mount(panel({
    collections: [
      { collection_id: "fold_draft", display_name: "临时库", ready: false, reason_code: "workflow_knowledge_not_indexed" },
    ],
  } as Partial<Session>));
  assert.equal(container.querySelector('[data-testid="authoring-collection-blockers"]'), null);
  const apply = [...container.querySelectorAll("button")].find(
    (item) => (item.textContent ?? "").trim() === "应用草稿",
  );
  assert.equal((apply as HTMLButtonElement).disabled, false);
});

void (async () => {
  for (const run of queue) await run();
  console.log(`authoring collection picker: ${passed} passed`);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
