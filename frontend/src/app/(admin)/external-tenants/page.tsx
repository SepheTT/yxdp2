"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Building2, KeyRound, Loader2, RefreshCcw, Search, ShieldCheck, Wrench } from "lucide-react";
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
import { getStatusLabel } from "@/lib/i18n/status-map";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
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
  { value: "__all__", label: "全部租户" },
  { value: "active", label: "已启用" },
  { value: "disabled", label: "已禁用" },
];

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

function facadeState(tenant: AdminExternalTenantSummary): string {
  if (!tenant.facade_user_exists) return "未创建";
  return tenant.facade_user_active ? "已启用" : "未启用";
}

export default function ExternalTenantsPage(): JSX.Element {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialTenantId = searchParams.get("tenant_id") ?? "";
  const [tenants, setTenants] = useState<AdminExternalTenantSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("__all__");
  const [searchDraft, setSearchDraft] = useState(initialTenantId);
  const [search, setSearch] = useState(initialTenantId);
  const [selectedTenantId, setSelectedTenantId] = useState(initialTenantId);
  const [detail, setDetail] = useState<AdminExternalTenantDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [newTenantId, setNewTenantId] = useState(initialTenantId);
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

  function setSelectedTenant(tenantId: string) {
    setRevealedKey(null);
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
      if (!selectedTenantId && response.tenants?.[0]?.tenant_id) {
        setSelectedTenant(response.tenants[0].tenant_id);
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载租户失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadDetail(tenantId: string) {
    if (!tenantId) {
      setDetail(null);
      return;
    }
    setDetailLoading(true);
    try {
      setDetail(await getAdminExternalTenant(tenantId));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载租户详情失败");
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  }

  useEffect(() => {
    void loadTenants();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, search]);

  useEffect(() => {
    if (selectedTenantId) void loadDetail(selectedTenantId);
    else setDetail(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTenantId]);

  async function handleCreateTenant() {
    const tenantId = newTenantId.trim();
    const tenantName = newTenantName.trim() || tenantId;
    if (!tenantId) {
      toast.error("请填写租户 ID");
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
      setSelectedTenant(response.tenant.tenant_id);
      await loadTenants();
      await loadDetail(response.tenant.tenant_id);
      toast.success("租户已创建");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建租户失败");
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
      toast.success("facade 用户已修复");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "修复 facade 用户失败");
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
      toast.success(nextStatus === "active" ? "租户已启用" : "租户已禁用");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新租户状态失败");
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

  const tenantCount = tenants.length;
  const activeCount = tenants.filter((tenant) => tenant.status === "active").length;
  const exposureCount = tenants.reduce((sum, tenant) => sum + Number(tenant.active_exposure_count || 0), 0);
  const runCount = tenants.reduce((sum, tenant) => sum + Number(tenant.run_count_30d || 0), 0);

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "租户管理" }]} />
      <Main>
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="租户管理"
            description="按外部 API 租户查看 facade 用户、API key、已开放 API 和调用记录。"
            headerClassName="py-3"
            action={
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" onClick={() => void loadTenants()} disabled={loading}>
                  <RefreshCcw className="size-4" />
                  刷新
                </Button>
                <Button size="sm" onClick={() => setCreateOpen(true)}>
                  <Building2 className="size-4" />
                  新建租户
                </Button>
              </div>
            }
          >
            <div className="grid gap-1.5 px-4 py-3 sm:grid-cols-2 xl:grid-cols-4">
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-border-faint bg-card px-2 py-1 shadow-sm">
                <div className="text-[9px] font-medium tracking-wide text-muted-foreground">租户</div>
                <div className="text-sm font-semibold">{tenantCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-border-faint bg-card px-2 py-1 shadow-sm">
                <div className="text-[9px] font-medium tracking-wide text-muted-foreground">已启用</div>
                <div className="text-sm font-semibold">{activeCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-border-faint bg-card px-2 py-1 shadow-sm">
                <div className="text-[9px] font-medium tracking-wide text-muted-foreground">开放 API</div>
                <div className="text-sm font-semibold">{exposureCount}</div>
              </div>
              <div className="flex min-h-[38px] items-center justify-between gap-2 rounded-md border border-border-faint bg-card px-2 py-1 shadow-sm">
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

          <PageSectionCard title="租户列表" description="创建租户后，再从租户详情跳转到外部 API 页面开放具体技能。">
            <ListToolbar>
              <div className="space-y-1.5">
                <div className="text-badge text-muted-foreground">搜索</div>
                <div className="flex items-center gap-2">
                  <Input
                    className="w-64"
                    placeholder="tenant id / 名称"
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
              <EmptyState title="暂无租户" description="创建租户后即可开放外部 API 并查看调用情况。" />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>租户</TableHead>
                    <TableHead>状态</TableHead>
                    <TableHead>facade 用户</TableHead>
                    <TableHead>Key</TableHead>
                    <TableHead>开放 API</TableHead>
                    <TableHead>30 天调用</TableHead>
                    <TableHead>最近调用</TableHead>
                    <TableHead>最近错误</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {tenants.map((tenant) => (
                    <TableRow
                      key={tenant.tenant_id}
                      className={tenant.tenant_id === selectedTenantId ? "bg-muted/40" : "cursor-pointer"}
                      onClick={() => setSelectedTenant(tenant.tenant_id)}
                    >
                      <TableCell>
                        <div className="font-mono text-xs">{tenant.tenant_id}</div>
                        <div className="text-xs text-muted-foreground">{tenant.tenant_name || "-"}</div>
                      </TableCell>
                      <TableCell>
                        <Badge variant={tenantBadgeVariant(tenant.status)}>{tenant.status}</Badge>
                      </TableCell>
                      <TableCell>
                        <div className="text-xs">{facadeState(tenant)}</div>
                        <div className="font-mono text-[11px] text-muted-foreground">{tenant.facade_user_id || "-"}</div>
                      </TableCell>
                      <TableCell className="font-mono text-xs">{tenant.active_key_prefix || "-"}</TableCell>
                      <TableCell>{tenant.active_exposure_count ?? 0}</TableCell>
                      <TableCell>{tenant.run_count_30d ?? 0}</TableCell>
                      <TableCell className="text-xs">{shortDate(tenant.last_run_at)}</TableCell>
                      <TableCell className="font-mono text-xs">{tenant.last_error_code || "-"}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </PageSectionCard>

          <PageSectionCard
            title="租户详情"
            description={selectedTenantId ? `当前租户：${selectedTenantId}` : "选择一个租户查看开放 API 和调用记录。"}
            action={
              selectedTenant ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Button asChild variant="outline" size="sm">
                    <Link href={`/external-apis?tenant_id=${encodeURIComponent(selectedTenant.tenant_id)}`}>
                      去开放 API
                    </Link>
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void handleEnsureFacadeUser()}
                    disabled={busyAction !== null || selectedTenant.status !== "active"}
                  >
                    <Wrench className="size-4" />
                    修复 facade 用户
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
          >
            {!selectedTenantId ? (
              <EmptyState title="未选择租户" description="从上方列表选择一个租户。" />
            ) : detailLoading ? (
              <SectionSkeleton rows={6} />
            ) : !detail ? (
              <EmptyState title="未找到租户" description="请刷新或重新选择租户。" />
            ) : (
              <div className="space-y-6">
                <div className="grid gap-3 lg:grid-cols-4">
                  <div>
                    <div className="text-badge text-muted-foreground">状态</div>
                    <Badge className="mt-1" variant={tenantBadgeVariant(detail.tenant.status)}>{detail.tenant.status}</Badge>
                  </div>
                  <div>
                    <div className="text-badge text-muted-foreground">facade 用户</div>
                    <div className="mt-1 text-sm">{facadeState(detail.tenant)}</div>
                  </div>
                  <div>
                    <div className="text-badge text-muted-foreground">active key</div>
                    <div className="mt-1 font-mono text-xs">{detail.tenant.active_key_prefix || "-"}</div>
                  </div>
                  <div>
                    <div className="text-badge text-muted-foreground">最近错误</div>
                    <div className="mt-1 font-mono text-xs">{detail.tenant.last_error_code || "-"}</div>
                  </div>
                </div>

                <div>
                  <div className="mb-2 text-sm font-semibold">API key</div>
                  {detail.api_keys.length === 0 ? (
                    <EmptyState title="暂无 API key" description="可以通过轮换 key 生成第一把 key。" />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>prefix</TableHead>
                          <TableHead>状态</TableHead>
                          <TableHead>名称</TableHead>
                          <TableHead>创建时间</TableHead>
                          <TableHead>最近使用</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.api_keys.map((key) => (
                          <TableRow key={key.api_key_id || key.key_prefix || "key"}>
                            <TableCell className="font-mono text-xs">{key.key_prefix || "-"}</TableCell>
                            <TableCell><Badge variant={key.status === "active" ? "success" : "outline"}>{key.status || "-"}</Badge></TableCell>
                            <TableCell className="text-xs">{key.display_name || "-"}</TableCell>
                            <TableCell className="text-xs">{shortDate(key.created_at)}</TableCell>
                            <TableCell className="text-xs">{shortDate(key.last_used_at)}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </div>

                <div>
                  <div className="mb-2 text-sm font-semibold">已开放 API</div>
                  {detail.exposures.length === 0 ? (
                    <EmptyState title="暂无开放 API" description="点击“去开放 API”为该租户开放技能。" />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>external_skill_id</TableHead>
                          <TableHead>名称</TableHead>
                          <TableHead>技能</TableHead>
                          <TableHead>适配器</TableHead>
                          <TableHead>状态</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.exposures.map((exposure) => (
                          <TableRow key={exposure.exposure_id}>
                            <TableCell className="font-mono text-xs">{exposure.external_skill_id}</TableCell>
                            <TableCell className="text-xs">{exposure.display_name}</TableCell>
                            <TableCell className="text-xs">{exposure.skill_name || exposure.skill_id}</TableCell>
                            <TableCell className="font-mono text-xs">{exposure.adapter_kind}</TableCell>
                            <TableCell><Badge variant={exposure.status === "active" ? "success" : "outline"}>{exposure.status}</Badge></TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </div>

                <div>
                  <div className="mb-2 text-sm font-semibold">最近调用</div>
                  {detail.runs.length === 0 ? (
                    <EmptyState title="暂无调用记录" description="调用外部 API 后会显示最近运行。" />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>run</TableHead>
                          <TableHead>API</TableHead>
                          <TableHead>状态</TableHead>
                          <TableHead>错误</TableHead>
                          <TableHead>创建时间</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.runs.map((run) => {
                          const errorCode = typeof run.error_json?.code === "string" ? run.error_json.code : "";
                          return (
                            <TableRow key={run.external_run_id}>
                              <TableCell className="font-mono text-xs">{run.external_run_id}</TableCell>
                              <TableCell className="font-mono text-xs">{run.external_skill_id || "-"}</TableCell>
                              <TableCell><Badge variant={runBadgeVariant(run.status)}>{getStatusLabel(run.status)}</Badge></TableCell>
                              <TableCell className="font-mono text-xs">{errorCode || "-"}</TableCell>
                              <TableCell className="text-xs">{shortDate(run.created_at)}</TableCell>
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
            <DialogTitle>新建外部 API 租户</DialogTitle>
            <DialogDescription>创建租户、facade 用户和第一把 API key。已有租户不会被覆盖。</DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 py-2">
            <div className="grid gap-1.5">
              <Label htmlFor="tenant-id">租户 ID</Label>
              <Input id="tenant-id" value={newTenantId} onChange={(event) => setNewTenantId(event.target.value)} placeholder="hospital-b" />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="tenant-name">租户名称</Label>
              <Input id="tenant-name" value={newTenantName} onChange={(event) => setNewTenantName(event.target.value)} placeholder="Hospital B" />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="tenant-department">部门</Label>
              <Input id="tenant-department" value={newTenantDepartment} onChange={(event) => setNewTenantDepartment(event.target.value)} placeholder="external" />
            </div>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={newTenantActive} onCheckedChange={(checked) => setNewTenantActive(checked === true)} />
              立即启用租户
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={newTenantEnsureUser} onCheckedChange={(checked) => setNewTenantEnsureUser(checked === true)} />
              自动创建并启用 facade 用户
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
