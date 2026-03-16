"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  REVIEW_TYPE_OPTIONS,
  SkillItem,
  ReviewType,
  createSkill,
  importSkillFromMarkdown,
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

export default function SkillsPage(): JSX.Element {
  // Create Skill form state
  const [createSkillName, setCreateSkillName] = useState("");
  const [createSkillCode, setCreateSkillCode] = useState("");
  const [createSkillCategory, setCreateSkillCategory] = useState("drug");
  const [createReviewType, setCreateReviewType] = useState<ReviewType>("ppi_medication_review");

  // Import Markdown form state
  const [importSkillName, setImportSkillName] = useState("");
  const [importSkillCode, setImportSkillCode] = useState("");
  const [importSkillCategory, setImportSkillCategory] = useState("");
  const [importReviewType, setImportReviewType] = useState<ReviewType | "">("");
  const [importVersionLabel, setImportVersionLabel] = useState("");

  // Import URL form state
  const [importUrlValue, setImportUrlValue] = useState("");

  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importingUrl, setImportingUrl] = useState(false);
  const [mdFile, setMdFile] = useState<File | null>(null);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [keyword, setKeyword] = useState("");
  const [filters, setFilters] = useState<{ category?: string; status?: string; keyword?: string }>({});
  const [repoDrawerOpen, setRepoDrawerOpen] = useState(false);

  // Pagination
  const [currentPage, setCurrentPage] = useState(1);
  const pageSize = 10;

  useEffect(() => {
    void load();
  }, [filters]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listSkills(filters);
      setSkills(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载 skills 失败");
    } finally {
      setLoading(false);
    }
  }

  async function onCreate(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!createSkillName.trim() || !createSkillCode.trim() || !createSkillCategory.trim() || !createReviewType) {
      toast.error("请填写所有必填字段");
      return;
    }
    setCreating(true);
    try {
      const result = await createSkill({
        skill_name: createSkillName,
        skill_code: createSkillCode,
        skill_category: createSkillCategory,
        applicable_review_type: createReviewType,
      });
      toast.success(`Skill 已创建：${result.skill_id}`);
      setCreateSkillName("");
      setCreateSkillCode("");
      setCreateSkillCategory("drug");
      setCreateReviewType("ppi_medication_review");
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建 skill 失败");
    } finally {
      setCreating(false);
    }
  }

  async function onImport(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!mdFile) {
      toast.error("请先选择 Markdown 文件（.md）");
      return;
    }
    setImporting(true);
    try {
      const result = await importSkillFromMarkdown(mdFile, {
        skill_name: importSkillName.trim() || undefined,
        skill_code: importSkillCode.trim() || undefined,
        skill_category: importSkillCategory.trim() || undefined,
        applicable_review_type: (importReviewType as ReviewType) || undefined,
        version_label: importVersionLabel.trim() || undefined,
      });
      toast.success(
        `已生成 Skill：${result.skill_name}（${result.skill_id}），版本：${result.version_id}，校验：${result.validation_result}，自动沙箱：${result.auto_sandbox_passed ? "通过" : "未通过"}`
      );
      setMdFile(null);
      setImportSkillName("");
      setImportSkillCode("");
      setImportSkillCategory("");
      setImportReviewType("");
      setImportVersionLabel("");
      setFileInputKey((prev) => prev + 1);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "导入 Markdown 失败");
    } finally {
      setImporting(false);
    }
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
      const adminToken = typeof window !== "undefined" ? localStorage.getItem("admin_token") ?? "" : "";
      if (adminToken) {
        const sources = await listGitHubSources(adminToken).catch(() => []);
        const parsed = parseImportUrl(url, sources);
        if (parsed) {
          const result = await importRepoShortcutFromUrl(url, adminToken, sources);
          const msg = result.post_commit_error
            ? `已导入但 bundle/runtime 尚未就绪：${result.post_commit_error}`
            : `已导入技能 ${result.source_path}（${result.runtime_mode}）`;
          toast.success(msg);
          await load();
          return;
        }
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
          {/* Create Skill Card */}
          <Card>
            <CardHeader>
              <CardTitle>新建 Skill</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={onCreate} className="flex flex-wrap gap-3 items-end">
                <div>
                  <label className="text-sm font-medium mb-1.5 block">Skill 名称</label>
                  <Input
                    className="w-60"
                    placeholder="如：PPI 点评规则"
                    value={createSkillName}
                    onChange={(e) => setCreateSkillName(e.target.value)}
                    required
                  />
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">Skill Code</label>
                  <Input
                    className="w-60"
                    placeholder="如：ppi_review_v2"
                    value={createSkillCode}
                    onChange={(e) => setCreateSkillCode(e.target.value)}
                    required
                  />
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">分类</label>
                  <Input
                    className="w-44"
                    placeholder="drug / disease"
                    value={createSkillCategory}
                    onChange={(e) => setCreateSkillCategory(e.target.value)}
                    required
                  />
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">适用点评类型</label>
                  <Select value={createReviewType} onValueChange={(v) => setCreateReviewType(v as ReviewType)}>
                    <SelectTrigger className="w-56">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {REVIEW_TYPE_OPTIONS.map((opt) => (
                        <SelectItem key={opt.value} value={opt.value}>
                          {opt.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <Button type="submit" disabled={creating}>
                  {creating && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  创建 Skill
                </Button>
              </form>
            </CardContent>
          </Card>

          {/* Import Markdown Card */}
          <Card>
            <CardHeader>
              <CardTitle>上传 Markdown 自动生成 Skill</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={onImport} className="flex flex-wrap gap-3 items-end">
                <div>
                  <label className="text-sm font-medium mb-1.5 block">Markdown 文件</label>
                  <input
                    key={fileInputKey}
                    type="file"
                    accept=".md"
                    onChange={(event) => {
                      const file = event.target.files?.[0] ?? null;
                      setMdFile(file);
                    }}
                  />
                  <div className="mt-2">
                    {mdFile ? (
                      <Badge variant="secondary" className="bg-blue-100 text-blue-700">
                        {mdFile.name}
                      </Badge>
                    ) : (
                      <Badge variant="secondary">未选择文件</Badge>
                    )}
                  </div>
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">Skill 名称（可选覆盖）</label>
                  <Input
                    className="w-60"
                    placeholder="默认用 MD 标题/文件名"
                    value={importSkillName}
                    onChange={(e) => setImportSkillName(e.target.value)}
                  />
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">Skill Code（可选覆盖）</label>
                  <Input
                    className="w-60"
                    placeholder="默认自动生成唯一 code"
                    value={importSkillCode}
                    onChange={(e) => setImportSkillCode(e.target.value)}
                  />
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">分类（可选覆盖）</label>
                  <Input
                    className="w-44"
                    placeholder="默认自动识别 drug/disease"
                    value={importSkillCategory}
                    onChange={(e) => setImportSkillCategory(e.target.value)}
                  />
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">适用点评类型（可选覆盖）</label>
                  <Select
                    value={importReviewType || "__all__"}
                    onValueChange={(v) => setImportReviewType(v === "__all__" ? "" : (v as ReviewType))}
                  >
                    <SelectTrigger className="w-56">
                      <SelectValue placeholder="默认自动识别" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__all__">默认自动识别</SelectItem>
                      {REVIEW_TYPE_OPTIONS.map((opt) => (
                        <SelectItem key={opt.value} value={opt.value}>
                          {opt.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div>
                  <label className="text-sm font-medium mb-1.5 block">版本标签（可选）</label>
                  <Input
                    className="w-56"
                    placeholder="默认 md-import-时间戳"
                    value={importVersionLabel}
                    onChange={(e) => setImportVersionLabel(e.target.value)}
                  />
                </div>
                <Button type="submit" disabled={importing}>
                  {importing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  解析并生成 Skill
                </Button>
              </form>
            </CardContent>
          </Card>

          {/* Import from URL Card */}
          <Card>
            <CardHeader>
              <CardTitle>从 URL 导入 SKILL.md</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={onImportUrl} className="flex flex-wrap gap-3 items-end">
                <div className="flex-1 min-w-[400px]">
                  <Input
                    placeholder="https://clawhub.ai/owner/skill 或 GitHub raw URL"
                    value={importUrlValue}
                    onChange={(e) => setImportUrlValue(e.target.value)}
                    required
                  />
                </div>
                <Button type="submit" disabled={importingUrl}>
                  {importingUrl && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  导入
                </Button>
              </form>
              <div className="mt-2 text-muted-foreground text-xs">
                支持 ClawHub（clawhub.ai/owner/skill）、GitHub、Gitee 等公开仓库的 SKILL.md 地址（需 HTTPS，仅限管理员）
              </div>
            </CardContent>
          </Card>

          {/* Skill List Card */}
          <Card>
            <CardHeader className="flex-row items-center justify-between">
              <CardTitle>Skill 列表</CardTitle>
              <Button variant="outline" onClick={() => setRepoDrawerOpen(true)}>
                从仓库导入
              </Button>
            </CardHeader>
            <CardContent>
              <div className="flex flex-wrap gap-2 mb-4">
                <Select
                  value={filters.status || "__all__"}
                  onValueChange={(value) =>
                    setFilters((prev) => ({ ...prev, status: value === "__all__" ? undefined : value }))
                  }
                >
                  <SelectTrigger className="w-40">
                    <SelectValue placeholder="状态" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">全部</SelectItem>
                    <SelectItem value="draft">draft</SelectItem>
                    <SelectItem value="published">published</SelectItem>
                  </SelectContent>
                </Select>
                <Input
                  placeholder="关键词"
                  className="w-72"
                  value={keyword}
                  onChange={(event) => setKeyword(event.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      setFilters((prev) => ({ ...prev, keyword: keyword.trim() || undefined }));
                    }
                  }}
                />
                <Button
                  variant="outline"
                  onClick={() => setFilters((prev) => ({ ...prev, keyword: keyword.trim() || undefined }))}
                >
                  查询
                </Button>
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
                    <Table className="min-w-[1200px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead className="w-[220px]">Skill 名称</TableHead>
                          <TableHead className="w-[220px]">Skill Code</TableHead>
                          <TableHead className="w-[120px]">分类</TableHead>
                          <TableHead className="w-[120px]">当前版本</TableHead>
                          <TableHead className="w-[120px]">状态</TableHead>
                          <TableHead className="w-[240px]">更新时间</TableHead>
                          <TableHead className="w-[160px]">操作</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {paginatedSkills.map((record) => (
                          <TableRow key={record.skill_id}>
                            <TableCell>{record.skill_name}</TableCell>
                            <TableCell>{record.skill_code}</TableCell>
                            <TableCell>{record.skill_category}</TableCell>
                            <TableCell>{record.current_version}</TableCell>
                            <TableCell>
                              <Badge
                                variant="secondary"
                                className={
                                  record.status === "published"
                                    ? "bg-green-100 text-green-700"
                                    : ""
                                }
                              >
                                {record.status}
                              </Badge>
                            </TableCell>
                            <TableCell>{record.updated_at}</TableCell>
                            <TableCell>
                              <Link href={`/skills/${record.skill_id}/edit`} className="text-primary hover:underline">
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
