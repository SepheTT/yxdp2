"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { RefreshCcw, Search, Settings2 } from "lucide-react";
import { toast } from "sonner";
import {
  listExternalExposureReadiness,
  type ExternalExposureReadiness,
} from "@/lib/api";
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

function formatExistingExposure(item: ExternalExposureReadiness): string {
  const exposure = item.existing_exposure;
  if (!exposure) return "-";
  const key = exposure.active_key_prefix ? ` · key ${exposure.active_key_prefix}` : "";
  return `${exposure.status || "-"} · ${exposure.external_skill_id || "-"}${key}`;
}

export default function ExternalApisPage(): JSX.Element {
  const [items, setItems] = useState<ExternalExposureReadiness[]>([]);
  const [loading, setLoading] = useState(false);
  const [tenantId, setTenantId] = useState("");
  const [tenantIdDraft, setTenantIdDraft] = useState("");
  const [capabilityType, setCapabilityType] = useState("__all__");
  const [status, setStatus] = useState("__all__");
  const [profile, setProfile] = useState("__all__");
  const [searchDraft, setSearchDraft] = useState("");
  const [search, setSearch] = useState("");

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

  useEffect(() => {
    void load();
  }, [tenantId, capabilityType, status, profile, search]);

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
              <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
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

          <PageSectionCard title="Readiness 列表" description="列表数据来自 batch/list resolver；前端不复刻 readiness 规则。">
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
        </div>
      </Main>
    </>
  );
}
