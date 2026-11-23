"use client";
import { localTime } from "@/lib/local-time";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  Inbox,
  Loader2,
  Network,
  RefreshCw,
  XCircle,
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

function SummaryBanner({ data }: { data: ExternalApiReadinessStatus }) {
  const age = formatAge(data.summary.last_readiness_at || data.summary.last_smoke_at);
  const stale = isStale(data.summary.last_readiness_at || data.summary.last_smoke_at);
  let tone = "border-faint bg-surface-raised text-muted-foreground";
  let icon = <CircleHelp className="size-5" />;
  let title = "外部调用检查未知";
  let detail = "暂时无法确认外部系统能否调用必要接口。";
  const trialResult = data.summary.latest_smoke_ok;
  if (data.summary.empty) {
    icon = <Inbox className="size-5" />;
    title = "暂无外部调用检查记录";
    detail = "请联系运维在目标环境完成开放检查和试调用。";
  } else if (data.summary.ok === true) {
    tone = "border-success-border bg-success-bg text-success-fg";
    icon = <CheckCircle2 className="size-5" />;
    title = "必要接口已通过开放检查";
    detail = "";
  } else if (data.summary.ok === false) {
    tone = "border-danger-border bg-danger-bg text-danger-fg";
    icon = <XCircle className="size-5" />;
    title = "部分必要接口未通过开放检查";
    detail = "请查看下方未通过的项目，处理后再让外部系统接入。";
  }
  return (
    <div className={`flex items-start gap-3 rounded-lg border p-4 ${tone}`}>
      <div className="mt-0.5 shrink-0">{icon}</div>
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{title}</span>
          {age ? <span className="text-sm opacity-80">（{age}）</span> : null}
          {stale ? <Badge variant="warning">回执已超过 24 小时</Badge> : null}
        </div>
        {detail ? <p className="text-sm opacity-90">{detail}</p> : null}
        {!data.summary.empty ? <p className="text-sm opacity-90">
          {trialResult === true ? "最近一次试调用已通过。" : trialResult === false ? "最近一次试调用未通过。" : "尚无可用的试调用结果。"}
        </p> : null}
        {data.summary.warning_count > 0 ? <p className="text-sm opacity-90">
          另有 {data.summary.warning_count} 项提醒，请查看技术明细。
        </p> : null}
      </div>
    </div>
  );
}

function TechnicalDetails({ value }: { value: object }) {
  return (
    <details className="rounded-lg border border-border bg-card px-4 py-3">
      <summary className="cursor-pointer text-sm text-muted-foreground hover:text-foreground">技术明细</summary>
      <pre className="mt-2 max-h-80 overflow-auto rounded-md bg-secondary p-3 text-xs leading-relaxed">
        {JSON.stringify(value, null, 2)}
      </pre>
    </details>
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
          {entry.created_at ? <div>生成时间：{localTime(entry.created_at)}</div> : null}
          {age ? (
            <div>
              {age}
              {isStale(entry.created_at ?? entry.mtime) ? (
                <span className="ml-2 text-warning-fg">（超过 24 小时）</span>
              ) : null}
            </div>
          ) : null}
          <div>
            未通过 {entry.blockers.length} 项 · 提醒 {entry.warnings.length} 项
          </div>
          {entry.status !== "ok" ? <div className="text-warning-fg">无法读取此检查结果，请查看技术明细。</div> : null}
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
                <td className="px-3 py-3 align-top font-medium">{item.display_name || item.external_skill_id}</td>
                <td className="px-3 py-3 align-top">{item.requiredness === "required" ? "必需" : "可选"}</td>
                <td className="px-3 py-3 align-top">
                  <StatusBadge status={item.status} />
                  {needsAttention ? <div className="mt-1 text-xs text-muted-foreground">
                    {item.published === false ? "能力尚未发布"
                      : item.exposure_status && item.exposure_status !== "active" ? "尚未开放给外部系统"
                      : "请查看技术明细中的检查原因"}
                  </div> : null}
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
      <Header fixed>
        <div className="flex items-center gap-3">
          <Network className="size-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold">外部调用检查</h1>
        </div>
      </Header>
      <Main>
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
