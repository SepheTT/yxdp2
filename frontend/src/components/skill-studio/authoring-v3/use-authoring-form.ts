"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError, createAuthoringForm, generateAuthoringForm, getAuthoringForm, reopenAuthoringForm, prepareAuthoringForm, updateAuthoringForm } from "@/lib/api";
import type { AuthoringFormApplyResult, AuthoringFormDraft, AbilityAuthoringFormInput, AuthoringFormInput, AuthoringFormPrepared, PrepareAuthoringFormRequest } from "@/lib/api";
import { emptyForm } from "./form-content";
import { emptyWorkflowForm } from "./workflow-cards/workflow-form-model";

// Compare content, including the defaults parse_form adds; JSON key order is not an edit.
// Raw text and array order remain exact. Never adopt a save response over newer local text.
function same(a: AuthoringFormInput, b: AuthoringFormInput) {
  function normalized(form: AuthoringFormInput) {
    return form.mode === 'workflow' ? { ...form, cards: { ...form.cards,
      start_fields: form.cards.start_fields.map(f => ({ ...f, options: f.options || [] })),
      steps: form.cards.steps.map(s => ({ ...s, inputs: Object.fromEntries(Object.entries(s.inputs).map(([key, binding]) => [key, { ...binding, transform: binding.transform ?? null }])) })),
    } } : { ...form, mode: 'ability', asset_operations: (form.asset_operations || []).map(o => ({...o, file_id: o.file_id ?? null, target_ref: o.target_ref ?? null, before_sha256: o.before_sha256 ?? null, confirmed: o.confirmed ?? false})), processing: form.processing || 'material', record_variant: form.record_variant || 'general_record_check' };
  }
  function ordered(value: unknown): unknown {
    if (Array.isArray(value)) return value.map(ordered);
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)).map(([key, item]) => [key, ordered(item)]));
    return value;
  }
  return JSON.stringify(ordered(normalized(a))) === JSON.stringify(ordered(normalized(b)));
}
function isAbility(form: AuthoringFormInput): form is AbilityAuthoringFormInput { return form.mode !== "workflow"; }

/** A first workflow form opened from an ability form starts from the words the author already wrote there. */
function workflowFrom(previous: AuthoringFormInput) {
  const text = isAbility(previous)
    ? [previous.purpose, previous.input, previous.checks, previous.steps, previous.output, previous.basis, previous.notes]
      .map(part => (part || '').trim()).filter(Boolean).join('\n\n')
    : '';
  return text ? { ...emptyWorkflowForm(), purpose: text } : emptyWorkflowForm();
}
export function formError(error: unknown) {
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return "无法读取填写内容或当前服务尚未提供填写页接口，请确认链接和服务版本。原文仍保留在本页。";
    if (error.status === 410) return "生成准备已过期，请重新核对；已保存的原稿仍保留。";
    if (error.status === 403) return "你目前没有执行这项操作的权限。原文仍保留在本页。";
    const code = error.error_code || error.detail || error.message;
    const messages: Record<string, string> = {
      content_release_managed: "该能力由内容发布管理，请在来源环境修改后重新发布。",
      form_version_source_unavailable: "无法还原该版本的填写原稿，请返回能力详情核对版本。",
      form_preserved_body_required: "请填写正文。",
      form_preserved_assets_unsupported: "这个技能导入时只有正文、没有附件，沿用原设置时不能添加附件；请移除附件后重新核对。",
      form_preserved_unavailable: "暂时读不到原版本的设置，不能在表单里修改；请稍后重试，仍不行请联系管理员。",
      form_platform_issues: "平台目前做不到的要求还未解决，请重新核对并按提示修改后生成。原文仍保留在本页。",
      candidate_invalid: "生成的草稿没有通过平台检查，未保存为新版本。请重新核对后再生成；仍失败请联系管理员查看服务日志。原文仍保留在本页。",
      form_platform_check_unavailable: "暂时无法核对平台是否支持这些要求，请稍后重新核对再生成。",
      batch_flow_out_of_scope: "目前支持一套只读技能逐份或逐行处理，再汇总。多技能串联、发消息、写回、跨对象关联和复杂分支需要另外安排。",
      batch_flow_confirm_single_required: "请先选定已发布的单份技能版本，并确认这三步工作。",
      batch_flow_grouping_required: "请确认每行一份，还是同一编号的多行合成一份。",
      batch_flow_summary_required: "请写下最后要怎样汇总。",
      batch_flow_report_contract_required: "这个技能还没有可汇总的结果栏目，请先在单份技能里确认结果样子。",
      batch_flow_extra_inputs_unsupported: "这个技能还需要额外输入，目前的逐份流程无法完整传入。请先调整单份技能。",
      batch_flow_published_readonly_required: "只能选已正式发布、没有外部写入的单份技能。",
      batch_flow_owner_required: "只能试跑或发布你自己的个人只读批量流程。",
      batch_flow_author_required: "需要有效的作者账号才能试跑或发布批量流程。",
      form_prepare_required: "请先核对当前填写内容，再生成草稿。",
      form_review_required: "检查项核对已失效，请重新核对后生成。",
      form_catalog_changed: "平台可用操作已变化，请重新核对填写内容后生成。",
      form_revision_conflict: "原流程的保存内容已变化，不能自动回填。新能力仍保留，请回原流程核对。",
      workflow_return_step_changed: "原流程的这一步已修改，不能自动回填。新能力仍已保存，请回流程核对后选择。",
      workflow_return_parent_changed: "原流程已修改，不能自动回填。新能力仍已保存，请回流程核对后选择。",
      workflow_return_version_unrelated: "这个版本不属于本次新建能力，请回原流程重新核对。",
      workflow_return_conflict: "返回记录已变化，请重新读取原流程；新能力仍已保存。",
      workflow_skill_unavailable: "能力尚未发布或当前不能用于流程，请发布后再返回。",
      form_source_changed: "填写内容或文件已变化，请重新生成并试跑。",
      form_preview_mismatch: "这次试跑与当前草稿版本不一致，请重新试跑。",
      UNSUPPORTED_EXTENSION: "这种文件类型暂不支持，请使用常见文档或 .py、.sh、.js、.mjs 文字脚本。",
      AUTHORING_UPLOAD_USER_SCOPE_REQUIRED: "随附文件需要保存在个人文件库，请重新选择上传位置。",
      form_duplicate_asset_path: "文件落点重名，或使用说明超过一份。请调整文件用途或移除重复文件后重试。",
      form_asset_name_invalid: "文件名称不能用于目录，请改用普通文件名后重新上传。",
      form_script_extension_invalid: "这种脚本文件类型暂不支持，请使用平台支持的文字脚本。",
      asset_delete_confirmation_required: "已移除的随附文件仍在上一版能力目录中，请在下方确认从新版本删除，再重新核对。",
      asset_replace_required: "同名文件不能自动覆盖，请选择原目录文件并明确替换。",
      asset_operation_target_hash_invalid: "文件目标或旧内容已变化，请重新核对；本页修改仍保留。",
      asset_upload_drift: "文件内容已变化，请重新核对和试跑。",
      asset_file_not_accessible: "所选文件已归档或无权读取，请重新选择。",
      asset_path_collision: "文件落点重名，请显式替换原文件。",
      asset_upload_text_required: "脚本和使用说明需要严格 UTF-8 文本。",
      asset_role_change_requires_explicit_operation: "更改文件用途需要先确认删除原落点，再添加到新落点。",
      form_asset_unavailable: "无法读取随附文件，请检查文件是否仍可用。",
      form_file_not_accessible: "所选文件当前无法访问，请移除或重新选择。",
      resource_not_ready: "所选依据资料尚未准备好，请稍后重试或重新选择。",
      bundle_file_too_large: "某份文本文件过大，请减小文件后重试。",
      bundle_too_large: "随附文本总量过大，请减少文件后重试。",
      form_basis_not_reference: "所选依据资料不是已分类的正式参考资料，请在资料库核对文档类型后重新选择。",
      resource_not_accessible: "所选依据资料不存在、已归档或当前账号无权绑定，请移除后重新选择。",
      resource_binding_invalid: "所选依据资料当前不能绑定，请移除后重新选择。",
      resource_access_denied: "所选资料当前账号无权使用，请移除后重新选择。",
      resource_change_requires_new_object: "当前运行方式还不能在这个入口更换资料，请保留原资料。",
      reference_change_runtime_unsupported: "这个技能的运行方式还不能试跑草稿新资料，请保留原资料。",
      reference_source_changed_regenerate_required: "草稿已变化，请重新生成并用当前资料试跑。",
      reference_published_baseline_changed: "正式版本或资料已变化，请保留草稿原文，从当前已发布版重新核对资料。",
      reference_file_mapping_unavailable: "正式依据中有资料缺少文件映射，请先在资料库补齐，不能将它自动当作删除。",
      reference_basis_malformed: "候选资料快照不完整，请重新生成并试跑。",
      basis_bound_with_other_role: "所选资料已作为样例或其他用途绑定，不能直接转为依据，请先核对资料用途。",
      form_previous_generation_pending: "上一次生成还没有结束，请稍后刷新页面再核对。",
      form_check_selection_invalid: "检查项范围的设置已失效，请重新核对检查项后再试。",
      form_table_checks_required: "表格逐行处理需要先整理并核对逐项检查清单。",
      form_catalog_unavailable: "暂时无法核对平台能力，请稍后重试。",
      form_mode_change_requires_new_form: "已生成过版本的填写内容不能切换能力/流程，请新建一份。",
      form_archived: "这份填写内容已归档，不能再修改。",
      form_describe_text_empty: "请先用几句话说说你要做什么，再点“帮我整理成表单”。",
      form_describe_text_too_large: "这段描述太长，没法一次整理。请先写主要要求再整理，或直接填表。原文仍保留在本页。",
      form_text_invalid_character: "描述里有无法保存的特殊字符，请删除后重试。原文仍保留在本页。",
      route_unavailable: "生成所需的模型当前不可用，请联系管理员检查模型配置后重试。",
      authoring_model_unqualified: "生成所需的模型未通过平台核验，请联系管理员检查模型配置后重试。",
      authoring_route_changed: "生成所用的模型配置刚刚变化，请重新核对后生成。",
      apply_in_progress: "这份草稿正在生成中，请稍后刷新页面查看结果。",
      base_version_conflict: "原能力版本已变化，请刷新页面后重新核对。",
      draft_store_unavailable: "草稿服务暂时不可用，请稍后重试。",
      asset_add_invalid: "要添加的文件已不在随附文件中，请重新选择后核对。",
      asset_replace_invalid: "用于替换的文件已不在随附文件中，请重新选择后核对。",
      asset_delete_selection_conflict: "要删除的文件仍在随附文件中，请先移除它再确认删除。",
      asset_operation_replay_conflict: "文件操作记录与上次生成不一致，请刷新页面后重新核对。",
      asset_upload_name_invalid: "文件名称不能用于目录，请改用普通文件名后重新上传。",
      asset_script_extension_invalid: "这种脚本文件类型暂不支持，请使用平台支持的文字脚本。",
      asset_source_drift: "文件内容已变化，请重新核对和试跑。",
      asset_source_unreadable: "随附文件无法读取，请检查文件是否仍可用，或重新上传。",
      asset_file_count_exceeded: "随附文件数量超过上限，请减少文件后重试。",
      asset_single_file_exceeded: "某个随附文件超过大小上限，请减小文件后重试。",
      asset_total_bytes_exceeded: "随附文件总大小超过上限，请减少文件后重试。",
      asset_text_file_count_exceeded: "随附文本文件数量超过上限，请减少文件后重试。",
      asset_text_total_exceeded: "随附文本总量过大，请减少文件后重试。",
    };
    if (messages[code]) return messages[code];
    // Server-written explanations (e.g. which basis file cannot be bound) are
    // shown as they are; anything else surfaces only as a reason code.
    const reason = readableReason(error.raw_detail);
    if (reason) return `${reason}${/[。！？]$/.test(reason) ? "" : "。"}原文仍保留在本页。`;
    if ([400, 409, 422].includes(error.status) && /^[a-zA-Z][a-zA-Z0-9_]*$/.test(code)) return `操作未通过服务器检查（原因码：${code}）。请核对填写内容和所选文件后重试；仍无法解决请把原因码告诉管理员。原文仍保留在本页。`;
    if (error.status === 422) return "填写内容或所选文件未通过检查，请核对文本长度、文件数量和资料权限后重试。原文仍保留在本页。";
  }
  return "操作未完成，原文仍保留在本页，请稍后重试。";
}
/** A short, single-line Chinese explanation written by the server; never a stack or raw exception text. */
function readableReason(detail: unknown) {
  const text = typeof detail === "string" ? detail : detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string" ? (detail as { message: string }).message : "";
  const value = text.trim();
  return value && value.length <= 200 && /[\u3400-\u9fff]/.test(value) && !/[\r\n]|Traceback|File "/.test(value) ? value : "";
}
export type PendingAssetDelete = { asset_ref: string; path: string; sha256: string };
/** Exact directory files the server still needs a confirmed delete for. */
function pendingAssetDeletes(error: unknown): PendingAssetDelete[] {
  if (!(error instanceof ApiRequestError) || error.error_code !== "asset_delete_confirmation_required") return [];
  const files = (error.raw_detail as { files?: unknown } | null)?.files;
  return Array.isArray(files) ? files.filter((f): f is PendingAssetDelete => !!f && typeof f.asset_ref === "string"
    && typeof f.path === "string" && typeof f.sha256 === "string") : [];
}

export function useAuthoringForm() {
  const [form, setForm] = useState<AuthoringFormInput>({ ...emptyForm });
  const [draft, setDraft] = useState<AuthoringFormDraft | null>(null);
  const [prepared, setPrepared] = useState<AuthoringFormPrepared | null>(null);
  const preparedState = prepared;
  const [generationAttempt, setGenerationAttempt] = useState(0);
  const [generated, setGenerated] = useState<AuthoringFormApplyResult | null>(null);
  const [generationStale, setGenerationStale] = useState(false);
  const [previewRunId, setPreviewRunId] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const reviewedState = reviewed;
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadFailedId, setLoadFailedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [pendingDeletes, setPendingDeletes] = useState<PendingAssetDelete[]>([]);
  const current = useRef(form);
  const saved = useRef<AuthoringFormDraft | null>(null);
  const operation = useRef(false);
  const requestId = useRef<string>();
  const reopenRequestId = useRef<string>();
  const epoch = useRef(0);
  const initialized = useRef(false);
  type Slot = { form: AuthoringFormInput; saved: AuthoringFormDraft | null; requestId?: string };
  const slots = useRef<Partial<Record<'ability' | 'workflow', Slot>>>({});
  const dirty = draft ? !same(form, draft.form) : !same(form, form.mode === 'workflow' ? emptyWorkflowForm() : emptyForm);

  const change = useCallback((next: AuthoringFormInput) => {
    current.current = next; epoch.current += 1;
    setForm(next); setPreviewRunId(null); setGenerationStale(true); setPrepared(null); setReviewed(false); setError(null); setPendingDeletes([]);
  }, []);

  const receiveSaved = useCallback((next: AuthoringFormDraft) => {
    current.current = next.form; saved.current = next; epoch.current += 1;
    setForm(next.form); setDraft(next);
    setPrepared(next.generation?.source_revision === next.revision ? next.generation : null);
    setGenerated(next.generation?.source_revision === next.revision ? next.generation?.apply_result || next.last_applied_generation?.apply_result || null : next.last_applied_generation?.apply_result || null);
    setGenerationAttempt(value => value + 1);
    setGenerationStale(!!next.recovery_reason || (!!next.last_applied_generation && next.last_applied_generation.source_revision !== next.revision));
    setPreviewRunId(next.generation?.preview_run_id || null);
    setReviewed(false); setConflict(false); setError(null); setLoadFailedId(null); setPendingDeletes([]);
  }, []);

  const load = useCallback(async (id: string) => {
    if (operation.current) return;
    operation.current = true; setLoading(true); setError(null); setPendingDeletes([]);
    try {
      const params = new URL(window.location.href).searchParams;
      reopenRequestId.current ||= crypto.randomUUID();
      const next = id === 'version'
        ? await reopenAuthoringForm({ skill_id: params.get('skill_id') || '', version_id: params.get('version_id') || '', create_request_id: reopenRequestId.current })
        : await getAuthoringForm(id);
      receiveSaved(next);
      if (next.recovery_reason) setError("保存的文件准备已失效，原稿仍保留；请重新核对文件并试跑。");
      const url = new URL(window.location.href); url.searchParams.set("draft_id", next.form_draft_id);
      url.searchParams.delete('skill_id'); url.searchParams.delete('version_id');
      window.history.replaceState(window.history.state, "", url);
      setLoadFailedId(null);
    } catch (err) { setError(formError(err)); setLoadFailedId(id); }
    finally { operation.current = false; setLoading(false); }
  }, [receiveSaved]);

  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    const params = new URL(window.location.href).searchParams;
    if (params.get('skill_id') && params.get('version_id')) void load('version');
    else if (params.get('draft_id')) void load(params.get('draft_id')!);
    else if (params.get('mode') === 'workflow') {
      const initial = emptyWorkflowForm();
      current.current = initial; setForm(initial);
    }
  }, [load]);

  const failed = useCallback((err: unknown) => {
    if (err instanceof ApiRequestError && err.status === 409 && (err.error_code || err.detail) === "form_revision_conflict") {
      setConflict(true); setError("服务器中的这份填写内容已变化。请保留本页原文，或选择重新加载服务器内容。");
    } else {
      if (err instanceof ApiRequestError && (err.status === 410 || ['form_prepare_required', 'form_review_required', 'form_catalog_changed', 'form_source_changed'].includes(err.error_code || err.detail || ''))) {
        setPrepared(null); setReviewed(false); setGenerationStale(true);
      }
      setPendingDeletes(pendingAssetDeletes(err));
      setError(formError(err));
    }
  }, []);

  // Never apply a late response to the text edited while the request was running.
  const saveSnapshot = useCallback(async (snapshot: AuthoringFormInput) => {
    if (saved.current && same(snapshot, saved.current.form)) return saved.current;
    requestId.current ||= crypto.randomUUID();
    const next = saved.current
      ? await updateAuthoringForm(saved.current.form_draft_id, { expected_revision: saved.current.revision, form: snapshot })
      : await createAuthoringForm({ create_request_id: requestId.current, form: snapshot });
    saved.current = next; setDraft(next);
    const url = new URL(window.location.href); url.searchParams.set("draft_id", next.form_draft_id);
    window.history.replaceState(window.history.state, "", url);
    return next;
  }, []);

  const save = useCallback(async () => {
    if (operation.current || conflict || loadFailedId) return;
    operation.current = true; setBusy(true); setError(null);
    try { return await saveSnapshot(current.current); }
    catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, loadFailedId, failed, saveSnapshot]);

  const prepare = useCallback(async (options: Omit<PrepareAuthoringFormRequest, "expected_revision"> = {}) => {
    if (operation.current || conflict || loadFailedId) return;
    operation.current = true; setBusy(true); setError(null); setPendingDeletes([]); setReviewed(false); setPrepared(null); setGenerationStale(true);
    const sourceEpoch = epoch.current;
    try {
      const next = await saveSnapshot(current.current);
      // A new edit while saving must not trigger preparation of the old input.
      if (sourceEpoch !== epoch.current) return;
      const result = await prepareAuthoringForm(next.form_draft_id, { ...options, expected_revision: next.revision });
      if (sourceEpoch === epoch.current && result.source_revision === next.revision) { setPrepared(result); return result; }
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, loadFailedId, failed, saveSnapshot]);

  // `using` lets a caller generate from what it just prepared (and confirmed) in the same click.
  const generate = useCallback(async (using?: { prepared: AuthoringFormPrepared; reviewed: boolean }) => {
    const prepared = using?.prepared ?? preparedState, reviewed = using?.reviewed ?? reviewedState;
    if (operation.current || conflict || loadFailedId || !prepared?.prepared_hash || !prepared.checks_review_hash
        || (prepared.checks_status !== "empty" && !reviewed) || prepared.issues.length) return;
    operation.current = true; setBusy(true); setError(null);
    const sourceEpoch = epoch.current;
    try {
      const next = await saveSnapshot(current.current);
      if (sourceEpoch !== epoch.current || next.revision !== prepared.source_revision) return;
      const result = await generateAuthoringForm(next.form_draft_id, {
        expected_revision: next.revision, prepared_hash: prepared.prepared_hash,
        checks_review_hash: prepared.checks_review_hash,
        review_mode: prepared.checks_status === "failed" ? "raw_only" : "organized",
      });
      if (sourceEpoch === epoch.current) {
        setGenerated(result); setGenerationAttempt(value => value + 1); setGenerationStale(false); setPreviewRunId(null);
        // Same draft the server now returns: this generation is both the current and the
        // newest applied one, so file removals/replacements target what it just wrote.
        const generation = { ...prepared, apply_result: result };
        saved.current = { ...next, state: "applied", generation, last_applied_generation: generation }; setDraft(saved.current);
        return result;
      }
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, loadFailedId, preparedState, reviewedState, failed, saveSnapshot]);

  const switchMode = useCallback(async (mode: 'ability' | 'workflow') => {
    if (operation.current || conflict || loadFailedId || (current.current.mode || 'ability') === mode) return;
    operation.current = true; setBusy(true); setError(null); setPendingDeletes([]);
    const sourceEpoch = epoch.current;
    try {
      const previous = current.current;
      const next = await saveSnapshot(previous);
      if (sourceEpoch !== epoch.current) return;
      slots.current[previous.mode === 'workflow' ? 'workflow' : 'ability'] = { form: previous, saved: next, requestId: requestId.current };
      const slot = slots.current[mode] || { form: mode === 'workflow' ? workflowFrom(previous) : { ...emptyForm }, saved: null };
      saved.current = slot.saved; requestId.current = slot.requestId; current.current = slot.form; epoch.current += 1;
      setForm(slot.form); setDraft(slot.saved);
      const generation = slot.saved?.generation?.source_revision === slot.saved?.revision ? slot.saved?.generation : null;
      setPrepared(generation || null); setReviewed(false); setGenerated(generation?.apply_result || null); setPreviewRunId(generation?.preview_run_id || null); setGenerationStale(false);
      const url = new URL(window.location.href);
      if (slot.saved) url.searchParams.set('draft_id', slot.saved.form_draft_id); else url.searchParams.delete('draft_id');
      window.history.replaceState(window.history.state, '', url);
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, loadFailedId, saveSnapshot, failed]);

  const recordPreview = useCallback(async (runId: string) => {
    const next = saved.current;
    if (!next || !isAbility(next.form) || !same(next.form, current.current)) return;
    const sourceEpoch = epoch.current;
    const updated = await updateAuthoringForm(next.form_draft_id, {
      expected_revision: next.revision, form: next.form, preview_run_id: runId,
    });
    if (sourceEpoch === epoch.current) { saved.current = updated; setDraft(updated); setPreviewRunId(runId); }
  }, []);

  useEffect(() => {
    if (!dirty || busy || loading || error || conflict) return;
    const timer = setTimeout(() => void save(), 1500);
    return () => clearTimeout(timer);
  }, [form, dirty, busy, loading, error, conflict, save]);

  useAuthoringLeaveGuard(dirty);

  return { form, draft, prepared, reviewed, setReviewed, generated, generationAttempt, generationStale, previewRunId, generate, recordPreview, change, switchMode, dirty, busy, loading, loadFailedId, error, conflict, pendingDeletes, load, receiveSaved, save, prepare };
}

export function useAuthoringLeaveGuard(dirty: boolean) {
  // Native close/reload, internal links, the shared header task button and Back.
  useEffect(() => {
    if (!dirty) return;
    const message = "还有未保存的填写内容，离开会丢失这些修改。确定离开？";
    const before = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    const click = (event: MouseEvent) => {
      const link = (event.target as Element)?.closest?.("a[href]") as HTMLAnchorElement | null;
      const taskButton = (event.target as Element)?.closest?.('button[aria-label="新建任务"]');
      if (!link && !taskButton) return;
      if (link && (link.target === "_blank" || link.hasAttribute("download") || link.href === window.location.href || event.ctrlKey || event.metaKey)) return;
      if (!window.confirm(message)) { event.preventDefault(); event.stopImmediatePropagation(); }
    };
    let returning = false;
    const back = (event: PopStateEvent) => {
      if (returning) { returning = false; event.stopImmediatePropagation(); return; }
      if (!window.confirm(message)) { returning = true; event.stopImmediatePropagation(); window.history.go(1); }
    };
    window.addEventListener("beforeunload", before);
    document.addEventListener("click", click, true);
    window.addEventListener("popstate", back, true);
    return () => {
      window.removeEventListener("beforeunload", before);
      document.removeEventListener("click", click, true);
      window.removeEventListener("popstate", back, true);
    };
  }, [dirty]);

}
