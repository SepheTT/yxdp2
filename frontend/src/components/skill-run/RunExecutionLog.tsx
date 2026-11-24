"use client";

import { AlertCircle, CheckCircle2, Clock3, Loader2 } from 'lucide-react';
import type { BusinessRunStage, PacketTrialProgress, SkillRunProgressEvent } from '@/lib/api';
import { AdminTechnicalDetails } from '@/components/shared/AdminTechnicalDetails';
import type { BatchProcessProgress } from './batchCompletionCopy';
import {RunStageSummary} from './RunStageSummary';
import { isTerminalSkillRunStatus } from './skillRunStatus';
import { callParameters, phaseElapsed, modelElapsed, groupBusinessProgressEvents, pairProcessCalls, PROCESS_PHASES, runDuration, type ProcessCall } from './runProcess';
export { groupBusinessProgressEvents } from './runProcess';

const labels = { done: '已完成', rejected: '被退回', active: '进行中', unknown: '未确认完成' };
function Icon({ state }: { state: ProcessCall['state'] }) {
  if (state === 'active') return <Loader2 aria-label="进行中" className="size-4 animate-spin" />;
  if (state === 'done') return <CheckCircle2 aria-label="已完成" className="size-4 text-success-fg" />;
  if (state === 'rejected') return <AlertCircle className="size-4 text-warning-fg" />;
  return <Clock3 className="size-4 text-muted-foreground" />;
}
export function RunExecutionLog({ runId, events, runStatus, durationMs, eventCount, batchParent = false, batchProgress, technicalAccess = false, packetProgress, businessStages }: {
  runId: string; events: SkillRunProgressEvent[]; runStatus?: string | null;
  durationMs?: number | null; eventCount?: number; technicalAccess?: boolean; batchParent?: boolean; batchProgress?: BatchProcessProgress; packetProgress?: PacketTrialProgress | null; businessStages?: BusinessRunStage[];
}) {
  const terminal = isTerminalSkillRunStatus(runStatus);
  if (batchProgress) {
    const time = durationMs != null && Number.isFinite(durationMs) && durationMs >= 0 ? runDuration(durationMs) : null;
    // Parent authorization does not grant access to child events or tool calls.
    const batchEvents = events.filter(event => event.run_id === runId && (event.category === 'workflow' || event.category === 'system'));
    return <section className="space-y-2 rounded-[10px] border border-faint bg-surface px-6 py-4" data-testid="run-execution-log">
      <p role="status" className="text-sm">
        {time ? `${terminal ? '共用时' : '已用时'} ${time}，` : ''}{batchProgress.completion}。
      </p>
      {batchProgress.reason && <p className="text-sm text-muted-foreground">{batchProgress.reason}</p>}
      {batchEvents.length > 0 && <AdminTechnicalDetails authorized={technicalAccess} className="border-t border-faint pt-3">
        {() => <ol className="space-y-2">{batchEvents.map(event => (
          <li key={event.event_id || event.seq}>{event.title}{event.summary && <p>{event.summary}</p>}</li>
        ))}</ol>}
      </AdminTechnicalDetails>}
    </section>;
  }

  const visible = events.filter(event => (!batchParent || event.category === 'workflow' || event.category === 'system')
    && (!packetProgress || !['packet_progress', 'packet_stage'].includes(event.event_type)));
  const calls = technicalAccess ? pairProcessCalls(visible, runStatus) : [];
  const completeEvents = eventCount == null || eventCount === events.length;
  const thinking = terminal && !batchParent && completeEvents ? modelElapsed(calls, durationMs) : null;
  const stages = PROCESS_PHASES.map(phase => ({ phase, calls: calls.filter(c => c.phase === phase) })).filter(s => s.calls.length);
  const business = groupBusinessProgressEvents(visible.filter(e => !['tool', 'llm'].includes(e.category) && (!calls.length || e.category !== 'system')));
  const stageCount = packetProgress
    ? packetProgress.stages.filter(stage => !['pending', 'not_required'].includes(stage.state)).length
    : businessStages?.length || stages.length;
  const activePhase = [...calls].reverse().find(c => c.state === 'active')?.phase;
  return <section className="space-y-4 rounded-[10px] border border-faint bg-surface px-6 py-4" data-testid="run-execution-log">
    <div className="flex justify-between gap-3"><h2 className="font-semibold">做了哪些事</h2>
      <span className="text-sm text-muted-foreground">{stageCount ? `已记录 ${stageCount} 个阶段` : '执行记录'}</span></div>
    {durationMs != null ? <p className="text-sm text-muted-foreground">共用时 {runDuration(durationMs)}{thinking != null ? `，其中分析和整理约 ${runDuration(thinking)}` : ''}</p> : null}
    {!batchParent && <RunStageSummary packet={packetProgress} stages={businessStages}/>}
    {!packetProgress && !businessStages?.length && stages.map(stage => {
      const unknown = stage.calls.some(c => c.state === 'unknown' || (c.state === 'active' && terminal));
      const rejected = stage.calls.filter(c => c.state === 'rejected').length;
      const state = !terminal && stage.phase === activePhase ? 'active' : unknown || stage.calls.some(c => c.state === 'active') ? 'unknown' : rejected ? 'rejected' : 'done';
      const params = [...new Set(stage.calls.flatMap(callParameters))];
      const elapsed = completeEvents ? phaseElapsed(stage.calls) : null;
      return <article key={stage.phase} className="flex items-start gap-3 border-t border-faint py-3" data-phase={stage.phase}>
        <Icon state={state} /><div className="min-w-0 flex-1"><h3 className="text-sm font-semibold">{stage.phase} · {stage.calls.length} 次</h3>
          {params.length ? <p className="mt-1 flex flex-wrap gap-1">{params.map(p => <span key={p} className="rounded bg-secondary px-2 text-xs leading-6">{p}</span>)}</p> : null}
          <p className="text-sm text-muted-foreground">{labels[state]}{rejected ? ` · ${rejected} 次被退回` : ''}</p></div>
        <span className="text-xs text-muted-foreground">{runDuration(elapsed)}</span>
      </article>;
    })}
    {stages.length > 1 ? <p className="text-xs text-muted-foreground">各阶段可能交错，用时不能相加。</p> : null}
    {business.map(e => {
      const state = ['success','done','succeeded','completed'].includes(e.status) ? 'done' : ['failed','error','blocked','cancelled'].includes(e.status) ? 'rejected' : terminal ? 'unknown' : 'active';
      return <article key={e.event_id || e.seq} className="flex gap-3 border-t border-faint py-3">
        <Icon state={state === 'active' && (activePhase || e.seq !== business[business.length - 1]?.seq) ? 'unknown' : state} />
        <div><h3 className="text-sm font-medium">{e.title}</h3>{e.summary ? <p className="text-sm text-muted-foreground">{e.summary}</p> : null}{state === 'unknown' ? <p className="text-xs">未确认完成</p> : null}</div>
      </article>;
    })}
    {!visible.length && !packetProgress && !businessStages?.length ? <p className="text-sm text-muted-foreground">暂时没有保存的执行过程。</p> : null}
    {!batchParent && technicalAccess && <details className="border-t border-faint pt-3">
      <summary className="cursor-pointer text-sm text-muted-foreground">查看每一步的详细记录（{calls.length} 次，含每轮分析说明）</summary>
      <div className="mt-3 space-y-3">{[...calls.map(c => ({ seq: c.start?.seq || c.event.seq, call: c })), ...visible.filter(e => e.category === 'llm').map(event => ({ seq: event.seq, thought: event }))].sort((a,b) => a.seq-b.seq).map(item => 'call' in item ?
        <div key={`call-${item.seq}`} className="border-b border-faint pb-2 text-sm" data-testid="process-call">
          <span className="font-medium">{item.call.start?.title || item.call.event.title}</span> · {labels[item.call.state]} · {runDuration(item.call.end?.duration_ms)}
          {callParameters(item.call).length ? <p>{callParameters(item.call).join('、')}</p> : null}
          <p className="text-muted-foreground">{item.call.event.summary || item.call.event.title}</p>
        </div> : <div key={`thought-${item.seq}`} className="text-sm text-muted-foreground"><p>{item.thought.title}</p><p className="whitespace-pre-wrap">{item.thought.summary || '这一轮没有保存思路文字。'}</p></div>)}</div>
    </details>}
  </section>;
}
