"use client";
import {createContext, useContext, useEffect, useState, useCallback, useId, type ReactNode} from 'react';
import {getItemReviews, saveItemReview, downloadResultView, ApiRequestError, type ItemReview, type ItemReviewsValue, type ItemReviewStatus} from '@/lib/api';
import {Button} from '@/components/ui/button';
import {downloadBlob} from '@/lib/artifact-export';
import {displayFindingProse} from '@/components/skill-run/packet-result-model';

export const reviewStatusLabels: Record<ItemReviewStatus, string> = {
  pending:'待处理', confirmed:'已确认问题', dismissed:'不是问题', resolved:'已处理',
};
export const scopeReviewStatusLabels: Record<ItemReviewStatus, string> = {
  pending:'未复核', confirmed:'属于检查范围', dismissed:'不属于检查范围', resolved:'暂不确定',
};
type Context = {value: ItemReviewsValue | null; prefix: string; save: (item: ItemReview, status: ItemReviewStatus, note: string) => Promise<void>};
const ReviewContext = createContext<Context | null>(null);

/** Select the review wrapper; individual reports retain their own item visibility policy. */
export function hasReviewableReport(report: unknown): boolean {
  const value = report as {schema_version?: string; encounter_ref?: unknown; issues?: unknown; record_writing?: unknown} | null | undefined;
  return !!value && !value.record_writing && (['check_items/v1','check_runner/v1'].includes(value.schema_version || '')
    || !!value.encounter_ref && !!value.issues);
}

export function ItemReviewProvider({runId, itemIndex, children, reportHash, fallback = false, enabled = true, hidePendingCount = false}: {
  runId: string; itemIndex?: number; reportHash?: string; children: ReactNode; fallback?: boolean; enabled?: boolean; hidePendingCount?: boolean;
}) {
  // A different report must never briefly show the previous report's handling state.
  return enabled ? <ReviewSession key={`${runId}:${itemIndex ?? ''}:${reportHash || ''}`} reportHash={reportHash} runId={runId} itemIndex={itemIndex} fallback={fallback} hidePendingCount={hidePendingCount}>{children}</ReviewSession> : <>{children}</>;
}
function ReviewSession({runId,itemIndex,children,reportHash,fallback,hidePendingCount}: {runId: string; itemIndex?: number; reportHash?: string; children: ReactNode; fallback: boolean; hidePendingCount: boolean}) {
  const [value,setValue] = useState<ItemReviewsValue | null>(null);
  const [error,setError] = useState('');
  const [exporting,setExporting] = useState(false);
  const load = useCallback(async () => {
    try { const next = await getItemReviews(runId,itemIndex);
      if (next.total && (!reportHash || next.report_hash !== reportHash)) {setValue(null);setError('结果已更新，请刷新整个结果页后再复核。');return false;}
      setValue(next); setError(''); return true; }
    catch { setError('复核状态读取失败，请重试读取。'); return false; }
  },[runId,itemIndex,reportHash]);
  useEffect(() => { void load(); },[load]);
  const prefix = itemIndex === undefined ? '' : `table/${itemIndex}/`;
  async function save(item: ItemReview,status: ItemReviewStatus,note: string) {
    try {
      const next = await saveItemReview(runId,{item_key:item.item_key,item_hash:item.item_hash,
        expected_revision:item.revision,status,note,item_index:itemIndex});
      setValue(next);
      window.dispatchEvent(new CustomEvent('result-item-review-changed',{detail:{runId}}));
    } catch (e) {
      if (e instanceof ApiRequestError && e.status === 409) {
        if (await load()) setError('处理记录已更新，本次修改未保存。请核对最新复核状态后再保存。');
        else setError(previous => `本次修改未保存。${previous}`);
        return;
      }
      throw new Error('处理记录未保存，请核对权限后重试。');
    }
  }
  async function exportRows() {
    setExporting(true);
    try { const blob = await downloadResultView(runId); downloadBlob(blob,blob.downloadFilename || '结果与复核状态.xlsx'); }
    catch { setError('导出失败，请稍后重试。'); }
    finally { setExporting(false); }
  }
  return <ReviewContext.Provider value={{value,prefix,save}}>
    {!!value?.total && <section aria-label={hidePendingCount ? '复核与导出' : '复核进度'} className="mb-4 flex flex-wrap items-center gap-3 rounded-md border border-faint bg-secondary/50 px-4 py-3 text-sm">
      {!hidePendingCount && <span>待处理 {value.pending_count} 条 / 共 {value.total} 条</span>}
      {!value.editable && <span className="text-muted-foreground">当前账号只能查看复核记录。</span>}
      {!!value?.total && <Button size="sm" variant="outline" disabled={exporting} onClick={() => void exportRows()}>导出含复核状态的 Excel</Button>}
    </section>}
    {error && <p role="alert" className="mb-4 text-sm text-danger-fg">{error}<Button size="sm" variant="outline" onClick={() => void load()}>重试读取</Button></p>}
    {children}
    {fallback && !!value?.total && <section className="mt-4 space-y-3" aria-label="逐条复核"><h2 className="font-semibold">逐条复核</h2>
      {value.items.map(item => {
        const title = displayFindingProse(item.title), conclusion = displayFindingProse(item.conclusion);
        return <div key={item.item_key} className="rounded-md border border-faint p-3"><h3>{title}</h3>
          {conclusion && conclusion !== title && <p>{conclusion}</p>}
          <ReviewEditor key={`${item.item_hash}:${item.revision}`} item={{...item, title}} context={{value,prefix,save}} />
        </div>;
      })}
    </section>}
  </ReviewContext.Provider>;
}

export function useHasItemReview(paths: string[]) {
  const context = useContext(ReviewContext);
  return !!context?.value?.items.some(item => paths.some(path => item.item_key === context.prefix + path));
}

export function useScopeItemReviews() {
  const context = useContext(ReviewContext);
  return (context?.value?.items || []).flatMap(item => item.scope && context
    ? [{...item, scope:item.scope, path:item.item_key.slice(context.prefix.length)}] : []);
}

/** A path identifies the original finding or the frozen scope group. */
export function ItemReviewControl({path, compact = false, label}: {path: string; compact?: boolean; label?: string}) {
  const context = useContext(ReviewContext);
  const item = context?.value?.items.find(i => i.item_key === context.prefix + path);
  return context && item ? <ReviewEditor key={`${item.item_hash}:${item.revision}`} item={item} context={context} compact={compact} label={label}/> : null;
}
function ReviewEditor({item, context, compact = false, label}: {item: ItemReview; context: Context; compact?: boolean; label?: string}) {
  const id = useId();
  const [status,setStatus] = useState(item.status);
  const [note,setNote] = useState(item.note);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const labels = item.scope ? scopeReviewStatusLabels : reviewStatusLabels;
  async function save() {
    setBusy(true); setError('');
    try { await context.save(item,status,note); }
    catch (e) { setError(e instanceof Error ? e.message : '未能保存，请重试。'); }
    finally { setBusy(false); }
  }
  return <section aria-label={`复核处理：${item.title}${label ? ` · ${label}` : ''}`} className={compact
    ? 'mt-1 space-y-1 text-xs' : 'mt-3 space-y-2 rounded-md border border-faint bg-secondary/50 p-3 text-sm'}>
    <div className="flex flex-wrap items-center gap-2"><span className="font-medium">{label || (compact ? '复核' : '复核处理')}</span>
      {context.value?.editable ? <>
        <label className="sr-only" htmlFor={`${id}-status`}>处理状态</label>
        <select id={`${id}-status`} disabled={busy} value={status} onChange={e => setStatus(e.target.value as ItemReviewStatus)} className={`${compact ? 'h-8' : 'h-9'} rounded-md border border-input bg-background px-2`}>
          {Object.entries(labels).map(([value,label]) => <option key={value} value={value} disabled={!!item.scope && value === 'pending'}>{!item.scope && compact && value === 'confirmed' ? '确认是问题' : label}</option>)}
        </select>
        <label className="sr-only" htmlFor={`${id}-note`}>处理说明</label>
        <input id={`${id}-note`} value={note} disabled={busy} onChange={e => setNote(e.target.value)} maxLength={500} placeholder={compact ? '备注（可选）' : '说明（可选）'} className={`${compact ? 'h-8 min-w-32' : 'h-9 min-w-48'} flex-1 rounded-md border border-input bg-background px-3`}/>
        <Button size="sm" variant="outline" disabled={busy || !!item.scope && status === 'pending' || status === item.status && note.trim() === item.note} onClick={() => void save()}>{busy ? '正在保存…' : '保存处理'}</Button>
      </> : <><span>{labels[item.status]}</span>{item.note && <span className="whitespace-pre-wrap">{item.note}</span>}</>}
    </div>
    {item.review_notice && <p>{item.review_notice}</p>}
    {(!compact || !!item.updated_at) && <p role="status" className="text-xs text-muted-foreground">{item.updated_at ? `${item.user_label} · ${new Date(item.updated_at).toLocaleString('zh-CN',{hour12:false})} 已保存` : '尚未复核'}</p>}
    {error && <p role="alert" className="text-danger-fg">{error}</p>}
    {!!item.history.length && <details><summary className="cursor-pointer text-xs text-muted-foreground">处理记录（{item.history.length}）</summary>
      {item.history.map((h,index) => <p key={index} className="mt-1 whitespace-pre-wrap text-xs">{h.user_label} · {new Date(h.updated_at).toLocaleString('zh-CN',{hour12:false})} · {labels[h.status]}{h.note ? ` · ${h.note}` : ''}{!h.current_result ? '（原结果已变化，此记录未沿用）' : ''}</p>)}
    </details>}
  </section>;
}
