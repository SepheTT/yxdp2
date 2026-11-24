"use client";
import { useEffect, useState } from 'react';
import { Badge } from '@/components/ui/badge';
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
    <p className="text-sm text-muted-foreground">打开版本查看病历事实与出处，核对后批准；发布仍由现有入口完成。</p>
    <Button variant="outline" size="sm" onClick={() => setRefresh(value => value + 1)}>刷新待核对列表</Button>
    {error ? <p role="alert">{error}</p> : loading ? <p role="status">正在加载…</p> : !items.length ? <p>暂无待核对试跑。</p> :
      <ul className="space-y-2">{items.map(item => {
        const query = new URLSearchParams({ version_id: item.version_id, returnTo: '/platform-config/encounter-trials' });
        const href = `/skills/${encodeURIComponent(item.skill_id)}/trials/${encodeURIComponent(item.run_id)}?${query}`;
        return <li key={item.version_id} className="flex items-center gap-3">
          <Badge variant="outline">待核对</Badge>
          <a className="underline" href={href}>{item.skill_name}{item.version_label && ` · ${item.version_label}`} · 查看并核对</a>
        </li>;
      })}</ul>}
  </section>;
}
