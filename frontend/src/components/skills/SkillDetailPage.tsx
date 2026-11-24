"use client";
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { tableTarget } from "@/components/skill-run/skill-run-launch";
import { tableTemplateHelp } from "@/components/skill-run/TableReviewPrepare";

import { DecisionRulesView } from "@/components/decision-rules/DecisionRulesView";
import type { DecisionRules } from "@/components/decision-rules/types";
import { getDecisionRules } from "@/lib/api";
import Link from "next/link";
import { EncounterTrialReview } from "./EncounterTrialReview";
import { RecordBatchDraft, RecordBatchStatus } from "./RecordBatchDraft";
import { useEffect, useRef, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { SkillResourceTree } from "./SkillResourceTree";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { savedVersionPreviewErrorMessage } from "@/components/skill-editor/saved-version-preview-error";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { RunArchiveAction, RunArchiveFilter } from "@/components/skill-run/RunArchiveControls";
import { SavedVersionTrialHistory } from "@/components/skill-run/SavedVersionTrialHistory";
import { WorkflowCardDetail } from '@/components/skill-studio/authoring/workflow-cards/WorkflowCardDetail';
import { listWorkflowV2TestRuns, type WorkflowV2TestRunSummary } from '@/lib/api';
import { generalRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { canAccessProductCapability, matchProductCapability } from "@/lib/product-capabilities";
import { capabilityEditorLabel, capabilityEditorBlockedLabel } from '@/lib/capability-editor';
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { EmptyState } from "@/components/shared/EmptyState";
import { useAuth } from "@/lib/auth-context";
import {
  rollbackSkillVersion, updateDefaultAgentAutoSelect, ApiRequestError, diffSkillVersionSnapshots, downloadSkillVersionBundle, getSavedVersionPreview, listSavedVersionPreviews, type SavedVersionPreviewHistoryItem,
  getFeatureFlagsResult, getSkillDetail, getSkillResources, getCapabilityEditor, getSkillRunConfigV2, listSkillRuns, listSkillVersions,
  type SkillRunConfigV2, type ReviewListResponse, type SavedVersionPreviewDetail, type SkillItem, type SkillResourceItem,
  type SkillResourcesResponse, type SkillVersion, type SnapshotDiff, type CapabilityLibraryItem,
} from "@/lib/api";
import { normalizeStudioReturnHref, withStudioReturnTo } from "@/lib/skill-studio-navigation";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";

const statusLabels: Record<string, string> = { success: "成功", failed: "失败", error: "失败", blocked: "未完成", cancelled: "已取消", running: "运行中", queued: "排队中", completed: "已完成" };
const message = (error: unknown) => error instanceof ApiRequestError
  ? error.status === 403 ? "你没有执行此操作的权限。" : error.status === 404 ? "能力或所选版本已不可用，请重新打开。" : "操作暂时未完成，请稍后重试。"
  : error instanceof Error ? error.message : "暂时无法加载，请稍后重试。";
const versionState = (version: SkillVersion) => version.is_published ? "当前发布" : version.snapshot_digest ? "历史发布" : "草稿";
const date = (value: string) => new Date(value).toLocaleString("zh-CN");
const versionDate = (value: string) => new Date(value).toLocaleString("zh-CN", {
  year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
});
const versionLabel = (version: SkillVersion) => `${version.version_label} · ${versionDate(version.created_at)} · ${versionState(version)}`;

export function SkillDetailPage({ readOnly = false }: { readOnly?: boolean } = {}) {
  const { skillId } = useParams<{ skillId: string }>();
  const query = useSearchParams();
  const { user } = useAuth();
  const returnTo = normalizeStudioReturnHref(query.get("return_to") || query.get("returnTo") || "/my-skills");
  const [studioEnabled, setStudioEnabled] = useState(false);
  useEffect(() => { let active = true; void getFeatureFlagsResult().then(result => { if (active) setStudioEnabled(result.flags.skill_studio); }).catch(() => {}); return () => { active = false; }; }, []);
  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [versionId, setVersionId] = useState("");
  const [editor, setEditor] = useState<{ versionId: string; contract: CapabilityLibraryItem['authoring'] } | null>(null);
  const [editorError, setEditorError] = useState<string | null>(null);
  const [tabChoice, setTab] = useState(["runs", "decision", "files", "versions"].includes(query.get("tab") || "") ? query.get("tab")! : "");
  const [usageResult, setUsageResult] = useState<{ key: string; config: SkillRunConfigV2 | null } | null>(null);
  const [usageAttempt, setUsageAttempt] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [decision, setDecision] = useState<DecisionRules | null>(null);
  const [decisionError, setDecisionError] = useState('');
  const [resources, setResources] = useState<SkillResourcesResponse | null>(null);
  const [resourceError, setResourceError] = useState<string | null>(null);
  const [runs, setRuns] = useState<ReviewListResponse | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [trial, setTrial] = useState<SavedVersionPreviewDetail | null>(null);
  const [savedTrials, setSavedTrials] = useState<SavedVersionPreviewHistoryItem[]>([]);
  const [trialPage, setTrialPage] = useState(1);
  const [trialArchived, setTrialArchived] = useState(false);
  const [trialReload, setTrialReload] = useState(0);
  const isAdmin = user?.role === "admin";
  const [trialTotal, setTrialTotal] = useState(0);
  const [workflowTrials, setWorkflowTrials] = useState<WorkflowV2TestRunSummary[]>([]);
  const [trialLoading, setTrialLoading] = useState(false);
  const [trialError, setTrialError] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [preview, setPreview] = useState<{ title: string; content: string } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [releaseBusy, setReleaseBusy] = useState(false);
  const [rollbackReason, setRollbackReason] = useState("");
  const [compareId, setCompareId] = useState("");
  const [diff, setDiff] = useState<SnapshotDiff | null>(null);
  const epoch = useRef(0);
  const version = versions.find(item => item.skill_version_id === versionId);
  const isWorkflow = skill?.skill_kind === 'workflow' || skill?.skill_category === 'workflow'
    || version?.runtime_mode === 'workflow' || version?.compiled_dsl?.format === 'general_workflow_v2';
  const versionOptionLabel = (item: SkillVersion) => {
    const label = versionLabel(item);
    return versions.some(other => other.skill_version_id !== item.skill_version_id && versionLabel(other) === label)
      ? `${label} · ${item.skill_version_id}` : label;
  };
  const canAuthor = !!skill && (user?.role === "admin" || (user?.role === "member" && (skill.owner_user_id || skill.updated_by) === user.user_id));
  const editorContract = editor?.versionId === versionId ? editor.contract : null;
  const editorEntry = editorContract?.editor_url ? matchProductCapability(editorContract.editor_url.split('?')[0]) : undefined;
  const canEdit = !readOnly && canAuthor && studioEnabled && !!editorEntry && !!user && canAccessProductCapability(editorEntry, { role: user.role === "admin" ? "admin" : "member", accessProfile: user.access_profile, featureFlags: { skill_studio: studioEnabled } });
  const canExport = !!skill && (user?.role === "admin" || (skill.owner_user_id || skill.updated_by) === user?.user_id);
  const canRead = !!skill && !!user && (user.role === "admin" || (skill.owner_user_id || skill.updated_by) === user.user_id);

  const tab = tabChoice === 'runs' || tabChoice === 'decision' ? tabChoice
    : !canRead || (query.get('view') === 'usage' && !tabChoice) ? 'usage' : tabChoice || 'files';
  const usageKey = JSON.stringify([user?.user_id, user?.role, skillId, versionId, usageAttempt]);
  const currentUsage = usageResult?.key === usageKey ? usageResult : null;
  const usageConfig = currentUsage?.config;
  const canOpenRun = Boolean(user && user.role !== 'viewer' && version?.is_published && usageConfig?.can_run);
  const savedFields = Array.isArray(version?.input_schema?.fields) ? version.input_schema.fields as Array<Record<string, unknown>> : [];
  const usageFields = usageConfig?.input_schema?.fields || savedFields;
  const table = usageConfig && tableTarget(usageConfig);
  const tableBatchUnavailable = usageConfig?.can_run === false && usageConfig.block_reason === 'table_batch_unavailable';
  const describesRecordBatch = !table && version?.is_published && [...usageFields, ...savedFields].some(field => field.type === 'encounter');

  useEffect(() => {
    let active = true;
    if (tab === 'usage' && versionId && user?.user_id) {
      void getSkillRunConfigV2(skillId, versionId)
        .then(config => {
          if (active) setUsageResult({ key: usageKey, config: config.selected_version_id === versionId ? config : null });
        })
        .catch(() => { if (active) setUsageResult({ key: usageKey, config: null }); });
    }
    return () => { active = false; };
  }, [tab, skillId, versionId, usageKey, user?.user_id]);

  useEffect(() => {
    let active = true;
    setEditor(null); setEditorError(null);
    if (canAuthor && studioEnabled && versionId) void getCapabilityEditor(skillId, versionId)
      .then(contract => { if (active) setEditor({ versionId, contract }); })
      .catch(() => { if (active) setEditorError('暂时无法确认编辑入口，请稍后重试。'); });
    return () => { active = false; };
  }, [skillId, versionId, canAuthor, studioEnabled, retry]);

  useEffect(() => {
    let active = true;
    setError(null); setSkill(null); setVersions([]); setVersionId("");
    void Promise.all([getSkillDetail(skillId), listSkillVersions(skillId)]).then(([detail, items]) => {
      if (!active) return;
      setSkill(detail); setVersions(items);
      const requested = query.get("version_id");
      if (requested && !items.some(item => item.skill_version_id === requested)) {
        setError("找不到所选版本，请从能力列表重新打开。"); return;
      }
      setVersionId(requested || items.find(item => item.is_published)?.skill_version_id || items[0]?.skill_version_id || "");
    }).catch(err => { if (active) setError(message(err)); });
    return () => { active = false; };
  }, [skillId, query, retry]);

  useEffect(() => {
    let active = true;
    epoch.current += 1;
    setResources(null); setResourceError(null); setPreview(null); setDiff(null); setActionError(null);
    if (canRead && tab === 'files' && versionId && !isWorkflow) void getSkillResources(skillId, versionId).then(value => { if (active) setResources(value); })
      .catch(err => { if (active) setResourceError(message(err)); });
    return () => { active = false; };
  }, [skillId, versionId, retry, isWorkflow, canRead, tab]);

  const hasDecision = !!version?.output_schema?.decision_rules;
  useEffect(() => { if(versionId && !hasDecision && tab === 'decision') setTab('usage'); }, [versionId, hasDecision, tab]);
  useEffect(() => {
    let active = true; setDecision(null); setDecisionError('');
    if (versionId && hasDecision) void getDecisionRules(skillId, versionId).then(value => {if(active) setDecision(value.decision);}).catch(() => {if(active) setDecisionError('无法读取所选版本的评分规则，请重试。');});
    return () => {active=false;};
  }, [skillId, versionId, hasDecision, retry]);

  useEffect(() => {
    let active = true;
    setRuns(null); setRunError(null);
    if (versionId && tab === "runs") void listSkillRuns({ skill_id: skillId, skill_version_id: versionId, page, page_size: 10 })
      .then(value => { if (active) setRuns(value); }).catch(err => { if (active) setRunError(message(err)); });
    return () => { active = false; };
  }, [skillId, versionId, tab, page, retry]);

  useEffect(() => {
    let active = true;
    setTrial(null); setTrialError(null);
    setWorkflowTrials([]); setTrialLoading(false);
    if (isWorkflow) {
      if (versionId && canAuthor && tab === 'runs') {
        setTrialLoading(true);
        void listWorkflowV2TestRuns(skillId, versionId, isAdmin && trialArchived).then(value => {
          if (active && value.skill_id === skillId && value.version_id === versionId) setWorkflowTrials(value.items);
        }).catch(() => { if (active) setTrialError('发布前试跑暂时无法查看，或你没有访问权限。'); })
          .finally(() => { if (active) setTrialLoading(false); });
      }
      return () => { active = false; };
    }
    setSavedTrials([]); setTrialTotal(0);
    if (versionId && canAuthor && tab === 'runs') {
      setTrialLoading(true);
      const abort = new AbortController();
      void listSavedVersionPreviews(skillId, versionId, trialPage, abort.signal, isAdmin && trialArchived).then(value => {
        if (active) { setSavedTrials(value.items); setTrialTotal(value.total); }
      }).catch(() => { if (active) setTrialError('暂时无法读取发布前试跑。'); })
        .finally(() => { if (active) setTrialLoading(false); });
      return () => { active = false; abort.abort(); };
    }
    return () => { active = false; };
  }, [skillId, versionId, canAuthor, tab, retry, isWorkflow, trialPage, trialArchived, trialReload, isAdmin]);

  function refreshTrials() {
    setTrialPage(1);
    setTrialReload(value => value + 1);
  }

  useEffect(() => {setTrialPage(1);}, [skillId, versionId]);

  async function openTrial(runId: string) {
    const current = epoch.current; setTrial(null); setTrialError(null); setTrialLoading(true);
    try {
      const result = await getSavedVersionPreview(runId);
      if (current !== epoch.current) return;
      if (result.skill_id !== skillId || result.skill_version_id !== versionId || result.run_purpose !== 'studio_eval') {
        setTrialError('这次试跑与所选精确版本不一致。'); return;
      }
      setTrial(result);
    } catch { if (current === epoch.current) setTrialError('无法读取这次试跑，或你没有访问权限。'); }
    finally { if (current === epoch.current) setTrialLoading(false); }
  }

  function selectVersion(id: string) {
    epoch.current += 1; setPreview(null); setResources(null); setRuns(null); setTrial(null); setDiff(null);
    setPage(1); setVersionId(id);
    const url = new URL(window.location.href); url.searchParams.set("version_id", id);
    window.history.replaceState(window.history.state, "", url);
  }
  function openFile(item: SkillResourceItem) {
    if (typeof item.content === "string") setPreview({ title: String(item.path), content: item.content });
  }
  async function download() {
    const current = epoch.current; setDownloading(true); setActionError(null);
    try { await downloadSkillVersionBundle(skillId, versionId); }
    catch (err) { if (current === epoch.current) setActionError(message(err)); }
    finally { setDownloading(false); }
  }
  async function compare() {
    const current = epoch.current; setActionError(null);
    try { const result = await diffSkillVersionSnapshots(skillId, compareId, versionId); if (current === epoch.current) setDiff(result); }
    catch (err) { if (current === epoch.current) setActionError(message(err)); }
  }
  async function changeRelease(action: "rollback" | "auto", enabled?: boolean) {
    if (!version || !canAuthor || readOnly) return;
    setReleaseBusy(true); setActionError(null);
    try {
      if (action === "rollback") await rollbackSkillVersion(skillId, version.skill_version_id, rollbackReason.trim() || undefined);
      else await updateDefaultAgentAutoSelect(skillId, versionId, Boolean(enabled));
      const [detail, items] = await Promise.all([getSkillDetail(skillId), listSkillVersions(skillId)]);
      setSkill(detail); setVersions(items); setRollbackReason("");
    } catch (err) { setActionError(message(err)); }
    finally { setReleaseBusy(false); }
  }
  const selfHref = withStudioReturnTo(`/skills/${encodeURIComponent(skillId)}?version_id=${encodeURIComponent(versionId)}`, returnTo);

  return <>
    <Header fixed breadcrumbs={[{ label: "能力", href: returnTo }, { label: skill?.skill_name || "能力详情" }]} />
    <Main className="min-w-0 max-w-[1180px] space-y-5">
      {error ? <Card role="alert" className="p-5"><p>{error}</p><Button variant="outline" onClick={() => setRetry(value => value + 1)}>重新加载</Button></Card>
        : !skill ? <Card className="p-6" role="status">正在加载能力…</Card> : <>
        <section className="flex min-w-0 flex-col gap-4 sm:flex-row sm:justify-between">
          <div className="min-w-0"><h1 className="break-words text-page-title">{skill.skill_name}</h1><p className="mt-2 text-sm text-muted-foreground">{tab === 'usage' ? '查看适用范围和需要准备的材料。' : isWorkflow ? '查看流程步骤、固定版本与运行记录。' : '查看能力文件、版本与运行记录。'}</p></div>
          <div className="flex flex-wrap items-start gap-2">
            {tab !== "usage" && user && user.role !== "viewer" && skill.status !== "archived" && (isWorkflow ? version?.is_published : versions.some(item => item.is_published)) && <Button asChild><Link href={isWorkflow ? `/skills/${encodeURIComponent(skillId)}/run?skill_version_id=${encodeURIComponent(versionId)}` : getSkillPrimaryRunHref(skillId, skill.preferred_entry_shell, skill.launch_contract)}>运行已发布能力</Link></Button>}
            {canEdit && editorContract?.editor_url && <Button asChild variant="outline"><Link title={capabilityEditorLabel(editorContract)} href={withStudioReturnTo(editorContract.editor_url, selfHref)}>{editorContract.editor_kind === 'form' ? '继续编辑' : '专业编辑'}</Link></Button>}
          </div>
        </section>
        {user?.role === "viewer" && <p role="status" className="text-sm">当前账号只能查看，不能运行能力。</p>}
        {editorError && <p role="alert" className="text-sm">{editorError}</p>}
        {capabilityEditorBlockedLabel(editorContract?.blocked_reason) && <p role="status" className="text-sm">{capabilityEditorBlockedLabel(editorContract?.blocked_reason)}</p>}
        {canRead && tab !== "usage" && <div className="flex flex-wrap items-center gap-3">
          <label htmlFor="ability-version" className="text-sm">当前版本</label>
          <select id="ability-version" aria-label="当前版本" className="h-9 max-w-full min-w-0 rounded-md border bg-surface px-3 text-sm" value={versionId} onChange={event => selectVersion(event.target.value)}>
            {versions.map(item => <option key={item.skill_version_id} value={item.skill_version_id}>{versionOptionLabel(item)}</option>)}
          </select>
          {canExport && versionId && skill.execution_profile === "general_flexible" && !isWorkflow && <Button variant="outline" disabled={downloading || !version?.snapshot_digest} title={!version?.snapshot_digest ? "发布并保存目录后可下载" : undefined} onClick={() => void download()}>{downloading ? "正在下载…" : "下载目录包"}</Button>}
        </div>}
        {tab !== "usage" && !readOnly && canAuthor && version && <Card className="space-y-3 p-4">
          <h2 className="font-medium">发布设置</h2>
          <label className="flex items-center gap-2"><input type="checkbox" aria-label="对话自动选用" checked={Boolean(version.default_agent_auto_select_enabled)}
            disabled={user?.role !== "admin" || releaseBusy || !version.is_published || (!version.default_agent_auto_select_enabled && !version.default_agent_auto_select_eligible)}
            onChange={event => void changeRelease("auto", event.target.checked)} />对话自动选用</label>
          <p className="text-sm text-muted-foreground">开启后，对话可以自动选择这个已发布版本。不能开启时，请先确认能力已发布且可以用于对话。</p>
          {!version.is_published && version.snapshot_digest && <div className="flex flex-wrap items-center gap-2">
            <input aria-label="回滚原因" placeholder="回滚原因（选填）" className="rounded border p-2 text-sm" value={rollbackReason} onChange={event => setRollbackReason(event.target.value)} />
            <p className="text-xs text-muted-foreground">回滚会同时恢复该版的依据资料。无可验证资料快照的旧版需创建草稿、确认资料并重新试跑发布。</p>
            <Button variant="outline" disabled={releaseBusy} onClick={() => { if (window.confirm(`确定回滚到 ${version.version_label} 并恢复该版依据资料？`)) void changeRelease("rollback"); }}>回滚到此版本</Button>
          </div>}
        </Card>}
        {actionError && <p role="alert" className="break-words text-sm text-danger-fg">{actionError}</p>}
        {tab !== "usage" && !readOnly && canAuthor && version?.is_published && ((version.input_schema?.fields || []) as {type?: string}[]).some(field => field.type === 'encounter') &&
          <RecordBatchDraft key={`${skillId}:${versionId}`} skillId={skillId} versionId={versionId}
            entry={version.authoring_meta?.record_batch_entry as import('@/lib/api').RecordBatchEntry | undefined} />}
        {tab !== "usage" && versionId && canAuthor && ((version?.input_schema?.fields || []) as {type?: string}[]).some(field => field.type === 'encounter') &&
          <EncounterTrialReview key={versionId} skillId={skillId} versionId={versionId} showResult disabled={readOnly} />}
        {!versionId ? <EmptyState title="还没有保存的版本" description="保存版本后可查看能力文件与运行记录。" /> : <Tabs value={tab} onValueChange={setTab}>
          <TabsList className="w-full sm:w-fit">
            <TabsTrigger className="flex-1" value="usage">使用说明</TabsTrigger>
            {canRead && <TabsTrigger className="flex-1" value="files">{isWorkflow ? '流程步骤' : '能力文件'}</TabsTrigger>}
            {hasDecision && <TabsTrigger className="flex-1" value="decision">评分规则</TabsTrigger>}
            {canRead && <TabsTrigger className="flex-1" value="versions">版本</TabsTrigger>}
            <TabsTrigger className="flex-1" value="runs">运行记录</TabsTrigger>
          </TabsList>
          <TabsContent value="usage"><Card className="space-y-3 p-4">
            {skill.status === 'archived' ? <p role="status">{skill.archived_reason || '这个能力已下线，请在「能力」选择可用能力。'}</p> : <>
              <p className="whitespace-pre-wrap text-sm">{usageConfig?.description || skill.description || '请按运行页提示准备本次材料。'}</p>
              {table ? <><h2 className="font-medium">需要准备的材料</h2>
                <p className="text-sm">请准备 CSV 或 XLSX 表格，在运行页上传。</p>
                {usageConfig?.can_run && user?.role !== 'viewer' && tableTemplateHelp(usageConfig.table_columns ?? [])}
              </> : usageConfig && !tableBatchUnavailable && usageFields.length > 0 && <><h2 className="font-medium">需要准备的材料</h2>
                <ul className="list-disc space-y-1 pl-5 text-sm">{usageFields.map((field, index) =>
                  <li key={String(field.key ?? index)}>{String(field.label || '运行材料')}{field.required ? '（必填）' : '（选填）'}
                    {typeof field.description === 'string' && <>。{field.description}</>}
                    {typeof field.example === 'string' && <>。示例：{field.example}</>}
                  </li>)}</ul></>}
              {currentUsage && !usageConfig && <div className="flex items-center gap-3">
                <p role="alert" className="text-sm text-destructive">使用说明读取失败，可以重试。</p>
                <Button size="sm" variant="outline" onClick={() => setUsageAttempt(attempt => attempt + 1)}>重试读取说明</Button>
              </div>}
              {canOpenRun && <Button asChild><Link href={"/skills/" + encodeURIComponent(skillId) + "/run?skill_version_id=" + encodeURIComponent(versionId)}>打开运行页</Link></Button>}
              {describesRecordBatch && user && user.role !== 'viewer' &&
                <RecordBatchStatus key={`${user.user_id}:${versionId}`} skillId={skillId} versionId={versionId} />}
              {usageConfig?.can_run === false && usageConfig.block_message && <p role="status" className="text-sm">{usageConfig.block_message}</p>}
            </>}
          </Card></TabsContent>
          {canRead && <TabsContent value="files"><Card className="min-w-0 gap-3 p-4">
            {isWorkflow ? <><p className="mb-3 text-sm text-muted-foreground">流程按已保存的步骤调用固定版本能力，不使用能力目录包。</p><WorkflowCardDetail snapshot={version?.workflow_cards_display_snapshot} definition={canAuthor ? version?.compiled_dsl : undefined} /></> : resourceError ? <p role="alert">{resourceError}</p> : !resources ? <p role="status">正在加载文件…</p> : <SkillResourceTree key={versionId} skillName={skill.skill_name} versionLabel={version ? versionOptionLabel(version) : versionId} resources={resources} onOpenFile={openFile} />}
          </Card></TabsContent>}
          {hasDecision && <TabsContent value="decision"><Card className="p-4 space-y-3">
            {version && !version.is_published && version.snapshot_digest && versions.some(v => v.is_published) && <p role="status">正在查看历史版本，现在使用的是 {String(versions.find(v => v.is_published)?.published_at || versions.find(v => v.is_published)?.created_at).slice(0, 10)} 发布的版本</p>}
            {decisionError ? <p role="alert">{decisionError}</p> : decision ? <DecisionRulesView key={versionId} rules={decision} /> : <p role="status">正在读取评分规则…</p>}
          </Card></TabsContent>}
          {canRead && <TabsContent value="versions"><Card className="min-w-0 p-4">
            <div className="mb-4 flex flex-wrap gap-2"><select aria-label="对比版本" className="max-w-full rounded-md border bg-surface px-3 text-sm" value={compareId} onChange={event => setCompareId(event.target.value)}><option value="">选择已发布版本</option>{versions.filter(item => item.snapshot_digest && item.skill_version_id !== versionId).map(item => <option key={item.skill_version_id} value={item.skill_version_id}>{versionOptionLabel(item)}</option>)}</select><Button variant="outline" disabled={!compareId || !version?.snapshot_digest || compareId === versionId || user?.role === "viewer" || !canRead} onClick={() => void compare()}>对比当前版本</Button></div>
            <Table className="table-fixed"><TableHeader><TableRow><TableHead>版本</TableHead><TableHead className="w-28 text-right">操作</TableHead></TableRow></TableHeader><TableBody>{versions.map(item => <TableRow key={item.skill_version_id}><TableCell className="min-w-0"><p className="break-words text-sm font-medium">{item.version_label}</p><Badge variant={item.is_published ? "success" : "secondary"}>{versionState(item)}</Badge><p className="mt-1 break-words text-xs text-muted-foreground">{versionDate(item.created_at)}{item.release_note ? ` · ${item.release_note}` : ""}</p></TableCell><TableCell className="text-right"><Button size="sm" variant="ghost" onClick={() => { selectVersion(item.skill_version_id); setTab("files"); }}>{isWorkflow ? '查看步骤' : '查看文件'}</Button></TableCell></TableRow>)}</TableBody></Table>
          </Card></TabsContent>}
          <TabsContent value="runs"><Tabs defaultValue="production">
            <TabsList className="max-w-full"><TabsTrigger value="production">正式运行</TabsTrigger><TabsTrigger value="trial">发布前试跑</TabsTrigger></TabsList>
            <TabsContent value="production"><Card className="min-w-0 p-4">
              {runError ? <p role="alert">{runError}</p> : !runs ? <p role="status">正在加载运行记录…</p> : !runs.items.length ? <EmptyState title="暂无可查看的运行记录" description="这里只显示当前版本且你有权访问的正式运行。" /> : <><Table className="table-fixed"><TableHeader><TableRow><TableHead>运行记录</TableHead><TableHead className="w-28 text-right">操作</TableHead></TableRow></TableHeader><TableBody>{runs.items.map(run => <TableRow key={run.run_id}><TableCell className="min-w-0"><p className="break-words text-sm">{run.display_title || run.case_name}</p><p className="text-xs text-muted-foreground">{date(run.created_at)} · {statusLabels[run.status] || "状态未知"}</p></TableCell><TableCell className="text-right"><Button asChild size="sm" variant="ghost"><Link href={withStudioReturnTo(`/skill-runs/${encodeURIComponent(run.run_id)}`, selfHref)}>查看结果</Link></Button></TableCell></TableRow>)}</TableBody></Table><div className="mt-4 flex items-center justify-between gap-2"><Button variant="outline" disabled={page <= 1} onClick={() => setPage(value => value - 1)}>上一页</Button><span className="text-xs">第 {page} 页 · {runs.total} 条</span><Button variant="outline" disabled={page * 10 >= runs.total} onClick={() => setPage(value => value + 1)}>下一页</Button></div></>}
            </Card></TabsContent>
            <TabsContent value="trial"><Card className="min-w-0 space-y-3 p-4">
              {isAdmin && !readOnly && (
                <RunArchiveFilter archived={trialArchived} onChange={value => { setTrialPage(1); setTrialArchived(value); }} />
              )}
              {isWorkflow && <p className="text-sm text-muted-foreground">这里只显示当前精确版本且你有权查看的持久试跑记录。</p>}
              {isWorkflow && canAuthor && workflowTrials.map(item => <div key={item.run_id} className="flex items-center justify-between gap-3 rounded-md border p-3 text-sm">
                <p>发布前试跑 · {statusLabels[item.status] || '状态未知'} · {item.test_scope === 'full_workflow' ? '完整试跑' : item.test_scope === 'selected_step' ? '分步试跑' : item.test_scope === 'resume_from' ? '继续试跑' : '范围未记录'} · {item.started_at ? date(item.started_at) : '时间未记录'} · {item.run_id.slice(0, 8)}</p>
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" disabled={trialLoading} onClick={() => void openTrial(item.run_id)}>查看这次试跑</Button>
                  {isAdmin && !readOnly && item.can_archive && (
                    <RunArchiveAction runId={item.run_id} archivedAt={item.archived_at} onChanged={refreshTrials} />
                  )}
                </div>
              </div>)}
              {!isWorkflow && canAuthor && <SavedVersionTrialHistory items={savedTrials} total={trialTotal} page={trialPage}
                busy={trialLoading} onPage={setTrialPage} onOpen={runId => void openTrial(runId)}
                onArchiveChanged={isAdmin && !readOnly ? refreshTrials : undefined} />}
              {trialLoading && <p role="status">正在读取试跑记录…</p>}
              {trialError ? <p role="alert">{trialError}</p> : trial ? <><p className="mb-3 text-sm">发布前试跑 · {statusLabels[trial.status] || "状态未知"}</p><RunResultRenderer runPurpose="studio_eval" detail={{...previewRunResultDetail(trial), error: trial.error_text ? savedVersionPreviewErrorMessage(trial.error_text).replace(/结果契约/g, "输出要求").replace(/Deep Agent/g, "能力") : null}} sourceOwner={generalRunKnowledgeSourceOwner(trial.run_id)} /></> : trialLoading || savedTrials.length > 0 || workflowTrials.length > 0 ? null : <EmptyState title="暂无可查看的发布前试跑" description={isWorkflow ? "这里只显示当前精确版本且你有权查看的持久试跑记录。" : "这里只显示当前版本且你有权查看的试跑。"} />}</Card></TabsContent>
          </Tabs></TabsContent>
        </Tabs>}
      </>}
    </Main>
    <Dialog open={!!preview || !!diff} onOpenChange={open => { if (!open) { setPreview(null); setDiff(null); } }}><DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-3xl"><DialogHeader><DialogTitle className="break-all">{preview?.title || "版本对比"}</DialogTitle><DialogDescription>当前所选版本的只读内容</DialogDescription></DialogHeader><pre className="min-w-0 whitespace-pre-wrap break-all text-sm">{preview?.content || (diff && [`新增文件：${diff.added_files.join("、") || "无"}`, `移除文件：${diff.removed_files.join("、") || "无"}`, ...diff.changed_files.map(file => `修改文件：${file.name}\n${file.diff_summary}`)].join("\n\n"))}</pre></DialogContent></Dialog>
  </>;
}
