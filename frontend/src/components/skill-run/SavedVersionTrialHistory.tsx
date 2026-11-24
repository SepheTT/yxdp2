"use client";
import {Button} from '@/components/ui/button';
import type {SavedVersionPreviewHistoryItem} from '@/lib/api';
import Link from 'next/link';
import { RunResultStatusBadge } from '@/components/shared/RunResultStatusBadge';
import { RunArchiveAction } from './RunArchiveControls';

export function SavedVersionTrialHistory({items, total, page, pageSize = 20, busy, onPage, hrefForRun, onArchiveChanged}: {
  items: SavedVersionPreviewHistoryItem[]; total: number; page: number; pageSize?: number;
  busy: boolean; onPage: (page: number) => void; hrefForRun: (runId: string) => string;
  onArchiveChanged?: () => void;
}) {
  if (!items.length) return null;
  return <section aria-label="发布前试跑记录" className="space-y-3">
    {items.map(item => {
      const time = item.started_at || item.created_at;
      return <div key={item.run_id} className="flex items-center justify-between gap-3 rounded-md border p-3 text-sm">
        <div className="flex items-center gap-2"><RunResultStatusBadge run={item} />{time ? new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '时间未记录'}</div>
        <div className="flex gap-2">
          <Button asChild variant="outline" size="sm"><Link href={hrefForRun(item.run_id)}>查看这次试跑</Link></Button>
          {item.can_archive && onArchiveChanged &&
            <RunArchiveAction runId={item.run_id} archivedAt={item.archived_at} onChanged={onArchiveChanged} />}
        </div>
      </div>;
    })}
    {total > pageSize && <div className="flex items-center justify-between gap-2">
      <Button variant="outline" size="sm" disabled={busy || page <= 1} onClick={() => onPage(page - 1)}>上一页</Button>
      <span>第 {page} 页 · 共 {total} 次</span>
      <Button variant="outline" size="sm" disabled={busy || page * pageSize >= total} onClick={() => onPage(page + 1)}>下一页</Button>
    </div>}
  </section>;
}
