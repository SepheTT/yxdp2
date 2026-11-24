"use client";
import { localTime } from "@/lib/local-time";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  Loader2,
  RefreshCw,
} from "lucide-react";

import {
  fetchExternalApiReadinessStatus,
  type ExternalApiReadinessItem,
  type ExternalApiReadinessStatus,
  type OfflineReportEntry,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import Link from "next/link";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

const STALE_THRESHOLD_MS = 24 * 60 * 60 * 1000;

function parseTime(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ts = Date.parse(iso);
  return Number.isNaN(ts) ? null : ts;
}

function formatAge(iso: string | null | undefined): string | null {
  const ts = parseTime(iso);
  if (ts === null) return null;
  const diffMs = Date.now() - ts;
  if (diffMs < 0) return "时间在未来";
  const minutes = Math.floor(diffMs / 60000);
  if (minutes < 1) return "刚刚生成";
  if (minutes < 60) return `${minutes} 分钟前生成`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} 小时前生成`;
  return `${Math.floor(hours / 24)} 天前生成`;
}

function isStale(iso: string | null | undefined): boolean {
  const ts = parseTime(iso);
  return ts !== null && Date.now() - ts > STALE_THRESHOLD_MS;
}

function StatusBadge({ status }: { status: string | boolean | null | undefined }) {
  if (status === true || status === "ready" || status === "pass" || status === "succeeded" || status === "success") {
    return <Badge variant="success">通过</Badge>;
  }
  if (status === false || status === "blocker" || status === "fail" || status === "failed") {
    return <Badge variant="danger">未通过</Badge>;
  }
  if (status === "warning" || status === "warn" || status === "inactive") {
    return <Badge variant="warning">警告</Badge>;
  }
  if (status === "skipped" || status === null || status === undefined) {
    return <Badge variant="secondary">未验证</Badge>;
  }
  return <Badge variant="outline">待确认</Badge>;
}

function readableWarning(value: string) {
  if (value.includes("deployment_profile")) return "缺少当前环境的部署信息，请检查安装资料。";
  if (value.includes("readiness") || value.includes("计算失败")) return "暂时无法确认当前环境的开放状态，请刷新或联系运维。";
  if (/回执.*读取|清单.*读取/.test(value)) return "有检查记录或安装资料无法读取，请联系运维核对。";
  return "部分检查材料需要核对，请联系运维。";
}

function SummaryBanner({ data }: { data: ExternalApiReadinessStatus }) {
  const stale = isStale(data.summary.last_readiness_at || data.summary.last_smoke_at);
  const failed = data.summary.ok === false || data.summary.latest_smoke_ok === false;
  const hasWarning = data.warnings.length > 0 || Object.values(data.latest_reports).some((entry) => entry?.warnings.length);
  const title = failed ? "外部调用检查未通过，请处理下列问题后重查。"
    : data.summary.empty || data.summary.ok == null ? "暂时无法确认外部系统能否调用，请检查环境配置。"
    : stale && data.summary.current_ok === true ? "当前配置已通过检查，上次检查记录已超过 24 小时，请重新检查。"
    : stale ? "检查记录已超过 24 小时，请重新检查。"
    : data.summary.current_ok !== true && hasWarning ? "上次开放检查已通过，请先核对当前环境的提醒。"
    : hasWarning ? "当前配置符合开放要求，还有事项需要核对。"
    : "必要接口已通过开放检查。";
  return (
    <p role="status" className={failed ? "rounded-lg bg-danger-bg p-4 font-medium text-danger-fg" : "rounded-lg bg-surface-raised p-4 font-medium"}>
      {title}
    </p>
  );
}

function TechnicalDetails({ value }: { value: object }) {
  return (
    <AdminTechnicalDetails className="rounded-lg border border-border bg-card px-4 py-3">
      {() => <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-all rounded-md bg-secondary p-3 text-xs">
        {JSON.stringify(value, null, 2)}
      </pre>}
    </AdminTechnicalDetails>
  );
}

function ReportLine({ title, entry }: { title: string; entry: OfflineReportEntry | null }) {
  const age = entry ? formatAge(entry.created_at ?? entry.mtime) : null;
  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{title}</span>
        <StatusBadge status={entry ? (entry.ok ?? entry.status) : null} />
      </div>
      {entry ? (
        <div className="mt-2 space-y-1 text-xs text-muted-foreground">
          {[...new Set(entry.warnings.map(readableWarning))].map((warning) => <p key={warning}>{warning}</p>)}
          {entry.created_at ? <div>生成时间：{localTime(entry.created_at)}</div> : null}
          {age ? (
            <div>
              {age}
              {isStale(entry.created_at ?? entry.mtime) ? (
                <span className="ml-2 text-warning-fg">（超过 24 小时）</span>
              ) : null}
            </div>
          ) : null}
          {entry.blockers.length > 0 && <p className="text-danger-fg">此项检查有阻挡，请联系运维核对。</p>}
          {entry.status !== "ok" ? <div className="text-warning-fg">无法读取此检查结果，请联系运维核对。</div> : null}
        </div>
      ) : (
        <p className="mt-2 text-xs text-muted-foreground">暂无检查记录。</p>
      )}
    </div>
  );
}

function ReadinessTable({ items }: { items: ExternalApiReadinessItem[] }) {
  if (!items.length) {
    return <p className="text-sm text-muted-foreground">当前环境没有可展示的接口检查项目。</p>;
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-sm">
        <thead className="bg-secondary text-left text-xs text-muted-foreground">
          <tr>
            <th className="px-3 py-2 font-medium">对外开放的能力</th>
            <th className="px-3 py-2 font-medium">要求</th>
            <th className="px-3 py-2 font-medium">状态</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const needsAttention = item.status === "blocker" || item.status === "warning";
            return (
              <tr key={item.external_skill_id} className="border-t border-border">
                <td className="px-3 py-3 align-top font-medium">{item.display_name || "名称未记录"}</td>
                <td className="px-3 py-3 align-top">{item.requiredness === "required" ? "必需" : "可选"}</td>
                <td className="px-3 py-3 align-top">
                  <StatusBadge status={item.status} />
                  {needsAttention ? <div className="mt-1 text-xs text-muted-foreground">
                    {item.published === false ? "能力尚未发布"
                      : item.exposure_status && item.exposure_status !== "active" ? "尚未开放给外部系统"
                      : item.runtime_status && item.runtime_status !== "ready" ? "运行环境还没准备好"
                      : "当前配置未通过检查，请核对开放设置"}
                  </div> : null}
                  {needsAttention && <Link className="mt-1 inline-block text-xs text-primary" href="/external-apis">前往开放设置</Link>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function ExternalApiReadinessPage() {
  const { user } = useAuth();
  const router = useRouter();
  const [data, setData] = useState<ExternalApiReadinessStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await fetchExternalApiReadinessStatus();
      setData(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") {
      void load();
    }
  }, [user, load]);

  if (!user || user.role !== "admin") {
    return null;
  }

  return (
    <>
      <Header fixed />
      <Main>
        <PageHeader title="外部调用检查" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        <div className="mb-4 flex justify-end">
          <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
            {loading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <RefreshCw className="mr-2 size-4" />}
            刷新
          </Button>
        </div>

        {loading ? (
          <div className="space-y-4">
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-72 w-full" />
          </div>
        ) : error ? (
          <div className="flex items-start gap-3 rounded-lg border border-danger-border bg-danger-bg p-4 text-danger-fg">
            <AlertTriangle className="mt-0.5 size-5 shrink-0" />
            <div>
              <div className="font-medium">无法读取外部调用检查，请刷新重试</div>
              <TechnicalDetails value={{ error }} />
            </div>
          </div>
        ) : data ? (
          <div className="space-y-5">
            <SummaryBanner data={data} />
            {data.warnings.length > 0 && (
              <PageSectionCard title="环境与清单提醒" contentClassName="px-6 py-4">
                <ul className="ml-5 list-disc text-sm">
                  {[...new Set(data.warnings.map(readableWarning))].map((warning) => <li key={warning}>{warning}</li>)}
                </ul>
              </PageSectionCard>
            )}
            <PageSectionCard
              title="环境配置检查"
              description="查看当前环境中各项能力是否可以提供给外部系统。"
              contentClassName="px-6 py-5"
            >
              <ReadinessTable items={data.current_readiness?.items ?? []} />
            </PageSectionCard>
            <div className="grid gap-4 lg:grid-cols-2">
              <ReportLine title="开放检查结果" entry={data.latest_reports.readiness} />
              <ReportLine title="试调用结果" entry={data.latest_reports.smoke} />
            </div>
            <TechnicalDetails value={{
              deployment_profile: data.deployment_profile,
              current_readiness: data.current_readiness,
              latest_reports: data.latest_reports,
              blockers: data.blockers,
              next_actions: data.next_actions,
              warnings: data.warnings,
            }} />
          </div>
        ) : null}
      </Main>
    </>
  );
}
