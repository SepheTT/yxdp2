"use client";
import { normalizeRunReturnHref } from "@/lib/skill-studio-navigation";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { KeyRound, Loader2, RefreshCcw, Search, Settings2, ShieldAlert, Wrench } from "lucide-react";
import { toast } from "sonner";
import {
  cleanupExternalArtifactOrphans,
  failAdminExternalRun,
  getAdminExternalExposure,
  getExternalExposureReadiness,
  inspectAdminExternalRun,
  listAdminExternalExposures,
  listAdminExternalRuns,
  listExternalExposureReadiness,
  retryAdminExternalRun,
  rotateAdminExternalExposureKey,
  updateAdminExternalExposure,
  type AdminExternalExposure,
  type AdminExternalRunInspection,
  type AdminExternalRunSummary,
  type ExternalExposureReadiness,
} from "@/lib/api";
import { RunArchiveAction, RunArchiveFilter } from "@/components/skill-run/RunArchiveControls";
import { ExternalRunResultView } from "@/components/external-runs/ExternalRunResultView";
import { externalBlockerLabel, externalReadinessCounts, externalReadinessLabel, filePolicySummary, internalRunHref } from "@/lib/external-facade";
import { getStatusLabel } from "@/lib/i18n/status-map";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

const STATUS_OPTIONS = [
  { value: "__all__", label: "全部状态" },
  { value: "ready", label: "可开放" },
  { value: "setup_required", label: "需配置" },
  { value: "blocked", label: "已阻断" },
  { value: "unsupported", label: "暂不支持" },
];

const EXPOSURE_STATUS_OPTIONS = [
  { value: "__all__", label: "全部配置" },
  { value: "active", label: "已启用" },
  { value: "suspended", label: "已暂停" },
  { value: "archived", label: "已归档" },
];

const RUN_STATUS_OPTIONS = [
  { value: "__all__", label: "全部运行" },
  { value: "accepted", label: "已受理" },
  { value: "running", label: "运行中" },
  { value: "succeeded", label: "已完成" },
  { value: "failed", label: "失败" },
  { value: "cancelled", label: "已取消" },
];

function readinessBadgeVariant(status: string | null | undefined): "default" | "secondary" | "destructive" | "outline" | "success" {
  switch (status) {
    case "ready":
      return "success";
    case "setup_required":
      return "default";
    case "blocked":
      return "secondary";
    case "unsupported":
      return "outline";
    default:
      return "secondary";
  }
}

function runBadgeVariant(status: string | null | undefined): "default" | "secondary" | "destructive" | "outline" | "success" {
  switch (status) {
    case "succeeded":
      return "success";
    case "failed":
      return "destructive";
    case "cancelled":
      return "outline";
    case "running":
      return "default";
    default:
      return "secondary";
  }
}

const MISSING_EXTERNAL_INPUT = "EXTERNAL_INPUT_CONTRACT_MISSING";

function blockerText(item: ExternalExposureReadiness, commonCode?: string): string {
  const blockers = (item.blockers ?? []).filter((blocker) => blocker.code !== commonCode);
  if (!blockers.length) return "-";
  return blockers
    .map((blocker) => {
      return externalBlockerLabel(blocker).replace(/技能/g, "能力");
    })
    .join("\n");
}

function formatJson(value: unknown): string {
  return JSON.stringify(value ?? {}, null, 2);
}

function fieldText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

function parseJsonObject(value: string, label: string): Record<string, unknown> {
  const parsed = JSON.parse(value || "{}");
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${label} 必须是 JSON 对象。`);
  }
  return parsed as Record<string, unknown>;
}

function safeParseJsonObject(value: string): Record<string, unknown> {
  try {
    return parseJsonObject(value, "JSON");
  } catch {
    return {};
  }
}

function formatExistingExposure(item: ExternalExposureReadiness): string {
  const exposure = item.existing_exposure;
  if (!exposure) return "-";
  const key = exposure.active_key_prefix ? ` · 密钥 ${exposure.active_key_prefix}` : "";
  return `${getStatusLabel(exposure.status || "")} · ${exposure.external_skill_id || "-"}${key}`;
}

export default function ExternalApisPage(): JSX.Element {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialTenantId = searchParams.get("tenant_id") ?? "";
  const initialRunStatus = searchParams.get("status") ?? "__all__";
  const initialExternalSkillId = searchParams.get("external_skill_id") ?? "";
  const initialSkillId = searchParams.get("skill_id") ?? "";
  // 「通过接口调用（开发者）」 hands over one exact published version. The page
  // reads that version's own readiness instead of hoping it appears in the list.
  const handoffSkillVersionId = searchParams.get("skill_version_id") ?? "";
  const initialExposureId = searchParams.get("exposure_id") ?? "";
  const initialCreatedFrom = searchParams.get("created_from") ?? "";
  const initialCreatedTo = searchParams.get("created_to") ?? "";
  const [items, setItems] = useState<ExternalExposureReadiness[]>([]);
  const [loading, setLoading] = useState(false);
  const [tenantId, setTenantId] = useState(initialTenantId);
  const [tenantIdDraft, setTenantIdDraft] = useState(initialTenantId);
  const [capabilityType, setCapabilityType] = useState("__all__");
  const [status, setStatus] = useState("__all__");
  const [profile, setProfile] = useState("__all__");
  const [searchDraft, setSearchDraft] = useState("");
  const [search, setSearch] = useState("");
  const [exposures, setExposures] = useState<AdminExternalExposure[]>([]);
  const [exposuresLoading, setExposuresLoading] = useState(false);
  const [exposureStatus, setExposureStatus] = useState("__all__");
  const [selectedExposure, setSelectedExposure] = useState<AdminExternalExposure | null>(null);
  const [exposureDisplayName, setExposureDisplayName] = useState("");
  const [exposureEditStatus, setExposureEditStatus] = useState("active");
  const [exposureFilePolicyJson, setExposureFilePolicyJson] = useState("{}");
  const [exposureRuntimeOptionsJson, setExposureRuntimeOptionsJson] = useState("{}");
  const [savingExposure, setSavingExposure] = useState(false);
  const [rotatingExposureId, setRotatingExposureId] = useState<string | null>(null);
  const [rotatedKey, setRotatedKey] = useState<string | null>(null);
  const [runs, setRuns] = useState<AdminExternalRunSummary[]>([]);
  const [runsArchived, setRunsArchived] = useState(false);
  const [runsRevision, setRunsRevision] = useState(0);
  const runsRequest = useRef(0);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runStatus, setRunStatus] = useState(initialRunStatus || "__all__");
  const [runExternalSkillId, setRunExternalSkillId] = useState(initialExternalSkillId);
  const [runSkillId, setRunSkillId] = useState(initialSkillId);
  const [runExposureId, setRunExposureId] = useState(initialExposureId);
  const [runCreatedFrom, setRunCreatedFrom] = useState(initialCreatedFrom);
  const [runCreatedTo, setRunCreatedTo] = useState(initialCreatedTo);
  const [selectedRun, setSelectedRun] = useState<AdminExternalRunInspection | null>(null);
  const [runActionLoading, setRunActionLoading] = useState<"inspect" | "fail" | "retry" | null>(null);
  const [failReason, setFailReason] = useState("管理员手动标记失败");
  const [janitorRunning, setJanitorRunning] = useState(false);
  const [janitorDryRunDone, setJanitorDryRunDone] = useState(false);
  const [janitorResult, setJanitorResult] = useState<Record<string, unknown> | null>(null);
  const filePolicyDraft = useMemo(() => safeParseJsonObject(exposureFilePolicyJson), [exposureFilePolicyJson]);
  const [pinnedReadiness, setPinnedReadiness] = useState<ExternalExposureReadiness | null>(null);
  const [pinnedReadinessError, setPinnedReadinessError] = useState<string | null>(null);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listExternalExposureReadiness({
        tenant_id: tenantId.trim() || undefined,
        capability_type: capabilityType === "__all__" ? undefined : capabilityType,
        status: status === "__all__" ? undefined : status,
        profile: profile === "__all__" ? undefined : profile,
        search: search.trim() || undefined,
        limit: 100,
      });
      setItems(result.items);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载外部 API 候选失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadExposures(): Promise<void> {
    setExposuresLoading(true);
    try {
      const result = await listAdminExternalExposures({
        tenant_id: tenantId.trim() || undefined,
        status: exposureStatus === "__all__" ? undefined : exposureStatus,
      });
      setExposures(result.exposures);
      setSelectedExposure((current) => {
        if (!current) return current;
        return result.exposures.find((item) => item.exposure_id === current.exposure_id) ?? null;
      });
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载开放配置失败");
    } finally {
      setExposuresLoading(false);
    }
  }

  async function loadRuns(): Promise<void> {
    const request = ++runsRequest.current;
    setRunsLoading(true);
    try {
      const result = await listAdminExternalRuns({
        tenant_id: tenantId.trim() || undefined,
        status: runStatus === "__all__" ? undefined : runStatus,
        external_skill_id: runExternalSkillId.trim() || undefined,
        skill_id: runSkillId.trim() || undefined,
        exposure_id: runExposureId.trim() || undefined,
        created_from: runCreatedFrom.trim() || undefined,
        created_to: runCreatedTo.trim() || undefined,
        limit: 50,
        archived: runsArchived,
      });
      if (request === runsRequest.current) setRuns(result.runs);
    } catch (error) {
      if (request === runsRequest.current) {
        toast.error(error instanceof Error ? error.message : "加载调用历史失败");
      }
    } finally {
      if (request === runsRequest.current) setRunsLoading(false);
    }
  }

  async function loadAll(): Promise<void> {
    await Promise.all([load(), loadExposures(), loadRuns()]);
  }

  useEffect(() => {
    void load();
  }, [tenantId, capabilityType, status, profile, search]);

  useEffect(() => {
    const skillId = initialSkillId.trim();
    const versionId = handoffSkillVersionId.trim();
    if (!skillId || !versionId) {
      setPinnedReadiness(null);
      setPinnedReadinessError(null);
      return;
    }
    let alive = true;
    void getExternalExposureReadiness(skillId, versionId, tenantId.trim() || undefined)
      .then((result) => {
        if (!alive) return;
        setPinnedReadiness(result);
        setPinnedReadinessError(null);
      })
      .catch((error: unknown) => {
        if (!alive) return;
        setPinnedReadiness(null);
        setPinnedReadinessError(
          error instanceof Error ? error.message : "无法读取该版本的接口开放状态",
        );
      });
    return () => {
      alive = false;
    };
  }, [handoffSkillVersionId, initialSkillId, tenantId]);

  useEffect(() => {
    void loadExposures();
  }, [tenantId, exposureStatus]);

  useEffect(() => {
    void loadRuns();
  }, [tenantId, runStatus, runExternalSkillId, runSkillId, runExposureId, runCreatedFrom, runCreatedTo, runsArchived, runsRevision]);

  useEffect(() => {
    const next = new URLSearchParams();
    if (tenantId.trim()) next.set("tenant_id", tenantId.trim());
    if (runStatus !== "__all__") next.set("status", runStatus);
    if (runExternalSkillId.trim()) next.set("external_skill_id", runExternalSkillId.trim());
    if (runSkillId.trim()) next.set("skill_id", runSkillId.trim());
    if (runExposureId.trim()) next.set("exposure_id", runExposureId.trim());
    if (runCreatedFrom.trim()) next.set("created_from", runCreatedFrom.trim());
    if (runCreatedTo.trim()) next.set("created_to", runCreatedTo.trim());
    // The version pin is part of the handoff, not a filter: dropping it here
    // would make a refresh lose which version the developer was sent to.
    if (handoffSkillVersionId.trim()) next.set("skill_version_id", handoffSkillVersionId.trim());
    const query = next.toString();
    router.replace(query ? `/external-apis?${query}` : "/external-apis", { scroll: false });
  }, [router, tenantId, runStatus, runExternalSkillId, runSkillId, runExposureId, runCreatedFrom, runCreatedTo, handoffSkillVersionId]);

  useEffect(() => {
    if (!selectedExposure) return;
    setExposureDisplayName(selectedExposure.display_name || "");
    setExposureEditStatus(selectedExposure.status || "active");
    setExposureFilePolicyJson(formatJson(selectedExposure.file_policy));
    setExposureRuntimeOptionsJson(formatJson(selectedExposure.runtime_options));
  }, [selectedExposure]);

  async function handleSelectExposure(exposureId: string): Promise<void> {
    try {
      const result = await getAdminExternalExposure(exposureId);
      setSelectedExposure(result.exposure);
      setRotatedKey(null);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载开放配置详情失败");
    }
  }

  async function handleSaveExposure(): Promise<void> {
    if (!selectedExposure) return;
    setSavingExposure(true);
    try {
      const filePolicy = parseJsonObject(exposureFilePolicyJson, "文件限制");
      const runtimeOptions = parseJsonObject(exposureRuntimeOptionsJson, "运行选项");
      const result = await updateAdminExternalExposure(selectedExposure.exposure_id, {
        display_name: exposureDisplayName,
        status: exposureEditStatus,
        file_policy: filePolicy,
        runtime_options: runtimeOptions,
      });
      setSelectedExposure(result.exposure);
      await loadExposures();
      toast.success("开放配置已更新");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新开放配置失败");
    } finally {
      setSavingExposure(false);
    }
  }

  function updateFilePolicyField(key: "max_files" | "max_file_size_bytes" | "allowed_content_types", value: string): void {
    const next = { ...safeParseJsonObject(exposureFilePolicyJson) };
    if (key === "allowed_content_types") {
      const values = value
        .split(/[,，\n]+/)
        .map((item) => item.trim().toLowerCase())
        .filter(Boolean);
      if (values.length) {
        next[key] = values;
      } else {
        delete next[key];
      }
    } else {
      const numeric = Number(value);
      if (Number.isFinite(numeric) && numeric > 0) {
        next[key] = Math.floor(numeric);
      } else {
        delete next[key];
      }
    }
    setExposureFilePolicyJson(formatJson(next));
  }

  async function handleRotateExposureKey(exposure: AdminExternalExposure): Promise<void> {
    if (
      !window.confirm(
        `确认轮换 外部系统访问账号“${exposure.tenant_id || "-"}”的密钥？这会撤销该调用方当前所有开放配置正在使用的密钥。`,
      )
    ) return;
    setRotatingExposureId(exposure.exposure_id);
    try {
      const result = await rotateAdminExternalExposureKey(exposure.exposure_id);
      setRotatedKey(result.api_key.plain_key || null);
      await loadExposures();
      toast.success("外部系统访问账号密钥已轮换");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "轮换 API 密钥失败");
    } finally {
      setRotatingExposureId(null);
    }
  }

  async function handleInspectRun(externalRunId: string): Promise<void> {
    setRunActionLoading("inspect");
    try {
      setSelectedRun(await inspectAdminExternalRun(externalRunId));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "检查调用记录失败");
    } finally {
      setRunActionLoading(null);
    }
  }

  async function handleFailRun(externalRunId: string): Promise<void> {
    if (!window.confirm(`确认将调用记录 ${externalRunId} 标记为失败？`)) return;
    setRunActionLoading("fail");
    try {
      const result = await failAdminExternalRun(externalRunId, failReason.trim() || "管理员手动标记失败");
      setSelectedRun(result);
      await loadRuns();
      toast.success("调用记录已标记为失败");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "标记调用记录失败");
    } finally {
      setRunActionLoading(null);
    }
  }

  async function handleRetryRun(externalRunId: string): Promise<void> {
    if (!window.confirm(`确认重试调用记录 ${externalRunId}？`)) return;
    setRunActionLoading("retry");
    try {
      const result = await retryAdminExternalRun(externalRunId);
      setSelectedRun(result);
      await loadRuns();
      toast.success("调用记录已重试");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重试调用记录失败");
    } finally {
      setRunActionLoading(null);
    }
  }

  async function handleArtifactJanitor(dryRun: boolean): Promise<void> {
    if (!dryRun && !janitorDryRunDone) {
      toast.error("请先执行预检查，再进行清理。");
      return;
    }
    if (!dryRun && !window.confirm("确认从磁盘删除候选孤立产物？")) return;
    setJanitorRunning(true);
    try {
      const result = await cleanupExternalArtifactOrphans({ dry_run: dryRun });
      setJanitorResult(result);
      if (dryRun) setJanitorDryRunDone(true);
      toast.success(dryRun ? "产物清理预检查已完成" : "产物清理已完成");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "运行产物清理失败");
    } finally {
      setJanitorRunning(false);
    }
  }

  const profileOptions = useMemo(() => {
    const values = new Set<string>();
    for (const item of items) {
      const profileId = item.profile?.profile_id;
      if (profileId) values.add(profileId);
    }
    return Array.from(values).sort();
  }, [items]);

  const capabilityOptions = useMemo(() => {
    const values = new Set<string>();
    for (const item of items) {
      if (item.capability_type) values.add(item.capability_type);
    }
    return Array.from(values).sort();
  }, [items]);

  const commonBlocker = items.length > 1 && items.every((item) =>
    item.blockers?.some((blocker) => blocker.code === MISSING_EXTERNAL_INPUT),
  ) ? MISSING_EXTERNAL_INPUT : undefined;
  const counts = externalReadinessCounts(items);
  const readyCount = counts.ready;
  const setupCount = counts.setup_required;
  const blockedCount = counts.blocked;

  return (
    <>
      <Header />
      <Main>
        <PageHeader title="向外部系统开放能力" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="开放情况"
            headerClassName="py-3"
            action={
              <Button variant="outline" size="sm" onClick={() => void loadAll()} disabled={loading || exposuresLoading || runsLoading}>
                <RefreshCcw className="size-4" />
                刷新
              </Button>
            }
          >
            <div className="grid gap-1.5 px-4 py-3 sm:grid-cols-2 xl:grid-cols-5">
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">候选版本</div>
                <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{items.length}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">可开放</div>
                <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{readyCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">需配置</div>
                <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{setupCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">已阻断</div>
                <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{blockedCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">暂不支持</div>
                <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{counts.unsupported}</div>
              </div>
              {counts.unknown > 0 && <div className="text-xs text-muted-foreground">状态待确认：{counts.unknown}</div>}
            </div>
          </PageSectionCard>

          <Tabs defaultValue="readiness" className="w-full">
            <TabsList className="w-full justify-start">
              <TabsTrigger value="readiness">候选与阻断</TabsTrigger>
              <TabsTrigger value="exposures">已开放配置</TabsTrigger>
              <TabsTrigger value="runs">调用历史</TabsTrigger>
            </TabsList>

            <TabsContent value="readiness" className="mt-4">
              {handoffSkillVersionId.trim() ? (
                <PageSectionCard
                  title="本次交接的版本"
                  description="从发布成功页进入，下面就是这个精确已发布版本的接口开放状态。"
                  className="mb-4"
                >
                  {pinnedReadinessError ? (
                    <p className="text-sm text-destructive">{pinnedReadinessError}</p>
                  ) : pinnedReadiness ? (
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-foreground">
                          {pinnedReadiness.skill_name || pinnedReadiness.skill_id}
                        </span>
                        <span className="text-xs text-muted-foreground">
                          {pinnedReadiness.version_label || pinnedReadiness.skill_version_id}
                        </span>
                        <Badge variant={readinessBadgeVariant(pinnedReadiness.status)}>
                          {externalReadinessLabel(pinnedReadiness.status)}
                        </Badge>
                      </div>
                      <p className="text-sm text-muted-foreground">
                        {pinnedReadiness.interface?.label || "尚未匹配到接口档案"}
                      </p>
                      <pre className="whitespace-pre-wrap font-sans text-xs leading-5 text-muted-foreground">
                        {blockerText(pinnedReadiness)}
                      </pre>
                      <Button variant="outline" size="sm" asChild>
                        <Link
                          href={`/skills/${pinnedReadiness.skill_id}/edit?tab=external-api&version_id=${encodeURIComponent(pinnedReadiness.skill_version_id)}`}
                        >
                          <Settings2 className="size-4" />
                          配置这个版本
                        </Link>
                      </Button>
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">正在读取该版本的接口开放状态…</p>
                  )}
                </PageSectionCard>
              ) : null}
          <PageSectionCard title="候选能力">
            {commonBlocker && <p className="m-4 rounded-md bg-warning-bg px-3 py-2 text-sm text-warning-fg">
              本页能力还没设置外部调用所需的输入，暂不能开放。请先配置输入要求。
            </p>}
            <ListToolbar>
              <div className="space-y-1.5">
                    <div className="text-badge text-muted-foreground">外部系统访问账号</div>
                    <Input
                      className="w-56"
                      placeholder="hospital-a"
                      value={tenantIdDraft}
                      onChange={(event) => setTenantIdDraft(event.target.value)}
                      onBlur={() => setTenantId(tenantIdDraft.trim())}
                    />
              </div>
              <div className="space-y-1.5">
                    <div className="text-badge text-muted-foreground">能力</div>
                    <Select value={capabilityType} onValueChange={setCapabilityType}>
                      <SelectTrigger className="w-52">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__all__">全部能力</SelectItem>
                        {capabilityOptions.map((value) => (
                          <SelectItem key={value} value={value}>
                            {value}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
              </div>
              <div className="space-y-1.5">
                    <div className="text-badge text-muted-foreground">开放状态</div>
                    <Select value={status} onValueChange={setStatus}>
                      <SelectTrigger className="w-48">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {STATUS_OPTIONS.map((option) => (
                          <SelectItem key={option.value} value={option.value}>
                            {option.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
              </div>
              <div className="space-y-1.5">
                    <div className="text-badge text-muted-foreground">接口档案</div>
                    <Select value={profile} onValueChange={setProfile}>
                      <SelectTrigger className="w-64">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__all__">全部接口档案</SelectItem>
                        {profileOptions.map((value) => (
                          <SelectItem key={value} value={value}>
                            {value}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
              </div>
              <form
                    className="flex items-end gap-2"
                    onSubmit={(event) => {
                      event.preventDefault();
                      setTenantId(tenantIdDraft.trim());
                      setSearch(searchDraft);
                    }}
              >
                    <div className="space-y-1.5">
                      <div className="text-badge text-muted-foreground">搜索</div>
                      <Input
                        className="w-64"
                        value={searchDraft}
                        onChange={(event) => setSearchDraft(event.target.value)}
                        placeholder="技能名称或标识"
                      />
                    </div>
                    <Button type="submit" variant="outline" size="sm">
                      <Search className="size-4" />
                      搜索
                    </Button>
              </form>
            </ListToolbar>

            {loading ? (
              <div className="px-6 py-6">
                <SectionSkeleton rows={6} />
              </div>
            ) : items.length === 0 ? (
              <div className="px-6 py-10">
                <EmptyState
                  title="暂无外部 API 候选"
                  description="调整筛选条件，或先发布一个匹配接口档案的技能版本。"
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>能力</TableHead>
                      <TableHead>接口档案</TableHead>
                      <TableHead>开放状态</TableHead>
                      <TableHead>文件限制</TableHead>
                      <TableHead>已开放配置</TableHead>
                      <TableHead>阻断原因</TableHead>
                      <TableHead className="text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((item) => (
                      <TableRow key={`${item.skill_id}:${item.skill_version_id}`}>
                        <TableCell className="align-top">
                          <div className="font-medium text-foreground">{item.skill_name || "名称未记录"}</div>
                        </TableCell>
                        <TableCell className="align-top">
                          <div className="text-sm text-foreground">{item.interface?.label || "-"}</div>
                          {item.profile?.materialization_status ? (
                            <Badge className="mt-2" variant={item.profile.materialization_status === "drift" ? "danger" : "outline"}>
                              {({missing:'未配置',ready:'已准备',drift:'配置待更新',materialized:'已配置'} as Record<string,string>)[item.profile.materialization_status] || '配置待确认'}
                            </Badge>
                          ) : null}
                        </TableCell>
                        <TableCell className="align-top">
                          <Badge variant={readinessBadgeVariant(item.status)}>
                            {externalReadinessLabel(item.status)}
                          </Badge>
                        </TableCell>
                        <TableCell className="align-top text-sm text-muted-foreground">
                          {filePolicySummary(item)}
                        </TableCell>
                        <TableCell className="align-top text-sm text-muted-foreground">
                          {formatExistingExposure(item)}
                        </TableCell>
                        <TableCell className="max-w-[260px] align-top text-xs text-muted-foreground">
                          <pre className="whitespace-pre-wrap font-sans text-xs leading-5">{blockerText(item, commonBlocker)}</pre>
                          <AdminTechnicalDetails className="mt-1">
                            {() => <pre className="whitespace-pre-wrap break-all">{JSON.stringify({
                              reasons: item.blockers, kind: item.capability_type, version: item.version_label, profile: item.profile?.profile_id,
                            }, null, 2)}</pre>}
                          </AdminTechnicalDetails>
                        </TableCell>
                        <TableCell className="align-top text-right">
                          <Button variant="ghost" size="sm" asChild>
                            <Link href={`/skills/${item.skill_id}/edit?tab=external-api`}>
                              <Settings2 className="size-4" />
                              配置
                            </Link>
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </PageSectionCard>
            </TabsContent>

            <TabsContent value="exposures" className="mt-4">
          <PageSectionCard title="已开放配置" description="查看并维护已创建的开放配置；密钥轮换是调用方级操作。">
            <ListToolbar>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">状态</div>
                <Select value={exposureStatus} onValueChange={setExposureStatus}>
                  <SelectTrigger className="w-48">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {EXPOSURE_STATUS_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Button variant="outline" size="sm" onClick={() => void loadExposures()} disabled={exposuresLoading}>
                {exposuresLoading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCcw className="size-4" />}
                刷新配置
              </Button>
            </ListToolbar>
            {rotatedKey ? (
              <div className="mx-6 mt-4 rounded-md border border-warning-border bg-warning-bg p-3 text-xs text-warning-fg">
                <div className="font-semibold">新的 外部系统访问账号密钥仅显示一次</div>
                <code className="mt-2 block break-all rounded bg-background px-2 py-2 text-xs">{rotatedKey}</code>
              </div>
            ) : null}
            <div className="grid gap-4 px-6 py-6 xl:grid-cols-[1.2fr_0.8fr]">
              <div className="overflow-x-auto">
                {exposuresLoading ? (
                  <SectionSkeleton rows={4} />
                ) : exposures.length === 0 ? (
                  <EmptyState title="暂无开放配置" description="创建开放配置后会显示在这里。" />
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>开放配置</TableHead>
                        <TableHead>能力</TableHead>
                        <TableHead>状态</TableHead>
                        <TableHead>密钥</TableHead>
                        <TableHead className="text-right">操作</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {exposures.map((exposure) => (
                        <TableRow key={exposure.exposure_id}>
                          <TableCell className="align-top">
                            <div className="font-medium text-foreground">{exposure.display_name}</div>
                            <div className="mt-1 break-all text-xs text-muted-foreground">{exposure.external_skill_id}</div>
                            <div className="mt-1 text-xs text-muted-foreground">{exposure.tenant_id || "global"}</div>
                          </TableCell>
                          <TableCell className="align-top text-sm text-muted-foreground">
                            {exposure.skill_name || exposure.skill_id}
                            <div className="mt-1 text-xs">{exposure.version_label || exposure.skill_version_id}</div>
                          </TableCell>
                          <TableCell className="align-top">
                            <Badge variant={exposure.status === "active" ? "success" : "outline"}>{getStatusLabel(exposure.status)}</Badge>
                          </TableCell>
                          <TableCell className="align-top text-sm text-muted-foreground">
                            {exposure.active_key_prefix || "-"}
                          </TableCell>
                          <TableCell className="align-top text-right">
                            <div className="flex justify-end gap-2">
                              <Button variant="ghost" size="sm" onClick={() => void handleSelectExposure(exposure.exposure_id)}>
                                <Settings2 className="size-4" />
                                编辑
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void handleRotateExposureKey(exposure)}
                                disabled={rotatingExposureId === exposure.exposure_id || !exposure.tenant_id}
                              >
                                {rotatingExposureId === exposure.exposure_id ? <Loader2 className="size-4 animate-spin" /> : <KeyRound className="size-4" />}
                                轮换密钥
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
              <div className="rounded-md border border-faint bg-card p-4">
                <h3 className="text-sm font-semibold text-foreground">开放配置编辑</h3>
                {selectedExposure ? (
                  <div className="mt-4 space-y-3">
                    <div className="space-y-1.5">
                      <Label htmlFor="exposure-display-name">显示名称</Label>
                      <Input id="exposure-display-name" value={exposureDisplayName} onChange={(event) => setExposureDisplayName(event.target.value)} />
                    </div>
                    <div className="space-y-1.5">
                      <Label>状态</Label>
                      <Select value={exposureEditStatus} onValueChange={setExposureEditStatus}>
                        <SelectTrigger>
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {EXPOSURE_STATUS_OPTIONS.filter((option) => option.value !== "__all__").map((option) => (
                            <SelectItem key={option.value} value={option.value}>
                              {option.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-3 rounded-md border border-faint bg-secondary/40 p-3">
                      <div>
                        <Label>文件限制</Label>
                        <p className="mt-1 text-xs text-muted-foreground">
                          只能向更严格方向调整版本范围；放宽限制会被后端拒绝。
                        </p>
                      </div>
                      <div className="grid gap-3 md:grid-cols-3">
                        <label className="space-y-1.5">
                          <span className="text-xs font-medium text-muted-foreground">最大文件数</span>
                          <Input
                            inputMode="numeric"
                            value={String(filePolicyDraft.max_files ?? "")}
                            placeholder="例如 1"
                            onChange={(event) => updateFilePolicyField("max_files", event.target.value)}
                          />
                        </label>
                        <label className="space-y-1.5">
                          <span className="text-xs font-medium text-muted-foreground">单文件大小上限（字节）</span>
                          <Input
                            inputMode="numeric"
                            value={String(filePolicyDraft.max_file_size_bytes ?? "")}
                            placeholder="例如 10485760"
                            onChange={(event) => updateFilePolicyField("max_file_size_bytes", event.target.value)}
                          />
                        </label>
                        <label className="space-y-1.5">
                          <span className="text-xs font-medium text-muted-foreground">允许类型</span>
                          <Input
                            value={Array.isArray(filePolicyDraft.allowed_content_types) ? filePolicyDraft.allowed_content_types.join(", ") : ""}
                            placeholder="application/pdf"
                            onChange={(event) => updateFilePolicyField("allowed_content_types", event.target.value)}
                          />
                        </label>
                      </div>
                      <details className="rounded-md border border-faint bg-background px-3 py-2">
                        <summary className="cursor-pointer text-xs font-medium text-foreground">高级 JSON</summary>
                        <Textarea id="exposure-file-policy" className="mt-2" rows={5} value={exposureFilePolicyJson} onChange={(event) => setExposureFilePolicyJson(event.target.value)} />
                      </details>
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="exposure-runtime-options">运行选项（高级 JSON）</Label>
                      <p className="text-xs text-muted-foreground">
                        管理员固定字段会绑定到该开放配置。调整调用方知识库白名单时，只修改相应文档 ID。
                      </p>
                      <Textarea id="exposure-runtime-options" rows={5} value={exposureRuntimeOptionsJson} onChange={(event) => setExposureRuntimeOptionsJson(event.target.value)} />
                    </div>
                    <Button size="sm" onClick={() => void handleSaveExposure()} disabled={savingExposure}>
                      {savingExposure ? <Loader2 className="size-4 animate-spin" /> : null}
                      保存开放配置
                    </Button>
                  </div>
                ) : (
                  <p className="mt-3 text-sm text-muted-foreground">选择一条开放配置以编辑状态、文件限制或运行选项。</p>
                )}
              </div>
            </div>
          </PageSectionCard>
            </TabsContent>

            <TabsContent value="runs" className="mt-4">
          <PageSectionCard title="调用历史" description="最近 50 条审计视图（最多 100 条）；按调用方、技能、开放配置、状态和时间范围过滤。">
            <ListToolbar>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">归档状态</div>
                <RunArchiveFilter archived={runsArchived} onChange={setRunsArchived} />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">运行状态</div>
                <Select value={runStatus} onValueChange={setRunStatus}>
                  <SelectTrigger className="w-48">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {RUN_STATUS_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">外部技能标识</div>
                <Input
                  className="w-56"
                  value={runExternalSkillId}
                  onChange={(event) => setRunExternalSkillId(event.target.value)}
                  placeholder="my_skill.v1"
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">技能 ID</div>
                <Input
                  className="w-64"
                  value={runSkillId}
                  onChange={(event) => setRunSkillId(event.target.value)}
                  placeholder="f1f6040f-..."
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">开放配置 ID</div>
                <Input
                  className="w-56"
                  value={runExposureId}
                  onChange={(event) => setRunExposureId(event.target.value)}
                  placeholder="optional"
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">开始时间</div>
                <Input
                  className="w-52"
                  value={runCreatedFrom}
                  onChange={(event) => setRunCreatedFrom(event.target.value)}
                  placeholder="2026-05-01T00:00:00Z"
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">结束时间</div>
                <Input
                  className="w-52"
                  value={runCreatedTo}
                  onChange={(event) => setRunCreatedTo(event.target.value)}
                  placeholder="2026-05-17T23:59:59Z"
                />
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setTenantId("");
                  setTenantIdDraft("");
                  setRunStatus("__all__");
                  setRunExternalSkillId("");
                  setRunSkillId("");
                  setRunExposureId("");
                  setRunCreatedFrom("");
                  setRunCreatedTo("");
                  setRunsArchived(false);
                }}
              >
                清空过滤
              </Button>
              <Button variant="outline" size="sm" onClick={() => void loadRuns()} disabled={runsLoading}>
                {runsLoading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCcw className="size-4" />}
                刷新历史
              </Button>
            </ListToolbar>
            <div className="grid gap-4 px-6 py-6 xl:grid-cols-[1.2fr_0.8fr]">
              <div className="overflow-x-auto">
                {runsLoading ? (
                  <SectionSkeleton rows={5} />
                ) : runs.length === 0 ? (
                  <EmptyState title={runsArchived ? "暂无已归档记录" : "暂无调用历史"} description="真实外部调用或测试运行后会显示在这里。" />
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>调用记录</TableHead>
                        <TableHead>状态</TableHead>
                        <TableHead>执行信息</TableHead>
                        <TableHead className="text-right">操作</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {runs.map((run) => (
                        <TableRow key={run.external_run_id}>
                          <TableCell className="align-top">
                            <div className="break-all font-mono text-xs text-foreground">{run.external_run_id}</div>
                            <div className="mt-1 text-xs text-muted-foreground">{run.tenant_id || "-"} · {run.external_skill_id || "-"}</div>
                            <div className="mt-1 text-xs text-muted-foreground">{run.created_at || "-"}</div>
                          </TableCell>
                          <TableCell className="align-top">
                            <Badge variant={runBadgeVariant(run.status)}>{getStatusLabel(run.status)}</Badge>
                          </TableCell>
                          <TableCell className="align-top text-xs text-muted-foreground">
                            尝试 {run.worker_attempts ?? 0}
                            <div className="mt-1">最近心跳 {run.worker_heartbeat_at || "-"}</div>
                          </TableCell>
                          <TableCell className="align-top text-right">
                            <div className="flex justify-end gap-2">
                              <Button variant="ghost" size="sm" onClick={() => void handleInspectRun(run.external_run_id)}>
                                查看
                              </Button>
                              {run.archive_run_id && (
                                <RunArchiveAction runId={run.archive_run_id} archivedAt={run.archived_at}
                                  onChanged={() => setRunsRevision(value => value + 1)} />
                              )}
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void handleFailRun(run.external_run_id)}
                                disabled={["succeeded", "failed", "cancelled"].includes(run.status)}
                              >
                                标记失败
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void handleRetryRun(run.external_run_id)}
                                disabled={!(run.status === "failed" || run.status === "cancelled")}
                              >
                                重试
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
              <div className="rounded-md border border-faint bg-card p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-foreground">调用详情</h3>
                  {runActionLoading ? <Loader2 className="size-4 animate-spin text-muted-foreground" /> : null}
                </div>
                <div className="mt-3 space-y-2">
                  <Label htmlFor="run-fail-reason">失败原因</Label>
                  <Textarea id="run-fail-reason" rows={2} value={failReason} onChange={(event) => setFailReason(event.target.value)} />
                  <p className="text-xs text-muted-foreground">
                    标记失败只会更新开放接口记录状态；已经开始的后台计算可能会继续到运行时观察到取消，或自然结束。
                  </p>
                </div>
                {selectedRun ? (
                  <div className="mt-4 space-y-4">
                    <div className="rounded-md border border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">运行摘要</h4>
                      <div className="mt-2 grid gap-2 text-xs">
                        <div className="break-all"><span className="text-muted-foreground">调用记录 ID: </span>{selectedRun.run.external_run_id}</div>
                        <div><span className="text-muted-foreground">外部系统访问账号: </span>{selectedRun.run.tenant_id || "-"} · {selectedRun.run.tenant_name || "-"}</div>
                        <div><span className="text-muted-foreground">外部技能标识: </span>{selectedRun.run.external_skill_id || "-"}</div>
                        <div><span className="text-muted-foreground">状态: </span>{getStatusLabel(selectedRun.run.status)}</div>
                        <div><span className="text-muted-foreground">创建时间: </span>{selectedRun.run.created_at || "-"}</div>
                        <div><span className="text-muted-foreground">执行器: </span>{selectedRun.run.worker_id || "-"} · 尝试 {selectedRun.run.worker_attempts ?? 0}</div>
                      </div>
                    </div>

                    <div className="rounded-md border border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">请求摘要</h4>
                      {selectedRun.request_summary ? (
                        <div className="mt-2 grid gap-2 text-xs">
                          <div><span className="text-muted-foreground">外部技能标识: </span>{fieldText(selectedRun.request_summary.external_skill_id)}</div>
                          <div><span className="text-muted-foreground">模式: </span>{fieldText(selectedRun.request_summary.mode)}</div>
                          <div><span className="text-muted-foreground">客户端引用: </span>{fieldText(selectedRun.request_summary.client_reference_id)}</div>
                          <div><span className="text-muted-foreground">含病例上下文: </span>{fieldText(selectedRun.request_summary.has_patient_context)}</div>
                          <div><span className="text-muted-foreground">文件数: </span>{fieldText(selectedRun.request_summary.file_count)}</div>
                          <div><span className="text-muted-foreground">文件类型: </span>{(selectedRun.request_summary.file_content_types ?? []).join(", ") || "-"}</div>
                          <div><span className="text-muted-foreground">输入字段: </span>{(selectedRun.request_summary.input_keys ?? []).join(", ") || "-"}</div>
                        </div>
                      ) : (
                        <p className="mt-2 text-xs text-muted-foreground">没有请求摘要。</p>
                      )}
                    </div>

                    <div className="rounded-md border border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">内部运行</h4>
                      {selectedRun.internal ? (
                        <div className="mt-2 space-y-2 text-xs">
                          <div><span className="text-muted-foreground">类型: </span>{fieldText(selectedRun.internal.kind)}</div>
                          <div className="break-all"><span className="text-muted-foreground">运行 ID: </span>{fieldText(selectedRun.internal.run_id)}</div>
                          {internalRunHref(selectedRun.internal) ? (
                            <Button size="sm" variant="outline" asChild>
                              <Link href={`${internalRunHref(selectedRun.internal)}?returnTo=${encodeURIComponent(normalizeRunReturnHref(window.location.pathname + window.location.search))}`}>打开内部运行详情</Link>
                            </Button>
                          ) : null}
                        </div>
                      ) : (
                        <p className="mt-2 text-xs text-muted-foreground">没有内部运行记录。</p>
                      )}
                    </div>

                    <div className="rounded-md border border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">结果</h4>
                      <div className="mt-2">
                        <ExternalRunResultView result={selectedRun.result} />
                      </div>
                    </div>

                    <div className="rounded-md border border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">产物</h4>
                      {selectedRun.artifacts.length ? (
                        <div className="mt-2 space-y-2">
                          {selectedRun.artifacts.map((artifact, index) => (
                            <div key={`${artifact.artifact_id || index}`} className="rounded border border-faint bg-muted p-2 text-xs">
                              <div className="font-medium text-foreground">{artifact.original_name || artifact.artifact_id || `产物-${index + 1}`}</div>
                              <div className="mt-1 text-muted-foreground">
                                {artifact.content_type || "-"} · {artifact.size_bytes ?? "-"} bytes
                              </div>
                              {artifact.sha256 ? <div className="mt-1 break-all font-mono text-[11px] text-muted-foreground">{artifact.sha256}</div> : null}
                            </div>
                          ))}
                        </div>
                      ) : (
                        <p className="mt-2 text-xs text-muted-foreground">没有产物。</p>
                      )}
                    </div>

                    {selectedRun.run.error_json ? (
                      <div className="rounded-md border border-danger-border bg-danger-bg p-3">
                        <h4 className="text-xs font-semibold uppercase tracking-wide text-danger-fg">错误详情</h4>
                        <pre className="mt-2 max-h-[180px] overflow-auto rounded bg-background p-2 text-xs">
                          {JSON.stringify(selectedRun.run.error_json, null, 2)}
                        </pre>
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <p className="mt-3 text-sm text-muted-foreground">选择一条调用记录查看运行、产物和内部摘要。</p>
                )}
              </div>
            </div>
          </PageSectionCard>
            </TabsContent>
          </Tabs>

          <PageSectionCard title="外部 API 运维" description="系统级产物清理工具。先做预检查，再执行清理。">
            <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-6">
              <div className="flex items-start gap-3">
                <Wrench className="mt-1 size-5 text-muted-foreground" />
                <div>
                  <div className="text-sm font-medium text-foreground">产物清理</div>
                  <div className="mt-1 text-xs text-muted-foreground">
                    跨调用方扫描外部 API 产物存储。本次会话内预检查成功后才允许清理，正式清理前会重新扫描。
                  </div>
                </div>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={() => void handleArtifactJanitor(true)} disabled={janitorRunning}>
                  {janitorRunning ? <Loader2 className="size-4 animate-spin" /> : <Search className="size-4" />}
                  预检查
                </Button>
                <Button size="sm" variant="outline" onClick={() => void handleArtifactJanitor(false)} disabled={janitorRunning || !janitorDryRunDone}>
                  <ShieldAlert className="size-4" />
                  清理
                </Button>
              </div>
            </div>
            {janitorResult ? (
              <pre className="mx-6 mb-6 max-h-[260px] overflow-auto rounded-md bg-muted p-3 text-xs">
                {JSON.stringify(janitorResult, null, 2)}
              </pre>
            ) : null}
          </PageSectionCard>
        </div>
      </Main>
    </>
  );
}
