"use client";

import Link from "next/link";
import {isPartialWritingCompletion} from '@/lib/check-result-completion';
import { Button } from "@/components/ui/button";
import { exportSectionsWord } from "@/components/result-view/AuthorResult";
import { downloadBlob } from "@/lib/artifact-export";
import { batchResultKind, runAgainHref, prepareRunAgain, exportRunExcel } from "./runResultActions";
import { pairProcessCalls, runDuration } from "./runProcess";
import {serviceInterrupted} from "@/lib/run-interruption";
import { RunControls } from "./RunControls";
import { batchProcessProgress, type BatchCompletionSummary } from './batchCompletionCopy';
import { additionalCheckNote, getRunResultStatus, getRunResultStatusKey } from "@/lib/run-result-status";
import { getSkillRunDetailTitle } from "@/lib/skill-run-display";
import { formatVersionDisplay } from "@/lib/version-label";
import { PageHeader } from "@/components/shared/PageHeader";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { normalizeRunReturnHref } from "@/lib/skill-studio-navigation";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiRequestError,
  downloadTableReview,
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
import { usageText } from "@/lib/model-usage";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { isTerminalSkillRunStatus } from "@/components/skill-run/skillRunStatus";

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
  return [{ label, href }];
}

export function SkillRunDetailPage({ runId }: SkillRunDetailPageProps): JSX.Element {
  return <SkillRunDetailContent key={runId} runId={runId} />;
}

function SkillRunDetailContent({ runId }: SkillRunDetailPageProps): JSX.Element {
  const [breadcrumbs, setBreadcrumbs] = useState([{ label: '运行记录', href: '/skill-runs' }]);
  useEffect(() => setBreadcrumbs(runBreadcrumbs()), []);
  const [now, setNow] = useState(Date.now());
  const [batchOverview, setBatchOverview] = useState<import("react").ReactNode>(null);
  const [batchReady, setBatchReady] = useState(false);
  const [batchSummary, updateBatchSummary] = useState<BatchCompletionSummary | null>(null);
  const updateBatchReady = useCallback((ready: boolean) => {
    setBatchReady(ready);
    if (!ready) updateBatchSummary(null);
  }, []);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const [detail, setDetail] = useState<SkillRunDetail | null>(null);
  const [events, setEvents] = useState<SkillRunProgressEvent[]>([]);
  const [runStages, setRunStages] = useState<Pick<import('@/lib/api').SkillRunProgressResponse, 'packet_progress' | 'business_stages'>>({});
  const [technicalAccess, setTechnicalAccess] = useState(false);
  const [loading, setLoading] = useState(true);
  const latestRequest = useRef(0);
  const [error, setError] = useState<string | null>(null);
  const [unverifiable, setUnverifiable] = useState(false);

  const load = useCallback(async (silent = false) => {
    const request = ++latestRequest.current;
    if (!silent) setLoading(true);
    setError(null);
    setUnverifiable(false);
    try {
      const [detailResult, progressResult] = await Promise.all([
        getUnifiedSkillRunDetail(runId),
        getUnifiedSkillRunProgress(runId),
      ]);
      if (request !== latestRequest.current) return;
      setDetail(detailResult);
      setEvents(progressResult.events || []);
      setRunStages({packet_progress: progressResult.packet_progress, business_stages: progressResult.business_stages});
      setTechnicalAccess(Boolean(progressResult.technical_access));
    } catch (cause) {
      if (request !== latestRequest.current) return;
      setDetail(null);
      updateBatchReady(false);
      setTechnicalAccess(false);
      if (cause instanceof ApiRequestError && cause.status === 409
          && cause.error_code === "check_items_submission_invalid") setUnverifiable(true);
      else setError("暂时无法读取运行详情，请重试。");
    } finally {
      if (request === latestRequest.current) setLoading(false);
    }
  }, [runId, updateBatchReady]);

  useEffect(() => {
    void load(false);
    return () => { latestRequest.current++; };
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
        <Header />
        <Main>
          <div className="space-y-4">
            <PageHeader title="运行详情" breadcrumbs={breadcrumbs} />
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
        <Header />
        <Main>
          <PageHeader title="运行详情" breadcrumbs={breadcrumbs} className="mb-4" />
          {unverifiable ? <Alert><AlertDescription>这次的检查结果无法核对，暂时无法展示。</AlertDescription></Alert> : <Alert variant="destructive">
            <AlertDescription>{error || "运行详情加载失败"} <Button variant="outline" size="sm" onClick={() => void load(false)}>重试</Button></AlertDescription>
          </Alert>}
        </Main>
      </>
    );
  }

  const batchKind = batchResultKind(detail);
  const documentSections = (detail.analysis_result?.output_object as { kind?: string } | undefined)?.kind === "document_sections/v1";
  const resultFacts = detail.result_status_facts;
  const resultStatus = getRunResultStatus(detail);
  const statusKey = getRunResultStatusKey(detail);
  const active = statusKey === "running";
  const additionalNote = statusKey === "issue"
    ? additionalCheckNote(resultFacts?.state === "incomplete",
        resultFacts?.needs_manual === true || resultFacts?.state === "coverage_unknown", resultFacts?.labels)
    : "";
  const statusNote = (!batchKind && resultStatus?.detailNote) || (additionalNote && `${additionalNote}。`)
    || (detail.status === "cancelled" ? "已取消" : undefined);
  const calls = pairProcessCalls(events, detail.status);
  const current = [...calls].reverse().find(c => c.state === 'active');
  const start = detail.started_at || detail.created_at;
  const started = detail.started_at ? Date.parse(detail.started_at) : NaN;
  const ended = detail.ended_at ? Date.parse(detail.ended_at) : NaN;
  const elapsed = active && start ? Math.max(0, now - new Date(start).getTime())
    : detail.duration_ms ?? (Number.isFinite(started) && Number.isFinite(ended) && ended >= started ? ended - started : null);
  const title = getSkillRunDetailTitle(detail);
  const interrupted = serviceInterrupted(String(detail.status),detail.error);
  const href = interrupted ? null : runAgainHref(detail);
  async function exportResult(format: "excel" | "word") {
    if (!detail || exporting) return;
    setExporting(true); setExportError('');
    try {
      if (format === "word" && documentSections) {
        const file = await downloadTableReview(detail.run_id, "docx");
        downloadBlob(file, file.downloadFilename || "整理结果.docx");
      } else if (format === "word") await exportSectionsWord(detail.run_id, title);
      else await exportRunExcel(detail.run_id, batchKind);
    }
    catch { setExportError('导出失败，请核对权限后重试。'); }
    finally { setExporting(false); }
  }
  return <>
    <Header />
    <Main><div className="mx-auto max-w-[1240px]">
      <RunWorkbenchShell overview={batchOverview} title={title} breadcrumbs={breadcrumbs} keepWorkspaceMounted={Boolean(batchKind)}
        status={resultStatus ? <RunResultStatusBadge run={detail} /> : null}
        statusNote={statusNote}
        objectLabel={detail.object_display_name} objectLabelTitle={resultFacts?.kind === 'other' ? '材料' : undefined}
        versionLabel={batchKind ? null : formatVersionDisplay({ versionNumber: detail.capability_version_number })}
        startedLabel={batchKind ? '本轮开始' : '开始时间'}
        startedAt={start ? new Date(start).toLocaleString('zh-CN', {hour12: false}) : null}
        operatorLabel={detail.operator_display_name} durationLabel={runDuration(elapsed)} active={active}
        statusSummary={batchKind ? '正在逐份处理材料' : runStages.packet_progress?.label || runStages.business_stages?.find(stage => stage.state === 'running')?.label || (current ? `正在${current.phase}` : '正在准备材料')}
        actions={<>
          {(detail.result_view || batchKind || documentSections) ? <Button variant="outline" disabled={exporting || !!batchKind && !batchReady} onClick={() => void exportResult("excel")}>导出 Excel</Button> : null}
          {detail.result_view?.kind === 'sections' || documentSections ? <Button variant="outline" disabled={exporting}
            onClick={() => void exportResult("word")}>导出 Word</Button> : null}
          {href ? <Button asChild variant="outline"><Link href={href} onClick={event => {
            try { prepareRunAgain(detail); }
            catch { event.preventDefault(); setExportError('无法保存选择清单，请在能力运行页重新选择病历。'); }
          }}>用这份材料再跑一次</Link></Button> : null}
          <RunControls runId={runId} status={detail.status} onRefresh={() => void load(true)} stopOnly={!interrupted} preparationRetry="hide" />
        </>}
        workspace={<><RunControls runId={runId} status={detail.status} onRefresh={() => void load(true)} preparationRetry="only" />{detail.model_usage && <p className="mb-3 text-sm text-muted-foreground">{usageText(detail.model_usage.tokens, '运行')}</p>}<RunResultRenderer detail={detail} headerExports onBatchReadyChange={updateBatchReady} onBatchSummaryChange={updateBatchSummary} onBatchOverviewChange={setBatchOverview} onAuthorViewChange={view => setDetail(prev => prev ? {...prev, result_view: view} : prev)} />{exportError ? <p role="alert" className="mt-3 text-sm text-danger-fg">{exportError}</p> : null}</>}
        records={showResult => <RunExecutionLog runId={runId} events={events} runStatus={detail.status} durationMs={elapsed}
          technicalAccess={technicalAccess} batchProgress={batchKind ? batchProcessProgress(detail.status, batchSummary) : undefined}
          packetProgress={runStages.packet_progress} businessStages={runStages.business_stages}
          incompleteResult={resultFacts?.state === 'incomplete'} partialResult={isPartialWritingCompletion(detail.result_completion)}
          onViewResult={!batchKind && (!active || detail.error) ? showResult : undefined} />}
      />
    </div></Main>
  </>;
}
