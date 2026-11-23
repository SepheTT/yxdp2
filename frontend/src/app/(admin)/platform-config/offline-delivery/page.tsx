"use client";
import { localTime } from "@/lib/local-time";

// 离线安装检查（只读）：聚合展示 <storage_root>/offline-reports/ 下的部署回执。
// 设计红线：本页面不提供任何写操作/触发操作，也不做自动轮询；
// 数据更新依赖医院侧脚本重新生成回执后手动刷新页面。
import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  Inbox,
  ListChecks,
  Loader2,
  PackageCheck,
  RefreshCw,
  XCircle,
} from "lucide-react";

import {
  fetchOfflineDeliveryStatus,
  type OfflineDeliveryStatus,
  type OfflineReportEntry,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

const REPORT_KIND_LABELS: Record<string, string> = {
  sync: "中间机同步",
  install: "安装",
  import: "数据导入",
  verify: "部署验证",
  config_check: "配置检查",
  rollback: "回滚",
  business_regression: "业务回归",
};

const REPORT_CARD_KINDS = ["install", "import", "verify", "config_check", "rollback"] as const;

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
  if (diffMs < 0) return "时间在未来（请检查主机时钟）";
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

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function shortSha(value: string | null): string | null {
  if (!value) return null;
  return value.length > 12 ? `${value.slice(0, 12)}…` : value;
}

function EntryStatusBadge({ entry }: { entry: OfflineReportEntry | null }) {
  if (!entry) return <Badge variant="secondary">暂无回执</Badge>;
  switch (entry.status) {
    case "ok":
      if (entry.ok === true) return <Badge variant="success">成功</Badge>;
      if (entry.ok === false) return <Badge variant="danger">失败</Badge>;
      return <Badge variant="info">已读取</Badge>;
    case "unreadable":
      return <Badge variant="warning">不可读</Badge>;
    case "unknown_schema":
      return <Badge variant="warning">Schema 未知</Badge>;
    case "oversize":
      return <Badge variant="warning">文件超限</Badge>;
    default:
      return <Badge variant="secondary">{entry.status}</Badge>;
  }
}

function CheckStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "pass":
      return <Badge variant="success">pass</Badge>;
    case "warn":
      return <Badge variant="warning">warn</Badge>;
    case "fail":
      return <Badge variant="danger">fail</Badge>;
    case "skipped":
      return <Badge variant="secondary">skipped</Badge>;
    default:
      return <Badge variant="outline">{status || "unknown"}</Badge>;
  }
}

function RawJsonDetails({ entry }: { entry: OfflineReportEntry }) {
  if (!entry.report) return null;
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

function MetaRow({ label, value }: { label: string; value: string | null }) {
  if (!value) return null;
  return (
    <div className="flex items-baseline justify-between gap-3 text-sm">
      <span className="shrink-0 text-muted-foreground">{label}</span>
      <span className="break-all text-right font-mono text-xs">{value}</span>
    </div>
  );
}

function ReportCard({ kind, entry }: { kind: string; entry: OfflineReportEntry | null }) {
  const age = entry ? formatAge(entry.created_at ?? entry.mtime) : null;
  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{REPORT_KIND_LABELS[kind] ?? kind}</span>
        <EntryStatusBadge entry={entry} />
      </div>
      {entry ? (
        <div className="mt-2 space-y-1 text-xs text-muted-foreground">
          {entry.created_at ? <div>生成时间：{localTime(entry.created_at)}</div> : null}
          {age ? (
            <div>
              {age}
              {isStale(entry.created_at ?? entry.mtime) ? (
                <span className="ml-2 text-warning-fg">（超过 24 小时，可能已过期）</span>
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
        <p className="mt-2 text-xs text-muted-foreground">该类回执尚未生成。</p>
      )}
    </div>
  );
}

function SummaryBanner({ data }: { data: OfflineDeliveryStatus }) {
  const { summary } = data;
  const age = formatAge(summary.last_verified_at);
  const stale = isStale(summary.last_verified_at);
  let tone = "border-faint bg-surface-raised text-muted-foreground";
  let icon = <CircleHelp className="size-5" />;
  let title = "验证状态未知";
  let detail = "尚无可读的部署验证（verify）回执。";
  if (summary.empty) {
    icon = <Inbox className="size-5" />;
    title = "尚未发现交付回执";
    detail = "offline-reports 目录不存在或为空，请先在医院侧执行安装/验证脚本。";
  } else if (summary.ok === true) {
    tone = "border-success-border bg-success-bg text-success-fg";
    icon = <CheckCircle2 className="size-5" />;
    title = "最近一次部署验证通过";
    detail = summary.last_verified_at ? `验证时间：${summary.last_verified_at}` : "";
  } else if (summary.ok === false) {
    tone = "border-danger-border bg-danger-bg text-danger-fg";
    icon = <XCircle className="size-5" />;
    title = "最近一次部署验证未通过";
    detail = summary.last_verified_at ? `验证时间：${summary.last_verified_at}` : "";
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
        <p className="text-sm opacity-90">
          阻断 {summary.blocker_count} 项 · 警告 {summary.warning_count} 项
          {data.sync_report_available ? " · 含中间机同步回执" : ""}
        </p>
      </div>
    </div>
  );
}

function ManifestCard({ entry }: { entry: OfflineReportEntry | null }) {
  const report = entry?.report ?? null;
  const application = asRecord(report?.application);
  const runtimeSeed = asRecord(report?.runtime_seed);
  const skillIds = Array.isArray(report?.expected_external_skill_ids)
    ? (report?.expected_external_skill_ids as unknown[]).map((item) => String(item))
    : [];
  return (
    <PageSectionCard
      title="交付清单（DEPLOYMENT_MANIFEST）"
      description="本次离线交付包的来源与校验信息。"
      contentClassName="space-y-2 px-6 py-5"
    >
      {!entry ? (
        <p className="text-sm text-muted-foreground">未找到交付清单（DEPLOYMENT_MANIFEST.json）。</p>
      ) : entry.status !== "ok" ? (
        <p className="text-sm text-warning-fg">交付清单不可用：{entry.reason}</p>
      ) : (
        <>
          <MetaRow label="清单生成时间" value={asString(report?.created_at)} />
          <MetaRow label="来源 commit" value={shortSha(asString(report?.delivery_source_commit))} />
          <MetaRow label="发布包 git SHA" value={shortSha(asString(application?.release_git_sha))} />
          <MetaRow label="发布包 SHA256" value={shortSha(asString(application?.release_sha256))} />
          <MetaRow label="运行种子 SHA256" value={shortSha(asString(runtimeSeed?.seed_sha256))} />
          <MetaRow
            label="期望外部技能"
            value={skillIds.length > 0 ? skillIds.join(", ") : null}
          />
          <RawJsonDetails entry={entry} />
        </>
      )}
    </PageSectionCard>
  );
}

type VerifyCheck = { id: string; status: string; detail: string; next_action: string };

function extractVerifyChecks(entry: OfflineReportEntry | null): VerifyCheck[] {
  if (!entry?.report || !Array.isArray(entry.report.checks)) return [];
  return (entry.report.checks as unknown[]).flatMap((item) => {
    const record = asRecord(item);
    if (!record) return [];
    return [
      {
        id: asString(record.id) ?? "(unknown)",
        status: asString(record.status) ?? "unknown",
        detail: asString(record.detail) ?? "",
        next_action: asString(record.next_action) ?? "",
      },
    ];
  });
}

function VerifyDetailCard({ entry }: { entry: OfflineReportEntry | null }) {
  const checks = extractVerifyChecks(entry);
  const effectiveConfig = asRecord(entry?.report?.effective_config_summary);
  const retrievalSummary = asRecord(entry?.report?.retrieval_index_summary);
  if (!entry || entry.status !== "ok") return null;
  return (
    <PageSectionCard
      title="部署验证详情"
      description="verify 回执中的逐项检查结果与运行时摘要。"
      contentClassName="space-y-4 px-6 py-5"
    >
      {checks.length > 0 ? (
        <ul className="space-y-2">
          {checks.map((check) => (
            <li key={check.id} className="flex items-start gap-2 text-sm">
              <CheckStatusBadge status={check.status} />
              <div className="min-w-0">
                <span className="font-mono text-xs">{check.id}</span>
                {check.detail ? (
                  <p className="break-words text-xs text-muted-foreground">{check.detail}</p>
                ) : null}
                {check.next_action ? (
                  <p className="break-words text-xs text-warning-fg">建议：{check.next_action}</p>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">回执中没有 checks 列表。</p>
      )}
      {effectiveConfig ? (
        <details>
          <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
            生效配置摘要（effective_config_summary）
          </summary>
          <pre className="mt-2 max-h-64 overflow-auto rounded-md bg-secondary p-3 text-xs leading-relaxed">
            {JSON.stringify(effectiveConfig, null, 2)}
          </pre>
        </details>
      ) : null}
      {retrievalSummary ? (
        <details>
          <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
            检索索引摘要（retrieval_index_summary）
          </summary>
          <pre className="mt-2 max-h-64 overflow-auto rounded-md bg-secondary p-3 text-xs leading-relaxed">
            {JSON.stringify(retrievalSummary, null, 2)}
          </pre>
        </details>
      ) : null}
    </PageSectionCard>
  );
}

function BusinessRegressionCard({ entry }: { entry: OfflineReportEntry | null }) {
  const report = entry?.report ?? null;
  const resultLayers = asRecord(report?.result_layers);
  const cases = asArray(report?.cases);
  const chartQc = asRecord(report?.chart_qc_smoke);
  const chartSkills = asArray(chartQc?.skills);
  const age = entry ? formatAge(entry.created_at ?? entry.mtime) : null;
  const stale = entry ? isStale(entry.created_at ?? entry.mtime) : false;
  return (
    <PageSectionCard
      title="业务回归回执"
      description="医保申诉确定性回归与 Chart-QC smoke 附加结果。"
      contentClassName="space-y-4 px-6 py-5"
    >
      {!entry ? (
        <p className="text-sm text-muted-foreground">尚无业务回归回执。</p>
      ) : entry.status !== "ok" ? (
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <EntryStatusBadge entry={entry} />
            <span className="text-sm text-warning-fg">{entry.reason}</span>
          </div>
          <RawJsonDetails entry={entry} />
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <EntryStatusBadge entry={entry} />
            {entry.created_at ? (
              <span className="text-sm text-muted-foreground">生成时间：{localTime(entry.created_at)}</span>
            ) : null}
            {age ? <span className="text-sm text-muted-foreground">（{age}）</span> : null}
            {stale ? <Badge variant="warning">回执已超过 24 小时</Badge> : null}
          </div>

          {resultLayers ? (
            <div className="grid gap-2 sm:grid-cols-3">
              {(["deterministic_fixture", "secure_live_replay", "external_smoke"] as const).map((key) => (
                <div key={key} className="rounded-md border border-border p-3">
                  <div className="text-xs text-muted-foreground">{key}</div>
                  <div className="mt-2">
                    <CheckStatusBadge status={asString(resultLayers[key]) ?? "unknown"} />
                  </div>
                </div>
              ))}
            </div>
          ) : null}

          {cases.length > 0 ? (
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full min-w-[680px] text-sm">
                <thead className="bg-secondary text-left text-xs text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2 font-medium">Case</th>
                    <th className="px-3 py-2 font-medium">状态</th>
                    <th className="px-3 py-2 font-medium">断言</th>
                    <th className="px-3 py-2 font-medium">来源</th>
                  </tr>
                </thead>
                <tbody>
                  {cases.map((item, index) => {
                    const record = asRecord(item) ?? {};
                    const assertions = asArray(record.assertions);
                    const firstAssertion = asRecord(assertions[0]) ?? {};
                    return (
                      <tr key={`${asString(record.case_alias) ?? index}`} className="border-t border-border">
                        <td className="px-3 py-3 align-top font-mono text-xs">
                          {asString(record.case_alias) ?? "(unknown)"}
                        </td>
                        <td className="px-3 py-3 align-top">
                          <CheckStatusBadge status={asString(record.status) ?? "unknown"} />
                        </td>
                        <td className="px-3 py-3 align-top">
                          <div className="font-mono text-xs">
                            {asString(firstAssertion.assertion_id) ?? "(unknown)"}
                          </div>
                          <div className="text-xs text-muted-foreground">
                            {asString(firstAssertion.name) ?? ""}
                          </div>
                        </td>
                        <td className="px-3 py-3 align-top text-xs text-muted-foreground">
                          {asString(record.source_status) ?? ""}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}

          {chartQc ? (
            <div className="rounded-lg border border-border p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium">Chart-QC smoke</span>
                <CheckStatusBadge status={asString(chartQc.status) ?? "unknown"} />
              </div>
              {chartSkills.length > 0 ? (
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  {chartSkills.map((item, index) => {
                    const skill = asRecord(item) ?? {};
                    return (
                      <div key={`${asString(skill.external_skill_id) ?? index}`} className="rounded-md bg-secondary p-3">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-xs">{asString(skill.external_skill_id) ?? "(unknown)"}</span>
                          <CheckStatusBadge status={asString(skill.status) ?? "unknown"} />
                        </div>
                        {asString(skill.failure_category) ? (
                          <div className="mt-1 text-xs text-warning-fg">
                            分类：{asString(skill.failure_category)}
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              ) : null}
            </div>
          ) : null}
          <RawJsonDetails entry={entry} />
        </>
      )}
    </PageSectionCard>
  );
}

function StringList({
  items,
  tone,
}: {
  items: string[];
  tone: "danger" | "info" | "warning";
}) {
  const toneClass =
    tone === "danger"
      ? "text-danger-fg"
      : tone === "warning"
        ? "text-warning-fg"
        : "text-foreground";
  return (
    <ul className={`list-disc space-y-1 pl-5 text-sm ${toneClass}`}>
      {items.map((item, index) => (
        <li key={`${index}-${item.slice(0, 24)}`} className="break-words">
          {item}
        </li>
      ))}
    </ul>
  );
}

export default function OfflineDeliveryStatusPage() {
  const { user } = useAuth();
  const router = useRouter();
  const [data, setData] = useState<OfflineDeliveryStatus | null>(null);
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
      setData(await fetchOfflineDeliveryStatus());
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载离线安装检查失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") {
      void load();
    }
  }, [load, user?.role]);

  if (!user || user.role !== "admin") {
    return null;
  }

  return (
    <>
      <Header fixed>
        <div className="flex items-center gap-3">
          <PackageCheck className="size-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold">离线安装检查</h1>
          <span className="text-sm text-muted-foreground">只读回执看板 · 不自动刷新</span>
        </div>
      </Header>
      <Main>
        <div className="mx-auto w-full max-w-5xl space-y-4">
          <div className="flex items-center justify-end">
            <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
              {loading ? (
                <Loader2 className="size-4 animate-spin" />
              ) : (
                <RefreshCw className="size-4" />
              )}
              重新加载
            </Button>
          </div>

          {loading && !data ? (
            <div className="space-y-4">
              <Skeleton className="h-24 w-full" />
              <Skeleton className="h-48 w-full" />
            </div>
          ) : error ? (
            <div className="flex items-start gap-3 rounded-lg border border-danger-border bg-danger-bg p-4 text-danger-fg">
              <AlertTriangle className="mt-0.5 size-5 shrink-0" />
              <div>
                <p className="font-medium">加载失败</p>
                <p className="text-sm">{error}</p>
              </div>
            </div>
          ) : data ? (
            <>
              <SummaryBanner data={data} />

              {data.summary.empty ? (
                <PageSectionCard
                  title="如何生成回执"
                  description="按顺序在医院侧交付目录执行脚本后，回到本页面手动刷新。"
                  contentClassName="space-y-2 px-6 py-5"
                >
                  <StringList items={data.next_actions} tone="info" />
                </PageSectionCard>
              ) : (
                <>
                  <ManifestCard entry={data.manifest} />

                  <BusinessRegressionCard entry={data.latest_reports.business_regression} />

                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {REPORT_CARD_KINDS.map((kind) => (
                      <ReportCard key={kind} kind={kind} entry={data.latest_reports[kind]} />
                    ))}
                    {data.sync_report_available ? (
                      <ReportCard kind="sync" entry={data.latest_reports.sync} />
                    ) : null}
                  </div>

                  <VerifyDetailCard entry={data.latest_reports.verify} />

                  {data.blockers.length > 0 ? (
                    <PageSectionCard
                      title="阻断项"
                      description="最新各类回执中聚合的 blocker。"
                      contentClassName="px-6 py-5"
                    >
                      <StringList items={data.blockers} tone="danger" />
                    </PageSectionCard>
                  ) : null}

                  {data.next_actions.length > 0 ? (
                    <PageSectionCard
                      title="建议动作"
                      description="来自回执 next_actions 的下一步操作建议。"
                      contentClassName="px-6 py-5"
                    >
                      <div className="flex items-start gap-2">
                        <ListChecks className="mt-1 size-4 shrink-0 text-muted-foreground" />
                        <StringList items={data.next_actions} tone="info" />
                      </div>
                    </PageSectionCard>
                  ) : null}

                  {data.warnings.length > 0 ? (
                    <PageSectionCard
                      title="读取警告"
                      description="状态页读取回执时发现的问题（不影响其它回执展示）。"
                      contentClassName="px-6 py-5"
                    >
                      <StringList items={data.warnings} tone="warning" />
                    </PageSectionCard>
                  ) : null}
                </>
              )}
            </>
          ) : null}
        </div>
      </Main>
    </>
  );
}
