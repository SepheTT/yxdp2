/**
 * The AI-create entry follows the platform's flow flag.
 * Run with: npx tsx "src/components/skill-studio/authoring/AuthoringWorkflowFlagGate.dom.test.tsx"
 *
 * The failure this pins was found in a real browser with the host reporting
 * `general_workflow_v2=false`: step 1 still offered a clickable 「创建 Workflow」,
 * a `?kind=workflow` link walked straight into the description step, and a tab
 * that still held a stored session restored an editable V2 draft with 「应用草稿」
 * live. The rollback state must hide the entry, not present one the runtime
 * then refuses — and it must never quietly build the old format instead.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
const store = new Map<string, string>();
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
  File: dom.window.File,
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  requestAnimationFrame: (cb: FrameRequestCallback) => dom.window.setTimeout(() => cb(0), 0),
  cancelAnimationFrame: (handle: number) => dom.window.clearTimeout(handle),
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  sessionStorage: {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  },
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

/** What the host answers this mount, and what the page asked for. */
let flagResult: Record<string, unknown> = {};
let storedSession: Record<string, unknown> | null = null;
let searchKind: string | null = null;
const calls: Array<{ name: string; args: unknown[] }> = [];

const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api") as Record<string, unknown>;
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ...realApi,
    getSkillBriefOptions: async () => ({ catalog_revision: "test", workflow_available: true, templates: [], operations: [], objects: [{ id: "question", title: "资料问答", available: true }] }),
    listLibraryFolders: async () => ({ folders: [] }),
    getFeatureFlagsResult: async () => flagResult,
    getGeneralAuthoringReadiness: async () => ({
      authoring_ready: true,
      reason_code: null,
      workflow_knowledge_scope_supported: true,
    }),
    getGeneralAuthoringSession: async (...args: unknown[]) => {
      calls.push({ name: "get-session", args });
      if (!storedSession) throw new Error("no session");
      return storedSession;
    },
    createGeneralAuthoringSession: async (...args: unknown[]) => {
      calls.push({ name: "create-session", args });
      return storedSession ?? {};
    },
    runGeneralAuthoringTurn: async (...args: unknown[]) => {
      calls.push({ name: "run-turn", args });
      return storedSession ?? {};
    },
  },
} as never;

const navPath = require.resolve("next/navigation");
require.cache[navPath] = {
  id: navPath,
  filename: navPath,
  loaded: true,
  exports: {
    useRouter: () => ({ push: () => undefined, replace: () => undefined }),
    useSearchParams: () => ({ get: (key: string) => (key === "kind" ? searchKind : null) }),
  },
} as never;

const { CapabilityAuthoringShell } =
  require("./CapabilityAuthoringShell") as typeof import("./CapabilityAuthoringShell");
const { WORKFLOW_ENTRY_DISABLED_TEXT, generalAuthoringSessionReasonMessage } =
  require("./general-authoring-ui-state") as typeof import("./general-authoring-ui-state");

const SESSION_KEY = "general_authoring_session_v2";

function v2Session(): Record<string, unknown> {
  return {
    session_id: "gas_stored_v2",
    request_id: "req_1",
    object_type: "workflow",
    operation: "create",
    workflow_format: "general_workflow_v2",
    state: "ready",
    revision: 1,
    can_undo: false,
    validation: { blocking: [] },
    conversation: [],
    authoring_route_ready: true,
    runtime_model_ready: true,
    resources: [],
    available_resources: [],
    resource_mode: "editable",
    current: {
      display_name: "被恢复的流程草稿",
      description: "旧标签里存下来的草稿",
      workflow_spec: {
        format: "general_workflow_v2",
        workflow_definition: {
          format: "general_workflow_v2", schema_version: 1, nodes: [], edges: [],
          frozen_dependencies: null,
        },
      },
      environment_requirements: [],
    },
  };
}

let container: HTMLElement;
let root: ReactRoot;

async function mount() {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root.render(React.createElement(CapabilityAuthoringShell, { onChooseClinical: () => undefined }));
  });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
}

function cleanup() {
  if (!root) return;
  act(() => { root.unmount(); });
  container.remove();
  root = undefined as unknown as ReactRoot;
  calls.length = 0;
  store.clear();
  storedSession = null;
  searchKind = null;
}

const FLAG_OFF = { flags: { general_workflow_v2: false }, available: true, fromCache: false, statusUnknown: false, source: "fresh" };
const FLAG_ON = { flags: { general_workflow_v2: true }, available: true, fromCache: false, statusUnknown: false, source: "fresh" };
const FLAG_UNKNOWN = { flags: { general_workflow_v2: true }, available: false, fromCache: true, statusUnknown: true, source: "safe_default" };

function text(): string {
  return container.textContent ?? "";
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

test("[off] the multi-step entry is gone and the writing surface stays available", async () => {
  flagResult = FLAG_OFF;
  await mount();
  assert.equal(container.querySelector('[data-testid="authoring-create-workflow-card"]') === null, true, "the flow card must not render");
  assert.equal(text().includes("创建 Workflow"), false, "no flow entry, not even a disabled one");
  assert.match(text(), /写下你的需求/, "the writing surface stays available");
  assert.match(text(), /旧的临床结构化创建入口/, "the old admin entry is explicitly labelled");
  assert.equal(container.querySelector('[data-testid="authoring-workflow-unavailable"]') !== null, true, "the plain reason is shown instead");
  assert.match(text(), new RegExp(WORKFLOW_ENTRY_DISABLED_TEXT.slice(0, 12)));
});

test("[off] ?kind=workflow does not reach the description step or start anything", async () => {
  flagResult = FLAG_OFF;
  searchKind = "workflow";
  await mount();
  assert.match(text(), /写下你的需求/, "the deep link lands on the writing surface");
  assert.equal(text().includes("描述 Workflow"), false);
  assert.equal(text().includes("构建与确认 Workflow"), false);
  assert.equal(container.querySelector('[data-testid="authoring-create-workflow-card"]') === null, true, "the flow card must not render");
  assert.equal(calls.some((call) => call.name === "create-session"), false, "nothing was created");
  assert.match(text(), /你选择了多步骤处理/, "the explicit workflow intent is not silently downgraded");
  assert.ok([...container.querySelectorAll("button")].some(button => button.textContent?.includes("改为独立处理，重新核对")));
});

test("[off] a stored V2 draft is not restored, and its recovery key is dropped", async () => {
  flagResult = FLAG_OFF;
  storedSession = v2Session();
  store.set(SESSION_KEY, JSON.stringify({ sessionId: "gas_stored_v2" }));
  await mount();

  assert.ok(calls.some((call) => call.name === "get-session"), "the stored id was looked up");
  assert.equal(store.get(SESSION_KEY), undefined, "the tab's recovery key is cleared");
  assert.equal(text().includes("构建与确认"), false, "no candidate screen");
  assert.equal(text().includes("被恢复的流程草稿"), false, "the draft is not shown");
  assert.equal(
    [...container.querySelectorAll("button")].some((item) => (item.textContent ?? "").includes("应用草稿")),
    false,
    "no Apply control",
  );
  assert.match(text(), new RegExp(WORKFLOW_ENTRY_DISABLED_TEXT.slice(0, 12)), "one plain reason is shown");
});

test("[unknown] an unavailable flags answer is treated as off", async () => {
  flagResult = FLAG_UNKNOWN;
  searchKind = "workflow";
  await mount();
  assert.equal(container.querySelector('[data-testid="authoring-create-workflow-card"]') === null, true, "the flow card must not render");
  assert.equal(text().includes("描述 Workflow"), false);
});

test("[on] the flow card, the deep link and V2 restore all behave as before", async () => {
  flagResult = FLAG_ON;
  await mount();
  assert.equal(container.querySelector('[data-testid="authoring-create-workflow-card"]') !== null, true, "the card is back");
  assert.equal(container.querySelector('[data-testid="authoring-workflow-unavailable"]') === null, true, "no unavailable note while the flag is on");
  cleanup();

  flagResult = FLAG_ON;
  searchKind = "workflow";
  await mount();
  assert.equal((container.querySelector('[data-testid="authoring-create-workflow-card"]') as HTMLInputElement).checked, true, "the explicit multi-step intent stays selected");
  cleanup();

  flagResult = FLAG_ON;
  storedSession = v2Session();
  store.set(SESSION_KEY, JSON.stringify({ sessionId: "gas_stored_v2" }));
  await mount();
  assert.match(text(), /当前流程草稿/, "the stored V2 draft is restored");
  assert.equal(store.get(SESSION_KEY), JSON.stringify({ sessionId: "gas_stored_v2" }), "key kept");
});

test("[off] a refused V2 revise deep link reads as the same plain sentence", async () => {
  // The host answers `workflow_v2_disabled` (proved live against 18000 with the
  // flag off); the revise entry runs that code through the shared copy table,
  // so the page must not print the raw code at a user.
  assert.equal(generalAuthoringSessionReasonMessage("workflow_v2_disabled"), WORKFLOW_ENTRY_DISABLED_TEXT);
  assert.notEqual(generalAuthoringSessionReasonMessage("workflow_v2_disabled"), "workflow_v2_disabled");
  // A V1 revise carries no such code and is not mapped to the flow-off text.
  assert.notEqual(generalAuthoringSessionReasonMessage("base_version_conflict"), WORKFLOW_ENTRY_DISABLED_TEXT);
});

void (async () => {
  for (const item of queue) {
    await item();
  }
  console.log(`AuthoringWorkflowFlagGate: ${passed} passed`);
})().catch((error) => {
  console.error(`${(error as Error).name}: ${(error as Error).message}`);
  process.exit(1);
});
