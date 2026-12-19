import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import { report, completeBridge } from "./bridge-fixtures.test-support";
import type { WorkspaceComparisonRow, WorkspaceReviewColumn, WorkspaceReviewItem, WorkspaceReviewLoop } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/skill-studio/create?entry=record-writing", pretendToBeVisual: true });
for (const key of ["window", "document", "navigator", "HTMLElement", "HTMLInputElement", "Element", "Node", "NodeFilter",
  "DocumentFragment", "MutationObserver", "Event", "CustomEvent", "FocusEvent"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window) });
function mock(path: string, exports: unknown) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}

const material = { adapter_key: "record-writing", material_id: "encounter", material_revision: "record",
  source_revision: "parse" };
const original = "  合成要求。\n  ";
const sections = [{ key: "section_1", title: "第一部分", source_quotes: ["合成要求。"] }];
const base = () => ({
  form_draft_id: "draft", form: { mode: "ability", name: "病历报告", assets: [], basis_file_ids: [],
    authoring_entry: { original_text: original } },
  workspace: { adapter_key: "record-writing", workspace_revision: 2, shape: { sections }, materials: { primary: material }, attempts: [],
    current: null, review_target: null, review_eligible: false, views: {}, feedback: {} },
});
let saved: any;
let beforeInspect: (() => Promise<void>) | undefined;
let suggestion: any;
let revisionComplete: boolean | undefined;
let readbackLanded = false;
let materialComplete: boolean | undefined;
let interruptRevision = false;
let selectedMaterial = material;
let resultViews: Record<string, any> = {};
let packetResults: Record<string, any> = {};
let interruptRepeat: "revision" | "revision-registered" | "disconnect" | "disconnect-registered" | undefined;
let documentStatus = "running";
let workspaceResult: ReturnType<typeof report> | undefined;
let previewUsage: {calls: number; tokens: number} | undefined;
let failDocumentRead = false;
let libraryPickerFilters: {authoringBindableOnly?: boolean} | undefined;
let rejectMaterial: TestApiRequestError | undefined;
let rejectRequirements: TestApiRequestError | undefined;
let rejectStart: Error | undefined;
let beforeIdentify: (() => Promise<void>) | undefined;
let unsupportedQuestion: string | undefined;
let identifyRunQuestions: unknown[] | undefined;
let extraEditTargets: any[] = [];
const selectedEncounters = ["A", "B"].map(suffix => ({
  encounter_id: "synthetic-" + suffix, default_readable_version_id: "version-" + suffix, default_run_ready: true,
  identifier_summary: [{identifier_type: "medical_record_no", raw_value: "合成" + suffix}],
}));
const requests: any[] = [];
const previewReads: string[] = [];
const authoringReads: string[] = [];
const reportPreviewRequests: Array<{ outline?: any; revision?: number }> = [];
mock("@/components/layout/header", { Header: () => null });
mock("next/navigation", { useRouter: () => ({push: () => {}}), useSearchParams: () => new URLSearchParams(window.location.search) });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
const authorViews: unknown[] = [];
mock("@/components/result-view/AuthorResult", { AuthorResult: ({ runId, view }: { runId: string; view: unknown }) => {
  authorViews.push(view);
  return <div>报告正文 {runId}</div>;
} });
mock("@/components/result-view/AuthorResultBody", { AuthorResultBody: ({ text, refs, onSelect, fallbackSources }: any) =>
  <button data-refs={Object.keys(refs).join(",")} data-fallback-sources={fallbackSources?.join(",")}
    onClick={() => onSelect(["same"])}>{text}</button> });
mock("@/components/result-view/SourcePanel", { SourceGroupPanel: ({ ids, refs, runId }: any) =>
  <p>{runId} · {refs[ids[0]].quote}</p> });
mock("@/components/skill-editor/EnhancedFilePicker", { __esModule: true, default: ({open, onConfirm}: any) => open
  ? <button onClick={() => onConfirm([{file: {file_id: "合成参考.pdf", original_name: "合成参考.pdf"}}])}>选合成资料</button>
  : null });
mock("@/components/skill-editor/LibraryMaterialPicker", { LibraryMaterialPicker: ({open, onSelect, authoringBindableOnly}: any) => {
  if (!open) return null;
  libraryPickerFilters = {authoringBindableOnly};
  return <><button onClick={() => onSelect({file_id: "synthetic-doc", original_name: "已解析资料.pdf"})}>选试跑文件</button>
    <button onClick={() => onSelect({file_id: "new-book", original_name: "新表.xlsx"})}>选新表</button></>;
} });
mock("@/components/chat/PatientRecordPicker", {
  PatientRecordPicker: ({ open, onClose, onSelect }: any) => open
    ? <button onClick={() => { onSelect({ encounterId: selectedMaterial.material_id,
      versionId: selectedMaterial.material_revision, label: "合成病案" }); onClose(); }}>选病历</button>
    : null,
});
class TestApiRequestError extends Error {
  constructor(message: string, readonly error_code: string, readonly status = 409, readonly raw_detail?: unknown) { super(message); }
}
mock("@/lib/api", {
  ApiRequestError: TestApiRequestError,
  previewTrialBatchReport: async (_draft: string, _run: string, outline?: any, revision?: number) => {
    reportPreviewRequests.push({ outline, revision });
    const group = outline?.batch.parts[0].query.group_by[0];
    return { can_generate: true, fields: [{ key: "table:类别", title: "类别", values: [] }], view: {
      blocks: [{ id: "stats", title: "试跑统计", kind: "metric", columns: ["合计"],
        rows: [[group ? "按类别统计出 2 组" : "共 4 份"]] }],
    } };
  },
  listAuthoringForms: async () => ({ items: [], total: 0 }),
  getTrialReport: () => new Promise(() => {}),
  getAuthoringForm: async (id: string) => { authoringReads.push(id); return saved; },
  listRunnableEncounters: async () => ({items: selectedEncounters, total: 2, selectable_count: 2}),
  getLibraryFile: async (id: string) => ['synthetic-doc', 'parsed-reference'].includes(id)
    ? {file_id: id, original_name: '已解析资料.pdf', doc_id: 'doc', active_parse_run_id: 'parse',
      active_retrieval_projection_id: 'projection', is_searchable: true, availability_state: 'ready',
      lifecycle_status: 'active'}
    : {original_name: id},
  uploadLibraryFiles: async ({ files }: {files: File[]}) => ({
    files: files.map(file => ({file_id: file.name, original_name: file.name})), skipped: [], failed: [],
  }),
  createAuthoringWorkspace: async (_: string, key: string | null, form: any) => {
    requests.push({ key, form }); saved = { ...base(), form, workspace: { ...base().workspace, adapter_key: key, shape: null, materials: {} } };
    return saved;
  },
  createAuthoringForm: async (request: any) => { requests.push({ legacy: request.form }); throw new Error('stop before navigation'); },
  runAuthoringWorkspaceAction: async (_: string, request: any) => {
    if (request.action === "self_edit_options") {
      const steps = saved.workspace.adapter_key === "fixed-workflow";
      return { draft: saved, result: [{ key: steps ? "step-2" : "purpose", label: steps ? "第2步" : "工作要求",
        anchors: [{ id: "original", text: steps ? "用短句交付。" : "合成要求。" }] }, ...extraEditTargets] };
    }
    if (request.action === "identify") {
      if (beforeIdentify) await beforeIdentify();
      if (unsupportedQuestion) {
        requests.push(request);
        saved = { ...saved, workspace: { ...saved.workspace,
          identification: { key: "workflow-unsupported", question: unsupportedQuestion } } };
        return { draft: saved, result: null };
      }
    }
    if (request.action === "identify" && saved.workspace.identification?.answer_separately) {
      requests.push(request);
      saved = { ...saved, workspace: { ...saved.workspace, workspace_revision: request.expected_workspace_revision + 1 } };
      return { draft: saved, result: null };
    }
    if (saved.workspace.adapter_key === "record-checking" && request.action === "open_revision") {
      requests.push(request);
      saved = {...saved, workspace: {...saved.workspace, adapter_view: {base: request.base, groups: []}}};
      return { draft: saved, result: null };
    }
    if (saved.workspace.adapter_key === "fixed-workflow") {
      requests.push(request);
      if (request.action === "confirm_workflow_requirements" && request.payload.steps) {
        if (request.payload.steps[1].text === "保存冲突时的临时要求。") {
          throw new TestApiRequestError("版本有变化", "workspace_revision_conflict");
        }
        const steps = request.payload.steps.map(({ text, columns }: { text: string; columns?: string[] }) => ({text, columns}));
        saved = {...saved, workspace: {...saved.workspace,
          workspace_revision: request.expected_workspace_revision + 1,
          adapter_view: {...saved.workspace.adapter_view, steps, requirements: {steps}}}};
        return {draft: saved, result: null};
      }
      const candidate = {selection_digest: "scope", original_object_count: 1, page_gaps: [],
        objects: [{item_key: "page-1", pages: [1]}]};
      if (request.action === "inspect_workflow_material") return {draft: saved, result: request.payload.encounters
        ? {selection_digest: "record-scope", original_object_count: 2, page_gaps: [], objects: [{position: 1}, {position: 2}]}
        : candidate};
      if (request.action === "revision_impact") {
        return {draft: saved, result: {impact_digest: "scope", plan: {message: "本次重新处理全部资料"}}};
      }
      const primary = {adapter_key: "fixed-workflow", material_id: "selection", material_revision: "scope"};
      saved = {...saved, workspace: {...saved.workspace, workspace_revision: request.expected_workspace_revision + 1,
        materials: {primary}}};
      return {draft: saved, result: primary};
    }
    if (suggestion?.document && request.action === "identify") {
      saved = {...saved, workspace: {...saved.workspace, adapter_key: "document-file",
        adapter_view: suggestion.document, workspace_revision: request.expected_workspace_revision + 1} };
      return {draft: saved, result: null};
    }
    const view = saved.workspace.adapter_view;
    const updateView = (delta: any, materials = saved.workspace.materials) => {
      saved = {...saved, workspace: {...saved.workspace, workspace_revision: request.expected_workspace_revision + 1,
        materials, adapter_view: {...view, ...delta}}};
    };
    if (saved.workspace.adapter_key === "record-checking" && view?.material_options) {
      requests.push(request);
      if (request.action === "select_sample") {
        updateView({sample: {encounter_id: material.material_id, version_id: request.payload.version_id, label: "合成病案"}});
      }
      if (request.action === "preview_scope") {
        updateView({});
        return {draft: saved, result: {candidate_count: 2, object_count: 2, included_count: 2, unknown_count: 0,
          excluded_count: 0, check_count: 2, item_count: 4, background_count: 0, objects: [], selection_samples: []}};
      }
      if (request.action === "confirm_material") {
        if (rejectMaterial) throw rejectMaterial;
        updateView({ready: true, sample: undefined, material_options: {...view.material_options,
          confirmation: request.payload.confirmation, samples: [view.sample]}},
        {primary: {...material, adapter_key: "record-checking"}});
      }
      return {draft: saved, result: null};
    }
    if (saved.workspace.adapter_key === "table-checking" && request.action === "inspect_material") {
      requests.push(request);
      await beforeInspect?.();
      const mapping = {header_rows: [1], data_start_row: 2, column_mapping: {}, mapping_version: "user-table-coordinates/v1"};
      if (request.payload.file_id === "new-book") {
        const sheet = request.payload.sheet || "封面";
        return { draft: saved, result: { file_name: "新表.xlsx", sheets: ["封面", "清单"], fields: {}, mapping: { ...mapping, sheet },
          columns: sheet === "封面" ? [{column: "A", label: "单位"}] : [{column: "A", label: "编号"}, {column: "B", label: "标记"}] } };
      }
      return { draft: saved, result: { file_name: "合成表.csv", sheets: ["表1"], fields: {}, mapping: { ...mapping, sheet: "表1" },
        columns: [{ column: "A", label: "编号" }, { column: "B", label: "数量" }, { column: "C", label: "单位" }] } };
    }
    if (saved.workspace.adapter_key === "table-checking" && request.action === "organize_checks") {
      requests.push(request);
      const text = "逐行核对数量。";
      return { draft: saved, result: { checks: [{ check_id: "quantity", label: "数量", instruction: text, source_quote: text }] } };
    }
    if (saved.workspace.adapter_key === "table-checking" && request.action === "save_requirements") {
      requests.push(request);
      if (rejectRequirements) throw rejectRequirements;
      const [item] = request.payload.checks;
      if (item.source_quote !== "逐行核对数量。" || item.supplemental_source_quotes?.length) {
        throw new TestApiRequestError("「数量」引用了要替换的行组规则。请在这一项的原句中只保留仍有效的原话，再确认。",
          "workspace_table_check_quote_replaced");
      }
      updateView({requirements_confirmed: true, settings: request.payload, table_selection: request.payload.table_selection});
      // Like the server, confirming requirements returns a form rewritten from them.
      saved = { ...saved, form: { ...saved.form, checks: item.source_quote } };
      return { draft: saved, result: null };
    }
    if (saved.workspace.adapter_key === "table-checking" && request.action === "preview_material") {
      requests.push(request);
      return {draft: saved, result: {ready: true, material_hash: "table-receipt", counts: {objects: 1, rows: 1, missing_group_keys: 0},
        samples: [{rows: [2], fields: {}, gaps: [], object_rows: [{row: 2, fields: {数量: "7", 单位: "件"}}]}]}};
    }
    if (saved.workspace.adapter_key === "table-checking" && request.action === "confirm_material") {
      requests.push(request);
      const ref = {adapter_key: "table-checking", material_id: "table-row", material_revision: "table-receipt"};
      updateView({ready: true, selected_rows: {primary: request.payload.rows}}, {primary: ref});
      return {draft: saved, result: ref};
    }
    const writing = !suggestion || suggestion.task_intent?.kind === "writing";
    const checking = suggestion?.task_intent?.kind === "checking" && suggestion.processing === "encounter";
    if (checking && request.action === "save_requirements") {
      requests.push(request);
      if (request.payload.discard_output_samples) saved = {...saved, form: {...saved.form, assets: []}};
    }
    saved = { ...saved, workspace: { ...saved.workspace,
      adapter_key: writing ? "record-writing" : checking ? "record-checking" : null,
      adapter_view: writing ? { sections, ...(identifyRunQuestions && {run_questions: identifyRunQuestions}) } : checking ? {groups: [], file_ids: saved.form.basis_file_ids,
        references: saved.form.basis_file_ids.map((file_id: string) => ({file_id, name: file_id})),
        output_sample_count: saved.form.assets.length} : undefined,
      identification: writing || checking ? undefined : { question: suggestion.batch_plan || suggestion.multi_step
        ? "要分几步做，每一步各写什么？" : "每组照规则检查，还是调用已有能力？",
        ...((suggestion.batch_plan || suggestion.multi_step) && { entry_hint: "workflow" }) },
      workspace_revision: request.expected_workspace_revision + 1,
    } };
    return { draft: saved, result: null };
  },
  updateAuthoringWorkspace: async (_: string, request: any) => {
    requests.push(request);
    if (request.shape?.sections?.some((section: any) => section.source_quotes.includes("自己改写的话。"))) {
      throw new TestApiRequestError("conflict", "workspace_section_quote_changed", 409,
        {code: "workspace_section_quote_changed", section: "第一部分"});
    }
    const { recheck_choice } = request;
    if (recheck_choice) {
      const loop = saved.workspace.review_loop as WorkspaceReviewLoop;
      const recheck_rows = loop.recheck_rows.map(row => row.key === recheck_choice.key ? {
        ...row, choice: recheck_choice.choice,
        review_reasons: recheck_choice.choice === "unfixed" ? ["unfixed"] : [],
      } : row);
      saved = { ...saved, workspace: { ...saved.workspace, workspace_revision: request.expected_workspace_revision + 1,
        review_loop: { ...loop, recheck_rows, review_items: recheck_rows.filter(row => row.review_reasons.length) } } };
      return saved;
    }
    const feedback = { ...saved.workspace.feedback };
    if (request.feedback_run_id) {
      const run = request.feedback_run_id;
      const prior = feedback[run] || { marks: [], changes: [] };
      const changes = new Map(prior.changes.map((change: any) => [change.mark_id, change]));
      for (const choice of request.choices || []) {
        const previous: any = changes.get(choice.mark_id) || {};
        const bound = choice.choice === "self" && choice.operation
          ? { self_edit: choice, self_before: choice.anchor_id ? "合成要求。" : undefined } : {};
        changes.set(choice.mark_id, { ...previous, ...choice, ...bound });
      }
      feedback[run] = { ...prior, marks: [...prior.marks, ...(request.marks || [])], changes: [...changes.values()],
        review_choices: { ...prior.review_choices, ...(request.review_choice && {
          [request.review_choice.mark_id]: request.review_choice,
        }) } };
    }
    const attempts = saved.workspace.attempts.map((attempt: any) => attempt.request_key === request.cancel_reserved_key
      ? { ...attempt, status: "cancelled", active: false, reserved: false } : attempt);
    // The server issues a key for each new question and keeps the answers of known keys only.
    const runFields = request.run_fields?.map((field: any, index: number) => ({ required: true, yes_no: false, example: "",
      ...field, key: field.key || `ask_0000000${index}` }));
    saved = { ...saved, workspace: { ...saved.workspace, ...request, ...(runFields && { run_fields: runFields,
        run_values: Object.fromEntries(Object.entries(saved.workspace.run_values || {})
          .filter(([key]) => runFields.some((field: any) => field.key === key))) }),
      attempts, feedback,
      review_target: request.review_run_id ? { version_id: saved.workspace.current.version_id, run_id: request.review_run_id,
          review_items: saved.workspace.review_loop?.review_items ?? [] }
        : saved.workspace.review_target,
      workspace_revision: request.expected_workspace_revision + 1 } };
    return saved;
  },
  getSavedVersionPreview: async (runId: string) => {
    previewReads.push(runId);
    if (runId === "reserved-run") throw new Error("no run row");
    if (runId === "document-run" && failDocumentRead) { failDocumentRead = false; throw new Error("temporarily unavailable"); }
    if (runId === "document-run") return {run_id: runId, status: documentStatus, result_view: null, workspace_result: workspaceResult};
    return { run_id: runId, status: runId === "failed-run" ? "failed" : "success",
      result_view: runId === "failed-run" ? null : resultViews[runId] || {}, workspace_result: packetResults[runId],
      model_usage: previewUsage };
  },
  cancelSavedVersionPreview: async (runId: string) => {
    assert.equal(runId, "document-run");
    documentStatus = "cancelled";
  },
  startAuthoringWorkspaceRun: async (_: string, request: any) => {
    requests.push(request);
    if (rejectStart) throw rejectStart;
    const prior = saved.workspace.current;
    if (saved.workspace.adapter_view?.kind === "encounter_batch") {
      if (request.purpose === "material") throw new TestApiRequestError("unchanged", "workspace_material_unchanged");
      const previous = saved.workspace.attempts.find((attempt: any) => attempt.request_key === request.request_key);
      if (previous) return new Response(null, { headers: { "X-Run-Id": previous.run_id } });
      const interruption = interruptRepeat;
      interruptRepeat = undefined;
      const revisionConflict = interruption?.startsWith("revision");
      if (revisionConflict) saved = {...saved, workspace: {...saved.workspace,
        workspace_revision: saved.workspace.workspace_revision + 1}};
      const rejectRevision = () => { throw new TestApiRequestError("conflict", "workspace_revision_conflict"); };
      if (interruption === "revision" || (!interruption && request.expected_workspace_revision !== saved.workspace.workspace_revision)) {
        rejectRevision();
      }
      if (interruption === "disconnect") throw new TypeError("connection interrupted");
      const attempt = { run_id: "batch-repeat", version_id: request.base_version_id, request_key: request.request_key,
        base_run_id: request.base_run_id, purpose: request.purpose, status: "success" };
      saved = { ...saved, workspace: { ...saved.workspace, attempts: [attempt, ...saved.workspace.attempts] } };
      packetResults[attempt.run_id] = packetResults[request.base_run_id];
      if (interruption === "revision-registered") rejectRevision();
      if (interruption === "disconnect-registered") throw new TypeError("connection interrupted after receipt");
      return new Response(null, { headers: { "X-Run-Id": attempt.run_id } });
    }
    if (request.purpose === "repeat" && saved.workspace.review_loop) {
      const loop = saved.workspace.review_loop as WorkspaceReviewLoop;
      const attempt = { run_id: "new-2", version_id: request.base_version_id, request_key: request.request_key,
        base_run_id: request.base_run_id, purpose: "repeat", status: "success", complete: true };
      saved = { ...saved, workspace: { ...saved.workspace, attempts: [attempt, ...saved.workspace.attempts],
        review_loop: { ...loop, trial_ids: [...(loop.trial_ids || []), attempt.run_id], run_count: 2 } } };
      return new Response(null, { headers: { "X-Run-Id": attempt.run_id } });
    }
    if (request.purpose === "revision" && interruptRevision) {
      interruptRevision = false;
      const reservation = {run_id: "run-v2", version_id: "v2", request_key: request.request_key,
        active: true, reserved: true, status: "pending", purpose: "revision",
        expected_workspace_revision: request.expected_workspace_revision, base_run_id: request.base_run_id};
      saved = {...saved, workspace: {...saved.workspace, workspace_revision: request.expected_workspace_revision + 1,
        attempts: [reservation, ...saved.workspace.attempts]}};
      throw new Error("disconnected after reservation");
    }
    if (request.purpose === "material" && materialComplete !== undefined) {
      const target = { run_id: materialComplete ? "run-v2-new" : "failed-run", version_id: request.base_version_id };
      const attempt = { ...target, request_key: request.request_key, active: true, purpose: "material",
        base_run_id: request.base_run_id, status: materialComplete ? "success" : "failed" };
      saved = { ...saved, workspace: { ...saved.workspace, current: materialComplete ? target : prior,
        review_eligible: materialComplete, attempts: [attempt, ...saved.workspace.attempts.map(
          (older: any) => ({ ...older, active: false }))] } };
      return new Response(null, { headers: { "X-Run-Id": target.run_id } });
    }
    if (request.purpose === "revision" && revisionComplete !== undefined) {
      const target = { run_id: "run-v2", version_id: "v2" };
      const attempt = { ...target, request_key: request.request_key, active: true, status: "success",
        base_run_id: request.base_run_id, purpose: "revision", can_revise: !revisionComplete,
        shape: { sections: [{ ...sections[0], source_quotes: ["合成改句。"] }] } };
      saved = { ...saved, workspace: { ...saved.workspace, current: revisionComplete ? target : null,
        review_eligible: revisionComplete, attempts: [attempt, ...saved.workspace.attempts],
        views: { ...saved.workspace.views, "run-v2": { units: [], result_digest: "digest-v2" } } } };
      return new Response(null, { headers: { "X-Run-Id": target.run_id } });
    }
    const runId = prior ? "failed-run" : "run-v1";
    const version = prior ? "v2" : "v1";
    saved = { ...saved, workspace: { ...saved.workspace,
      current: prior || { run_id: runId, version_id: version },
      attempts: [{ request_key: request.request_key, run_id: runId, version_id: version,
        status: prior ? "failed" : "success" }, ...saved.workspace.attempts.filter(
          (attempt: any) => attempt.request_key !== request.request_key)] } };
    return new Response(null, { headers: { "X-Run-Id": runId } });
  },
  previewAuthoringWorkspaceRevision: async (_: string, request: any) => {
    requests.push({ ...request, previewRevision: true });
    const feedback = saved.workspace.feedback[request.base_run_id];
    const edits = feedback.changes.filter((change: any) => change.choice === "self").map((change: any) => {
      const quote = { quote: change.self_text, start_utf16: 8, end_utf16: 8 + change.self_text.length };
      return {
        mark_id: change.mark_id, text: change.self_text, label: "对应要求", landed: readbackLanded,
        body: { ...quote, context_before: "原文前一句。\n", context_after: "\n## 输出示例" },
        instruction: readbackLanded
          ? { ...quote, context_before: "章节要求。\n", context_after: "\n下一项要求。" }
          : null,
      };
    });
    saved = { ...saved, workspace: { ...saved.workspace,
      attempts: [{ ...request, active: true, reserved: true, run_id: "reserved-run",
        version_id: "reserved-version", status: "pending" }, ...saved.workspace.attempts.map(
          (older: any) => ({ ...older, active: false }))] } };
    return { request_key: request.request_key, run_id: "reserved-run", version_id: "reserved-version", edits };
  },
});

const { NewAuthoringWorkspace } = require("./NewAuthoringWorkspace");
const { AuthoringCreatePage } = require("./AuthoringCreatePage") as typeof import("./AuthoringCreatePage");
const { WritingWorkspaceComparison: WorkspaceComparison } = require("./WritingWorkspaceComparison");
const { render, screen, fireEvent, cleanup, waitFor, within, act } = require("@testing-library/react");
const button = (name: string) => screen.getByRole("button", { name });

const firstColumn = (result: WorkspaceReviewItem | null): WorkspaceReviewColumn =>
  ({run_id: "old", version_number: 1, trial_number: 1, result});
const nextColumn = (result: WorkspaceReviewItem | null, trial_number = 1): WorkspaceReviewColumn =>
  ({run_id: `new-${trial_number}`, version_number: 2, trial_number, trial_purpose: trial_number > 1 ? "repeat" : "revision", result});
const reviewResult = (value: string, quote: string): WorkspaceReviewItem =>
  ({label: "核对结果", value, basis: [{key: quote, quote, page: 2}]});
const reviewRow = (row: Partial<WorkspaceComparisonRow>): WorkspaceComparisonRow => ({
  key: "field", label: "贮藏", result_changed: false, source_changed: false, row_source_changed: false,
  row_sources_unbound: false, pairing_changed: false, review_reasons: [], choice: null, evidence_digest: "evidence",
  feedback: [], before: null, runs: [], other_runs: [], ...row,
});
const reviewLoop = (loop: Partial<WorkspaceReviewLoop>): WorkspaceReviewLoop => ({
  version_id: "v2", version_number: 2, run_id: "new-1", trial_ids: ["new-1"], run_count: 1,
  complete: true, can_review: true, comparable: true, next_step: "新版已试跑 1 次。可以继续核对后交给管理员。",
  limits: [], recheck_rows: [], review_items: [], ...loop,
});
const reviewFeedback = [{mark_id: "m1", text: "请照录贮藏原文。", route: "requirements" as const,
  run_id: "old", version_number: 1, trial_number: 1}];

test("三栏事实突出所选项的原句、显示送达片段，四个去向由作者选择", () => {
  const { ReviewChoice } = require("./WorkspaceReviewLoop");
  const selections: any[] = [];
  render(<ReviewChoice missing={false} disabled={false}
    facts={{requirements: [{status: "related", text: "贮藏照录原文。"}, {status: "related", text: "按原顺序排列。"}],
      items: [{key: "field:B1", label: "1 · 贮藏", item_name: "贮藏", value: "合成结果",
        basis: [{key: "proof", quote: "合成逐字原文。", page: 2}], basis_scope: "row",
        delivery: {kind: "document", entries: [{page: 2, excerpt: "试跑收到的资料是合成内容。"}]}}]}}
    onSelect={(choice: unknown) => selections.push(choice)} />);
  assert.ok(screen.getByText("贮藏照录原文。"));
  const rest = screen.getByText("其余要求（1 句）").closest("details")!;
  assert.equal(rest.open, false);
  assert.ok(within(rest).getByText("按原顺序排列。"));
  assert.ok(screen.getByText("这次提供的资料"));
  assert.ok(screen.getByText("试跑收到的资料是合成内容。"));
  assert.ok(screen.getByText("本行引用，未逐项对应"));
  assert.ok(screen.getByText("合成逐字原文。"));
  assert.equal(screen.queryByRole("textbox"), null);
  for (const label of ["我要补充或修改要求", "要求已写清，这次没做到", "我想核对或补充资料", "暂时说不准，先保存"]) {
    fireEvent.click(button(label));
  }
  assert.deepEqual(selections.map(({route, item_key}) => ({route, item_key})),
    ["requirements", "execution", "materials", "saved"].map(route => ({route, item_key: "field:B1"})));
});

test("新版缺节时状态提示补哪节，仍显示此前完整的试跑证据", () => {
  const { ReviewSummary } = require("./WorkspaceReviewLoop");
  render(<ReviewSummary loop={reviewLoop({complete: false, can_review: false, run_count: 2,
    next_step: "这一版未完成。请补跑出院用药，再重新交给管理员。",
    recheck_rows: [reviewRow({feedback: reviewFeedback, pairing_changed: true,
      before: firstColumn(reviewResult("改前结果", "改前出处")),
      runs: [nextColumn(reviewResult("完整结果", "完整出处")), nextColumn(null, 2)]})]})} />);
  assert.match(screen.getByRole("status").textContent, /未完成.*出院用药/);
  assert.ok(screen.getByText("这一项在新版里找不到对应"));
  assert.equal(screen.queryByText("结果变了"), null);
  assert.ok(screen.getByText("第 2 次试跑"));
  assert.ok(screen.getByText("完整结果"));
  assert.ok(screen.getByText("完整出处"));
});

test("走查 第三栏按当前字段显示明确绑定的引文和空态", () => {
  const { ReviewChoice } = require("./WorkspaceReviewLoop");
  const citation = (key: string, quote: string) => ({key, quote, page: 1});
  const name = citation("name", "通用名称：合成名称");
  const secondName = citation("name2", "通用名称：另一合成名称");
  const weight = citation("weight", "1000克");
  const sentence = citation("sentence", "样品甲净重1000克");
  render(<ReviewChoice missing={false} disabled={false} onSelect={() => undefined}
    facts={{requirements: [], items: [
      {key: "name", label: "1 · 名称", value: "合成名称", basis: [name]},
      {key: "form", label: "1 · 剂型", value: "未标注", basis: [name]},
      {key: "form2", label: "2 · 剂型", value: "未标注", basis: [secondName]},
      {key: "weight", label: "1 · 原净重", value: "1000克", basis: [weight]},
      {key: "converted", label: "1 · 换算净重", value: "1 kg", basis: [weight]},
      {key: "weight2", label: "2 · 换算净重", value: "1 kg", basis: [sentence]},
      {key: "missing", label: "1 · 其他", value: "未标注", basis: []},
    ]}} />);
  const field = screen.getByRole("combobox", {name: "这次核对哪一项"});
  for (const [value, source] of [["name", name], ["form", name], ["form2", secondName],
    ["weight", weight], ["converted", weight], ["weight2", sentence]] as const) {
    fireEvent.change(field, {target: {value}});
    const originals = within(screen.getByRole("heading", {name: "结果引用的原文"}).parentElement!);
    const items = originals.getAllByRole("listitem");
    assert.equal(items.length, 1);
    assert.equal(within(items[0]).getByText(source.quote), items[0]);
  }
  fireEvent.change(field, {target: {value: "name"}});
  fireEvent.change(field, {target: {value: "missing"}});
  const originals = within(screen.getByRole("heading", {name: "结果引用的原文"}).parentElement!);
  assert.ok(originals.getByText("这一项没有标出处。"));
  assert.equal(originals.queryByRole("listitem"), null);
});

test("反馈项默认展开，其他变化只列一次，单跑不补空列", () => {
  const { ReviewSummary } = require("./WorkspaceReviewLoop");
  const form = reviewRow({feedback: reviewFeedback, result_changed: true, source_changed: true,
    before: firstColumn(reviewResult("前版写法", "前版出处")), runs: [nextColumn(reviewResult("新版写法", "新版出处"))]});
  const other = reviewRow({key: "other", label: "规格", result_changed: true,
    before: firstColumn(reviewResult("1 个", "每包 1 个")), runs: [nextColumn(reviewResult("2 个", "每包 2 个"))]});
  const { rerender } = render(<ReviewSummary loop={reviewLoop({run_count: 0,
    recheck_rows: [{...form, runs: []}]})} />);
  assert.ok(screen.getByText("等待再跑一次"));
  assert.equal(screen.queryByText("新版本次"), null);
  rerender(<ReviewSummary loop={reviewLoop({recheck_rows: [form, other]})} />);
  const target = within(screen.getByRole("article", {name: "贮藏"}));
  for (const text of ["前版写法", "前版出处", "新版写法", "新版出处"]) {
    assert.ok(target.getByText(text));
  }
  // Trials are named only by their number; a draft version number would be mistaken for the published one.
  assert.equal(target.getAllByText("第 1 次试跑").length, 2);
  assert.equal(target.queryByText(/第 \d+ 版/), null);
  assert.equal(target.queryByText("同份复跑"), null);
  assert.ok(target.getByText(/我要补充或修改要求/));
  const others = screen.getByText("其他有变化的项目（1 项）").closest("details")!;
  assert.equal(others.open, false);
  assert.equal(within(others).getAllByText("规格").length, 1);
  assert.equal(screen.getAllByText("贮藏", {selector: "h3"}).length, 1);
});

test("整行和逐项引用切换不报出处变化，真实行级变化展示完整引用", () => {
  const { ReviewSummary } = require("./WorkspaceReviewLoop");
  const old = reviewResult("密封保存", "跟这个格对应的旧原句");
  const same = {...old, basis_scope: "row" as const, basis: [...old.basis, {key: "doc", quote: "本行其他依据"}]};
  const row = reviewRow({feedback: reviewFeedback, row_sources_unbound: true, before: firstColumn(old),
    runs: [nextColumn(same)]});
  const { rerender } = render(<ReviewSummary loop={reviewLoop({recheck_rows: [row]})} />);
  assert.ok(screen.getByText("结果没变，本行出处没变；本次未逐项对应"));
  assert.ok(screen.getByText("本行引用，未逐项对应"));
  assert.equal(screen.queryByText("出处变了"), null);
  rerender(<ReviewSummary loop={reviewLoop({recheck_rows: [{...row, source_changed: true,
    row_source_changed: true, before: firstColumn({...old, row_basis: [...old.basis, {key: "lost", quote: "这一行少掉的出处"}]})}]})} />);
  assert.ok(screen.getByText("本行出处变了"));
  assert.ok(screen.getByText("本行全部引用"));
  assert.ok(screen.getByText("这一行少掉的出处"));
  assert.ok(screen.getAllByText("跟这个格对应的旧原句").length >= 2);
});

test("整份文书作出处时默认收起，同一份原文不在每句下面展开；短出处照常显示", () => {
  const { ReviewChecklist } = require("./WorkspaceReviewLoop");
  const whole = "合成整份文书第一行。\n" + "合成文书内容。".repeat(40);
  const cited = (text: string) => ({text, unit_id: "u", basis: [{key: "doc", quote: whole}]});
  const result: WorkspaceReviewItem = {label: "第一部分", value: "", basis: [], claims: [cited("第一句。"), cited("第二句。"),
    {text: "第三句。", unit_id: "u", basis: [{key: "short", quote: "合成短原文"}]}]};
  render(<ReviewChecklist items={[reviewRow({label: "第一部分", choice: "unfixed", feedback: reviewFeedback,
    before: firstColumn(result), runs: [nextColumn(result, 2)]})]} />);
  const folded = screen.getAllByText("查看原文");
  assert.equal(folded.length, 4);
  assert.ok(folded.every((summary: HTMLElement) => !(summary.closest("details") as HTMLDetailsElement).open));
  assert.equal(screen.getAllByText("合成短原文").length, 2);
  assert.ok(screen.getByText("作者看过：没改好"));
  assert.ok(screen.getByText("第 1 次试跑"));
  assert.ok(screen.getByText("第 2 次试跑"));
});

test("下拉和原句只显示文字，不露出 Markdown 记号", () => {
  const { plainText, readableUnitText } = require("./workspace-text") as typeof import("./workspace-text");
  assert.equal(readableUnitText("* **合成提示：** 合成内容。【出处：S1】"), "合成提示： 合成内容。");
  assert.equal(plainText("**三、合成清单**\n\n| 列一 | 列二 |\n| :--- | :--- |\n| 甲 | 乙 |"), "三、合成清单\n\n列一、列二\n甲、乙");
  assert.equal(plainText("剂量 2*3 次，a|b 照原样"), "剂量 2*3 次，a|b 照原样");
});

test("作者状态区保留本版能力和历史草稿提示，交审状态只显示一行", () => {
  const { ReviewSummary } = require("./WorkspaceReviewLoop");
  const reference = "补充的参考资料是否被逐章看到和引用，系统暂时还核对不了";
  const legacy = "旧草稿的核对条件已停用，原反馈仍可查看。";
  const { rerender } = render(<ReviewSummary loop={reviewLoop({})} />);
  assert.equal(screen.queryByText(reference), null);
  assert.equal(screen.queryByText(legacy), null);
  rerender(<ReviewSummary message="已交给管理员核对。" loop={reviewLoop({limits: [reference], legacy_notice: legacy})} />);
  assert.ok(screen.getByText(reference));
  assert.ok(screen.getByText(legacy));
  assert.equal(screen.getByRole("status").textContent, "已交给管理员核对。");
  assert.equal(screen.queryByText(/新版已试跑|已改待试/), null);
});

test("交审清单展开作者的原因并保留前后正文、原句和各自依据", () => {
  const { ReviewSummary } = require("./WorkspaceReviewLoop");
  const old = reviewResult("正文不重复", "改前出处");
  const current = reviewResult("正文不重复", "新版出处");
  const before = {...old, claims: [{text: "旧版原句。", basis: old.basis, unit_id: "part:1"}]};
  const after = {...current, claims: [{text: "新版原句。", basis: current.basis}]};
  const row = reviewRow({label: "记录范围", result_changed: true, source_changed: true, choice: "unfixed",
    review_reasons: ["unfixed", "execution"], feedback: [...reviewFeedback,
      {...reviewFeedback[0], mark_id: "m2", route: "execution", text: "原要求已经写明。", unit_id: "part:1"}],
    before: firstColumn(before), runs: [{...nextColumn(after), section_fallback: true}]});
  render(<ReviewSummary checklist={{title: "交给管理员时要看的地方", items: [row]}} loop={reviewLoop({})} />);
  const review = within(screen.getByRole("region", {name: "交给管理员时要看的地方"}));
  assert.ok(review.getByText("作者看过：没改好"));
  assert.ok(review.getByText(/要求已写清，这次没做到/));
  assert.ok(review.getByText("原要求已经写明。"));
  assert.ok(review.getByText("旧版原句。").closest("[title='反馈对应的原段']"));
  assert.ok(review.getByText("改前出处"));
  assert.ok(review.getByText("新版原句。"));
  assert.ok(review.getByText("新版出处"));
  assert.ok(review.getByText(/下面是新版这一节的内容/));
  assert.equal(review.queryByText("正文不重复"), null);
});

test("较早复跑交审后，作者仍能展开第三跑独有的变化和出处", () => {
  const { ReviewSummary } = require("./WorkspaceReviewLoop");
  const once = reviewResult("按一次收费", "每项计费一次。");
  const twice = reviewResult("按两次收费", "每项计费两次。");
  const row = reviewRow({key: "fee", label: "收费频次", result_changed: true, source_changed: true,
    before: firstColumn(once), runs: [nextColumn(once), nextColumn(once, 2)], other_runs: [nextColumn(twice, 3)]});
  render(<ReviewSummary message="已交给管理员核对。" loop={reviewLoop({recheck_rows: [row]})} />);
  const third = screen.getByText("其他有变化的复跑（1 次）").closest("details")!;
  assert.equal(third.open, false);
  third.open = true;
  assert.ok(within(third).getByText("第 3 次试跑"));
  assert.ok(within(third).getByText("按两次收费"));
  assert.ok(within(third).getByText("每项计费两次。"));
});

test("B1 资料去向可保存要换的资料、缺的原件或要看的部分", () => {
  const { ReviewChoice } = require("./WorkspaceReviewLoop");
  const notes: unknown[] = [];
  render(<ReviewChoice missing disabled={false} saved={{route: "materials"}}
    onSelect={(choice: any, saved: () => void) => { notes.push(choice.material_note); saved(); }} />);
  for (const [action, label] of [["change", "要换哪份资料"], ["missing", "缺哪份原件"], ["scope", "还要让它看哪些部分"]]) {
    fireEvent.click(button(label));
    fireEvent.change(screen.getByRole("textbox", {name: label}), {target: {value: `合成${label}`}});
    fireEvent.click(button("保存资料核对事项"));
    assert.deepEqual(notes.at(-1), {action, text: `合成${label}`});
  }
});

test("工作台保存作者选择，重开仍保留，并允许用第一次完整试跑交审", async () => {
  saved = base();
  const current = {run_id: "new-1", version_id: "v2"};
  const target = reviewRow({feedback: reviewFeedback, review_reasons: ["undecided"],
    before: firstColumn(reviewResult("上一形式", "当时的引文")), runs: [nextColumn(reviewResult("这一形式", "本次的引文"))]});
  const other = reviewRow({key: "other", label: "规格", review_reasons: ["changed"], result_changed: true,
    before: firstColumn(reviewResult("上一形式", "当时的引文")), runs: [nextColumn(reviewResult("这一形式", "本次的引文"))]});
  Object.assign(saved.workspace, {current, review_eligible: true,
    attempts: [{...current, request_key: "first", status: "success"}],
    review_loop: reviewLoop({recheck_rows: [target, other], review_items: [target, other]})});
  const page = render(<NewAuthoringWorkspace initial={saved} />);
  assert.equal(button("先不定").getAttribute("aria-pressed"), "true");
  assert.equal(button("先不定").disabled, false);
  assert.match(button("先不定").className, /bg-primary/);
  assert.equal(button("改好了").disabled, false);
  fireEvent.click(button("没改好，交给管理员看"));
  await waitFor(() => assert.deepEqual(requests.at(-1)?.recheck_choice, {key: "field", evidence_digest: "evidence", choice: "unfixed"}));
  const extras = screen.getByText("其他有变化的项目（1 项）").closest("details")!;
  extras.open = true;
  await waitFor(() => assert.equal(button("看过，没问题").disabled, false));
  fireEvent.click(within(extras).getByRole("button", {name: "看过，没问题"}));
  await waitFor(() => assert.deepEqual(requests.at(-1)?.recheck_choice, {key: "other", evidence_digest: "evidence", choice: "seen"}));
  await waitFor(() => assert.equal(button("撤回看过").disabled, false));
  page.unmount();
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.equal(button("没改好，交给管理员看").getAttribute("aria-pressed"), "true");
  screen.getByText("其他有变化的项目（1 项）").closest("details")!.open = true;
  assert.equal(button("撤回看过").getAttribute("aria-pressed"), "true");
  fireEvent.click(button("最后检查"));
  const checklist = within(screen.getByRole("region", {name: "交给管理员时要看的地方"}));
  assert.ok(checklist.getByText("请照录贮藏原文。"));
  assert.equal(checklist.queryByText("规格"), null);
  fireEvent.click(button("返回当前版试跑结果"));
  const feedbackList = within(screen.getByRole("region", {name: "你反馈的项目"}));
  fireEvent.click(feedbackList.getByRole("button", {name: "用当前结果交给管理员"}));
  await waitFor(() => assert.ok(screen.getAllByText(/已交给管理员核对。/).length));
  // The outcome sits beside the hand-over button, not only at the top of the page.
  assert.ok(within(screen.getByRole("heading", {name: "发布"}).parentElement!).getByText(/管理员核对通过并发布后，大家就能用到/));
  assert.ok(screen.getByRole("region", {name: "交给管理员时要看的地方"}));
  assert.equal(screen.queryByRole("button", {name: "撤回看过"}), null);
  assert.equal(requests.at(-1)?.review_run_id, "new-1");
  assert.equal(requests.some(request => request.purpose === "repeat"), false);
  // Until release the author can still change a choice from the result step.
  fireEvent.click(button("返回当前版试跑结果"));
  const reopened = within(screen.getByRole("region", {name: "你反馈的项目"}));
  assert.equal(reopened.getByRole("button", {name: "改好了"}).disabled, false);
  assert.equal(reopened.getByText("请照录贮藏原文。").closest("ul")?.className.includes("rounded"), false);
});

for (const [currentOk, repeatOk] of [[false, true], [true, false]] as const) {
  test(`结果页“用当前结果交给管理员”交出正在看的这次（主试跑${currentOk ? "可交" : "不可交"}，复跑${repeatOk ? "可交" : "不可交"}）`, async () => {
    saved = base();
    const current = {run_id: "new-1", version_id: "v2"};
    const target = reviewRow({feedback: reviewFeedback, review_reasons: ["undecided"],
      before: firstColumn(reviewResult("上一形式", "当时的引文")), runs: [nextColumn(reviewResult("这一形式", "本次的引文"))]});
    Object.assign(saved.workspace, {current, review_eligible: currentOk,
      attempts: [{run_id: "new-2", version_id: "v2", base_run_id: "new-1", request_key: "repeat", purpose: "repeat",
        status: "success", complete: repeatOk, review_eligible: repeatOk},
        {...current, request_key: "first", status: "success", complete: currentOk, review_eligible: currentOk}],
      review_loop: reviewLoop({trial_ids: ["new-1", "new-2"], run_count: 2, recheck_rows: [target], review_items: [target]})});
    render(<NewAuthoringWorkspace initial={saved} />);
    await screen.findByText("报告正文 new-1");
    const handOver = () => {
      const buttons = screen.getAllByRole("button", {name: "用当前结果交给管理员"}) as HTMLButtonElement[];
      assert.equal(buttons.length, 1);
      return buttons[0];
    };
    // A result that does not qualify is never swapped for another one: its button stays disabled.
    assert.equal(handOver().disabled, !currentOk);
    fireEvent.click(button("试跑 2"));
    await screen.findByText("报告正文 new-2");
    assert.equal(handOver().disabled, !repeatOk);
    const shown = repeatOk ? "new-2" : "new-1";
    if (!repeatOk) {
      fireEvent.click(button("试跑 1"));
      await screen.findByText("报告正文 new-1");
    }
    const sent = requests.length;
    fireEvent.click(handOver());
    await waitFor(() => assert.ok(screen.getAllByText(/已交给管理员核对。/).length));
    assert.equal(requests.length, sent + 1);
    assert.equal(requests.at(-1)?.review_run_id, shown);
    // The administrator's review opens the run that was handed over.
    assert.equal(saved.workspace.review_target.run_id, shown);
    if (repeatOk) assert.equal(button("用同份复跑结果交给管理员").disabled, true);
    fireEvent.click(button("返回当前版试跑结果"));
    fireEvent.click(button(repeatOk ? "试跑 2" : "试跑 1"));
    await screen.findByText(`报告正文 ${shown}`);
    assert.equal(handOver().disabled, true);
  });
}

test("旧版交审提示对作者说“请你重新提交”", () => {
  saved = base();
  const current = {run_id: "new-1", version_id: "v2"};
  Object.assign(saved.workspace, {current, review_eligible: true,
    review_target: {...current, status: "needs_update", message: "这是旧版交审记录，请作者重新提交本版本的核对清单。"},
    attempts: [{...current, request_key: "first", status: "success"}], review_loop: reviewLoop({})});
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.equal(screen.getByRole("status").textContent, "这是旧版交审记录，请你重新提交本版本的核对清单。");
});

test("对照卡下可用同一份材料复跑", async () => {
  saved = base();
  const current = {run_id: "new-1", version_id: "v2"};
  Object.assign(saved.workspace, {current, attempts: [{...current, request_key: "first", status: "success"}],
    review_loop: reviewLoop({recheck_rows: [reviewRow({feedback: reviewFeedback,
      before: firstColumn(reviewResult("上一形式", "当时的引文")), runs: [nextColumn(reviewResult("这一形式", "本次的引文"))]})]})});
  render(<NewAuthoringWorkspace initial={saved} />);
  const repeat = button("同一份再跑一次");
  assert.ok(screen.getByRole("article", {name: "贮藏"}).compareDocumentPosition(repeat) & dom.window.Node.DOCUMENT_POSITION_FOLLOWING);
  fireEvent.click(repeat);
  await screen.findByText("报告正文 new-2");
  assert.equal(requests.at(-1)?.purpose, "repeat");
  assert.equal(requests.at(-1)?.base_run_id, "new-1");
  assert.equal(requests.at(-1)?.base_version_id, "v2");
});

test("待更新的交审清单标明是重新提交预览，缺节仍指明要补哪节", async () => {
  saved = base();
  const current = {run_id: "new-1", version_id: "v2"};
  Object.assign(saved.workspace, {current, review_eligible: true,
    review_target: {...current, status: "needs_update", message: "交审待更新。原试跑凭证无法核对。"},
    attempts: [{...current, request_key: "first", status: "success"}],
    review_loop: reviewLoop({can_review: false, complete: false,
      incomplete_trials: [{run_id: "new-2", parts: ["出院用药"]}],
      next_step: "这一版未完成。未交付：出院用药。请完整补跑后交给管理员。"})});
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("最后检查"));
  assert.ok(screen.getByRole("region", {name: "重新交给管理员时要看的地方"}));
  assert.match(screen.getByRole("status").textContent, /需要重新交给管理员.*出院用药/);
  assert.equal(screen.queryByRole("button", {name: "用当前结果交给管理员"}), null);
});

test("已发布时只显示保存的交审清单和作者选择", () => {
  saved = base();
  const current = {run_id: "new-1", version_id: "v2"};
  const row = reviewRow({choice: "fixed", feedback: [{...reviewFeedback[0], text: "合成反馈原话",
    material_note: {action: "missing", text: "补第 1 页原件"}}]});
  Object.assign(saved.workspace, {current, current_published: true, review_eligible: true,
    attempts: [{...current, request_key: "first", status: "success"}],
    review_target: {...current, review_items: [row]},
    review_loop: reviewLoop({recheck_rows: [reviewRow({label: "未提交的实时行"})], review_items: []})});
  render(<NewAuthoringWorkspace initial={saved} />);
  const checklist = within(screen.getByRole("region", {name: "交给管理员时要看的地方"}));
  assert.ok(checklist.getByText("作者看过：改好了"));
  assert.equal(checklist.getByText("合成反馈原话").textContent, "合成反馈原话");
  assert.ok(checklist.getByText("补第 1 页原件"));
  assert.equal(checklist.queryByText("未提交的实时行"), null);
  assert.equal(checklist.queryByRole("button"), null);
  assert.equal(screen.queryByRole("button", {name: "同一份再跑一次"}), null);
});

test("刷新恢复已选核对位置，保存去向后清掉本标签页临时副本", () => {
  const { ReviewChoice } = require("./WorkspaceReviewLoop");
  const open = () => render(<ReviewChoice draftId="B1-reload" missing disabled={false}
    facts={{requirements: [], items: [{...reviewResult("结果", "出处"), key: "field", label: "贮藏"}]}}
    onSelect={(_: unknown, saved: () => void) => saved()} />);
  const initial = open();
  fireEvent.change(screen.getByRole("combobox", {name: "这次核对哪一项"}), {target: {value: "field"}});
  initial.unmount();
  open();
  assert.equal(screen.getByRole("combobox", {name: "这次核对哪一项"}).value, "field");
  assert.ok(screen.getByText("可点结果里的出处查看原文。"));
  fireEvent.click(button("暂时说不准，先保存"));
  assert.equal(window.sessionStorage.getItem("authoring-review:B1-reload"), null);
});

test("未提交的修改意见连同指出位置在刷新后恢复，记下后清掉暂存", async () => {
  saved = base();
  const current = { run_id: "run-reload", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-reload": { result_digest: "digest", units: [{ unit_id: "u", unit_digest: "d", text: "当前结论" }] } } });
  const first = render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.change(await screen.findByLabelText(/指出位置/), { target: { value: "u" } });
  fireEvent.change(screen.getByLabelText("修改意见"), { target: { value: "还没提交的意见" } });
  first.unmount();
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => assert.equal((screen.getByLabelText("修改意见") as HTMLTextAreaElement).value, "还没提交的意见"));
  assert.equal((screen.getByLabelText(/指出位置/) as HTMLSelectElement).value, "u");
  fireEvent.click(button("记下这处"));
  await waitFor(() => assert.equal(requests.find(item => item.marks)?.marks?.[0]?.unit_id, "u"));
  await waitFor(() => assert.equal(window.sessionStorage.getItem("authoring-review:run-reload:mark"), null));
  assert.equal(window.sessionStorage.getItem("authoring-review:run-reload:unit"), null);
});

test("反馈以“项目名：”开头时预选同名的唯一一项，同名多项或已保存时不猜", () => {
  const { ReviewChoice, itemFromFeedback } = require("./WorkspaceReviewLoop");
  const items = [{...reviewResult("结果", "出处"), key: "a", label: "1 · 用法用量", item_name: "用法用量"},
    {...reviewResult("结果", "出处"), key: "b", label: "1 · 检验项目", item_name: "检验项目"}];
  assert.equal(itemFromFeedback("用法用量：应照录原文", items), "a");
  assert.equal(itemFromFeedback(" 检验项目: 漏了一项", items), "b");
  assert.equal(itemFromFeedback("收费项目：不在本行", items), "");
  assert.equal(itemFromFeedback("这一行用法用量写错了", items), "");
  assert.equal(itemFromFeedback("用法用量：重复", [...items, {...items[0], key: "c"}]), "");
  const open = (saved?: unknown) => render(<ReviewChoice missing={false} disabled={false} feedbackText="检验项目：漏了一项"
    saved={saved} facts={{requirements: [], items}} onSelect={() => undefined} />);
  const page = open();
  assert.equal((screen.getByRole("combobox", {name: "这次核对哪一项"}) as HTMLSelectElement).value, "b");
  page.unmount();
  open({route: "saved"});
  assert.equal((screen.getByRole("combobox", {name: "这次核对哪一项"}) as HTMLSelectElement).value, "");
});

test("复跑让作者的选择失效时，就地说明原因", () => {
  const { ReviewSummary } = require("./WorkspaceReviewLoop");
  render(<ReviewSummary onChoose={() => undefined} loop={reviewLoop({recheck_rows: [reviewRow({feedback: reviewFeedback,
    choice: "undecided", choice_reset: "result", result_changed: true,
    before: firstColumn(reviewResult("改前结果", "改前出处")), runs: [nextColumn(reviewResult("新结果", "新出处"))]})]})} />);
  assert.ok(screen.getByText("复跑后这一项的结果变了，之前的选择已清空，请重新看一下。"));
});

test("暂存的位置已失效时保留意见、要求重选，不会挂到整份报告", async () => {
  saved = base();
  const current = { run_id: "run-stale", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-stale": { result_digest: "digest", units: [{ unit_id: "u", unit_digest: "d", text: "当前结论" }] } } });
  window.sessionStorage.setItem("authoring-review:run-stale:unit", JSON.stringify("gone"));
  window.sessionStorage.setItem("authoring-review:run-stale:mark", JSON.stringify("保留的意见"));
  const before = requests.length;
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByText("之前选的位置在这次结果里找不到了，意见已保留，请重新选一下位置。");
  assert.equal((screen.getByLabelText("修改意见") as HTMLTextAreaElement).value, "保留的意见");
  assert.equal((button("记下这处") as HTMLButtonElement).disabled, true);
  assert.equal(requests.slice(before).some(item => item.marks), false);
  fireEvent.change(screen.getByLabelText(/指出位置/), { target: { value: "u" } });
  assert.equal((button("记下这处") as HTMLButtonElement).disabled, false);
  fireEvent.change(screen.getByLabelText(/指出位置/), { target: { value: "" } });
  fireEvent.click(button("记下这处"));
  await waitFor(() => assert.equal(requests.slice(before).find(item => item.marks)?.marks?.[0]?.unit_id, null));
});

test("提交成功只清理提交时那份草稿，页面上已切换的草稿不受影响", () => {
  const { useReviewDraft } = require("./WorkspaceReviewLoop");
  window.sessionStorage.setItem("authoring-review:乙", JSON.stringify("乙的意见"));
  let discard: (id: string, cleared: string) => void = () => undefined;
  function Probe({ id }: { id: string }) {
    const [value, , drop] = useReviewDraft(id, "");
    discard = drop;
    return <p>{`值:${value}`}</p>;
  }
  window.sessionStorage.setItem("authoring-review:甲", JSON.stringify("甲的意见"));
  const page = render(<Probe id="甲" />);
  page.rerender(<Probe id="乙" />);
  act(() => discard("甲", ""));
  assert.ok(screen.getByText("值:乙的意见"));
  assert.equal(window.sessionStorage.getItem("authoring-review:甲"), null);
  assert.equal(window.sessionStorage.getItem("authoring-review:乙"), JSON.stringify("乙的意见"));
});

test("选择失效的原因在还没有新试跑时也显示，长项目名也能预选", () => {
  const { ReviewSummary, itemFromFeedback } = require("./WorkspaceReviewLoop");
  render(<ReviewSummary onChoose={() => undefined} loop={reviewLoop({recheck_rows: [reviewRow({feedback: reviewFeedback,
    choice: "undecided", choice_reset: "feedback", before: firstColumn(reviewResult("新版结果", "新版出处"))})]})} />);
  assert.ok(screen.getByText("这一项有新的反馈，之前的选择已清空，请重新看一下。"));
  const name = "合成长项目名".repeat(6);
  assert.equal(itemFromFeedback(`${name}：照录`, [{...reviewResult("结果", "出处"), key: "long", item_name: name}]), "long");
});

const { CalculationConfiguration } = require("./checking-calculation-ui") as typeof import("./checking-calculation-ui");

test("批量汇总大纲即时预览，生成分析须单独点击", async () => {
  reportPreviewRequests.length = 0;
  const { ReportBlueprintEditor } = require("./report-blueprint-ui") as typeof import("./report-blueprint-ui");
  const workspace = { ...base().workspace, report_single_capable: false, report_blueprint: {
    schema_version: "report_blueprint/v1", single: { parts: [] }, batch: { parts: [
      { kind: "metric", id: "stats", title: "按类别", check_ids: [], statuses: [], labels: {},
        query: { unit: "object", group_by: [], measures: ["count"],
        filters: [], numerator: [], denominator: [], descending: true } },
      { kind: "prose", id: "analysis", title: "汇总说明", requirement: "概述" },
    ] },
  } } as React.ComponentProps<typeof ReportBlueprintEditor>["workspace"];
  let layout = workspace.report_blueprint;
  const { rerender } = render(<ReportBlueprintEditor workspace={workspace} disabled={false} save={value => { layout = value; }}
    upload={() => {}} batchTrial={{ draftId: "draft", runId: "run" }} />);
  await screen.findByText("共 4 份");
  fireEvent.click(button("设置 按类别"));
  fireEvent.change(screen.getByRole("combobox", { name: "第 1 个分组" }), { target: { value: "table:类别" } });
  await screen.findByText("按类别统计出 2 组");
  assert.ok(button("生成分析预览").disabled);
  assert.equal(reportPreviewRequests.filter(request => request.revision != null).length, 0);
  fireEvent.click(button("保存报告大纲"));
  rerender(<ReportBlueprintEditor workspace={{ ...workspace, report_blueprint: layout }} disabled={false}
    save={() => {}} upload={() => {}} batchTrial={{ draftId: "draft", runId: "run" }} />);
  await waitFor(() => assert.equal(button("生成分析预览").disabled, false));
  fireEvent.click(button("生成分析预览"));
  await waitFor(() => assert.equal(reportPreviewRequests.filter(request => request.revision === 2).length, 1));
});

function calculationOptions(): React.ComponentProps<typeof CalculationConfiguration>["options"] {
  return {
    choices: { source_id: "orders", sample_version_id: "record", start: "same_day",
      include: [{ name: "合成品种", group: "品种", form: "剂型", mode: "contains", route: "" }],
      exclude: [], comparison: [], comparison_aspect: null, unmatched: "pending", temporary: "execution",
      immediate_frequency: [], include_end: true, use_discharge: false, gap_days: 0, same_day: "count_each",
      daily_dose: null, day_count_aspects: [] },
    sources: [{ id: "orders", label: "原始医嘱" }],
  };
}

test("更改计算口径后必须用同一份病历重新试算才能确认", async () => {
  const options = calculationOptions();
  const confirmed: unknown[] = [];
  render(<CalculationConfiguration options={options} aspects={[]} labels={[]} disabled={false}
    requirementsPending={false} onChange={() => undefined} onNarrow={() => undefined} onPreview={async choices => ({
      hash: choices.start, objects: [], input_rows: 2,
    })} onConfirm={async (choices, hash) => { confirmed.push([choices.sample_version_id, hash]); }} />);
  fireEvent.click(button("先试算"));
  await screen.findByRole("button", { name: "确认计算口径和试用病历" });
  fireEvent.change(screen.getByLabelText("长期医嘱从哪天算"), { target: { value: "next_day" } });
  assert.equal(screen.queryByRole("button", { name: "确认计算口径和试用病历" }), null);
  fireEvent.click(button("先试算"));
  fireEvent.click(await screen.findByRole("button", { name: "确认计算口径和试用病历" }));
  await waitFor(() => assert.deepEqual(confirmed, [["record", "next_day"]]));
});

test("频次原始行送审，对照病历使用试算返回的确切解析版本确认", async () => {
  const options = calculationOptions();
  options.choices!.daily_dose = {aspect:"dose", unit:"mg", frequencies:{QD:"1"}};
  const submitted: unknown[] = [];
  const confirmed: unknown[] = [];
  const comparison = {adapter_key:"record-checking", material_id:"encounter", material_revision:"record",
    source_revision:"exact-parse", source_kind:"mda_medcase"};
  render(<CalculationConfiguration options={options} aspects={[{id:"dose", label:"剂量"}]} labels={[]}
    disabled={false} requirementsPending={false} onChange={() => undefined} onNarrow={() => undefined}
    onPreview={async (choices, selected) => {
      submitted.push([choices.daily_dose?.frequencies, selected]);
      if (submitted.length === 1) throw new Error("第 3 行与第 1 行频次重复");
      return {hash:"confirmed", objects:[], input_rows:2, comparison:{objects:[]}, comparison_material:comparison};
    }} onConfirm={async (_choices, hash, _labels, material) => { confirmed.push([hash, material]); }} />);
  const frequency = screen.getByLabelText(/频次对应次数/);
  fireEvent.change(frequency, {target:{value:"QD=1\n\nQD=2\nBID 2"}});
  fireEvent.click(button("选择对照病历（可选）"));
  fireEvent.click(await screen.findByRole("button", {name:"选病历"}));
  fireEvent.click(button("先试算"));
  await waitFor(() => assert.equal((button("先试算") as HTMLButtonElement).disabled, false));
  assert.equal(screen.queryByRole("button", { name:"确认计算口径和试用病历" }), null);
  assert.deepEqual(submitted[0], ["QD=1\n\nQD=2\nBID 2", {
    adapter_key:"record-checking", material_id:"encounter", material_revision:"record"}]);
  fireEvent.change(frequency, {target:{value:"QD=1\nBID=2"}});
  fireEvent.click(button("先试算"));
  await screen.findByText("对照病历按本次口径计算");
  fireEvent.click(button("确认计算口径和试用病历"));
  await waitFor(() => assert.deepEqual(confirmed, [["confirmed", comparison]]));
});

test("明确列出本次无法交付的背景，要求作者修改后才能试算", () => {
  const options = {...calculationOptions(), supported_facts:"只使用本次可提供的材料",
    background_gaps:[{label:"已确认使用的记录", text:"病程记录和检验结果"}]};
  const adopted: string[] = [];
  render(<CalculationConfiguration options={options} aspects={[]} labels={[]} disabled={false}
    requirementsPending={false} onChange={() => undefined} onNarrow={facts => adopted.push(facts)}
    onPreview={async () => null} onConfirm={async () => undefined}/>);
  assert.ok(screen.getByText("病程记录和检验结果"));
  assert.equal((button("先试算") as HTMLButtonElement).disabled, true);
  fireEvent.click(button("改用本次可提供的资料"));
  assert.deepEqual(adopted, [options.supported_facts]);
  assert.equal((button("先试算") as HTMLButtonElement).disabled, true);
});

afterEach(() => { cleanup(); saved = undefined; suggestion = undefined; revisionComplete = undefined;
  readbackLanded = false;
  materialComplete = undefined; interruptRevision = false; selectedMaterial = material; resultViews = {};
  packetResults = {}; interruptRepeat = undefined; documentStatus = "running"; workspaceResult = undefined; libraryPickerFilters = undefined;
  rejectMaterial = undefined; rejectRequirements = undefined; rejectStart = undefined;
  beforeIdentify = undefined; beforeInspect = undefined; unsupportedQuestion = undefined; identifyRunQuestions = undefined; extraEditTargets = []; authoringReads.length = 0;
  requests.length = 0; previewReads.length = 0; });

test("first creation keeps an in-flight identification after the URL changes and loads a different draft", async () => {
  window.history.replaceState(null, "", "/skill-studio/create");
  const description = "按栏目整理材料。";
  suggestion = { document: { policy: "per_run", sections: { output: description }, suggestion: { granularity: "whole" } } };
  let finishIdentify!: () => void;
  beforeIdentify = () => new Promise<void>(resolve => { finishIdentify = resolve; });
  const page = render(<AuthoringCreatePage />);
  fireEvent.change(screen.getByLabelText("工作说明"), { target: { value: description } });
  fireEvent.click(button("去试一试"));
  await waitFor(() => assert.equal(new URL(window.location.href).searchParams.get("draft_id"), "draft"));
  page.rerender(<AuthoringCreatePage />);
  await waitFor(() => assert.ok(screen.getByText("正在理解工作说明…")));
  finishIdentify();
  await screen.findByRole("heading", { name: "这次拿什么试" });
  assert.deepEqual(authoringReads, []);

  saved = { ...base(), form_draft_id: "another", form: { ...base().form, authoring_entry: { original_text: "另一份草稿" } },
    workspace: { ...base().workspace, adapter_key: null } };
  window.history.replaceState(null, "", "/skill-studio/create?draft_id=another");
  page.rerender(<AuthoringCreatePage />);
  await waitFor(() => assert.deepEqual(authoringReads, ["another"]));
  assert.equal((await screen.findByLabelText("工作说明") as HTMLTextAreaElement).value, "另一份草稿");
});

test("an old chain can copy its steps to the workspace, which asks to rewrite unsupported requirements", async () => {
  window.history.replaceState(null, "", "/skill-studio/create?draft_id=old");
  const steps = ["先运行已发布技能 A。", "再把上一步的结果交给已发布技能 B。"];
  saved = { form_draft_id: "old", legacy_authoring_read_only: true, form: { ...base().form,
    mode: "workflow", authoring_entry: null, cards: { steps: steps.map(description => ({ description })) } } };
  unsupportedQuestion = "目前串联只支持在这里新写的步骤。";
  render(<AuthoringCreatePage />);
  assert.ok(await screen.findByText(/先运行已发布技能 A。\s*2\. 再把上一步的结果交给已发布技能 B。/));
  assert.equal(screen.queryByRole("button", { name: "保存草稿" }), null);
  fireEvent.click(button("带原话去新建"));
  await screen.findByLabelText("工作说明");
  assert.equal(requests[0].form.authoring_entry.original_text, `步骤\n1. ${steps[0]}\n2. ${steps[1]}`);
  assert.equal(requests[0].form.authoring_entry.route, null);
  fireEvent.click(button("去试一试"));
  assert.ok(await screen.findByText(unsupportedQuestion));
  assert.equal(screen.queryByLabelText("补充回答"), null);
  assert.ok(screen.getByText("请修改工作说明后重试。"));
  assert.equal(screen.queryByText("确认先后各步"), null);
  assert.equal(requests.filter(request => request.form).length, 1);
});

test("识别失败保留工作说明，可以直接点去试一试重试", async () => {
  const question = "系统这次没能识别你的工作说明，内容已保留，无需补写，请再点一次“去试一试”。";
  saved = { ...base(), workspace: { ...base().workspace, adapter_key: null, shape: null, materials: {},
    identification: { key: "model-failed", question } } };
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(screen.getByText(question));
  assert.equal(screen.queryByLabelText("补充回答"), null);
  assert.equal(screen.queryByRole("button", { name: "提交补充回答" }), null);
  assert.equal((screen.getByLabelText("工作说明") as HTMLTextAreaElement).value, original);

  fireEvent.click(button("去试一试"));
  await screen.findByRole("heading", { name: "这次拿什么试" });
  assert.equal(saved.form.authoring_entry.original_text, original);
  assert.equal(screen.queryByText(question), null);
});

test("单文件确认页预填作者写明的三列和每次提供的主资料", async () => {
  const columns = ["项目", "原文写法", "原文位置"];
  const source = "每次给你一份说明书";
  const output = "整理通用名称、剂型、规格和贮藏条件。";
  suggestion = {document: {policy: "per_run", sections: {output}, suggestion: {
    source: "per_run", source_quote: source, granularity: "whole"}, suggested_shape: {kind: "row",
    fields: columns.map((label, index) => ({key: `field_${index + 1}`, type: "cited_text", label}))}}};
  render(<NewAuthoringWorkspace />);
  fireEvent.change(screen.getByLabelText("工作说明"), {target: {value: `${source}。请读完整份材料，${output}每项一行，列为${columns.join("、")}。`}});
  fireEvent.click(button("去试一试"));
  assert.ok(screen.getByText("正在理解工作说明…"));
  await screen.findByText(output);
  assert.deepEqual(columns.map((_, index) => screen.getByLabelText(`栏目 ${index + 1}`).value), columns);
  assert.equal(screen.queryByLabelText("补充回答"), null);
  assert.equal(screen.queryByText("这份文件是本次要处理的主资料吗？"), null);
  fireEvent.click(button("选择主资料"));
  fireEvent.click(button("选试跑文件"));
  assert.equal(screen.queryByText("这份文件是本次要处理的主资料吗？"), null);
  assert.equal(button("开始试跑").disabled, false);
});

test("作者未说明主资料用途时在选文件后再问，并给空栏目提示", () => {
  saved = {...base(), workspace: {...base().workspace, adapter_key: "document-file", materials: {}, shape: null,
    adapter_view: {suggestion: {granularity: "whole"}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.equal(screen.queryByText("这份文件是本次要处理的主资料吗？"), null);
  assert.ok(screen.getByPlaceholderText("填写栏目名称"));
  fireEvent.click(button("选择主资料"));
  fireEvent.click(button("选试跑文件"));
  assert.ok(screen.getByText("这份文件是本次要处理的主资料吗？"));
});

test("新一次试跑进行中时标题仍是试跑结果，不写成之前的试跑结果", async () => {
  workspaceResult = report("partial");
  documentStatus = "running";
  saved = {...base(), workspace: {...base().workspace, adapter_key: "document-file", current: {run_id: "done-run", version_id: "v1"},
    attempts: [{run_id: "document-run", status: "running", active: true, purpose: "revision", version_id: "v2"},
      {run_id: "done-run", status: "success", purpose: "initial", version_id: "v1"}],
    views: {"document-run": {units: [], result_digest: "empty"}, "done-run": {units: [], result_digest: "done"}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("试跑 2"));
  await waitFor(() => assert.ok(screen.getByText("正在处理试用材料…")));
  assert.ok(screen.getByRole("heading", {name: "试跑结果"}));
  assert.equal(screen.queryByText("之前的试跑结果"), null);
});

test("单文件运行中只显示进行状态，停止且无结果时不显示标记", async () => {
  workspaceResult = report("partial");
  saved = {...base(), workspace: {...base().workspace, adapter_key: "document-file",
    attempts: [{run_id: "document-run", status: "running", active: true, purpose: "initial"}],
    views: {"document-run": {units: [], result_digest: "empty"}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => assert.ok(previewReads.includes("document-run")));
  assert.ok(screen.getByText("正在处理试用材料…"));
  assert.ok(!screen.queryByRole("table", {name: "本次检查的对象"}));
  assert.equal(screen.queryByText(/本次没有可查看/), null);
  fireEvent.click(button("停止试跑"));
  await screen.findByText("已停止试跑。", {}, {timeout: 4000});
  assert.equal(screen.queryByLabelText("修改意见"), null);
});

for (const adapter of ["record-checking", "table-checking"] as const) {
  test(`${adapter} 运行和停止后都显示已有逐项结果`, async () => {
    workspaceResult = adapter === "table-checking"
      ? {...report("partial"), table_review_contract: "frozen_table_items_v1"}
      : report("partial");
    saved = {...base(), workspace: {...base().workspace, adapter_key: adapter,
      attempts: [{run_id: "document-run", status: "running", active: true, purpose: "initial"}]}};
    render(<NewAuthoringWorkspace initial={saved} />);
    await screen.findByRole("table", {name: "本次检查的对象"});
    assert.ok(screen.getAllByText(/检查中/).length);
    assert.ok(!screen.queryByText("正在处理试用材料…"));
    fireEvent.click(button("停止试跑"));
    await waitFor(() => assert.ok(!screen.queryByRole("button", {name: "停止试跑"})), {timeout: 4000});
    assert.ok(screen.getByRole("table", {name: "本次检查的对象"}));
    assert.ok(!screen.queryByText("已停止试跑。"));
  });
}

test("旧逐段工作说明可复制到新工作区，原文和参考角色保留", async () => {
  const text = "固定使用已选资料。先逐段整理，再汇总。栏目：原文、页码。";
  saved = {...base(), form: {...base().form, processing: "material", basis_file_ids: ["parsed-reference"],
      authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "document-file", shape: null,
      materials: {primary: {adapter_key: "document-file", material_id: "synthetic-doc", material_revision: "rev"}},
      adapter_view: {policy: "fixed", suggestion: {granularity: "parts_then_merge"}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.equal(screen.queryByRole("button", {name: "带上要求去整理"}), null);
  assert.equal(screen.queryByRole("button", {name: "开始试跑"}), null);
  fireEvent.click(button("复制工作说明去新建"));
  await waitFor(() => assert.equal(requests.length, 1));
  assert.equal(requests[0].key, null);
  assert.deepEqual(requests[0].form.authoring_entry, {original_text: text, route: null});
  assert.deepEqual(requests[0].form.basis_file_ids, ["parsed-reference"]);
});

test("旧逐段工作区可读回原话，保留下一轮选材给新工作区", async () => {
  const text = "先逐段整理，再汇总。";
  saved = {...base(), form: {...base().form, basis_file_ids: ["parsed-reference"],
    authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "document-file",
      adapter_view: {suggestion: {granularity: "parts_then_merge"}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(screen.getByText(text));
  assert.ok(button("复制工作说明去新建"));
  assert.equal(requests.length, 0);
});

test("带附件的逐段草稿确认主 PDF 和试跑范围后可以启动", async () => {
  saved = {...base(), form: {...base().form, basis_file_ids: ["parsed-reference"],
      assets: [{file_id: "example.xlsx", role: "output_sample"}]},
    workspace: {...base().workspace, adapter_key: "fixed-workflow", materials: {}, shape: null,
      adapter_view: {kind: "document_parts", requirements: {columns: ["摘要"]}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("选择试用资料"));
  fireEvent.click(await screen.findByRole("button", {name: "已解析资料.pdf"}));
  assert.ok(await screen.findByText("本次只用所选 PDF 作为主资料。其余参考资料和示例留在草稿中。"));
  fireEvent.click(button("确认资料用途和试跑范围"));
  await waitFor(() => assert.equal(requests.at(-1)?.action, "confirm_workflow_material"));
  assert.equal(requests.at(-1).payload.file_id, "parsed-reference");
  assert.equal(requests.at(-1).payload.confirm_attachment_roles, true);
  assert.deepEqual(requests.at(-1).payload.item_keys, ["page-1"]);
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
});

test("批量草稿点确定后直接出现确认清单并保存所选的两份上传", async () => {
  saved = {...base(), workspace: {...base().workspace, adapter_key: "fixed-workflow", materials: {}, shape: null,
    adapter_view: {kind: "encounter_batch", requirements: {skill_id: "synthetic-skill", version_id: "skill-version"}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("选择试用资料"));
  fireEvent.click(await screen.findByRole("checkbox", {name: "选择病案号 合成A"}));
  fireEvent.click(screen.getByRole("checkbox", {name: "选择病案号 合成B"}));
  fireEvent.click(button("确定（2 份）"));
  const confirm = await screen.findByRole("button", {name: "确认清单"});
  assert.equal(screen.queryByRole("dialog"), null);
  assert.equal((button("开始试跑") as HTMLButtonElement).disabled, true);
  fireEvent.click(confirm);
  const encounters = selectedEncounters.map(row => ({
    encounter_id: row.encounter_id, version_id: row.default_readable_version_id,
  }));
  await waitFor(() => assert.equal((button("开始试跑") as HTMLButtonElement).disabled, false));
  assert.deepEqual(requests.map(request => ({action: request.action, payload: request.payload})), [
    {action: "inspect_workflow_material", payload: {encounters}},
    {action: "confirm_workflow_material", payload: {encounters, selection_digest: "record-scope", slot: "primary"}},
  ]);
  assert.ok(screen.getByText("2 份病历"));
});

test("先后两步的草稿允许编辑步骤并确认第一步交出的栏目", async () => {
  saved = {...base(), workspace: {...base().workspace, adapter_key: "fixed-workflow", materials: {}, shape: null,
    adapter_view: {kind: "step_chain", steps: [{text: "先从说明书整理用法用量要点。"}, {text: "再据此写一段给患者的用药提示。"}]}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(await screen.findByText("先从说明书整理用法用量要点。"));
  assert.ok(screen.getByText("再据此写一段给患者的用药提示。"));
  assert.ok(screen.getByText("只依据第一步核对过的内容来做。"));
  fireEvent.change(screen.getByLabelText("第一步栏目 1"), {target: {value: "用法用量"}});
  fireEvent.click(button("添加栏目"));
  fireEvent.change(screen.getByLabelText("第一步栏目 2"), {target: {value: "用法用量"}});
  assert.equal(button("确认两步和第一步栏目").hasAttribute("disabled"), true);
  fireEvent.change(screen.getByLabelText("第一步栏目 2"), {target: {value: "特殊人群"}});
  fireEvent.click(button("确认两步和第一步栏目"));
  await waitFor(() => assert.equal(requests.at(-1)?.action, "confirm_workflow_requirements"));
  assert.deepEqual(requests.at(-1).payload, {steps: [
    {source: "private", text: "先从说明书整理用法用量要点。", columns: ["用法用量", "特殊人群"]},
    {source: "private", text: "再据此写一段给患者的用药提示。"},
  ]});
});

test("串联既有确认后修改要求，试跑需等当前表单确认成功", async () => {
  const steps = [{text: "读取资料。", columns: ["要点"]}, {text: "整理要点。"}];
  saved = {...base(), workspace: {...base().workspace, adapter_key: "fixed-workflow",
    materials: {primary: {adapter_key: "fixed-workflow", material_id: "selection", material_revision: "scope"}},
    adapter_view: {kind: "step_chain", steps, requirements: {steps}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(screen.getByText("已保存执行要求。"));
  assert.equal(button("开始试跑").hasAttribute("disabled"), false);
  fireEvent.change(screen.getByLabelText("第一步栏目 1"), {target: {value: "摘录"}});
  assert.equal(button("开始试跑").hasAttribute("disabled"), true);
  fireEvent.change(screen.getByLabelText("第一步栏目 1"), {target: {value: "要点"}});
  assert.equal(button("开始试跑").hasAttribute("disabled"), false);
  fireEvent.change(screen.getByLabelText("第二步要求"), {target: {value: "保存冲突时的临时要求。"}});
  assert.equal(button("开始试跑").hasAttribute("disabled"), true);
  assert.equal(screen.queryByText("已保存执行要求。"), null);
  assert.ok(screen.getByText("步骤有未确认的修改，请先确认再试跑。"));
  fireEvent.click(button("开始试跑"));
  assert.equal(requests.length, 0);
  fireEvent.click(button("确认两步和第一步栏目"));
  assert.ok(await screen.findByRole("alert"));
  assert.equal(button("开始试跑").hasAttribute("disabled"), true);
  assert.equal(screen.queryByText("已保存执行要求。"), null);
  fireEvent.change(screen.getByLabelText("第二步要求"), {target: {value: "只取第二段摘要。"}});
  fireEvent.click(button("确认两步和第一步栏目"));
  assert.ok(await screen.findByText("已保存执行要求。"));
  assert.equal(button("开始试跑").hasAttribute("disabled"), false);
});

test("串联确认页显示未安排原句和能力范围提示", async () => {
  const steps = [{text: "读取资料。"}, {text: "嵌套调用别的流程。"}];
  saved = {...base(), workspace: {...base().workspace, adapter_key: "fixed-workflow", materials: {}, shape: null,
    adapter_view: {kind: "step_chain", steps, unassigned_quotes: ["另外附清单。"], unsupported_reason: "目前不能嵌套调用别的流程。"}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(screen.getByText("另外附清单。"));
  assert.ok(screen.getByText("这一项目前做不到，执行时只会产出文字。"));
  assert.ok(screen.getByText("目前不能嵌套调用别的流程。"));
  assert.equal(button("确认两步和第一步栏目").hasAttribute("disabled"), false);
});

test("混合整份与对象标记时打开全部重跑范围", async () => {
  const shown = {run_id: "run-v1", version_id: "v1"};
  saved = {...base(), workspace: {...base().workspace, adapter_key: "fixed-workflow",
    adapter_view: {kind: "document_parts", requirements: {columns: ["摘要"]}}, current: shown,
    attempts: [{...shown, request_key: "done", status: "success", purpose: "initial", active: true}],
    views: {"run-v1": {units: [], result_digest: "digest"}},
    feedback: {"run-v1": {marks: [
      {mark_id: "whole", run_id: "run-v1", unit_id: null, unit_digest: "digest", text: "有遗漏"},
      {mark_id: "local", run_id: "run-v1", unit_id: "page-1", unit_digest: "unit", text: "改这一处"},
    ], changes: [], review_choices: {whole: {route: "execution"}, local: {route: "execution"}}}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(await screen.findByRole("button", {name: "核对全部重跑范围"}));
  assert.ok(await screen.findByText("本次重新处理全部资料"));
  assert.equal(requests.at(-1).action, "revision_impact");
  assert.ok(button("确认重跑"));
});

test("表格检查引用了已替换的行组规则时可按提示收窄并重新确认", async () => {
  const replaced = "每个物理行独立出结论，不合并同号行。";
  const active = "逐行核对数量。";
  const originalText = replaced + active;
  saved = {...base(), form: {...base().form, processing: "table", authoring_entry: {original_text: originalText}},
    workspace: {...base().workspace, adapter_key: "table-checking", materials: {}, adapter_view: {
      file_ids: [], output_sample_count: 0, requirements_confirmed: false,
      settings: {checks: [{check_id: "quantity", label: "数量", instruction: originalText, source_quote: originalText,
        supplemental_source_quotes: [replaced]}],
        policy: {grouping: "group", group_key_field: "编号", group_continuation: "previous", check_fields: {quantity: ["数量"]}}},
    }}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.equal(screen.queryByText('整表 Word 报告要求'), null);
  fireEvent.change(screen.getByLabelText(/原要求说一次查哪几行/), {target: {value: "row"}});
  fireEvent.click(screen.getByLabelText("按本次选择，替换原要求中的行组规则"));
  fireEvent.change(screen.getByLabelText("粘贴要替换的完整原句"), {target: {value: replaced}});
  fireEvent.click(screen.getByLabelText("我已核对行组、检查项、依据和结果用语"));
  fireEvent.click(button("确认检查要求"));
  assert.match((await screen.findByRole("alert")).textContent, /「数量」引用了要替换的行组规则/);

  fireEvent.change(screen.getByLabelText("对应的原句"), {target: {value: active}});
  fireEvent.change(screen.getByLabelText("补充原句（清空可移除）"), {target: {value: ""}});
  fireEvent.click(screen.getByLabelText("我已核对行组、检查项、依据和结果用语"));
  fireEvent.click(button("确认检查要求"));
  await waitFor(() => assert.equal(requests.length, 2));
  assert.deepEqual(requests[1].payload.checks, [{check_id: "quantity", label: "数量", instruction: active,
    source_quote: active, supplemental_source_quotes: []}]);
  assert.equal(requests[1].payload.replace_grouping_quote, replaced);
  assert.equal(screen.queryByRole("alert"), null);
});

test("误放到参考资料的工作簿由作者移为试跑材料，保存后仍保留", async () => {
  const initial = render(<NewAuthoringWorkspace />);
  fireEvent.change(screen.getByLabelText("工作说明"), {target: {value: original}});
  fireEvent.change(screen.getByLabelText("参考资料"), {target: {files: [new dom.window.File([], "试跑.xlsx")]}});
  fireEvent.click(await screen.findByRole("button", {name: "放到试跑材料"}));
  fireEvent.click(button("保存待试跑"));
  await waitFor(() => assert.deepEqual(saved.form.assets, [{file_id: "试跑.xlsx", role: "input_sample"}]));
  assert.deepEqual(saved.form.basis_file_ids, []);
  assert.equal(saved.form.authoring_entry.original_text, original);
  initial.unmount();
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByText("已选 1 份试跑材料");
});

for (const saveFirst of [true, false]) {
  test(saveFirst ? "检查附件保存刷新后仍可确认用途" : "直接识别逐项检查时保留参考资料和结果示例", async () => {
    suggestion = {task_intent: {kind: "checking"}, processing: "encounter"};
    const initial = render(<NewAuthoringWorkspace />);
    fireEvent.change(screen.getByLabelText("工作说明"), {target: {value: original}});
    if (saveFirst) {
      fireEvent.change(screen.getByLabelText("参考资料"), {target: {files: [new dom.window.File([], "合成参考.pdf")]}});
    } else {
      fireEvent.click(button("从资料库选择"));
      fireEvent.click(button("选合成资料"));
    }
    await waitFor(() => screen.getByText("合成参考.pdf"));
    const selected = screen.getByTestId("selected-references");
    assert.match(selected.className, /max-h-60/);
    assert.match(selected.className, /overflow-y-auto/);
    fireEvent.change(screen.getByLabelText("结果示例"), {target: {files: [new dom.window.File([], "合成示例.xlsx")]}});
    await waitFor(() => screen.getByText("已选 1 份结果示例"));
    if (saveFirst) {
      fireEvent.click(button("保存待试跑"));
      await waitFor(() => assert.ok(saved));
      initial.unmount();
      render(<NewAuthoringWorkspace initial={saved} />);
      await waitFor(() => screen.getByText("已选 1 份结果示例"));
    }
    fireEvent.click(button("去试一试"));
    await screen.findByText("已保留 1 份结果示例。");
    assert.deepEqual(saved.form.basis_file_ids, ["合成参考.pdf"]);
    assert.deepEqual(saved.form.assets, [{file_id: "合成示例.xlsx", role: "output_sample"}]);
    fireEvent.click(button("保存核对要求"));
    await waitFor(() => assert.equal(requests.at(-1).action, "save_requirements"));
    assert.equal(requests.at(-1).payload.discard_output_samples, undefined);
    assert.equal(saved.form.assets.length, 1);
  });
}

test("检查修订已预留后刷新重试沿用请求键和原工作区修订号", async () => {
  const current = { run_id: "run-v1", version_id: "v1" };
  saved = base();
  Object.assign(saved.workspace, {adapter_key: "record-checking", current,
    adapter_view: {base: current, ready: true, groups: [], file_ids: []}, attempts: []});
  interruptRevision = true;
  const mounted = render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("开始试跑新版"));
  await screen.findByRole("alert");
  const reservation = saved.workspace.attempts[0];
  assert.equal(reservation.run_id, "run-v2");
  assert.equal(saved.workspace.workspace_revision, 3);
  mounted.unmount();
  revisionComplete = true;
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("开始试跑新版"));
  await waitFor(() => assert.equal(saved.workspace.current.run_id, reservation.run_id));
  assert.deepEqual(requests.filter(request => request.purpose === "revision"),
    [requests[0], requests[0]]);
  assert.equal(requests[0].request_key, reservation.request_key);
  assert.equal(requests[0].expected_workspace_revision, 2);
});

test("保存原话后确认部分和病历，首次试跑只启动一次", async () => {
  render(<NewAuthoringWorkspace />);
  fireEvent.change(screen.getByLabelText("工作说明"), { target: { value: original } });
  fireEvent.click(button("保存待试跑"));
  await waitFor(() => assert.equal(requests.length, 1));
  assert.equal(requests[0].form.authoring_entry.original_text, original);
  await waitFor(() => assert.equal(button("去试一试").disabled, false));
  fireEvent.click(button("去试一试"));
  await waitFor(() => button("选择病历"));
  fireEvent.click(button("选择病历"));
  fireEvent.click(button("选病历"));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  assert.equal(requests.filter(request => request.purpose === "initial").length, 1);
  assert.equal(requests.find(request => request.materials).materials.primary.material_revision, "record");
});

test("首次试跑前可以改技能名称，随试跑保存；试跑后只显示名称", async () => {
  saved = base();
  render(<NewAuthoringWorkspace initial={saved} />);
  const name = await screen.findByLabelText("技能名称") as HTMLInputElement;
  assert.equal(name.value, "病历报告");
  fireEvent.change(name, { target: { value: "  " } });
  assert.equal(button("开始试跑").disabled, true);
  assert.equal(screen.getAllByRole("button", { name: "保存待试跑" }).at(-1)!.disabled, true);
  fireEvent.change(name, { target: { value: "自己起的名字" } });
  fireEvent.click(button("开始试跑"));
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  assert.equal(requests.find(request => request.form)?.form.name, "自己起的名字");
  assert.equal(requests.filter(request => request.purpose === "initial").length, 1);
  fireEvent.click(button("换一份病历"));
  await waitFor(() => button("开始试跑"));
  assert.equal(screen.queryByLabelText("技能名称"), null);
  assert.ok(screen.getByText(/^技能名称：/));
});

test("写文字类试跑结果下的报告样式默认收起，当前所看的试跑标签有选中态", async () => {
  saved = base();
  const current = { run_id: "run-v2", version_id: "v2" };
  Object.assign(saved.workspace, { current, report_batch_capable: true, attempts: [
    { ...current, request_key: "second", status: "success" }, { run_id: "run-v1", version_id: "v1", request_key: "first", status: "success" }],
    views: { "run-v2": { units: [], result_digest: "digest" } },
    report_blueprint: { schema_version: "report_blueprint/v1", batch: { parts: [] },
      single: { parts: [{ id: "body", kind: "prose", title: "正文", requirement: "照写" }] } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v2"));
  const folded = screen.getByText("调整报告样式（可不改）").closest("details") as HTMLDetailsElement;
  assert.equal(folded.open, false);
  assert.ok(within(folded).getByText("报告怎么展示"));
  assert.equal(button("试跑 2").getAttribute("aria-pressed"), "true");
  assert.equal(button("试跑 1").getAttribute("aria-pressed"), "false");
  fireEvent.click(button("试跑 1"));
  await waitFor(() => assert.equal(button("试跑 1").getAttribute("aria-pressed"), "true"));
});

test("修订失败仍打开上一次报告，历史试改单独可读", async () => {
  saved = base();
  readbackLanded = true;
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { units: [], result_digest: "digest" } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "修改一处" }, { mark_id: "m2", text: "保留另一处" }],
      changes: [{ mark_id: "m1", choice: "self", self_text: "合成改句。" },
        { mark_id: "m2", choice: "skip" }] } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  fireEvent.click(button("查看新版中的改动"));
  fireEvent.click(await screen.findByRole("button", { name: "开始试跑新版" }));
  await waitFor(() => button("试跑 2"));
  assert.equal(requests.filter(request => request.purpose === "revision" && !request.previewRevision).length, 1);
  assert.equal(requests[0].base_version_id, "v1");
  assert.equal(requests[0].base_run_id, "run-v1");
  assert.ok(screen.getByText("报告正文 run-v1"));
  fireEvent.click(button("试跑 2"));
  await waitFor(() => screen.getByText("之前的试跑结果"));
  assert.equal(screen.queryByRole("button", { name: "查看新版中的改动" }), null);
});

for (const complete of [true, false]) {
  test(complete ? "不完整首跑可以标记并修订为当前版" : "不完整修订可用保存版换材，失败保留原稿和意见", async () => {
    saved = base();
    readbackLanded = true;
    revisionComplete = complete;
    Object.assign(saved.workspace, {
      attempts: [{ run_id: "run-v1", version_id: "v1", active: true, status: "success", request_key: "first", can_revise: true }],
      views: { "run-v1": { units: [], result_digest: "digest" } },
    });
    render(<NewAuthoringWorkspace initial={saved} />);
    await waitFor(() => screen.getByText("报告正文 run-v1"));
    assert.equal(screen.queryByRole("button", { name: "最后检查" }), null);
    fireEvent.change(screen.getByLabelText("修改意见"), { target: { value: "修改这一处" } });
    fireEvent.click(button("记下这处"));
    fireEvent.click(await screen.findByRole("button", { name: "我要补充或修改要求" }));
    fireEvent.click(await screen.findByRole("button", { name: "填写自己的要求" }));
    fireEvent.change(await screen.findByLabelText("怎么改"), { target: { value: "replace" } });
    fireEvent.change(screen.getByLabelText("从工作说明里选一句"), { target: { value: "original" } });
    fireEvent.change(screen.getByLabelText("我想写"), { target: { value: "合成改句。" } });
    fireEvent.click(button("按我写的改"));
    await waitFor(() => assert.equal(button("查看新版中的改动").disabled, false));
    fireEvent.click(button("查看新版中的改动"));
    fireEvent.click(await screen.findByRole("button", { name: "开始试跑新版" }));
    await waitFor(() => button("试跑 2"));
    await waitFor(() => screen.getByText("报告正文 run-v2"));
    const revision = requests.find(request => request.purpose === "revision");
    assert.equal(revision.base_run_id, "run-v1");
    assert.equal(revision.base_version_id, "v1");
    if (complete) {
      await waitFor(() => button("最后检查"));
    } else {
      assert.equal(screen.queryByRole("button", { name: "最后检查" }), null);
      for (const usable of [false, true]) {
        materialComplete = usable;
        selectedMaterial = { ...material, material_id: usable ? "other" : "different" };
        fireEvent.click(button("换一份病历"));
        const frozen = screen.getByLabelText("第 1 部分的工作说明原句");
        assert.equal(frozen.value, "合成改句。");
        assert.equal(frozen.disabled, true);
        fireEvent.click(button("更换病历"));
        fireEvent.click(button("选病历"));
        fireEvent.click(button("开始试跑"));
        await waitFor(() => screen.getByText(`报告正文 ${usable ? "run-v2-new" : "run-v2"}`));
        await waitFor(() => button("换一份病历"));
        const swapped = requests.filter(request => request.purpose === "material").at(-1);
        assert.equal(swapped.base_run_id, "run-v2");
        assert.equal(swapped.base_version_id, "v2");
        assert.ok(requests.filter(request => request.materials).every(request => !request.form && !request.shape));
        assert.ok(requests.every(request => request.purpose !== "initial"));
        if (!usable) {
          assert.equal(saved.workspace.current, null);
          assert.equal(saved.workspace.review_target, null);
          assert.equal(screen.queryByRole("button", { name: "最后检查" }), null);
          fireEvent.click(button("试跑 1"));
          await waitFor(() => screen.getByText("报告正文 run-v1"));
          assert.equal(button("查看新版中的改动").disabled, false);
          fireEvent.click(button("继续上次结果"));
          await waitFor(() => screen.getByText("报告正文 run-v2"));
        }
      }
      assert.equal(saved.workspace.current.version_id, "v2");
      await waitFor(() => button("最后检查"));
    }
  });
}

test("多步任务没有现成计划时只在新建技能里追问，不再转交旧入口", async () => {
  suggestion = { task_intent: { kind: "checking" }, processing: "table", multi_step: true };
  render(<NewAuthoringWorkspace />);
  assert.ok(screen.getByRole("heading", { name: "新建技能" }));
  fireEvent.change(screen.getByLabelText("工作说明"), { target: { value: original } });
  fireEvent.click(button("去试一试"));
  await waitFor(() => screen.getByText("要分几步做，每一步各写什么？"));
  assert.equal(screen.queryByRole("button", { name: "带上原话去创建" }), null);
  assert.equal(screen.queryByText("用原来的方式创建"), null);
  assert.ok(screen.getByLabelText("补充回答"));
  assert.ok(requests.every(request => !request.legacy));
  assert.equal(requests[0].form.authoring_entry.original_text, original);
});

test("新建技能页没有旧创建入口；从旧入口来的书签给一句说明", () => {
  const page = render(<NewAuthoringWorkspace notice="旧创建入口已下线，已为你打开新的技能创建工作台。" />);
  assert.ok(screen.getByRole("note").textContent?.includes("旧创建入口已下线"));
  assert.equal(screen.queryByText("用原来的方式创建"), null);
  page.unmount();
  render(<NewAuthoringWorkspace />);
  assert.equal(screen.queryByRole("note"), null);
});

test("待确认用途的表格附件保存后刷新可继续确认", async () => {
  const page = render(<NewAuthoringWorkspace />);
  fireEvent.change(screen.getByLabelText("工作说明"), { target: { value: original } });
  fireEvent.change(screen.getByLabelText("参考资料"), { target: { files: [new dom.window.File(['编号,数值'], '合成.xlsx')] } });
  await screen.findByRole("button", { name: "放到试跑材料" });
  fireEvent.click(button("保存待试跑"));
  await waitFor(() => assert.deepEqual(saved.workspace.pending_input_file_ids, ['合成.xlsx']));
  assert.deepEqual(saved.form.basis_file_ids, []);
  assert.deepEqual(saved.form.assets, []);
  page.unmount();
  render(<NewAuthoringWorkspace initial={saved}/>);
  await screen.findByText("合成.xlsx 可用于试跑。");
  fireEvent.click(button("放到试跑材料"));
  await screen.findByText("已选 1 份试跑材料");
});

test("最后检查可以指定当前版的补跑，保留尚未带入本版的修改提示", async () => {
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, review_eligible: true,
    attempts: [{ ...current, request_key: "first", status: "success" },
      { run_id: "second", version_id: "v1", base_run_id: "run-v1", request_key: "second", purpose: "secondary",
        complete: false, status: "success", review_eligible: true },
      { run_id: "foreign", version_id: "old", base_run_id: "old-run", request_key: "foreign", purpose: "secondary",
        status: "success", review_eligible: true }],
    feedback: { "run-v1": { marks: [{ mark_id: "m1" }, { mark_id: "m2" }],
      changes: [{ mark_id: "m2", choice: "skip" }] } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  fireEvent.click(button("最后检查"));
  assert.ok(screen.getByText("当前版还有 1 处标记未处理，可以返回改动清单。"));
  assert.ok(screen.getByText(/第二份.*此次未完成/));
  fireEvent.click(button("用第二份结果交给管理员"));
  await waitFor(() => assert.ok(screen.getAllByText(/已交给管理员核对。/).length));
  assert.equal(requests.at(-1).review_run_id, "second");
  assert.deepEqual(saved.workspace.current, current);
  assert.ok(!screen.queryByRole("button", { name: "发布这一版" }));
});

test("最后检查不能交给管理员时说明原因，不留一个无按钮的说明", async () => {
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, review_eligible: false,
    review_blocked_reason: "这次试跑没有全部完成，暂时不能交给管理员核对。",
    attempts: [{ ...current, request_key: "first", status: "success" }] });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  fireEvent.click(button("最后检查"));
  assert.ok(screen.getByText("这次试跑没有全部完成，暂时不能交给管理员核对。"));
  assert.ok(!screen.queryByRole("button", { name: "用当前结果交给管理员" }));
});

test("零段补跑可查看未命中的原文规则，并回到当前版本修改", async () => {
  const {report} = require("./bridge-fixtures.test-support") as typeof import("./bridge-fixtures.test-support");
  const current = {run_id:"run-v1", version_id:"v1"};
  saved = base();
  Object.assign(saved.workspace, {
    adapter_key:"record-checking", adapter_view:{groups:[]}, current,
    attempts:[{...current, request_key:"first", status:"success"}, {run_id:"second", version_id:"v1",
      base_run_id:"run-v1", request_key:"second", purpose:"secondary", complete:true, status:"success"}],
  });
  const empty = report("success");
  packetResults.second = {...empty, items:[], calculation_segments:{objects:[], empty_scope:{
    counts:{include:0,exclude:1,pending:0}, quotes:["只纳入完全同名记录。"], unmatched:"exclude",
    rules:[{number:1, decision:"include", conditions:[{field:"name", op:"eq", value:"合成"}]}],
    examples:[{name:"合成品种", decision:"exclude", matched:[]}],
  }}};
  render(<NewAuthoringWorkspace initial={saved}/>);
  fireEvent.click(button("最后检查"));
  fireEvent.click(button("查看结果"));
  await screen.findByText(/原文「合成品种」.*未命中上述范围规则/);
  assert.ok(screen.getByText(/名称完全相同「合成」/));
  fireEvent.click(button("回到当前版本修改计算口径"));
  await waitFor(() => assert.deepEqual(requests.at(-1)?.base, current));
  assert.equal(requests.at(-1)?.action, "open_revision");
  assert.deepEqual(saved.workspace.current, current);
});

test("改前改后即使引用编号相同也分别打开自己的出处", async () => {
  resultViews = {
    first: { sections: [{ key: "s", title: "同一部分" }], refs: { same: { quote: "旧出处" } } },
    revised: { sections: [{ key: "s", title: "同一部分" }], refs: { same: { quote: "新出处" } } },
  };
  const { container } = render(<WorkspaceComparison comparison={{ before_run_id: "first", after_run_id: "revised",
    groups: [{ key: "s", rows: [{ before: ["s:0"], after: ["s:0"], changed: true }] }] }}
    views={{ first: { result_digest: "v1", units: [{ unit_id: "s:0", run_id: "first", unit_digest: "b", text: "改前正文", source_ids: ["same"] }] },
      revised: { result_digest: "v2", units: [{ unit_id: "s:0", run_id: "revised", unit_digest: "a", text: "改后正文", source_ids: ["same"] }] } }} />);
  container.querySelector("details")!.open = true;
  await waitFor(() => button("改前正文"));
  fireEvent.click(button("改前正文"));
  fireEvent.click(button("改后正文"));
  assert.ok(screen.getByText("first · 旧出处"));
  assert.ok(screen.getByText("revised · 新出处"));
});

test("同材修订两侧的表格正文和出处随刚读回的行展示", async () => {
  resultViews = {
    first: {sections: [], refs: {same: {quote: "旧出处"}},
      table_rows: [{id: "row", values: {body: "改前一行"}, sources: ["same"], state: "done"}]},
    revised: {sections: [], refs: {same: {quote: "新出处"}},
      table_rows: [{id: "row", values: {body: "改后一行"}, sources: ["same"], state: "done"}]},
  };
  const unit = {unit_id: "row", unit_digest: "value", text: "缓存文字", source_ids: ["same"], reader_parts: []};
  const {container} = render(<WorkspaceComparison comparison={{before_run_id: "first", after_run_id: "revised",
    groups: [{key: "body", rows: [{before: ["row"], after: ["row"], changed: true}]}]}}
    views={{first: {result_digest: "v1", units: [{...unit, run_id: "first"}]},
      revised: {result_digest: "v2", units: [{...unit, run_id: "revised"}]}}} />);
  container.querySelector("details")!.open = true;
  for (const text of ["改前一行", "改后一行"]) {
    const source = await screen.findByRole("button", {name: text});
    assert.equal(source.getAttribute("data-fallback-sources"), "same");
    fireEvent.click(source);
  }
  assert.ok(screen.getByText("first · 旧出处"));
  assert.ok(screen.getByText("revised · 新出处"));
  assert.equal(screen.queryByText("缓存文字"), null);
});

test("刷新后用原预留键续办，未入库时可返回材料并停止", async () => {
  const reserved = { request_key: "saved-key", run_id: "reserved-run", status: "pending", reserved: true,
    purpose: "initial", active: true, expected_workspace_revision: 1 };
  saved = base();
  saved.workspace.attempts = [reserved];
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(screen.getByText(/上次试跑还没开始/));
  assert.equal(previewReads.length, 0);
  fireEvent.click(button("回到试用材料"));
  assert.ok(button("更换病历"));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  assert.deepEqual(requests.filter(request => request.purpose === "initial"),
    [{ request_key: "saved-key", expected_workspace_revision: 1, purpose: "initial" }]);

  cleanup();
  saved = base();
  saved.workspace.attempts = [reserved];
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(button("继续这次试跑"));
  fireEvent.click(button("停止试跑"));
  await waitFor(() => assert.ok(!screen.queryByRole("button", { name: "继续这次试跑" })));
  assert.deepEqual(requests.at(-1), { expected_workspace_revision: 2, cancel_reserved_key: "saved-key" });
  assert.ok(button("回到试用材料"));
});

test("行组试跑尚未开始时说明两个操作为何禁用，停止预留后可进入各自页面", async () => {
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { adapter_key: "table-checking", adapter_view: {}, materials: {}, current,
    attempts: [{ ...current, request_key: "previous-key", status: "success" }, {
      run_id: "reserved-run", version_id: "v1", base_run_id: "run-v1", request_key: "material-key",
      status: "pending", reserved: true, active: true, purpose: "material", expected_workspace_revision: 1,
    }] });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => assert.ok(previewReads.includes("run-v1")));
  assert.ok(screen.getByText("这次试跑还没开始。请先停止这次试跑，再继续操作。"));
  for (const name of ["换一份行组", "最后检查"]) {
    assert.equal((button(name) as HTMLButtonElement).disabled, true);
    fireEvent.click(button(name));
    assert.ok(screen.getByRole("heading", { name: "试跑结果" }));
  }
  assert.deepEqual(requests, []);
  fireEvent.click(button("停止试跑"));
  await waitFor(() => assert.equal((button("最后检查") as HTMLButtonElement).disabled, false));
  assert.deepEqual(requests.at(-1), { expected_workspace_revision: 2, cancel_reserved_key: "material-key" });
  fireEvent.click(button("最后检查"));
  assert.ok(screen.getByRole("heading", { name: "最后检查" }));
  fireEvent.click(button("返回当前版试跑结果"));
  assert.equal((button("换一份行组") as HTMLButtonElement).disabled, false);
  fireEvent.click(button("换一份行组"));
  assert.ok(screen.getByRole("heading", { name: "这次拿什么试" }));
});

test("写作试跑没有正文后可返回材料并另选样例", async () => {
  saved = base();
  saved.workspace.attempts = [{ run_id: "failed-run", version_id: "v1", request_key: "first", status: "failed" }];
  selectedMaterial = { ...material, material_id: "other-sample", material_revision: "other-revision" };
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => assert.ok(previewReads.includes("failed-run")));
  fireEvent.click(button("回到试用材料"));
  fireEvent.click(button("更换病历"));
  fireEvent.click(button("选病历"));
  assert.ok(screen.getByText("合成病案"));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => {
    const update = requests.find(request => request.materials?.primary?.material_id === "other-sample");
    assert.equal(update?.materials.primary.material_revision, "other-revision");
  });
});

test("逐段对照显示该句的待核原因和段内出处", async () => {
  resultViews = {
    first: { sections: [{ key: "s", title: "同一部分" }], refs: { B1: {}, R2: {} } },
    revised: { sections: [{ key: "s", title: "同一部分" }], refs: { B1: {}, R2: {} } },
  };
  const text = "维生素 B1。（出处未核实）";
  const unit = { unit_id: "s:0", unit_digest: "value", text, source_ids: [] };
  const { container } = render(<WorkspaceComparison comparison={{ before_run_id: "first", after_run_id: "revised",
    groups: [{ key: "s", rows: [{ before: ["s:0"], after: ["s:0"], changed: true }] }] }}
    views={{ first: { result_digest: "v1", units: [{ ...unit, run_id: "first",
      reader_parts: [{ text, reason: "本句未核实" }] }] },
      revised: { result_digest: "v2", units: [{ ...unit, run_id: "revised", reader_parts: [{ text }] }] } }} />);
  container.querySelector("details")!.open = true;
  await waitFor(() => assert.equal(button(`${text}（待核：本句未核实）`).getAttribute("data-refs"), ""));
  assert.equal(button(text).getAttribute("data-refs"), "");
  assert.ok(container.querySelector(".bg-accent"));
});

// 改做批量 carries an explicit route; rewriting the statement drops it, answering a question keeps it.
function batchDraft() {
  return { ...base(), form: { ...base().form, authoring_entry: { original_text: "检查这一份病历。", route: "batch" } },
    workspace: { ...base().workspace, adapter_key: null, shape: null, materials: {},
      identification: { key: "record-batch-requirements", question: "全部病历处理完后，希望看到什么汇总？" } } };
}
test("改写工作说明会清掉改做批量带来的路线，回答追问则保留", async () => {
  saved = batchDraft(); suggestion = { batch_plan: {}, task_intent: { kind: "clarify" } };
  const view = render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.change(screen.getByLabelText("补充回答"), { target: { value: "最后汇总不合理份数。" } });
  fireEvent.click(button("提交补充回答"));
  await waitFor(() => assert.ok(requests.some(request => request.form)));
  const answered = requests.find(request => request.form);
  assert.equal(answered.form.authoring_entry.route, "batch", "the answer is appended to the same choice");
  assert.match(answered.form.authoring_entry.original_text, /检查这一份病历。\n\n最后汇总不合理份数。/);
  view.unmount(); requests.length = 0; saved = batchDraft();
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.change(screen.getByLabelText("工作说明"), { target: { value: "先读这份说明书整理要点，再据此写患者须知。" } });
  fireEvent.click(button("保存待试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.form)));
  assert.equal(requests.find(request => request.form).form.authoring_entry.route, null, "a rewritten statement is identified afresh");
});

test("串联的补充回答随识别动作发送，工作说明保持原文", async () => {
  const original = "先读主资料整理要点，再写一段提醒，最后改写成三条。";
  saved = { ...base(), form: { ...base().form, authoring_entry: { original_text: original } },
    workspace: { ...base().workspace, adapter_key: null, shape: null, materials: {},
      identification: { key: "chain-steps", question: "第三步要拿第二步交出的什么结果？", answer_separately: true } } };
  render(<NewAuthoringWorkspace initial={saved} />);
  const answer = "用第二步写好的整段提醒。";
  fireEvent.change(screen.getByLabelText("补充回答"), { target: { value: answer } });
  fireEvent.click(button("提交补充回答"));
  await waitFor(() => assert.deepEqual(requests.find(request => request.action === "identify")?.payload, { answer }));
  assert.ok(!requests.some(request => request.form));
  assert.equal((screen.getByLabelText("工作说明") as HTMLTextAreaElement).value, original);
});

test("串联中重复的原句按选中的步骤提交", async () => {
  const current = { run_id: "run-v1", version_id: "v1" };
  const repeated = "用短句交付。";
  saved = { ...base(), workspace: { ...base().workspace, adapter_key: "fixed-workflow", current,
    adapter_view: { kind: "step_chain" },
    shape: { version: 2, steps: [{ text: "从资料提取要点。" }, { text: repeated }, { text: repeated }] },
    attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { result_digest: "digest", units: [{ unit_id: "u1", unit_digest: "d1", text: repeated }] } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "第二步用两句。" }],
      changes: [] } } } };
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByText("当时写的要求");
  fireEvent.click(button("我要补充或修改要求"));
  fireEvent.click(await screen.findByRole("button", { name: "填写自己的要求" }));
  fireEvent.change(await screen.findByLabelText("从工作说明里选一句"), { target: { value: "original" } });
  fireEvent.change(screen.getByLabelText("我想写"), { target: { value: "用两句话。" } });
  fireEvent.click(button("按我写的改"));
  await waitFor(() => assert.deepEqual(requests.find(request => request.choices)?.choices, [{
    mark_id: "m1", choice: "self", operation: "replace", base_version_id: "v1",
    target: "step-2", anchor_id: "original", self_text: "用两句话。",
  }]));
});

test("上次试跑未完整（还没有当前版）时改要求，改动预览和“开始试跑新版”仍在原结果下可见", async () => {
  saved = base();
  readbackLanded = true;
  revisionComplete = true;
  Object.assign(saved.workspace, {
    attempts: [{ run_id: "run-v1", version_id: "v1", active: true, status: "success", request_key: "first", can_revise: true }],
    views: { "run-v1": { units: [], result_digest: "digest" } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "修改这一处", unit_id: null }],
      changes: [{ mark_id: "m1", choice: "self", self_before: "合成要求。", self_text: "合成改句。" }] } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  fireEvent.click(button("查看新版中的改动"));
  const readback = await screen.findByRole("region", { name: "新版中的改动" });
  assert.equal(readback.querySelector("mark")?.textContent, "合成改句。");
  assert.ok(screen.getByText("报告正文 run-v1"));
  const launch = button("开始试跑新版") as HTMLButtonElement;
  assert.equal(launch.disabled, false);
  const preview = requests.find(request => request.previewRevision);
  fireEvent.click(launch);
  await waitFor(() => screen.getByText("报告正文 run-v2"));
  const started = requests.filter(request => request.purpose === "revision" && !request.previewRevision);
  assert.equal(started.length, 1);
  assert.equal(started[0].request_key, preview.request_key);
  assert.equal(started[0].base_run_id, "run-v1");
  assert.equal(started[0].base_version_id, "v1");
});

for (const complete of [true, false]) {
  test(complete ? "选“要求已写清，这次没做到”后给出同份再跑与交给管理员，不留灰按钮"
    : "未完整试跑选“要求已写清，这次没做到”后提示换一份再试", async () => {
    saved = base();
    const run = { run_id: "run-v1", version_id: "v1" };
    Object.assign(saved.workspace, { current: complete ? run : null, review_eligible: complete,
      attempts: [{ ...run, request_key: "first", status: "success", active: true, can_revise: !complete }],
      views: { "run-v1": { units: [], result_digest: "digest" } },
      feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "这次漏了", unit_id: null }], changes: [],
        review_choices: { m1: { mark_id: "m1", route: "execution" } } } } });
    render(<NewAuthoringWorkspace initial={saved} />);
    await waitFor(() => screen.getByText("报告正文 run-v1"));
    assert.equal(screen.queryByRole("button", { name: "确认这批改动，再试一次" }), null);
    if (!complete) {
      assert.ok(screen.getByText("要求不用改。这次试跑没有完整做完，可以点上面的“换一份病历”再试。"));
      assert.equal(button("换一份病历").disabled, false);
      return;
    }
    assert.ok(screen.getByText("要求不用改。可以用同一份病历再跑一次，或直接交给管理员。"));
    assert.equal(button("用当前结果交给管理员").disabled, false);
    fireEvent.click(button("同一份再跑一次"));
    await waitFor(() => assert.ok(requests.some(request => request.purpose === "repeat")));
    const repeat = requests.find(request => request.purpose === "repeat");
    assert.equal(repeat.base_run_id, "run-v1");
    assert.equal(repeat.base_version_id, "v1");
  });
}

test("不能交给管理员时，“要求不用改”的提示只说同一份再跑一次", async () => {
  saved = base();
  const run = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current: run, review_eligible: false,
    attempts: [{ ...run, request_key: "first", status: "success", active: true }],
    views: { "run-v1": { units: [], result_digest: "digest" } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "这次漏了", unit_id: null }], changes: [],
      review_choices: { m1: { mark_id: "m1", route: "execution" } } } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  assert.ok(screen.getByText("要求不用改。可以用同一份病历再跑一次。"));
  assert.equal(screen.queryByRole("button", { name: "用当前结果交给管理员" }), null);
});

test("可以补写漏项，未找到对应要求时不能启动", async () => {
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { result_digest: "digest", units: [] } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "漏了一条", unit_id: null }], changes: [] } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(await screen.findByRole("button", { name: "我要补充或修改要求" }));
  fireEvent.click(await screen.findByRole("button", { name: "填写自己的要求" }));
  await screen.findByLabelText("怎么改");
  assert.equal(screen.queryByLabelText("从工作说明里选一句"), null);
  fireEvent.change(screen.getByLabelText("我想写"), { target: { value: "保留原来的顺序。" } });
  fireEvent.click(button("按我写的改"));
  await waitFor(() => assert.deepEqual(requests.find(item => item.choices)?.choices, [{
    mark_id: "m1", choice: "self", operation: "insert", target: "purpose", base_version_id: "v1", self_text: "保留原来的顺序。",
  }]));
  fireEvent.click(button("查看新版中的改动"));
  await screen.findByText(/这条改法未写到对应位置/);
  assert.equal(screen.getByText("已找到原话").closest("div")?.querySelector("dt")?.textContent, "新版工作说明");
  assert.equal(screen.getByRole("region", {name: "新版中的改动"}).querySelectorAll("mark").length, 1);
  assert.equal((button("开始试跑新版") as HTMLButtonElement).disabled, true);
  assert.equal(requests.filter(item => item.purpose === "revision").length, 1);
  assert.equal(requests.at(-1)?.previewRevision, true);
});

for (const asks of [true, false]) {
  test(`成文自改后试跑新版${asks ? "沿用上次填写，旁边说明怎么换填写" : "没有填写项时不显示填写说明"}`, async () => {
    readbackLanded = true;
    saved = base();
    const current = { run_id: "run-v1", version_id: "v1" };
    Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
      views: { "run-v1": { result_digest: "digest", units: [] } },
      ...(asks && { run_fields: [{ key: "ask_list", label: "本月重点药品名单", example: "", required: true, yes_no: false }],
        run_values: { ask_list: "合成品种甲" } }),
      feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "保存过的改法", unit_id: null }],
        changes: [{ mark_id: "m1", choice: "self", self_before: "原来的顺序", self_text: "保留原来的顺序。" }] } } });
    render(<NewAuthoringWorkspace initial={saved} />);
    const launch = await screen.findByRole("button", { name: "查看新版中的改动" });
    const hint = "这次用上次的填写内容试跑，便于对比；要换内容请先点“改一下填写再试”。";
    if (!asks) {
      assert.equal(screen.queryByText(hint), null);
      return;
    }
    assert.equal(launch.nextElementSibling?.textContent?.trim(), hint);
    assert.equal((button("改一下填写再试") as HTMLButtonElement).disabled, false);
    fireEvent.click(launch);
    await screen.findByRole("region", {name: "新版中的改动"});
    // Once the new version is reserved the answers can no longer be changed here, so the note goes away.
    assert.equal((button("改一下填写再试") as HTMLButtonElement).disabled, true);
    assert.equal(screen.queryByText(hint), null);
  });
}

test("有填写项但只重跑标记项或要求不用改时，不说“沿用上次填写试跑新版”", async () => {
  const hint = "这次用上次的填写内容试跑，便于对比；要换内容请先点“改一下填写再试”。";
  const asks = { run_fields: [{ key: "ask_list", label: "本月重点药品名单", example: "", required: true, yes_no: false }],
    run_values: { ask_list: "合成品种甲" } };
  const run = { run_id: "run-v1", version_id: "v1" };
  // 要求不用改：只剩“同一份再跑一次”。
  saved = base();
  Object.assign(saved.workspace, asks, { current: run, review_eligible: false,
    attempts: [{ ...run, request_key: "first", status: "success", active: true }],
    views: { "run-v1": { units: [], result_digest: "digest" } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "这次漏了", unit_id: null }], changes: [],
      review_choices: { m1: { mark_id: "m1", route: "execution" } } } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("要求不用改。可以用同一份病历再跑一次。"));
  assert.equal((button("改一下填写再试") as HTMLButtonElement).disabled, false);
  assert.equal(screen.queryByText(hint), null);
  cleanup();
  // 只重跑标记项：工作流适配器的重跑范围按钮。
  saved = {...base(), workspace: {...base().workspace, ...asks, adapter_key: "fixed-workflow",
    adapter_view: {kind: "document_parts", requirements: {columns: ["摘要"]}}, current: run,
    attempts: [{...run, request_key: "done", status: "success", purpose: "initial", active: true}],
    views: {"run-v1": {units: [], result_digest: "digest"}},
    feedback: {"run-v1": {marks: [{mark_id: "local", run_id: "run-v1", unit_id: "page-1", unit_digest: "unit", text: "改这一处"}],
      changes: [], review_choices: {local: {route: "execution"}}}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByRole("button", {name: "核对标记项重跑范围"});
  assert.equal((button("改一下填写再试") as HTMLButtonElement).disabled, false);
  assert.equal(screen.queryByText(hint), null);
});

test("改动在按钮处只显示一次，并高亮改动及其完整上下文", async () => {
  readbackLanded = true;
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  const quote = "保留原来的顺序。";
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { result_digest: "digest", units: [] } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "保存过的改法", unit_id: null }],
      changes: [{ mark_id: "m1", choice: "self", self_before: "原来的顺序", self_text: quote }] } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(await screen.findByRole("button", { name: "查看新版中的改动" }));
  const inline = await screen.findByRole("region", {name: "新版中的改动"});
  const launch = button("开始试跑新版") as HTMLButtonElement;
  assert.equal(launch.nextElementSibling, inline);
  assert.equal(inline.querySelectorAll("mark").length, 1);
  assert.equal(inline.querySelector("mark")?.textContent, quote);
  assert.equal(inline.querySelector("mark")?.parentElement?.textContent, `章节要求。\n${quote}\n下一项要求。`);
  assert.equal(launch.disabled, false);
});

test("写文字类可改各节以外的开头和其余说明，按所选原句替换", async () => {
  saved = base();
  extraEditTargets = [{ key: "_overview", label: "开头和其余说明", anchors: [{ id: "opening", text: "开头总述句。" }] }];
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { result_digest: "digest", units: [{ unit_id: "u", unit_digest: "d", text: "当前结论" }] } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "开头改一下", unit_id: "u" }], changes: [],
      facts: {m1: {requirements: [], items: []}} } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(await screen.findByRole("button", { name: "我要补充或修改要求" }));
  fireEvent.click(await screen.findByRole("button", { name: "填写自己的要求" }));
  const target = await screen.findByLabelText("要补充或修改哪项要求") as HTMLSelectElement;
  assert.deepEqual(Array.from(target.querySelectorAll("option")).map((node: any) => node.textContent),
    ["请选择", "工作要求", "开头和其余说明"]);
  fireEvent.change(target, { target: { value: "_overview" } });
  fireEvent.change(screen.getByLabelText("怎么改"), { target: { value: "replace" } });
  const picker = screen.getByLabelText("从工作说明里选一句");
  assert.deepEqual(Array.from(picker.querySelectorAll("option")).map((node: any) => node.textContent), ["请选择原句", "开头总述句。"]);
  fireEvent.change(picker, { target: { value: "opening" } });
  fireEvent.change(screen.getByLabelText("我想写") as HTMLTextAreaElement, { target: { value: "新的开头总述句。" } });
  fireEvent.click(button("按我写的改"));
  await waitFor(() => assert.deepEqual(requests.find(item => item.choices)?.choices, [{
    mark_id: "m1", choice: "self", operation: "replace", target: "_overview",
    base_version_id: "v1", anchor_id: "opening", self_text: "新的开头总述句。",
  }]));
});

test("从可读结果直接提交在原句后另起一行", async () => {
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { result_digest: "digest", units: [{ unit_id: "u", unit_digest: "d", text: "当前结论" }] } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "补充要求", unit_id: "u" }], changes: [],
      facts: {m1: {requirements: [], items: [{...reviewResult("结果", "出处"), key: "field", label: "对象 · 贮藏",
        item_name: "贮藏"}]}} } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(await screen.findByRole("button", { name: "我要补充或修改要求" }));
  fireEvent.click(await screen.findByRole("button", { name: "填写自己的要求" }));
  fireEvent.change(await screen.findByLabelText("怎么改"), { target: { value: "append" } });
  fireEvent.change(screen.getByLabelText("从工作说明里选一句"), { target: { value: "original" } });
  // 补充默认另起一行，不并进原句末尾。
  assert.equal((screen.getByLabelText("补在哪里") as HTMLSelectElement).value, "line");
  const draft = screen.getByLabelText("我想写") as HTMLTextAreaElement;
  assert.equal(draft.value, "补充要求");
  assert.equal(draft.placeholder, "例：贮藏照录资料原文。");
  fireEvent.change(draft, { target: { value: "逐句保留。" } });
  fireEvent.click(button("按我写的改"));
  await waitFor(() => assert.deepEqual(requests.find(item => item.choices)?.choices, [{
    mark_id: "m1", choice: "self", operation: "append", placement: "line", target: "purpose",
    base_version_id: "v1", anchor_id: "original", self_text: "逐句保留。",
  }]));
});

test("走查 F3/F4：位置下拉不露出处标记，自填改法可从工作说明选句，试跑后不显示模型用量", async () => {
  saved = base();
  previewUsage = { calls: 2, tokens: 63645 };
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { result_digest: "digest", units: [
      { unit_id: "u1", unit_digest: "d1", text: "- 合成结论一句。【出处：R1、R2】" }] } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "整份只列最终项目", unit_id: null }],
      changes: [] } } });
  try {
    render(<NewAuthoringWorkspace initial={saved} />);
    await waitFor(() => screen.getByText("报告正文 run-v1"));
    const options = Array.from(screen.getByLabelText(/指出位置/).querySelectorAll("option")).map((node: any) => node.textContent);
    assert.deepEqual(options, ["整份报告或漏了一条", "合成结论一句。"]);
    // 12-09: model usage is not shown to authors; no "tokens" wording on the page.
    assert.equal(screen.queryByText(/tokens|模型用量/), null);
    assert.equal(screen.queryByText(/原始返回|技术详情/), null);
    fireEvent.click(button("我要补充或修改要求"));
    fireEvent.click(await screen.findByRole("button", { name: "填写自己的要求" }));
    fireEvent.change(await screen.findByLabelText("怎么改"), { target: { value: "replace" } });
    const picker = screen.getByLabelText("从工作说明里选一句");
    assert.deepEqual(Array.from(picker.querySelectorAll("option")).map((node: any) => node.textContent), ["请选择原句", "合成要求。"]);
  } finally { previewUsage = undefined; }
});

function savedRecordBatch(supportsFormalReport = false) {
  const current = {run_id: "batch-run", version_id: "batch-version"};
  const ref = {adapter_key: "fixed-workflow", material_id: "selection", material_revision: "scope"};
  const completionDetails = {pending: [], manual: [], stop_reasons: []};
  saved = {...base(), workspace: {...base().workspace, adapter_key: "fixed-workflow",
    adapter_view: {kind: "encounter_batch", requirements: {skill_id: "step", version_id: "step-version"}},
    materials: {primary: ref}, current, attempts: [{...current, request_key: "first", status: "success", active: true}]}};
  packetResults[current.run_id] = {kind: "encounter_batch", complete: false, report: {
    // 11-30 原批次只读回放的完成状态和问题数，明细正文用合成数据。
    supports_formal_report: supportsFormalReport,
    counts: {total: 2, success: 1, not_applicable: 0, partial: 0, not_completed: 1},
    completion_counts: {total: 2, completed: 0, manual: 0, incomplete: 1, processing: 0, coverage_unknown: 1},
    items: [
      {item_index: 0, status: "not_completed", result_completion: {...completionDetails, state: "incomplete", label: "未完成"},
        issue_count: 0, issues: []},
      {item_index: 1, status: "success", result_completion: {...completionDetails, state: "coverage_unknown", label: "结果已生成，覆盖范围待核对"},
        issue_count: 2, blocked_issue_count: 0, issues: [
        {issue_id: "i1", problem: "合成问题", trigger: "", reasoning: "合成核对理由", recommendation: "合成建议",
          record_evidence_status: "verified", basis_status: "verified"}]},
    ],
  }};
  return current;
}

test("病历批量试跑汇总逐份列出交付，且可以显式用原材料再跑", async () => {
  const current = savedRecordBatch(true);
  const {container} = render(<NewAuthoringWorkspace initial={saved} />);
  const summary = await screen.findByRole("table", {name: "试跑汇总"});
  assert.ok(screen.getByText("已选 2 份，完整 0 份，覆盖待核对 1 份，未完成 1 份。"));
  assert.match(summary.textContent, /第 1 份未完成0第 2 份结果已生成，覆盖范围待核对2/u);
  assert.equal(within(summary).getAllByRole("row").length, 3);
  assert.match(screen.getByText("查看第 1 份明细").closest("details")!.textContent || "", /未完成/);
  assert.match(screen.getByText("查看第 2 份明细").closest("details")!.textContent || "", /覆盖范围待核对/);
  assert.ok(screen.getByText("汇总报告在发布后正式运行的批次结果中生成。"));
  assert.match(container.textContent, /核对理由：合成核对理由/);
  assert.doesNotMatch(container.textContent, /触发条件：|推理链路|已阻断|需人工确认药物类别/);
  fireEvent.click(button("换一份试用资料"));
  fireEvent.click(button("开始试跑"));
  await screen.findByText(/试用资料没有变化/);
  fireEvent.click(button("用同一批再跑一次"));
  await waitFor(() => assert.equal(requests.at(-1)?.purpose, "repeat"));
  assert.equal(requests.at(-1)?.base_run_id, current.run_id);
  assert.equal(requests.at(-1)?.base_version_id, current.version_id);
  await waitFor(() => assert.equal(previewReads.at(-1), "batch-repeat"));
});

test("病历批量用量停止时直接展示已核对的片段和下一步", async () => {
  const current = savedRecordBatch(false);
  const item = packetResults[current.run_id].report.items[0];
  Object.assign(item, {safe_reason: "这份病历在试跑用量内没查完。建议先选一份内容较少的病历试跑，或缩小检查范围。",
    partial_findings: [{fact_id: "synthetic", sources: [{source_ref: "ref", excerpt: "合成原文片段。"}]}]});
  render(<NewAuthoringWorkspace initial={saved} />);
  const table = await screen.findByRole("table", {name: "试跑汇总"});
  assert.ok(within(table).getByText(/建议先选一份内容较少的病历试跑/));
  const details = screen.getByText("查看第 1 份明细").closest("details")!;
  assert.equal(details.open, true);
  assert.ok(within(details).getByRole("heading", {name: "已核对原文，待人工判断"}));
  const finding = within(details).getByRole("listitem");
  assert.equal(within(finding).getByText("合成原文片段。").closest("details")!.open, true);
});

test("不支持汇总报告的病历批次没有正式汇总提示", async () => {
  savedRecordBatch();
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByRole("table", {name: "试跑汇总"});
  assert.ok(!screen.queryByText(/汇总报告在发布后/));
});

for (const interruption of ["revision", "revision-registered", "disconnect", "disconnect-registered"] as const) {
  test(`复跑请求恢复 ${interruption}`, async () => {
    const current = savedRecordBatch();
    const revision = saved.workspace.workspace_revision;
    interruptRepeat = interruption;
    render(<NewAuthoringWorkspace initial={saved} />);
    await screen.findByRole("table", {name: "试跑汇总"});
    fireEvent.click(button("用同一批再跑一次"));
    await screen.findByRole("alert");
    fireEvent.click(button("用同一批再跑一次"));
    const repeats = requests.filter(request => request.purpose === "repeat");
    assert.equal(repeats.length, 2);
    assert.equal(repeats[0].expected_workspace_revision, revision);
    if (interruption === "revision") {
      assert.equal(repeats[1].expected_workspace_revision, revision + 1);
      assert.notEqual(repeats[0].request_key, repeats[1].request_key);
      assert.equal(repeats[1].base_run_id, current.run_id);
      assert.equal(repeats[1].base_version_id, current.version_id);
    } else {
      assert.deepEqual(repeats[1], repeats[0]);
    }
    await waitFor(() => assert.equal(previewReads.at(-1), "batch-repeat"));
    assert.equal(saved.workspace.attempts.filter((attempt: any) => attempt.purpose === "repeat").length, 1);
  });
}

test("逐项检查可恢复样例，采用范围后带判断单位确认，接口拒绝显示在按钮旁", async () => {
  const options = completeBridge();
  options.suggestions = {...options.confirmation!, object_unit: null,
    target: {...options.suggestions.target, sample_version_ids: []}};
  options.confirmation = null;
  options.confirmation_current = false;
  options.samples = [];
  options.material_proposal = {status: "not_suggested", proposal_hash: "", gaps: [], items: []};
  saved = {...base(), workspace: {...base().workspace, adapter_key: "record-checking", materials: {},
    adapter_view: {groups: [], requirements_confirmed: true, material_options: options}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  const progress = () => screen.getByRole("progressbar", {name: "试跑准备"});
  assert.equal(progress().getAttribute("aria-valuenow"), "3");
  assert.equal(progress().getAttribute("aria-valuemax"), "4");
  assert.ok(screen.getByText("未整理（选填）"));
  fireEvent.click(button("选择样例"));
  fireEvent.click(button("选病历"));
  await screen.findByText("合成病案");
  assert.deepEqual(requests.find(request => request.action === "select_sample").payload, {version_id: "record"});
  cleanup();
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByText("合成病案");
  const confirm = () => button("确认试跑材料");
  const confirmError = () => document.getElementById(confirm().getAttribute("aria-describedby"));
  fireEvent.click(confirm());
  assert.match(confirmError()?.textContent || "", /确认每条记录分别判断/);
  assert.equal(document.activeElement?.id, "bridge-target");
  assert.equal(requests.filter(request => request.action === "confirm_material").length, 0);
  fireEvent.click(button("采用这个范围"));
  fireEvent.click(confirm());
  assert.match(confirmError()?.textContent || "", /请打开样例/);
  // JSDOM's selector engine cannot resolve the dialog's generated ID inside :has().
  for (const style of document.querySelectorAll("style")) {
    style.textContent = style.textContent?.replace(/[^{}]*:has\([^)]*\)\{[^}]*\}/g, "") || "";
  }
  fireEvent.click(button("用这个样例看看会查哪些记录"));
  await screen.findByText(/本次候选 2 条/);
  fireEvent.click(screen.getByText("关闭", {selector: "button"}));
  assert.equal(progress().getAttribute("aria-valuenow"), "4");
  rejectMaterial = new TestApiRequestError("操作未完成", "bridge_preview_sample_required", 422,
    {message: "这份样例已更新，请重新打开查看。"});
  fireEvent.click(confirm());
  await waitFor(() => assert.equal(confirmError()?.textContent, "这份样例已更新，请重新打开查看。"));
  assert.equal(confirmError()?.getAttribute("role"), "alert");
  const payload = requests.find(request => request.action === "confirm_material").payload;
  assert.equal(payload.confirmation.object_unit, "source_row");
  assert.deepEqual(payload.confirmation.target.sample_version_ids, ["record"]);
  rejectMaterial = undefined;
  fireEvent.click(confirm());
  assert.equal((await screen.findByRole("button", {name: "开始试跑"})).disabled, false);
});

test("检查修订只改一句时只需确认这一处，全部要求收起备查", async () => {
  suggestion = {task_intent: {kind: "checking"}, processing: "encounter"};
  const question = (answer: any, confirmed: boolean) => ({title: answer.key, prompt: answer.key === "C1" ? "检查方面" : "判断标准",
    answer, confirmed, errors: confirmed ? [] : [{field: "confirmed", message: "待你确认这一项。"}]});
  const c1 = {key: "C1", aspects: [{id: "aspect", label: "确认状态"}], advanced_question_ids: []};
  const c3 = {key: "C3", advanced_question_ids: [], standards: [{aspect_id: "aspect", mode: "own", method: "原文没写状态时写未标记。",
    note: "", parts: [], file_ids: []}]};
  saved = {...base(), workspace: {...base().workspace, adapter_key: "record-checking", materials: {}, adapter_view: {
    groups: [{title: "逐条核对什么", questions: [question(c1, true), question(c3, false)]}], file_ids: [],
    independent: true, display_accepted: true,
    revision_changes: [{key: "C3", title: "判断标准", before: "第三条未标记时保留结论。", after: "原文没写状态时写未标记。"}]}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(screen.getByText(/这次只改了“判断标准”/));
  assert.ok(screen.getByText("第三条未标记时保留结论。"));
  assert.equal(button("保存核对要求").closest("details")?.open, false);
  fireEvent.click(button("请确认这处改动"));
  await waitFor(() => assert.equal(requests.at(-1)?.action, "save_requirements"));
  assert.deepEqual(requests.at(-1).payload.confirmed, ["C1", "C3"]);
  assert.deepEqual(requests.at(-1).payload.retain_aspect_ids, ["aspect"]);
});

test("先改技能名称再确认检查要求，未保存的名称不会被重置", async () => {
  const text = "逐行核对数量。";
  saved = {...base(), form: {...base().form, processing: "table", authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "table-checking", materials: {}, adapter_view: {
      file_ids: [], output_sample_count: 0, requirements_confirmed: false,
      checks: [{check_id: "quantity", label: "数量", instruction: text, source_quote: text}]}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.change(screen.getByLabelText("技能名称"), {target: {value: "自己起的名字"}});
  fireEvent.click(button("从资料库选择表格"));
  fireEvent.click(button("选试跑文件"));
  await waitFor(() => screen.getByText(/表头：编号、数量、单位/));
  fireEvent.change(screen.getByLabelText(/原要求说一次查哪几行/), {target: {value: "row"}});
  fireEvent.change(screen.getByLabelText("一次查哪几行"), {target: {value: "row"}});
  fireEvent.click(within(screen.getByRole("group", { name: "数量要看的列" })).getByLabelText("数量"));
  fireEvent.click(screen.getByLabelText("我已核对行组、检查项、依据和结果用语"));
  fireEvent.click(button("确认检查要求"));
  await waitFor(() => assert.equal(requests.filter(request => request.action === "save_requirements").length, 1));
  await waitFor(() => assert.equal(saved.form.checks, text));
  assert.equal((screen.getByLabelText("技能名称") as HTMLInputElement).value, "自己起的名字");
});

test("走查 P1-3：资料库表格和勾选的列直接用于试跑，缺列时指明是哪一项", async () => {
  const text = "逐行核对数量。";
  saved = {...base(), form: {...base().form, processing: "table", authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "table-checking", materials: {}, adapter_view: {
      file_ids: [], output_sample_count: 0, requirements_confirmed: false,
      checks: [{check_id: "quantity", label: "数量", instruction: text, source_quote: text}]}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("从资料库选择表格"));
  assert.equal(libraryPickerFilters?.authoringBindableOnly, true);
  fireEvent.click(button("选试跑文件"));
  await waitFor(() => screen.getByText(/表头：编号、数量、单位/));
  assert.deepEqual(requests.filter(request => request.action === "inspect_material").map(request => request.payload),
    [{ file_id: "synthetic-doc" }]);
  fireEvent.change(screen.getByLabelText(/原要求说一次查哪几行/), {target: {value: "row"}});
  fireEvent.change(screen.getByLabelText("一次查哪几行"), {target: {value: "row"}});
  fireEvent.click(screen.getByLabelText("我已核对行组、检查项、依据和结果用语"));
  fireEvent.click(button("确认检查要求"));
  assert.equal((await screen.findByRole("alert")).textContent, "「数量」还没选要看的列。");
  assert.equal(requests.filter(request => request.action === "save_requirements").length, 0);
  const columns = screen.getByRole("group", { name: "数量要看的列" });
  fireEvent.click(within(columns).getByLabelText("数量"));
  fireEvent.click(within(columns).getByLabelText("单位"));
  fireEvent.click(screen.getByLabelText("我已核对行组、检查项、依据和结果用语"));
  fireEvent.click(button("确认检查要求"));
  await waitFor(() => assert.equal(requests.filter(request => request.action === "save_requirements").length, 1));
  const saveRequest = requests.find(request => request.action === "save_requirements");
  assert.deepEqual(saveRequest.payload.policy.check_fields, { quantity: ["数量", "单位"] });
  const selectRow = await screen.findByRole("button", {name: "选这组试跑"});
  const preview = requests.find(request => request.action === "preview_material").payload;
  assert.deepEqual(preview, {file_id: "synthetic-doc", mapping: {sheet: "表1", header_rows: [1], data_start_row: 2,
    column_mapping: {数量: "B", 单位: "C"}, mapping_version: "user-table-coordinates/v1"}});
  assert.equal(requests.filter(request => request.action === "inspect_material").length, 1);
  assert.ok(!screen.queryByLabelText("上传审核表"));
  fireEvent.click(selectRow);
  await screen.findByText("已选原表第 2 行。");
  assert.deepEqual(requests.find(request => request.action === "confirm_material").payload,
    {...preview, material_hash: "table-receipt", rows: [2], slot: "primary"});
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
});


test("保存表格检查要求时把 422 指向行组原句、具体检查项或结果用语", async () => {
  const text = "逐行核对数量。";
  saved = {...base(), form: {...base().form, processing: "table", authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "table-checking", materials: {}, adapter_view: {
      file_ids: [], requirements_confirmed: false, checks: [{check_id: "quantity", label: "数量",
        instruction: text, source_quote: text}]}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.change(screen.getByLabelText(/原要求说一次查哪几行/), {target: {value: "row"}});
  fireEvent.change(screen.getByLabelText("一次查哪几行"), {target: {value: "row"}});
  fireEvent.change(screen.getByLabelText(/要看的列（先选好表格/), {target: {value: "数量"}});
  fireEvent.click(screen.getByLabelText("我已核对行组、检查项、依据和结果用语"));
  const cases = [
    ["workspace_table_grouping_quote_invalid", "replace_grouping_quote", /原样复制一段只出现一次的行组规则/],
    ["workspace_check_quote_invalid", "checks.0.supplemental_source_quotes.0", /「数量」的补充原句/],
    ["workspace_requirements_unconfirmed", "labels.issue", /“结果怎么写”里的用语不能为空/],
  ] as const;
  for (const [code, field, hint] of cases) {
    rejectRequirements = new TestApiRequestError(code, code, 422, {code, fields: [field]});
    fireEvent.click(button("确认检查要求"));
    await waitFor(() => assert.match(screen.getByRole("alert").textContent || "", hint));
  }
  assert.equal(requests.filter(request => request.action === "save_requirements").length, cases.length);
});

test("读取表头时第一次点整理直接发请求，表头回来后可继续编辑", async () => {
  const text = "逐行核对数量。";
  saved = {...base(), form: {...base().form, processing: "table", authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "table-checking", materials: {}, adapter_view: {
      file_ids: [], requirements_confirmed: false, checks: []}}};
  let finishInspect!: () => void;
  beforeInspect = () => new Promise<void>(resolve => { finishInspect = resolve; });
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("从资料库选择表格"));
  fireEvent.click(button("选试跑文件"));
  await waitFor(() => assert.equal(requests.filter(request => request.action === "inspect_material").length, 1));
  await React.act(async () => { (button("整理检查项") as HTMLButtonElement).click(); });
  assert.equal(requests.filter(request => request.action === "organize_checks").length, 1);
  await React.act(async () => { finishInspect(); });
  await screen.findByText(/表头：编号、数量、单位/);
  assert.equal((screen.getByLabelText("对应的原句") as HTMLTextAreaElement).value, text);
});

test("报告大纲可增删、改名和排序，并从结果表把判断标准交给检查项编辑器", async () => {
  const text = "逐行核对数量。";
  saved = {...base(), form: {...base().form, processing: "table", authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "table-checking", materials: {}, adapter_view: {
      file_ids: [], output_sample_count: 0, requirements_confirmed: false,
      checks: [{check_id: "quantity", label: "数量", instruction: text, source_quote: text}]},
      report_blueprint: {schema_version: "report_blueprint/v1", single: {parts: [{id: "findings", kind: "ledger",
        title: "检查结果", check_ids: [], statuses: [], columns: ["check"], labels: {}, judgment_columns: []}]},
        batch: {parts: []}}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("添加一块"));
  fireEvent.change(screen.getByLabelText("第 2 块标题"), {target: {value: "自定义文字"}});
  fireEvent.change(screen.getByLabelText("正文"), {target: {value: "仅显示一次"}});
  fireEvent.click(button("上移 自定义文字"));
  assert.equal((screen.getByLabelText("第 1 块标题") as HTMLInputElement).value, "自定义文字");
  fireEvent.click(button("保存报告大纲"));
  await waitFor(() => assert.deepEqual(requests.find(request => request.report_blueprint)?.report_blueprint.single.parts
    .map((part: {title: string}) => part.title), ["自定义文字", "检查结果"]));
  fireEvent.click(button("设置 检查结果"));
  fireEvent.click(button("新增判断列"));
  fireEvent.change(screen.getByLabelText("判断列名称"), {target: {value: "数量是否为空"}});
  fireEvent.change(screen.getByLabelText("怎么判"), {target: {value: "数量有值即符合要求。"}});
  fireEvent.click(button("加入检查项"));
  assert.equal((screen.getByLabelText("判断标准") as HTMLTextAreaElement).value, "数量有值即符合要求。");
  fireEvent.click(button("移除 自定义文字"));
  assert.equal((screen.getByLabelText("第 1 块标题") as HTMLInputElement).value, "检查结果");
  assert.equal(screen.queryByLabelText("第 2 块标题"), null);
});

test("记录检查的新增判断列会打开现有编辑器并带入作者的标准", async () => {
  saved = {...base(), workspace: {...base().workspace, adapter_key: "record-checking", report_blueprint: {
    schema_version: "report_blueprint/v1", single: {parts: [{id: "findings", kind: "ledger",
      title: "检查结果", check_ids: [], statuses: [], columns: ["check"], labels: {}, judgment_columns: []}]},
    batch: {parts: []},
  }, adapter_view: {groups: [
    {title: "查什么", questions: [{prompt: "检查项", confirmed: true, errors: [], answer: {key: "C1", aspects: []}}]},
    {title: "怎么查", questions: [{prompt: "判断标准", confirmed: true, errors: [], answer: {key: "C3", standards: []}}]},
  ]}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("设置 检查结果"));
  fireEvent.click(button("新增判断列"));
  fireEvent.change(screen.getByLabelText("判断列名称"), {target: {value: "记录是否完整"}});
  fireEvent.change(screen.getByLabelText("怎么判"), {target: {value: "记录有日期即符合要求。"}});
  fireEvent.click(button("加入检查项"));
  const standard = screen.getByLabelText(/写下主要判断标准/) as HTMLTextAreaElement;
  assert.equal(standard.value, "记录有日期即符合要求。");
  assert.equal(standard.closest("details")?.open, true);
  assert.equal((within(document.getElementById("workspace-question-C3")).getByRole("checkbox") as HTMLInputElement).checked, false);
});

test("换表和工作表会清除消失的列，随后可按新表头确认", async () => {
  const text = "逐行核对数量。";
  saved = {...base(), form: {...base().form, processing: "table", authoring_entry: {original_text: text}},
    workspace: {...base().workspace, adapter_key: "table-checking", materials: {}, adapter_view: {
      file_ids: [], output_sample_count: 0, requirements_confirmed: false,
      checks: [{check_id: "quantity", label: "数量", instruction: text, source_quote: text}]}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("从资料库选择表格"));
  fireEvent.click(button("选试跑文件"));
  const columns = () => within(screen.getByRole("group", {name: "数量要看的列"}));
  await waitFor(() => columns().getByLabelText("数量"));
  fireEvent.click(columns().getByLabelText("数量"));
  fireEvent.click(columns().getByLabelText("单位"));
  fireEvent.click(button("换一份表格"));
  fireEvent.click(button("选新表"));
  const sheet = await screen.findByLabelText("工作表");
  assert.equal((columns().getByLabelText("单位") as HTMLInputElement).checked, true);
  assert.match(screen.getByRole("status").textContent || "", /数量/);
  fireEvent.change(sheet, {target: {value: "清单"}});
  await waitFor(() => columns().getByLabelText("标记"));
  assert.match(screen.getByRole("status").textContent || "", /单位/);
  fireEvent.click(columns().getByLabelText("标记"));
  fireEvent.change(screen.getByLabelText(/原要求说一次查哪几行/), {target: {value: "row"}});
  fireEvent.change(screen.getByLabelText("一次查哪几行"), {target: {value: "row"}});
  fireEvent.click(screen.getByLabelText("我已核对行组、检查项、依据和结果用语"));
  fireEvent.click(button("确认检查要求"));
  await waitFor(() => assert.deepEqual(requests.find(item => item.action === "save_requirements")?.payload.policy.check_fields,
    {quantity: ["标记"]}));
  assert.deepEqual(requests.find(item => item.action === "save_requirements")?.payload.table_selection,
    {file_id: "new-book", sheet: "清单"});
  cleanup();
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByText(/表头：编号、标记/);
  assert.deepEqual(requests.filter(item => item.action === "inspect_material").at(-1)?.payload, {file_id: "new-book", sheet: "清单"});
  assert.equal((screen.getByLabelText("工作表") as HTMLSelectElement).value, "清单");
  assert.equal((screen.getByLabelText("一次查哪几行") as HTMLSelectElement).value, "row");
  assert.equal((columns().getByLabelText("标记") as HTMLInputElement).checked, true);
  assert.ok(!screen.queryByText(/已选原表第/));
});

test("走查 H1：在“修改意见”里打字不会给结果组件换一份新的结果对象", async () => {
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  resultViews = { "run-v1": { kind: "sections", sections: [] } };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { units: [], result_digest: "digest" } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  await waitFor(() => assert.ok(previewReads.length > 0));
  authorViews.length = 0;
  for (const value of ["一", "一二", "一二三"]) fireEvent.change(screen.getByLabelText("修改意见"), { target: { value } });
  assert.ok(authorViews.length >= 3);
  assert.equal(new Set(authorViews).size, 1);
});


test("走查 E3：运行中有一次结果读取失败，也会继续读到结束并收起“停止试跑”", async () => {
  workspaceResult = undefined;
  documentStatus = "success";
  failDocumentRead = true;
  saved = {...base(), workspace: {...base().workspace, adapter_key: "document-file",
    attempts: [{run_id: "document-run", status: "running", active: true, purpose: "initial"}],
    views: {"document-run": {units: [], result_digest: "empty"}}}};
  try {
    render(<NewAuthoringWorkspace initial={saved} />);
    assert.ok(button("停止试跑"));
    await waitFor(() => assert.ok(previewReads.filter(id => id === "document-run").length >= 2), {timeout: 6000});
    await waitFor(() => assert.equal(screen.queryByRole("button", {name: "停止试跑"}), null));
  } finally { failDocumentRead = false; documentStatus = "running"; }
});

test("按行顺序对上的项和新版没有完整结果的旧反馈都照实标出", () => {
  const { ReviewChecklist } = require("./WorkspaceReviewLoop");
  render(<ReviewChecklist items={[
    reviewRow({key: "spec", label: "规格", result_changed: true, paired_by_order: true, feedback: reviewFeedback,
      before: firstColumn(reviewResult("100ml", "[规格](1)100ml")), runs: [nextColumn(reviewResult("(1)100ml", "[规格](1)100ml"))]}),
    reviewRow({key: "old", label: "原材料", no_complete_result: true, feedback: [{...reviewFeedback[0], mark_id: "m2"}],
      before: firstColumn(reviewResult("合成结果", "合成原文"))}),
  ]} />);
  assert.ok(screen.getByText("结果变了 · 按行顺序对应"));
  assert.ok(screen.getByText("新版在这份材料上没有完整结果"));
});

test("病历成文作者写下使用时要问的，试跑前按运行页样子填写，必填没填不试跑", async () => {
  saved = {...base(), workspace: {...base().workspace, run_fields: [], run_values: {}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  assert.ok(screen.getByText("使用时要问使用者的"));
  assert.equal(screen.queryByText("试跑前填写"), null);
  fireEvent.click(button("＋加一条"));
  fireEvent.change(screen.getByRole("textbox", {name: "要问什么"}), {target: {value: "患者体重（kg）"}});
  fireEvent.change(screen.getByRole("textbox", {name: "给使用者看的示例"}), {target: {value: "62"}});
  fireEvent.click(button("＋加一条"));
  fireEvent.change(screen.getAllByRole("textbox", {name: "要问什么"})[1], {target: {value: "出院后是否继续用抗凝药"}});
  const [, secondRequired] = screen.getAllByRole("checkbox", {name: "必须填"});
  fireEvent.click(secondRequired);
  fireEvent.click(screen.getAllByRole("checkbox", {name: "只答是或否"})[1]);
  assert.equal(screen.getAllByRole("textbox", {name: "给使用者看的示例"}).length, 1);
  // The answers look exactly as on the run page: name, star or 选填, example, and 请选择/是/否.
  const answers = screen.getByRole("region", {name: "试跑前填写"});
  assert.ok(within(answers).getByText("患者体重（kg） *"));
  assert.ok(within(answers).getByText("示例：62"));
  assert.ok(within(answers).getByText("（选填）"));
  const choice = within(answers).getByRole("combobox");
  assert.deepEqual([...choice.querySelectorAll("option")].map((option: any) => option.textContent), ["请选择", "是", "否"]);

  fireEvent.click(button("开始试跑"));
  assert.equal((await screen.findAllByText("还没填：患者体重（kg）")).length, 2);
  assert.equal(requests.filter(request => request.purpose).length, 0);

  fireEvent.change(within(answers).getByRole("textbox"), {target: {value: "23"}});
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
  const fields = requests.find(request => request.run_fields)?.run_fields;
  assert.deepEqual(fields, [{label: "患者体重（kg）", example: "62", required: true, yes_no: false},
    {label: "出院后是否继续用抗凝药", example: "", required: false, yes_no: true}]);
  assert.deepEqual(requests.find(request => request.run_values)?.run_values, {ask_00000000: "23"});
  const order = requests.map(request => request.run_fields ? "fields" : request.run_values ? "values" : request.purpose).filter(Boolean);
  assert.deepEqual(order.slice(-3), ["fields", "values", "initial"]);
});

test("名单：作者勾选并选评价部分；整段粘贴保留全文和换行，超长不截断也不试跑", async () => {
  saved = {...base(), workspace: {...base().workspace, run_fields: [], run_values: {}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(button("＋加一条"));
  fireEvent.change(screen.getByRole("textbox", {name: "要问什么"}), {target: {value: "本月重点药品名单"}});
  fireEvent.click(screen.getByRole("checkbox", {name: "这是一份名单"}));
  // The only report part is chosen; the author can still see and change it.
  assert.equal((screen.getByRole("combobox", {name: "在报告的哪一部分逐项评价"}) as HTMLSelectElement).value, "第一部分");
  const answers = screen.getByRole("region", {name: "试跑前填写"});
  const box = within(answers).getByRole("textbox") as HTMLTextAreaElement;
  assert.equal(box.tagName, "TEXTAREA");
  assert.equal(box.getAttribute("maxlength"), null);
  const pasted = Array.from({length: 30}, (_, i) => `(集采)药品${i}(10ml:1g/某厂)`).join("\n");
  fireEvent.change(box, {target: {value: "x".repeat(5001)}});
  assert.ok(within(answers).getByText("超过 5000 字（现在 5001 字），请删减后再开始"));
  fireEvent.click(button("开始试跑"));
  assert.ok(await screen.findByText("填写内容太长，请删减：本月重点药品名单"));
  assert.equal(requests.filter(request => request.purpose).length, 0);
  fireEvent.change(box, {target: {value: pasted}});
  assert.ok(within(answers).getByText(`${pasted.length} / 5000 字`));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
  assert.deepEqual(requests.find(request => request.run_fields)?.run_fields, [{label: "本月重点药品名单", example: "",
    required: true, yes_no: false, name_list: true, list_section: "第一部分"}]);
  assert.deepEqual(requests.find(request => request.run_values)?.run_values, {ask_00000000: pasted});
});

const listSuggestion = {label: "本月重点药品名单", source_quote: "名单由使用者每次运行时填写", name_list: true, list_section: "第一部分"};
const suggested = (questions: unknown[]) => ({...base(), workspace: {...base().workspace, run_fields: [], run_values: {},
  adapter_view: {sections, run_questions: questions}}});

test("工作说明建议的名单带原句，采用后预选评价部分，保存时一并告诉服务器已处理", async () => {
  saved = suggested([listSuggestion]);
  render(<NewAuthoringWorkspace initial={saved} />);
  const offer = screen.getByRole("group", {name: "建议：本月重点药品名单"});
  assert.ok(within(offer).getByText("工作说明原句：“名单由使用者每次运行时填写”"));
  assert.ok(within(offer).getByText("在报告的“第一部分”部分逐项评价"));
  // Nothing is asked until the author adopts it.
  assert.equal(screen.queryByRole("textbox", {name: "要问什么"}), null);
  fireEvent.click(within(offer).getByRole("button", {name: "采用"}));
  assert.equal(screen.queryByRole("group", {name: "根据工作说明建议"}), null);
  assert.equal((screen.getByRole("textbox", {name: "要问什么"}) as HTMLInputElement).value, "本月重点药品名单");
  assert.ok(screen.getByText("根据工作说明建议，可以修改或删除"));
  assert.equal((screen.getByRole("checkbox", {name: "这是一份名单"}) as HTMLInputElement).checked, true);
  assert.equal((screen.getByRole("combobox", {name: "在报告的哪一部分逐项评价"}) as HTMLSelectElement).value, "第一部分");
  const answers = screen.getByRole("region", {name: "试跑前填写"});
  fireEvent.change(within(answers).getByRole("textbox"), {target: {value: "甲药\n乙药"}});
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
  const write = requests.find(request => request.run_fields);
  assert.deepEqual(write.run_fields, [{label: "本月重点药品名单", example: "", required: true, yes_no: false,
    name_list: true, list_section: "第一部分"}]);
  assert.deepEqual(write.settled_run_questions, ["本月重点药品名单"]);
});

test("不要的建议不再显示，保存只记下已处理，不加任何填写项", async () => {
  saved = suggested([listSuggestion, {label: "本次关注科室", source_quote: "科室由使用者选择", name_list: false, list_section: ""}]);
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(within(screen.getByRole("group", {name: "建议：本次关注科室"})).getByRole("button", {name: "不要"}));
  assert.equal(screen.queryByRole("group", {name: "建议：本次关注科室"}), null);
  assert.ok(screen.getByRole("group", {name: "建议：本月重点药品名单"}));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
  const write = requests.find(request => request.settled_run_questions);
  assert.deepEqual(write.settled_run_questions, ["本次关注科室"]);
  assert.equal(write.run_fields, undefined);
});

/** Back to the description, change it, and let the (mock) server identify it again. */
async function reidentify(questions: unknown[]) {
  fireEvent.click(button("返回工作说明"));
  fireEvent.change(await screen.findByLabelText("工作说明"), {target: {value: "改过的工作说明。"}});
  // Like the server, a changed description needs identifying again.
  saved = {...saved, workspace: {...saved.workspace, adapter_key: null}};
  identifyRunQuestions = questions;
  fireEvent.click(button("去试一试"));
  await screen.findByRole("button", {name: "开始试跑"});
}

test("重新理解后，上轮不要的同名建议按新原句再次给出，保存不再记下旧的已处理", async () => {
  const ward = {label: "本次关注科室", source_quote: "科室由使用者选择", name_list: false, list_section: ""};
  saved = suggested([ward]);
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(within(screen.getByRole("group", {name: "建议：本次关注科室"})).getByRole("button", {name: "不要"}));
  assert.equal(screen.queryByRole("group", {name: "建议：本次关注科室"}), null);
  await reidentify([{...ward, source_quote: "每次运行时由使用者填写关注科室"}]);
  const offer = screen.getByRole("group", {name: "建议：本次关注科室"});
  assert.ok(within(offer).getByText("工作说明原句：“每次运行时由使用者填写关注科室”"));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
  assert.equal(requests.some(request => request.settled_run_questions), false);
  assert.equal(requests.some(request => request.run_fields), false);
});

test("采用未保存就重新理解，旧建议的填写项不带进新配置", async () => {
  saved = suggested([listSuggestion]);
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.click(within(screen.getByRole("group", {name: "建议：本月重点药品名单"})).getByRole("button", {name: "采用"}));
  assert.equal((screen.getByRole("textbox", {name: "要问什么"}) as HTMLInputElement).value, "本月重点药品名单");
  await reidentify([]);
  assert.equal(screen.queryByRole("textbox", {name: "要问什么"}), null);
  assert.equal(screen.queryByRole("group", {name: "建议：本月重点药品名单"}), null);
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
  assert.equal(requests.some(request => request.run_fields || request.settled_run_questions), false);
});

test("重新理解后，已保存的填写项和试跑答案保留", async () => {
  saved = {...suggested([]), workspace: {...suggested([]).workspace,
    run_fields: [{key: "ask_weight", label: "患者体重（kg）", example: "", required: true, yes_no: false}],
    run_values: {ask_weight: "23"}}};
  render(<NewAuthoringWorkspace initial={saved} />);
  await reidentify([listSuggestion]);
  assert.equal((screen.getByRole("textbox", {name: "要问什么"}) as HTMLInputElement).value, "患者体重（kg）");
  assert.equal((within(screen.getByRole("region", {name: "试跑前填写"})).getByRole("textbox") as HTMLInputElement).value, "23");
  assert.ok(screen.getByRole("group", {name: "建议：本月重点药品名单"}));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => assert.ok(requests.some(request => request.purpose === "initial")));
  assert.equal(requests.some(request => request.run_fields), false);
});

test("建议的评价部分已不在报告里时仍是名单，要作者重选才能试跑", async () => {
  saved = suggested([{...listSuggestion, list_section: "已删除的部分"}]);
  render(<NewAuthoringWorkspace initial={saved} />);
  const offer = screen.getByRole("group", {name: "建议：本月重点药品名单"});
  assert.ok(within(offer).getByText("采用后请选在报告的哪一部分逐项评价"));
  fireEvent.click(within(offer).getByRole("button", {name: "采用"}));
  assert.equal((screen.getByRole("checkbox", {name: "这是一份名单"}) as HTMLInputElement).checked, true);
  assert.equal((screen.getByRole("combobox", {name: "在报告的哪一部分逐项评价"}) as HTMLSelectElement).value, "");
  assert.ok(screen.getByText("请选一个报告部分"));
  fireEvent.click(button("开始试跑"));
  assert.ok(await screen.findByText("请为名单选一个逐项评价的报告部分：本月重点药品名单"));
  assert.equal(requests.filter(request => request.purpose).length, 0);
});

test("结果页顶部逐字列出本次使用者填写，未填写标明；没有问题的技能不显示", () => {
  const { RunAnswers } = require("@/components/skill-run/RunAnswers");
  const { container } = render(<RunAnswers answers={[{label: "患者体重（kg）", value: "23"},
    {label: "出院后是否继续用抗凝药", value: null}]} />);
  const block = screen.getByRole("region", {name: "本次使用者填写"});
  assert.deepEqual([...block.querySelectorAll("dt")].map((cell: any) => cell.textContent), ["患者体重（kg）", "出院后是否继续用抗凝药"]);
  assert.deepEqual([...block.querySelectorAll("dd")].map((cell: any) => cell.textContent), ["23", "未填写"]);
  cleanup();
  const empty = render(<RunAnswers answers={undefined} />);
  assert.equal(empty.container.textContent, "");
  assert.ok(container);
});

const twoQuotes = "  合成要求。\n\n第二句要求。\n  ";
const twoQuoteDraft = () => {
  const draft = base();
  draft.form.authoring_entry.original_text = twoQuotes;
  return draft;
};

for (const entry of ["保存待试跑", "开始试跑"]) {
  test(`B2 ${entry}时空一行隔开的原句按多条保存，输入期间保留原样`, async () => {
    saved = twoQuoteDraft();
    render(<NewAuthoringWorkspace initial={saved} />);
    const box = await screen.findByLabelText("第 1 部分的工作说明原句") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "合成要求。\n\n  \n\n第二句要求。\n\n" } });
    assert.equal(box.value, "合成要求。\n\n  \n\n第二句要求。\n\n");
    fireEvent.click(screen.getAllByRole("button", { name: entry }).at(-1)!);
    await waitFor(() => assert.ok(requests.find(request => request.shape)));
    assert.deepEqual(requests.find(request => request.shape).shape.sections[0].source_quotes, ["合成要求。", "第二句要求。"]);
    assert.equal(screen.queryByRole("alert"), null);
  });
}

test("B2 原句框只剩空行时不能保存或试跑", async () => {
  saved = base();
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.change(await screen.findByLabelText("第 1 部分的工作说明原句"), { target: { value: "\n\n  \n" } });
  assert.equal(button("开始试跑").hasAttribute("disabled"), true);
});

test("B2 原句在工作说明里找不到时说明要用原句、空一行分隔", async () => {
  saved = base();
  render(<NewAuthoringWorkspace initial={saved} />);
  fireEvent.change(await screen.findByLabelText("第 1 部分的工作说明原句"), { target: { value: "自己改写的话。" } });
  fireEvent.click(screen.getAllByRole("button", { name: "保存待试跑" }).at(-1)!);
  const alert = await screen.findByRole("alert");
  assert.match(alert.textContent || "", /逐字找到、且只出现一次的原句，多句之间空一行/);
});

const pinnedDraft = () => {
  const draft = base();
  const current = { run_id: "run-v2", version_id: "v2" };
  Object.assign(draft.workspace, { current, attempts: [{ ...current, request_key: "second", status: "success" },
    { run_id: "run-v1", version_id: "v1", request_key: "first", status: "success" }],
    views: { "run-v2-new": { result_digest: "digest", units: [{ unit_id: "u", unit_digest: "d", text: "新结论" }] } } });
  return draft;
};

async function swapRecord() {
  selectedMaterial = { ...material, material_id: "other" };
  fireEvent.click(button("换一份病历"));
  fireEvent.click(button("更换病历"));
  fireEvent.click(button("选病历"));
  fireEvent.click(button("开始试跑"));
}

test("B5 链接里的版本只决定首次打开所见，新试跑被接受后改看草稿自己的结果", async () => {
  window.history.replaceState({ keep: 1 }, "", "/skill-studio/create?draft_id=draft&version_id=v1&returnTo=%2Fmy-skills");
  saved = pinnedDraft();
  materialComplete = true;
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByText("报告正文 run-v1");
  await swapRecord();
  await waitFor(() => screen.getByText("报告正文 run-v2-new"));
  const url = new URL(window.location.href);
  assert.equal(url.searchParams.get("version_id"), null);
  assert.equal(url.searchParams.get("draft_id"), "draft");
  assert.equal(url.searchParams.get("returnTo"), "/my-skills");
  assert.deepEqual(window.history.state, { keep: 1 });
  fireEvent.change(await screen.findByLabelText(/指出位置/), { target: { value: "u" } });
  fireEvent.change(screen.getByLabelText("修改意见"), { target: { value: "这里少写了复诊时间" } });
  fireEvent.click(button("记下这处"));
  await waitFor(() => assert.equal(requests.find(item => item.marks)?.feedback_run_id, "run-v2-new"));
  fireEvent.click(button("试跑 1"));
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  assert.equal(button("试跑 1").getAttribute("aria-pressed"), "true");
});

test("B5 新试跑未被接受时保留链接里的版本和所见结果", async () => {
  window.history.replaceState(null, "", "/skill-studio/create?draft_id=draft&version_id=v1");
  saved = pinnedDraft();
  rejectStart = new TestApiRequestError("busy", "workspace_busy", 409);
  render(<NewAuthoringWorkspace initial={saved} />);
  await screen.findByText("报告正文 run-v1");
  await swapRecord();
  await screen.findByRole("alert");
  assert.equal(new URL(window.location.href).searchParams.get("version_id"), "v1");
  fireEvent.click(button("返回结果"));
  await screen.findByText("报告正文 run-v1");
});
