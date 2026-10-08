"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, FileText, Loader2, Paperclip } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import EnhancedFilePicker, { ROLE_LABELS, type SelectedFileWithRole } from "@/components/skill-editor/EnhancedFilePicker";
import {
  ApiRequestError, cancelGeneralAuthoringTurn, confirmSkillBrief, createGeneralAuthoringSession,
  editSkillBrief, getFeatureFlagsResult, getGeneralAuthoringReadiness, getGeneralAuthoringSession,
  getSkillBriefOptions, type GeneralAuthoringReadiness, type GeneralAuthoringResource,
  type GeneralAuthoringSession, type SkillBriefOptions,
} from "@/lib/api";
import { AuthoringSessionPanel } from "./AuthoringSessionPanel";
import { AuthoringCandidateView } from "./AuthoringCandidateView";
import { AuthoringCollectionPicker } from "./AuthoringCollectionPicker";
import { authoringCollectionPayload } from "./authoring-collection-selection";
import { WORKFLOW_ENTRY_DISABLED_TEXT, authoringBlockingEntries, generalAuthoringReasonMessage, generalAuthoringSessionReasonMessage, parseStoredAuthoringSessionId } from "./general-authoring-ui-state";
import { SkillBriefEditor, initialBriefChoices } from "./SkillBriefEditor";
import { SkillBriefReview } from "./SkillBriefReview";
import { draftBriefExamples, loadBriefExamples, type BriefExamples } from "./skill-brief-examples";

const SESSION_KEY = "general_authoring_session_v2";
function newRequestId() { return `gac_${crypto.randomUUID().replace(/-/g, "").slice(0, 24)}`; }
function writeSessionId(id: string | null) {
  try { if (id) sessionStorage.setItem(SESSION_KEY, JSON.stringify({ sessionId: id })); else sessionStorage.removeItem(SESSION_KEY); } catch { /* Recovery is optional. */ }
}
function readSessionId() { try { return parseStoredAuthoringSessionId(sessionStorage.getItem(SESSION_KEY)); } catch { return null; } }

export function CapabilityAuthoringShell({ onChooseClinical }: { onChooseClinical?: () => void }) {
  const router = useRouter();
  const search = useSearchParams();
  const [description, setDescription] = useState("");
  const [choices, setChoices] = useState({ ...initialBriefChoices, multiple_steps: search.get("kind") === "workflow" });
  const [carriedResources, setCarriedResources] = useState<GeneralAuthoringResource[]>([]);
  const [files, setFiles] = useState<SelectedFileWithRole[]>([]);
  const [collectionIds, setCollectionIds] = useState<string[]>([]);
  const [filePickerOpen, setFilePickerOpen] = useState(false);
  const [briefDirty, setBriefDirty] = useState(false);
  const [session, setSession] = useState<GeneralAuthoringSession | null>(null);
  const [readiness, setReadiness] = useState<GeneralAuthoringReadiness | null>(null);
  const [options, setOptions] = useState<SkillBriefOptions | null>(null);
  const [examples, setExamples] = useState<BriefExamples>(draftBriefExamples);
  const [examplesNotice, setExamplesNotice] = useState("正在读取管理员维护的范例；下方先显示原型中的写法草案，尚未经专业审核。");
  const [workflowEnabled, setWorkflowEnabled] = useState<boolean | null>(null);
  const [busy, setBusy] = useState<"review" | "generate" | "edit" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const resources: GeneralAuthoringResource[] = useMemo(() => [...carriedResources.filter(r => !files.some(f => f.file.file_id === r.file_id)), ...files.map(f => ({ file_id: f.file.file_id, role: f.role }))], [files, carriedResources]);
  const workflowAvailable = workflowEnabled === true && options?.workflow_available === true;
  const collectionsSupported = !(choices.object === 'table' && !choices.batch_child) && choices.multiple_steps && workflowAvailable && readiness?.workflow_knowledge_scope_supported === true;
  const selectedObject = options?.objects.find(o => o.id === choices.object);

  useEffect(() => {
    let alive = true;
    void getGeneralAuthoringReadiness().then(v => { if (alive) setReadiness(v); }).catch(() => { if (alive) setReadiness({ authoring_ready: false, reason_code: "readiness_unavailable" }); });
    void getSkillBriefOptions().then(v => { if (alive) setOptions(v); }).catch(() => { if (alive) setError("暂时无法核对需求卡的可用路径。请稍后重试，或联系管理员检查创建服务是否已更新。"); });
    void getFeatureFlagsResult().then(v => { if (alive) setWorkflowEnabled(v.available && !v.statusUnknown && v.flags.general_workflow_v2 === true); }).catch(() => { if (alive) setWorkflowEnabled(false); });
    void loadBriefExamples().then(v => { if (alive) { setExamples(v); setExamplesNotice(`管理员维护的范例 · ${v.revision}`); } }).catch(() => { if (alive) setExamplesNotice("管理员维护的范例暂不可用。下方显示原型中的写法草案，尚未经专业审核；请自行核对、改写。"); });
    return () => { alive = false; };
  }, []);
  const adoptSession = useCallback((next: GeneralAuthoringSession) => {
    setSession(next);
    writeSessionId(next.state === "applied_unpublished" || next.state === "discarded" ? null : next.session_id);
  }, []);
  useEffect(() => {
    if (workflowEnabled === null) return;
    const id = readSessionId();
    if (!id) return;
    let alive = true;
    void getGeneralAuthoringSession(id).then(next => {
      if (!alive) return;
      if (next.state === "applied_unpublished" || next.state === "discarded") { writeSessionId(null); return; }
      if (next.workflow_format === "general_workflow_v2" && !workflowEnabled) { writeSessionId(null); setError(WORKFLOW_ENTRY_DISABLED_TEXT); return; }
      if (next.brief) { setDescription(next.brief.raw_text); setChoices(next.brief.choices); }
      adoptSession(next);
    }).catch(e => { if (alive) { writeSessionId(null); if (e instanceof ApiRequestError && e.status === 404) setError("会话已过期，请重新开始。"); } });
    return () => { alive = false; };
  }, [adoptSession, workflowEnabled]);

  async function review() {
    if (!choices.object || (choices.object !== "batch" && !description.trim()) || (choices.object === "batch" && !choices.batch_child) || !options || !selectedObject?.available || readiness?.authoring_ready !== true || Array.from(description).length > 32000) return;
    if (choices.multiple_steps && !workflowAvailable) { setError(WORKFLOW_ENTRY_DISABLED_TEXT); return; }
    setBusy("review"); setError(null);
    try {
      const next = await createGeneralAuthoringSession({ request_id: newRequestId(), object_type: choices.object === 'table' && !choices.batch_child ? 'skill' : choices.object === "batch" || choices.object === "table" || choices.multiple_steps ? "workflow" : "skill", operation: "create",
        description, brief_choices: { ...choices, object: choices.object }, resources,
        ...(choices.source === "bound" && collectionsSupported && collectionIds.length ? { collections: authoringCollectionPayload(collectionIds) } : {}),
      });
      adoptSession(next);
    } catch (e) { setError(generalAuthoringReasonMessage(e instanceof Error ? e.message : "request_failed")); }
    finally { setBusy(null); }
  }
  async function confirm() {
    if (!session?.brief) return;
    const turnId = `${newRequestId()}_t1`;
    const controller = new AbortController(); abortRef.current = controller;
    setActiveTurnId(turnId); setBusy("generate"); setError(null);
    try {
      adoptSession(await confirmSkillBrief(session.session_id, { expected_revision: session.revision, expected_brief_revision: session.brief.revision, content_hash: session.brief.content_hash, turn_id: turnId }, controller.signal));
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError(generalAuthoringReasonMessage(e instanceof Error ? e.message : "generation_failed"));
      try { adoptSession(await getGeneralAuthoringSession(session.session_id)); } catch { /* Keep current view. */ }
    } finally { abortRef.current = null; setActiveTurnId(null); setBusy(null); }
  }
  async function saveBrief(text: string, tableChecks?: import('@/lib/api').SkillBrief['table_checks']) {
    if (!session?.brief) return;
    setBusy("edit"); setError(null);
    try { adoptSession(await editSkillBrief(session.session_id, { expected_revision: session.revision, expected_brief_revision: session.brief.revision, raw_text: text, choices: session.brief.choices, table_checks: tableChecks })); setDescription(text); }
    catch (e) { setError(generalAuthoringReasonMessage(e instanceof Error ? e.message : "request_failed")); }
    finally { setBusy(null); }
  }
  async function cancelGeneration() {
    abortRef.current?.abort();
    if (session && activeTurnId) {
      try { adoptSession(await cancelGeneralAuthoringTurn(session.session_id, activeTurnId)); } catch { /* A completed round may win the race. */ }
    }
    setError("已停止等待。请核对会话状态；被取消回合的迟到结果不会成为草稿。");
  }
  const step = !session ? 1 : session.current && session.brief?.confirmation ? 3 : 2;
  // A rejected turn returns a normal session response (HTTP 200). Before the
  // first candidate exists the draft panel is absent, so show its public reasons
  // here too, including when recovering the session after reload.
  const reviewBlocking = session?.brief && !session.current
    ? authoringBlockingEntries(session.validation?.blocking) : [];
  const reviewFailure = session?.brief && !session.current && session.active_turn?.state === "failed"
    ? generalAuthoringSessionReasonMessage(session.active_turn.reason_code || "authoring_failed") : null;
  const shownOptions = options ? { ...options, workflow_available: workflowAvailable } : null;
  return (
    <div className="mx-auto w-full max-w-6xl space-y-5">
      <header className="space-y-1"><p className="text-xs text-muted-foreground">创作中心</p><h1 className="text-2xl font-semibold tracking-tight">把你的需求变成可复用的能力</h1><p className="text-sm text-muted-foreground">先写清要求，再核对；草稿由你决定是否应用。</p><p className="text-xs text-muted-foreground">草稿会暂时保留 24 小时。放弃后不会创建能力或版本。</p></header>
      <ol aria-label="创建进度" className="grid grid-cols-3 gap-2 rounded-lg border border-border bg-card p-3 sm:p-4">
        {["写需求", "核对要求", "查看草稿"].map((label, i) => <li key={label} aria-current={step === i + 1 ? "step" : undefined} className="flex items-center gap-2 text-xs sm:text-sm"><span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full ${step >= i + 1 ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground"}`}>{step > i + 1 ? <Check aria-hidden="true" className="h-3 w-3" /> : i + 1}</span><span>{label}</span></li>)}
      </ol>
      {error ? <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">{error}</div> : null}
      {busy !== "generate" && (reviewBlocking.length > 0 || reviewFailure) ? <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive"><p className="font-medium">草稿尚未生成</p><ul className="mt-1 space-y-1">{reviewBlocking.length ? reviewBlocking.map((item, i) => <li key={`${item.code}-${i}`}>{item.message}</li>) : <li>{reviewFailure}</li>}</ul></div> : null}
      {!session && workflowEnabled === false ? <p data-testid="authoring-workflow-unavailable" className="text-xs text-muted-foreground">{WORKFLOW_ENTRY_DISABLED_TEXT}</p> : null}
      {!session && choices.multiple_steps && workflowEnabled !== null && !workflowAvailable ? <div role="alert" className="space-y-2 rounded-md border border-warning-border bg-warning-bg p-3 text-sm text-warning-fg"><p>你选择了多步骤处理，但当前账号还不能创建这类流程。请保留需求，等待路径可用；也可以自己决定改成独立处理。</p><Button type="button" variant="outline" size="sm" onClick={() => setChoices(c => ({ ...c, multiple_steps: false }))}>改为独立处理，重新核对</Button></div> : null}
      {!session ? <SkillBriefEditor value={description} onChange={setDescription} choices={choices} onChoicesChange={setChoices} options={shownOptions} examples={examples} examplesNotice={examplesNotice} disabled={busy !== null}>
        <div className="flex flex-wrap items-center gap-2">
          {carriedResources.filter(r => !files.some(f => f.file.file_id === r.file_id)).map(r => <Badge key={r.file_id} variant="secondary" className="max-w-full gap-2 py-1"><span className="min-w-0 break-all">{r.display_name || "已有资料"}</span><button type="button" aria-label={`移除${r.display_name || "已有资料"}`} onClick={() => setCarriedResources(current => current.filter(item => item.file_id !== r.file_id))}>×</button></Badge>)}
          {files.map(f => <Badge key={f.file.file_id} variant="secondary" className="max-w-full gap-2 py-1"><FileText aria-hidden="true" className="h-3.5 w-3.5" /><span className="min-w-0 break-all">{f.file.original_name} · {ROLE_LABELS[f.role]}</span><button type="button" aria-label={`移除${f.file.original_name}`} className="rounded focus-visible:ring-2 focus-visible:ring-ring" onClick={() => setFiles(current => current.filter(entry => entry.file.file_id !== f.file.file_id))}>×</button></Badge>)}
          <Button type="button" size="sm" variant="outline" disabled={busy !== null || choices.source !== "bound"} onClick={() => setFilePickerOpen(true)}><Paperclip aria-hidden="true" className="h-4 w-4" />绑定已有资料</Button>
        </div>
        {collectionsSupported && choices.source === "bound" ? <AuthoringCollectionPicker selected={collectionIds} onChange={setCollectionIds} disabled={busy !== null} /> : null}
        {readiness && !readiness.authoring_ready ? <p role="status" className="rounded-md border border-warning-border bg-warning-bg p-3 text-sm text-warning-fg">{generalAuthoringReasonMessage(readiness.reason_code)}。</p> : null}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4"><p className="text-xs text-muted-foreground">下一步只列出原文供你核对，不会调用生成模型。</p><Button type="button" onClick={() => void review()} disabled={busy !== null || (choices.object !== "batch" && !description.trim()) || (choices.object === "batch" && !choices.batch_child) || Array.from(description).length > 32000 || !selectedObject?.available || readiness?.authoring_ready !== true || (choices.multiple_steps && !workflowAvailable) || (choices.object === "single" && !choices.template_variant)}>{busy === "review" ? <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" /> : null}整理需求，先核对</Button></div>
        {onChooseClinical ? <Button type="button" variant="link" size="sm" className="px-0" onClick={onChooseClinical}>打开旧的临床结构化创建入口</Button> : null}
      </SkillBriefEditor> : null}
      {session?.brief ? <SkillBriefReview brief={session.brief} coverage={session.coverage} busy={busy !== null || session.state !== "ready"} onDirtyChange={setBriefDirty} onSave={saveBrief} onConfirm={() => void confirm()} onChangePath={text => { setDescription(text); setChoices(session.brief!.choices); setCarriedResources(session.available_resources); setCollectionIds((session.collections ?? []).map(c => c.collection_id)); setBriefDirty(false); setSession(null); writeSessionId(null); }} /> : null}
      {busy === "generate" ? <div data-testid="authoring-initial-turn-controls"><Button variant="outline" onClick={() => void cancelGeneration()}>停止生成</Button></div> : null}
      {session && (session.current || !session.brief) ? <>
        {!session.brief ? <p className="text-xs text-muted-foreground">这是旧创建会话，没有生成前需求确认记录。新需求请重新开始。</p> : null}
        <AuthoringSessionPanel briefDirty={briefDirty} session={session} onSessionChange={adoptSession} onApplied={next => { if (next.apply_result) router.push(next.apply_result.editor_url); }} onDiscarded={() => { setSession(null); writeSessionId(null); }} renderCandidate={(value, handlers) => <AuthoringCandidateView session={value} onSessionChange={adoptSession} onDirtyChange={handlers.onDirtyChange} onApplyBlockerChange={handlers.onApplyBlockerChange} />} />
      </> : null}
      <EnhancedFilePicker referenceDocumentsOnly open={filePickerOpen} onClose={() => setFilePickerOpen(false)} onConfirm={selections => { setFiles(current => [...current, ...selections.filter(item => !current.some(f => f.file.file_id === item.file.file_id))]); setFilePickerOpen(false); }} excludeFileIds={new Set(resources.map(r => r.file_id).filter((id): id is string => !!id))} maxFiles={8} />
    </div>
  );
}
