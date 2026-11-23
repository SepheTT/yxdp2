"use client";

import Link from "next/link";
import {checkCompletionLabel, isPartialWritingCompletion} from '@/lib/check-result-completion';
import { Button } from "@/components/ui/button";
import { downloadBlob, wrapWordHtml } from "@/lib/artifact-export";
import { sectionsWordHtml } from "@/components/result-view/AuthorResult";
import { batchResultKind, runAgainHref, prepareRunAgain, exportRunExcel } from "./runResultActions";
import { pairProcessCalls, runDuration } from "./runProcess";
import {serviceInterrupted} from "@/lib/run-interruption";
import { RunControls } from "./RunControls";
import { batchCompletionStatus, type BatchCompletionSummary } from './batchCompletionCopy';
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
  const label = path === '/' ? '首页'
    : path.startsWith('/chat') ? '对话'
    : /^\/(my-skills|skills|agents)(\/|$)/.test(path) ? '能力'
    : path.startsWith('/scheduled-tasks') ? '定时任务'
    : path.startsWith('/patient-records') ? '病历中心'
    : path.startsWith('/skill-studio') ? '创建能力'
    : path.startsWith('/external-apis') ? '向外部系统开放能力'
    : '运行记录';
  return [{ label, href }, { label: '运行详情' }];
}
function RunDetailHeader() {
  const [breadcrumbs, setBreadcrumbs] = useState([{ label: '运行记录', href: '/skill-runs' }, { label: '运行详情' }]);
  useEffect(() => setBreadcrumbs(runBreadcrumbs()), []);
  return <Header fixed breadcrumbs={breadcrumbs} />;
}

export function SkillRunDetailPage({ runId }: SkillRunDetailPageProps): JSX.Element {
  const [now, setNow] = useState(Date.now());
  const [batchOverview, setBatchOverview] = useState<import("react").ReactNode>(null);
  const [batchReady, setBatchReady] = useState(false);
  const [batchSummary, setBatchSummary] = useState<{runId: string; value: BatchCompletionSummary | null} | null>(null);
  const updateBatchSummary = useCallback((value: BatchCompletionSummary | null) => setBatchSummary({runId, value}), [runId]);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const [detail, setDetail] = useState<SkillRunDetail | null>(null);
  const [events, setEvents] = useState<SkillRunProgressEvent[]>([]);
  const [runStages, setRunStages] = useState<Pick<import('@/lib/api').SkillRunProgressResponse, 'packet_progress' | 'business_stages'>>({});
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
      setRunStages({packet_progress: progressResult.packet_progress, business_stages: progressResult.business_stages});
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


  useEffect(() => {
    if (!detail || isTerminalSkillRunStatus(detail.status)) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [detail?.status]);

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

  const batchKind = batchResultKind(detail);
  const active = !isTerminalSkillRunStatus(detail.status);
  const status = batchKind ? batchCompletionStatus(detail.status, batchSummary?.runId === runId ? batchSummary.value : null)
    : getSkillRunStatusMeta(detail.status);
  const completion = detail.result_completion;
  const completionLabel = completion && isPartialWritingCompletion(completion) ? completion.label : checkCompletionLabel(completion);
  const calls = pairProcessCalls(events, detail.status);
  const current = [...calls].reverse().find(c => c.state === 'active');
  const start = detail.started_at || detail.created_at;
  const started = detail.started_at ? Date.parse(detail.started_at) : NaN;
  const ended = detail.ended_at ? Date.parse(detail.ended_at) : NaN;
  const elapsed = active && start ? Math.max(0, now - new Date(start).getTime())
    : detail.duration_ms ?? (Number.isFinite(started) && Number.isFinite(ended) && ended >= started ? ended - started : null);
  const interrupted = serviceInterrupted(String(detail.status),detail.error);
  const href = interrupted ? null : runAgainHref(detail);
  async function excel() {
    if (!detail || exporting) return;
    setExporting(true); setExportError('');
    try { await exportRunExcel(detail.run_id, batchKind); }
    catch { setExportError('导出失败，请核对权限后重试。'); }
    finally { setExporting(false); }
  }
  return <>
    <RunDetailHeader />
    <Main><div className="mx-auto max-w-[1240px]">
      <RunWorkbenchShell overview={batchOverview} title={detail.capability_name || '运行结果'}
        statusLabel={detail.status === 'success' && !batchKind ? completionLabel : status.label}
        statusBadge={detail.status === 'success' && !batchKind && !detail.result_completion?.can_claim_clear ? 'warning' : status.badge}
        objectLabel={detail.object_display_name} versionLabel={!batchKind && detail.capability_version_number ? `第 ${detail.capability_version_number} 版` : null}
        startedLabel={batchKind ? '本轮开始' : '开始时间'}
        startedAt={start ? new Date(start).toLocaleString('zh-CN', {hour12: false}) : null}
        operatorLabel={detail.operator_display_name} durationLabel={runDuration(elapsed)} active={active}
        statusSummary={batchKind ? '正在逐份处理材料' : runStages.packet_progress?.label || runStages.business_stages?.find(stage => stage.state === 'running')?.label || (current ? `正在${current.phase}` : events[events.length-1]?.title) || '正在准备材料'}
        actions={<>
          {(detail.result_view || batchKind) ? <Button variant="outline" disabled={exporting || !!batchKind && !batchReady} onClick={() => void excel()}>导出 Excel</Button> : null}
          {detail.result_view?.kind === 'sections' ? <Button variant="outline" onClick={() => downloadBlob(new Blob(['\ufeff' + wrapWordHtml(sectionsWordHtml(detail.result_view!))], {type: 'application/msword'}), '结果.doc')}>导出 Word</Button> : null}
          {href ? <Button asChild variant="outline"><Link href={href} onClick={event => {
            try { prepareRunAgain(detail); }
            catch { event.preventDefault(); setExportError('无法保存选择清单，请在能力运行页重新选择病历。'); }
          }}>用这份材料再跑一次</Link></Button> : null}
          <RunControls runId={runId} status={detail.status} onRefresh={() => void load(true)} stopOnly={!interrupted} preparationRetry="hide" />
        </>}
        workspace={<><RunControls runId={runId} status={detail.status} onRefresh={() => void load(true)} preparationRetry="only" /><RunResultRenderer detail={detail} headerExports onBatchReadyChange={setBatchReady} onBatchSummaryChange={updateBatchSummary} onBatchOverviewChange={setBatchOverview} onAuthorViewChange={view => setDetail(prev => prev ? {...prev, result_view: view} : prev)} />{exportError ? <p role="alert" className="mt-3 text-sm text-danger-fg">{exportError}</p> : null}</>}
        records={<RunExecutionLog runId={runId} events={events} runStatus={detail.status} durationMs={elapsed} eventCount={eventCount} technicalAccess={technicalAccess} batchParent={!!batchKind} packetProgress={runStages.packet_progress} businessStages={runStages.business_stages} />}
      />
    </div></Main>
  </>;
}
