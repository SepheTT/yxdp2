/**
 * A saved-version test can never reach a live write before the catalog is known.
 * Run with: npx tsx "src/components/skill-editor/use-external-write-run.dom.test.tsx"
 *
 * The failure this pins: an operation catalog that has not arrived yet produces
 * zero write targets — exactly like a version that writes nothing. The old
 * wiring therefore let a user switch to 「已保存版本（真实 Runtime）」 and press 运行
 * during the first fetch, with no target shown, no sample/real choice and no
 * confirmation, while the host's own default was `real`.
 *
 * The real hook is mounted here (not a copy of its logic), driven through the
 * six states the run entry can be in, and the run entry itself is the real
 * `TestRunner`, so "no request left the browser" is observed rather than
 * inferred.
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
  localStorage: { getItem: () => null, setItem: () => undefined, removeItem: () => undefined },
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const { act } = React;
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
    return {
      ok: true,
      headers: { get: () => null },
      body: { getReader: () => ({ read: async () => ({ done: true, value: undefined }) }) },
      text: async () => "",
    };
  },
});

const { useExternalWriteRunControl } = require("./use-external-write-run") as
  typeof import("./use-external-write-run");
const { default: TestRunner } = require("./TestRunner") as typeof import("./TestRunner");

const CATALOG = {
  connections: [{
    connection_id: "conn_ticket",
    display_name: "院内工单系统",
    operations: [
      {
        operation_id: "create_ticket", display_name: "创建工单", effect: "write",
        request_fields: [{ display_name: "标题" }], response_fields: [],
      },
      {
        operation_id: "query_ticket", display_name: "查询工单", effect: "read",
        request_fields: [], response_fields: [],
      },
    ],
  }],
} as never;

const WRITE = { connection_id: "conn_ticket", operation_id: "create_ticket" };
const READ = { connection_id: "conn_ticket", operation_id: "query_ticket" };

/**
 * The same wiring `SkillEditorPage` uses: the hook owns the decision, the run
 * entry asks it before starting and sends exactly what it returns.
 */
function Harness({
  bindings,
  loadCatalog,
  versionKey = "sv_1",
}: {
  bindings: Array<{ connection_id: string; operation_id: string }>;
  loadCatalog: () => Promise<never>;
  versionKey?: string;
}) {
  const control = useExternalWriteRunControl({
    savedVersionRun: true,
    bindings,
    versionKey,
    loadCatalog,
  });
  return React.createElement(
    "div",
    null,
    control.gate.kind === "blocked"
      ? React.createElement("p", { "data-testid": "blocked" }, control.gate.reason)
      : null,
    React.createElement("p", { "data-testid": "targets" }, String(control.targets.length)),
    React.createElement("p", { "data-testid": "confirm-open" }, control.confirmOpen ? "yes" : "no"),
    React.createElement("button", {
      "data-action": "confirm-sample", onClick: () => control.confirm("sample"),
    }, "sample"),
    React.createElement("button", {
      "data-action": "confirm-real", onClick: () => control.confirm("real"),
    }, "real"),
    React.createElement(TestRunner, {
      promptTemplate: "写一段说明",
      inputs: { question: "你好" },
      modelConfig: {} as never,
      skillId: "sk_1",
      skillVersionId: "sv_1",
      savedVersionPreview: true,
      autoRunToken: control.runToken,
      runtimeOptions: control.runtimeOptions,
      beforeRun: control.beforeRun,
    } as Parameters<typeof TestRunner>[0]),
  );
}

let container: HTMLElement;
let root: ReactRoot;

function mount(props: Parameters<typeof Harness>[0]) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => { root.render(React.createElement(Harness, props)); });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
  requests.length = 0;
}

function text(testId: string): string {
  return container.querySelector(`[data-testid="${testId}"]`)?.textContent ?? "";
}

function runButton(): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find(
    (item) => (item.textContent ?? "").includes("运行"),
  );
  assert.ok(found, "the run entry is rendered");
  return found as HTMLButtonElement;
}

async function settle() {
  // A token-started run begins on the next task (StrictMode-safe), so wait one.
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
}

let passed = 0;
const queue: Array<() => Promise<void>> = [];
function test(name: string, fn: () => Promise<void>) {
  queue.push(async () => {
    await fn();
    cleanup();
    passed += 1;
    console.log(`  ✓ ${name}`);
  });
}

test("pressing 运行 on first render, before the catalog arrives, sends nothing", async () => {
  let release: (value: never) => void = () => undefined;
  const pending = new Promise<never>((resolve) => { release = resolve; });
  mount({ bindings: [WRITE], loadCatalog: () => pending });

  // No await: this is the very first frame, which is when the old wiring ran.
  assert.match(text("blocked"), /稍等一下再开始测试/);
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 0, "an unknown catalog must not be run through");
  assert.equal(text("confirm-open"), "no", "and it is not disguised as a confirmation");

  // Once it lands, the same page becomes runnable through the confirmation.
  await act(async () => { release(CATALOG); await Promise.resolve(); });
  assert.equal(container.querySelector('[data-testid="blocked"]'), null);
  assert.equal(text("targets"), "1");
});

test("a catalog that fails to load is never mistaken for 'no writes'", async () => {
  mount({ bindings: [WRITE], loadCatalog: async () => { throw new Error("boom"); } });
  await settle();
  assert.match(text("blocked"), /读不到可用操作清单/);
  assert.equal(text("targets"), "0", "nothing can be named, so nothing is claimed");
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 0);
});

test("a binding the catalog no longer resolves blocks the run", async () => {
  mount({
    bindings: [{ connection_id: "conn_gone", operation_id: "op_gone" }],
    loadCatalog: async () => CATALOG,
  });
  await settle();
  assert.match(text("blocked"), /当前不可用/);
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 0);
});

test("a read-only binding runs straight away, and still states the mode", async () => {
  mount({ bindings: [READ], loadCatalog: async () => CATALOG });
  await settle();
  assert.equal(container.querySelector('[data-testid="blocked"]'), null);
  assert.equal(text("targets"), "0");
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0].body.runtime_options, { external_write_test_mode: "sample" });
});

test("a write binding runs only after the sample choice, and sends it", async () => {
  mount({ bindings: [WRITE], loadCatalog: async () => CATALOG });
  await settle();
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 0, "the first press opens the confirmation instead");
  assert.equal(text("confirm-open"), "yes");

  await act(async () => {
    container.querySelector<HTMLButtonElement>('[data-action="confirm-sample"]')?.click();
  });
  await settle();
  assert.equal(requests.length, 1, "confirming resumes the run without a second press");
  assert.deepEqual(requests[0].body.runtime_options, { external_write_test_mode: "sample" });
});

test("a real write is only ever sent after the confirmation", async () => {
  mount({ bindings: [WRITE], loadCatalog: async () => CATALOG });
  await settle();
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 0);

  await act(async () => {
    container.querySelector<HTMLButtonElement>('[data-action="confirm-real"]')?.click();
  });
  await settle();
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0].body.runtime_options, { external_write_test_mode: "real" });
  assert.match(requests[0].url, /\/skill-editor\/sk_1\/versions\/sv_1\/preview-stream$/);
});

test("switching version drops the previous choice", async () => {
  mount({ bindings: [WRITE], loadCatalog: async () => CATALOG });
  await settle();
  await act(async () => { runButton().click(); });
  await settle();
  await act(async () => {
    container.querySelector<HTMLButtonElement>('[data-action="confirm-real"]')?.click();
  });
  await settle();
  assert.equal(requests.length, 1);

  act(() => {
    root.render(React.createElement(Harness, {
      bindings: [WRITE], loadCatalog: async () => CATALOG, versionKey: "sv_2",
    }));
  });
  await settle();
  await act(async () => { runButton().click(); });
  await settle();
  assert.equal(requests.length, 1, "the other version's 真实写入 choice must not carry over");
  assert.equal(text("confirm-open"), "yes");
});

void (async () => {
  for (const run of queue) await run();
  console.log(`external write run control: ${passed} passed`);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
