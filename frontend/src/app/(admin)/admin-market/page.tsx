"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  Globe,
  Loader2,
  RefreshCcw,
  Store,
} from "lucide-react";
import { toast } from "sonner";
import {
  ApiRequestError,
  CreateListingPayload,
  MarketListing,
  SkillItem,
  createMarketListing,
  listMarketListings,
  listSkills,
  publishListing,
  refreshListing,
  revalidateListing,
  unpublishListing,
  updateMarketListing,
} from "@/lib/api";
import { publishStatusBadgeVariant, trustBadgeVariant } from "@/lib/badge-styles";
import { getSkillEntryShellLabel } from "@/lib/skill-launch";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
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
import { Textarea } from "@/components/ui/textarea";
import { DataTablePagination } from "@/components/ui/data-table-pagination";

function MetricCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success";
}) {
  return (
    <div
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : "border-border-faint bg-background/80",
      ].join(" ")}
    >
      <div className="text-badge font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      <div className="mt-1 text-badge leading-relaxed text-muted-foreground">{hint}</div>
    </div>
  );
}

function canonicalBadges(item: {
  skill_kind?: string | null;
  domain_engine?: string | null;
  runtime_adapter?: string | null;
  capability_family?: string | null;
}): string[] {
  return [
    item.skill_kind ? `kind:${item.skill_kind}` : null,
    item.domain_engine ? `domain:${item.domain_engine}` : null,
    item.runtime_adapter ? `runtime:${item.runtime_adapter}` : null,
    item.capability_family ? `family:${item.capability_family}` : null,
  ].filter((value): value is string => Boolean(value));
}

function packageSourceLabel(sourceType?: string | null): string | null {
  const value = String(sourceType ?? "").trim().toLowerCase();
  if (!value) {
    return null;
  }
  switch (value) {
    case "github":
      return "GitHub";
    case "upload_file":
      return "上传文件";
    case "studio":
      return "Studio";
    case "api":
      return "API";
    default:
      return sourceType ?? null;
  }
}

export default function AdminMarketPage(): JSX.Element {
  const [listings, setListings] = useState<MarketListing[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [lastRefreshResult, setLastRefreshResult] = useState<{
    listingId: string;
    listingName: string;
    skillId: string;
    sourceRef?: string;
    packageId?: string | null;
    runtimeMode?: string;
    executionProtocol?: string;
    postCommitError?: string;
    missingDependencies?: string[];
  } | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [creating, setCreating] = useState(false);

  const [formSkillId, setFormSkillId] = useState("");
  const [formDisplayName, setFormDisplayName] = useState("");
  const [formDescription, setFormDescription] = useState("");
  const [formTrustLevel, setFormTrustLevel] = useState("untrusted");
  const [formTags, setFormTags] = useState("");
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  function resetForm() {
    setFormSkillId("");
    setFormDisplayName("");
    setFormDescription("");
    setFormTrustLevel("untrusted");
    setFormTags("");
  }

  useEffect(() => {
    void loadListings();
    void loadSkills();
  }, []);

  async function loadListings(): Promise<void> {
    setLoading(true);
    try {
      const result = await listMarketListings({ include_all: true });
      setListings(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载 listings 失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadSkills(): Promise<void> {
    try {
      const result = await listSkills();
      setSkills(result);
    } catch {
      // ignore
    }
  }

  async function handleCreate(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!formSkillId) {
      toast.error("请选择 Skill");
      return;
    }
    setCreating(true);
    try {
      const payload: CreateListingPayload = {
        skill_id: formSkillId,
        display_name: formDisplayName || undefined,
        display_description: formDescription || undefined,
        trust_level: formTrustLevel as "official" | "community" | "untrusted",
        tags: formTags
          ? formTags.split(",").map((tag) => tag.trim()).filter(Boolean)
          : [],
      };
      await createMarketListing(payload);
      toast.success("Listing 已创建");
      setModalOpen(false);
      resetForm();
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleStatusChange(
    listingId: string,
    newStatus: "published" | "archived",
  ): Promise<void> {
    try {
      await updateMarketListing(listingId, { status: newStatus });
      toast.success(`状态已更新为 ${newStatus}`);
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新失败");
    }
  }

  async function handleGitHubPublish(listingId: string, versionId?: string): Promise<void> {
    try {
      await publishListing(listingId, versionId ? { version_id: versionId } : undefined);
      toast.success("已发布到市场");
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "发布失败");
    }
  }

  async function handleGitHubUnpublish(listingId: string): Promise<void> {
    try {
      await unpublishListing(listingId);
      toast.success("已取消发布（下线）");
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "取消发布失败");
    }
  }

  function showRefreshMessage(result: {
    source_ref?: string;
    package_id?: string | null;
    runtime_mode?: string;
    execution_protocol?: string;
    post_commit_error?: string;
    missing_dependencies?: string[];
  }): void {
    if (result.post_commit_error) {
      toast.warning(`已拉取候选版本，但尚未就绪：${result.post_commit_error}`);
    } else {
      toast.success(`已拉取候选版本 ${result.source_ref?.slice(0, 7)}，发布后生效`);
    }
    if (result.missing_dependencies?.length) {
      toast.warning(
        `沙箱缺失依赖：${result.missing_dependencies.join(", ")}。请前往「沙箱环境」页面添加后重建镜像。`,
        { duration: 8000 },
      );
    }
  }

  async function handleRefresh(record: MarketListing): Promise<void> {
    try {
      const result = await refreshListing(record.listing_id);
      setLastRefreshResult({
        listingId: record.listing_id,
        listingName: record.display_name || record.skill_name || record.skill_id,
        skillId: record.skill_id,
        sourceRef: result.source_ref,
        packageId: result.package_id,
        runtimeMode: result.runtime_mode,
        executionProtocol: result.execution_protocol,
        postCommitError: result.post_commit_error,
        missingDependencies: result.missing_dependencies,
      });
      showRefreshMessage(result);
      await loadListings();
    } catch (error) {
      if (error instanceof ApiRequestError && error.error_code === "runtime_upgrade_required") {
        const confirmed = window.confirm(
          "需要升级运行模式\n\n该技能新版本需要升级到 deep_agent 运行模式，是否确认升级？",
        );
        if (confirmed) {
          try {
            const result = await refreshListing(record.listing_id, { runtime_mode: "deep_agent" });
            setLastRefreshResult({
              listingId: record.listing_id,
              listingName: record.display_name || record.skill_name || record.skill_id,
              skillId: record.skill_id,
              sourceRef: result.source_ref,
              packageId: result.package_id,
              runtimeMode: result.runtime_mode,
              executionProtocol: result.execution_protocol,
              postCommitError: result.post_commit_error,
              missingDependencies: result.missing_dependencies,
            });
            showRefreshMessage(result);
            await loadListings();
          } catch (innerError) {
            toast.error(innerError instanceof Error ? innerError.message : "刷新失败");
          }
        }
      } else {
        toast.error(error instanceof Error ? error.message : "刷新失败");
      }
    }
  }

  async function handleRevalidate(listingId: string): Promise<void> {
    try {
      const result = await revalidateListing(listingId);
      if (result.runtime_status === "ready") {
        toast.success("Runtime 校验通过");
      } else {
        toast.warning(
          `Runtime 状态：${result.runtime_status}${result.runtime_error_text ? ` — ${result.runtime_error_text}` : ""}`,
        );
      }
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "校验失败");
    }
  }

  const paginatedListings = listings.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize,
  );
  const publishedCount = listings.filter((listing) => listing.status === "published").length;
  const githubCount = listings.filter((listing) => listing.source_type === "github").length;

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "Listing 管理" }]} />
      <Main className="space-y-6">
        <section className="rounded-2xl border border-border-faint bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Admin Marketplace</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">Listing 管理</h1>
                <p className="max-w-2xl text-caption-light leading-6 text-muted-foreground">
                  管理市场展示项、GitHub 候选版本和发布状态。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-badge text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">Listing 总数 {listings.length}</Badge>
                <Badge variant="secondary" className="bg-background/80">已发布 {publishedCount}</Badge>
                <Badge variant="secondary" className="bg-background/80">GitHub 来源 {githubCount}</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <MetricCard label="全部 Listing" value={String(listings.length)} hint="包含 draft、published 和 archived。" />
              <MetricCard label="线上可见" value={String(publishedCount)} hint="当前对外可安装的市场项。" tone="success" />
              <MetricCard label="GitHub 同步" value={String(githubCount)} hint="支持刷新候选版本与 runtime 校验。" />
            </div>
          </div>
        </section>

        <PageSectionCard
          title="Listing 列表"
          description="集中查看各个 Listing 的状态、来源与可执行操作。"
          action={(
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => void loadListings()}>
                <RefreshCcw className="mr-2 h-4 w-4" />
                刷新
              </Button>
              <Button size="sm" onClick={() => setModalOpen(true)}>
                创建 Listing
              </Button>
            </div>
          )}
        >
          {loading ? (
            <div className="space-y-3 px-6 py-5">
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-12 w-full" />
            </div>
          ) : listings.length === 0 ? (
            <div className="px-6 py-6">
              <EmptyState
                icon={<Store className="h-10 w-10" />}
                title="还没有市场 Listing"
                description="创建第一条 Listing 后，就可以在市场中发布、校验和管理技能展示项。"
                action={<Button onClick={() => setModalOpen(true)}>创建 Listing</Button>}
              />
            </div>
          ) : (
            <div className="overflow-x-auto px-6 py-5">
              {lastRefreshResult ? (
                <Alert className="mb-4 border-success-border bg-success-bg/60 text-foreground">
                  <AlertDescription className="space-y-2">
                    <div className="font-medium">
                      最近一次刷新：{lastRefreshResult.listingName}
                    </div>
                    <div className="flex flex-wrap gap-2 text-badge">
                      {lastRefreshResult.runtimeMode ? (
                        <Badge variant="secondary">{lastRefreshResult.runtimeMode}</Badge>
                      ) : null}
                      {lastRefreshResult.executionProtocol ? (
                        <Badge variant="outline">{lastRefreshResult.executionProtocol}</Badge>
                      ) : null}
                      {lastRefreshResult.packageId ? (
                        <Badge variant="outline" className="font-mono">
                          {lastRefreshResult.packageId}
                        </Badge>
                      ) : null}
                      {lastRefreshResult.sourceRef ? (
                        <Badge variant="outline">
                          ref:{lastRefreshResult.sourceRef.slice(0, 7)}
                        </Badge>
                      ) : null}
                    </div>
                    <div className="text-badge text-muted-foreground">
                      {lastRefreshResult.postCommitError
                        ? `候选版本已落库，但 bundle/runtime 尚未就绪：${lastRefreshResult.postCommitError}`
                        : "候选版本已写入 latest_imported_version_id，发布候选后才会正式生效。"}
                    </div>
                    {lastRefreshResult.missingDependencies?.length ? (
                      <div className="text-badge text-warning-fg">
                        沙箱缺失依赖：{lastRefreshResult.missingDependencies.join(", ")}
                      </div>
                    ) : null}
                    <div className="flex flex-wrap gap-3 text-badge">
                      {lastRefreshResult.packageId ? (
                        <Link
                          href={`/skill-packages/${lastRefreshResult.packageId}`}
                          className="text-info-fg hover:underline"
                        >
                          查看 Package
                        </Link>
                      ) : null}
                      <Link href="/admin-market" className="text-info-fg hover:underline">
                        查看 Listing
                      </Link>
                      <Link
                        href={`/skills/${lastRefreshResult.skillId}/edit`}
                        className="text-info-fg hover:underline"
                      >
                        打开 Skill
                      </Link>
                    </div>
                  </AlertDescription>
                </Alert>
              ) : null}
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>名称</TableHead>
                    <TableHead>状态</TableHead>
                    <TableHead>信任级别</TableHead>
                    <TableHead>标签</TableHead>
                    <TableHead className="w-20">来源</TableHead>
                    <TableHead>安装数</TableHead>
                    <TableHead className="w-[300px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {paginatedListings.map((record) => {
                    const isGitHub = record.source_type === "github";
                    const hasCandidateVersion = Boolean(
                      isGitHub &&
                      record.latest_imported_version_id &&
                      record.latest_imported_version_id !== record.version_id,
                    );
                    const metadataBadges = canonicalBadges(record);
                    return (
                      <TableRow key={record.listing_id}>
                        <TableCell>
                          <div className="space-y-1">
                            <div className="text-caption font-medium text-foreground">
                              {record.display_name || record.skill_name || record.skill_id}
                            </div>
                            <div className="text-badge text-muted-foreground">{record.skill_id}</div>
                            {metadataBadges.length > 0 ? (
                              <div className="flex flex-wrap gap-1">
                                {metadataBadges.map((badge) => (
                                  <Badge key={badge} variant="outline">{badge}</Badge>
                                ))}
                                {getSkillEntryShellLabel(record.preferred_entry_shell ?? null, record.launch_contract) ? (
                                  <Badge variant="outline">
                                    entry:{getSkillEntryShellLabel(record.preferred_entry_shell ?? null, record.launch_contract)}
                                  </Badge>
                                ) : null}
                              </div>
                            ) : null}
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge variant={publishStatusBadgeVariant(record.status)}>
                            {record.status}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <Badge variant={trustBadgeVariant(record.trust_level)}>
                            {record.trust_level}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {(record.tags ?? []).map((tag) => (
                              <Badge key={tag} variant="secondary">{tag}</Badge>
                            ))}
                          </div>
                        </TableCell>
                        <TableCell>
                          <div className="space-y-1.5">
                            <div className="flex flex-wrap gap-1">
                              <Badge variant={record.source_type === "github" ? "accent" : "secondary"}>
                                {record.source_type}
                              </Badge>
                              {record.package_pack_format ? (
                                <Badge variant="outline">{record.package_pack_format}</Badge>
                              ) : null}
                              {packageSourceLabel(record.package_source_type) ? (
                                <Badge variant="outline">
                                  {packageSourceLabel(record.package_source_type)}
                                </Badge>
                              ) : null}
                            </div>
                            {(record.source_repo || record.source_path) ? (
                              <div className="text-badge text-muted-foreground">
                                {[record.source_repo, record.source_path]
                                  .filter((value): value is string => Boolean(String(value ?? "").trim()))
                                  .join(" / ")}
                              </div>
                            ) : null}
                            {record.package_id ? (
                              <Link
                                href={`/skill-packages/${record.package_id}`}
                                className="inline-flex text-badge text-info-fg hover:underline"
                              >
                                Package {record.package_id.slice(0, 8)}…
                              </Link>
                            ) : null}
                          </div>
                        </TableCell>
                        <TableCell>{record.install_count}</TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {record.status === "draft" ? (
                              <Button
                                size="sm"
                                onClick={() =>
                                  isGitHub
                                    ? void handleGitHubPublish(record.listing_id)
                                    : void handleStatusChange(record.listing_id, "published")
                                }
                              >
                                发布
                              </Button>
                            ) : null}
                            {record.status === "published" && hasCandidateVersion ? (
                              <Button
                                size="sm"
                                onClick={() =>
                                  void handleGitHubPublish(
                                    record.listing_id,
                                    record.latest_imported_version_id ?? undefined,
                                  )
                                }
                              >
                                发布候选
                              </Button>
                            ) : null}
                            {record.status === "published" ? (
                              <Button
                                size="sm"
                                variant="destructive"
                                onClick={() =>
                                  isGitHub
                                    ? void handleGitHubUnpublish(record.listing_id)
                                    : void handleStatusChange(record.listing_id, "archived")
                                }
                              >
                                {isGitHub ? "下线" : "归档"}
                              </Button>
                            ) : null}
                            {isGitHub ? (
                              <>
                                <Button size="sm" variant="outline" onClick={() => void handleRefresh(record)}>
                                  刷新
                                </Button>
                                <Button size="sm" variant="outline" onClick={() => void handleRevalidate(record.listing_id)}>
                                  校验
                                </Button>
                              </>
                            ) : null}
                            {hasCandidateVersion ? <Badge variant="warning">有候选版本</Badge> : null}
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>

                <div className="border-t border-faint px-3">
                  <DataTablePagination
                    page={currentPage}
                    pageSize={pageSize}
                    total={listings.length}
                    onPageChange={setCurrentPage}
                    onPageSizeChange={(size) => {
                      setPageSize(size);
                      setCurrentPage(1);
                    }}
                  />
                </div>
            </div>
          )}
        </PageSectionCard>

        <Dialog open={modalOpen} onOpenChange={setModalOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>创建 Listing</DialogTitle>
            </DialogHeader>
            <form onSubmit={handleCreate} className="flex flex-col gap-4">
              <div>
                <label className="mb-1.5 block text-caption font-medium">选择 Skill</label>
                <Select value={formSkillId} onValueChange={setFormSkillId}>
                  <SelectTrigger>
                    <SelectValue placeholder="选择一个 Skill" />
                  </SelectTrigger>
                  <SelectContent>
                    {skills.map((skill) => (
                      <SelectItem key={skill.skill_id} value={skill.skill_id}>
                        {skill.skill_name} ({skill.skill_code})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label className="mb-1.5 block text-caption font-medium">展示名称</label>
                <Input
                  placeholder="留空则使用 Skill 名称"
                  value={formDisplayName}
                  onChange={(e) => setFormDisplayName(e.target.value)}
                />
              </div>
              <div>
                <label className="mb-1.5 block text-caption font-medium">描述</label>
                <Textarea rows={3} value={formDescription} onChange={(e) => setFormDescription(e.target.value)} />
              </div>
              <div>
                <label className="mb-1.5 block text-caption font-medium">信任级别</label>
                <Select value={formTrustLevel} onValueChange={setFormTrustLevel}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="untrusted">untrusted</SelectItem>
                    <SelectItem value="community">community</SelectItem>
                    <SelectItem value="official">official</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label className="mb-1.5 block text-caption font-medium">标签（逗号分隔）</label>
                <Input
                  placeholder="如：文本分析,数据处理"
                  value={formTags}
                  onChange={(e) => setFormTags(e.target.value)}
                />
              </div>
              <Button type="submit" disabled={creating}>
                {creating ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Globe className="mr-2 h-4 w-4" />}
                创建
              </Button>
            </form>
          </DialogContent>
        </Dialog>
      </Main>
    </>
  );
}
