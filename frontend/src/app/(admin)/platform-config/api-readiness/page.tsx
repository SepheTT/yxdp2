"use client";
import { localTime } from "@/lib/local-time";

// 外部 API 可调用状态（只读）：展示 deployment_profile、实时 readiness、
// 最新 readiness 回执与 smoke 回执。页面不触发 smoke、不修改配置。
import { useCallback, useEffect, useMemo, useState } from "react";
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
    return <Badge variant="danger">阻断</Badge>;
  }
  if (status === "warning" || status === "warn" || status === "inactive") {
    return <Badge variant="warning">警告</Badge>;
  }
  if (status === "skipped" || status === null || status === undefined) {
    return <Badge variant="secondary">未验证</Badge>;
  }
  return <Badge variant="outline">{String(status)}</Badge>;
}

function SummaryBanner({ data }: { data: ExternalApiReadinessStatus }) {
  const age = formatAge(data.summary.last_readiness_at || data.summary.last_smoke_at);
  const stale = isStale(data.summary.last_readiness_at || data.summary.last_smoke_at);
  let tone = "border-faint bg-surface-raised text-muted-foreground";
  let icon = <CircleHelp className="size-5" />;
  let title = "API 可调用状态未知";
  let detail = "尚无 readiness 回执，或当前环境无法实时计算。";
  if (data.summary.empty) {
    icon = <Inbox className="size-5" />;
    title = "尚未发现外部 API 回执";
    detail = "请先在院内侧生成 readiness 回执；smoke 可作为人工验收动作执行。";
  } else if (data.summary.ok === true) {
    tone = "border-success-border bg-success-bg text-success-fg";
    icon = <CheckCircle2 className="size-5" />;
    title = "Required API 暴露状态通过";
    detail = data.summary.latest_smoke_ok === true ? "最近一次 smoke 也通过。" : "尚未看到通过的 smoke 回执。";
  } else if (data.summary.ok === false) {
    tone = "border-danger-border bg-danger-bg text-danger-fg";
    icon = <XCircle className="size-5" />;
    title = "Required API 暴露存在阻断";
    detail = "请先处理 blockers，再让调用方进行真实联调。";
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
        <p className="text-sm opacity-90">{detail}</p>
        <p className="text-sm opacity-90">
          阻断 {data.summary.blocker_count} 项 · 警告 {data.summary.warning_count} 项
        </p>
      </div>
    </div>
  );
}

function RawJsonDetails({ entry }: { entry: OfflineReportEntry | null }) {
  if (!entry?.report) return null;
  return (
    <details className="mt-2">
      <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
        查看原始 JSON（{entry.file}）
      </summary>
      <pre className="mt-2 max-h-80 overflow-auto rounded-md bg-secondary p-3 text-xs leading-relaxed">
        {JSON.stringify(entry.report, null, 2)}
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
            阻断 {entry.blockers.length} 项 · 警告 {entry.warnings.length} 项
          </div>
          {entry.reason ? <div className="text-warning-fg">{entry.reason}</div> : null}
          <RawJsonDetails entry={entry} />
        </div>
      ) : (
        <p className="mt-2 text-xs text-muted-foreground">尚无该类回执。</p>
      )}
    </div>
  );
}

function TokenSummary({ item }: { item: ExternalApiReadinessItem }) {
  const token = item.token_visibility || {};
  const matching = Number(token.matching_scope_key_count ?? 0);
  const active = Number(token.active_key_count ?? 0);
  return (
    <span className="text-xs text-muted-foreground">
      scope 匹配 {Number.isFinite(matching) ? matching : 0} / active key {Number.isFinite(active) ? active : 0}
    </span>
  );
}

function ReadinessTable({ items }: { items: ExternalApiReadinessItem[] }) {
  if (!items.length) {
    return <p className="text-sm text-muted-foreground">没有从 deployment_profile 解析到外部技能。</p>;
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full min-w-[760px] text-sm">
        <thead className="bg-secondary text-left text-xs text-muted-foreground">
          <tr>
            <th className="px-3 py-2 font-medium">External Skill</th>
            <th className="px-3 py-2 font-medium">要求</th>
            <th className="px-3 py-2 font-medium">状态</th>
            <th className="px-3 py-2 font-medium">Runtime</th>
            <th className="px-3 py-2 font-medium">Exposure</th>
            <th className="px-3 py-2 font-medium">Token</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.external_skill_id} className="border-t border-border">
              <td className="px-3 py-3 align-top">
                <div className="font-medium">{item.display_name || item.external_skill_id}</div>
                <div className="font-mono text-xs text-muted-foreground">{item.external_skill_id}</div>
                <div className="text-xs text-muted-foreground">{item.skill_code}</div>
              </td>
              <td className="px-3 py-3 align-top">
                <Badge variant={item.requiredness === "required" ? "info" : "secondary"}>
                  {item.requiredness === "required" ? "required" : "optional"}
                </Badge>
              </td>
              <td className="px-3 py-3 align-top">
                <StatusBadge status={item.status} />
                {(item.blockers || []).length > 0 ? (
                  <div className="mt-2 space-y-1 text-xs text-danger-fg">
                    {(item.blockers || []).slice(0, 2).map((blocker) => (
                      <div key={blocker}>{blocker}</div>
                    ))}
                  </div>
                ) : null}
              </td>
              <td className="px-3 py-3 align-top text-xs text-muted-foreground">
                <div>{item.runtime_adapter || "unknown"}</div>
                <div>runtime: {item.runtime_status || "unset"}</div>
                <div>bundle: {item.bundle_status || "unset"}</div>
              </td>
              <td className="px-3 py-3 align-top">
                <StatusBadge status={item.exposure_status} />
                <div className="mt-1 text-xs text-muted-foreground">
                  contract: {item.contract_status || "unknown"}
                </div>
              </td>
              <td className="px-3 py-3 align-top">
                <TokenSummary item={item} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ActionList({ title, items, tone }: { title: string; items: string[]; tone: "danger" | "warning" | "default" }) {
  if (!items.length) return null;
  const color = tone === "danger" ? "text-danger-fg" : tone === "warning" ? "text-warning-fg" : "text-muted-foreground";
  return (
    <PageSectionCard title={title} contentClassName="px-6 py-5">
      <ul className={`list-disc space-y-1 pl-5 text-sm ${color}`}>
        {items.slice(0, 12).map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </PageSectionCard>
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

  const readinessItems = useMemo(
    () => data?.current_readiness?.items ?? [],
    [data?.current_readiness?.items],
  );

  if (!user || user.role !== "admin") {
    return null;
  }

  return (
    <>
      <Header fixed>
        <div className="flex items-center gap-3">
          <Network className="size-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold">API 可调用状态</h1>
          <span className="text-sm text-muted-foreground">外部接口 readiness 与 smoke 回执</span>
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
              <div className="font-medium">读取 API 可调用状态失败</div>
              <p className="mt-1 text-sm">{error}</p>
            </div>
          </div>
        ) : data ? (
          <div className="space-y-5">
            <SummaryBanner data={data} />
            <PageSectionCard
              title="Deployment Profile Readiness"
              description="以交付清单中的 deployment_profile 为准，实时读取当前数据库状态。"
              contentClassName="px-6 py-5"
            >
              <ReadinessTable items={readinessItems} />
            </PageSectionCard>
            <div className="grid gap-4 lg:grid-cols-2">
              <ReportLine title="Readiness 回执" entry={data.latest_reports.readiness} />
              <ReportLine title="Smoke 回执" entry={data.latest_reports.smoke} />
            </div>
            <ActionList title="阻断项" items={data.blockers} tone="danger" />
            <ActionList title="建议动作" items={data.next_actions} tone="default" />
            <ActionList title="警告" items={data.warnings} tone="warning" />
          </div>
        ) : null}
      </Main>
    </>
  );
}
