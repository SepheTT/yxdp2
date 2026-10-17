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

const calls: Array<{ name: string; payload: any }> = [];
const publicFailure = "所选样板在确认后已下线或对当前账号不可用，请重新选择路径并确认。";
let confirmFails = true;
let restoredSession: any = null;
const options = { catalog_revision: "test", workflow_available: true, templates: [], operations: [], objects: [
  { id: "question", title: "资料问答", available: true, note: "" },
  { id: "table", title: "独立表格", available: true, note: "" },
  { id: "batch", title: "一批住院", available: false, note: "批量需要已发布的单份能力与合格流程" },
] };
const brief = (raw_text: string) => ({ schema_version: "skill_brief_v1", revision: 1, raw_text, original_text: raw_text,
  raw_text_hash: "b".repeat(64), content_hash: "a".repeat(64), choices: { object: "question", source: "runtime", result: "text", multiple_steps: false },
  points: [{ id: "p1", text: raw_text, source_spans: [{ start: 0, end: Array.from(raw_text).length, quote: raw_text }] }],
  notices: ["未补专业内容"], platform_gaps: [], route: { object_type: "skill", catalog_revision: "test", exact_entry_refs: [], binding_refs: [] }, confirmation: null,
});
const session = (b: any) => ({ session_id: "gas_brief", object_type: "skill", operation: "create", state: "ready", revision: 0, current: null,
  brief: b, brief_phase: "review", coverage: null, resources: [], available_resources: [], collections: [], conversation: [], can_undo: false, authoring_route_ready: true, runtime_model_ready: true });
const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: { ...realApi,
  getSkillBriefOptions: async () => options,
  getFeatureFlagsResult: async () => ({ available: true, statusUnknown: false, flags: { general_workflow_v2: true } }),
  getGeneralAuthoringReadiness: async () => ({ authoring_ready: true }),
  listLibraryFolders: async () => ({ folders: [] }),
  createGeneralAuthoringSession: async (payload: any) => { calls.push({ name: "create", payload }); return session({ ...brief(payload.description), choices: payload.brief_choices }); },
  confirmSkillBrief: async (_id: string, payload: any) => {
    calls.push({ name: "confirm", payload });
    const next = session({ ...brief("新版要求"), confirmation: { content_hash: payload.content_hash, brief_revision: 1 } });
    return confirmFails ? { ...next, active_turn: { state: "failed", reason_code: "candidate_invalid" },
      validation: { checked: "turn", blocking: [{ code: "brief_template_unavailable", message: publicFailure }] } } : next;
  },
  getGeneralAuthoringSession: async () => restoredSession,
  editSkillBrief: async (_id: string, payload: any) => { calls.push({ name: "edit", payload }); return session({ ...brief(payload.raw_text), revision: 2, content_hash: "c".repeat(64) }); },
  runGeneralAuthoringTurn: async () => { throw new Error("old turn must not run"); },
} } as never;
const navPath = require.resolve("next/navigation");
require.cache[navPath] = { id: navPath, filename: navPath, loaded: true, exports: { useRouter: () => ({ push: () => undefined }), useSearchParams: () => ({ get: () => null }) } } as never;
const { CapabilityAuthoringShell } = require("./CapabilityAuthoringShell");
const { parseBriefExamples, draftBriefExamples } = require("./skill-brief-examples");
const { fireEvent } = require("@testing-library/dom");
const container = document.createElement("div"); document.body.appendChild(container);
const root = createRoot(container);
const button = (name: string) => [...container.querySelectorAll("button")].find(b => b.textContent?.includes(name)) as HTMLButtonElement;
async function click(name: string) { const b = button(name); assert.ok(b, name); await act(async () => { b.click(); }); }
async function fill(id: string, value: string) { const input = container.querySelector(id); assert.ok(input, id); await act(async () => { fireEvent.change(input, { target: { value } }); }); }
void (async () => {
  await act(async () => { root.render(React.createElement(CapabilityAuthoringShell)); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  assert.equal(button("整理需求，先核对").disabled, true);
  assert.ok(container.querySelector('label[for="brief-text"]'));
  await fill("#brief-text", "原文😀 0.5 mg/kg；不要估算");
  assert.equal(button("整理需求，先核对").disabled, true, "an object must be explicitly selected");
  await click("资料问答");
  assert.equal(button("整理需求，先核对").disabled, false);
  await click("独立表格");
  assert.equal((container.querySelector("#brief-text") as HTMLTextAreaElement).value, "原文😀 0.5 mg/kg；不要估算", "choices preserve writing");
  await click("资料问答");
  await click("把详细范例插到文末");
  const text = (container.querySelector("#brief-text") as HTMLTextAreaElement).value;
  assert.ok(text.startsWith("原文😀 0.5 mg/kg；不要估算\n\n"), "inserting an example appends");
  await fill("#brief-text", "用户自己的需求");
  await click("整理需求，先核对");
  assert.deepEqual(calls.map(c => c.name), ["create"], "review makes zero model-turn requests");
  assert.equal(calls[0].payload.description, "用户自己的需求");
  assert.equal(calls[0].payload.brief_choices.object, "question");
  await click("直接修改");
  await fill("#brief-review-text", "修改后的要求，不能补专业阈值");
  assert.equal(button("确认这些要求并生成草稿").disabled, true, "unsaved edit cannot confirm old text");
  await click("保存修改，重新核对");
  assert.equal(calls[1].name, "edit");
  assert.equal(calls[1].payload.expected_brief_revision, 1);
  await click("确认这些要求并生成草稿");
  assert.equal(calls[2].name, "confirm");
  assert.equal(calls[2].payload.expected_brief_revision, 2);
  assert.equal(calls[2].payload.content_hash, "c".repeat(64));
  assert.ok(calls[2].payload.turn_id);
  assert.ok(container.querySelector('[role="alert"]')?.textContent?.includes(publicFailure), "HTTP 200 failed turn must show the host's public reason without a candidate");
  assert.equal(container.querySelector('[aria-current="step"]')?.textContent?.includes("核对要求"), true);
  assert.equal(button("确认这些要求并生成草稿").disabled, false, "failure remains retryable");
  assert.ok(container.textContent?.includes("修改平台选择或绑定资料"));
  confirmFails = false;
  await click("确认这些要求并生成草稿");
  assert.equal(container.querySelector('[role="alert"]'), null, "successful retry clears prior blockers");
  await act(async () => { root.unmount(); });
  restoredSession = { ...session(brief("恢复的要求")), active_turn: { state: "failed", reason_code: "authoring_failed" }, validation: { blocking: [] } };
  const recoveredRoot = createRoot(container);
  await act(async () => { recoveredRoot.render(React.createElement(CapabilityAuthoringShell)); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  assert.ok(container.querySelector('[role="alert"]')?.textContent?.includes("草稿生成失败"), "restored failed turn shows a fallback if no blocking entries were returned");
  assert.equal(parseBriefExamples(draftBriefExamples).examples.length, 5);
  assert.throws(() => parseBriefExamples({ ...draftBriefExamples, examples: [draftBriefExamples.examples[0], draftBriefExamples.examples[0]] }), /重复/);
  assert.throws(() => parseBriefExamples({ ...draftBriefExamples, examples: [] }), /格式/);
  await act(async () => { recoveredRoot.unmount(); });
  const batchRoot = createRoot(container);
  const { SkillBriefEditor } = require("./SkillBriefEditor");
  let batchChoices: any = { object: null, source: "runtime", result: "text", multiple_steps: false };
  const batchOptions = { ...options, objects: options.objects.map(o => o.id === "batch" ? { ...o, available: true } : o),
    table_children: [{ skill_id: "table-child", skill_version_id: "table-exact-v1", display_name: "已发布表格单对象", input_key: "input" }],
    batch_children: [{ skill_id: "child", skill_version_id: "exact-child-v1", display_name: "已核对单份", professional_requirements: "原单份专业要求，不得估算",
      wrapper: { skill_id: "wrapper", skill_version_id: "exact-wrapper-v1" } },
      { skill_id: "child2", skill_version_id: "exact-child-v2", display_name: "另一已发布单份", professional_requirements: "另一版本的专业要求" }] };
  const renderBatch = () => batchRoot.render(React.createElement(SkillBriefEditor, { value: "用户原文", onChange: () => undefined,
    choices: batchChoices, onChoicesChange: (ch: any) => { batchChoices = ch; renderBatch(); }, options: batchOptions, examples: draftBriefExamples }));
  await act(async () => { renderBatch(); });
  await click("一批住院");
  assert.equal(batchChoices.multiple_steps, true);
  assert.equal(batchChoices.source, "records");
  assert.equal(batchChoices.batch_child, null, "the program must not choose an asset for the user");
  assert.equal((container.querySelector("#brief-child") as HTMLSelectElement).value, "");
  await fill("#brief-child", "exact-child-v1");
  assert.deepEqual(batchChoices.batch_child, { skill_id: "child", skill_version_id: "exact-child-v1" });
  const inherited = container.querySelector("#brief-inherited") as HTMLTextAreaElement;
  assert.equal(inherited.readOnly, true);
  assert.equal(inherited.value, "原单份专业要求，不得估算");
  assert.ok(container.textContent?.includes("汇总/展示方面的要求（可选）"));
  assert.ok(!container.textContent?.includes("写得太简单"), "batch must not ask users to rewrite clinical rules");
  assert.equal((container.querySelector("#brief-text") as HTMLTextAreaElement).value, "用户原文");
  const reuse = [...container.querySelectorAll("a")].find(a => a.textContent?.includes("复用此流程"));
  assert.equal(reuse?.getAttribute("href"), "/skills/wrapper/run?skill_version_id=exact-wrapper-v1");
  await fill("#brief-child", "exact-child-v2");
  assert.equal((container.querySelector("#brief-inherited") as HTMLTextAreaElement).value, "另一版本的专业要求");
  assert.equal((container.querySelector("#brief-text") as HTMLTextAreaElement).value, "用户原文", "child switches preserve summary writing");
  await click("独立表格");
  assert.equal(batchChoices.batch_child, null, "changing input requires an explicit reviewer selection");
  assert.equal(container.querySelectorAll("#brief-child option").length, 2, "table uses its own ordinary text reviewer inventory");
  await fill("#brief-child", "table-exact-v1");
  assert.deepEqual(batchChoices.batch_child, { skill_id: "table-child", skill_version_id: "table-exact-v1" });
  assert.equal((container.querySelector("#brief-text") as HTMLTextAreaElement).value, "用户原文");
  batchChoices = { ...batchChoices, object: "batch" };
  await act(async () => { batchRoot.unmount(); });

  const { SkillBriefReview } = require("./SkillBriefReview");
  const reviewRoot = createRoot(container);
  const inheritedRequirements = { text: "原单份专业要求，不得估算", skill_id: "child", skill_version_id: "exact-child-v1", display_name: "已核对单份", content_hash: "d".repeat(64), prompt_hash: "e".repeat(64) };
  const reviewBrief = { ...brief("每份问题数；各类问题出现份数；哪些需药师优先复核；未知展示"), choices: batchChoices,
    inherited_requirements: inheritedRequirements,
    points: [
      { id: "inherited", text: inheritedRequirements.text, source_spans: [], origin: "published_child", assessment: "inherited" },
      { id: "p1", text: "每份问题数", source_spans: [], assessment: "supported", message: "已支持：每份问题数。" },
      { id: "p2", text: "各类问题出现份数", source_spans: [], assessment: "unsupported", message: "平台暂不支持这项汇总/展示要求，可以继续创建。" },
      { id: "p3", text: "哪些需药师优先复核", source_spans: [], assessment: "unsupported", message: "平台暂不支持优先复核名单，可以继续创建。" },
      { id: "p4", text: "未知展示", source_spans: [], assessment: "needs_confirmation", message: "需你确认：只创建固定汇总。" },
    ] };
  const coverage = { structural_check: "passed", items: reviewBrief.points.map(p => ({ point_id: p.id, status: p.id === "inherited" ? "retained" : p.assessment, executable_targets: [] })) };
  let savedText: string | null = null;
  const renderReview = (b: any) => reviewRoot.render(React.createElement(SkillBriefReview, { brief: b, coverage, busy: false,
    onSave: async (text: string) => { savedText = text; }, onConfirm: () => undefined, onChangePath: () => undefined }));
  await act(async () => { renderReview(reviewBrief); });
  assert.equal((container.querySelector("#brief-inherited-review-text") as HTMLTextAreaElement).readOnly, true);
  assert.ok(container.textContent?.includes("已保留：草稿绑定了这个单份版本"));
  assert.equal(container.querySelectorAll('[data-assessment="unsupported"]').length, 2);
  assert.equal(container.querySelectorAll('[data-assessment="needs_confirmation"]').length, 1);
  assert.equal(button("确认这些要求，重新生成").disabled, false, "unsupported display and uncertainty do not block fixed generation");
  assert.ok(!container.textContent?.includes("原文已放进执行内容"), "summary requests cannot borrow prompt coverage");
  await click("直接修改");
  await fill("#brief-review-text", "");
  assert.equal(button("保存修改，重新核对").disabled, false, "optional summary can be cleared");
  assert.equal(button("确认这些要求，重新生成").disabled, true, "unsaved optional edits invalidate confirmation");
  await click("保存修改，重新核对");
  assert.equal(savedText, "");
  await act(async () => { renderReview({ ...reviewBrief, content_hash: "f".repeat(64), platform_gaps: [{ point_ids: ["p5"], message: "这段要求会增加或改变单份的专业判断，请先到单份检查修改。" }] }); });
  assert.equal(button("确认这些要求，重新生成").disabled, true, "professional change still blocks");
  assert.ok(container.querySelector('[role="alert"]')?.textContent?.includes("单份检查修改"));
  await act(async () => { reviewRoot.unmount(); });

  // The server may return the same checks with keys in another order (same content hash): not an edit.
  const orderRoot = createRoot(container);
  const dirtyStates: boolean[] = [];
  const orderBrief = { ...brief("逐张核对"), choices: { object: "table", source: "runtime", result: "json", multiple_steps: false },
    table_checks: [{ label: "检查甲", instruction: "按要点核对", source_quote: "逐张核对", check_id: "check_1", no_concern_basis_roles: ["object_original"] }] };
  const reordered = { ...orderBrief, table_checks: [{ check_id: "check_1", instruction: "按要点核对", label: "检查甲", no_concern_basis_roles: ["object_original"], source_quote: "逐张核对" }] };
  const renderOrder = (b: any) => orderRoot.render(React.createElement(SkillBriefReview, { brief: b, coverage: null, busy: false,
    onDirtyChange: (dirty: boolean) => dirtyStates.push(dirty), onSave: async () => undefined, onConfirm: () => undefined, onChangePath: () => undefined }));
  await act(async () => { renderOrder(orderBrief); });
  await act(async () => { renderOrder(reordered); });
  assert.equal(dirtyStates.at(-1), false, "reordered keys of the same checks are not an unsaved edit");
  assert.ok(!container.textContent?.includes("保存清单，重新核对"));
  await act(async () => { orderRoot.unmount(); });

  // Exercise the actual shell guard: no summary text is required after selecting a child.
  Object.assign(options, batchOptions);
  store.clear(); restoredSession = null;
  const emptyBatchRoot = createRoot(container);
  await act(async () => { emptyBatchRoot.render(React.createElement(CapabilityAuthoringShell)); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  await click("一批住院");
  assert.equal(button("整理需求，先核对").disabled, true, "an exact child must be selected");
  await fill("#brief-child", "exact-child-v1");
  assert.equal(button("整理需求，先核对").disabled, false);
  await click("整理需求，先核对");
  assert.equal(calls.at(-1)?.payload.description, "");
  assert.equal(calls.at(-1)?.payload.brief_choices.batch_child.skill_version_id, "exact-child-v1");
  await act(async () => { emptyBatchRoot.unmount(); });
  store.clear(); restoredSession = null;
  const tableRoot=createRoot(container);
  await act(async()=>{tableRoot.render(React.createElement(CapabilityAuthoringShell));});
  await act(async()=>{await Promise.resolve();await Promise.resolve();});
  await click("独立表格");
  await fill("#brief-text","每个订单按用户标准核对价格，输出差额与依据。");
  assert.equal(button("整理需求，先核对").disabled,false);
  await click("整理需求，先核对");
  assert.equal(calls.at(-1)?.payload.object_type,"skill");
  assert.equal(calls.at(-1)?.payload.brief_choices.result,"json");
  await act(async()=>{tableRoot.unmount();}); container.remove();
  console.log("SkillBrief DOM: free text, review/edit/hash, batch read-only inheritance, child switch, optional summary, support/gap/uncertainty and clinical blocking passed");
})().catch(e => { console.error(e); process.exitCode = 1; });
