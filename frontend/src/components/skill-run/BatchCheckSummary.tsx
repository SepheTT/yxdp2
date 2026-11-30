"use client";
import { DecisionBatchResults, type DecisionBatchFilter } from "@/components/decision-rules/DecisionBatchResults";
import { isTerminalSkillRunStatus } from "./skillRunStatus";
import {CheckCompletion} from "./CheckCompletion";
import {resultVisibility} from "@/lib/result-visibility";
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ReportSources } from "./ReportSources";
import { ReportNotes } from "./ReportNotes";
import Link from 'next/link';
import { useAuth, canExecuteOwnedRun } from '@/lib/auth-context';
import { BatchReportCard } from "./BatchReportCard";
import type { BatchCompletionSummary, BatchWritingCounts } from './batchCompletionCopy';
import { Button } from '@/components/ui/button';
import { getBatchCheckSummary, continueBatchCheck, downloadBatchCheck, downloadResultView, type BatchDisplayBucket } from '@/lib/api';
import { BatchResultTable } from '@/components/result-view/BatchResultTable';
import { downloadBlob } from '@/lib/artifact-export';
import { type BatchItem, type BatchSummary, batchStatusLabel, verificationLabel } from './batch-check-types';

export function BatchCheckSummary({ runId, runStatus, embedded = false, onReady, onOverviewChange, onSummaryChange }: { onSummaryChange?: (summary: BatchCompletionSummary | null) => void; onOverviewChange?: (overview: import("react").ReactNode) => void; onReady?: (ready: boolean) => void; runId: string; runStatus?: string; embedded?: boolean }) {
  const { user } = useAuth();
  const request = useRef(0);
  const [summary, setSummary] = useState<BatchSummary | null>(null);
  const [writingCounts, setWritingCounts] = useState<BatchWritingCounts | null>(null);
  const displaySummary = useMemo(() => summary && writingCounts ? { ...summary, writing_counts: writingCounts } : summary,
    [summary, writingCounts]);
  useEffect(() => { onSummaryChange?.(displaySummary); }, [displaySummary, onSummaryChange]);
  const [display, setDisplay] = useState<BatchDisplayBucket | null>(null);
  const [decisionFilter, setDecisionFilter] = useState<DecisionBatchFilter>({display:'',problem:'',offset:0});
  useEffect(() => {setDecisionFilter({display:'',problem:'',offset:0});}, [runId]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const refresh = useCallback(async (background = false) => {
    const number = ++request.current;
    // Poll in place; initial/manual reads still clear details before checking access.
    if (!background) { setSummary(null); onReady?.(false); }
    setError('');
    try { const value = await getBatchCheckSummary(runId); if (number === request.current) { setSummary(value); onReady?.(true); } }
    catch { if (number === request.current) { setSummary(null); onReady?.(false); setError('无法读取批次详情，请核对当前病历访问权限。'); } }
  }, [runId, onReady]);
  useEffect(() => { void refresh(); return () => { request.current++; }; }, [refresh]);
  const status = summary?.status || runStatus;
  useEffect(() => {
    if (!status || isTerminalSkillRunStatus(status)) return;
    const timer = window.setInterval(() => void refresh(true), 4000);
    return () => window.clearInterval(timer);
  }, [status, refresh]);
  const canExecute = canExecuteOwnedRun(user, summary?.owner_user_id);
  const readOnlyReason = '你没有此批次的执行权限，只能查看和下载。';
  async function action(kind: 'continue' | 'export') {
    if (busy || (kind === 'continue' && !canExecute)) return;
    setBusy(true); setError('');
    try {
      if (kind === 'continue' && summary?.can_continue !== true) return;
      if (kind === 'continue') { await continueBatchCheck(runId); await refresh(); }
      else {
        // Author-shaped results export the author's columns; older results keep their own workbook.
        const author = await downloadResultView(runId).catch(() => null);
        if (author) downloadBlob(author, author.downloadFilename || '批量检查.xlsx');
        else downloadBlob(await downloadBatchCheck(runId), '批量检查.xlsx');
      }
    } catch { setSummary(null); setError(kind === 'continue' ? '继续检查没成功，请刷新结果，确认当前账号有操作权限后重试。' : '下载 Excel 没成功，请稍后重试，或联系管理员核对下载权限。'); }
    finally { setBusy(false); }
  }
  const retryCount=summary?.items.filter(i=>i.retry_available).length||0;
  const resumePreparation=summary?.preparation_status==='pending' && summary.can_continue===true;
  const sourceUpdated=summary?.preparation_status==='source_updated';
  const capacityCount=sourceUpdated ? 0 : summary?.items.filter(i=>i.retry_block_reason).length||0;
  return <section aria-label="批量结果" className="space-y-4 rounded-[10px] border border-faint bg-surface px-6 py-4" data-testid="batch-check-summary">
    <div className="flex flex-wrap items-center justify-end gap-2">
      <Button variant="outline" disabled={busy} onClick={() => { setBusy(true); void refresh().finally(() => setBusy(false)); }}>刷新结果</Button>
      {(resumePreparation || retryCount>0)&&<Button variant="outline" disabled={busy || !summary || !canExecute || summary.can_continue !== true} title={!canExecute ? readOnlyReason : undefined} onClick={() => void action('continue')}>{resumePreparation ? '继续准备' : `补跑未完成的（${retryCount}）`}</Button>}
      </div>
    {sourceUpdated&&<p className="text-sm text-muted-foreground">{summary?.items.find(i=>i.retry_block_reason)?.retry_block_reason || '院内数据有更新，请在病历中心确认新版本后重新创建批次。'}</p>}
    {summary?.execution_status === 'not_run' && summary.safe_reason ? <p className="text-sm text-muted-foreground">{summary.safe_reason}</p> : null}
    {capacityCount>0&&<p className="text-sm text-muted-foreground">另有 {capacityCount} 份资料太多，补跑也无法完成，需要缩小技能里的资料范围后重新生成版本。</p>}
    {summary?.counts.checked_object_count !== undefined && <p className="text-sm">
      已检查的对象 {summary.counts.checked_object_count} · 范围待确认 {summary.counts.scope_unconfirmed_count}
      {summary.counts.scope_unconfirmed_count > 0 && ' · 范围未全确定'}
    </p>}
    {displaySummary ? <BatchReportCard runId={runId} runStatus={status}
      batchSummary={displaySummary}
      canContinue={canExecute && displaySummary.can_continue === true} onDownloadDetails={embedded ? undefined : () => action("export")} /> : null}
    {summary && !canExecute ? <p className="text-sm text-muted-foreground">{readOnlyReason}</p> : null}
    {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    {!summary && !error ? <p role="status">正在读取批次…</p> : null}
    {summary ? <>
      <>{summary.decision_projection ? <DecisionBatchResults runId={runId} canReview={canExecute} refreshKey={summary} filter={decisionFilter} onFilterChange={setDecisionFilter} /> : <BatchResultTable runId={runId} onOverviewChange={onOverviewChange} onWritingCountsChange={setWritingCounts} initialDisplay={display} onDisplayChange={setDisplay} refreshKey={summary}
        legacyDetail={row => { const item = summary.items.find(i => i.item_index === row.item_index);
          return item ? <RecordItemReport item={item} /> : <p role="status">这一份还没有结果。</p>; }} />}</>
    </> : null}
  </section>;
}

export function RecordItemReport({ item, workspaceTrial = false }: { item: BatchItem; workspaceTrial?: boolean }) {
  const fields = [
    ['problem', '问题点'], ['trigger', '触发条件'],
    ['reasoning', workspaceTrial ? '核对理由' : '推理链路'], ['recommendation', '建议动作'],
  ] as const;
  return <article className="space-y-3">
        <div className="flex flex-wrap gap-2"><h3 className="font-medium">{item.item_index + 1}. {item.record_label}</h3>
          <span>{item.result_completion?.label || batchStatusLabel[item.status]}</span>
          {item.execution_status === 'running' ? <span>正在执行</span> : null}
          {item.report_url ? <Link className="ml-auto text-primary underline" href={item.report_url}>查看子报告</Link> : null}</div>
        <p title={`就诊 ${item.encounter_id} · 固定版本 ${item.version_id}`} className="text-xs text-muted-foreground">使用固定病历版本</p>
        <CheckCompletion value={item.result_completion} />
        {item.safe_reason ? <p>{item.safe_reason}</p> : null}
        {workspaceTrial ? <>
          {!!item.blocked_issue_count && <p className="text-sm">{item.blocked_issue_count} 条提示未通过原文核对。</p>}
          {!!item.not_checked_count && <p className="text-sm">还有 {item.not_checked_count} 项未检查。</p>}
        </> : <p className="text-sm">问题提示：{item.issue_count ?? '未知'} · 已阻断：{item.blocked_issue_count ?? '未知'} · 未检查：{item.ledger_status === 'not_applicable' ? '不适用' : item.not_checked_count ?? '未知'}
          {item.checked_object_count === undefined ? ` · 需人工确认药物类别：${item.class_confirmation_count ?? '未知'}`
            : ` · 已检查的对象 ${item.checked_object_count} · 范围待确认 ${item.scope_unconfirmed_count}`}</p>}
        {item.expected_complete === false ? <p>范围未全确定</p> : null}
        {resultVisibility(item.issues, undefined, issue => issue.evidence_floor_verdict === '需人工' || issue.record_evidence_status === 'blocked' ? 'manual_required' : 'issue').shown.map((issue) => <div key={issue.issue_id} className="space-y-1 border-t border-border pt-3 text-sm">
          <p className="font-medium">{issue.evidence_floor_verdict === "需人工" ? "需人工 · " : ""}问题 {item.issues.indexOf(issue) + 1} · {workspaceTrial && issue.record_evidence_status === 'blocked' ? '未通过原文核对' : verificationLabel(issue.record_evidence_status)} · 依据 {verificationLabel(issue.basis_status)}</p>
          {issue.record_evidence_status === 'blocked' ? <p className="text-muted-foreground">{workspaceTrial
            ? "这条提示需要人工核对后才能使用。" : "此项已阻断，以下为保存的未通过核实的提示。"}</p> : null}
          {fields.filter(([key]) => !workspaceTrial || issue[key]).map(([key, label]) =>
            <p className="whitespace-pre-wrap break-words" key={key}>{label}：{issue[key]}</p>)}
          <ReportSources sources={issue.original_sources || []} encounterRef={item} />
        </div>)}
        {!!item.partial_findings?.length && <section className="space-y-2 text-sm">
          <h4 className="font-medium">已核对原文，待人工判断</h4>
          <ul className="space-y-2">{item.partial_findings.map(finding => <li key={finding.fact_id}>
            <ReportSources sources={finding.sources} encounterRef={item} expanded />
          </li>)}</ul>
        </section>}
        <ReportNotes notes={item.summary_notes} collapsible />
  </article>;
}
