"use client";
import { resultVisibility, resultVisibilityNotice, type ResultDisplay } from "@/lib/result-visibility";
import { useCallback, useEffect, useRef, useState, type SyntheticEvent } from 'react';
import { useAuth, canExecuteOwnedRun } from '@/lib/auth-context';
import { isCancellableSkillRunStatus, isTerminalSkillRunStatus } from './skillRunStatus';
import { Button } from '@/components/ui/button';
import { getTableReviewSummary, getTableReviewItem, downloadTableReview, cancelSkillRun, continueBatchCheck, rerunFailedTableGroups } from '@/lib/api';
import { CheckItemsReport, type CheckItemsReportValue } from './CheckItemsReport';
import { FindingEvidence } from './EvidenceFloorPanel';
import { CheckRunnerReport, type CheckRunnerReportValue } from './CheckRunnerReport';
import { CheckRunnerSummary, type CheckRunnerSummaryValue } from './CheckRunnerSummary';
type Basis = { kind: 'record'; row: number; column_name: string; value: string; quote: string } | { kind?: 'kb'; source_ref: string; document_name: string; page_no: number; quote: string };
type Finding = { verdict: string; reason: string; basis?: Basis[]; [key: string]: unknown };
type Item = { verdict?: string | null; item_index: number; group_key: string | null; row_indices: number[]; status: string; execution_status?: string; attempt?: number; error_code?: string; cell_refs?: Record<string,{file_id:string; file_hash:string; sheet:string; coordinate:string}>; result?: { display?: ResultDisplay; verdict?: string; findings: Finding[]; check_items_report?: CheckItemsReportValue; check_runner_report?: CheckRunnerReportValue }; child_run?: { run_id: string; skill_id: string; skill_version_id: string; source_refs?: unknown[] } | null; tool_calls?: unknown[]; deliveries?: unknown[] };
type Summary = { owner_user_id?: string; completion?: {notice:string}; check_runner_summary?: CheckRunnerSummaryValue; status: string; counts: Record<string, number>; items: Item[] };
const executionLabels: Record<string, string> = { running:'审核中', pending:'排队中', queued:'排队中', failed:'技术失败', technical_failures:'技术失败', cancelled:'已停止', success:'已完成' };
// Mirrors the backend: an unfinished object (failed or still queued) may run again until its third attempt.
const MAX_OBJECT_ATTEMPTS = 3;
function rerunnable(item: Item) {
  return ['pending', 'queued', 'running', 'failed', 'technical_failures'].includes(item.execution_status || item.status)
    && (item.attempt ?? 0) < MAX_OBJECT_ATTEMPTS;
}
function objectStatus(item: Item, status: string) {
  if (['failed','technical_failures'].includes(item.execution_status || item.status)) return executionLabels.failed;
  if (item.verdict) return item.verdict;
  if (item.result) return item.result.verdict || item.result.check_items_report?.overall_verdict || item.status;
  const execution = item.execution_status || item.status;
  if (status === 'cancelled' && ['pending','queued','running'].includes(execution)) return '已停止';
  return executionLabels[execution] || '待核对';
}
export function tableReviewDownloadName(date = new Date()) {
  const pad = (n: number) => String(n).padStart(2,'0');
  return `表格审核结果-${date.getFullYear()}${pad(date.getMonth()+1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}.xlsx`;
}
export function UserTableReviewSummary({ runId, runStatus }: { runId: string; runStatus?: string }) {
  const { user } = useAuth();
  const [stopPhase,setStopPhase]=useState<'idle' | 'requesting' | 'waiting'>('idle');
  const stopRequest = useRef<string | null>(null);
  const stopInFlight = useRef(false);
  const [actionError,setActionError]=useState('');
  const [summary,setSummary]=useState<Summary | null>(null);
  const [updatedAt,setUpdatedAt]=useState<Date | null>(null);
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
      setSummary(value); setUpdatedAt(new Date()); setError('');
      if (isTerminalSkillRunStatus(value.status) && !stopInFlight.current) { setStopPhase('idle'); stopRequest.current = null; }
    } catch {
      if (currentRun.current === runId && request === requestNumber.current) setError('读取结果失败，请稍后重试。');
    } finally {
      inFlight.current.set(runId,(inFlight.current.get(runId) || 1)-1);
    }
  },[runId]);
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
      const blob = await downloadTableReview(runId);
      const url = URL.createObjectURL(blob);
      try { const a=document.createElement('a'); a.href=url; a.download=blob.downloadFilename || tableReviewDownloadName(); a.click(); }
      finally { URL.revokeObjectURL(url); }
    } catch { setActionError('导出失败，请核对权限后重试。'); } finally { setBusy(false); }
  }
  async function retry() { if (!canExecute || busy) return; setActionError(''); setBusy(true); try { await continueBatchCheck(runId); await refresh(); } catch { setActionError('重跑未完成对象没成功，请刷新结果确认审核已结束后重试；每个对象最多尝试三次。'); } finally { setBusy(false); } }
  async function rerunFailed(count: number) {
    if (!canExecute || busy) return;
    if (!window.confirm(`将重新审核 ${count} 个失败组，已成功的组保留原结果、不会重跑。完成后本批次合并为一份结果。确定继续吗？`)) return;
    setActionError(''); setBusy(true);
    try { await rerunFailedTableGroups(runId); await refresh(); }
    catch { setActionError('只重审失败组没成功，请刷新结果确认审核已结束、表格未改动后重试。'); }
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
  const counts: Record<string, number> = {合理:0,不合理:0,需人工:0,审核中:0,排队中:0,技术失败:0};
  for (const item of summary?.items || []) {
    const label = objectStatus(item, summary!.status);
    if (label in counts) counts[label]++;
  }
  const failedGroups = summary?.items.filter(i => (i.execution_status || i.status) === 'failed').length || 0;
  const completed = summary?.items.filter(i => (i.execution_status || i.status) === 'success').length || 0;
  return <section className="space-y-4" data-testid="user-table-summary"><h2 className="font-semibold">表格审核结果</h2>
    <div className="flex gap-2"><Button variant="outline" onClick={()=>void refresh()}>刷新结果</Button><Button disabled={!summary || busy} onClick={()=>void download()}>下载 Excel</Button>{active || stopPhase !== 'idle' ? <Button variant="outline" disabled={!canExecute || stopping} title={!canExecute ? readOnlyReason : undefined} onClick={()=>void stop()}>{stopping ? '停止中…' : '停止审核'}</Button> : summary?.items.some(rerunnable) && isTerminalSkillRunStatus(status) ? <Button disabled={busy || !canExecute} title={!canExecute ? readOnlyReason : undefined} onClick={()=>void retry()}>重跑未完成对象</Button> : null}{!active && stopPhase === 'idle' && isTerminalSkillRunStatus(status) && failedGroups > 0 ? <Button variant="outline" disabled={busy || !canExecute} title={!canExecute ? readOnlyReason : undefined} onClick={()=>void rerunFailed(failedGroups)}>只重审失败组（{failedGroups} 组）</Button> : null}</div>
    {error || actionError ? <p role="alert">{actionError || error}</p> : null}
    {summary && !canExecute ? <p className="text-sm text-muted-foreground">{readOnlyReason}</p> : null}
    {stopPhase === 'waiting' ? <p role="status">已请求停止，正在等待审核结束；结果会自动刷新。</p> : null}
    {active && <p className="text-sm" role="status">自动刷新中 · {updatedAt ? `上次更新 ${updatedAt.toLocaleTimeString('zh-CN',{hour12:false})}` : '正在读取首个结果'}</p>}
    <p className="text-sm">结果待人工核对；缺依据、引用未核实或输入有缺口的判断列为需人工。重跑保留成功对象，每个对象最多尝试三次。</p>
    {summary ? <>
      <p>已完成 {completed} / {summary.counts.total ?? summary.items.length} 个对象 · {Object.entries(counts).map(([k,v])=>`${k} ${v}`).join(' · ')}</p>
      {summary.check_runner_summary && <CheckRunnerSummary summary={summary.check_runner_summary}/>}
      {active ? <p>审核进行中；已完成对象可先下载查看，未完成对象会在导出表中注明。</p> : summary.completion && <p role="status">{summary.completion.notice}</p>}
      {summary.items.map(i=><ObjectDetails key={i.item_index} runId={runId} item={i} label={objectStatus(i,summary.status)} active={active} />)}
    </> : <p role="status">正在读取已保存结果…</p>}
  </section>;
}

// The list carries one header per object; the report is fetched when the reader opens that object.
function ObjectDetails({ runId, item, label, active }: { runId: string; item: Item; label: string; active: boolean }) {
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState<{ key: string; value: Item } | null>(null);
  const [failed, setFailed] = useState(false);
  // Refetch when the object changes state (e.g. finishes while open); a list that already carries the report needs no fetch.
  const key = `${item.execution_status || item.status}:${item.attempt ?? 0}`;
  const full = item.result ? item : loaded?.key === key ? loaded.value : null;
  useEffect(() => {
    if (!open || full) return;
    let current = true;
    setFailed(false);
    getTableReviewItem(runId, item.item_index)
      .then(value => { if (current) setLoaded({ key, value: value as unknown as Item }); })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [open, full, key, runId, item.item_index]);
  const i = full;
  return <details className="rounded-md border p-4" onToggle={(e: SyntheticEvent<HTMLDetailsElement>) => setOpen(e.currentTarget.open)}>
    <summary>{item.item_index+1}. {item.group_key || `第${item.row_indices[0]}行`} · 原行 {item.row_indices.join(',')} · {label}</summary>
    {failed ? <p role="alert">读取该对象结果失败，请收起后重试。</p> : !i ? <p role="status">正在读取…</p> : <>
      {i.result?.check_runner_report?.schema_version === 'check_runner/v1' ? <CheckRunnerReport report={i.result.check_runner_report} frozenRefs={i.cell_refs}/> : i.result?.check_items_report ? <CheckItemsReport report={i.result.check_items_report} showDiagnostics={false} inProgress={active} /> : i.result && <GenericCheckFindings findings={i.result.findings} display={i.result.display} />}
      <details><summary>技术详情（排查用）</summary>
        {i.child_run ? <p>子运行：<a className="underline" href={`/skill-runs/${i.child_run.run_id}`}>{i.child_run.run_id}</a> · 版本 {i.child_run.skill_version_id}</p> : null}
        {i.error_code ? <p>技术失败：{i.error_code}</p> : null}
        <pre className="whitespace-pre-wrap text-xs">{JSON.stringify({tools:i.tool_calls,deliveries:i.deliveries,child_run:i.child_run,completion:i.result?.check_runner_report?.completion || i.result?.check_items_report?.completion},null,2)}</pre>
      </details>
    </>}
  </details>;
}

function GenericCheckFindings({findings, display}: {findings: Finding[]; display?: ResultDisplay}) {
  const {shown, counts} = resultVisibility(findings, display);
  const notice = resultVisibilityNotice(counts, findings.length);
  return <>{notice && <p role="status">{notice}</p>}<p>未见问题 {counts.no_concern || 0} 项 · 不适用/范围外 {(counts.not_applicable || 0) + (counts.out_of_scope || 0)} 项</p>{shown.map((f,n)=><article key={n} className="space-y-2 border-t py-3">
    <p>{String(f.check_label || "")} · {f.verdict} · {f.reason}</p>
    {Object.entries(f).filter(([k])=>!['check_label','basis_text','basis','reason','verdict','gap_reasons','review_reasons','rejected_citations','child_run_id','source','requirement','derived_from','floor_verdict','require','reason_classification'].includes(k)).map(([k,v])=><p key={k}>{k}：{typeof v === 'string' ? v : ''}</p>)}
    <details><summary>查看出处</summary>{f.basis_text ? <blockquote>{String(f.basis_text)}</blockquote> : null}<FindingEvidence finding={f} /></details>
  </article>)}</>;
}
