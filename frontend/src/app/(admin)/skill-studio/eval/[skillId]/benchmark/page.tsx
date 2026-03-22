"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EvalBenchmark, fetchBenchmark } from "@/lib/api";
import { ArrowLeft, Loader2 } from "lucide-react";

export default function BenchmarkPage() {
  const params = useParams();
  const router = useRouter();
  const skillId = params.skillId as string;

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
      <div className="flex items-center justify-center h-64">
        <Loader2 className="h-6 w-6 animate-spin" />
      </div>
    );
  }

  if (!benchmark || benchmark.trend.length === 0) {
    return (
      <div className="max-w-5xl mx-auto px-6 py-6 space-y-4">
        <div className="flex items-center gap-3">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => router.push(`/skill-studio/eval/${skillId}`)}
          >
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <h1 className="text-xl font-semibold">Benchmark</h1>
        </div>
        <p className="text-center text-muted-foreground py-8">
          暂无已完成的评测数据
        </p>
      </div>
    );
  }

  const trend = benchmark.trend;
  const maxRate = 1;

  return (
    <div className="flex flex-col h-full max-w-5xl mx-auto px-6 py-6 space-y-6 overflow-y-auto">
      {/* Header */}
      <div className="flex items-center gap-3">
        <Button
          variant="ghost"
          size="icon"
          onClick={() => router.push(`/skill-studio/eval/${skillId}`)}
        >
          <ArrowLeft className="h-4 w-4" />
        </Button>
        <h1 className="text-xl font-semibold">Benchmark 汇总</h1>
      </div>

      {/* Pass Rate Trend Chart (SVG) */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">
            通过率趋势 (with_skill vs baseline)
          </CardTitle>
        </CardHeader>
        <CardContent>
          <TrendChart trend={trend} maxRate={maxRate} />
        </CardContent>
      </Card>

      {/* Duration Trend */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">平均响应时间</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-4 text-sm">
            {trend.map((t) => (
              <div key={t.iteration_number} className="text-center">
                <div className="text-lg font-mono">
                  {t.avg_duration_ms != null
                    ? `${(t.avg_duration_ms / 1000).toFixed(1)}s`
                    : "—"}
                </div>
                <div className="text-xs text-muted-foreground">
                  #{t.iteration_number}
                </div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* Per-case Breakdown */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">各用例明细</CardTitle>
        </CardHeader>
        <CardContent>
          {benchmark.case_breakdown.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              无数据
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b">
                    <th className="text-left py-2 pr-4 font-medium">测试用例</th>
                    {trend.map((t) => (
                      <th
                        key={t.iteration_number}
                        className="text-center py-2 px-3 font-medium"
                      >
                        #{t.iteration_number}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {benchmark.case_breakdown.map((cb) => (
                    <tr key={cb.case_id} className="border-b last:border-0">
                      <td className="py-2 pr-4 truncate max-w-[200px]">
                        {cb.case_name}
                      </td>
                      {trend.map((t) => {
                        const iterData = cb.iterations.find(
                          (i) => i.iteration_number === t.iteration_number
                        );
                        const pr = iterData?.pass_rate;
                        return (
                          <td
                            key={t.iteration_number}
                            className={`text-center py-2 px-3 font-mono ${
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
        </CardContent>
      </Card>
    </div>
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
