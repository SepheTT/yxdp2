"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import type { ReactNode } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Building2, KeyRound, Loader2, RefreshCcw, Search, ShieldCheck, Wrench, X } from "lucide-react";
import { toast } from "sonner";
import {
  createAdminExternalTenant,
  ensureAdminExternalTenantFacadeUser,
  getAdminExternalTenant,
  listAdminExternalTenants,
  rotateAdminExternalTenantKey,
  updateAdminExternalTenant,
  type AdminExternalTenantDetail,
  type AdminExternalTenantSummary,
} from "@/lib/api";
import { RunArchiveAction, RunArchiveFilter } from "@/components/skill-run/RunArchiveControls";
import { getStatusLabel } from "@/lib/i18n/status-map";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
  { value: "__all__", label: "全部调用方" },
  { value: "active", label: "已启用" },
  { value: "disabled", label: "已禁用" },
];

const INTERFACE_LABELS = new Map([
  ["general_json_skill", "文本调用"],
  ["general_file_skill", "文件调用"],
  ["case_review_pdf", "病历文件审查"],
]);

function accountStatusLabel(status: string | null | undefined): string {
  switch (status) {
    case "active": return "已启用";
    case "disabled": return "已禁用";
    case "revoked": return "已撤销";
    case "suspended": return "已暂停";
    case "archived": return "已归档";
    default: return "状态待核对";
  }
}

function externalErrorLabel(code: string | null | undefined): string {
  if (!code) return "—";
  if (code === "INTERNAL_RUN_FAILED") return "这次调用未完成，请查看调用记录。";
  return "这次调用遇到问题，请查看调用记录。";
}

function tenantBadgeVariant(status: string | null | undefined): "default" | "secondary" | "destructive" | "outline" | "success" {
  switch (status) {
    case "active":
      return "success";
    case "disabled":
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
    case "accepted":
      return "default";
    default:
      return "secondary";
  }
}

function shortDate(value: string | null | undefined): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function facadeState(tenant: AdminExternalTenantSummary): string | null {
  if (!tenant.facade_user_exists) return "未创建";
  if (tenant.facade_user_active === (tenant.status === "active")) return null;
  return tenant.facade_user_active ? "已启用" : "未启用";
}

function DetailMetric({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}): JSX.Element {
  return (
    <div className="rounded-md border border-faint bg-secondary/40 px-3 py-2">
      <div className="text-badge text-muted-foreground">{label}</div>
      <div className="mt-1 min-h-[22px] text-sm">{children}</div>
    </div>
  );
}

export default function ExternalTenantsPage(): JSX.Element {
  const router = useRouter();
  const searchParams = useSearchParams();
  const tenantIdFromUrl = searchParams.get("tenant_id") ?? "";
  const [tenants, setTenants] = useState<AdminExternalTenantSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("__all__");
  const [searchDraft, setSearchDraft] = useState("");
  const [search, setSearch] = useState("");
  const [selectedTenantId, setSelectedTenantId] = useState(tenantIdFromUrl);
  const [detail, setDetail] = useState<AdminExternalTenantDetail | null>(null);
  const [runsArchived, setRunsArchived] = useState(false);
  const [runsRevision, setRunsRevision] = useState(0);
  const detailRequest = useRef(0);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [newTenantId, setNewTenantId] = useState(tenantIdFromUrl);
  const [newTenantName, setNewTenantName] = useState("");
  const [newTenantDepartment, setNewTenantDepartment] = useState("external");
  const [newTenantActive, setNewTenantActive] = useState(true);
  const [newTenantEnsureUser, setNewTenantEnsureUser] = useState(true);
  const [newTenantGenerateKey, setNewTenantGenerateKey] = useState(true);
  const [revealedKey, setRevealedKey] = useState<string | null>(null);

  const selectedTenant = useMemo(
    () => tenants.find((tenant) => tenant.tenant_id === selectedTenantId) ?? detail?.tenant ?? null,
    [detail?.tenant, selectedTenantId, tenants],
  );

  function setSelectedTenant(tenantId: string, options?: { preserveRevealedKey?: boolean }) {
    if (!options?.preserveRevealedKey) setRevealedKey(null);
    setSelectedTenantId(tenantId);
    const params = new URLSearchParams(searchParams.toString());
    if (tenantId) params.set("tenant_id", tenantId);
    else params.delete("tenant_id");
    router.replace(params.toString() ? `/external-tenants?${params.toString()}` : "/external-tenants", { scroll: false });
  }

  async function loadTenants() {
    setLoading(true);
    try {
      const response = await listAdminExternalTenants({
        status: status === "__all__" ? undefined : status,
        search: search || undefined,
        limit: 100,
      });
      setTenants(response.tenants ?? []);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载 外部系统访问账号失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadDetail(tenantId: string) {
    const request = ++detailRequest.current;
    if (!tenantId) {
      setDetail(null);
      setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    try {
      const next = await getAdminExternalTenant(tenantId, runsArchived);
      if (request === detailRequest.current) setDetail(next);
    } catch (error) {
      if (request === detailRequest.current) {
        toast.error(error instanceof Error ? error.message : "加载外部系统访问账号详情失败");
        setDetail(null);
      }
    } finally {
      if (request === detailRequest.current) setDetailLoading(false);
    }
  }

  useEffect(() => {
    void loadTenants();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, search]);

  useEffect(() => {
    setSelectedTenantId(tenantIdFromUrl);
    if (tenantIdFromUrl) setNewTenantId(tenantIdFromUrl);
  }, [tenantIdFromUrl]);

  useEffect(() => {
    void loadDetail(selectedTenantId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTenantId, runsArchived, runsRevision]);

  async function handleCreateTenant() {
    const tenantId = newTenantId.trim();
    const tenantName = newTenantName.trim() || tenantId;
    if (!tenantId) {
      toast.error("请填写调用方 ID");
      return;
    }
    setBusyAction("create");
    try {
      const response = await createAdminExternalTenant({
        tenant_id: tenantId,
        tenant_name: tenantName,
        department: newTenantDepartment.trim() || "external",
        status: newTenantActive ? "active" : "disabled",
        ensure_facade_user: newTenantEnsureUser,
        generate_api_key: newTenantGenerateKey,
      });
      setRevealedKey(response.api_key?.plaintext_key || null);
      setCreateOpen(false);
      setSelectedTenant(response.tenant.tenant_id, { preserveRevealedKey: true });
      await loadTenants();
      await loadDetail(response.tenant.tenant_id);
      toast.success("外部系统访问账号已创建");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建 外部系统访问账号失败");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleEnsureFacadeUser() {
    if (!selectedTenantId) return;
    setBusyAction("ensure-user");
    try {
      await ensureAdminExternalTenantFacadeUser(selectedTenantId);
      await loadTenants();
      await loadDetail(selectedTenantId);
      toast.success("外部调用账号已修复");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "修复外部调用账号失败");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleToggleStatus() {
    if (!selectedTenant) return;
    const nextStatus = selectedTenant.status === "active" ? "disabled" : "active";
    setBusyAction("status");
    try {
      await updateAdminExternalTenant(selectedTenant.tenant_id, { status: nextStatus });
      await loadTenants();
      await loadDetail(selectedTenant.tenant_id);
      toast.success(nextStatus === "active" ? "外部系统访问账号已启用" : "外部系统访问账号已禁用");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新 外部系统访问账号状态失败");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleRotateKey() {
    if (!selectedTenantId) return;
    if (!window.confirm("轮换后旧 key 将无法发起新请求，确认继续？")) return;
    setBusyAction("rotate-key");
    try {
      const response = await rotateAdminExternalTenantKey(selectedTenantId);
      setRevealedKey(response.api_key?.plaintext_key || null);
      await loadTenants();
      await loadDetail(selectedTenantId);
      toast.success("API key 已轮换");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "轮换 API key 失败");
    } finally {
      setBusyAction(null);
    }
  }

  const showAccountState = tenants.some(tenant => facadeState(tenant) !== null);
  const tenantCount = tenants.length;
  const activeCount = tenants.filter((tenant) => tenant.status === "active").length;
  const exposureCount = tenants.reduce((sum, tenant) => sum + Number(tenant.active_exposure_count || 0), 0);
  const runCount = tenants.reduce((sum, tenant) => sum + Number(tenant.run_count_30d || 0), 0);

  return (
    <>
      <Header />
      <Main>
        <PageHeader title="外部系统访问账号" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="账号概况"
            headerClassName="py-3"
            action={
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" onClick={() => void loadTenants()} disabled={loading}>
                  <RefreshCcw className="size-4" />
                  刷新
                </Button>
                <Button size="sm" onClick={() => setCreateOpen(true)}>
                  <Building2 className="size-4" />
                  新建调用方
                </Button>
              </div>
            }
          >
            <div className="grid gap-1.5 px-4 py-3 sm:grid-cols-2 xl:grid-cols-4">
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="text-[9px] font-medium tracking-wide text-muted-foreground">调用方</div>
                <div className="text-sm font-semibold">{tenantCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="text-[9px] font-medium tracking-wide text-muted-foreground">已启用</div>
                <div className="text-sm font-semibold">{activeCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="text-[9px] font-medium tracking-wide text-muted-foreground">开放 API</div>
                <div className="text-sm font-semibold">{exposureCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-faint bg-card px-2 py-1 shadow-sm">
                <div className="text-[9px] font-medium tracking-wide text-muted-foreground">30 天调用</div>
                <div className="text-sm font-semibold">{runCount}</div>
              </div>
            </div>
          </PageSectionCard>

          {revealedKey ? (
            <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
              <div className="font-semibold">API key 仅显示一次</div>
              <div className="mt-1 font-mono break-all">{revealedKey}</div>
            </div>
          ) : null}

          <PageSectionCard title="调用方列表" description="创建调用方后，可进入详情并为其开放具体能力。">
            <ListToolbar>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">搜索</div>
                <div className="flex items-center gap-2">
                  <Input
                    className="w-64"
                    placeholder="调用方 ID / 名称"
                    value={searchDraft}
                    onChange={(event) => setSearchDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") setSearch(searchDraft.trim());
                    }}
                  />
                  <Button variant="outline" size="icon" onClick={() => setSearch(searchDraft.trim())}>
                    <Search className="size-4" />
                  </Button>
                </div>
              </div>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">状态</div>
                <Select value={status} onValueChange={setStatus}>
                  <SelectTrigger className="w-44">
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
            </ListToolbar>
            {loading ? (
              <SectionSkeleton rows={6} />
            ) : tenants.length === 0 ? (
              <EmptyState title="暂无调用方" description="创建调用方后即可开放外部 API 并查看调用情况。" />
            ) : (
              <Table className="table-fixed">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[18%] whitespace-nowrap">调用方</TableHead>
                    <TableHead className="w-[8%] whitespace-nowrap">状态</TableHead>
                    {showAccountState && <TableHead className="w-[15%] whitespace-nowrap">外部调用账号</TableHead>}
                    <TableHead className="w-[16%] whitespace-nowrap">Key</TableHead>
                    <TableHead className="w-[8%] whitespace-nowrap">开放 API</TableHead>
                    <TableHead className="w-[8%] whitespace-nowrap">30天调用</TableHead>
                    <TableHead className="w-[12%] whitespace-nowrap">最近调用</TableHead>
                    <TableHead className="w-[8%] whitespace-nowrap">最近错误</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {tenants.map((tenant) => (
                    <TableRow
                      key={tenant.tenant_id}
                      className={tenant.tenant_id === selectedTenantId ? "bg-muted/40" : "cursor-pointer"}
                      onClick={() => setSelectedTenant(tenant.tenant_id)}
                    >
                      <TableCell className="overflow-hidden">
                        <div className="truncate font-mono text-xs" title={tenant.tenant_id}>{tenant.tenant_id}</div>
                        <div className="truncate text-xs text-muted-foreground" title={tenant.tenant_name || "-"}>{tenant.tenant_name || "-"}</div>
                      </TableCell>
                      <TableCell className="whitespace-nowrap">
                        <Badge variant={tenantBadgeVariant(tenant.status)}>{accountStatusLabel(tenant.status)}</Badge>
                      </TableCell>
                      {showAccountState && <TableCell className="text-xs">{facadeState(tenant) || "—"}</TableCell>}
                      <TableCell className="overflow-hidden font-mono text-xs">
                        <div className="truncate" title={tenant.active_key_prefix || "-"}>{tenant.active_key_prefix || "-"}</div>
                      </TableCell>
                      <TableCell className="whitespace-nowrap">{tenant.active_exposure_count ?? 0}</TableCell>
                      <TableCell className="whitespace-nowrap">{tenant.run_count_30d ?? 0}</TableCell>
                      <TableCell className="text-xs whitespace-nowrap">{shortDate(tenant.last_run_at)}</TableCell>
                      <TableCell className="overflow-hidden font-mono text-xs">
                        <div>{externalErrorLabel(tenant.last_error_code)}</div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </PageSectionCard>

          <PageSectionCard
            title="调用方详情"
            description={selectedTenantId ? `当前调用方：${selectedTenantId}` : "选择一个调用方查看开放 API 和调用记录。"}
            action={
              selectedTenant ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Button asChild variant="outline" size="sm">
                    <Link href={`/external-apis?tenant_id=${encodeURIComponent(selectedTenant.tenant_id)}`}>
                      去开放 API
                    </Link>
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => setSelectedTenant("")}>
                    <X className="size-4" />
                    取消选择
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void handleEnsureFacadeUser()}
                    disabled={busyAction !== null || selectedTenant.status !== "active"}
                  >
                    <Wrench className="size-4" />
                    修复外部调用账号
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => void handleRotateKey()} disabled={busyAction !== null}>
                    <KeyRound className="size-4" />
                    轮换 key
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => void handleToggleStatus()} disabled={busyAction !== null}>
                    <ShieldCheck className="size-4" />
                    {selectedTenant.status === "active" ? "禁用" : "启用"}
                  </Button>
                </div>
              ) : null
            }
            contentClassName="px-4 py-4"
          >
            {!selectedTenantId ? (
              <EmptyState title="未选择调用方" description="从上方列表选择一个调用方。" />
            ) : detailLoading ? (
              <SectionSkeleton rows={6} />
            ) : !detail ? (
              <EmptyState title="未找到调用方" description="请刷新或重新选择调用方。" />
            ) : (
              <div className="space-y-5">
                <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
                  <DetailMetric label="状态">
                    <Badge variant={tenantBadgeVariant(detail.tenant.status)}>{accountStatusLabel(detail.tenant.status)}</Badge>
                  </DetailMetric>
                  {facadeState(detail.tenant) && <DetailMetric label="外部调用账号">{facadeState(detail.tenant)}</DetailMetric>}
                  <DetailMetric label="现用密钥">
                    <div className="font-mono text-xs whitespace-nowrap">{detail.tenant.active_key_prefix || "-"}</div>
                  </DetailMetric>
                  <DetailMetric label="最近错误">
                    <div>{externalErrorLabel(detail.tenant.last_error_code)}</div>
                    {detail.tenant.last_error_code && <AdminTechnicalDetails>{() => <code>{detail.tenant.last_error_code}</code>}</AdminTechnicalDetails>}
                  </DetailMetric>
                </div>
                {detail.tenant.facade_user_id && <AdminTechnicalDetails title="外部调用账号技术详情">
                  {() => <code className="break-all">{detail.tenant.facade_user_id}</code>}
                </AdminTechnicalDetails>}

                <div className="space-y-2">
                  <div className="mb-2 text-sm font-semibold">API key</div>
                  {detail.api_keys.length === 0 ? (
                    <EmptyState title="暂无 API key" description="可以通过轮换 key 生成第一把 key。" />
                  ) : (
                    <Table className="min-w-[760px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead>密钥前缀</TableHead>
                          <TableHead>状态</TableHead>
                          <TableHead>名称</TableHead>
                          <TableHead>创建时间</TableHead>
                          <TableHead>最近使用</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.api_keys.map((key) => (
                          <TableRow key={key.api_key_id || key.key_prefix || "key"}>
                            <TableCell className="font-mono text-xs whitespace-nowrap">{key.key_prefix || "-"}</TableCell>
                            <TableCell className="whitespace-nowrap"><Badge variant={key.status === "active" ? "success" : "outline"}>{accountStatusLabel(key.status)}</Badge></TableCell>
                            <TableCell className="text-xs">{key.display_name || "-"}</TableCell>
                            <TableCell className="text-xs whitespace-nowrap">{shortDate(key.created_at)}</TableCell>
                            <TableCell className="text-xs whitespace-nowrap">{shortDate(key.last_used_at)}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </div>

                <div className="space-y-2">
                  <div className="mb-2 text-sm font-semibold">已开放 API</div>
                  {detail.exposures.length === 0 ? (
                    <EmptyState title="暂无开放 API" description="点击“去开放 API”为该调用方开放能力。" />
                  ) : (
                    <Table className="min-w-[900px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead>对外能力编号</TableHead>
                          <TableHead>名称</TableHead>
                          <TableHead>能力</TableHead>
                          <TableHead>调用方式</TableHead>
                          <TableHead>状态</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.exposures.map((exposure) => (
                          <TableRow key={exposure.exposure_id}>
                            <TableCell className="font-mono text-xs whitespace-nowrap">{exposure.external_skill_id}</TableCell>
                            <TableCell className="text-xs">{exposure.display_name}</TableCell>
                            <TableCell className="text-xs">{exposure.skill_name || exposure.skill_id}</TableCell>
                            <TableCell className="text-xs whitespace-nowrap">
                              {INTERFACE_LABELS.get(exposure.adapter_kind) ?? "调用方式待核对"}
                              <AdminTechnicalDetails>{() => <p>{exposure.adapter_kind}</p>}</AdminTechnicalDetails>
                            </TableCell>
                            <TableCell className="whitespace-nowrap"><Badge variant={exposure.status === "active" ? "success" : "outline"}>{accountStatusLabel(exposure.status)}</Badge></TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </div>

                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold">最近调用</h3>
                    <RunArchiveFilter archived={runsArchived} onChange={setRunsArchived} />
                  </div>
                  {detail.runs.length === 0 ? (
                    <EmptyState title={runsArchived ? "暂无已归档记录" : "暂无调用记录"}
                      description={runsArchived ? "切回当前记录查看其他调用。" : "调用完成后可在这里查看结果。"} />
                  ) : (
                    <Table className="min-w-[920px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead>调用详情</TableHead>
                          <TableHead>API</TableHead>
                          <TableHead>状态</TableHead>
                          <TableHead>错误</TableHead>
                          <TableHead>创建时间</TableHead>
                          <TableHead>操作</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.runs.map((run) => {
                          const errorCode = typeof run.error_json?.code === "string" ? run.error_json.code : "";
                          return (
                            <TableRow key={run.external_run_id}>
                              <TableCell><AdminTechnicalDetails>{() => <code>{run.external_run_id}</code>}</AdminTechnicalDetails></TableCell>
                              <TableCell className="font-mono text-xs whitespace-nowrap">{run.external_skill_id || "-"}</TableCell>
                              <TableCell className="whitespace-nowrap"><Badge variant={runBadgeVariant(run.status)}>{getStatusLabel(run.status)}</Badge></TableCell>
                              <TableCell>{externalErrorLabel(errorCode)}{errorCode && <AdminTechnicalDetails>{() => <code>{errorCode}</code>}</AdminTechnicalDetails>}</TableCell>
                              <TableCell className="text-xs whitespace-nowrap">{shortDate(run.created_at)}</TableCell>
                              <TableCell>
                                {run.archive_run_id && (
                                  <RunArchiveAction runId={run.archive_run_id} archivedAt={run.archived_at}
                                    onChanged={() => setRunsRevision(value => value + 1)} />
                                )}
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  )}
                </div>
              </div>
            )}
          </PageSectionCard>
        </div>
      </Main>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-[560px]">
          <DialogHeader>
            <DialogTitle>新建 外部系统访问账号</DialogTitle>
            <DialogDescription>创建调用方访问身份和第一把 API key；已有调用方不会被覆盖。</DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 py-2">
            <div className="grid gap-1.5">
              <Label htmlFor="tenant-id">调用方 ID</Label>
              <Input id="tenant-id" value={newTenantId} onChange={(event) => setNewTenantId(event.target.value)} placeholder="hospital-b" />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="tenant-name">调用方名称</Label>
              <Input id="tenant-name" value={newTenantName} onChange={(event) => setNewTenantName(event.target.value)} placeholder="Hospital B" />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="tenant-department">部门</Label>
              <Input id="tenant-department" value={newTenantDepartment} onChange={(event) => setNewTenantDepartment(event.target.value)} placeholder="external" />
            </div>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={newTenantActive} onCheckedChange={(checked) => setNewTenantActive(checked === true)} />
              立即启用调用方
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={newTenantEnsureUser} onCheckedChange={(checked) => setNewTenantEnsureUser(checked === true)} />
              自动创建并启用外部调用账号
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={newTenantGenerateKey} onCheckedChange={(checked) => setNewTenantGenerateKey(checked === true)} />
              创建第一把 API key
            </label>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>取消</Button>
            <Button onClick={() => void handleCreateTenant()} disabled={busyAction === "create"}>
              {busyAction === "create" ? <Loader2 className="size-4 animate-spin" /> : <Building2 className="size-4" />}
              创建
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
