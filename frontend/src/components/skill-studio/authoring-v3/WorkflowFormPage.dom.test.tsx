import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { AuthoringFormDraft, AuthoringFormInput, WorkflowAuthoringFormInput, AbilityAuthoringFormInput, AuthoringFormPrepared, AuthoringWorkspace, LibraryFile, WorkspaceActionRequest } from "@/lib/api";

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
let identificationResult: Partial<AuthoringWorkspace>;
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
let generateFailure: Error | null = null;
let normalizeServer = false;
function install(form: AuthoringFormInput, id = 'parent') {
  const value = { ...draft(form), form_draft_id: id }; forms.set(id, value); stored = value; return value;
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
  createAuthoringWorkspace: async (...args: any[]) => {
    calls.push({ name: 'create-workspace', args: clone(args) });
    const created = { ...draft(args[2]), form_draft_id: 'workspace-draft', workspace: {
      adapter_key: null, workspace_revision: 0, shape: null, materials: {}, current: null, review_target: null,
      review_eligible: false, attempts: [], views: {}, feedback: {},
    } };
    forms.set(created.form_draft_id, created);
    return clone(created);
  },
  runAuthoringWorkspaceAction: async (id: string, request: WorkspaceActionRequest) => {
    calls.push({ name: 'workspace-action', args: [id, clone(request)] });
    assert.equal(request.action, 'identify');
    const created = forms.get(id)!;
    return { draft: { ...created, workspace: { ...created.workspace, ...identificationResult, workspace_revision: 1 } } };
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
    return versionPublished ? [{ skill_version_id: 'version-one', is_published: true }] : [];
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
mock("next/navigation", { useSearchParams: () => new URL(window.location.href).searchParams, useRouter: () => ({ push: (href: string) => { navigations.push(href); } }),
  redirect: (href: string) => { navigations.push("redirect:" + href); throw new Error("NEXT_REDIRECT"); } });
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

async function settle() { await React.act(async () => { await Promise.resolve(); await Promise.resolve(); }); }
async function mount(id = "parent", extra = "") {
  window.history.replaceState(null, "", `/skill-studio/create?draft_id=${id}${extra}`);
  render(<FormPage />); await settle();
}
function input(key: string) { return document.getElementById(`form-${key}`) as HTMLTextAreaElement; }
function edit(key: string, value: string) { fireEvent.change(input(key), { target: { value } }); }
function button(label: string) { return screen.getByRole("button", { name: label }); }
async function click(label: string) { fireEvent.click(button(label)); await settle(); }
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
afterEach(() => {
  cleanup(); calls.length = 0; stored = draft(); saveError = null; loadError = null; delayedSave = null;
  identificationResult = {};
  normalizeServer = false; forms.clear(); navigations.length = 0; generateFailure = null;
  delayedPrepare = null; prepareResult = null; preview = trial(); publishFailure = null; previewFailure = null; publishDelay = null; versionPublished = false; versionReadFailure = null; dom.window.confirm = () => true;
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
test('F05 draft restoration wins over workflow query', async () => {
  install({ ...emptyForm, name: '已有普通能力' }, 'ability-draft');
  window.history.replaceState({}, '', '/skill-studio/create?mode=workflow&draft_id=ability-draft');
  render(<FormPage />); await settle();
  assert.ok(screen.getAllByText('处理什么').length); assert.equal(calls.some(c => c.name === 'create'), false);
});
test('F17 resume workflow is labelled workflow rather than material', async () => {
  // Old flow drafts stay listed (they open read-only); an ordinary draft is open here.
  const flow = install(oldFlow(), 'flow-draft'); install({ ...emptyForm, name: '普通能力' }); await mount(); await flush();
  stored = flow; await click('继续填写');
  assert.ok(screen.getByRole('button', { name: /处方处理流程 · 流程/ }));
  assert.equal(screen.queryByRole('button', { name: /处方处理流程 · 资料/ }), null);
});

// The old flow and batch editors retired (Batch 2). An old flow draft opens
// read-only with its words and steps, and copies them into the new workspace.
function oldFlow(extra: Partial<WorkflowAuthoringFormInput> = {}): WorkflowAuthoringFormInput {
  return { mode: 'workflow', name: '处方处理流程', purpose: '不同能力协作', input: '输入说明', checks: '', steps: '', output: '报告', basis: '', notes: '',
    assets: [], basis_file_ids: [], cards: { schema_version: 'workflow_cards/v1', form_revision: 0, start_fields: [],
      steps: [{ step_id: 'first', description: '整理材料', skill_ref: null, handling: null, items_source: null, inputs: {}, handoff_text: '', handoff: [], collect_sources: [] },
        { step_id: 'second', description: '写成报告', skill_ref: null, handling: null, items_source: null, inputs: {}, handoff_text: '', handoff: [], collect_sources: [] }],
      output_fields: [] }, ...extra } as WorkflowAuthoringFormInput;
}
test('an old published-skill chain is read-only and the new workspace explains the current limit', async () => {
  const form = oldFlow();
  form.cards.steps[0].description = '先运行已发布技能 A。';
  form.cards.steps[1].description = '再把上一步的结果交给已发布技能 B。';
  const question = '目前串联只支持在这里新写的步骤。已发布技能可在表格批量或病历批量里逐份调用。';
  identificationResult = { identification: { key: 'workflow-unsupported', question } };
  const value = install(form); value.legacy_authoring_read_only = true; await mount(); await flush();
  assert.ok(screen.getByText('此草稿用的是旧方式，复制原要求可新建。'));
  assert.match(document.body.textContent || '', /1\. 先运行已发布技能 A。\s*2\. 再把上一步的结果交给已发布技能 B。/);
  assert.equal(screen.queryByRole('tab', { name: '流程 · 串几个步骤' }), null);
  assert.equal(screen.queryByRole('button', { name: '保存草稿' }), null, 'no write control on the read-only page');
  await click('复制原要求去新建'); await flush();
  const created = calls.find(c => c.name === 'create-workspace')!;
  assert.match(created.args[2].authoring_entry.original_text,
    /不同能力协作[\s\S]*步骤\n1\. 先运行已发布技能 A。\n2\. 再把上一步的结果交给已发布技能 B。/);
  assert.equal(created.args[2].authoring_entry.route, null);
  assert.ok(screen.getByRole('heading', { name: /新建技能/ }));
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'), 'workspace-draft');
  await click('去试一试');
  assert.ok(await screen.findByText(question));
  assert.equal(screen.queryByLabelText('补充回答'), null);
  assert.ok(screen.getByText('请修改工作说明后重试。'));
  assert.equal(screen.queryByText('确认先后各步'), null);
  assert.equal(calls.find(c => c.name === 'workspace-action')?.args[1].action, 'identify');
  assert.equal(calls.some(c => c.name === 'update' || c.name === 'create'), false, 'the old draft is never written');
});
test('an old table batch draft takes its original words to the published-skill picker', async () => {
  identificationResult = { adapter_key: 'fixed-workflow', adapter_view: { kind: 'table_batch', grouping: 'row', summary: '最后按科室统计' } };
  const value = install(oldFlow({ batch_plan: { object_kind: 'table', grouping: 'row', child_query: '检查', summary_requirement: '按科室统计',
    unsupported_reason: '', original_text: '每行按已发布技能检查，最后按科室统计', confirmed: false } }));
  value.legacy_authoring_read_only = true; await mount(); await flush();
  assert.ok(screen.getByText('每行按已发布技能检查，最后按科室统计'));
  await click('复制原要求去新建'); await flush();
  assert.equal(calls.find(c => c.name === 'create-workspace')!.args[2].authoring_entry.original_text, '每行按已发布技能检查，最后按科室统计');
  await click('去试一试');
  assert.ok(await screen.findByRole('button', { name: '选择每行使用的已发布技能' }));
  assert.equal(calls.find(c => c.name === 'workspace-action')?.args[1].action, 'identify');
});
test('an ability started from an old flow step says the flow is read-only and offers no return', async () => {
  install(shaped({ ...emptyForm, purpose: '整理', input: '输入', output: '结果' }), 'child');
  await mount('child', '&workflow_parent=parent&workflow_context=context'); await flush();
  assert.ok(screen.getByText('原流程已改为只读，这个能力可以单独生成和发布，但不会再回填到原流程。'));
  assert.equal(screen.getByRole('link', { name: '回原流程查看' }).getAttribute('href'), '/skill-studio/create?draft_id=parent');
  assert.equal(screen.queryByRole('button', { name: '取消新建并返回流程' }), null);
  assert.equal(screen.queryByRole('button', { name: '已发布，返回流程' }), null);
});
test('a new ability form offers neither the flow tab nor a switch to flow mode', async () => {
  install(shaped({ ...emptyForm, purpose: '能力原文', input: '材料', output: '报告' })); await mount(); await flush();
  assert.equal(screen.queryByRole('tab', { name: '流程 · 串几个步骤' }), null);
  assert.equal(screen.queryByRole('button', { name: '改用流程模式' }), null);
});
test('old flow entry URLs open the new workspace or the read-only flow history', () => {
  const CreateAbilityPage = require("@/app/(admin)/skill-studio/create/page").default;
  const NewFlowPage = require("@/app/(admin)/skill-studio/flow/page").default;
  const { NewAuthoringWorkspace } = require("./NewAuthoringWorkspace");
  assert.equal(CreateAbilityPage({ searchParams: { mode: 'workflow' } }).type, NewAuthoringWorkspace, '"new flow" starts in the new workspace');
  assert.equal(CreateAbilityPage({ searchParams: { mode: 'workflow', draft_id: 'old' } }).type, FormPage, 'a saved draft still opens (read-only when old)');
  assert.throws(() => CreateAbilityPage({ searchParams: { mode: 'workflow', skill_id: 's/1', version_id: 'v1' } }), /NEXT_REDIRECT/);
  assert.throws(() => NewFlowPage(), /NEXT_REDIRECT/);
  assert.deepEqual(navigations, ['redirect:/skill-studio/flow/s%2F1?version_id=v1', 'redirect:/skill-studio/create']);
});
