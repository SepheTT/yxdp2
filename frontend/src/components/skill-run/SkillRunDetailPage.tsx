"use client";

import { RunControls } from "./RunControls";
import { normalizeRunReturnHref, skillRunDetailHref } from "@/lib/skill-studio-navigation";
import { RunWarningContent } from "./RunWarningContent";
import { patientRecordReportText } from "@/lib/patient-record-report";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Database, FileText, Layers, RefreshCcw } from "lucide-react";
import {
  type CaseProcessingPagesResponse,
  type ChartQc0603RecognitionDetail,
  type SkillRunDetail,
  type SkillRunProgressEvent,
  getCaseProcessingPages,
  getChartQc0603RecognitionDetail,
  getUnifiedSkillRunDetail,
  getUnifiedSkillRunProgress,
  getFeatureFlagsResult,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { DebugInfoPanel } from "@/components/shared/DebugInfoPanel";
import { StructuredResultPreview } from "@/components/shared/StructuredResultPreview";
import { PlatformContextSection } from "@/components/review-detail/PlatformContextSection";
import { AnswerSourcesWithPreview } from "@/components/knowledge-sources/AnswerSourcesWithPreview";
import { skillRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { ChartQc0603ResultPanel } from "@/components/skill-run/ChartQc0603ResultPanel";
import { RunExecutionLog } from "@/components/skill-run/RunExecutionLog";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { RunArtifactDownload } from "./RunArtifactDownload";
import { RunWorkbenchShell } from "@/components/skill-run/RunWorkbenchShell";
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

function runBreadcrumbs() {
  const query = typeof window === 'undefined' ? new URLSearchParams() : new URLSearchParams(window.location.search);
  const href = normalizeRunReturnHref(query.get('returnTo') || query.get('return_to'));
  const path = href.split('?')[0];
  const label = path.startsWith('/my-skills') ? '我的能力' : path.startsWith('/chat') ? '任务' : path.startsWith('/scheduled-tasks') ? '定时任务' : path.startsWith('/patient-records') ? '病历中心' : path.startsWith('/skill-studio') ? '创建能力' : path.startsWith('/skills') ? '能力' : '运行记录';
  return [{ label, href }, { label: '运行详情' }];
}
function RunDetailHeader() {
  const [breadcrumbs, setBreadcrumbs] = useState([{ label: '运行记录', href: '/skill-runs' }, { label: '运行详情' }]);
  useEffect(() => setBreadcrumbs(runBreadcrumbs()), []);
  return <Header fixed breadcrumbs={breadcrumbs} />;
}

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

function runtimePathFileName(path: string): string {
  const cleaned = path.split(/[?#]/)[0]?.replace(/\/+$/, "") || "";
  return cleaned.split("/").filter(Boolean).pop() || "结果文件";
}

function userFacingRuntimeText(value: string): string {
  return value.replace(/\/(?:output|work)\/[^\s"'`<>()（）[\]【】{}，。；;：]+/g, (path) => {
    return `生成文件：${runtimePathFileName(path)}`;
  });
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

type RecognitionTab = "ocr" | "normalization" | "documents" | "facts";



function GeneralSkillRunDetailView({
  controls,
  detail,
  events,
  refreshing,
  onRefresh,
}: {
  controls: React.ReactNode;
  detail: SkillRunDetail;
  events: SkillRunProgressEvent[];
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const analysisResult = getSkillRunAnalysisResult(detail);
  const output = analysisResult.output;
  const artifacts = getGeneralRunArtifacts(detail);
  const tableBatchReport = getSkillRunTableBatchReport(detail);
  const reportCapabilities = getSkillRunReportCapabilities(detail);
  const warnings = Array.isArray(analysisResult.warnings)
    ? analysisResult.warnings
    : [];
  const traceSummary = detail.trace && typeof detail.trace === "object" ? recordValue(detail.trace) : null;
  const baseStatusMeta = { ...getSkillRunStatusMeta(detail.status), ...(detail.status === "success" ? {label:"结果已保存"} : {}) };
  const statusMeta = detail.error_stage === "provider_quota_exhausted" ? { ...baseStatusMeta, label: "已暂停" } : baseStatusMeta;
  const hasStructuredOutput = output !== undefined && typeof output !== "string";
  const runInfoItems = [
    { label: "运行编号", value: detail.run_id, copyable: true },
    { label: "能力 ID", value: detail.primary_skill_id, copyable: true },
    { label: "能力范围", value: detail.skill_scope },
    { label: "能力类型", value: detail.capability_type },
    { label: "运行类型", value: detail.runner_scope },
    { label: "结果 schema", value: detail.result_schema_version },
    { label: "病例快照版本", value: detail.case_snapshot_version },
    { label: "轨迹版本", value: detail.trace_version },
  ];
  const rawInfoItems = [
    { label: "analysis_result", value: detail.analysis_result },
    { label: "derived_views", value: detail.derived_views },
    { label: "trace", value: detail.trace },
    { label: "workflow_trace", value: detail.workflow_trace },
  ];

  return (
    <>
      <RunDetailHeader />
      <Main>
        {controls}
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
                    <CardTitle className="text-2xl">能力运行详情</CardTitle>
                    <p className="mt-1 text-sm text-muted-foreground">
                      查看本次运行的结果、产出文件和处理过程。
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
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">运行类型</div>
                  <div className="mt-2 text-foreground">
                    {detail.runner_scope === "case" ? "病例工作流" : "通用运行"}
                  </div>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">创建时间</div>
                  <div className="mt-2 text-foreground">{formatDateTime(detail.created_at)}</div>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">结束时间</div>
                  <div className="mt-2 text-foreground">{formatDateTime(detail.ended_at)}</div>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">耗时</div>
                  <div className="mt-2 text-foreground">{formatDuration(detail.duration_ms)}</div>
                </div>
              </div>

              {detail.error ? (
                <Alert variant="destructive">
                  <AlertDescription>
                    {detail.error_stage === "provider_quota_exhausted" ? "模型账号额度不足，已暂停，充值后可继续" : <>{detail.error_stage ? `错误阶段：${detail.error_stage}。` : null}{detail.error}</>}
                  </AlertDescription>
                </Alert>
              ) : null}

              {warnings.length > 0 ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">运行警告</div>
                  <div className="space-y-2">
                    {warnings.map((warning, index) => (
                      <Alert key={`general-warning-${index}`}>
                        <AlertDescription><RunWarningContent warning={warning} /></AlertDescription>
                      </Alert>
                    ))}
                  </div>
                </div>
              ) : null}



              {artifacts.length > 0 ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">产出文件</div>
                  <div className="space-y-2">
                    {artifacts.map((artifact, index) => (
                      <div
                        key={`artifact-${index}`}
                        className="rounded-2xl border border-faint bg-secondary px-4 py-3 text-sm"
                      >
                        <div className="font-medium text-foreground">
                          {String(artifact.name || artifact.filename || `产物 ${index + 1}`)}
                        </div>
                        <div className="mt-1 text-xs text-muted-foreground">
                          文件已生成
                          {typeof artifact.size_bytes === "number"
                            ? ` · ${(Number(artifact.size_bytes) / 1024).toFixed(1)} KB`
                            : ""}
                        </div>
                        <RunArtifactDownload runId={detail.run_id} artifact={artifact} />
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
                    <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap rounded-2xl border border-faint bg-secondary px-4 py-4 text-xs leading-6 text-muted-foreground">
                      {patientRecordReportText(userFacingRuntimeText(output))}
                    </pre>
                  )}
                  <AnswerSourcesWithPreview
                    grounding={detail.knowledge_grounding}
                    owner={skillRunKnowledgeSourceOwner(detail.run_id)}
                  />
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
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="font-medium text-foreground">处理过程概览</div>
                  <p className="mt-2 text-muted-foreground">
                    系统记录了 {Array.isArray(traceSummary.steps) ? traceSummary.steps.length : 0} 个处理步骤。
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
                        className="rounded-2xl border border-faint bg-secondary px-4 py-3"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant={eventStatusMeta.badge}>
                            {eventStatusMeta.label}
                          </Badge>
                          <span className="text-sm font-medium">{event.title}</span>
                        </div>
                        {event.summary ? (
                          <p className="mt-2 text-sm leading-6 text-muted-foreground">{event.summary}</p>
                        ) : null}
                        {event.created_at ? (
                          <p className="mt-2 text-xs text-muted-foreground">{formatDateTime(event.created_at)}</p>
                        ) : null}
                      </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="rounded-2xl border border-dashed border-faint px-4 py-6 text-sm text-muted-foreground">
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

function GeneralRunWorkbenchView({
  controls,
  detail,
  events,
  refreshing,
  onRefresh,
  technicalAccess,
  eventCount,
}: {
  controls: React.ReactNode;
  detail: SkillRunDetail;
  events: SkillRunProgressEvent[];
  refreshing: boolean;
  onRefresh: () => void;
  technicalAccess: boolean;
  eventCount: number;
}) {
  const baseStatusMeta = { ...getSkillRunStatusMeta(detail.status), ...(detail.status === "success" ? {label:"结果已保存"} : {}) };
  const statusMeta = detail.error_stage === "provider_quota_exhausted" ? { ...baseStatusMeta, label: "已暂停" } : baseStatusMeta;
  const capabilityType = String(detail.capability_type || "").toLowerCase();
  const isWorkflow = detail.ability_kind === "workflow" || capabilityType.includes("workflow") || capabilityType.includes("flow");
  const statusSummary = detail.error
    ? "本次运行未完成"
    : isTerminalSkillRunStatus(detail.status)
      ? "结果已生成"
      : "正在处理，请稍候";

  return (
    <>
      <RunDetailHeader />
      <Main>
        {controls}
        <div className="mx-auto max-w-[1180px]">
          <RunWorkbenchShell
            title={isWorkflow ? "工作流运行" : "能力运行"}
            description={isWorkflow
              ? "工作流可以独立接收输入、执行处理并产出结果。"
              : "查看本次运行的输入处理结果与可解释执行记录。"}
            abilityLabel={isWorkflow ? "工作流" : "Skill"}
            statusLabel={statusMeta.label}
            statusBadge={statusMeta.badge}
            statusSummary={statusSummary}
            runId={detail.run_id}
            durationLabel={formatDuration(detail.duration_ms)}
            onRefresh={onRefresh}
            refreshing={refreshing}
            workspace={<RunResultRenderer detail={detail} />}
            records={(
              <RunExecutionLog
                runId={detail.run_id}
                events={events}
                runStatus={detail.status}
                eventCount={eventCount}
                technicalAccess={technicalAccess}
              />
            )}
          />
        </div>
      </Main>
    </>
  );
}

export function SkillRunDetailPage({ runId }: SkillRunDetailPageProps): JSX.Element {
  const [detail, setDetail] = useState<SkillRunDetail | null>(null);
  const [events, setEvents] = useState<SkillRunProgressEvent[]>([]);
  const [eventCount, setEventCount] = useState(0);
  const [technicalAccess, setTechnicalAccess] = useState(false);
  const [executionViewEnabled, setExecutionViewEnabled] = useState(false);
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
      const [detailResult, progressResult] = await Promise.all([
        getUnifiedSkillRunDetail(runId),
        getUnifiedSkillRunProgress(runId),
      ]);
      setDetail(detailResult);
      setEvents(progressResult.events || []);
      setEventCount(progressResult.event_count || 0);
      setTechnicalAccess(Boolean(progressResult.technical_access));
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
    let cancelled = false;
    void getFeatureFlagsResult().then((result) => {
      if (!cancelled) setExecutionViewEnabled(Boolean(result.flags.execution_view_v1));
    });
    return () => {
      cancelled = true;
    };
  }, []);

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

  const caseRetryHref = useCallback((nextRunId: string) => skillRunDetailHref(nextRunId, new URLSearchParams(window.location.search).get("returnTo") || new URLSearchParams(window.location.search).get("return_to") || "/skill-runs"), []);
  const caseBreadcrumbs = useMemo(() => runBreadcrumbs(), []);

  if (loading) {
    return (
      <>
        <RunDetailHeader />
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
        <RunDetailHeader />
        <Main>
          <Alert variant="destructive">
            <AlertDescription>{error || "运行详情加载失败"}</AlertDescription>
          </Alert>
        </Main>
      </>
    );
  }

  const controls = <RunControls runId={runId} status={detail.status} onRefresh={() => void load(true)} />;




  const analysis = getSkillRunAnalysisResult(detail);
  const tableReview = (analysis.table_review_summary as Record<string, unknown> | undefined)?.kind === 'user_table_review/v1';
  const batchCheck = (analysis.batch_check_summary as Record<string, unknown> | undefined)?.kind === 'encounter_batch_summary_v1';
  // Dedicated summaries are required result views even when the execution UI is disabled.
  if (executionViewEnabled || tableReview || batchCheck) {
    return (
      <GeneralRunWorkbenchView
        controls={controls}
        detail={detail}
        events={events}
        refreshing={refreshing}
        technicalAccess={technicalAccess}
        eventCount={eventCount}
        onRefresh={() => {
          void load(true);
        }}
      />
    );
  }

  return (
    <GeneralSkillRunDetailView
        controls={controls}
      detail={detail}
      events={events}
      refreshing={refreshing}
      onRefresh={() => {
        void load(true);
      }}
    />
  );
}
