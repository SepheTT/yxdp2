import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  MutationObserver: dom.window.MutationObserver, getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

function mock(path: string, exports: object) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}
let actor = { user_id: "owner", role: "member" };
let query = new URLSearchParams("version_id=v1");
let nodes: Array<Record<string, unknown>> = [];
let published = false;
let writes = 0;
mock("@/lib/auth-context", { useAuth: () => ({ user: actor }) });
const router = { replace() {}, push() {} };
mock("next/navigation", { useRouter: () => router, useSearchParams: () => query });
mock("next/link", { __esModule: true, default: ({ href, children, ...rest }: any) => <a href={href} {...rest}>{children}</a> });
mock("@/components/layout/header", { Header: () => null });
mock("@/lib/api", {
  ...require("@/lib/api"),
  getSkillDetail: async () => ({ skill_id: "wf", skill_name: "测试流程", owner_user_id: "owner" }),
  listSkillVersions: async () => [{ skill_version_id: "v1", version_label: "v1", is_published: published,
    compiled_dsl: { format: "general_workflow_v2", schema_version: 1, nodes, edges: [] }, validation_result: "passed", validation_messages: [] }],
  getWorkflowV2NodeCatalog: async () => rawCatalog,
  getWorkflowV2ResourceCatalog: async () => ({ documents: [], collections: [], capabilities: [] }),
  getExternalOperationCatalog: async () => ({ operations: [] }),
  getWorkflowV2Draft: async () => ({ draft_etag_hash: "etag" }),
  getWorkflowV2PublishReadiness: async () => ({ can_publish: false, reasons: [], test_proof: null }),
  autosaveWorkflowV2Draft: async () => { writes++; throw new Error("view must not write"); },
  publishSkillVersion: async () => { writes++; throw new Error("view must not publish"); },
});
// Entry selection is the test boundary; child editing surfaces have their own tests.
for (const child of ["WorkflowV2BusinessView", "WorkflowV2Canvas", "WorkflowV2ConversationDrawer", "WorkflowV2Inspector", "WorkflowV2IterationDialog", "WorkflowV2PublishDialog", "WorkflowV2PublishSuccess", "WorkflowV2TestWorkbench"]) {
  mock(`./${child}`, { __esModule: true, default: () => <div data-testid={child} />, WorkflowV2NodeCard: () => null, WORKFLOW_V2_FIT_VIEW: { fitViewOptions: {}, minZoom: 0.2 } });
}
// Render the real read-only viewer with a graph-engine DOM placeholder.
mock("@xyflow/react", { ReactFlow: ({ children }: any) => <div>{children}</div>, Background: () => null, Controls: () => null, MarkerType: { ArrowClosed: "arrow" } });
const { GeneralWorkflowV2EditorPage } = require("./GeneralWorkflowV2EditorPage");
const { render, cleanup, waitFor } = require("@testing-library/react");

void (async () => {
  for (const scenario of ["owner", "admin", "published", "non-owner", "viewer", "explicit-view", "fixed"] as const) {
    actor = { user_id: scenario === "admin" || scenario === "non-owner" ? "other" : "owner", role: scenario === "admin" ? "admin" : scenario === "viewer" ? "viewer" : "member" };
    query = new URLSearchParams(`version_id=v1${scenario === "explicit-view" ? "&view=readonly" : ""}`);
    published = scenario === "published";
    nodes = [{ id: "start", type: "start_input", config: { fields: [] } }, { id: "end", type: "output", config: { fields: [] } }];
    if (scenario === "fixed") nodes.push({ id: "prepare", type: "table_prepare", config: {} });
    const view = render(<GeneralWorkflowV2EditorPage skillId="wf" />);
    await waitFor(() => assert.ok(view.getByRole("heading", { name: "测试流程" })));
    const readOnly = ["non-owner", "viewer", "explicit-view", "fixed"].includes(scenario);
    assert.equal(Boolean(view.queryByTestId("workflow-v2-fixed-view")), readOnly, scenario);
    assert.equal(Boolean(view.queryByText("用对话修改")), !readOnly, scenario);
    assert.equal(Boolean(view.queryByText("发布")), !readOnly, scenario);
    if (scenario === "published") assert.ok(view.getByText(/这是已发布版本，不能直接修改/));
    if (scenario === "fixed") assert.ok(view.getByText(/当前编辑器无法完整修改其步骤/));
    assert.equal(writes, 0, "opening either entry has no write effect");
    cleanup();
  }
  console.log("Workflow V2 library entry DOM: 7 owner/admin/published/readonly scenarios passed; no writes");
})().catch(error => { cleanup(); console.error(error); process.exitCode = 1; });
