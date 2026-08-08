/**
 * Apply waits until the host has actually said which external systems exist.
 * Run with: npx tsx "src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx"
 *
 * The failure this pins: the catalog was a bare `Map` that started empty and
 * went back to empty on failure, so "still loading", "could not load" and "this
 * operation really is gone" were the same value. Step 3 therefore printed
 * 「请联系信息中心配置该操作」 while the request was in flight, and Apply stayed
 * enabled through all three — the user could create the object before ever
 * seeing 「将使用：系统 > 业务操作」.
 *
 * The real `AuthoringSessionPanel` and the real `AuthoringCandidateView` are
 * mounted here (only the catalog fetch and the session API are injected), so
 * "no Apply request was sent" is observed rather than inferred. Both candidate
 * types go through the same owner, so the Workflow case proves it is not a
 * Skill-only patch.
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
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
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

/** Every session write the panel can make, recorded instead of sent. */
const calls: Array<{ name: string; args: unknown[] }> = [];

/** How the V2 node catalog resolves for the test currently running. */
const NODE_CATALOG = require("@/components/skill-editor/workflow-mode/v2/__fixtures__/workflow-v2-catalog.json");
let nodeCatalog: () => Promise<unknown> = async () => NODE_CATALOG;

const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api") as Record<string, unknown>;
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ...realApi,
    applyGeneralAuthoringSession: async (...args: unknown[]) => {
      calls.push({ name: "apply", args });
      return { ...skillSession(), state: "applied_unpublished" };
    },
    submitGeneralAuthoringCandidate: async (...args: unknown[]) => {
      calls.push({ name: "candidate", args });
      return skillSession();
    },
    runGeneralAuthoringTurn: async () => skillSession(),
    cancelGeneralAuthoringTurn: async () => skillSession(),
    discardGeneralAuthoringSession: async () => skillSession(),
    undoGeneralAuthoringSession: async () => skillSession(),
    // The V2 *node* catalog is a second, independent host read. The step list
    // needs it; the external-operation gate must not, which is what the
    // node-catalog cases below drive.
    getWorkflowV2NodeCatalog: () => nodeCatalog(),
  },
} as never;

const { AuthoringSessionPanel } = require("./AuthoringSessionPanel") as
  typeof import("./AuthoringSessionPanel");
const { AuthoringCandidateView } = require("./AuthoringCandidateView") as
  typeof import("./AuthoringCandidateView");

type Session = Parameters<typeof AuthoringSessionPanel>[0]["session"];

const OPERATION_CATALOG = {
  connections: [{
    connection_id: "conn_ticket",
    display_name: "院内工单系统",
    operations: [{
      operation_id: "create_ticket", display_name: "创建工单", effect: "write",
      request_fields: [], response_fields: [],
    }],
  }],
} as never;

function base(overrides: Record<string, unknown> = {}): Session {
  return {
    session_id: "sess_1",
    request_id: "req_1",
    object_type: "skill",
    operation: "create",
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
    ...overrides,
  } as unknown as Session;
}

/** A Skill draft that binds one managed write operation. */
function skillSession(binding = { connection_id: "conn_ticket", operation_id: "create_ticket" }): Session {
  return base({
    current: {
      display_name: "工单助手",
      description: "根据问题开工单",
      skill_spec: {
        runtime_mode: "default",
        prompt_template: "请开工单",
        external_operations: binding ? [binding] : [],
        input_schema: { source: "prompt_editor", fields: [{ key: "q", label: "问题", type: "text", required: true }] },
        output_schema: { source: "prompt_editor", fields: [], result_contract: { kind: "text", description: "回执" } },
      },
      environment_requirements: [],
    },
  });
}

/** A Workflow V2 draft whose one step writes to the same operation. */
function workflowSession(binding = { connection_id: "conn_ticket", operation_id: "create_ticket" }): Session {
  return base({
    object_type: "workflow",
    workflow_format: "general_workflow_v2",
    current: {
      display_name: "开工单流程",
      description: "收到问题就开工单",
      workflow_spec: {
        format: "general_workflow_v2",
        workflow_definition: {
          format: "general_workflow_v2",
          schema_version: 1,
          nodes: [
            {
              id: "start_1", type: "start_input", node_version: 1, label: "开始",
              position: { x: 0, y: 0 },
              config: { fields: [{ key: "q", label: "问题", type: "text", required: true, description: "" }] },
              error_policy: { mode: "stop", max_attempts: 1 },
            },
            {
              id: "act_1", type: "external_action", node_version: 1, label: "开工单",
              position: { x: 200, y: 0 },
              config: { ...binding, effect: "write", input_mapping: [] },
              error_policy: { mode: "stop", max_attempts: 1 },
            },
            {
              id: "output_1", type: "output", node_version: 1, label: "输出",
              position: { x: 400, y: 0 },
              config: {
                fields: [{
                  key: "answer", label: "回执", primary: true, nullable: false,
                  value_ref: { scope: "node", node_id: "act_1", output_key: "status", path: [] },
                }],
              },
              error_policy: { mode: "stop", max_attempts: 1 },
            },
          ],
          edges: [
            { id: "e1", source: "start_1", source_port: "default", target: "act_1", target_port: "control" },
            { id: "e2", source: "act_1", source_port: "default", target: "output_1", target_port: "control" },
          ],
          frozen_dependencies: null,
        },
      },
      environment_requirements: [],
    },
  });
}

/** The same shape, minus the external step: nothing to wait for. */
function workflowWithoutExternalStep(): Session {
  const withStep = workflowSession() as unknown as {
    current: { workflow_spec: { workflow_definition: { nodes: unknown[]; edges: unknown[] } } };
  };
  const definition = withStep.current.workflow_spec.workflow_definition;
  return {
    ...(withStep as unknown as Session),
    current: {
      ...(withStep.current as unknown as Record<string, unknown>),
      workflow_spec: {
        format: "general_workflow_v2",
        workflow_definition: {
          ...definition,
          nodes: definition.nodes.filter((node) => (node as { id: string }).id !== "act_1"),
          edges: [{
            id: "e1", source: "start_1", source_port: "default",
            target: "output_1", target_port: "control",
          }],
        },
      },
    },
  } as unknown as Session;
}

let container: HTMLElement;
let root: ReactRoot;

function mount(session: Session, loadOperationCatalog: () => Promise<never>) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root.render(React.createElement(AuthoringSessionPanel, {
      session,
      onSessionChange: () => undefined,
      // Exactly the wiring both entries use.
      renderCandidate: (active: Session, api: {
        onDirtyChange: (dirty: boolean) => void;
        onApplyBlockerChange: (reason: string | null) => void;
      }) => React.createElement(AuthoringCandidateView, {
        session: active,
        onSessionChange: () => undefined,
        onDirtyChange: api.onDirtyChange,
        onApplyBlockerChange: api.onApplyBlockerChange,
        loadOperationCatalog,
      } as Parameters<typeof AuthoringCandidateView>[0]),
    } as Parameters<typeof AuthoringSessionPanel>[0]));
  });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
  calls.length = 0;
  nodeCatalog = async () => NODE_CATALOG;
}

/** A promise the test resolves by hand, to hold a host read in flight. */
function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((settle) => { resolve = settle; });
  return { promise, resolve };
}

function applyButton(): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find(
    (item) => (item.textContent ?? "").trim() === "应用草稿",
  );
  assert.ok(found, "the apply action exists");
  return found as HTMLButtonElement;
}

function blockedNote(): string {
  return container.querySelector('[data-testid="authoring-apply-blocked"]')?.textContent ?? "";
}

async function settle() {
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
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

// --- Skill candidate: the four catalog states -------------------------------

test("[skill] first frame, catalog in flight: Apply is disabled and nothing is sent", async () => {
  let release: (value: never) => void = () => undefined;
  const pending = new Promise<never>((resolve) => { release = resolve; });
  mount(skillSession(), () => pending);

  // No await: this is the very frame the old wiring allowed Apply on.
  assert.equal(applyButton().disabled, true);
  assert.match(blockedNote(), /正在确认/, "the reason is the catalog, not an unsaved edit");
  assert.equal(
    container.querySelector('[data-testid="authoring-apply-dirty"]'), null,
    "and it is never disguised as 「画布未保存」",
  );
  // The premature 「请联系信息中心配置该操作」 must not be on screen yet either.
  assert.equal(container.querySelector('[data-testid="authoring-skill-operations-missing"]'), null);

  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, [], "a disabled Apply sends nothing");

  await act(async () => { release(OPERATION_CATALOG); await Promise.resolve(); });
  assert.equal(applyButton().disabled, false, "and it unblocks once the host has answered");
});

test("[skill] a catalog that fails to load disables Apply with a recoverable reason", async () => {
  mount(skillSession(), async () => { throw new Error("boom"); });
  await settle();
  assert.equal(applyButton().disabled, true);
  assert.match(blockedNote(), /读不到可用操作清单/);
  assert.match(blockedNote(), /信息中心/);
  // A failed read is not "this operation is gone".
  assert.equal(container.querySelector('[data-testid="authoring-skill-operations-missing"]'), null);
  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, []);
});

test("[skill] ready but the operation is gone: named as a fix, Apply disabled", async () => {
  mount(skillSession(), async () => ({ connections: [] } as never));
  await settle();
  assert.equal(applyButton().disabled, true);
  assert.match(blockedNote(), /外部操作当前不可用/);
  const missing = container.querySelector('[data-testid="authoring-skill-operations-missing"]');
  assert.ok(missing, "and the draft says which part is affected");
  assert.match(missing?.textContent ?? "", /请联系信息中心配置该操作/);
  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, []);
});

test("[skill] ready and resolved: the business names are shown and Apply runs", async () => {
  mount(skillSession(), async () => OPERATION_CATALOG);
  await settle();
  const named = container.querySelector('[data-testid="authoring-skill-operations"]');
  assert.ok(named, "the operations are named before Apply");
  assert.match(named?.textContent ?? "", /将使用：院内工单系统 > 创建工单/);
  assert.ok(!(named?.textContent ?? "").includes("conn_ticket"), "never a raw id");
  assert.equal(blockedNote(), "");
  assert.equal(applyButton().disabled, false);

  await act(async () => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls.map((call) => call.name), ["apply"]);
});

test("[skill] a draft that binds nothing never waits on the catalog", async () => {
  let release: (value: never) => void = () => undefined;
  const pending = new Promise<never>((resolve) => { release = resolve; });
  mount(skillSession(null as never), () => pending);
  assert.equal(applyButton().disabled, false, "an unbound draft is not held up");
  assert.equal(blockedNote(), "");
  await act(async () => { release(OPERATION_CATALOG); await Promise.resolve(); });
});

// --- Workflow V2 candidate: the same owner ----------------------------------

test("[workflow] the same blocker applies to a V2 candidate", async () => {
  mount(workflowSession(), async () => { throw new Error("boom"); });
  await settle();
  assert.equal(applyButton().disabled, true, "not a Skill-only patch");
  assert.match(blockedNote(), /读不到可用操作清单/);
  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, []);
});

test("[workflow] ready and resolved: the step names its system and Apply runs", async () => {
  mount(workflowSession(), async () => OPERATION_CATALOG);
  await settle();
  const named = container.querySelector('[data-testid="authoring-workflow-operations"]');
  assert.ok(named, "the flow's external systems are named");
  assert.match(named?.textContent ?? "", /写入：院内工单系统 > 创建工单/);
  assert.equal(blockedNote(), "");
  assert.equal(applyButton().disabled, false);
  await act(async () => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls.map((call) => call.name), ["apply"]);
});

test("[workflow] ready but the operation is gone: Apply disabled, nothing sent", async () => {
  mount(workflowSession(), async () => ({ connections: [] } as never));
  await settle();
  assert.equal(applyButton().disabled, true);
  assert.match(blockedNote(), /外部操作当前不可用/);
  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, []);
});

// --- P1-46: the gate must not wait on the *node* catalog --------------------
// The step projection needs the V2 node catalog; the external-operation facts do
// not. Deriving them from the projection made "the node catalog has not arrived"
// look like "this flow calls nothing", so Apply opened on a flow with an
// unverified external write.

test("[workflow] node catalog pending + operation catalog pending: Apply disabled from the first frame", async () => {
  const nodes = deferred<unknown>();
  const operations = deferred<never>();
  nodeCatalog = () => nodes.promise;
  mount(workflowSession(), () => operations.promise);

  // No await: the first interactive frame, with both host reads outstanding.
  assert.equal(applyButton().disabled, true);
  assert.match(blockedNote(), /正在确认/);
  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, [], "no apply request may be sent");

  // The step list is still unavailable, and that must not unblock anything.
  await act(async () => { operations.resolve(OPERATION_CATALOG); await Promise.resolve(); });
  assert.equal(applyButton().disabled, false, "the operation catalog alone decides");
  await act(async () => { nodes.resolve(NODE_CATALOG); await Promise.resolve(); });
});

test("[workflow] node catalog pending, operations ready: the systems are named before Apply opens", async () => {
  const nodes = deferred<unknown>();
  nodeCatalog = () => nodes.promise;
  mount(workflowSession(), async () => OPERATION_CATALOG);
  await settle();

  // The step list cannot be drawn yet — it needs the node catalog — but what
  // this flow will call is readable regardless.
  const steps = container.querySelector('[data-testid="authoring-workflow-steps"]');
  assert.match(steps?.textContent ?? "", /还没有步骤/, "the step list is still empty");
  const named = container.querySelector('[data-testid="authoring-workflow-operations"]');
  assert.ok(named, "the external systems are shown without the node catalog");
  assert.match(named?.textContent ?? "", /写入：院内工单系统 > 创建工单/);
  assert.equal(blockedNote(), "");
  assert.equal(applyButton().disabled, false, "named first, then allowed");

  await act(async () => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls.map((call) => call.name), ["apply"]);
  await act(async () => { nodes.resolve(NODE_CATALOG); await Promise.resolve(); });
});

test("[workflow] node catalog failed, operation catalog failed: still disabled, nothing sent", async () => {
  nodeCatalog = async () => { throw new Error("node catalog down"); };
  mount(workflowSession(), async () => { throw new Error("operation catalog down"); });
  await settle();
  assert.equal(applyButton().disabled, true, "a permanently missing node catalog cannot open the gate");
  assert.match(blockedNote(), /读不到可用操作清单/);
  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, []);
});

test("[workflow] node catalog failed, operation gone: disabled with the operation reason", async () => {
  nodeCatalog = async () => { throw new Error("node catalog down"); };
  mount(workflowSession(), async () => ({ connections: [] } as never));
  await settle();
  assert.equal(applyButton().disabled, true);
  assert.match(blockedNote(), /外部操作当前不可用/);
  act(() => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls, []);
});

test("[workflow] a flow with no external step never waits on either catalog", async () => {
  const nodes = deferred<unknown>();
  const operations = deferred<never>();
  nodeCatalog = () => nodes.promise;
  mount(workflowWithoutExternalStep(), () => operations.promise);
  assert.equal(applyButton().disabled, false, "an unbound flow is not held up");
  assert.equal(blockedNote(), "");
  await act(async () => { applyButton().click(); });
  await settle();
  assert.deepEqual(calls.map((call) => call.name), ["apply"]);
  await act(async () => {
    operations.resolve(OPERATION_CATALOG);
    nodes.resolve(NODE_CATALOG);
    await Promise.resolve();
  });
});

void (async () => {
  for (const run of queue) await run();
  console.log(`authoring operation catalog gate: ${passed} passed`);
})().catch((error) => {
  // Only the message: an assertion whose `actual` is a jsdom node would
  // otherwise be serialised with its whole parent chain, document and window,
  // which exhausts memory before anything is printed.
  console.error(error instanceof Error ? `${error.name}: ${error.message}` : String(error));
  process.exit(1);
});
