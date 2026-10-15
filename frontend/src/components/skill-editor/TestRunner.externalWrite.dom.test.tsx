/**
 * A saved-version test never reaches a bound external write unconfirmed.
 * Run with: npx tsx "src/components/skill-editor/TestRunner.externalWrite.dom.test.tsx"
 *
 * The Skill editor's write confirmation is only worth anything if the run entry
 * actually honours it: the veto has to stop the request *before* it leaves the
 * browser, the resumed run has to carry the chosen mode, and the draft 试跑 must
 * never carry one at all.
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
  requestAnimationFrame: (cb: FrameRequestCallback) => dom.window.setTimeout(() => cb(0), 0),
  cancelAnimationFrame: (id: number) => dom.window.clearTimeout(id),
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  // jsdom in this runner exposes no storage, and `userHeaders()` reads it on
  // every request; without it the run fails before the request is built.
  localStorage: {
    getItem: () => null,
    setItem: () => undefined,
    removeItem: () => undefined,
  },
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

type Request = { url: string; body: Record<string, unknown> };
const requests: Request[] = [];

Object.defineProperty(globalThis, "fetch", {
  configurable: true,
  value: async (url: string, init: { body: string }) => {
    requests.push({ url: String(url), body: JSON.parse(init.body) as Record<string, unknown> });
    // An empty terminal stream: the panel only has to finish, not to render.
    return {
      ok: true,
      headers: { get: () => null },
      body: { getReader: () => ({ read: async () => ({ done: true, value: undefined }) }) },
      text: async () => "",
    };
  },
});

const { default: TestRunner } = require("./TestRunner") as typeof import("./TestRunner");

let container: HTMLElement;
let root: ReactRoot;

function props(overrides: Record<string, unknown> = {}) {
  return {
    promptTemplate: "写一段说明",
    inputs: { question: "你好" },
    modelConfig: {} as never,
    skillId: "sk_1",
    skillVersionId: "sv_1",
    savedVersionPreview: true,
    ...overrides,
  } as Parameters<typeof TestRunner>[0];
}

function mount(overrides: Record<string, unknown> = {}) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => { root.render(React.createElement(TestRunner, props(overrides))); });
}

function rerender(overrides: Record<string, unknown> = {}) {
  act(() => { root.render(React.createElement(TestRunner, props(overrides))); });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
  requests.length = 0;
}

function runButton(): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find(
    (item) => (item.textContent ?? "").includes("运行"),
  );
  assert.ok(found, "the run entry is rendered");
  return found as HTMLButtonElement;
}

let passed = 0;
const queue: Array<() => Promise<void>> = [];
function test(name: string, fn: () => Promise<void> | void) {
  queue.push(async () => {
    await fn();
    cleanup();
    passed += 1;
    console.log(`  ✓ ${name}`);
  });
}

async function settle() {
  // A token-started run begins on the next task (StrictMode-safe), so wait one.
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
}

test("a vetoed run sends nothing at all", async () => {
  mount({ beforeRun: () => false, runtimeOptions: {} });
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 0, "no request may leave the browser before confirmation");
});

test("the confirmed run carries the chosen write mode", async () => {
  mount({ beforeRun: () => true, runtimeOptions: { external_write_test_mode: "real" } });
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 1);
  assert.match(requests[0].url, /\/skill-editor\/sk_1\/versions\/sv_1\/preview-stream$/);
  assert.deepEqual(requests[0].body.runtime_options, { external_write_test_mode: "real" });
});

test("confirming resumes the run the veto stopped, without a second click", async () => {
  // What the editor does: veto → open the dialog → set the mode → bump the
  // token. The token is the resume, so the user does not press 运行 twice.
  let mode: string | null = null;
  mount({ beforeRun: () => mode !== null, runtimeOptions: {}, autoRunToken: 0 });
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 0);

  mode = "sample";
  rerender({
    beforeRun: () => mode !== null,
    runtimeOptions: { external_write_test_mode: "sample" },
    autoRunToken: 1,
  });
  await settle();
  assert.equal(requests.length, 1, "the token resumed exactly one run");
  assert.deepEqual(requests[0].body.runtime_options, { external_write_test_mode: "sample" });

  // The same token must not run again on an unrelated re-render.
  rerender({
    beforeRun: () => mode !== null,
    runtimeOptions: { external_write_test_mode: "sample" },
    autoRunToken: 1,
  });
  await settle();
  assert.equal(requests.length, 1);
});

test("a draft test never carries a write mode, and is never vetoed", async () => {
  mount({ savedVersionPreview: false, runtimeOptions: {}, beforeRun: () => true });
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 1);
  assert.match(requests[0].url, /\/skill-editor\/test-prompt$/);
  assert.equal(
    requests[0].body.runtime_options,
    undefined,
    "the draft route has no run to attach a write mode to",
  );
});

test("a caller with no veto behaves exactly as before", async () => {
  mount({ runtimeOptions: {} });
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0].body.runtime_options, {});
});

void (async () => {
  for (const run of queue) await run();
  console.log(`test runner external write: ${passed} passed`);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
