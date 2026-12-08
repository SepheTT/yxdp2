"use client";
import { tableTarget } from "@/components/skill-run/skill-run-launch";
import { tableTemplateHelp } from "@/components/skill-run/TableReviewPrepare";

import { DecisionRulesView } from "@/components/decision-rules/DecisionRulesView";
import type { DecisionRules } from "@/components/decision-rules/types";
import { getDecisionRules, getWorkspaceReviewReadiness, publishSkillVersion } from "@/lib/api";
import Link from "next/link";
import { ReviewChecklist } from "@/components/skill-studio/authoring-v3/WorkspaceReviewLoop";
import { EncounterTrialReview } from "./EncounterTrialReview";
import { ImportedSkillTrial } from "./ImportedSkillTrial";
import { RecordBatchDraft, RecordBatchStatus } from "./RecordBatchDraft";
import { useEffect, useRef, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { SkillResourceTree } from "./SkillResourceTree";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { RunArchiveAction, RunArchiveFilter } from "@/components/skill-run/RunArchiveControls";
import { SavedVersionTrialHistory } from "@/components/skill-run/SavedVersionTrialHistory";
import { WorkflowCardDetail } from '@/components/skill-studio/authoring/workflow-cards/WorkflowCardDetail';
import { listWorkflowV2TestRuns, type WorkflowV2TestRunSummary } from '@/lib/api';
import { canAccessProductCapability, matchProductCapability } from "@/lib/product-capabilities";
import { capabilityEditorLabel, capabilityEditorBlockedLabel } from '@/lib/capability-editor';
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { useAuth } from "@/lib/auth-context";
import {
  rollbackSkillVersion, updateDefaultAgentAutoSelect, ApiRequestError, diffSkillVersionSnapshots, downloadSkillVersionBundle, listSavedVersionPreviews, type SavedVersionPreviewHistoryItem,
  getFeatureFlagsResult, getSkillDetail, getSkillResources, getCapabilityEditor, getSkillRunConfigV2, listSkillRuns, listSkillVersions,
  type SkillRunConfigV2, type ReviewListResponse, type SkillItem, type SkillResourceItem,
  type SkillResourcesResponse, type SkillVersion, type SnapshotDiff, type CapabilityLibraryItem,
} from "@/lib/api";
import { normalizeStudioReturnHref, withStudioReturnTo } from "@/lib/skill-studio-navigation";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { formatVersionDate, formatVersionDisplay } from "@/lib/version-label";
import { readCardsDisplaySnapshot } from "@/components/skill-studio/authoring/workflow-cards/workflow-card-run-projection";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";

const message = (error: unknown) => error instanceof ApiRequestError
  ? error.message
  : "暂时无法加载，请稍后重试。";
const versionState = (version: SkillVersion) => version.is_published ? "当前发布" : (version.published_version_number || version.snapshot_digest || version.published_at) ? "历史发布" : "草稿";

function WorkspaceApproval({skillId, versionId, reportHref, onPublished, showPublish = true}: {
  skillId: string; versionId: string; reportHref: (runId: string) => string; onPublished: () => void; showPublish?: boolean;
}) {
  const [ready, setReady] = useState<Awaited<ReturnType<typeof getWorkspaceReviewReadiness>>>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    void getWorkspaceReviewReadiness(skillId, versionId).then(value => { if (alive) setReady(value); })
      .catch(() => undefined);
    return () => { alive = false; };
  }, [skillId, versionId]);
  if (!ready) return null;
  return <Card className="space-y-3 p-4">
    <h2 className="font-medium">发布前核对试跑</h2>
    <p>{ready.message}</p>
    {ready.run_id && <Link className="text-primary underline" href={reportHref(ready.run_id)}>查看提交的试跑</Link>}
    {ready.legacy_notice && ready.legacy_notice !== ready.message && <p className="text-sm text-muted-foreground">{ready.legacy_notice}</p>}
    {ready.review_items && (!ready.legacy_notice || ready.review_items.length > 0) && <ReviewChecklist items={ready.review_items} />}
    {ready.limits?.map(limit => <p key={limit} className="text-sm text-muted-foreground">{limit}</p>)}
    {error && <p role="alert">{error}</p>}
    {showPublish && ready.ready && ready.run_id && ready.review_digest && <Button disabled={busy} onClick={() => {
      setBusy(true);
      setError("");
      void publishSkillVersion(skillId, versionId, undefined, ready.run_id, ready.review_digest).then(result => {
        if (result.warnings?.length) setError(result.warnings.join("。"));
        onPublished();
      }).catch(() => setError("提交的试跑已变化或发布未完成，请刷新后核对。")).finally(() => setBusy(false));
    }}>确认并发布本版</Button>}
  </Card>;
}
const workspaceVersion = (version?: SkillVersion | null) =>
  Boolean((version?.authoring_meta?.form_source as { workspace_root_id?: string } | undefined)?.workspace_root_id);
const date = (value: string) => new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });

function versionDisplay(item: SkillVersion, config?: SkillRunConfigV2 | null) {
  const configuredNumber = config?.selected_version_id === item.skill_version_id ? config?.selected_version_number : undefined;
  return formatVersionDisplay({ versionNumber: item.published_version_number ?? configuredNumber, createdAt: item.created_at })
    ?? formatVersionDate(item.published_at);
}

function versionOption(item: SkillVersion, config?: SkillRunConfigV2 | null) {
  const name = versionDisplay(item, config);
  const state = versionState(item);
  const draftTime = state === "草稿" && formatVersionDate(item.created_at) ? date(item.created_at) : null;
  return [name, state, draftTime].filter(Boolean).join(" · ");
}

function inputFields(version?: SkillVersion) {
  const fields = version?.input_schema?.fields;
  return Array.isArray(fields) ? fields as Array<Record<string, unknown>> : [];
}

const machineReleaseNote = (note: string) => /^\s*(?:content\s+release|content-|package-|authoring-revise\b)/i.test(note);

const USAGE_SUMMARY_LIMIT = 120;

/** The usage tab shows the opening of the saved description; the whole text stays one click away. */
function UsageDescription({ text }: { text: string }) {
  const whole = text.trim();
  const first = whole.split(/\n\s*\n/)[0].trim();
  const stop = first.lastIndexOf("。", USAGE_SUMMARY_LIMIT);
  const summary = first.length <= USAGE_SUMMARY_LIMIT ? first
    : stop > 0 ? first.slice(0, stop + 1) : `${first.slice(0, USAGE_SUMMARY_LIMIT)}…`;
  if (summary === whole) return <MarkdownRenderer content={whole} />;
  return <>
    <MarkdownRenderer content={summary} />
    <details className="text-sm">
      <summary className="cursor-pointer text-primary">查看完整要求</summary>
      <div className="mt-2"><MarkdownRenderer content={whole} /></div>
    </details>
  </>;
}

export function SkillDetailPage({ readOnly = false }: { readOnly?: boolean } = {}) {
  const { skillId } = useParams<{ skillId: string }>();
  const query = useSearchParams();
  const { user } = useAuth();
  const requestedTab = query.get("tab");
  const requestedVersionId = query.get("version_id");
  const requestedMaintenanceId = query.get("manage_version_id");
  const returnTo = normalizeStudioReturnHref(query.get("return_to") || query.get("returnTo") || "/my-skills");
  const [studioEnabled, setStudioEnabled] = useState(false);
  useEffect(() => { let active = true; void getFeatureFlagsResult().then(result => { if (active) setStudioEnabled(result.flags.skill_studio); }).catch(() => {}); return () => { active = false; }; }, []);
  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [versionId, setVersionId] = useState("");
  const [editor, setEditor] = useState<{ versionId: string; contract: CapabilityLibraryItem['authoring'] } | null>(null);
  const [editorError, setEditorError] = useState<string | null>(null);
  const [tabChoice, setTab] = useState(requestedTab ?? "usage");
  useEffect(() => { setTab(requestedTab ?? "usage"); }, [skillId, requestedTab]);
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
  const [trialsOpen, setTrialsOpen] = useState(false);
  const [savedTrials, setSavedTrials] = useState<SavedVersionPreviewHistoryItem[]>([]);
  const [trialPage, setTrialPage] = useState(1);
  const [trialArchived, setTrialArchived] = useState(false);
  const [trialReload, setTrialReload] = useState(0);
  const isAdmin = user?.role === "admin";
  const [trialTotal, setTrialTotal] = useState(0);
  const [workflowTrials, setWorkflowTrials] = useState<WorkflowV2TestRunSummary[]>([]);
  const [trialLoading, setTrialLoading] = useState(false);
  const [trialError, setTrialError] = useState<string | null>(null);
  const [runPage, setRunPage] = useState(() => ({ skillId, page: Math.max(1, Number.parseInt(query.get("run_page") ?? "", 10) || 1) }));
  const page = runPage.skillId === skillId ? runPage.page : 1;
  const [runAttempt, setRunAttempt] = useState(0);
  const [preview, setPreview] = useState<{ title: string; content: string } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [importPublication, setImportPublication] = useState<{ skillId: string; versionId: string; notice: string }>();
  const [downloading, setDownloading] = useState(false);
  const [releaseBusy, setReleaseBusy] = useState(false);
  const [rollbackReason, setRollbackReason] = useState("");
  const [compareId, setCompareId] = useState("");
  const [diff, setDiff] = useState<SnapshotDiff | null>(null);
  const epoch = useRef(0);
  const currentSkillId = useRef(skillId);
  currentSkillId.current = skillId;
  const version = versions.find(item => item.skill_version_id === versionId);
  const isWorkflow = skill?.skill_kind === 'workflow' || skill?.skill_category === 'workflow'
    || version?.runtime_mode === 'workflow' || version?.compiled_dsl?.format === 'general_workflow_v2';
  const canAuthor = !!skill && (user?.role === "admin" || (user?.role === "member" && (skill.owner_user_id || skill.updated_by) === user.user_id));
  const editorContract = editor?.versionId === versionId ? editor.contract : null;
  const canTrialImport = !readOnly && canAuthor && studioEnabled && version && versionState(version) === "草稿"
    && editorContract?.trial_import_version_id === versionId;
  const editorEntry = editorContract?.editor_url ? matchProductCapability(editorContract.editor_url.split('?')[0]) : undefined;
  const canEdit = !readOnly && canAuthor && studioEnabled && !!editorEntry && !!user && canAccessProductCapability(editorEntry, { role: user.role === "admin" ? "admin" : "member", accessProfile: user.access_profile, featureFlags: { skill_studio: studioEnabled } });
  const canExport = !!skill && (user?.role === "admin" || (skill.owner_user_id || skill.updated_by) === user?.user_id);
  const canRead = !!skill && !!user && (user.role === "admin" || (skill.owner_user_id || skill.updated_by) === user.user_id);

  const canLoadRuns = skill?.skill_id === skillId && !error;
  const tab = tabChoice === "runs" || tabChoice === "decision" || Boolean(versionId) && canRead && (tabChoice === "files" || tabChoice === "versions")
    ? tabChoice : "usage";
  const requestedVersion = versions.find(item => item.skill_version_id === requestedVersionId);
  const publishedVersion = versions.find(item => item.is_published);
  const hasReleaseNotes = versions.some(item => item.release_note?.trim()
    && (user?.role === "admin" || !machineReleaseNote(item.release_note)));
  const currentNumber = publishedVersion?.published_version_number;
  const hasNewerHistoricalVersion = currentNumber != null
    && versions.some(item => !item.is_published && (item.published_version_number ?? 0) > currentNumber);
  const runTarget = requestedVersion?.is_published ? requestedVersion : publishedVersion;
  const runTargetVersionId = runTarget?.skill_version_id;
  const usageKey = JSON.stringify([user?.user_id, user?.role, skillId, runTargetVersionId, usageAttempt]);
  const currentUsage = usageResult?.key === usageKey ? usageResult : null;
  const usageConfig = currentUsage?.config;
  const canOpenRun = Boolean(user && user.role !== "viewer" && skill?.status !== "archived" && runTargetVersionId && usageConfig?.can_run);
  const primaryHref = getSkillPrimaryRunHref(skillId, skill?.preferred_entry_shell, skill?.launch_contract);
  const runHref = runTargetVersionId && primaryHref !== "/chat"
    ? `/skills/${encodeURIComponent(skillId)}/run?skill_version_id=${encodeURIComponent(runTargetVersionId)}` : primaryHref;
  const savedFields = inputFields(runTarget ?? version);
  const usageFields = usageConfig?.input_schema?.fields || savedFields;
  const table = usageConfig && tableTarget(usageConfig);
  const tableBatchUnavailable = usageConfig?.can_run === false && usageConfig.block_reason === "table_batch_unavailable";
  const describesRecordBatch = !table && Boolean(runTargetVersionId) && [...usageFields, ...savedFields].some(field => field.type === "encounter");
  const hasEncounterInput = inputFields(version).some(field => field.type === "encounter");
  const initialDraft = requestedVersion && !requestedVersion.is_published
    && inputFields(requestedVersion).some(field => field.type === "encounter") ? requestedVersion : null;

  useEffect(() => {
    if (!runTargetVersionId || !user?.user_id || error) return;
    let active = true;
    void getSkillRunConfigV2(skillId, runTargetVersionId)
      .then(config => {
        if (active) setUsageResult({ key: usageKey, config: config.selected_version_id === runTargetVersionId ? config : null });
      })
      .catch(() => { if (active) setUsageResult({ key: usageKey, config: null }); });
    return () => { active = false; };
  }, [skillId, runTargetVersionId, usageKey, user?.user_id, error, retry]);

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
      if (requestedVersionId && !items.some(item => item.skill_version_id === requestedVersionId)) {
        setError("找不到所选版本，请从能力列表重新打开。"); return;
      }
      const maintenanceId = items.find(item => item.skill_version_id === requestedMaintenanceId)?.skill_version_id;
      setVersionId(maintenanceId || requestedVersionId || items.find(item => item.is_published)?.skill_version_id || items[0]?.skill_version_id || "");
    }).catch(err => { if (active) setError(message(err)); });
    return () => { active = false; };
  }, [skillId, requestedVersionId, requestedMaintenanceId, retry]);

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
    if (canLoadRuns && tab === "runs" && user?.user_id) void listSkillRuns({ skill_id: skillId, page, page_size: 10 })
      .then(value => { if (active) setRuns(value); }).catch(err => { if (active) setRunError(message(err)); });
    return () => { active = false; };
  }, [skillId, tab, page, retry, runAttempt, user?.user_id, user?.role, canLoadRuns]);

  useEffect(() => {
    let active = true;
    setTrialError(null);
    setWorkflowTrials([]); setTrialLoading(false);
    if (isWorkflow) {
      if (versionId && canAuthor && tab === 'runs' && trialsOpen) {
        setTrialLoading(true);
        void listWorkflowV2TestRuns(skillId, versionId, isAdmin && trialArchived).then(value => {
          if (active && value.skill_id === skillId && value.version_id === versionId) setWorkflowTrials(value.items);
        }).catch(() => { if (active) setTrialError('发布前试跑暂时无法查看，或你没有访问权限。'); })
          .finally(() => { if (active) setTrialLoading(false); });
      }
      return () => { active = false; };
    }
    setSavedTrials([]); setTrialTotal(0);
    if (versionId && canAuthor && tab === 'runs' && trialsOpen) {
      setTrialLoading(true);
      const abort = new AbortController();
      void listSavedVersionPreviews(skillId, versionId, trialPage, abort.signal, isAdmin && trialArchived).then(value => {
        if (active) { setSavedTrials(value.items); setTrialTotal(value.total); }
      }).catch(() => { if (active) setTrialError('暂时无法读取发布前试跑。'); })
        .finally(() => { if (active) setTrialLoading(false); });
      return () => { active = false; abort.abort(); };
    }
    return () => { active = false; };
  }, [skillId, versionId, canAuthor, tab, retry, isWorkflow, trialPage, trialsOpen, trialArchived, trialReload, isAdmin]);

  function refreshTrials() {
    setTrialPage(1);
    setTrialReload(value => value + 1);
  }

  useEffect(() => {setTrialPage(1);}, [skillId, versionId]);

  function selectVersion(id: string) {
    epoch.current += 1;
    setPreview(null); setResources(null); setDiff(null); setCompareId(""); setRollbackReason("");
    setTrialPage(1);
    setVersionId(id);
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
      setUsageAttempt(value => value + 1);
    } catch (err) {
      const missingReference = err instanceof Error && /无可验证.{0,8}快照/.test(err.message);
      setActionError(missingReference ? "这版没有可验证的依据资料。请创建草稿，确认资料后重新试跑并发布。" : message(err));
    } finally { setReleaseBusy(false); }
  }
  function detailHref(activeTab: string) {
    const params = new URLSearchParams({ tab: activeTab });
    if (requestedVersionId) params.set("version_id", requestedVersionId);
    if (versionId && canRead) params.set("manage_version_id", versionId);
    if (activeTab === "runs" && page > 1) params.set("run_page", String(page));
    return withStudioReturnTo(`/skills/${encodeURIComponent(skillId)}?${params}`, returnTo);
  }
  const selfHref = detailHref(tab);
  function trialHref(runId: string, trialVersionId = versionId, activeTab = tab) {
    const params = new URLSearchParams({ version_id: trialVersionId });
    if (readOnly) params.set("view", "readonly");
    return withStudioReturnTo(`/skills/${encodeURIComponent(skillId)}/trials/${encodeURIComponent(runId)}?${params}`, detailHref(activeTab));
  }
  const workflowSteps = readCardsDisplaySnapshot(version?.workflow_cards_display_snapshot);
  const blockedEditor = editorContract?.blocked_reason;
  const editorNotice = blockedEditor === "content_release_managed" ? "请在原平台修改，再发布新版。" : capabilityEditorBlockedLabel(blockedEditor);

  return <>
    <Header fixed breadcrumbs={[{ label: "能力", href: returnTo }, { label: skill?.skill_name || "能力详情" }]} />
    <Main className="min-w-0 max-w-[1180px] space-y-5">
      {error ? <Card role="alert" className="p-5"><p>{error}</p><Button variant="outline" onClick={() => setRetry(value => value + 1)}>重新加载</Button></Card>
        : !skill ? <Card className="p-6" role="status">正在加载能力…</Card> : <>
        <section className="flex min-w-0 flex-col gap-4 sm:flex-row sm:justify-between">
          <div className="min-w-0"><h1 className="break-words text-page-title">{skill.skill_name}</h1></div>
          <div className="flex flex-wrap items-start gap-2">
            {canOpenRun && <Button asChild><Link href={runHref}>开始使用</Link></Button>}
            {canEdit && editorContract?.editor_url && <Button asChild variant="outline"><Link title={capabilityEditorLabel(editorContract)} href={withStudioReturnTo(editorContract.editor_url, selfHref)}>{editorContract.editor_kind === 'form' ? '继续编辑' : editorContract.editor_kind === 'workflow_v2' ? '查看流程步骤' : '专业编辑'}</Link></Button>}
          </div>
        </section>
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList className="w-full sm:w-fit">
            <TabsTrigger className="flex-1" value="usage">使用说明</TabsTrigger>
            {canRead && versionId && <TabsTrigger className="flex-1" value="files">{isWorkflow ? "流程步骤" : "技能内容"}</TabsTrigger>}
            {hasDecision && <TabsTrigger className="flex-1" value="decision">评分规则</TabsTrigger>}
            {canRead && versionId && <TabsTrigger className="flex-1" value="versions">版本</TabsTrigger>}
            <TabsTrigger className="flex-1" value="runs">运行记录</TabsTrigger>
          </TabsList>
          {user?.role === "viewer" && <p role="status" className="mt-3 text-sm">当前账号只能查看，不能运行能力。</p>}
          {importPublication?.skillId === skillId && importPublication.versionId === versionId
            && <p role="status" className="mt-3 text-sm">{importPublication.notice}</p>}
          {canTrialImport && <ImportedSkillTrial key={`${user?.user_id}:${user?.role}:${versionId}`} config={{
            skill_id: skillId, skill_name: skill.skill_name, skill_code: skill.skill_code,
            skill_category: skill.skill_category, skill_scope: version.skill_scope ?? "general",
            selected_version_id: versionId, input_schema: { fields: inputFields(version) },
            workflow_format: version.compiled_dsl?.format === "general_workflow_v2" ? "general_workflow_v2" : undefined,
            skill_config_json: version.skill_config ?? {}, output_schema_json: version.output_schema,
            launch_contract: version.launch_contract,
          }} reportHref={runId => trialHref(runId)}
          onPublished={notice => {
            setImportPublication({ skillId, versionId, notice });
            void Promise.all([getSkillDetail(skillId), listSkillVersions(skillId)]).then(([updated, items]) => {
              if (currentSkillId.current !== skillId) return;
              setSkill(updated);
              setVersions(items);
              setUsageAttempt(value => value + 1);
            }).catch(() => { if (currentSkillId.current === skillId) setRetry(value => value + 1); });
          }} />}
          {tab !== "versions" && canAuthor && initialDraft && !canTrialImport && <EncounterTrialReview
            key={`${user?.user_id}:${initialDraft.skill_version_id}`} skillId={skillId} versionId={initialDraft.skill_version_id}
            summaryOnly pendingOnly reportHref={runId => trialHref(runId, initialDraft.skill_version_id)} />}
          <TabsContent value="usage"><Card className="space-y-3 p-4">
            {skill.status === 'archived' ? <p role="status">{skill.archived_reason || '这个能力已下线，请在「能力」选择可用能力。'}</p> : <>
              <h2 className="font-medium">用途</h2>
              <UsageDescription text={usageConfig?.description || skill.description || "请按运行页提示准备本次材料。"} />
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
              {describesRecordBatch && user && user.role !== "viewer" && runTargetVersionId &&
                <RecordBatchStatus key={`${user.user_id}:${runTargetVersionId}`} skillId={skillId} versionId={runTargetVersionId} />}
              {usageConfig?.can_run === false && usageConfig.block_message && <p role="status" className="text-sm">{usageConfig.block_message}</p>}
            </>}
          </Card></TabsContent>
          {canRead && <TabsContent value="files"><Card className="min-w-0 gap-3 p-4">
            {isWorkflow ? workflowSteps ? <>
              <h2 className="font-medium">流程步骤</h2>
              <ol className="space-y-2 text-sm">{workflowSteps.steps.map(step =>
                <li key={step.step_id} className="rounded-md border p-3">{step.label} · {step.skill_name}</li>)}</ol>
              <AdminTechnicalDetails>{() => <ul>{workflowSteps.steps.map(step =>
                <li key={step.step_id}>{step.label} · {step.version_label} · {step.skill_version_id}</li>)}</ul>}</AdminTechnicalDetails>
            </> : <WorkflowCardDetail definition={canAuthor ? version?.compiled_dsl : undefined} />
              : resourceError ? <p role="alert">{resourceError}</p> : !resources ? <p role="status">正在加载文件…</p>
              : <SkillResourceTree key={versionId} skillName={skill.skill_name} versionLabel={version ? versionOption(version, usageConfig) : "能力资料"} resources={resources} onOpenFile={openFile} />}
          </Card></TabsContent>}
          {hasDecision && <TabsContent value="decision"><Card className="p-4 space-y-3">
            {version && !version.is_published && version.snapshot_digest && publishedVersion && <p role="status">正在查看历史版本，当前发布：{versionDisplay(publishedVersion, usageConfig) ?? "已发布版本"}</p>}
            {decisionError ? <p role="alert">{decisionError}</p> : decision ? <DecisionRulesView key={versionId} rules={decision} /> : <p role="status">正在读取评分规则…</p>}
          </Card></TabsContent>}
          {canRead && <TabsContent value="versions" className="space-y-3">
            <Card className="min-w-0 space-y-3 p-4">
              <div className="flex flex-wrap items-center gap-3">
                <label htmlFor="ability-version" className="text-sm">查看的版本</label>
                <select id="ability-version" className="h-9 max-w-full rounded-md border bg-surface px-3 text-sm" value={versionId} onChange={event => selectVersion(event.target.value)}>
                  {versions.map(item => <option key={item.skill_version_id} value={item.skill_version_id}>{versionOption(item, usageConfig)}</option>)}
                </select>
                {canExport && version?.snapshot_digest && skill.execution_profile === "general_flexible" && !isWorkflow &&
                  <Button variant="outline" disabled={downloading} onClick={() => void download()}>{downloading ? "正在下载…" : "下载技能内容"}</Button>}
              </div>
              <div className="flex flex-wrap gap-2">
                <select aria-label="对比版本" className="max-w-full rounded-md border bg-surface px-3 text-sm" value={compareId} onChange={event => setCompareId(event.target.value)}>
                  <option value="">选择已发布版本</option>
                  {versions.filter(item => item.snapshot_digest && item.skill_version_id !== versionId).map(item => <option key={item.skill_version_id} value={item.skill_version_id}>{versionOption(item, usageConfig)}</option>)}
                </select>
                <Button variant="outline" disabled={!compareId || !version?.snapshot_digest || user?.role === "viewer"} onClick={() => void compare()}>对比选定版本</Button>
              </div>
              {publishedVersion && (publishedVersion.current_release_rolled_back || hasNewerHistoricalVersion) &&
                <p className="text-sm text-muted-foreground">
                  当前使用{currentNumber ? `第 ${currentNumber} 版` : "已发布版本"}{publishedVersion.current_release_rolled_back
                    ? "（已回滚）" : "。历史列表也包含后来曾发布的版本"}。
                </p>}
              <Table><TableHeader><TableRow><TableHead>版本</TableHead>{hasReleaseNotes && <TableHead>改动</TableHead>}<TableHead className="text-right">操作</TableHead></TableRow></TableHeader>
                <TableBody>{versions.map(item => <TableRow key={item.skill_version_id}>
                  <TableCell>
                    {versionDisplay(item, usageConfig) && <p className="text-sm font-medium">{versionDisplay(item, usageConfig)}</p>}
                    <Badge variant="outline">{versionState(item)}</Badge>
                    {versionState(item) === "草稿" && formatVersionDate(item.created_at) && <p className="mt-1 text-xs text-muted-foreground">{date(item.created_at)}</p>}
                  </TableCell>
                  {hasReleaseNotes && <TableCell>{item.release_note?.trim() && (machineReleaseNote(item.release_note)
                    ? <AdminTechnicalDetails>{() => <p>{item.release_note}</p>}</AdminTechnicalDetails>
                    : <MarkdownRenderer content={item.release_note} />)}</TableCell>}
                  <TableCell className="text-right"><Button size="sm" variant="ghost" onClick={() => { selectVersion(item.skill_version_id); setTab("files"); }}>{isWorkflow ? "查看步骤" : "查看文件"}</Button></TableCell>
                </TableRow>)}</TableBody>
              </Table>
              {editorNotice && <p role="status" className="text-sm">{editorNotice}</p>}
              {editorError && <p role="alert" className="text-sm">{editorError}</p>}
            </Card>
            {actionError && <p role="alert" className="break-words text-sm text-danger-fg">{actionError}</p>}
            {!readOnly && canAuthor && version && (version.is_published || version.snapshot_digest) && <Card className="space-y-3 p-4">
              <h2 className="font-medium">发布设置</h2>
              {version.is_published && <label className="flex items-center gap-2"><input type="checkbox" aria-label="对话自动选用" checked={Boolean(version.default_agent_auto_select_enabled)}
                disabled={user?.role !== "admin" || releaseBusy || (!version.default_agent_auto_select_enabled && !version.default_agent_auto_select_eligible)}
                onChange={event => void changeRelease("auto", event.target.checked)} />对话自动选用</label>}
              {!version.is_published && version.snapshot_digest
                && (isAdmin || !(workspaceVersion(version) || workspaceVersion(publishedVersion))) && <div className="flex flex-wrap items-center gap-2">
                <input aria-label="回滚原因" placeholder="回滚原因（选填）" className="rounded border p-2 text-sm" value={rollbackReason} onChange={event => setRollbackReason(event.target.value)} />
                <p className="text-xs text-muted-foreground">回滚会同时恢复该版的依据资料。无可验证资料快照的旧版需创建草稿、确认资料并重新试跑发布。</p>
                <Button variant="outline" disabled={releaseBusy} onClick={() => { if (window.confirm(`确定回滚到${versionDisplay(version, usageConfig) ?? "该历史版本"}并恢复该版依据资料？`)) void changeRelease("rollback"); }}>回滚到此版本</Button>
              </div>}
              {version.is_published && hasEncounterInput && <RecordBatchDraft key={`${skillId}:${versionId}`} skillId={skillId} versionId={versionId}
                entry={version.authoring_meta?.record_batch_entry as import("@/lib/api").RecordBatchEntry | undefined} />}
            </Card>}
            {canAuthor && hasEncounterInput && !canTrialImport && <EncounterTrialReview
              key={`${user?.user_id}:${versionId}`} skillId={skillId} versionId={versionId} summaryOnly reportHref={runId => trialHref(runId)} />}
            {!readOnly && isAdmin && version && !version.is_published && !version.snapshot_digest && workspaceVersion(version) &&
              <WorkspaceApproval key={versionId} skillId={skillId} versionId={versionId} reportHref={trialHref} showPublish={!hasEncounterInput}
                onPublished={() => window.location.reload()} />}
          </TabsContent>}
          <TabsContent value="runs" className="space-y-3">
            <Card className="min-w-0 p-4">
              {runError ? <div className="flex items-center gap-2"><p role="alert">{runError}</p><Button variant="outline" onClick={() => setRunAttempt(value => value + 1)}>重试</Button></div>
                : !runs ? <p role="status">正在加载运行记录…</p>
                : !runs.items.length ? <p className="p-4 text-sm text-muted-foreground">还没有可查看的运行</p>
                : <><Table><TableHeader><TableRow><TableHead>运行时间</TableHead><TableHead>材料</TableHead><TableHead>能力版本</TableHead><TableHead>结果</TableHead><TableHead className="text-right">操作</TableHead></TableRow></TableHeader>
                  <TableBody>{runs.items.map((run: ReviewListResponse["items"][number]) => <TableRow key={run.run_id}>
                    <TableCell>{date(run.created_at)}</TableCell><TableCell>{run.display_subtitle || run.display_title || run.case_name}</TableCell>
                    <TableCell>{formatVersionDisplay({ versionNumber: run.capability_version_number, createdAt: run.capability_version_created_at }) ?? formatVersionDate(run.capability_version_published_at) ?? "—"}</TableCell>
                    <TableCell><RunResultStatusBadge run={run} /></TableCell>
                    <TableCell className="text-right"><Button asChild size="sm" variant="ghost"><Link href={withStudioReturnTo(`/skill-runs/${encodeURIComponent(run.run_id)}`, selfHref)}>查看结果</Link></Button></TableCell>
                  </TableRow>)}</TableBody></Table>
                  <div className="mt-4 flex items-center justify-between gap-2">
                    <Button variant="outline" disabled={page <= 1} onClick={() => setRunPage({ skillId, page: page - 1 })}>上一页</Button>
                    <span className="text-xs">第 {page} 页 · {runs.total} 条</span>
                    <Button variant="outline" disabled={page * 10 >= runs.total} onClick={() => setRunPage({ skillId, page: page + 1 })}>下一页</Button>
                  </div></>}
            </Card>
            {canAuthor && versionId && <details className="rounded-md border bg-surface p-4" open={trialsOpen} onToggle={event => setTrialsOpen(event.currentTarget.open)}>
              <summary className="cursor-pointer font-medium">发布前试跑</summary>
              {trialsOpen && <div className="mt-3 space-y-3">
                {isAdmin && !readOnly && (
                  <RunArchiveFilter archived={trialArchived} onChange={value => { setTrialPage(1); setTrialArchived(value); }} />
                )}
                {workflowTrials.map(item => <div key={item.run_id} className="flex items-center justify-between gap-3 rounded-md border p-3 text-sm">
                  <div className="flex items-center gap-2"><RunResultStatusBadge run={item} />{item.test_scope === "full_workflow" ? "完整试跑" : item.test_scope === "selected_step" ? "分步试跑" : item.test_scope === "resume_from" ? "继续试跑" : "范围未记录"} · {item.started_at ? date(item.started_at) : "时间未记录"}</div>
                  <div className="flex gap-2">
                    <Button asChild variant="outline" size="sm"><Link href={trialHref(item.run_id)}>查看这次试跑</Link></Button>
                    {isAdmin && !readOnly && item.can_archive &&
                      <RunArchiveAction runId={item.run_id} archivedAt={item.archived_at} onChanged={refreshTrials} />}
                  </div>
                </div>)}
                {!isWorkflow && <SavedVersionTrialHistory items={savedTrials} total={trialTotal} page={trialPage}
                  busy={trialLoading} onPage={setTrialPage} hrefForRun={trialHref}
                  onArchiveChanged={isAdmin && !readOnly ? refreshTrials : undefined} />}
                {trialLoading ? <p role="status">正在读取试跑记录…</p> : trialError ? <p role="alert">{trialError}</p>
                  : !savedTrials.length && !workflowTrials.length ? <p className="text-sm text-muted-foreground">这版暂无可查看的试跑</p> : null}
              </div>}
            </details>}
          </TabsContent>
        </Tabs>
      </>}
    </Main>
    <Dialog open={!!preview || !!diff} onOpenChange={open => { if (!open) { setPreview(null); setDiff(null); } }}><DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-3xl"><DialogHeader><DialogTitle className="break-all">{preview?.title || "版本对比"}</DialogTitle><DialogDescription>当前所选版本的只读内容</DialogDescription></DialogHeader><pre className="min-w-0 whitespace-pre-wrap break-all text-sm">{preview?.content || (diff && [`新增文件：${diff.added_files.join("、") || "无"}`, `移除文件：${diff.removed_files.join("、") || "无"}`, ...diff.changed_files.map(file => `修改文件：${file.name}\n${file.diff_summary}`)].join("\n\n"))}</pre></DialogContent></Dialog>
  </>;
}
