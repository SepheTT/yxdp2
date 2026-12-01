"use client";
import {AdminTechnicalDetails} from "@/components/shared/AdminTechnicalDetails";
import {ItemReviewControl,ItemReviewProvider} from "@/components/result-view/ItemReviews";
import { resultVisibility, resultVisibilityNotice, type ResultDisplay } from "@/lib/result-visibility";
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useAuth, canExecuteOwnedRun } from '@/lib/auth-context';
import { isCancellableSkillRunStatus, isTerminalSkillRunStatus } from './skillRunStatus';
import { BatchReportCard } from "./BatchReportCard";
import type { BatchCompletionSummary } from './batchCompletionCopy';
import { Button } from '@/components/ui/button';
import { getTableReviewSummary, getTableReviewItem, downloadTableReview, downloadResultView, cancelSkillRun, rerunFailedTableGroups } from '@/lib/api';
import { BatchResultTable } from '@/components/result-view/BatchResultTable';
import { runStatusLabel } from '@/lib/run-result-status';
import { MarkedText } from '@/components/result-view/MarkedText';
import type { ReportBlueprintView as ReportView } from '@/lib/report-blueprint';
import { ReportBlueprintView } from './ReportBlueprintView';
import { CheckItemsReport, type CheckItemsReportValue, type PacketPresentation } from './CheckItemsReport';
import { FindingEvidence } from './EvidenceFloorPanel';
import { CheckRunnerReport, type CheckRunnerReportValue } from './CheckRunnerReport';
import { CheckRunnerSummary, type CheckRunnerSummaryValue } from './CheckRunnerSummary';
type Basis = { kind: 'record'; row: number; column_name: string; value: string; quote: string } | { kind?: 'kb'; source_ref: string; document_name: string; page_no: number; quote: string };
type Finding = { verdict: string; reason: string; basis?: Basis[]; [key: string]: unknown };
type Item = { packet_presentation?: PacketPresentation; report_blueprint_view?: ReportView; item_review_report_hash?: string; retry_available?: boolean; retry_block_reason?: string | null; verdict?: string | null; item_index: number; group_key: string | null; row_indices: number[]; status: string; execution_status?: string; attempt?: number; error_code?: string; unchecked_checks?: {label: string; reason: string}[]; cell_refs?: Record<string,{file_id:string; file_hash:string; sheet:string; coordinate:string}>; result?: { display?: ResultDisplay; verdict?: string; findings: Finding[]; check_items_report?: CheckItemsReportValue; check_runner_report?: CheckRunnerReportValue }; child_run?: { run_id: string; skill_id: string; skill_version_id: string; source_refs?: unknown[] } | null; tool_calls?: unknown[]; deliveries?: unknown[] };
type Summary = { can_continue?: boolean; completion_counts?: import("@/lib/check-result-completion").CheckCompletionCounts; owner_user_id?: string; completion?: {notice:string}; check_runner_summary?: CheckRunnerSummaryValue; status: string; counts: Record<string, number>; items: Item[];
  ledger_counts?: Record<string, number>; ledger_labels?: ResultDisplay['labels']; coverage_notice?: string };
export function tableReviewDownloadName(date = new Date()) {
  const pad = (n: number) => String(n).padStart(2,'0');
  return `明细总表-${date.getFullYear()}${pad(date.getMonth()+1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}.xlsx`;
}
export function UserTableReviewSummary({ runId, runStatus, embedded = false, technicalAccess, onReady, onOverviewChange, onSummaryChange }: { onSummaryChange?: (summary: BatchCompletionSummary | null) => void; onOverviewChange?: (overview: import("react").ReactNode) => void; onReady?: (ready: boolean) => void; runId: string; runStatus?: string; embedded?: boolean; technicalAccess?: boolean }) {
  const { user } = useAuth();
  const [stopPhase,setStopPhase]=useState<'idle' | 'requesting' | 'waiting'>('idle');
  const stopRequest = useRef<string | null>(null);
  const stopInFlight = useRef(false);
  const [actionError,setActionError]=useState('');
  const [summary,setSummary]=useState<Summary | null>(null);
  const labels = summary?.ledger_labels;
  const statusLabels = useMemo(() => labels && ({problem: labels.issue, manual: labels.manual_required,
    not_finished: labels.not_checked, clear: labels.no_concern}), [labels]);
  useEffect(() => { onSummaryChange?.(summary); }, [summary, onSummaryChange]);
  const [updatedAt,setUpdatedAt]=useState<Date | null>(null);
  const [refreshes,setRefreshes]=useState(0);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const currentRun = useRef(runId);
  const requestNumber = useRef(0);
  const inFlight = useRef(new Map<string, number>());
  currentRun.current = runId;
  const refresh = useCallback(async () => {
    const request = ++requestNumber.current;
    inFlight.current.set(runId,(inFlight.current.get(runId) || 0)+1);
    try {
      const value = await getTableReviewSummary(runId) as unknown as Summary;
      if (currentRun.current !== runId || request !== requestNumber.current) return;
      setSummary(value); onReady?.(true); setUpdatedAt(new Date()); setError(''); setRefreshes(count => count + 1);
      if (isTerminalSkillRunStatus(value.status) && !stopInFlight.current) { setStopPhase('idle'); stopRequest.current = null; }
    } catch {
      if (currentRun.current === runId && request === requestNumber.current) { onReady?.(false); setError('读取结果失败，请稍后重试。'); }
    } finally {
      inFlight.current.set(runId,(inFlight.current.get(runId) || 1)-1);
    }
  },[runId,onReady]);
  useEffect(()=>{ setSummary(null); setUpdatedAt(null); setStopPhase('idle'); stopRequest.current = null; stopInFlight.current = false; setActionError(''); void refresh(); return () => { requestNumber.current++; }; },[refresh]);
  const status = summary?.status || runStatus || '';
  const active = isCancellableSkillRunStatus(status);
  const stopping = stopPhase !== 'idle' || status === 'cancel_requested';
  const canExecute = canExecuteOwnedRun(user, summary?.owner_user_id);
  const readOnlyReason = user?.role === 'viewer' ? '当前账号只能查看和下载，不能停止或重跑审核。' : '你没有此运行的执行权限，只能查看和下载。';
  useEffect(()=>{
    if (!active && stopPhase === 'idle') return;
    const interval = window.setInterval(()=>{ if (!inFlight.current.get(runId)) void refresh(); },5000);
    return () => window.clearInterval(interval);
  },[active,stopPhase,refresh,runId]);
  async function download() {
    setActionError(''); setBusy(true);
    try {
      // Author-shaped results export the author's columns; older results keep their own workbook.
      const blob = summary?.ledger_counts ? await downloadTableReview(runId)
        : await downloadResultView(runId).catch(() => downloadTableReview(runId));
      const url = URL.createObjectURL(blob);
      try { const a=document.createElement('a'); a.href=url; a.download=blob.downloadFilename || tableReviewDownloadName(); a.click(); }
      finally { URL.revokeObjectURL(url); }
    } catch { setActionError('导出失败，请核对权限后重试。'); } finally { setBusy(false); }
  }
  async function rerunFailed(count: number) {
    if (!canExecute || busy) return;
    if (!window.confirm(`将补跑 ${count} 份未完成的检查，旧运行和结果保留。完成后本批次合并为一份结果。确定继续吗？`)) return;
    setActionError(''); setBusy(true);
    try { await rerunFailedTableGroups(runId); await refresh(); }
    catch { setActionError('重跑失败的没成功，请刷新结果确认审核已结束、表格未改动后重试。'); }
    finally { setBusy(false); }
  }
  async function stop() {
    if (!canExecute || stopping || stopRequest.current === runId) return;
    stopRequest.current = runId; stopInFlight.current = true; setStopPhase('requesting'); setActionError('');
    try {
      await cancelSkillRun(runId);
      if (currentRun.current !== runId) return;
      stopInFlight.current = false; setStopPhase('waiting');
      await refresh();
    } catch {
      if (currentRun.current !== runId) return;
      stopRequest.current = null; stopInFlight.current = false; setStopPhase('idle');
      setActionError('停止审核没成功，请稍后重试；也可以刷新结果确认当前状态。');
    }
  }
  const capacityCount=summary?.items.filter(i=>i.retry_block_reason).length||0;
  const failedGroups = summary?.items.filter(i => i.retry_available === true).length || 0;
  return <section aria-label="批量结果" className="space-y-4 rounded-[10px] border border-faint bg-surface px-6 py-4" data-testid="user-table-summary">
    <div className="flex flex-wrap justify-end gap-2"><Button variant="outline" onClick={()=>void refresh()}>刷新结果</Button>
      {!embedded && (active || stopPhase !== 'idle') ? <Button variant="outline" disabled={!canExecute || stopping} title={!canExecute ? readOnlyReason : undefined} onClick={()=>void stop()}>{stopping ? '停止中…' : '停止'}</Button> : null}
      {failedGroups>0&&<Button variant="outline" disabled={busy || !canExecute || !summary?.can_continue || failedGroups === 0 || active || stopping} title={!canExecute ? readOnlyReason : undefined} onClick={()=>void rerunFailed(failedGroups)}>补跑未完成的（{failedGroups}）</Button>}
    </div>
    {capacityCount>0&&<p className="text-sm text-muted-foreground">{summary?.ledger_counts
      ? `另有 ${capacityCount} 份需先处理原表或输入，再运行。`
      : `另有 ${capacityCount} 份资料太多，补跑也无法完成，需要缩小技能里的资料范围后重新生成版本。`}</p>}
    {summary?.coverage_notice && <p role="status">{summary.coverage_notice}</p>}
    {summary?.ledger_counts && <div className="space-y-1 text-sm">
      <p>共 {summary.counts.total} 组，原表 {summary.ledger_counts.physical_rows || 0} 行。</p>
      <p>{summary.ledger_labels?.issue || runStatusLabel('issue')} {summary.ledger_counts.issue || 0} 组 ·
        {summary.ledger_labels?.manual_required || runStatusLabel('manual')} {summary.ledger_counts.manual || 0} 组 ·
        {summary.ledger_labels?.not_checked || runStatusLabel('unfinished')} {summary.ledger_counts.unfinished || 0} 组 ·
        {summary.ledger_labels?.no_concern || runStatusLabel('clear')} {summary.ledger_counts.clear || 0} 组</p>
      <p>应查 {summary.ledger_counts.expected_checks || 0} 项 · 自动判定 {summary.ledger_counts.automatic_checks || 0} 项 ·
        归属待核对 {summary.ledger_counts.scope_unconfirmed || 0} 组</p>
    </div>}
    {summary ? <BatchReportCard runId={runId} runStatus={status} batchSummary={summary} canContinue={canExecute && summary.can_continue === true} onDownloadDetails={embedded ? undefined : download} /> : null}
    {error || actionError ? <p role="alert">{actionError || error}</p> : null}
    {summary && !canExecute ? <p className="text-sm text-muted-foreground">{readOnlyReason}</p> : null}
    {stopPhase === 'waiting' ? <p role="status">已请求停止，正在等待审核结束；结果会自动刷新。</p> : null}
    {active && <p className="text-sm" role="status">自动刷新中 · {updatedAt ? `上次更新 ${updatedAt.toLocaleTimeString('zh-CN',{hour12:false})}` : '正在读取首个结果'}</p>}
    {summary?.check_runner_summary && <details><summary className="cursor-pointer text-sm text-muted-foreground">检查明细汇总</summary><CheckRunnerSummary summary={summary.check_runner_summary}/></details>}
    {/* The table reads its rows at once, alongside the summary; later summary refreshes reload it. */}
    {summary && <BatchResultTable runId={runId} legacyDetailAvailable onOverviewChange={onOverviewChange} statusLabels={statusLabels} refreshKey={refreshes > 1 ? refreshes : 0}
      legacyDetail={row => { const item = summary?.items.find(i => i.item_index === row.item_index);
        return item ? <TableObjectReport runId={runId} item={item} technicalAccess={technicalAccess === true} /> : <p role="status">{summary ? "这一份还没有结果。" : "正在读取…"}</p>; }} />}
  </section>;
}

// The table carries one row per object; an older-format report is fetched when the reader opens that object.
function TableObjectReport({ runId, item, technicalAccess }: { runId: string; item: Item; technicalAccess: boolean }) {
  const [loaded, setLoaded] = useState<{ key: string; value: Item } | null>(null);
  const [failed, setFailed] = useState(false);
  // Refetch when the object changes state (e.g. finishes while open); a list that already carries the report needs no fetch.
  const key = `${runId}:${item.item_index}:${item.execution_status || item.status}:${item.attempt ?? 0}`;
  const full = item.result ? item : loaded?.key === key ? loaded.value : null;
  useEffect(() => {
    if (full) return;
    let current = true;
    setFailed(false);
    getTableReviewItem(runId, item.item_index)
      .then(value => { if (current) setLoaded({ key, value: value as unknown as Item }); })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [full, key, runId, item.item_index]);
  const i = full;
  const itemReport = i?.result?.check_items_report;
  const checkItems = i?.result?.check_runner_report?.schema_version !== 'check_runner/v1' && !!itemReport;
  const processing = ['queued', 'pending', 'running', 'retrying', 'cancel_requested'].includes(i?.execution_status || i?.status || '')
    && itemReport?.completion.status !== 'complete';
  return <div className="space-y-3">
    {!checkItems && <p className="text-sm text-muted-foreground">原表第 {item.row_indices.join('、')} 行</p>}
    {failed ? <p role="alert">读取该对象结果失败，请关闭后重试。</p> : !i ? <p role="status">正在读取…</p> : <>
      {i.report_blueprint_view && <ReportBlueprintView view={i.report_blueprint_view} runId={runId} itemIndex={item.item_index} />}
      <ItemReviewProvider runId={runId} itemIndex={item.item_index} reportHash={i.item_review_report_hash} hidePendingCount={checkItems}>
      {i.result?.check_runner_report?.schema_version === 'check_runner/v1' ? <CheckRunnerReport report={i.result.check_runner_report} frozenRefs={i.cell_refs}/> : itemReport ? <CheckItemsReport report={{...itemReport, packet_presentation: i.packet_presentation}} inProgress={processing}
        tableSource={{runId, itemIndex: i.item_index}} technicalAccess={technicalAccess} /> : i.result && <GenericCheckFindings findings={i.result.findings} display={i.result.display} />}
      </ItemReviewProvider>
      {!!i.unchecked_checks?.length && <section aria-label="未完成的检查" className="space-y-1">
        <h3 className="font-medium">未完成的检查</h3>
        <ul>{i.unchecked_checks.map(({label, reason}, index) => <li key={index}>{label}：{reason}</li>)}</ul>
      </section>}
      {(i.tool_calls || i.deliveries || i.child_run) && <AdminTechnicalDetails authorized={technicalAccess} title="技术详情（排查用）">{() => <>
        {i.child_run ? <p>子运行：<a className="underline" href={`/skill-runs/${i.child_run.run_id}`}>{i.child_run.run_id}</a> · 版本 {i.child_run.skill_version_id}</p> : null}
        {i.error_code ? <p>技术失败：{i.error_code}</p> : null}
        <pre className="whitespace-pre-wrap text-xs">{JSON.stringify({tools:i.tool_calls,deliveries:i.deliveries,child_run:i.child_run,completion:i.result?.check_runner_report?.completion || i.result?.check_items_report?.completion},null,2)}</pre>
      </>}</AdminTechnicalDetails>}
    </>}
  </div>;
}

function GenericCheckFindings({findings, display}: {findings: Finding[]; display?: ResultDisplay}) {
  const {shown, counts} = resultVisibility(findings, display);
  const notice = resultVisibilityNotice(counts, findings.length);
  return <>{notice && <p role="status">{notice}</p>}<p>未见问题 {counts.no_concern || 0} 项 · 不适用/范围外 {(counts.not_applicable || 0) + (counts.out_of_scope || 0)} 项</p>{shown.map((f,n)=><article key={n} className="space-y-2 border-t py-3">
    <p>{String(f.check_label || "")} · {f.verdict} · <MarkedText text={f.reason} /></p><ItemReviewControl path={`findings/${findings.indexOf(f)}`}/>
    {Object.entries(f).filter(([k])=>!['check_label','basis_text','basis','reason','verdict','gap_reasons','review_reasons','rejected_citations','child_run_id','source','requirement','derived_from','floor_verdict','require','reason_classification'].includes(k)).map(([k,v])=><p key={k}>{k}：{typeof v === 'string' ? <MarkedText text={v} /> : ''}</p>)}
    <details><summary>查看出处</summary>{f.basis_text ? <blockquote>{String(f.basis_text)}</blockquote> : null}<FindingEvidence finding={f} /></details>
  </article>)}</>;
}
