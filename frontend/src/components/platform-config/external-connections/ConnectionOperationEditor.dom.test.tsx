/**
 * 可用操作 editor identity: the form always shows the object it will save to.
 * Run with: npx tsx "src/components/platform-config/external-connections/ConnectionOperationEditor.dom.test.tsx"
 *
 * The editor initialised its draft with `useState(() => ...)`, which runs once
 * per mount, and the workspace reused a single un-keyed instance for create /
 * edit A / edit B. Opening A and then clicking B therefore kept A's fields on
 * screen while the submit handler already targeted B — saving wrote A's
 * contract onto B, silently, with no warning anywhere.
 *
 * These tests switch the edited object for real and assert what the form shows
 * and what it hands back.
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
const { default: ConnectionOperationEditor } = require("./ConnectionOperationEditor") as
  typeof import("./ConnectionOperationEditor");

type Operation = Parameters<typeof ConnectionOperationEditor>[0]["operation"];

function operation(id: string, name: string, path: string): NonNullable<Operation> {
  return {
    operation_id: id,
    display_name: name,
    status: "enabled",
    effect: "read",
    method: "GET",
    path,
    request_fields: [],
    response_fields: [],
    sample_response: null,
    in_use_count: 0,
  } as unknown as NonNullable<Operation>;
}

const A = operation("op_a", "查询工单", "/tickets");
const B = operation("op_b", "查询库存", "/stock");

let container: HTMLElement;
let root: ReturnType<typeof createRoot>;

function mount(props: Partial<Parameters<typeof ConnectionOperationEditor>[0]>) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  render(props);
}

let submitted: unknown[] = [];

function render(props: Partial<Parameters<typeof ConnectionOperationEditor>[0]>) {
  act(() => {
    root.render(React.createElement(ConnectionOperationEditor, {
      operation: null,
      contractLocked: false,
      busy: false,
      onCancel: () => undefined,
      onSubmit: (draft: unknown) => submitted.push(draft),
      ...props,
    } as Parameters<typeof ConnectionOperationEditor>[0]));
  });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
  submitted = [];
}

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  cleanup();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

function nameField(): HTMLInputElement {
  const input = container.querySelector<HTMLInputElement>("#operation-name");
  assert.ok(input, "the name field is rendered");
  return input as HTMLInputElement;
}

/** Type into the name field the way a user would. */
function type(value: string) {
  const input = nameField();
  const setter = Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value")?.set;
  act(() => {
    setter?.call(input, value);
    input.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
  });
}

test("editing A then B shows B's current server facts, not A's", () => {
  mount({ operation: A });
  assert.equal(nameField().value, "查询工单");
  render({ operation: B });
  assert.equal(nameField().value, "查询库存", "switching re-reads the new object");
});

test("unsaved text typed into A never follows the user to B", () => {
  mount({ operation: A });
  type("我改了一半");
  assert.equal(nameField().value, "我改了一半");
  render({ operation: B });
  assert.equal(nameField().value, "查询库存", "B is never shown A's unsaved edit");
});

test("create → B shows B, and B → create shows an empty form", () => {
  mount({ operation: null });
  type("新操作草稿");
  render({ operation: B });
  assert.equal(nameField().value, "查询库存");
  render({ operation: null });
  assert.equal(nameField().value, "", "returning to create starts blank, not on B's contract");
});

test("what is submitted matches what the form is showing", () => {
  mount({ operation: A });
  type("A 的新名字");
  render({ operation: B });
  const save = [...container.querySelectorAll("button")]
    .find((item) => ["保存操作", "添加操作"].includes((item.textContent ?? "").trim()));
  assert.ok(save, "a save action exists");
  act(() => { (save as HTMLButtonElement).click(); });
  assert.equal(submitted.length, 1);
  assert.equal(
    (submitted[0] as { display_name: string }).display_name,
    "查询库存",
    "saving while B is open must not write A's contract onto B",
  );
});

test("re-rendering the same operation does not discard the user's edit", () => {
  mount({ operation: A });
  type("正在编辑");
  // A parent re-render with the same object must not reset the form; only a
  // change of *identity* does.
  render({ operation: { ...A }, busy: true });
  assert.equal(nameField().value, "正在编辑");
});

console.log(`connection operation editor identity: ${passed} passed`);
