import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";
import type { CreateSkillVersionPayload, SkillVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  DocumentFragment: dom.window.DocumentFragment, MutationObserver: dom.window.MutationObserver,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

function mock(path: string, exports: object) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}

// Populate every writable content field: cloning just the graph would lose settings.
const source: SkillVersion = {
  skill_id: "flow", skill_version_id: "published", version_label: "正式版本",
  is_published: true, created_at: "2026-10-16T01:00:00Z",
  clinical_intent: "通用流程", logic_notes: "原说明", contraindication_notes: "原限制",
  input_schema: { fields: [{ key: "items", type: "list<text>" }] },
  output_schema: { fields: [{ key: "result", type: "text" }] },
  section_schema: { sections: [] }, facts_contract: { facts: [] },
  report_template: { title: "结果" }, authoring_meta: { description: "保留说明" },
  rule_templates: [{ label: "原规则" }], risk_mapping_rules: [{ label: "原映射" }],
  runtime_mode: "workflow", runtime_adapter: "workflow", execution_protocol: "code_block_v1",
  package_id: "package", skill_config: { custom: { enabled: true } },
  runtime_bundle: { custom: "runtime" }, authoring_bundle: { custom: "authoring" },
  entry_shell_policy: "auto", launch_contract: null, output_object_types: ["text"],
  compiled_dsl: {
    format: "general_workflow_v2", schema_version: 1,
    nodes: [
      { id: "start", type: "start_input", node_version: 1, config: { fields: [] } },
      { id: "each", type: "iteration", node_version: 1, config: { max_concurrency: 3, body: { nodes: [], edges: [] } } },
      { id: "out", type: "output", node_version: 1, config: { fields: [] } },
    ], edges: [], frozen_dependencies: { skills: { child: { skill_version_id: "pinned" } } },
    custom_metadata: { preserve: true },
  }, validation_result: "pass", validation_messages: [],
};
let listed: SkillVersion[] = [];
let query = new URLSearchParams("version_id=published");
let actor = { user_id: "owner", role: "member" };
const navigations: string[] = [];
const creates: Array<[string, CreateSkillVersionPayload]> = [];
let createFailure: Error | null = null;
let listFailure = false;
let holdList: Promise<void> | null = null;
let forbiddenWrites = 0;
const router = { replace() {}, push: (href: string) => navigations.push(href) };
mock("next/navigation", { useRouter: () => router, useSearchParams: () => query });
mock("next/link", { __esModule: true, default: ({ href, children, ...rest }: any) => <a href={href} {...rest}>{children}</a> });
mock("@/lib/auth-context", { useAuth: () => ({ user: actor }) });
mock("@/components/layout/header", { Header: () => null });
const original = require("@/lib/api");
mock("@/lib/api", {
  ...original,
  getSkillDetail: async () => ({ skill_id: "flow", skill_name: "测试流程", owner_user_id: "owner" }),
  listSkillVersions: async () => { if (holdList) await holdList; if (listFailure) throw new TypeError("Failed to fetch"); return structuredClone(listed); },
  getWorkflowV2NodeCatalog: async () => rawCatalog,
  getWorkflowV2ResourceCatalog: async () => ({ documents: [], collections: [], capabilities: [] }),
  getExternalOperationCatalog: async () => ({ operations: [] }),
  getWorkflowV2Draft: async () => ({ draft_etag_hash: "etag" }),
  getWorkflowV2PublishReadiness: async () => ({ skill_id: "flow", version_id: "published", publishable: false, tested: false, blocking: [] }),
  createSkillVersion: async (id: string, payload: CreateSkillVersionPayload) => {
    creates.push([id, structuredClone(payload)]);
    if (createFailure) throw createFailure;
    return { version_id: "new-draft" };
  },
  autosaveWorkflowV2Draft: async () => { forbiddenWrites++; throw new Error("unexpected autosave"); },
  publishSkillVersion: async () => { forbiddenWrites++; throw new Error("unexpected publish"); },
});
// Exercise the real editor page and API boundary; child editors have separate DOM tests.
for (const child of ["WorkflowV2Canvas", "WorkflowV2ConversationDrawer", "WorkflowV2Inspector", "WorkflowV2IterationDialog", "WorkflowV2PublishSuccess", "WorkflowV2TestWorkbench"]) {
  mock(`./${child}`, { __esModule: true, default: () => null });
}
mock("./WorkflowV2BusinessView", { __esModule: true, default: ({ readOnly }: { readOnly: boolean }) => <div data-testid="steps" data-readonly={String(readOnly)} /> });
mock("./WorkflowV2FixedView", { WorkflowV2FixedView: () => <h1>测试流程</h1> });
const { GeneralWorkflowV2EditorPage } = require("./GeneralWorkflowV2EditorPage");
const { render, cleanup, waitFor, fireEvent } = require("@testing-library/react");

function draft(id: string, createdAt: string): SkillVersion {
  return { ...structuredClone(source), skill_version_id: id, created_at: createdAt, is_published: false };
}
function reset() {
  listed = [structuredClone(source)];
  query = new URLSearchParams("version_id=published");
  actor = { user_id: "owner", role: "member" };
  navigations.length = 0; creates.length = 0;
  createFailure = null; listFailure = false; holdList = null; forbiddenWrites = 0;
}
async function mount() {
  const view = render(<GeneralWorkflowV2EditorPage skillId="flow" />);
  await waitFor(() => assert.ok(view.getByRole("heading", { name: "测试流程" })));
  return view;
}
let passed = 0;
async function test(name: string, run: () => Promise<void>) {
  reset();
  try { await run(); assert.equal(forbiddenWrites, 0); passed++; console.log(`  ✓ ${name}`); }
  finally { cleanup(); }
}

void (async () => {
  await test("published page copies all source content once and opens the exact new draft", async () => {
    const before = structuredClone(listed);
    const view = await mount();
    assert.equal(view.getByTestId("steps").dataset.readonly, "true");
    fireEvent.click(view.getByRole("button", { name: "新建草稿修改" }));
    await waitFor(() => assert.equal(navigations.length, 1));
    assert.equal(creates.length, 1);
    const { version_label, workflow_definition, ...content } = creates[0][1];
    assert.match(version_label!, /^草稿-/);
    assert.equal(creates[0][0], "flow");
    assert.deepEqual(workflow_definition, source.compiled_dsl);
    const { skill_id, skill_version_id, version_label: oldLabel, compiled_dsl, is_published,
      created_at, validation_result, validation_messages, ...sourceContent } = source;
    assert.deepEqual(content, sourceContent);
    assert.deepEqual(listed, before, "published content and state remain untouched");
    assert.deepEqual(navigations, ["/skill-studio/flow/flow?version_id=new-draft"]);
  });
  await test("a draft created after page load is reused; newest draft opens only on request", async () => {
    const view = await mount();
    listed = [draft("older-draft", "2026-10-16T02:00:00Z"), source, draft("newest", "2026-10-16T03:00:00Z")];
    fireEvent.click(view.getByRole("button", { name: "新建草稿修改" }));
    await waitFor(() => assert.ok(view.getByText("已有未发布的草稿")));
    assert.equal(creates.length, 0); assert.deepEqual(navigations, []);
    fireEvent.click(view.getByRole("button", { name: "打开草稿" }));
    assert.deepEqual(navigations, ["/skill-studio/flow/flow?version_id=newest"]);
  });
  await test("historical drafts and newer published versions do not block creation", async () => {
    listed = [draft("historical", "2026-10-15T00:00:00Z"), { ...source, skill_version_id: "other-published", created_at: "2026-10-16T04:00:00Z" }, source];
    const view = await mount();
    fireEvent.click(view.getByRole("button", { name: "新建草稿修改" }));
    await waitFor(() => assert.equal(creates.length, 1));
    assert.deepEqual(creates[0][1].workflow_definition, source.compiled_dsl);
  });
  for (const failure of [new original.ApiRequestError(403, "forbidden"), new TypeError("Failed to fetch"), new original.ApiRequestError(500, "internal_error")]) {
    await test(`failed creation (${failure.constructor.name}) shows a Chinese reason and stays put`, async () => {
      createFailure = failure;
      const view = await mount();
      fireEvent.click(view.getByRole("button", { name: "新建草稿修改" }));
      await waitFor(() => assert.match(view.getByRole("alert").textContent!, /权限|网络连接|服务暂时/));
      assert.equal(creates.length, 1); assert.deepEqual(navigations, []);
      assert.equal(view.getByRole("button", { name: "新建草稿修改" }).disabled, false);
    });
  }
  await test("failed version check never creates a duplicate or navigates", async () => {
    const view = await mount(); listFailure = true;
    fireEvent.click(view.getByRole("button", { name: "新建草稿修改" }));
    await waitFor(() => assert.match(view.getByRole("alert").textContent!, /网络连接/));
    assert.equal(creates.length, 0); assert.deepEqual(navigations, []);
  });
  await test("repeated clicks while checking create only one version", async () => {
    const view = await mount();
    let release!: () => void;
    holdList = new Promise<void>((resolve) => { release = resolve; });
    const button = view.getByRole("button", { name: "新建草稿修改" });
    fireEvent.click(button); fireEvent.click(button);
    assert.equal(button.disabled, true);
    release();
    await waitFor(() => assert.equal(navigations.length, 1));
    assert.equal(creates.length, 1);
  });
  await test("draft page has editable steps and no new-draft action", async () => {
    listed = [draft("new-draft", "2026-10-16T02:00:00Z"), source];
    query = new URLSearchParams("version_id=new-draft");
    const view = await mount();
    assert.equal(view.queryByRole("button", { name: "新建草稿修改" }), null);
    assert.equal(view.getByTestId("steps").dataset.readonly, "false");
    assert.equal(creates.length, 0);
  });
  await test("a viewer has no new-draft action", async () => {
    actor = { user_id: "other", role: "viewer" };
    const view = await mount();
    assert.equal(view.queryByRole("button", { name: "新建草稿修改" }), null);
    assert.equal(creates.length, 0);
  });
  console.log(`Workflow V2 published draft DOM: ${passed} passed`);
})().catch((error) => { cleanup(); console.error(error); process.exitCode = 1; });
