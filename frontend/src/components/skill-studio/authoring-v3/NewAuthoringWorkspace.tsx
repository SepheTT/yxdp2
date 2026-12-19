"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import EnhancedFilePicker from "@/components/skill-editor/EnhancedFilePicker";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiRequestError, cancelSavedVersionPreview, createAuthoringWorkspace, getAuthoringForm, getLibraryFile, runAuthoringWorkspaceAction,
  getSavedVersionPreview, previewAuthoringWorkspaceRevision, startAuthoringWorkspaceRun, updateAuthoringWorkspace, uploadLibraryFiles, uploadReportTemplate,
  type AbilityAuthoringFormInput, type AuthoringFormDraft, type SavedVersionPreviewDetail,
  type WorkspaceChange, type WorkspaceChoice, type WorkspaceEditLocation, type WorkspaceEditOperation,
  type WorkspaceEditTarget, type WorkspaceMark, type WorkspaceMarkFacts, type WorkspaceRecheckChoice, type WorkspaceReviewChoice,
  type WorkspaceMaterial, type WorkspaceResultUnit, type WorkspaceRevisionPreview, type WorkspaceRun, type WorkspaceTarget, type WorkspaceUpdate,
} from "@/lib/api";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { ResumeFormsDialog } from "./ResumeFormsDialog";
import { plainText, readableUnitText } from "./workspace-text";
import { ReviewChoice, ReviewSummary, useReviewDraft } from "./WorkspaceReviewLoop";
import { needsInputSampleConfirmation, workspaceUi } from "./workspace-ui-registry";
import { HistoricalBatchReport, ReportBlueprintEditor, TrialReport, type ReportEditorOptions } from "./report-blueprint-ui";
import type { MaterialChoice } from "./workspace-ui";
import { WRITING_WORKSPACE_KEY } from "./writing-workspace-ui";
import { RunFieldAnswers, RunFieldsEditor, missingRunFields, namedRows, runFieldPayload, runFieldRows, sameRunFields,
  oversizedRunFields, runQuestionSuggestions, unfinishedNameLists } from "./RunFieldsPanel";

const RUNNING = new Set(["running", "pending", "queued"]);
const MATERIAL_UNCHANGED = "试用资料没有变化。请选择另一批，或用同一批再跑一次。";
const blank: AbilityAuthoringFormInput = { mode: "ability", processing: "material", name: "未命名技能",
  purpose: "", input: "", checks: "", steps: "", output: "", basis: "", notes: "", assets: [], basis_file_ids: [] };

function EditReadbackLocation({ label, location }: { label: string; location: WorkspaceEditLocation | null }) {
  return <div>
    <dt className="inline">{label}</dt>
    <dd className="ml-2 inline">{location ? "已找到原话" : "未写入"}</dd>
    {location && <dd className="whitespace-pre-wrap break-words text-muted-foreground">
      {location.context_before}<mark className="rounded-sm bg-amber-200 px-0.5 text-amber-950">{location.quote}</mark>{location.context_after}
    </dd>}
  </div>;
}

function RevisionReadback({ preview }: { preview: WorkspaceRevisionPreview }) {
  return <section className="space-y-3 rounded-md border bg-muted/30 p-3" aria-label="新版中的改动">
    <h3 className="font-semibold">新版中的改动</h3>
    <dl className="space-y-2 text-sm">{preview.edits.map(edit => <EditReadbackLocation key={edit.mark_id}
      label={edit.instruction ? edit.label || "对应要求" : edit.body ? "新版工作说明" : "对应要求"}
      location={edit.instruction ?? edit.body} />)}</dl>
    {preview.edits.some(edit => !edit.landed) && <p role="status">这条改法未写到对应位置。请检查改法后再试跑。</p>}
  </section>;
}

function feedbackExample(label?: string) {
  return label ? `例：${label}照录资料原文。` : "例：缺少出处时，写明需要补哪份原文。";
}

/** The one place to create a skill; `notice` explains a retired entry the author arrived from. */
export function NewAuthoringWorkspace({ initial, notice, onDraftCreated }: {
  initial?: AuthoringFormDraft; notice?: string; onDraftCreated?: (id: string) => void;
}) {
  const [draft, setDraft] = useState(initial);
  const [form, setForm] = useState<AbilityAuthoringFormInput>((initial?.form as AbilityAuthoringFormInput) || blank);
  const [text, setText] = useState(initial?.form.authoring_entry?.original_text || "");
  const [shape, setShape] = useState(() => workspaceUi(initial?.workspace?.adapter_key)?.editableShape(initial?.workspace));
  const [materials, setMaterials] = useState(initial?.workspace?.materials || {});
  const [runRows, setRunRows] = useState(() => runFieldRows(initial?.workspace));
  const [runValues, setRunValues] = useState<Record<string, string>>(initial?.workspace?.run_values || {});
  // Suggested questions adopted or declined here; saved with the questions.
  const [settledQuestions, setSettledQuestions] = useState<string[]>([]);
  const [labels, setLabels] = useState<Partial<Record<"primary" | "secondary", string>>>({});
  const [step, setStep] = useState<"request" | "materials" | "result" | "check">(() => {
    const state = initial?.workspace;
    const ui = workspaceUi(state?.adapter_key);
    return state && ui?.revision(state) ? "materials" : state?.attempts.length ? "result" : state && ui ? ui.step(state) : "request";
  });
  const [picker, setPicker] = useState<"primary" | "secondary" | null>(null);
  const [resume, setResume] = useState(false);
  const [referencePicker, setReferencePicker] = useState(false);
  const [referenceNames, setReferenceNames] = useState<Record<string, string>>({});
  const [pendingInputIds, setPendingInputIds] = useState(initial?.workspace?.pending_input_file_ids || []);
  const [clarification, setClarification] = useState("");
  const [busy, setBusy] = useState(false);
  const [identifying, setIdentifying] = useState(false);
  const [startingRun, setStartingRun] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<SavedVersionPreviewDetail>();
  const [historyRun, setHistoryRun] = useState<string>();
  const [materialBaseRun, setMaterialBaseRun] = useState<string>();
  const [revisionImpact, setRevisionImpact] = useState<{
    runId: string; revision: number; digest: string; message: string;
  }>();
  const [revisionPreview, setRevisionPreview] = useState<WorkspaceRevisionPreview>();
  const revisionKey = useRef<{stamp: string; request_key: string}>();
  const followUpKey = useRef<WorkspaceRun>();
  const selectedVersion = typeof window === "undefined" ? null : new URL(window.location.href).searchParams.get("version_id");
  const createId = useRef<string>();
  const actionKey = useRef<{signature: string; id: string}>();

  const pending = useRef<{request_key: string; expected_workspace_revision: number; purpose: "initial"}>();
  const workspace = draft?.workspace;
  const ui = workspaceUi(workspace?.adapter_key);
  const canWrite = workspace?.writes_enabled !== false;
  // Only kinds that can ask questions at run time project this list.
  const asksAtRun = workspace?.run_fields !== undefined;
  const runFieldsEdited = asksAtRun && !sameRunFields(runRows, workspace?.run_fields);
  const pendingRevision = ui && workspace ? ui.revision(workspace) : undefined;
  const materialName = ui?.materialName || "材料";
  const Configuration = ui?.Configuration, Picker = ui?.Picker;
  const active = workspace?.attempts.find(attempt => attempt.active) || workspace?.attempts[0];
  const versionRun = selectedVersion && workspace?.attempts.find(attempt => attempt.version_id === selectedVersion)?.run_id;
  const currentRun = workspace?.current?.run_id;
  const currentVersion = workspace?.current?.version_id;
  const retryBase = active?.purpose === "material" && workspace?.attempts.find(
    attempt => attempt.can_revise && attempt.run_id === active.base_run_id);
  const partialBase = retryBase || workspace?.attempts.find(attempt => attempt.can_revise);
  // A trial reserved from an earlier result has not run yet; keep showing that result so its
  // changes, their readback and "开始试跑新版" stay on screen.
  const reservedBase = active?.reserved && active.base_run_id
    && workspace?.attempts.some(attempt => attempt.run_id === active.base_run_id) ? active.base_run_id : undefined;
  const defaultRun = currentRun || reservedBase
    || (active && RUNNING.has(active.status) ? active.run_id : partialBase?.run_id || active?.run_id);
  const shownRun = historyRun || versionRun || defaultRun;
  const [feedbackText, setFeedbackText, discardFeedbackText] = useReviewDraft(shownRun && `${shownRun}:mark`, "");
  // The chosen position is part of the unsaved feedback and survives a reload with its text.
  const [unitId, setUnitId, discardUnitId] = useReviewDraft(shownRun && `${shownRun}:unit`, "");
  const shownAttempt = workspace?.attempts.find(attempt => attempt.run_id === shownRun);
  const shownPreview = preview?.run_id === shownRun ? preview : undefined;
  const shownStatus = shownPreview?.status || shownAttempt?.status || "";
  const runInProgress = !shownAttempt?.reserved && RUNNING.has(shownStatus);
  const reservation = active?.active && active.reserved ? active : undefined;
  const readback = reservation && revisionPreview?.request_key === reservation.request_key ? revisionPreview : undefined;
  const unplacedEdit = readback?.edits.some(edit => !edit.landed);
  const reservedInitial = reservation?.purpose === "initial" && reservation.run_id === shownRun ? reservation : undefined;
  const resultActionsBlocked = Boolean(reservation && !reservedInitial);
  // A revision trial reuses the base trial's answers so both versions see the same input.
  const canChangeRunAnswers = asksAtRun && Boolean(currentRun) && !busy && !runInProgress && !resultActionsBlocked
    && namedRows(runRows).length > 0;
  const revisionBaseVersion = currentRun ? (shownRun === currentRun ? currentVersion : undefined)
    : shownAttempt?.can_revise ? shownAttempt.version_id : undefined;
  const materialBase = currentRun ? undefined : workspace?.attempts.find(
    attempt => attempt.run_id === materialBaseRun && attempt.can_revise);
  const materialVersion = materialBaseRun === currentRun ? currentVersion : materialBase ? materialBase.version_id : undefined;
  const configurationShape = materialBase?.shape || shape;
  // A name list is evaluated in one of the report's own parts.
  const sectionTitles = ((configurationShape as { sections?: { title?: string }[] } | undefined)?.sections || [])
    .map(section => (section.title || "").trim()).filter(Boolean);
  const namingOpen = !workspace?.attempts.length;
  const readyToTrial = Boolean(workspace && ui?.ready(workspace, shape));
  const reviewNeedsUpdate = workspace?.review_target?.status === "needs_update";
  const reviewSent = !reviewNeedsUpdate && workspace?.review_target?.version_id === currentVersion && Boolean(currentVersion);
  const released = workspace?.current_published || workspace?.current_previously_published;
  const reviewLoop = workspace?.review_loop;
  // A submitted or released list is the saved snapshot; before release the author can still change choices on the result step.
  const reviewChecklist = (released || step === "check") && reviewLoop ? {
    title: !released && reviewNeedsUpdate ? "重新交给管理员时要看的地方" : "交给管理员时要看的地方",
    items: released || reviewSent ? workspace?.review_target?.review_items ?? [] : reviewLoop.review_items,
  } : undefined;
  const showReviewSummary = Boolean(reviewLoop && (step === "check" || step === "result" && shownRun
    && (reviewLoop.trial_ids || [reviewLoop.run_id]).includes(shownRun)));
  const staleReviewMessage = reviewNeedsUpdate && (reviewLoop?.incomplete_trials?.length
    ? `需要重新交给管理员。${reviewLoop.next_step}` : workspace?.review_target?.message?.replace("请作者重新提交", "请你重新提交"));
  const reviewMessage = workspace?.current_published ? "这一版已发布。" : workspace?.current_previously_published
    ? "这一版曾发布，可在版本记录查看当前使用的版本。" : reviewSent ? "已交给管理员核对。"
      : staleReviewMessage || undefined;
  const reviewActionsDisabled = busy || !canWrite || Boolean(reservation || active && RUNNING.has(active.status));
  const resumeRepeat = reservation?.purpose === "repeat" && reservation.base_run_id === currentRun;
  const repeatDisabled = busy || !canWrite || Boolean(reservation && !resumeRepeat || active && !active.reserved && RUNNING.has(active.status));
  const currentAttempt = workspace?.attempts.find(attempt => attempt.run_id === currentRun);
  const recordBatch = workspace?.adapter_key === "fixed-workflow"
    && (workspace.adapter_view as {kind?: string} | undefined)?.kind === "encounter_batch";
  const canRepeatBatch = recordBatch && currentRun && currentVersion
    && (shownRun === currentRun || (shownAttempt?.purpose === "repeat" && shownAttempt.base_run_id === currentRun));
  const followUps = workspace?.attempts.filter(attempt => attempt.version_id === currentVersion && attempt.base_run_id === currentRun
    && (attempt.purpose === "secondary" || attempt.purpose === "repeat")) || [];
  const onReviseCurrent = canWrite && !busy && ui?.revisionAction && currentRun && currentVersion
    && followUps.some(attempt => attempt.run_id === shownRun)
    ? () => void action(() => revise({run_id:currentRun, version_id:currentVersion})) : undefined;
  const shownResult = step === "result" && shownPreview ? ui?.renderResult(shownPreview, { onReviseCurrent,
    action: canWrite ? configurationAction : undefined, current: workspace?.current, adapterView: workspace?.adapter_view }) : null;
  const workingFeedback = currentRun ? workspace?.feedback[currentRun] : undefined;
  const unhandled = workingFeedback?.marks?.filter(mark => !workingFeedback.review_choices?.[mark.mark_id] && !workingFeedback.changes?.find(change => change.mark_id === mark.mark_id)?.choice).length || 0;
  const feedback = shownRun ? workspace?.feedback[shownRun] : undefined;
  const view = shownRun ? workspace?.views[shownRun] : undefined;
  const markable = view?.units.filter(unit => ui?.markable?.(unit) ?? true) || [];
  const markedUnit = markable.find(unit => unit.unit_id === unitId);
  const staleUnit = Boolean(unitId && view && !markedUnit);
  const markedPart = markedUnit?.reader_parts;
  const markedName = markedPart && typeof markedPart === "object" && "label" in markedPart && typeof markedPart.label === "string"
    ? markedPart.label : undefined;
  const hasSelfEdit = (runId?: string) => Boolean(runId && workspace?.feedback[runId]?.changes?.some(
    change => change.choice === "self"));
  // Every mark says the requirement was right and this trial missed it: nothing to change, so the
  // author is told what can be done instead of facing a confirm button that can never be enabled.
  const markRoutes = feedback?.marks?.map(mark => ({ route: feedback.review_choices?.[mark.mark_id]?.route,
    choice: feedback.changes?.find(change => change.mark_id === mark.mark_id)?.choice })) || [];
  const nothingToRevise = !ui?.retryMarked && !feedback?.reference_delta
    && markRoutes.some(item => item.route === "execution" && item.choice !== "skip")
    && markRoutes.every(item => item.choice === "skip" || !item.choice && item.route === "execution");
  const isWorkingResult = defaultRun === shownRun;
  const delta = feedback?.reference_delta || { add_file_ids: [], remove_file_ids: [] };
  const referenceIds = [...new Set([...(step === "result" && shownAttempt?.reference_file_ids
    ? shownAttempt.reference_file_ids : form.basis_file_ids), ...delta.add_file_ids])];
  const referenceListKey = [...new Set([...referenceIds, ...pendingInputIds])].join(',');
  const returnTo = typeof window !== "undefined" && new URL(window.location.href).searchParams.get("returnTo") === "/my-skills"
    ? "/my-skills" : "/skill-studio";

  useEffect(() => {
    if (!shownRun || !draft?.form_draft_id || shownAttempt?.reserved) return;
    const id = draft.form_draft_id;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    let running = RUNNING.has(shownAttempt?.status || "");
    async function read() {
      let result: SavedVersionPreviewDetail;
      try {
        result = await getSavedVersionPreview(shownRun!);
      } catch {
        if (disposed) return;
        setPreview(undefined);
        // One failed read while the run is still going must not leave the page on its last
        // "running" state (and 停止试跑) for good; keep asking until the run settles.
        if (running) timer = setTimeout(read, 4000);
        return;
      }
      if (disposed) return;
      setPreview(result);
      running = RUNNING.has(result.status);
      if (running) { timer = setTimeout(read, 1600); return; }
      // The finished result stays on screen even if the draft refresh fails.
      const saved = await getAuthoringForm(id).catch(() => undefined);
      if (!disposed && saved) setDraft(saved);
    }
    void read();
    return () => { disposed = true; clearTimeout(timer); };
  }, [draft?.form_draft_id, shownRun, shownAttempt?.reserved, view?.result_digest]);

  useEffect(() => {
    if (!draft) return;
    setForm(draft.form as AbilityAuthoringFormInput);
    setText(draft.form.authoring_entry?.original_text || "");
    setPendingInputIds(draft.workspace?.pending_input_file_ids || []);
    setShape(ui?.editableShape(draft.workspace));
    setRunRows(runFieldRows(draft.workspace));
    setRunValues(draft.workspace?.run_values || {});
    setSettledQuestions([]);
    // A new working version carries its saved configuration.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentVersion]);

  useEffect(() => {
    if (!referenceListKey) return;
    let active = true;
    void Promise.all(referenceListKey.split(',').map(async id => {
      try { return [id, (await getLibraryFile(id)).original_name] as const; }
      catch { return [id, "当前无法查看的资料"] as const; }
    })).then(rows => { if (active) setReferenceNames(Object.fromEntries(rows)); });
    return () => { active = false; };
  }, [referenceListKey]);

  async function action(task: () => Promise<void>) {
    setBusy(true); setError("");
    try { await task(); } catch (reason) {
      const code = reason instanceof ApiRequestError ? reason.error_code : undefined;
      const messages: Record<string, string> = {
        workspace_result_changed: "试跑结果有变化。请重新确认受影响的位置，其他已选改动仍然保留。",
        workspace_mark_not_found: "这条标记已变化。请重新指出要改的位置。",
        workspace_edit_required: "请填入要写的原话，并选择写到哪里。",
        workspace_edit_anchor_changed: "这句原话已变动，或在同一处出现了多次。请重新打开并选择一句。",
        workspace_edit_target_mismatch: "你选的要求与这条结果不对应，请重新选择。",
        workspace_edit_already_exists: "这句话已在工作说明中，请填写需要补充的新内容。",
        workspace_self_edit_unsupported: "暂时无法从这条结果找到可修改的要求。请从对应的要求或步骤修改。",
        workspace_edits_overlap: "两条改法动到了同一句。请把它们合成一条。",
        workspace_edit_not_landed: "有改法未写进对应要求。请返回检查改法后再试跑。",
        workspace_workflow_columns_need_confirmation: "这次改动涉及结果栏目。请保留已确认的栏目，或用新栏目新建工作说明并确认后试跑。",
        workspace_chain_confirmation_changed: "步骤的确认版本有变化，请核对后再试跑。",
        workspace_workflow_attachment_roles_required: "请重新选择主 PDF，并确认随附资料的用途。",
        workspace_material_unchanged: recordBatch ? MATERIAL_UNCHANGED : "试用资料没有变化。请选择另一份资料后再开始试跑。",
        workspace_writes_disabled: "新建方式暂时暂停。已保存的试跑结果仍可查看。",
        workspace_section_quote_changed: "每部分的说明须是工作说明里能逐字找到、且只出现一次的原句，多句之间空一行。请改回原句后再试。",
      };
      const detail = reason instanceof ApiRequestError && reason.raw_detail;
      const message = detail && typeof detail === "object" && "message" in detail ? String(detail.message) : "";
      setError((code && messages[code]) || message || "这次操作未完成。请核对工作说明、试用材料和参考资料后重试。");
    }
    finally { setBusy(false); }
  }

  async function save(shapeInput: WorkspaceUpdate["shape"], saveMaterials = false, description = text) {
    const input = { ...form, authoring_entry: { original_text: description, route: form.authoring_entry?.route ?? null } };
    let saved = draft;
    if (!saved) {
      createId.current ||= crypto.randomUUID();
      saved = await createAuthoringWorkspace(createId.current, null, input);
      setDraft(saved);
      onDraftCreated?.(saved.form_draft_id);
      const url = new URL(window.location.href);
      url.searchParams.set("draft_id", saved.form_draft_id);
      window.history.replaceState(null, "", url);
    }
    const unchanged = saved.form.authoring_entry?.original_text === description
      && saved.form.name === form.name && JSON.stringify(saved.form.assets) === JSON.stringify(form.assets)
      && JSON.stringify(saved.form.basis_file_ids) === JSON.stringify(form.basis_file_ids);
    const sameShape = shapeInput === undefined || JSON.stringify(shapeInput) === JSON.stringify(saved.workspace?.shape);
    const sameMaterials = !saveMaterials || JSON.stringify(materials) === JSON.stringify(saved.workspace?.materials);
    const samePendingFiles = JSON.stringify(pendingInputIds) === JSON.stringify(saved.workspace?.pending_input_file_ids || []);
    if (!unchanged || !sameShape || !sameMaterials || !samePendingFiles) {
      saved = await updateAuthoringWorkspace(saved.form_draft_id, {
        expected_workspace_revision: saved.workspace!.workspace_revision,
        ...(!unchanged && { form: input }), ...(shapeInput !== undefined && { shape: shapeInput }),
        ...(saveMaterials && { materials }),
        ...(!samePendingFiles && { pending_input_file_ids: pendingInputIds }),
      });
      setDraft(saved);
      if (shapeInput !== undefined) setShape(ui?.editableShape(saved.workspace));
      setMaterials(saved.workspace!.materials);
      pending.current = undefined;
    }
    return saved;
  }

  /** Saves the questions and the trial answers; neither resets the configuration or feedback. */
  async function saveRunFields(saved: AuthoringFormDraft) {
    const ws = saved.workspace;
    if (!ws || ws.run_fields === undefined) return saved;
    let next = saved;
    let values = runValues;
    const unfinished = unfinishedNameLists(runRows, sectionTitles);
    if (unfinished.length) throw new Error(`请为名单选一个逐项评价的报告部分：${unfinished.join("、")}`);
    const fieldsChanged = !sameRunFields(runRows, ws.run_fields);
    if (fieldsChanged || settledQuestions.length) {
      const named = namedRows(runRows);
      next = await updateAuthoringWorkspace(saved.form_draft_id, {
        expected_workspace_revision: ws.workspace_revision, ...(fieldsChanged && { run_fields: runFieldPayload(runRows) }),
        ...(settledQuestions.length > 0 && { settled_run_questions: settledQuestions }) });
      setSettledQuestions([]);
      if (fieldsChanged) {
        // The server keeps the order and issues keys for new rows; carry each answer to its row's key.
        const issued = next.workspace?.run_fields || [];
        values = Object.fromEntries(named.flatMap((row, index) => issued[index]?.key && runValues[row.id] !== undefined
          ? [[issued[index].key!, runValues[row.id]]] : []));
        setRunRows(runFieldRows(next.workspace));
        setRunValues(values);
      }
      setDraft(next);
      pending.current = undefined;
    }
    const keys = new Set((next.workspace?.run_fields || []).map(field => field.key));
    const filled = (entries: Record<string, string>) => JSON.stringify(Object.entries(entries)
      .filter(([key, value]) => keys.has(key) && value.trim()).sort());
    if (filled(values) !== filled(next.workspace?.run_values || {})) {
      next = await updateAuthoringWorkspace(next.form_draft_id, {
        expected_workspace_revision: next.workspace!.workspace_revision,
        run_values: Object.fromEntries(Object.entries(values).filter(([key, value]) => keys.has(key) && value.trim())) });
      setDraft(next);
      pending.current = undefined;
    }
    return next;
  }

  function runFieldsMissing() {
    const unfinished = asksAtRun ? unfinishedNameLists(runRows, sectionTitles) : [];
    if (unfinished.length) {
      setError(`请为名单选一个逐项评价的报告部分：${unfinished.join("、")}`);
      return true;
    }
    const oversized = asksAtRun ? oversizedRunFields(runRows, runValues) : [];
    if (oversized.length) {
      setError(`填写内容太长，请删减：${oversized.join("、")}`);
      return true;
    }
    const missing = asksAtRun ? missingRunFields(runRows, runValues) : [];
    if (missing.length) setError(`还没填：${missing.join("、")}`);
    return missing.length > 0;
  }

  async function requestAction<T>(saved: AuthoringFormDraft, name: string, payload: Record<string, unknown> = {},
      base?: WorkspaceTarget) {
    const revision = saved.workspace!.workspace_revision;
    const signature = JSON.stringify([saved.form_draft_id, name, revision, base, payload]);
    if (actionKey.current?.signature !== signature) actionKey.current = { signature, id: crypto.randomUUID() };
    const response = await runAuthoringWorkspaceAction<T>(saved.form_draft_id, {
      action: name, request_id: actionKey.current.id, expected_workspace_revision: revision, base, payload,
    });
    actionKey.current = undefined;
    setDraft(response.draft);
    if (JSON.stringify(response.draft.form) !== JSON.stringify(saved.form)) {
      const next = response.draft.form as AbilityAuthoringFormInput;
      // A name typed but not yet saved survives confirming requirements; identification may suggest a new one.
      setForm(current => namingOpen && name !== "identify" && current.name !== saved.form.name
        ? { ...next, name: current.name } : next);
    }
    const updatedMaterials = response.draft.workspace?.materials;
    if (updatedMaterials && name !== "confirm_document_input") {
      setMaterials(current => name === "identify" ? updatedMaterials : { ...current, ...updatedMaterials });
    }
    return response;
  }

  async function configurationAction<T>(name: string, payload: Record<string, unknown> = {}, base = pendingRevision) {
    if (!draft) throw new Error("workspace missing");
    // Reading a table does not change the draft and may finish after a write.
    if (name === "inspect_material") {
      const response = await runAuthoringWorkspaceAction<T>(draft.form_draft_id, {
        action: name, request_id: crypto.randomUUID(), expected_workspace_revision: draft.workspace!.workspace_revision,
        base, payload,
      });
      return response.result;
    }
    setBusy(true);
    try {
      const response = await requestAction<T>(draft, name, payload, base);
      if (name === "confirm_workflow_requirements") pending.current = undefined;
      return response.result;
    }
    finally { setBusy(false); }
  }

  async function prepare(answer?: string) {
    const separate = draft?.workspace?.identification?.answer_separately;
    const description = answer && !separate ? `${text}\n\n${answer}` : text;
    setIdentifying(true);
    try {
      let saved = await save(undefined, false, description);
      if (saved.workspace?.writes_enabled === false) throw new ApiRequestError(503, "workspace_writes_disabled");
      if (answer && !separate) { setText(description); setClarification(""); }
      if (!saved.workspace?.adapter_key) {
        saved = (await requestAction(saved, "identify", answer && separate ? { answer } : {})).draft;
        // A new identification brings new suggestions; unsaved choices on the old ones no longer apply.
        setRunRows(runFieldRows(saved.workspace));
        setRunValues(saved.workspace?.run_values || {});
        setSettledQuestions([]);
      }
      if (answer && separate) setClarification("");
      const registered = workspaceUi(saved.workspace?.adapter_key);
      if (!registered || !saved.workspace) return;
      setForm(saved.form as AbilityAuthoringFormInput);
      setShape(registered.editableShape(saved.workspace));
      setStep("materials");
    } finally {
      setIdentifying(false);
    }
  }

  const copyToNew = workspace && ui?.shouldCopyToNew?.(workspace);
  const copyDraftRequest = useRef<string>();
  async function copyDraft() {
    const next = await createAuthoringWorkspace(copyDraftRequest.current ??= crypto.randomUUID(), null,
      { ...blank, name: form.name, assets: form.assets, basis_file_ids: form.basis_file_ids,
        authoring_entry: { original_text: text, route: null } });
    window.location.assign(`/skill-studio/create?draft_id=${encodeURIComponent(next.form_draft_id)}&returnTo=${encodeURIComponent(returnTo)}`);
  }

  function choose(slot: "primary" | "secondary", choice: MaterialChoice) {
    if (!workspace?.adapter_key) return;
    setLabels(current => ({ ...current, [slot]: choice.label }));
    setMaterials(current => ({ ...current, [slot]: { adapter_key: workspace.adapter_key!,
      material_id: choice.id, material_revision: choice.revision } satisfies WorkspaceMaterial }));
  }

  async function attach(files: FileList | null, role: "reference" | "output_sample") {
    if (!files?.length) return;
    const uploaded = await uploadLibraryFiles({ files: Array.from(files), library_category: "my_files",
      visibility_scope: "user", upload_origin: "authoring_form" });
    const attachments = [...uploaded.files, ...uploaded.skipped.flatMap(file => file.existing_file_id
      ? [{ file_id: file.existing_file_id, original_name: file.original_name }] : [])];
    const misplaced = role === "reference" ? attachments.filter(file => needsInputSampleConfirmation(file.original_name)) : [];
    if (misplaced.length) {
      setPendingInputIds(current => [...new Set([...current, ...misplaced.map(file => file.file_id)])]);
      setReferenceNames(current => ({ ...current,
      ...Object.fromEntries(misplaced.map(file => [file.file_id, file.original_name])) }));
    }
    const ids = attachments.filter(file => !misplaced.includes(file)).map(file => file.file_id);
    setForm(current => role === "reference"
      ? { ...current, basis_file_ids: [...new Set([...current.basis_file_ids, ...ids])] }
      : { ...current, assets: [...current.assets.filter(asset => !ids.includes(asset.file_id)), ...ids.map(file_id => ({ file_id, role }))] });
    if (uploaded.failed.length) setError("部分文件未上传。可以重新选择文件。");
  }

  function useAsInputSample(fileId: string) {
    setForm(current => ({ ...current, basis_file_ids: current.basis_file_ids.filter(id => id !== fileId),
      assets: [...current.assets.filter(asset => asset.file_id !== fileId), { file_id: fileId, role: "input_sample" }] }));
    setPendingInputIds(current => current.filter(id => id !== fileId));
  }

  async function refreshRun(saved: AuthoringFormDraft, payload: WorkspaceRun, showRepeat = false) {
    const followUp = payload.purpose === "secondary" || payload.purpose === "repeat";
    let runAccepted = false;
    setStartingRun(true);
    try {
      const response = await startAuthoringWorkspaceRun(saved.form_draft_id, payload);
      runAccepted = true;
      const runId = response.headers.get("X-Run-Id") || undefined;
      // A version named in the link only picks the result shown on first open; once a new trial
      // is accepted the page follows the draft's own results again.
      if (selectedVersion) {
        const url = new URL(window.location.href);
        url.searchParams.delete("version_id");
        window.history.replaceState(window.history.state, "", url);
      }
      if (!followUp || showRepeat) setHistoryRun(runId);
      setDraft(await getAuthoringForm(saved.form_draft_id));
      if (!followUp || showRepeat) setStep("result");
      await response.body?.pipeTo(new WritableStream());
      setDraft(await getAuthoringForm(saved.form_draft_id));
      if (!showRepeat) setHistoryRun(undefined);
    } catch (reason) {
      const latest = await getAuthoringForm(saved.form_draft_id).catch(() => undefined);
      if (latest) {
        setDraft(latest);
        if (payload.purpose === "initial" && latest.workspace?.attempts.some(
          attempt => attempt.request_key === payload.request_key && attempt.active)) setStep("result");
        if (recordBatch && payload.purpose === "repeat" && followUpKey.current === payload
            && !runAccepted && reason instanceof ApiRequestError && reason.status === 409
            && reason.error_code === "workspace_revision_conflict" && latest.workspace
            && !latest.workspace.attempts.some(attempt => attempt.request_key === payload.request_key)) {
          followUpKey.current = undefined;
        }
      }
      throw reason;
    } finally {
      setStartingRun(false);
    }
  }

  async function followUp(purpose: "secondary" | "repeat", showRepeat = false) {
    if (!draft || !workspace || !currentVersion || !currentRun) return;
    let saved = draft;
    const selecting = purpose === "secondary" && JSON.stringify(materials.secondary) !== JSON.stringify(workspace.materials.secondary);
    if (selecting) {
      saved = await updateAuthoringWorkspace(draft.form_draft_id, {
        expected_workspace_revision: workspace.workspace_revision,
        materials: { ...workspace.materials, secondary: materials.secondary },
      });
      setDraft(saved);
      setMaterials(saved.workspace!.materials);
      followUpKey.current = undefined;
    }
    if (!followUpKey.current || followUpKey.current.purpose !== purpose || followUpKey.current.base_run_id !== currentRun) {
      const pending = !selecting && followUps.find(attempt => attempt.purpose === purpose && attempt.reserved);
      followUpKey.current = { request_key: pending ? pending.request_key : crypto.randomUUID(),
        expected_workspace_revision: pending ? pending.expected_workspace_revision : saved.workspace!.workspace_revision,
        base_version_id: currentVersion, base_run_id: currentRun, purpose };
    }
    await refreshRun(saved, followUpKey.current, showRepeat);
    followUpKey.current = undefined;
  }

  async function start() {
    if (runFieldsMissing()) return;
    if (materialVersion && materialBaseRun && draft && workspace) {
      const selecting = JSON.stringify(materials) !== JSON.stringify(workspace.materials);
      let saved = draft;
      if (selecting) {
        saved = await updateAuthoringWorkspace(draft.form_draft_id, {
          expected_workspace_revision: workspace.workspace_revision, materials,
        });
        setDraft(saved);
        setMaterials(saved.workspace!.materials);
      }
      saved = await saveRunFields(saved);
      // Changed questions need a new version: the same kind of trial as a confirmed change.
      if (saved.workspace?.run_fields_changed && saved.workspace.current) {
        setMaterialBaseRun(undefined);
        await launchRevision(saved, saved.workspace.current);
        return;
      }
      const resumable = !selecting && saved.workspace!.attempts.find(attempt => attempt.active && attempt.reserved
        && attempt.purpose === "material" && attempt.base_run_id === materialBaseRun);
      await refreshRun(saved, { request_key: resumable ? resumable.request_key : crypto.randomUUID(),
        expected_workspace_revision: resumable ? resumable.expected_workspace_revision : saved.workspace!.workspace_revision,
        base_version_id: materialVersion, base_run_id: materialBaseRun, purpose: "material" });
      return;
    }
    if (materialBaseRun) throw new Error("trial");
    if (pendingRevision && draft && workspace) {
      await launchRevision(draft, pendingRevision);
      return;
    }
    if (!readyToTrial) return;
    const saved = await saveRunFields(await save(ui?.savedShape(shape), true));
    const resumable = saved.workspace!.attempts.find(attempt => attempt.active && attempt.reserved
      && attempt.purpose === "initial");
    pending.current ||= { request_key: resumable?.request_key || crypto.randomUUID(),
      expected_workspace_revision: resumable?.expected_workspace_revision ?? saved.workspace!.workspace_revision,
      purpose: "initial" };
    await refreshRun(saved, pending.current);
    pending.current = undefined;
  }

  async function updateFeedback(fields: Omit<WorkspaceUpdate, "expected_workspace_revision">) {
    if (!draft || !workspace) return;
    setDraft(await updateAuthoringWorkspace(draft.form_draft_id, {
      expected_workspace_revision: workspace.workspace_revision, feedback_run_id: shownRun, ...fields,
    }));
  }

  async function addMark() {
    // A remembered position that is no longer offered must be chosen again, never widened to the whole report.
    if (!shownRun || !view || staleUnit) return;
    const run = shownRun;
    await updateFeedback({ marks: [{ mark_id: crypto.randomUUID(), run_id: run, unit_id: markedUnit?.unit_id || null,
      unit_digest: markedUnit?.unit_digest || view.result_digest, text: feedbackText }] });
    discardFeedbackText(`${run}:mark`, "");
    discardUnitId(`${run}:unit`, "");
  }

  async function saveRecheckChoice(choice: WorkspaceRecheckChoice) {
    if (!draft || !workspace) return;
    try {
      setDraft(await updateAuthoringWorkspace(draft.form_draft_id, {
        expected_workspace_revision: workspace.workspace_revision, recheck_choice: choice,
      }));
    } catch (reason) {
      if (reason instanceof ApiRequestError && reason.status === 409) {
        const latest = await getAuthoringForm(draft.form_draft_id).catch(() => undefined);
        if (latest) setDraft(latest);
      }
      throw reason;
    }
  }

  async function launchRevision(saved: AuthoringFormDraft, base: WorkspaceTarget, impactDigest?: string) {
    const ws = saved.workspace!;
    const resumable = ws.attempts.find(attempt => attempt.active && (attempt.reserved || RUNNING.has(attempt.status))
      && attempt.purpose === "revision" && attempt.base_run_id === base.run_id);
    const revision = resumable?.expected_workspace_revision ?? ws.workspace_revision;
    const stamp = `${base.run_id}:${revision}`;
    if (revisionKey.current?.stamp !== stamp || (resumable && revisionKey.current.request_key !== resumable.request_key)) {
      revisionKey.current = { stamp, request_key: resumable?.request_key || crypto.randomUUID() };
    }
    const payload: WorkspaceRun = { request_key: revisionKey.current.request_key, expected_workspace_revision: revision,
      base_version_id: base.version_id, base_run_id: base.run_id, purpose: "revision",
      expected_impact_digest: resumable?.impact_digest || impactDigest };
    if (ws.feedback[base.run_id]?.changes?.some(change => change.choice === "self")
      && (!readback || readback.request_key !== payload.request_key)) {
      const prepared = await previewAuthoringWorkspaceRevision(saved.form_draft_id, payload);
      if (!prepared.no_change) {
        setDraft(await getAuthoringForm(saved.form_draft_id));
        setRevisionPreview(prepared);
        return;
      }
    }
    await refreshRun(saved, payload);
    setRevisionPreview(undefined);
    revisionKey.current = undefined;
  }

  function openSelfEdit(markId: string, onReady: (targets: WorkspaceEditTarget[]) => void) {
    if (!draft || !revisionBaseVersion || !shownRun) return;
    void action(async () => {
      const { result } = await requestAction<WorkspaceEditTarget[]>(draft, "self_edit_options", { mark_id: markId },
        { version_id: revisionBaseVersion, run_id: shownRun });
      if (result?.length) onReady(result);
    });
  }

  async function revise(base?: WorkspaceTarget) {
    if (!draft || !workspace) return;
    base ??= revisionBaseVersion && shownRun ? { run_id: shownRun, version_id: revisionBaseVersion } : undefined;
    if (!base) return;
    if (readback && reservation?.base_run_id === base.run_id) {
      await launchRevision(draft, base);
      return;
    }
    if (ui?.revisionAction) {
      if (pendingRevision?.run_id !== base.run_id || pendingRevision?.version_id !== base.version_id) {
        await requestAction(draft, ui.revisionAction, {}, base);
      }
      setHistoryRun(undefined);
      setStep("materials");
      return;
    }
    if (ui?.showRevisionImpact) {
      const existing = workspace.attempts.find(attempt => attempt.active && attempt.reserved
        && attempt.purpose === "revision" && attempt.base_run_id === base.run_id);
      if (existing?.impact_digest) {
        await launchRevision(draft, base, existing.impact_digest);
        return;
      }
      if (revisionImpact?.runId !== base.run_id || revisionImpact?.revision !== workspace.workspace_revision) {
        const response = await requestAction<{ impact_digest: string; plan: { message: string } }>(
          draft, "revision_impact", {}, base);
        if (!response.result) throw new Error("revision impact unavailable");
        setRevisionImpact({ runId: base.run_id, revision: workspace.workspace_revision,
          digest: response.result.impact_digest, message: response.result.plan.message });
        return;
      }
      await launchRevision(draft, base, revisionImpact.digest);
      setRevisionImpact(undefined);
      return;
    }
    await launchRevision(draft, base);
  }

  async function addReference(files: FileList | null) {
    if (!files?.length) return;
    const uploaded = await uploadLibraryFiles({ files: Array.from(files), library_category: "my_files",
      visibility_scope: "user", upload_origin: "authoring_form" });
    const ids = [...uploaded.files.map(file => file.file_id), ...uploaded.skipped.flatMap(file => file.existing_file_id || [])];
    await updateFeedback({ reference_delta: { ...delta, add_file_ids: [...new Set([...delta.add_file_ids, ...ids])] } });
    if (uploaded.failed.length) setError("部分参考资料未能上传。");
  }

  async function toggleReference(id: string) {
    if (step !== "result" || !revisionBaseVersion) {
      setForm(current => ({ ...current, basis_file_ids: current.basis_file_ids.filter(file => file !== id) }));
      return;
    }
    const added = delta.add_file_ids.includes(id);
    await updateFeedback({ reference_delta: {
      add_file_ids: delta.add_file_ids.filter(file => file !== id),
      remove_file_ids: added ? delta.remove_file_ids : delta.remove_file_ids.includes(id)
        ? delta.remove_file_ids.filter(file => file !== id) : [...delta.remove_file_ids, id],
    } });
  }
  const referenceList = referenceIds.length ? <div data-testid="selected-references" className="max-h-60 overflow-y-auto rounded-md border border-border px-3 py-2">
    <ul className="space-y-1 text-sm">
    {referenceIds.map(id => <li key={id} className="flex items-center gap-2">
      <span className="min-w-0 flex-1 truncate">{referenceNames[id] || "参考资料"}</span>
      <Button variant="ghost" size="sm" disabled={busy || !canWrite} onClick={() => void action(() => toggleReference(id))}>
        {delta.remove_file_ids.includes(id) ? "撤销移除" : "移除"}
      </Button>
    </li>)}
    </ul>
  </div> : null;

  async function cancel() {
    if (shownRun) {
      if (reservation) {
        const saved = await updateAuthoringWorkspace(draft!.form_draft_id, {
          expected_workspace_revision: workspace!.workspace_revision, cancel_reserved_key: reservation.request_key,
        });
        pending.current = undefined;
        setDraft(saved);
      } else {
        await cancelSavedVersionPreview(shownRun);
        setDraft(await getAuthoringForm(draft!.form_draft_id));
      }
    }
  }

  function reportEditor(options?: ReportEditorOptions, batchRun?: string) {
    if (!draft || !workspace?.report_blueprint) return null;
    return <ReportBlueprintEditor workspace={workspace} disabled={busy || !canWrite} options={options}
      batchTrial={batchRun ? { draftId: draft.form_draft_id, runId: batchRun } : undefined}
      save={report_blueprint => void action(async () => {
        const saved = await updateAuthoringWorkspace(draft.form_draft_id, {
          expected_workspace_revision: workspace.workspace_revision, report_blueprint,
        });
        setDraft(saved);
      })}
      upload={(outline, file) => void action(async () => {
        setDraft(await uploadReportTemplate(draft.form_draft_id, workspace.workspace_revision, outline, file));
      })}
      onStartRevision={workspace.current ? () => void action(() => launchRevision(draft, workspace.current!)) : undefined} />;
  }

  // On the result step "当前结果" is the result on screen, e.g. a same-material repeat of this version; it is
  // handed over only when that result itself qualifies. The final check keeps this version's own trial, and
  // lists each follow-up with its own button.
  const reviewRun = step === "result" ? shownRun : currentRun;
  const reviewRunEligible = reviewRun === currentRun ? Boolean(workspace?.review_eligible)
    : Boolean(followUps.find(attempt => attempt.run_id === reviewRun)?.review_eligible);
  const anyReviewEligible = workspace?.review_eligible || step === "result" && followUps.some(attempt => attempt.review_eligible);
  const submitCurrentReview = anyReviewEligible && reviewLoop?.can_review !== false && !released && currentRun && reviewRun &&
    <Button variant="outline" disabled={!reviewRunEligible || reviewActionsDisabled || reviewSent && workspace.review_target?.run_id === reviewRun}
      onClick={() => void action(async () => {
        await updateFeedback({ review_run_id: reviewRun });
        setStep("check");
      })}>用当前结果交给管理员</Button>;

  return <>
    <Header breadcrumbs={[{ label: "创作中心", href: returnTo }, { label: "新建技能" }]} />
    <Main className="max-w-[1060px] space-y-5">
      <div className="flex items-center justify-between">
        <h1 className="text-page-title">新建技能</h1>
        <Button variant="outline" onClick={() => setResume(true)}>继续上次的创建</Button>
      </div>
      {notice && <p role="note" className="text-sm text-muted-foreground">{notice}</p>}
      {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
      {step === "request" && <Card className="space-y-4 p-5">
        <h2 className="text-lg font-semibold">工作说明</h2>
        <Textarea rows={12} aria-label="工作说明" placeholder="像交代同事一样，写下要做什么、希望得到什么结果。" value={text}
          disabled={busy || !canWrite} onChange={event => { setText(event.target.value); setClarification(""); setError("");
            // Rewriting the work statement drops an earlier explicit route (e.g. 改做批量); answering a question keeps it.
            setForm(current => current.authoring_entry?.route ? { ...current, authoring_entry: { ...current.authoring_entry, route: null } } : current); }} />
        <div className="flex gap-4">
          <label>参考资料 <input type="file" multiple disabled={busy || !canWrite} onChange={event => void action(() => attach(event.target.files, "reference"))} /></label>
          <label>结果示例 <input type="file" multiple disabled={busy || !canWrite} onChange={event => void action(() => attach(event.target.files, "output_sample"))} /></label>
          {form.assets.some(asset => asset.role === "output_sample") && <p className="text-sm">
            已选 {form.assets.filter(asset => asset.role === "output_sample").length} 份结果示例
          </p>}
        </div>
        {pendingInputIds.map(id => <div key={id} className="flex items-center gap-3">
          <span>{referenceNames[id] || "待确认附件"} 可用于试跑。</span>
          <Button variant="outline" disabled={busy || !canWrite} onClick={() => useAsInputSample(id)}>放到试跑材料</Button>
          <Button variant="ghost" disabled={busy || !canWrite} onClick={() => setPendingInputIds(items => items.filter(item => item !== id))}>移除</Button>
        </div>)}
        {form.assets.some(asset => asset.role === "input_sample") && <p className="text-sm">
          已选 {form.assets.filter(asset => asset.role === "input_sample").length} 份试跑材料
        </p>}
        {referenceList}
        {identifying && <p role="status">正在理解工作说明…</p>}
        {!identifying && workspace?.identification
          && (!workspace.identification.answer_separately || draft?.form.authoring_entry?.original_text === text)
          && <div className="space-y-2">
          <p>{workspace.identification.question}</p>
          {workspace.identification.key === "workflow-unsupported" ? <p>请修改工作说明后重试。</p> :
            workspace.identification.key !== "model-failed" && <>
            <Textarea aria-label="补充回答" value={clarification} disabled={busy || !canWrite}
              onChange={event => setClarification(event.target.value)} />
            <Button variant="outline" disabled={busy || !canWrite || !clarification.trim()}
              onClick={() => void action(() => prepare(clarification))}>提交补充回答</Button>
          </>}
        </div>}
        <div className="flex gap-2">
          <Button variant="outline" disabled={busy || !canWrite} onClick={() => setReferencePicker(true)}>从资料库选择</Button>
          <Button variant="outline" disabled={busy || !canWrite || !text.trim()} onClick={() => void action(async () => { await save(undefined); })}>保存待试跑</Button>
          <Button disabled={busy || !canWrite || !text.trim()} onClick={() => void action(prepare)}>去试一试</Button>
        </div>
      </Card>}
      {workspace?.adapter_key && !ui && <p>这种草稿暂时无法在这里试跑，原话已保存。</p>}
      {copyToNew && <Card className="space-y-3 p-5">
        <p className="whitespace-pre-wrap">{text}</p>
        <Button disabled={busy || !canWrite} onClick={() => void action(copyDraft)}>复制工作说明去新建</Button>
      </Card>}
      {!copyToNew && step === "materials" && Configuration && draft && workspace && ui && <Card className="space-y-4 p-5">
        <h2 className="text-lg font-semibold">{pendingRevision ? "核对这批改动" : !workspace.report_blueprint ? "这次拿什么试"
          : workspace.adapter_key === WRITING_WORKSPACE_KEY ? "确认报告写法" : "核对要求"}</h2>
        {startingRun && <p role="status">正在准备试跑…</p>}
        {/* The name can be changed until the first trial; it is saved with the description. */}
        {!pendingRevision && (namingOpen ? <label className="block text-sm font-medium">技能名称
          <Input className="mt-1 max-w-md" aria-label="技能名称" maxLength={200} placeholder="给这个技能起个名字"
            value={form.name} disabled={busy || !canWrite}
            onChange={event => setForm(current => ({ ...current, name: event.target.value }))} />
        </label> : <p className="text-sm">技能名称：{form.name}</p>)}
        {(!ui.configOwnsMaterial || materialVersion && !ui.configOwnsSwap) && !pendingRevision && <div className="flex items-center gap-2">
          <Button variant="outline" disabled={busy || !canWrite} onClick={() => setPicker("primary")}>
            {materials.primary ? `更换${materialName}` : `选择${materialName}`}
          </Button>
          {materials.primary && <span>{labels.primary || `已选本次${materialName}`}</span>}
        </div>}
        {(!ui.configOwnsMaterial || !materialVersion || ui.configOwnsSwap) && <Configuration draft={draft} shape={configurationShape}
          setShape={setShape} material={materials.primary} onMaterial={value => choose("primary", value)}
          disabled={busy || !canWrite} locked={Boolean(materialVersion)} action={configurationAction} renderReport={reportEditor} />}
        {ui.configOwnsMaterial && materialVersion && !ui.configOwnsSwap && reportEditor()}
        {asksAtRun && !pendingRevision && <>
          <RunFieldsEditor rows={runRows} onRows={setRunRows} disabled={busy || !canWrite} sections={sectionTitles}
            suggestions={runQuestionSuggestions(workspace).filter(item => !settledQuestions.includes(item.label))}
            onSettle={label => setSettledQuestions(current => [...current, label])} />
          {currentVersion && (runFieldsEdited || workspace.run_fields_changed) &&
            <p role="status" className="text-sm">使用时要问的内容改过了，开始试跑会按新内容重新试一次。</p>}
          <RunFieldAnswers rows={runRows} values={runValues} onValues={setRunValues} disabled={busy || !canWrite}
            notice={error.startsWith("还没填：") ? error : undefined} />
        </>}
        <div className="flex gap-2">
          <Button variant="ghost" disabled={busy} onClick={() => setStep(materialBaseRun || currentVersion || pendingRevision ? "result" : "request")}>
            {materialBaseRun || currentVersion || pendingRevision ? "返回结果" : "返回工作说明"}
          </Button>
          {pendingRevision && ui.cancelRevisionAction && <Button variant="outline" disabled={busy || !canWrite}
            onClick={() => void action(async () => { await requestAction(draft, ui.cancelRevisionAction!, {}, pendingRevision); setStep("result"); })}>取消这次修改</Button>}
          {!materialVersion && !materialBaseRun && !pendingRevision && !ui.configOwnsMaterial && <Button variant="outline"
            disabled={busy || !canWrite || namingOpen && !form.name.trim()} onClick={() => void action(async () => { await saveRunFields(await save(ui.savedShape(shape), true)); })}>保存待试跑</Button>}
          {(!ui.configOwnsMaterial || materialVersion || readyToTrial) && <Button
            disabled={busy || !canWrite || unplacedEdit || (!pendingRevision && !materials.primary) || Boolean(materialBaseRun && !materialVersion)
              || (!materialVersion && !readyToTrial) || namingOpen && !form.name.trim()}
            onClick={() => void action(start)}>{pendingRevision
              ? hasSelfEdit(pendingRevision.run_id) && !readback ? "查看新版中的改动" : "开始试跑新版"
              : "开始试跑"}</Button>}
          {recordBatch && error === MATERIAL_UNCHANGED && materialBaseRun === currentRun && currentRun && currentVersion &&
            <Button variant="outline" disabled={busy || !canWrite}
              onClick={() => void action(() => followUp("repeat", true))}>
              用同一批再跑一次
            </Button>}
        </div>
        {readback && <RevisionReadback preview={readback} />}
      </Card>}
      {step === "result" && workspace && workspace.attempts.length > 1 && <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" onClick={() => setHistoryRun(defaultRun)}>继续上次结果</Button>
        {workspace.attempts.map((attempt, index) => <Button key={attempt.request_key}
          variant={attempt.run_id === shownRun ? "default" : "ghost"} aria-pressed={attempt.run_id === shownRun}
          onClick={() => setHistoryRun(attempt.run_id)}>试跑 {workspace.attempts.length - index}{attempt.status === "unavailable" ? "（无法查看）" : ""}</Button>)}
      </div>}
      {shownRun && step === "result" && <Card className="space-y-3 p-5">
        <h2 className="text-lg font-semibold">{recordBatch && shownAttempt?.purpose === "repeat" ? "复跑结果"
          : isWorkingResult || runInProgress ? "试跑结果" : "之前的试跑结果"}</h2>
        {shownPreview?.workspace_attempt?.legacy_source && <p role="status">这是升级前保存的试跑结果，可在此查看。</p>}
        {reservedInitial ? <p role="status">上次试跑还没开始，可以继续或回去换材料。</p>
          : shownResult ?? (runInProgress || startingRun && !shownStatus ? <p role="status">正在处理试用材料…</p>
          : shownStatus === "cancelled" ? <p>已停止试跑。</p>
          : <p>{ui?.noResult || "这次没有可查看的结果。"}</p>)}
        {workspace?.report_blueprint && draft && (shownStatus === "success" ||
          workspace.report_batch_capable && ["partial_failed", "failed", "cancelled"].includes(shownStatus || "")) && (() => {
          const layout = <>
            {isWorkingResult && reportEditor(undefined, workspace.report_batch_capable ? shownRun : undefined)}
            {!isWorkingResult && workspace.report_batch_capable && <HistoricalBatchReport draftId={draft.form_draft_id} runId={shownRun} />}
            {shownStatus === "success" && workspace.report_single_capable !== false && <TrialReport
              draftId={draft.form_draft_id} runId={shownRun} revision={workspace.workspace_revision}
              canWrite={canWrite && isWorkingResult} hasProse={workspace.report_blueprint!.single.parts.some(part => part.kind === "prose")} />}
          </>;
          // A written report already shows its text above; the layout tools are optional, so they start folded.
          return workspace.adapter_key === WRITING_WORKSPACE_KEY ? <details className="rounded-md border p-3">
            <summary className="cursor-pointer text-sm font-medium">调整报告样式（可不改）</summary>
            <div className="mt-3 space-y-3">{layout}</div>
          </details> : layout;
        })()}
        {reservedInitial && <Button disabled={busy || !canWrite || workspace?.writes_enabled === false} onClick={() => void action(async () => {
          await refreshRun(draft!, { request_key: reservedInitial.request_key,
            expected_workspace_revision: reservedInitial.expected_workspace_revision, purpose: "initial" });
          pending.current = undefined;
        })}>继续这次试跑</Button>}
        {(reservation || runInProgress) &&
          <Button variant="outline" disabled={Boolean(reservation && (busy || !canWrite))}
            onClick={() => void action(cancel)}>{readback ? "取消这次试跑准备" : "停止试跑"}</Button>}
        {resultActionsBlocked && !readback && <p role="status">{resumeRepeat && showReviewSummary
          ? "上次复跑还没开始，可以继续或停止。" : "这次试跑还没开始。请先停止这次试跑，再继续操作。"}</p>}
        {canRepeatBatch && !showReviewSummary && !runInProgress &&
          <Button variant="outline" disabled={busy || !canWrite || Boolean(active && !active.reserved && RUNNING.has(active.status))}
            onClick={() => void action(() => followUp("repeat", true))}>用同一批再跑一次</Button>}
        {currentRun && currentVersion && !busy &&
          <Button variant="outline" disabled={resultActionsBlocked} onClick={() => setStep("check")}>最后检查</Button>}
        {ui?.RevisionExtras && workspace && currentRun && currentVersion && shownRun === currentRun && !runInProgress &&
          <ui.RevisionExtras workspace={workspace} current={{ run_id: currentRun, version_id: currentVersion }}
            action={configurationAction} disabled={busy || !canWrite}
            impactMessage={revisionImpact?.runId === currentRun && revisionImpact?.revision === workspace.workspace_revision
              ? revisionImpact.message : undefined}
            onRevise={() => void action(() => revise({ run_id: currentRun, version_id: currentVersion }))} />}
        {!busy && (shownAttempt?.reserved || !RUNNING.has(shownAttempt?.status || "")) && <Button variant="outline"
          disabled={resultActionsBlocked} onClick={() => {
          setMaterialBaseRun(currentRun || (revisionBaseVersion ? shownRun : undefined));
          setStep("materials");
        }}>{currentRun || revisionBaseVersion ? `换一份${materialName}` : "回到试用材料"}</Button>}
        {asksAtRun && currentRun && !busy && !runInProgress && <Button variant="outline" disabled={resultActionsBlocked}
          onClick={() => { setMaterialBaseRun(currentRun); setStep("materials"); }}>
          {namedRows(runRows).length ? "改一下填写再试" : "加上使用时要问的"}</Button>}
        {asksAtRun && workspace?.run_fields_changed && currentRun && currentVersion && !runInProgress && <>
          <p role="status" className="text-sm">使用时要问的内容改过了，需要按新内容重新试跑。</p>
          <Button disabled={busy || !canWrite || resultActionsBlocked} onClick={() => void action(async () => {
            if (runFieldsMissing()) return;
            await launchRevision(await saveRunFields(draft!), { run_id: currentRun, version_id: currentVersion });
          })}>按新内容重新试跑</Button>
        </>}
        {feedback?.unavailable && <p>这份材料当前无法查看，之前的修改意见暂不可用。</p>}
        {view && !runInProgress && (!ui?.requireResultUnits || view.units.length > 0) && <div className="space-y-3 border-t pt-4">
          <h3 className="font-semibold">哪里需要改</h3>
          <label className="block text-sm">指出位置
            <select className="ml-2 max-w-md rounded border bg-background p-1" value={unitId}
              onChange={event => setUnitId(event.target.value)} disabled={busy || !canWrite}>
              <option value="">整份报告或漏了一条</option>
              {staleUnit && <option value={unitId}>原位置已变化，请重新选择</option>}
              {markable.map(unit => <option key={unit.unit_id} value={unit.unit_id}>{readableUnitText(unit.text)}</option>)}
            </select>
          </label>
          <Textarea aria-label="修改意见" placeholder={feedbackExample(markedName)} value={feedbackText}
            disabled={busy || !canWrite} onChange={event => setFeedbackText(event.target.value)} />
          {staleUnit && <p className="text-sm text-destructive">之前选的位置在这次结果里找不到了，意见已保留，请重新选一下位置。</p>}
          <Button variant="outline" disabled={busy || !canWrite || !feedbackText.trim() || staleUnit} onClick={() => void action(addMark)}>记下这处</Button>
          {feedback?.marks?.length ? <div className="space-y-3">
            <h3 className="font-semibold">改动清单</h3>
            {feedback.marks.map(mark => {
              const change = feedback.changes?.find(item => item.mark_id === mark.mark_id);
              return feedback.stale_mark_ids?.includes(mark.mark_id)
                ? <StaleFeedbackItem key={mark.mark_id} mark={mark} units={markable} resultDigest={view.result_digest}
                    skipped={change?.choice === "skip"} disabled={busy || !canWrite}
                    onConfirm={mark => void action(() => updateFeedback({ marks: [mark] }))}
                    onSkip={() => void action(() => updateFeedback({ choices: [{ mark_id: mark.mark_id, choice: "skip" }] }))} />
                : <FeedbackItem key={mark.mark_id} mark={mark} disabled={busy || !canWrite} change={change}
                    baseVersion={revisionBaseVersion ?? undefined} onOpen={onReady => openSelfEdit(mark.mark_id, onReady)}
                    facts={feedback.facts?.[mark.mark_id]} saved={feedback.review_choices?.[mark.mark_id]}
                    onRoute={choice => updateFeedback({ review_choice: { ...choice, mark_id: mark.mark_id } })}
                    runAction={action}
                    onChoice={change => updateFeedback({ choices: [change] })} />;
            })}
          </div> : null}
          {revisionBaseVersion && <>
            {Object.values(feedback?.review_choices || {}).some(choice => choice.route === "materials") && <>
              {ui?.showRevisionReferences !== false && <>
              <label className="block text-sm">补参考资料 <input aria-label="补参考资料" type="file" multiple disabled={busy || !canWrite}
                onChange={event => void action(() => addReference(event.target.files))} /></label>
              <Button variant="outline" disabled={busy || !canWrite} onClick={() => setReferencePicker(true)}>从资料库补充</Button>
              {referenceList}
              {!!(feedback?.reference_delta?.add_file_ids.length || feedback?.reference_delta?.remove_file_ids.length) &&
                <p className="text-sm">本次参考资料改动已保存。</p>}
              </>}
            </>}
            {revisionImpact?.runId === shownRun && revisionImpact?.revision === workspace?.workspace_revision &&
              <p role="status" className="text-sm">{revisionImpact.message}</p>}
            {ui?.retryMarked && Object.values(feedback?.review_choices || {}).some(choice => choice.route === "execution") && !feedback?.changes?.length && !feedback?.reference_delta ?
              <Button disabled={busy || !canWrite || Boolean(feedback?.stale_mark_ids?.length)}
                onClick={() => void action(revise)}>{revisionImpact?.revision === workspace?.workspace_revision ? "确认重跑"
                  : feedback?.marks?.some(mark => mark.unit_id === null) ? "核对全部重跑范围" : "核对标记项重跑范围"}</Button> :
              nothingToRevise ? <div className="space-y-2">
                {currentRun && shownRun === currentRun ? <>
                  <p role="status" className="text-sm">要求不用改。可以用同一份{materialName}再跑一次{submitCurrentReview && reviewRunEligible ? "，或直接交给管理员" : ""}。</p>
                  {!showReviewSummary && <div className="flex flex-wrap gap-2">
                    <Button variant="outline" disabled={repeatDisabled}
                      onClick={() => void action(() => followUp("repeat", true))}>同一份再跑一次</Button>
                    {submitCurrentReview}
                  </div>}
                </> : <p role="status" className="text-sm">要求不用改。这次试跑没有完整做完，可以点上面的“换一份{materialName}”再试。</p>}
              </div> : <>
              <Button disabled={busy || !canWrite || unplacedEdit || (!feedback?.reference_delta && !feedback?.changes?.some(change => change.choice && change.choice !== "skip"))
                || Boolean(feedback?.marks?.some(mark => !feedback.review_choices?.[mark.mark_id] && !feedback.changes?.find(change => change.mark_id === mark.mark_id)?.choice))}
                onClick={() => void action(revise)}>{readback ? "开始试跑新版"
                  : ui?.revisionAction || ui?.showRevisionImpact && revisionImpact?.revision !== workspace?.workspace_revision
                    ? "核对这批改动" : hasSelfEdit(shownRun) ? "查看新版中的改动" : "确认这批改动，再试一次"}</Button>
              {canChangeRunAnswers && <p role="note" className="text-sm text-muted-foreground">
                这次用上次的填写内容试跑，便于对比；要换内容请先点“改一下填写再试”。</p>}
            </>}
            {readback && reservation?.base_run_id === shownRun && <RevisionReadback preview={readback} />}
          </>}
        </div>}
      </Card>}
      {reviewLoop && showReviewSummary && <ReviewSummary loop={reviewLoop} message={reviewMessage}
        checklist={reviewChecklist} submit={submitCurrentReview || undefined}
        disabled={reviewActionsDisabled} repeatDisabled={repeatDisabled}
        onChoose={choice => void action(() => saveRecheckChoice(choice))}
        onRepeat={!released && currentRun && currentVersion ? () => void action(() => followUp("repeat", true)) : undefined} />}
      {step === "check" && currentRun && currentVersion && <>
        <Card className="space-y-4 p-5">
          <h2 className="text-lg font-semibold">最后检查</h2>
          <div className="space-y-2 border-t pt-3">
            <h3 className="font-medium">换第二份{materialName}试一次</h3>
            <div className="flex items-center gap-2">
              <Button variant="outline" disabled={busy || !canWrite} onClick={() => setPicker("secondary")}>{materials.secondary ? "更换第二份" : "选择第二份"}</Button>
              <Button variant="outline" disabled={busy || !canWrite || !materials.secondary} onClick={() => void action(() => followUp("secondary"))}>试跑第二份</Button>
              {materials.secondary && <span>{labels.secondary || `已选第二份${materialName}`}</span>}
            </div>
          </div>
          {!showReviewSummary && <div className="space-y-2 border-t pt-3">
            <Button variant="outline" disabled={busy || !canWrite} onClick={() => void action(() => followUp("repeat"))}>同一份再跑一次</Button>
          </div>}
          {busy && <p role="status">正在处理，请稍候。</p>}
          {followUps.map(attempt => <div key={attempt.run_id} className="flex items-center gap-2 text-sm">
            <span>{attempt.purpose === "secondary" ? `第二份${materialName}` : "同份复跑"} · {attempt.complete ? "已完成" : RUNNING.has(attempt.status) ? "进行中" : "此次未完成"}</span>
            <Button variant="ghost" disabled={busy || !canWrite} onClick={() => { setHistoryRun(attempt.run_id); setStep("result"); }}>查看结果</Button>
          </div>)}
        </Card>
        <Card className="space-y-3 p-5">
          <h2 className="text-lg font-semibold">发布</h2>
          {/* The outcome of handing over or publishing sits beside the buttons that caused it. */}
          {(!showReviewSummary || reviewSent || released) && <p role="status">
            {reviewMessage || workspace?.review_target?.message || "请选择这一版的试跑结果，交给管理员核对。"}
            {reviewSent && !released && "管理员核对通过并发布后，大家就能用到。"}
            {workspace?.current_published && currentAttempt?.skill_id && <Link className="ml-2 text-primary underline"
              href={getSkillPrimaryRunHref(currentAttempt.skill_id)}>去使用</Link>}
          </p>}
          {!released && !reviewSent && workspace?.review_blocked_reason && !followUps.some(attempt => attempt.review_eligible)
            && <p className="text-sm text-warning-fg">{workspace.review_blocked_reason}</p>}
          {unhandled > 0 && <p className="text-sm text-warning-fg">当前版还有 {unhandled} 处标记未处理，可以返回改动清单。</p>}
          <div className="flex flex-wrap gap-2">
            <Button variant="ghost" disabled={busy || !canWrite} onClick={() => { setHistoryRun(currentRun); setStep("result"); }}>返回当前版试跑结果</Button>
            {submitCurrentReview}
            {!released && workspace?.review_loop?.can_review !== false && followUps.filter(attempt => attempt.review_eligible).map(attempt => <Button key={attempt.run_id} variant="outline"
              disabled={busy || !canWrite || reviewSent && workspace?.review_target?.run_id === attempt.run_id}
              onClick={() => void action(() => updateFeedback({ review_run_id: attempt.run_id }))}>
              {attempt.purpose === "secondary" ? "用第二份结果交给管理员" : "用同份复跑结果交给管理员"}
            </Button>)}
            {currentAttempt?.skill_id && <Link href={`/skills/${encodeURIComponent(currentAttempt.skill_id)}?tab=versions`}
              className="self-center text-sm text-primary underline">查看版本记录</Link>}
          </div>
        </Card>
      </>}
      {referencePicker && <EnhancedFilePicker open referenceDocumentsOnly authoringBindableOnly retrievalBinding maxFiles={100}
        excludeFileIds={new Set(referenceIds)} onClose={() => setReferencePicker(false)}
        onConfirm={selection => {
          const added = selection.map(item => item.file.file_id);
          setReferencePicker(false);
          if (step !== "result" || !revisionBaseVersion) setForm(current => ({ ...current, basis_file_ids: [...new Set([...current.basis_file_ids, ...added])] }));
          else void action(() => updateFeedback({ reference_delta: { ...delta, add_file_ids: [...new Set([...delta.add_file_ids, ...added])] } }));
        }} />}
      {Picker && <Picker open={picker !== null} onClose={() => setPicker(null)} draft={draft}
        slot={picker} action={configurationAction}
        onSelect={selection => { if (picker) choose(picker, selection); }} />}
      <ResumeFormsDialog open={resume} onClose={() => setResume(false)}
        onSelect={id => window.location.assign(`/skill-studio/create?${new URLSearchParams({ draft_id: id, returnTo })}`)} />
    </Main>
  </>;
}


function FeedbackItem({ mark, change, disabled, baseVersion, onOpen, onChoice, facts, saved, onRoute, runAction }: {
  mark: WorkspaceMark; change?: WorkspaceChange; disabled: boolean; baseVersion?: string;
  onOpen: (onReady: (targets: WorkspaceEditTarget[]) => void) => void;
  onChoice: (change: WorkspaceChoice) => Promise<void>;
  facts?: WorkspaceMarkFacts;
  saved?: Omit<WorkspaceReviewChoice, "mark_id">;
  onRoute: (choice: Omit<WorkspaceReviewChoice, "mark_id">) => Promise<void>;
  runAction: (task: () => Promise<void>) => Promise<void>;
}) {
  const [targets, setTargets] = useState<WorkspaceEditTarget[]>();
  const [target, setTarget] = useState("");
  const [anchor, setAnchor] = useState("");
  const [operation, setOperation] = useState<WorkspaceEditOperation>("replace");
  const [placement, setPlacement] = useState<"inline" | "line">("line");
  const draftId = `${mark.run_id}:${mark.mark_id}`;
  const [after, setAfter] = useReviewDraft(`${draftId}:edit`, change?.self_text ?? mark.text);
  const [itemLabel, setItemLabel] = useState<string>();
  const own = change?.choice === "self";
  const selectedTarget = targets?.find(item => item.key === target);
  const missing = mark.unit_id === null;
  const canSave = Boolean(baseVersion && selectedTarget && after.trim()
    && (operation === "insert" || selectedTarget.anchors.some(item => item.id === anchor)));

  function showEditor() {
    onOpen(options => {
      setTargets(options);
      setTarget(change?.self_edit?.target || (options.length === 1 ? options[0].key : ""));
      setAnchor(change?.self_edit?.anchor_id || "");
      setOperation(change?.self_edit?.operation || (missing ? "insert" : "replace"));
      setPlacement(change?.self_edit?.placement || "line");
    });
  }

  return <Card className="space-y-2 p-3">
    <p className="font-medium">{mark.text}</p>
    <details open className="space-y-2">
      <summary className="text-sm">这处要怎么处理</summary>
      <ReviewChoice facts={facts} saved={saved} disabled={disabled} missing={missing} draftId={`${draftId}:item`}
        feedbackText={mark.text} onItem={setItemLabel} onSelect={(choice, onSaved) => {
        void runAction(async () => { await onRoute(choice); onSaved(); });
      }} />
    </details>
    {own && <dl className="grid grid-cols-2 gap-2 text-sm">
      {change.self_before && <div><dt>已确认的原句</dt><dd className="whitespace-pre-wrap">{plainText(change.self_before)}</dd></div>}
      <div><dt>已确认的改法</dt><dd className="whitespace-pre-wrap">{change.self_text}</dd></div>
    </dl>}
    {saved?.route === "requirements" && baseVersion && !targets &&
      <Button variant="outline" disabled={disabled} onClick={showEditor}>填写自己的要求</Button>}
    {saved?.route === "requirements" && baseVersion && targets && <div className="space-y-2">
      {targets.length === 1 && <p className="text-sm">修改「{targets[0].label}」</p>}
      {targets.length > 1 && <label className="block text-sm">要补充或修改哪项要求
        <select className="ml-2 rounded border bg-background p-1" value={target} disabled={disabled}
          onChange={event => { setTarget(event.target.value); setAnchor(""); }}>
          <option value="">请选择</option>
          {targets.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select>
      </label>}
      <label className="block text-sm">怎么改
        <select className="ml-2 rounded border bg-background p-1" value={operation} disabled={disabled}
          onChange={event => setOperation(event.target.value as WorkspaceEditOperation)}>
          <option value="replace">替换原句</option>
          <option value="append">在原句后补充</option>
          {missing && <option value="insert">补写漏掉的要求</option>}
        </select>
      </label>
      {operation !== "insert" && selectedTarget && <label className="block text-sm">从工作说明里选一句
        <select className="ml-2 max-w-md rounded border bg-background p-1" value={anchor} disabled={disabled}
          onChange={event => setAnchor(event.target.value)}>
          <option value="">{selectedTarget.anchors.length ? "请选择原句" : "这项要求暂无可选原句"}</option>
          {selectedTarget.anchors.map(item => <option key={item.id} value={item.id}>{readableUnitText(item.text)}</option>)}
        </select>
      </label>}
      {operation === "append" && <label className="block text-sm">补在哪里
        <select className="ml-2 rounded border bg-background p-1" value={placement} disabled={disabled}
          onChange={event => setPlacement(event.target.value as "inline" | "line")}>
          <option value="inline">接在原句末尾</option>
          <option value="line">另起一行</option>
        </select>
      </label>}
      <label className="block text-sm">我想写
        <Textarea value={after} disabled={disabled} onChange={event => setAfter(event.target.value)}
          placeholder={feedbackExample(itemLabel || selectedTarget?.label)} />
      </label>
      <Button variant={own ? "default" : "outline"} disabled={disabled || !canSave}
        onClick={() => void runAction(async () => {
          await onChoice({ mark_id: mark.mark_id, choice: "self", operation, target,
            base_version_id: baseVersion, self_text: after, ...(operation !== "insert" && { anchor_id: anchor }),
            ...(operation === "append" && { placement }) });
          setAfter(after, true);
        })}>按我写的改</Button>
    </div>}
  </Card>;
}

function StaleFeedbackItem({ mark, units, resultDigest, skipped, disabled, onConfirm, onSkip }: {
  mark: WorkspaceMark; units: WorkspaceResultUnit[]; resultDigest: string; skipped: boolean; disabled: boolean;
  onConfirm: (mark: WorkspaceMark) => void; onSkip: () => void;
}) {
  const [unitId, setUnitId] = useState(mark.unit_id ?? "");
  const unit = units.find(item => item.unit_id === unitId);
  return <Card className="space-y-2 p-3">
    <p className="font-medium">{mark.text}</p>
    <p className="text-sm">{skipped ? "已选不采用。" : "这处对应的结果或改动记录有变化，请确认现在的位置。"}</p>
    <label className="block text-sm">重新选择位置
      <select className="ml-2 max-w-md rounded border bg-background p-1" value={unitId} disabled={disabled}
        onChange={event => setUnitId(event.target.value)}>
        {unitId && !unit && <option value={unitId}>原位置已变化，请重新选择</option>}
        <option value="">整份报告或漏写内容</option>
        {units.map(item => <option key={item.unit_id} value={item.unit_id}>{readableUnitText(item.text)}</option>)}
      </select>
    </label>
    <div className="flex gap-2">
      <Button variant="outline" disabled={disabled || Boolean(unitId && !unit)}
        onClick={() => onConfirm({ ...mark, unit_id: unit?.unit_id || null, unit_digest: unit?.unit_digest || resultDigest })}>重新确认位置</Button>
      {!skipped && <Button variant="outline" disabled={disabled} onClick={onSkip}>不采用</Button>}
    </div>
  </Card>;
}
