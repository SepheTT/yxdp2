/**
 * The run page after a Workflow V2 publish.
 * Run with: npx tsx "src/components/skill-run/UnifiedSkillRunPage.workflowV2.dom.test.tsx"
 *
 * The failure this pins: a published flow ran correctly on the host but the run
 * page projected it as a plain Skill — 「大模型直答」, 「当前能力更适合通过对话入口
 * 使用」, a rule scope, a data-table scope, a safe-mode switch, an 附加文件 box —
 * and never rendered the 用户问题 the flow's start step requires, so the run fell
 * back to a generic text box.
 *
 * The real page is mounted; only the host reads are injected. The last case
 * mounts an ordinary general Skill through the same component, so the flow
 * branch cannot be a change that quietly rewrote the Skill page.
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
  HTMLFormElement: dom.window.HTMLFormElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  File: dom.window.File,
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  requestAnimationFrame: (callback: FrameRequestCallback) => dom.window.setTimeout(() => callback(0), 0),
  cancelAnimationFrame: (handle: number) => dom.window.clearTimeout(handle),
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

type RunConfig = import("@/lib/api").SkillRunConfigV2;

/** Every host read the page makes, and every run it would submit. */
const calls: Array<{ name: string; args: unknown[] }> = [];
let runConfig: RunConfig;

const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api") as Record<string, unknown>;
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ...realApi,
    refreshPatientRecordBeforeRun: async (version_id: string) => ({ status: 'not_needed', version_id }),
    getSkillRunConfigV2: async (...args: unknown[]) => {
      calls.push({ name: "run-config", args });
      return runConfig;
    },
    createUnifiedSkillRun: async (...args: unknown[]) => {
      calls.push({ name: "create-run", args });
      return { run_id: "run_1" };
    },
    uploadCaseFiles: async (...args: unknown[]) => {
      calls.push({ name: "upload", args });
      return ["file_uploaded_1"];
    },
    getUnifiedSkillRunDetail: async () => ({ run_id: "run_1", status: "running" }),
    getUnifiedSkillRunProgress: async () => ({
      run_id: "run_1",
      runner_scope: "general",
      status: "running",
      current_step: null,
      events: [],
      next_after_seq: 0,
      event_count: 0,
      technical_access: false,
    }),
    listSkillBindings: async (...args: unknown[]) => {
      calls.push({ name: "kb-bindings", args });
      return [];
    },
    listSkillDataTables: async (...args: unknown[]) => {
      calls.push({ name: "data-tables", args });
      return [];
    },
    listRuleCollections: async (...args: unknown[]) => {
      calls.push({ name: "rule-collections", args });
      return [];
    },
    listSkills: async () => [],
    getSkillRunsMaintenanceStatus: async () => null,
    getFeatureFlagsResult: async () => ({ flags: { chat: false } }),
  },
} as never;

const authPath = require.resolve("@/lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { user_id: "u1", role: "admin" } }) },
} as never;

const navPath = require.resolve("next/navigation");
require.cache[navPath] = {
  id: navPath,
  filename: navPath,
  loaded: true,
  exports: { useRouter: () => ({ push: () => undefined, replace: () => undefined }) },
} as never;

// The app chrome needs the sidebar provider and is not what this test is about.
const headerPath = require.resolve("@/components/layout/header");
require.cache[headerPath] = {
  id: headerPath,
  filename: headerPath,
  loaded: true,
  exports: { Header: () => React.createElement("header") },
} as never;

const { UnifiedSkillRunPage } = require("./UnifiedSkillRunPage") as typeof import("./UnifiedSkillRunPage");

function baseConfig(overrides: Partial<RunConfig>): RunConfig {
  return {
    skill_id: "skill_1",
    skill_name: "问答流程",
    skill_code: "flow_1",
    skill_category: "general",
    skill_scope: "general",
    selected_version_id: "ver_1",
    selected_version_label: "authoring-draft-v1",
    selected_version_number: 1,
    can_run: true,
    is_owner: true,
    skill_config_json: {},
    output_schema_json: {},
    ...overrides,
  } as RunConfig;
}

const FLOW_CONFIG = baseConfig({
  workflow_format: "general_workflow_v2",
  runtime_mode: "workflow",
  preferred_entry_shell: null,
  output_schema_json: { source: "workflow_v2_output", fields: [{ key: "answer", label: "回答", primary: true }] },
  input_schema: {
    source: "workflow_v2_start",
    fields: [{ key: "question", label: "用户问题", type: "text", required: true }],
  },
});

const SKILL_CONFIG = baseConfig({
  runtime_mode: "default",
  preferred_entry_shell: null,
  capability_family: "general_qa",
  input_schema: {
    source: "prompt_editor",
    fields: [{ key: "q", label: "问题", type: "textarea", required: true }],
  },
});

let container: HTMLElement;
let root: ReactRoot;

async function mount(config: RunConfig) {
  runConfig = config;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root.render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1" }));
  });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
  calls.length = 0;
}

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

test("[flow] shows 流程运行 and the start step's own field", async () => {
  await mount(FLOW_CONFIG);

  const form = container.querySelector('[data-testid="workflow-input-fields"]');
  assert.ok(form, "the flow renders its own run form");
  assert.ok(container.querySelector("#workflow-input-question"), "the start step's field is collected");
  assert.match(form?.textContent ?? "", /用户问题/);
  assert.equal(
    container.querySelector('[data-testid="general-fallback-input"]'),
    null,
    "no generic fallback box: the flow declares what it needs",
  );
  assert.match(text(), /开始运行/);
});

test("[flow] hides the chat-first hint and every generic Skill surface", async () => {
  await mount(FLOW_CONFIG);

  for (const forbidden of [
    "当前能力更适合通过对话入口使用",
    "大模型直答",
    "规则范围选择",
    "数据表范围",
    "安全模式",
    "附加文件",
    "general skill",
    "general path",
    "doc_id",
  ]) {
    assert.equal(text().includes(forbidden), false, `a flow must not show 「${forbidden}」`);
  }
  assert.equal(container.querySelector("#general-files"), null, "no attachment box without a file input");
  assert.match(text(), /已发布 第 1 版/);
  assert.equal(container.querySelector('[data-testid="workflow-run-requirements"]'),null);
  assert.equal(
    calls.some((call) => call.name === "rule-collections" || call.name === "data-tables" || call.name === "kb-bindings"),
    false,
    "a flow does not even ask for rule, table or knowledge narrowing",
  );
});

test("[flow] submits the start step's fields as structured input on the pinned version", async () => {
  await mount({ ...FLOW_CONFIG, requested_version_id: "ver_1", version_pinned: true });

  const field = container.querySelector("#workflow-input-question") as HTMLTextAreaElement;
  const setter = Object.getOwnPropertyDescriptor(dom.window.HTMLTextAreaElement.prototype, "value")?.set;
  await act(async () => {
    setter?.call(field, "为什么会这样");
    field.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
  });

  const button = [...container.querySelectorAll("button")]
    .find((item) => (item.textContent ?? "").trim() === "开始运行") as HTMLButtonElement;
  assert.ok(button, "the flow's run action exists");
  await act(async () => { button.click(); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });

  const created = calls.find((call) => call.name === "create-run");
  assert.ok(created, "the run goes through the existing Skill Run API");
  const payload = created?.args[0] as Record<string, unknown>;
  assert.deepEqual(payload.general_input, { question: "为什么会这样" });
  assert.equal(payload.skill_version_id, "ver_1", "the pinned version is the one that runs");
  assert.equal(payload.input_files, undefined, "nothing is uploaded for a flow with no file input");
  assert.equal((payload.runtime_options as Record<string, unknown>).safe_mode, false);
  assert.equal(calls.some((call) => call.name === "upload"), false);
});

test("[flow] a required field that is still empty is not submitted", async () => {
  await mount(FLOW_CONFIG);

  const button = [...container.querySelectorAll("button")]
    .find((item) => (item.textContent ?? "").trim() === "开始运行") as HTMLButtonElement;
  assert.equal(button.disabled, true, "the shared missing-fields result disables the action before submit");
  assert.match(text(), /还缺：用户问题/);
  await act(async () => { button.click(); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });

  assert.equal(calls.some((call) => call.name === "create-run"), false, "no run is created without 用户问题");
});

test("[record batch] the child's label and a multiline box are rendered from the start schema", async () => {
  for (const label of ["医保疑点", undefined]) {
    await mount({ ...FLOW_CONFIG, input_schema: { source: "workflow_v2_start", fields: [
      { key: "encounters", label: "就诊清单", type: "list<encounter>", required: true },
      { key: "focus", type: "text", ...(label ? { label } : {}), required: false },
    ] } });
    const control = container.querySelector("#workflow-input-focus");
    assert.equal(control?.tagName, "TEXTAREA");
    assert.equal(container.querySelector('label[for="workflow-input-focus"]')?.textContent, label || "关注范围");
    if (label) cleanup();
  }
});

test("[skill] an ordinary general Skill keeps its own page", async () => {
  await mount(SKILL_CONFIG);

  assert.equal(container.querySelector('[data-testid="workflow-input-fields"]'), null);
  assert.ok(container.querySelector('[data-testid="general-input-fields"]'));
  assert.equal(container.querySelector('#general-files'), null);
  assert.doesNotMatch(text(), /安全模式|当前能力更适合通过对话入口使用/);
  assert.equal(calls.some(call => call.name === "rule-collections"),false);
});

test("[skill] a one-object table Skill runs here, without the chat-first hint", async () => {
  await mount({ ...SKILL_CONFIG, table_object_skill: true });

  assert.ok(container.querySelector('[data-testid="general-input-fields"]'), "the Skill form is untouched");
  assert.equal(text().includes("当前能力更适合通过对话入口使用"), false);
});

test('[skill] optional notes allow a bound-document run without uploads', async () => {
  await mount(baseConfig({ runtime_mode: 'deep_agent', preferred_entry_shell: null,
    launch_contract: { contract_schema_version: 'v2', mode: 'job', entry_label: '开始整理',
      result_surface: 'artifact_preview', supports_inline_edit: false, export_formats: ['xlsx'], history_mode: 'runs',
      runner_scope: 'general', requires_upload: false, accepts_file_types: [], needs_case_pdf: false },
    input_schema: { source: 'prompt_editor', fields: [{ key: 'notes', label: '补充说明（可选）', type: 'textarea', required: false }] },
  } as Partial<RunConfig>));
  const button = container.querySelector('[data-testid="create-run-button"]') as HTMLButtonElement;
  assert.ok(button);
  await act(async () => { button.click(); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  const created = calls.find(call => call.name === 'create-run');
  assert.ok(created, text());
  const payload = created.args[0] as Record<string, unknown>;
  assert.equal(payload.skill_id, 'skill_1');
  assert.equal(payload.input_text, undefined);
  assert.equal(payload.input_files, undefined);
  assert.equal(calls.some(call => call.name === 'upload'), false);
});

void (async () => {
  for (const item of queue) {
    await item();
  }
  console.log(`UnifiedSkillRunPage.workflowV2: ${passed} passed`);
})().catch((error) => {
  console.error(`${(error as Error).name}: ${(error as Error).message}`);
  process.exit(1);
});
