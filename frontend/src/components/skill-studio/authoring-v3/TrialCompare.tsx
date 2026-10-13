"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getLegacySkillStudioEntryHref } from "@/lib/skill-studio-navigation";
import { useAuth } from "@/lib/auth-context";
import { canAccessProductCapability, matchProductCapability } from "@/lib/product-capabilities";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import TestRunner from "@/components/skill-editor/TestRunner";
import { EncounterSelector, type EncounterInput } from "@/components/skill-run/EncounterSelector";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { generalRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { ApiRequestError, cancelSavedVersionPreview, downloadLibraryFile, getLibraryFileTextPreview,
  getPublishGateReadinessFromError, getSavedVersionPreview, getSkillDetail, listSkillVersions, publishSkillVersion,
  uploadChatFiles, type AuthoringFormApplyResult, type AbilityAuthoringFormInput, type LibraryFile, type SavedVersionPreviewDetail, type SkillRunDetail } from "@/lib/api";
import { savedVersionPreviewErrorMessage } from "@/components/skill-editor/saved-version-preview-error";

export function trialMatches(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult) {
  return !!detail && detail.skill_id === version.skill_id && detail.skill_version_id === version.version_id
    && detail.run_purpose === "studio_eval";
}
export function trialCanPublish(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult) {
  return trialMatches(detail, version) && detail?.status === "success" && !detail.error_text && !detail.cancel_requested_at
    && !!(detail.output?.trim() || detail.output_object || detail.artifacts.length);
}
export function publishError(error: unknown): string {
  const gate = getPublishGateReadinessFromError(error);
  if (gate) return gate.message_zh;
  const raw = error instanceof ApiRequestError ? error.detail || error.error_code || error.message
    : error instanceof Error ? error.message : "暂时无法发布，请稍后重试。";
  const reasons: Record<string, string> = {
    encounter_trial_fact_check_required: "病历试跑还需要管理员核对事实来源，请在专业编辑器中完成核对后发布。",
    encounter_trial_admin_approval_required: "病历试跑需要管理员确认，请联系管理员核对。",
    encounter_trial_real_model_required: "病历发布需要真实模型试跑结果，请重新试跑。",
    encounter_trial_version_changed: "版本内容已变化，请重新试跑并核对。",
    encounter_trial_report_gate_required: "病历报告的来源或逐项覆盖未通过检查，请核对结果。",
    encounter_trial_approval_invalid: "病历试跑确认已失效，请在专业编辑器中重新核对。",
    encounter_trial_approval_audit_required: "病历试跑缺少确认记录，请在专业编辑器中重新核对。",
  };
  if (reasons[raw]) return reasons[raw];
  if (raw.includes("sandbox")) return "当前版本还没有通过运行环境验证，请在专业编辑器中检查并完成验证。";
  if (error instanceof ApiRequestError && error.status === 403) return "你目前没有发布这项能力的权限，请联系管理员。";
  return `发布未完成：${raw}`;
}
function isEncounterReport(value: unknown): boolean {
  const report = value as { encounter_ref?: unknown; facts?: unknown; issues?: unknown } | null | undefined;
  return !!report && typeof report === "object" && !!report.encounter_ref && Array.isArray(report.facts) && Array.isArray(report.issues);
}
function resultDetail(detail: SavedVersionPreviewDetail): SkillRunDetail {
  return { run_id: detail.run_id, runner_scope: "general", status: detail.status, events: [],
    error: detail.error_text ? savedVersionPreviewErrorMessage(detail.error_text).replace(/结果契约/g, "输出要求").replace(/Deep Agent/g, "能力") : null,
    knowledge_grounding: detail.knowledge_grounding, warnings: detail.warnings,
    analysis_result: detail.output || detail.output_object || detail.artifacts.length ? {
      output: detail.output, output_object: detail.output_object, artifacts: detail.artifacts,
      // Only a real encounter report uses the patient-record renderer; check_items/v1 is recognised by its own
      // schema, and plain material runs may still carry an evidence object that must render as normal output.
      ...(isEncounterReport(detail.output_object) ? { patient_record_report: {} } : {}),
    } : null };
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

export function TrialCompare({ version, form, files, stale, previewRunId, recordPreview, disabled, onPublishingChange, onPublished }: {
  version: AuthoringFormApplyResult; form: AbilityAuthoringFormInput; files: Record<string, LibraryFile>;
  stale: boolean; previewRunId: string | null; recordPreview: (id: string) => Promise<void>; disabled: boolean; onPublishingChange?: (value: boolean) => void; onPublished?: (versionId: string) => Promise<void>;
}) {
  const { user } = useAuth();
  const [professionalHref, setProfessionalHref] = useState<string | null>(null);
  const professionalEntry = professionalHref ? matchProductCapability(professionalHref.split("?")[0]) : undefined;
  const canOpenProfessional = !!user && !!professionalEntry && canAccessProductCapability(professionalEntry, { role: user.role === "admin" ? "admin" : user.role === "member" ? "member" : "viewer", accessProfile: user.access_profile });
  const [input, setInput] = useState("");
  const [uploadedInput, setUploadedInput] = useState<Pick<LibraryFile, "file_id" | "original_name"> | null>(null);
  const [uploadingInput, setUploadingInput] = useState(false);
  const [inputFile, setInputFile] = useState(form.assets.find(a => a.role === "input_sample")?.file_id || "");
  const [encounter, setEncounter] = useState<EncounterInput | null>(null);
  const [detail, setDetail] = useState<SavedVersionPreviewDetail | null>(null);
  const [linking, setLinking] = useState(false);
  const [running, setRunning] = useState(false);
  const [token, setToken] = useState(0);
  const [inputStale, setInputStale] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [checked, setChecked] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [published, setPublished] = useState(false);
  const [releaseNote, setReleaseNote] = useState("");
  const [scope, setScope] = useState("正在读取使用范围…");
  const obsolete = stale || inputStale;
  const active = uploadingInput || running || detail?.status === "running" || detail?.status === "queued";
  const current = useRef({ obsolete, disabled, form }); current.current = { obsolete, disabled, form };
  const runEpoch = useRef(0);
  const hasRun = useRef(false);
  const seenRun = useRef<string | null>(null);
  const record = useRef(recordPreview); record.current = recordPreview;
  const valid = !obsolete && !disabled && !active && !linking && trialCanPublish(detail, version);
  const editorUrl = `/skills/${encodeURIComponent(version.skill_id)}/edit?version_id=${encodeURIComponent(version.version_id)}&tab=advanced${onPublished ? `&returnTo=${encodeURIComponent(window.location.pathname + window.location.search)}` : ""}`;
  const inputs: Record<string, string | EncounterInput | null> = form.processing === "encounter" ? { encounter, focus_scope: input } : { input };
  const inputFiles = form.processing === "encounter" || !inputFile ? [] : [inputFile];
  const outputSamples = form.assets.filter(a => a.role === "output_sample");

  useEffect(() => { if (obsolete) { setChecked(false); setConfirmOpen(false); } }, [obsolete]);
  useEffect(() => {
    let live = true; setProfessionalHref(null);
    void getSkillDetail(version.skill_id).then(skill => { if (live) {
      setProfessionalHref(getLegacySkillStudioEntryHref(skill, "advanced"));
      setScope(({ user: "仅本人", shared: "共享", system: "系统" } as Record<string, string>)[skill.visibility_scope || ""] || "请在专业编辑器中核对使用范围");
    } }).catch(() => { if (live) setScope("暂时无法读取使用范围，请在专业编辑器中核对"); });
    void listSkillVersions(version.skill_id).then(versions => {
      if (live && versions.some(item => item.skill_version_id === version.version_id && item.is_published)) setPublished(true);
    }).catch(() => { /* A failed read is not proof of publication; the publish gate still owns transitions. */ });
    return () => { live = false; };
  }, [version.skill_id, version.version_id]);
  useEffect(() => {
    if (!previewRunId || hasRun.current) return;
    let live = true;
    void getSavedVersionPreview(previewRunId).then(value => {
      if (!live || hasRun.current) return;
      if (!trialMatches(value, version)) { setError("保存的试跑与当前版本不一致，请重新试跑。"); return; }
      setDetail(value); seenRun.current = value.run_id;
    }).catch(() => { if (live) setError("无法恢复保存的试跑结果，请重新试跑。"); });
    return () => { live = false; };
  }, [previewRunId, version]);
  // A dropped stream may leave a real run in flight. Re-read the existing persisted owner.
  useEffect(() => {
    if (running || !detail || !["running", "queued"].includes(detail.status)) return;
    let live = true;
    const timer = setInterval(() => void getSavedVersionPreview(detail.run_id).then(value => {
      if (live && trialMatches(value, version)) setDetail(value);
    }).catch(() => { if (live) setError("暂时无法读取试跑状态，请稍后重试。"); }), 1000);
    return () => { live = false; clearInterval(timer); };
  }, [running, detail, version]);
  function changeInput(action: () => void) {
    if (active || publishing) return;
    action(); if (detail || hasRun.current) setInputStale(true); setChecked(false);
  }
  const onRunChange = useCallback((snapshot: { runId: string | null; running: boolean; detail: SavedVersionPreviewDetail | null; error?: string | null }) => {
    setRunning(snapshot.running);
    if (snapshot.detail && !trialMatches(snapshot.detail, version)) {
      setDetail(null); setError("返回的试跑与当前版本不一致，请重新试跑。"); return;
    }
    setDetail(snapshot.detail);
    if (snapshot.error) setError(snapshot.error);
    if (!snapshot.running && !snapshot.detail && !snapshot.error) setError("未能读取完整试跑记录，请重新试跑；本次输出不能用于发布。");
    if (snapshot.runId && snapshot.runId !== seenRun.current && !current.current.obsolete) {
      seenRun.current = snapshot.runId; setLinking(true);
      void record.current(snapshot.runId).catch(() => setError("试跑已保留，但未能关联到填写草稿，重新打开时可能无法恢复；当页仍可核对真实结果。"))
        .finally(() => setLinking(false));
    }
  }, [version]);
  async function publish() {
    if (!checked || !valid || !detail || publishing) return;
    setPublishing(true); onPublishingChange?.(true); setError(null);
    const source = runEpoch.current;
    try {
      const latest = await getSavedVersionPreview(detail.run_id);
      if (!trialCanPublish(latest, version) || current.current.obsolete || current.current.disabled || source !== runEpoch.current) {
        setChecked(false); setError("试跑结果已失效，请重新试跑并核对。"); return;
      }
      const result = await publishSkillVersion(version.skill_id, version.version_id, releaseNote);
      setPublished(true); setConfirmOpen(false); toast.success("能力已发布");
      if (result.warnings?.length) setError(result.warnings.join("；"));
      await onPublished?.(version.version_id);
    } catch (reason) { setError(publishError(reason)); }
    finally { setPublishing(false); onPublishingChange?.(false); }
  }
  return <Card className="min-w-0" data-testid="authoring-trial"><CardHeader><CardTitle className="text-base">试跑与发布</CardTitle>
    <p className="text-sm text-muted-foreground">草稿已保存。使用实际输入试跑，对照结果后再发布。</p>
    {canOpenProfessional ? <a className="text-sm text-primary underline" href={editorUrl}>高级配置与试跑核对（专业编辑器）</a> : <p className="text-sm text-muted-foreground">专业编辑器仅供管理员使用；你可以在本页试跑与发布。</p>}</CardHeader>
    <CardContent className="min-w-0 space-y-4">
      {obsolete && <p role="status" className="rounded-md border p-3 text-sm">已过期，需重新生成并试跑</p>}
      {error && <p role="alert" className="whitespace-pre-wrap break-words text-sm text-danger-fg">{error}</p>}
      {published ? <p role="status">已发布。可在能力页查看和使用。</p> : <>
        {form.processing === "encounter" && !stale && <EncounterSelector id="authoring-trial" value={encounter} onChange={value => changeInput(() => setEncounter(value))} />}
        <label className="block space-y-2 text-sm">{form.processing === "encounter" ? "本次关注范围（选填）" : "本次输入文字"}
          <Textarea value={input} disabled={stale || active || publishing || disabled} onChange={event => changeInput(() => setInput(event.target.value))} /></label>
        {form.processing !== "encounter" && <label className="block space-y-2 text-sm">输入样例文件
          <select aria-label="输入样例文件" className="h-10 w-full min-w-0 rounded-md border bg-background px-3" value={inputFile}
            disabled={stale || active || publishing || disabled} onChange={event => changeInput(() => setInputFile(event.target.value))}>
            <option value="">不使用文件</option>{uploadedInput && <option value={uploadedInput.file_id}>{uploadedInput.original_name}</option>}{form.assets.filter(a => a.role === "input_sample").map(a => <option key={a.file_id} value={a.file_id}>{files[a.file_id]?.original_name || "文件信息暂不可用"}</option>)}
          </select></label>}
        {form.processing === "material" && <label className="block space-y-2 text-sm">上传本次输入文件（可与文字同时使用）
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
        <TestRunner promptTemplate="" inputs={inputs} inputFiles={inputFiles} modelConfig={{ model: "", temperature: 0, max_tokens: 0 }}
          skillId={version.skill_id} skillVersionId={version.version_id} savedVersionPreview hideControls autoRunToken={token}
          beforeRun={() => !current.current.obsolete && !current.current.disabled} onSavedVersionRunChange={onRunChange} />
        <div className="flex flex-wrap gap-2">
          {active ? <Button variant="outline" disabled={!detail?.run_id} onClick={() => {
            if (detail) void cancelSavedVersionPreview(detail.run_id).then(() => getSavedVersionPreview(detail.run_id)).then(setDetail).catch(() => setError("停止请求未完成，请稍后重试。"));
          }}>停止试跑</Button> : valid ? <><Button onClick={() => { setChecked(false); setError(null); setConfirmOpen(true); }}>发布能力</Button>
            <Button variant="outline" disabled={linking} onClick={() => { hasRun.current = true; setChecked(false); setDetail(null); setError(null); runEpoch.current += 1; setToken(v => v + 1); }}>重新试跑</Button></>
            : <Button disabled={stale || disabled || publishing || linking} onClick={() => {
              hasRun.current = true; setChecked(false); setDetail(null); setError(null); setInputStale(false); runEpoch.current += 1; setToken(v => v + 1);
            }}>开始试跑</Button>}
        </div>
      </>}
      <div data-testid="trial-compare" className={`grid min-w-0 gap-4 ${outputSamples.length ? "lg:grid-cols-2" : ""}`}>
        <section aria-label="试跑结果" className="min-w-0 space-y-3 overflow-x-auto"><h3 className="font-medium">试跑结果</h3>
          {detail ? <RunResultRenderer markdownOutput detail={resultDetail(detail)} sourceOwner={generalRunKnowledgeSourceOwner(detail.run_id)} />
            : <p role="status" className="text-sm text-muted-foreground">{active ? "正在试跑，结果会从保存的运行记录读取…" : "试跑后在这里查看结果、来源与生成文件。"}</p>}
          <p className="text-xs text-muted-foreground">发布后在对话结果面板可下载 Markdown（.md）、Word（.doc）或 PDF；这里显示试跑正文和实际生成的文件。</p>
          {detail?.status === "cancelled" && <p role="status">试跑已停止，请重新试跑。</p>}
        </section>
        {outputSamples.length > 0 && <section aria-label="输出样例" className="min-w-0 space-y-3"><h3 className="font-medium">输出样例</h3>
          <Tabs defaultValue={outputSamples[0].file_id}><TabsList className="flex h-auto max-w-full flex-wrap justify-start">
            {outputSamples.map((a, i) => <TabsTrigger key={a.file_id} value={a.file_id}>样例 {i + 1}</TabsTrigger>)}
          </TabsList>{outputSamples.map(a => <TabsContent key={a.file_id} value={a.file_id}><OutputSample id={a.file_id} file={files[a.file_id]} /></TabsContent>)}</Tabs>
        </section>}
      </div>
      <Dialog open={confirmOpen && !obsolete} onOpenChange={open => { if (!publishing) setConfirmOpen(open); }}>
        <DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto"><DialogHeader><DialogTitle>确认发布能力</DialogTitle>
          <DialogDescription>发布的是这次试跑对应的已保存版本。平台仍会检查发布条件。</DialogDescription></DialogHeader>
          <p className="break-words text-sm">{form.name} · 使用范围：{scope}</p>
          <p className="text-xs text-muted-foreground">请核对检查项、试跑结果、输出样例及目录。保存在文件库的外部文件尚未进入目录。</p>
          <label className="space-y-2 text-sm">版本说明（选填）<Textarea value={releaseNote} disabled={publishing} onChange={event => setReleaseNote(event.target.value)} /></label>
          <label className="flex items-start gap-2 text-sm"><Checkbox aria-label="我已看过检查项和试跑结果" checked={checked} disabled={publishing}
            onCheckedChange={value => setChecked(value === true)} />我已看过检查项和试跑结果</label>
          {error && <p role="alert" className="whitespace-pre-wrap break-words text-sm text-danger-fg">{error}</p>}
          <DialogFooter><Button disabled={!checked || !valid || publishing} onClick={() => void publish()}>{publishing ? "正在发布…" : "确认发布"}</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </CardContent></Card>;
}
