"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  SkillItem,
  importSkillFromUrl,
  importRepoShortcutFromUrl,
  listGitHubSources,
  listSkills,
  parseImportUrl,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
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
import { Skeleton } from "@/components/ui/skeleton";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";
import SkillRepoImportPanel from "./SkillRepoImportPanel";

function formatDateTime(raw: string | null | undefined): string {
  if (!raw) return "-";
  try {
    const d = new Date(raw);
    if (isNaN(d.getTime())) return raw;
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  } catch {
    return raw;
  }
}

export default function SkillsPage(): JSX.Element {
  // Import URL form state
  const [importUrlValue, setImportUrlValue] = useState("");
  const [importingUrl, setImportingUrl] = useState(false);

  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [repoDrawerOpen, setRepoDrawerOpen] = useState(false);

  // Filters
  const [keyword, setKeyword] = useState("");
  const [filterCategory, setFilterCategory] = useState<string>("__all__");
  const [filterStatus, setFilterStatus] = useState<string>("__all__");
  const [filters, setFilters] = useState<{ category?: string; status?: string; keyword?: string }>({});

  // Pagination
  const [currentPage, setCurrentPage] = useState(1);
  const pageSize = 10;

  // Collect unique categories from loaded skills for filter dropdown
  const categoryOptions = Array.from(new Set(skills.map((s) => s.skill_category).filter(Boolean))).sort();

  useEffect(() => {
    void load();
  }, [filters]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listSkills(filters);
      setSkills(result);
      setCurrentPage(1);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载 Skills 失败");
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

  async function onImportUrl(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    const url = importUrlValue.trim();
    if (!url) {
      toast.error("请输入 SKILL.md 的 URL");
      return;
    }
    setImportingUrl(true);
    try {
      // Try GitHub repo import first (supports bundles with scripts/)
      const sources = await listGitHubSources().catch(() => []);
      const parsed = parseImportUrl(url, sources);
      if (parsed) {
        const result = await importRepoShortcutFromUrl(url, sources);
        const msg = result.post_commit_error
          ? `已导入但 bundle/runtime 尚未就绪：${result.post_commit_error}`
          : `已导入技能 ${result.source_path}（${result.runtime_mode}）`;
        toast.success(msg);
        if (result.missing_dependencies?.length) {
          toast.warning(
            `沙箱缺失依赖：${result.missing_dependencies.join(", ")}。请前往「沙箱环境」页面添加后重建镜像。`,
            { duration: 8000 },
          );
        }
        await load();
        return;
      }
      // Fallback to legacy single-file URL import
      const result = await importSkillFromUrl(url);
      toast.success(
        `已导入 Skill：${result.skill_name}（${result.skill_category}），校验：${result.validation_result}`
      );
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "从 URL 导入失败");
    } finally {
      setImportingUrl(false);
    }
  }

  const paginatedSkills = skills.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const totalPages = Math.ceil(skills.length / pageSize);

  return (
    <>
      <Header breadcrumbs={[{ label: "管理" }, { label: "Skill 管理" }]} />
      <Main>
        <div className="flex flex-col gap-4">
          {/* Import Section */}
          <Card>
            <CardHeader>
              <CardTitle>导入技能</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-1 md:grid-cols-[1fr_auto_1fr] gap-0 items-stretch">
                {/* Import from URL */}
                <div className="p-4 rounded-lg border bg-muted/30">
                  <h4 className="text-sm font-medium mb-2">从 URL 导入</h4>
                  <form onSubmit={onImportUrl} className="flex gap-2">
                    <Input
                      placeholder="https://clawhub.ai/owner/skill 或 GitHub raw URL"
                      value={importUrlValue}
                      onChange={(e) => setImportUrlValue(e.target.value)}
                      required
                      className="flex-1"
                    />
                    <Button type="submit" disabled={importingUrl} size="sm">
                      {importingUrl && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      导入
                    </Button>
                  </form>
                  <p className="mt-1.5 text-muted-foreground text-xs">
                    支持 ClawHub（clawhub.ai/owner/skill）、GitHub、Gitee 等公开仓库的
                    SKILL.md 地址（需 HTTPS）
                  </p>
                </div>

                {/* Divider */}
                <div className="hidden md:flex items-center px-4">
                  <div className="w-px h-full bg-border" />
                </div>
                <div className="md:hidden my-3 border-t" />

                {/* Import from Repo */}
                <div className="p-4 rounded-lg border bg-muted/30">
                  <h4 className="text-sm font-medium mb-2">从仓库导入</h4>
                  <p className="text-muted-foreground text-xs mb-2">
                    浏览已配置的 GitHub 仓库，选择技能批量导入
                  </p>
                  <Button variant="outline" size="sm" onClick={() => setRepoDrawerOpen(true)}>
                    浏览仓库
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Skill List Card */}
          <Card>
            <CardHeader>
              <CardTitle>Skill 列表</CardTitle>
            </CardHeader>
            <CardContent>
              {/* Filters */}
              <div className="flex flex-wrap gap-2 mb-4 items-end">
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">分类</label>
                  <Select value={filterCategory} onValueChange={setFilterCategory}>
                    <SelectTrigger className="w-36">
                      <SelectValue placeholder="全部分类" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__all__">全部分类</SelectItem>
                      {categoryOptions.map((cat) => (
                        <SelectItem key={cat} value={cat}>
                          {cat}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">状态</label>
                  <Select value={filterStatus} onValueChange={setFilterStatus}>
                    <SelectTrigger className="w-36">
                      <SelectValue placeholder="全部状态" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__all__">全部状态</SelectItem>
                      <SelectItem value="draft">draft</SelectItem>
                      <SelectItem value="published">published</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">名称搜索</label>
                  <Input
                    placeholder="输入 Skill 名称关键词"
                    className="w-60"
                    value={keyword}
                    onChange={(e) => setKeyword(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") applyFilters();
                    }}
                  />
                </div>
                <div className="flex gap-2">
                  <Button variant="default" size="sm" onClick={applyFilters}>
                    查询
                  </Button>
                  <Button variant="ghost" size="sm" onClick={resetFilters}>
                    重置
                  </Button>
                </div>
              </div>

              {loading ? (
                <div className="space-y-3">
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-full" />
                </div>
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <Table className="min-w-[1000px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead className="w-[220px]">Skill 名称</TableHead>
                          <TableHead className="w-[200px]">Skill Code</TableHead>
                          <TableHead className="w-[100px]">分类</TableHead>
                          <TableHead className="w-[100px]">当前版本</TableHead>
                          <TableHead className="w-[100px]">状态</TableHead>
                          <TableHead className="w-[180px]">更新时间</TableHead>
                          <TableHead className="w-[80px]">操作</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {paginatedSkills.map((record) => (
                          <TableRow key={record.skill_id}>
                            <TableCell>{record.skill_name}</TableCell>
                            <TableCell className="font-mono text-xs">{record.skill_code}</TableCell>
                            <TableCell>{record.skill_category}</TableCell>
                            <TableCell>{record.current_version}</TableCell>
                            <TableCell>
                              <Badge
                                variant={
                                  record.status === "published"
                                    ? "success"
                                    : "secondary"
                                }
                              >
                                {record.status}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-xs tabular-nums">
                              {formatDateTime(record.updated_at)}
                            </TableCell>
                            <TableCell>
                              <Link href={`/skills/${record.skill_id}/edit`} className="text-primary hover:underline text-sm">
                                编辑
                              </Link>
                            </TableCell>
                          </TableRow>
                        ))}
                        {paginatedSkills.length === 0 && (
                          <TableRow>
                            <TableCell colSpan={7} className="text-center py-8 text-muted-foreground">
                              暂无数据
                            </TableCell>
                          </TableRow>
                        )}
                      </TableBody>
                    </Table>
                  </div>
                  {totalPages > 1 && (
                    <div className="flex items-center justify-end gap-2 mt-4">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={currentPage <= 1}
                        onClick={() => setCurrentPage((p) => p - 1)}
                      >
                        上一页
                      </Button>
                      <span className="text-sm text-muted-foreground">
                        {currentPage} / {totalPages}
                      </span>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={currentPage >= totalPages}
                        onClick={() => setCurrentPage((p) => p + 1)}
                      >
                        下一页
                      </Button>
                    </div>
                  )}
                </>
              )}
            </CardContent>
          </Card>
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
