"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { toast } from "sonner";
import { Loader2 } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getSkillPackage,
  materializeSkillPackage,
  type PackageMaterializeResult,
  type SkillPackage,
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

  const manifestText = useMemo(() => formatJson(item?.manifest), [item?.manifest]);
  const fileManifestText = useMemo(() => formatJson(item?.file_manifest), [item?.file_manifest]);
  const compatibilityReportText = useMemo(
    () => formatJson(item?.compatibility_report),
    [item?.compatibility_report],
  );
  const materializeBlocked =
    item?.compatibility_status === "incompatible" && item?.pack_format !== "clinical_method_bundle";
  const canMaterialize = Boolean(
    item && (!item.materialized_skill_id || !item.materialized_version_id) && !materializeBlocked,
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
                  {kv("Bundle Root", item.bundle_root_path)}
                  {kv("Materialized Skill", item.materialized_skill_name || item.materialized_skill_id)}
                  {kv("Materialized Version", item.materialized_version_id)}
                  {kv("Updated At", formatDateTime(item.updated_at))}
                </div>

                {item.materialized_skill_id ? (
                  <div className="flex flex-wrap gap-3">
                    <Button variant="outline" size="sm" asChild>
                      <Link href={`/skills/${item.materialized_skill_id}/edit`}>打开 Materialized Skill</Link>
                    </Button>
                    <Button variant="ghost" size="sm" asChild>
                      <Link href="/skills">返回 Skill 列表</Link>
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
                  description="Track A compatibility scan 的原始输出。"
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
    </>
  );
}
