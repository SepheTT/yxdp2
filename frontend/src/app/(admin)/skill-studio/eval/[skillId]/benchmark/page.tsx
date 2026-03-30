"use client";

import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { EvalBenchmark, fetchBenchmark } from "@/lib/api";
import { ArrowLeft, BarChart3, Loader2, TrendingUp } from "lucide-react";
import {
  buildEvalWorkbenchHref,
  normalizeStudioEditorHref,
  normalizeStudioReturnHref,
} from "@/lib/skill-studio-navigation";

function BenchmarkStatCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success" | "info";
}) {
  return (
    <div
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : tone === "info"
            ? "border-info/30 bg-info/5"
            : "border-border/70 bg-background/80",
      ].join(" ")}
    >
      <div className="text-xs font-medium tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">
        {value}
      </div>
      <div className="mt-1 text-xs leading-relaxed text-muted-foreground">
        {hint}
      </div>
    </div>
  );
}

export default function BenchmarkPage() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const skillId = params.skillId as string;
  const studioReturnHref = normalizeStudioReturnHref(searchParams.get("returnTo"));
  const editorHref = normalizeStudioEditorHref(skillId, searchParams.get("editorHref"));
  const evalWorkbenchHref = buildEvalWorkbenchHref(skillId, studioReturnHref, editorHref);

  const [benchmark, setBenchmark] = useState<EvalBenchmark | null>(null);
  const [loading, setLoading] = useState(true);

  const loadData = useCallback(async () => {
    try {
      const bm = await fetchBenchmark(skillId);
      setBenchmark(bm);
    } catch {
      toast.error("加载 Benchmark 失败");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (loading) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "Skill Studio", href: studioReturnHref },
            { label: "评测工作台", href: evalWorkbenchHref },
            { label: "Benchmark" },
          ]}
        />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <Loader2 className="h-6 w-6 animate-spin" />
        </Main>
      </>
    );
  }

  if (!benchmark || benchmark.trend.length === 0) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "Skill Studio", href: studioReturnHref },
            { label: "评测工作台", href: evalWorkbenchHref },
            { label: "Benchmark" },
          ]}
        />
        <Main className="space-y-6">
          <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(56,189,248,0.12),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="ghost"
                size="icon"
                className="h-9 w-9 rounded-full border border-border/70 bg-background/80"
                onClick={() => router.push(evalWorkbenchHref)}
              >
                <ArrowLeft className="h-4 w-4" />
              </Button>
              <Badge variant="outline" className="bg-background/70">
                Benchmark
              </Badge>
            </div>
            <div className="mt-4 space-y-2">
              <h1 className="text-3xl font-semibold tracking-tight text-foreground">
                评测趋势汇总
              </h1>
              <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                这里展示每次已完成迭代的通过率和耗时趋势。当前还没有完成的评测轮次，所以不会生成趋势图。
              </p>
            </div>
          </section>

          <PageSectionCard
            title="趋势数据"
            description="至少完成一轮评测后，才会出现 throughline 和 case breakdown。"
          >
            <div className="px-6 py-5">
              <EmptyState
                icon={<BarChart3 className="h-10 w-10" />}
                title="暂无已完成的评测数据"
                description="先回到评测工作台运行一次评测；当迭代进入完成状态后，这里会自动汇总趋势。"
                action={
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => router.push(evalWorkbenchHref)}
                  >
                    返回评测工作台
                  </Button>
                }
              />
            </div>
          </PageSectionCard>
        </Main>
      </>
    );
  }

  const trend = benchmark.trend;
  const maxRate = 1;
  const latest = trend[trend.length - 1];
  const bestDelta = trend.reduce((best, item) => {
    const delta =
      item.with_pass_rate != null && item.without_pass_rate != null
        ? item.with_pass_rate - item.without_pass_rate
        : Number.NEGATIVE_INFINITY;
    return delta > best ? delta : best;
  }, Number.NEGATIVE_INFINITY);
  const avgDurationMs =
    trend
      .filter((item) => item.avg_duration_ms != null)
      .reduce((sum, item, _index, arr) => {
        return sum + (item.avg_duration_ms ?? 0) / arr.length;
      }, 0) || 0;

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "Skill Studio", href: studioReturnHref },
          { label: "评测工作台", href: evalWorkbenchHref },
          { label: "Benchmark" },
        ]}
      />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(56,189,248,0.12),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 xl:grid-cols-[1.15fr_0.85fr] xl:items-end">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-9 w-9 rounded-full border border-border/70 bg-background/80"
                  onClick={() => router.push(evalWorkbenchHref)}
                >
                  <ArrowLeft className="h-4 w-4" />
                </Button>
                <Badge variant="outline" className="bg-background/70">
                  Benchmark
                </Badge>
                <Badge variant="secondary" className="bg-background/80">
                  已汇总 {trend.length} 轮
                </Badge>
              </div>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">
                  评测趋势汇总
                </h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  对比 with_skill 与 baseline 的通过率、响应时长和 case 粒度表现，帮助快速判断最近几轮是否真正带来改进。
                </p>
              </div>
            </div>

            <div className="rounded-3xl border border-border/70 bg-background/85 p-4 shadow-sm">
              <div className="space-y-2">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">
                  最新一轮
                </div>
                <div className="text-2xl font-semibold tracking-tight text-foreground">
                  #{latest.iteration_number}
                </div>
                <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                  <Badge variant="secondary" className="bg-background">
                    with_skill {latest.with_pass_rate != null ? `${(latest.with_pass_rate * 100).toFixed(0)}%` : "—"}
                  </Badge>
                  <Badge variant="secondary" className="bg-background">
                    baseline {latest.without_pass_rate != null ? `${(latest.without_pass_rate * 100).toFixed(0)}%` : "—"}
                  </Badge>
                </div>
              </div>
            </div>
          </div>

          <div className="mt-5 grid gap-3 md:grid-cols-3">
            <BenchmarkStatCard
              label="最新通过率"
              value={latest.with_pass_rate != null ? `${(latest.with_pass_rate * 100).toFixed(0)}%` : "—"}
              hint="以最近一次已完成迭代的 with_skill 结果为准。"
              tone="info"
            />
            <BenchmarkStatCard
              label="最佳提升"
              value={Number.isFinite(bestDelta) ? `${bestDelta >= 0 ? "+" : ""}${(bestDelta * 100).toFixed(0)}%` : "—"}
              hint="相对 baseline 的最大通过率增益。"
              tone={bestDelta >= 0 ? "success" : "default"}
            />
            <BenchmarkStatCard
              label="平均耗时"
              value={avgDurationMs > 0 ? `${(avgDurationMs / 1000).toFixed(1)}s` : "—"}
              hint="统计已完成轮次的平均响应时间。"
            />
          </div>
        </section>

        <PageSectionCard
          title="通过率趋势"
          description="对比 with_skill 与 baseline 的通过率变化趋势。"
        >
          <div className="px-6 py-5">
            <TrendChart trend={trend} maxRate={maxRate} />
          </div>
        </PageSectionCard>

        <PageSectionCard
          title="平均响应时间"
          description="按轮次展示平均耗时，方便识别收益和延迟是否同步变化。"
        >
          <div className="grid gap-3 px-6 py-5 sm:grid-cols-2 xl:grid-cols-4">
            {trend.map((t) => (
              <div
                key={t.iteration_number}
                className="rounded-2xl border border-border/70 bg-background/90 px-4 py-4 text-center shadow-sm"
              >
                <div className="text-xs font-medium tracking-wide text-muted-foreground">
                  迭代 #{t.iteration_number}
                </div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">
                  {t.avg_duration_ms != null
                    ? `${(t.avg_duration_ms / 1000).toFixed(1)}s`
                    : "—"}
                </div>
              </div>
            ))}
          </div>
        </PageSectionCard>

        <PageSectionCard
          title="各用例明细"
          description="检查是否存在某些 case 持续掉分，从而定位回归来源。"
        >
          <div className="px-6 py-5">
            {benchmark.case_breakdown.length === 0 ? (
              <EmptyState
                icon={<TrendingUp className="h-10 w-10" />}
                title="暂无 case 级别明细"
                description="当前 benchmark 还没返回按用例拆分的数据。完成更多轮次后再来查看。"
              />
            ) : (
              <div className="overflow-x-auto rounded-2xl border border-border/70">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-muted/20 text-left text-muted-foreground">
                      <th className="py-3 pl-4 pr-4 font-medium">测试用例</th>
                      {trend.map((t) => (
                        <th
                          key={t.iteration_number}
                          className="px-3 py-3 text-center font-medium"
                        >
                          #{t.iteration_number}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {benchmark.case_breakdown.map((cb) => (
                      <tr key={cb.case_id} className="border-t border-border/70">
                        <td className="max-w-[240px] truncate py-3 pl-4 pr-4 font-medium text-foreground">
                          {cb.case_name}
                        </td>
                        {trend.map((t) => {
                          const iterData = cb.iterations.find(
                            (i) => i.iteration_number === t.iteration_number,
                          );
                          const pr = iterData?.pass_rate;
                          return (
                            <td
                              key={t.iteration_number}
                              className={`px-3 py-3 text-center font-mono ${
                                pr != null && pr >= 0.8
                                  ? "text-success-fg"
                                  : pr != null && pr > 0
                                    ? "text-warning-fg"
                                    : pr === 0
                                      ? "text-danger-fg"
                                      : ""
                              }`}
                            >
                              {pr != null ? `${(pr * 100).toFixed(0)}%` : "—"}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}

function TrendChart({
  trend,
  maxRate,
}: {
  trend: EvalBenchmark["trend"];
  maxRate: number;
}) {
  if (trend.length === 0) return null;

  const W = 500;
  const H = 200;
  const PAD = { top: 20, right: 20, bottom: 30, left: 40 };
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;

  const xStep = trend.length > 1 ? plotW / (trend.length - 1) : plotW / 2;

  const toX = (i: number) =>
    PAD.left + (trend.length > 1 ? i * xStep : plotW / 2);
  const toY = (rate: number) =>
    PAD.top + plotH - (rate / maxRate) * plotH;

  const withPoints = trend
    .map((t, i) =>
      t.with_pass_rate != null
        ? { x: toX(i), y: toY(t.with_pass_rate), val: t.with_pass_rate }
        : null
    )
    .filter(Boolean) as { x: number; y: number; val: number }[];

  const withoutPoints = trend
    .map((t, i) =>
      t.without_pass_rate != null
        ? { x: toX(i), y: toY(t.without_pass_rate), val: t.without_pass_rate }
        : null
    )
    .filter(Boolean) as { x: number; y: number; val: number }[];

  const makePath = (points: { x: number; y: number }[]) =>
    points.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full max-w-xl">
      {/* Y-axis labels */}
      {[0, 0.25, 0.5, 0.75, 1].map((v) => (
        <g key={v}>
          <line
            x1={PAD.left}
            y1={toY(v)}
            x2={W - PAD.right}
            y2={toY(v)}
            stroke="var(--border)"
            strokeDasharray={v === 0 ? undefined : "4"}
          />
          <text
            x={PAD.left - 5}
            y={toY(v) + 4}
            textAnchor="end"
            className="text-[10px] fill-muted-foreground"
          >
            {(v * 100).toFixed(0)}%
          </text>
        </g>
      ))}

      {/* X-axis labels */}
      {trend.map((t, i) => (
        <text
          key={i}
          x={toX(i)}
          y={H - 8}
          textAnchor="middle"
          className="text-[10px] fill-muted-foreground"
        >
          #{t.iteration_number}
        </text>
      ))}

      {/* With-skill line */}
      {withPoints.length > 1 && (
        <path d={makePath(withPoints)} fill="none" stroke="var(--info)" strokeWidth={2} />
      )}
      {withPoints.map((p, i) => (
        <circle key={`w-${i}`} cx={p.x} cy={p.y} r={4} fill="var(--info)" />
      ))}

      {/* Without-skill line */}
      {withoutPoints.length > 1 && (
        <path
          d={makePath(withoutPoints)}
          fill="none"
          stroke="var(--muted-foreground)"
          strokeWidth={2}
          strokeDasharray="4"
        />
      )}
      {withoutPoints.map((p, i) => (
        <circle key={`wo-${i}`} cx={p.x} cy={p.y} r={4} fill="var(--muted-foreground)" />
      ))}

      {/* Legend */}
      <circle cx={W - 140} cy={12} r={4} fill="var(--info)" />
      <text x={W - 132} y={16} className="text-[10px] fill-foreground">
        with_skill
      </text>
      <circle cx={W - 70} cy={12} r={4} fill="var(--muted-foreground)" />
      <text x={W - 62} y={16} className="text-[10px] fill-foreground">
        baseline
      </text>
    </svg>
  );
}
