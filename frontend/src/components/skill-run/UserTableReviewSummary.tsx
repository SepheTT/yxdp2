"use client";
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { getTableReviewSummary, downloadTableReview, cancelSkillRun, continueBatchCheck } from '@/lib/api';
import { CheckItemsReport, type CheckItemsReportValue } from './CheckItemsReport';
import { FindingEvidence } from './EvidenceFloorPanel';
type Basis = { kind: 'record'; row: number; column_name: string; value: string; quote: string } | { kind?: 'kb'; source_ref: string; document_name: string; page_no: number; quote: string };
type Finding = { verdict: string; reason: string; basis: Basis[]; [key: string]: unknown };
type Item = { item_index: number; group_key: string | null; row_indices: number[]; status: string; execution_status?: string; error_code?: string; result?: { verdict?: string; findings: Finding[]; check_items_report?: CheckItemsReportValue }; child_run?: { run_id: string; skill_id: string; skill_version_id: string; source_refs?: unknown[] }; tool_calls: unknown[]; deliveries: unknown[] };
type Summary = { completion?: {notice:string}; status: string; counts: Record<string, number>; items: Item[] };
const executionLabels: Record<string, string> = { running:'审核中', pending:'排队中', queued:'排队中', failed:'技术失败', technical_failures:'技术失败', cancelled:'已停止', success:'已完成' };
function objectStatus(item: Item, status: string) {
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
    } catch {
      if (currentRun.current === runId && request === requestNumber.current) setError('读取结果失败，请稍后重试。');
    } finally {
      inFlight.current.set(runId,(inFlight.current.get(runId) || 1)-1);
    }
  },[runId]);
  useEffect(()=>{ setSummary(null); setUpdatedAt(null); void refresh(); return () => { requestNumber.current++; }; },[refresh]);
  const active = ['queued','running'].includes(summary?.status || runStatus || '');
  useEffect(()=>{
    if (!active) return;
    const interval = window.setInterval(()=>{ if (!inFlight.current.get(runId)) void refresh(); },5000);
    return () => window.clearInterval(interval);
  },[active,refresh,runId]);
  async function download() {
    setBusy(true);
    try {
      const blob = await downloadTableReview(runId);
      const url = URL.createObjectURL(blob);
      try { const a=document.createElement('a'); a.href=url; a.download=blob.downloadFilename || tableReviewDownloadName(); a.click(); }
      finally { URL.revokeObjectURL(url); }
    } catch { setError('导出失败，请核对权限。'); } finally { setBusy(false); }
  }
  async function retry() { setBusy(true); try { await continueBatchCheck(runId); await refresh(); } catch { setError('暂不能重跑，请确认子运行已结束且未超过三次尝试。'); } finally { setBusy(false); } }
  const counts: Record<string, number> = {合理:0,不合理:0,需人工:0,审核中:0,排队中:0,技术失败:0};
  for (const item of summary?.items || []) {
    const label = objectStatus(item, summary!.status);
    if (label in counts) counts[label]++;
  }
  const completed = summary?.items.filter(i => !!i.result || (i.execution_status || i.status) === 'success').length || 0;
  return <section className="space-y-4" data-testid="user-table-summary"><h2 className="font-semibold">表格审核结果</h2>
    <div className="flex gap-2"><Button variant="outline" onClick={()=>void refresh()}>刷新结果</Button><Button disabled={!summary || busy} onClick={()=>void download()}>下载 Excel</Button>{active ? <Button variant="outline" onClick={()=>void cancelSkillRun(runId).then(refresh)}>停止审核</Button> : summary?.counts.technical_failures ? <Button disabled={busy} onClick={()=>void retry()}>重跑失败对象</Button> : null}</div>
    {error ? <p role="alert">{error}</p> : null}
    {active && <p className="text-sm" role="status">自动刷新中 · {updatedAt ? `上次更新 ${updatedAt.toLocaleTimeString('zh-CN',{hour12:false})}` : '正在读取首个结果'}</p>}
    <p className="text-sm">结果待人工核对；缺依据、引用未核实或输入有缺口的判断列为需人工。重跑保留成功对象，每个对象最多尝试三次。</p>
    {summary ? <>
      <p>已完成 {completed} / {summary.counts.total ?? summary.items.length} 个对象 · {Object.entries(counts).map(([k,v])=>`${k} ${v}`).join(' · ')}</p>
      {active ? <p>审核进行中；已完成对象可先下载查看，未完成对象会在导出表中注明。</p> : summary.completion && <p role="status">{summary.completion.notice}</p>}
      {summary.items.map(i=><details key={i.item_index} className="rounded-md border p-4">
        <summary>{i.item_index+1}. {i.group_key || `第${i.row_indices[0]}行`} · 原行 {i.row_indices.join(',')} · {objectStatus(i,summary.status)}</summary>
        {i.result?.check_items_report ? <CheckItemsReport report={i.result.check_items_report} showDiagnostics={false} inProgress={active} /> : i.result?.findings.map((f,n)=><article key={n} className="space-y-2 border-t py-3">
          <p>{f.verdict} · {f.reason}</p>
          {Object.entries(f).filter(([k])=>!['basis','reason','verdict','gap_reasons','review_reasons','rejected_citations','child_run_id','source','requirement','derived_from','floor_verdict','require','reason_classification'].includes(k)).map(([k,v])=><p key={k}>{k}：{typeof v === 'string' ? v : ''}</p>)}
          <FindingEvidence finding={f} />
        </article>)}
        <details><summary>技术详情（排查用）</summary>
          {i.child_run ? <p>子运行：<a className="underline" href={`/skill-runs/${i.child_run.run_id}`}>{i.child_run.run_id}</a> · 版本 {i.child_run.skill_version_id}</p> : null}
          {i.error_code ? <p>技术失败：{i.error_code}</p> : null}
          <pre className="whitespace-pre-wrap text-xs">{JSON.stringify({tools:i.tool_calls,deliveries:i.deliveries,child_run:i.child_run,completion:i.result?.check_items_report?.completion},null,2)}</pre>
        </details>
      </details>)}
    </> : <p role="status">正在读取已保存结果…</p>}
  </section>;
}
