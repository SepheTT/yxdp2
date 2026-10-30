'use client';
import { useCallback, useEffect, useState } from 'react';
import { getResultViewItems, getResultView, markDecisionReview, downloadResultView, type BatchResultView, type BatchResultRow, type AuthorResultView } from '@/lib/api';
import { downloadBlob } from '@/lib/artifact-export';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from '@/components/ui/sheet';
import { DecisionResultView } from './DecisionResultView';
import { decisionWarnings } from './presentation';
import { AuthorResult } from '@/components/result-view/AuthorResult';

export type DecisionBatchFilter = {display: string; problem: string; offset: number};
export function DecisionBatchResults({runId, refreshKey, canReview, filter, onFilterChange}: {runId: string; refreshKey?: unknown; canReview: boolean; filter?: DecisionBatchFilter; onFilterChange?: (filter: DecisionBatchFilter) => void}) {
  const [data, setData] = useState<BatchResultView | null>(null);
  const [display, setDisplay] = useState(filter?.display || ''); const [problem, setProblem] = useState(filter?.problem || '');
  const [offset, setOffset] = useState(filter?.offset || 0); const [open, setOpen] = useState<BatchResultRow | null>(null);
  const [view, setView] = useState<AuthorResultView | null>(null); const [opened, setOpened] = useState(false);
  const [reviewHash, setReviewHash] = useState('');
  const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  const load = useCallback(async () => getResultViewItems(runId, {display, problem, offset, limit:50}), [runId, display, problem, offset]);
  useEffect(() => {let active=true;setData(null); void load().then(v => {if(active) setData(v);}).catch(() => {if(active) setError('读取病历明细失败');});return () => {active=false;};}, [load, refreshKey]);
  useEffect(() => {let active=true; setOpened(false);setView(null);if(!open?.child_run_id) return;
    void getResultView(open.child_run_id).then(async v => {
      if (!active) return;
      if(v.source==='author') setView(v);
      if(v.decision) setOpen(current => current ? {...current, decision:v.decision, review_hash:v.review_hash} : current);
      setReviewHash(v.review_hash || '');
      if(canReview && open.decision) {await markDecisionReview(runId, open.item_index, 'opened', v.review_hash || '');if(active) setOpened(true);}
    }).catch(() => {if(active) setError('读取完整结果或保存打开状态失败，请重试');});return () => {active=false;};}, [runId, open?.child_run_id, open?.item_index, canReview]);
  const pick = (label: string, check='') => {setDisplay(label);setProblem(check);setOffset(0);onFilterChange?.({display:label,problem:check,offset:0});};
  const page = (next: number) => {setOffset(next);onFilterChange?.({display,problem,offset:next});};
  async function complete() {
    if(!open || !opened || busy) return;setBusy(true);setError('');
    try {const r=await markDecisionReview(runId, open.item_index, 'complete', reviewHash);setOpen({...open, reviewed:r.reviewed});setData(await load());}
    catch {setError('核对状态保存失败，请重试');}finally{setBusy(false);}
  }
  async function exportRows() {setBusy(true);setError('');try {downloadBlob(await downloadResultView(runId, {display, problem}), '病历筛选结果.xlsx');}catch {setError('导出失败，请重试');}finally{setBusy(false);}}
  const p = data?.decision_projection;
  return <section className="space-y-4" data-testid="decision-batch-results">
    {data?.decision_rules_unavailable && <p role="alert">该版本的评分规则快照不可读取，暂不能展示完整评分列；已保存结果和未完成病历仍可查看。</p>}
    {p && <><p>共 {p.total} 份：已完成 {p.completed} 份，其中 {p.manual} 份待人工判断；未完成 {p.unfinished} 份</p>
      <div className="flex flex-wrap gap-3" role="group" aria-label="结论份数"><Button variant="outline" onClick={() => pick('')}>全部 {p.total}</Button>{[...Object.values(p.conclusions).map(c => [c.label,c.count] as const), ['待人工判断',p.manual] as const, ['未完成',p.unfinished] as const].map(([label,count]) => <Button key={label} variant={display===label ? 'default':'outline'} onClick={() => pick(label)}>{label} {count}</Button>)}</div>
      <table className="w-full text-left text-sm"><thead><tr><th>质控问题</th><th>涉及病历</th><th>出现次数</th></tr></thead><tbody>{Object.entries(p.checks).filter(([,c]) => c.records || c.unknown_records).map(([id,c]) => <tr key={id} className="border-t"><td className="py-2">{c.label}<small className="ml-2 text-muted-foreground">{id}</small></td><td><button className="text-primary underline" onClick={() => pick('',id)}>{c.records} 份</button>{c.unknown_records ? <span>；另有 {c.unknown_records} 份尚未核清</span>:null}</td><td>{c.occurrences} 次（已确认）</td></tr>)}</tbody></table>
      <p className="text-sm text-muted-foreground">一份病历可能有多种问题，“涉及病历”相加会超过总数。</p></>}
    <div className="flex gap-3"><h3 className="mr-auto font-semibold">病历明细</h3><select aria-label="筛选病历结果" value={display} onChange={e => pick(e.target.value)}><option value="">全部</option>{[...Object.values(p?.conclusions || {}).map(c => c.label),'待人工判断','未完成'].map(label => <option key={label}>{label}</option>)}</select>
      <select aria-label="按质控问题筛选" value={problem} onChange={e => pick('',e.target.value)}><option value="">全部问题</option>{Object.entries(p?.checks || {}).map(([id,c]) => <option key={id} value={id}>{c.label}</option>)}</select><Button disabled={busy || !data} variant="outline" onClick={() => void exportRows()}>导出当前筛选结果</Button></div>
    {data ? <><table className="w-full text-left text-sm"><thead><tr><th>住院号 / 对象名</th><th>结果</th><th>需要你处理</th><th>核对状态</th></tr></thead><tbody>{data.rows.map(row => <tr key={row.item_index} className="border-t"><td className="py-3"><button className="text-primary underline" onClick={() => {setView(null);setOpened(false);setOpen(row);setError('');}}>{row.label}</button></td><td>{row.display}</td><td>{(row.decision ? decisionWarnings(row.decision).summary : row.reasons)?.join('；') || row.decision?.rules.checks.filter(n => !!row.decision?.checks[n.id]?.hit_count || row.decision?.checks[n.id]?.unknown_count !== 0).map(n => n.label).join('；') || '—'}</td><td>{row.reviewed ? '已核对':'未核对'}</td></tr>)}</tbody></table>{!data.rows.length && <p>当前筛选没有病历</p>}
      {data.filtered>50 && <div><Button disabled={!offset} onClick={() => page(Math.max(0,offset-50))}>上一页</Button><span>{offset+1}–{Math.min(offset+50,data.filtered)} / {data.filtered}</span><Button disabled={offset+50>=data.filtered} onClick={() => page(offset+50)}>下一页</Button></div>}</>:<p role="status">正在读取明细…</p>}
    {error && !open && <p role="alert">{error}</p>}
    <Sheet open={!!open} onOpenChange={value => {if(!value){setOpen(null);void load().then(setData).catch(() => setError('刷新明细失败'));}}}><SheetContent side="right" className="w-full overflow-y-auto sm:max-w-5xl"><SheetHeader><SheetTitle>{open?.label} 的完整结果</SheetTitle><SheetDescription>{open?.display}</SheetDescription></SheetHeader>
      {open?.decision ? <DecisionResultView decision={open.decision} view={view || open.view} objectLabel={open.label}>{view?.editable && <details><summary>人工修改结果</summary><AuthorResult runId={open.child_run_id!} view={view} onChange={v => {setView(v);setOpened(false);}} /></details>}</DecisionResultView> : <p>{open?.reasons?.join('；') || '未完成，暂无完整结果'}</p>}
      {canReview && open?.decision && <Button disabled={busy || !opened || open.reviewed} onClick={() => void complete()}>{open.reviewed ? '已核对':'核对完成'}</Button>}{error && <p role="alert">{error}</p>}
    </SheetContent></Sheet>
  </section>;
}
