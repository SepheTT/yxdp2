"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Loader2, Search, Undo2 } from "lucide-react";
import { toast } from "sonner";
import {
  type LocalSkillPackageImportResult,
  type SkillItem,
  importRepoShortcutFromUrl,
  importLocalSkillPackage,
  importSkillFromUrl,
  listGitHubSources,
  listSkills,
  parseImportUrl,
  archiveSkill,
  restoreSkill,
  deleteSkill,
  getSkillLifecycleImpact,
} from "@/lib/api";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { cn } from "@/lib/utils";
import SkillRepoImportPanel from "./SkillRepoImportPanel";

function formatDateTime(raw: string | null | undefined): string {
  if (!raw) return "-";
  try {
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) return raw;
    return date.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return raw;
  }
}

const RUN_BLOCK_REASONS = new Map([
  ["runtime_not_ready", "运行环境还没准备好，请查看能力运行环境。"],
  ["no_bound_files", "这项能力还没有绑定运行所需的文件。"],
  ["drift_repair_required", "能力配置需要修复，请检查能力设置。"],
  ["no_published_version", "没有可运行的已发布版本，请检查发布情况。"],
  ["not_published", "这项能力还没有生效的发布版本。"],
  ["install_required", "请先安装这项能力。"],
  ["skill_not_found", "找不到这项能力，请刷新列表后重试。"],
]);

function skillRunReadiness(skill: SkillItem): {
  label: string;
  variant: "success" | "warning" | "secondary";
  detail?: string;
} {
  if (skill.status === "archived") {
    return { label: "已下线", variant: "secondary" };
  }
  if (skill.status !== "published") {
    return { label: "草稿", variant: "secondary" };
  }
  if (skill.can_run === false) {
    return {
      label: "暂不可运行",
      variant: "warning",
      detail: RUN_BLOCK_REASONS.get(skill.run_block_reason ?? "") ?? "当前运行条件未满足，请检查能力设置。",
    };
  }
  return { label: "已发布", variant: "success" };
}

function ToolbarField({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <div className="text-badge text-muted-foreground">{label}</div>
      {children}
    </div>
  );
}

export default function SkillsPage(): JSX.Element {
  const localFileInputRef = useRef<HTMLInputElement | null>(null);
  const localDirectoryInputRef = useRef<HTMLInputElement | null>(null);
  const [importUrlValue, setImportUrlValue] = useState("");
  const [importingUrl, setImportingUrl] = useState(false);
  const [importingLocal, setImportingLocal] = useState(false);
  const [lastLocalImportResult, setLastLocalImportResult] = useState<LocalSkillPackageImportResult | null>(null);
  const [lastUrlImportResult, setLastUrlImportResult] = useState<
    | {
        mode: "repo";
        skill_id: string;
        listing_id: string;
        package_id?: string | null;
        source_path: string;
        runtime_mode: string;
        execution_protocol?: string;
        post_commit_error?: string;
        missing_dependencies?: string[];
      }
    | {
        mode: "url";
        skill_id: string;
        listing_id?: string | null;
        package_id?: string | null;
        skill_name: string;
        skill_category: string;
        validation_result: string;
      }
    | null
  >(null);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [repoDrawerOpen, setRepoDrawerOpen] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [filterCategory, setFilterCategory] = useState<string>("__all__");
  const [filterStatus, setFilterStatus] = useState<string>("__all__");
  const [filterExecutionProfile, setFilterExecutionProfile] = useState<string>("__all__");
  const [filterCapabilityType, setFilterCapabilityType] = useState<string>("__all__");
  const [filterVisibilityScope, setFilterVisibilityScope] = useState<string>("__all__");
  const [filterTag, setFilterTag] = useState("");
  const [sortBy, setSortBy] = useState<"updated_at" | "created_at" | "name" | "category">("updated_at");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");
  const [filters, setFilters] = useState<{
    category?: string;
    status?: string;
    keyword?: string;
    capability_type?: string;
    execution_profile?: string;
    visibility_scope?: string;
    tag?: string;
    sort_by?: "updated_at" | "created_at" | "name" | "category";
    sort_order?: "asc" | "desc";
  }>({});
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [onlyUnavailable, setOnlyUnavailable] = useState(false);
  const [focusedSkillId, setFocusedSkillId] = useState<string | null>(null);

  useEffect(() => {
    setFocusedSkillId(new URLSearchParams(window.location.search).get("focus"));
  }, []);

  const categoryOptions = Array.from(
    new Set(skills.map((skill) => skill.skill_category).filter(Boolean)),
  ).sort();

  useEffect(() => {
    void load();
  }, [filters]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listSkills({ ...filters, include_run_summary: true });
      setSkills(result);
      setLoadError(null);
      setCurrentPage(1);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "能力列表加载失败");
      toast.error("能力列表加载失败");
    } finally {
      setLoading(false);
    }
  }

  function applyFilters(): void {
    setFocusedSkillId(null);
    setOnlyUnavailable(filterStatus === "unavailable");
    setFilters({
      category: filterCategory === "__all__" ? undefined : filterCategory,
      status: filterStatus === "__all__" ? undefined : filterStatus === "unavailable" ? "published" : filterStatus,
      keyword: keyword.trim() || undefined,
      capability_type: filterCapabilityType === "__all__" ? undefined : filterCapabilityType,
      execution_profile: filterExecutionProfile === "__all__" ? undefined : filterExecutionProfile,
      visibility_scope: filterVisibilityScope === "__all__" ? undefined : filterVisibilityScope,
      tag: filterTag.trim() || undefined,
      sort_by: sortBy,
      sort_order: sortOrder,
    });
  }

  function resetFilters(): void {
    setFocusedSkillId(null);
    setOnlyUnavailable(false);
    setKeyword("");
    setFilterCategory("__all__");
    setFilterStatus("__all__");
    setFilterExecutionProfile("__all__");
    setFilterCapabilityType("__all__");
    setFilterVisibilityScope("__all__");
    setFilterTag("");
    setSortBy("updated_at");
    setSortOrder("desc");
    setFilters({});
  }

  async function onImportUrl(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    const url = importUrlValue.trim();
    if (!url) {
      toast.error("请输入 SKILL.md 的 URL");
      return;
    }

    setImportingUrl(true);
    try {
      const sources = await listGitHubSources().catch(() => []);
      const parsed = parseImportUrl(url, sources);
      if (parsed) {
        const result = await importRepoShortcutFromUrl(url, sources);
        setLastUrlImportResult({
          mode: "repo",
          skill_id: result.skill_id,
          listing_id: result.listing_id,
          package_id: result.package_id,
          source_path: result.source_path,
          runtime_mode: result.runtime_mode,
          execution_protocol: result.execution_protocol,
          post_commit_error: result.post_commit_error,
          missing_dependencies: result.missing_dependencies,
        });
        if (result.post_commit_error) {
          toast.warning("能力已导入，运行环境还没准备好，请查看导入结果。");
        } else {
          toast.success("能力已导入。");
        }
        if (result.missing_dependencies?.length) {
          toast.warning("运行环境缺少依赖，请检查「能力运行环境」。", { duration: 8000 });
        }
        await load();
        return;
      }

      const result = await importSkillFromUrl(url);
      setLastUrlImportResult({
        mode: "url",
        skill_id: result.skill_id,
        listing_id: result.listing_id,
        package_id: result.package_id,
        skill_name: result.skill_name,
        skill_category: result.skill_category,
        validation_result: result.validation_result,
      });
      toast.success(`已导入能力：${result.skill_name}。`);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "从网址导入失败");
    } finally {
      setImportingUrl(false);
    }
  }

  async function onImportLocalFiles(event: React.ChangeEvent<HTMLInputElement>): Promise<void> {
    const input = event.currentTarget;
    const files = Array.from(input.files ?? []);
    if (!files.length) {
      return;
    }
    const relativePaths = files.map((file) => {
      const candidate = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
      return candidate && candidate.trim() ? candidate : file.name;
    });

    setImportingLocal(true);
    try {
      const result = await importLocalSkillPackage(files, { relative_paths: relativePaths });
      setLastLocalImportResult(result);
      toast.success("本地能力包已导入。");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "本地导入失败");
    } finally {
      setImportingLocal(false);
      input.value = "";
    }
  }

  const visibleSkills = skills.filter((skill) =>
    (!focusedSkillId || skill.skill_id === focusedSkillId) &&
    (!onlyUnavailable || (skill.status === "published" && skill.can_run === false)),
  );
  const paginatedSkills = visibleSkills.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize,
  );
  const activeFilterCount = [
    focusedSkillId,
    filters.category,
    filters.status,
    filters.keyword,
    filters.capability_type,
    filters.execution_profile,
    filters.visibility_scope,
    filters.tag,
  ].filter(Boolean).length;

  return (
    <>
      <Header />
      <Main>
        <div className="flex flex-col gap-6">
          <PageHeader title="能力管理" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
          <details className="rounded-md border border-faint bg-card px-4 py-3">
            <summary className="cursor-pointer font-medium">导入能力</summary>
          <PageSectionCard
            title="选择导入方式"
          >
            <div className="grid grid-cols-1 gap-0 px-6 py-6 xl:grid-cols-[1fr_auto_1fr_auto_1fr]">
              <div id="import-url" className="rounded-md border border-faint bg-secondary p-4">
                <h4 className="mb-2 text-caption font-medium text-foreground">从网址导入</h4>
                <form onSubmit={onImportUrl} className="flex flex-col gap-2 sm:flex-row">
                  <Input
                    placeholder="https://clawhub.ai/owner/skill 或 GitHub raw URL"
                    value={importUrlValue}
                    onChange={(event) => setImportUrlValue(event.target.value)}
                    required
                    className="flex-1"
                  />
                  <Button type="submit" disabled={importingUrl} size="sm">
                    {importingUrl ? <Loader2 className="size-4 animate-spin" /> : null}
                    导入
                  </Button>
                </form>
                <p className="mt-2 text-badge leading-relaxed text-muted-foreground">
                  支持 ClawHub、GitHub、Gitee 等公开仓库中的 `SKILL.md` 地址。
                </p>
                {lastUrlImportResult ? (
                  <Alert className="mt-3 border-success-border bg-success-bg text-foreground">
                    <AlertDescription className="space-y-2">
                      <div className="font-medium">
                        {lastUrlImportResult.mode === "repo"
                          ? `最近一次 URL 导入：${lastUrlImportResult.source_path}`
                          : `最近一次 URL 导入：${lastUrlImportResult.skill_name}`}
                      </div>
                      {lastUrlImportResult.mode === "repo" && lastUrlImportResult.post_commit_error && (
                        <p className="text-sm text-warning-fg">运行环境还没准备好，请核对后再运行。</p>
                      )}
                      {lastUrlImportResult.mode === "repo" && Boolean(lastUrlImportResult.missing_dependencies?.length) && (
                        <p className="text-sm text-warning-fg">运行环境缺少依赖，请检查「能力运行环境」。</p>
                      )}
                      <AdminTechnicalDetails>{() => <pre className="whitespace-pre-wrap break-all">
                        {JSON.stringify(lastUrlImportResult, null, 2)}
                      </pre>}</AdminTechnicalDetails>
                      <div className="flex flex-wrap gap-3 text-badge">
                        {lastUrlImportResult.listing_id ? (
                          <Link href="/admin-market" className="text-info-fg hover:underline">
                            查看市场条目
                          </Link>
                        ) : null}
                        <Link
                          href={`/skills/${lastUrlImportResult.skill_id}/edit`}
                          className="text-info-fg hover:underline"
                        >
                          打开能力
                        </Link>
                      </div>
                    </AlertDescription>
                  </Alert>
                ) : null}
              </div>

              <div className="hidden px-4 md:flex items-stretch">
                <div className="w-px bg-border" />
              </div>
              <div className="my-4 border-t border-border md:hidden" />

              <div id="import-repo" className="rounded-md border border-faint bg-secondary p-4">
                <h4 className="mb-2 text-caption font-medium text-foreground">从仓库导入</h4>
                <p className="mb-3 text-badge leading-relaxed text-muted-foreground">
                  浏览已配置的 GitHub 仓库，选择能力并按运行兼容性导入。
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" size="sm" onClick={() => setRepoDrawerOpen(true)}>
                    浏览仓库
                  </Button>

                </div>
              </div>

              <div className="hidden px-4 md:flex items-stretch">
                <div className="w-px bg-border" />
              </div>
              <div className="my-4 border-t border-border md:hidden" />

              <div id="import-local" className="rounded-md border border-faint bg-secondary p-4">
                <h4 className="mb-2 text-caption font-medium text-foreground">本地能力包导入</h4>
                <p className="mb-3 text-badge leading-relaxed text-muted-foreground">
                  支持单文件、ZIP 包和浏览器目录上传。导入后进入能力包详情，再决定是否生成可发布能力。
                </p>
                <div className="flex flex-wrap gap-2">
                  <input
                    ref={localFileInputRef}
                    type="file"
                    className="hidden"
                    multiple
                    accept=".md,.zip"
                    onChange={onImportLocalFiles}
                  />
                  <input
                    ref={(node) => {
                      localDirectoryInputRef.current = node;
                      if (node) {
                        node.setAttribute("webkitdirectory", "");
                        node.setAttribute("directory", "");
                      }
                    }}
                    type="file"
                    className="hidden"
                    multiple
                    onChange={onImportLocalFiles}
                  />
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={importingLocal}
                    onClick={() => localFileInputRef.current?.click()}
                  >
                    {importingLocal ? <Loader2 className="size-4 animate-spin" /> : null}
                    选择文件 / ZIP
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={importingLocal}
                    onClick={() => localDirectoryInputRef.current?.click()}
                  >
                    选择目录
                  </Button>
                </div>
                {lastLocalImportResult ? (
                  <Alert className="mt-3 border-success-border bg-success-bg text-foreground">
                    <AlertDescription className="space-y-2">
                      <p className="font-medium">本地能力包已导入。</p>
                      <AdminTechnicalDetails>{() => <pre className="whitespace-pre-wrap break-all">{JSON.stringify({
                        package_id: lastLocalImportResult.package.package_id, pack_format: lastLocalImportResult.pack_format,
                        compatibility_status: lastLocalImportResult.compatibility_status, ingest_mode: lastLocalImportResult.ingest_mode,
                      }, null, 2)}</pre>}</AdminTechnicalDetails>
                    </AlertDescription>
                  </Alert>
                ) : null}
              </div>
            </div>
          </PageSectionCard>
          </details>

          <PageSectionCard
            title="能力列表"
            action={<span className="text-sm text-muted-foreground">共 {visibleSkills.length} 条</span>}
          >
            <ListToolbar
              actions={
                <>
                  <Button variant="ghost" size="sm" onClick={resetFilters}>
                    <Undo2 className="size-4" />
                    重置
                  </Button>
                  <Button size="sm" onClick={applyFilters}>
                    <Search className="size-4" />
                    查询
                  </Button>
                </>
              }
            >
              <ToolbarField label="分类">
                <Select value={filterCategory} onValueChange={setFilterCategory}>
                  <SelectTrigger className="w-[180px]">
                    <SelectValue placeholder="全部分类" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部分类</SelectItem>
                    {categoryOptions.map((category) => (
                      <SelectItem key={category} value={category}>
                        {category}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="状态">
                <Select value={filterStatus} onValueChange={setFilterStatus}>
                  <SelectTrigger className="w-[160px]">
                    <SelectValue placeholder="全部状态" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部状态</SelectItem>
                    <SelectItem value="draft">草稿</SelectItem>
                    <SelectItem value="published">已发布</SelectItem>
                    <SelectItem value="archived">已下线</SelectItem>
                    <SelectItem value="unavailable">暂不可运行</SelectItem>
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="执行">
                <Select value={filterExecutionProfile} onValueChange={setFilterExecutionProfile}>
                  <SelectTrigger className="w-[160px]">
                    <SelectValue placeholder="全部执行" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部执行</SelectItem>
                    <SelectItem value="general_flexible">通用</SelectItem>
                    <SelectItem value="medical_strict">病例</SelectItem>
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="类型">
                <Select value={filterCapabilityType} onValueChange={setFilterCapabilityType}>
                  <SelectTrigger className="w-[150px]">
                    <SelectValue placeholder="全部类型" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部类型</SelectItem>
                    <SelectItem value="evaluate">点评</SelectItem>
                    <SelectItem value="generate">生成</SelectItem>
                    <SelectItem value="analyze">分析</SelectItem>
                    <SelectItem value="extract">抽取</SelectItem>
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="可见性">
                <Select value={filterVisibilityScope} onValueChange={setFilterVisibilityScope}>
                  <SelectTrigger className="w-[150px]">
                    <SelectValue placeholder="全部可见性" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部可见性</SelectItem>
                    <SelectItem value="user">个人</SelectItem>
                    <SelectItem value="shared">共享</SelectItem>
                    <SelectItem value="system">系统</SelectItem>
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="排序">
                <div className="flex gap-2">
                  <Select value={sortBy} onValueChange={(value) => setSortBy(value as typeof sortBy)}>
                    <SelectTrigger className="w-[140px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="updated_at">更新时间</SelectItem>
                      <SelectItem value="created_at">创建时间</SelectItem>
                      <SelectItem value="name">名称</SelectItem>
                      <SelectItem value="category">分类</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select value={sortOrder} onValueChange={(value) => setSortOrder(value as typeof sortOrder)}>
                    <SelectTrigger className="w-[100px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="desc">降序</SelectItem>
                      <SelectItem value="asc">升序</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </ToolbarField>

              <ToolbarField label="标签" className="min-w-[160px]">
                <Input
                  placeholder="标签"
                  value={filterTag}
                  onChange={(event) => setFilterTag(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      applyFilters();
                    }
                  }}
                />
              </ToolbarField>

              <ToolbarField label="名称搜索" className="min-w-[240px] flex-1">
                <Input
                  placeholder="输入能力名称关键词"
                  value={keyword}
                  onChange={(event) => setKeyword(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      applyFilters();
                    }
                  }}
                />
              </ToolbarField>
            </ListToolbar>

            {!loading && loadError ? (
              <div className="px-6 py-6">
                <Alert className="border-warning-border bg-warning-bg">
                  <AlertDescription>
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                      <div>
                        <div className="font-medium text-foreground">能力列表加载失败</div>
                        <div className="mt-1 text-sm text-muted-foreground">
                          {loadError}。请稍后重试；这不是“没有能力”。
                        </div>
                      </div>
                      <Button variant="outline" size="sm" onClick={() => void load()}>
                        重新加载
                      </Button>
                    </div>
                  </AlertDescription>
                </Alert>
              </div>
            ) : loading && skills.length === 0 ? (
              <SectionSkeleton variant="table" />
            ) : paginatedSkills.length === 0 ? (
              <div className="px-6 py-6">
                <EmptyState
                  title={activeFilterCount > 0 ? "没有匹配的能力" : "还没有能力"}
                  description={
                    activeFilterCount > 0
                      ? "试试调整筛选条件，或者清空筛选后查看全部能力。"
                      : "你可以先从 URL 或仓库导入能力，再进行编辑和发布。"
                  }
                  action={
                    activeFilterCount > 0 ? (
                      <Button variant="outline" size="sm" onClick={resetFilters}>
                        清空筛选
                      </Button>
                    ) : null
                  }
                />
              </div>
            ) : (
              <>
                <Table className="min-w-[920px]">
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead className="w-[260px]">能力名称</TableHead>
                      <TableHead className="w-[120px]">当前版本</TableHead>
                      <TableHead className="w-[120px]">状态</TableHead>
                      <TableHead className="w-[220px]">更新时间</TableHead>
                      <TableHead className="w-[100px] text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {paginatedSkills.map((record) => {
                      const readiness = skillRunReadiness(record);
                      const versionQuery = new URLSearchParams({ tab: "versions", returnTo: "/skills" });
                      if (record.runnable_version_id) versionQuery.set("version_id", record.runnable_version_id);
                      const versionHref = "/skills/" + encodeURIComponent(record.skill_id) + "?" + versionQuery;
                      const replacement = skills.find((skill) => skill.skill_id === record.replaced_by_skill_id);
                      return (
                        <TableRow key={record.skill_id}>
                          <TableCell className="align-top">
                            <div className="space-y-1">
                              <div className="font-medium text-foreground">{record.skill_name}</div>
                              {record.skill_kind === "workflow" && <Badge variant="secondary">流程</Badge>}
                              {record.replaced_by_skill_id && (
                                <Link href={"/skills/" + encodeURIComponent(record.replaced_by_skill_id) + "/edit"} className="text-sm text-primary">
                                  {replacement ? "替换为 " + replacement.skill_name : "查看替代能力"}
                                </Link>
                              )}
                              <AdminTechnicalDetails>
                                {() => <div className="break-all">
                                  <p>{[record.skill_code, record.current_version, record.skill_kind, record.skill_category, record.runtime_adapter, record.package_pack_format, record.package_source_repo, record.package_source_path].filter(Boolean).join(" · ")}</p>
                                  {record.run_block_reason && <p>运行原因代码 {record.run_block_reason}</p>}
                                </div>}
                              </AdminTechnicalDetails>
                            </div>
                          </TableCell>
                          <TableCell className="align-top">
                            <Link href={versionHref} className="text-primary">查看版本</Link>
                          </TableCell>
                          <TableCell className="align-top">
                          <div className="space-y-1">
                            <Badge variant={readiness.variant}>{readiness.label}</Badge>
                            {readiness.detail ? (
                              <div className="line-clamp-2 text-badge text-warning-fg">
                                {readiness.detail}
                              </div>
                            ) : null}
                          </div>
                        </TableCell>
                        <TableCell className="align-top">
                          <div className="space-y-1">
                            <div className="tabular-nums text-caption-light text-foreground">
                              {formatDateTime(record.updated_at)}
                            </div>
                            <div className="text-badge text-muted-foreground">
                              创建于 {formatDateTime(record.created_at)}
                            </div>
                          </div>
                        </TableCell>
                        <TableCell className="align-top text-right">
                          <div className="flex flex-wrap items-center justify-end gap-1">
                            {record.status === "published" && <Button variant="ghost" size="sm" asChild>
                              <Link href={versionHref}>管理对话自动选用</Link>
                            </Button>}
                            <Button variant="ghost" size="sm" asChild>
                              <Link href={`/skills/${record.skill_id}/edit`}>编辑</Link>
                            </Button>
                            {record.status === "published" && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="text-warning-fg hover:text-warning-fg"
                                onClick={async () => {
                                  if (!confirm(`确定要下线【${record.skill_name}】？\n下线后普通用户将无法使用此能力。`)) return;
                                  try {
                                    await archiveSkill(record.skill_id, "管理员手动下线");
                                    toast.success("能力已下线");
                                    void load();
                                  } catch (err: any) {
                                    toast.error(err?.message || "下线失败");
                                  }
                                }}
                              >
                                下线
                              </Button>
                            )}
                            {record.status === "archived" && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="text-success-fg hover:text-success-fg"
                                onClick={async () => {
                                  try {
                                    await restoreSkill(record.skill_id);
                                    toast.success("能力已恢复上线");
                                    void load();
                                  } catch (err: any) {
                                    toast.error(err?.message || "恢复失败");
                                  }
                                }}
                              >
                                恢复
                              </Button>
                            )}
                            {(record.status === "draft" || record.status === "archived") && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="text-danger-fg hover:text-danger-fg"
                                onClick={async () => {
                                  try {
                                    const impact = await getSkillLifecycleImpact(record.skill_id);
                                    if (!impact.can_delete) {
                                      toast.error(`无法删除：${impact.delete_block_reasons.map((r: string) => {
                                        const labels: Record<string, string> = {
                                          must_archive_first: "需先下线",
                                          active_install_exists: `${impact.active_install_count} 个用户已安装`,
                                          archived_install_exists: "存在历史安装记录",
                                          historical_run_exists: `${impact.historical_run_count} 条历史运行`,
                                          pinned_session_exists: "存在关联会话",
                                          scheduled_task_exists: `${impact.scheduled_task_count} 个定时任务`,
                                          replacement_target_exists: `${impact.replacement_of_count} 个旧能力指向它`,
                                        };
                                        return labels[r] || r;
                                      }).join("、")}`);
                                      return;
                                    }
                                    if (!confirm(`确定要永久删除【${record.skill_name}】？\n此操作不可恢复。`)) return;
                                    await deleteSkill(record.skill_id);
                                    toast.success("能力已删除");
                                    void load();
                                  } catch (err: any) {
                                    toast.error(err?.message || "删除失败");
                                  }
                                }}
                              >
                                删除
                              </Button>
                            )}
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
                    total={visibleSkills.length}
                    onPageChange={setCurrentPage}
                    onPageSizeChange={(size) => {
                      setPageSize(size);
                      setCurrentPage(1);
                    }}
                  />
                </div>
              </>
            )}
          </PageSectionCard>
        </div>

        <SkillRepoImportPanel
          open={repoDrawerOpen}
          onClose={() => setRepoDrawerOpen(false)}
          onImportSuccess={() => void load()}
        />
      </Main>
    </>
  );
}
