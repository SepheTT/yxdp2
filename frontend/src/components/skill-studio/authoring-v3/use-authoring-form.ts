"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError, createAuthoringForm, generateAuthoringForm, getAuthoringForm, prepareAuthoringForm, updateAuthoringForm } from "@/lib/api";
import type { AuthoringFormApplyResult, AuthoringFormDraft, AbilityAuthoringFormInput, AuthoringFormInput, AuthoringFormPrepared, PrepareAuthoringFormRequest } from "@/lib/api";
import { emptyForm } from "./form-content";

// Compare by content: the server returns the normalized form (with `mode: "ability"` and its own key
// order), so a byte-wise JSON comparison would report a change forever and autosave in a loop.
function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.keys(value as Record<string, unknown>).sort().map(key => [key, canonical((value as Record<string, unknown>)[key])]));
  }
  return value;
}
function same(a: AbilityAuthoringFormInput, b: AbilityAuthoringFormInput) {
  return JSON.stringify(canonical({ ...a, mode: a.mode ?? "ability" })) === JSON.stringify(canonical({ ...b, mode: b.mode ?? "ability" }));
}
// This page edits ability forms only; workflow drafts are opened by the workflow editor.
function isAbility(form: AuthoringFormInput): form is AbilityAuthoringFormInput { return form.mode !== "workflow"; }
export function formError(error: unknown) {
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return "无法读取填写内容或当前服务尚未提供填写页接口，请确认链接和服务版本。原文仍保留在本页。";
    if (error.status === 403) return "你目前没有执行这项操作的权限。原文仍保留在本页。";
    const code = error.error_code || error.detail || error.message;
    const messages: Record<string, string> = {
      form_prepare_required: "请先核对当前填写内容，再生成草稿。",
      form_review_required: "检查项核对已失效，请重新核对后生成。",
      form_catalog_changed: "平台可用操作已变化，请重新核对填写内容后生成。",
      form_source_changed: "填写内容或文件已变化，请重新生成并试跑。",
      form_preview_mismatch: "这次试跑与当前草稿版本不一致，请重新试跑。",
      UNSUPPORTED_EXTENSION: "这种文件类型暂不支持，请使用常见文档或 .py、.sh、.js、.mjs 文字脚本。",
      AUTHORING_UPLOAD_USER_SCOPE_REQUIRED: "随附文件需要保存在个人文件库，请重新选择上传位置。",
      form_duplicate_asset_path: "文件落点重名，或使用说明超过一份。请调整文件用途或移除重复文件后重试。",
      form_asset_name_invalid: "文件名称不能用于目录，请改用普通文件名后重新上传。",
      form_script_extension_invalid: "这种脚本文件类型暂不支持，请使用平台支持的文字脚本。",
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
  const [form, setForm] = useState<AbilityAuthoringFormInput>({ ...emptyForm });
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
  const epoch = useRef(0);
  const initialized = useRef(false);
  const dirty = draft ? !(isAbility(draft.form) && same(form, draft.form)) : !same(form, emptyForm);

  const change = useCallback((next: AbilityAuthoringFormInput) => {
    current.current = next; epoch.current += 1;
    setForm(next); setGenerationStale(true); setPrepared(null); setReviewed(false); setError(null);
  }, []);

  const load = useCallback(async (id: string) => {
    if (operation.current) return;
    operation.current = true; setLoading(true); setError(null);
    try {
      const next = await getAuthoringForm(id);
      if (!isAbility(next.form)) { setError("这份草稿是流程，请在流程编辑中打开。"); setLoadFailedId(id); return; }
      current.current = next.form; saved.current = next; epoch.current += 1;
      setForm(next.form); setDraft(next);
      setPrepared(next.generation?.source_revision === next.revision ? next.generation : null);
      setGenerated(next.generation?.apply_result || null); setGenerationAttempt(value => value + 1); setGenerationStale(false);
      setPreviewRunId(next.generation?.preview_run_id || null);
      setReviewed(false); setConflict(false);
      const url = new URL(window.location.href); url.searchParams.set("draft_id", id);
      window.history.replaceState(window.history.state, "", url);
      setLoadFailedId(null);
    } catch (err) { setError(formError(err)); setLoadFailedId(id); }
    finally { operation.current = false; setLoading(false); }
  }, []);

  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    const id = new URL(window.location.href).searchParams.get("draft_id");
    if (id) void load(id);
  }, [load]);

  const failed = useCallback((err: unknown) => {
    if (err instanceof ApiRequestError && err.status === 409 && (err.error_code || err.detail) === "form_revision_conflict") {
      setConflict(true); setError("服务器中的这份填写内容已变化。请保留本页原文，或选择重新加载服务器内容。");
    } else setError(formError(err));
  }, []);

  // Never apply a late response to the text edited while the request was running.
  const saveSnapshot = useCallback(async (snapshot: AbilityAuthoringFormInput) => {
    if (saved.current && isAbility(saved.current.form) && same(snapshot, saved.current.form)) return saved.current;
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
    try { await saveSnapshot(current.current); }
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
      }
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, loadFailedId, prepared, reviewed, failed, saveSnapshot]);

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

  return { form, draft, prepared, reviewed, setReviewed, generated, generationAttempt, generationStale, previewRunId, generate, recordPreview, change, dirty, busy, loading, loadFailedId, error, conflict, load, save, prepare };
}
