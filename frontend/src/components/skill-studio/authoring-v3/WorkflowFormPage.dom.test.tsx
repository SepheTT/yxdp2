import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { AuthoringFormDraft, AuthoringFormInput, WorkflowAuthoringFormInput, AbilityAuthoringFormInput, AuthoringFormPrepared, LibraryFile } from "@/lib/api";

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

const api = require("@/lib/api") as typeof import("@/lib/api");
const { emptyForm, sections, assetRoles, assetPath, examples } = require("./form-content") as typeof import("./form-content");
const calls: { name: string; args: any[] }[] = [];
let stored = draft();
const forms = new Map<string, AuthoringFormDraft>();
const navigations: string[] = [];
let analysisResult: any = null;
let analysisFailure: string | null = null;
let analysisDelay: (() => Promise<any>) | null = null;
let catalogFailure = false;
function analysisFixture() {
  const form = stored.form as WorkflowAuthoringFormInput;
  return { analysis_id: 'workflow-analysis', form_draft_id: stored.form_draft_id, revision: stored.revision,
    mode: 'workflow', status: 'ready', platform_issues: [], targets: [
      ...sections.filter(s => s.key !== 'steps').map(s => ({ target_id: s.key, status: form[s.key] ? 'pending' : 'completed', model_analyzed: false,
        envelope: { projection: { annotations: [] }, dependencies: { comparisons: [] } } })),
      ...form.cards.steps.map(s => ({ target_id: `step:${s.step_id}`, status: s.description || s.handoff_text ? 'pending' : 'completed', model_analyzed: false,
        envelope: { projection: { annotations: [] }, dependencies: { comparisons: [] } } })),
    ] };
}
function note(step = 'first', field = 'description', quote = '整理材料', extra = {}): any {
  return { id: `note-${step}-${field}`, section: 'steps', step_id: step, field_key: field, quote,
    kind: 'suggestion', category: 'other', source: 'model', rule_evidence: null, cannot_do_id: null,
    problem: '请核对交接范围', advice: '请说明具体交出的内容', related_locations: [],
    anchor: { status: 'unique', start_utf16: 0, end_utf16: quote.length, matches: [] }, ...extra };
}
let missingPublicationTime = false;
let returnFailure: Error | null = null;
let generateFailure: Error | null = null;
let contractDelay: (() => Promise<any>) | null = null;
let contextSequence = 0;
let normalizeServer = false;
let savedProjection: any = null;
let savedPublished = false;
let cardsSaveFailure: Error | null = null;
const { emptyWorkflowForm, emptyCard, cardSources, selectCardVersion } = require('./workflow-cards/workflow-form-model') as typeof import('./workflow-cards/workflow-form-model');
function workflow(): WorkflowAuthoringFormInput {
  const form = emptyWorkflowForm(); form.name = '处方处理流程'; form.purpose = '不同能力协作'; form.input = '输入说明'; form.output = '报告';
  form.cards.start_fields = [{ key: 'input', label: '输入材料', type: 'text', required: true }];
  form.cards.steps = [emptyCard('first'), emptyCard('second')]; return form;
}
function install(form: AuthoringFormInput = workflow(), id = 'parent') {
  const value = { ...draft(form), form_draft_id: id }; forms.set(id, value); stored = value; return value;
}
function contract(version = 'v1'): any {
  return { schema_version: 1, skill_id: 'ability', version_id: version, display_name: '整理材料', version_label: version,
    callable: true, reason_code: null, input_fields: [{ key: version === 'v1' ? 'input' : 'document', label: version === 'v1' ? '待整理材料' : '新版本材料', required: true, type: 'text' }],
    output_fields: [{ key: 'text', type: 'text', user_label: '文字结果', nullable: false }, { key: 'json', type: 'object', user_label: '数据结果', nullable: false }] };
}
let saveError: Error | null = null;
let loadError: Error | null = null;
let delayedSave: (() => Promise<AuthoringFormDraft>) | null = null;
let delayedPrepare: (() => Promise<AuthoringFormPrepared>) | null = null;
let prepareResult: AuthoringFormPrepared | null = null;
let pickerProps: any;
let runnerProps: any;
let sourceProps: any;
let versionPublished = false;
let versionReadFailure: Error | null = null;
let preview = trial();
let publishFailure: Error | null = null;
let previewFailure: Error | null = null;
let publishDelay: (() => Promise<any>) | null = null;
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
// A new ability is generated only with a confirmed result shape (step ③ of the ability page).
function shaped(form: AbilityAuthoringFormInput): AbilityAuthoringFormInput {
  return { ...form, author_shape: { kind: 'row', conclusion: { label: '结论', options: ['合理', '不合理'] },
    fields: [{ key: 'f1', label: '问题', type: 'cited_text', options: [], multi: false }], sections: [], show: 'problems_only' },
  author_shape_confirmation: { shape_hash: 'a'.repeat(64), output_hash: 'b'.repeat(64) } };
}
function mock(path: string, exports: unknown) {
  const resolved = require.resolve(path);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports } as never;
}
mock("@/lib/api", { ...api,
  // The ability page's assistant panels; the workflow page never calls them.
  reviewAuthoringRequirement: async (...args: any[]) => { calls.push({ name: 'review', args }); return { status: 'done', elapsed_s: 1, revision: args[1], questions: [], issues: [], documents: [] }; },
  proposeAuthoringShape: async (...args: any[]) => { calls.push({ name: 'propose', args }); return { status: 'done', elapsed_s: 1, revision: args[1], shape: shaped({ ...emptyForm }).author_shape }; },
  confirmAuthoringShape: async (...args: any[]) => { calls.push({ name: 'confirm-shape', args }); return clone(forms.get(args[0]) || stored); },
  // The ability page's trial rounds (④); kept beside the child draft, never in the workflow.
  listAuthoringExamples: async () => ({ skill_id: 'skill-one', examples: [] }),
  saveTrialRounds: async (...args: any[]) => { calls.push({ name: 'rounds', args }); return { assist: { trial_rounds: clone(args[1]) } }; },
  beginAuthoringFormAnalysis: async (...args: any[]) => { calls.push({ name: 'analysis-begin', args }); analysisResult ||= analysisFixture(); return clone(analysisResult); },
  analyzeAuthoringFormTarget: async (...args: any[]) => {
    calls.push({ name: 'analysis-target', args }); if (analysisDelay) return analysisDelay();
    if (args[2].target_id === analysisFailure) throw new Error('offline failure');
    const next = clone(analysisResult); const target = next.targets.find((t: any) => t.target_id === args[2].target_id);
    target.status = 'completed'; target.model_analyzed = true;
    next.status = next.targets.every((t: any) => t.status === 'completed') ? 'completed' : 'partial'; analysisResult = next; return clone(next);
  },
  getAuthoringFormAnalysis: async () => clone(analysisResult),
  cancelAuthoringFormAnalysis: async (...args: any[]) => { calls.push({ name: 'analysis-cancel', args }); return { ...clone(analysisResult), status: 'cancelled' }; },
  getWorkflowVersionCards: async (...args: any[]) => { calls.push({ name: 'version-cards', args }); return clone(savedProjection); },
  getWorkflowV2Draft: async () => ({ is_published: savedPublished }),
  saveWorkflowVersionCards: async (...args: any[]) => { calls.push({ name: 'save-cards', args: clone(args) }); if (cardsSaveFailure) throw cardsSaveFailure; return { cards: clone(args[2].cards), cards_hash: 'new-cards-hash', draft_etag_hash: 'new-etag', step_node_map: {} }; },
  getWorkflowV2ResourceCatalog: async () => { if (catalogFailure) throw new Error('offline'); return { capabilities: [{ skill_id: 'ability', display_name: '整理材料', callable: true, selectable: true }], documents: [], collections: [] }; },
  getWorkflowV2CallContract: async (...args: any[]) => { calls.push({ name: 'contract', args }); if (contractDelay) return contractDelay(); return contract(args[1]); },
  createWorkflowReturnContext: async (id: string, payload: any) => {
    calls.push({ name: 'context', args: [id, payload] }); if (returnFailure) throw returnFailure;
    const parent = forms.get(id)!; const step = (parent.form as WorkflowAuthoringFormInput).cards.steps.find(s => s.step_id === payload.step_id)!;
    const child = install({ ...emptyForm, purpose: step.description, input: parent.form.input, output: step.handoff_text }, 'child');
    const context = { context_id: 'context', request_id: payload.request_id, step_id: step.step_id, source_revision: parent.revision, step_hash: 'hash', child_form_draft_id: child.form_draft_id, state: 'pending' as const };
    parent.workflow_return_contexts = { context }; forms.set(id, parent); contextSequence++; return clone(context);
  },
  completeWorkflowReturnContext: async (id: string, contextId: string, payload: any) => {
    calls.push({ name: 'complete', args: [id, contextId, clone(payload)] }); if (returnFailure) throw returnFailure;
    const parent = forms.get(id)!; const context = parent.workflow_return_contexts![contextId];
    const step = (parent.form as WorkflowAuthoringFormInput).cards.steps.find(s => s.step_id === context.step_id);
    if (!step || parent.revision !== context.source_revision && context.state === 'pending') throw new api.ApiRequestError(409, 'changed', 'workflow_return_step_changed', 'workflow_return_step_changed');
    if (payload.action === 'cancel') context.state = 'cancelled';
    else if (context.state === 'pending') { context.state = 'completed'; context.version_id = payload.version_id; context.skill_id = 'skill-one'; step.skill_ref = { skill_id: 'skill-one', skill_version_id: payload.version_id }; parent.revision++; }
    return { context: clone(context), form: clone(parent) };
  },
  createAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "create", args: clone(args) });
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    stored = { ...draft(normalizeServer ? serverForm(args[0].form) : args[0].form), form_draft_id: `draft-${forms.size + 1}` }; forms.set(stored.form_draft_id, stored); return clone(stored);
  },
  updateAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "update", args: clone(args) });
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    stored = forms.get(args[0]) || stored;
    if (args[1].preview_run_id) { stored.generation = { ...stored.generation!, preview_run_id: args[1].preview_run_id }; return clone(stored); }
    stored = { ...stored, revision: stored.revision + 1, form: clone(normalizeServer ? serverForm(args[1].form) : args[1].form), generation: undefined }; forms.set(stored.form_draft_id, stored); return clone(stored);
  },
  getAuthoringForm: async (...args: any[]) => { calls.push({ name: "get", args }); if (loadError) throw loadError; return clone(forms.get(args[0]) || stored); },
  prepareAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "prepare", args: clone(args) }); stored = forms.get(args[0]) || stored;
    if (delayedPrepare) return delayedPrepare();
    const result = clone(prepareResult || (stored.form.mode === 'workflow' ? { ...prepared(), preview: undefined, issues: stored.form.cards.steps.some(s => !s.skill_ref) ? [{ code: 'cards_skill_missing', step_id: 'first', field: 'skill_ref', source: 'platform', params: {} }] : [] } : prepared()));
    if (args[1].no_concern_reference_check_ids) result.checks.forEach(item => {
      item.no_concern_basis_roles = args[1].no_concern_reference_check_ids.includes(item.check_id)
        ? ["object_original", "reference_original"] : ["object_original"];
    });
    return result;
  },
  generateAuthoringForm: async (...args: any[]) => { calls.push({ name: "generate", args: clone(args) });
    if (generateFailure) throw generateFailure;
    stored = forms.get(args[0]) || stored;
    const result = { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit" };
    stored.generation = { ...prepared(), apply_result: result }; return result;
  },
  listWorkflowV2TestRuns: async () => ({items:[],total:0}),
  getSkillDetail: async () => ({ visibility_scope: "user" }),
  getDecisionPublishGate: async () => ({ ready: true, items: [] }),
  listSkillVersions: async (id: string) => {
    if (id === 'skill-one' && versionReadFailure) throw versionReadFailure;
    return id === 'ability' ? [
    { skill_version_id: 'v1', version_label: '第一版', is_published: true, published_at: missingPublicationTime ? null : '2026-10-01T10:00:00Z' },
    { skill_version_id: 'v2', version_label: '第二版', is_published: true, published_at: '2026-10-08T10:00:00Z' },
    { skill_version_id: 'unpublished', version_label: '未发布版本', is_published: false },
  ] : id === 'flow' && savedPublished ? [{skill_version_id:'published',is_published:true,workflow_cards_display_snapshot:{steps:[{step_id:'old',label:'已发布旧业务步骤',skill_name:'已固定能力',skill_id:'ability',skill_version_id:'v1',version_label:'第一版',node_map:{container:'call',skill:'call',merge:null,extracts:[]}}]}}] : versionPublished ? [{ skill_version_id: 'version-one', is_published: true }] : [];
  },
  downloadChatArtifact: async (...args: any[]) => { calls.push({ name: "artifact", args }); },
  getSavedVersionPreview: async (...args: any[]) => { calls.push({ name: "preview", args }); if (previewFailure) throw previewFailure; return clone(preview); },
  getLibraryFileTextPreview: async (id: string) => ({ file_id: id, original_name: "样例.md", content: "期望的样例正文", truncated: false }),
  cancelSavedVersionPreview: async () => { preview = { ...preview, status: "cancelled", cancel_requested_at: "today" }; return {}; },
  publishSkillVersion: async (...args: any[]) => { calls.push({ name: "publish", args }); if (publishFailure) throw publishFailure;
    if (publishDelay) return publishDelay(); versionPublished = true; return { status: "published" };
  },
  listAuthoringForms: async (...args: any[]) => { calls.push({ name: "list", args }); return { items: [{ ...stored, name: stored.form.name, mode: stored.form.mode, processing: stored.form.mode === "workflow" ? undefined : stored.form.processing }], total: 1, page: 1, page_size: 10 }; },
  getLibraryFile: async (id: string) => file(id, id === "uploaded" ? "sample.md" : id === "binary" ? "报告.xlsx" : id === "guide" ? "指南.pdf" : `${id}.md`),
  uploadLibraryFiles: async (...args: any[]) => { calls.push({ name: "upload", args }); return {
    files: [{ file_id: "uploaded", original_name: "sample.md" }], skipped: [], failed: [], summary: {},
  }; },
});
mock("@/lib/auth-context", { useAuth: () => ({ user: { role: "admin", access_profile: "standard" } }) });
mock("next/navigation", { useSearchParams: () => new URL(window.location.href).searchParams, useRouter: () => ({ push: (href: string) => { navigations.push(href); } }) });
mock("@/components/layout/header", { Header: ({ breadcrumbs }: any) => <header>{breadcrumbs.map((b: any) => b.href ? <a key={b.label} href={b.href}>{b.label}</a> : b.label)}</header> });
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

test('workflow name is a placeholder for new and legacy unnamed drafts, typing replaces it', async () => {
  const f = emptyWorkflowForm(); install(f); await mount();
  const name = screen.getByLabelText('流程名称') as HTMLInputElement;
  assert.equal(name.value, ''); assert.equal(name.placeholder, '未命名流程');
  fireEvent.change(name, { target: { value: '走查流程' } }); await click('保存草稿'); assert.equal(stored.form.name, '走查流程');
  cleanup(); install({ ...f, name: '未命名流程' }); await mount();
  assert.equal((screen.getByLabelText('流程名称') as HTMLInputElement).value, '');
  assert.equal(stored.form.name, '未命名流程', 'opening a legacy draft does not rewrite it');
});
test('each and all keep legal input binding and child delivery and clear only removed final port', async () => {
  const f = workflow(); const s = f.cards.steps[0]; s.handling = 'each'; s.skill_ref = { skill_id: 'ability', skill_version_id: 'v1' };
  s.inputs.input = { source: { scope: 'start', output_key: 'input', path: [] }, encoding: 'native' };
  s.handoff = [{ key: 'result', label: '文字结果', source: { scope: 'step', step_id: 'first', output_key: 'text', path: [] } }];
  f.cards.output_fields = [{ key: 'result', label: '最终结果', primary: true, nullable: false, source: { scope: 'step', step_id: 'first', output_key: 'items', path: [] } }];
  install(f); await mount(); await choose('步骤 1 的处理方式', '整体处理');
  assert.ok(within(screen.getByRole('region', { name: '步骤 1' })).getByText(/最终主要结果.*已保留/));
  assert.equal(screen.queryByText('原来源已不可用，请重新选择'), null);
  await click('保存草稿'); const saved = (stored.form as WorkflowAuthoringFormInput).cards;
  assert.deepEqual(saved.steps[0].inputs, s.inputs); assert.deepEqual(saved.steps[0].handoff, s.handoff); assert.deepEqual(saved.output_fields, []);
  await choose('最终主要结果', '步骤 1 · 文字结果'); await choose('步骤 1 的处理方式', '逐个处理');
  await choose('步骤 1 的处理方式', '整体处理'); await click('保存草稿');
  assert.deepEqual((stored.form as WorkflowAuthoringFormInput).cards.steps[0].inputs, s.inputs);
  assert.deepEqual((stored.form as WorkflowAuthoringFormInput).cards.steps[0].handoff, s.handoff);
});
test('published version choices display supplied publication times and exclude drafts', async () => {
  install(); await mount();
  fireEvent.keyDown(screen.getByRole('combobox', { name: '步骤 1 的能力' }), { key: 'ArrowDown' }); await settle();
  assert.ok(screen.getByRole('option', { name: /整理材料 · 第一版 · .* 发布/ }));
  assert.ok(screen.getByRole('option', { name: /整理材料 · 第二版 · .* 发布/ }));
  assert.equal(screen.queryByText(/发布时间未记录/), null); assert.equal(screen.queryByText(/未发布版本/), null);
  cleanup(); missingPublicationTime = true; await mount();
  fireEvent.keyDown(screen.getByRole('combobox', { name: '步骤 1 的能力' }), { key: 'ArrowDown' }); await settle();
  assert.ok(screen.getByRole('option', { name: '整理材料 · 第一版 · 发布时间未记录' }));
  assert.ok(screen.getByRole('option', { name: /整理材料 · 第二版 · .* 发布/ }));
});
async function settle() { await React.act(async () => { await Promise.resolve(); await Promise.resolve(); }); }
async function mount(id = "parent", extra = "") {
  window.history.replaceState(null, "", `/skill-studio/create?draft_id=${id}${extra}`);
  render(<FormPage />); await settle();
}
function input(key: string) { return document.getElementById(`form-${key}`) as HTMLTextAreaElement; }
function edit(key: string, value: string) { fireEvent.change(input(key), { target: { value } }); }
function button(label: string) { return screen.getByRole("button", { name: label }); }
async function click(label: string) { fireEvent.click(button(label)); await settle(); }
test('workflow examples match mode including the replaced steps field and preserve cards and raw text', async () => {
  const f = workflow(); f.notes = '  自己的注意事项\n第二段\n ';
  install(f); await mount();
  const original = clone(f);
  for (const { key, title } of sections) {
    await click(key === 'steps' ? '流程步骤看例子' : `${title}看例子`);
    assert.equal(screen.getByRole('tab', { name: '流程模式' }).getAttribute('aria-selected'), 'true');
    assert.ok(screen.getByText(examples.find(item => item.group === 'workflow')!.fields[key], { normalizer: value => value }));
    for (const item of examples.filter(item => item.group === 'workflow')) {
      const tab = screen.getByRole('tab', { name: item.title });
      fireEvent.mouseDown(tab); fireEvent.click(tab); await settle();
      assert.ok(screen.getByText(item.fields[key], { normalizer: value => value }));
    }
    const material = screen.getByRole('tab', { name: '一份材料' });
    fireEvent.mouseDown(material); fireEvent.click(material); await settle();
    assert.ok(screen.getByText(examples.find(item => item.group === 'material')!.fields[key], { normalizer: value => value }));
    await click('关闭');
  }
  await click('保存草稿');
  assert.deepEqual(stored.form, original);
});
test('workflow copies examples into text sections without changing cards; steps example is reference only', async () => {
  const f = workflow(); f.purpose = ''; install(f); await mount();
  const cards = clone(f.cards);
  const purposeTitle = sections.find(section => section.key === 'purpose')!.title;
  await click(`${purposeTitle}看例子`);
  const item = examples.filter(item => item.group === 'workflow')[1];
  const tab = screen.getByRole('tab', { name: item.title }); fireEvent.mouseDown(tab); fireEvent.click(tab); await settle();
  await click('复制到这一栏');
  assert.equal(screen.queryByRole('dialog'), null);
  assert.equal(input('purpose').value, item.fields.purpose);
  await click(`${purposeTitle}看例子`); await click('复制到这一栏');
  const expected = item.fields.purpose + '\n\n' + examples.find(item => item.group === 'workflow')!.fields.purpose;
  assert.equal(input('purpose').value, expected);
  assert.ok(screen.getByText('已追加到末尾，请按本院情况修改'));
  edit('purpose', expected + '\n本院补充');
  await React.act(async () => { await new Promise(resolve => setTimeout(resolve, 1700)); });
  assert.equal(stored.form.purpose, expected + '\n本院补充');
  assert.deepEqual((stored.form as WorkflowAuthoringFormInput).cards, cards);
  await click('流程步骤看例子');
  assert.equal(screen.queryByRole('button', { name: '复制到这一栏' }), null);
  assert.equal(input('steps'), null);
});
test('read-only workflow examples do not offer copying', async () => {
  const { SectionFields } = require('./SectionFields') as typeof import('./SectionFields');
  render(<SectionFields form={workflow()} disabled={true} onChange={() => assert.fail('read-only write')}
    basis={null} checks={null} stepsSlot={<div>只读流程卡片</div>} />); await settle();
  await click('流程步骤看例子');
  assert.equal(screen.queryByRole('button', { name: '复制到这一栏' }), null);
});
afterEach(() => {
  missingPublicationTime = false; analysisResult = null; analysisFailure = null; analysisDelay = null;
  cleanup(); calls.length = 0; stored = draft(); saveError = null; loadError = null; delayedSave = null;
  savedProjection = { reversible: true, cards: workflow().cards, step_node_map: {}, execution_definition_hash: 'execution', draft_etag_hash: 'etag', cards_hash: 'cards-hash' }; savedPublished = false; cardsSaveFailure = null;
  normalizeServer = false;
  forms.clear(); navigations.length = 0; catalogFailure = false; returnFailure = null; generateFailure = null; contractDelay = null; contextSequence = 0;
  delayedPrepare = null; prepareResult = null; preview = trial(); publishFailure = null; previewFailure = null; publishDelay = null; versionPublished = false; versionReadFailure = null; dom.window.confirm = () => true;
});

// A child ability opens on the ability page's four steps (covered in FormPage.dom.test.tsx): its words are edited in ②, its mode tabs sit on ①.
async function flush() { await React.act(async () => { for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve)); }); }
async function goStep(n: number) { fireEvent.click(within(screen.getByRole('navigation', { name: '创建步骤' })).getAllByRole('button')[n - 1]); await flush(); }
function abilitySection(key: string) {
  const label = sections.find(s => s.key === key)!.title.split(' · ')[0];
  return within(screen.getByLabelText('你的描述')).queryAllByRole('heading', { level: 3 }).find(h => h.textContent === label)?.closest('section') as HTMLElement | undefined;
}
function abilityText(key: string) {
  const box = document.getElementById(`doc-${key}`) as HTMLTextAreaElement | null;
  return box ? box.value : abilitySection(key)?.querySelector('p')?.textContent ?? '';
}
async function abilityEdit(key: string, value: string) {
  if (!document.getElementById(`doc-${key}`)) {
    const block = abilitySection(key);
    fireEvent.click(block ? within(block).getByRole('button', { name: '改这一段' })
      : within(screen.getByLabelText('你的描述')).getByRole('button', { name: sections.find(s => s.key === key)!.title.split(' · ')[0] }));
    await flush();
  }
  fireEvent.change(document.getElementById(`doc-${key}`)!, { target: { value } }); await flush();
}
async function choose(label: string, option: string | RegExp) {
  fireEvent.keyDown(screen.getByRole('combobox', { name: label }), { key: 'ArrowDown' }); await settle();
  fireEvent.click(screen.getByRole('option', { name: option })); await settle();
}
async function mode(value: 'ability' | 'workflow') {
  const tab = screen.getByRole('tab', { name: value === 'ability' ? '能力 · 做一件事' : '流程 · 串几个步骤' });
  fireEvent.mouseDown(tab); fireEvent.click(tab); await settle();
}
async function generatedChild(published = false) {
  const parent = install(); parent.form.mode === 'workflow' && (parent.form.cards.steps[0].description = '整理');
  await mount(); await click('为步骤 1 新建一个能力'); cleanup();
  const child = forms.get('child')!; child.form = shaped({ ...emptyForm, purpose: '整理', input: '输入', output: '结果' });
  child.generation = { ...prepared(), source_revision: child.revision, apply_result: { skill_id: 'skill-one', version_id: 'version-one', editor_url: '/skills/skill-one/edit' } };
  versionPublished = published;
  await mount('child', '&workflow_parent=parent&workflow_context=context'); return parent;
}

test('same-route query navigation opens the child and restores the parent without cleanup', async () => {
  const parent = install();
  window.history.replaceState(null, '', '/skill-studio/create?draft_id=parent');
  const view = render(<FormPage />); await settle();
  await click('为步骤 1 新建一个能力');
  const href = navigations.at(-1)!;
  assert.ok(new URL(href, window.location.href).searchParams.get('workflow_context'));
  window.history.pushState(null, '', href);
  view.rerender(<FormPage />); await flush();
  assert.equal(abilityText('purpose'), (forms.get('child')!.form as AbilityAuthoringFormInput).purpose);
  assert.equal(screen.queryByLabelText('步骤 1 做什么'), null);
  assert.ok(screen.getByRole('button', { name: '取消新建并返回流程' }));
  await click('取消新建并返回流程');
  const returnHref = navigations.at(-1)!;
  assert.equal(new URL(returnHref, window.location.href).searchParams.has('workflow_context'), false);
  window.history.pushState(null, '', returnHref);
  view.rerender(<FormPage />); await settle();
  assert.ok(screen.getByLabelText('步骤 1 做什么'));
  assert.equal(input('purpose').value, parent.form.purpose);
});

test('workflow cards restore exact raw design after refresh without an authoring session', async () => {
  const f = workflow(); f.cards.steps[0].description = '  原文\n保留  '; install(f); await mount();
  assert.equal(screen.getByLabelText('步骤 1 做什么').textContent, f.cards.steps[0].description);
  assert.ok(screen.getByText('流程设计概要')); cleanup(); await mount();
  assert.equal((screen.getByLabelText('步骤 1 做什么') as HTMLTextAreaElement).value, f.cards.steps[0].description);
  assert.equal(calls.some(c => c.name === 'generate'), false);
});
test('mode switch saves two separate drafts and restores both raw texts', async () => {
  install({ ...emptyForm, purpose: '能力原稿' }, 'parent'); await mount(); await flush(); await goStep(1); await mode('workflow');
  edit('purpose', '流程原稿'); await click('添加步骤'); await mode('ability'); await flush();
  await goStep(2); assert.equal(abilityText('purpose'), '能力原稿');
  await goStep(1); await mode('workflow'); assert.equal(input('purpose').value, '流程原稿');
  assert.ok(screen.getByLabelText('步骤 1 做什么')); assert.equal(forms.size, 2);
  assert.equal(forms.get('parent')!.form.mode === 'workflow', false);
});
test('failed mode save keeps current text and does not open another draft', async () => {
  install({ ...emptyForm, purpose: '旧文' }); await mount(); await flush(); await abilityEdit('purpose', '未保存原文');
  saveError = new Error('offline'); await goStep(1); await mode('workflow'); await flush();
  assert.equal(!!screen.queryByText('流程设计概要'), false); assert.ok(screen.getByRole('alert'));
  await goStep(2); assert.equal(abilityText('purpose'), '未保存原文');
});
test('switching an organized entry to workflow preserves exact original words and attachment roles',async()=>{
  const original='  合成原话\n保留空格与否定。 ';
  install({...emptyForm,purpose:'整理后的说明',authoring_entry:{original_text:original,route:'material'},
    assets:[{file_id:'synthetic-file',role:'template'}],basis_file_ids:['guide']},'entry-parent');
  await mount();fireEvent.click(screen.getByText('名称、材料和依据'));await mode('workflow');
  await click('保存草稿');assert.equal(stored.form.mode,'workflow');
  assert.equal(stored.form.authoring_entry?.original_text,original);assert.equal(stored.form.authoring_entry?.route,'workflow');
  assert.deepEqual(stored.form.assets,[{file_id:'synthetic-file',role:'template'}]);assert.deepEqual(stored.form.basis_file_ids,['guide']);
  await mode('ability');await goStep(2);
  assert.equal(abilityText('purpose'),'整理后的说明');await goStep(1);
  assert.equal((screen.getByLabelText('你想让助手帮你做什么？') as HTMLTextAreaElement).value,original);
  assert.equal(calls.some(c=>c.name==='generate'),false);
});
test('add delete and keyboard-operable reorder preserve identities and dependent sources', async () => {
  const f = workflow(); f.cards.steps[0].description = '前步'; f.cards.steps[1].description = '后步';
  f.cards.steps[1].inputs.input = { source: { scope: 'step', step_id: 'first', output_key: 'text', path: [] }, encoding: 'native' };
  install(f); await mount(); await click('步骤 1 下移'); assert.equal((screen.getByLabelText('步骤 1 做什么') as HTMLTextAreaElement).value, '后步');
  await click('步骤 2 上移'); await click('添加步骤'); assert.ok(screen.getByLabelText('步骤 3 做什么'));
  await click('删除步骤 1'); await click('保存草稿'); const saved = stored.form as WorkflowAuthoringFormInput;
  assert.equal(saved.cards.steps[0].step_id, 'second'); assert.equal(saved.cards.steps[0].inputs.input.source.scope, 'step');
  assert.equal(saved.cards.steps.length, 2);
});
test('incomplete design saves but missing capability cannot generate executable draft', async () => {
  install(); await mount(); fireEvent.change(screen.getByLabelText('步骤 1 做什么'), { target: { value: '缺能力也保留' } }); await click('保存草稿');
  await goStep(4); await click('核对并准备草稿'); assert.equal((button('生成草稿') as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByText(/这一步还没有已发布能力/)); assert.equal(calls.some(c => c.name === 'generate'), false);
  await click('定位填写项 1');
});
test('fixed version selector uses business name publication time and excludes unpublished versions', async () => {
  install(); await mount(); fireEvent.keyDown(screen.getByRole('combobox', { name: '步骤 1 的能力' }), { key: 'ArrowDown' }); await settle();
  const options = screen.getAllByRole('option'); assert.ok(options.some(o => o.textContent?.includes('整理材料 · 第一版 ·')));
  assert.ok(options.some(o => o.textContent?.includes('2026/10/1'))); assert.ok(options.every(o => !o.textContent?.includes('unpublished')));
  assert.ok(options.every(o => !o.textContent?.includes('ability:v1')));
});
test('changing exact version clears previous mapping and delivery and reads new requirements', async () => {
  const f = workflow(); const s = f.cards.steps[0]; s.skill_ref = { skill_id: 'ability', skill_version_id: 'v1' }; s.handling = 'all';
  s.inputs.input = { source: { scope: 'start', output_key: 'input', path: [] }, encoding: 'native' };
  s.handoff = [{ key: 'result', label: '文字结果', source: { scope: 'step', step_id: 'first', output_key: 'text', path: [] } }]; install(f); await mount();
  await choose('步骤 1 的能力', /整理材料 · 第二版/); assert.ok(screen.getByRole('combobox', { name: '步骤 1 · 新版本材料（必填）' }));
  await click('保存草稿'); const step = (stored.form as WorkflowAuthoringFormInput).cards.steps[0];
  assert.deepEqual(step.inputs, {}); assert.deepEqual(step.handoff, []); assert.equal(step.skill_ref!.skill_version_id, 'v2');
});
test('required input source encoding and actual delivery are explicit choices', async () => {
  const f = workflow(); f.cards.steps[0].skill_ref = { skill_id: 'ability', skill_version_id: 'v1' }; f.cards.steps[0].handling = 'all'; install(f); await mount();
  await choose('步骤 1 · 待整理材料（必填）', '开始输入 · 输入材料');
  await choose('步骤 1 · 待整理材料（必填）的交接方式', '把数据写成 JSON 文本');
  await choose('步骤 1 实际交出的结果', '文字结果'); await click('保存草稿');
  const s = (stored.form as WorkflowAuthoringFormInput).cards.steps[0]; assert.equal(s.inputs.input.encoding, 'json_text'); assert.equal(s.handoff[0].source.output_key, 'text');
});
test('switching to all clears the obsolete object list and explains the change at this step', async () => {
  const f = workflow(); f.cards.start_fields[0].type = 'list<file>'; f.cards.steps[0].description = '逐个'; f.cards.steps[0].handoff_text = '整理结果'; install(f); await mount();
  await choose('步骤 1 的处理方式', '逐个处理'); await choose('步骤 1 的对象列表', '开始输入 · 输入材料');
  await choose('步骤 1 的处理方式', '整体处理'); await click('保存草稿');
  const s = (stored.form as WorkflowAuthoringFormInput).cards.steps[0]; assert.equal(s.items_source, null); assert.equal(s.description, '逐个'); assert.equal(s.handoff_text, '整理结果');
  assert.ok(within(screen.getByRole('region', { name: '步骤 1' })).getByText(/本步的对象列表.*请重新选择来源/));
});
test('shared reference picker samples and role dialog remain in workflow form', async () => {
  install(); await mount();
  assert.ok(screen.getByText('流程里的附件不会自动传给各步骤的技能。'));
  await click('随技能携带的参考材料');
  fireEvent.change(screen.getByLabelText('上传随附文件'), { target: { files: [new File(['sample'], 'sample.md', { type: 'text/plain' })] } }); await settle();
  assert.equal(within(screen.getByRole('dialog')).getByRole('combobox').textContent, '随技能携带的参考材料');
  await click('确认用途');
  await click('选择依据资料'); await click('选定指南');
  await click('保存草稿'); assert.deepEqual(stored.form.basis_file_ids, ['guide']); assert.equal(stored.form.assets[0].role, 'reference');
  assert.equal(stored.form.mode, 'workflow'); assert.equal(screen.queryByTestId('authoring-trial'), null);
});
test('prepare response edited in flight cannot certify the newer revision', async () => {
  install(); await mount(); let resolve!: (v: AuthoringFormPrepared) => void; delayedPrepare = () => new Promise(done => { resolve = done; });
  await goStep(4); fireEvent.click(button('核对并准备草稿')); await settle(); edit('purpose', '更新设计');
  await React.act(async () => resolve({ ...prepared(), issues: [] })); await settle();
  assert.equal(screen.queryByRole('button', { name: '生成草稿' }), null); assert.ok(screen.getByText(/已修改，待平台重新核对/));
});
test('revision conflict blocks writes without replacing the workflow raw design', async () => {
  install(); await mount(); edit('purpose', '本页原文'); saveError = new api.ApiRequestError(409, 'conflict', 'form_revision_conflict', 'form_revision_conflict');
  await click('保存草稿'); assert.equal(input('purpose').value, '本页原文'); await goStep(4); assert.equal((button('核对并准备草稿') as HTMLButtonElement).disabled, true);
  saveError = null; await click('重新加载服务器内容'); assert.equal(input('purpose').value, '不同能力协作');
});
test('expired generation retains saved design and allows prepare again', async () => {
  const f = workflow(); f.cards.steps.forEach(s => { s.skill_ref = { skill_id: 'ability', skill_version_id: 'v1' }; }); install(f); await mount(); await goStep(4); await click('核对并准备草稿');
  generateFailure = new api.ApiRequestError(410, 'expired', 'session_expired', 'session_expired'); await click('生成草稿'); assert.ok(screen.getByRole('alert'));
  assert.equal(navigations.length, 0); assert.equal(input('purpose').value, f.purpose); generateFailure = null; await goStep(4); await click('核对并准备草稿'); await click('生成草稿');
  assert.equal(navigations[navigations.length - 1], '/skill-studio/create?mode=workflow&skill_id=skill-one&version_id=version-one'); assert.equal(screen.queryByTestId('authoring-trial'), null);
});
test('restored saved workflow offers exact version without another generate or ability publication', async () => {
  const d = install(); d.generation = { ...prepared(), source_revision: d.revision, apply_result: { skill_id: 'flow', version_id: 'fixed-flow', editor_url: '/skills/flow/edit' } }; await mount();
  await click('打开已保存版本'); assert.equal(navigations[navigations.length - 1], '/skill-studio/create?mode=workflow&skill_id=flow&version_id=fixed-flow');
  assert.equal(calls.some(c => ['generate', 'publish'].includes(c.name)), false);
});
test('stale restored prepared draft is not executable and still restores text', async () => {
  const d = install(); d.revision = 3; d.generation = { ...prepared(), source_revision: 2, apply_result: { skill_id: 'flow', version_id: 'old', editor_url: '/skills/flow/edit' } }; await mount();
  assert.equal(screen.queryByRole('button', { name: '打开已保存版本' }), null); await goStep(4); assert.ok(button('核对并准备草稿')); assert.equal(input('purpose').value, d.form.purpose);
});
test('create child saves parent first and uses durable server seed context for navigation', async () => {
  install(); await mount(); fireEvent.change(screen.getByLabelText('步骤 1 做什么'), { target: { value: '新能力意图' } }); await click('为步骤 1 新建一个能力');
  assert.equal(navigations[navigations.length - 1], '/skill-studio/create?draft_id=child&workflow_parent=parent&workflow_context=context');
  const contextCall = calls.find(c => c.name === 'context')!; assert.equal(contextCall.args[1].expected_revision, 1); assert.equal(contextCall.args[1].step_id, 'first');
  assert.equal(forms.get('child')!.form.purpose, '新能力意图'); assert.equal(contextSequence, 1);
});
test('cancel child after refresh returns without assigning or publishing an ability', async () => {
  const parent = await generatedChild(); await click('取消新建并返回流程');
  assert.equal(navigations[navigations.length - 1], '/skill-studio/create?draft_id=parent'); assert.equal(parent.workflow_return_contexts!.context.state, 'cancelled');
  assert.equal((parent.form as WorkflowAuthoringFormInput).cards.steps[0].skill_ref, null);
});
test('Apply result alone cannot fill original workflow without publication', async () => {
  const parent = await generatedChild();
  assert.equal(screen.queryByRole('button',{name:'已发布，返回流程'}),null);
  assert.equal(parent.workflow_return_contexts!.context.state, 'pending'); assert.equal(calls.some(c => c.name === 'complete'), false);
});
test('return hides the action when the exact version is no longer published', async () => {
  const parent = await generatedChild(true);
  assert.ok(screen.getByRole('button', {name:'已发布，返回流程'}));
  versionPublished = false;
  await click('已发布，返回流程');
  assert.equal(!!screen.queryByRole('button', {name:'已发布，返回流程'}), false);
  assert.equal(parent.workflow_return_contexts!.context.state, 'pending');
});
for (const failure of [new TypeError('network'), new api.ApiRequestError(503, 'unavailable')]) {
  test('return hides publication on an exact version read failure: ' + failure.message, async () => {
    const parent = await generatedChild(true);
    versionReadFailure = failure;
    await click('已发布，返回流程');
    assert.equal(!!screen.queryByRole('button', {name:'已发布，返回流程'}), false);
    assert.ok(screen.getByText('暂时无法确认发布状态，请稍后重试'));
    assert.equal(parent.workflow_return_contexts!.context.state, 'pending');
    assert.equal(calls.some(c => c.name === 'complete'), false);
  });
}
test('published child restores exact version returns and duplicate callback does not overwrite another step', async () => {
  const parent = await generatedChild(true); const second = (parent.form as WorkflowAuthoringFormInput).cards.steps[1]; second.skill_ref = { skill_id: 'other', skill_version_id: 'unchanged' };
  await click('已发布，返回流程'); await click('已发布，返回流程');
  assert.deepEqual((parent.form as WorkflowAuthoringFormInput).cards.steps[0].skill_ref, { skill_id: 'skill-one', skill_version_id: 'version-one' });
  assert.equal(second.skill_ref.skill_version_id, 'unchanged'); assert.equal(parent.revision, 1);
  assert.equal(calls.filter(c => c.name === 'complete')[0].args[2].version_id, 'version-one');
});
test('actual publish callback fills exact version and failed return leaves successful publication recoverable', async () => {
  await generatedChild(); fireEvent.change(screen.getByLabelText('本次输入文字'), { target: { value: '处方正文' } }); await click('开始试跑'); await click('发布能力'); fireEvent.click(screen.getByRole('checkbox', { name: '我已看过检查项和试跑结果' })); await settle();
  returnFailure = new Error('response dropped'); await click('确认发布'); assert.equal(versionPublished, true); assert.ok(screen.getByText('已发布。可在能力页查看和使用。'));
  assert.ok(screen.getByRole('alert')); returnFailure = null; await click('已发布，返回流程'); assert.equal(navigations[navigations.length - 1], '/skill-studio/create?draft_id=parent');
});
test('a child ability published from ④ fills the exact version into its workflow step and returns to the workflow', async () => {
  const parent = await generatedChild(); await flush();
  fireEvent.change(screen.getByLabelText('本次输入文字'), { target: { value: '处方正文' } }); await click('开始试跑'); await flush();
  await click('发布能力'); fireEvent.click(screen.getByRole('checkbox', { name: '我已看过检查项和试跑结果' })); await settle();
  await click('确认发布'); await flush();
  assert.equal(versionPublished, true);
  assert.equal(calls.filter(c => c.name === 'complete')[0].args[2].version_id, 'version-one');
  assert.deepEqual((parent.form as WorkflowAuthoringFormInput).cards.steps[0].skill_ref, { skill_id: 'skill-one', skill_version_id: 'version-one' });
  assert.equal(parent.workflow_return_contexts!.context.state, 'completed');
  assert.equal(navigations[navigations.length - 1], '/skill-studio/create?draft_id=parent');
});
test('deleted card and parent changes refuse callback without losing newly published child', async () => {
  const parent = await generatedChild(true); (parent.form as WorkflowAuthoringFormInput).cards.steps = []; parent.revision++;
  await click('已发布，返回流程'); assert.ok(screen.getByText(/原流程的这一步已修改/)); assert.equal(navigations[navigations.length - 1]?.includes('draft_id=parent'), false);
  assert.equal(versionPublished, true); assert.equal((parent.form as WorkflowAuthoringFormInput).cards.steps.length, 0);
});
test('capability catalog failures preserve editing and retry reads available versions', async () => {
  install(); catalogFailure = true; await mount(); assert.ok(screen.getByText(/暂时无法读取已发布能力/));
  fireEvent.change(screen.getByLabelText('步骤 1 做什么'), { target: { value: '仍可填写' } }); catalogFailure = false; await click('重新读取能力'); await click('保存草稿');
  assert.equal((stored.form as WorkflowAuthoringFormInput).cards.steps[0].description, '仍可填写');
});
test('two upstream source picker and final output preserve explicit delivery refs', async () => {
  const f = workflow(); f.cards.steps.forEach(s => { s.handling = 'all'; s.handoff = [{ key: 'result', label: '文字结果', source: { scope: 'step', step_id: s.step_id, output_key: 'text', path: [] } }]; });
  f.cards.steps.push(emptyCard('third')); install(f); await mount(); fireEvent.click(within(screen.getByRole('region', { name: '步骤 3' })).getByRole('button', { name: '添加整合来源' })); await settle(); await choose('步骤 3 的整合来源 1', '步骤 2 · 文字结果');
  await choose('最终主要结果', '步骤 2 · 文字结果'); await click('保存草稿'); const cards = (stored.form as WorkflowAuthoringFormInput).cards;
  assert.deepEqual(cards.steps[2].collect_sources[0].source, { scope: 'step', step_id: 'second', output_key: 'text', path: [] }); assert.equal(cards.output_fields[0].primary, true);
});
test('late contract for previous version is discarded after a pin change', async () => {
  const f = workflow(); f.cards.steps[0].skill_ref = { skill_id: 'ability', skill_version_id: 'v1' }; install(f);
  let resolve!: (v: any) => void; contractDelay = () => new Promise(done => { resolve = done; }); await mount();
  contractDelay = null; await choose('步骤 1 的能力', /整理材料 · 第二版/); await React.act(async () => resolve(contract('v1'))); await settle();
  assert.ok(screen.getByRole('combobox', { name: '步骤 1 · 新版本材料（必填）' })); assert.equal(screen.queryByRole('combobox', { name: '步骤 1 · 待整理材料（必填）' }), null);
});

test('saved exact graph cards are authoritative and writes use both host hashes without historical form writes', async () => {
  savedProjection.cards.steps[0].description = '画布最新标签';
  render(<FormPage savedVersion={{ skillId: 'flow', versionId: 'precise' }} />); await settle();
  assert.equal((screen.getByLabelText('步骤 1 做什么') as HTMLTextAreaElement).value, '画布最新标签');
  const testHref=new URL(screen.getByRole('link',{name:'分步试跑与发布'}).getAttribute('href')!, 'http://localhost');
  assert.equal(testHref.pathname,'/skill-studio/flow/flow');assert.equal(testHref.searchParams.get('version_id'),'precise');assert.equal(testHref.searchParams.get('screen'),'test');
  assert.equal(testHref.searchParams.get('returnTo'), '/skill-studio/create?mode=workflow&skill_id=flow&version_id=precise');
  assert.ok(screen.getByText(/下一步：分步试跑与发布/));
  assert.ok(screen.getByRole('link', { name: '分步试跑与发布' }).compareDocumentPosition(screen.getByLabelText('开始输入 1 的名称')) & Node.DOCUMENT_POSITION_FOLLOWING, 'next action appears before the cards');
  await goStep(2);
  fireEvent.change(screen.getByLabelText('步骤 1 做什么'), { target: { value: '修改当前版本' } }); await click('保存步骤修改');
  const call = calls.find(c => c.name === 'save-cards')!; assert.deepEqual(call.args.slice(0, 2), ['flow', 'precise']);
  assert.equal(call.args[2].expected_draft_etag_hash, 'etag'); assert.equal(call.args[2].expected_cards_hash, 'cards-hash');
  assert.equal(calls.some(c => ['update', 'create', 'generate'].includes(c.name)), false);
  const link = screen.getByRole('link', { name: '专业编辑（画布）' }) as HTMLAnchorElement;
  assert.equal(new URL(link.href).pathname, '/skill-studio/flow/flow');
  assert.ok(link.href.includes('version_id=precise')); assert.ok(link.href.includes('returnTo='));
});
test('unreversible graph displays all nodes read-only and cannot be simplified or overwritten', async () => {
  savedProjection = { reversible: false, draft_etag_hash: 'etag', cards_hash: '', reason: 'complex', message: 'internal ignored', nodes: [
    { node_id: 'a', label: '判断', type: 'condition', parent_node_id: null }, { node_id: 'b', label: '嵌套能力', type: 'skill', parent_node_id: 'a' }, { node_id: 'c', label: '额外处理', type: 'future', parent_node_id: null }] };
  render(<FormPage savedVersion={{ skillId: 'flow', versionId: 'complex' }} />); await settle();
  await goStep(2);
  assert.equal(within(screen.getByRole('list', { name: '当前流程全部步骤' })).getAllByRole('listitem').length, 3);
  assert.equal(screen.queryByRole('button', { name: '保存步骤修改' }), null); assert.ok(screen.getByRole('link', { name: '专业编辑（画布）' }));
  assert.equal(calls.some(c => ['save-cards', 'update'].includes(c.name)), false);
});
test('published exact version is read-only in card editing surface', async () => {
  savedPublished = true; render(<FormPage savedVersion={{ skillId: 'flow', versionId: 'published' }} />); await settle();
  assert.ok(screen.getByText(/已发布旧业务步骤/));
  assert.equal(calls.some(c=>c.name==='version-cards'),false,'published version never calls the draft-only card read API');
  assert.equal(screen.getByRole('link',{name:'版本详情与运行记录'}).getAttribute('href'),'/skills/flow?version_id=published');
  assert.equal(screen.queryByRole('button', { name: '保存步骤修改' }), null); assert.ok(screen.getByText(/这个版本已发布/));
});
test('saved graph conflict retains local text and requires reload with current graph', async () => {
  render(<FormPage savedVersion={{ skillId: 'flow', versionId: 'precise' }} />); await settle();
  await goStep(2);
  fireEvent.change(screen.getByLabelText('步骤 1 做什么'), { target: { value: '本页新标签' } });
  cardsSaveFailure = new api.ApiRequestError(409, 'conflict', 'cards_revision_conflict'); await click('保存步骤修改');
  assert.equal((screen.getByLabelText('步骤 1 做什么') as HTMLTextAreaElement).value, '本页新标签');
  assert.equal((button('保存步骤修改') as HTMLButtonElement).disabled, true); cardsSaveFailure = null; savedProjection.cards.steps[0].description = '并行修改';
  await click('重新读取已保存流程'); assert.equal((screen.getByLabelText('步骤 1 做什么') as HTMLTextAreaElement).value, '并行修改');
});

test('pure version selection retains four raw fields and discards old typed choices', () => {
  const card = emptyCard('s'); card.description = '原说明'; card.handoff_text = '原交接'; card.handling = 'each'; card.skill_ref = { skill_id: 'ability', skill_version_id: 'v1' };
  card.inputs.old = { source: { scope: 'start', output_key: 'input', path: [] }, encoding: 'native' };
  card.handoff = [{ key: 'out', label: '旧输出', source: { scope: 'step', step_id: 's', output_key: 'text', path: [] } }];
  const next = selectCardVersion(card, { skill_id: 'ability', skill_version_id: 'v2' });
  assert.equal(next.description, card.description); assert.equal(next.handoff_text, card.handoff_text); assert.equal(next.handling, 'each');
  assert.deepEqual(next.inputs, {}); assert.deepEqual(next.handoff, []); assert.equal(card.skill_ref.skill_version_id, 'v1');
});
test('pure field source choices contain only upstream results and current object for each handling', () => {
  const f = workflow(); f.cards.steps[0].handling = 'each'; f.cards.steps[0].handoff = [{ key: 'out', label: '文字结果', source: { scope: 'step', step_id: 'first', output_key: 'text', path: [] } }];
  f.cards.steps[1].handling = 'each';
  const sources = cardSources(f.cards, 1);
  assert.ok(sources.some(s => s.source.scope === 'step' && s.source.step_id === 'first' && s.source.output_key === 'items'));
  assert.ok(sources.some(s => s.source.scope === 'iteration')); assert.ok(sources.every(s => s.source.scope !== 'step' || s.source.step_id !== 'second'));
});
test('field paths accept intermediate typing and persist only explicit complete choices', async () => {
  const f = workflow(); f.cards.steps[0].skill_ref = { skill_id: 'ability', skill_version_id: 'v1' }; f.cards.steps[0].handling = 'all'; install(f); await mount();
  await choose('步骤 1 实际交出的结果', '数据结果');
  const field = screen.getByLabelText('步骤 1 实际交出的结果的具体字段');
  fireEvent.change(field, { target: { value: 'patients.' } }); assert.equal((field as HTMLInputElement).value, 'patients.');
  fireEvent.change(field, { target: { value: 'patients.0.name' } }); await click('保存草稿');
  assert.deepEqual((stored.form as WorkflowAuthoringFormInput).cards.steps[0].handoff[0].source.path, ['patients', 0, 'name']);
});

function serverForm(form: AuthoringFormInput): AuthoringFormInput {
  const value = clone(form);
  value.mode ||= 'ability';
  if (value.mode === 'workflow') {
    value.cards.start_fields.forEach(f => { f.options ||= []; });
    value.cards.steps.forEach(s => Object.values(s.inputs).forEach(b => { b.transform ??= null; }));
  }
  // Pydantic fixes field order; JSON object key order is not business content.
  function reordered(v: any): any { return Array.isArray(v) ? v.map(reordered) : v && typeof v === 'object' ? Object.fromEntries(Object.keys(v).sort().map(k => [k, reordered(v[k])])) : v; }
  return reordered(value);
}
test('server ability defaults and field ordering do not leave saved raw text dirty', async () => {
  install(shaped({ ...emptyForm, purpose: '能力原文', input: '材料', output: '报告' })); normalizeServer = true; await mount(); await flush();
  await abilityEdit('purpose', '新的能力原文');
  // The ability steps save on a pause in typing.
  await React.act(async () => { await new Promise(resolve => setTimeout(resolve, 1700)); }); await flush();
  assert.equal(calls.filter(c => c.name === 'update').length, 1);
  assert.equal(!!within(screen.getByTestId('review-step')).queryByText('正在保存…'), false, 'the normalized save is not an edit');
  assert.equal(abilityText('purpose'), '新的能力原文');
  await goStep(4); assert.equal((button('生成试跑版本') as HTMLButtonElement).disabled, false);
  await click('生成试跑版本'); await flush();
  assert.ok(calls.some(c => c.name === 'generate'));
  assert.equal(calls.filter(c => c.name === 'update').length, 1, 'generating saves nothing again');
});
test('server workflow options and null transform defaults do not prevent generation after save', async () => {
  const f = workflow(); f.cards.steps.forEach(s => { s.skill_ref = { skill_id: 'ability', skill_version_id: 'v1' }; s.handling = 'all'; s.inputs.input = { source: { scope: 'start', output_key: 'input', path: [] }, encoding: 'native' }; });
  install(f); normalizeServer = true; await mount(); edit('purpose', '新的流程原文'); await click('保存草稿');
  assert.equal((button('保存草稿') as HTMLButtonElement).disabled, true); await goStep(4); await click('核对并准备草稿'); assert.equal((button('生成草稿') as HTMLButtonElement).disabled, false);
  assert.equal(input('purpose').value, '新的流程原文');
});

test('F05 new workflow URL opens plain words; advanced entry initializes cards without creating an ability draft', async () => {
  window.history.replaceState({}, '', '/skill-studio/create?mode=workflow');
  render(<FormPage />); await settle();
  assert.ok(screen.getByLabelText('你想让助手帮你做什么？'));
  assert.equal(calls.some(c => c.name === 'create'), false);
  await click('自己填写');
  assert.ok(screen.getByText('把几个能力串成流程'));
  assert.equal(screen.queryByRole('radiogroup', { name: '处理什么' }), null);
  assert.equal(calls.some(c => c.name === 'create'), false);
  fireEvent.change(screen.getByLabelText('流程名称'), { target: { value: '入口流程' } });
  await click('保存草稿');
  assert.equal(calls.find(c => c.name === 'create')!.args[0].form.mode, 'workflow');
});
test('F05 draft restoration wins over workflow query', async () => {
  install({ ...emptyForm, name: '已有普通能力' }, 'ability-draft');
  window.history.replaceState({}, '', '/skill-studio/create?mode=workflow&draft_id=ability-draft');
  render(<FormPage />); await settle();
  assert.ok(screen.getAllByText('处理什么').length); assert.equal(calls.some(c => c.name === 'create'), false);
});
test('F16 saved workflow breadcrumb returns to my abilities or validated source', async () => {
  for (const [query, expected] of [['', '/my-skills'], ['?returnTo=%2Freleases', '/skill-studio'], ['?returnTo=https%3A%2F%2Fother.test', '/skill-studio']]) {
    window.history.replaceState({}, '', '/skill-studio/create' + query);
    render(<FormPage savedVersion={{ skillId: 'flow', versionId: 'precise' }} />); await settle();
    assert.equal(screen.getByRole('link', { name: '能力' }).getAttribute('href'), expected); cleanup();
  }
});
test('F17 resume workflow is labelled workflow rather than material', async () => {
  install(workflow()); await mount(); await click('继续填写');
  assert.ok(screen.getByRole('button', { name: /处方处理流程 · 流程/ }));
  assert.equal(screen.queryByRole('button', { name: /处方处理流程 · 资料/ }), null);
});

async function mountAnalysis() {
  const form = workflow(); form.cards.steps[0].description = '整理材料'; form.cards.steps[0].handoff_text = '交接摘要';
  form.cards.steps[1].description = '生成报告'; form.cards.steps[1].handoff_text = '最终报告';
  install(form); analysisResult = analysisFixture(); await mount(); return form;
}
function addNote(value: any) {
  analysisResult.targets.find((t: any) => t.target_id === (value.step_id ? `step:${value.step_id}` : value.section)).envelope.projection.annotations.push(value);
}
test('workflow analysis uses saved workflow mode and six columns plus stable cards without writing form', async () => {
  const before = await mountAnalysis(); await click('开始分析');
  assert.deepEqual(calls.find(c => c.name === 'analysis-begin')!.args[1].mode, 'workflow');
  assert.deepEqual(calls.filter(c => c.name === 'analysis-target').map(c => c.args[2].target_id), ['purpose', 'input', 'output', 'step:first', 'step:second']);
  assert.ok(screen.getByText('分析已完成，请逐条核对批注。'));
  assert.deepEqual(stored.form, before); assert.equal(calls.some(c => ['create', 'update', 'prepare', 'generate'].includes(c.name)), false);
  // A workflow keeps its per-section analysis; the ability page's assistant and result shape are not used.
  assert.equal(calls.some(c => ['review', 'propose', 'confirm-shape'].includes(c.name)), false);
  assert.equal(screen.queryByTestId('shape-confirm'), null); assert.equal(screen.queryByTestId('review-step'), null);
});
test('workflow column and per-card notes appear in their exact originals', async () => {
  await mountAnalysis(); addNote(note()); addNote(note('second', 'handoff_text', '最终报告', { problem: '核对最终结果' }));
  addNote(note('', 'purpose', '不同能力协作', { id: 'purpose-note', step_id: null, section: 'purpose', problem: '核对用途' }));
  await click('开始分析');
  assert.ok(document.getElementById('annotations-purpose')!.textContent!.includes('核对用途'));
  assert.ok(document.getElementById('step-first')!.textContent!.includes('请核对交接范围'));
  assert.equal(document.getElementById('step-second')!.textContent!.includes('请核对交接范围'), false);
  assert.ok(document.getElementById('step-second')!.textContent!.includes('核对最终结果'));
});
test('workflow card UTF16 navigation selects the exact field even when other card has same words', async () => {
  const form = workflow(); form.cards.steps.forEach(s => s.description = '前言😀\r\n整理材料'); install(form);
  analysisResult = analysisFixture(); addNote(note('second', 'description', '整理材料', { anchor: { status: 'unique', start_utf16: 6, end_utf16: 10, matches: [] } }));
  await mount(); await click('开始分析'); await click('定位原文');
  const editor = document.getElementById('step-second-description') as HTMLTextAreaElement;
  assert.equal(editor.selectionStart, 5); assert.equal(editor.selectionEnd, 9);
  assert.equal((document.getElementById('step-first-description') as HTMLTextAreaElement).selectionStart, 0);
});
test('ignoring and restoring workflow suggestion never alters prose or wiring', async () => {
  const before = await mountAnalysis(); addNote(note()); await click('开始分析'); await click('忽略建议');
  assert.ok(screen.getByText('已忽略')); assert.equal(document.querySelector('mark'), null);
  assert.deepEqual(stored.form, before); assert.equal(calls.some(c => c.name === 'update'), false);
  await click('恢复建议'); assert.ok(document.querySelector('mark')); assert.deepEqual(stored.form, before);
});
test('related workflow notes navigate to another card or a prose column', async () => {
  await mountAnalysis(); addNote(note('first', 'description', '整理材料', { related_locations: [
    { section: 'steps', step_id: 'second', field_key: 'description', quote: '生成报告' },
    { section: 'output', step_id: null, field_key: 'output', quote: '报告' },
  ] })); await click('开始分析');
  let target = ''; dom.window.HTMLElement.prototype.scrollIntoView = function () { target = this.id; };
  await click('另见原文：生成报告'); assert.equal(target, 'step-second-description');
  await click('另见原文：报告'); assert.equal(target, 'form-output');
  dom.window.HTMLElement.prototype.scrollIntoView = () => undefined;
});
test('card failure can retry only that target and preserves the same failure copy', async () => {
  await mountAnalysis(); analysisFailure = 'step:first'; await click('开始分析');
  assert.ok(screen.getAllByText('本栏分析未完成。分析未能完成，可重试。').length);
  const before = calls.filter(c => c.name === 'analysis-target').length; analysisFailure = null;
  fireEvent.click(screen.getAllByRole('button', { name: '重试本栏' })[0]); await settle();
  assert.equal(calls.filter(c => c.name === 'analysis-target').length, before + 1);
  assert.equal(calls.filter(c => c.name === 'analysis-target').at(-1)!.args[2].target_id, 'step:first');
});
test('local card edit removes highlights and invalidates entire workflow analysis', async () => {
  await mountAnalysis(); addNote(note()); await click('开始分析');
  fireEvent.change(screen.getByLabelText('步骤 1 做什么'), { target: { value: '新的原文' } }); await settle();
  assert.equal(document.querySelector('mark'), null); assert.ok(screen.getAllByText(/待重新分析/).length);
  assert.equal((screen.getByLabelText('步骤 1 做什么') as HTMLTextAreaElement).value, '新的原文');
});
test('reordering cards marks analysis stale and card IDs keep annotations on the same card', async () => {
  await mountAnalysis(); addNote(note()); await click('开始分析'); await click('步骤 2 上移');
  assert.equal(document.querySelector('mark'), null);
  assert.ok(document.getElementById('step-first')!.textContent!.includes('请核对交接范围'));
  assert.equal(document.getElementById('step-second')!.textContent!.includes('请核对交接范围'), false);
});
test('cancelling in-flight workflow card discards late result and subsequent card calls', async () => {
  await mountAnalysis(); let resolve!: (value: any) => void;
  analysisResult.targets.filter((t: any) => !t.target_id.startsWith('step:')).forEach((t: any) => t.status = 'completed');
  analysisDelay = () => new Promise(r => { resolve = r; }); await click('开始分析'); await click('取消分析');
  const late = clone(analysisResult); late.targets.find((t: any) => t.target_id === 'step:first').envelope.projection.annotations.push(note());
  await React.act(async () => resolve(late)); await settle();
  assert.equal(screen.queryByText('请核对交接范围'), null); assert.equal(calls.filter(c => c.name === 'analysis-target').length, 1);
  assert.ok(calls.some(c => c.name === 'analysis-cancel'));
});
test('empty workflow cards skip model calls and do not claim AI inspected their text', async () => {
  install(workflow()); await mount(); await click('开始分析');
  assert.equal(calls.filter(c => c.name === 'analysis-target').some(c => c.args[2].target_id.startsWith('step:')), false);
  assert.equal(document.getElementById('step-first')!.textContent!.includes('AI 没发现明显问题'), false);
});

test('partly empty analyzed card does not label its blank field as AI checked', async () => {
  const form = workflow(); form.cards.steps[0].description = '整理材料'; install(form); await mount(); await click('开始分析');
  assert.ok(document.getElementById('annotations-step:first-description')!.textContent!.includes('AI 没发现明显问题'));
  assert.ok(document.getElementById('annotations-step:first-handoff_text')!.textContent!.includes('本栏没有填写文字'));
});
