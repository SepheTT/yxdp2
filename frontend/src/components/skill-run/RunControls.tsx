"use client";
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { cancelSkillRun, getSkillRunControls, rerunSkillRun, type SkillRunControls } from '@/lib/api';
import { normalizeRunReturnHref, skillRunDetailHref } from '@/lib/skill-studio-navigation';
import { isTerminalSkillRunStatus } from './skillRunStatus';

export function RunControls({ runId, status, onRefresh, stopOnly = false }: { stopOnly?: boolean; runId: string; status: string; onRefresh: () => void }) {
  const [controls, setControls] = useState<SkillRunControls | null>(null);
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nextRun, setNextRun] = useState<string | null>(null);
  const [returnTo, setReturnTo] = useState('/skill-runs');
  const load = useCallback(async () => {
    try { setControls(await getSkillRunControls(runId)); }
    catch (caught) { setControls(null); setError(caught instanceof Error ? caught.message : '加载操作权限失败，请刷新重试。'); }
  }, [runId]);
  useEffect(() => {
    setControls(null); setError(null); setStopping(false); setNextRun(null);
    const query = new URLSearchParams(window.location.search);
    setReturnTo(normalizeRunReturnHref(query.get('returnTo') || query.get('return_to')));
  }, [load]);
  useEffect(() => { void load(); }, [status, load]);
  const terminal = isTerminalSkillRunStatus(controls?.status || status);
  useEffect(() => {
    if (terminal) { setStopping(false); return; }
    if (!stopping && !controls?.stop_requested) return;
    const timer = window.setInterval(() => { onRefresh(); void load(); }, 2000);
    return () => window.clearInterval(timer);
  }, [terminal, stopping, controls?.stop_requested, onRefresh, load]);
  async function act() {
    setBusy(true); setError(null); setNextRun(null);
    try {
      if (terminal) { const result = await rerunSkillRun(runId); setNextRun(result.run_id); }
      else { await cancelSkillRun(runId); setStopping(true); onRefresh(); await load(); }
    } catch (caught) { setError(caught instanceof Error ? caught.message : terminal ? '重跑失败，请重试。' : '停止失败，请重试。'); }
    finally { setBusy(false); }
  }
  if (stopOnly && terminal) return controls?.process_notice ? <section aria-label="运行过程说明" className="mb-4 text-sm text-muted-foreground">
    <p role="status">{controls.process_notice}。{controls.replay_reason}</p>
  </section> : null;
  const reason = terminal ? controls?.rerun_reason : controls?.stop_reason;
  return <section aria-label="运行操作" className="mb-4 flex flex-wrap items-center gap-3">
    {!stopOnly && <Button asChild variant="outline"><Link href={returnTo}>返回</Link></Button>}
    <Button variant="outline" disabled={busy || stopping || !!controls?.stop_requested && !terminal || !(terminal ? controls?.can_rerun : controls?.can_stop)} onClick={() => void act()}>
      {terminal ? busy ? '正在重跑…' : '重跑' : busy || stopping || controls?.stop_requested ? '正在停止…' : '停止'}
    </Button>
    {!stopOnly && controls?.chat_session_id && <Link className="text-primary underline" href={`/chat/${encodeURIComponent(controls.chat_session_id)}`}>打开原对话</Link>}
    {controls?.process_notice && <p role="status" className="w-full text-sm text-muted-foreground">{controls.process_notice}。{controls.replay_reason}</p>}
    {reason && <p className="text-sm text-muted-foreground">{reason}</p>}
    {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
    {error && !controls && <Button variant="outline" onClick={() => { setError(null); void load(); }}>重试加载操作</Button>}
    {nextRun && <p role="status" className="text-sm">已创建新的运行。<Link className="text-primary underline" href={skillRunDetailHref(nextRun, returnTo)}>查看新运行</Link></p>}
  </section>;
}
