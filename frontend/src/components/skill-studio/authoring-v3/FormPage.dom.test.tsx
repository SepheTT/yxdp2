import assert from "node:assert/strict";
import { afterEach, mock as nodeMock, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { AuthoringFormDraft, AbilityAuthoringFormInput, AuthoringFormInput, AuthoringFormPrepared, PrepareAuthoringFormRequest, LibraryFile } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/skill-studio/create", pretendToBeVisual: true });
for (const key of ["self", "window", "document", "navigator", "HTMLElement", "HTMLInputElement", "HTMLTextAreaElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "MouseEvent", "CustomEvent", "KeyboardEvent", "FocusEvent", "localStorage"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });
Object.assign(globalThis, { requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window), cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window) });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
dom.window.HTMLElement.prototype.scrollIntoView = () => undefined;
dom.window.HTMLElement.prototype.hasPointerCapture = () => false;
dom.window.HTMLElement.prototype.setPointerCapture = () => undefined;
dom.window.HTMLElement.prototype.releasePointerCapture = () => undefined;
// Radix Dialog/Select carry separate focus-scope versions in the shared deps.
// jsdom cannot arbitrate their nested focus traps; keyboard/focus QA is browser-owned.
dom.window.HTMLElement.prototype.focus = () => undefined;
dom.window.confirm = () => true;
// No test can silently contact a service or model.
globalThis.fetch = async () => { throw new Error("Unexpected real fetch in PR3 DOM tests"); };
// jsdom cannot load another page; record where the page sends the browser instead.
let assigned: string[] = [];
const locationImpl = (dom.window.location as any)[Object.getOwnPropertySymbols(dom.window.location).find(s => String(s) === "Symbol(impl)")!];
locationImpl.assign = (url: string) => { assigned.push(url); };

const api = require("@/lib/api") as typeof import("@/lib/api");
const { emptyForm, sections, assetRoles, assetPath, examples, exampleGroups, exampleNotice } = require("./form-content") as typeof import("./form-content");
const { emptyWorkflowForm } = require("./workflow-cards/workflow-form-model") as typeof import("./workflow-cards/workflow-form-model");
const calls: { name: string; args: any[] }[] = [];
let stored = draft();
let sourceOperations: { connection_id: string; operation_id: string; label: string }[] = [];
let sourceFailure = false;
let sourceRecordNote = "";
let batchMissing = false;
let analysisResult: any = null;
let targetFailure: string | null = null;
let analysisDelay: (() => Promise<any>) | null = null;
let beginDelay: (() => Promise<any>) | null = null;
let refreshFailure: Error | null = null;
let generationFailure: Error | null = null;
let generateDelay: (() => Promise<void>) | null = null;
let scrollTargets: string[] = [];
dom.window.HTMLElement.prototype.scrollIntoView = function () { scrollTargets.push(this.id || this.tagName); };
function annotation(field = "purpose", extra: Record<string, any> = {}) {
  const quote = stored.form[field as keyof typeof stored.form] as string;
  return { id: "note-" + field, section: field, step_id: null, field_key: field, quote, kind: "suggestion", category: "other",
    problem: "请核对具体范围", advice: "请说明由谁核对", source: "model", cannot_do_id: null, rule_evidence: null,
    anchor: { status: "unique", start_utf16: 0, end_utf16: quote.length, matches: [] }, related_locations: [], ...extra };
}
// Per-section AI analysis now runs on workflow forms only: six prose columns (the steps are cards).
const proseSections = sections.filter(s => s.key !== "steps");
function analysisFixture() {
  return { analysis_id: "analysis-one", form_draft_id: stored.form_draft_id, revision: stored.revision, mode: "workflow", status: "ready",
    full_scope: true, scope: proseSections.map(s => s.key), platform_issues: [], targets: proseSections.map(s => ({ target_id: s.key,
      status: stored.form[s.key] ? "pending" : "completed", model_analyzed: false,
      envelope: { projection: { annotations: [] } } })) };
}
function analyzed(target: string) {
  const next = clone(analysisResult);
  const item = next.targets.find((t: any) => t.target_id === target);
  item.status = "completed"; item.model_analyzed = true;
  next.status = next.targets.every((t: any) => t.status === "completed") ? "completed" : "partial";
  analysisResult = next; return clone(next);
}
let saveError: Error | null = null;
let describeResult: any = null;
let describeError: Error | null = null;
let describeDelay: Promise<void> | null = null;
let normalizeServer = false;
// Real server returns the normalized form: `mode` added and its own key order.
function serverForm(form: any) { return normalizeServer ? Object.fromEntries(Object.entries({ mode: "ability", ...form }).reverse()) : form; }
let loadError: Error | null = null;
let delayedSave: (() => Promise<AuthoringFormDraft>) | null = null;
let delayedPrepare: (() => Promise<AuthoringFormPrepared>) | null = null;
let prepareResult: AuthoringFormPrepared | null = null;
let pickerProps: any;
let runnerProps: any;
let sourceProps: any;
let versionPublished = false;
let preview = trial();
let chatUploadReady = true;
let publishFailure: Error | null = null;
let previewFailure: Error | null = null;
let publishDelay: (() => Promise<any>) | null = null;
// Steps ② and ③ of the ability page: the assistant's one look, and the confirmed result shape.
const gateHint = "生成前请先在“确认结果样子”里确认结果长什么样。";
const confirmation = { shape_hash: "a".repeat(64), output_hash: "b".repeat(64) };
function shape(): any {
  // As the server's model_dump returns it: version and per-field defaults included.
  return { version: 1, kind: "row", conclusion: { label: "结论", options: ["合理", "不合理"] },
    fields: [{ key: "f1", label: "问题", type: "cited_text", options: [], multi: false, allow_empty: true }], sections: [], show: "problems_only" };
}
// The server validates the confirmed shape and stores it with every default filled in.
function serverShape(value: any): any {
  return { version: 1, show: "problems_only", ...clone(value),
    fields: value.fields.map((f: any) => ({ options: [], multi: false, allow_empty: true, ...clone(f) })) };
}
function shaped<T extends AbilityAuthoringFormInput>(form: T): T {
  return { ...form, author_shape: shape(), author_shape_confirmation: { ...confirmation } };
}
let reviewResult: any = null;
let proposalResult: any = null;
function trial(extra: Record<string, unknown> = {}): any {
  return { run_id: "preview-one", skill_id: "skill-one", skill_version_id: "version-one", status: "success", run_purpose: "studio_eval",
    output: "实际试跑答案", artifacts: [], warnings: [], runtime_mode: "deep_agent", ...extra };
}
function clone<T>(value: T): T { return JSON.parse(JSON.stringify(value)); }
function draft(form: AuthoringFormInput = { ...emptyForm }): AuthoringFormDraft {
  return { form_draft_id: "draft-one", schema_version: "authoring_form_v1", revision: 0, state: "editing",
    created_at: "2026-10-09T00:00:00Z", updated_at: "2026-10-09T00:00:00Z", form: clone(form) };
}
function file(id: string, name = `${id}.md`): LibraryFile {
  return { file_id: id, original_name: name, availability_state: "ready", doc_id: `doc-${id}`, is_searchable: true,
    parse_status: "completed", index_status: "completed", lifecycle_status: "active" } as LibraryFile;
}
function prepared(): AuthoringFormPrepared {
  return { source_revision: stored.revision, prepared_hash: "server-hash", checks_review_hash: "checks-hash",
    checks_status: stored.form.checks ? "organized" : "empty", checks: stored.form.checks ? [
      { check_id: "duplicate", label: "重复用药", instruction: "核对重复用药", source_quote: stored.form.checks, no_concern_basis_roles: ["object_original"] },
    ] : [], issues: [], preview: { body: "SERVER BODY\n" + stored.form.purpose, skill_md: "runtime_mode: deep_agent\nSERVER BODY\n" + stored.form.purpose,
      bundle_files: [{ path: "README.md", content: "server README" }] } };
}
function mock(path: string, exports: unknown) {
  const resolved = require.resolve(path);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports } as never;
}
mock("@/lib/api", { ...api,
  getSkillBriefOptions: async () => { if (sourceFailure) throw new Error("catalog unavailable"); return { operations: sourceOperations, objects: sourceRecordNote ? [{id:"single",available:false,note:sourceRecordNote}] : [] }; },
  beginAuthoringFormAnalysis: async (...args: any[]) => { calls.push({ name: "analysis-begin", args });
    if (beginDelay) return beginDelay(); analysisResult ||= analysisFixture(); return clone(analysisResult); },
  analyzeAuthoringFormTarget: async (...args: any[]) => { calls.push({ name: "analysis-target", args });
    if (analysisDelay) return analysisDelay(); if (args[2].target_id === targetFailure) throw new Error("target failed");
    return analyzed(args[2].target_id); },
  getAuthoringFormAnalysis: async (...args: any[]) => { calls.push({ name: "analysis-get", args });
    if (refreshFailure) throw refreshFailure; return clone(analysisResult); },
  cancelAuthoringFormAnalysis: async (...args: any[]) => { calls.push({ name: "analysis-cancel", args }); return { ...clone(analysisResult), status: "cancelled" }; },
  getWorkflowV2ResourceCatalog: async () => ({ capabilities: [], documents: [], collections: [] }),
  reviewAuthoringRequirement: async (...args: any[]) => { calls.push({ name: "review", args: clone(args) });
    return { status: "done", elapsed_s: 1, job: { what: "核对材料", object: "一份材料" }, split: { needed: false, parts: [] },
      questions: [], issues: [], documents: [], ...clone(reviewResult || {}), revision: args[1] }; },
  proposeAuthoringShape: async (...args: any[]) => { calls.push({ name: "propose", args: clone(args) });
    return clone(proposalResult || { status: "done", elapsed_s: 1, revision: args[1], shape: shape(), suggestions: [], notes: [] }); },
  // Like the server: the confirmed shape is saved on the form as a new revision.
  confirmAuthoringShape: async (...args: any[]) => { calls.push({ name: "confirm-shape", args: clone(args) });
    stored = { ...stored, revision: stored.revision + 1, generation: undefined,
      form: { ...stored.form, author_shape: serverShape(args[2]), author_shape_confirmation: { ...confirmation } } as AuthoringFormInput };
    return clone(stored); },
  draftAuthoringFormFromText: async (...args: any[]) => { calls.push({ name: "describe", args: clone(args) });
    if (describeDelay) await describeDelay; if (describeError) throw describeError; return clone(describeResult); },
  createAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "create", args: clone(args) });
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    stored = draft(serverForm(args[0].form)); return clone(stored);
  },
  updateAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "update", args: clone(args) });
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    if (args[1].preview_run_id) { stored.generation = { ...stored.generation!, preview_run_id: args[1].preview_run_id }; return clone(stored); }
    stored = { ...stored, revision: stored.revision + 1, form: clone(serverForm(args[1].form)), generation: undefined }; return clone(stored);
  },
  getAuthoringForm: async (...args: any[]) => { calls.push({ name: "get", args }); if (loadError) throw loadError; return clone(stored); },
  reopenAuthoringForm: async (...args: any[]) => { calls.push({ name: 'reopen', args: clone(args) }); if (loadError) throw loadError; return clone(stored); },
  prepareAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "prepare", args: clone(args) });
    if (delayedPrepare) return delayedPrepare();
    const result = clone(prepareResult || prepared());
    if (args[1].no_concern_reference_check_ids) result.checks.forEach(item => {
      item.no_concern_basis_roles = args[1].no_concern_reference_check_ids.includes(item.check_id)
        ? ["object_original", "reference_original"] : ["object_original"];
    });
    return result;
  },
  generateAuthoringForm: async (...args: any[]) => { calls.push({ name: "generate", args: clone(args) }); if (generateDelay) await generateDelay(); if (generationFailure) throw generationFailure;
    const result = { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit",
      ...(stored.form.mode !== "workflow" && stored.form.processing === "document" ? {
        document_batch_entry: { skill_id: "sections", version_id: "sections-v1", editor_kind: "workflow", editor_url: "/skill-studio/flow/sections?version=sections-v1" },
      } : {}) };
    stored.generation = { ...prepared(), apply_result: result }; return result;
  },
  getEncounterTrialReadiness: async () => ({ run_id: 'preview-one', trial_valid: true, approved: encounterApproved,
    can_approve: trialRole === 'admin', reason: null, message_zh: null, publish_reason: 'encounter_trial_run_required', publish_message_zh: '等待管理员核对批准。' }),
  approveEncounterTrial: async (...args: any[]) => { calls.push({name:'approve-record', args}); encounterApproved = true; },
  getSkillDetail: async () => { if (professionalReadFailure) throw new Error("unavailable"); return { skill_id: "skill-one", visibility_scope: "user" }; },
  listSkillVersions: async () => versionPublished ? [{ skill_version_id: "version-one", is_published: true }] : [],
  downloadChatArtifact: async (...args: any[]) => { calls.push({ name: "artifact", args }); },
  getSavedVersionPreview: async (...args: any[]) => { calls.push({ name: "preview", args }); if (previewFailure) throw previewFailure; return clone(preview); },
  getLibraryFileTextPreview: async (id: string) => ({ file_id: id, original_name: "样例.md", content: "期望的样例正文", truncated: false }),
  cancelSavedVersionPreview: async () => { preview = { ...preview, status: "cancelled", cancel_requested_at: "today" }; return {}; },
  publishSkillVersion: async (...args: any[]) => { calls.push({ name: "publish", args }); if (publishFailure) throw publishFailure;
    if (publishDelay) return publishDelay(); return { status: "published", ...(batchMissing ? {record_batch_entry:null,record_batch_message:'批量草稿暂未生成：暂时无法解析已发布的单份能力依赖，可在能力详情点「生成批量草稿」重试'}
      : stored.form.mode !== "workflow" && stored.form.processing === "encounter" ? {record_batch_entry:{skill_id:"batch",version_id:"batch-v1",editor_url:"/skill-studio/flow/batch?version=batch-v1"}} : {}) };
  },
  createRecordBatchDraft: async (...args: any[]) => { calls.push({ name: 'batch-retry', args }); return {record_batch_entry:{skill_id:'batch',version_id:'batch-v1',editor_url:'/skill-studio/flow/batch?version=batch-v1'}}; },
  listAuthoringForms: async (...args: any[]) => { calls.push({ name: "list", args }); return { items: [{ ...stored, name: stored.form.name, processing: stored.form.mode === "workflow" ? undefined : stored.form.processing }], total: 1, page: 1, page_size: 10 }; },
  getLibraryFile: async (id: string) => file(id, id === "uploaded" ? "sample.md" : id === "binary" ? "报告.xlsx" : id === "guide" ? "指南.pdf" : `${id}.md`),
  uploadChatFiles: async (...args: any[]) => { calls.push({ name: "chat-upload", args }); return [{ file_id: "uploaded", is_ready: chatUploadReady }]; },
  uploadLibraryFiles: async (...args: any[]) => { calls.push({ name: "upload", args }); return {
    files: [{ file_id: "uploaded", original_name: "sample.md" }], skipped: [], failed: [], summary: {},
  }; },
});
let professionalReadFailure = false;
let trialRole = "admin";
let encounterApproved = false;
mock("@/lib/auth-context", { useAuth: () => ({ user: { role: trialRole, access_profile: "standard" } }) });
mock("next/navigation", { useSearchParams: () => new URL(window.location.href).searchParams, useRouter: () => ({ push: (href: string) => calls.push({ name: 'navigate', args: [href] }) }) });
mock("@/components/layout/header", { Header: () => <header>现有页头</header> });
mock("@/components/skill-editor/EnhancedFilePicker", { __esModule: true, default: (props: any) => {
  pickerProps = props;
  return props.open ? <div role="dialog" aria-label="现有依据选择器"><button onClick={() => props.onConfirm([{ file: file("guide", "指南.pdf"), role: "reference" }])}>选定指南</button></div> : null;
} });
mock("@/components/knowledge-sources/AnswerSourcesWithPreview", { AnswerSourcesWithPreview: (props: any) => { sourceProps = props; return props.grounding ? <p>已保存来源</p> : null; } });
mock("@/components/skill-run/EncounterSelector", { EncounterSelector: (props: any) => <button onClick={() => props.onChange({ encounter_id: "record-one", version_id: "record-v1" })}>选择固定病历</button> });
mock("@/components/skill-editor/TestRunner", { __esModule: true, default: (props: any) => {
  runnerProps = props;
  React.useEffect(() => { if (props.autoRunToken) {
    props.onSavedVersionRunChange({ runId: preview.run_id, running: false, detail: clone(preview) });
  } }, [props.autoRunToken]);
  return null;
} });
const { render, cleanup, fireEvent, screen, within } = require("@testing-library/react") as typeof import("@testing-library/react");
const { FormPage } = require("./FormPage") as typeof import("./FormPage");
const { AssetRoleDialog } = require("./AssetRoleDialog") as typeof import("./AssetRoleDialog");
async function settle() { await React.act(async () => { await Promise.resolve(); await Promise.resolve(); }); }
// Autosave waits on a 1500ms setTimeout. Tests that exercise it fake only that
// timer API from the start of the test and advance the clock in small steps,
// flushing promises between steps, so the same timing contract is checked
// without real waiting.
function fakeTimers() { nodeMock.timers.enable({ apis: ["setTimeout"] }); }
async function advance(ms: number) {
  for (let elapsed = 0; elapsed < ms; elapsed += 50) {
    await React.act(async () => { nodeMock.timers.tick(Math.min(50, ms - elapsed)); await new Promise(resolve => setImmediate(resolve)); });
  }
}
async function mount(saved = false) {
  window.history.replaceState(null, "", `/skill-studio/create${saved ? "?draft_id=draft-one" : ""}`);
  render(<FormPage />); await settle();
  // A new ability opens on "describe first"; these tests start from the form itself.
  if (!saved) { fireEvent.click(screen.getByRole("button", { name: "直接填表" })); await settle(); }
}
function input(key: string) { return document.getElementById(`form-${key}`) as HTMLTextAreaElement; }
// The page's right column; the result-shape card has its own preview aside further up.
function sidebar() { return Array.from(document.querySelectorAll("aside")).find(item => !item.closest('[data-testid="shape-confirm"]'))!; }
function edit(key: string, value: string) { fireEvent.change(input(key), { target: { value } }); }
function button(label: string) { return screen.getByRole("button", { name: label }); }
async function click(label: string) { fireEvent.click(button(label)); await settle(); }
async function startTrial() {
  const text = screen.queryByLabelText("本次输入文字") as HTMLTextAreaElement | null;
  if (text && !text.value) fireEvent.change(text, { target: { value: "处方正文" } });
  await click("开始试跑");
}
afterEach(() => {
  sourceOperations = []; sourceFailure = false; sourceRecordNote = ""; encounterApproved = false; batchMissing = false;
  cleanup(); describeResult = null; describeError = null; describeDelay = null; professionalReadFailure = false; trialRole = "admin"; calls.length = 0; stored = draft(); analysisResult = null; targetFailure = null; analysisDelay = null; beginDelay = null; refreshFailure = null; generationFailure = null; generateDelay = null; scrollTargets = []; saveError = null; loadError = null; delayedSave = null;
  normalizeServer = false; delayedPrepare = null; prepareResult = null; preview = trial(); publishFailure = null; previewFailure = null; publishDelay = null; versionPublished = false; chatUploadReady = true; dom.window.confirm = () => true;
  reviewResult = null; proposalResult = null; assigned = []; window.sessionStorage.clear();
  nodeMock.timers.reset();
});

test("workflow draft opens cards and cannot enter ability trial or publication", async () => {
  const { processing, record_variant, ...common } = emptyForm;
  stored.form = { ...common, mode: "workflow", cards: { schema_version: "workflow_cards/v1", form_revision: 0,
    start_fields: [], steps: [], output_fields: [] } };
  stored.generation = { ...prepared(), apply_result: { skill_id: "workflow-one", version_id: "workflow-version", editor_url: "/skills/workflow-one/edit" }, preview_run_id: "workflow-trial" };
  await mount(true);
  assert.ok(screen.getByText("流程设计概要"));
  assert.ok(button("打开已保存版本"));
  assert.equal((button("保存草稿") as HTMLButtonElement).disabled, true);
  assert.equal(screen.queryByRole("button", { name: "开始试跑" }), null);
  assert.equal(screen.queryByRole("button", { name: "发布" }), null);
  assert.equal(calls.some(call => ["update", "generate", "publish"].includes(call.name)), false);
});
test('existing version reopens exact form and revision generates on that form, not create', async () => {
  stored = draft({ ...emptyForm, name: '原能力', purpose: '原用途', input: '原输入', output: '原输出', notes: '版本原文' });
  stored.last_applied_generation = { ...prepared(), apply_result: { skill_id: 'skill-one', version_id: 'published-version', editor_url: '/skills/skill-one/edit' } };
  window.history.replaceState(null, '', '/skill-studio/create?skill_id=skill-one&version_id=published-version');
  render(<FormPage />); await settle();
  assert.equal(input('notes').value, '版本原文');
  assert.equal(calls.find(c => c.name === 'reopen')!.args[0].version_id, 'published-version');
  assert.ok(screen.getByRole('heading', { name: '编辑能力' }));
  assert.ok(screen.getByText(/生成会创建新版本/));
  edit('notes', '新的原文'); await click('保存草稿'); await click('核对并准备草稿'); await click('生成草稿');
  assert.equal(calls.some(c => c.name === 'create'), false);
  assert.equal(calls.find(c => c.name === 'generate')!.args[0], 'draft-one');
  assert.equal(calls.some(c => c.name === 'publish'), false);
});
test('imported skill reopens as one prose box with its runtime kept, then checks and generates on that draft', async () => {
  for (const runtime_mode of ['deep_agent', 'default'] as const) {
    stored = draft({ ...emptyForm, name: '导入的技能', body: '# 标题\n\n原正文\n' });
    stored.preserved_runtime = { runtime_mode, files: runtime_mode === 'deep_agent'
      ? [{ asset_ref: 'ref-script', path: 'scripts/run.py', sha256: 'a'.repeat(64), size_bytes: 3 }] : [] };
    stored.form.basis_file_ids = ['guide'];
    window.history.replaceState(null, '', '/skill-studio/create?skill_id=skill-one&version_id=imported-version');
    render(<FormPage />); await settle();
    assert.equal(calls.find(c => c.name === 'reopen')!.args[0].version_id, 'imported-version');
    assert.ok(screen.getByText(/这是导入的技能，运行方式沿用导入时的设置/));
    assert.ok(screen.getByRole('heading', { name: '编辑能力' }));
    assert.equal(document.querySelectorAll('textarea').length, 1);
    assert.equal(input('body').value, '# 标题\n\n原正文\n');
    for (const section of sections) assert.equal(input(section.key), null);
    assert.equal(screen.queryByRole('radiogroup', { name: '处理什么' }), null);
    assert.equal(screen.queryByRole('tab', { name: '流程 · 串几个步骤' }), null);
    assert.equal((document.getElementById('ability-name') as HTMLInputElement).readOnly, true);
    assert.equal(screen.queryByRole('button', { name: '选择依据资料' }), null);
    assert.ok(screen.getByText('依据资料沿用原技能的绑定，这里不能修改。'));
    assert.equal(screen.queryByRole('button', { name: /移除依据/ }), null);
    assert.equal(!!screen.queryByRole('button', { name: '添加文件' }), runtime_mode === 'deep_agent');
    assert.equal(/[A-Za-z_]{4,}/.test(screen.getByText(/这是导入的技能/).textContent || ''), false);
    if (runtime_mode === 'deep_agent') await click('从新版本删除 scripts/run.py');
    edit('body', '# 标题\n\n改过的正文\n'); await click('保存草稿');
    const sent = calls.find(c => c.name === 'update')!.args[1].form;
    assert.equal(sent.body, '# 标题\n\n改过的正文\n');
    assert.deepEqual((sent.asset_operations || []).map((o: any) => [o.action, o.target_ref, o.before_sha256]),
      runtime_mode === 'deep_agent' ? [['delete', 'ref-script', 'a'.repeat(64)]] : []);
    await click('核对并准备草稿'); await click('生成草稿');
    assert.equal(calls.some(c => c.name === 'create'), false);
    assert.equal(calls.find(c => c.name === 'generate')!.args[0], 'draft-one');
    cleanup(); calls.length = 0;
  }
});
test('failed version recovery blocks writes and retries the same reopen request', async () => {
  loadError = new api.ApiRequestError(404, 'missing');
  window.history.replaceState(null, '', '/skill-studio/create?skill_id=skill-one&version_id=version-old');
  render(<FormPage />); await settle();
  assert.equal((button('保存草稿') as HTMLButtonElement).disabled, true);
  assert.equal(calls.some(c => c.name === 'create' || c.name === 'update'), false);
  const request = calls.find(c => c.name === 'reopen')!.args[0]; loadError = null;
  await click('重新加载填写内容');
  assert.deepEqual(calls.filter(c => c.name === 'reopen')[1].args[0], request);
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'), 'draft-one');
});

test("seven raw fields round-trip exactly, only purpose/input/output are required", async () => {
  await mount();
  assert.equal(document.querySelectorAll("textarea").length, 7);
  const raw = "  原文\n\n```python\n  x = 1\n```\n  ";
  for (const section of sections) { edit(section.key, raw + section.key); assert.equal(input(section.key).getAttribute("aria-required"), String(section.required)); }
  await click("保存草稿");
  const sent = calls.find(call => call.name === "create")!.args[0].form;
  for (const section of sections) assert.equal(sent[section.key], raw + section.key);
  assert.ok(screen.getByText("已保存"));
  cleanup(); await mount(true);
  for (const section of sections) assert.equal(input(section.key).value, raw + section.key);
});
test("restored CRLF is sent unchanged when another field changes", async () => {
  const original = "  原文\r\n\r\n```\r\n x\r\n```\r\n ";
  stored = draft({ ...emptyForm, purpose: original });
  await mount(true); edit("input", "输入"); await click("保存草稿");
  assert.equal(calls.find(call => call.name === "update")!.args[1].form.purpose, original);
});
test("existing scenarios keep substantial writing examples and document has all seven fields", () => {
  assert.equal(examples.length, 10);
  const doc = examples.find(item => item.group === "document")!;
  for (const { key } of sections) assert.ok(doc.fields[key].length > 0);
  for (const [group, count] of [["material", 3], ["table", 2], ["encounter", 2], ["workflow", 2]] as const) {
    assert.equal(examples.filter(item => item.group === group).length, count);
  }
  for (const item of examples.filter(item => item.group !== "document")) for (const { key } of sections) {
    const paragraphs = item.fields[key].split(/\n\s*\n/);
    assert.ok(paragraphs.length >= 2 && paragraphs.length <= 4, `${item.title}/${key}`);
    assert.ok(paragraphs.every(paragraph => paragraph.trim().length >= 30), `${item.title}/${key} has a short paragraph`);
    assert.ok(item.fields[key].length >= 160, `${item.title}/${key} is too abstract`);
    if (key === "output") assert.match(item.fields[key], /栏目|表头/);
  }
});
test("copy into an empty field closes examples and uses existing autosave", async () => {
  fakeTimers();
  stored = draft({ ...emptyForm }); await mount(true);
  await click("用途 · 什么时候用看例子"); await click("复制到这一栏");
  assert.equal(screen.queryByRole("dialog"), null);
  assert.equal(input("purpose").value, examples[0].fields.purpose);
  assert.ok(screen.getByText("已填入这一栏，请按本院情况修改"));
  edit("purpose", input("purpose").value + "\n本院补充");
  await advance(1700);
  assert.equal(calls.find(call => call.name === "update")!.args[1].form.purpose, examples[0].fields.purpose + "\n本院补充");
});
test("copy appends after exact original text and uses the currently selected type and scenario", async () => {
  const original = "  我的规则\r\n原文末尾 ";
  stored = draft({ ...emptyForm, checks: original }); await mount(true);
  await click("检查项和判断规则看例子");
  const group = screen.getByRole("tab", { name: "一次住院病历" }); fireEvent.mouseDown(group); fireEvent.click(group); await settle();
  const item = examples.find(item => item.title === "住院期间用药梳理与待核对事项")!;
  const scene = screen.getByRole("tab", { name: item.title }); fireEvent.mouseDown(scene); fireEvent.click(scene); await settle();
  await click("复制到这一栏");
  const expected = original + "\n\n" + item.fields.checks;
  assert.equal(input("checks").value, expected.replace(/\r\n/g, "\n"));
  assert.ok(screen.getByText("已追加到末尾，请按本院情况修改"));
  await click("保存草稿");
  assert.equal(calls.find(call => call.name === "update")!.args[1].form.checks, expected);
});
test("read-only fields still show examples but hide their copy button", async () => {
  loadError = new api.ApiRequestError(403, "no edit permission"); await mount(true);
  assert.equal(input("purpose").readOnly, true);
  await click("用途 · 什么时候用看例子");
  assert.ok(screen.getByRole("dialog"));
  assert.equal(screen.queryByRole("button", { name: "复制到这一栏" }), null);
  assert.equal(calls.some(call => call.name === "create" || call.name === "update"), false);
});
for (const processing of ["material", "table", "encounter"] as const) {
  test(`${processing} opens matching examples and resets to the matching group when reopened`, async () => {
    stored = draft({ ...emptyForm, processing }); await mount(true);
    await click("用途 · 什么时候用看例子");
    const group = exampleGroups.find(item => item.key === processing)!;
    assert.equal(screen.getByRole("tab", { name: group.title }).getAttribute("aria-selected"), "true");
    assert.ok(screen.getByText(examples.find(item => item.group === processing)!.fields.purpose, { normalizer: value => value }));
    const other = screen.getByRole("tab", { name: "流程模式" });
    fireEvent.mouseDown(other); fireEvent.click(other); await settle();
    await click("关闭"); await click("输入说明看例子");
    assert.equal(screen.getByRole("tab", { name: group.title }).getAttribute("aria-selected"), "true");
    assert.ok(screen.getByText(examples.find(item => item.group === processing)!.fields.input, { normalizer: value => value }));
  });
}
test("switching every example and field preserves all raw text and saves no example content", async () => {
  await mount();
  const originals = Object.fromEntries(sections.map(({ key }) => [key, `  我的${key}原文\n第二段\n `]));
  for (const { key } of sections) edit(key, originals[key]);
  for (const { key, title } of sections) {
    await click(`${title}看例子`);
    assert.ok(screen.getByText(exampleNotice));
    for (const group of exampleGroups) {
      const groupTab = screen.getByRole("tab", { name: group.title });
      fireEvent.mouseDown(groupTab); fireEvent.click(groupTab); await settle();
      for (const item of examples.filter(item => item.group === group.key)) {
        const tab = screen.getByRole("tab", { name: item.title });
        fireEvent.mouseDown(tab); fireEvent.click(tab); await settle();
        assert.ok(screen.getByText(item.fields[key], { normalizer: value => value }));
        for (const section of sections) assert.equal(input(section.key).value, originals[section.key]);
      }
    }
    await click("关闭");
  }
  await click("保存草稿");
  const saved = calls.find(call => call.name === "create")!.args[0].form;
  for (const { key } of sections) assert.equal(saved[key], originals[key]);
});
test("processing switch invalidates server preview and checklist confirmation", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "核对重复用药" }); await mount(true);
  await click("整理检查项"); assert.ok(screen.getByText("1. 重复用药"));
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  assert.ok(screen.getByText(/本次核对已确认/));
  fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  assert.equal(screen.queryByText("1. 重复用药"), null); assert.equal(screen.queryByText(/本次核对已确认/), null);
  assert.ok(screen.getByText("待服务器确认正文和文件落点。"));
  await click("保存草稿"); assert.equal(calls.find(call => call.name === "update")!.args[1].form.processing, "material");
});
test("all three processing choices persist and record report choice is explicit", async () => {
  await mount();
  for (const title of ["表格逐行或分组", "一次住院病历", "一份材料"]) {
    fireEvent.click(screen.getByRole("radio", { name: new RegExp(title) })); await click("保存草稿");
  }
  assert.deepEqual(calls.filter(call => ["create", "update"].includes(call.name)).map(call => call.args.at(-1).form.processing), ["table", "encounter", "material"]);
  fireEvent.keyDown(screen.getByRole("radio", { name: /一份材料/ }), { key: "ArrowRight" });
  assert.equal(screen.getByRole("radio", { name: /表格逐行或分组/ }).getAttribute("aria-checked"), "true");
});
test("table checklist uses server quotes, per-item basis setting and resets confirmation", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "核对重复用药" }); await mount(true);
  await click("整理检查项");
  assert.ok(screen.getByText("原文：核对重复用药")); assert.equal(input("checks").value, "核对重复用药");
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  fireEvent.click(screen.getByRole("checkbox", { name: "重复用药未见问题须引资料" })); await settle();
  assert.deepEqual(calls.filter(call => call.name === "prepare").at(-1)!.args[1], { expected_revision: 0, no_concern_reference_check_ids: ["duplicate"] });
  assert.equal((screen.getByRole("checkbox", { name: "我已核对检查项" }) as HTMLButtonElement).getAttribute("data-state"), "unchecked");
  assert.equal(screen.getByRole("checkbox", { name: "重复用药未见问题须引资料" }).getAttribute("data-state"), "checked");
  edit("checks", "新的原文"); assert.equal(screen.queryByText("1. 重复用药"), null);
});
test("reference tool checklist selections are sent by check id and clear confirmation", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "核对重复用药" }); await mount(true);
  await click("整理检查项");
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  fireEvent.click(screen.getByRole("checkbox", { name: "重复用药未见问题需先查过相互作用库" })); await settle();
  assert.deepEqual(calls.filter(call => call.name === "prepare").at(-1)!.args[1], {
    expected_revision: 0, no_concern_requires_tools: { duplicate: ["check_drug_interactions"] },
  });
  assert.equal(screen.getByRole("checkbox", { name: "我已核对检查项" }).getAttribute("data-state"), "unchecked");
});
test("reference tool multi-select preserves other selections and supports clearing", () => {
  const prepared: AuthoringFormPrepared = { source_revision: 0, checks_status: "organized", issues: [], checks: [{
    check_id: "c", label: "检查", instruction: "核对", source_quote: "核对", no_concern_requires_tools: ["check_drug_interactions"],
  }] };
  const requests: any[] = [];
  render(<ChecksReview prepared={prepared} raw="核对" table busy={false} disabled={false} reviewed
    onReview={() => {}} onPrepare={request => requests.push(request)} />);
  fireEvent.click(screen.getByRole("checkbox", { name: "检查未见问题需先查过说明书库" }));
  assert.deepEqual(requests.at(-1), { no_concern_requires_tools: { c: ["check_drug_interactions", "read_drug_label"] } });
  fireEvent.click(screen.getByRole("checkbox", { name: "检查未见问题需先查过相互作用库" }));
  assert.deepEqual(requests.at(-1), { no_concern_requires_tools: { c: [] } });
});
test("organizing failure keeps raw text; table cannot confirm a fabricated list", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "原文" }); prepareResult = { source_revision: 0, checks_status: "failed", checks: [], issues: [] };
  await mount(true); await click("整理检查项");
  assert.equal(input("checks").value, "原文"); assert.ok(screen.getByText(/表格检查需要逐项清单/));
  assert.ok(screen.queryByRole("checkbox", { name: "我已核对检查项" }));
  prepareResult = null; await click("整理检查项"); assert.ok(screen.getByText("1. 重复用药"));
});
test("organizing failure shows the server item reason and keeps retry available", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "合成检查原文" });
  prepareResult = { source_revision: 0, checks_status: "failed", checks: [], issues: [],
    checks_error: "第 3 项的原话在原文里找不到，请检查是否改动过原文（checks_source_quote_invalid）。原文已保留；可重试或只核对原文。" };
  await mount(true); await click("整理检查项");
  assert.ok(screen.getByText(/第 3 项的原话在原文里找不到/));
  assert.ok(screen.getByText(/checks_source_quote_invalid/));
  assert.equal(input("checks").value, "合成检查原文");
  assert.equal((screen.getByRole("button", { name: "整理检查项" }) as HTMLButtonElement).disabled, false);
  assert.ok(screen.queryByRole("checkbox", { name: "我已核对检查项" }));
});
test("six asset roles restore with the correct planned paths, without declaring binary materialized", async () => {
  stored = draft({ ...emptyForm, assets: assetRoles.map(role => ({ file_id: role.key, role: role.key })) }); await mount(true);
  for (const role of assetRoles) assert.ok(screen.getAllByText(new RegExp(assetPath(role.key, `${role.key}.md`).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))).length > 0);
  stored.form.assets.push({ file_id: "binary", role: "template" }); cleanup(); await mount(true);
  prepareResult = { ...prepared(), external_assets: [{ file_id: "binary", role: "template", name: "报告.xlsx", status: "library_only", message: "保存在文件库，尚未进入目录" }] };
  await click("SKILL.md"); assert.ok(screen.getAllByText("保存在文件库，尚未进入目录").length > 0);
  const aside = sidebar();
  assert.equal(within(aside).queryByRole("button", { name: "assets/templates/报告.xlsx" }), null);
});
test("upload goes through library then explicit role confirmation before saving", async () => {
  await mount();
  fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["text"], "sample.md")] } }); await settle();
  assert.ok(screen.getByText("这些文件用来做什么？")); assert.equal(calls.filter(call => call.name === "create").length, 0);
  await click("确认用途"); await click("保存草稿");
  assert.deepEqual(calls.find(call => call.name === "create")!.args[0].form.assets, [{ file_id: "uploaded", role: "input_sample" }]);
  assert.equal(calls.find(call => call.name === "upload")!.args[0].library_category, "my_files");
  assert.equal(calls.find(call => call.name === "upload")!.args[0].upload_origin, "authoring_form");
});
test("asset role dialog uses the existing Select and displays all six landing paths", async () => {
  let selected: unknown;
  render(<AssetRoleDialog files={[{ file_id: "one", original_name: "file.md" }]} onClose={() => undefined} onConfirm={value => { selected = value; }} />);
  for (const role of assetRoles) {
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" }); await settle();
    fireEvent.click(screen.getByRole("option", { name: role.title })); await settle();
    assert.ok(screen.getByText(`预定落点：${assetPath(role.key, "file.md")} · 待服务器核对`));
  }
  await click("确认用途"); assert.deepEqual(selected, [{ file_id: "one", role: "readme" }]);
});
test("basis picker is restricted to reference documents and selected IDs persist separately", async () => {
  await mount(); await click("选择依据资料"); assert.equal(pickerProps.referenceDocumentsOnly, true);
  // Same server predicate as resource binding: files that prepare would refuse are never offered.
  assert.equal(pickerProps.authoringBindableOnly, true);
  await click("选定指南"); await click("保存草稿");
  assert.deepEqual(calls.find(call => call.name === "create")!.args[0].form.basis_file_ids, ["guide"]);
  assert.deepEqual(stored.form.assets, []); assert.ok(screen.getByText("指南.pdf"));
  cleanup(); await mount(true); assert.ok(screen.getByRole("button", { name: "移除依据 指南.pdf" }));
  await click("移除依据 指南.pdf"); await click("保存草稿"); assert.deepEqual(stored.form.basis_file_ids, []);
});
test("partial form autosaves with stable draft ID and manual save uses the latest revision", async () => {
  fakeTimers();
  await mount(); edit("purpose", "暂时只填用途");
  await advance(1650);
  assert.equal(calls.filter(call => call.name === "create").length, 1);
  assert.equal(new URL(window.location.href).searchParams.get("draft_id"), "draft-one");
  edit("notes", "补充"); await click("保存草稿");
  assert.equal(calls.find(call => call.name === "update")!.args[1].expected_revision, 0); assert.equal(stored.form.input, "");
});
test("server-normalized form (mode added, other key order) is not a change and does not autosave in a loop", async () => {
  fakeTimers();
  normalizeServer = true;
  stored = draft(serverForm({ ...emptyForm, purpose: "已有用途" }) as any);
  await mount(true);
  assert.equal(screen.queryByText("有未保存的修改"), null);
  edit("input", "新写的输入");
  await advance(1650);
  await advance(3400);
  assert.equal(calls.filter(call => call.name === "update").length, 1);
  assert.ok(screen.getByText("已保存"));
});
test("save failure preserves original text and explicit retry reuses create request ID", async () => {
  saveError = new Error("offline"); await mount(); edit("purpose", "不丢失"); await click("保存草稿");
  assert.equal(input("purpose").value, "不丢失"); assert.ok(screen.getByRole("alert"));
  saveError = null; await click("保存草稿");
  const creates = calls.filter(call => call.name === "create"); assert.equal(creates[0].args[0].create_request_id, creates[1].args[0].create_request_id);
  assert.ok(screen.getByText("已保存"));
});
test("409 never overwrites local text; server reload requires user choice", async () => {
  await mount(true); edit("purpose", "本页未保存原文"); saveError = new api.ApiRequestError(409, "conflict", "form_revision_conflict");
  await click("保存草稿"); assert.equal(input("purpose").value, "本页未保存原文");
  assert.equal(input("purpose").readOnly, true); assert.equal(input("purpose").disabled, false, "conflict text remains focusable and copyable");
  dom.window.confirm = () => false; await click("重新加载服务器内容"); assert.equal(input("purpose").value, "本页未保存原文");
  stored.form.purpose = "服务器内容"; dom.window.confirm = () => true; saveError = null;
  await click("重新加载服务器内容"); assert.equal(input("purpose").value, "服务器内容");
});
test("continue lists saved forms and restores seven fields and server generation with confirmation reset", async () => {
  stored = draft({ ...emptyForm, purpose: "之前保存的用途", checks: "检查" }); stored.generation = prepared();
  await mount(); await click("继续填写"); assert.ok(screen.getByText(/这里只列出你本人/));
  fireEvent.click(screen.getByRole("button", { name: /未命名能力 · 一份材料/ })); await settle();
  assert.equal(input("purpose").value, "之前保存的用途"); assert.ok(screen.getByText("1. 重复用药"));
  assert.equal(screen.getByRole("checkbox", { name: "我已核对检查项" }).getAttribute("data-state"), "unchecked");
});
test("SKILL preview uses the server response only", async () => {
  await mount(); edit("purpose", "原文"); await click("SKILL.md");
  assert.ok(screen.getByText("SERVER BODY 原文", { exact: false }));
  assert.equal(screen.queryByText(/runtime_mode/), null);
  assert.deepEqual(calls.filter(call => call.name === "prepare")[0].args, ["draft-one", { expected_revision: 0 }]);
});
test("late save preserves edits made while the request was pending", async () => {
  await mount(); edit("purpose", "请求时的正文");
  let resolve!: (value: AuthoringFormDraft) => void;
  delayedSave = () => new Promise(done => { resolve = done; });
  fireEvent.click(button("保存草稿")); await settle(); edit("purpose", "后来写的正文");
  await React.act(async () => { resolve(draft({ ...emptyForm, purpose: "请求时的正文" })); }); await settle();
  assert.equal(input("purpose").value, "后来写的正文"); assert.ok(screen.getByText("有未保存的修改"));
});
test("late prepare is discarded after a processing change", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "原文" }); await mount(true);
  let resolve!: (value: AuthoringFormPrepared) => void;
  delayedPrepare = () => new Promise(done => { resolve = done; });
  fireEvent.click(button("整理检查项")); await settle();
  fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  await React.act(async () => { resolve(prepared()); }); await settle();
  assert.equal(screen.queryByText("1. 重复用药"), null); assert.ok(screen.getByText("待服务器确认正文和文件落点。"));
});
test("failed initial restore cannot silently create a different draft", async () => {
  loadError = new api.ApiRequestError(404, "missing"); await mount(true);
  assert.equal((button("保存草稿") as HTMLButtonElement).disabled, true); assert.ok(screen.getByRole("alert"));
  loadError = null; await click("重新加载填写内容"); assert.equal(calls.filter(call => call.name === "create").length, 0);
});
test("dirty form warns on close and cancelling internal navigation keeps raw text", async () => {
  await mount(); edit("purpose", "未保存原文");
  const before = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(before); assert.equal(before.defaultPrevented, true);
  const link = document.createElement("a"); link.href = "/skills"; document.body.appendChild(link);
  dom.window.confirm = () => false;
  const event = new MouseEvent("click", { bubbles: true, cancelable: true }); link.dispatchEvent(event);
  assert.equal(event.defaultPrevented, true); assert.equal(input("purpose").value, "未保存原文"); link.remove();
  const taskButton = document.createElement("button"); taskButton.setAttribute("aria-label", "新建任务"); document.body.appendChild(taskButton);
  const taskEvent = new MouseEvent("click", { bubbles: true, cancelable: true }); taskButton.dispatchEvent(taskEvent);
  assert.equal(taskEvent.defaultPrevented, true); taskButton.remove();
});

// A complete new ability whose result shape is already confirmed (step ③), so it may be generated.
function fullForm(extra: Partial<AbilityAuthoringFormInput> = {}): AbilityAuthoringFormInput {
  return shaped({ ...emptyForm, name: "我的能力", purpose: "用途", input: "输入", output: "输出", ...extra });
}
async function generate(extra: Partial<AbilityAuthoringFormInput> = {}) {
  stored = draft(fullForm(extra)); await mount(true); await click("核对并准备草稿");
  if (extra.checks) { fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle(); }
  await click("生成草稿");
}
test("ability name is a placeholder and legacy unnamed values do not prefix typing", async () => {
  await mount(); const name = screen.getByLabelText("能力名称") as HTMLInputElement;
  assert.equal(name.value, ""); assert.equal(name.placeholder, "未命名能力");
  assert.ok(screen.getByText("未命名能力/"));
  fireEvent.change(name, { target: { value: "走查能力" } }); await click("保存草稿"); assert.equal(stored.form.name, "走查能力");
  cleanup(); stored = draft({ ...emptyForm, name: "未命名能力" }); await mount(true);
  assert.equal((screen.getByLabelText("能力名称") as HTMLInputElement).value, ""); assert.equal(stored.form.name, "未命名能力");
});
test("ability generation stays on the form and exposes trial and publish as before", async () => {
  await generate();
  assert.equal(window.location.pathname, "/skill-studio/create");
  assert.equal(calls.some(c => c.name === 'navigate'), false);
  assert.ok(screen.getByText("试跑与发布")); assert.ok(screen.getByRole("button", { name: "开始试跑" }));
});
test("processing cards align left and resume identifies name, type and save time", async () => {
  stored = draft(fullForm({ processing: "table" })); await mount();
  for (const card of screen.getAllByRole("radio")) { assert.ok(card.className.includes("justify-start")); assert.ok(card.firstElementChild?.className.includes("w-full")); }
  await click("继续填写"); assert.ok(screen.getByRole("button", { name: /我的能力 · 表格逐行或分组.*最近保存/ }));
});
test("confirmed asset landing paths are consistent before save and after resume and truncate filenames", async () => {
  await mount(); fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["text"], "sample.md")] } }); await settle();
  await click("确认用途");
  const aside = sidebar();
  const path = "assets/samples/input/sample.md";
  const entry = within(aside).getByRole("button", { name: path });
  assert.ok(entry.querySelector("span")?.className.includes("truncate")); assert.equal(entry.querySelector("span")?.getAttribute("title"), path);
  await click("保存草稿"); cleanup(); await mount(true);
  assert.ok(within(sidebar()).getByRole("button", { name: "assets/samples/input/sample.md" }));
  assert.equal(screen.queryByText("待确认的随附文件"), null);
});
test("generate uses confirmed hashes; trial sends real text and exact saved version then compares sample", async () => {
  await generate({ assets: [{ file_id: "sample", role: "input_sample" }, { file_id: "out", role: "output_sample" }] });
  assert.deepEqual(calls.find(c => c.name === "generate")!.args[1], { expected_revision: 0, prepared_hash: "server-hash", checks_review_hash: "checks-hash", review_mode: "organized" });
  fireEvent.change(screen.getByLabelText("本次输入文字"), { target: { value: "  真实正文\n " } }); await startTrial();
  assert.equal(runnerProps.skillId, "skill-one"); assert.equal(runnerProps.skillVersionId, "version-one");
  assert.equal(runnerProps.savedVersionPreview, true); assert.equal(runnerProps.hideControls, true);
  assert.deepEqual(runnerProps.inputs, { input: "  真实正文\n " }); assert.deepEqual(runnerProps.inputFiles, ["sample"]);
  assert.ok(screen.getByText("实际试跑答案")); assert.ok(screen.getByText("期望的样例正文"));
  assert.ok(screen.getByTestId("trial-compare").className.includes("lg:grid-cols-2"));
  assert.equal(screen.queryByRole("link", { name: "高级配置与试跑核对（专业编辑器）" }), null);
});
test("a material trial with no text and no file does not start", async () => {
  await generate(); await click("开始试跑");
  assert.ok(screen.getByText(/还没有试跑材料/)); assert.equal(runnerProps.autoRunToken, 0);
  assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
  assert.ok(screen.getByText(/PDF、Word \.docx、文本 \.txt\/\.md/));
});
test("no sample renders only real results; binary output sample stays file preview and download", async () => {
  await generate(); await startTrial(); assert.equal(screen.queryByRole("region", { name: "输出样例" }), null);
  assert.ok(screen.getByTestId("run-result-renderer")); cleanup();
  await generate({ assets: [{ file_id: "binary", role: "output_sample" }] });
  assert.ok(screen.getAllByText("报告.xlsx", { selector: "p" }).length); assert.ok(button("预览样例")); assert.ok(button("下载样例"));
  assert.equal(screen.queryByText("期望的样例正文"), null);
});
test("table trial uses the current ordinary text result when no checker report is returned", async () => {
  await generate({ processing: "table", checks: "核对重复用药" });
  preview = trial({ output: "表格检查文字结果", output_object: null });
  await startTrial(); assert.ok(screen.getByText("表格检查文字结果"));
});
test("table trial reads one object's text and never sends a file it would ignore", async () => {
  await generate({ processing: "table", assets: [{ file_id: "sample", role: "input_sample" }] });
  assert.equal(screen.queryByLabelText("输入样例文件"), null);
  assert.ok(screen.getByText(/整张 Excel\/CSV 请发布后用自动生成的“·表格批量”入口运行/));
  await click("开始试跑"); assert.ok(screen.getByText(/还没有试跑材料/));
  await startTrial(); assert.deepEqual(runnerProps.inputFiles, []);
});
test("every raw field, processing choice, assets and basis changes expire prior trial even after save", async () => {
  for (const key of ["name", ...sections.map(s => s.key), "processing", "assets", "basis_files"]) {
    cleanup(); await generate(); await startTrial();
    if (key === "name") fireEvent.change(screen.getByLabelText("能力名称"), { target: { value: "新名字" } });
    else if (key === "processing") fireEvent.click(screen.getByRole("radio", { name: /表格逐行或分组/ }));
    else if (key === "assets") {
      fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["x"], "sample.md")] } }); await settle(); await click("确认用途");
    } else if (key === "basis_files") { await click("选择依据资料"); await click("选定指南"); }
    else edit(key, "改动后的内容");
    assert.ok(screen.getByText("草稿已过期，需重新生成后再试跑")); assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
    await click("保存草稿"); assert.ok(screen.getByText("草稿已过期，需重新生成后再试跑"));
    // The dead, disabled start button is gone; the trial card offers the real next step instead.
    assert.equal(screen.queryByRole("button", { name: "开始试跑" }) === null, true);
    // A changed output text drops the confirmed result shape: that next step waits for step ③ again.
    const reshape = key === "output";
    assert.equal((within(screen.getByTestId("authoring-trial")).getByRole("button", { name: "重新核对并准备草稿" }) as HTMLButtonElement).disabled, reshape);
    assert.equal(!!screen.queryByText(gateHint), reshape);
  }
});
test("publish confirmation requires review and gate refusal preserves actual reason and original text", async () => {
  await generate(); await startTrial(); await click("发布能力");
  assert.equal((button("确认发布") as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByText(/使用范围：仅本人/));
  fireEvent.click(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" })); await settle();
  publishFailure = new api.ApiRequestError(422, "gate", "encounter_trial_fact_check_required", "等待管理员核对病历事实与出处并批准用于发布。", {
    publish_gate_readiness: {code:'encounter_trial_fact_check_required',params:{},legacy_message:'encounter_trial_fact_check_required',severity:'error',
      message_zh:'等待管理员核对病历事实与出处并批准用于发布。',fix_hint_zh:'请联系管理员核对。'}});
  await click("确认发布"); assert.ok(screen.getAllByText(/等待管理员核对病历事实与出处/).length);
  assert.equal(input("purpose").value, "用途"); assert.equal(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" }).getAttribute("data-state"), "checked");
  publishFailure = null; await click("确认发布"); assert.ok(screen.getByText("已发布。可在能力页查看和使用。"));
  assert.deepEqual(calls.filter(c => c.name === "publish").at(-1)!.args, ["skill-one", "version-one", ""]);
});
test("failed, cancelled, in-flight and wrong-version trials never enable publish", async () => {
  for (const extra of [{ status: "failed", error_text: "authoring_result_text_empty" }, { status: "cancelled" }, { status: "running" }, { skill_version_id: "old" }, { run_purpose: "production_review" }]) {
    cleanup(); await generate(); preview = trial(extra); await startTrial(); assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
    if (extra.status === "failed") assert.ok(screen.getByText("运行结束但没有产生任何文本输出。"));
    if (extra.status === "running") { await click("停止试跑"); assert.ok(screen.getByText("试跑已停止，请重新试跑。")); }
  }
});
test("missing run ID or disconnected stream does not authorize publish", async () => {
  await generate(); await startTrial();
  await React.act(async () => { runnerProps.onSavedVersionRunChange({ runId: null, running: false, detail: null, error: "没有运行编号" }); });
  assert.ok(screen.getByText("没有运行编号")); assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
  await React.act(async () => { runnerProps.onSavedVersionRunChange({ runId: "preview-one", running: false, detail: null }); });
  assert.ok(screen.getByText(/未能读取完整试跑记录/)); assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
});
test("resume fetches persisted exact-version preview and resets human confirmation", async () => {
  stored = draft(fullForm()); stored.generation = { ...prepared(), apply_result: { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit" }, preview_run_id: "preview-one" };
  await mount(true); assert.ok(screen.getByText("实际试跑答案")); assert.ok(calls.find(c => c.name === "preview"));
  await click("发布能力"); assert.equal(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" }).getAttribute("data-state"), "unchecked");
});
test("publication re-reads current run; a changed persisted verdict blocks the API call", async () => {
  await generate(); await startTrial(); await click("发布能力");
  fireEvent.click(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" })); await settle(); preview = trial({ status: "failed" });
  await click("确认发布"); assert.equal(calls.filter(c => c.name === "publish").length, 0);
  assert.ok(screen.getAllByText("试跑结果已失效，请重新试跑并核对。").length);
});

test("optional empty headings are absent from the server body shown in the preview", async () => {
  stored = draft(fullForm({ steps: "  原步骤\r\n " })); prepareResult = { ...prepared(), preview: { body: "# 我的能力\n\n## 用途 · 什么时候用\n用途\n\n## 输入说明\n输入\n\n## 处理步骤\n  原步骤\r\n \n\n## 输出要求\n输出", skill_md: "server", bundle_files: [] } };
  await mount(true); await click("SKILL.md"); const pre = document.querySelector("pre")!;
  assert.ok(pre.textContent?.includes("  原步骤\r\n "));
  for (const title of ["## 依据资料说明", "## 注意事项和举例", "## 检查项和判断规则"]) assert.equal(pre.textContent?.includes(title), false);
});
test("regeneration resets the trial even if an idempotent generate returns the same version", async () => {
  await generate(); await startTrial(); edit("notes", "新的原文"); await click("核对并准备草稿"); await click("生成草稿");
  assert.equal(screen.queryByText("实际试跑答案"), null); assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
  assert.equal((button("开始试跑") as HTMLButtonElement).disabled, false);
});
test("expired trial offers regenerate in place: same check and generate as the page, disabled while running, then a fresh start", async () => {
  await generate(); await startTrial(); edit("notes", "新的原文");
  assert.equal(screen.queryByRole("button", { name: "开始试跑" }) === null, true);
  const card = () => within(screen.getByTestId("authoring-trial"));
  let releasePrepare!: (value: AuthoringFormPrepared) => void;
  delayedPrepare = () => new Promise(done => { releasePrepare = done; });
  fireEvent.click(card().getByRole("button", { name: "重新核对并准备草稿" })); await settle();
  assert.equal((card().getByRole("button", { name: "重新核对并准备草稿" }) as HTMLButtonElement).disabled, true);
  delayedPrepare = null; await React.act(async () => releasePrepare(prepared())); await settle();
  assert.equal(calls.filter(c => c.name === "prepare").length, 2);
  const regenerate = card().getByRole("button", { name: "重新生成" }) as HTMLButtonElement;
  assert.equal(regenerate.disabled, false);
  let releaseGenerate!: () => void;
  generateDelay = () => new Promise(done => { releaseGenerate = done; });
  fireEvent.click(regenerate); await settle();
  const busy = card().getByRole("button", { name: "重新生成" }) as HTMLButtonElement;
  assert.equal(busy.disabled, true);
  fireEvent.click(busy); await settle();
  assert.equal(calls.filter(c => c.name === "generate").length, 2, "the in-progress button cannot start a second generation");
  assert.deepEqual(calls.filter(c => c.name === "generate").at(-1)!.args, ["draft-one", { expected_revision: 1, prepared_hash: "server-hash", checks_review_hash: "checks-hash", review_mode: "organized" }]);
  await React.act(async () => releaseGenerate()); await settle();
  assert.equal(screen.queryByText("草稿已过期，需重新生成后再试跑") === null, true);
  assert.equal(screen.queryByRole("button", { name: "重新生成" }) === null, true);
  assert.equal((button("开始试跑") as HTMLButtonElement).disabled, false);
});
test("a trial vetoed because the draft expired shows the reason instead of silently doing nothing", async () => {
  await generate(); edit("notes", "新的原文");
  let allowed: boolean | undefined;
  await React.act(async () => { allowed = runnerProps.beforeRun(); });
  assert.equal(allowed, false);
  assert.match(within(screen.getByTestId("authoring-trial")).getByRole("alert").textContent || "", /草稿已过期，试跑没有开始/);
});
test("result sources and artifacts reuse their owners with the persisted preview run ID", async () => {
  await generate(); preview = trial({ artifacts: [{ name: "result.md", path: "/outputs/result.md" }], knowledge_grounding: { sources: [] } }); await startTrial();
  assert.deepEqual(sourceProps.owner, { runtime: "general_run", runId: "preview-one" }); assert.ok(screen.getByText("已保存来源"));
  await click("下载文件"); assert.deepEqual(calls.find(c => c.name === "artifact")!.args, ["preview-one", "/outputs/result.md", "result.md"]);
});
test("material trial with an evidence object renders as normal output and stays publishable", async () => {
  await generate();
  preview = trial({ output: "禁忌：对本品过敏者禁用", output_object: { schema_version: "evidence_floor/v1", findings: [{ conclusion: "过敏者禁用", basis: [] }] } });
  await startTrial();
  assert.ok(screen.getByTestId("run-result-renderer"));
  assert.ok(screen.getAllByText(/禁忌：对本品过敏者禁用/).length);
  assert.ok(button("发布能力"));
});
test("encounter trial sends the fixed record version and keeps the existing patient report renderer", async () => {
  await generate({ processing: "encounter" }); await click("选择固定病历");
  preview = trial({ output: null, output_object: { encounter_ref: { encounter_id: "record-one", version_id: "record-v1" },
    facts: [], issues: [], gaps: [], record_identity: { label: "合成病历" }, record_evidence_status: "verified", basis_status: "unverified", clinical_review_status: "pending" } });
  await startTrial(); assert.deepEqual(runnerProps.inputs.encounter, { encounter_id: "record-one", version_id: "record-v1" });
  assert.deepEqual(runnerProps.inputFiles, []); assert.ok(screen.getByText("合成病历"));
});
test("changing trial input expires review and a fresh trial restores eligibility", async () => {
  await generate(); await startTrial(); fireEvent.change(screen.getByLabelText("本次输入文字"), { target: { value: "新的试跑输入" } });
  assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
  // Only the input changed: the banner asks for a new trial, not a regeneration.
  assert.equal(screen.queryByText("试跑输入已改，结果已过期，请重新试跑") !== null, true);
  assert.equal(screen.queryByText("草稿已过期，需重新生成后再试跑") === null, true);
  await startTrial(); assert.ok(button("发布能力"));
});
test("single publication displays the pending table batch warning", async () => {
  await generate(); await startTrial();
  publishDelay = async () => ({ status: "published", warnings: ["批量入口新版本需测试后发布"] });
  await click("发布能力");
  fireEvent.click(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" })); await settle();
  await click("确认发布");
  assert.ok(screen.getByText("已发布。可在能力页查看和使用。"));
  assert.ok(screen.getByText("批量入口新版本需测试后发布"));
});
test("publication freezes editing and restored published versions do not offer another publish", async () => {
  await generate(); await startTrial(); await click("发布能力"); fireEvent.click(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" })); await settle();
  let resolve!: (value: any) => void; publishDelay = () => new Promise(done => { resolve = done; });
  fireEvent.click(button("确认发布")); await settle(); assert.equal(input("purpose").readOnly, true);
  await React.act(async () => resolve({ status: "published" })); await settle(); cleanup();
  versionPublished = true; await mount(true); assert.ok(screen.getByText("已发布。可在能力页查看和使用。"));
  assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
});

test("return_to is sanitized and survives saved draft recovery alongside continue filling", async () => {
  window.history.replaceState(null, "", "/skill-studio/create?draft_id=draft-one&return_to=%2Fmy-skills%3Frelation%3Dcreated");
  render(<FormPage />); await settle();
  assert.equal(screen.getByRole("link", { name: "返回" }).getAttribute("href"), "/my-skills?relation=created");
  assert.ok(button("继续填写")); assert.ok(window.location.search.includes("return_to="));
  cleanup(); window.history.replaceState(null, "", "/skill-studio/create?returnTo=https://evil.invalid");
  render(<FormPage />); await settle(); assert.equal(screen.getByRole("link", { name: "返回" }).getAttribute("href"), "/skill-studio");
});

// Per-section AI analysis (begin → one call per column → annotations) is kept for workflow forms;
// an ability form shows the assistant's one look (step ②) instead, covered further below.
async function analysisMount(fields: Record<string, string> = {}) {
  stored = draft({ ...emptyWorkflowForm(), purpose: "用途原文", input: "输入原文", checks: "检查原文", output: "输出原文", basis: "依据原文", notes: "注意原文", ...fields });
  await mount(true);
}
function addNotes(...notes: any[]) {
  analysisResult = analysisFixture();
  for (const note of notes) analysisResult.targets.find((t: any) => t.target_id === note.section).envelope.projection.annotations.push(note);
}

test("workflow analysis sequentially drives the six saved prose columns with progress and no raw text edits", async () => {
  await analysisMount(); const before = clone(stored.form); await click("开始分析");
  assert.deepEqual(calls.filter(c => c.name === "analysis-target").map(c => c.args[2].target_id), proseSections.map(s => s.key));
  assert.equal(calls.find(c => c.name === "analysis-begin")!.args[1].expected_revision, 0);
  assert.equal(calls.find(c => c.name === "analysis-begin")!.args[1].mode, "workflow");
  assert.ok(screen.getByText("分析已完成，请逐条核对批注。"));
  assert.equal(screen.getAllByText("AI 没发现明显问题，请你再核对一遍").length, 6);
  assert.deepEqual(stored.form, before); assert.equal(calls.some(c => ["create", "update", "generate"].includes(c.name)), false);
});
test("unsaved workflow draft has disabled analysis and explains save first", async () => {
  window.history.replaceState(null, "", "/skill-studio/create?mode=workflow"); render(<FormPage />); await settle();
  edit("purpose", "尚未保存");
  assert.equal((button("开始分析") as HTMLButtonElement).disabled, true); assert.ok(screen.getByText("请先保存原文，再开始分析。"));
});
test("workflow mode exposes saved-form analysis", async () => {
  stored.form = emptyWorkflowForm(); await mount(true);
  assert.ok(screen.getByText("AI 辅助分析")); assert.ok(screen.getByRole("button", { name: "开始分析" }));
  // The four ability steps do not apply to a workflow.
  assert.equal(screen.queryByRole("list", { name: "创建步骤" }), null);
  assert.equal(screen.queryByTestId("requirement-review"), null); assert.equal(screen.queryByTestId("shape-confirm"), null);
  assert.equal(screen.queryByText(gateHint), null);
});
test("empty optional fields skip calls and never claim AI found no problems", async () => {
  await analysisMount({ checks: "", basis: "", notes: "" }); await click("开始分析");
  assert.equal(calls.filter(c => c.name === "analysis-target").length, 3);
  assert.equal(screen.getAllByText("本栏没有填写文字，未调用 AI。").length, 3);
});
test("empty required field shows the platform's deterministic must change", async () => {
  await analysisMount({ purpose: "" }); analysisResult = analysisFixture();
  analysisResult.platform_issues = [{ code: "AR_REQUIRED_FIELD", field_keys: ["purpose"], message_template: "请填写用途。", owner_ref: "validator" }];
  await click("开始分析"); assert.ok(screen.getAllByText(/请填写用途/).length); assert.ok(screen.getAllByText("必须修改").length);
  assert.ok(screen.getByText("平台目前做不到的要求还未解决，请修改并重新核对后生成。"));
});
test("unique emoji newline quote uses UTF16 and list and highlight locate each other", async () => {
  await analysisMount({ purpose: "前言😀\n具体范围\n结尾" });
  const quote = "😀\n具体范围"; const start = stored.form.purpose.indexOf(quote);
  addNotes(annotation("purpose", { quote, anchor: { status: "unique", start_utf16: start, end_utf16: start + quote.length, matches: [] } }));
  await click("开始分析"); fireEvent.click(screen.getByRole("button", { name: /查看批注：😀/ })); await settle();
  assert.ok(scrollTargets.includes("annotation-note-purpose")); await click("定位原文");
  assert.equal(input("purpose").selectionStart, start); assert.equal(input("purpose").selectionEnd, start + quote.length); assert.ok(scrollTargets.includes("MARK"));
  assert.equal(input("purpose").value, stored.form.purpose);
});
test("overlap retains both annotations and highlighter click cycles their IDs", async () => {
  await analysisMount({ purpose: "abcdef" });
  addNotes(annotation("purpose", { id: "a", quote: "abcd", anchor: { status: "unique", start_utf16: 0, end_utf16: 4 } }), annotation("purpose", { id: "b", quote: "cdef", anchor: { status: "unique", start_utf16: 2, end_utf16: 6 } }));
  await click("开始分析"); assert.ok(document.querySelector('mark[data-annotation-ids="a b"]'));
  await click("查看批注：cd"); await click("查看批注：cd"); assert.deepEqual(scrollTargets.slice(-2), ["annotation-a", "annotation-b"]);
});
for (const status of ["ambiguous", "missing", "field_only"] as const) test(`${status} quote falls back without false highlight`, async () => {
  await analysisMount({ purpose: "重复 重复" }); addNotes(annotation("purpose", { quote: status === "missing" ? "不存在" : status === "field_only" ? "" : "重复", anchor: { status, start_utf16: null, end_utf16: null, matches: [] } }));
  await click("开始分析"); assert.equal(document.querySelectorAll("mark").length, 0); await click("定位原文");
  assert.equal(scrollTargets.at(-1), "annotation-note-purpose");
});
test("invalid server unique offset falls back without highlighting wrong characters", async () => {
  await analysisMount(); addNotes(annotation("purpose", { anchor: { status: "unique", start_utf16: 1, end_utf16: 3 } }));
  await click("开始分析"); assert.equal(document.querySelectorAll("mark").length, 0); assert.ok(screen.getByText("未能准确定位，请在本栏核对。"));
});
test("IME composition and textarea scrolling retain raw text and annotations never replace text", async () => {
  await analysisMount(); addNotes(annotation()); await click("开始分析");
  fireEvent.compositionStart(input("purpose")); assert.equal(document.querySelectorAll("mark").length, 0);
  fireEvent.scroll(input("purpose"), { target: { scrollTop: 30 } }); fireEvent.compositionEnd(input("purpose"));
  assert.equal(document.querySelectorAll("mark").length, 1); assert.equal(input("purpose").value, "用途原文");
  fireEvent.compositionStart(input("purpose")); edit("purpose", "用途😀\n新行"); fireEvent.compositionEnd(input("purpose"));
  assert.equal(input("purpose").value, "用途😀\n新行"); assert.equal(document.querySelectorAll("mark").length, 0);
});
test("ignore suggestion only changes presentation and may restore without saving", async () => {
  await analysisMount(); addNotes(annotation()); await click("开始分析"); const before = clone(stored.form);
  await click("忽略建议"); assert.ok(screen.getByText("已忽略")); assert.equal(document.querySelectorAll("mark").length, 0);
  await click("恢复建议"); assert.equal(document.querySelectorAll("mark").length, 1); assert.deepEqual(stored.form, before);
  assert.equal(calls.some(c => c.name === "update"), false); assert.equal(screen.queryByRole("button", { name: /替换/ }), null);
});
test("model supplied must fix cannot become a platform hard block", async () => {
  await analysisMount(); addNotes(annotation("purpose", { kind: "must_fix" })); await click("开始分析");
  assert.equal(screen.queryByText("必须修改"), null); assert.ok(button("忽略建议"));
});
test("verified platform issue cannot be ignored", async () => {
  await analysisMount({ checks: "" });
  addNotes(annotation("purpose", { kind: "must_fix", source: "platform", rule_evidence: { code: "x", owner_ref: "validator", fact_hash: "hash" } }));
  await click("开始分析"); assert.ok(screen.getByText("必须修改")); assert.equal(screen.queryByRole("button", { name: "忽略建议" }), null);
  assert.ok(screen.getByText("平台目前做不到的要求还未解决，请修改并重新核对后生成。"));
});
test("partial transport failure continues remaining fields and retries only failed field", async () => {
  await analysisMount(); targetFailure = "input"; await click("开始分析");
  assert.equal(calls.filter(c => c.name === "analysis-target").length, 6); assert.ok(screen.getByText("本栏分析未完成。分析未能完成，可重试。"));
  assert.equal(screen.getAllByText("AI 没发现明显问题，请你再核对一遍").length, 5);
  targetFailure = null; await click("重试本栏"); assert.equal(calls.filter(c => c.name === "analysis-target").length, 7);
  assert.equal(calls.filter(c => c.name === "analysis-target").at(-1)!.args[2].target_id, "input");
});
test("server target failure retains previous annotations and gets fresh retry attempt", async () => {
  await analysisMount(); analysisDelay = async () => { const next = analyzed("purpose"); next.targets[0].status = "failed"; next.targets[0].reason_code = "analysis_schema_error"; next.status = "partial"; analysisResult = next; analysisDelay = null; return next; };
  await click("开始分析"); assert.ok(screen.getByText("本栏分析未完成。模型返回格式不对，可重试。")); assert.ok(button("重试本栏")); await click("重试本栏");
  const attempts = calls.filter(c => c.name === "analysis-target" && c.args[2].target_id === "purpose"); assert.equal(attempts.length, 2);
  assert.notEqual(attempts[0].args[2].attempt_id, attempts[1].args[2].attempt_id);
});
test("cancel responds immediately and late in-flight result cannot continue or appear", async () => {
  await analysisMount(); let resolve!: (value: any) => void; analysisDelay = () => new Promise(r => { resolve = r; });
  await click("开始分析"); assert.ok(screen.getByText(/正在分析「用途/)); await click("取消分析");
  assert.ok(screen.getByText("已取消，已完成栏目的批注仍可核对。"));
  const late = analyzed("purpose"); late.targets[0].envelope.projection.annotations = [annotation()];
  await React.act(async () => resolve(late)); await settle(); assert.equal(screen.queryByText("请核对具体范围"), null);
  assert.equal(calls.filter(c => c.name === "analysis-target").length, 1); assert.ok(calls.some(c => c.name === "analysis-cancel"));
});
test("cancel before initialization settles still cancels initialized session without targets", async () => {
  await analysisMount(); let resolve!: (value: any) => void; beginDelay = () => new Promise(r => { resolve = r; });
  await click("开始分析"); await click("取消分析"); await React.act(async () => resolve(analysisFixture())); await settle();
  assert.equal(calls.filter(c => c.name === "analysis-target").length, 0); assert.equal(calls.filter(c => c.name === "analysis-cancel").length, 1);
});
test("unsaved edit invalidates highlighting immediately and saved edit remains stale", async () => {
  await analysisMount(); addNotes(annotation()); await click("开始分析"); edit("notes", "新补充"); await settle();
  assert.ok(screen.getByText(/待重新分析 · 填写内容/)); assert.equal(document.querySelectorAll("mark").length, 0);
  assert.equal((button("重新分析") as HTMLButtonElement).disabled, true); await click("保存草稿");
  assert.ok(screen.getByText(/待重新分析 · 填写内容/)); assert.equal((button("重新分析") as HTMLButtonElement).disabled, false);
});
test("edit during target call rejects late output and stops further calls", async () => {
  await analysisMount(); let resolve!: (value: any) => void; analysisDelay = () => new Promise(r => { resolve = r; });
  await click("开始分析"); edit("purpose", "新原文"); await settle(); const late = analyzed("purpose");
  late.targets[0].envelope.projection.annotations = [annotation()]; await React.act(async () => resolve(late)); await settle();
  assert.equal(input("purpose").value, "新原文"); assert.equal(screen.queryByText("请核对具体范围"), null); assert.equal(calls.filter(c => c.name === "analysis-target").length, 1);
});
test("expired server analysis on focus retains raw text and marks old annotations stale", async () => {
  await analysisMount(); addNotes(annotation()); await click("开始分析"); refreshFailure = new api.ApiRequestError(404, "expired", "analysis_expired");
  fireEvent.focus(window); await settle(); assert.ok(screen.getByText("分析已过期，请重新分析。已保存的原文仍保留。"));
  assert.equal(input("purpose").value, "用途原文"); assert.equal(document.querySelectorAll("mark").length, 0);
});
test("server dependency freshness change is reflected on focus", async () => {
  await analysisMount(); addNotes(annotation()); await click("开始分析"); analysisResult.status = "stale"; fireEvent.focus(window); await settle();
  assert.ok(screen.getByText(/待重新分析 · 填写内容/)); assert.equal(document.querySelectorAll("mark").length, 0);
});
test("server rejects generate even when AI was unused and raw text stays intact", async () => {
  stored = draft(fullForm({ purpose: "用途原文" })); await mount(true); await click("核对并准备草稿"); generationFailure = new api.ApiRequestError(422, "blocked", "form_platform_issues");
  await click("生成草稿"); assert.ok(screen.getByText(/平台目前做不到的要求还未解决，请重新核对/)); assert.equal(input("purpose").value, "用途原文");
  assert.ok(screen.getByText(/上一步没有完成，原因见页面顶部/)); assert.ok(screen.getByRole("button", { name: "查看原因" }));
  assert.equal(calls.filter(c => c.name === "analysis-begin").length, 0); assert.equal(screen.queryByRole("button", { name: "开始试跑" }), null);
});

test("selected basis and file role edits invalidate annotations without replacing text", async () => {
  await analysisMount(); stored.form.assets = [{ file_id: "uploaded", role: "input_sample" }]; cleanup(); await mount(true); addNotes(annotation()); await click("开始分析");
  await click("选择依据资料"); await click("选定指南"); assert.ok(screen.getByText(/待重新分析 · 填写内容/));
  assert.equal(input("purpose").value, "用途原文"); assert.equal(document.querySelectorAll("mark").length, 0);
});
test("cancelled analysis may restart with new request ID and stale old result stays rejected", async () => {
  await analysisMount(); let resolve!: (value: any) => void; analysisDelay = () => new Promise(r => { resolve = r; });
  await click("开始分析"); const old = clone(analysisResult); await click("取消分析");
  analysisDelay = null; analysisResult = null; await click("重新分析");
  old.targets[0].envelope.projection.annotations = [annotation()]; await React.act(async () => resolve(old)); await settle();
  assert.ok(screen.getByText("分析已完成，请逐条核对批注。")); assert.equal(screen.queryByText("请核对具体范围"), null);
  const starts = calls.filter(c => c.name === "analysis-begin"); assert.equal(starts.length, 2); assert.notEqual(starts[0].args[1].request_id, starts[1].args[1].request_id);
});
test("late initialization after edit is cancelled and cannot start model targets", async () => {
  await analysisMount(); let resolve!: (value: any) => void; beginDelay = () => new Promise(r => { resolve = r; });
  await click("开始分析"); edit("notes", "新文字"); await settle(); await React.act(async () => resolve(analysisFixture())); await settle();
  assert.equal(calls.filter(c => c.name === "analysis-target").length, 0); assert.ok(calls.some(c => c.name === "analysis-cancel"));
  assert.equal(input("notes").value, "新文字");
});

test("unknown data comparison is a limitation, not actionable advice or a clean analysis", async () => {
  await analysisMount({ checks: "" }); analysisResult = analysisFixture();
  analysisResult.targets[0].envelope.dependencies = { comparisons: [{ label: "年龄", status: "unknown", message: "样例表头尚未确认，无法判断是否包含年龄。" }] };
  await click("开始分析"); assert.ok(screen.getByText("以下内容暂时无法自动核对：年龄。")); assert.equal(screen.queryByText("信息核对 · 年龄"), null);
  assert.equal(screen.getAllByText("AI 没发现明显问题，请你再核对一遍").length, 4);
  assert.equal(screen.queryByRole("button", {name:"忽略建议"}), null); assert.equal(input("purpose").value, "用途原文");
});
test("unavailable platform checks are explicitly unverified without claiming cannot do or clean", async () => {
  await analysisMount(); analysisResult = analysisFixture(); analysisResult.targets[0].envelope.projection.unavailable_checks = [{ code: "unavailable" }];
  await click("开始分析"); assert.ok(screen.getByText("平台还有项目暂时无法核对，请你再确认；这不代表平台做不到。"));
  assert.equal(screen.queryByText("必须修改"), null); assert.equal(screen.getAllByText("AI 没发现明显问题，请你再核对一遍").length, 5);
});

test("BIN-PR3 directory uses host binary manifest and does not offer binary text preview", async () => {
  stored = draft(shaped({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出", assets: [{ file_id: "binary", role: "template" }] }));
  prepareResult = { ...prepared(), bundle_assets: { schema_version: "authoring_bundle_assets/v1", asset_revision: 1,
    files: [{ asset_ref: "host-ref", path: "assets/templates/报告.xlsx", size_bytes: 123, sha256: "a".repeat(64), editable: false, source_kind: "library_file", source_file_id: "binary" }] } };
  await mount(true); await click("核对并准备草稿");
  const directory = within(sidebar());
  assert.ok(directory.getByText(/123 bytes · SHA-256 aaaaaaaaaaaa/));
  assert.equal((directory.getByRole("button", { name: /assets\/templates\/报告.xlsx/ }) as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByText("已核对落点：assets/templates/报告.xlsx"));
  assert.equal(screen.queryByText("保存在文件库，尚未进入目录"), null);
});

test("BIN-PR3 deletion confirms exact target and hash, invalidates trial and retains operation on conflict", async () => {
  const target = { asset_ref: "exact-ref", path: "assets/templates/报告.xlsx", size_bytes: 8, sha256: "a".repeat(64), editable: false, source_kind: "library_file", source_file_id: "binary" };
  stored = draft({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出", assets: [{file_id:"binary",role:"template"}] });
  stored.generation = { ...prepared(), bundle_assets: {schema_version:"authoring_bundle_assets/v1",asset_revision:1,files:[target]},
    apply_result: {skill_id:"skill-one",version_id:"version-one",editor_url:"/skills/skill-one/edit"}, preview_run_id:"preview-one" };
  stored.last_applied_generation = clone(stored.generation);
  const confirmations: string[] = [];
  window.confirm = message => { confirmations.push(message || ""); return false; };
  await mount(true); await click("移除文件 报告.xlsx");
  assert.ok(screen.getByRole("button", {name:"移除文件 报告.xlsx"}));
  assert.ok(confirmations[0].includes(target.path)); assert.ok(confirmations[0].includes(target.sha256));
  window.confirm = () => true;
  await click("移除文件 报告.xlsx");
  assert.equal(screen.queryByRole("button", {name:"移除文件 报告.xlsx"}),null);
  assert.ok(screen.getByText("草稿已过期，需重新生成后再试跑"));
  saveError = new api.ApiRequestError(409, "conflict", "form_revision_conflict");
  await click("保存草稿");
  const saved = calls.filter(c => c.name === "update").at(-1)!.args[1];
  assert.equal(saved.form.asset_operations[0].target_ref,target.asset_ref);
  assert.equal(saved.form.asset_operations[0].before_sha256,target.sha256);
  assert.equal(saved.form.asset_operations[0].confirmed,true);
  assert.ok(screen.getByText(/服务器中的这份填写内容已变化/));
  assert.equal(input("purpose").value,"用途");
});

test("BIN-PR3 replacement target survives saved revision and stores explicit old hash", async () => {
  const target = {asset_ref:"old-target",path:"assets/templates/报告.xlsx",size_bytes:8,sha256:"b".repeat(64),editable:false,source_kind:"library_file",source_file_id:"old-file"};
  stored = draft({...emptyForm,name:"文件能力",purpose:"用途",input:"输入",output:"输出",assets:[{file_id:"old-file",role:"template"},{file_id:"binary",role:"template"}]});
  stored.last_applied_generation = {...prepared(),source_revision:0,bundle_assets:{schema_version:"authoring_bundle_assets/v1",asset_revision:1,files:[target]},apply_result:{skill_id:"skill-one",version_id:"version-one",editor_url:"/skills/skill-one/edit"}};
  stored.revision=1;
  let confirmation=""; window.confirm = message => {confirmation=message || "";return true;};
  await mount(true); fireEvent.change(screen.getByLabelText("替换目标 报告.xlsx"),{target:{value:target.asset_ref}}); await settle();
  assert.ok(confirmation.includes(target.path)); assert.ok(confirmation.includes(target.sha256));
  await click("保存草稿");
  const form = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
  assert.deepEqual(form.assets,[{file_id:"binary",role:"template"}]);
  assert.equal(form.asset_operations[0].action,"replace");
  assert.equal(form.asset_operations[0].file_id,"binary");
  assert.equal(form.asset_operations[0].before_sha256,target.sha256);
});


test("after generating in this session, file removal and replacement target what that generation wrote", async () => {
  const oldTarget = { asset_ref: "old-ref", path: "assets/templates/旧.xlsx", size_bytes: 8, sha256: "c".repeat(64), editable: false, source_kind: "library_file", source_file_id: "old" };
  const target = { asset_ref: "new-ref", path: "assets/templates/报告.xlsx", size_bytes: 8, sha256: "d".repeat(64), editable: false, source_kind: "library_file", source_file_id: "binary" };
  stored = draft({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出", assets: [{ file_id: "binary", role: "template" }, { file_id: "spare", role: "template" }] });
  stored.revision = 1;
  stored.last_applied_generation = { ...prepared(), source_revision: 0, bundle_assets: { schema_version: "authoring_bundle_assets/v1", asset_revision: 1, files: [oldTarget] },
    apply_result: { skill_id: "skill-one", version_id: "version-old", editor_url: "/skills/skill-one/edit" } };
  prepareResult = { ...prepared(), bundle_assets: { schema_version: "authoring_bundle_assets/v1", asset_revision: 2, files: [target] } };
  const confirmations: string[] = [];
  window.confirm = message => { confirmations.push(message || ""); return true; };
  await mount(true); await click("核对并准备草稿"); await click("生成草稿");
  assert.equal(calls.filter(c => c.name === "get").length, 1);
  const replace = screen.getByLabelText("替换目标 spare.md") as HTMLSelectElement;
  assert.deepEqual([...replace.options].map(o => o.textContent), ["保留为新增文件", target.path]);
  await click("移除文件 报告.xlsx");
  assert.ok(confirmations.at(-1)!.includes(target.path)); assert.ok(confirmations.at(-1)!.includes(target.sha256));
  await click("保存草稿");
  const op = calls.filter(c => c.name === "update").at(-1)!.args[1].form.asset_operations[0];
  assert.deepEqual([op.action, op.target_ref, op.before_sha256, op.confirmed], ["delete", target.asset_ref, target.sha256, true]);
});

test("a delete the server still requires is listed and confirmed in place, then re-checked", async () => {
  const pending = { asset_ref: "pending-ref", path: "assets/samples/input/样例.csv", sha256: "e".repeat(64) };
  stored = draft(shaped({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出" }));
  delayedPrepare = () => Promise.reject(new api.ApiRequestError(409, "asset_delete_confirmation_required", "asset_delete_confirmation_required",
    "asset_delete_confirmation_required", { code: "asset_delete_confirmation_required", files: [pending] }));
  await mount(true); await click("核对并准备草稿");
  const alert = screen.getByRole("alert");
  assert.ok(within(alert).getByText(pending.path)); assert.ok(alert.textContent!.includes("e".repeat(12)));
  assert.ok(alert.textContent!.includes("请在下方确认从新版本删除"));
  delayedPrepare = null;
  await click("确认删除并重新核对"); await settle();
  const op = calls.filter(c => c.name === "update").at(-1)!.args[1].form.asset_operations[0];
  assert.deepEqual([op.action, op.target_ref, op.before_sha256, op.confirmed], ["delete", pending.asset_ref, pending.sha256, true]);
  assert.equal(calls.filter(c => c.name === "prepare").length, 2);
  assert.equal(screen.queryByText(pending.path), null);
  assert.ok(button("生成草稿"));
});

test("a refusal with a server-written reason shows that reason, not the generic 422 sentence", async () => {
  const reason = "资料“指南.pdf”无法绑定：文件不存在、已归档或当前账号无权访问。";
  stored = draft(fullForm());
  delayedPrepare = () => Promise.reject(new api.ApiRequestError(422, reason, undefined, reason, reason));
  await mount(true); await click("核对并准备草稿");
  assert.ok(screen.getByText(`${reason}原文仍保留在本页。`));
  assert.equal(screen.queryByText(/填写内容或所选文件未通过检查/), null);
});

test("formError names known codes in Chinese, shows unknown codes, and never shows raw internals", () => {
  const { formError } = require("./use-authoring-form") as typeof import("./use-authoring-form");
  const fail = (status: number, code: string | undefined, detail: unknown) => new api.ApiRequestError(status,
    typeof detail === "string" ? detail : code || "x", code, typeof detail === "string" ? detail : code, detail);
  assert.match(formError(fail(422, "form_basis_not_reference", "form_basis_not_reference")), /不是已分类的正式参考资料/);
  assert.match(formError(fail(422, "resource_not_accessible", "resource_not_accessible")), /无权绑定/);
  assert.match(formError(fail(422, "asset_manifest_invalid", "asset_manifest_invalid")), /原因码：asset_manifest_invalid/);
  assert.match(formError(fail(409, "some_new_conflict", "some_new_conflict")), /原因码：some_new_conflict/);
  assert.equal(formError(fail(422, "xyz_code", { code: "xyz_code", message: "检查项第 3 条缺少原文。" })), "检查项第 3 条缺少原文。原文仍保留在本页。");
  for (const raw of ['Traceback (most recent call last):\n  File "/app/x.py", line 1', "KeyError: 'file_id' at /srv/app", "资料出错\nTraceback"])
    assert.equal(formError(fail(422, undefined, raw)), "填写内容或所选文件未通过检查，请核对文本长度、文件数量和资料权限后重试。原文仍保留在本页。");
});

test("no-basis notice is visible before and after generation without blocking creation", async () => {
  const { noBasisNotice } = await import("./form-content");
  await mount();
  assert.ok(screen.getByText(noBasisNotice));
  edit("purpose", "整理文字"); edit("input", "文字"); edit("output", "文字");
  fireEvent.change(document.getElementById("ability-name")!, { target: { value: "普通能力" } });
  await click("保存草稿");
  // A new ability is generated only after its result shape is confirmed (step ③).
  await click("样子对了，确认");
  assert.ok(screen.getByText(noBasisNotice));
  prepareResult = { ...prepared(), notices: [noBasisNotice] };
  await click("核对并准备草稿");
  assert.ok(screen.getByText(noBasisNotice));
  assert.equal((button("生成草稿") as HTMLButtonElement).disabled, false);
  await click("生成草稿");
  assert.ok(calls.some(call => call.name === "generate"));
  assert.ok(screen.getByText(noBasisNotice));
  edit("basis", "提供指南依据");
  // Editing basis invalidates the old preview and clears the warning.
  assert.equal(screen.queryByText(noBasisNotice), null);
});

test("walkthrough: draft completion locates trial; uploaded runtime file and Markdown result", async () => {
  await generate();
  assert.ok(screen.getByText("草稿已生成。下一步：试跑与发布。"));
  assert.ok(scrollTargets.includes("authoring-trial"));
  await click("去试跑");
  assert.equal(scrollTargets.at(-1), "authoring-trial");
  fireEvent.change(screen.getByLabelText(/^上传本次输入文件/), {
    target: { files: [new dom.window.File(["【合成病例】标记739"], "synthetic.txt", { type: "text/plain" })] },
  }); await settle();
  await startTrial();
  assert.deepEqual(runnerProps.inputFiles, ["uploaded"]);
  preview = trial({ output: "# 合成结果\n\n**已读取**\n\n|栏目|内容|\n|---|---|\n|来源|合成病例|" });
  await React.act(async () => { runnerProps.onSavedVersionRunChange({ runId: preview.run_id, running: false, detail: preview }); });
  assert.ok(screen.getByRole("heading", { name: "合成结果" }));
  assert.equal(screen.getByText("已读取").tagName, "STRONG");
  assert.ok(screen.getByRole("table")); assert.ok(screen.getByText("查看原文"));
  assert.ok(screen.getByText(/发布后在对话结果面板可下载/));
});

test("material trial uses temporary chat upload and refuses an unreadable PDF", async () => {
  await generate(); chatUploadReady = false;
  fireEvent.change(screen.getByLabelText(/^上传本次输入文件/), {
    target: { files: [new dom.window.File(["synthetic PDF"], "synthetic.pdf", { type: "application/pdf" })] },
  }); await settle();
  assert.ok(calls.some(call => call.name === "chat-upload"));
  assert.ok(screen.getByRole("alert").textContent?.includes("PDF 暂时无法读取文字"));
  assert.deepEqual(runnerProps.inputFiles, []);
});

test('members retain trial and publishing without the retired editor', async () => {
  trialRole = 'member'; await generate();
  assert.equal(screen.queryByRole('link', { name: /专业编辑器/ }), null);
  assert.ok(screen.getByRole('button', { name: '开始试跑' }));
});

test('F06 failed professional route read cannot expose an unchecked editor link', async () => {
  professionalReadFailure = true; await generate();
  assert.equal(!!screen.queryByRole('link', { name: /专业编辑器/ }), false);
  assert.ok(screen.getByRole('button', { name: '开始试跑' }));
});


const { ChecksReview } = require("./ChecksReview") as typeof import("./ChecksReview");
function setupScopedChecks() {
  const requests: Array<Omit<PrepareAuthoringFormRequest, "expected_revision"> | undefined> = [];
  const reviews: boolean[] = [];
  const prepared: AuthoringFormPrepared = { source_revision: 0, prepared_hash: "hash", checks_status: "organized", issues: [],
    platform_modules: [{ name: "module_one", label: "能力一" }],
    checks: [{ check_id: "check_1", label: "检查一", instruction: "核对名称", source_quote: "核对名称", scope_id: "scope_1", scope_text: "范围一", scope_mode: "each", tools: [] },
      { check_id: "check_2", label: "检查二", instruction: "核对名称", source_quote: "核对名称", scope_id: "scope_2", scope_text: "每组", scope_mode: "group", requires: "scope_1", tools: ["module_one"] }] };
  render(<ChecksReview prepared={prepared} raw="核对名称" table busy={false} disabled={false} reviewed
    onReview={value => reviews.push(value)} onPrepare={request => requests.push(request)} />);
  return { requests, reviews };
}

test("shows original ranges, dependency and projected module labels", () => {
  setupScopedChecks();
  assert.ok(screen.getByText("范围：范围一（逐个）"));
  assert.ok(screen.getByText("范围：每组（只查含‘范围一’的组）"));
  assert.ok(screen.getByText("使用平台能力：能力一"));
});

test("range, mode, dependency and tools persist through prepare and clear review", () => {
  const { requests, reviews } = setupScopedChecks();
  const range = screen.getByRole("textbox", { name: "检查二范围原话" });
  fireEvent.change(range, { target: { value: "含范围一的组" } });
  assert.equal(reviews.at(-1), false);
  fireEvent.blur(range);
  assert.equal(requests.at(-1)?.scope_overrides?.check_2.scope_text, "含范围一的组");
  fireEvent.change(screen.getByRole("combobox", { name: "检查二检查方式" }), { target: { value: "each" } });
  assert.equal(requests.at(-1)?.scope_overrides?.check_2.scope_mode, "each");
  assert.equal(requests.at(-1)?.scope_overrides?.check_2.requires, null);
  fireEvent.change(screen.getByRole("combobox", { name: "检查二依附范围" }), { target: { value: "" } });
  assert.equal(requests.at(-1)?.scope_overrides?.check_2.requires, null);
  fireEvent.click(screen.getByRole("checkbox", { name: "检查二使用能力一" }));
  assert.deepEqual(requests.at(-1)?.scope_overrides?.check_2.tools, []);
  assert.ok(reviews.every(value => value === false));
});

function described(extra: Record<string, unknown> = {}) {
  const sectionsText = { purpose: "每天处理一份材料。", input: "", checks: "逐条看是否对得上", steps: "", output: "结果给负责人看", basis: "", notes: "" };
  return { processing: "table", multi_step: false, name: "材料核对", sections: sectionsText,
    empty_sections: ["input", "steps", "basis", "notes"], fallback: false, fallback_reason: null, ...extra };
}
async function openNew() {
  window.history.replaceState(null, "", "/skill-studio/create");
  render(<FormPage />); await settle();
}
function describeBox() { return document.getElementById("describe-text") as HTMLTextAreaElement; }
test("new ability opens on describe first with both choices and no saved draft", async () => {
  await openNew();
  assert.ok(screen.getByLabelText("用大白话说说你要做什么"));
  assert.match(document.body.textContent || "", /要处理什么、查什么、按什么判断、结果给谁看/);
  assert.equal((button("帮我整理成表单") as HTMLButtonElement).disabled, true);
  assert.ok(button("直接填表"));
  assert.equal(input("purpose"), null);
  assert.equal(calls.some(c => ["create", "describe"].includes(c.name)), false);
});
test("fill the form directly opens the existing seven fields unchanged", async () => {
  await openNew(); await click("直接填表");
  assert.equal(describeBox(), null);
  assert.equal(document.querySelectorAll("textarea").length, 7);
  for (const section of sections) assert.equal(input(section.key).value, "");
  assert.equal(screen.queryByRole("note", { name: "整理结果" }), null);
  assert.equal(calls.some(c => c.name === "describe" || c.name === "create"), false);
});
test("organizing fills sections, type and name, lists empty sections and autosaves as usual", async () => {
  fakeTimers();
  describeResult = described();
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "每天处理一份材料。逐条看是否对得上，结果给负责人看" } });
  await click("帮我整理成表单");
  assert.deepEqual(calls.find(c => c.name === "describe")!.args, ["每天处理一份材料。逐条看是否对得上，结果给负责人看"]);
  for (const [key, value] of Object.entries(described().sections)) assert.equal(input(key).value, value);
  assert.equal((document.getElementById("ability-name") as HTMLInputElement).value, "材料核对");
  assert.equal(screen.getByRole("radio", { name: /表格逐行或分组/ }).getAttribute("aria-checked"), "true");
  const note = screen.getByRole("note", { name: "整理结果" });
  assert.match(note.textContent || "", /已按你的原话分到各栏，没有替你补写内容。还没写到的栏目：输入说明、处理步骤、依据资料说明、注意事项和举例。/);
  assert.equal(within(note).queryByRole("link"), null);
  await advance(1600);
  const sent = calls.find(c => c.name === "create")!.args[0].form;
  assert.equal(sent.checks, "逐条看是否对得上"); assert.equal(sent.processing, "table");
});
test("switching to the workflow tab the first time brings the ability's words along; switching back keeps both", async () => {
  await mount(); edit("purpose", "先逐个看"); edit("checks", "再汇总");
  const tab = screen.getByRole("tab", { name: "流程 · 串几个步骤" }); fireEvent.mouseDown(tab); fireEvent.click(tab); await settle();
  assert.equal(input("purpose").value, "先逐个看\n\n再汇总");
  edit("purpose", "流程自己的说明");
  const back = screen.getByRole("tab", { name: "能力 · 做一件事" }); fireEvent.mouseDown(back); fireEvent.click(back); await settle();
  assert.equal(input("purpose").value, "先逐个看");
  const again = screen.getByRole("tab", { name: "流程 · 串几个步骤" }); fireEvent.mouseDown(again); fireEvent.click(again); await settle();
  assert.equal(input("purpose").value, "流程自己的说明", "an existing workflow form keeps its own words");
});
test("multi-step suggestion carries the description to a fresh workflow form, which starts with it as its purpose", async () => {
  fakeTimers();
  describeResult = described({ multi_step: true });
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "先逐个看，再汇总" } });
  await click("帮我整理成表单"); await advance(50);
  const note = screen.getByRole("note", { name: "整理结果" });
  assert.match(note.textContent || "", /像是要分几步做，可以改用流程模式（你写的描述会一起带过去）/);
  assert.equal(within(note).queryByRole("link"), null);
  assert.deepEqual(assigned, [], "nothing switches until the author chooses");
  assert.ok(screen.getByRole("heading", { name: "创建能力" }));
  fireEvent.click(within(note).getByRole("button", { name: "改用流程模式" })); await settle();
  assert.equal(window.sessionStorage.getItem("authoring:workflow-description"), "先逐个看，再汇总");
  assert.deepEqual(assigned, ["/skill-studio/create?mode=workflow"]);
  // The full page load of that address: a new workflow form whose purpose is the carried text, taken once.
  cleanup(); calls.length = 0;
  window.history.replaceState(null, "", assigned[0]); render(<FormPage />); await settle();
  assert.ok(screen.getByRole("heading", { name: "把几个能力串成流程" }));
  assert.equal(input("purpose").value, "先逐个看，再汇总");
  assert.equal(window.sessionStorage.getItem("authoring:workflow-description"), null);
  assert.equal(calls.some(c => c.name === "get" || c.name === "create"), false);
  cleanup(); window.history.replaceState(null, "", "/skill-studio/create?mode=workflow"); render(<FormPage />); await settle();
  assert.equal(input("purpose").value, "");
});
test("fallback says the text went to purpose, worded by why", async () => {
  for (const [reason, wording] of [["quote_unlocated", /没能自动分栏，原文已放进“用途”，请手动调整/],
    ["model_failed", /暂时没能自动整理，原文已放进“用途”，请手动分到各栏/]] as const) {
    describeResult = described({ fallback: true, fallback_reason: reason, sections: { ...described().sections, purpose: "原话", checks: "", output: "" } });
    await openNew();
    fireEvent.change(describeBox(), { target: { value: "原话" } });
    await click("帮我整理成表单");
    assert.equal(input("purpose").value, "原话");
    const text = screen.getByRole("note", { name: "整理结果" }).textContent || "";
    assert.match(text, wording); assert.doesNotMatch(text, /已按你的原话分到各栏/);
    cleanup();
  }
});
test("organizing failure stays on the first screen with the reason and the original text", async () => {
  describeError = new api.ApiRequestError(409, "route_unavailable");
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "我的原话" } });
  await click("帮我整理成表单");
  assert.equal(describeBox().value, "我的原话");
  assert.match(screen.getByRole("alert").textContent || "", /模型当前不可用/);
  assert.equal(input("purpose"), null);
  assert.equal(calls.some(c => c.name === "create"), false);
});
test("fill the form directly keeps text already typed in purpose and saves it as usual", async () => {
  fakeTimers();
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "  已经写下的原话\n第二行 " } });
  await click("直接填表");
  assert.equal(input("purpose").value, "  已经写下的原话\n第二行 ");
  for (const section of sections) if (section.key !== "purpose") assert.equal(input(section.key).value, "");
  assert.equal(calls.some(c => c.name === "describe"), false);
  await advance(1600);
  assert.equal(calls.find(c => c.name === "create")!.args[0].form.purpose, "  已经写下的原话\n第二行 ");
});
test("editing a saved draft or an existing version never shows describe first", async () => {
  stored = draft({ ...emptyForm, purpose: "已保存的用途" }); await mount(true);
  assert.equal(describeBox(), null); assert.equal(input("purpose").value, "已保存的用途");
  cleanup(); window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=version-one");
  render(<FormPage />); await settle();
  assert.equal(describeBox(), null); assert.ok(input("purpose"));
});
test("a late organizing result is dropped once another draft is loaded and never saved into it", async () => {
  fakeTimers();
  let release!: () => void;
  describeDelay = new Promise<void>(resolve => { release = resolve; });
  describeResult = described();
  stored = draft({ ...emptyForm, purpose: "草稿乙的用途", checks: "草稿乙的检查" });
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "甲的原话" } });
  fireEvent.click(button("帮我整理成表单")); await settle();
  assert.ok(calls.some(c => c.name === "describe"));
  await click("继续填写");
  fireEvent.click(screen.getByRole("button", { name: /未命名能力 · 一份材料/ })); await settle();
  assert.equal(input("purpose").value, "草稿乙的用途");
  await React.act(async () => { release(); await describeDelay; await Promise.resolve(); });
  await settle();
  assert.equal(input("purpose").value, "草稿乙的用途");
  assert.equal(input("checks").value, "草稿乙的检查");
  assert.equal(screen.queryByRole("note", { name: "整理结果" }), null);
  await advance(1600);
  assert.equal(calls.some(c => c.name === "update" || c.name === "create"), false);
});
test("a late organizing result is dropped after the page is left", async () => {
  fakeTimers();
  let release!: () => void;
  describeDelay = new Promise<void>(resolve => { release = resolve; });
  describeResult = described();
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "甲的原话" } });
  fireEvent.click(button("帮我整理成表单")); await settle();
  cleanup();
  await React.act(async () => { release(); await describeDelay; await Promise.resolve(); });
  await advance(1600);
  assert.equal(calls.some(c => c.name === "update" || c.name === "create"), false);
});

for (const processing of ["material", "table", "encounter"] as const) {
  test(`${processing} saves external source as two IDs and can restore the original source`, async () => {
    sourceOperations = [{ connection_id: "materials", operation_id: "fetch", label: "资料系统 · 获取资料" },
      { connection_id: "archive", operation_id: "lookup", label: "档案系统 · 查询资料" }];
    stored = draft({ ...emptyForm, processing }); await mount(true);
    await click("运行时从外部系统取数");
    const select = screen.getByRole("combobox", { name: "取数接口" });
    fireEvent.keyDown(select, { key: "ArrowDown" }); await settle();
    fireEvent.click(screen.getByRole("option", { name: "档案系统 · 查询资料" })); await settle();
    await click("保存草稿");
    const sent = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
    assert.deepEqual(sent.operation, { connection_id: "archive", operation_id: "lookup" });
    assert.equal(sent.processing, processing);
    await click(processing === "encounter" ? "从病历中心选择" : "运行时提供材料");
    await click("保存草稿");
    assert.equal("operation" in calls.filter(c => c.name === "update").at(-1)!.args[1].form, false);
    assert.equal(screen.queryByRole("combobox", { name: "取数接口" }), null);
  });
}

test("empty source catalog disables selection and explains administrator configuration", async () => {
  await mount();
  assert.equal((button("运行时从外部系统取数") as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByText(/管理员还没有配置可用的取数接口/));
  assert.equal(screen.getByRole("link", { name: "外部系统连接配置页" }).getAttribute("href"), "/platform-config/external-connections");
  await click("保存草稿");
  assert.equal("operation" in calls.find(c => c.name === "create")!.args[0].form, false);
});

test("source catalog failure leaves external selection unavailable", async () => {
  sourceFailure = true; await mount();
  assert.ok(screen.getByText(/暂时无法读取取数接口/));
  assert.equal((button("运行时从外部系统取数") as HTMLButtonElement).disabled, true);
});

test("preserved runtime hides external source controls", async () => {
  stored = draft(); stored.preserved_runtime = { runtime_mode: "deep_agent", files: [] };
  await mount(true);
  assert.equal(screen.queryByText("资料从哪来"), null);
  assert.equal(screen.queryByRole("button", { name: "运行时从外部系统取数" }), null);
});


test('the retired show-normal-items checkbox is gone; the result shape step asks whether fine aspects are written', async () => {
  for (const fields of [{ processing: 'table', checks: '核对' }, { processing: 'encounter' }, { processing: 'material', checks: '检查一' }] as const) {
    stored = draft({ ...emptyForm, purpose: '检查', input: '表格', output: '报告', ...fields }); await mount(true);
    assert.equal(screen.queryByText('也逐条列出没问题的项'), null);
    assert.equal(screen.queryByText('结果只列有问题、需人工和没查成的；没问题的只计数'), null);
    assert.ok(within(screen.getByTestId('shape-confirm')).getByText('没问题的方面要写出来吗？'));
    cleanup();
  }
});
test("document type card persists, explains bound objects and columns, and supports keyboard", async () => {
  await mount();
  fireEvent.click(screen.getByRole("radio", { name: /按文档逐段整理/ })); await settle();
  assert.ok(screen.getByText(/这里写的栏目就是汇总表栏目/));
  assert.equal(screen.queryByRole("button", { name: "运行时提供材料" }), null);
  assert.equal(screen.queryByRole("button", { name: "运行时从外部系统取数" }), null);
  assert.ok(screen.getByText(/下方选定的所有文档都是被整理对象/));
  await click("保存草稿");
  assert.equal(stored.form.mode === "ability" && stored.form.processing, "document");
  fireEvent.keyDown(screen.getByRole("radio", { name: /按文档逐段整理/ }), { key: "ArrowRight" }); await settle();
  assert.equal(screen.getByRole("radio", { name: /一份材料/ }).getAttribute("aria-checked"), "true");
  fireEvent.keyDown(screen.getByRole("radio", { name: /一份材料/ }), { key: "End" }); await settle();
  assert.equal(screen.getByRole("radio", { name: /按文档逐段整理/ }).getAttribute("aria-checked"), "true");
});
test("document entry is displayed and trial uses its exact workflow version and notes", async () => {
  await generate({ processing: "document", output: "栏目：条目、内容、出处。", basis_file_ids: ["guide"] });
  assert.ok(screen.getByRole("link", { name: "打开逐段入口" }).getAttribute("href")?.includes("sections"));
  assert.ok(screen.getByRole("link", { name: "查看单段技能" }));
  assert.equal(runnerProps.skillId, "sections");
  assert.equal(runnerProps.skillVersionId, "sections-v1");
  assert.equal(runnerProps.runtimeMode, "workflow");
  assert.deepEqual(runnerProps.inputFiles, []);
  assert.equal(screen.queryByLabelText("输入样例文件"), null);
  fireEvent.change(screen.getByLabelText("补充说明（可选）"), { target: { value: "保留条目原文" } }); await settle();
  assert.deepEqual(runnerProps.inputs, { notes: "保留条目原文" });
  preview = trial({ skill_id: "sections", skill_version_id: "sections-v1", runtime_mode: "workflow" });
  await startTrial();
  assert.ok(screen.getByText("实际试跑答案"));
  assert.equal(calls.some(c => c.name === "update" && c.args[1].preview_run_id === "preview-one"), true);
});


test('encounter approval unlocks publication and the generated batch draft link is shown', async () => {
  await generate({processing:'encounter'}); await click('选择固定病历'); await click('开始试跑');
  assert.equal((button('发布能力') as HTMLButtonElement).disabled,true);
  await click('我已核对病历事实与出处，批准用于发布');
  assert.equal((button('发布能力') as HTMLButtonElement).disabled,false);
  await click('发布能力');
  fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'})); await settle();
  await click('确认发布');
  assert.equal(calls.filter(call=>call.name==='approve-record').length,1);
  assert.ok(screen.getByText(/已生成批量草稿，由管理员试跑后发布/));
  assert.equal(screen.getByRole('link',{name:'打开逐份病历检查草稿'}).getAttribute('href'),'/skill-studio/flow/batch?version=batch-v1');
  // A record skill is used from the record centre, not from a run page.
  const used = within(screen.getByRole('region', { name: '发布后怎么用' }));
  assert.equal(used.getByRole('link', { name: '去病历中心' }).getAttribute('href'), '/patient-records');
  assert.equal(used.queryByRole('link', { name: '打开运行页' }), null);
  assert.equal(used.getByRole('link', { name: '打开运行记录' }).getAttribute('href'), '/skill-runs?skill_id=skill-one');
});
test('record availability explanation appears immediately on selection',async()=>{
  sourceRecordNote='病历检查模板尚在验收中，目前只能由管理员创建；验收通过后对所有成员开放。';
  await mount();fireEvent.click(screen.getByRole('radio',{name:/一次住院病历/}));await settle();
  assert.ok(screen.getByText(sourceRecordNote));
});
test('record publication stays successful with a readable batch failure and can retry in place', async () => {
  batchMissing = true;
  await generate({processing:'encounter'}); await click('选择固定病历'); await click('开始试跑');
  await click('我已核对病历事实与出处，批准用于发布');
  await click('发布能力');
  fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'})); await settle();
  await click('确认发布');
  assert.ok(screen.getByText('已发布。可在能力页查看和使用。'));
  assert.ok(screen.getByText(/批量草稿暂未生成：暂时无法解析已发布的单份能力依赖/));
  assert.equal(screen.queryByRole('button', {name:'发布能力'}), null);
  await click('生成批量草稿');
  assert.deepEqual(calls.find(call => call.name === 'batch-retry')?.args, ['skill-one','version-one']);
  assert.equal(calls.filter(call => call.name === 'publish').length, 1);
  assert.ok(screen.getByRole('link', {name:'打开逐份病历检查草稿'}));
  assert.equal(screen.queryByText(/批量草稿暂未生成/), null);
});
for(const status of ['organized','failed'] as const) test(`zero-item ${status} checklist still exposes explicit raw review`,async()=>{
  stored=draft(shaped({...emptyForm,processing:'table',purpose:'用途',input:'输入',output:'输出',checks:'合成检查'}));
  prepareResult={...prepared(),checks_status:status,checks:[]};
  await mount(true);await click('核对并准备草稿');
  assert.equal((button('生成草稿') as HTMLButtonElement).disabled,true);
  assert.ok(screen.getByText('请先勾选上方检查项下的核对确认，再生成草稿。'));
  fireEvent.click(screen.getByRole('checkbox',{name:'我已核对检查项'}));await settle();
  assert.equal((button('生成草稿') as HTMLButtonElement).disabled,false);
});
test("the tick-to-generate hint is gone once the draft is generated, also after reopening", async () => {
  const hint = "请先勾选上方检查项下的核对确认，再生成草稿。";
  stored = draft(fullForm({ checks: "合成检查" })); await mount(true); await click("核对并准备草稿");
  assert.ok(screen.getByText(hint));
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  assert.equal(screen.queryByText(hint), null);
  await click("生成草稿");
  assert.ok(screen.getByText("草稿已生成。下一步：试跑与发布。"));
  assert.equal(screen.queryByText(hint), null);
  cleanup(); await mount(true);
  assert.ok(screen.getByText("草稿已生成。下一步：试跑与发布。"));
  assert.equal(screen.queryByText(hint), null);
});

// ---- The four-step ability page: ① 说需求 ② 助手看一遍 ③ 确认结果样子 ④ 试跑与发布 ----
function review(extra: Record<string, unknown> = {}) {
  return { job: { what: "逐条核对材料是否对得上", object: "一份材料" }, split: { needed: false, parts: [] }, issues: [],
    questions: [
      { id: "q-rule", gap: "判断标准", section: "checks", question: "按什么标准算对得上？", why: "不写标准，每次判断可能不一样。", suggestion: "以说明书写的剂量为准" },
      { id: "q-reader", gap: "结果给谁", section: "output", question: "结果写给谁看？", why: "写清读者才知道写多细。", suggestion: "" },
    ],
    documents: [{ name: "药品说明书", status: "matched", candidates: [{ file_id: "label", name: "说明书.pdf", searchable: true, selected: false }] }], ...extra };
}
async function describeAndFill(extra: Record<string, unknown> = {}) {
  describeResult = described({ processing: "material", ...extra });
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "每天处理一份材料。逐条看是否对得上，结果给负责人看" } });
  await click("帮我整理成表单");
}
function stepLabels() {
  return within(screen.getByRole("list", { name: "创建步骤" })).getAllByRole("listitem").map(item => item.textContent!.replace("—", "").trim());
}
function checklist() {
  return Array.from(screen.getByRole("region", { name: "发布前" }).querySelectorAll("p")).map(item => item.textContent);
}

test("four steps: an ability form shows the step bar and the assistant's look instead of per-section AI analysis", async () => {
  await mount();
  assert.deepEqual(stepLabels(), ["① 说需求", "② 助手看一遍", "③ 确认结果样子", "④ 试跑与发布"]);
  cleanup(); stored = draft(fullForm()); await mount(true);
  // ② is done only once a look has finished on this page; reopening alone does not count.
  assert.deepEqual(stepLabels(), ["① 说需求 ✓", "② 助手看一遍", "③ 确认结果样子 ✓", "④ 试跑与发布"]);
  assert.equal(screen.queryByText("AI 辅助分析"), null); assert.equal(screen.queryByRole("button", { name: "开始分析" }), null);
  const panel = within(screen.getByTestId("requirement-review"));
  assert.equal(calls.some(c => c.name === "review"), false, "a reopened draft is looked at on request only");
  fireEvent.click(panel.getByRole("button", { name: "让助手看一遍" })); await settle();
  assert.deepEqual(calls.filter(c => c.name === "review").map(c => c.args), [["draft-one", 0]]);
  assert.ok(panel.getByText("没有要问你的。")); assert.ok(panel.getByRole("button", { name: "再看一遍" }));
  assert.ok(stepLabels().includes("② 助手看一遍 ✓"));
  assert.equal(calls.some(c => c.name.startsWith("analysis")), false);
});
test("four steps: describe-first saves at once and the assistant looks once; a suggestion is taken and taken back, one is left, a matched document is chosen", async () => {
  fakeTimers(); reviewResult = review();
  await describeAndFill();
  assert.equal(calls.some(c => c.name === "create" || c.name === "review"), false, "the save is queued right after the fill");
  await advance(50);
  assert.equal(calls.filter(c => c.name === "create").length, 1, "saved without waiting for the autosave delay");
  assert.equal(calls.find(c => c.name === "create")!.args[0].form.checks, "逐条看是否对得上");
  assert.deepEqual(calls.filter(c => c.name === "review").map(c => c.args), [["draft-one", 0]]);
  await advance(1600);
  assert.equal(calls.filter(c => c.name === "review").length, 1, "the first look starts once, by itself");
  assert.equal(calls.filter(c => c.name === "create" || c.name === "update").length, 1);
  const box = screen.getByTestId("requirement-review"); const panel = within(box);
  assert.match(box.textContent || "", /每次处理一份材料：逐条核对材料是否对得上/);
  assert.ok(panel.getByText(/需要你定的 · 2 条没处理/));
  const rule = panel.getByText("按什么标准算对得上？").closest("article")! as HTMLElement;
  fireEvent.click(within(rule).getByRole("button", { name: "用这句" })); await settle();
  assert.equal(input("checks").value, "逐条看是否对得上\n以说明书写的剂量为准");
  assert.ok(within(rule).getByText(/已写进描述/));
  fireEvent.click(within(rule).getByRole("button", { name: "撤回" })); await settle();
  assert.equal(input("checks").value, "逐条看是否对得上");
  assert.ok(within(rule).getByRole("button", { name: "用这句" }));
  const reader = panel.getByText("结果写给谁看？").closest("article")! as HTMLElement;
  assert.equal(within(reader).queryByRole("button", { name: "用这句" }), null, "no suggestion, nothing to take");
  fireEvent.click(within(reader).getByRole("button", { name: "先不管" })); await settle();
  assert.ok(within(reader).getByText(/先不管：运行时由模型自己把握，结果可能不稳/));
  assert.ok(panel.getByText(/需要你定的 · 1 条没处理/));
  assert.equal(input("output").value, "结果给负责人看");
  fireEvent.click(panel.getByRole("button", { name: "选上" })); await settle();
  assert.ok(screen.getByRole("button", { name: "移除依据 label.md" }));
  await click("保存草稿");
  const saved = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
  assert.deepEqual(saved.basis_file_ids, ["label"]); assert.equal(saved.checks, "逐条看是否对得上");
  assert.ok(panel.getByText(/描述改过了，下面是改之前的意见/));
  assert.equal(calls.filter(c => c.name === "review").length, 1, "a later look is on request");
});
test("four steps: a review that did not finish says so plainly and blocks nothing", async () => {
  fakeTimers(); reviewResult = { status: "failed", reason: "model_failed" };
  await describeAndFill({ sections: { ...described().sections, input: "一份材料" } });
  await advance(50);
  const panel = within(screen.getByTestId("requirement-review"));
  assert.ok(panel.getByText("这次没检查成。你可以重试，也可以直接继续下一步。"));
  assert.equal((panel.getByRole("button", { name: "再看一遍" }) as HTMLButtonElement).disabled, false);
  await click("样子对了，确认"); await advance(50);
  assert.equal(screen.queryByText(gateHint), null);
  await click("核对并准备草稿"); await advance(50);
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  await click("生成草稿"); await advance(50);
  assert.ok(calls.some(c => c.name === "generate"));
  assert.ok(screen.getByText("草稿已生成。下一步：试跑与发布。"));
});
test("four steps: the result shape is laid out once after the first save, edited, confirmed, and gates generation until then", async () => {
  await mount(); edit("purpose", "用途"); edit("input", "输入"); edit("output", "输出");
  assert.ok(screen.getByText(gateHint));
  assert.equal((button("核对并准备草稿") as HTMLButtonElement).disabled, true);
  assert.equal(calls.some(c => c.name === "propose"), false, "nothing to lay out before the description is saved");
  await click("保存草稿"); await settle();
  assert.deepEqual(calls.filter(c => c.name === "propose").map(c => c.args), [["draft-one", 0, null]]);
  const card = within(screen.getByTestId("shape-confirm"));
  assert.equal((card.getByLabelText("结论叫什么") as HTMLInputElement).value, "结论");
  fireEvent.click(card.getByRole("button", { name: "去掉选项 不合理" })); await settle();
  fireEvent.change(card.getByLabelText("加一种结论"), { target: { value: "部分合理" } });
  fireEvent.click(card.getByRole("button", { name: "加一种" })); await settle();
  assert.equal(card.queryByRole("button", { name: "去掉选项 不合理" }), null);
  assert.ok(card.getByRole("button", { name: "去掉选项 部分合理" }));
  assert.ok(screen.getByText(gateHint)); assert.equal((button("核对并准备草稿") as HTMLButtonElement).disabled, true);
  assert.equal(calls.some(c => c.name === "confirm-shape"), false, "editing the shape writes nothing by itself");
  await click("样子对了，确认");
  const [id, revision, sent] = calls.find(c => c.name === "confirm-shape")!.args;
  assert.deepEqual([id, revision], ["draft-one", 0]);
  assert.deepEqual(sent, { ...shape(), conclusion: { label: "结论", options: ["合理", "部分合理"] } });
  assert.ok(calls.some(c => c.name === "get"), "the page reloads the confirmed draft");
  assert.equal(calls.filter(c => c.name === "propose").length, 1);
  assert.equal(screen.queryByText(gateHint), null);
  assert.equal((button("核对并准备草稿") as HTMLButtonElement).disabled, false);
  assert.ok(card.getByText("结果样子已确认。改动后要重新确认。"));
  assert.ok(stepLabels().includes("③ 确认结果样子 ✓"));
  // The confirmation belongs to the output text it was made with.
  edit("output", "输出：改过的栏目"); await settle();
  assert.ok(screen.getByText(gateHint)); assert.equal((button("核对并准备草稿") as HTMLButtonElement).disabled, true);
  assert.equal(card.queryByText("结果样子已确认。改动后要重新确认。"), null);
  assert.ok(stepLabels().includes("③ 确认结果样子"));
  await click("保存草稿");
  const form = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
  assert.equal("author_shape_confirmation" in form, false); assert.deepEqual(form.author_shape, sent);
});
test("four steps: a shape with an added item reads as confirmed once the server stores it with its defaults", async () => {
  await mount(); edit("purpose", "用途"); edit("input", "输入"); edit("output", "输出");
  await click("保存草稿"); await settle();
  const card = within(screen.getByTestId("shape-confirm"));
  fireEvent.click(card.getByRole("button", { name: "＋ 加一项" })); await settle();
  fireEvent.change(card.getByLabelText("加一种结论"), { target: { value: "没查成" } });
  assert.equal((card.getByRole("button", { name: "加一种" }) as HTMLButtonElement).disabled, true, "platform-only states are not author options");
  await click("样子对了，确认");
  assert.ok(card.getByText("结果样子已确认。改动后要重新确认。"));
  assert.equal(card.queryByRole("button", { name: "样子对了，确认" }), null);
});
test("four steps: pressing the current form keeps the items, and a one-sentence change starts from the shape on screen", async () => {
  await mount(); edit("purpose", "用途"); edit("input", "输入"); edit("output", "输出");
  await click("保存草稿"); await settle();
  const card = within(screen.getByTestId("shape-confirm"));
  fireEvent.click(card.getByRole("button", { name: "一份对象一行（表格）" })); await settle();
  assert.equal((card.getByLabelText("第1项名称") as HTMLInputElement).value, "问题");
  fireEvent.change(card.getByLabelText("第1项名称"), { target: { value: "存在的问题" } }); await settle();
  fireEvent.change(card.getByLabelText("或者用一句话改"), { target: { value: "再加一项建议" } });
  fireEvent.click(card.getByRole("button", { name: "改" })); await settle();
  const [, , change] = calls.filter(c => c.name === "propose").at(-1)!.args;
  assert.equal(change.request, "再加一项建议");
  assert.equal(change.shape.fields[0].label, "存在的问题", "the change is based on the author's own edit");
});
test("four steps: a version reopened without a result shape is not held back, but a started shape must be confirmed", async () => {
  for (const started of [false, true]) {
    stored = draft({ ...emptyForm, name: "原能力", purpose: "原用途", input: "原输入", output: "原输出", ...(started ? { author_shape: shape() } : {}) });
    stored.last_applied_generation = { ...prepared(), apply_result: { skill_id: "skill-one", version_id: "published-version", editor_url: "/skills/skill-one/edit" } };
    window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=published-version");
    render(<FormPage />); await settle();
    edit("notes", "新的原文"); await settle();
    assert.equal(!!screen.queryByText(gateHint), started);
    assert.equal((button("核对并准备草稿") as HTMLButtonElement).disabled, started);
    cleanup(); calls.length = 0;
  }
});
test("four steps: before publishing the trial lists what was confirmed or left; after publishing it says where the skill is used", async () => {
  await generate(); await startTrial();
  assert.deepEqual(checklist(), ["结果样子已确认", "没选依据资料：结果里引不到资料原文（可以先发布，之后补）"]);
  assert.equal(screen.queryByRole("region", { name: "发布后怎么用" }), null);
  await click("发布能力"); fireEvent.click(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" })); await settle();
  await click("确认发布"); assert.ok(screen.getByText("已发布。可在能力页查看和使用。"));
  assert.equal(screen.queryByRole("region", { name: "发布前" }), null);
  const used = within(screen.getByRole("region", { name: "发布后怎么用" }));
  assert.equal(used.getByRole("link", { name: "打开运行页" }).getAttribute("href"), "/skills/skill-one/run");
  assert.equal(used.getByRole("link", { name: "打开运行记录" }).getAttribute("href"), "/skill-runs?skill_id=skill-one");
  cleanup(); versionPublished = true; await mount(true);
  assert.ok(screen.getByRole("region", { name: "发布后怎么用" })); assert.equal(screen.queryByRole("region", { name: "发布前" }), null);
});
test("four steps: a question left with 先不管 and a document chosen in the review are listed before publishing", async () => {
  fakeTimers(); reviewResult = review();
  await describeAndFill({ sections: { ...described().sections, input: "一份材料" } });
  await advance(50);
  const reader = screen.getByText("结果写给谁看？").closest("article")! as HTMLElement;
  fireEvent.click(within(reader).getByRole("button", { name: "先不管" })); await settle();
  fireEvent.click(within(screen.getByTestId("requirement-review")).getByRole("button", { name: "选上" })); await settle();
  await click("样子对了，确认"); await advance(50);
  assert.deepEqual(calls.find(c => c.name === "confirm-shape")!.args.slice(0, 2), ["draft-one", 1], "the unsaved choice is saved before confirming");
  await click("核对并准备草稿"); await advance(50);
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  await click("生成草稿"); await advance(50);
  assert.deepEqual(checklist(), ["结果样子已确认", "依据资料已选 1 份", "“结果给谁”你选了先不管：结果可能不稳（可以先发布，之后补）"]);
});
