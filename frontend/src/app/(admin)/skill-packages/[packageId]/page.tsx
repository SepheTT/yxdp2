"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { getSkillPackage, type SkillPackage } from "@/lib/api";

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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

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
                ) : null}

                <PageSectionCard
                  title="Manifest"
                  description="当前 package 的标准化 manifest。"
                  className="border-border/60"
                >
                  <div className="px-6 py-6">
                    <pre className="overflow-x-auto rounded-xl bg-muted/40 p-4 text-xs leading-6 text-foreground">
                      {manifestText || "{}"}
                    </pre>
                  </div>
                </PageSectionCard>

                <PageSectionCard
                  title="File Manifest"
                  description="导入阶段识别到的文件清单。"
                  className="border-border/60"
                >
                  <div className="px-6 py-6">
                    <pre className="overflow-x-auto rounded-xl bg-muted/40 p-4 text-xs leading-6 text-foreground">
                      {fileManifestText || "[]"}
                    </pre>
                  </div>
                </PageSectionCard>

                <PageSectionCard
                  title="Compatibility Report"
                  description="Track A compatibility scan 的原始输出。"
                  className="border-border/60"
                >
                  <div className="px-6 py-6">
                    <pre className="overflow-x-auto rounded-xl bg-muted/40 p-4 text-xs leading-6 text-foreground">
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
