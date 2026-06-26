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

const STATUS_LABEL: Record<string, string> = {
  draft: "草稿",
  published: "已发布",
  archived: "已归档",
};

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

function packageSourceLabel(sourceType?: string | null): string | null {
  const value = String(sourceType ?? "").trim();
  if (!value) return null;
  return `pkg:${value}`;
}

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
      label: "需配置",
      variant: "warning",
      detail: skill.run_block_reason || "运行条件未满足",
    };
  }
  return { label: "可运行", variant: "success" };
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
  const [filters, setFilters] = useState<{
    category?: string;
    status?: string;
    keyword?: string;
  }>({});
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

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
      setLoadError(error instanceof Error ? error.message : "技能列表加载失败");
      toast.error("技能列表加载失败");
    } finally {
      setLoading(false);
    }
  }

  function applyFilters(): void {
    setFilters({
      category: filterCategory === "__all__" ? undefined : filterCategory,
      status: filterStatus === "__all__" ? undefined : filterStatus,
      keyword: keyword.trim() || undefined,
    });
  }

  function resetFilters(): void {
    setKeyword("");
    setFilterCategory("__all__");
    setFilterStatus("__all__");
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
        });
        const message = result.post_commit_error
          ? `已导入 ${result.source_path}，但 bundle/runtime 尚未就绪：${result.post_commit_error}`
          : `已导入技能 ${result.source_path}（${result.runtime_mode} / ${result.execution_protocol ?? "code_block_v1"}）`;
        toast.success(message);
        if (result.missing_dependencies?.length) {
          toast.warning(
            `沙箱缺失依赖：${result.missing_dependencies.join(", ")}。请前往「沙箱环境」页面添加后重建镜像。`,
            { duration: 8000 },
          );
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
      toast.success(
        `已导入技能：${result.skill_name}（${result.skill_category}），校验：${result.validation_result}`,
      );
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "从 URL 导入失败");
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
      toast.success(
        `已注册本地技能包：${result.package_id}（${result.pack_format} / ${result.compatibility_status}）`,
      );
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "本地导入失败");
    } finally {
      setImportingLocal(false);
      input.value = "";
    }
  }

  const paginatedSkills = skills.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize,
  );
  const publishedCount = skills.filter((skill) => skill.status === "published").length;
  const activeFilterCount = [
    filters.category,
    filters.status,
    filters.keyword,
  ].filter(Boolean).length;

  return (
    <>
      <Header breadcrumbs={[{ label: "管理" }, { label: "技能管理" }]} />
      <Main>
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="导入技能"
            description="支持 URL、仓库和本地技能包三种导入路径，导入后统一进入技能包管理。"
          >
            <div className="grid grid-cols-1 gap-0 px-6 py-6 xl:grid-cols-[1fr_auto_1fr_auto_1fr]">
              <div id="import-url" className="rounded-md border border-border-faint bg-secondary p-4">
                <h4 className="mb-2 text-caption font-medium text-foreground">从 URL 导入</h4>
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
                  <Alert className="mt-3 border-success-border bg-success-bg/60 text-foreground">
                    <AlertDescription className="space-y-2">
                      <div className="font-medium">
                        {lastUrlImportResult.mode === "repo"
                          ? `最近一次 URL 导入：${lastUrlImportResult.source_path}`
                          : `最近一次 URL 导入：${lastUrlImportResult.skill_name}`}
                      </div>
                      <div className="flex flex-wrap gap-2 text-badge">
                        {lastUrlImportResult.mode === "repo" ? (
                          <>
                            <Badge variant="secondary">{lastUrlImportResult.runtime_mode}</Badge>
                            <Badge variant="outline">
                              {lastUrlImportResult.execution_protocol ?? "code_block_v1"}
                            </Badge>
                          </>
                        ) : (
                          <>
                            <Badge variant="secondary">{lastUrlImportResult.skill_category}</Badge>
                            <Badge variant="outline">
                              校验：{lastUrlImportResult.validation_result}
                            </Badge>
                          </>
                        )}
                        {lastUrlImportResult.package_id ? (
                          <Badge variant="outline" className="font-mono">
                            {lastUrlImportResult.package_id}
                          </Badge>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap gap-3 text-badge">
                        {lastUrlImportResult.package_id ? (
                          <Link
                            href={`/skill-packages/${lastUrlImportResult.package_id}`}
                            className="text-info-fg hover:underline"
                          >
                            查看 Package
                          </Link>
                        ) : null}
                        {lastUrlImportResult.listing_id ? (
                          <Link href="/admin-market" className="text-info-fg hover:underline">
                            查看 Listing 管理
                          </Link>
                        ) : null}
                        <Link
                          href={`/skills/${lastUrlImportResult.skill_id}/edit`}
                          className="text-info-fg hover:underline"
                        >
                          打开 Skill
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

              <div id="import-repo" className="rounded-md border border-border-faint bg-secondary p-4">
                <h4 className="mb-2 text-caption font-medium text-foreground">从仓库导入</h4>
                <p className="mb-3 text-badge leading-relaxed text-muted-foreground">
                  浏览已配置的 GitHub 仓库，选择技能并按运行兼容性导入。
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" size="sm" onClick={() => setRepoDrawerOpen(true)}>
                    浏览仓库
                  </Button>
                  <Button variant="ghost" size="sm" asChild>
                    <Link href="/skill-packages">查看技能包</Link>
                  </Button>
                </div>
              </div>

              <div className="hidden px-4 md:flex items-stretch">
                <div className="w-px bg-border" />
              </div>
              <div className="my-4 border-t border-border md:hidden" />

              <div id="import-local" className="rounded-md border border-border-faint bg-secondary p-4">
                <h4 className="mb-2 text-caption font-medium text-foreground">本地技能包导入</h4>
                <p className="mb-3 text-badge leading-relaxed text-muted-foreground">
                  支持单文件、ZIP 包和浏览器目录上传。导入后进入技能包详情，再决定是否生成可发布技能。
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
                  <Alert className="mt-3 border-success-border bg-success-bg/60 text-foreground">
                    <AlertDescription className="space-y-2">
                      <div className="font-medium">
                        最近一次本地导入：{lastLocalImportResult.package.package_id}
                      </div>
                      <div className="flex flex-wrap gap-2 text-badge">
                        <Badge variant="secondary">{lastLocalImportResult.pack_format}</Badge>
                        <Badge variant="outline">{lastLocalImportResult.compatibility_status}</Badge>
                        <Badge variant="outline">{lastLocalImportResult.ingest_mode}</Badge>
                      </div>
                      <div className="flex flex-wrap gap-3 text-badge">
                        <Link
                          href={`/skill-packages/${lastLocalImportResult.package_id}`}
                          className="text-info-fg hover:underline"
                        >
                          打开技能包详情
                        </Link>
                        <Link href="/skill-packages" className="text-info-fg hover:underline">
                          查看技能包列表
                        </Link>
                      </div>
                    </AlertDescription>
                  </Alert>
                ) : null}
              </div>
            </div>
          </PageSectionCard>

          <PageSectionCard
            title="技能列表"
            description="保持现有导入与编辑流程，统一列表页工具栏、空态和分页风格。"
            action={
              <div className="flex flex-wrap items-center justify-end gap-2">
                <Badge variant="secondary">共 {skills.length} 条</Badge>
                <Badge variant="success">已发布 {publishedCount}</Badge>
                <Badge variant={activeFilterCount > 0 ? "info" : "secondary"}>
                  已应用筛选 {activeFilterCount}
                </Badge>
              </div>
            }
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
                    <SelectItem value="archived">已归档</SelectItem>
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="名称搜索" className="min-w-[240px] flex-1">
                <Input
                  placeholder="输入技能名称关键词"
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
                <Alert className="border-warning-border bg-warning-bg/60">
                  <AlertDescription>
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                      <div>
                        <div className="font-medium text-foreground">技能列表加载失败</div>
                        <div className="mt-1 text-sm text-muted-foreground">
                          {loadError}。请稍后重试；这不是“没有技能”。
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
                  title={activeFilterCount > 0 ? "没有匹配的技能" : "还没有技能"}
                  description={
                    activeFilterCount > 0
                      ? "试试调整筛选条件，或者清空筛选后查看全部技能。"
                      : "你可以先从 URL 或仓库导入技能，再进行编辑和发布。"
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
                <Table className="min-w-[1330px]">
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead className="w-[260px]">技能名称</TableHead>
                      <TableHead className="w-[220px]">技能标识</TableHead>
                      <TableHead className="w-[140px]">分类</TableHead>
                      <TableHead className="w-[120px]">当前版本</TableHead>
                      <TableHead className="w-[120px]">状态</TableHead>
                      <TableHead className="w-[150px]">运行状态</TableHead>
                      <TableHead className="w-[220px]">更新时间</TableHead>
                      <TableHead className="w-[100px] text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {paginatedSkills.map((record) => {
                      const readiness = skillRunReadiness(record);
                      return (
                        <TableRow key={record.skill_id}>
                          <TableCell className="align-top">
                            <div className="space-y-1">
                              <div className="font-medium text-foreground">{record.skill_name}</div>
                              <div className="flex flex-wrap gap-1">
                                {record.skill_kind ? (
                                  <Badge variant="secondary" className="text-[10px]">
                                    {record.skill_kind}
                                  </Badge>
                                ) : null}
                                {record.domain_engine ? (
                                  <Badge variant="outline" className="text-[10px]">
                                    {record.domain_engine}
                                  </Badge>
                                ) : null}
                                {record.runtime_adapter ? (
                                  <Badge variant="outline" className="text-[10px]">
                                    {record.runtime_adapter}
                                  </Badge>
                                ) : null}
                                {record.replaced_by_skill_id ? (
                                  <Badge variant="warning" className="text-[10px]">
                                    已替换
                                  </Badge>
                                ) : null}
                                {record.capability_family ? (
                                  <Badge variant="outline" className="text-[10px]">
                                    {record.capability_family}
                                  </Badge>
                                ) : null}
                                {packageSourceLabel(record.package_source_type) ? (
                                  <Badge variant="outline" className="text-[10px]">
                                    {packageSourceLabel(record.package_source_type)}
                                  </Badge>
                                ) : null}
                                {record.package_pack_format ? (
                                  <Badge variant="outline" className="text-[10px]">
                                    {record.package_pack_format}
                                  </Badge>
                                ) : null}
                              </div>
                              <div className="text-badge text-muted-foreground">
                                {record.execution_profile || "未设置执行配置"}
                              </div>
                              {record.replaced_by_skill_id ? (
                                <div className="text-badge text-warning-fg">
                                  替换为{" "}
                                  <Link
                                    href={`/skills/${record.replaced_by_skill_id}/edit`}
                                    className="font-mono underline-offset-2 hover:underline"
                                  >
                                    {record.replaced_by_skill_id}
                                  </Link>
                                </div>
                              ) : null}
                              {(record.package_source_repo || record.package_source_path) ? (
                                <div className="text-badge text-muted-foreground">
                                  {[record.package_source_repo, record.package_source_path]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </div>
                              ) : null}
                            </div>
                          </TableCell>
                        <TableCell className="align-top font-mono text-badge text-muted-foreground">
                          {record.skill_code}
                        </TableCell>
                        <TableCell className="align-top text-caption-light text-muted-foreground">
                          {record.skill_category}
                        </TableCell>
                        <TableCell className="align-top text-caption-light text-muted-foreground">
                          {record.current_version || "-"}
                        </TableCell>
                        <TableCell className="align-top">
                          <Badge
                            variant={record.status === "published" ? "success" : "secondary"}
                          >
                            {STATUS_LABEL[record.status] ?? record.status}
                          </Badge>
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
                          <div className="flex items-center justify-end gap-1">
                            <Button variant="ghost" size="sm" asChild>
                              <Link href={`/skills/${record.skill_id}/edit`}>编辑</Link>
                            </Button>
                            {record.status === "published" && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="text-orange-600 hover:text-orange-700"
                                onClick={async () => {
                                  if (!confirm(`确定要下线【${record.skill_name}】？\n下线后普通用户将无法使用此技能。`)) return;
                                  try {
                                    await archiveSkill(record.skill_id, "管理员手动下线");
                                    toast.success("技能已下线");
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
                                className="text-green-600 hover:text-green-700"
                                onClick={async () => {
                                  try {
                                    await restoreSkill(record.skill_id);
                                    toast.success("技能已恢复上线");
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
                                className="text-red-600 hover:text-red-700"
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
                                          replacement_target_exists: `${impact.replacement_of_count} 个旧技能指向它`,
                                        };
                                        return labels[r] || r;
                                      }).join("、")}`);
                                      return;
                                    }
                                    if (!confirm(`确定要永久删除【${record.skill_name}】？\n此操作不可恢复。`)) return;
                                    await deleteSkill(record.skill_id);
                                    toast.success("技能已删除");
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

                <div className="border-t border-border-faint px-3">
                  <DataTablePagination
                    page={currentPage}
                    pageSize={pageSize}
                    total={skills.length}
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
