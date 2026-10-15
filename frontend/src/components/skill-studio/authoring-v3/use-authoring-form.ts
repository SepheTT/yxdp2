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
export function formError(error: unknown) {
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return "无法读取填写内容或当前服务尚未提供填写页接口，请确认链接和服务版本。原文仍保留在本页。";
    if (error.status === 410) return "生成准备已过期，请重新核对；已保存的原稿仍保留。";
    if (error.status === 403) return "你目前没有执行这项操作的权限。原文仍保留在本页。";
    const code = error.error_code || error.detail || error.message;
    const messages: Record<string, string> = {
      content_release_managed: "该能力由内容发布管理，请在来源环境修改后重新发布。",
      form_version_source_unavailable: "无法还原该版本的填写原稿，请返回能力详情核对版本。",
      form_platform_issues: "平台目前做不到的要求还未解决，请重新核对并按提示修改后生成。原文仍保留在本页。",
      candidate_invalid: "生成的草稿没有通过平台检查，未保存为新版本。请重新核对后再生成；仍失败请联系管理员查看服务日志。原文仍保留在本页。",
      form_platform_check_unavailable: "暂时无法核对平台是否支持这些要求，请稍后重新核对再生成。",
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
      asset_delete_confirmation_required: "请在文件清单确认要删除的精确文件，然后重新核对。",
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
    };
    if (messages[code]) return messages[code];
    if (error.status === 422) return "填写内容或所选文件未通过检查，请核对文本长度、文件数量和资料权限后重试。原文仍保留在本页。";
  }
  return "操作未完成，原文仍保留在本页，请稍后重试。";
}

export function useAuthoringForm() {
  const [form, setForm] = useState<AuthoringFormInput>({ ...emptyForm });
  const [draft, setDraft] = useState<AuthoringFormDraft | null>(null);
  const [prepared, setPrepared] = useState<AuthoringFormPrepared | null>(null);
  const [generationAttempt, setGenerationAttempt] = useState(0);
  const [generated, setGenerated] = useState<AuthoringFormApplyResult | null>(null);
  const [generationStale, setGenerationStale] = useState(false);
  const [previewRunId, setPreviewRunId] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadFailedId, setLoadFailedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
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
    setForm(next); setPreviewRunId(null); setGenerationStale(true); setPrepared(null); setReviewed(false); setError(null);
  }, []);

  const load = useCallback(async (id: string) => {
    if (operation.current) return;
    operation.current = true; setLoading(true); setError(null);
    try {
      const params = new URL(window.location.href).searchParams;
      reopenRequestId.current ||= crypto.randomUUID();
      const next = id === 'version'
        ? await reopenAuthoringForm({ skill_id: params.get('skill_id') || '', version_id: params.get('version_id') || '', create_request_id: reopenRequestId.current })
        : await getAuthoringForm(id);
      current.current = next.form; saved.current = next; epoch.current += 1;
      setForm(next.form); setDraft(next);
      setPrepared(next.generation?.source_revision === next.revision ? next.generation : null);
      setGenerated(next.generation?.source_revision === next.revision ? next.generation?.apply_result || next.last_applied_generation?.apply_result || null : next.last_applied_generation?.apply_result || null); setGenerationAttempt(value => value + 1); setGenerationStale(!!next.recovery_reason || (!!next.last_applied_generation && next.last_applied_generation.source_revision !== next.revision));
      setPreviewRunId(next.generation?.preview_run_id || null);
      setReviewed(false); setConflict(false);
      if (next.recovery_reason) setError("保存的文件准备已失效，原稿仍保留；请重新核对文件并试跑。");
      const url = new URL(window.location.href); url.searchParams.set("draft_id", next.form_draft_id);
      url.searchParams.delete('skill_id'); url.searchParams.delete('version_id');
      window.history.replaceState(window.history.state, "", url);
      setLoadFailedId(null);
    } catch (err) { setError(formError(err)); setLoadFailedId(id); }
    finally { operation.current = false; setLoading(false); }
  }, []);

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
    operation.current = true; setBusy(true); setError(null); setReviewed(false); setPrepared(null); setGenerationStale(true);
    const sourceEpoch = epoch.current;
    try {
      const next = await saveSnapshot(current.current);
      // A new edit while saving must not trigger preparation of the old input.
      if (sourceEpoch !== epoch.current) return;
      const result = await prepareAuthoringForm(next.form_draft_id, { ...options, expected_revision: next.revision });
      if (sourceEpoch === epoch.current && result.source_revision === next.revision) setPrepared(result);
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, loadFailedId, failed, saveSnapshot]);

  const generate = useCallback(async () => {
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
        saved.current = { ...next, generation: { ...prepared, apply_result: result } }; setDraft(saved.current);
        return result;
      }
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, loadFailedId, prepared, reviewed, failed, saveSnapshot]);

  const switchMode = useCallback(async (mode: 'ability' | 'workflow') => {
    if (operation.current || conflict || loadFailedId || (current.current.mode || 'ability') === mode) return;
    operation.current = true; setBusy(true); setError(null);
    const sourceEpoch = epoch.current;
    try {
      const previous = current.current;
      const next = await saveSnapshot(previous);
      if (sourceEpoch !== epoch.current) return;
      slots.current[previous.mode === 'workflow' ? 'workflow' : 'ability'] = { form: previous, saved: next, requestId: requestId.current };
      const slot = slots.current[mode] || { form: mode === 'workflow' ? emptyWorkflowForm() : { ...emptyForm }, saved: null };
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

  return { form, draft, prepared, reviewed, setReviewed, generated, generationAttempt, generationStale, previewRunId, generate, recordPreview, change, switchMode, dirty, busy, loading, loadFailedId, error, conflict, load, save, prepare };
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
