"use client";

import { RunControls } from "./RunControls";
import { normalizeRunReturnHref } from "@/lib/skill-studio-navigation";

import { useCallback, useEffect, useState } from "react";
import {
  type SkillRunDetail,
  type SkillRunProgressEvent,
  getUnifiedSkillRunDetail,
  getUnifiedSkillRunProgress,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { RunExecutionLog } from "@/components/skill-run/RunExecutionLog";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { RunWorkbenchShell } from "@/components/skill-run/RunWorkbenchShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getSkillRunStatusMeta,
  isTerminalSkillRunStatus,
} from "@/components/skill-run/skillRunStatus";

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
  const statusSummary = detail.result_completion?.label || (detail.error
    ? "本次运行未完成"
    : isTerminalSkillRunStatus(detail.status)
      ? "结果已生成"
      : "正在处理，请稍候");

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
    const shouldPoll =
      detail &&
      !isTerminalSkillRunStatus(detail.status) &&
      detail.runner_scope === "general";
    if (!shouldPoll) {
      return;
    }
    const timer = window.setInterval(() => {
      void load(true);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [detail, load]);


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
