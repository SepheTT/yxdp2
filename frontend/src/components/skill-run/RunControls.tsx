"use client";
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { cancelSkillRun, getSkillRunControls, rerunSkillRun, retrySkillRunPreparation, type SkillRunControls } from '@/lib/api';
import { normalizeRunReturnHref, skillRunDetailHref } from '@/lib/skill-studio-navigation';
import { isTerminalSkillRunStatus } from './skillRunStatus';

export function RunControls({ runId, status, onRefresh, stopOnly = false, preparationRetry = 'show' }: { preparationRetry?: 'show' | 'hide' | 'only'; stopOnly?: boolean; runId: string; status: string; onRefresh: () => void }) {
  const router = useRouter();
  const [confirmRetry, setConfirmRetry] = useState(false);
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
  async function retryPreparation() {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      const result = await retrySkillRunPreparation(runId);
      router.push(skillRunDetailHref(result.run_id, returnTo));
    } catch (caught) { setError(caught instanceof Error ? caught.message : '重试失败，请稍后重试。'); }
    finally { setBusy(false); setConfirmRetry(false); }
  }
  if (preparationRetry === 'only' && !controls?.can_retry_preparation || preparationRetry === 'hide' && controls?.can_retry_preparation) return null;
  if (stopOnly && terminal && !controls?.can_retry_preparation) return controls?.process_notice ? <section aria-label="运行过程说明" className="mb-4 text-sm text-muted-foreground">
    <p role="status">{controls.process_notice}。{controls.replay_reason}</p>
  </section> : null;
  if (terminal && controls?.can_retry_preparation) return <section aria-label="准备未完成" className="my-3 flex flex-wrap items-center gap-3 rounded-md border border-warning-border bg-warning-bg p-4">
    <p className="text-sm">部分资料准备未完成，上次请求是否送达暂时无法确认。</p>
    <Button variant="outline" disabled={busy} onClick={() => setConfirmRetry(true)}>{busy ? '正在重试…' : '重试'}</Button>
    {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
    <AlertDialog open={confirmRetry} onOpenChange={setConfirmRetry}><AlertDialogContent>
      <AlertDialogHeader><AlertDialogTitle>确定重试？</AlertDialogTitle>
        <AlertDialogDescription>上次请求是否送达未知，重试可能产生一次重复费用。确定重试？</AlertDialogDescription>
      </AlertDialogHeader>
      <p className="text-sm text-muted-foreground">已完成的准备会保留，并生成一条新运行记录。后续判断仍按原流程执行并可能产生费用。</p>
      <AlertDialogFooter><AlertDialogCancel disabled={busy}>取消</AlertDialogCancel>
        <AlertDialogAction disabled={busy} onClick={() => void retryPreparation()}>确认重试</AlertDialogAction>
      </AlertDialogFooter>
    </AlertDialogContent></AlertDialog>
  </section>;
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
