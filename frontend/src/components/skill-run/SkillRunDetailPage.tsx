"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCcw } from "lucide-react";
import {
  type SkillRunDetail,
  type SkillRunEvent,
  getUnifiedSkillRunDetail,
  getUnifiedSkillRunEvents,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { RunReportTableBatch } from "@/components/RunReportTableBatch";
import { DebugInfoPanel } from "@/components/shared/DebugInfoPanel";
import { StructuredResultPreview } from "@/components/shared/StructuredResultPreview";
import { ReviewDetailPageView } from "@/components/review-detail/ReviewDetailPageView";
import { PlatformContextSection } from "@/components/review-detail/PlatformContextSection";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { ChartQc0603ResultPanel } from "@/components/skill-run/ChartQc0603ResultPanel";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getSkillRunEventStatusMeta,
  getSkillRunStatusMeta,
  isTerminalSkillRunStatus,
} from "@/components/skill-run/skillRunStatus";
import {
  getGeneralRunArtifacts,
  getSkillRunAnalysisResult,
  getSkillRunReportCapabilities,
  getSkillRunTableBatchReport,
  recordValue,
} from "@/components/skill-run/skillRunReportShell";

type SkillRunDetailPageProps = {
  runId: string;
};

const DEFAULT_BREADCRUMBS = [{ label: "我的技能", href: "/my-skills" }, { label: "运行详情" }];

function formatDateTime(value?: string | null): string {
  if (!value) {
    return "-";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString("zh-CN", { hour12: false });
}

function formatDuration(ms?: number | null): string {
  if (ms == null) {
    return "-";
  }
  if (ms < 1000) {
    return `${ms}ms`;
  }
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) {
    return `${seconds}秒`;
  }
  const minutes = Math.floor(seconds / 60);
  return `${minutes}分${seconds % 60}秒`;
}

function chartQc0603Result(detail: SkillRunDetail | null): Record<string, unknown> | null {
  const analysis = detail?.analysis_result;
  if (!analysis || typeof analysis !== "object" || Array.isArray(analysis)) {
    return null;
  }
  const result = (analysis as Record<string, unknown>).chart_qc_0603_result;
  if (!result || typeof result !== "object" || Array.isArray(result)) {
    return null;
  }
  return result as Record<string, unknown>;
}

function ChartQc0603SkillRunDetailView({
  detail,
  events,
  refreshing,
  onRefresh,
}: {
  detail: SkillRunDetail;
  events: SkillRunEvent[];
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const result = chartQc0603Result(detail);
  const statusMeta = getSkillRunStatusMeta(detail.status);
  const runInfoItems = [
    { label: "Run ID", value: detail.run_id, copyable: true },
    { label: "Primary Skill ID", value: detail.primary_skill_id, copyable: true },
    { label: "结果 schema", value: detail.result_schema_version },
    { label: "运行类型", value: detail.runner_scope },
    { label: "创建时间", value: formatDateTime(detail.created_at) },
    { label: "耗时", value: formatDuration(detail.duration_ms) },
  ];

  return (
    <>
      <Header fixed breadcrumbs={DEFAULT_BREADCRUMBS} />
      <Main>
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <Card>
            <CardHeader className="pb-4">
              <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="info">病历质控0603</Badge>
                    <Badge variant={statusMeta.badge}>{statusMeta.label}</Badge>
                  </div>
                  <div>
                    <CardTitle className="text-2xl">病历质控0603运行详情</CardTitle>
                    <p className="mt-1 text-sm text-muted-foreground">
                      当前结果来自 0603 独立链路，未使用 0519 的 insufficient 投影。
                    </p>
                  </div>
                </div>
                <Button variant="outline" onClick={onRefresh} disabled={refreshing}>
                  <RefreshCcw className="mr-2 h-4 w-4" />
                  {refreshing ? "刷新中…" : "刷新"}
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-6">
              {detail.error ? (
                <Alert variant="destructive">
                  <AlertDescription>{detail.error}</AlertDescription>
                </Alert>
              ) : null}
              {result ? <ChartQc0603ResultPanel result={result} /> : <StructuredResultPreview value={detail.analysis_result} label="分析结果" />}
              <DebugInfoPanel title="运行信息" items={runInfoItems} />
              {events.length > 0 ? (
                <div className="space-y-3">
                  <div className="text-sm font-medium">运行事件</div>
                  <div className="space-y-2">
                    {events.map((event) => {
                      const eventStatusMeta = getSkillRunEventStatusMeta(event.status);
                      return (
                        <div key={event.event_id} className="rounded-[8px] border border-border-faint bg-secondary px-4 py-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={eventStatusMeta.badge}>{eventStatusMeta.label}</Badge>
                            <span className="text-sm font-medium">{event.label || event.event_type}</span>
                          </div>
                          {event.detail ? <p className="mt-2 text-sm text-muted-foreground">{event.detail}</p> : null}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}

function GeneralSkillRunDetailView({
  detail,
  events,
  refreshing,
  onRefresh,
}: {
  detail: SkillRunDetail;
  events: SkillRunEvent[];
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const analysisResult = getSkillRunAnalysisResult(detail);
  const output = analysisResult.output;
  const artifacts = getGeneralRunArtifacts(detail);
  const tableBatchReport = getSkillRunTableBatchReport(detail);
  const reportCapabilities = getSkillRunReportCapabilities(detail);
  const warnings = Array.isArray(analysisResult.warnings)
    ? analysisResult.warnings.map((item) => String(item))
    : [];
  const traceSummary = detail.trace && typeof detail.trace === "object" ? recordValue(detail.trace) : null;
  const statusMeta = getSkillRunStatusMeta(detail.status);
  const hasStructuredOutput = output !== undefined && typeof output !== "string";
  const runInfoItems = [
    { label: "Run ID", value: detail.run_id, copyable: true },
    { label: "Primary Skill ID", value: detail.primary_skill_id, copyable: true },
    { label: "技能范围", value: detail.skill_scope },
    { label: "能力类型", value: detail.capability_type },
    { label: "运行类型", value: detail.runner_scope },
    { label: "结果 schema", value: detail.result_schema_version },
    { label: "病例快照版本", value: detail.case_snapshot_version },
    { label: "Trace version", value: detail.trace_version },
  ];
  const rawInfoItems = [
    { label: "analysis_result", value: detail.analysis_result },
    { label: "derived_views", value: detail.derived_views },
    { label: "trace", value: detail.trace },
    { label: "workflow_trace", value: detail.workflow_trace },
  ];

  return (
    <>
      <Header fixed breadcrumbs={DEFAULT_BREADCRUMBS} />
      <Main>
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <Card>
            <CardHeader className="pb-4">
              <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="info">通用运行</Badge>
                    <Badge variant={statusMeta.badge}>{statusMeta.label}</Badge>
                  </div>
                  <div>
                    <CardTitle className="text-2xl">技能运行详情</CardTitle>
                    <p className="mt-1 text-sm text-muted-foreground">
                      查看本次运行的结果、产出文件、执行轨迹与运行事件。
                    </p>
                  </div>
                </div>

                <Button variant="outline" onClick={onRefresh} disabled={refreshing}>
                  <RefreshCcw className="mr-2 h-4 w-4" />
                  {refreshing ? "刷新中…" : "刷新"}
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-6">
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">运行类型</div>
                  <div className="mt-2 text-foreground">
                    {detail.runner_scope === "case" ? "病例工作流" : "通用运行"}
                  </div>
                </div>
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">创建时间</div>
                  <div className="mt-2 text-foreground">{formatDateTime(detail.created_at)}</div>
                </div>
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">结束时间</div>
                  <div className="mt-2 text-foreground">{formatDateTime(detail.ended_at)}</div>
                </div>
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">耗时</div>
                  <div className="mt-2 text-foreground">{formatDuration(detail.duration_ms)}</div>
                </div>
              </div>

              {detail.error ? (
                <Alert variant="destructive">
                  <AlertDescription>
                    {detail.error_stage ? `错误阶段：${detail.error_stage}。` : null}
                    {detail.error}
                  </AlertDescription>
                </Alert>
              ) : null}

              {warnings.length > 0 ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">运行警告</div>
                  <div className="space-y-2">
                    {warnings.map((warning, index) => (
                      <Alert key={`general-warning-${index}`}>
                        <AlertDescription>{warning}</AlertDescription>
                      </Alert>
                    ))}
                  </div>
                </div>
              ) : null}

              {reportCapabilities.canShowTableBatchReport ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">表格批量报告</div>
                  <RunReportTableBatch report={tableBatchReport} runId={detail.run_id} />
                </div>
              ) : null}

              {artifacts.length > 0 ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">产出文件</div>
                  <div className="space-y-2">
                    {artifacts.map((artifact, index) => (
                      <div
                        key={`artifact-${index}`}
                        className="rounded-2xl border border-border-faint bg-secondary px-4 py-3 text-sm"
                      >
                        <div className="font-medium text-foreground">
                          {String(artifact.name || artifact.filename || `产物 ${index + 1}`)}
                        </div>
                        <div className="mt-1 text-xs text-muted-foreground">
                          {artifact.path ? String(artifact.path) : "无文件路径"}
                          {typeof artifact.size_bytes === "number"
                            ? ` · ${(Number(artifact.size_bytes) / 1024).toFixed(1)} KB`
                            : ""}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              {output !== undefined ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">输出结果</div>
                  {hasStructuredOutput ? (
                    <StructuredResultPreview value={output} />
                  ) : (
                    <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-xs leading-6 text-muted-foreground">
                      {output}
                    </pre>
                  )}
                </div>
              ) : detail.analysis_result ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">分析结果</div>
                  <StructuredResultPreview value={detail.analysis_result} label="分析结果" />
                </div>
              ) : null}

              {detail.platform_context ? <PlatformContextSection context={detail.platform_context} /> : null}

              {detail.workflow_trace && detail.workflow_trace.length > 0 ? (
                <WorkflowTracePanel trace={detail.workflow_trace} mode="detail" defaultOpen={false} />
              ) : null}

              {traceSummary && traceSummary.total_llm_calls != null ? (
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="font-medium text-foreground">执行轨迹摘要</div>
                  <p className="mt-2 text-muted-foreground">
                    {String(traceSummary.total_llm_calls)} 次 LLM 调用，
                    {Array.isArray(traceSummary.steps) ? traceSummary.steps.length : 0} 步执行。
                  </p>
                </div>
              ) : null}

              <DebugInfoPanel title="运行信息" items={runInfoItems} />
              <DebugInfoPanel
                title="原始数据"
                description="结构化结果、轨迹和调试数据默认收起，需要核查时再展开。"
                rawItems={rawInfoItems}
              />

              <div className="space-y-3">
                <div className="flex items-center justify-between gap-3">
                  <div className="text-sm font-medium">运行事件</div>
                  <span className="text-xs text-muted-foreground">{events.length} 条</span>
                </div>
                {events.length > 0 ? (
                  <div className="space-y-3">
                    {events.map((event) => {
                      const eventStatusMeta = getSkillRunEventStatusMeta(event.status);
                      return (
                      <div
                        key={event.event_id}
                        className="rounded-2xl border border-border-faint bg-secondary px-4 py-3"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant={eventStatusMeta.badge}>
                            {eventStatusMeta.label}
                          </Badge>
                          <span className="text-sm font-medium">{event.label || event.event_type}</span>
                          <span className="text-xs text-muted-foreground">#{event.seq}</span>
                        </div>
                        {event.detail ? (
                          <p className="mt-2 text-sm leading-6 text-muted-foreground">{event.detail}</p>
                        ) : null}
                        {event.created_at ? (
                          <p className="mt-2 text-xs text-muted-foreground">{formatDateTime(event.created_at)}</p>
                        ) : null}
                      </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="rounded-2xl border border-dashed border-border-faint px-4 py-6 text-sm text-muted-foreground">
                    暂无运行事件。
                  </div>
                )}
              </div>
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}

export function SkillRunDetailPage({ runId }: SkillRunDetailPageProps): JSX.Element {
  const [detail, setDetail] = useState<SkillRunDetail | null>(null);
  const [events, setEvents] = useState<SkillRunEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (silent = false) => {
    if (silent) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const [detailResult, eventResult] = await Promise.all([
        getUnifiedSkillRunDetail(runId),
        getUnifiedSkillRunEvents(runId),
      ]);
      setDetail(detailResult);
      setEvents(eventResult.items || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载运行详情失败");
    } finally {
      if (silent) {
        setRefreshing(false);
      } else {
        setLoading(false);
      }
    }
  }, [runId]);

  useEffect(() => {
    void load(false);
  }, [load]);

  useEffect(() => {
    const shouldPoll =
      detail &&
      !isTerminalSkillRunStatus(detail.status) &&
      (detail.runner_scope === "general" || (detail.runner_scope === "case" && chartQc0603Result(detail)));
    if (!shouldPoll) {
      return;
    }
    const timer = window.setInterval(() => {
      void load(true);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [detail, load]);

  const caseRetryHref = useCallback((nextRunId: string) => `/skill-runs/${nextRunId}`, []);
  const caseBreadcrumbs = useMemo(() => DEFAULT_BREADCRUMBS, []);

  if (loading) {
    return (
      <>
        <Header fixed breadcrumbs={DEFAULT_BREADCRUMBS} />
        <Main>
          <div className="space-y-4">
            <Skeleton className="h-28 w-full rounded-[12px]" />
            <Skeleton className="h-[720px] w-full rounded-[12px]" />
          </div>
        </Main>
      </>
    );
  }

  if (error || !detail) {
    return (
      <>
        <Header fixed breadcrumbs={DEFAULT_BREADCRUMBS} />
        <Main>
          <Alert variant="destructive">
            <AlertDescription>{error || "运行详情加载失败"}</AlertDescription>
          </Alert>
        </Main>
      </>
    );
  }

  const chartQc0603 = chartQc0603Result(detail);
  if (detail.runner_scope === "case" && chartQc0603) {
    return (
      <ChartQc0603SkillRunDetailView
        detail={detail}
        events={events}
        refreshing={refreshing}
        onRefresh={() => {
          void load(true);
        }}
      />
    );
  }

  if (detail.runner_scope === "case") {
    return (
      <ReviewDetailPageView
        runId={runId}
        breadcrumbs={caseBreadcrumbs}
        buildRetryHref={caseRetryHref}
      />
    );
  }

  return (
    <GeneralSkillRunDetailView
      detail={detail}
      events={events}
      refreshing={refreshing}
      onRefresh={() => {
        void load(true);
      }}
    />
  );
}
