"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { EncounterTrialReview } from "@/components/skills/EncounterTrialReview";
import { RecordBatchDraft } from "@/components/skills/RecordBatchDraft";
import { PublishControls } from "./PublishControls";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import TestRunner from "@/components/skill-editor/TestRunner";
import { EncounterSelector, type EncounterInput } from "@/components/skill-run/EncounterSelector";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { cancelSavedVersionPreview, downloadLibraryFile, getLibraryFileTextPreview,
  getSavedVersionPreview, listSkillVersions, getTrialConditions, type TrialConditions,
  uploadChatFiles, type AuthoringFormApplyResult, type AbilityAuthoringFormInput, type LibraryFile, type SavedVersionPreviewDetail } from "@/lib/api";
import { GeneralInputFields, decisionUserFields, type GeneralValues } from "@/components/skill-run/GeneralInputFields";
import {serviceInterrupted,interruptionMessage} from "@/lib/run-interruption";
import { isPartialWritingCompletion } from "@/lib/check-result-completion";
import { TrialResult, trialResultAnchor, type TrialReadback } from "./TrialResult";

export function trialMatches(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult) {
  return !!detail && detail.skill_id === version.skill_id && detail.skill_version_id === version.version_id
    && detail.run_purpose === "studio_eval";
}
export function trialCanPublish(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult) {
  return trialMatches(detail, version) && detail?.status === "success" && !detail.error_text && !detail.cancel_requested_at
    && !isPartialWritingCompletion(detail.result_view?.result_completion)
    && !!(detail.output?.trim() || detail.output_object || detail.artifacts.length);
}
const TEXT_SAMPLE = /\.(md|markdown|txt|csv|tsv|json|yaml|yml)$/i;
export function OutputSample({ file, id }: { file?: LibraryFile; id: string }) {
  const [text, setText] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let live = true; setText(null); setNotice("");
    if (file && TEXT_SAMPLE.test(file.original_name)) void getLibraryFileTextPreview(id).then(value => {
      if (live) { setText(value.content); setNotice(value.truncated ? "样例较长，当前显示部分内容；可下载原文件。" : ""); }
    }).catch(() => { if (live) setNotice("暂时无法读取样例内容，可重试预览或下载原文件。"); });
    return () => { live = false; };
  }, [file, id]);
  return <div className="min-w-0 space-y-3">
    <p title={file?.original_name} className="truncate text-sm font-medium">{file?.original_name || "文件信息暂不可用"}</p>
    {text !== null ? <div className="min-w-0 overflow-x-auto"><MarkdownRenderer content={text} /></div>
      : <p className="text-sm text-muted-foreground">{file && TEXT_SAMPLE.test(file.original_name) ? "正在读取样例…" : "请打开现有文件预览，或下载原文件进行对照。"}</p>}
    {notice && <p role="status" className="text-xs text-muted-foreground">{notice}</p>}
    <div className="flex flex-wrap gap-2"><Button variant="outline" size="sm" disabled={!file} onClick={() => setOpen(true)}>预览样例</Button>
      <Button variant="outline" size="sm" onClick={() => void downloadLibraryFile(id, file?.original_name).catch(() => setNotice("下载未完成，请重试。"))}>下载样例</Button></div>
    <LibraryFilePreviewDialog file={file || null} open={open} onOpenChange={setOpen} />
  </div>;
}

export type StartedTrial = { runId: string; versionId: string; label: string; input: { inputs: Record<string, unknown>; input_files: string[] } };

export function TrialCompare({ formDraftId, revision, version: singleVersion, form, files, stale, regenerate, previewRunId, recordPreview, disabled, onPublishingChange, onPublished, onPublishedChange, checklist = [], onTrialStarted, onChooseBasis, onShownRunChange, draftBasisMissing = false }: {
  formDraftId?: string; revision?: number; version: AuthoringFormApplyResult; form: AbilityAuthoringFormInput; files: Record<string, LibraryFile>;
  stale: boolean;
  /** The page's own next step towards a fresh draft (check, then generate); an expired trial offers it in place. */
  regenerate: { ready: boolean; blocked: boolean; run: () => Promise<unknown> };
  previewRunId: string | null; recordPreview: (id: string) => Promise<void>; disabled: boolean; onPublishingChange?: (value: boolean) => void; onPublished?: (versionId: string) => Promise<void>;
  /** Whether this exact version is published, also when it was published before the page opened. */
  onPublishedChange?: (published: boolean) => void;
  /** What the author checked or left before publishing; listed, never blocking. */
  checklist?: string[];
  /** Each new trial, with the exact input it ran on, so a round can be run again on a later version. */
  onTrialStarted?: (trial: StartedTrial) => void;
  onChooseBasis?: () => void;
  onShownRunChange?: (detail: TrialReadback | null) => void;
  draftBasisMissing?: boolean;
}) {
  const documentEntry = form.processing === "document" ? singleVersion.document_batch_entry : undefined;
  const version = documentEntry || singleVersion;
  const [conditions, setConditions] = useState<TrialConditions | null>(null);
  const [checking, setChecking] = useState(false);
  const [trialOptions, setTrialOptions] = useState<Record<string, unknown>>({});
  const starting = useRef(false);
  const [input, setInput] = useState("");
  const [uploadedInput, setUploadedInput] = useState<Pick<LibraryFile, "file_id" | "original_name"> | null>(null);
  const [uploadingInput, setUploadingInput] = useState(false);
  const [inputFile, setInputFile] = useState(form.assets.find(a => a.role === "input_sample")?.file_id || "");
  const [encounter, setEncounter] = useState<EncounterInput | null>(null);
  const [encounterLabel, setEncounterLabel] = useState("");
  const [detail, setDetail] = useState<TrialReadback | null>(null);
  const [restoring, setRestoring] = useState(false);
  const [linking, setLinking] = useState(false);
  const [running, setRunning] = useState(false);
  const [runnerStopped, setRunnerStopped] = useState(false);
  const [trackedRunId, setTrackedRunId] = useState<string | null>(null);
  const [token, setToken] = useState(0);
  const [inputStale, setInputStale] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [publishing, setPublishing] = useState(false);
  const [published, setPublished] = useState(false);
  const [fields, setFields] = useState<Record<string, unknown>[]>([]);
  const [values, setValues] = useState<GeneralValues>({});
  const [focusLabel, setFocusLabel] = useState("关注范围");
  const [publishWarnings, setPublishWarnings] = useState<string[]>([]);
  useEffect(() => { onPublishedChange?.(published); }, [published]); // eslint-disable-line react-hooks/exhaustive-deps
  const [approval, setApproval] = useState<import('@/lib/api').EncounterTrialReadiness | null>(null);
  const approvalForTrial = approval?.run_id === detail?.run_id ? approval : null;
  const reviewId = 'authoring-trial-review';
  const [batchEntry, setBatchEntry] = useState<import('@/lib/api').RecordBatchEntry | null>(null);
  const [batchMessage, setBatchMessage] = useState<string | null>(null);
  const obsolete = stale || inputStale || form.processing === "document" && !documentEntry;
  const reconcilingRunId = !running && trackedRunId && (!detail || ["running", "queued"].includes(detail.status)) ? trackedRunId : null;
  const active = restoring || checking || uploadingInput || running || Boolean(reconcilingRunId) || detail?.status === "running" || detail?.status === "queued";
  const current = useRef({ obsolete, disabled, form }); current.current = { obsolete, disabled, form };
  const runEpoch = useRef(0);
  const inputText = useRef<HTMLTextAreaElement>(null);
  const hasRun = useRef(false);
  const seenRun = useRef<string | null>(null);
  const observedPointer = useRef<string | null>(null);
  const shownDetail = form.decision ? null : detail;
  useLayoutEffect(() => {
    onShownRunChange?.(shownDetail);
    return () => onShownRunChange?.(null);
  }, [onShownRunChange, shownDetail]);
  const sameMissingBasis = draftBasisMissing && !obsolete && detail?.run_id === previewRunId
    && detail?.basis_material_unavailable === true && detail.basis_scope_empty === true;
  const record = useRef(recordPreview); record.current = recordPreview;
  const started = useRef(onTrialStarted); started.current = onTrialStarted;
  const valid = !obsolete && !disabled && !active && !linking && trialCanPublish(detail, version);
  const baseInputs: Record<string, string | EncounterInput | null> = form.processing === "encounter" ? { encounter, focus_scope: input } : form.processing === "document" ? { notes: input } : { input };
  const inputs = { ...baseInputs, ...Object.fromEntries(Object.entries(values).filter(([, value]) => String(value).trim()).map(([key, value]) => [key, String(value)])) };
  // Only a material run reads a file; a table skill reads one object's text, so a file would be silently ignored.
  const inputFiles = form.processing === "material" && inputFile ? [inputFile] : [];
  const runInput = useRef({ inputs, inputFiles, label: "" });
  // Rows copied from a sheet often start with its header; a data row (it has numbers) names the trial better.
  const firstLine = (form.processing === "table" ? input.split("\n").find(line => /\d/.test(line)) : undefined) ?? input.trim().split("\n")[0];
  runInput.current = { inputs, inputFiles, label: form.processing === "encounter" ? encounterLabel
    : (firstLine.trim().replace(/\s+/g, " ").slice(0, 24) || files[inputFile]?.original_name || uploadedInput?.original_name || "") };
  const outputSamples = form.assets.filter(a => a.role === "output_sample");
  // A trial with nothing to read only asks for material; its "success" must not become the publish evidence.
  const startTrial = async (repeat = false) => {
    if (starting.current || active || disabled || stale) return;
    if (form.processing !== "encounter" && form.processing !== "document" && !input.trim() && !inputFiles.length) {
      // The alert sits above this field; focusing it brings both into view from the buttons below.
      setError("还没有试跑材料：请填写本次输入文字，或选择、上传输入文件后再试跑。"); inputText.current?.focus(); return;
    }
    starting.current = true; setChecking(true); setError(null);
    try {
      if (form.decision && formDraftId && revision !== undefined) {
        const found = await getTrialConditions(formDraftId, {expected_revision:revision,version_id:version.version_id,inputs,input_files:inputFiles});
        setConditions(found);
        if (found.matches.some(r=>['running','queued'].includes(r.status))) {setError('同条件试跑仍在运行，请等待完成后查看。');starting.current=false;return;}
        if (found.matches.length && !repeat) {starting.current=false;return;}
        setTrialOptions({authoring_trial:{form_draft_id:formDraftId,expected_revision:revision,identity:found.identity}});
      }
    } catch (err) {setError(err instanceof Error ? err.message : '无法核对试跑条件，请重试。');starting.current=false;return;}
    finally {setChecking(false);}
    setConditions(null);
    hasRun.current = true; setRunnerStopped(false); setTrackedRunId(null); setDetail(null); setError(null); setInputStale(false); setRestoring(false); setToken(++runEpoch.current);
  };

  useEffect(() => {
    let live = true;
    setFields([]); setValues({}); setPublished(false); setBatchEntry(null); setBatchMessage(null); setPublishWarnings([]); setFocusLabel("关注范围");
    void listSkillVersions(version.skill_id).then(versions => {
      if (live) {
        const saved = versions.find(item => item.skill_version_id === version.version_id);
        const fields = saved?.input_schema?.fields as { key: string; label?: string }[] | undefined;
        setFields(decisionUserFields(saved?.input_schema?.fields as Record<string, unknown>[] | undefined));
        setFocusLabel(fields?.find(field => field.key === "focus_scope")?.label?.trim() || "关注范围");
        if (saved?.is_published) setPublished(true);
        const entry = saved?.authoring_meta?.record_batch_entry as import('@/lib/api').RecordBatchEntry | undefined;
        if (entry) setBatchEntry(entry);
      }
    }).catch(() => { /* A failed read is not proof of publication; the publish gate still owns transitions. */ });
    return () => { live = false; };
  }, [version.skill_id, version.version_id]);
  useEffect(() => {
    if (!previewRunId || observedPointer.current === previewRunId) return;
    if (seenRun.current === previewRunId) {
      observedPointer.current = previewRunId;
      return;
    }
    // This version's draft may be updated by a rerun from the round below.
    // Retire callbacks from the previous run before reading the new pointer.
    const epoch = ++runEpoch.current;
    let live = true;
    starting.current = false;
    setRunnerStopped(true); setRunning(false); setTrackedRunId(null);
    setRestoring(true); setDetail(null); setError(null);
    void getSavedVersionPreview(previewRunId).then(value => {
      if (!live || epoch !== runEpoch.current) return;
      if (value.run_id !== previewRunId || !trialMatches(value, version)) {
        setError("保存的试跑与当前版本不一致，请重新试跑。"); return;
      }
      setDetail(value); seenRun.current = value.run_id;
    }).catch(() => {
      if (live && epoch === runEpoch.current) setError("无法恢复保存的试跑结果，请重新试跑。");
    }).finally(() => {
      if (live && epoch === runEpoch.current) {
        observedPointer.current = previewRunId;
        setRestoring(false);
      }
    });
    return () => { live = false; };
  }, [previewRunId, version]);
  // A dropped HTTP stream says nothing about the executing run. Follow the
  // persisted id until its terminal status, also through transient read errors.
  const pendingRunId = reconcilingRunId || (!running && detail && ["running", "queued"].includes(detail.status) ? detail.run_id : null);
  useEffect(() => {
    if (!pendingRunId) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const epoch = runEpoch.current;
    const poll = async () => {
      try {
        const value = await getSavedVersionPreview(pendingRunId);
        if (!live || epoch !== runEpoch.current) return;
        if (value.run_id !== pendingRunId || !trialMatches(value, version)) {
          setTrackedRunId(null); setDetail(null);
          setError("返回的试跑与当前版本不一致，请重新试跑。"); return;
        }
        setDetail(value); setError(null);
        if (!["running", "queued"].includes(value.status)) {
          setRunnerStopped(true); starting.current = false; return;
        }
      } catch {
        if (live && epoch === runEpoch.current) setError("暂时无法读取试跑状态，正在继续核对，请勿重复运行。");
      }
      if (live && epoch === runEpoch.current) timer = setTimeout(() => void poll(), 1000);
    };
    timer = setTimeout(() => void poll(), 1000);
    return () => { live = false; clearTimeout(timer); };
  }, [pendingRunId, version.skill_id, version.version_id]); // eslint-disable-line react-hooks/exhaustive-deps
  function changeInput(action: () => void) {
    if (active || publishing) return;
    action(); if (detail || hasRun.current) setInputStale(true);
  }
  const onRunChange = useCallback((snapshot: { runId: string | null; running: boolean; detail: SavedVersionPreviewDetail | null; error?: string | null }) => {
    if(token!==runEpoch.current)return;
    const pending=snapshot.running && (!snapshot.detail || ['running','queued'].includes(snapshot.detail.status));
    setRunning(pending);
    if (!pending) { starting.current=false; setRunnerStopped(true); }
    if (snapshot.detail && !trialMatches(snapshot.detail, version)) {
      setDetail(null); setError("返回的试跑与当前版本不一致，请重新试跑。"); return;
    }
    if (snapshot.runId) setTrackedRunId(snapshot.runId);
    setDetail(snapshot.detail);
    if (snapshot.error) setError(snapshot.error);
    if (!snapshot.running && !snapshot.detail && !snapshot.error) setError("未能读取完整试跑记录，请重新试跑；本次输出不能用于发布。");
    if (snapshot.runId && snapshot.runId !== seenRun.current && !current.current.obsolete) {
      seenRun.current = snapshot.runId; setLinking(true);
      const { inputs: ran, inputFiles: ranFiles, label } = runInput.current;
      started.current?.({ runId: snapshot.runId, versionId: version.version_id, label,
        input: { inputs: JSON.parse(JSON.stringify(ran)), input_files: [...ranFiles] } });
      void record.current(snapshot.runId).catch(() => setError("试跑已保留，但未能关联到填写草稿，重新打开时可能无法恢复；当页仍可核对真实结果。"))
        .finally(() => setLinking(false));
    }
  }, [version,token]);
  return <Card className="min-w-0" data-testid="authoring-trial"><CardHeader><CardTitle className="text-base">试跑与发布</CardTitle>
    <p className="text-sm text-muted-foreground">草稿已保存。使用实际输入试跑，对照结果后再发布。</p>
    {form.processing === "document" && <div className="space-y-2 text-sm" aria-label="文档逐段入口">
      <p>自动流程：切段 → 逐段 → 汇总。整理对象是依据资料中选定的所有文档，运行时只填写补充说明。</p>
      {documentEntry ? <p>逐段入口已生成：<a className="underline" href={documentEntry.editor_url}>打开逐段入口</a>；下方试跑使用此入口。</p>
        : <p role="alert">逐段入口暂不可用，请重新打开草稿后核对。</p>}
      <p><a className="underline" href={singleVersion.editor_url}>查看单段技能</a>；发布时先核对并发布单段版本，再发布逐段入口。</p>
    </div>}
    </CardHeader>
    <CardContent className="min-w-0 space-y-4">
      {obsolete && <p role="status" className="rounded-md border p-3 text-sm">{stale ? "草稿已过期，需重新生成后再试跑" : "试跑输入已改，结果已过期，请重新试跑"}</p>}
      {conditions && <section aria-label="重复试跑提醒" className="space-y-2 text-sm">
        {conditions.matches.length > 0 && <><p>已有同条件试跑，可查看或再跑一次核对稳定性</p>
          {conditions.matches.map(r=><a key={r.run_id} className="mr-3 underline" href={`#trial-${r.run_id}`}>查看{r.label || '已有试跑'}</a>)}
          <Button disabled={active || disabled || conditions.matches.some(r=>['running','queued'].includes(r.status))} onClick={()=>void startTrial(true)}>再跑一次核对稳定性</Button></>}
        {!!conditions.unknown.length && <p>旧运行缺少完整快照，无法确认同条件。</p>}
      </section>}
      {error && <p role="alert" className="whitespace-pre-wrap break-words text-sm text-danger-fg">{error}</p>}
      {published && publishWarnings.length > 0 && <p role="status" className="text-sm">{publishWarnings.join('；')}</p>}
      {!published && (checklist.length > 0 || draftBasisMissing) && <section aria-label="发布前" className="space-y-1 rounded-md border border-faint p-3 text-sm">
        <h3 className="font-medium">发布前</h3>
        {checklist.filter(Boolean).map(item => <p key={item} className={item.startsWith("!") ? "text-warning-fg" : ""}>{item.replace(/^[✓!]\s*/, "")}</p>)}
        {draftBasisMissing && !sameMissingBasis && <p className="text-warning-fg">
          {form.processing === "document" ? "当前草稿还没选要整理的文档。" : "当前草稿还没选依据资料。"}
        </p>}
        {!(valid && form.processing === "encounter" && !approvalForTrial?.approved && !approval?.approved) && <p>{obsolete ? "填写内容或试跑输入已变化，请用当前版本重新试跑。"
          : previewRunId && error && !detail ? "暂时无法核对当前版本的试跑，请重试。"
          : restoring ? "正在读取保存的试跑，稍后即可核对。"
          : active ? "试跑正在进行，完成后可核对结果。"
          : form.processing === "encounter" && approval?.approved
            ? detail?.run_id && approval.approval?.run_id && approval.approval.run_id !== detail.run_id
              ? "当前版本已获批准，批准依据是本版本的另一次试跑。"
              : "当前版本已有管理员批准记录。"
          : form.processing === "encounter" && (approval?.trial_valid || trialCanPublish(detail, version)) ? "已有试跑结果，发布前需管理员核对事实和出处并批准。"
          : form.processing === "encounter" && !approval ? "请在下方查看当前版本的试跑核对状态。"
          : !trialCanPublish(detail, version) ? "发布前须用当前版本完成可核对的试跑。"
          : "当前版本已有可核对的试跑结果。"}</p>}
      </section>}
      {published && <PublishHandoff skillId={version.skill_id} versionId={version.version_id} processing={form.processing || "material"} />}
      {published ? <p role="status">已发布。可在能力页查看和使用。</p> : <>
        {form.processing === "encounter" && !stale && <EncounterSelector skillId={version.skill_id}
          disabled={disabled || active || publishing} onLabel={setEncounterLabel}
          onChange={value => changeInput(() => setEncounter(value))} />}
        <label className="block space-y-2 text-sm">{form.processing === "encounter" ? `${focusLabel}（选填）` : form.processing === "document" ? "补充说明（可选）" : "本次输入文字"}
          <Textarea ref={inputText} rows={form.processing === "encounter" ? 4 : undefined} value={input} disabled={stale || active || publishing || disabled} onChange={event => changeInput(() => setInput(event.target.value))} /></label>
        {form.processing === "table" && <p className="text-sm text-muted-foreground">这里只试跑一个对象：粘贴表格中的一行，或同一编号的几行。整张 Excel/CSV 请发布后用自动生成的“·表格批量”入口运行。</p>}
        {form.processing === "material" && <label className="block space-y-2 text-sm">输入样例文件
          <select aria-label="输入样例文件" className="h-10 w-full min-w-0 rounded-md border bg-background px-3" value={inputFile}
            disabled={stale || active || publishing || disabled} onChange={event => changeInput(() => setInputFile(event.target.value))}>
            <option value="">不使用文件</option>{uploadedInput && <option value={uploadedInput.file_id}>{uploadedInput.original_name}</option>}{form.assets.filter(a => a.role === "input_sample").map(a => <option key={a.file_id} value={a.file_id}>{files[a.file_id]?.original_name || "文件信息暂不可用"}</option>)}
          </select></label>}
        {form.processing === "material" && <label className="block space-y-2 text-sm">上传本次输入文件（PDF、Word .docx、文本 .txt/.md，可与文字同时使用）
          <input type="file" accept=".pdf,.docx,.txt,.md" disabled={stale || active || publishing || disabled}
            onChange={async event => {
              const file = event.target.files?.[0]; event.target.value = ""; if (!file) return;
              setUploadingInput(true); setError(null);
              try {
                const [uploaded] = await uploadChatFiles([file]);
                if (!uploaded?.file_id) throw new Error("upload_empty");
                if (/\.pdf$/i.test(file.name) && uploaded.is_ready === false) {
                  setError("这份 PDF 暂时无法读取文字，请使用有可复制文字的 PDF、Word（.docx）或文本文件。"); return;
                }
                const selected = { file_id: uploaded.file_id, original_name: file.name };
                changeInput(() => { setUploadedInput(selected); setInputFile(selected.file_id); });
              } catch { setError("上传未完成，请重试。"); }
              finally { setUploadingInput(false); }
            }} />
        </label>}
        <GeneralInputFields fields={fields} values={values} disabled={stale || active || publishing || disabled}
          onChange={(key, value) => changeInput(() => setValues(previous => ({ ...previous, [key]: value })))} />
        {!runnerStopped && <TestRunner key={token} runtimeMode={documentEntry ? "workflow" : "deep_agent"} promptTemplate="" inputs={inputs} inputFiles={inputFiles} modelConfig={{ model: "", temperature: 0, max_tokens: 0 }}
          skillId={version.skill_id} skillVersionId={version.version_id} savedVersionPreview hideControls autoRunToken={token}
          runtimeOptions={trialOptions} beforeRun={() => {
            if (current.current.obsolete) { setError("草稿已过期，试跑没有开始。请先重新生成。"); return false; }
            return !current.current.disabled;
          }} onSavedVersionRunChange={onRunChange} />}
        <div className="flex flex-wrap gap-2">
          {restoring ? null : active ? <Button variant="outline" disabled={!detail?.run_id && !trackedRunId} onClick={() => {
            const runId = detail?.run_id || trackedRunId;
            const epoch = runEpoch.current;
            if (runId) void cancelSavedVersionPreview(runId).then(() => getSavedVersionPreview(runId)).then(value => {
              if (epoch === runEpoch.current && value.run_id === runId) setDetail(value);
            }).catch(() => { if (epoch === runEpoch.current) setError("停止请求未完成，请稍后重试。"); });
          }}>停止试跑</Button> : valid ? <><PublishControls adminReviewed={approvalForTrial?.approved} requiresAdmin={form.processing === "encounter"} version={version} name={form.name} detail={detail} stale={obsolete} disabled={disabled || active || linking || form.processing === "encounter" && !approvalForTrial?.approved}
              blockedHelp={form.processing === "encounter" && !approvalForTrial?.approved ? <>
                <span className="text-sm text-muted-foreground">{approvalForTrial?.trial_valid && approvalForTrial.can_approve
                  ? '请先核对病历事实与出处并批准。'
                  : '发布前，请管理员核对病历事实和出处。'}</span>
                <Button asChild variant="link" size="sm" className="px-0"><a href={`#${reviewId}`}>前往试跑核对</a></Button>
              </> : undefined}
              onPublishingChange={value => { setPublishing(value); onPublishingChange?.(value); }}
              onPublished={async (id, entry, message, warnings) => { setBatchEntry(entry || null); setBatchMessage(message || null); setPublishWarnings(warnings || []); setPublished(true); await onPublished?.(id); }} />
            <Button variant="outline" disabled={linking} onClick={() => void startTrial()}>重新试跑</Button></>
            : stale ? <Button disabled={regenerate.blocked || publishing || linking} onClick={() => void regenerate.run()}>
              {regenerate.ready ? "重新生成" : "重新核对并准备草稿"}</Button>
            : <Button disabled={disabled || publishing || linking} onClick={() => void startTrial()}>开始试跑</Button>}
        </div>
      </>}
      {published && form.processing === 'encounter' && <RecordBatchDraft key={`${version.skill_id}:${version.version_id}`} skillId={version.skill_id}
        versionId={version.version_id} entry={batchEntry} message={batchMessage} disabled={disabled || publishing} />}
      <div data-testid="trial-compare" className={`grid min-w-0 gap-4 ${outputSamples.length ? "lg:grid-cols-2" : ""}`}>
        <section id={shownDetail ? trialResultAnchor(shownDetail.run_id) : undefined} aria-label="试跑结果" className="min-w-0 space-y-3 overflow-x-auto"><h3 className="font-medium">试跑结果</h3>
          {form.decision ? <p>试跑结果在下方“这一轮试跑”中逐项核对。</p> : detail ? <TrialResult key={detail.run_id} detail={detail} sameMissingBasis={sameMissingBasis}
            onAuthorViewChange={view => setDetail(current => current?.run_id === detail.run_id ? { ...current, result_view: view } : current)}
            onChooseBasis={!active && !publishing && !disabled ? onChooseBasis : undefined} />
            : <p role="status" className="text-sm text-muted-foreground">{restoring ? "正在读取已保存的试跑结果…" : active ? "正在试跑，结果会从保存的运行记录读取…" : "试跑后在这里查看结果、来源与生成文件。"}</p>}
          <p className="text-xs text-muted-foreground">发布后在对话结果面板可下载 Markdown（.md）、Word（.doc）或 PDF；这里显示试跑正文和实际生成的文件。</p>
          {form.processing === "encounter" && <EncounterTrialReview id={reviewId} skillId={version.skill_id} versionId={version.version_id}
            runId={detail?.run_id} revision={detail?.status} disabled={obsolete || active || disabled || publishing || !trialCanPublish(detail, version)} onChange={setApproval} />}
          {detail && serviceInterrupted(detail.status,detail.error_text) && <p role="status">{interruptionMessage}；用下方“这一轮试跑”中的原输入入口重跑。</p>}
          {reconcilingRunId && <p role="status">连接已断开，正在核对后台试跑结果，请勿重复运行。</p>}
          {runnerStopped && !detail && !reconcilingRunId && token > 0 && <p role="status">{interruptionMessage}；无法确认试跑结果，本次结果不能用于发布。</p>}
          {detail?.status === "cancelled" && <p role="status">试跑已停止，请重新试跑。</p>}
        </section>
        {outputSamples.length > 0 && <section aria-label="输出样例" className="min-w-0 space-y-3"><h3 className="font-medium">输出样例</h3>
          <Tabs defaultValue={outputSamples[0].file_id}><TabsList className="flex h-auto max-w-full flex-wrap justify-start">
            {outputSamples.map((a, i) => <TabsTrigger key={a.file_id} value={a.file_id}>样例 {i + 1}</TabsTrigger>)}
          </TabsList>{outputSamples.map(a => <TabsContent key={a.file_id} value={a.file_id}><OutputSample id={a.file_id} file={files[a.file_id]} /></TabsContent>)}</Tabs>
        </section>}
      </div>

    </CardContent></Card>;
}

/** After publishing: where the published skill is actually used. */
function PublishHandoff({ skillId, versionId, processing }: { skillId: string; versionId: string; processing: string }) {
  const run = `/skills/${encodeURIComponent(skillId)}/run`;
  const records = `/skill-runs?skill_id=${encodeURIComponent(skillId)}`;
  // A whole sheet runs through the table batch entry published with this version, not the single-sheet page.
  const [batchRun, setBatchRun] = useState<string | null>(null);
  useEffect(() => {
    if (processing !== "table") return;
    let live = true;
    void listSkillVersions(skillId).then(versions => {
      const entry = versions.find(item => item.skill_version_id === versionId)?.authoring_meta?.table_batch_entry as { skill_id?: string } | undefined;
      if (live && entry?.skill_id) setBatchRun(`/skills/${encodeURIComponent(entry.skill_id)}/run`);
    }).catch(() => { /* the single-sheet page still opens */ });
    return () => { live = false; };
  }, [skillId, versionId, processing]);
  return <section aria-label="发布后怎么用" className="space-y-1 rounded-md border border-faint p-3 text-sm">
    <h3 className="font-medium">发布后怎么用</h3>
    {processing === "encounter" ? <>
      <p>· 打开一份病历 → “运行能力”：<a className="underline" href="/patient-records">去病历中心</a></p>
      <p>· 病历中心勾选多份 → “批量检查”</p>
    </> : processing === "table" ? <>
      <p>· 上传整张表格，逐张跑完再汇总：{batchRun ? <a className="underline" href={batchRun}>打开表格批量</a> : "表格批量入口正在生成，稍后在“能力”里找“·表格批量”"}</p>
      <p>· 只看一张：<a className="underline" href={run}>打开运行页</a></p>
    </>
      : <p>· 填写输入后运行：<a className="underline" href={run}>打开运行页</a></p>}
    <p>· 所有结果都在“运行记录”里查、改、导出：<a className="underline" href={records}>打开运行记录</a></p>
  </section>;
}
