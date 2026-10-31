"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { getResultView, getResultViewItems, type AuthorResultView, type BatchResultRow, type BatchResultView } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from "@/components/ui/sheet";
import {CheckCompletion} from "@/components/skill-run/CheckCompletion";
import { runDuration } from "@/components/skill-run/runProcess";
import { AuthorResult } from "./AuthorResult";

const PAGE = 50;

function cell(row: BatchResultRow, key: string) {
  const field = row.view?.fields.find(f => f.key === key);
  const section = row.view?.sections.find(s => s.key === key);
  const value = field ? field.value : section?.text;
  const text = Array.isArray(value) ? value.join("、") : String(value || "");
  return text.length > 120 ? text.slice(0, 120) + "…" : text;
}

function edited(row: BatchResultRow) {
  const view = row.view;
  return !!view && !!(view.conclusion?.edit || view.fields.some(f => f.edit) || view.sections.some(s => s.edit));
}

function ChildAuthorResult({ runId }: { runId: string }) {
  const [view, setView] = useState<AuthorResultView | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let current = true;
    setView(null); setFailed(false);
    getResultView(runId).then(value => { if (current) value.source === "author" ? setView(value) : setFailed(true); })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [runId]);
  if (failed) return <p role="alert">读取这一份结果失败，请关闭后重试。</p>;
  return view ? <AuthorResult runId={runId} view={view} onChange={setView} /> : <p role="status">正在读取…</p>;
}

/** One table, one row per object; author columns when the skill has a confirmed shape. */
export function BatchResultTable({ runId, legacyDetail, refreshKey, onOverviewChange, initialDisplay = null, onDisplayChange }: {
  initialDisplay?: string | null; onDisplayChange?: (display: string | null) => void;
  onOverviewChange?: (overview: ReactNode) => void;
  runId: string; refreshKey?: unknown;
  legacyDetail: (row: BatchResultRow) => ReactNode;
}) {
  const [data, setData] = useState<BatchResultView | null>(null);
  const [display, setDisplay] = useState<string | null>(initialDisplay);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<BatchResultRow | null>(null);
  const request = useRef(0);
  const pending = useRef<string | null>(null);
  const load = useCallback(async () => {
    // A refresh while the same page is still loading waits for that answer: a read slower than the poll
    // must not be overtaken and discarded every time, or the table never appears. A new page or filter still wins.
    const key = `${runId}:${offset}:${display}`;
    if (pending.current === key) return;
    pending.current = key;
    const number = ++request.current;
    try {
      const value = await getResultViewItems(runId, { offset, limit: PAGE, display });
      if (number === request.current) { setData(value); setError(""); }
    } catch {
      if (number === request.current) setError("读取结果失败，请稍后重试。");
    } finally {
      if (number === request.current) pending.current = null;
    }
  }, [runId, offset, display]);
  const pick = useCallback((value: string | null) => { setDisplay(value); setOffset(0); onDisplayChange?.(value); }, [onDisplayChange]);
  useEffect(() => {
    onOverviewChange?.(data ? <BatchResultOverview data={data} display={display} pick={pick} /> : null);
  }, [data, display, pick, onOverviewChange]);
  useEffect(() => () => onOverviewChange?.(null), [onOverviewChange]);
  // The page that owns the batch already polls while it runs; each of its refreshes reloads this table.
  useEffect(() => { void load(); }, [load, refreshKey]);
  if (error && !data) return <p role="alert">{error}</p>;
  if (!data) return <p role="status">正在读取结果…</p>;
  const shape = data.shape;
  const authorColumns = shape ? (shape.kind === "row" ? shape.fields.map(f => ({ key: f.key, label: f.label })) : shape.sections.map(s => ({ key: s.key, label: s.title })))
    : [{ key: "summary", label: "问题摘要" }];
  const columns = [authorColumns.find(c => /问题|风险|异常/.test(c.label)) || authorColumns[0]].filter(Boolean);
  return <section className="space-y-3" data-testid="batch-result-table">
    {!onOverviewChange && <BatchResultOverview data={data} display={display} pick={pick} />}
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-base font-semibold">逐份结果</h2>
      <select aria-label="按结论筛选" className="h-9 rounded-lg border border-input bg-background px-3 text-sm" value={display || ''} onChange={e => pick(e.target.value || null)}>
        <option value="">结论：全部</option>{Object.keys(data.counts).map(label => <option key={label} value={label}>{label}</option>)}
      </select></div>
    <div className="overflow-x-auto rounded-md border border-faint">
      <table className="w-full border-collapse text-sm">
        <thead><tr className="bg-secondary text-left">
          <th className="whitespace-nowrap px-3 py-2">对象</th>
          <th className="whitespace-nowrap px-3 py-2">{shape?.conclusion?.label || "判断结论"}</th>
          {columns.map(c => <th key={c.key} className="px-3 py-2">存在问题摘要</th>)}
          <th className="whitespace-nowrap px-3 py-2">用时</th><th className="px-3 py-2"><span className="sr-only">查看</span></th>
        </tr></thead>
        <tbody>{data.rows.map(row => <tr key={row.item_index} tabIndex={0} className="cursor-pointer border-t border-faint align-top hover:bg-secondary/60"
            onClick={() => setOpen(row)} onKeyDown={e => { if (e.key === "Enter") setOpen(row); }}>
          <td className="whitespace-nowrap px-3 py-2">{row.label}</td>
          <td className="whitespace-nowrap px-3 py-2 font-medium">{row.display}</td>
          {columns.map(c => <td key={c.key} className="px-3 py-2 leading-6">{c.key === "summary" ? (row.summary || (row.reasons || []).join("；")) : cell(row, c.key)}</td>)}
          <td className="whitespace-nowrap px-3 py-2">{runDuration(row.duration_ms)}</td>
          <td className="whitespace-nowrap px-3 py-2"><button type="button" className="text-primary underline" onClick={e => { e.stopPropagation(); setOpen(row); }}>查看</button>{edited(row) ? <span className="ml-2 text-xs text-warning-fg">已修改</span> : null}</td>
        </tr>)}</tbody>
      </table>
    </div>
    {data.filtered > PAGE ? <div className="flex items-center gap-2 text-sm">
      <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>上一页</Button>
      <span>{offset + 1}–{Math.min(offset + PAGE, data.filtered)} / {data.filtered}</span>
      <Button size="sm" variant="outline" disabled={offset + PAGE >= data.filtered} onClick={() => setOffset(offset + PAGE)}>下一页</Button>
    </div> : null}
    {error ? <p role="alert" className="text-sm">{error}</p> : null}
    <Sheet open={open !== null} onOpenChange={value => { if (!value) { setOpen(null); void load(); } }}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-3xl">
        <SheetHeader><SheetTitle>{open?.label} 的完整结果</SheetTitle>
          <SheetDescription>{open?.display}</SheetDescription></SheetHeader>
        <div className="space-y-3 px-4 pb-6">{open?.child_run_id ? <a className="text-sm text-primary underline" href={`/skill-runs/${encodeURIComponent(open.child_run_id)}`}>打开结果页</a> : null}{open?.result_completion && !open.view && <CheckCompletion value={open.result_completion} />}{open ? (open.view && open.child_run_id ? <ChildAuthorResult runId={open.child_run_id} /> : legacyDetail(open)) : null}</div>
      </SheetContent>
    </Sheet>
  </section>;
}

/** Same counts/filter controls in the result header, and in standalone trial summaries. */
export function BatchResultOverview({data, display, pick}: {data: BatchResultView; display: string | null; pick: (value: string | null) => void}) {
  const done = data.completion_counts ? data.total - data.completion_counts.processing : data.total - (data.counts['运行中'] || 0);
  const c = data.completion_counts;
  // "manual" counts objects with any manual item; the conclusion filter only counts manual conclusions.
  const conclusions = c && typeof c.manual_conclusion === 'number' && c.manual_conclusion < c.manual ? c.manual_conclusion : null;
  const manual = c && conclusions !== null ? `份有需人工核对的内容（其中 ${conclusions} 份结论待人工判断，${c.manual - conclusions} 份结论已出、个别项需人工）` : '份需人工判断';
  const notices = c ? [[c.manual, manual], [c.incomplete, '份没查完'], [c.coverage_unknown, '份无法确认是否查全']].filter(([n]) => Number(n) > 0).map(([n, label]) => `${n} ${label}`) : [];
  return <div className="space-y-3" data-testid="batch-result-overview">
    {notices.length ? <p role="status">{notices.join('，')}；请逐份查看原因，补资料或人工核对，已保存的报告不会自动重跑。</p> : null}
    <div className="space-y-1">
      <div className="flex justify-between text-sm"><span>{data.completion_counts ? "已处理" : "已保存"} {done} / {data.total}{data.unfinished ? " · 已出的结果先显示" : ""}</span>
        {data.unfinished ? <span className="text-muted-foreground">可以离开，回来在运行记录里查看</span> : null}</div>
      <div className="h-2 overflow-hidden rounded-full bg-secondary"><div className="h-2 bg-primary" style={{ width: `${data.total ? Math.round(done * 100 / data.total) : 0}%` }} /></div>
    </div>
    <div className="flex flex-wrap gap-2" role="group" aria-label="按结论筛选">
      <Button size="sm" variant={display === null ? "default" : "outline"} onClick={() => pick(null)}>全部 {data.total}</Button>
      {Object.entries(data.counts).map(([label, count]) => <Button key={label} size="sm" variant={display === label ? "default" : "outline"}
        onClick={() => pick(label)}>{label} {count}</Button>)}
    </div>
  </div>;
}
