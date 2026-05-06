"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Package2, RefreshCcw, Search } from "lucide-react";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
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
import { listSkillPackages, type SkillPackage } from "@/lib/api";

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function compactText(value?: string | null): string {
  return String(value ?? "").trim();
}

export default function SkillPackagesPage(): JSX.Element {
  const [packages, setPackages] = useState<SkillPackage[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [sourceType, setSourceType] = useState<string>("__all__");
  const [importStatus, setImportStatus] = useState<string>("__all__");
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const sourceOptions = useMemo(
    () => Array.from(new Set(packages.map((item) => compactText(item.source_type)).filter(Boolean))).sort(),
    [packages],
  );
  const importStatusOptions = useMemo(
    () => Array.from(new Set(packages.map((item) => compactText(item.import_status)).filter(Boolean))).sort(),
    [packages],
  );

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listSkillPackages({
        source_type: sourceType === "__all__" ? undefined : sourceType,
        import_status: importStatus === "__all__" ? undefined : importStatus,
      });
      setPackages(result);
      setCurrentPage(1);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载 Skill Packages 失败");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, [sourceType, importStatus]);

  const filteredPackages = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    if (!q) return packages;
    return packages.filter((item) =>
      [
        item.package_id,
        item.source_type,
        item.source_repo,
        item.source_path,
        item.source_ref,
        item.pack_format,
        item.materialized_skill_name,
      ]
        .map((value) => String(value ?? "").toLowerCase())
        .some((value) => value.includes(q)),
    );
  }, [keyword, packages]);

  const paginatedPackages = filteredPackages.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize,
  );

  const materializedCount = packages.filter((item) => compactText(item.materialized_skill_id)).length;

  return (
    <>
      <Header breadcrumbs={[{ label: "管理" }, { label: "Skill Packages" }]} />
      <Main>
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="Package Substrate"
            description="查看导入包的来源、materialization 状态和绑定到的 Skill。"
            action={
              <div className="flex items-center gap-2">
                <Badge variant="secondary">共 {packages.length} 个</Badge>
                <Badge variant="outline">已 materialize {materializedCount} 个</Badge>
                <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
                  <RefreshCcw className="size-4" />
                  刷新
                </Button>
              </div>
            }
          >
            <div className="grid gap-4 px-6 py-6 md:grid-cols-3">
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">总包数</div>
                <div className="mt-2 text-2xl font-semibold text-foreground">{packages.length}</div>
                <div className="mt-1 text-xs text-muted-foreground">Track A 当前识别到的导入包对象。</div>
              </div>
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">已 materialize</div>
                <div className="mt-2 text-2xl font-semibold text-foreground">{materializedCount}</div>
                <div className="mt-1 text-xs text-muted-foreground">已经成功落成 Skill / Version 的包。</div>
              </div>
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">活跃来源类型</div>
                <div className="mt-2 flex flex-wrap gap-2">
                  {sourceOptions.length > 0 ? (
                    sourceOptions.map((value) => (
                      <Badge key={value} variant="outline">
                        {value}
                      </Badge>
                    ))
                  ) : (
                    <span className="text-sm text-muted-foreground">暂无</span>
                  )}
                </div>
              </div>
            </div>
          </PageSectionCard>

          <PageSectionCard
            title="Package 列表"
            description="按来源类型、导入状态和 materialized Skill 快速定位 package。"
          >
            <ListToolbar
              actions={
                <Button size="sm" onClick={() => void load()} disabled={loading}>
                  <Search className="size-4" />
                  查询
                </Button>
              }
            >
              <div className="space-y-1.5">
                <div className="text-xs font-medium text-muted-foreground">来源类型</div>
                <Select value={sourceType} onValueChange={setSourceType}>
                  <SelectTrigger className="w-[180px]">
                    <SelectValue placeholder="全部来源" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部来源</SelectItem>
                    {sourceOptions.map((value) => (
                      <SelectItem key={value} value={value}>
                        {value}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <div className="text-xs font-medium text-muted-foreground">导入状态</div>
                <Select value={importStatus} onValueChange={setImportStatus}>
                  <SelectTrigger className="w-[180px]">
                    <SelectValue placeholder="全部状态" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部状态</SelectItem>
                    {importStatusOptions.map((value) => (
                      <SelectItem key={value} value={value}>
                        {value}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="min-w-[260px] flex-1 space-y-1.5">
                <div className="text-xs font-medium text-muted-foreground">关键词</div>
                <Input
                  placeholder="搜索 repo/path/package/skill"
                  value={keyword}
                  onChange={(event) => {
                    setKeyword(event.target.value);
                    setCurrentPage(1);
                  }}
                />
              </div>
            </ListToolbar>

            {loading && packages.length === 0 ? (
              <SectionSkeleton variant="table" />
            ) : paginatedPackages.length === 0 ? (
              <div className="px-6 py-6">
                <EmptyState
                  title="没有匹配的 Package"
                  description="试试调整筛选条件，或者清空关键词后重新查看。"
                />
              </div>
            ) : (
              <>
                <Table className="min-w-[1100px]">
                  <TableHeader className="bg-secondary">
                    <TableRow className="hover:bg-secondary">
                      <TableHead className="w-[250px]">Package</TableHead>
                      <TableHead className="w-[160px]">来源</TableHead>
                      <TableHead className="w-[220px]">Repo / Path</TableHead>
                      <TableHead className="w-[160px]">Pack Format</TableHead>
                      <TableHead className="w-[180px]">Materialized Skill</TableHead>
                      <TableHead className="w-[180px]">更新时间</TableHead>
                      <TableHead className="w-[120px] text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {paginatedPackages.map((item) => (
                      <TableRow key={item.package_id}>
                        <TableCell className="align-top">
                          <div className="space-y-1">
                            <div className="flex items-center gap-2">
                              <Package2 className="size-4 text-muted-foreground" />
                              <span className="font-mono text-xs text-foreground">{item.package_id}</span>
                            </div>
                            <div className="flex flex-wrap gap-1">
                              {item.import_status ? (
                                <Badge variant="outline" className="text-[10px]">
                                  {item.import_status}
                                </Badge>
                              ) : null}
                              {item.source_type ? (
                                <Badge variant="secondary" className="text-[10px]">
                                  {item.source_type}
                                </Badge>
                              ) : null}
                            </div>
                          </div>
                        </TableCell>
                        <TableCell className="align-top text-sm text-muted-foreground">
                          <div className="space-y-1">
                            <div>{item.source_type || "-"}</div>
                            <div className="text-xs">{item.source_branch || item.source_commit_sha || "-"}</div>
                          </div>
                        </TableCell>
                        <TableCell className="align-top text-sm text-muted-foreground">
                          <div className="space-y-1">
                            <div>{item.source_repo || "-"}</div>
                            <div className="break-all text-xs">{item.source_path || item.source_ref || "-"}</div>
                          </div>
                        </TableCell>
                        <TableCell className="align-top">
                          {item.pack_format ? (
                            <Badge variant="outline">{item.pack_format}</Badge>
                          ) : (
                            <span className="text-sm text-muted-foreground">-</span>
                          )}
                        </TableCell>
                        <TableCell className="align-top text-sm text-muted-foreground">
                          {item.materialized_skill_id ? (
                            <div className="space-y-1">
                              <div className="text-foreground">{item.materialized_skill_name || item.materialized_skill_id}</div>
                              <div className="font-mono text-xs">{item.materialized_version_id || "-"}</div>
                              <Link
                                href={`/skills/${item.materialized_skill_id}/edit?returnTo=${encodeURIComponent("/skill-packages")}`}
                                className="inline-flex text-xs text-info-fg hover:underline"
                              >
                                打开 Skill
                              </Link>
                            </div>
                          ) : (
                            "-"
                          )}
                        </TableCell>
                        <TableCell className="align-top text-sm text-muted-foreground">
                          {formatDateTime(item.updated_at)}
                        </TableCell>
                        <TableCell className="align-top text-right">
                          <Button variant="ghost" size="sm" asChild>
                            <Link href={`/skill-packages/${item.package_id}`}>详情</Link>
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>

                <div className="border-t border-border-faint px-3">
                  <DataTablePagination
                    page={currentPage}
                    pageSize={pageSize}
                    total={filteredPackages.length}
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
      </Main>
    </>
  );
}
