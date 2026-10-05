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
let approvedNote: string | undefined;
const approvals: unknown[][] = [];
const requests: { url: string; body: unknown }[] = [];
const report = { encounter_ref: { encounter_id: "e", version_id: "v" }, facts: [], issues: [], gaps: [],
  record_evidence_status: "not_found", basis_status: "not_found", clinical_review_status: "pending_pharmacist_review" };
const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: { ...realApi,
  getRuntimeCapabilityCatalog: async () => ({ availability_scope: "当前用户可接线能力", categories: ["input", "material", "knowledge"],
    entries: ["encounter", ...["overview", "list_records", "search", "read_original", "qa", "medication_list"].map((id) => `patient_record_${id}`), "search_skill_kb"].map((id) => ({
      id, label:id, version:"fixture", category:id === "encounter" ? "input" : id === "search_skill_kb" ? "knowledge" : "material",
      status:"trial", selectable:true, explanation:{what:"读取",when:"试跑",when_not:"没有权限",example:"fixture"},
      evidence_boundary:"原文交付后才可引用", bindings:[], metadata_gaps:[] })) }),
  getEncounterTrialReadiness: async () => ({ run_id: "trial", trial_valid: valid, can_approve: permitted, approved,
    approval: approved ? { approved_by: "admin", approved_at: "fixture", scope: "record_facts_and_source_locations", note: approvedNote } : null }),
  getSavedVersionPreview: async () => ({ run_id: "trial", status: "success", output_object: report }),
  approveEncounterTrial: async (...args: unknown[]) => { approvals.push(args); approvedNote = args[3] as string | undefined; approved = true; },
}} as never;
Object.defineProperty(globalThis, "fetch", { configurable: true, value: async (url: string, init: { body: string }) => {
  requests.push({ url: String(url), body: JSON.parse(init.body) });
  return { ok: true, json: async () => ({data:{}}), headers: { get: () => null }, body: { getReader: () => ({ read: async () => ({ done: true }) }) } };
} });
const { fireEvent } = require("@testing-library/react");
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
  assert.match(view.container.textContent ?? "", /平台能力清单/);
  assert.match(view.container.textContent ?? "", /输入类型/);
  assert.equal(view.container.querySelectorAll("article").length, 8);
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
  assert.deepEqual(approvals,[["s","sv","trial",undefined]]);
  assert.match(view.container.textContent ?? "",/已核对：admin/);assert.equal(button.disabled,true);view.clean();
});
test("optional admin note is sent and shown with the approved receipt", async () => {
  approved=false;
  const view=await mount(panel(true));
  const input=view.container.querySelector("textarea")!;
  assert.equal(input.maxLength,2000);
  await act(async () => { fireEvent.change(input, {target:{value:"  代核说明：原文已逐项核对  "}}); });
  await act(async () => { view.container.querySelector("button")!.click(); });
  assert.deepEqual(approvals.at(-1),["s","sv","trial","代核说明：原文已逐项核对"]);
  assert.match(view.container.textContent ?? "",/核对备注：代核说明：原文已逐项核对/);
  assert.equal(view.container.querySelector("textarea"),null);
  view.clean();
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
test("approval API preserves old request shape and serializes optional trimmed note", async () => {
  await realApi.approveEncounterTrial("s","sv","trial");
  assert.deepEqual(requests.at(-1)?.body,{run_id:"trial"});
  await realApi.approveEncounterTrial("s","sv","trial","  核对备注  ");
  assert.deepEqual(requests.at(-1)?.body,{run_id:"trial",note:"核对备注"});
});
(async () => { for (const run of queue) await run(); console.log(`${queue.length} DOM contracts passed`); })().catch((error) => { console.error(error); process.exitCode=1; });
