"use client";
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { getTableReviewSummary, downloadTableReview, cancelSkillRun, continueBatchCheck } from '@/lib/api';
import { CheckItemsReport, type CheckItemsReportValue } from './CheckItemsReport';
import { FindingEvidence } from './EvidenceFloorPanel';
type Basis = { kind: 'record'; row: number; column_name: string; value: string; quote: string } | { kind?: 'kb'; source_ref: string; document_name: string; page_no: number; quote: string };
type Finding = { verdict: string; reason: string; basis: Basis[]; [key: string]: unknown };
type Summary = { completion?: {notice:string}; status: string; counts: Record<string, number>; items: { item_index: number; group_key: string | null; row_indices: number[]; status: string; error_code?: string; result?: { findings: Finding[]; check_items_report?: CheckItemsReportValue }; child_run?: { run_id: string; skill_id: string; skill_version_id: string; source_refs?: unknown[] }; tool_calls: unknown[]; deliveries: unknown[] }[] };
export function UserTableReviewSummary({ runId }: { runId: string }) {
  const [summary,setSummary]=useState<Summary | null>(null); const [error,setError]=useState(''); const [busy,setBusy]=useState(false);
  async function refresh() { try { setSummary(await getTableReviewSummary(runId) as unknown as Summary); setError(''); } catch { setSummary(null); setError('读取结果失败，请核对权限。'); } }
  useEffect(()=>{ void refresh(); },[runId]);
  async function download() { setBusy(true); try { const url=URL.createObjectURL(await downloadTableReview(runId)); const a=document.createElement('a'); a.href=url; a.download='表格审核.xlsx'; a.click(); URL.revokeObjectURL(url); } catch { setError('导出失败，请核对权限。'); } finally { setBusy(false); } }
  async function retry() { setBusy(true); try { await continueBatchCheck(runId); await refresh(); } catch { setError('暂不能重跑，请确认子运行已结束且未超过三次尝试。'); } finally { setBusy(false); } }
  return <section className="space-y-4" data-testid="user-table-summary"><h2 className="font-semibold">表格审核结果</h2>
    <div className="flex gap-2"><Button variant="outline" onClick={()=>void refresh()}>刷新结果</Button><Button disabled={!summary || busy} onClick={()=>void download()}>下载 Excel</Button>{summary && ['queued','running'].includes(summary.status) ? <Button variant="outline" onClick={()=>void cancelSkillRun(runId).then(refresh)}>停止审核</Button> : summary?.counts.technical_failures ? <Button disabled={busy} onClick={()=>void retry()}>重跑失败对象</Button> : null}</div>
    {error ? <p role="alert">{error}</p> : null}
    <p className="text-sm">结果待人工核对；缺依据、引用未核实或输入有缺口的判断列为需人工。重跑保留成功对象，每个对象最多尝试三次。</p>
    {summary ? <>{summary.completion && <p role="status">{summary.completion.notice}</p>}<p>{Object.entries(summary.counts).map(([k,v])=>`${k==='total'?'对象总数':k} ${v}`).join(' · ')}</p>{summary.items.map(i=><details key={i.item_index} className="rounded-md border p-4"><summary>{i.item_index+1}. {i.group_key || '逐行'} · 原行 {i.row_indices.join(',')} · {i.status}</summary>{i.child_run ? <p>子运行：<a className="underline" href={`/skill-runs/${i.child_run.run_id}`}>{i.child_run.run_id}</a> · 版本 {i.child_run.skill_version_id}</p> : null}{i.error_code ? <p>技术失败：{i.error_code}</p> : null}{i.result?.check_items_report ? <CheckItemsReport report={i.result.check_items_report} /> : i.result?.findings.map((f,n)=><article key={n} className="space-y-2 border-t py-3"><p>{f.verdict} · {f.reason}</p><pre className="whitespace-pre-wrap text-sm">{JSON.stringify(Object.fromEntries(Object.entries(f).filter(([k])=>!['basis','reason','verdict'].includes(k))),null,2)}</pre><FindingEvidence finding={f} /></article>)}<details><summary>本对象工具调用与引用记录</summary><pre className="whitespace-pre-wrap text-xs">{JSON.stringify({tools:i.tool_calls,deliveries:i.deliveries,child_run:i.child_run},null,2)}</pre></details></details>)}</> : <p role="status">正在读取已保存结果…</p>}
  </section>;
}
