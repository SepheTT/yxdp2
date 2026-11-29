import assert from "node:assert/strict";
import { afterEach, mock as nodeMock, test } from "node:test";
import React from "react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { JSDOM } from "jsdom";
import type { AuthoringFormDraft, AbilityAuthoringFormInput, AuthoringFormInput, AuthoringFormPrepared, AuthoringFormTextDraft, LibraryFile } from "@/lib/api";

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
const { emptyForm, sections, assetRoles, assetPath, examples } = require("./form-content") as typeof import("./form-content");
const { emptyWorkflowForm } = require("./workflow-cards/workflow-form-model") as typeof import("./workflow-cards/workflow-form-model");
const calls: { name: string; args: any[] }[] = [];
let stored = draft();
let sourceOperations: { connection_id: string; operation_id: string; label: string }[] = [];
let sourceFailure = false;
let sourceRecordNote = "";
let capabilityStale = false;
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
let recordCreateError: Error | null = null;
let recordCreateDelay: (() => Promise<AuthoringFormDraft>) | null = null;
let recordAdoptError: Error | null = null;
let recordAdoptDelay: Promise<void> | null = null;
let recordAdoptResponseLost = false;
let recordAdoptApplicable = true;
let normalizeServer = false;
const saveFixtures = JSON.parse(readFileSync(resolve(process.cwd(), '../backend/tests/fixtures/authoring_form/entry-save-roundtrip.json'), 'utf8'));
let canonicalFixture: any = null;
let writingServerNotes: string | null = null;
let writingSourceOptions: AuthoringFormDraft['writing_source_options'];
// Real server returns the normalized form: `mode` added and its own key order.
function serverForm(form: any) {
  if(writingServerNotes!==null&&form.creation_intent?.kind==='writing')return {...form,checks:'',steps:'',notes:writingServerNotes};
  if (canonicalFixture) {
    const raw = form.authoring_entry?.route == null;
    assert.deepEqual(form, raw ? canonicalFixture.entry_client : canonicalFixture.client);
    return clone(raw ? canonicalFixture.entry_server : canonicalFixture.server);
  }
  return normalizeServer ? Object.fromEntries(Object.entries({ mode: "ability", ...form }).reverse()) : form;
}
let loadError: Error | null = null;
let delayedSave: (() => Promise<AuthoringFormDraft>) | null = null;
let delayedPrepare: (() => Promise<AuthoringFormPrepared>) | null = null;
let prepareResult: AuthoringFormPrepared | null = null;
// The server's own review hash of the organized checklist; ② records it as what the author confirmed.
let checksHash = "checks-hash";
let pickerProps: any;
let runnerProps: any;
let sourceProps: any;
let versionPublished = false;
let editorProbe: Promise<void> | null = null;
let batchAutosaveChecksConfirmation = false;
let guideAccess = true;
let savedFocusLabel: string | undefined;
let savedDecisionFields: Record<string, unknown>[] = [];
let preview = trial();
let previewsById: Record<string, ReturnType<typeof trial>> = {};
let chatUploadReady = true;
let publishFailure: Error | null = null;
let previewFailure: Error | null = null;
let publishDelay: (() => Promise<any>) | null = null;
// Steps ② and ③ of the ability page: the assistant's one look, and the confirmed result shape.
const gateHint = "生成前请先在“确认结果样子”里确认结果长什么样。";
// ④'s own alert (the checklist before publishing says the same in its own line).
const shapeAlert = /结果样子还没确认。/;
const confirmation = { shape_hash: "a".repeat(64), output_hash: "b".repeat(64) };
function shape(): any {
  // As the server's model_dump returns it: version and per-field defaults included.
  return { version: 1, kind: "row", conclusion: { label: "结论", options: ["合理", "不合理"] },
    fields: [{ key: "f1", label: "问题", type: "cited_text", options: [], multi: false, allow_empty: true }], sections: [], show: "problems_only" };
}
// The server validates the confirmed shape and stores it with every default filled in.
function serverShape(value: any): any {
  return { version: 1, show: value.kind === "sections" ? "all" : "problems_only", ...clone(value),
    fields: value.fields.map((f: any) => ({ options: [], multi: false, allow_empty: true, ...clone(f) })) };
}
function shaped<T extends AbilityAuthoringFormInput>(form: T): T {
  return { ...form, author_shape: shape(), author_shape_confirmation: { ...confirmation } };
}
let reviewResult: any = null;
let proposalResult: any = null;
let diagnosisResult: any = null;
let roundsGate: Promise<void> | null = null;
let looks = 0;
function trial(extra: Record<string, unknown> = {}): any {
  return { run_id: "preview-one", skill_id: "skill-one", skill_version_id: "version-one", status: "success", run_purpose: "studio_eval",
    output: "实际试跑答案", artifacts: [], warnings: [], runtime_mode: "deep_agent", ...extra };
}
function clone<T>(value: T): T { return JSON.parse(JSON.stringify(value)); }
function draft(form: AuthoringFormInput = { ...emptyForm }): AuthoringFormDraft {
  return { form_draft_id: "draft-one", schema_version: "authoring_form_v1", revision: 0, state: "editing",
    created_at: "2026-10-09T00:00:00Z", updated_at: "2026-10-09T00:00:00Z", form: clone(form),
    ...(form.mode !== 'workflow' && form.creation_intent?.kind === 'writing' && writingSourceOptions ? {writing_source_options: writingSourceOptions} : {}) };
}
function file(id: string, name = `${id}.md`): LibraryFile {
  return { file_id: id, original_name: name, availability_state: "ready", doc_id: `doc-${id}`, is_searchable: true,
    parse_status: "completed", index_status: "completed", lifecycle_status: "active" } as LibraryFile;
}
function prepared(): AuthoringFormPrepared {
  return { source_revision: stored.revision, prepared_hash: "server-hash", checks_review_hash: checksHash,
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
  getAuthoringBridgeAvailability: async () => { calls.push({ name: "bridge-availability", args: [] });
    if (creationAvailability === "error") throw new Error("availability unavailable");
    if (availabilityDelay) return availabilityDelay;
    return { available: creationAvailability }; },
  getAuthoringBridge: async (...args: any[]) => { calls.push({ name: "bridge", args }); throw new Error("bridge not expected in entry tests"); },
  getRuntimeCapabilityCatalog: async () => ({ entries: [{ id: "template.check_one_record", variant: "general_record_check",
    acceptance_stale: capabilityStale, dependencies: [] }] }),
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
  // Like the server: the look is kept beside the draft (never in the form) while the draft is still at that revision.
  reviewAuthoringRequirement: async (...args: any[]) => { calls.push({ name: "review", args: clone(args) });
    const result = { status: "done", elapsed_s: 1, job: { what: "核对材料", object: "一份材料" }, split: { needed: false, parts: [] },
      questions: [], issues: [], documents: [], ...clone(reviewResult || {}), revision: args[1] };
    if (stored.revision === args[1]) stored.assist = { ...stored.assist, review: { revision: args[1], at: `look-${++looks}`, result: clone(result) } };
    return { ...result, assist: clone(stored.assist || {}) }; },
  setAssistChoice: async (...args: any[]) => { calls.push({ name: "choice", args: clone(args) });
    const [, key, choice, reviewAt] = args;
    if (stored.assist?.review?.at !== reviewAt) throw new api.ApiRequestError(409, "assist_review_changed", "assist_review_changed");
    const choices = { ...(stored.assist?.choices || {}) };
    if (choice === null) delete choices[key]; else choices[key] = { choice, at: "now", revision: stored.revision };
    stored.assist = { ...stored.assist, choices }; return { assist: clone(stored.assist) }; },
  saveAuthoringAssistEdit: async (...args: any[]) => {
    calls.push({ name: "choice", args: clone(args) });
    const [, key, choice, reviewAt, revision, text] = args;
    assert.equal(stored.revision, revision);
    assert.equal(stored.assist?.review?.at, reviewAt);
    const result = stored.assist!.review!.result;
    const choices = { ...(stored.assist?.choices || {}) } as Record<string, any>;
    const form = stored.form as AbilityAuthoringFormInput;
    if (choice === null) {
      const applied = choices[key].applied;
      Object.assign(form, { [applied.section]: applied.before });
      delete choices[key];
    } else {
      const q = result.questions?.find(item => item.key === key);
      const edit = q ? { section: q.section, op: "append", find: "", text } : result.issues?.find(item => item.key === key)?.edit;
      assert.ok(edit);
      const before = form[edit.section];
      form[edit.section] = edit.op === "append" ? (before.trim() ? before.trimEnd() + "\n" : "") + edit.text : before.replace(edit.find, edit.text);
      choices[key] = { choice, at: "now", revision: revision + 1, applied: { section: edit.section, before } };
    }
    stored = { ...stored, revision: revision + 1, assist: { ...stored.assist, choices } };
    return { draft: clone(stored), assist: clone(stored.assist!) };
  },
  switchAuthoringCreationRoute: async (id: string, revision: number, route: "single" | "batch") => {
    calls.push({ name: "creation-route", args: [id, revision, route] });
    assert.equal(stored.form_draft_id, id);
    assert.equal(stored.revision, revision);
    if(stored.form.mode!=="workflow"&&stored.form.authoring_questions&&route==="single"){
      const {name,basis_file_ids,authoring_questions}=stored.form;
      stored={...draft({...emptyForm,name,basis_file_ids,processing:"encounter",
        authoring_entry:{original_text:authoring_questions.original_requirement,route:null}}),
        form_draft_id:"draft-derived",creation_notices:{questionnaire_source_draft_id:id}};
      return clone(stored);
    }
    const entry = stored.form.authoring_entry!;
    const plan = entry.suggestion?.batch_plan;
    if (route === "batch") {
      assert.ok(plan);
      stored = { ...draft({ ...emptyWorkflowForm(), name: stored.form.name, purpose: stored.form.purpose,
        input: stored.form.input, checks: stored.form.checks, output: stored.form.output,
        authoring_entry: { ...entry, route: "batch" },
        batch_plan: { ...plan, original_text: entry.original_text, confirmed: false } }), form_draft_id: "draft-batch" };
    } else {
      stored = draft({ ...fullForm(), processing: plan?.object_kind || "table", authoring_entry: { ...entry, route: plan?.object_kind || "table" } });
    }
    return clone(stored);
  },
  confirmAssistUnderstanding: async (...args: any[]) => { calls.push({ name: "understand", args: clone(args) });
    if (args[1] !== stored.revision) throw new api.ApiRequestError(409, "conflict", "form_revision_conflict");
    stored.assist = { ...stored.assist, understanding: { hash: (prepareResult || prepared()).checks_review_hash!, at: "now", revision: args[1] } };
    return { assist: clone(stored.assist) }; },
  saveTrialRounds: async (...args: any[]) => { calls.push({ name: "rounds", args: clone(args) });
    if (roundsGate) { const gate = roundsGate; roundsGate = null; await gate; }
    stored.assist = { ...stored.assist, trial_rounds: clone(args[1]) }; return { assist: clone(stored.assist) }; },
  diagnoseTrial: async (...args: any[]) => { calls.push({ name: "diagnose", args: clone(args) }); return clone(diagnosisResult || { status: "failed" }); },
  listAuthoringExamples: async () => ({ skill_id: "skill-one", examples: [] }),
  getBatchFlowOptions: async () => [],
  saveAuthoringExample: async (...args: any[]) => { calls.push({ name: "example", args: clone(args) }); return { example_id: "example-one", skill_id: "skill-one", label: args[1].label, input: args[1].input, expected: { conclusion: args[1].conclusion, note: args[1].note || "" }, created_at: "now" }; },
  archiveAuthoringExample: async (...args: any[]) => { calls.push({ name: "archive-example", args }); return { example_id: args[1], archived: true }; },
  requestSavedVersionPreviewStream: async (...args: any[]) => { calls.push({ name: "rerun", args: clone(args) }); return new Response("", { headers: { "X-Run-Id": "rerun-one" } }); },
  proposeAuthoringShape: async (...args: any[]) => { calls.push({ name: "propose", args: clone(args) });
    const result = clone(proposalResult || { status: "done", elapsed_s: 1, revision: args[1], shape: shape(), suggestions: [], notes: [] });
    // The latest layout is kept beside the draft, so ③ reopens on it.
    if (result.status === "done" && stored.revision === args[1]) {
      stored.assist = { ...stored.assist, shape_proposal: { revision: args[1], at: "now", result: clone(result) } };
      result.assist = clone(stored.assist);
    }
    return result; },
  // Like the server: the confirmed shape is saved on the form as a new revision.
  confirmAuthoringShape: async (...args: any[]) => { calls.push({ name: "confirm-shape", args: clone(args) });
    stored = { ...stored, revision: stored.revision + 1, generation: undefined,
      form: { ...stored.form, author_shape: serverShape(args[2]), author_shape_confirmation: { ...confirmation } } as AuthoringFormInput };
    return clone(stored); },
  draftAuthoringFormFromText: async (...args: any[]) => { calls.push({ name: "describe", args: clone(args) });
    if (describeDelay) await describeDelay; if (describeError) throw describeError; return clone(describeResult); },
  createAuthoringWorkspace: async (...args: any[]) => {
    calls.push({ name: "create-workspace", args });
    // The server returns the whole draft with its workspace, as create_workspace does.
    return { ...draft(args[2]), form_draft_id: "new-workspace",
      workspace: { adapter_key: args[1], workspace_revision: 0, materials: {}, shape: null, attempts: [], current: null } };
  },
  createAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "create", args: clone(args) });
    if (args[0].form.authoring_questions && args[0].authoring_flow !== 'questions_v1')
      throw new api.ApiRequestError(422, 'questionnaire_flow_required');
    if (args[0].form.authoring_questions && recordCreateError) throw recordCreateError;
    if (args[0].form.authoring_questions && recordCreateDelay) return recordCreateDelay();
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    stored = draft(serverForm(args[0].form)); return clone(stored);
  },
  adoptRecordQuestionnaire: async (id: string, revision: number) => {
    calls.push({name: 'adopt-record', args: [id, revision]});
    if (recordAdoptDelay) await recordAdoptDelay;
    if (recordAdoptError) throw recordAdoptError;
    const source = stored.form;
    if (!recordAdoptApplicable || source.mode === 'workflow' || source.creation_intent?.kind !== 'checking' || !source.authoring_entry?.original_text) {
      throw new api.ApiRequestError(422, 'record_questionnaire_adoption_not_applicable');
    }
    assert.equal(id, stored.form_draft_id);
    assert.equal(revision, stored.revision);
    stored = {...stored, revision: revision + 1, authoring_flow: 'questions_v1', form: {...emptyForm, name: source.name,
      assets: source.assets, basis_file_ids: source.basis_file_ids, processing: 'encounter',
      authoring_questions: {schema_version: 'authoring_questions/v3', original_requirement: source.authoring_entry.original_text}},
      questionnaire: {record_core_defaults: true} as AuthoringFormDraft['questionnaire']};
    if (recordAdoptResponseLost) throw new TypeError('synthetic lost connection after commit');
    return clone(stored);
  },
  updateAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "update", args: clone(args) });
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    if (args[1].preview_run_id) { stored.generation = { ...stored.generation!, preview_run_id: args[1].preview_run_id }; return clone(stored); }
    const form = clone(serverForm(args[1].form));
    if (batchAutosaveChecksConfirmation && form.mode === 'workflow' && form.batch_plan && form.authoring_entry &&
        form.batch_plan.confirmed_original_text !== form.authoring_entry.original_text) {
      form.batch_plan.confirmed = false;
    }
    stored = { ...stored, revision: stored.revision + 1, form, generation: undefined,
      ...(writingSourceOptions ? {writing_source_options: form.creation_intent?.kind === 'writing' ? writingSourceOptions : undefined} : {}) }; return clone(stored);
  },
  getAuthoringForm: async (...args: any[]) => { calls.push({ name: "get", args }); if (loadError) throw loadError; return clone(stored); },
  reopenAuthoringForm: async (...args: any[]) => { calls.push({ name: 'reopen', args: clone(args) }); if (loadError) throw loadError; return clone(stored); },
  prepareAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "prepare", args: clone(args) });
    if (delayedPrepare) return delayedPrepare();
    return clone(prepareResult || prepared());
  },
  generateAuthoringForm: async (...args: any[]) => { calls.push({ name: "generate", args: clone(args) }); if (generateDelay) await generateDelay(); if (generationFailure) throw generationFailure;
    const result = { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit",
      ...(stored.form.mode !== "workflow" && stored.form.processing === "document" ? {
        document_batch_entry: { skill_id: "sections", version_id: "sections-v1", editor_kind: "workflow", editor_url: "/skill-studio/flow/sections?version=sections-v1" },
      } : {}) };
    stored.generation = { ...prepared(), apply_result: result }; return result;
  },
  getEncounterTrialReadiness: async () => ({ run_id: 'preview-one', trial_valid: true, approved: encounterApproved,
    approval: encounterApprovalRun ? { run_id: encounterApprovalRun } : null,
    can_approve: trialRole === 'admin', reason: null, message_zh: null, publish_reason: 'encounter_trial_run_required', publish_message_zh: '等待管理员核对批准。' }),
  approveEncounterTrial: async (...args: any[]) => { calls.push({name:'approve-record', args}); encounterApproved = true; },
  getCapabilityEditor: async (skillId: string, versionId: string) => {
    await editorProbe;
    return { editor_kind: "form", editor_url: `/skill-studio/create?skill_id=${skillId}&version_id=${versionId}` };
  },
  getSkillDetail: async () => { if (professionalReadFailure) throw new Error("unavailable"); return { skill_id: "skill-one", visibility_scope: "user" }; },
  getDecisionPublishGate: async () => ({ ready: true, items: [] }),
  listSkillVersions: async () => versionPublished || savedFocusLabel !== undefined || savedDecisionFields.length ? [{ skill_version_id: "version-one", is_published: versionPublished,
    input_schema: { fields: [{ key: "focus_scope", label: savedFocusLabel, type: "textarea" }, ...savedDecisionFields] } }] : [],
  downloadChatArtifact: async (...args: any[]) => { calls.push({ name: "artifact", args }); },
  getSavedVersionPreview: async (...args: any[]) => { calls.push({ name: "preview", args }); if (previewFailure) throw previewFailure; return clone(previewsById[args[0]] ?? preview); },
  getLibraryFileTextPreview: async (id: string) => ({ file_id: id, original_name: "样例.md", content: "期望的样例正文", truncated: false }),
  cancelSavedVersionPreview: async () => { preview = { ...preview, status: "cancelled", cancel_requested_at: "today" }; return {}; },
  publishSkillVersion: async (...args: any[]) => { calls.push({ name: "publish", args }); if (publishFailure) throw publishFailure;
    if (publishDelay) return publishDelay(); return { status: "published", ...(batchMissing ? {record_batch_entry:null,record_batch_message:'批量草稿暂未生成：暂时无法解析已发布的单份能力依赖，可在能力详情点「生成批量草稿」重试'}
      : stored.form.mode !== "workflow" && stored.form.processing === "encounter" ? {record_batch_entry:{skill_id:"batch",version_id:"batch-v1",editor_url:"/skill-studio/flow/batch?version=batch-v1"}} : {}) };
  },
  createRecordBatchDraft: async (...args: any[]) => { calls.push({ name: 'batch-retry', args }); return {record_batch_entry:{skill_id:'batch',version_id:'batch-v1',editor_url:'/skill-studio/flow/batch?version=batch-v1'}}; },
  getBatchCheckReadiness: async () => ({ready: false}),
  listAuthoringForms: async (...args: any[]) => { calls.push({ name: "list", args }); return { items: [{ ...stored, name: stored.form.name, processing: stored.form.mode === "workflow" ? undefined : stored.form.processing }], total: 1, page: 1, page_size: 10 }; },
  getLibraryFile: async (id: string) => {
    if (id === "guide" && !guideAccess) throw new Error("file access revoked");
    return file(id, id === "uploaded" ? "sample.md" : id === "binary" ? "报告.xlsx" : id === "guide" ? "指南.pdf" : `${id}.md`);
  },
  uploadChatFiles: async (...args: any[]) => { calls.push({ name: "chat-upload", args }); return [{ file_id: "uploaded", is_ready: chatUploadReady }]; },
  uploadLibraryFiles: async (...args: any[]) => { calls.push({ name: "upload", args }); return {
    files: [{ file_id: "uploaded", original_name: "sample.md" }], skipped: [], failed: [], summary: {},
  }; },
});
let professionalReadFailure = false;
let creationAvailability: boolean | "error" = false;
let availabilityDelay: Promise<{ available: boolean }> | null = null;
let trialRole = "admin";
let encounterApproved = false;
let encounterApprovalRun: string | undefined;
const authoringAuth = () => ({ loading: false, user: { role: trialRole, access_profile: "standard" } });
mock("@/lib/auth-context", { useAuth: authoringAuth, useOptionalAuth: authoringAuth });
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
const { ReviewStep } = require("./ReviewStep") as typeof import("./ReviewStep");
const { AssetRoleDialog } = require("./AssetRoleDialog") as typeof import("./AssetRoleDialog");
// Flushes promise chains (save → look → prepare) and zero-delay reads; fake timers leave setImmediate real.
async function settle() {
  await React.act(async () => { for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve)); });
  // NWSAPI in jsdom 26 misparses utility-class ancestors of CSS :has(). The
  // shared Light rule only styles checkbox choices, absent on writing pages;
  // their real CSS and layout are checked in the browser replay.
  if(document.querySelector('[data-testid="writing-workspace"]'))for(const sheet of Array.from(document.styleSheets)){
    for(let i=sheet.cssRules.length-1;i>=0;i--)if(sheet.cssRules[i].cssText.includes(':has('))sheet.deleteRule(i);
  }
}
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
async function openNew() {
  // This suite covers the preserved workflow-child/legacy form path. B1's
  // root creation path has its own zero-assistant DOM suite.
  window.history.replaceState(null, "", "/skill-studio/create?workflow_context=legacy-child-entry");
  render(<FormPage />); await settle();
}
/** A new ability past the first screen: step ① (what kind of job, basis), nothing saved yet. */
async function openStepOne() { await openNew(); await click("自己填写"); }
/** A saved draft (workflow drafts keep their own page), or a new ability on step ② with nothing written. */
async function mount(saved = false) {
  if (!saved) { await openStepOne(); await click("下一步：核对做法"); return; }
  window.history.replaceState(null, "", "/skill-studio/create?draft_id=draft-one");
  render(<FormPage />); await settle();
}
/** A saved workflow-child draft: the only old-form place that still offers every processing choice. */
async function mountChild() {
  window.history.replaceState(null, "", "/skill-studio/create?draft_id=draft-one&workflow_context=legacy-child-entry");
  render(<FormPage />); await settle();
}
// Workflow forms keep the seven-field layout with one textarea per section.
function input(key: string) { return document.getElementById(`form-${key}`) as HTMLTextAreaElement; }
function edit(key: string, value: string) { fireEvent.change(input(key), { target: { value } }); }
function button(label: string) { return screen.getByRole("button", { name: label }); }
async function click(label: string) { fireEvent.click(button(label)); await settle(); }
async function startTrial() {
  const text = screen.queryByLabelText("本次输入文字") as HTMLTextAreaElement | null;
  if (text && !text.value) fireEvent.change(text, { target: { value: "处方正文" } });
  await click("开始试跑");
}
// ---- The ability page: ① 说需求 ② 核对做法 ③ 看结果样子 ④ 试一试并发布 ----
function steps() { return within(screen.getByRole("navigation", { name: "创建步骤", hidden: true })).getAllByRole("button", { hidden: true }); }
function stepLabels() { return steps().map(item => item.textContent); }
function currentStep() { return steps().findIndex(item => item.getAttribute("aria-current") === "step") + 1; }
function openGeneratedContent() {
  const summary = screen.getByText("查看平台生成的内容");
  (summary.closest("details") as HTMLDetailsElement).open = true;
}
async function goStep(n: number) { fireEvent.click(steps()[n - 1]); await settle(); }
function reviewStep() { return within(screen.getByTestId("review-step")); }
function reviewText() { return screen.getByTestId("review-step").textContent || ""; }
const sectionLabel = (key: string) => sections.find(s => s.key === key)!.title.split(" · ")[0];
/** ② shows the author's own words, one block per written section. */
function doc() { return within(screen.getByLabelText("你的描述")); }
function sectionBlock(key: string) {
  return doc().queryAllByRole("heading", { level: 3 }).find(h => h.textContent === sectionLabel(key))?.closest("section") as HTMLElement | undefined;
}
/** The section's raw text as ② holds it (the open editor, or the shown text without the suggestion numbers). */
function sectionText(key: string) {
  const box = document.getElementById(`doc-${key}`) as HTMLTextAreaElement | null;
  if (box) return box.value;
  const block = sectionBlock(key);
  if (!block) return "";
  const text = block.querySelector("p")!.cloneNode(true) as HTMLElement;
  text.querySelectorAll("sup").forEach(item => item.remove());
  return text.textContent;
}
/** Edits a section in ② the way an author does: open it (改这一段, or its name under 还没写的) and type. */
async function editSection(key: string, value: string) {
  let box = document.getElementById(`doc-${key}`) as HTMLTextAreaElement | null;
  if (!box) {
    const block = sectionBlock(key);
    fireEvent.click(block ? within(block).getByRole("button", { name: "改这一段" }) : doc().getByRole("button", { name: sectionLabel(key) }));
    await settle(); box = document.getElementById(`doc-${key}`) as HTMLTextAreaElement;
  }
  fireEvent.change(box, { target: { value } }); await settle();
}
/** The trial rounds read each run's saved record on a zero-delay timer (real timers only). */
async function readRuns() { await React.act(async () => { await new Promise(resolve => setTimeout(resolve, 5)); }); await settle(); }
function suggestion(no: number) { return within(screen.getByRole("article", { name: `第 ${no} 条建议` })); }
function checklist() {
  return Array.from(screen.getByRole("region", { name: "发布前" }).querySelectorAll("p")).map(item => item.textContent);
}
const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
afterEach(() => {
  recordCreateError = null; recordCreateDelay = null; recordAdoptError = null; recordAdoptDelay = null;
  recordAdoptResponseLost = false; recordAdoptApplicable = true; writingServerNotes = null;
  writingSourceOptions = undefined;
  creationAvailability = false; availabilityDelay = null;
  savedFocusLabel = undefined; savedDecisionFields = [];
  sourceOperations = []; sourceFailure = false; sourceRecordNote = ""; capabilityStale = false; encounterApproved = false; encounterApprovalRun = undefined; batchMissing = false;
  cleanup(); canonicalFixture = null; describeResult = null; describeError = null; describeDelay = null; professionalReadFailure = false; trialRole = "admin"; calls.length = 0; stored = draft(); analysisResult = null; targetFailure = null; analysisDelay = null; beginDelay = null; refreshFailure = null; generationFailure = null; generateDelay = null; scrollTargets = []; saveError = null; loadError = null; delayedSave = null;
  normalizeServer = false; delayedPrepare = null; prepareResult = null; checksHash = "checks-hash"; preview = trial(); previewsById = {}; publishFailure = null; previewFailure = null; publishDelay = null; versionPublished = false; editorProbe = null; batchAutosaveChecksConfirmation = false; guideAccess = true; chatUploadReady = true; dom.window.confirm = () => true;
  reviewResult = null; proposalResult = null; diagnosisResult = null; roundsGate = null; looks = 0; assigned = []; window.sessionStorage.clear();
  nodeMock.timers.reset();
});

// A complete new ability whose result shape is already confirmed (step ③), so it may be generated.
function fullForm(extra: Partial<AbilityAuthoringFormInput> = {}): AbilityAuthoringFormInput {
  return shaped({ ...emptyForm, name: "我的能力", purpose: "用途", input: "输入", output: "输出", ...extra });
}
/** A complete ability with ② understood and ③ confirmed, generated from ④ the way the author does it. */
async function generate(extra: Partial<AbilityAuthoringFormInput> = {}) {
  stored = draft(fullForm(extra)); stored.assist = { understanding: { hash: checksHash, at: "earlier", revision: 0 } };
  await mount(true); await goStep(4); await click("生成试跑版本");
}

test("workflow draft opens cards and cannot enter ability trial or publication", async () => {
  const { processing, record_variant, ...common } = emptyForm;
  stored.form = { ...common, mode: "workflow", cards: { schema_version: "workflow_cards/v1", form_revision: 0,
    start_fields: [], steps: [], output_fields: [] } };
  stored.generation = { ...prepared(), apply_result: { skill_id: "workflow-one", version_id: "workflow-version", editor_url: "/skills/workflow-one/edit" }, preview_run_id: "workflow-trial" };
  await mount(true);
  assert.ok(screen.getByText("流程设计概要"));
  assert.ok(button("打开已保存版本"));
  assert.equal((button("保存草稿") as HTMLButtonElement).disabled, true);
  assert.equal(!!screen.queryByRole("button", { name: "开始试跑" }), false);
  assert.equal(!!screen.queryByRole("button", { name: "发布" }), false);
  assert.equal(calls.some(call => ["update", "generate", "publish"].includes(call.name)), false);
});
test('existing version reopens exact form and a revision generates on that same draft, not a new one', async () => {
  stored = draft(fullForm({ name: '原能力', purpose: '原用途', input: '原输入', output: '原输出', notes: '版本原文' }));
  stored.last_applied_generation = { ...prepared(), apply_result: { skill_id: 'skill-one', version_id: 'published-version', editor_url: '/skills/skill-one/edit' } };
  window.history.replaceState(null, '', '/skill-studio/create?skill_id=skill-one&version_id=published-version');
  render(<FormPage />); await settle();
  assert.equal(calls.find(c => c.name === 'reopen')!.args[0].version_id, 'published-version');
  assert.ok(screen.getByRole('heading', { name: '编辑能力' }));
  assert.ok(screen.getByText(/生成会创建新版本/));
  // The version's own generation matches its text, so it opens on ④.
  assert.equal(currentStep(), 4);
  await goStep(2); assert.equal(sectionText('notes'), '版本原文');
  await editSection('notes', '新的原文'); await goStep(4); await click('生成试跑版本');
  assert.equal(calls.some(c => c.name === 'create'), false);
  assert.equal(calls.find(c => c.name === 'update')!.args[1].form.notes, '新的原文');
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
    // An imported skill keeps its one-box page: no four steps.
    assert.ok(screen.getByRole('navigation', {name:'创建步骤'}));
    assert.equal(document.querySelectorAll('textarea').length, 1);
    assert.equal(input('body').value, '# 标题\n\n原正文\n');
    for (const section of sections) assert.equal(input(section.key), null);
    assert.equal(!!screen.queryByRole('radiogroup', { name: '处理什么' }), false);
    assert.equal(!!screen.queryByRole('tab', { name: '流程 · 串几个步骤' }), false);
    assert.equal((document.getElementById('ability-name') as HTMLInputElement).readOnly, true);
    assert.equal(!!screen.queryByRole('button', { name: '选择依据资料' }), false);
    assert.ok(screen.getByText('依据资料沿用原技能的绑定，这里不能修改。'));
    assert.equal(!!screen.queryByRole('button', { name: /移除依据/ }), false);
    assert.equal(!!screen.queryByRole('button', { name: '要处理的材料' }), runtime_mode === 'deep_agent');
    assert.equal(/[A-Za-z_]{4,}/.test(screen.getByText(/这是导入的技能/).textContent || ''), false);
    if (runtime_mode === 'deep_agent') { fireEvent.click(screen.getByText('高级')); await settle(); await click('从新版本删除 run.py'); }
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

test('the reference step omits the counts when both scopes are empty', async () => {
  stored = draft({ ...emptyForm, purpose: '用途', input: '输入', output: '输出' });
  stored.reference_scope = { current: [], added_file_ids: [], removed_file_ids: [], pending: false, baseline_version_id: null };
  await mount(true); await goStep(1);
  assert.equal(screen.queryByText(/当前正式依据 0 份；草稿依据 0 份/), null);
});

test('C1 shows actual formal basis and preserves a draft removal across reloads', async () => {
  stored = draft({ ...emptyForm, purpose: '用途', input: '输入', output: '输出', basis_file_ids: ['guide'] });
  stored.reference_scope = {current:[{doc_id:'formal-guide',file_id:'guide',status:'可用'},
    {doc_id:'legacy-without-file',file_id:null,status:'无文件映射，不能编辑'}],
    added_file_ids:[],removed_file_ids:[],pending:false,baseline_version_id:'released'};
  await mount(true); await goStep(1);
  assert.ok(screen.getByText('当前正式依据 2 份；草稿依据 1 份。'));
  assert.ok(screen.getByText("依据资料：找不到原文件，暂时无法更改"));
  assert.equal(screen.queryByText(/待发布：/), null);
  fireEvent.click(screen.getByRole('button',{name:/移除依据/})); await settle();
  assert.ok(screen.getByText('待发布：新增 0 份，移除 1 份。试跑先用草稿资料。'));
  await React.act(async()=>{await new Promise(resolve=>setTimeout(resolve,1700));});
  assert.deepEqual(stored.form.basis_file_ids,[]);
  await React.act(async()=>cleanup()); await mount(true); await goStep(1);
  assert.equal(screen.queryByRole('button',{name:/移除依据/}),null);
  assert.ok(screen.getByText('待发布：新增 0 份，移除 1 份。试跑先用草稿资料。'));
});

test('preserved tool runtime can edit its draft reference membership', async () => {
  stored = draft({...emptyForm,name:'导入能力',body:'原正文',basis_file_ids:['guide']});
  stored.preserved_runtime = {runtime_mode:'deep_agent',reference_editable:true,files:[]};
  stored.reference_scope = {current:[{doc_id:'guide-doc',file_id:'guide',status:'资料不可用：已停用'}],
    added_file_ids:[],removed_file_ids:[],pending:false,baseline_version_id:'published'};
  window.history.replaceState(null,'','/skill-studio/create?skill_id=skill-one&version_id=imported-version');
  render(<FormPage/>); await settle();
  assert.ok(screen.getByRole('button',{name:'选择依据资料'}));
  assert.ok(screen.getByText(/资料不可用：已停用/));
  fireEvent.click(screen.getByRole('button',{name:/移除依据/})); await settle();
  await click('保存草稿'); assert.deepEqual(stored.form.basis_file_ids,[]);
  assert.equal(calls.some(c=>c.name==='publish'),false);
});
test('failed version recovery blocks writes and retries the same reopen request', async () => {
  loadError = new api.ApiRequestError(404, 'missing');
  window.history.replaceState(null, '', '/skill-studio/create?skill_id=skill-one&version_id=version-old');
  render(<FormPage />); await settle();
  assert.ok(screen.getByRole('alert'));
  assert.equal(screen.queryAllByRole('radio').length, 0, 'unread provenance must not mount any legacy editor effects');
  assert.equal(calls.some(c => c.name === 'create' || c.name === 'update'), false);
  const request = calls.find(c => c.name === 'reopen')!.args[0]; loadError = null;
  await click('重新加载填写内容');
  assert.deepEqual(calls.filter(c => c.name === 'reopen')[1].args[0], request);
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'), 'draft-one');
  assert.equal(currentStep(), 2);
});

test("unrestorable version offers a next step without reopening or starting a draft automatically", async () => {
  loadError = new api.ApiRequestError(409, "source unavailable", "form_version_source_unavailable");
  window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=version-old");
  render(<FormPage />); await settle();
  const error = within(screen.getByRole("alert"));
  assert.ok(error.getByText("这个版本的填写原稿无法恢复。"));
  assert.equal(error.getByRole("link", { name: "新建能力" }).getAttribute("href"), "/skill-studio/create");
  assert.equal(error.queryByRole("link", { name: "从当前发布版重新编辑" }), null);
  assert.equal(calls.filter(call => call.name === "reopen").length, 1);
  assert.equal(calls.some(call => call.name === "create" || call.name === "update"), false);
});

test("unrestorable draft keeps the new ability option stable while finding a published version", async () => {
  loadError = new api.ApiRequestError(409, "source unavailable", "form_version_source_unavailable");
  versionPublished = true;
  let finishProbe = () => {};
  editorProbe = new Promise<void>(resolve => { finishProbe = resolve; });
  window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=version-old");
  const view = render(<FormPage />); await settle();
  const create = screen.getByRole("link", { name: "新建能力" });
  const style = create.className;
  assert.equal(screen.queryByRole("link", { name: "从当前发布版重新编辑" }), null);
  await React.act(async () => finishProbe());
  const recovery = screen.getByRole("link", { name: "从当前发布版重新编辑" });
  assert.equal(recovery.getAttribute("href"), "/skill-studio/create?skill_id=skill-one&version_id=version-one");
  assert.equal(screen.getByRole("link", { name: "新建能力" }).className, style);
  assert.equal(calls.filter(call => call.name === "reopen").length, 1);

  editorProbe = new Promise<void>(resolve => { finishProbe = resolve; });
  window.history.replaceState(null, "", "/skill-studio/create?skill_id=another-skill&version_id=version-other");
  await React.act(async () => view.rerender(<FormPage />));
  assert.equal(screen.queryByRole("link", { name: "从当前发布版重新编辑" }), null);
  await React.act(async () => finishProbe());
  assert.equal(screen.getByRole("link", { name: "从当前发布版重新编辑" }).getAttribute("href"),
    "/skill-studio/create?skill_id=another-skill&version_id=version-one");
});

test("reopening a content-managed version shows the shared editing notice", async () => {
  loadError = new api.ApiRequestError(409, "content_release_managed", "content_release_managed");
  window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=version-old");
  render(<FormPage />); await settle();
  assert.ok(within(screen.getByRole("alert")).getByText("这个能力由「内容发布」统一管理。请在最初创建它的平台修改，再发布新版。"));
  assert.equal(calls.filter(call => call.name === "reopen").length, 1);
  assert.equal(calls.some(call => call.name === "create" || call.name === "update"), false);
});

test("seven raw sections round-trip exactly through step ② and reopen unchanged", async () => {
  fakeTimers();
  await mount();
  const raw = "  原文\n\n```python\n  x = 1\n```\n  ";
  for (const section of sections) await editSection(section.key, raw + section.key);
  await advance(1600);
  assert.equal(calls.filter(call => call.name === "create").length, 1);
  const sent = calls.find(call => call.name === "create")!.args[0].form;
  for (const section of sections) assert.equal(sent[section.key], raw + section.key);
  cleanup(); await mount(true);
  assert.equal(currentStep(), 2);
  for (const section of sections) assert.equal(sectionText(section.key), raw + section.key);
});
test("step ④ names the required sections still missing and generates only once they are written", async () => {
  stored = draft(shaped({ ...emptyForm, checks: "只写了检查项", output: "输出" })); await mount(true); await goStep(4);
  assert.ok(screen.getByText("还缺：用途 · 什么时候用、输入说明，回 ② 补上。"));
  assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, true);
  await goStep(2); await editSection("purpose", "用途"); await editSection("input", "输入"); await goStep(4);
  assert.equal(!!screen.queryByText(/还缺：/), false);
  assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, false);
});
test("restored CRLF is sent unchanged when another section changes", async () => {
  fakeTimers();
  const original = "  原文\r\n\r\n```\r\n x\r\n```\r\n ";
  stored = draft({ ...emptyForm, purpose: original });
  await mount(true); await editSection("input", "输入"); await advance(1600);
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
test("the ability steps offer no per-section writing examples (kept on the workflow form only)", async () => {
  stored = draft({ ...emptyForm, purpose: "用途", checks: "检查" }); await mount(true);
  assert.equal(!!screen.queryByRole("button", { name: /看例子/ }), false);
  await goStep(1); assert.equal(!!screen.queryByRole("button", { name: /看例子/ }), false);
  cleanup(); stored = draft(emptyWorkflowForm()); await mount(true);
  assert.ok(screen.getByRole("button", { name: "用途 · 什么时候用看例子" }));
});
test("processing switch on ① drops the prepared checklist; ② asks to confirm the platform's understanding again", async () => {
  fakeTimers();
  stored = draft({ ...emptyForm, processing: "table", checks: "核对重复用药" }); await mountChild();
  assert.match(reviewText(), /查哪几方面　已整理/);
  assert.ok(reviewStep().getByText("查看完整检查要求"));
  await click("理解对了"); assert.ok(reviewStep().getByText("你确认过了"));
  await goStep(1); fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  await goStep(2);
  assert.equal(reviewStep().queryByText("你确认过了"), null);
  assert.match(reviewText(), /正在整理检查项…/);
  // The server organizes the checklist for the new kind of job and names it with a new hash.
  checksHash = "checks-hash-material";
  await advance(1600);
  assert.equal(calls.find(call => call.name === "update")!.args[1].form.processing, "material");
  assert.match(reviewText(), /查哪几方面　已整理/);
  assert.ok(reviewStep().getByText("查看完整检查要求"));
  assert.equal(reviewStep().queryByText("你确认过了"), null);
  assert.equal((button("理解对了") as HTMLButtonElement).disabled, false);
});
test("remaining processing choices persist and the retired table, section and single-file choices are absent", async () => {
  fakeTimers();
  await mount(true); await goStep(1);
  assert.equal(screen.queryByRole("radio", { name: /表格逐行或分组/ }), null);
  assert.equal(screen.queryByRole("radio", { name: /按文档逐段整理/ }), null);
  assert.equal(screen.queryByRole("radio", { name: /一份材料/ }), null);
  fireEvent.click(screen.getByRole("radio", { name: /一次住院病历/ })); await advance(1600);
  assert.deepEqual(calls.filter(call => call.name === "update").map(call => call.args[1].form.processing), ["encounter"]);
  assert.equal(currentStep(), 1);
  fireEvent.keyDown(screen.getByRole("radio", { name: /一次住院病历/ }), { key: "ArrowRight" }); await settle();
  assert.equal(screen.getByRole("radio", { name: /一次住院病历/ }).getAttribute("aria-checked"), "true");
});
test("a rule package or a draft waiting for one keeps its single-file choice", async () => {
  stored = draft({ ...emptyForm, purpose: "用途" });
  stored.assist = { decision_package_wait: { revision: 0, at: '2026-11-30T00:00:00Z', stale: false, downloaded: true } };
  await mount(true); await goStep(1);
  assert.equal(screen.getByRole("radio", { name: /一份材料/ }).getAttribute("aria-checked"), "true");
});
test("internal revalidation notice stays hidden from a member and does not block generating the record trial version", async () => {
  capabilityStale = true; trialRole = "member";
  await generate({ processing: "encounter" });
  assert.equal(!!screen.queryByText("程序更新后，这项能力还没有重新测试，请管理员安排验证。"), false);
  assert.ok(screen.getByTestId("authoring-trial"));
  assert.ok(calls.some(call => call.name === "generate"));
});
test("only record skills offer an optional name for the extra input and save the author's choice", async () => {
  fakeTimers(); await mountChild(); await goStep(1);
  const label = "运行时的补充说明怎么称呼（选填）";
  assert.equal(!!screen.queryByLabelText(label), false);
  fireEvent.click(screen.getByRole("radio", { name: /一次住院病历/ })); await settle();
  const control = screen.getByLabelText(label) as HTMLInputElement;
  assert.equal(control.tagName, "INPUT"); assert.equal(control.value, "");
  fireEvent.change(control, { target: { value: "医保疑点" } }); await advance(1600);
  assert.equal(calls.filter(call => call.name === "update").at(-1)!.args[1].form.focus_scope_label, "医保疑点");
  fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  assert.equal(!!screen.queryByLabelText(label), false);
});
test("six asset roles restore on ④ with the correct planned paths, without declaring binary materialized", async () => {
  stored = draft({ ...emptyForm, assets: assetRoles.map(role => ({ file_id: role.key, role: role.key })) }); await mount(true); await goStep(4);
  for (const role of assetRoles) assert.ok(screen.getAllByText(new RegExp(escapeRegExp(assetPath(role.key, `${role.key}.md`)))).length > 0);
  cleanup(); stored.form.assets.push({ file_id: "binary", role: "template" });
  prepareResult = { ...prepared(), external_assets: [{ file_id: "binary", role: "template", name: "报告.xlsx", status: "library_only", message: "保存在文件库，尚未进入目录" }] };
  await mount(true); await goStep(4);
  assert.ok(screen.getAllByText("保存在文件库，尚未进入目录").length > 0);
  assert.equal(!!screen.queryByRole("button", { name: "assets/templates/报告.xlsx" }), false);
});
test("upload on ④ goes through library then explicit role confirmation before saving", async () => {
  fakeTimers();
  await mount(true); await goStep(4);
  fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["text"], "sample.md")] } }); await settle();
  assert.ok(screen.getByText("核对这批文件")); assert.equal(calls.filter(call => call.name === "update").length, 0);
  await click("确认用途"); await advance(1600);
  assert.deepEqual(calls.find(call => call.name === "update")!.args[1].form.assets, [{ file_id: "uploaded", role: "input_sample" }]);
  assert.equal(calls.find(call => call.name === "upload")!.args[0].library_category, "my_files");
  assert.equal(calls.find(call => call.name === "upload")!.args[0].upload_origin, "authoring_form");
});
test("asset role dialog keeps six roles editable and explains them without directory paths", async () => {
  let selected: unknown;
  render(<AssetRoleDialog files={[{ file_id: "one", original_name: "file.md" }]} onClose={() => undefined} onConfirm={value => { selected = value; }} />);
  for (const role of assetRoles) {
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" }); await settle();
    fireEvent.click(screen.getByRole("option", { name: role.title })); await settle();
    assert.ok(screen.getAllByText(role.hint).length);
    assert.equal(document.body.textContent?.includes(assetPath(role.key, "file.md")), false);
  }
  await click("确认用途"); assert.deepEqual(selected, [{ file_id: "one", role: "readme" }]);
});
test("basis picker is restricted to reference documents and selected IDs persist separately", async () => {
  fakeTimers();
  await mount(true); await goStep(1); await click("选择依据资料"); assert.equal(pickerProps.referenceDocumentsOnly, true);
  // Same server predicate as resource binding: files that prepare would refuse are never offered.
  assert.equal(pickerProps.authoringBindableOnly, true);
  await click("选定指南"); await advance(1600);
  assert.deepEqual(calls.find(call => call.name === "update")!.args[1].form.basis_file_ids, ["guide"]);
  assert.deepEqual(stored.form.assets, []); assert.ok(screen.getByText("指南.pdf"));
  cleanup(); await mount(true);
  // ② names the chosen document and opens the same restricted picker.
  const materials = within(screen.getByRole("region", { name: "随附文件" }));
  assert.ok(materials.getByText("指南.pdf"));
  fireEvent.click(materials.getByRole("button", { name: /查原文、标出处/ })); await settle();
  assert.equal(pickerProps.open, true); assert.equal(pickerProps.referenceDocumentsOnly, true);
  await click("选定指南");
  await goStep(1); await click("移除依据 指南.pdf"); await advance(1600); assert.deepEqual(stored.form.basis_file_ids, []);
});
test("step ② keeps the required document picker distinct from a reference attachment", async () => {
  fakeTimers();
  stored = draft(fullForm({ processing: "document" }));
  await mount(true); await goStep(2);
  const materials = within(screen.getByRole("region", { name: "随附文件" }));
  const required = within(screen.getByRole("region", { name: "要整理的文档" }));
  assert.ok(required.getByText("要整理的文档（必选）"));
  assert.ok(required.getByText("请先选择要整理的文档。"));
  assert.equal(materials.queryByRole("button", { name: "选择要整理的文档" }), null);
  fireEvent.click(materials.getByRole("button", { name: /只附上供阅读/ }));
  fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["text"], "sample.md")] } });
  await settle(); await click("确认用途"); await advance(1600);
  assert.deepEqual(stored.form.assets, [{ file_id: "uploaded", role: "reference" }]);
  assert.deepEqual(stored.form.basis_file_ids, []);
  assert.ok(required.getByText("请先选择要整理的文档。"));
  fireEvent.click(required.getByRole("button", { name: "选择要整理的文档" })); await settle();
  assert.equal(pickerProps.referenceDocumentsOnly, true);
  await click("选定指南"); await advance(1600);
  assert.deepEqual(stored.form.basis_file_ids, ["guide"]);
  assert.deepEqual(stored.form.assets, [{ file_id: "uploaded", role: "reference" }]);
  assert.equal(required.queryByText("请先选择要整理的文档。"), null);
});
test("partial form autosaves with a stable draft ID and later saves use the latest revision", async () => {
  fakeTimers();
  await mount(); await editSection("purpose", "暂时只填用途");
  await advance(1650);
  assert.equal(calls.filter(call => call.name === "create").length, 1);
  assert.equal(new URL(window.location.href).searchParams.get("draft_id"), "draft-one");
  await editSection("notes", "补充"); await advance(1650);
  assert.equal(calls.find(call => call.name === "update")!.args[1].expected_revision, 0); assert.equal(stored.form.input, "");
  assert.equal(stored.form.notes, "补充");
});
test("server-normalized form (mode added, other key order) is not a change and does not autosave in a loop", async () => {
  fakeTimers();
  normalizeServer = true;
  stored = draft(serverForm({ ...emptyForm, purpose: "已有用途" }) as any);
  await mount(true);
  assert.equal(reviewStep().queryByText("正在保存…"), null);
  await editSection("input", "新写的输入");
  await advance(1650);
  await advance(3400);
  assert.equal(calls.filter(call => call.name === "update").length, 1);
  assert.equal(reviewStep().queryByText("正在保存…"), null);
});
test("a failed autosave keeps the text and a later save reuses the same create request ID", async () => {
  fakeTimers();
  saveError = new Error("offline"); await mount(); await editSection("purpose", "不丢失"); await advance(1600);
  assert.equal(sectionText("purpose"), "不丢失"); assert.ok(screen.getByText("操作未完成，原文仍保留在本页，请稍后重试。"));
  saveError = null; await editSection("purpose", "不丢失。"); await advance(1600);
  const creates = calls.filter(call => call.name === "create"); assert.equal(creates.length, 2);
  assert.equal(creates[0].args[0].create_request_id, creates[1].args[0].create_request_id);
  assert.equal(new URL(window.location.href).searchParams.get("draft_id"), "draft-one");
  assert.equal(!!screen.queryByText("操作未完成，原文仍保留在本页，请稍后重试。"), false);
});
test("409 never overwrites local text; server reload requires the author's choice", async () => {
  fakeTimers();
  await mount(true); await editSection("purpose", "本页未保存原文"); saveError = new api.ApiRequestError(409, "conflict", "form_revision_conflict");
  await advance(1600);
  assert.ok(screen.getByText(/服务器中的这份填写内容已变化/));
  assert.equal(sectionText("purpose"), "本页未保存原文");
  // The unsaved words stay on the page to read and copy.
  await click("改好了"); assert.equal(sectionText("purpose"), "本页未保存原文");
  dom.window.confirm = () => false; await click("重新加载服务器内容"); assert.equal(sectionText("purpose"), "本页未保存原文");
  stored.form.purpose = "服务器内容"; dom.window.confirm = () => true; saveError = null;
  await click("重新加载服务器内容"); assert.equal(sectionText("purpose"), "服务器内容");
  assert.equal(calls.filter(call => call.name === "update").length, 1, "nothing is written while the conflict stands");
});
test("continue lists saved forms, restores the sections and the server's checklist, and asks to confirm again", async () => {
  stored = draft({ ...emptyForm, purpose: "之前保存的用途", checks: "检查" }); stored.generation = prepared();
  await openNew(); await click("继续填写"); assert.ok(screen.getByText(/这里只列出你本人/));
  fireEvent.click(screen.getByRole("button", { name: /未命名能力 · 一份材料/ })); await settle();
  assert.equal(currentStep(), 2);
  assert.equal(sectionText("purpose"), "之前保存的用途");
  assert.match(reviewText(), /查哪几方面　已整理/);
  assert.ok(reviewStep().getByText("查看完整检查要求"));
  assert.equal(reviewStep().queryByText("你确认过了"), null);
  assert.equal((button("理解对了") as HTMLButtonElement).disabled, false);
});
test("SKILL preview on ④ uses the server response only", async () => {
  stored = draft({ ...emptyForm, purpose: "原文" }); await mount(true); await goStep(4); await click("SKILL.md");
  assert.ok(screen.getByText("SERVER BODY 原文", { exact: false }));
  assert.equal(!!screen.queryByText(/runtime_mode/), false);
  assert.deepEqual(calls.filter(call => call.name === "prepare")[0].args, ["draft-one", { expected_revision: 0 }]);
});
test("late save keeps a choice made while the request was pending", async () => {
  fakeTimers();
  await mountChild(); await goStep(1);
  fireEvent.click(screen.getByRole("radio", { name: /一次住院病历/ })); await settle();
  let resolve!: (value: AuthoringFormDraft) => void;
  delayedSave = () => new Promise(done => { resolve = done; });
  await advance(1600);
  assert.equal(calls.filter(call => call.name === "update").length, 1);
  fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  await React.act(async () => { resolve({ ...draft({ ...emptyForm, processing: "encounter" }), revision: 1 }); }); await settle();
  assert.equal(screen.getByRole("radio", { name: /一份材料/ }).getAttribute("aria-checked"), "true");
  delayedSave = null; await advance(1600);
  assert.equal(calls.filter(call => call.name === "update").at(-1)!.args[1].form.processing, "material");
});
test("late prepare is discarded after a processing change", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "原文" });
  let resolve!: (value: AuthoringFormPrepared) => void;
  delayedPrepare = () => new Promise(done => { resolve = done; });
  // ② asks for the checklist as it opens; the answer is held back.
  await mountChild(); assert.equal(calls.filter(call => call.name === "prepare").length, 1);
  await goStep(1); fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  await React.act(async () => { resolve(prepared()); }); await settle();
  await goStep(4);
  assert.ok(screen.getByText("待服务器确认正文和文件落点。"));
});
test("failed initial restore cannot silently create a different draft", async () => {
  loadError = new api.ApiRequestError(404, "missing"); await mount(true);
  assert.ok(screen.getByRole("alert"));
  assert.equal(screen.queryAllByRole('radio').length, 0, 'unknown flow stays on the recovery screen');
  assert.equal(calls.some(c => ['prepare','review','propose'].includes(c.name)), false);
  loadError = null; await click("重新加载填写内容"); assert.equal(calls.filter(call => call.name === "create").length, 0);
  assert.equal(currentStep(), 2);
});
test("dirty form warns on close and cancelling internal navigation keeps raw text", async () => {
  await mount(); await editSection("purpose", "未保存原文");
  const before = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(before); assert.equal(before.defaultPrevented, true);
  const link = document.createElement("a"); link.href = "/skills"; document.body.appendChild(link);
  dom.window.confirm = () => false;
  const event = new MouseEvent("click", { bubbles: true, cancelable: true }); link.dispatchEvent(event);
  assert.equal(event.defaultPrevented, true); assert.equal(sectionText("purpose"), "未保存原文"); link.remove();
  const taskButton = document.createElement("button"); taskButton.setAttribute("aria-label", "新建任务"); document.body.appendChild(taskButton);
  const taskEvent = new MouseEvent("click", { bubbles: true, cancelable: true }); taskButton.dispatchEvent(taskEvent);
  assert.equal(taskEvent.defaultPrevented, true); taskButton.remove();
});

test("ability generation stays on ④ of the same page and exposes trial and publish", async () => {
  await generate();
  assert.equal(window.location.pathname, "/skill-studio/create");
  assert.equal(calls.some(c => c.name === 'navigate'), false);
  assert.equal(currentStep(), 4);
  assert.ok(screen.getByText("试跑与发布")); assert.ok(screen.getByRole("button", { name: "开始试跑" }));
  assert.equal(!!screen.queryByRole("button", { name: "生成试跑版本" }), false);
});
test("processing cards align left and resume identifies name, type and save time", async () => {
  stored = draft(fullForm({ processing: "table" })); await mount(true); await goStep(1);
  for (const card of screen.getAllByRole("radio")) { assert.ok(card.className.includes("justify-start")); assert.ok(card.firstElementChild?.className.includes("w-full")); }
  await click("继续填写"); assert.ok(screen.getByRole("button", { name: /我的能力 · 表格逐行或分组.*最近保存/ }));
});
test("confirmed asset landing paths are consistent before save and after resume and truncate filenames", async () => {
  fakeTimers();
  await mount(true); await goStep(4);
  fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["text"], "sample.md")] } }); await settle();
  await click("确认用途");
  const path = "assets/samples/input/sample.md";
  openGeneratedContent();
  const entry = screen.getByRole("button", { name: path });
  assert.ok(entry.querySelector("span")?.className.includes("truncate")); assert.equal(entry.querySelector("span")?.getAttribute("title"), path);
  await advance(1600); cleanup(); await mount(true); await goStep(4); openGeneratedContent();
  assert.ok(screen.getByRole("button", { name: path }));
  assert.equal(!!screen.queryByText("待确认的随附文件"), false);
});
test("generate uses confirmed hashes; trial sends real text and exact saved version then compares sample", async () => {
  await generate({ assets: [{ file_id: "sample", role: "input_sample" }, { file_id: "out", role: "output_sample" }] });
  assert.deepEqual(calls.find(c => c.name === "generate")!.args[1], { expected_revision: 0, prepared_hash: "server-hash", checks_review_hash: "checks-hash", review_mode: "organized" });
  fireEvent.change(screen.getByLabelText("本次输入文字"), { target: { value: "  真实正文\n " } }); await startTrial();
  assert.equal(runnerProps.skillId, "skill-one"); assert.equal(runnerProps.skillVersionId, "version-one");
  assert.equal(runnerProps.savedVersionPreview, true); assert.equal(runnerProps.hideControls, true);
  assert.deepEqual(runnerProps.inputs, { input: "  真实正文\n " }); assert.deepEqual(runnerProps.inputFiles, ["sample"]);
  const compare = within(screen.getByTestId("trial-compare"));
  assert.ok(compare.getByText("实际试跑答案")); assert.ok(compare.getByText("期望的样例正文"));
  assert.ok(screen.getByTestId("trial-compare").className.includes("lg:grid-cols-2"));
  assert.equal(!!screen.queryByRole("link", { name: "高级配置与试跑核对（专业编辑器）" }), false);
});
test("a material trial with no text and no file does not start", async () => {
  await generate(); await click("开始试跑");
  assert.ok(screen.getByText(/还没有试跑材料/)); assert.equal(runnerProps.autoRunToken, 0);
  assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
  assert.ok(screen.getByText(/PDF、Word \.docx、文本 \.txt\/\.md/));
});
test('trial renders rule user fields with labels and submits exact binding keys while blanks stay absent', async () => {
  savedDecisionFields = [
    { key: 'request.kind', label: '类别', description: '选择本次类别', type: 'select', decision_input: 'kind', options: [{ value: 'opt_1', label: '类别甲' }] },
    { key: 'flag', label: '是否存在', type: 'select', decision_input: 'flag', options: [{ value: 'true', label: '是' }, { value: 'false', label: '否' }] },
    { key: 'cost', label: '费用', type: 'number', decision_input: 'cost', step: 'any' },
    { key: 'time', label: '时刻', type: 'date', format: 'datetime-local', decision_input: 'time' },
    { key: 'unanswered', label: '未填写', type: 'select', decision_input: 'unanswered', options: [{ value: 'false', label: '否' }] },
  ];
  await generate();
  assert.ok(screen.getByLabelText('类别'));
  assert.ok(screen.getByText('选择本次类别'));
  assert.equal(screen.getByRole('option', { name: '类别甲' }).getAttribute('value'), 'opt_1');
  assert.equal((screen.getByLabelText('是否存在') as HTMLSelectElement).value, '');
  assert.equal(screen.getByLabelText('费用').getAttribute('type'), 'number');
  assert.equal(screen.getByLabelText('时刻').getAttribute('type'), 'datetime-local');
  for (const [label, value] of [['类别', 'opt_1'], ['是否存在', 'false'], ['费用', '0'], ['时刻', '2026-10-30T09:15']]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.change(screen.getByLabelText('本次输入文字'), { target: { value: '合成事实材料' } });
  await startTrial();
  assert.deepEqual(runnerProps.inputs, { input: '合成事实材料', 'request.kind': 'opt_1', flag: 'false', cost: '0', time: '2026-10-30T09:15' });
});
test("no sample renders only real results; binary output sample stays file preview and download", async () => {
  await generate(); await startTrial(); assert.equal(!!screen.queryByRole("region", { name: "输出样例" }), false);
  assert.ok(screen.getByTestId("run-result-renderer")); cleanup();
  await generate({ assets: [{ file_id: "binary", role: "output_sample" }] });
  assert.ok(screen.getAllByText("报告.xlsx", { selector: "p" }).length); assert.ok(button("预览样例")); assert.ok(button("下载样例"));
  assert.equal(!!screen.queryByText("期望的样例正文"), false);
});
test("table trial uses the current ordinary text result when no checker report is returned", async () => {
  await generate({ processing: "table", checks: "核对重复用药" });
  preview = trial({ output: "表格检查文字结果", output_object: null });
  await startTrial(); assert.ok(within(screen.getByTestId("trial-compare")).getByText("表格检查文字结果"));
});
test("table trial reads one object's text and never sends a file it would ignore", async () => {
  await generate({ processing: "table", assets: [{ file_id: "sample", role: "input_sample" }] });
  assert.equal(!!screen.queryByLabelText("输入样例文件"), false);
  assert.ok(screen.getByText(/整张 Excel\/CSV 请发布后用自动生成的“·表格批量”入口运行/));
  await click("开始试跑"); assert.ok(screen.getByText(/还没有试跑材料/));
  await startTrial(); assert.deepEqual(runnerProps.inputFiles, []);
});
test("every raw section, processing choice, assets and basis change expires the prior trial even after save", async () => {
  fakeTimers();
  for (const key of [...sections.map(s => s.key), "processing", "assets", "basis_files"]) {
    cleanup(); calls.length = 0; await generate(); await startTrial();
    if (key === "processing") { await goStep(1); fireEvent.click(screen.getByRole("radio", { name: /一次住院病历/ })); await settle(); }
    else if (key === "assets") {
      fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["x"], "sample.md")] } }); await settle(); await click("确认用途");
    } else if (key === "basis_files") { await goStep(1); await click("选择依据资料"); await click("选定指南"); }
    else { await goStep(2); await editSection(key, "改动后的内容"); }
    if (currentStep() !== 4) await goStep(4);
    const card = () => within(screen.getByTestId("authoring-trial"));
    assert.ok(card().getByText("草稿已过期，需重新生成后再试跑"), key); assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
    await advance(1600); assert.ok(calls.some(c => c.name === "update" && !c.args[1].preview_run_id), `${key} saved`);
    assert.ok(card().getByText("草稿已过期，需重新生成后再试跑"), key);
    // The dead, disabled start button is gone; the trial card offers the real next step instead.
    assert.equal(!!screen.queryByRole("button", { name: "开始试跑" }), false);
    assert.ok(card().getByRole("button", { name: "重新生成" }));
    // A changed output text drops the confirmed result shape: generating waits for ③ again.
    const reshape = key === "output";
    assert.equal(!!screen.queryByText(shapeAlert), reshape, key);
    assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, reshape, key);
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
  assert.equal(stored.form.mode !== "workflow" && stored.form.purpose, "用途");
  assert.equal(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" }).getAttribute("data-state"), "checked");
  publishFailure = null; await click("确认发布"); assert.ok(screen.getByText("已发布。可在能力页查看和使用。"));
  assert.deepEqual(calls.filter(c => c.name === "publish").at(-1)!.args, ["skill-one", "version-one", ""]);
});
test("D27 standard publish shows one plain message for an unknown error", async () => {
  await generate(); await startTrial(); await click("发布能力");
  fireEvent.click(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" })); await settle();
  publishFailure = new Error("synthetic_publish_failure");
  await click("确认发布");
  assert.ok(screen.getByText("这次未能发布，当前版本和试跑结果已保留，请稍后重试。"));
  assert.equal(screen.queryByText(/synthetic_publish_failure|发布未完成：/),null);
  assert.equal(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" }).getAttribute("data-state"), "checked");
});
test("failed, cancelled, in-flight and wrong-version trials never enable publish", async () => {
  for (const extra of [{ status: "failed", error_text: "authoring_result_text_empty" }, { status: "cancelled" }, { status: "running" }, { skill_version_id: "old" }, { run_purpose: "production_review" }]) {
    cleanup(); await generate(); preview = trial(extra); await startTrial(); assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
    if (extra.status === "failed") assert.ok(screen.getByText("运行结束但没有产生任何文本输出。"));
    if (extra.status === "running") { await click("停止试跑"); assert.ok(screen.getByText("试跑已停止，请重新试跑。")); }
  }
});
test("partial writing is readable but does not qualify as a publishable trial", async () => {
  const { trialCanPublish } = require("./TrialCompare") as typeof import("./TrialCompare");
  const { previewCanPublish } = require("./PublishControls") as typeof import("./PublishControls");
  const version = { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit" };
  const partial = { state: "incomplete", label: "部分完成", record_writing: { partial_delivery: true } };
  const detail = trial({ result_view: { result_completion: partial } });
  assert.equal(detail.status, "success");
  for (const decide of [trialCanPublish, previewCanPublish]) {
    assert.equal(decide(detail, version), false);
    assert.equal(decide(trial(), version), true);
  }
});
test("missing run ID or disconnected stream does not authorize publish", async () => {
  await generate(); await startTrial();
  await React.act(async () => { runnerProps.onSavedVersionRunChange({ runId: null, running: false, detail: null, error: "没有运行编号" }); });
  assert.ok(screen.getByText("没有运行编号")); assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
  await React.act(async () => { runnerProps.onSavedVersionRunChange({ runId: "preview-one", running: false, detail: null }); });
  assert.ok(screen.getByText(/未能读取完整试跑记录/)); assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
});
test("the checklist reports a backend trial even when the draft is not linked to a preview", async () => {
  await generate({ processing: "encounter" });
  assert.ok(checklist().includes("已有试跑结果，发布前需管理员核对事实和出处并批准。"));
  assert.equal(screen.queryByRole("button", { name: "发布能力" }), null);
});
test("the checklist distinguishes the approval's trial from the preview being viewed", async () => {
  encounterApproved = true;
  encounterApprovalRun = "another-approved-run";
  stored = draft(fullForm({ processing: "encounter" }));
  stored.generation = { ...prepared(), apply_result: { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit" }, preview_run_id: "preview-one" };
  await mount(true);
  assert.ok(checklist().includes("当前版本已获批准，批准依据是本版本的另一次试跑。"));
});
test("resume opens on ④, fetches the persisted exact-version preview and resets human confirmation", async () => {
  stored = draft(fullForm()); stored.generation = { ...prepared(), apply_result: { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit" }, preview_run_id: "preview-one" };
  await mount(true); assert.equal(currentStep(), 4);
  assert.ok(within(screen.getByTestId("trial-compare")).getByText("实际试跑答案")); assert.ok(calls.find(c => c.name === "preview"));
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
  await mount(true); await goStep(4); await click("SKILL.md"); const pre = document.querySelector("pre")!;
  assert.ok(pre.textContent?.includes("  原步骤\r\n "));
  for (const title of ["## 依据资料说明", "## 注意事项和举例", "## 检查项和判断规则"]) assert.equal(pre.textContent?.includes(title), false);
});
test("regeneration resets the trial even if an idempotent generate returns the same version", async () => {
  await generate(); await startTrial(); await goStep(2); await editSection("notes", "新的原文"); await goStep(4);
  await click("生成试跑版本");
  assert.equal(calls.filter(c => c.name === "generate").length, 2);
  assert.equal(within(screen.getByTestId("trial-compare")).queryByText("实际试跑答案"), null);
  assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
  assert.equal((button("开始试跑") as HTMLButtonElement).disabled, false);
});
test("expired trial offers regenerate in place: check and generate in one go, disabled while running, then a fresh start", async () => {
  await generate(); await startTrial(); await goStep(2); await editSection("notes", "新的原文"); await goStep(4);
  const card = () => within(screen.getByTestId("authoring-trial"));
  assert.equal(card().queryByRole("button", { name: "开始试跑" }), null);
  let releasePrepare!: (value: AuthoringFormPrepared) => void;
  delayedPrepare = () => new Promise(done => { releasePrepare = done; });
  fireEvent.click(card().getByRole("button", { name: "重新生成" })); await settle();
  assert.equal((card().getByRole("button", { name: "重新生成" }) as HTMLButtonElement).disabled, true);
  let releaseGenerate!: () => void;
  generateDelay = () => new Promise(done => { releaseGenerate = done; });
  delayedPrepare = null; await React.act(async () => releasePrepare(prepared())); await settle();
  assert.equal(calls.filter(c => c.name === "prepare").length, 2);
  const busy = card().getByRole("button", { name: "重新生成" }) as HTMLButtonElement;
  assert.equal(busy.disabled, true);
  fireEvent.click(busy); await settle();
  assert.equal(calls.filter(c => c.name === "generate").length, 2, "the in-progress button cannot start a second generation");
  assert.deepEqual(calls.filter(c => c.name === "generate").at(-1)!.args, ["draft-one", { expected_revision: 1, prepared_hash: "server-hash", checks_review_hash: "checks-hash", review_mode: "organized" }]);
  await React.act(async () => releaseGenerate()); await settle();
  assert.equal(card().queryByText("草稿已过期，需重新生成后再试跑"), null);
  assert.equal(card().queryByRole("button", { name: "重新生成" }), null);
  assert.equal((button("开始试跑") as HTMLButtonElement).disabled, false);
});
test("a trial vetoed because the draft expired shows the reason instead of silently doing nothing", async () => {
  await generate(); await goStep(2); await editSection("notes", "新的原文"); await goStep(4);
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
  assert.equal(screen.getByLabelText("关注范围（选填）").tagName, "TEXTAREA");
  preview = trial({ output: null, output_object: { encounter_ref: { encounter_id: "record-one", version_id: "record-v1" },
    facts: [], issues: [], gaps: [], record_identity: { label: "合成病历" }, record_evidence_status: "verified", basis_status: "unverified", clinical_review_status: "pending" } });
  await startTrial(); assert.deepEqual(runnerProps.inputs.encounter, { encounter_id: "record-one", version_id: "record-v1" });
  assert.deepEqual(runnerProps.inputFiles, []); assert.ok(screen.getByText("合成病历"));
});
test("record trial takes the saved schema's custom label and preserves a long multiline input", async () => {
  savedFocusLabel = "医保疑点";
  await generate({ processing: "encounter", focus_scope_label: "尚未保存的名称" });
  const control = screen.getByLabelText("医保疑点（选填）") as HTMLTextAreaElement;
  assert.equal(control.tagName, "TEXTAREA"); assert.ok(control.rows >= 4);
  const finding = "疑点项目：合成检查项目\n疑点问题：" + "合成疑点说明".repeat(60) + "\n请核查原文依据。";
  fireEvent.change(control, { target: { value: finding } });
  await click("选择固定病历"); await startTrial();
  assert.equal(runnerProps.inputs.focus_scope, finding);
});
test("changing trial input expires review and a fresh trial restores eligibility", async () => {
  await generate(); await startTrial(); fireEvent.change(screen.getByLabelText("本次输入文字"), { target: { value: "新的试跑输入" } });
  assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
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
  fireEvent.click(button("确认发布")); await settle();
  // While publishing, the page's own edits on ④ (attached files) are locked.
  assert.equal((screen.getByRole("button", { name: "要处理的材料", hidden: true }) as HTMLButtonElement).disabled, true);
  await React.act(async () => resolve({ status: "published" })); await settle(); cleanup();
  versionPublished = true; await mount(true); assert.equal(currentStep(), 4); assert.ok(screen.getByText("已发布。可在能力页查看和使用。"));
  assert.equal(!!screen.queryByRole("button", { name: "发布能力" }), false);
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
  if (screen.queryByLabelText("你想让助手帮你做什么？")) await click("自己填写");
  edit("purpose", "尚未保存");
  assert.equal((button("开始分析") as HTMLButtonElement).disabled, true); assert.ok(screen.getByText("请先保存原文，再开始分析。"));
});
test("workflow mode exposes saved-form analysis", async () => {
  stored.form = emptyWorkflowForm(); await mount(true);
  assert.ok(screen.getByText("AI 辅助分析")); assert.ok(screen.getByRole("button", { name: "开始分析" }));
  assert.ok(screen.getByRole("navigation", {name:"创建步骤"}));
  assert.equal(!!screen.queryByTestId("review-step"), false); assert.equal(!!screen.queryByTestId("shape-confirm"), false);
  assert.equal(!!screen.queryByText(gateHint), false);
  assert.equal(calls.some(c => ["review", "propose"].includes(c.name)), false);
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
  assert.equal(calls.some(c => c.name === "update"), false); assert.equal(!!screen.queryByRole("button", { name: /替换/ }), false);
});
test("model supplied must fix cannot become a platform hard block", async () => {
  await analysisMount(); addNotes(annotation("purpose", { kind: "must_fix" })); await click("开始分析");
  assert.equal(!!screen.queryByText("必须修改"), false); assert.ok(button("忽略建议"));
});
test("verified platform issue cannot be ignored", async () => {
  await analysisMount({ checks: "" });
  addNotes(annotation("purpose", { kind: "must_fix", source: "platform", rule_evidence: { code: "x", owner_ref: "validator", fact_hash: "hash" } }));
  await click("开始分析"); assert.ok(screen.getByText("必须修改")); assert.equal(!!screen.queryByRole("button", { name: "忽略建议" }), false);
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
  await React.act(async () => resolve(late)); await settle(); assert.equal(!!screen.queryByText("请核对具体范围"), false);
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
  assert.equal(input("purpose").value, "新原文"); assert.equal(!!screen.queryByText("请核对具体范围"), false); assert.equal(calls.filter(c => c.name === "analysis-target").length, 1);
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
  stored = draft(fullForm({ purpose: "用途原文" })); await mount(true); await goStep(4);
  generationFailure = new api.ApiRequestError(422, "blocked", "form_platform_issues");
  await click("生成试跑版本"); assert.ok(screen.getByText(/平台目前做不到的要求还未解决，请重新核对/));
  assert.equal(stored.form.mode !== "workflow" && stored.form.purpose, "用途原文"); assert.equal(calls.some(c => c.name === "update"), false);
  assert.equal(calls.filter(c => c.name === "analysis-begin").length, 0); assert.equal(!!screen.queryByRole("button", { name: "开始试跑" }), false);
  assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, false, "the author can try again");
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
  assert.ok(screen.getByText("分析已完成，请逐条核对批注。")); assert.equal(!!screen.queryByText("请核对具体范围"), false);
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
  await click("开始分析"); assert.ok(screen.getByText("以下内容暂时无法自动核对：年龄。")); assert.equal(!!screen.queryByText("信息核对 · 年龄"), false);
  assert.equal(screen.getAllByText("AI 没发现明显问题，请你再核对一遍").length, 4);
  assert.equal(!!screen.queryByRole("button", {name:"忽略建议"}), false); assert.equal(input("purpose").value, "用途原文");
});
test("unavailable platform checks are explicitly unverified without claiming cannot do or clean", async () => {
  await analysisMount(); analysisResult = analysisFixture(); analysisResult.targets[0].envelope.projection.unavailable_checks = [{ code: "unavailable" }];
  await click("开始分析"); assert.ok(screen.getByText("平台还有项目暂时无法核对，请你再确认；这不代表平台做不到。"));
  assert.equal(!!screen.queryByText("必须修改"), false); assert.equal(screen.getAllByText("AI 没发现明显问题，请你再核对一遍").length, 5);
});

test("BIN-PR3 directory on ④ uses host binary manifest and does not offer binary text preview", async () => {
  stored = draft(shaped({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出", assets: [{ file_id: "binary", role: "template" }] }));
  prepareResult = { ...prepared(), bundle_assets: { schema_version: "authoring_bundle_assets/v1", asset_revision: 1,
    files: [{ asset_ref: "host-ref", path: "assets/templates/报告.xlsx", size_bytes: 123, sha256: "a".repeat(64), editable: false, source_kind: "library_file", source_file_id: "binary" }] } };
  // ② prepares the saved text by itself; ④ shows what the server checked.
  await mount(true); await goStep(4);
  openGeneratedContent();
  assert.ok(screen.getByText(/123 bytes · SHA-256 aaaaaaaaaaaa/));
  assert.equal((screen.getByRole("button", { name: /assets\/templates\/报告.xlsx/ }) as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByRole("region", { name: "随附文件" }));
  assert.equal(!!screen.queryByText("已核对落点：assets/templates/报告.xlsx"), false);
  assert.equal(!!screen.queryByText("保存在文件库，尚未进入目录"), false);
});

test("BIN-PR3 deletion confirms exact target and hash, invalidates trial and retains operation on conflict", async () => {
  fakeTimers();
  const target = { asset_ref: "exact-ref", path: "assets/templates/报告.xlsx", size_bytes: 8, sha256: "a".repeat(64), editable: false, source_kind: "library_file", source_file_id: "binary" };
  stored = draft({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出", assets: [{file_id:"binary",role:"template"}] });
  stored.generation = { ...prepared(), bundle_assets: {schema_version:"authoring_bundle_assets/v1",asset_revision:1,files:[target]},
    apply_result: {skill_id:"skill-one",version_id:"version-one",editor_url:"/skills/skill-one/edit"}, preview_run_id:"preview-one" };
  stored.last_applied_generation = clone(stored.generation);
  const confirmations: string[] = [];
  window.confirm = message => { confirmations.push(message || ""); return false; };
  await mount(true); assert.equal(currentStep(), 4); await click("移除文件 报告.xlsx");
  assert.ok(screen.getByRole("button", {name:"移除文件 报告.xlsx"}));
  assert.ok(confirmations[0].includes("报告.xlsx")); assert.equal(confirmations[0].includes("assets/"), false);
  window.confirm = () => true;
  await click("移除文件 报告.xlsx");
  assert.equal(screen.queryByRole("button", {name:"移除文件 报告.xlsx"}),null);
  assert.ok(screen.getByText("草稿已过期，需重新生成后再试跑"));
  saveError = new api.ApiRequestError(409, "conflict", "form_revision_conflict");
  await advance(1600);
  const saved = calls.filter(c => c.name === "update").at(-1)!.args[1];
  assert.equal(saved.form.asset_operations[0].target_ref,target.asset_ref);
  assert.equal(saved.form.asset_operations[0].before_sha256,target.sha256);
  assert.equal(saved.form.asset_operations[0].confirmed,true);
  assert.ok(screen.getByText(/服务器中的这份填写内容已变化/));
  assert.equal(saved.form.purpose,"用途");
});

test("BIN-PR3 replacement target survives saved revision and stores explicit old hash", async () => {
  fakeTimers();
  const target = {asset_ref:"old-target",path:"assets/templates/报告.xlsx",size_bytes:8,sha256:"b".repeat(64),editable:false,source_kind:"library_file",source_file_id:"old-file"};
  stored = draft({...emptyForm,name:"文件能力",purpose:"用途",input:"输入",output:"输出",assets:[{file_id:"old-file",role:"template"},{file_id:"binary",role:"template"}]});
  stored.last_applied_generation = {...prepared(),source_revision:0,bundle_assets:{schema_version:"authoring_bundle_assets/v1",asset_revision:1,files:[target]},apply_result:{skill_id:"skill-one",version_id:"version-one",editor_url:"/skills/skill-one/edit"}};
  stored.revision=1;
  let confirmation=""; window.confirm = message => {confirmation=message || "";return true;};
  // The last generation is older than the text: the draft opens on ②.
  await mount(true); assert.equal(currentStep(), 2); await goStep(4);
  fireEvent.change(screen.getByLabelText("替换目标 报告.xlsx"),{target:{value:target.asset_ref}}); await settle();
  assert.ok(confirmation.includes("报告.xlsx")); assert.equal(confirmation.includes("assets/"), false);
  await advance(1600);
  const form = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
  assert.deepEqual(form.assets,[{file_id:"binary",role:"template"}]);
  assert.equal(form.asset_operations[0].action,"replace");
  assert.equal(form.asset_operations[0].file_id,"binary");
  assert.equal(form.asset_operations[0].before_sha256,target.sha256);
});


test("after generating in this session, file removal and replacement target what that generation wrote", async () => {
  fakeTimers();
  const oldTarget = { asset_ref: "old-ref", path: "assets/templates/旧.xlsx", size_bytes: 8, sha256: "c".repeat(64), editable: false, source_kind: "library_file", source_file_id: "old" };
  const target = { asset_ref: "new-ref", path: "assets/templates/报告.xlsx", size_bytes: 8, sha256: "d".repeat(64), editable: false, source_kind: "library_file", source_file_id: "binary" };
  stored = draft(shaped({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出", assets: [{ file_id: "binary", role: "template" }, { file_id: "spare", role: "template" }] }));
  stored.last_applied_generation = { ...prepared(), source_revision: 0, bundle_assets: { schema_version: "authoring_bundle_assets/v1", asset_revision: 1, files: [oldTarget] },
    apply_result: { skill_id: "skill-one", version_id: "version-old", editor_url: "/skills/skill-one/edit" } };
  stored.revision = 1;
  prepareResult = { ...prepared(), bundle_assets: { schema_version: "authoring_bundle_assets/v1", asset_revision: 2, files: [target] } };
  const confirmations: string[] = [];
  window.confirm = message => { confirmations.push(message || ""); return true; };
  await mount(true); await goStep(4); await click("生成试跑版本");
  assert.ok(calls.some(c => c.name === "generate"));
  assert.equal(calls.filter(c => c.name === "get").length, 1);
  const replace = screen.getByLabelText("替换目标 spare.md") as HTMLSelectElement;
  assert.deepEqual([...replace.options].map(o => o.textContent), ["保留为新增文件", "报告.xlsx"]);
  await click("移除文件 报告.xlsx");
  assert.ok(confirmations.at(-1)!.includes("报告.xlsx")); assert.equal(confirmations.at(-1)!.includes("assets/"), false);
  await advance(1600);
  const op = calls.filter(c => c.name === "update").at(-1)!.args[1].form.asset_operations[0];
  assert.deepEqual([op.action, op.target_ref, op.before_sha256, op.confirmed], ["delete", target.asset_ref, target.sha256, true]);
});

test("a delete the server still requires is listed and confirmed in place, then re-checked", async () => {
  const pending = { asset_ref: "pending-ref", path: "assets/samples/input/样例.csv", sha256: "e".repeat(64) };
  stored = draft(shaped({ ...emptyForm, name: "文件能力", purpose: "用途", input: "输入", output: "输出" }));
  delayedPrepare = () => Promise.reject(new api.ApiRequestError(409, "asset_delete_confirmation_required", "asset_delete_confirmation_required",
    "asset_delete_confirmation_required", { code: "asset_delete_confirmation_required", files: [pending] }));
  // ② prepares the saved text as it opens; the server names the file it still needs a confirmed delete for.
  await mount(true);
  const alert = screen.getByRole("alert");
  assert.ok(within(alert).getByText("样例.csv")); assert.equal(alert.textContent!.includes("assets/"), false);
  assert.ok(alert.textContent!.includes("请在下方确认从新版本删除"));
  delayedPrepare = null;
  await click("确认删除并重新核对"); await settle();
  const op = calls.filter(c => c.name === "update").at(-1)!.args[1].form.asset_operations[0];
  assert.deepEqual([op.action, op.target_ref, op.before_sha256, op.confirmed], ["delete", pending.asset_ref, pending.sha256, true]);
  assert.equal(calls.filter(c => c.name === "prepare").length, 2);
  assert.equal(!!screen.queryByText(pending.path), false);
  await goStep(4); assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, false);
});

test("a refusal with a server-written reason shows that reason, not the generic 422 sentence", async () => {
  const reason = "资料“指南.pdf”无法绑定：文件不存在、已归档或当前账号无权访问。";
  stored = draft(fullForm());
  delayedPrepare = () => Promise.reject(new api.ApiRequestError(422, reason, undefined, reason, reason));
  await mount(true);
  assert.ok(screen.getByText(`${reason}原文仍保留在本页。`));
  assert.equal(!!screen.queryByText(/填写内容或所选文件未通过检查/), false);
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

test("walkthrough: generating moves to the trial; uploaded runtime file and Markdown result", async () => {
  await generate();
  assert.ok(scrollTargets.includes("authoring-trial"));
  fireEvent.change(screen.getByLabelText(/^上传本次输入文件/), {
    target: { files: [new dom.window.File(["【合成病例】标记739"], "synthetic.txt", { type: "text/plain" })] },
  }); await settle();
  await startTrial();
  assert.deepEqual(runnerProps.inputFiles, ["uploaded"]);
  preview = trial({ technical_access: true, output: "# 合成结果\n\n**已读取**\n\n|栏目|内容|\n|---|---|\n|来源|合成病例|" });
  await React.act(async () => { runnerProps.onSavedVersionRunChange({ runId: preview.run_id, running: false, detail: preview }); });
  assert.ok(screen.getByRole("heading", { name: "合成结果" }));
  assert.equal(screen.getByText("已读取").tagName, "STRONG");
  assert.ok(screen.getByRole("table"));
  assert.equal(screen.queryByText("查看原文"), null);
  assert.equal(screen.queryByText("技术详情"), null);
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
  assert.equal(!!screen.queryByRole('link', { name: /专业编辑器/ }), false);
  assert.ok(screen.getByRole('button', { name: '开始试跑' }));
  preview = trial({ technical_access: false, output: '# 合成结果' });
  await startTrial();
  assert.ok(screen.getByRole('heading', { name: '合成结果' }));
  assert.equal(screen.queryByText('查看原文'), null);
});

test('F06 failed professional route read cannot expose an unchecked editor link', async () => {
  professionalReadFailure = true; await generate();
  assert.equal(!!screen.queryByRole('link', { name: /专业编辑器/ }), false);
  assert.ok(screen.getByRole('button', { name: '开始试跑' }));
});

function described(extra: Record<string, unknown> = {}) {
  const sectionsText = { purpose: "每天处理一份材料。", input: "", checks: "逐条看是否对得上", steps: "", output: "结果给负责人看", basis: "", notes: "" };
  return { processing: "table", multi_step: false, name: "材料核对", sections: sectionsText,
    empty_sections: ["input", "steps", "basis", "notes"], fallback: false, fallback_reason: null, ...extra };
}
function describeBox() { return document.getElementById("describe-text") as HTMLTextAreaElement; }
function noteWith(pattern: RegExp) { return screen.queryAllByRole("note").find(item => pattern.test(item.textContent || "")); }
test("legacy workflow-child ability opens on describe first with both choices and no saved draft", async () => {
  await openNew();
  assert.ok(screen.getByLabelText("你想让助手帮你做什么？"));
  assert.match(document.body.textContent || "", /像交代同事一样写就行/);
  assert.equal((button("帮我整理") as HTMLButtonElement).disabled, true);
  assert.ok(button("自己填写"));
  assert.deepEqual(stepLabels(), ["① 说需求", "② 核对做法", "③ 看结果样子", "④ 试一试并发布"]);
  assert.equal(currentStep(), 1);
  await goStep(4); assert.ok(describeBox(), "nothing further opens before the description exists");
  assert.equal(!!screen.queryByTestId("review-step"), false);
  assert.equal(calls.some(c => ["create", "describe"].includes(c.name)), false);
});
test("skipping the paste opens ① settings, then ② with all seven sections still to write", async () => {
  await openStepOne();
  assert.equal(describeBox(), null);
  assert.ok(screen.getByRole("radiogroup", { name: "处理什么" })); assert.ok(button("选择依据资料"));
  assert.ok(screen.getByRole("tab", { name: "流程 · 串几个步骤" }));
  await click("下一步：核对做法");
  assert.equal(currentStep(), 2);
  for (const section of sections) { assert.ok(doc().getByRole("button", { name: sectionLabel(section.key) })); assert.equal(sectionText(section.key), ""); }
  assert.equal(!!screen.queryByRole("note"), false);
  assert.equal(calls.some(c => ["describe", "create", "review"].includes(c.name)), false);
});
test("organizing fills sections, type and name, saves at once and the assistant looks once by itself", async () => {
  fakeTimers();
  describeResult = described();
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "每天处理一份材料。逐条看是否对得上，结果给负责人看" } });
  await click("帮我整理");
  assert.deepEqual(calls.find(c => c.name === "describe")!.args, ["每天处理一份材料。逐条看是否对得上，结果给负责人看"]);
  await advance(50);
  assert.equal(calls.filter(c => c.name === "create").length, 1, "saved without waiting for the autosave delay");
  const sent = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
  assert.equal(sent.checks, "逐条看是否对得上"); assert.equal(sent.processing, "table"); assert.equal(sent.name, "材料核对");
  assert.equal(currentStep(), 2);
  for (const [key, value] of Object.entries(described().sections)) assert.equal(sectionText(key), value);
  for (const key of ["input", "steps", "basis", "notes"]) assert.ok(doc().getByRole("button", { name: sectionLabel(key) }));
  assert.deepEqual(calls.filter(c => c.name === "review").map(c => c.args), [["draft-one", 1]]);
  await advance(1600);
  assert.equal(calls.filter(c => c.name === "review").length, 1, "the first look starts once, by itself");
  assert.equal(calls.filter(c => c.name === "create" || c.name === "update").length, 2);
  await goStep(1); assert.ok(describeBox()); await goStep(2); fireEvent.click(screen.getByText("名称和材料类型")); assert.equal(screen.getByRole("radio", { name: /表格逐行或分组/ }).getAttribute("aria-checked"), "true");
  await goStep(4); assert.ok(screen.getByText("材料核对/"));
});
test("switching to the workflow tab the first time brings the ability's words along; switching back keeps both", async () => {
  await mount(); await editSection("purpose", "先逐个看"); await editSection("checks", "再汇总");
  await click("← 回到 ① 说需求");
  const tab = screen.getByRole("tab", { name: "流程 · 串几个步骤" }); fireEvent.mouseDown(tab); fireEvent.click(tab); await settle();
  assert.equal(input("purpose").value, "先逐个看\n\n再汇总");
  edit("purpose", "流程自己的说明");
  const back = screen.getByRole("tab", { name: "能力 · 做一件事" }); fireEvent.mouseDown(back); fireEvent.click(back); await settle();
  if (currentStep() !== 2) await goStep(2);
  assert.equal(sectionText("purpose"), "先逐个看");
  await goStep(1);
  const again = screen.getByRole("tab", { name: "流程 · 串几个步骤" }); fireEvent.mouseDown(again); fireEvent.click(again); await settle();
  assert.equal(input("purpose").value, "流程自己的说明", "an existing workflow form keeps its own words");
});
test("multi-step suggestion changes the current creation task while retaining the author's words", async () => {
  fakeTimers();
  describeResult = described({ multi_step: true });
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "先逐个看，再汇总" } });
  await click("帮我整理"); await advance(50);
  const note = noteWith(/像是要分几步做/)!;
  fireEvent.click(within(note).getByRole("button", { name: "改用流程模式" })); await settle();
  assert.deepEqual(assigned, [], "no page reload or parallel fresh creation task");
  assert.ok(screen.getByRole("heading", { name: "把几个能力串成流程" }));
  assert.equal(input("purpose").value, "先逐个看，再汇总");
  assert.equal(window.sessionStorage.getItem("authoring:workflow-description"), null);
});
test("fallback on ② says the text went to purpose, worded by why", async () => {
  fakeTimers();
  for (const [reason, wording] of [["quote_unlocated", /^没能自动分段，原文已放进“用途”，可以直接在下面改。$/],
    ["model_failed", /^暂时没能自动分段，原文已放进“用途”，可以直接在下面改。$/]] as const) {
    describeResult = described({ fallback: true, fallback_reason: reason, sections: { ...described().sections, purpose: "原话", checks: "", output: "" } });
    await openNew();
    fireEvent.change(describeBox(), { target: { value: "原话" } });
    await click("帮我整理"); await advance(50);
    assert.equal(currentStep(), 2);
    assert.equal(sectionText("purpose"), "原话");
    assert.ok(screen.getByText(/这次没整理好，原话仍保留/));
    cleanup(); calls.length = 0;
  }
});
test("organizing failure stays on the first screen with the reason and the original text", async () => {
  describeError = new api.ApiRequestError(409, "route_unavailable");
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "我的原话" } });
  await click("帮我整理");
  assert.equal(describeBox().value, "我的原话");
  assert.match(screen.getByRole("alert").textContent || "", /这次没整理好/);
  assert.equal(!!screen.queryByTestId("review-step"), false);
  assert.equal(calls.some(c => c.name === "create"), true);
  assert.equal(stored.form.authoring_entry?.original_text,"我的原话");
});
test("skipping the paste keeps text already typed as the purpose and saves it as usual", async () => {
  fakeTimers();
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "  已经写下的原话\n第二行 " } });
  await click("自己填写");
  assert.equal(sectionText("purpose"), "  已经写下的原话\n第二行 ");
  for (const section of sections) if (section.key !== "purpose") assert.equal(sectionText(section.key), "");
  assert.equal(calls.some(c => c.name === "describe"), false);
  await advance(1600);
  assert.equal(calls.find(c => c.name === "create")!.args[0].form.purpose, "  已经写下的原话\n第二行 ");
});
test("editing a saved draft or an existing version never shows describe first", async () => {
  stored = draft({ ...emptyForm, purpose: "已保存的用途" }); await mount(true);
  assert.equal(describeBox(), null); assert.equal(sectionText("purpose"), "已保存的用途");
  cleanup(); window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=version-one");
  render(<FormPage />); await settle();
  assert.equal(describeBox(), null); assert.equal(sectionText("purpose"), "已保存的用途");
});
test("a late organizing result is dropped once another draft is loaded and never saved into it", async () => {
  fakeTimers();
  let release!: () => void;
  describeDelay = new Promise<void>(resolve => { release = resolve; });
  describeResult = described();
  stored = draft({ ...emptyForm, purpose: "草稿乙的用途", checks: "草稿乙的检查" });
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "甲的原话" } });
  fireEvent.click(button("帮我整理")); await settle();
  assert.ok(calls.some(c => c.name === "describe"));
  const savesBeforeSwitch = calls.filter(c => c.name === "update" || c.name === "create").length;
  stored = draft({ ...emptyForm, purpose: "草稿乙的用途", checks: "草稿乙的检查" });
  stored.form_draft_id = "draft-two";
  await click("继续填写");
  fireEvent.click(screen.getByRole("button", { name: /未命名能力 · 一份材料/ })); await settle();
  assert.equal(sectionText("purpose"), "草稿乙的用途");
  await React.act(async () => { release(); await describeDelay; await Promise.resolve(); });
  await settle();
  assert.equal(sectionText("purpose"), "草稿乙的用途");
  assert.equal(sectionText("checks"), "草稿乙的检查");
  assert.equal(noteWith(/自动分段|分几步/), undefined);
  await advance(1600);
  assert.equal(calls.filter(c => c.name === "update" || c.name === "create").length, savesBeforeSwitch);
});
test("a late organizing result is dropped after the page is left", async () => {
  fakeTimers();
  let release!: () => void;
  describeDelay = new Promise<void>(resolve => { release = resolve; });
  describeResult = described();
  await openNew();
  fireEvent.change(describeBox(), { target: { value: "甲的原话" } });
  fireEvent.click(button("帮我整理")); await settle();
  const savedBeforeLeaving = calls.filter(c => c.name === "update" || c.name === "create").length;
  assert.equal(stored.form.authoring_entry?.original_text, "甲的原话");
  cleanup();
  await React.act(async () => { release(); await describeDelay; await Promise.resolve(); });
  await advance(1600);
  assert.equal(calls.filter(c => c.name === "update" || c.name === "create").length, savedBeforeLeaving);
});

for (const processing of ["material", "table", "encounter"] as const) {
  test(`${processing} saves external source on ① as two IDs and can restore the original source`, async () => {
    fakeTimers();
    sourceOperations = [{ connection_id: "materials", operation_id: "fetch", label: "资料系统 · 获取资料" },
      { connection_id: "archive", operation_id: "lookup", label: "档案系统 · 查询资料" }];
    stored = draft({ ...emptyForm, processing }); await mount(true); await goStep(1);
    await click("运行时从外部系统取数");
    const select = screen.getByRole("combobox", { name: "取数接口" });
    fireEvent.keyDown(select, { key: "ArrowDown" }); await settle();
    fireEvent.click(screen.getByRole("option", { name: "档案系统 · 查询资料" })); await settle();
    await advance(1600);
    const sent = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
    assert.deepEqual(sent.operation, { connection_id: "archive", operation_id: "lookup" });
    assert.equal(sent.processing, processing);
    await click(processing === "encounter" ? "从病历中心选择" : "运行时提供材料");
    await advance(1600);
    assert.equal("operation" in calls.filter(c => c.name === "update").at(-1)!.args[1].form, false);
    assert.equal(!!screen.queryByRole("combobox", { name: "取数接口" }), false);
  });
}

test("table authors save columns in their entered order with required and optional states", async () => {
  fakeTimers(); await openStepOne();
  fireEvent.click(screen.getByRole("radio", { name: /表格逐行或分组/ })); await advance(1600);
  for (const label of ["单号", "附注"]) {
    fireEvent.change(screen.getByRole("textbox", { name: "表格列名" }), { target: { value: label } });
    await click("添加列");
  }
  fireEvent.click(screen.getByRole("checkbox", { name: "附注为必需列" }));
  await advance(1600);
  assert.deepEqual(calls.filter(c => c.name === "update").at(-1)!.args[1].form.table_columns,
    [{ label: "单号", required: true }, { label: "附注", required: false }]);
});

test("empty source catalog disables selection and explains administrator configuration", async () => {
  fakeTimers();
  await openStepOne();
  assert.equal((button("运行时从外部系统取数") as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByText(/管理员还没有配置可用的取数接口/));
  assert.equal(screen.getByRole("link", { name: "外部系统连接配置页" }).getAttribute("href"), "/platform-config/external-connections");
  fireEvent.click(screen.getByRole("radio", { name: /表格逐行或分组/ })); await advance(1600);
  assert.equal("operation" in calls.find(c => c.name === "create")!.args[0].form, false);
});

test("source catalog failure leaves external selection unavailable", async () => {
  sourceFailure = true; await openStepOne();
  assert.ok(screen.getByText(/暂时无法读取取数接口/));
  assert.equal((button("运行时从外部系统取数") as HTMLButtonElement).disabled, true);
});

test("preserved runtime hides external source controls", async () => {
  stored = draft(); stored.preserved_runtime = { runtime_mode: "deep_agent", files: [] };
  await mount(true);
  assert.equal(!!screen.queryByText("资料从哪来"), false);
  assert.equal(!!screen.queryByRole("button", { name: "运行时从外部系统取数" }), false);
});


test('the retired show-normal-items checkbox is gone; step ③ asks whether fine aspects are written', async () => {
  for (const fields of [{ processing: 'table', checks: '核对' }, { processing: 'encounter' }, { processing: 'material', checks: '检查一' }] as const) {
    stored = draft({ ...emptyForm, purpose: '检查', input: '表格', output: '报告', ...fields }); await mount(true);
    assert.equal(!!screen.queryByText('也逐条列出没问题的项'), false);
    assert.equal(!!screen.queryByText('结果只列有问题、需人工和没查成的；没问题的只计数'), false);
    await goStep(3);
    assert.ok(within(screen.getByTestId('shape-confirm')).getByText('没问题的方面要写出来吗？'));
    cleanup();
  }
});
test("document type card on ① persists, says where its documents come from, and supports keyboard", async () => {
  fakeTimers();
  await openStepOne();
  fireEvent.click(screen.getByRole("radio", { name: /按文档逐段整理/ })); await settle();
  assert.ok(screen.getByText("资料从哪来：使用下方依据资料中选定的文档，运行时只补充说明。"));
  assert.equal(!!screen.queryByRole("button", { name: "运行时提供材料" }), false);
  assert.equal(!!screen.queryByRole("button", { name: "运行时从外部系统取数" }), false);
  fireEvent.keyDown(screen.getByRole("radio", { name: /按文档逐段整理/ }), { key: "ArrowRight" }); await settle();
  assert.equal(screen.getByRole("radio", { name: /一份材料/ }).getAttribute("aria-checked"), "true");
  fireEvent.keyDown(screen.getByRole("radio", { name: /一份材料/ }), { key: "End" }); await settle();
  assert.equal(screen.getByRole("radio", { name: /按文档逐段整理/ }).getAttribute("aria-checked"), "true");
  await advance(1600);
  assert.equal(calls.find(c => c.name === "create")!.args[0].form.processing, "document");
});
test("document entry is displayed and trial uses its exact workflow version and notes", async () => {
  await generate({ processing: "document", output: "栏目：条目、内容、出处。", basis_file_ids: ["guide"] });
  assert.ok(screen.getByRole("link", { name: "打开逐段入口" }).getAttribute("href")?.includes("sections"));
  assert.ok(screen.getByRole("link", { name: "查看单段技能" }));
  assert.equal(runnerProps.skillId, "sections");
  assert.equal(runnerProps.skillVersionId, "sections-v1");
  assert.equal(runnerProps.runtimeMode, "workflow");
  assert.deepEqual(runnerProps.inputFiles, []);
  assert.equal(!!screen.queryByLabelText("输入样例文件"), false);
  fireEvent.change(screen.getByLabelText("补充说明（可选）"), { target: { value: "保留条目原文" } }); await settle();
  assert.deepEqual(runnerProps.inputs, { notes: "保留条目原文" });
  preview = trial({ skill_id: "sections", skill_version_id: "sections-v1", runtime_mode: "workflow" });
  await startTrial();
  assert.ok(within(screen.getByTestId("trial-compare")).getByText("实际试跑答案"));
  assert.equal(calls.some(c => c.name === "update" && c.args[1].preview_run_id === "preview-one"), true);
});


test('encounter approval unlocks publication and the generated batch draft link is shown', async () => {
  await generate({processing:'encounter'}); await click('选择固定病历'); await click('开始试跑');
  assert.equal((button('发布能力') as HTMLButtonElement).disabled,true);
  const reviewLink = screen.getByRole('link',{name:'前往试跑核对'});
  const reviewRegion = screen.getByRole('region',{name:'试跑核对'});
  assert.equal(reviewLink.getAttribute('href'),`#${reviewRegion.id}`);
  assert.equal(reviewRegion.getAttribute('tabindex'),'-1');
  assert.ok(screen.getByText('请先核对病历事实与出处并批准。'));
  assert.equal(calls.filter(call=>call.name==='approve-record').length,0);
  await click('我已核对病历事实与出处，批准用于发布');
  assert.equal((button('发布能力') as HTMLButtonElement).disabled,false);
  assert.equal(screen.queryByRole('link',{name:'前往试跑核对'}),null);
  await click('发布能力');
  fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'})); await settle();
  await click('确认发布');
  assert.equal(calls.filter(call=>call.name==='approve-record').length,1);
  assert.ok(screen.getByText(/当前没有可运行的病历批量版本/));
  assert.equal(screen.getByRole('link',{name:'查看批量设置'}).getAttribute('href'),'/skill-studio/flow/batch?version=batch-v1');
  // A record skill is used from the record centre, not from a run page.
  const used = within(screen.getByRole('region', { name: '发布后怎么用' }));
  assert.equal(used.getByRole('link', { name: '去病历中心' }).getAttribute('href'), '/patient-records');
  assert.equal(used.queryByRole('link', { name: '打开运行页' }), null);
  assert.equal(used.getByRole('link', { name: '打开运行记录' }).getAttribute('href'), '/skill-runs?skill_id=skill-one');
});
test('record availability explanation appears immediately on selection',async()=>{
  sourceRecordNote='病历检查模板尚在验收中，目前只能由管理员创建；验收通过后对所有成员开放。';
  await openStepOne();fireEvent.click(screen.getByRole('radio',{name:/一次住院病历/}));await settle();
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
  assert.equal(!!screen.queryByRole('button', {name:'发布能力'}), false);
  await click('生成批量草稿');
  assert.deepEqual(calls.find(call => call.name === 'batch-retry')?.args, ['skill-one','version-one']);
  assert.equal(calls.filter(call => call.name === 'publish').length, 1);
  assert.ok(screen.getByRole('link', {name:'查看批量设置'}));
  assert.equal(!!screen.queryByText(/批量草稿暂未生成/), false);
});

// ---- The four steps themselves ----
/** One look: a blocking issue with an exact replacement, a question with a suggested sentence, one with none, and a matched document. */
function review(extra: Record<string, unknown> = {}) {
  return { job: { what: "逐条核对材料是否对得上", object: "一份材料" }, split: { needed: false, parts: [] },
    issues: [{ id: "i-copy", key: "k-copy", kind: "复制残留", quote: "逐条看是否对得上", problem: "这句像是从别处复制来的，没说核对什么", suggestion: "写清核对的对象",
      edit: { section: "checks", op: "replace", find: "逐条看是否对得上", text: "逐条核对剂量是否对得上" }, skip_effect: "运行时可能看错对象" }],
    questions: [
      { id: "q-rule", key: "k-rule", gap: "判断标准", section: "checks", question: "按什么标准算对得上？", why: "不写标准，每次判断可能不一样。", suggestion: "以说明书写的剂量为准", skip_effect: "运行时由模型自己把握" },
      { id: "q-reader", key: "k-reader", gap: "结果给谁", section: "output", question: "结果写给谁看？", why: "写清读者才知道写多细。", suggestion: "", skip_effect: "结果可能不稳" },
    ],
    documents: [{ name: "药品说明书", status: "matched", candidates: [{ file_id: "label", name: "说明书.pdf", searchable: true, selected: false }] }], ...extra };
}
const reviewed = () => ({ ...emptyForm, purpose: "每天处理一份材料。", input: "一份材料", checks: "逐条看是否对得上", output: "结果给负责人看" });

test("c3 review retains the edition and appendix warning beside live selected-file facts after reopen", async () => {
  stored = draft({...reviewed(), basis_file_ids: ["guide"]});
  const problem = "要求使用 2025 年版，指定附表尚未核实";
  reviewResult = review({issues: [{id:"appendix", key:"appendix", kind:"引用了没给出的内容",
    quote:"合成核对指南", problem, suggestion:"请核对指定附表"}], questions: [],
    documents: []});
  await mount(true);
  const warning = suggestion(1);
  assert.ok(warning.getByText(problem));
  assert.ok(warning.getByText("指南.pdf：已选，可检索，本次助手未读正文。"));
  assert.equal(JSON.stringify(stored.assist?.review?.result.issues).includes("指南.pdf"), false);
  cleanup();
  guideAccess = false;
  await mount(true);
  assert.ok(suggestion(1).getByText(problem));
  assert.doesNotMatch(reviewText(), /指南\.pdf/);
});

test("four steps: the step bar walks ① to ④; a saved draft opens on ②, a current trial on ④, and ② looks by itself", async () => {
  stored = draft(fullForm()); await mount(true);
  assert.deepEqual(stepLabels(), ["① 说需求 ✓", "② 核对做法", "③ 看结果样子 ✓", "④ 试一试并发布"]);
  assert.equal(currentStep(), 2);
  assert.equal(!!screen.queryByText("AI 辅助分析"), false); assert.equal(!!screen.queryByRole("button", { name: "开始分析" }), false);
  // No look is kept with this draft yet: ② asks for one by itself, once, and prepares the checklist once.
  assert.deepEqual(calls.filter(c => c.name === "review").map(c => c.args), [["draft-one", 0]]);
  assert.equal(calls.filter(c => c.name === "prepare").length, 1);
  assert.ok(reviewStep().getByText("没有要你决定的。"));
  await click("理解对了"); await goStep(3);
  assert.ok(stepLabels().includes("② 核对做法 ✓"));
  assert.equal(calls.some(c => c.name.startsWith("analysis")), false);
  // The look kept beside the draft is shown again instead of asking again.
  cleanup(); calls.length = 0; await mount(true);
  assert.equal(calls.some(c => c.name === "review"), false);
  assert.ok(reviewStep().getByText("没有要你决定的。")); assert.ok(reviewStep().getByText("你确认过了"));
  // A draft whose trial version matches its text opens on ④.
  cleanup(); stored.generation = { ...prepared(), apply_result: { skill_id: "skill-one", version_id: "version-one", editor_url: "/skills/skill-one/edit" } };
  await mount(true); assert.equal(currentStep(), 4);
});
test("four steps ②: 照这样改 edits the text and records apply, 撤回 restores it, an answer is written in, 先不管 is recorded", async () => {
  fakeTimers(); reviewResult = review();
  stored = draft(reviewed()); await mount(true);
  const at = stored.assist!.review!.at;
  assert.ok(reviewStep().getByText("已选 0 / 3"));
  // 1: a blocking issue with an exact replacement
  assert.ok(suggestion(1).getByText("会让结果出错"));
  fireEvent.click(suggestion(1).getByRole("button", { name: "照这样改" })); await settle();
  assert.equal(sectionText("checks"), "逐条核对剂量是否对得上");
  assert.deepEqual(calls.filter(c => c.name === "choice").at(-1)!.args.slice(0, 4), ["draft-one", "k-copy", "apply", at]);
  assert.ok(suggestion(1).getByText("已照着改"));
  fireEvent.click(suggestion(1).getByRole("button", { name: "撤回这条改动" })); await settle();
  assert.equal(sectionText("checks"), "逐条看是否对得上");
  assert.deepEqual(calls.filter(c => c.name === "choice").at(-1)!.args.slice(0, 4), ["draft-one", "k-copy", null, at]);
  assert.ok(suggestion(1).getByRole("button", { name: "照这样改" }));
  // 2: the answer starts empty and writes only the author's explicit selection
  assert.equal((suggestion(2).getByRole("textbox") as HTMLTextAreaElement).value, "");
  fireEvent.click(suggestion(2).getByRole("button", { name: "采用这句" })); await settle();
  fireEvent.click(suggestion(2).getByRole("button", { name: "写进“检查项和判断规则”" })); await settle();
  assert.equal(sectionText("checks"), "逐条看是否对得上\n以说明书写的剂量为准");
  assert.deepEqual(calls.filter(c => c.name === "choice").at(-1)!.args.slice(0, 4), ["draft-one", "k-rule", "apply", at]);
  // 3: nothing suggested, nothing to write in; it can be left
  assert.equal((suggestion(3).getByRole("button", { name: "写进“输出要求”" }) as HTMLButtonElement).disabled, true);
  assert.ok(suggestion(3).getByText("不管会怎样：结果可能不稳"));
  fireEvent.click(suggestion(3).getByRole("button", { name: "先不管" })); await settle();
  assert.deepEqual(calls.filter(c => c.name === "choice").at(-1)!.args, ["draft-one", "k-reader", "skip", at, stored.revision]);
  assert.ok(suggestion(3).getByText("先不管")); assert.ok(suggestion(3).getByRole("button", { name: "重新选" }));
  assert.equal(sectionText("output"), "结果给负责人看");
  assert.ok(reviewStep().getByText("已选 2 / 3"));
  assert.deepEqual(Object.fromEntries(Object.entries(stored.assist!.choices!).map(([key, value]) => [key, value.choice])), { "k-rule": "apply", "k-reader": "skip" });
  assert.ok(stepLabels().includes("② 核对做法 · 1 条先不管"));
  await advance(1600);
  assert.equal(stored.form.checks, "逐条看是否对得上\n以说明书写的剂量为准");
  // Taking a suggestion is not the author's own typing: the look still reads as current.
  assert.equal(!!screen.queryByText(/你自己改过描述/), false);
  assert.ok(reviewStep().getByText("已选 2 / 3"));
});
test("four steps ②: only the author's own typing says the suggestions predate the change; a new look clears it", async () => {
  fakeTimers(); reviewResult = review();
  stored = draft(reviewed()); await mount(true);
  fireEvent.click(suggestion(2).getByRole("button", { name: "采用这句" })); await settle();
  fireEvent.click(suggestion(2).getByRole("button", { name: "写进“检查项和判断规则”" })); await settle();
  await advance(1600);
  assert.ok(calls.some(c => c.name === "choice")); assert.equal(!!screen.queryByText(/你自己改过描述/), false);
  fireEvent.click(suggestion(1).getByRole("button", { name: "我自己改" })); await settle();
  assert.equal(calls.filter(c => c.name === "choice").at(-1)!.args[2], "self");
  const box = document.getElementById("doc-checks") as HTMLTextAreaElement;
  assert.ok(box, "我自己改 opens the section the suggestion is about");
  fireEvent.change(box, { target: { value: box.value + "，剂量按说明书" } }); await settle();
  // The look is from before the saved change above, and now the author has typed too.
  assert.ok(screen.getByText(/你自己改过描述，下面的建议是改之前看的/));
  await advance(1600);
  assert.ok(screen.getByText(/你自己改过描述，下面的建议是改之前看的/));
  await click("让助手再看一遍");
  assert.deepEqual(calls.filter(c => c.name === "review").at(-1)!.args, ["draft-one", 2]);
  assert.equal(!!screen.queryByText(/你自己改过描述/), false);
});
test("four steps ②: a table check can require a basis or a library lookup before it may say no concern", async () => {
  stored = draft({ ...emptyForm, processing: "table", purpose: "点评处方", checks: "重复用药" }); stored.generation = prepared();
  await mount(true);
  const box = (name: string) => reviewStep().getByRole("checkbox", { name, hidden: true });
  fireEvent.click(box("重复用药未见问题须引资料")); await settle();
  fireEvent.click(box("重复用药未见问题需先查过相互作用库")); await settle();
  const sent = calls.filter(c => c.name === "prepare").map(c => c.args[1]);
  assert.deepEqual(sent.find(a => a.no_concern_reference_check_ids)?.no_concern_reference_check_ids, ["duplicate"]);
  assert.deepEqual(sent.find(a => a.no_concern_requires_tools)?.no_concern_requires_tools, { duplicate: ["check_drug_interactions"] });
  // Other kinds of material have no such per-check settings.
  cleanup(); calls.length = 0;
  stored = draft({ ...emptyForm, purpose: "点评处方", checks: "重复用药" }); stored.generation = prepared();
  await mount(true);
  assert.equal(reviewStep().queryByRole("checkbox", { name: "重复用药未见问题须引资料", hidden: true }), null);
});
test("four steps ②: 理解对了 confirms the platform's own checklist, and only then does ② lead on to ③", async () => {
  stored = draft({ ...emptyForm, purpose: "用途", input: "输入", checks: "核对重复用药", output: "输出" }); await mount(true);
  assert.match(reviewText(), /查哪几方面　已整理/);
  assert.ok(reviewStep().getByText("查看完整检查要求"));
  const next = () => button("处理完了，下一步：确认结果样子") as HTMLButtonElement;
  assert.equal(next().disabled, true); assert.ok(reviewStep().getByText("先确认上面“平台是这样理解的”"));
  await click("理解对了");
  assert.deepEqual(calls.find(c => c.name === "understand")!.args, ["draft-one", 0]);
  assert.equal(stored.assist!.understanding!.hash, "checks-hash");
  assert.ok(reviewStep().getByText("你确认过了")); assert.equal((button("理解对了") as HTMLButtonElement).disabled, true);
  assert.equal(next().disabled, false);
  fireEvent.click(next()); await settle();
  assert.equal(currentStep(), 3); assert.ok(screen.getByTestId("shape-confirm"));
});
test("four steps ②: open suggestions also hold ② back until each one is chosen", async () => {
  reviewResult = review(); stored = draft(reviewed()); await mount(true); await click("理解对了");
  const next = () => button("处理完了，下一步：确认结果样子") as HTMLButtonElement;
  assert.equal(next().disabled, true); assert.ok(reviewStep().getByText("还有 3 条没选（选“先不管”也算）"));
  for (const no of [1, 2, 3]) { fireEvent.click(suggestion(no).getByRole("button", { name: "先不管" })); await settle(); }
  assert.equal(next().disabled, false);
});
test("four steps ②: a non-table checklist failure keeps the explanation and permits confirming the original text", async () => {
  reviewResult = { status: "failed", reason: "model_failed" };
  stored = draft({ ...emptyForm, purpose: "用途", input: "输入", checks: "原文", output: "输出" });
  prepareResult = { ...prepared(), checks_status: "failed", checks: [], checks_error: "第 2 项的内容不完整。（checks_output_invalid）原文已保留；可重试或只核对原文。" };
  await mount(true);
  assert.ok(reviewStep().getByText("这次没看成。可以再看一遍，也可以先往下走。"));
  assert.ok(reviewStep().getByText("第 2 项的内容不完整。"));
  assert.ok(reviewStep().getByText("原文已保留。可以重新整理，也可以核对原文后继续。"));
  assert.doesNotMatch(reviewText(), /checks_output_invalid|生成时按原文核对/);
  assert.equal((button("重新整理检查项") as HTMLButtonElement).disabled, false);
  assert.equal((reviewStep().getByRole("button", { name: "让助手再看一遍" }) as HTMLButtonElement).disabled, false);
  await click("理解对了");
  assert.equal((button("处理完了，下一步：确认结果样子") as HTMLButtonElement).disabled, false);
});
test("four steps ②: a failed table checklist retries once per click and can recover to a confirmed trial version", async () => {
  stored = draft(fullForm({ processing: "table", checks: "逐条核对" }));
  stored.assist = { understanding: { hash: checksHash, at: "before", revision: 0 } };
  prepareResult = { ...prepared(), checks_status: "failed", checks: [], checks_error: "检查项没整理完整。（checks_output_invalid）原文已保留；可重试或只核对原文。" };
  await mount(true);
  assert.ok(reviewStep().getByText("检查项没整理完整。"));
  assert.ok(reviewStep().getByText("原文已保留。表格检查项整理成功并确认后，才能试跑。"));
  assert.doesNotMatch(reviewText(), /checks_output_invalid|只核对原文|生成时按原文核对/);
  assert.equal((button("理解对了") as HTMLButtonElement).disabled, true);
  assert.equal(reviewStep().queryByText("你确认过了"), null, "an old confirmation cannot confirm a failed table checklist");
  assert.equal((button("处理完了，下一步：确认结果样子") as HTMLButtonElement).disabled, true);
  const before = calls.filter(c => c.name === "prepare").length;
  await click("重新整理检查项");
  assert.equal(calls.filter(c => c.name === "prepare").length, before + 1, "a failed retry does not trigger an automatic retry");
  assert.deepEqual(calls.filter(c => c.name === "prepare").at(-1)!.args[1], { expected_revision: 0, retry_checks: true });
  prepareResult = { ...prepared(), checks_review_hash: "reorganized-checks" };
  await click("重新整理检查项");
  assert.equal(!!screen.queryByRole("button", { name: "重新整理检查项" }), false);
  assert.equal((button("处理完了，下一步：确认结果样子") as HTMLButtonElement).disabled, true);
  await click("理解对了");
  assert.equal(stored.assist!.understanding!.hash, "reorganized-checks");
  await click("处理完了，下一步：确认结果样子"); await goStep(4); await click("生成试跑版本");
  assert.equal(calls.filter(c => c.name === "generate").length, 1);
  assert.ok(stored.generation?.apply_result);
});
test("four steps ②: retry is disabled while busy, unsaved or unavailable", async () => {
  stored = draft(fullForm({ processing: "table", checks: "逐条核对" }));
  const prepareCalls: unknown[] = [];
  const props = { draft: stored, form: stored.form as AbilityAuthoringFormInput, prepared: { ...prepared(), checks_status: "failed" as const, checks: [] },
    assist: { review: { revision: 0, at: "look", result: { status: "done" as const, elapsed_s: 1, revision: 0, issues: [], questions: [] } } },
    dirty: false, busy: false, disabled: false, basisFiles: {}, onAssist: () => undefined, onAdopt: async () => undefined, onChange: () => undefined,
    onPrepare: async (options: unknown) => { prepareCalls.push(options); }, onOpenPicker: () => undefined, onSelectBasis: () => undefined, onBack: () => undefined, onNext: () => undefined };
  const view = render(<ReviewStep {...props} />);
  for (const flag of ["busy", "dirty", "disabled"] as const) {
    view.rerender(<ReviewStep {...props} {...{ [flag]: true }} />); await settle();
    const retry = button("重新整理检查项") as HTMLButtonElement;
    assert.equal(retry.disabled, true, flag); fireEvent.click(retry); await settle();
  }
  assert.equal(prepareCalls.length, 0);
  view.rerender(<ReviewStep {...props} />); await settle(); await click("重新整理检查项");
  assert.deepEqual(prepareCalls, [{ retry_checks: true }]);
});
test("four steps ②: a request failure preserves the checklist and allows another explicit retry without a hidden loop", async () => {
  stored = draft(fullForm({ processing: "table", checks: "逐条核对" }));
  stored.generation = { ...prepared(), checks_status: "failed", checks: [], checks_error: "第 2 项的内容不完整。（checks_output_invalid）原文已保留。" };
  await mount(true);
  let reject!: (reason: Error) => void;
  delayedPrepare = () => new Promise((_resolve, rejectCall) => { reject = rejectCall; });
  await click("重新整理检查项");
  assert.equal((button("重新整理检查项") as HTMLButtonElement).disabled, true);
  assert.ok(reviewStep().getByText("第 2 项的内容不完整。"));
  await React.act(async () => reject(new api.ApiRequestError(503, "unavailable"))); await settle();
  assert.equal(calls.filter(c => c.name === "prepare").length, 1);
  assert.equal((button("重新整理检查项") as HTMLButtonElement).disabled, false);
  assert.ok(reviewStep().getByText("第 2 项的内容不完整。"));
  delayedPrepare = null; prepareResult = { ...prepared(), checks_review_hash: "retry-recovered" };
  await click("重新整理检查项");
  assert.equal(calls.filter(c => c.name === "prepare").length, 2);
  assert.equal(!!screen.queryByRole("button", { name: "重新整理检查项" }), false);
  await click("理解对了");
  assert.equal(stored.assist!.understanding!.hash, "retry-recovered");
});
test("four steps ④: a prepared table-check issue returns to ② and reorganizes once", async () => {
  stored = draft(fullForm({ processing: "table", checks: "逐条核对" }));
  prepareResult = { ...prepared(), checks_status: "failed", checks: [], issues: [{ code: "form_table_checks_required", field_keys: ["checks"], asset_id: null, message_template: "请先整理并核对逐项检查清单。", owner_ref: "skill_brief.scoped_table_checks" }] };
  await mount(true); await goStep(4);
  assert.ok(screen.getByText("表格检查项整理成功并确认后，才能试跑。请回到 ② 重新整理。"));
  const before = calls.filter(c => c.name === "prepare").length;
  await click("回 ② 重新整理检查项");
  assert.equal(currentStep(), 2);
  assert.equal(calls.filter(c => c.name === "prepare").length, before + 1);
  assert.equal(calls.filter(c => c.name === "prepare").at(-1)!.args[1].retry_checks, true);
  assert.ok(button("重新整理检查项"), "the explanation and retry remain available after another failed attempt");
});
for (const wrapped of [false, true]) test(`four steps ④: ${wrapped ? "wrapped" : "direct"} table-check rejection offers recovery through ②`, async () => {
  stored = draft(fullForm({ processing: "table", checks: "逐条核对" }));
  stored.assist = { understanding: { hash: checksHash, at: "earlier", revision: 0 } };
  await mount(true); await goStep(4);
  generationFailure = wrapped
    ? new api.ApiRequestError(422, "blocked", "form_platform_issues", undefined, { issues: [{ code: "form_table_checks_required" }] })
    : new api.ApiRequestError(422, "blocked", "form_table_checks_required");
  await click("生成试跑版本");
  assert.ok(screen.getByText("表格检查项还没整理好，请回到 ② 重新整理，成功后再试跑。"));
  assert.doesNotMatch(document.body.textContent || "", /form_table_checks_required|form_platform_issues/);
  const before = calls.filter(c => c.name === "prepare").length;
  prepareResult = { ...prepared(), checks_review_hash: "recovered-table-checks" };
  generationFailure = null; await click("回 ② 重新整理检查项");
  assert.equal(currentStep(), 2);
  assert.equal(calls.filter(c => c.name === "prepare").length, before + 1);
  assert.equal(calls.filter(c => c.name === "prepare").at(-1)!.args[1].retry_checks, true);
  await click("理解对了"); await goStep(4);
  assert.equal(!!screen.queryByRole("button", { name: "回 ② 重新整理检查项" }), false);
  await click("生成试跑版本");
  assert.equal(calls.filter(c => c.name === "generate").length, 2);
  assert.ok(stored.generation?.apply_result);
});
test("four steps ③: the result shape is laid out once ③ opens, edited, confirmed, and holds ④ back until then", async () => {
  fakeTimers();
  stored = draft({ ...emptyForm, purpose: "用途", input: "输入", output: "输出" }); await mount(true);
  await goStep(4);
  assert.ok(screen.getByText(shapeAlert)); assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, true);
  assert.equal(calls.some(c => c.name === "propose"), false, "nothing is laid out before ③ opens");
  await goStep(3);
  assert.deepEqual(calls.filter(c => c.name === "propose").map(c => c.args), [["draft-one", 0, null]]);
  const card = () => within(screen.getByTestId("shape-confirm"));
  assert.equal((card().getByLabelText("结论叫什么") as HTMLInputElement).value, "结论");
  fireEvent.click(card().getByRole("button", { name: "去掉选项 不合理" })); await settle();
  fireEvent.change(card().getByLabelText("加一种结论"), { target: { value: "部分合理" } });
  fireEvent.click(card().getByRole("button", { name: "加一种" })); await settle();
  assert.equal(card().queryByRole("button", { name: "去掉选项 不合理" }), null);
  assert.ok(card().getByRole("button", { name: "去掉选项 部分合理" }));
  assert.equal(calls.some(c => c.name === "confirm-shape"), false, "editing the shape writes nothing by itself");
  await click("样子对了，确认");
  const [id, revision, sent] = calls.find(c => c.name === "confirm-shape")!.args;
  assert.deepEqual([id, revision], ["draft-one", 0]);
  assert.deepEqual(sent, { ...shape(), conclusion: { label: "结论", options: ["合理", "部分合理"] } });
  assert.ok(calls.some(c => c.name === "get"), "the page reloads the confirmed draft");
  assert.equal(currentStep(), 4, "confirming moves on to ④");
  assert.equal(calls.filter(c => c.name === "propose").length, 1);
  assert.equal(!!screen.queryByText(shapeAlert), false);
  assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, false);
  assert.ok(stepLabels().includes("③ 看结果样子 ✓"));
  // The confirmation belongs to the output text it was made with.
  await goStep(2); await editSection("output", "输出：改过的栏目");
  assert.ok(stepLabels().includes("③ 看结果样子 · 要再看一眼"));
  await goStep(4);
  assert.ok(screen.getByText(shapeAlert)); assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, true);
  await advance(1600);
  const form = calls.filter(c => c.name === "update").at(-1)!.args[1].form;
  assert.equal("author_shape_confirmation" in form, false); assert.deepEqual(form.author_shape, sent);
  await goStep(3); assert.ok(card().getByText("描述里的输出要求改过了，结果样子要再看一眼、再确认一次。"));
});
test("four steps ③: a shape with an added item reads as confirmed once the server stores it with its defaults", async () => {
  stored = draft({ ...emptyForm, purpose: "用途", input: "输入", output: "输出" }); await mount(true); await goStep(3);
  const card = () => within(screen.getByTestId("shape-confirm"));
  fireEvent.click(card().getByRole("button", { name: "＋ 加一项" })); await settle();
  fireEvent.change(card().getByLabelText("加一种结论"), { target: { value: "没查成" } });
  assert.equal((card().getByRole("button", { name: "加一种" }) as HTMLButtonElement).disabled, true, "platform-only states are not author options");
  await click("样子对了，确认");
  assert.equal(currentStep(), 4);
  assert.equal(calls.find(c => c.name === "confirm-shape")!.args[2].fields[1].label, "新的一项");
  await goStep(3);
  assert.ok(card().getByText("结果样子已确认。改动后要重新确认。"));
  assert.equal(card().queryByRole("button", { name: "样子对了，确认" }), null);
  assert.ok(button("下一步：试一试并发布"));
});
test("four steps ③: pressing the current form keeps the items, and a one-sentence change starts from the shape on screen", async () => {
  stored = draft({ ...emptyForm, purpose: "用途", input: "输入", output: "输出" }); await mount(true); await goStep(3);
  const card = () => within(screen.getByTestId("shape-confirm"));
  fireEvent.click(card().getByRole("button", { name: "一份对象一行（表格）" })); await settle();
  assert.equal((card().getByLabelText("第1项名称") as HTMLInputElement).value, "问题");
  fireEvent.change(card().getByLabelText("第1项名称"), { target: { value: "存在的问题" } }); await settle();
  fireEvent.change(card().getByLabelText("或者用一句话改"), { target: { value: "再加一项建议" } });
  fireEvent.click(card().getByRole("button", { name: "改" })); await settle();
  const [, , change] = calls.filter(c => c.name === "propose").at(-1)!.args;
  assert.equal(change.request, "再加一项建议");
  assert.equal(change.shape.fields[0].label, "存在的问题", "the change is based on the author's own edit");
});
test("four steps ③ → ④: generating a trial version prepares the current text, then generates with the hash confirmed in ②", async () => {
  stored = draft({ ...emptyForm, purpose: "用途", input: "输入", checks: "核对重复用药", output: "输出" }); await mount(true);
  await click("理解对了"); await click("处理完了，下一步：确认结果样子");
  await click("样子对了，确认"); assert.equal(currentStep(), 4);
  const before = calls.length;
  await click("生成试跑版本");
  assert.deepEqual(calls.slice(before).map(c => c.name).filter(name => ["prepare", "generate"].includes(name)), ["prepare", "generate"]);
  assert.deepEqual(calls.find(c => c.name === "prepare" && c.args[1].expected_revision === 1)!.args, ["draft-one", { expected_revision: 1 }]);
  assert.deepEqual(calls.find(c => c.name === "generate")!.args, ["draft-one", { expected_revision: 1, prepared_hash: "server-hash", checks_review_hash: "checks-hash", review_mode: "organized" }]);
  assert.ok(button("开始试跑")); assert.ok(screen.getByTestId("trial-rounds"));
});
test("four steps ④: a checklist organized differently from the one confirmed in ② goes back to ② instead of generating", async () => {
  stored = draft(fullForm({ checks: "核对重复用药" })); stored.assist = { understanding: { hash: "checks-hash-before", at: "earlier", revision: 0 } };
  await mount(true); assert.equal(reviewStep().queryByText("你确认过了"), null);
  await goStep(4); await click("生成试跑版本");
  assert.equal(calls.some(c => c.name === "generate"), false);
  assert.ok(screen.getByText(/检查项整理得和你在 ② 确认的不一样了/));
  await click("回 ② 再确认一次"); assert.equal(currentStep(), 2);
  await click("理解对了"); await goStep(4); await click("生成试跑版本");
  assert.ok(calls.some(c => c.name === "generate")); assert.equal(!!screen.queryByText(/检查项整理得和你在 ② 确认的不一样了/), false);
});
test("four steps ④: marks saved in quick succession reach the server in order, so the later one stands", async () => {
  await generate(); await startTrial(); await readRuns();
  const run = () => within(within(screen.getByTestId("trial-rounds")).getByRole("article", { name: "试跑 处方正文" }));
  let release!: () => void;
  roundsGate = new Promise<void>(resolve => { release = resolve; });
  fireEvent.click(run().getByRole("button", { name: "对" })); await settle();
  fireEvent.click(run().getByRole("button", { name: "不对" })); await settle();
  await React.act(async () => { release(); await Promise.resolve(); }); await settle(); await readRuns();
  assert.equal(stored.assist!.trial_rounds!.at(-1)!.runs[0].verdict, "wrong");
  assert.ok(screen.getByText(/1 份你标了“不对”/));
});
test('trial comparison distinguishes the authored manual word from the reserved platform conclusion', () => {
  const {trialSummary} = require('./TrialRounds') as typeof import('./TrialRounds');
  const detail = (display: string) => trial({result_view:{source:'author', fields:[], sections:[{text:'相同摘要'}],
    conclusion:{display}}});
  const authored = trialSummary(detail('需人工'));
  const platform = trialSummary(detail('待人工判断'));
  assert.equal(authored.text, platform.text);
  assert.notEqual(authored.conclusion, platform.conclusion);
});

test("four steps ④: a result the platform left for a person is kept as 待人工判断, not as the option the model picked", async () => {
  await generate();
  const manualReason = "请逐条核对列出的问题。";
  preview = trial({
    result_status_facts: { kind: "check", state: "complete", has_issues: false, needs_manual: true, can_claim_clear: false },
    result_view: { schema: "result_view/v1", source: "author", kind: "row", show: "problems_only", state: "manual_required",
      state_label: "待人工判断", reasons: [manualReason], notes: [],
      attention: [{ text: manualReason, sources: ["reasons"], group: "manual" }],
      conclusion: { label: "结论", options: ["合理", "不合理"], value: "合理", display: "待人工判断" },
      fields: [], sections: [], refs: {}, revision: 0, stale_edits: [], editable: false },
  });
  await startTrial(); await readRuns();
  const main = within(screen.getByRole("region", { name: "试跑结果" }));
  const body = within(main.getByTestId("author-result"));
  assert.equal(main.getAllByText("需人工").length, 1);
  assert.equal(body.queryByText("需人工"), null);
  assert.equal(main.queryByText("待人工判断"), null);
  assert.equal(main.queryByText("合理"), null);
  assert.ok(within(body.getByRole("region", { name: "需人工核实" })).getByText(manualReason));
  assert.ok(main.getByText("作者原选项：合理"));
  const rounds = () => within(screen.getByTestId("trial-rounds"));
  fireEvent.click(within(rounds().getByRole("article", { name: "试跑 处方正文" })).getByRole("button", { name: "对" })); await settle();
  const save = rounds().getByRole("button", { name: /存为对照例子/ }) as HTMLButtonElement;
  assert.equal(save.disabled, true);
  const choice = rounds().getByRole("combobox", { name: "处方正文 你认定的结论" });
  assert.ok(within(choice).getByRole("option", { name: "平台核验结论：待人工判断" }));
  assert.ok(within(choice).getByRole("option", { name: "作者选项：合理" }));
  for (const value of ["待人工判断", "合理"]) {
    fireEvent.change(choice, { target: { value } }); await settle();
    assert.equal(save.disabled, false);
    fireEvent.click(save); await settle();
    assert.equal(calls.filter(c => c.name === "example").at(-1)!.args[1].conclusion, value);
  }
});
test("four steps ③: a one-sentence change on a confirmed shape shows the changed layout, not the saved one", async () => {
  stored = draft(shaped({ ...emptyForm, purpose: "用途", input: "输入", output: "输出" }));
  stored.assist = { shape_proposal: { revision: -1, at: "earlier", result: { status: "done", elapsed_s: 1, revision: -1, shape: shape(), suggestions: [], notes: [] } } };
  proposalResult = { status: "done", elapsed_s: 1, revision: 0, suggestions: [], notes: [],
    shape: { ...shape(), fields: [{ key: "f1", label: "存在的问题", type: "cited_text", options: [], multi: false, allow_empty: true }] } };
  await mount(true); await goStep(3);
  const card = () => within(screen.getByTestId("shape-confirm"));
  fireEvent.change(card().getByLabelText("或者用一句话改"), { target: { value: "问题改叫存在的问题" } });
  fireEvent.click(card().getByRole("button", { name: "改" })); await settle();
  assert.equal((card().getByLabelText("第1项名称") as HTMLInputElement).value, "存在的问题");
});
test("four steps ④: 不对 is kept at once, so a wrong trial can be saved as an example without asking the assistant", async () => {
  await generate(); await startTrial(); await readRuns();
  const run = () => within(within(screen.getByTestId("trial-rounds")).getByRole("article", { name: "试跑 处方正文" }));
  fireEvent.click(run().getByRole("button", { name: "不对" })); await settle();
  assert.equal(stored.assist!.trial_rounds!.at(-1)!.runs[0].verdict, "wrong");
  assert.equal(calls.filter(c => c.name === "diagnose").length, 0);
});
test("four steps ④: when the run did not read the right pages, 重跑看看 reruns just that material on the same version", async () => {
  diagnosisResult = { status: "done", run_id: "preview-one", cause: "material_gap", cause_label: "病历或材料里没写或没读到", evidence: "这次没读到第12页",
    action: "check_material" };
  await generate(); await startTrial(); await readRuns();
  const run = () => within(within(screen.getByTestId("trial-rounds")).getByRole("article", { name: "试跑 处方正文" }));
  fireEvent.click(run().getByRole("button", { name: "不对" })); await settle();
  fireEvent.change(run().getByPlaceholderText(/疗程只有 4 天/), { target: { value: "第12页写了奥美拉唑" } }); await settle();
  fireEvent.click(run().getByRole("button", { name: "让助手看看原因" })); await settle();
  assert.ok(run().getByText(/可以重跑看看，或换一份材料/));
  const generated = calls.filter(c => c.name === "generate").length;
  const parent = within(screen.getByTestId("trial-rounds"));
  const firstAnchor = run().getByRole("link", { name: "查看上方结果" }).getAttribute("href");
  assert.equal(firstAnchor, "#authoring-trial-result-preview-one");
  assert.match(document.getElementById(firstAnchor!.slice(1))!.textContent!, /实际试跑答案/);
  previewsById["rerun-one"] = trial({ run_id: "rerun-one", output: "重跑后得到的新结果" });
  fireEvent.click(run().getByRole("button", { name: "重跑看看" })); await settle(); await readRuns();
  const reruns = calls.filter(c => c.name === "rerun");
  assert.equal(reruns.length, 1);
  assert.equal(calls.filter(c => c.name === "generate").length, generated, "the same version is run again");
  const rounds = stored.assist!.trial_rounds!;
  assert.deepEqual(rounds.at(-1)!.runs.map(r => r.run_id), ["preview-one", "rerun-one"]);
  // The rerun is kept as the version's trial, as a run started from the trial panel is.
  assert.ok(calls.some(c => c.name === "update" && c.args[1].preview_run_id === "rerun-one"));
  const [first, second] = parent.getAllByRole("article", { name: "试跑 处方正文" });
  assert.equal(within(first).getByRole("link", { name: "查看本次结果" }).getAttribute("href"), "/skill-runs/preview-one");
  const latestAnchor = within(second).getByRole("link", { name: "查看上方结果" }).getAttribute("href");
  assert.equal(latestAnchor, "#authoring-trial-result-rerun-one");
  assert.match(document.getElementById(latestAnchor!.slice(1))!.textContent!, /重跑后得到的新结果/);
  assert.equal(document.getElementById(firstAnchor!.slice(1)), null);
});
test("step ④ keeps a published issue and the author's editable option while the round avoids the same summary", async () => {
  const missingBasis = "本次没有可读取的参考资料，未进行参考资料检索。";
  preview = trial({
    basis_material_unavailable: true,
    warnings: [missingBasis],
    result_status_facts: {kind:"check", state:"incomplete", has_issues:true, needs_manual:false, can_claim_clear:false},
    result_view: {schema:"result_view/v1", source:"author", kind:"row", show:"problems_only", state:"done",
      state_label:"", reasons:[], notes:[], revision:0, stale_edits:[], editable:true, organized:true,
      attention:[{text:missingBasis, sources:["warnings"], group:"manual"},
        {text:"有一条原文没能读取。", sources:["coverage_gap"], group:"coverage"}],
      attention_technical:["tool_runtime_search_skill_kb_no_readable_docs"],
      conclusion:{label:"结论", options:["ok","需复核"], value:"ok", display:"未完成"},
      fields:[{key:"problem",label:"缺少单位",type:"text",value:"请核对原表。",sources:["F1"],options:[],multi:false,unverified:false}],
      sections:[], refs:{F1:{source_kind:"receipt",document_name:"合成表.pdf",page_no:2,quote:"这一行没有单位。"}},
    },
  });
  await generate(); await startTrial(); await readRuns();
  const main = within(screen.getByRole("region", { name: "试跑结果" }));
  assert.equal(main.getAllByText("有问题").length, 1);
  assert.ok(main.getByText("有一条原文没能读取。"));
  assert.ok(main.getByText(/这次没有可查阅的依据资料/));
  assert.equal(main.queryByText(missingBasis), null);
  assert.equal(main.queryByText("技术详情"), null);
  assert.ok(main.getByRole("button", {name:"改结论"}));
  fireEvent.click(main.getByRole("button",{name:"合成表.pdf 第2页"}));
  assert.ok(main.getByText("这一行没有单位。"));
  const issue = within(main.getByRole("heading", {name:"缺少单位"}).closest("section")!);
  fireEvent.click(issue.getByRole("button", {name:"修改此段"}));
  const editor = issue.getByRole("textbox", {name:"修改内容"}) as HTMLTextAreaElement;
  assert.equal(editor.value, "请核对原表。");
  fireEvent.change(editor, {target:{value:"请核对原表中的单位。"}});
  assert.equal(editor.value, "请核对原表中的单位。");
  fireEvent.click(issue.getByRole("button", {name:"取消"}));
  fireEvent.click(main.getByRole("button",{name:"改结论"}));
  assert.ok(main.getByRole("button",{name:"ok"}));
  const round = within(screen.getByTestId("trial-rounds"));
  assert.ok(round.getByRole("link",{name:"查看上方结果"}));
  assert.equal(round.queryByText("ok"), null);
  assert.equal(round.queryByText("有问题"), null);
  fireEvent.click(main.getByRole("button",{name:"去选依据资料"})); await settle();
  assert.equal(pickerProps.open,true);
  assert.ok(screen.getByRole("button",{name:/查原文、标出处/}));
});
test("step ④ deduplicates the missing draft basis only for the same verified trial scope", async () => {
  for (const [warning, emptyScope] of [[false, false], [true, false], [true, true]] as const) {
    await generate();
    assert.ok(checklist().includes("当前草稿还没选依据资料。"));
    preview = trial({ basis_material_unavailable: warning, basis_scope_empty: emptyScope });
    await startTrial();
    const main = within(screen.getByRole("region", { name: "试跑结果" }));
    assert.equal(checklist().includes("当前草稿还没选依据资料。"), !emptyScope);
    assert.equal(!!main.queryByText(/这次没有可查阅的依据资料/), warning && !emptyScope);
    assert.equal(!!main.queryByText(/当前草稿还没选依据资料，这次试跑没有使用依据资料/), emptyScope);
    cleanup();
  }
});
test("step ④ opens existing workflow parts and child results before the final text exists", async () => {
  await generate();
  preview = trial({ output: null, workflow_trace: {format: "general_workflow_v2", nodes: [
    {node_id:"first-part", type:"skill", status:"success", label:"已检查的部分", child_run_id:"child-studio", child_run_purpose:"studio_eval"},
  ]}});
  previewsById["child-studio"] = trial({run_id: "child-studio", output:"子运行保存的正文"});
  await startTrial();
  const main = within(screen.getByRole("region", { name: "试跑结果" }));
  const part = within(main.getByRole("region", {name:"已检查的部分"}));
  assert.ok(part.getByText("子运行保存的正文"));
  assert.equal(part.getByRole("link", {name:"打开该部分完整结果"}).getAttribute("href"), "/skill-runs/child-studio");
});
test("step ④ keeps a standalone public limit reason and the authorized numbers", async () => {
  const limits = {visibility_version:1, message:"资料太多，部分内容没查完。",
    info_messages:["已保留查完的部分。"], frozen_ref:null,
    hits:[{code:"fixture_limit", raw_codes:["fixture_limit"], limit_key:"fixture", phase:"run",
      effective_value:73, unit:"files", used:70, attempted:4, reserved:2, measurement:"files",
      source:"frozen", origin:"environment", enforced:true, effect:"incomplete",owner:{},constraints:[],unfinished:[],
      next_step:{action:"review", available:true, text:"请核对没查完的内容。"},evidence_refs:[]}]};
  for (const role of ["member", "admin"] as const) {
    trialRole = role;
    await generate();
    preview = trial({ output:null, technical_access:role === "admin",
      result_completion:{state:"incomplete",label:"未完成",runtime_limits:limits} });
    await startTrial();
    const main = within(screen.getByRole("region", { name: "试跑结果" }));
    assert.ok(main.getByText("资料太多，部分内容没查完。"));
    assert.ok(main.getByText("已保留查完的部分。"));
    assert.equal(main.queryByText(/实际上限/), null);
    if (role === "admin") {
      const details = main.getByText("技术详情").closest("details")!;
      details.open = true;
      fireEvent(details, new dom.window.Event("toggle"));
      await settle();
      assert.ok(main.getByText("限额技术详情"));
      assert.ok(main.getByText(/实际上限：73 文件/));
    } else {
      assert.equal(main.queryByText("技术详情"), null);
    }
    cleanup();
  }
});
test("step ④ shows the reason on imported skills and only links to an editable source picker", async () => {
  for (const editable of [false, true]) {
    stored = draft({...emptyForm,name:"导入资料示例",body:"原正文"});
    stored.preserved_runtime = {runtime_mode:"deep_agent", reference_editable:editable, files:[]};
    stored.generation = {...prepared(), apply_result:{skill_id:"skill-one",version_id:"version-one",editor_url:"/skills/skill-one/edit"}, preview_run_id:"preview-one"};
    preview = trial({basis_material_unavailable:true});
    await mount(true);
    const main = within(screen.getByRole("region", {name:"试跑结果"}));
    assert.ok(main.getByText(/这次没有可查阅的依据资料/));
    const choose = main.queryByRole("button",{name:"去选依据资料"});
    assert.equal(!!choose,editable);
    if (choose) {
      fireEvent.click(choose); await settle();
      assert.equal(pickerProps.open,true);
    }
    cleanup();
  }
});
test("four steps ④: each trial lands in this round; marking it right or wrong, with the assistant's reason, is saved as trial_rounds", async () => {
  diagnosisResult = { status: "done", run_id: "preview-one", cause: "rule_gap", cause_label: "规则没写到", evidence: "规则里没写短程用药怎么算",
    edit: { section: "notes", op: "append", find: "", text: "短程用药可以直接停" }, action: "" };
  await generate(); await startTrial(); await readRuns();
  assert.deepEqual(calls.filter(c => c.name === "rounds")[0].args, ["draft-one", [{ version_id: "version-one", change: "",
    runs: [{ run_id: "preview-one", label: "处方正文", input: { inputs: { input: "处方正文" }, input_files: [] }, verdict: null }] }]]);
  const run = () => within(within(screen.getByTestId("trial-rounds")).getByRole("article", { name: "试跑 处方正文" }));
  fireEvent.click(run().getByRole("button", { name: "对" })); await settle();
  assert.equal(calls.filter(c => c.name === "rounds").at(-1)!.args[1][0].runs[0].verdict, "right");
  assert.ok(checklist().includes("草稿登记了 1 次试跑"));
  fireEvent.click(run().getByRole("button", { name: "不对" })); await settle();
  fireEvent.click(run().getByRole("radio", { name: "结论不对" })); await settle();
  fireEvent.change(run().getByPlaceholderText(/疗程只有 4 天/), { target: { value: "短程用药不算问题" } }); await settle();
  fireEvent.click(run().getByRole("button", { name: "让助手看看原因" })); await settle();
  assert.deepEqual(calls.find(c => c.name === "diagnose")!.args, ["draft-one", { run_id: "preview-one", kind: "conclusion", text: "短程用药不算问题" }]);
  const saved = calls.filter(c => c.name === "rounds").at(-1)!.args[1][0].runs[0];
  assert.deepEqual([saved.verdict, saved.feedback, saved.diagnosis], ["wrong", { kind: "conclusion", text: "短程用药不算问题" }, { cause: "规则没写到", evidence: "规则里没写短程用药怎么算" }]);
  assert.ok(run().getByText("助手判断：规则没写到"));
  assert.ok(checklist().includes("草稿登记了 1 次试跑，1 份你标了“不对”"));
  // Taking the assistant's fix writes it into the description, so the trial is now out of date.
  fireEvent.click(run().getByRole("button", { name: "照这样改" })); await settle();
  assert.ok(within(screen.getByTestId("authoring-trial")).getByText("草稿已过期，需重新生成后再试跑"));
  await goStep(2); assert.equal(sectionText("notes"), "短程用药可以直接停");
});
test("four steps ④: before publishing the trial lists what was confirmed, left or tried; after publishing it says where the skill is used", async () => {
  await generate();
  assert.deepEqual(checklist(), ["结果样子已确认", "当前草稿还没选依据资料。", "发布前须用当前版本完成可核对的试跑。"]);
  await startTrial();
  assert.deepEqual(checklist(), ["结果样子已确认", "草稿登记了 1 次试跑", "当前草稿还没选依据资料。", "当前版本已有可核对的试跑结果。"]);
  assert.equal(!!screen.queryByRole("region", { name: "发布后怎么用" }), false);
  await click("发布能力"); fireEvent.click(screen.getByRole("checkbox", { name: "我已看过检查项和试跑结果" })); await settle();
  await click("确认发布"); assert.ok(screen.getByText("已发布。可在能力页查看和使用。"));
  assert.equal(!!screen.queryByRole("region", { name: "发布前" }), false);
  const used = within(screen.getByRole("region", { name: "发布后怎么用" }));
  assert.equal(used.getByRole("link", { name: "打开运行页" }).getAttribute("href"), "/skills/skill-one/run");
  assert.equal(used.getByRole("link", { name: "打开运行记录" }).getAttribute("href"), "/skill-runs?skill_id=skill-one");
  assert.ok(stepLabels().includes("④ 试一试并发布"));
  cleanup(); versionPublished = true; await mount(true);
  assert.ok(screen.getByRole("region", { name: "发布后怎么用" })); assert.equal(!!screen.queryByRole("region", { name: "发布前" }), false);
});
test("four steps ④: suggestions left with 先不管 and a document chosen in ② are listed before publishing", async () => {
  fakeTimers(); reviewResult = review();
  stored = draft(fullForm({ purpose: "每天处理一份材料。", checks: "逐条看是否对得上", output: "结果给负责人看" })); stored.assist = { understanding: { hash: checksHash, at: "earlier", revision: 0 } };
  await mount(true);
  fireEvent.click(suggestion(1).getByRole("button", { name: "先不管" })); await settle();
  fireEvent.click(suggestion(2).getByRole("button", { name: "采用这句" })); await settle();
  fireEvent.click(suggestion(2).getByRole("button", { name: "写进“检查项和判断规则”" })); await settle();
  fireEvent.click(suggestion(3).getByRole("button", { name: "先不管" })); await settle();
  fireEvent.click(reviewStep().getByRole("button", { name: "选上" })); await settle();
  assert.ok(stepLabels().includes("② 核对做法 · 2 条先不管"));
  await advance(1600);
  assert.deepEqual(calls.filter(c => c.name === "update").at(-1)!.args[1].form.basis_file_ids, ["label"]);
  await click("处理完了，下一步：确认结果样子"); await click("下一步：试一试并发布");
  await click("生成试跑版本"); await advance(50);
  assert.deepEqual(checklist(), ["结果样子已确认", "依据资料已选 1 份",
    "第 1 条建议你选了先不管：运行时可能看错对象", "第 3 条建议你选了先不管：结果可能不稳",
    "发布前须用当前版本完成可核对的试跑。"]);
});
test("four steps ④: a version reopened with a started but unconfirmed result shape waits for ③", async () => {
  stored = draft({ ...emptyForm, name: "原能力", purpose: "原用途", input: "原输入", output: "原输出", author_shape: shape() });
  stored.last_applied_generation = { ...prepared(), apply_result: { skill_id: "skill-one", version_id: "published-version", editor_url: "/skills/skill-one/edit" } };
  window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=published-version");
  render(<FormPage />); await settle();
  assert.ok(stepLabels().includes("③ 看结果样子 · 要再看一眼"));
  await goStep(2); await editSection("notes", "新的原文"); await goStep(4);
  assert.ok(screen.getByText(shapeAlert));
  assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, true);
});

// ---- Defects found while rewriting these tests, fixed on the page ----
test("four steps ④: a version reopened without any result shape keeps its old result and can still generate", async () => {
  stored = draft({ ...emptyForm, name: "原能力", purpose: "原用途", input: "原输入", output: "原输出" });
  stored.last_applied_generation = { ...prepared(), apply_result: { skill_id: "skill-one", version_id: "published-version", editor_url: "/skills/skill-one/edit" } };
  window.history.replaceState(null, "", "/skill-studio/create?skill_id=skill-one&version_id=published-version");
  render(<FormPage />); await settle();
  await goStep(2); await editSection("notes", "新的原文"); await goStep(4);
  assert.equal(!!screen.queryByText(shapeAlert), false);
  assert.equal((button("生成试跑版本") as HTMLButtonElement).disabled, false);
});
test("four steps ②: the section being typed in stays editable while autosave and the checklist refresh run", async () => {
  fakeTimers();
  stored = draft({ ...emptyForm, purpose: "用途" }); await mount(true);
  await editSection("purpose", "用途，补一句");
  delayedSave = () => new Promise(() => undefined);
  await advance(1600);
  assert.ok(calls.some(c => c.name === "update"));
  assert.equal((document.getElementById("doc-purpose") as HTMLTextAreaElement).disabled, false);
});
test("four steps ④: after taking a fix from the first round, that round can be rerun on the new description", async () => {
  diagnosisResult = { status: "done", run_id: "preview-one", cause: "rule_gap", cause_label: "规则没写到", evidence: "规则里没写短程用药怎么算",
    edit: { section: "notes", op: "append", find: "", text: "短程用药可以直接停" }, action: "" };
  await generate(); await startTrial(); await readRuns();
  const run = () => within(within(screen.getByTestId("trial-rounds")).getByRole("article", { name: "试跑 处方正文" }));
  fireEvent.click(run().getByRole("button", { name: "不对" })); await settle();
  fireEvent.change(run().getByPlaceholderText(/疗程只有 4 天/), { target: { value: "短程用药不算问题" } }); await settle();
  fireEvent.click(run().getByRole("button", { name: "让助手看看原因" })); await settle();
  fireEvent.click(run().getByRole("button", { name: "照这样改" })); await settle();
  assert.ok(within(screen.getByTestId("trial-rounds")).getByRole("button", { name: /用新描述重跑这 1 份/ }));
});
test("a brand-new draft's first autosave on ① keeps the author on ①", async () => {
  fakeTimers(); await openStepOne();
  fireEvent.click(screen.getByRole("radio", { name: /表格逐行或分组/ })); await advance(1600);
  assert.ok(calls.some(c => c.name === "create"));
  assert.equal(currentStep(), 1);
});

test('③ batch report requirement is saved on batch-capable forms and editing it voids confirmation', async () => {
  fakeTimers();
  stored = draft(shaped({ ...emptyForm, processing: 'table', purpose: '用途', input: '表格', output: '输出' }));
  await mount(true); await goStep(3);
  const label = '批量跑完后的汇总报告要求（可不填，不填就出默认汇总）';
  fireEvent.change(screen.getByLabelText(label), { target: { value: '按科室统计' } }); await settle();
  await advance(1600);
  assert.deepEqual((stored.form as AbilityAuthoringFormInput).batch_report, { requirement: '按科室统计' });
  assert.equal((stored.form as AbilityAuthoringFormInput).author_shape_confirmation, undefined);
  assert.ok(within(screen.getByTestId('shape-confirm')).getByRole('button', { name: '样子对了，确认' }));
});

test('③ single material forms hide batch report requirements', async () => {
  stored = draft({ ...emptyForm, processing: 'material', purpose: '用途', input: '材料', output: '输出' });
  await mount(true); await goStep(3);
  assert.equal(!!screen.queryByLabelText('批量跑完后的汇总报告要求（可不填，不填就出默认汇总）'), false);
});


// The material controls move forward; the same form, operation log and expiry rules remain in use.
for (const role of assetRoles.filter(role => ["input_sample", "output_sample", "template", "reference"].includes(role.key))) {
  test(`homepage accepts ${role.key} before a draft exists and keeps it across all four steps`, async () => {
    fakeTimers(); describeResult = described();
    await openNew();
    const text = "我的需求，上传文件时也要保留";
    fireEvent.change(describeBox(), { target: { value: text } });
    const materials = () => within(screen.getByRole("region", { name: "随附文件" }));
    assert.equal(materials().getAllByRole("button").filter(button => !button.closest("details")).length, 4);
    await click(role.title);
    fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["text"], "sample.md")] } }); await settle();
    const dialog = within(screen.getByRole("dialog"));
    assert.equal(dialog.getByRole("combobox").textContent, role.title);
    assert.equal(calls.some(c => c.name === "create"), false);
    await click("确认用途"); await advance(1600);
    assert.equal(describeBox().value, text, "saving the first attachment does not close or reset the description");
    assert.deepEqual(stored.form.assets, [{ file_id: "uploaded", role: role.key }]);
    assert.equal(new URL(window.location.href).searchParams.get("draft_id"), "draft-one");
    await click("帮我整理"); await advance(50);
    assert.equal(currentStep(), 2);
    assert.ok(screen.getByText("核对做法时，只看你写的要求。"));
    assert.ok(materials().getByText("sample.md"));
    const shapeFile = ["output_sample", "template"].includes(role.key);
    for (const step of [1, 3, 4]) {
      await goStep(step);
      // ③ lists only the files people compare the result shape against.
      if (step === 3 && !shapeFile) assert.equal(materials().queryByText("sample.md"), null);
      else {
        assert.ok(materials().getByText("sample.md"));
        assert.equal(materials().getByRole("combobox").textContent, role.title);
      }
      if (step === 3) {
        assert.ok(screen.getByText("请自己对照；系统不会自动按模板套格式。"));
        assert.ok(materials().getByRole("button", { name: "空白表格/报告模板" }));
        if (["output_sample", "template"].includes(role.key)) {
          assert.ok(materials().getByRole("button", { name: "预览 sample.md" }));
          assert.ok(materials().getByRole("button", { name: "下载 sample.md" }));
        }
      }
    }
    assert.deepEqual(stored.form.assets, [{ file_id: "uploaded", role: role.key }]);
    const generated = screen.getByText("查看平台生成的内容").closest("details")!;
    assert.equal(generated.querySelector('[aria-label="随附文件"]'), null);
    assert.equal(!!screen.queryByText("更多设置：随附文件、查看平台生成的内容"), false);
    const advanced = screen.getByText("高级").closest("details")!;
    assert.equal(advanced.open, false);
    assert.ok(within(advanced).getByRole("button", { name: "脚本", hidden: true }));
    assert.ok(within(advanced).getByRole("button", { name: "自定义使用说明（README）", hidden: true }));
  });
}

test("changing an attachment role clears prepared state, advances revision and keeps the trial old after save", async () => {
  fakeTimers();
  await generate({ assets: [{ file_id: "binary", role: "template" }] });
  const revision = stored.revision;
  const card = () => within(screen.getByTestId("authoring-trial"));
  const materials = within(screen.getByRole("region", { name: "随附文件" }));
  fireEvent.keyDown(materials.getByRole("combobox"), { key: "ArrowDown" }); await settle();
  fireEvent.click(screen.getByRole("option", { name: "期望结果示例" })); await settle();
  assert.ok(card().getByText("草稿已过期，需重新生成后再试跑"));
  await advance(1600);
  assert.equal(stored.revision, revision + 1);
  assert.equal(stored.form.assets[0].role, "output_sample");
  assert.equal(stored.generation, undefined);
  assert.ok(card().getByText("草稿已过期，需重新生成后再试跑"));
  assert.ok(screen.getByText("期望结果示例或模板改过后，请核对③的结果样子。"));
  assert.equal(calls.filter(c => c.name === "generate").length, 1);
});

test("unclassified inherited attachments stay visible with explicit deletion and replacement, alongside linked originals", async () => {
  fakeTimers();
  const old = { asset_ref: "unknown-ref", path: "old/custom.bin", sha256: "a".repeat(64), size_bytes: 8 };
  const linked = { ...old, asset_ref: "linked-ref", path: "references/原参考.txt", source_file_id: "old-library" };
  stored.preserved_runtime = { runtime_mode: "deep_agent", body: "正文", files: [old, linked] } as any;
  stored.form = { ...emptyForm, body: "正文", assets: [{ file_id: "binary", role: "template" }] };
  await mount(true);
  const materials = within(screen.getByRole("region", { name: "随附文件" }));
  assert.ok(materials.getByText("custom.bin", { selector: "p" }));
  assert.ok(materials.getByText("原参考.txt", { selector: "p" }));
  assert.ok(materials.getByText("原有附件", { selector: "span" }));
  const options = materials.getByLabelText("替换目标 报告.xlsx") as HTMLSelectElement;
  assert.deepEqual([...options.options].map(o => o.value), ["", old.asset_ref, linked.asset_ref]);
  await click("从新版本删除 custom.bin"); await advance(1600);
  assert.equal((stored.form as AbilityAuthoringFormInput).asset_operations?.[0].target_ref, old.asset_ref);
});

test("an existing library-only file still requires explicit addition to the new version", async () => {
  fakeTimers();
  stored = draft(fullForm({ assets: [{ file_id: "binary", role: "template" }] }));
  prepareResult = { ...prepared(), external_assets: [{ file_id: "binary", role: "template", name: "报告.xlsx", status: "library_only", message: "" }] };
  await mount(true);
  await click("显式添加到新版本"); await advance(1600);
  assert.equal((stored.form as AbilityAuthoringFormInput).asset_operations?.[0].action, "add");
  assert.equal((stored.form as AbilityAuthoringFormInput).asset_operations?.[0].file_id, "binary");
});


test("sections offer show-all by default and the same visibility choice; changing it requires confirmation", async () => {
  stored = draft(shaped({ ...emptyForm, name: "报告能力", output: "分节报告" }));
  (stored.form as any).author_shape = { ...shape(), kind: "sections", show: "all", fields: [], sections: [{ key: "s1", title: "综合评价", cited: true }] };
  await mount(true);
  fireEvent.click(screen.getByRole("button", { name: /③ 看结果样子/ })); await settle();
  const card = within(screen.getByTestId("shape-confirm"));
  assert.ok(card.getByText("没问题的方面要写出来吗？"));
  assert.ok(card.getByRole("button", { name: "每个方面都写" }).className.includes("bg-primary"));
  assert.ok(card.getByText("结果样子已确认。改动后要重新确认。"));
  fireEvent.click(card.getByRole("button", { name: "只写有问题的" }));
  assert.ok(card.getByRole("button", { name: "样子对了，确认" }));
  fireEvent.click(card.getByRole("button", { name: "样子对了，确认" })); await settle();
  assert.equal(calls.filter(c => c.name === "confirm-shape").at(-1)!.args[2].show, "problems_only");
});

test('a rules draft reviews package context and confirms its readonly result layout without a prose proposal', async () => {
  stored=draft(shaped({...emptyForm,name:'本院评分',output:'报告'}));
  (stored.form as AbilityAuthoringFormInput).decision={schema_version:'decision/v1',title:'本院规则',inputs:[{id:'score',label:'总分',type:'number',source:'user_field'}],calculations:[{id:'subtotal',label:'某章小计',group:'某章',op:'sum',terms:[{ref:'score'}],max:100}],checks:[],manual:[],
    conclusion:{label:'建议',options:[{id:'yes',label:'通过'}],mode:'disjoint',unmatched:'manual',rows:[{id:'r',label:'达到70分',when:{op:'gte',left:{ref:'score'},right:{literal:70}},result:'yes'}]}};
  stored.decision_validation={valid:true,errors:[],hints:[]};stored.decision_hash='a'.repeat(64);
  stored.assist={shape_proposal:{revision:0,at:'earlier',result:{status:'done',shape:shape(),notes:[],suggestions:['作者没写推荐建议的固定选项，也没说按哪些维度逐项给分']}}} as any;
  await mount(true);
  assert.ok(screen.getByText('规则包已定义：通过'));
  assert.match(screen.getByLabelText('规则包审阅上下文').textContent,/章节与条目、使用者填写项/);
  assert.deepEqual(calls.filter(c=>c.name==='review').map(c=>c.args),[['draft-one',0]]);
  fireEvent.click(screen.getByRole('button',{name:/③ 看结果样子/}));await settle();
  assert.ok(screen.getByRole('tab',{name:'评分规则'}));assert.ok(screen.getByRole('tab',{name:'结果样子'}));
  assert.ok(screen.getByRole('button',{name:'确认，下一步：试一试并发布'}));
  fireEvent.mouseDown(screen.getByRole('tab',{name:'结果样子'}),{button:0,ctrlKey:false});await settle();
  const card=within(screen.getByTestId('shape-confirm'));
  assert.match(card.getByLabelText('规则包结果样子').textContent,/结论选项：通过.*某章小计（满分 100）/);
  assert.equal(card.queryByText(/作者没写推荐建议/),null);
  assert.equal(card.queryByRole('textbox'),null);
  assert.equal(card.queryByRole('button',{name:'按描述排结果样子'}),null);
  assert.equal(calls.some(c=>c.name==='propose'),false);
  fireEvent.click(card.getByRole('button',{name:'样子对了，确认'}));await settle();
  assert.equal(calls.filter(c=>c.name==='confirm-shape').length,1);
  assert.deepEqual(calls.find(c=>c.name==='confirm-shape')!.args[2].sections.map((s:any)=>s.title),['结论','各章小计与总分','转人工原因与出处','计算明细']);
  fireEvent.mouseDown(screen.getByRole('tab',{name:'结果样子'}),{button:0,ctrlKey:false});await settle();
  assert.ok(within(screen.getByTestId('shape-confirm')).getByText('结果样子已确认。'));
});


test('deterministic rule answer adopts returned revision without refetch',async()=>{
  stored=draft(shaped({...emptyForm,name:'本院评分',output:'报告'}));
  const f=stored.form as AbilityAuthoringFormInput;
  f.decision={schema_version:'decision/v1',title:'本院规则',inputs:[{id:'score',label:'总分',instruction:'填写总分',type:'number'}],calculations:[],checks:[],manual:[],
    conclusion:{label:'建议',options:[{id:'yes',label:'通过'}],mode:'disjoint',unmatched:'manual',rows:[{id:'r',label:'达到70分',when:{op:'gte',left:{ref:'score'},right:{literal:70}},result:'yes'}]}};
  f.questions=[{id:'confirm_score',rule_id:'score',question:'是否保持现有规则？',quote:'',options:['维持原样','调整'],status:'open'}];
  stored.decision_validation={valid:true,errors:[],hints:[]};stored.decision_hash='a'.repeat(64);
  const mockApi=require('@/lib/api'),original=mockApi.setDecisionQuestionAnswer;
  mockApi.setDecisionQuestionAnswer=async(...args:any[])=>{
    calls.push({name:'rule-answer',args});
    const next=clone(stored);next.revision+=1;(next.form as AbilityAuthoringFormInput).questions![0]={...f.questions![0],status:'answered',answer:'维持原样'};
    // GET deliberately remains old: the action response is authoritative.
    return next;
  };
  try {
    await mount(true);fireEvent.click(screen.getByRole('button',{name:/③ 看结果样子/}));await settle();
    fireEvent.click(screen.getByRole('button',{name:'去确认'}));
    const before=calls.filter(c=>c.name==='get').length;
    fireEvent.click(screen.getByLabelText('维持原样'));fireEvent.click(screen.getByRole('button',{name:'确定'}));await settle();
    assert.ok(screen.getByText('评分规则中的问题已处理，请核对结果样子后继续。'));
    assert.equal(screen.queryByText(/还有 1 处需要确认/),null);
    assert.equal(calls.filter(c=>c.name==='get').length,before);
  }finally{mockApi.setDecisionQuestionAnswer=original;}
});

test('waiting draft resumes at upload even with a generated version and the list shows its stale marker',async()=>{
  stored=draft(fullForm());stored.assist={decision_package_wait:{revision:0,at:'earlier',stale:true}};
  stored.waiting_for_rule_package=true;stored.rule_package_wait_stale=true;
  stored.generation=prepared();stored.generation.apply_result={skill_id:'skill-one',version_id:'version-one',editor_url:'/skills/skill-one/edit'};
  await mount(true);await settle();
  assert.ok(screen.getByText('按固定规则评分或判断'));
  assert.ok(screen.getByText(/之前请人整理的规则包可能过期/));
  assert.ok(screen.getByRole('button',{name:/② 核对做法/}).getAttribute('aria-current'));
  await click('继续填写');assert.ok(screen.getByRole('button',{name:/等待规则包（可能过期）/}));
});

test('waiting for a package does not block ordinary generation and trial',async()=>{
  stored=draft(fullForm());stored.assist={understanding:{hash:checksHash,at:'earlier',revision:0},decision_package_wait:{revision:0,at:'earlier',stale:true}};
  await mount(true);await goStep(4);await click('生成试跑版本');
  assert.ok(calls.some(c=>c.name==='generate'));
  await startTrial();assert.ok(button('发布能力'));
});

test("EX-003 dropped stream follows run_id past a still-running read to the actual terminal", async () => {
  fakeTimers(); await generate(); await startTrial();
  preview = trial({ status: "running", output: null });
  await React.act(async () => { runnerProps.onSavedVersionRunChange({ runId: preview.run_id, running: false, detail: clone(preview), error: "流已断开" }); });
  await advance(2500);
  assert.equal(!!screen.queryByText(/本页已停止自动读取/), false);
  preview = trial({ output: "断流后的真实结果" });
  await advance(2500);
  assert.ok(within(screen.getByTestId("trial-compare")).getByText("断流后的真实结果"));
  assert.ok(screen.getByRole("button", { name: "发布能力" }));
});


test("EX-001 real missing input/output is handled in review before result layout", async () => {
  stored = draft(fullForm({ input: "", output: "" }));
  await mount(true); await goStep(2);
  assert.ok(screen.getByText(/请先补全：输入说明、输出要求/));
  assert.equal((screen.getByRole("button", { name: "处理完了，下一步：确认结果样子" }) as HTMLButtonElement).disabled, true);
});

// Creation regression: use the actual FormPage, legacy editor and light questionnaire.
// Any unmocked transport throws above; no test may reach a model or the business DB.
async function rootCreation() {
  window.history.replaceState(null, '', '/skill-studio/create');
  render(<FormPage />); await settle();
}
test('batch organize adopts actual server defaults and stays idle across six autosave periods',async()=>{
  fakeTimers();
  const batch = saveFixtures.find((item:any)=>item.route==='batch');
  describeResult=batch.describe;
  const single = {...emptyForm, ...batch.describe.sections, name: batch.describe.name, processing: 'table',
    authoring_entry: {...batch.client.authoring_entry, route: 'table'}};
  canonicalFixture={...batch, client: single, server:{...single, mode:'ability', record_variant:'general_record_check', asset_operations:[]}};
  await rootCreation();fireEvent.change(describeBox(),{target:{value:canonicalFixture.entry_client.authoring_entry.original_text}});
  await click('帮我整理');assert.equal(currentStep(),2);
  assert.notEqual(stored.form.mode,'workflow');
  assert.equal(stored.form.authoring_entry?.route,'table');
  assert.deepEqual(stored.form,canonicalFixture.server);
  await advance(1500*6);
  assert.equal(calls.filter(c=>c.name==='create').length,1);assert.equal(calls.filter(c=>c.name==='update').length,1);
  const event=new window.Event('beforeunload',{cancelable:true});window.dispatchEvent(event);assert.equal(event.defaultPrevented,false);
});
test('rapid description input across first autosave and URL replacement stays on step one without an update loop',async t=>{
  const depthWarnings:string[]=[];const previousError=console.error;
  console.error=(...args:unknown[])=>{if(args.some(value=>/Maximum update depth exceeded/.test(String(value))))depthWarnings.push(args.map(String).join(' '));previousError(...args);};
  t.after(()=>{console.error=previousError;});
  fakeTimers();window.history.replaceState(null,'','/skill-studio/create');
  render(<React.StrictMode><FormPage/></React.StrictMode>);await settle();
  const text='仅核对已提供的材料，不推断未提供内容；例外保留给作者确认。';
  const box=describeBox();
  for(let n=1;n<=12;n++)fireEvent.change(box,{target:{value:text.slice(0,n)}});
  let release!:(value:AuthoringFormDraft)=>void;delayedSave=()=>new Promise(resolve=>{release=resolve;});
  await advance(1500);assert.equal(calls.filter(c=>c.name==='create').length,1);
  for(let n=13;n<=text.length;n++)fireEvent.change(box,{target:{value:text.slice(0,n)}});
  const sent=calls.find(c=>c.name==='create')!.args[0].form;
  stored=draft(serverForm(sent));
  await React.act(async()=>{release(clone(stored));});await settle();
  assert.equal(describeBox().value,text);assert.equal(currentStep(),1);
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'),'draft-one');
  delayedSave=null;await advance(1500);
  assert.equal(stored.form.authoring_entry?.original_text,text);assert.equal(currentStep(),1);
  assert.ok(screen.getByText('草稿已保存'));
  const count=calls.filter(c=>['create','update'].includes(c.name)).length;
  await advance(1500*6);assert.equal(calls.filter(c=>['create','update'].includes(c.name)).length,count);
  const event=new window.Event('beforeunload',{cancelable:true});window.dispatchEvent(event);assert.equal(event.defaultPrevented,false);
  assert.equal(calls.some(c=>['describe','generate'].includes(c.name)),false);
  assert.deepEqual(depthWarnings,[]);
});
test('original words autosave and refresh resumes the same empty-first screen without organizing',async()=>{
  fakeTimers();await rootCreation();const raw='  合成要求\n保留否定与例外。 ';
  fireEvent.change(describeBox(),{target:{value:raw}});await advance(1600);
  assert.equal(stored.form.authoring_entry?.original_text,raw);
  assert.equal(calls.some(c=>c.name==='describe'),false);
  cleanup();await mount(true);assert.equal(describeBox().value,raw);assert.equal(currentStep(),1);
  assert.equal(calls.filter(c=>c.name==='create').length,1);
});
test('a failed original-word save stays visible and explicit retry saves before any organizing',async()=>{
  fakeTimers();saveError=new Error('offline');await rootCreation();
  fireEvent.change(describeBox(),{target:{value:'合成要求，保存失败仍在。'}});await advance(1600);
  assert.equal(describeBox().value,'合成要求，保存失败仍在。');assert.ok(screen.getByRole('alert'));
  const attempts=calls.filter(c=>c.name==='create').length;await advance(3000);
  assert.equal(calls.filter(c=>c.name==='create').length,attempts,'no automatic retry loop');
  saveError=null;await click('保存，稍后继续');
  assert.equal(stored.form.authoring_entry?.original_text,'合成要求，保存失败仍在。');
  assert.equal(calls.some(c=>c.name==='describe'),false);assert.ok(screen.getByText('草稿已保存'));
});
test('changing material shape retains original words and attachment roles in the saved draft',async()=>{
  fakeTimers();
  stored=draft({...emptyForm,purpose:'合成要求',authoring_entry:{original_text:'  最初原话\n不丢。 ',route:'material'},
    assets:[{file_id:'synthetic-file',role:'template'}],basis_file_ids:['guide']});
  await mount(true);fireEvent.click(screen.getByText('名称和材料类型'));
  // Changing the processing shape leaves the same original words and attachments in place.
  fireEvent.click(screen.getByRole('radio',{name:/一次住院病历/}));await advance(1600);
  assert.ok(stored.form.mode!=='workflow');assert.equal(stored.form.processing,'encounter');
  await click('← 回到 ① 说需求');assert.equal(describeBox().value,'  最初原话\n不丢。 ');
  assert.deepEqual(stored.form.assets,[{file_id:'synthetic-file',role:'template'}]);
});
for(const approved of [false,true]) test('unified root stays empty without a material gate: '+approved,async()=>{
  creationAvailability=approved;await rootCreation();assert.equal(describeBox().value,'');
  assert.ok(screen.getByRole('button',{name:'帮我整理'}));
  assert.equal(screen.queryByRole('button',{name:'逐行检查表格'}),null);
  assert.equal(screen.queryByRole('button',{name:'问答或处理资料/文档'}),null);
  assert.equal(!!screen.queryByRole('button',{name:'逐条检查病历'}),false);
});
test('a batch suggestion enters the existing cards, fixed preview and guarded trial step',async()=>{
  fakeTimers();describeResult=described({processing:'table',batch_plan:{object_kind:'table',grouping:'row',child_query:'合成核对工作',summary_requirement:'汇总问题与出处',unsupported_reason:''}});
  await rootCreation();fireEvent.change(describeBox(),{target:{value:'每行核对后再汇总，原话保留。'}});await click('帮我整理');await advance(50);
  assert.equal(screen.queryByRole('region',{name:'逐项检查'}),null);
  assert.ok(screen.getByText('会另建一份批量稿，当前稿保留在草稿列表。'));
  await click('改做批量');
  assert.ok(screen.getByText('会另建一份单份稿，当前稿保留在草稿列表。'));
  assert.equal(stored.form.mode,'workflow');assert.equal(stored.form.authoring_entry?.original_text,'每行核对后再汇总，原话保留。');
  assert.ok(screen.getByRole('region',{name:'准备对象'}));assert.ok(screen.getByRole('region',{name:'逐项检查'}));assert.equal(currentStep(),2);
  assert.equal(screen.getAllByRole('navigation',{name:'创建步骤'}).length,1);
  await goStep(3);assert.ok(screen.getByText('下面是样式示例，还没有开始检查'));
  await goStep(4);assert.equal((screen.getByRole('button',{name:'准备试用版本'}) as HTMLButtonElement).disabled,true);
  assert.equal(calls.some(c=>c.name==='generate'),false);
});
test("c4 reopening a derived single draft shows its source-specific notes and retained name", async () => {
  stored = {...draft({...fullForm(), name:'作者的单份名称'}), creation_notices:{
    batch_summary_kept:true, batch_summary_candidate:'只在整批核对总数。',
    retained_author_text:[{label:'整批汇总要求',text:'原批量稿的完整汇总要求'}]}};
  await mount(true);
  assert.ok(screen.getByText('整批汇总要求保留在原批量稿里。'));
  assert.ok(screen.getByText('只在整批核对总数。'));
  fireEvent.click(screen.getByText('以下内容没有带过来，仍保留在原稿'));
  assert.ok(screen.getByText('原批量稿的完整汇总要求'));
  assert.equal((screen.getByLabelText('能力名称') as HTMLInputElement).value,'作者的单份名称');
});
for(const route of ['batch','single'] as const)test('c5 questionnaire transfer opens the chosen empty draft for first organization: '+route,async()=>{
  fakeTimers();
  const original='逐项核对合成记录的签字。';
  const initial={name:'指定名称',authoring_entry:{original_text:original,route:null},basis_file_ids:['guide']};
  stored={...draft(route==='batch'?{...emptyWorkflowForm(),...initial,batch_plan:{object_kind:'encounter',grouping:'unspecified',
    original_text:original,child_query:'',summary_requirement:'',unsupported_reason:'',confirmed:false}}
    :{...emptyForm,...initial,processing:'encounter'}),
    creation_notices:{questionnaire_source_draft_id:'saved-questionnaire'}};
  describeResult=described({processing:'encounter',task_intent:{kind:'checking',source_quotes:[original]},batch_plan:{
    object_kind:'encounter',grouping:'unspecified',child_query:'核对签字',summary_requirement:'汇总遗漏',unsupported_reason:''}});
  await mount(true);
  assert.match(screen.getByText(/问卷里填写的内容没有带过来/).textContent||'',/原问卷保留在草稿列表/);
  assert.equal(screen.getByRole('link',{name:'打开原问卷'}).getAttribute('href'),'/skill-studio/create?draft_id=saved-questionnaire');
  assert.equal(describeBox().value,original);
  await click('帮我整理');await advance(100);
  assert.equal(stored.form.checks,'逐条看是否对得上');
  assert.equal(stored.form.name,'指定名称');
  assert.deepEqual(stored.form.basis_file_ids,['guide']);
  assert.equal(stored.form.authoring_entry?.route,route==='batch'?'batch':'encounter');
  assert.equal(calls.some(call=>call.name==='adopt-record'),false);
  if(stored.form.mode==='workflow')assert.equal(stored.form.batch_plan?.summary_requirement,'汇总遗漏');
});

test("c3 batch reorganization only offers changes after autosaving the author’s new words", async () => {
  fakeTimers(); batchAutosaveChecksConfirmation = true;
  const plan = {object_kind:'table' as const, grouping:'row' as const, original_text:'旧版逐行处理再汇总',
    confirmed_original_text:'旧版逐行处理再汇总', child_query:'检查旧项目', summary_requirement:'作者确认的旧汇总', unsupported_reason:'', confirmed:true,
    child_skill_id:'skill-one', child_version_id:'version-one'};
  stored = draft({...emptyWorkflowForm(), name:'既有批量草稿', batch_plan:plan, purpose:'作者手写用途', output:'',
    authoring_entry:{original_text:plan.original_text, route:'batch'}});
  await mount(true);
  await click('修改原话');
  const original = '逐行核对新项目，再汇总新问题';
  describeResult=described({processing:'table',batch_plan:{object_kind:'table',grouping:'row',
    child_query:'逐行核对新项目',summary_requirement:'汇总新问题',unsupported_reason:''}});
  fireEvent.change(describeBox(),{target:{value:original}});
  await advance(1600);
  assert.ok(stored.form.mode==='workflow');
  assert.equal(stored.form.authoring_entry?.original_text,original);
  assert.equal(stored.form.batch_plan?.confirmed,false);
  await click('帮我整理');
  assert.equal(stored.form.purpose,'作者手写用途');
  assert.equal(stored.form.output,'');
  assert.equal(stored.form.name,'既有批量草稿');
  assert.ok(stored.form.mode==='workflow');
  assert.equal(stored.form.batch_plan?.summary_requirement,'作者确认的旧汇总');
  assert.equal(stored.form.batch_plan?.child_query,'检查旧项目');
  assert.ok(screen.getByText('汇总新问题'));
  const summary = within(screen.getByRole('region',{name:'生成汇总'}));
  fireEvent.click(within(summary.getByText('汇总新问题').parentElement!).getByRole('button',{name:'采用建议'})); await advance(1600);
  assert.equal(stored.form.batch_plan?.summary_requirement,'汇总新问题');
  assert.equal(stored.form.batch_plan?.child_query,'检查旧项目');
  assert.equal(stored.form.batch_plan?.confirmed,false);
  await goStep(4);
  assert.equal((button('准备试用版本') as HTMLButtonElement).disabled,true);
});

test("c3 reorganizing unchanged words leaves an edited summary and emptied section intact", async () => {
  fakeTimers();
  const original = '原话保持不变';
  const plan = {object_kind:'table' as const, grouping:'row' as const, original_text:original,
    confirmed_original_text:original, child_query:'检查旧项目', summary_requirement:'作者刚改的汇总', unsupported_reason:'', confirmed:false};
  stored = draft({...emptyWorkflowForm(), name:'保留名称', batch_plan:plan, output:'',
    authoring_entry:{original_text:original, route:'batch'}});
  await mount(true);
  await click('修改原话');
  describeResult=described({processing:'table',batch_plan:{...plan, summary_requirement:'不同的自动建议'}});
  await click('帮我整理');
  assert.ok(stored.form.mode==='workflow');
  assert.equal(stored.form.batch_plan?.summary_requirement,'作者刚改的汇总');
  assert.equal(stored.form.output,'');
  assert.ok(screen.getByText('不同的自动建议'));
  assert.ok(screen.getByText('结果给负责人看'));
});
for(const processing of ['table','material','document'] as const)test('describe retains main processing destination: '+processing,async()=>{
  fakeTimers();describeResult=described({processing});await rootCreation();
  fireEvent.change(describeBox(),{target:{value:'合成工作要求，不丢原话。'}});await click('帮我整理');await advance(50);
  if (processing === 'document' || processing === 'material') {
    const next = calls.find(call => call.name === 'create-workspace');
    assert.equal(next?.args[2].authoring_entry.original_text, '合成工作要求，不丢原话。');
    assert.equal(next?.args[1], null);
    assert.equal(calls.some(call => call.name === 'generate'), false);
    assertOpenedNewWorkspace();
    return;
  }
  assert.ok(stored.form.mode!=='workflow');assert.equal(stored.form.processing,processing);assert.equal(stored.form.authoring_questions,undefined);
  assert.equal(stored.form.authoring_entry?.original_text,'合成工作要求，不丢原话。');
  assert.ok(screen.getByRole('region',{name:'我打算这样做'}));assert.equal(currentStep(),2);
  assert.doesNotMatch(document.body.textContent||'',/逐条核对病历中的每条记录|结合整份病历检查并写报告/);
});
for(const approved of [false,true])test('saved v3 restores without converting or blocking its read: '+approved,async()=>{
  creationAvailability=approved;stored=draft({...emptyForm,authoring_questions:{schema_version:'authoring_questions/v3',original_requirement:'已保存需求'}});
  const before=clone(stored);await mount(true);assert.ok(screen.getByLabelText('给这项工作起个名字'));
  assert.equal((screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value,'已保存需求');
  assert.equal(calls.some(c=>['update','create','generate'].includes(c.name)),false);assert.deepEqual(stored,before);
});
test('availability error preserves usable describe input and does not choose another record path',async()=>{
  creationAvailability='error';await rootCreation();fireEvent.change(describeBox(),{target:{value:'只保留这段原话'}});
  assert.equal(describeBox().value,'只保留这段原话');assert.equal(!!screen.queryByRole('button',{name:'逐条检查病历'}),false);
});
test('old creation=legacy bookmark opens the same unified empty input',async()=>{
  window.history.replaceState(null,'','/skill-studio/create?creation=legacy');render(<FormPage/>);await settle();
  assert.equal(describeBox().value,'');assert.ok(screen.getByRole('button',{name:'帮我整理'}));
});
for(const strict of [false,true])for(const pendingSave of [false,true])test(`legacy creation accepts rapid native input then a button (strict=${strict}, pendingSave=${pendingSave})`,async t=>{
  const depthWarnings:string[]=[];const previousError=console.error;
  console.error=(...args:unknown[])=>{if(args.some(value=>/Maximum update depth exceeded/.test(String(value))))depthWarnings.push(args.map(String).join(' '));previousError(...args);};
  t.after(()=>{console.error=previousError;});
  const uncaught:unknown[]=[];const onError=(event:ErrorEvent)=>{uncaught.push(event.error || event.message);};
  window.addEventListener('error',onError);t.after(()=>window.removeEventListener('error',onError));
  fakeTimers();window.history.replaceState(null,'','/skill-studio/create?creation=legacy');
  render(strict?<React.StrictMode><FormPage/></React.StrictMode>:<FormPage/>);await settle();
  let release!:(value:AuthoringFormDraft)=>void;
  if(pendingSave){
    fireEvent.change(describeBox(),{target:{value:'首存时的旧原话'}});
    delayedSave=()=>new Promise(resolve=>{release=resolve;});
    await advance(1500);assert.equal(calls.filter(c=>c.name==='create').length,1);
  }
  const text='请核对提供的材料，保留原文中的否定、例外与出处，不推断没有提供的信息。\n'.repeat(8);
  const box=describeBox();
  const setValue=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value')!.set!;
  // fireEvent's per-event act drains pending work after every letter and hides
  // the browser timing. Native inputs with microtask gaps leave that work queued.
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:false});
  try{
    for(let n=1;n<=text.length;n++){
      setValue.call(box,text.slice(0,n));
      box.dispatchEvent(new window.Event('input',{bubbles:true}));
      await Promise.resolve();
    }
  }finally{Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});}
  // Click before a pending first POST returns, just as an author can do.
  if(pendingSave){
    fireEvent.click(button('保存，稍后继续'));
    const sent=calls.find(c=>c.name==='create')!.args[0].form;
    stored=draft(serverForm(sent));
    await React.act(async()=>{release(clone(stored));});await settle();
    assert.equal(describeBox().value,text);assert.equal(currentStep(),1);
    delayedSave=null;await advance(1500);
  }else{
    describeResult=described();fireEvent.click(button('帮我整理'));await settle();
    assert.equal(currentStep(),2);assert.equal(calls.filter(c=>c.name==='describe').length,1);
    assert.equal(calls.find(c=>c.name==='describe')!.args[0],text);
  }
  assert.equal(stored.form.authoring_entry?.original_text,text);
  assert.equal(calls.filter(c=>c.name==='create').length,1);
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'),'draft-one');
  await advance(1500);const savedCount=calls.filter(c=>['create','update'].includes(c.name)).length;
  await advance(1500*3);assert.equal(calls.filter(c=>['create','update'].includes(c.name)).length,savedCount);
  const event=new window.Event('beforeunload',{cancelable:true});window.dispatchEvent(event);assert.equal(event.defaultPrevented,false);
  assert.deepEqual(uncaught,[]);
  assert.deepEqual(depthWarnings,[]);
});
test('an open preview stays open at rest and closes when its form changes',async()=>{
  stored=draft({...emptyForm,purpose:'预览的原话'});await mount(true);await goStep(4);await click('SKILL.md');
  assert.ok(screen.getByRole('dialog'));await settle();assert.ok(screen.getByRole('dialog'));
  // An edit invalidates the displayed snapshot even when made externally to the modal.
  await goStep(1);fireEvent.change(document.getElementById('ability-name')!,{target:{value:'修改后的名称'}});await settle();
  assert.equal(screen.queryByRole('dialog'),null);
});
test('new workflow still starts with the shared input and the existing card path',async()=>{
  window.history.replaceState(null,'','/skill-studio/create?mode=workflow');render(<FormPage/>);await settle();
  assert.ok(describeBox());assert.ok(screen.getByRole('navigation',{name:'创建步骤'}));
});
test('completed v3 retains the existing Bridge in outer step four',async()=>{
  const fixtures: { complete: AuthoringFormDraft } = JSON.parse(
    readFileSync(resolve(process.cwd(),'../tasks/b1-authoring/light-dom-fixtures.json'),'utf8'));
  stored=fixtures.complete;
  await mount(true);
  assert.equal(calls.filter(c=>c.name==='bridge').length,1);
  assert.equal(screen.queryByRole('navigation',{name:'后续步骤'}),null);
});

// Unified-entry MVP uses the real FormPage + hook; all service/model calls are stubbed above.
const recordWords = '逐项检查住院病历里所有抗菌药医嘱是否按规定给药时机';
function recordDescription(text: string, checks = text, kind: 'checking'|'clarify' = 'checking') {
  return described({ processing: 'encounter', name: '病历检查', sections: { ...described().sections,
    purpose: text, checks, input: '', output: '', steps: '', basis: '', notes: '' },
    task_intent:{kind,source_quotes:[text],clarification_question:kind==='clarify'?'请说说这份结果要写哪些内容，或给一小段你想要的样子。':''} });
}
test('MVP checking adopts the saved ordinary draft with exact original words and one create POST', async () => {
  fakeTimers(); creationAvailability = true; describeResult = recordDescription(recordWords);
  await rootCreation(); fireEvent.change(describeBox(), { target: { value: recordWords } }); await click('帮我整理');
  assert.equal((screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value, recordWords);
  assert.ok(stored.form.mode !== 'workflow'); assert.equal(stored.form.processing, 'encounter');
  assert.equal(stored.form.authoring_questions?.schema_version, 'authoring_questions/v3');
  assert.equal(stored.form.authoring_questions?.original_requirement, recordWords);
  const creates = calls.filter(c => c.name === 'create');
  assert.equal(creates.length, 1);
  assert.equal(creates[0].args[0].form.authoring_entry.original_text, recordWords);
  assert.equal(creates[0].args[0].form.authoring_questions, undefined);
  assert.equal(calls.filter(c => c.name === 'adopt-record').length, 1);
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'), stored.form_draft_id);
  assert.equal(calls.find(c => c.name === 'adopt-record')!.args[0], stored.form_draft_id);
  assert.equal(calls.some(c => c.name === 'update' && c.args[1].form?.authoring_questions), false);
  assert.equal(calls.some(c => ['prepare','generate'].includes(c.name)), false);
  assert.equal(screen.queryByLabelText('病历检查侧重'), null);
  cleanup(); await mount(true);
  assert.equal((screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value, recordWords);
});
test('unlocated writing suggestion preserves the original and asks a content question', async () => {
  fakeTimers(); const text='根据病历写药历，分 6 节';
  describeResult={...recordDescription(text),task_intent:{kind:'writing',source_quotes:['不存在的原话'],clarification_question:''}};
  await rootCreation();fireEvent.change(describeBox(),{target:{value:text}});await click('帮我整理');
  assert.ok(screen.getByText('请说说这份结果要写哪些内容，或给一小段你想要的样子。'));
  assert.equal(describeBox().value,text);assert.equal(stored.form.authoring_entry?.route,null);
  assert.equal(calls.some(c=>c.name==='create'&&c.args[0].form.authoring_questions),false);
  cleanup();await mount(true);assert.equal(describeBox().value,text);
});
test('ambiguity asks one content question and offers no path choice', async () => {
  fakeTimers();const text='帮我看看这份病历，给我一份报告';describeResult=recordDescription(text,'','clarify');
  await rootCreation();fireEvent.change(describeBox(),{target:{value:text}});await click('帮我整理');
  assert.equal(screen.getAllByText('请说说这份结果要写哪些内容，或给一小段你想要的样子。').length,1);
  assert.equal(screen.queryByRole('button',{name:'按章节整理成文'}),null);
  assert.equal(screen.queryByRole('button',{name:'逐项检查并给结论'}),null);
  cleanup();await mount(true);assert.ok(screen.getByText('请说说这份结果要写哪些内容，或给一小段你想要的样子。'));
});
test('ambiguity can be corrected by describing content and then enters existing checking', async () => {
  fakeTimers();creationAvailability=true;const text='帮我看看这份病历，给我一份报告';describeResult=recordDescription(text,'','clarify');
  await rootCreation();fireEvent.change(describeBox(),{target:{value:text}});await click('帮我整理');
  fireEvent.change(describeBox(),{target:{value:recordWords}});describeResult=recordDescription(recordWords);await click('帮我整理');
  assert.equal((screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value,recordWords);
});
test('MVP unavailable checking keeps original without a legacy fallback', async () => {
  fakeTimers(); creationAvailability = false; describeResult = recordDescription(recordWords);
  await rootCreation(); fireEvent.change(describeBox(), { target: { value: recordWords } }); await click('帮我整理');
  assert.equal(describeBox().value, recordWords); assert.ok(screen.getByText(/病历逐项检查暂时无法创建/));
  assert.equal(calls.some(c => c.name === 'create' && c.args[0].form.authoring_questions), false);
  assert.equal(calls.some(c => ['prepare','generate'].includes(c.name)), false);
});
test('MVP manual new record selection enters the same Light path', async () => {
  fakeTimers(); creationAvailability = true; await rootCreation(); await click('自己填写');
  fireEvent.click(screen.getByRole('radio', { name: /一次住院病历/ })); await settle();
  assert.ok(screen.getByLabelText('你希望完成什么检查？')); assert.equal(screen.queryByLabelText('病历检查侧重'), null);
  assert.equal(calls.filter(c => c.name === 'create' && c.args[0].form.authoring_questions).length, 1);
});
test('MVP legacy encounter draft keeps its old choices unchanged', async () => {
  fakeTimers(); stored = draft({ ...emptyForm, processing: 'encounter', record_variant: 'medication_review', purpose: '旧稿原文' });
  await mount(true); await goStep(1); assert.ok(screen.getByLabelText('病历检查侧重'));
  assert.equal(calls.some(c => c.name === 'create'), false);
  assert.ok(stored.form.mode !== 'workflow'); assert.equal(stored.form.record_variant, 'medication_review');
});
test('an encounter batch suggestion with conflicting processing still starts one single record draft', async () => {
  fakeTimers();
  creationAvailability = true;
  describeResult = {...recordDescription(recordWords), processing: 'table', multi_step: true, batch_plan: {
    object_kind: 'encounter', grouping: 'row', child_query: recordWords, summary_requirement: '', unsupported_reason: '',
  }};
  await rootCreation();
  fireEvent.change(describeBox(), { target: { value: recordWords } });
  await click('帮我整理');
  assert.equal(stored.form.mode, 'ability');
  assert.equal(stored.authoring_flow, 'questions_v1');
  assert.equal(stored.form_draft_id, 'draft-one');
  assert.equal(stored.form.authoring_questions?.original_requirement, recordWords);
  assert.equal(calls.filter(c => c.name === 'create').length, 1);
  assert.equal(calls.some(c => c.name === 'creation-route'), false);
});
test('MVP inapplicable encounter adoption preserves the source without creating a duplicate', async () => {
  fakeTimers(); creationAvailability = true; describeResult = recordDescription(recordWords); recordAdoptApplicable = false;
  await rootCreation(); fireEvent.change(describeBox(), { target: { value: recordWords } }); await click('帮我整理');
  assert.equal(describeBox().value, recordWords);
  assert.equal(stored.form.authoring_entry?.route, null);
  assert.equal(calls.some(c => c.name === 'create' && c.args[0].form.authoring_questions), false);
  recordAdoptApplicable = true;
  await click('帮我整理');
  assert.ok(screen.getByLabelText('你希望完成什么检查？'));
});
test('MVP failed or conflicting adoption keeps the original and does not create another draft', async () => {
  fakeTimers(); creationAvailability = true; describeResult = recordDescription(recordWords);
  recordAdoptError = new TypeError('synthetic failure before commit');
  await rootCreation(); fireEvent.change(describeBox(), {target:{value:recordWords}}); await click('帮我整理');
  assert.equal(describeBox().value, recordWords);
  assert.equal(describeBox().readOnly, false);
  assert.ok(screen.getByRole('alert'));
  recordAdoptError = new api.ApiRequestError(409, 'form_revision_conflict');
  await click('帮我整理');
  assert.equal(describeBox().value, recordWords);
  assert.ok(screen.getByRole('button',{name:'重新加载服务器内容'}));
  assert.equal(calls.filter(c => c.name === 'create').length, 1);
});
test('MVP in-place adoption freezes its input and recovers the same draft after a lost response', async () => {
  fakeTimers(); creationAvailability = true; describeResult = recordDescription(recordWords); recordAdoptResponseLost = true;
  let release!: () => void; recordAdoptDelay = new Promise(resolve => { release = resolve; });
  await rootCreation(); fireEvent.change(describeBox(), {target:{value:recordWords}}); await click('帮我整理');
  assert.equal(describeBox().readOnly, true);
  assert.equal((button('继续上次的创建') as HTMLButtonElement).disabled, true);
  fireEvent.change(describeBox(), {target:{value:'未提交的替换原话'}});
  await React.act(async () => { release(); }); await settle();
  assert.equal((screen.getByLabelText('你希望完成什么检查？') as HTMLTextAreaElement).value, recordWords);
  assert.deepEqual(calls.filter(c => c.name === 'get').map(c => c.args), [[stored.form_draft_id]]);
  assert.equal(calls.filter(c => c.name === 'create').length, 1);
});
test('MVP pending-original draft retains name and attachments on entry', async () => {
  fakeTimers(); creationAvailability = true; describeResult = recordDescription(recordWords);
  stored = draft({ ...emptyForm, name: '作者起的名称', authoring_entry: { original_text: recordWords, route: null },
    assets: [{ file_id: 'synthetic-file', role: 'input_sample' }], basis_file_ids: ['guide'] });
  await mount(true); await click('帮我整理');
  assert.ok(stored.form.mode !== 'workflow'); assert.equal(stored.form.authoring_questions?.original_requirement, recordWords);
  assert.equal(stored.form.name, '作者起的名称'); assert.deepEqual(stored.form.assets, [{ file_id: 'synthetic-file', role: 'input_sample' }]);
  assert.deepEqual(stored.form.basis_file_ids, ['guide']);
});
for (const words of ['不要逐项检查这份病历，只看看', '给我一份病历检查报告']) test('MVP uncertain action does not silently choose checking: '+words, async () => {
  fakeTimers(); creationAvailability = true; describeResult = recordDescription(words, '', 'clarify');
  await rootCreation(); fireEvent.change(describeBox(), {target:{value: words}}); await click('帮我整理');
  assert.ok(screen.getByText('请说说这份结果要写哪些内容，或给一小段你想要的样子。'));
  assert.equal(calls.some(c => c.name === 'create' && c.args[0].form.authoring_questions), false);
});
test('MVP keyboard new record selection uses the same saved Light draft', async () => {
  fakeTimers(); creationAvailability = true; await rootCreation(); await click('自己填写');
  fireEvent.keyDown(screen.getByRole('radio',{name:/一次住院病历/}),{key:'ArrowRight'}); await settle();
  assert.ok(screen.getByLabelText('你希望完成什么检查？'));
  assert.equal(calls.filter(c => c.name === 'create' && c.args[0].form.authoring_questions).length, 1);
});
test('MVP writing cannot bypass protection through self filling', async () => {
  fakeTimers(); const words = '根据病历写药历，分 6 节'; await rootCreation();
  fireEvent.change(describeBox(), {target:{value: words}}); await click('自己填写');
  assert.ok(screen.getByText('请说说这份结果要写哪些内容，或给一小段你想要的样子。')); assert.equal(describeBox().value, words);
  assert.equal(stored.form.authoring_entry?.route, null);
  assert.equal((button('自己填写') as HTMLButtonElement).disabled, true);
});
test('MVP manual record selection after first autosave still avoids the old default', async () => {
  fakeTimers(); creationAvailability = true; await rootCreation(); await click('自己填写');
  fireEvent.change(screen.getByLabelText('能力名称'), {target:{value:'先保存过的工作'}}); await advance(1600);
  assert.ok(calls.some(c => c.name === 'create' && !c.args[0].form.authoring_questions));
  fireEvent.click(screen.getByRole('radio',{name:/一次住院病历/})); await settle();
  assert.ok(screen.getByLabelText('你希望完成什么检查？')); assert.equal(!!screen.queryByLabelText('病历检查侧重'), false);
});
test('MVP normal save normalization during delayed availability still enters Light', async () => {
  fakeTimers(); normalizeServer = true; describeResult = recordDescription(recordWords);
  let release!: (v: {available:boolean}) => void; availabilityDelay = new Promise(resolve => {release=resolve;});
  await rootCreation(); fireEvent.change(describeBox(), {target:{value:recordWords}}); await click('帮我整理');
  assert.ok(calls.some(c=>c.name==='bridge-availability'));
  await React.act(async()=>{release({available:true});}); await settle();
  assert.ok(screen.getByLabelText('你希望完成什么检查？'));
});
test('MVP edits while availability is delayed cancel automatic entry', async () => {
  fakeTimers(); describeResult = recordDescription(recordWords);
  let release!: (v: {available:boolean}) => void; availabilityDelay = new Promise(resolve => {release=resolve;});
  await rootCreation(); fireEvent.change(describeBox(), {target:{value:recordWords}}); await click('帮我整理');
  fireEvent.change(describeBox(), {target:{value:'根据病历写药历'}});
  await React.act(async()=>{release({available:true});}); await settle();
  assert.equal(describeBox().value,'根据病历写药历'); assert.equal(!!screen.queryByLabelText('你希望完成什么检查？'),false);
  assert.equal(calls.some(c=>c.name==='create'&&c.args[0].form.authoring_questions),false);
});
test('MVP manual record choice waits for an in-flight source autosave', async () => {
  fakeTimers(); creationAvailability = true; await rootCreation(); await click('自己填写');
  let release!: (v: AuthoringFormDraft) => void; delayedSave = () => new Promise(resolve => {release=resolve;});
  fireEvent.change(screen.getByLabelText('能力名称'), {target:{value:'正在保存的工作'}}); await advance(1600);
  const sent = calls.find(c=>c.name==='create')!.args[0].form;
  fireEvent.click(screen.getByRole('radio',{name:/一次住院病历/})); await settle();
  delayedSave=null; stored=draft(serverForm(sent)); await React.act(async()=>{release(clone(stored));}); await advance(100);
  assert.ok(screen.getByLabelText('你希望完成什么检查？'));
});

const writingOriginal = '根据住院病历写一份药历，包括基本信息、用药经过、药学监护要点和出院用药指导';
function writingDescription(text = writingOriginal, titles = ['基本信息','用药经过','药学监护要点','出院用药指导']): AuthoringFormTextDraft & Required<Pick<AuthoringFormTextDraft, 'writing_sections'>> {
  return {...described(),processing:'encounter', name: titles.length ? '药历' : '出院小结',
    sections:{purpose:text,input:'',checks:'',steps:'',output:'',basis:'',notes:''},
    task_intent:{kind:'writing',source_quotes:[text],clarification_question:''},
    writing_sections:titles.map(title=>({title,requirement:title,source_quotes:[title]}))};
}
test('单份文件的摘要保留在材料表单并往返保存识别建议', async () => {
  fakeTimers();
  const text = '每次上传一份说明书，读完整份后写一份摘要。';
  describeResult = {
    ...writingDescription(text, []),
    processing: 'material',
    material_input: {source: 'per_run', source_quote: '每次上传一份说明书',
      granularity: 'whole', granularity_quote: '读完整份'},
  };
  await openNew();
  fireEvent.change(describeBox(), {target: {value: text}});
  await click('帮我整理');
  await advance(50);
  assert.equal(currentStep(), 2);
  assert.equal((stored.form as AbilityAuthoringFormInput).creation_intent, undefined);
  assert.equal(stored.form.authoring_entry?.original_text, text);
  assert.deepEqual(stored.form.authoring_entry?.suggestion?.material_input, describeResult.material_input);
});
test('entry writing adopts exact original chapters, confirms and uses existing record trial and publish controls', async () => {
  fakeTimers(); describeResult = writingDescription(); await openNew();
  fireEvent.change(describeBox(), {target:{value:writingOriginal}}); await click('帮我整理');
  assert.equal((screen.getByLabelText('结果标题') as HTMLInputElement).value,'药历');
  assert.ok(screen.getByText(/1\s+写成什么样/));
  assert.ok(screen.getByText(/2\s+使用哪些材料/));
  assert.ok(screen.getByText(/3\s+信息没找到时怎么写/));
  assert.equal((screen.getByLabelText('第1节标题') as HTMLInputElement).value,'基本信息');
  assert.equal(screen.queryByRole('combobox', {name:'给第1节添加优先原文'}),null);
  assert.equal((stored.form as AbilityAuthoringFormInput).writing_section_source_priorities,undefined);
  assert.ok(screen.getByText('会读取本次病历的完整原文，按你确认的范围组织内容。'));
  assert.equal((screen.getByLabelText('信息没找到时的写法与其他要求') as HTMLTextAreaElement).value,'');
  assert.ok(stored.form.mode!=='workflow'); assert.equal((stored.form as any).creation_intent.kind,'writing');
  assert.equal(stored.form.authoring_questions,undefined); assert.equal(stored.form.authoring_entry?.original_text,writingOriginal);
  const firstKey=stored.form.author_shape!.sections[0].key;
  fireEvent.change(screen.getByLabelText('第1节标题'),{target:{value:'病历基本信息'}});
  fireEvent.change(screen.getByLabelText('第1节内容要求'),{target:{value:'保留病历记载的基本信息'}});
  await click('下移第1节'); await click('保存草稿');
  assert.equal((stored.form as AbilityAuthoringFormInput).author_shape!.sections[1].key,firstKey);
  assert.equal((stored.form as any).writing_section_requirements[firstKey],'保留病历记载的基本信息');
  await click('下一步：看结果样子');
  assert.ok(screen.getByText('内容要求：保留病历记载的基本信息'));
  assert.equal(screen.queryByRole('button',{name:'一份对象一行（表格）'}),null);
  assert.equal(screen.queryByLabelText('每句带出处'),null);
  await click('样子对了，确认');
  assert.ok(calls.some(c=>c.name==='confirm-shape'));
  await goStep(4);
  assert.equal(screen.queryByText(/暂未开放/),null);
  await click('生成试跑版本');
  assert.equal(calls.filter(c=>c.name==='prepare').length,1);
  assert.equal(calls.filter(c=>c.name==='generate').length,1);
  assert.ok(screen.getByTestId('trial-compare'));
  await click('选择固定病历'); await click('开始试跑');
  assert.ok(screen.getByText('实际试跑答案'));
  assert.equal(screen.queryByText(/可以先发布，之后补/),null);
  assert.equal(runnerProps.runtimeMode,'deep_agent');
  assert.equal(runnerProps.savedVersionPreview,true);
  assert.deepEqual(runnerProps.inputs.encounter,{encounter_id:'record-one',version_id:'record-v1'});
  assert.equal((button('发布能力') as HTMLButtonElement).disabled,true);
  await click('我已核对病历事实与出处，批准用于发布');
  await click('发布能力');
  fireEvent.click(screen.getByRole('checkbox',{name:'我已看过检查项和试跑结果'}));await settle();
  await click('确认发布');
  assert.equal(calls.filter(c=>c.name==='publish').length,1);
  cleanup(); await mount(true); await goStep(2);
  assert.equal((screen.getByLabelText('第2节标题') as HTMLInputElement).value,'病历基本信息');
  assert.equal((screen.getByLabelText('第2节内容要求') as HTMLTextAreaElement).value,'保留病历记载的基本信息');
  assert.equal(calls.filter(c=>c.name==='describe').length,1);
});
test("a writing trial opens its own second step and reference picker from a saved material warning", async () => {
  fakeTimers(); describeResult = writingDescription(); await openNew();
  fireEvent.change(describeBox(), {target:{value:writingOriginal}}); await click("帮我整理");
  await click("下一步：看结果样子"); await click("样子对了，确认"); await goStep(4);
  await click("生成试跑版本");
  preview = trial({basis_material_unavailable:true});
  await click("选择固定病历"); await click("开始试跑");
  await click("去选依据资料");
  assert.equal(currentStep(),2);
  assert.equal(pickerProps.open,true);
  assert.ok(screen.getByRole("button",{name:"选择参考资料"}));
});
test('writing adopts and confirms the author’s ordered source list, and keeps edits on save and reload', async () => {
  fakeTimers();
  writingSourceOptions = [{id:'a',label:'材料甲'}, {id:'b',label:'材料乙'}, {id:'c',label:'材料丙'}];
  const response = writingDescription();
  response.writing_sections[0].priority_sources = ['b', 'a'];
  response.writing_sections[1].priority_sources = ['c'];
  response.writing_sections.push({title:'不要采纳',requirement:'额外内容',source_quotes:['未出现在原话'],priority_sources:['a']});
  describeResult = response;
  await openNew(); fireEvent.change(describeBox(), {target:{value:writingOriginal}}); await click('帮我整理');

  const [one, two] = (stored.form as AbilityAuthoringFormInput).author_shape!.sections;
  const priorities = () => (stored.form as AbilityAuthoringFormInput).writing_section_source_priorities;
  const addSource = (chapter: number, id: string) => fireEvent.change(screen.getByRole('combobox', {name:`给第${chapter}节添加优先原文`}), {target:{value:id}});
  assert.deepEqual(priorities(), {[one.key]:['b','a'],[two.key]:['c']});
  assert.equal((stored.form as AbilityAuthoringFormInput).author_shape!.sections.length,4);
  assert.deepEqual(within(screen.getByRole('combobox', {name:'给第1节添加优先原文'})).getAllByRole('option').map(o=>o.textContent),['添加原文','材料丙']);
  assert.equal(calls.filter(c=>c.name==='confirm-shape').length,0);
  addSource(1,'c'); await click('上移第1节原文 材料丙'); await click('下移第1节');
  await click('删除第1节'); await click('下一步：看结果样子');
  assert.ok(screen.getByText('这章先读哪些原文：材料乙 → 材料丙 → 材料甲'));
  assert.equal(screen.queryByRole('combobox'),null);
  await click('样子对了，确认');
  assert.deepEqual(priorities(), {[one.key]:['b','c','a']});
  assert.ok((stored.form as AbilityAuthoringFormInput).author_shape_confirmation);

  cleanup(); await mount(true); await goStep(3);
  assert.ok(screen.getByText('这章先读哪些原文：材料乙 → 材料丙 → 材料甲'));
  await goStep(2);
  await click('去掉第1节原文 材料乙'); await click('去掉第1节原文 材料丙'); await click('去掉第1节原文 材料甲');
  await click('保存草稿');
  assert.equal(priorities(),undefined);
  assert.equal((stored.form as AbilityAuthoringFormInput).author_shape_confirmation,undefined);
  cleanup(); await mount(true);
  assert.equal((screen.getByLabelText('第1节标题') as HTMLInputElement).value,'基本信息');
  assert.deepEqual(within(screen.getByRole('combobox', {name:'给第1节添加优先原文'})).getAllByRole('option').map(o=>o.textContent),['添加原文','材料甲','材料乙','材料丙']);
  await click('下一步：看结果样子');
  assert.ok(button('样子对了，确认'));
  assert.equal(screen.queryByText(/这章先读哪些原文：/),null);
  assert.equal(calls.filter(c=>c.name==='describe').length,1);
});
test('entry writing unspecified chapters remain empty and cannot confirm a fabricated structure', async () => {
  fakeTimers(); const text='根据住院病历写一份出院小结'; describeResult=writingDescription(text,[]);
  await openNew(); fireEvent.change(describeBox(),{target:{value:text}}); await click('帮我整理');
  assert.ok(screen.getByText(/你还没有指定章节/));
  assert.equal(screen.queryByLabelText('第1节标题'),null);
  await goStep(3);
  assert.equal((button('样子对了，确认') as HTMLButtonElement).disabled,true);
  assert.equal(calls.some(c=>c.name==='confirm-shape'),false);
});
test('entry writing an unsaved untitled chapter makes the previous trial stale and cannot regenerate or publish', async () => {
  fakeTimers();describeResult=writingDescription();await openNew();fireEvent.change(describeBox(),{target:{value:writingOriginal}});await click('帮我整理');
  await goStep(3);await click('样子对了，确认');await click('生成试跑版本');
  await click('选择固定病历');await click('开始试跑');await click('我已核对病历事实与出处，批准用于发布');
  assert.equal((button('发布能力') as HTMLButtonElement).disabled,false);
  await goStep(2);await click('＋ 加一节');await goStep(4);
  assert.equal(screen.queryByRole('button',{name:'发布能力'}),null);
  assert.equal((button('生成试跑版本') as HTMLButtonElement).disabled,true);
  assert.equal((button('重新生成') as HTMLButtonElement).disabled,true);
  assert.equal(calls.filter(c=>c.name==='generate').length,1);
});
test('entry writing accepts grounded assistant chapters absent from the original and requires confirmation', async () => {
  fakeTimers(); const text='根据住院病历写一份出院小结';
  describeResult={...writingDescription(text,[]),writing_sections:[
    {title:'住院经过',requirement:'按病历记载整理本次住院经过',source_quotes:[text]},
    {title:'出院安排',requirement:'整理病历已记载的出院安排，未找到时说明',source_quotes:[text]}]};
  await openNew();fireEvent.change(describeBox(),{target:{value:text}});await click('帮我整理');
  assert.ok(screen.getByText('助手建议，待你确认'));
  assert.equal((screen.getByLabelText('第1节标题') as HTMLInputElement).value,'住院经过');
  assert.equal((stored.form as AbilityAuthoringFormInput).author_shape_confirmation,undefined);
  assert.equal(stored.form.authoring_entry?.original_text,text);
  assert.equal(stored.form.purpose,text);assert.equal(stored.form.checks,'');
  await goStep(4);
  assert.equal((button('生成试跑版本') as HTMLButtonElement).disabled,true);
  assert.equal(calls.some(c=>c.name==='prepare'||c.name==='generate'),false);
  await goStep(3);await click('样子对了，确认');
  await goStep(2);fireEvent.change(screen.getByLabelText('第1节内容要求'),{target:{value:'逐日整理关键经过'}});await click('保存草稿');
  await goStep(4);assert.equal((button('生成试跑版本') as HTMLButtonElement).disabled,true);
  cleanup();await mount(true);await goStep(2);
  assert.equal((screen.getByLabelText('第1节内容要求') as HTMLTextAreaElement).value,'逐日整理关键经过');
  assert.equal((stored.form as AbilityAuthoringFormInput).author_shape_confirmation,undefined);
  assert.equal(calls.filter(c=>c.name==='describe').length,1);
});

test('opening writing original edits preserves the existing chapter fields and draft', async () => {
  fakeTimers();describeResult=writingDescription();await openNew();fireEvent.change(describeBox(),{target:{value:writingOriginal}});await click('帮我整理');
  fireEvent.change(screen.getByLabelText('第1节内容要求'),{target:{value:'作者已补充的逐节口径'}});await click('保存草稿');
  const previous=clone(stored.form);const creates=calls.filter(c=>c.name==='create').length;
  await click('修改我的要求');
  assert.equal(describeBox().value,writingOriginal);
  assert.deepEqual(stored.form,previous);
  assert.equal(calls.filter(c=>c.name==='create').length,creates);
  cleanup();await mount(true);
  assert.equal(stored.form.authoring_entry?.original_text,writingOriginal);
  assert.equal((screen.getByLabelText('第1节内容要求') as HTMLTextAreaElement).value,'作者已补充的逐节口径');
});

test('entry writing reorganizes as advice without replacing the author’s saved chapters', async () => {
  fakeTimers(); describeResult=writingDescription(); creationAvailability=true;
  await openNew(); fireEvent.change(describeBox(),{target:{value:writingOriginal}}); await click('帮我整理');
  fireEvent.change(screen.getByLabelText('第1节内容要求'),{target:{value:'作者已补充的逐节口径'}});
  await click('保存草稿');
  await click('修改我的要求');
  const next='请按既定要求逐项检查住院病历';
  fireEvent.change(describeBox(),{target:{value:next}});
  describeResult=recordDescription(next);
  await click('帮我整理');
  assert.ok(screen.getAllByText('按新原话整理的建议').length > 0);
  await click('自己填写');
  assert.ok(screen.getByTestId('writing-workspace'));
  assert.equal((screen.getByLabelText('第1节内容要求') as HTMLTextAreaElement).value,'作者已补充的逐节口径');
  assert.equal(stored.form.authoring_entry?.original_text,next);
  assert.equal(calls.some(c=>['adopt-record','prepare','generate'].includes(c.name)),false);
});

 test('entry writing composite clarification outranks a leftover batch suggestion', async () => {
  fakeTimers();const text='根据多份住院病历各写摘要，再合成一份报告';
  describeResult={...recordDescription(text,''),task_intent:{kind:'clarify',source_quotes:[text],clarification_question:'这份报告需要分别写哪些内容？'},
    batch_plan:{object_kind:'encounter',grouping:'unspecified',child_query:text,summary_requirement:'汇总',unsupported_reason:''}};
  await rootCreation();fireEvent.change(describeBox(),{target:{value:text}});await click('帮我整理');
  assert.ok(screen.getByText('这份报告需要分别写哪些内容？'));
  assert.notEqual(stored.form.mode,'workflow');assert.equal(stored.form.authoring_entry?.original_text,text);
  assert.equal(calls.some(c=>c.name==='create'&&(c.args[0].form.mode==='workflow'||c.args[0].form.authoring_questions)),false);
});

test('entry writing adding and removing keeps one chapter table and blocks unsaved duplicate titles', async () => {
  fakeTimers();describeResult=writingDescription();await openNew();fireEvent.change(describeBox(),{target:{value:writingOriginal}});await click('帮我整理');
  await click('删除第1节');await click('保存草稿');
  assert.ok(stored.form.mode!=='workflow');
  assert.deepEqual(Object.keys((stored.form as any).writing_section_requirements),stored.form.author_shape!.sections.map(s=>s.key));
  await click('＋ 加一节');
  assert.equal((button('保存草稿') as HTMLButtonElement).disabled,true);
  fireEvent.change(screen.getByLabelText('第4节标题'),{target:{value:'补充记录'}});
  fireEvent.change(screen.getByLabelText('第4节内容要求'),{target:{value:'保留病历中的其他补充记录'}});await click('保存草稿');
  fireEvent.change(screen.getByLabelText('第4节标题'),{target:{value:'用药经过'}});await settle();
  assert.ok(screen.getByText('有更改未保存'));assert.equal((button('保存草稿') as HTMLButtonElement).disabled,true);
  const leave=new window.Event('beforeunload',{cancelable:true});window.dispatchEvent(leave);assert.equal(leave.defaultPrevented,true);
  assert.equal(stored.form.author_shape!.sections[3].title,'补充记录');
});
test('c6 entry writing correction from a question form creates an ordinary draft and preserves the question boundary', async () => {
  fakeTimers();creationAvailability=true;describeResult=recordDescription(recordWords);await rootCreation();
  fireEvent.change(describeBox(),{target:{value:recordWords}});await click('帮我整理');
  const originalQuestionnaireId=stored.form_draft_id;
  await click('修改我的要求');assert.equal(describeBox()?.value,recordWords,
    JSON.stringify({calls:calls.map(c=>c.name),alerts:screen.queryAllByRole('alert').map(a=>a.textContent)}));
  assert.ok(screen.getByText(/问卷里填写的内容没有带过来/));
  assert.equal(screen.getByRole('link',{name:'打开原问卷'}).getAttribute('href'),'/skill-studio/create?draft_id='+originalQuestionnaireId);
  assert.equal((stored.form as AbilityAuthoringFormInput).authoring_questions,undefined);
  fireEvent.change(describeBox(),{target:{value:writingOriginal}});describeResult=writingDescription();await click('帮我整理');
  await click('去新建报告');
  const sent = calls.find(call => call.name === 'create-workspace')!.args;
  assert.equal(sent[1], 'record-writing');
  assert.equal(sent[2].authoring_entry.original_text, writingOriginal);
  assert.deepEqual(sent[2].authoring_entry.suggestion.writing_sections, describeResult.writing_sections);
  assertOpenedNewWorkspace();
  assert.equal(calls.filter(c=>c.name==='adopt-record').length,1);
  assert.equal(calls.filter(c=>c.name==='create').length,1);
  assert.deepEqual(calls.filter(c=>c.name==='creation-route').map(c=>[c.args[0],c.args[2]]),[[originalQuestionnaireId,'single']]);
  assert.equal(calls.some(c=>c.name==='create'&&c.args[0].form.authoring_questions),false);
  assert.equal(calls.some(c=>c.name==='update'&&c.args[1].form?.authoring_questions?.schema_version!=='authoring_questions/v3'&&c.args[1].form?.creation_intent?.kind==='writing'),false);
});
test('entry writing maps unavailable execution to a plain message and does not prepare it', async () => {
  assert.equal(require('./use-authoring-form').formError(new api.ApiRequestError(422,'form_writing_runtime_not_ready')),'要求已保存，生成与试跑暂未开放。');
});

test('entry writing keeps other original judgement and steps in the server-normalized editable requirements', async () => {
  fakeTimers();const checks='结合相应依据说明需要关注的问题';const actions='先按时间整理，再概括变化';const note='没有依据的内容保留说明';
  const original=writingOriginal+'。'+checks+'。'+actions+'。'+note;
  const response=writingDescription(original);response.sections={...response.sections,checks,steps:actions,notes:note};describeResult=response;
  writingServerNotes=note+'\n\n'+checks+'\n\n'+actions;
  await openNew();fireEvent.change(describeBox(),{target:{value:original}});await click('帮我整理');
  const submitted=calls.find(c=>c.name==='update'&&c.args[1].form?.creation_intent?.kind==='writing')!.args[1].form;
  assert.equal(submitted.checks,checks);assert.equal(submitted.steps,actions);assert.equal(submitted.notes,note);
  assert.equal((screen.getByLabelText('信息没找到时的写法与其他要求') as HTMLTextAreaElement).value,writingServerNotes);
  await click('保存草稿');assert.equal(stored.form.notes,writingServerNotes);
});
/** The created draft is shown in the new workspace on this page, without a same-route navigation. */
function assertOpenedNewWorkspace() {
  assert.ok(screen.getByRole('heading', { name: '新建技能' }));
  assert.equal(new URL(window.location.href).searchParams.get('draft_id'), 'new-workspace');
  assert.equal(calls.some(call => call.name === 'navigate'), false);
  assert.equal(screen.queryByText('此草稿用的是旧方式，复制原要求可新建。'), null);
}
test('old single-file draft opens read-only and copies its original words to the new workspace', async () => {
  stored = { ...draft({ ...emptyForm, name: '旧单份整理', purpose: '整理成摘要',
    authoring_entry: { original_text: '每次给一份资料，读完整份，整理成摘要。', route: 'material' } }), legacy_authoring_read_only: true };
  await mount(true);
  assert.ok(screen.getByText('此草稿用的是旧方式，复制原要求可新建。'));
  assert.ok(screen.getByText('每次给一份资料，读完整份，整理成摘要。'));
  assert.equal(screen.queryAllByRole('radio').length, 0);
  await click('复制原要求去新建');
  const sent = calls.find(call => call.name === 'create-workspace')!.args;
  assert.equal(sent[1], null);
  assert.equal(sent[2].authoring_entry.original_text, '每次给一份资料，读完整份，整理成摘要。');
  assert.equal(calls.some(call => ['update', 'prepare', 'generate'].includes(call.name)), false);
  assertOpenedNewWorkspace();
});
test('an old seven-column single-file draft shows and copies every written column', async () => {
  stored = { ...draft({ ...emptyForm, purpose: '整理说明书', output: '列出用法用量' }), legacy_authoring_read_only: true };
  await mount(true);
  const original = '用途 · 什么时候用\n整理说明书\n\n输出要求\n列出用法用量';
  assert.equal(document.querySelector('p.whitespace-pre-wrap')?.textContent, original);
  await click('复制原要求去新建');
  assert.equal(calls.find(call => call.name === 'create-workspace')!.args[2].authoring_entry.original_text, original);
  assertOpenedNewWorkspace();
});
test('a refused single-file save says where to create it instead of a reason code', async () => {
  assert.match(require('./use-authoring-form').formError(new api.ApiRequestError(409, 'legacy_authoring_read_only')), /新建技能/);
});
