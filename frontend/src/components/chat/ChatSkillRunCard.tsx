'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { RunResultStatusBadge } from '@/components/shared/RunResultStatusBadge';
import { getRunResultStatus } from '@/lib/run-result-status';
import { ApiRequestError, cancelSkillRun, getChatSkillRunCard, getUnifiedSkillRunDetail, type ChatSkillRunCardData } from '@/lib/api';
import { batchResultKind, exportRunExcel } from '@/components/skill-run/runResultActions';
import { ChatFailureMessage } from './ChatFailureMessage';

const active = (card: ChatSkillRunCardData) => ['pending', 'queued', 'running', 'retrying', 'cancelling'].includes(card.status);
export function ChatSkillRunCard({ initialCard, sessionId }: { initialCard: ChatSkillRunCardData; sessionId: string }) {
  const [card, setCard] = useState(initialCard), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const [readError, setReadError] = useState<'forbidden' | 'missing' | 'temporary' | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  useEffect(() => { setCard(initialCard); }, [initialCard]);
  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    const refresh = async () => {
      try { const next = await getChatSkillRunCard(sessionId, initialCard.run_id); if (live) { setCard(next); setReadError(null); } }
      catch (reason) { if (live) {
        const unavailable = reason instanceof ApiRequestError && [403, 404].includes(reason.status);
        if (unavailable && timer) window.clearInterval(timer);
        setReadError(reason instanceof ApiRequestError && reason.status === 403 ? 'forbidden'
          : reason instanceof ApiRequestError && reason.status === 404 ? 'missing' : 'temporary');
      } }
    };
    // Every mount revalidates ACL, including terminal reports. Only active cards keep polling.
    void refresh();
    timer = active(card) ? window.setInterval(() => void refresh(), 2000) : undefined;
    return () => { live = false; if (timer) window.clearInterval(timer); };
  }, [sessionId, initialCard.run_id, card.status, refreshKey]);
  const stop = async () => { setBusy(true); setError(''); try {
    await cancelSkillRun(card.run_id);
    setCard(await getChatSkillRunCard(sessionId, card.run_id));
  } catch { setError('停止未确认，请重试'); } finally { setBusy(false); } };
  const completedCheck = card.status === 'success' && card.result_kind === 'check';
  const partial = card.status === 'success' && card.progress_label === '部分完成';
  const detailNote = card.result_kind === 'check' && (!card.counts || card.counts.unit === 'item')
    ? getRunResultStatus(card)?.detailNote : undefined;
  const stats = completedCheck && card.counts ? [
    ['问题', card.counts.issues], ['需人工', card.counts.manual], ['未查完', card.counts.unfinished],
  ].filter(([, value]) => value !== null && value !== undefined).map(([label, value]) => `${label} ${value}`) : [];
  return <section aria-label="能力运行结果" className="space-y-2 rounded-lg border border-faint bg-surface-raised p-4">
    <div className="flex items-center justify-between gap-2"><strong>{readError === 'forbidden' || readError === 'missing' ? '能力运行' : card.title === '技能运行' ? '能力运行' : card.title}</strong>{readError === 'forbidden' || readError === 'missing' ? <span role="status" className="text-sm text-muted-foreground">{readError === 'forbidden' ? '当前无权查看此运行' : '此运行不存在或已删除'}</span> : partial ? <Badge variant="warning">{card.progress_label}</Badge> : <RunResultStatusBadge run={card} />}</div>
    {readError !== 'forbidden' && readError !== 'missing' ? <>
      {card.status === 'failed' && card.failure_summary ? <div className="text-danger-fg"><ChatFailureMessage status={card.status} error={card.failure_summary} stage={card.failure_stage} /></div> : null}
      {stats.length && card.counts ? <p className="text-sm">{stats.join(' · ')} {({ item: '项', record: '份', object: '个对象' })[card.counts.unit]}</p> : null}
      {detailNote ? <p className="text-sm text-muted-foreground">{detailNote}</p> : null}
      {(completedCheck || partial) && card.coverage_note ? <p className="text-sm text-muted-foreground">{card.coverage_note}</p> : null}
      {completedCheck && card.issues_preview?.length ? <ul className="space-y-1 text-sm">{card.issues_preview.slice(0, 2).map((issue, i) => <li key={i}><Link className="underline" href={issue.report_href}>{issue.kind === 'manual' ? '需人工 · ' : ''}{issue.title}</Link></li>)}</ul> : null}
      <div className="flex flex-wrap gap-2">
        {card.report_href ? <Button variant="outline" size="sm" asChild><Link href={card.report_href}>查看完整报告</Link></Button> : null}
        {card.report_href && (card.can_continue || card.can_rerun) ? <Button variant="outline" size="sm" asChild><Link href={card.report_href}>{card.can_continue ? '去报告继续' : '去报告重新运行'}</Link></Button> : null}
        {card.can_export ? <Button variant="outline" size="sm" disabled={busy || Boolean(readError)} onClick={async () => {
          setBusy(true); setError(''); try { const detail = await getUnifiedSkillRunDetail(card.run_id); await exportRunExcel(card.run_id, batchResultKind(detail)); }
          catch { setError('导出失败或权限已变化，请重新打开报告核对'); } finally { setBusy(false); }
        }}>导出</Button> : <span className="self-center text-xs text-muted-foreground">导出与产物请在完整报告查看</span>}
        {card.can_cancel ? <Button variant="outline" size="sm" disabled={busy || Boolean(readError)} onClick={() => void stop()}>停止任务</Button> : null}
      </div>
    </> : null}
    {readError === 'temporary' ? <div role="alert" className="flex items-center gap-2 text-sm text-danger-fg"><span>暂时读取失败，请重试</span><Button type="button" variant="outline" size="sm" onClick={() => setRefreshKey(key => key + 1)}>重试</Button></div> : null}
    {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
  </section>;
}
