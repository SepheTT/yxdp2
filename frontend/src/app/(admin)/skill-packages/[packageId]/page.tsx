"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { toast } from "sonner";
import { Eye, FileText, Loader2, RefreshCw } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getSkillPackage,
  listSkillPackageFiles,
  materializeSkillPackage,
  readSkillPackageFile,
  type PackageMaterializeResult,
  type SkillPackage,
  type SkillPackageFile,
} from "@/lib/api";

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function formatJson(value: unknown): string {
  if (value == null) return "";
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function formatBytes(value: unknown): string {
  const bytes = typeof value === "number" ? value : Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function directoryLabel(value?: string | null): string {
  const normalized = String(value || "").trim();
  if (!normalized || normalized === "root") return "根目录";
  if (normalized === "compiled") return "编译产物";
  if (normalized === "source") return "源文件";
  if (normalized === "dependencies") return "依赖声明";
  if (normalized === "examples") return "样例输入";
  if (normalized === "expected_outputs") return "期望输出";
  if (normalized === "signoff") return "签署记录";
  return normalized;
}

function kv(label: string, value?: string | null): JSX.Element {
  return (
    <div className="space-y-1">
      <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className="break-all text-sm text-foreground">{value || "-"}</div>
    </div>
  );
}

export default function SkillPackageDetailPage(): JSX.Element {
  const params = useParams<{ packageId: string }>();
  const packageId = String(params?.packageId ?? "");
  const [item, setItem] = useState<SkillPackage | null>(null);
  const [lastMaterializeResult, setLastMaterializeResult] = useState<PackageMaterializeResult | null>(null);
  const [packageFiles, setPackageFiles] = useState<SkillPackageFile[]>([]);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [filePreview, setFilePreview] = useState<(SkillPackageFile & { content: string }) | null>(null);
  const [filePreviewLoading, setFilePreviewLoading] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [materializing, setMaterializing] = useState(false);

  useEffect(() => {
    if (!packageId) return;
    setLoading(true);
    setError(null);
    void getSkillPackage(packageId)
      .then((data) => setItem(data))
      .catch((err) => {
        const message = err instanceof Error ? err.message : "加载 Package 详情失败";
        setError(message);
        toast.error(message);
      })
      .finally(() => setLoading(false));
  }, [packageId]);

  const loadPackageFiles = useCallback(async () => {
    if (!packageId) {
      setPackageFiles([]);
      return;
    }
    setFilesLoading(true);
    setFilesError(null);
    try {
      const result = await listSkillPackageFiles(packageId);
      setPackageFiles(result.files || []);
    } catch (err) {
      const message = err instanceof Error ? err.message : "加载 package 文件失败";
      setFilesError(message);
    } finally {
      setFilesLoading(false);
    }
  }, [packageId]);

  useEffect(() => {
    void loadPackageFiles();
  }, [loadPackageFiles]);

  async function openPackageFile(file: SkillPackageFile): Promise<void> {
    if (!packageId) return;
    setFilePreview(null);
    setFilePreviewLoading(true);
    try {
      const result = await readSkillPackageFile(packageId, file.path);
      setFilePreview(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "读取 package 文件失败");
    } finally {
      setFilePreviewLoading(false);
    }
  }

  const manifestText = useMemo(() => formatJson(item?.manifest), [item?.manifest]);
  const fileManifestText = useMemo(() => formatJson(item?.file_manifest), [item?.file_manifest]);
  const compatibilityReportText = useMemo(
    () => formatJson(item?.compatibility_report),
    [item?.compatibility_report],
  );
  const packageFileGroups = useMemo(() => {
    const grouped = packageFiles.reduce<Record<string, SkillPackageFile[]>>((acc, file) => {
      const key = file.directory || "root";
      acc[key] = [...(acc[key] || []), file];
      return acc;
    }, {});
    return Object.keys(grouped)
      .sort((a, b) => directoryLabel(a).localeCompare(directoryLabel(b), "zh-CN"))
      .map((directory) => ({
        directory,
        files: grouped[directory].sort((a, b) => a.path.localeCompare(b.path)),
      }));
  }, [packageFiles]);
  const materializeBlocked =
    item?.compatibility_status === "incompatible" && item?.pack_format !== "clinical_method_bundle";
  const canMaterialize = Boolean(
    item && (!item.materialized_skill_id || !item.materialized_version_id) && !materializeBlocked,
  );
  const isDeepAgentPackage = Boolean(
    item?.pack_format === "deep_agent_bundle" || item?.manifest?.suggested_runtime_mode === "deep_agent",
  );

  async function handleMaterialize(): Promise<void> {
    if (!packageId) return;
    setMaterializing(true);
    try {
      const result = await materializeSkillPackage(packageId);
      setLastMaterializeResult(result);
      const refreshed = await getSkillPackage(packageId);
      setItem(refreshed);
      toast.success(
        result.already_materialized
          ? `Package 已关联到 Skill ${result.skill_id}`
          : `已 materialize 为 Skill ${result.skill_name || result.skill_id}`,
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Materialize 失败";
      toast.error(message);
    } finally {
      setMaterializing(false);
    }
  }

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "管理" },
          { label: "Skill Packages", href: "/skill-packages" },
          { label: packageId || "详情" },
        ]}
      />
      <Main>
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="Package 详情"
            description="查看导入 package 的来源信息、兼容性报告和 materialization 绑定。"
            action={
              <Button variant="outline" size="sm" asChild>
                <Link href="/skill-packages">返回列表</Link>
              </Button>
            }
          >
            {loading ? (
              <div className="grid gap-4 px-6 py-6 md:grid-cols-2">
                {Array.from({ length: 6 }).map((_, idx) => (
                  <Skeleton key={idx} className="h-20 rounded-xl" />
                ))}
              </div>
            ) : error || !item ? (
              <div className="px-6 py-6">
                <EmptyState
                  title="无法加载 Package"
                  description={error || "该 package 不存在或你没有权限查看。"}
                />
              </div>
            ) : (
              <div className="grid gap-6 px-6 py-6">
                <div className="flex flex-wrap gap-2">
                  <Badge variant="secondary" className="font-mono text-[10px]">
                    {item.package_id}
                  </Badge>
                  {item.source_type ? <Badge variant="outline">{item.source_type}</Badge> : null}
                  {item.pack_format ? <Badge variant="outline">{item.pack_format}</Badge> : null}
                  {item.import_status ? <Badge variant="outline">{item.import_status}</Badge> : null}
                  {item.compatibility_status ? (
                    <Badge variant="outline">{item.compatibility_status}</Badge>
                  ) : null}
                </div>

                <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                  {kv("Source Repo", item.source_repo)}
                  {kv("Source Path", item.source_path)}
                  {kv("Source Ref", item.source_ref)}
                  {kv("Source Branch", item.source_branch)}
                  {kv("Source Commit", item.source_commit_sha)}
                  {item.bundle_root_path ? kv("Bundle Root", item.bundle_root_path) : null}
                  {kv("Materialized Skill", item.materialized_skill_name || item.materialized_skill_id)}
                  {kv("Materialized Version", item.materialized_version_id)}
                  {kv("Updated At", formatDateTime(item.updated_at))}
                </div>

                {item.materialized_skill_id ? (
                  <div className="flex flex-wrap gap-3">
                    <Button variant="outline" size="sm" asChild>
                      <Link
                        href={
                          isDeepAgentPackage
                            ? `/skills/${item.materialized_skill_id}/run`
                            : `/skill-studio/chart/${item.materialized_skill_id}`
                        }
                      >
                        {isDeepAgentPackage ? "打开通用运行页" : "打开表格批量工作台"}
                      </Link>
                    </Button>
                    <Button variant="ghost" size="sm" asChild>
                      <Link href={`/skills/${item.materialized_skill_id}/edit`}>打开通用编辑页</Link>
                    </Button>
                  </div>
                ) : (
                  <div className="flex flex-wrap gap-3">
                    <Button
                      size="sm"
                      disabled={materializing || !canMaterialize}
                      onClick={() => void handleMaterialize()}
                    >
                      {materializing ? <Loader2 className="size-4 animate-spin" /> : null}
                      Materialize 成 Skill
                    </Button>
                    <Button variant="ghost" size="sm" asChild>
                      <Link href="/skills">去 Skill 列表</Link>
                    </Button>
                    {materializeBlocked ? (
                      <div className="text-xs text-muted-foreground">
                        当前 package 的兼容性扫描结果为 incompatible，需先修正后再 materialize。
                      </div>
                    ) : null}
                  </div>
	                )}

	                <PageSectionCard
	                  title="Package 文件"
	                  description="只读浏览随包携带的源文件、编译产物、依赖声明、样例和签署记录。"
	                  className="border-border-faint"
	                  action={
	                    <Button
	                      type="button"
	                      size="sm"
	                      variant="outline"
	                      disabled={filesLoading}
	                      onClick={() => void loadPackageFiles()}
	                    >
	                      {filesLoading ? (
	                        <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
	                      ) : (
	                        <RefreshCw className="mr-1 h-3.5 w-3.5" />
	                      )}
	                      刷新
	                    </Button>
	                  }
	                >
	                  <div className="px-6 py-6">
	                    {filesError ? (
	                      <div className="rounded-md bg-destructive/10 px-3 py-3 text-sm text-destructive">
	                        {filesError}
	                      </div>
	                    ) : filesLoading && packageFiles.length === 0 ? (
	                      <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
	                        <Loader2 className="h-4 w-4 animate-spin" />
	                        正在读取 package 文件...
	                      </div>
	                    ) : packageFiles.length === 0 ? (
	                      <div className="py-8 text-sm text-muted-foreground">暂无可展示的 package 文件。</div>
	                    ) : (
	                      <div className="grid gap-4 lg:grid-cols-2">
	                        {packageFileGroups.map((group) => (
	                          <section key={group.directory} className="rounded-md border bg-background">
	                            <div className="flex items-center justify-between border-b px-3 py-2">
	                              <div className="text-sm font-medium">{directoryLabel(group.directory)}</div>
	                              <Badge variant="secondary" className="text-[10px]">
	                                {group.files.length} 个
	                              </Badge>
	                            </div>
	                            <div className="max-h-80 divide-y overflow-y-auto">
	                              {group.files.map((file) => (
	                                <button
	                                  key={file.path}
	                                  type="button"
	                                  className="grid w-full grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-2 px-3 py-2 text-left hover:bg-secondary"
	                                  onClick={() => void openPackageFile(file)}
	                                >
	                                  <FileText className="mt-0.5 h-4 w-4 text-muted-foreground" />
	                                  <span className="min-w-0">
	                                    <span className="block truncate font-mono text-xs">{file.path}</span>
	                                    <span className="text-[11px] text-muted-foreground">
	                                      {formatBytes(file.size_bytes)}
	                                    </span>
	                                  </span>
	                                  <Eye className="mt-0.5 h-4 w-4 text-muted-foreground" />
	                                </button>
	                              ))}
	                            </div>
	                          </section>
	                        ))}
	                      </div>
	                    )}
	                  </div>
	                </PageSectionCard>

	                {lastMaterializeResult ? (
                  <PageSectionCard
                    title="Materialize 结果"
                    description="Package Studio 的最近一次生成结果。"
                    className="border-border-faint"
                  >
                    <div className="grid gap-4 px-6 py-6 md:grid-cols-2 xl:grid-cols-4">
                      {kv("Skill", lastMaterializeResult.skill_name || lastMaterializeResult.skill_id)}
                      {kv("Version", lastMaterializeResult.version_id)}
                      {kv("Runtime Mode", lastMaterializeResult.runtime_mode)}
                      {kv("Execution Protocol", lastMaterializeResult.execution_protocol)}
                    </div>
                    <div className="px-6 pb-6">
                      <Button variant="outline" size="sm" asChild>
                        <Link href={`/skills/${lastMaterializeResult.skill_id}/edit`}>打开生成后的 Skill</Link>
                      </Button>
                    </div>
                  </PageSectionCard>
                ) : null}

                <PageSectionCard
                  title="Manifest"
                  description="当前 package 的标准化 manifest。"
                  className="border-border-faint"
                >
                  <div className="px-6 py-6">
                    <pre className="overflow-x-auto rounded-xl bg-secondary p-4 text-xs leading-6 text-foreground">
                      {manifestText || "{}"}
                    </pre>
                  </div>
                </PageSectionCard>

                <PageSectionCard
                  title="File Manifest"
                  description="导入阶段识别到的文件清单。"
                  className="border-border-faint"
                >
                  <div className="px-6 py-6">
                    <pre className="overflow-x-auto rounded-xl bg-secondary p-4 text-xs leading-6 text-foreground">
                      {fileManifestText || "[]"}
                    </pre>
                  </div>
                </PageSectionCard>

                <PageSectionCard
                  title="Compatibility Report"
                  description="导入兼容性检查的原始输出。"
                  className="border-border-faint"
                >
                  <div className="px-6 py-6">
                    <pre className="overflow-x-auto rounded-xl bg-secondary p-4 text-xs leading-6 text-foreground">
                      {compatibilityReportText || "{}"}
                    </pre>
                  </div>
                </PageSectionCard>
              </div>
            )}
          </PageSectionCard>
        </div>
      </Main>
      <Dialog
        open={Boolean(filePreview) || filePreviewLoading}
        onOpenChange={(open) => {
          if (!open) {
            setFilePreview(null);
            setFilePreviewLoading(false);
          }
        }}
      >
	      <DialogContent className="flex max-h-[85vh] max-w-4xl flex-col overflow-hidden">
	        <DialogHeader>
	          <DialogTitle className="break-all text-base">{filePreview?.path || "Package 文件"}</DialogTitle>
	          <DialogDescription>
	            {filePreview
	              ? `${directoryLabel(filePreview.directory)} · ${formatBytes(filePreview.size_bytes)}`
	              : "正在读取文件内容。"}
	          </DialogDescription>
	        </DialogHeader>
	        {filePreviewLoading && !filePreview ? (
	          <div className="flex items-center gap-2 px-1 py-8 text-sm text-muted-foreground">
	            <Loader2 className="h-4 w-4 animate-spin" />
	            正在读取文件内容...
	          </div>
	        ) : (
	          <pre className="min-h-0 flex-1 overflow-auto rounded-md bg-secondary p-4 text-xs leading-6 text-foreground">
	            {filePreview?.content || ""}
	          </pre>
	        )}
	      </DialogContent>
      </Dialog>
    </>
	  );
}
