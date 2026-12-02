"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiRequestError, getSavedVersionPreview, getUnifiedSkillRunDetail, getResultViewItems, downloadResultView, type SkillRunDetail, type BatchDisplayBucket, type BatchResultRow, type BatchResultView } from "@/lib/api";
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
import { additionalCheckNote, isPlatformResultState, runStatusLabel } from "@/lib/run-result-status";

const PAGE = 50;
const statusKey = {running: 'running', problem: 'issue', not_finished: 'unfinished', manual: 'manual', clear: 'clear', completed: 'completed', partial: 'unfinished', failed: 'unfinished'} as const;
const resultColor = {running: 'info', problem: 'danger', not_finished: 'warning', manual: 'warning', clear: 'success', completed: 'secondary', partial: 'warning', failed: 'danger'} as const;
const CHECK_BUCKETS: BatchDisplayBucket[] = ['running', 'problem', 'not_finished', 'manual', 'clear', 'completed'];
const WRITING_BUCKETS: BatchDisplayBucket[] = ['completed', 'partial', 'failed', 'not_finished', 'running'];
type StatusLabels = Partial<Record<BatchDisplayBucket, string>>;

export function BatchRowConclusion({row, includeReason = true, statusLabels}: {row: BatchResultRow; includeReason?: boolean; statusLabels?: StatusLabels}) {
  const bucket = row.display_bucket;
  if (row.result_kind === 'writing') {
    return <Badge variant={bucket ? resultColor[bucket] : 'secondary'}>{row.display}</Badge>;
  }
  const code = bucket && {problem: 'issue', manual: 'manual_required', clear: 'no_concern', not_finished: 'not_checked',
    running: null, completed: null, partial: null, failed: null}[bucket] as import('@/lib/report-blueprint').ReportStatus | null;
  const label = bucket ? (code && row.check_labels?.[code]) || statusLabels?.[bucket] || runStatusLabel(statusKey[bucket]) : null;
  const author = row.effective_conclusion?.label || (row.view?.state === 'done' ? row.view.conclusion?.value : null);
  const completion = row.result_completion;
  const notes = new Set<string>();
  if (includeReason && row.result_unverified) {
    if (row.reasons?.[0]) notes.add(row.reasons[0]);
  } else if (includeReason && bucket && !['clear', 'completed', 'running'].includes(bucket)) {
    if (bucket === 'problem') {
      const additionalNote = additionalCheckNote(completion?.state === 'incomplete',
        !!completion?.manual_count || completion?.state === 'coverage_unknown',
        {unfinished: row.check_labels?.not_checked || statusLabels?.not_finished,
          manual: row.check_labels?.manual_required || statusLabels?.manual});
      if (additionalNote) notes.add(additionalNote);
    }
    const reason = row.material_gap_notes?.join('。') || completion?.reader_attention?.find(item => item.group === 'coverage')?.text
      || (bucket === 'not_finished' ? '请查看这份结果的未完成原因。' : undefined);
    if (reason) notes.add(reason);
  }
  return <div className="space-y-1">
    {bucket && label ? <Badge variant={resultColor[bucket]}>{label}</Badge> : <span>—</span>}
    {author && author !== label && (row.effective_conclusion || !isPlatformResultState(author)) && <p className="text-xs">{author}</p>}
    {notes.size > 0 && <p className="text-xs text-muted-foreground">{[...notes].join('，')}</p>}
  </div>;
}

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
  return detail ? <RunResultRenderer detail={detail} statusInHeader /> : <p role="status">正在读取…</p>;
}

/** The list has one row per object. Exports retain the confirmed author shape. */
export function BatchResultTable({ runId, legacyDetail, legacyDetailAvailable = false, refreshKey, onOverviewChange, onWritingCountsChange, initialDisplay = null, onDisplayChange, statusLabels }: {
  legacyDetailAvailable?: boolean;
  statusLabels?: StatusLabels;
  initialDisplay?: BatchDisplayBucket | null; onDisplayChange?: (display: BatchDisplayBucket | null) => void;
  onOverviewChange?: (overview: ReactNode) => void;
  onWritingCountsChange?: (counts: BatchWritingCounts | null) => void;
  runId: string; refreshKey?: unknown;
  legacyDetail: (row: BatchResultRow) => ReactNode;
}) {
  const [data, setData] = useState<BatchResultView | null>(null);
  const [display, setDisplay] = useState<BatchDisplayBucket | null>(initialDisplay);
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
      const value = await getResultViewItems(runId, { offset, limit: PAGE, display_bucket: display, ...(onlyPending ? {only_pending:true} : {}) });
      if (number === request.current) {
        if (offset > 0 && offset >= value.filtered) {
          setOffset(value.filtered ? Math.floor((value.filtered - 1) / PAGE) * PAGE : 0);
          return;
        }
        setData(value); setError("");
        setOpen(current => current ? value.rows.find(row => row.item_index === current.item_index) ?? null : null);
      }
    } catch (error) {
      if (number === request.current) {
        if (error instanceof ApiRequestError && [403, 404].includes(error.status)) { setData(null); setOpen(null); }
        setError("读取结果失败，请刷新后重试。");
      }
    } finally {
      if (number === request.current) pending.current = null;
    }
  }, [runId, offset, display, onlyPending]);
  const pick = useCallback((value: BatchDisplayBucket | null) => { setDisplay(value); setOffset(0); onDisplayChange?.(value); }, [onDisplayChange]);
  useEffect(() => {
    onOverviewChange?.(data ? <BatchResultOverview data={data} display={display} pick={pick} statusLabels={statusLabels} /> : null);
  }, [data, display, pick, onOverviewChange, statusLabels]);
  useEffect(() => () => onOverviewChange?.(null), [onOverviewChange]);
  useEffect(() => {
    onWritingCountsChange?.(data?.result_kind === 'writing' ? {
      completed: data.counts.clear || 0, running: data.counts.running || 0, unfinished: data.counts.not_finished || 0,
      partial: data.counts.partial || 0, failed: data.counts.failed || 0,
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
  const writing = data.result_kind === 'writing';
  const hasReviewCounts = !writing && data.rows.some(row => row.review_pending_count !== undefined);
  const hasScopeReviews = !writing && !!data.scope_reviews;
  const openIndex = open ? data.rows.findIndex(row => row.item_index === open.item_index) : -1;
  async function exportRows() {
    try { downloadBlob(await downloadResultView(runId, {display_bucket: display, ...(onlyPending ? {only_pending:true} : {})}), '筛选明细.xlsx'); }
    catch { setError('导出失败，请稍后重试。'); }
  }
  return <section className="space-y-3" data-testid="batch-result-table">
    {!onOverviewChange && <BatchResultOverview data={data} display={display} pick={pick} statusLabels={statusLabels} />}
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-base font-semibold">逐份结果</h2>
      {!writing && <label className="ml-auto flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyPending} onChange={e => {setOnlyPending(e.target.checked);setOffset(0);}}/>只看未处理</label>}
      <Button size="sm" variant="outline" onClick={() => void exportRows()}>导出筛选明细</Button></div>
    <div className="overflow-x-auto rounded-md border border-faint">
      <table className="w-full border-collapse text-sm">
        <thead><tr className="bg-secondary text-left">
          <th className="whitespace-nowrap px-3 py-2">资料</th>
          <th className="whitespace-nowrap px-3 py-2">{writing ? '状态' : '结论'}</th>
          <th className="px-3 py-2">{writing ? '结果摘要' : '主要问题'}</th>
          {hasScopeReviews && <th className="whitespace-nowrap px-3 py-2">范围未能确认</th>}
          {hasReviewCounts && <th className="whitespace-nowrap px-3 py-2">未处理</th>}<th className="whitespace-nowrap px-3 py-2">用时</th><th className="px-3 py-2"><span className="sr-only">查看</span></th>
        </tr></thead>
        <tbody>{data.rows.map(row => <tr key={row.item_index} tabIndex={0} className="cursor-pointer border-t border-faint align-top hover:bg-secondary/60"
            onClick={() => setOpen(row)} onKeyDown={e => { if (e.key === "Enter") setOpen(row); }}>
          <td className="whitespace-nowrap px-3 py-2">{row.label}</td>
          <td className="px-3 py-2 font-medium"><BatchRowConclusion row={row} statusLabels={statusLabels || data.status_labels} /></td>
          <td className="px-3 py-2 leading-6">{writing ? row.summary : row.representative_issue}</td>
          {hasScopeReviews && <td className="whitespace-nowrap px-3 py-2">{row.scope_reviews ? scopeReviewText(row.scope_reviews) : '—'}</td>}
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
            {open && <BatchRowConclusion row={open} includeReason={false} statusLabels={statusLabels || data.status_labels} />}
          </SheetTitle>
          <div className="flex shrink-0 items-center gap-2">
            <Button type="button" variant="outline" size="sm" disabled={openIndex <= 0} onClick={() => setOpen(data.rows[openIndex - 1])}>‹ 上一份</Button>
            <span className="text-xs text-muted-foreground">{openIndex >= 0 ? `第 ${data.offset + openIndex + 1} / ${data.filtered} 份` : '当前记录不在本页'}</span>
            <Button type="button" variant="outline" size="sm" disabled={openIndex < 0 || openIndex >= data.rows.length - 1} onClick={() => setOpen(data.rows[openIndex + 1])}>下一份 ›</Button>
            {open?.child_run_id && <Button asChild variant="outline" size="icon" className="size-9"><a aria-label="在新页面打开" title="在新页面打开" href={`/skill-runs/${encodeURIComponent(open.child_run_id)}`} target="_blank" rel="noopener noreferrer"><ExternalLink aria-hidden="true"/></a></Button>}
          </div>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pb-6 pt-4">
          {open?.result_unverified ? <p>{open.reasons?.[0]}</p>
            : open ? (legacyDetailAvailable && open.review_scope === 'table_item' ? legacyDetail(open) : open.child_run_id ? <ChildResult key={open.child_run_id} runId={open.child_run_id} /> : open.state === "legacy" ? <LegacyRunResult runId={runId} unavailableReason="未记录子运行编号，无法读取原始结果。" /> : legacyDetail(open)) : null}
        </div>
      </SheetContent>
    </Sheet>
  </section>;
}

function scopeReviewText({reviewed, unreviewed}: NonNullable<BatchResultView['scope_reviews']>) {
  return `已复核 ${reviewed} 个 · 未复核 ${unreviewed} 个`;
}

/** Same counts/filter controls in the result header, and in standalone trial summaries. */
export function BatchResultOverview({data, display, pick, statusLabels}: {data: BatchResultView; display: BatchDisplayBucket | null; pick: (value: BatchDisplayBucket | null) => void; statusLabels?: StatusLabels}) {
  const counts = data.display_counts ?? {};
  const buckets = (data.result_kind === 'writing' ? WRITING_BUCKETS : CHECK_BUCKETS)
    .filter(bucket => bucket === display || !!counts[bucket]);
  return <div className="space-y-1"><div className="flex gap-2 overflow-x-auto py-1" role="group" aria-label="按结果筛选" data-testid="batch-result-overview">
    <Button size="sm" aria-pressed={display === null} variant={display === null ? 'default' : 'outline'} onClick={() => pick(null)}>全部 {data.display_total ?? data.total}</Button>
    {buckets.map(bucket => (
      <Button key={bucket} size="sm" aria-pressed={display === bucket} variant={display === bucket ? 'default' : 'outline'} onClick={() => pick(bucket)}>
        {(data.result_kind === 'writing' ? data.status_labels?.[bucket] : statusLabels?.[bucket] || data.status_labels?.[bucket])
          || runStatusLabel(statusKey[bucket])} {counts[bucket] || 0}
      </Button>
    ))}
  </div>{data.scope_reviews && <p className="text-sm text-muted-foreground">范围未能确认 · {scopeReviewText(data.scope_reviews)}</p>}</div>;
}
