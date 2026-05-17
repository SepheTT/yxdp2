"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { KeyRound, Loader2, RefreshCcw, Search, Settings2, ShieldAlert, Wrench } from "lucide-react";
import { toast } from "sonner";
import {
  cleanupExternalArtifactOrphans,
  failAdminExternalRun,
  getAdminExternalExposure,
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
import { ExternalRunResultView } from "@/components/external-runs/ExternalRunResultView";
import { externalReadinessLabel, filePolicySummary } from "@/lib/external-facade";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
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
  { value: "ready", label: "Ready" },
  { value: "setup_required", label: "Setup required" },
  { value: "blocked", label: "Blocked" },
  { value: "unsupported", label: "Unsupported" },
];

const EXPOSURE_STATUS_OPTIONS = [
  { value: "__all__", label: "全部 exposure" },
  { value: "active", label: "Active" },
  { value: "suspended", label: "Suspended" },
  { value: "archived", label: "Archived" },
];

const RUN_STATUS_OPTIONS = [
  { value: "__all__", label: "全部 run" },
  { value: "accepted", label: "Accepted" },
  { value: "running", label: "Running" },
  { value: "succeeded", label: "Succeeded" },
  { value: "failed", label: "Failed" },
  { value: "cancelled", label: "Cancelled" },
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

function blockerText(item: ExternalExposureReadiness): string {
  const blockers = item.blockers ?? [];
  if (!blockers.length) return "-";
  return blockers
    .map((blocker) => {
      const setup = blocker.setup_fields?.length ? ` Setup: ${blocker.setup_fields.join(", ")}.` : "";
      return `${blocker.code}: ${blocker.message}${setup}`;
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

function internalRunHref(internal: Record<string, unknown> | null | undefined): string | null {
  const kind = String(internal?.kind || "");
  const runId = String(internal?.run_id || "");
  if (!runId) return null;
  if (kind === "review_run") return `/reviews/${encodeURIComponent(runId)}`;
  if (kind === "general_run") return `/skill-runs/${encodeURIComponent(runId)}`;
  return null;
}

function parseJsonObject(value: string, label: string): Record<string, unknown> {
  const parsed = JSON.parse(value || "{}");
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${label} must be a JSON object.`);
  }
  return parsed as Record<string, unknown>;
}

function formatExistingExposure(item: ExternalExposureReadiness): string {
  const exposure = item.existing_exposure;
  if (!exposure) return "-";
  const key = exposure.active_key_prefix ? ` · key ${exposure.active_key_prefix}` : "";
  return `${exposure.status || "-"} · ${exposure.external_skill_id || "-"}${key}`;
}

export default function ExternalApisPage(): JSX.Element {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialTenantId = searchParams.get("tenant_id") ?? "";
  const initialRunStatus = searchParams.get("status") ?? "__all__";
  const initialExternalSkillId = searchParams.get("external_skill_id") ?? "";
  const initialSkillId = searchParams.get("skill_id") ?? "";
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
  const [runsLoading, setRunsLoading] = useState(false);
  const [runStatus, setRunStatus] = useState(initialRunStatus || "__all__");
  const [runExternalSkillId, setRunExternalSkillId] = useState(initialExternalSkillId);
  const [runSkillId, setRunSkillId] = useState(initialSkillId);
  const [runExposureId, setRunExposureId] = useState(initialExposureId);
  const [runCreatedFrom, setRunCreatedFrom] = useState(initialCreatedFrom);
  const [runCreatedTo, setRunCreatedTo] = useState(initialCreatedTo);
  const [selectedRun, setSelectedRun] = useState<AdminExternalRunInspection | null>(null);
  const [runActionLoading, setRunActionLoading] = useState<"inspect" | "fail" | "retry" | null>(null);
  const [failReason, setFailReason] = useState("marked failed by admin");
  const [janitorRunning, setJanitorRunning] = useState(false);
  const [janitorDryRunDone, setJanitorDryRunDone] = useState(false);
  const [janitorResult, setJanitorResult] = useState<Record<string, unknown> | null>(null);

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
      toast.error(error instanceof Error ? error.message : "加载 External API readiness 失败");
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
      toast.error(error instanceof Error ? error.message : "加载 exposures 失败");
    } finally {
      setExposuresLoading(false);
    }
  }

  async function loadRuns(): Promise<void> {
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
      });
      setRuns(result.runs);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载 external runs 失败");
    } finally {
      setRunsLoading(false);
    }
  }

  async function loadAll(): Promise<void> {
    await Promise.all([load(), loadExposures(), loadRuns()]);
  }

  useEffect(() => {
    void load();
  }, [tenantId, capabilityType, status, profile, search]);

  useEffect(() => {
    void loadExposures();
  }, [tenantId, exposureStatus]);

  useEffect(() => {
    void loadRuns();
  }, [tenantId, runStatus, runExternalSkillId, runSkillId, runExposureId, runCreatedFrom, runCreatedTo]);

  useEffect(() => {
    const next = new URLSearchParams();
    if (tenantId.trim()) next.set("tenant_id", tenantId.trim());
    if (runStatus !== "__all__") next.set("status", runStatus);
    if (runExternalSkillId.trim()) next.set("external_skill_id", runExternalSkillId.trim());
    if (runSkillId.trim()) next.set("skill_id", runSkillId.trim());
    if (runExposureId.trim()) next.set("exposure_id", runExposureId.trim());
    if (runCreatedFrom.trim()) next.set("created_from", runCreatedFrom.trim());
    if (runCreatedTo.trim()) next.set("created_to", runCreatedTo.trim());
    const query = next.toString();
    router.replace(query ? `/external-apis?${query}` : "/external-apis", { scroll: false });
  }, [router, tenantId, runStatus, runExternalSkillId, runSkillId, runExposureId, runCreatedFrom, runCreatedTo]);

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
      toast.error(error instanceof Error ? error.message : "加载 exposure 详情失败");
    }
  }

  async function handleSaveExposure(): Promise<void> {
    if (!selectedExposure) return;
    setSavingExposure(true);
    try {
      const filePolicy = parseJsonObject(exposureFilePolicyJson, "File policy");
      const runtimeOptions = parseJsonObject(exposureRuntimeOptionsJson, "Runtime options");
      const result = await updateAdminExternalExposure(selectedExposure.exposure_id, {
        display_name: exposureDisplayName,
        status: exposureEditStatus,
        file_policy: filePolicy,
        runtime_options: runtimeOptions,
      });
      setSelectedExposure(result.exposure);
      await loadExposures();
      toast.success("Exposure 已更新");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新 exposure 失败");
    } finally {
      setSavingExposure(false);
    }
  }

  async function handleRotateExposureKey(exposure: AdminExternalExposure): Promise<void> {
    if (
      !window.confirm(
        `Rotate the API key for tenant "${exposure.tenant_id || "-"}"? This revokes the active key for ALL exposures of this tenant.`,
      )
    ) return;
    setRotatingExposureId(exposure.exposure_id);
    try {
      const result = await rotateAdminExternalExposureKey(exposure.exposure_id);
      setRotatedKey(result.api_key.plain_key || null);
      await loadExposures();
      toast.success("Tenant API key rotated");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "轮换 API key 失败");
    } finally {
      setRotatingExposureId(null);
    }
  }

  async function handleInspectRun(externalRunId: string): Promise<void> {
    setRunActionLoading("inspect");
    try {
      setSelectedRun(await inspectAdminExternalRun(externalRunId));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "检查 external run 失败");
    } finally {
      setRunActionLoading(null);
    }
  }

  async function handleFailRun(externalRunId: string): Promise<void> {
    if (!window.confirm(`Mark external run ${externalRunId} as failed?`)) return;
    setRunActionLoading("fail");
    try {
      const result = await failAdminExternalRun(externalRunId, failReason.trim() || "marked failed by admin");
      setSelectedRun(result);
      await loadRuns();
      toast.success("External run marked failed");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "标记 external run 失败");
    } finally {
      setRunActionLoading(null);
    }
  }

  async function handleRetryRun(externalRunId: string): Promise<void> {
    if (!window.confirm(`Retry external run ${externalRunId}?`)) return;
    setRunActionLoading("retry");
    try {
      const result = await retryAdminExternalRun(externalRunId);
      setSelectedRun(result);
      await loadRuns();
      toast.success("External run retried");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重试 external run 失败");
    } finally {
      setRunActionLoading(null);
    }
  }

  async function handleArtifactJanitor(dryRun: boolean): Promise<void> {
    if (!dryRun && !janitorDryRunDone) {
      toast.error("Run dry-run first before cleanup.");
      return;
    }
    if (!dryRun && !window.confirm("Delete the artifact orphan candidates from disk?")) return;
    setJanitorRunning(true);
    try {
      const result = await cleanupExternalArtifactOrphans({ dry_run: dryRun });
      setJanitorResult(result);
      if (dryRun) setJanitorDryRunDone(true);
      toast.success(dryRun ? "Artifact janitor dry-run completed" : "Artifact janitor cleanup completed");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "运行 artifact janitor 失败");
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

  const readyCount = items.filter((item) => item.status === "ready").length;
  const setupCount = items.filter((item) => item.status === "setup_required").length;
  const blockedCount = items.filter((item) => item.status === "blocked").length;

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "External APIs" }]} />
      <Main>
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="External APIs"
            description="集中查看可开放 skill version、推荐外部接口、阻塞原因和已有 exposure。"
            action={
              <Button variant="outline" size="sm" onClick={() => void loadAll()} disabled={loading || exposuresLoading || runsLoading}>
                <RefreshCcw className="size-4" />
                刷新
              </Button>
            }
          >
            <div className="grid gap-4 px-6 py-6 md:grid-cols-4">
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                <div className="text-xs font-medium text-muted-foreground">候选版本</div>
                <div className="mt-2 text-2xl font-semibold text-foreground">{items.length}</div>
              </div>
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                <div className="text-xs font-medium text-muted-foreground">Ready</div>
                <div className="mt-2 text-2xl font-semibold text-foreground">{readyCount}</div>
              </div>
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                <div className="text-xs font-medium text-muted-foreground">Needs setup</div>
                <div className="mt-2 text-2xl font-semibold text-foreground">{setupCount}</div>
              </div>
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                <div className="text-xs font-medium text-muted-foreground">Blocked</div>
                <div className="mt-2 text-2xl font-semibold text-foreground">{blockedCount}</div>
              </div>
            </div>
          </PageSectionCard>

          <Tabs defaultValue="readiness" className="w-full">
            <TabsList className="w-full justify-start">
              <TabsTrigger value="readiness">候选与阻断</TabsTrigger>
              <TabsTrigger value="exposures">已开放配置</TabsTrigger>
              <TabsTrigger value="runs">调用历史</TabsTrigger>
            </TabsList>

            <TabsContent value="readiness" className="mt-4">
          <PageSectionCard title="候选与阻断" description="列表数据来自 batch/list resolver；前端不复刻 readiness 规则。">
            <ListToolbar>
              <div className="space-y-1.5">
                    <div className="text-badge text-muted-foreground">Tenant</div>
                    <Input
                      className="w-56"
                      placeholder="hospital-a"
                      value={tenantIdDraft}
                      onChange={(event) => setTenantIdDraft(event.target.value)}
                      onBlur={() => setTenantId(tenantIdDraft.trim())}
                    />
              </div>
              <div className="space-y-1.5">
                    <div className="text-badge text-muted-foreground">Capability</div>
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
                    <div className="text-badge text-muted-foreground">Readiness</div>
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
                    <div className="text-badge text-muted-foreground">Profile</div>
                    <Select value={profile} onValueChange={setProfile}>
                      <SelectTrigger className="w-64">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__all__">全部 profile</SelectItem>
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
                      <div className="text-badge text-muted-foreground">Search</div>
                      <Input
                        className="w-64"
                        value={searchDraft}
                        onChange={(event) => setSearchDraft(event.target.value)}
                        placeholder="skill name / code"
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
                  title="暂无 External API 候选"
                  description="调整筛选条件，或先发布一个匹配 profile 的 skill version。"
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Skill</TableHead>
                      <TableHead>Profile / API</TableHead>
                      <TableHead>Readiness</TableHead>
                      <TableHead>Policy</TableHead>
                      <TableHead>Exposure</TableHead>
                      <TableHead>Blockers</TableHead>
                      <TableHead className="text-right">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((item) => (
                      <TableRow key={`${item.skill_id}:${item.skill_version_id}`}>
                        <TableCell className="align-top">
                          <div className="font-medium text-foreground">{item.skill_name || item.skill_id}</div>
                          <div className="mt-1 text-xs text-muted-foreground">
                            {item.capability_type || "-"} · {item.version_label || item.skill_version_id}
                          </div>
                        </TableCell>
                        <TableCell className="align-top">
                          <div className="text-sm text-foreground">{item.interface?.label || "-"}</div>
                          <div className="mt-1 text-xs text-muted-foreground">
                            {item.profile?.profile_id || item.contract_source || "-"}
                          </div>
                          {item.profile?.materialization_status ? (
                            <Badge className="mt-2" variant={item.profile.materialization_status === "drift" ? "danger" : "outline"}>
                              {item.profile.materialization_status}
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
                          <pre className="whitespace-pre-wrap font-sans text-xs leading-5">{blockerText(item)}</pre>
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
          <PageSectionCard title="已开放配置" description="查看并维护已创建的 external exposures；key rotation 是 tenant 级操作。">
            <ListToolbar>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">Status</div>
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
                刷新 exposures
              </Button>
            </ListToolbar>
            {rotatedKey ? (
              <div className="mx-6 mt-4 rounded-md border border-warning-border bg-warning-bg p-3 text-xs text-warning-fg">
                <div className="font-semibold">New tenant API key is shown once</div>
                <code className="mt-2 block break-all rounded bg-background px-2 py-2 text-xs">{rotatedKey}</code>
              </div>
            ) : null}
            <div className="grid gap-4 px-6 py-6 xl:grid-cols-[1.2fr_0.8fr]">
              <div className="overflow-x-auto">
                {exposuresLoading ? (
                  <SectionSkeleton rows={4} />
                ) : exposures.length === 0 ? (
                  <EmptyState title="暂无 exposures" description="创建 exposure 后会显示在这里。" />
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Exposure</TableHead>
                        <TableHead>Skill</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead>Key</TableHead>
                        <TableHead className="text-right">Action</TableHead>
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
                            <Badge variant={exposure.status === "active" ? "success" : "outline"}>{exposure.status}</Badge>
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
                                Rotate
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
              <div className="rounded-md border border-border-faint bg-card p-4">
                <h3 className="text-sm font-semibold text-foreground">Exposure editor</h3>
                {selectedExposure ? (
                  <div className="mt-4 space-y-3">
                    <div className="space-y-1.5">
                      <Label htmlFor="exposure-display-name">Display name</Label>
                      <Input id="exposure-display-name" value={exposureDisplayName} onChange={(event) => setExposureDisplayName(event.target.value)} />
                    </div>
                    <div className="space-y-1.5">
                      <Label>Status</Label>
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
                    <div className="space-y-1.5">
                      <Label htmlFor="exposure-file-policy">File policy JSON</Label>
                      <p className="text-xs text-muted-foreground">
                        May only tighten the pinned version contract; widening is rejected by the backend.
                      </p>
                      <Textarea id="exposure-file-policy" rows={5} value={exposureFilePolicyJson} onChange={(event) => setExposureFilePolicyJson(event.target.value)} />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="exposure-runtime-options">Runtime options JSON</Label>
                      <p className="text-xs text-muted-foreground">
                        Admin-fixed fields stay pinned to this exposure. For case_review_pdf, keep selected_skill_ids fixed and edit kb_doc_ids only when changing the tenant KB allowlist.
                      </p>
                      <Textarea id="exposure-runtime-options" rows={5} value={exposureRuntimeOptionsJson} onChange={(event) => setExposureRuntimeOptionsJson(event.target.value)} />
                    </div>
                    <Button size="sm" onClick={() => void handleSaveExposure()} disabled={savingExposure}>
                      {savingExposure ? <Loader2 className="size-4 animate-spin" /> : null}
                      保存 exposure
                    </Button>
                  </div>
                ) : (
                  <p className="mt-3 text-sm text-muted-foreground">选择一条 exposure 以编辑 status、file_policy 或 runtime_options。</p>
                )}
              </div>
            </div>
          </PageSectionCard>
            </TabsContent>

            <TabsContent value="runs" className="mt-4">
          <PageSectionCard title="调用历史" description="最近 50 条审计视图（最多 100 条）；按 tenant、skill、exposure、status 和时间范围过滤。">
            <ListToolbar>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">Run status</div>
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
                <div className="text-badge text-muted-foreground">External skill ID</div>
                <Input
                  className="w-56"
                  value={runExternalSkillId}
                  onChange={(event) => setRunExternalSkillId(event.target.value)}
                  placeholder="chart_qc_0516.v1"
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">Skill ID</div>
                <Input
                  className="w-64"
                  value={runSkillId}
                  onChange={(event) => setRunSkillId(event.target.value)}
                  placeholder="f1f6040f-..."
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">Exposure ID</div>
                <Input
                  className="w-56"
                  value={runExposureId}
                  onChange={(event) => setRunExposureId(event.target.value)}
                  placeholder="optional"
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">Created from</div>
                <Input
                  className="w-52"
                  value={runCreatedFrom}
                  onChange={(event) => setRunCreatedFrom(event.target.value)}
                  placeholder="2026-05-01T00:00:00Z"
                />
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">Created to</div>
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
                }}
              >
                清空过滤
              </Button>
              <Button variant="outline" size="sm" onClick={() => void loadRuns()} disabled={runsLoading}>
                {runsLoading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCcw className="size-4" />}
                刷新 runs
              </Button>
            </ListToolbar>
            <div className="grid gap-4 px-6 py-6 xl:grid-cols-[1.2fr_0.8fr]">
              <div className="overflow-x-auto">
                {runsLoading ? (
                  <SectionSkeleton rows={5} />
                ) : runs.length === 0 ? (
                  <EmptyState title="暂无 recent runs" description="真实外部调用或测试运行后会显示在这里。" />
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Run</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead>Worker</TableHead>
                        <TableHead className="text-right">Action</TableHead>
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
                            <Badge variant={runBadgeVariant(run.status)}>{run.status}</Badge>
                          </TableCell>
                          <TableCell className="align-top text-xs text-muted-foreground">
                            attempts {run.worker_attempts ?? 0}
                            <div className="mt-1">heartbeat {run.worker_heartbeat_at || "-"}</div>
                          </TableCell>
                          <TableCell className="align-top text-right">
                            <div className="flex justify-end gap-2">
                              <Button variant="ghost" size="sm" onClick={() => void handleInspectRun(run.external_run_id)}>
                                Inspect
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void handleFailRun(run.external_run_id)}
                                disabled={["succeeded", "failed", "cancelled"].includes(run.status)}
                              >
                                Fail
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void handleRetryRun(run.external_run_id)}
                                disabled={!(run.status === "failed" || run.status === "cancelled")}
                              >
                                Retry
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
              <div className="rounded-md border border-border-faint bg-card p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-foreground">Run inspection</h3>
                  {runActionLoading ? <Loader2 className="size-4 animate-spin text-muted-foreground" /> : null}
                </div>
                <div className="mt-3 space-y-2">
                  <Label htmlFor="run-fail-reason">Fail reason</Label>
                  <Textarea id="run-fail-reason" rows={2} value={failReason} onChange={(event) => setFailReason(event.target.value)} />
                  <p className="text-xs text-muted-foreground">
                    Fail marks facade DB state only; in-flight worker compute may continue until the runtime observes cancellation or finishes.
                  </p>
                </div>
                {selectedRun ? (
                  <div className="mt-4 space-y-4">
                    <div className="rounded-md border border-border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Run summary</h4>
                      <div className="mt-2 grid gap-2 text-xs">
                        <div className="break-all"><span className="text-muted-foreground">external_run_id: </span>{selectedRun.run.external_run_id}</div>
                        <div><span className="text-muted-foreground">tenant: </span>{selectedRun.run.tenant_id || "-"} · {selectedRun.run.tenant_name || "-"}</div>
                        <div><span className="text-muted-foreground">external_skill_id: </span>{selectedRun.run.external_skill_id || "-"}</div>
                        <div><span className="text-muted-foreground">status: </span>{selectedRun.run.status}</div>
                        <div><span className="text-muted-foreground">created_at: </span>{selectedRun.run.created_at || "-"}</div>
                        <div><span className="text-muted-foreground">worker: </span>{selectedRun.run.worker_id || "-"} · attempts {selectedRun.run.worker_attempts ?? 0}</div>
                      </div>
                    </div>

                    <div className="rounded-md border border-border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Request summary</h4>
                      {selectedRun.request_summary ? (
                        <div className="mt-2 grid gap-2 text-xs">
                          <div><span className="text-muted-foreground">external_skill_id: </span>{fieldText(selectedRun.request_summary.external_skill_id)}</div>
                          <div><span className="text-muted-foreground">mode: </span>{fieldText(selectedRun.request_summary.mode)}</div>
                          <div><span className="text-muted-foreground">client_reference_id: </span>{fieldText(selectedRun.request_summary.client_reference_id)}</div>
                          <div><span className="text-muted-foreground">has_patient_context: </span>{fieldText(selectedRun.request_summary.has_patient_context)}</div>
                          <div><span className="text-muted-foreground">file_count: </span>{fieldText(selectedRun.request_summary.file_count)}</div>
                          <div><span className="text-muted-foreground">file_content_types: </span>{(selectedRun.request_summary.file_content_types ?? []).join(", ") || "-"}</div>
                          <div><span className="text-muted-foreground">input_keys: </span>{(selectedRun.request_summary.input_keys ?? []).join(", ") || "-"}</div>
                        </div>
                      ) : (
                        <p className="mt-2 text-xs text-muted-foreground">没有 request summary。</p>
                      )}
                    </div>

                    <div className="rounded-md border border-border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Internal run</h4>
                      {selectedRun.internal ? (
                        <div className="mt-2 space-y-2 text-xs">
                          <div><span className="text-muted-foreground">kind: </span>{fieldText(selectedRun.internal.kind)}</div>
                          <div className="break-all"><span className="text-muted-foreground">run_id: </span>{fieldText(selectedRun.internal.run_id)}</div>
                          {internalRunHref(selectedRun.internal) ? (
                            <Button size="sm" variant="outline" asChild>
                              <Link href={internalRunHref(selectedRun.internal) || "#"}>打开内部运行详情</Link>
                            </Button>
                          ) : null}
                        </div>
                      ) : (
                        <p className="mt-2 text-xs text-muted-foreground">没有 internal run 记录。</p>
                      )}
                    </div>

                    <div className="rounded-md border border-border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Result</h4>
                      <div className="mt-2">
                        <ExternalRunResultView result={selectedRun.result} />
                      </div>
                    </div>

                    <div className="rounded-md border border-border-faint bg-background p-3">
                      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Artifacts</h4>
                      {selectedRun.artifacts.length ? (
                        <div className="mt-2 space-y-2">
                          {selectedRun.artifacts.map((artifact, index) => (
                            <div key={`${artifact.artifact_id || index}`} className="rounded border border-border-faint bg-muted p-2 text-xs">
                              <div className="font-medium text-foreground">{artifact.original_name || artifact.artifact_id || `artifact-${index + 1}`}</div>
                              <div className="mt-1 text-muted-foreground">
                                {artifact.content_type || "-"} · {artifact.size_bytes ?? "-"} bytes
                              </div>
                              {artifact.sha256 ? <div className="mt-1 break-all font-mono text-[11px] text-muted-foreground">{artifact.sha256}</div> : null}
                            </div>
                          ))}
                        </div>
                      ) : (
                        <p className="mt-2 text-xs text-muted-foreground">没有 artifact。</p>
                      )}
                    </div>

                    {selectedRun.run.error_json ? (
                      <div className="rounded-md border border-danger-border bg-danger-bg p-3">
                        <h4 className="text-xs font-semibold uppercase tracking-wide text-danger-fg">Error</h4>
                        <pre className="mt-2 max-h-[180px] overflow-auto rounded bg-background p-2 text-xs">
                          {JSON.stringify(selectedRun.run.error_json, null, 2)}
                        </pre>
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <p className="mt-3 text-sm text-muted-foreground">选择 Inspect 查看 run、artifacts 和 internal summary。</p>
                )}
              </div>
            </div>
          </PageSectionCard>
            </TabsContent>
          </Tabs>

          <PageSectionCard title="External facade ops" description="系统级 artifact janitor。先 dry-run，再 cleanup。">
            <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-6">
              <div className="flex items-start gap-3">
                <Wrench className="mt-1 size-5 text-muted-foreground" />
                <div>
                  <div className="text-sm font-medium text-foreground">Artifact janitor</div>
                  <div className="mt-1 text-xs text-muted-foreground">
                    Scans external facade artifact storage across tenants. Cleanup is disabled until a dry-run succeeds in this session, then cleanup rescans before deleting.
                  </div>
                </div>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={() => void handleArtifactJanitor(true)} disabled={janitorRunning}>
                  {janitorRunning ? <Loader2 className="size-4 animate-spin" /> : <Search className="size-4" />}
                  Dry-run
                </Button>
                <Button size="sm" variant="outline" onClick={() => void handleArtifactJanitor(false)} disabled={janitorRunning || !janitorDryRunDone}>
                  <ShieldAlert className="size-4" />
                  Cleanup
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
