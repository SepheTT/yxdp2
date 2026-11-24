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
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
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
      title={hint}
      className={[
        "flex min-h-[38px] items-center justify-between gap-2 rounded-md border px-2 py-1 shadow-sm",
        tone === "success"
          ? "border-success-border bg-success-bg"
          : "border-faint bg-card",
      ].join(" ")}
    >
      <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{value}</div>
    </div>
  );
}

const LISTING_STATUS: Record<string, string> = { draft: "草稿", published: "已发布", archived: "已下线" };
const TRUST_LEVEL: Record<string, string> = { official: "官方", community: "社区", untrusted: "未认证" };
const LISTING_SOURCE: Record<string, string> = {
  github: "GitHub", local: "本地导入", studio: "创作中心", upload_file: "上传文件", api: "接口导入",
};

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
      toast.error("无法加载市场条目，请重试。");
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
      toast.error("请选择能力");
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
      toast.success("市场条目已创建");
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
    newStatus: "archived",
  ): Promise<void> {
    try {
      await updateMarketListing(listingId, { status: newStatus });
      toast.success("条目已下线");
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新失败");
    }
  }

  async function handlePublishListing(listingId: string, versionId?: string): Promise<void> {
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
      toast.warning("候选版本已保存。运行环境暂不可用，请核对后再发布。");
    } else {
      toast.success("已拉取候选版本，发布后生效。");
    }
    if (result.missing_dependencies?.length) {
      toast.warning(
        "运行环境缺少依赖，请检查「能力运行环境」。",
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
          "这个新版本需要升级运行方式。是否继续刷新？",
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
        toast.success("运行校验通过");
      } else {
        toast.warning("运行条件未满足，请检查条目和运行环境。");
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
      <Header />
      <Main className="space-y-6">
        <PageHeader title="市场管理" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        <section className="overflow-hidden rounded-2xl border border-faint shadow-sm">
          <div className="bg-card px-4 py-3">
            <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
              <div className="grid gap-1.5 sm:grid-cols-3 xl:min-w-[456px]">
                <MetricCard label="全部条目" value={String(listings.length)} hint="包含草稿、已发布和已归档。" />
                <MetricCard label="线上可见" value={String(publishedCount)} hint="当前对外可安装的市场项。" tone="success" />
                <MetricCard label="GitHub 同步" value={String(githubCount)} hint="支持刷新候选版本与运行校验。" />
              </div>
            </div>
          </div>
        </section>

        <PageSectionCard
          title="市场条目"
          description="集中查看各个市场条目的状态、来源与可执行操作。"
          action={(
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => void loadListings()}>
                <RefreshCcw className="mr-2 h-4 w-4" />
                刷新
              </Button>
              <Button size="sm" onClick={() => setModalOpen(true)}>
                创建条目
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
                title="还没有市场条目"
                description="创建条目后，可在市场中发布和管理能力。"
                action={<Button onClick={() => setModalOpen(true)}>创建条目</Button>}
              />
            </div>
          ) : (
            <div className="overflow-x-auto px-6 py-5">
              {lastRefreshResult ? (
                <Alert className="mb-4 border-success-border bg-success-bg text-foreground">
                  <AlertDescription className="space-y-2">
                    <div className="font-medium">
                      最近一次刷新：{lastRefreshResult.listingName}
                    </div>
                    <p className="text-sm">
                      {lastRefreshResult.postCommitError
                        ? "候选版本已保存。运行环境暂不可用，请核对后再发布。"
                        : "候选版本已保存，发布后生效。"}
                    </p>
                    {lastRefreshResult.missingDependencies?.length ? <p className="text-sm text-warning-fg">运行环境缺少依赖，请检查能力运行环境。</p> : null}
                    <AdminTechnicalDetails>{() => <pre className="whitespace-pre-wrap break-all">{JSON.stringify(lastRefreshResult, null, 2)}</pre>}</AdminTechnicalDetails>
                    <div className="flex flex-wrap gap-3 text-badge">

                      <Link href="/admin-market" className="text-info-fg hover:underline">
                        查看条目
                      </Link>
                      <Link
                        href={`/skills/${lastRefreshResult.skillId}/edit`}
                        className="text-info-fg hover:underline"
                      >
                        打开能力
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
                    return (
                      <TableRow key={record.listing_id}>
                        <TableCell>
                          <div className="space-y-1">
                            <div className="text-caption font-medium text-foreground">
                              {record.display_name || record.skill_name || "名称未记录"}
                            </div>
                            <AdminTechnicalDetails>{() => <p className="break-all">
                              {[record.skill_id, record.listing_id, record.skill_kind, record.domain_engine, record.runtime_adapter, record.capability_family, record.package_pack_format, record.package_source_type, record.source_repo, record.source_path].filter(Boolean).join(" · ")}
                            </p>}</AdminTechnicalDetails>
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge variant={publishStatusBadgeVariant(record.status)}>
                            {LISTING_STATUS[record.status] || "状态待核对"}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <Badge variant={trustBadgeVariant(record.trust_level)}>
                            {TRUST_LEVEL[record.trust_level] || "待认证"}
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
                          <Badge variant={isGitHub ? "accent" : "secondary"}>{LISTING_SOURCE[record.source_type] || "来源待核对"}</Badge>
                        </TableCell>
                        <TableCell>{record.install_count}</TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {record.status === "draft" ? (
                              <Button
                                size="sm"
                                onClick={() => void handlePublishListing(record.listing_id)}
                              >
                                发布
                              </Button>
                            ) : null}
                            {record.status === "published" && hasCandidateVersion ? (
                              <Button
                                size="sm"
                                onClick={() =>
                                  void handlePublishListing(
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
              <DialogTitle>创建市场条目</DialogTitle>
            </DialogHeader>
            <form onSubmit={handleCreate} className="flex flex-col gap-4">
              <div>
                <label className="mb-1.5 block text-caption font-medium">选择能力</label>
                <Select value={formSkillId} onValueChange={setFormSkillId}>
                  <SelectTrigger>
                    <SelectValue placeholder="选择一个能力" />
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
                  placeholder="留空则使用能力名称"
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
                    <SelectItem value="untrusted">未认证</SelectItem>
                    <SelectItem value="community">社区</SelectItem>
                    <SelectItem value="official">官方</SelectItem>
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
