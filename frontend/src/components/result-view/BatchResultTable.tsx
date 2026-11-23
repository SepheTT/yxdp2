"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiRequestError, getSavedVersionPreview, getUnifiedSkillRunDetail, getResultViewItems, downloadResultView, type SkillRunDetail, type BatchResultRow, type BatchResultView } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ExternalLink } from "lucide-react";
import { runDuration } from "@/components/skill-run/runProcess";
import type { BatchWritingCounts } from "@/components/skill-run/batchCompletionCopy";
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { LegacyRunResult } from "@/components/skill-run/LegacyRunResult";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { downloadBlob } from "@/lib/artifact-export";

const PAGE = 50;
const CHECK_BUCKETS = [['problem', '有问题'], ['manual', '需人工'], ['running', '运行中'], ['not_finished', '未完成'], ['clear', '正常']] as const;
const WRITING_BUCKETS = [['clear', '已完成'], ['running', '进行中'], ['not_finished', '未完成']] as const;
const CHECK_BUCKET_LABELS = Object.fromEntries(CHECK_BUCKETS);
const WRITING_COLUMNS = [['character_count', '正文字数'], ['source_count', '出处数'], ['pending_sentence_count', '待核句数']] as const;

function edited(row: BatchResultRow) {
  const view = row.view;
  return !!view && !!(view.conclusion?.edit || view.fields.some(f => f.edit) || view.sections.some(s => s.edit));
}

function ChildResult({ runId }: { runId: string }) {
  const [detail, setDetail] = useState<SkillRunDetail | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let current = true;
    setDetail(null); setFailed(false);
    getUnifiedSkillRunDetail(runId).catch(error => {
      // Studio child runs use the existing owner-scoped preview detail, outside the production view.
      if (!(error instanceof ApiRequestError) || error.status !== 404) throw error;
      return getSavedVersionPreview(runId).then(previewRunResultDetail);
    }).then(value => { if (current) setDetail(value); })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [runId]);
  if (failed) return <p role="alert">读取这一份结果失败，请关闭后重试。</p>;
  return detail ? <RunResultRenderer detail={detail} /> : <p role="status">正在读取…</p>;
}

/** One table, one row per object; author columns when the skill has a confirmed shape. */
export function BatchResultTable({ runId, legacyDetail, legacyDetailAvailable = false, refreshKey, onOverviewChange, onWritingCountsChange, initialDisplay = null, onDisplayChange }: {
  legacyDetailAvailable?: boolean;
  initialDisplay?: string | null; onDisplayChange?: (display: string | null) => void;
  onOverviewChange?: (overview: ReactNode) => void;
  onWritingCountsChange?: (counts: BatchWritingCounts | null) => void;
  runId: string; refreshKey?: unknown;
  legacyDetail: (row: BatchResultRow) => ReactNode;
}) {
  const [data, setData] = useState<BatchResultView | null>(null);
  const [display, setDisplay] = useState<string | null>(initialDisplay);
  const [offset, setOffset] = useState(0);
  const [onlyPending,setOnlyPending] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<BatchResultRow | null>(null);
  const request = useRef(0);
  const pending = useRef<string | null>(null);
  const load = useCallback(async () => {
    // A refresh while the same page is still loading waits for that answer: a read slower than the poll
    // must not be overtaken and discarded every time, or the table never appears. A new page or filter still wins.
    const key = `${runId}:${offset}:${display}:${onlyPending}`;
    if (pending.current === key) return;
    pending.current = key;
    const number = ++request.current;
    try {
      const value = await getResultViewItems(runId, { offset, limit: PAGE, display, ...(onlyPending ? {only_pending:true} : {}) });
      if (number === request.current) {
        if (offset > 0 && offset >= value.filtered) {
          setOffset(value.filtered ? Math.floor((value.filtered - 1) / PAGE) * PAGE : 0);
          return;
        }
        setData(value); setError("");
        setOpen(current => current ? value.rows.find(row => row.item_index === current.item_index) || current : null);
      }
    } catch {
      if (number === request.current) setError("读取结果失败，请稍后重试。");
    } finally {
      if (number === request.current) pending.current = null;
    }
  }, [runId, offset, display, onlyPending]);
  const pick = useCallback((value: string | null) => { setDisplay(value); setOffset(0); onDisplayChange?.(value); }, [onDisplayChange]);
  useEffect(() => {
    onOverviewChange?.(data ? <BatchResultOverview data={data} display={display} pick={pick} /> : null);
  }, [data, display, pick, onOverviewChange]);
  useEffect(() => () => onOverviewChange?.(null), [onOverviewChange]);
  useEffect(() => {
    onWritingCountsChange?.(data?.result_kind === 'writing' ? {
      completed: data.counts.clear || 0, running: data.counts.running || 0, unfinished: data.counts.not_finished || 0,
    } : null);
  }, [data, onWritingCountsChange]);
  useEffect(() => () => onWritingCountsChange?.(null), [onWritingCountsChange]);
  // The page that owns the batch already polls while it runs; each of its refreshes reloads this table.
  useEffect(() => { void load(); }, [load, refreshKey]);
  useEffect(() => {
    const changed = () => { void load(); };
    window.addEventListener('result-item-review-changed',changed);
    return () => window.removeEventListener('result-item-review-changed',changed);
  },[load]);
  if (error && !data) return <p role="alert">{error}</p>;
  if (!data) return <p role="status">正在读取结果…</p>;
  const shape = data.shape;
  const writing = data.result_kind === 'writing';
  const hasReviewCounts = !writing && data.rows.some(row => row.review_pending_count !== undefined);
  const openIndex = open ? data.rows.findIndex(row => row.item_index === open.item_index) : -1;
  const openBucket = open && !writing ? CHECK_BUCKET_LABELS[open.bucket] : null;
  const verdictColor = {problem: 'bg-[#FEF2F2] text-[#B91C1C]', manual: 'bg-[#FFF7E8] text-[#B45309]',
    not_finished: 'bg-[#FFF7E8] text-[#B45309]', clear: 'bg-[#EFF8F2] text-[#15803D]', running: 'bg-[#EAF1FE] text-[#1B5FE0]'};
  async function exportRows() {
    try { downloadBlob(await downloadResultView(runId, {display, ...(onlyPending ? {only_pending:true} : {})}), '筛选明细.xlsx'); }
    catch { setError('导出失败，请稍后重试。'); }
  }
  return <section className="space-y-3" data-testid="batch-result-table">
    {!onOverviewChange && <BatchResultOverview data={data} display={display} pick={pick} />}
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-base font-semibold">逐份结果</h2>
      {!writing && <label className="ml-auto flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyPending} onChange={e => {setOnlyPending(e.target.checked);setOffset(0);}}/>只看未处理</label>}
      <Button size="sm" variant="outline" onClick={() => void exportRows()}>导出筛选明细</Button></div>
    <div className="overflow-x-auto rounded-md border border-faint">
      <table className="w-full border-collapse text-sm">
        <thead><tr className="bg-secondary text-left">
          <th className="whitespace-nowrap px-3 py-2">对象</th>
          <th className="whitespace-nowrap px-3 py-2">{writing ? "状态" : shape?.conclusion?.label || "判断结论"}</th>
          {!writing && <th className="whitespace-nowrap px-3 py-2">结果分类</th>}
          <th className="px-3 py-2">结果摘要</th>
          {writing && WRITING_COLUMNS.map(([key, label]) => <th key={key} className="whitespace-nowrap px-3 py-2">{label}</th>)}
          {hasReviewCounts && <th className="whitespace-nowrap px-3 py-2">未处理</th>}<th className="whitespace-nowrap px-3 py-2">用时</th><th className="px-3 py-2"><span className="sr-only">查看</span></th>
        </tr></thead>
        <tbody>{data.rows.map(row => <tr key={row.item_index} tabIndex={0} className="cursor-pointer border-t border-faint align-top hover:bg-secondary/60"
            onClick={() => setOpen(row)} onKeyDown={e => { if (e.key === "Enter") setOpen(row); }}>
          <td className="whitespace-nowrap px-3 py-2">{row.label}</td>
          <td className="whitespace-nowrap px-3 py-2 font-medium">{row.display}</td>
          {!writing && <td className="whitespace-nowrap px-3 py-2"><Badge variant="outline">{CHECK_BUCKET_LABELS[row.bucket]}</Badge></td>}
          <td className="px-3 py-2 leading-6">{row.summary}</td>
          {writing && WRITING_COLUMNS.map(([key]) => <td key={key} className="whitespace-nowrap px-3 py-2">{row.view?.writing_metrics?.[key] ?? "—"}</td>)}
          {hasReviewCounts && <td className="whitespace-nowrap px-3 py-2">{typeof row.review_pending_count === "number" ? `${row.review_pending_count} 条` : "—"}</td>}<td className="whitespace-nowrap px-3 py-2">{runDuration(row.duration_ms)}</td>
          <td className="whitespace-nowrap px-3 py-2"><button type="button" className="text-primary underline" onClick={e => { e.stopPropagation(); setOpen(row); }}>查看</button>{edited(row) ? <span className="ml-2 text-xs text-warning-fg">已修改</span> : null}</td>
        </tr>)}</tbody>
      </table>
    </div>
    {!data.rows.length && <p role="status">{onlyPending ? "没有待处理的已出结果。检查未完成的项目仍可在全部结果中查看。" : "没有符合筛选的结果。"}</p>}
    {data.filtered > PAGE ? <div className="flex items-center gap-2 text-sm">
      <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>上一页</Button>
      <span>{offset + 1}–{Math.min(offset + PAGE, data.filtered)} / {data.filtered}</span>
      <Button size="sm" variant="outline" disabled={offset + PAGE >= data.filtered} onClick={() => setOffset(offset + PAGE)}>下一页</Button>
    </div> : null}
    {error ? <p role="alert" className="text-sm">{error}</p> : null}
    <Sheet open={open !== null} onOpenChange={value => { if (!value) { setOpen(null); void load(); } }}>
      <SheetContent side="right" aria-describedby={undefined} className="w-full gap-0 sm:max-w-[min(1440px,calc(100vw-3rem))]">
        <SheetHeader className="shrink-0 flex-row flex-wrap items-center gap-3 border-b border-[#D3E0EE] pr-12">
          <SheetTitle className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-left"><span className="break-words">{open?.label}</span>
            {open && <span className={`rounded px-2 py-0.5 text-xs font-medium ${verdictColor[open.bucket] || 'bg-secondary text-muted-foreground'}`}>{open.display}</span>}
            {openBucket && openBucket !== open?.display && <Badge variant="outline">{openBucket}</Badge>}
          </SheetTitle>
          <div className="flex shrink-0 items-center gap-2">
            <Button type="button" variant="outline" size="sm" disabled={openIndex <= 0} onClick={() => setOpen(data.rows[openIndex - 1])}>‹ 上一份</Button>
            <span className="text-xs text-muted-foreground">{openIndex >= 0 ? `第 ${data.offset + openIndex + 1} / ${data.filtered} 份` : '当前记录不在本页'}</span>
            <Button type="button" variant="outline" size="sm" disabled={openIndex < 0 || openIndex >= data.rows.length - 1} onClick={() => setOpen(data.rows[openIndex + 1])}>下一份 ›</Button>
            {open?.child_run_id && <Button asChild variant="outline" size="icon" className="size-9"><a aria-label="在新页面打开" title="在新页面打开" href={`/skill-runs/${encodeURIComponent(open.child_run_id)}`} target="_blank" rel="noopener noreferrer"><ExternalLink aria-hidden="true"/></a></Button>}
          </div>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pb-6 pt-4">{open ? (legacyDetailAvailable && open.review_scope === 'table_item' ? legacyDetail(open) : open.child_run_id ? <ChildResult key={open.child_run_id} runId={open.child_run_id} /> : open.state === "legacy" ? <LegacyRunResult runId={runId} unavailableReason="未记录子运行编号，无法读取原始结果。" /> : legacyDetail(open)) : null}</div>
      </SheetContent>
    </Sheet>
  </section>;
}

/** Same counts/filter controls in the result header, and in standalone trial summaries. */
export function BatchResultOverview({data, display, pick}: {data: BatchResultView; display: string | null; pick: (value: string | null) => void}) {
  const writing = data.result_kind === 'writing';
  const buckets = writing ? WRITING_BUCKETS : CHECK_BUCKETS.filter(([bucket]) => bucket !== 'running' || data.counts.running > 0);
  const done = typeof data.counts.running === 'number' ? data.total - data.counts.running
    : data.completion_counts ? data.total - data.completion_counts.processing : null;
  return <div className="space-y-3" data-testid="batch-result-overview">
    <p role="status">{data.total} 份：{buckets.map(([bucket, label]) => `${label} ${data.counts[bucket] || 0}`).join('、')}</p>
    {data.unfinished ? <div className="space-y-1"><p className="text-sm text-muted-foreground">{done === null ? "正在逐份处理" : `已处理 ${done} / ${data.total}`}，可以离开后回来查看。</p>
      {done !== null && <div className="h-2 overflow-hidden rounded-full bg-secondary"><div className="h-2 bg-primary" style={{width: `${data.total ? Math.round(done * 100 / data.total) : 0}%`}} /></div>}</div> : null}
    <div className="flex flex-wrap gap-2" role="group" aria-label="按结果筛选">
      <Button size="sm" variant={display === null ? "default" : "outline"} onClick={() => pick(null)}>全部 {data.total}</Button>
      {buckets.map(([bucket, label]) =>
        <Button key={bucket} size="sm" variant={display === bucket ? 'default' : 'outline'} onClick={() => pick(bucket)}>{label} {data.counts[bucket] || 0}</Button>)}
    </div>
  </div>;
}
