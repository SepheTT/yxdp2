"use client";
import { useEffect, useState } from 'react';
import { AdminTechnicalDetails } from '@/components/shared/AdminTechnicalDetails';
import { Button } from '@/components/ui/button';
import { listPendingEncounterTrials } from '@/lib/api';

export function PendingEncounterTrials() {
  const [items, setItems] = useState<Awaited<ReturnType<typeof listPendingEncounterTrials>>['items']>([]);
  const [error, setError] = useState(''), [loading, setLoading] = useState(true), [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let live = true; setLoading(true); setError('');
    void listPendingEncounterTrials().then(value => { if (live) setItems(value.items); })
      .catch(() => { if (live) setError('暂时无法读取待核对列表，请重试。'); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [refresh]);
  return <section aria-label="待核对的病历能力试跑" className="mt-6 space-y-3 rounded-md border p-4">
    <h2 className="font-medium">待核对的病历能力试跑</h2>
    <Button variant="outline" size="sm" onClick={() => setRefresh(value => value + 1)}>刷新待核对列表</Button>
    {error ? <p role="alert">{error}</p> : loading ? <p role="status">正在加载…</p> : !items.length ? <p>暂无待核对试跑。</p> :
      <ul className="space-y-2">{items.map(item => {
        const query = new URLSearchParams({ version_id: item.version_id, returnTo: '/platform-config/encounter-trials' });
        const href = `/skills/${encodeURIComponent(item.skill_id)}/trials/${encodeURIComponent(item.run_id)}?${query}`;
        const timestamp = item.trial_created_at ? new Date(item.trial_created_at) : null;
        return <li key={item.version_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-faint py-2 last:border-0">
          <a className="underline" href={href}>{item.skill_name} · 查看并核对</a>
          {timestamp && Number.isFinite(timestamp.getTime()) && <time dateTime={item.trial_created_at ?? undefined} className="text-sm text-muted-foreground">
            {timestamp.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}
          </time>}
          {item.object_display_name && <span className="text-sm text-muted-foreground">{item.object_display_name}</span>}
          {item.version_label && <AdminTechnicalDetails>{() => <code className="break-all">{item.version_label}</code>}</AdminTechnicalDetails>}
        </li>;
      })}</ul>}
  </section>;
}
