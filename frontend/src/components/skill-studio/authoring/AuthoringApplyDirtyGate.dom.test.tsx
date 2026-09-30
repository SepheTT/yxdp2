/**
 * Apply never creates the object from a candidate the user has already changed.
 * Run with: npx tsx "src/components/skill-studio/authoring/AuthoringApplyDirtyGate.dom.test.tsx"
 *
 * The failure this pins: the candidate view kept its canvas edit locally, the
 * panel's Apply only looked at the server session, and Apply sends
 * `session.revision`. Pressing 应用草稿 after editing therefore applied the
 * *previous* candidate, silently dropped what was on screen, and still moved the
 * page to 「已应用 · 未发布」.
 *
 * The real panel is mounted here with a candidate view that reports dirty
 * through the same `renderCandidate` contract both entries (create and revise)
 * use, so what is asserted is the production wiring rather than a copy of it.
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
let applyResult: unknown = { skill_id: "sk_1", skill_version_id: "sv_2", editor_url: "/x" };
let candidateResult: (() => unknown) | null = null;
/** The entry under test; the fakes must echo it, not flip create/revise. */
let currentOperation: "create" | "revise" = "create";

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
      return {
        ...session({ operation: currentOperation }),
        state: "applied_unpublished",
        apply_result: applyResult,
      };
    },
    submitGeneralAuthoringCandidate: async (...args: unknown[]) => {
      calls.push({ name: "candidate", args });
      if (candidateResult) return candidateResult();
      return { ...session({ operation: currentOperation }), revision: 2 };
    },
    runGeneralAuthoringTurn: async () => session(),
    cancelGeneralAuthoringTurn: async () => session(),
    discardGeneralAuthoringSession: async () => ({ ...session(), state: "discarded" }),
    undoGeneralAuthoringSession: async () => session(),
  },
} as never;

const { AuthoringSessionPanel } = require("./AuthoringSessionPanel") as
  typeof import("./AuthoringSessionPanel");

type Session = Parameters<typeof AuthoringSessionPanel>[0]["session"];

function session(overrides: Record<string, unknown> = {}): Session {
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

/**
 * Stands in for the candidate view: it reports dirty through exactly the
 * `renderCandidate(session, api)` contract the real one uses, and "saving"
 * goes through the same candidate CAS call.
 */
function Candidate({
  onDirtyChange,
  onSessionChange,
  current,
  resetOnRevision = true,
}: {
  onDirtyChange: (dirty: boolean) => void;
  onSessionChange: (next: Session) => void;
  current: Session;
  /** Off for the defence-in-depth case: a view that forgets to reset. */
  resetOnRevision?: boolean;
}) {
  const [dirty, setDirty] = React.useState(false);
  const [failed, setFailed] = React.useState<string | null>(null);
  React.useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  React.useEffect(() => {
    if (resetOnRevision) setDirty(false);
  }, [current.revision, resetOnRevision]);
  const api = require("@/lib/api") as {
    submitGeneralAuthoringCandidate: (id: string, body: unknown) => Promise<Session>;
  };
  return React.createElement(
    "div",
    null,
    React.createElement("button", {
      "data-action": "edit-canvas", onClick: () => setDirty(true),
    }, "改画布"),
    React.createElement("button", {
      "data-action": "save-candidate",
      onClick: async () => {
        try {
          const next = await api.submitGeneralAuthoringCandidate(current.session_id, {
            expected_revision: current.revision,
            candidate: current.current,
          });
          onSessionChange(next);
          setDirty(false);
        } catch (error) {
          setFailed(error instanceof Error ? error.message : String(error));
        }
      },
    }, "保存到草稿"),
    failed ? React.createElement("p", { "data-testid": "save-failed" }, failed) : null,
  );
}

function Harness({
  initial,
  resetOnRevision = true,
}: {
  initial: Session;
  resetOnRevision?: boolean;
}) {
  const [current, setCurrent] = React.useState(initial);
  // A new `initial` means the host committed a revision (a chat turn, an undo,
  // another tab), which is what the panel has to react to.
  React.useEffect(() => { setCurrent(initial); }, [initial]);
  return React.createElement(AuthoringSessionPanel, {
    session: current,
    onSessionChange: setCurrent,
    renderCandidate: (active: Session, helpers: { onDirtyChange: (dirty: boolean) => void }) =>
      React.createElement(Candidate, {
        current: active,
        onSessionChange: setCurrent,
        onDirtyChange: helpers.onDirtyChange,
        resetOnRevision,
      }),
  } as Parameters<typeof AuthoringSessionPanel>[0]);
}

let container: HTMLElement;
let root: ReactRoot;

function mount(initial: Session) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => { root.render(React.createElement(Harness, { initial })); });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
  calls.length = 0;
  candidateResult = null;
}

function button(label: string): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find(
    (item) => (item.textContent ?? "").trim() === label,
  );
  assert.ok(found, `the ${label} action exists`);
  return found as HTMLButtonElement;
}

function action(name: string): HTMLButtonElement {
  const found = container.querySelector<HTMLButtonElement>(`[data-action="${name}"]`);
  assert.ok(found, `${name} exists`);
  return found as HTMLButtonElement;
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

for (const operation of ["create", "revise"] as const) {
  const applyLabel = operation === "create" ? "应用草稿" : "应用更改";
  const base = () => {
    currentOperation = operation;
    return session(
      operation === "revise"
        ? { operation, base: { skill_id: "sk_1", version_id: "sv_1", skill_name: "旧版" } }
        : { operation },
    );
  };

  test(`[${operation}] an uncommitted canvas edit disables Apply and says why`, async () => {
    mount(base());
    assert.equal(button(applyLabel).disabled, false, "a clean draft can be applied");

    await act(async () => { action("edit-canvas").click(); });
    assert.equal(button(applyLabel).disabled, true);
    const note = container.querySelector('[data-testid="authoring-apply-dirty"]');
    assert.ok(note, "the reason is on screen, not just in the disabled state");
    assert.match(note?.textContent ?? "", /保存到草稿/);

    // And nothing was sent: the object is not created from the old candidate.
    assert.deepEqual(calls.filter((call) => call.name === "apply"), []);
  });

  test(`[${operation}] Apply becomes available only after the save updates the revision`, async () => {
    mount(base());
    await act(async () => { action("edit-canvas").click(); });
    assert.equal(button(applyLabel).disabled, true);

    await act(async () => { action("save-candidate").click(); });
    await settle();
    const saved = calls.find((call) => call.name === "candidate");
    assert.ok(saved, "saving goes through the candidate owner, not a second path");
    assert.equal((saved!.args[1] as { expected_revision: number }).expected_revision, 1);

    assert.equal(button(applyLabel).disabled, false);
    await act(async () => { button(applyLabel).click(); });
    await settle();
    const applied = calls.find((call) => call.name === "apply");
    assert.ok(applied, "only now is the object created");
    assert.equal(
      (applied!.args[1] as { expected_revision: number }).expected_revision,
      2,
      "and from the revision the save produced, never the stale one",
    );
  });

  test(`[${operation}] a rejected save leaves Apply blocked`, async () => {
    candidateResult = () => { throw new Error("revision_conflict"); };
    mount(base());
    await act(async () => { action("edit-canvas").click(); });
    await act(async () => { action("save-candidate").click(); });
    await settle();

    assert.ok(container.querySelector('[data-testid="save-failed"]'), "the failure is visible");
    assert.equal(button(applyLabel).disabled, true, "a failed save must not unblock Apply");
    assert.deepEqual(calls.filter((call) => call.name === "apply"), []);
  });
}

test("a committed revision clears the block even if the view forgets to", async () => {
  currentOperation = "create";
  // Defence in depth: the panel drops the flag on a new revision itself, so a
  // candidate view that forgets to reset cannot leave Apply stuck forever.
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root.render(React.createElement(Harness, { initial: session(), resetOnRevision: false }));
  });
  await act(async () => { action("edit-canvas").click(); });
  assert.equal(button("应用草稿").disabled, true);

  act(() => {
    root.render(React.createElement(Harness, {
      initial: session({ revision: 3 }), resetOnRevision: false,
    }));
  });
  await settle();
  assert.equal(button("应用草稿").disabled, false);
});

test("evidence warning is visible and leaves Apply enabled", async () => {
  currentOperation = "create";
  const message = "草稿要求引用外部依据（指南、规范或说明书），但未绑定知识来源；运行时依据将无法核实";
  mount(session({ object_type: "skill", validation: { blocking: [], warnings: [{ code: "evidence_source_missing", message }] } }));
  assert.equal(container.querySelector('[data-testid="authoring-validation-warnings"]')?.textContent, message);
  assert.equal(button("应用草稿").disabled, false);
});

void (async () => {
  for (const run of queue) await run();
  console.log(`authoring apply dirty gate: ${passed} passed`);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
