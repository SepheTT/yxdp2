"use client";

import { Loader2 } from 'lucide-react';
import type { BusinessRunStage, PacketTrialProgress, SkillRunProgressEvent } from '@/lib/api';
import { AdminTechnicalDetails } from '@/components/shared/AdminTechnicalDetails';
import { getRunResultStatus } from '@/lib/run-result-status';
import type { BatchProcessProgress } from './batchCompletionCopy';
import { RunStageSummary } from './RunStageSummary';
import { isTerminalSkillRunStatus } from './skillRunStatus';
import { callParameters, groupBusinessProgressEvents, pairProcessCalls, runDuration } from './runProcess';
export { groupBusinessProgressEvents } from './runProcess';

const callStates = { done: '已完成', rejected: '被退回', active: '进行中', unknown: '未确认完成' };

export function RunExecutionLog({ runId, events, runStatus, durationMs, technicalAccess = false,
  batchProgress, packetProgress, businessStages, partialResult = false, incompleteResult = false, onViewResult }: {
  runId: string;
  events: SkillRunProgressEvent[];
  runStatus?: string | null;
  durationMs?: number | null;
  technicalAccess?: boolean;
  batchProgress?: BatchProcessProgress;
  packetProgress?: PacketTrialProgress | null;
  businessStages?: BusinessRunStage[];
  partialResult?: boolean;
  incompleteResult?: boolean;
  onViewResult?: () => void;
}) {
  const terminal = isTerminalSkillRunStatus(runStatus);
  const time = durationMs != null && Number.isFinite(durationMs) && durationMs >= 0 ? runDuration(durationMs) : null;
  const ownEvents = events.filter(event => event.run_id === runId);
  if (batchProgress) {
    // Authorizing the parent does not authorize child tools or analysis.
    const batchEvents = ownEvents.filter(event => event.category === 'workflow' || event.category === 'system');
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

  const execution = getRunResultStatus({status:runStatus})?.label;
  const running = execution === '进行中';
  const completion = terminal && (partialResult || packetProgress?.stage === 'stopped' && packetProgress.result_saved)
    ? '已保存部分结果' : terminal && incompleteResult ? '没跑完' : execution;
  const workflow = !packetProgress && !businessStages?.length
    ? groupBusinessProgressEvents(ownEvents.filter(event => event.category === 'workflow' && /^workflow_node_/.test(event.event_type)))
    : [];
  const hasStages = packetProgress || businessStages?.length || workflow.length;

  return <section className="space-y-4 rounded-[10px] border border-faint bg-surface px-6 py-4" data-testid="run-execution-log">
    <h2 className="font-semibold">执行阶段</h2>
    {(time || completion) && <p role="status" className="flex items-center gap-2 text-sm">
      {running && <Loader2 aria-hidden="true" className="size-4 animate-spin" />}
      {[time && `${running ? '已用时' : '共用时'} ${time}`, completion].filter(Boolean).join('，')}。
    </p>}
    <RunStageSummary packet={packetProgress} stages={businessStages} terminal={terminal} showHeadline={false} />
    {!!workflow.length && <ol className="space-y-2 text-sm" aria-label="流程阶段">{workflow.map(event => (
      <li key={event.event_id || event.seq} className="border-t border-faint py-2">{event.title}</li>
    ))}</ol>}
    {!hasStages && <p className="text-sm text-muted-foreground">这次没有保存执行阶段。</p>}
    {onViewResult && <button type="button" className="text-sm text-primary underline" onClick={onViewResult}>查看结果和原因</button>}
    {ownEvents.length > 0 && <AdminTechnicalDetails authorized={technicalAccess} className="border-t border-faint pt-3">
      {() => <ExecutionDiagnostics events={ownEvents} status={runStatus} />}
    </AdminTechnicalDetails>}
  </section>;
}

function ExecutionDiagnostics({events, status}: {events: SkillRunProgressEvent[]; status?: string | null}) {
  const calls = pairProcessCalls(events, status);
  const items = [
    ...calls.map(call => ({seq: call.start?.seq || call.event.seq, call})),
    ...events.filter(event => event.category !== 'tool').map(event => ({seq: event.seq, event})),
  ].sort((a, b) => a.seq - b.seq);
  return <ol className="space-y-3">{items.map(item => 'call' in item ? (
    <li key={`call-${item.seq}`} className="border-b border-faint pb-2" data-testid="process-call">
      <p>{item.call.start?.title || item.call.event.title} · {callStates[item.call.state]} · {runDuration(item.call.end?.duration_ms)}</p>
      {item.call.event.tool && <p>{item.call.event.tool}</p>}
      {callParameters(item.call).map(parameter => <p key={parameter}>{parameter}</p>)}
      {item.call.event.summary && <p>{item.call.event.summary}</p>}
    </li>
  ) : <li key={`event-${item.seq}`}><p>{item.event.title}</p>{item.event.summary && <p className="whitespace-pre-wrap">{item.event.summary}</p>}</li>)}</ol>;
}
