/**
 * 业务视图: the drag gesture and the safe-reorder refusal, for real.
 * Run with: npx tsx "src/components/skill-editor/workflow-mode/v2/WorkflowV2BusinessView.dom.test.tsx"
 *
 * The frozen contract asks for a draggable handle on every business step. An
 * earlier build replaced it with two arrow buttons and then *asserted that no
 * handle existed*, so the missing gesture read as an intentional design. These
 * tests drive the real DOM instead: the handle starts a drag, dropping on
 * another step asks the caller to move it there, and a refusal from the shared
 * reorder owner surfaces as a reason rather than a silent no-op.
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
  DataTransfer: dom.window.DataTransfer,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
// The transpiled components use the classic JSX runtime, which reads a global
// `React` rather than importing one.
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const { act } = React;
// `react-dom/client` ships no types in this build, so the two members this test
// uses are declared here rather than pulling in a dependency for one import.
type ReactRoot = { render(node: React.ReactNode): void; unmount(): void };
const { createRoot } = require("react-dom/client") as {
  createRoot(container: Element | DocumentFragment): ReactRoot;
};

const { default: WorkflowV2BusinessView } = require("./WorkflowV2BusinessView") as
  typeof import("./WorkflowV2BusinessView");
const { buildCatalogIndex } = require("./workflow-v2-definition") as
  typeof import("./workflow-v2-definition");
const { moveBusinessStepTo } = require("./workflow-v2-reorder") as
  typeof import("./workflow-v2-reorder");
const rawCatalog = require("./__fixtures__/workflow-v2-catalog.json") as
  Parameters<typeof buildCatalogIndex>[0];

const catalog = buildCatalogIndex(rawCatalog);

function node(id: string, type: string, config: Record<string, unknown> = {}) {
  return {
    id,
    type: type as never,
    node_version: 1,
    label: id,
    position: { x: 0, y: 0 },
    config,
    error_policy: { mode: "stop" as const, max_attempts: 1 },
  };
}

function edge(id: string, source: string, target: string) {
  return { id, source, source_port: "default", target, target_port: "control" as const };
}

/** start → a → b → out, the shape a linear reorder is defined on. */
function chain() {
  return {
    format: "general_workflow_v2" as const,
    schema_version: 1 as const,
    nodes: [
      node("start", "start_input", { fields: [{ key: "field_1", label: "问题", type: "text", required: true }] }),
      node("a", "template_transform", { template: "A", inputs: {} }),
      node("b", "template_transform", { template: "B", inputs: {} }),
      node("out", "output", { fields: [] }),
    ],
    edges: [edge("e1", "start", "a"), edge("e2", "a", "b"), edge("e3", "b", "out")],
    frozen_dependencies: null,
  };
}

let container: HTMLElement;
let root: ReturnType<typeof createRoot>;

function render(ui: React.ReactElement) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => { root.render(ui); });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
}

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  cleanup();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

function props(overrides: Record<string, unknown> = {}) {
  return {
    definition: chain(),
    catalog,
    selectedNodeId: null,
    onSelectNode: () => undefined,
    onAddAfter: () => undefined,
    onAddBranch: () => undefined,
    onDuplicate: () => undefined,
    onDelete: () => undefined,
    onReorder: () => undefined,
    onMoveTo: () => undefined,
    onSwitchToCanvas: () => undefined,
    ...overrides,
  } as React.ComponentProps<typeof WorkflowV2BusinessView>;
}

function handleFor(nodeId: string): HTMLElement {
  const handle = container.querySelector<HTMLElement>(`[data-drag-handle="${nodeId}"]`);
  assert.ok(handle, `「${nodeId}」 has a drag handle`);
  return handle as HTMLElement;
}

function stepFor(nodeId: string): HTMLElement {
  const step = container.querySelector<HTMLElement>(`[data-business-step="${nodeId}"]`);
  assert.ok(step, `「${nodeId}」 is rendered`);
  return step as HTMLElement;
}

/**
 * jsdom ships no `DataTransfer`, so the test supplies the two members the
 * component actually uses. Everything else about the gesture is real DOM.
 */
function dragEvent(type: string, store: Map<string, string>) {
  const event = new dom.window.Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(event, "dataTransfer", {
    value: {
      effectAllowed: "",
      setData: (format: string, value: string) => store.set(format, value),
      getData: (format: string) => store.get(format) ?? "",
    },
    configurable: true,
  });
  return event;
}

/** A drag from `fromId`, dropped on `ontoId`. */
function drag(fromId: string, ontoId: string) {
  const store = new Map<string, string>();
  act(() => { handleFor(fromId).dispatchEvent(dragEvent("dragstart", store)); });
  act(() => { stepFor(ontoId).dispatchEvent(dragEvent("dragover", store)); });
  act(() => { stepFor(ontoId).dispatchEvent(dragEvent("drop", store)); });
  return store;
}

test("every business step exposes a real, draggable handle", () => {
  render(React.createElement(WorkflowV2BusinessView, props()));
  for (const id of ["start", "a", "b", "out"]) {
    assert.equal(handleFor(id).getAttribute("draggable"), "true");
  }
  // The arrows stay, as the keyboard/assistive equivalent.
  assert.ok(container.querySelector('[data-reorder="a:up"]'));
  assert.ok(container.querySelector('[data-reorder="a:down"]'));
});

test("dropping a step on another asks the caller to move it there", () => {
  const moves: Array<[string, string]> = [];
  render(React.createElement(WorkflowV2BusinessView, props({
    onMoveTo: (nodeId: string, targetNodeId: string) => moves.push([nodeId, targetNodeId]),
  })));
  drag("a", "b");
  assert.deepEqual(moves, [["a", "b"]]);
});

test("dropping a step on itself changes nothing", () => {
  const moves: Array<[string, string]> = [];
  render(React.createElement(WorkflowV2BusinessView, props({
    onMoveTo: (nodeId: string, targetNodeId: string) => moves.push([nodeId, targetNodeId]),
  })));
  drag("a", "a");
  assert.deepEqual(moves, []);
});

test("a published version cannot be dragged at all", () => {
  const moves: Array<[string, string]> = [];
  render(React.createElement(WorkflowV2BusinessView, props({
    readOnly: true,
    onMoveTo: (nodeId: string, targetNodeId: string) => moves.push([nodeId, targetNodeId]),
  })));
  assert.equal(handleFor("a").getAttribute("draggable"), "false");
  drag("a", "b");
  assert.deepEqual(moves, [], "a read-only view accepts no drop");
});

test("the drop target is marked while a drag is over it", () => {
  render(React.createElement(WorkflowV2BusinessView, props()));
  const store = new Map<string, string>();
  act(() => { handleFor("a").dispatchEvent(dragEvent("dragstart", store)); });
  act(() => { stepFor("b").dispatchEvent(dragEvent("dragover", store)); });
  assert.equal(stepFor("b").getAttribute("data-drop-target"), "true");
  assert.equal(stepFor("a").getAttribute("data-drop-target"), null, "the dragged step is not its own target");
});

// -- the move itself goes through the shared safe-reorder owner ---------------

test("a drag reaches exactly the graphs the arrows can reach", () => {
  const result = moveBusinessStepTo(chain(), catalog, "a", "b");
  assert.ok(result.ok, "adjacent linear steps may swap");
  if (result.ok) {
    const byId = new Map(result.definition.edges.map((item) => [item.id, item]));
    // start → b → a → out
    assert.equal(byId.get("e1")?.target, "b");
    assert.equal(byId.get("e2")?.source, "b");
    assert.equal(byId.get("e2")?.target, "a");
    assert.equal(byId.get("e3")?.source, "a");
  }
});

test("a drag onto a fixed step is refused with the same reason as the arrow", () => {
  // 输出 is fixed; the shared owner refuses, and the caller shows the reason.
  const result = moveBusinessStepTo(chain(), catalog, "b", "out");
  assert.equal(result.ok, false);
  if (!result.ok) assert.match(result.reason, /固定/);
});

test("a refused move leaves the definition completely untouched", () => {
  const before = chain();
  const result = moveBusinessStepTo(before, catalog, "b", "out");
  assert.equal(result.ok, false);
  assert.deepEqual(before, chain(), "nothing was mutated on the way to the refusal");
});

console.log(`workflow v2 business view drag: ${passed} passed`);
