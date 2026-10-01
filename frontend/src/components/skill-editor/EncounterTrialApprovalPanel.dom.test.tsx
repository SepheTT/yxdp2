import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  localStorage: { getItem: () => null, setItem: () => undefined, removeItem: () => undefined },
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
let valid = true, permitted = true, approved = false;
const approvals: unknown[][] = [];
const requests: { url: string; body: unknown }[] = [];
const report = { encounter_ref: { encounter_id: "e", version_id: "v" }, facts: [], issues: [], gaps: [],
  record_evidence_status: "not_found", basis_status: "not_found", clinical_review_status: "pending_pharmacist_review" };
const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: { ...realApi,
  getRuntimeCapabilityCatalog: async () => ({ input_types: [{ id: "encounter", input_only: true, available: true }],
    tools: ["overview", "list_records", "search", "read_original", "qa", "medication_list"].map((id) => ({
      id: `patient_record_${id}`, label: id, required_context: ["encounter_context"], required_input_types: ["encounter"],
      effect: "read", evidence_boundary: "候选不可引用；原文交付后才可引用", available: true,
    })).concat([{ id: "search_skill_kb", label: "知识库", required_context: ["readable_bound_references"],
      required_input_types: [], effect: "read", evidence_boundary: "只引用实际返回来源", available: true }]) }),
  getEncounterTrialReadiness: async () => ({ run_id: "trial", trial_valid: valid, can_approve: permitted, approved,
    approval: approved ? { approved_by: "admin", approved_at: "fixture", scope: "record_facts_and_source_locations" } : null }),
  getSavedVersionPreview: async () => ({ run_id: "trial", status: "success", output_object: report }),
  approveEncounterTrial: async (...args: unknown[]) => { approvals.push(args); approved = true; },
}} as never;
Object.defineProperty(globalThis, "fetch", { configurable: true, value: async (url: string, init: { body: string }) => {
  requests.push({ url: String(url), body: JSON.parse(init.body) });
  return { ok: true, headers: { get: () => null }, body: { getReader: () => ({ read: async () => ({ done: true }) }) } };
} });
const { createRoot } = require("react-dom/client") as { createRoot(el: HTMLElement): { render(node: React.ReactNode): void; unmount(): void } };
const { EncounterTrialApprovalPanel } = require("./EncounterTrialApprovalPanel") as typeof import("./EncounterTrialApprovalPanel");
const { RuntimeCapabilityCatalogSection } = require("../skill-studio/RuntimeCapabilityCatalogSection") as typeof import("../skill-studio/RuntimeCapabilityCatalogSection");
const { default: TestRunner } = require("./TestRunner") as typeof import("./TestRunner");
const { act } = React;
async function mount(node: React.ReactNode) {
  const container = document.createElement("div"); document.body.append(container); const root = createRoot(container);
  await act(async () => { root.render(node); });
  return { container, clean: () => { act(() => root.unmount()); container.remove(); } };
}
const queue: (() => Promise<void>)[] = [];
function test(name: string, fn: () => Promise<void>) { queue.push(async () => { await fn(); console.log(`✓ ${name}`); }); }
function panel(isAdmin: boolean) { return <EncounterTrialApprovalPanel skillId="s" versionId="sv" isAdmin={isAdmin} />; }

test("catalog section shows encounter and all seven Python tool IDs", async () => {
  const view = await mount(<RuntimeCapabilityCatalogSection />);
  assert.match(view.container.textContent ?? "", /输入与工具/);
  assert.match(view.container.textContent ?? "", /encounter（仅输入）/);
  assert.equal(view.container.querySelectorAll("tbody tr").length, 7);
  assert.match(view.container.textContent ?? "", /patient_record_medication_list/); view.clean();
});
test("member sees report and permission copy, never an approval action", async () => {
  const view = await mount(panel(false));
  assert.equal(view.container.querySelector("button"), null);
  assert.match(view.container.textContent ?? "", /仅限管理员/);
  assert.equal(view.container.querySelector("a")?.getAttribute("href"), "#encounter-trial-report-sv");
  assert.ok(view.container.querySelector('[data-testid="patient-record-report"]')); view.clean();
});
test("admin requires server permission and a valid trial", async () => {
  for (const [v, p] of [[false,true],[true,false]]) {
    valid=v;permitted=p; const view=await mount(panel(true));
    assert.equal(view.container.querySelector("button")?.disabled,true); view.clean();
  }
  valid=true;permitted=true;
});
test("admin approval sends only exact skill/version/run IDs and shows receipt", async () => {
  const view=await mount(panel(true));const button=view.container.querySelector("button")!;
  assert.equal(button.disabled,false);
  await act(async () => { button.click(); });
  assert.deepEqual(approvals,[["s","sv","trial"]]);
  assert.match(view.container.textContent ?? "",/已核对：admin/);assert.equal(button.disabled,true);view.clean();
});
test("saved-version preview preserves encounter object in its request", async () => {
  const record={ encounter_id:"e",version_id:"v" };
  const view=await mount(<TestRunner promptTemplate="fixture" inputs={{ record }} modelConfig={{} as never}
    skillId="s" skillVersionId="sv" savedVersionPreview />);
  const button=[...view.container.querySelectorAll("button")].find((b)=>b.textContent?.includes("运行"))!;
  await act(async () => { button.click(); });
  assert.equal(requests.length,1);assert.match(requests[0].url,/\/s\/versions\/sv\/preview-stream$/);
  assert.deepEqual((requests[0].body as {inputs:unknown}).inputs,{record});view.clean();
});
(async () => { for (const run of queue) await run(); console.log(`${queue.length} DOM contracts passed`); })().catch((error) => { console.error(error); process.exitCode=1; });
