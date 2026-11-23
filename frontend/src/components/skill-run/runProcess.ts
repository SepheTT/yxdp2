import type { SkillRunProgressEvent } from '@/lib/api';
import { isTerminalSkillRunStatus } from './skillRunStatus';

export const PROCESS_PHASES = ['准备材料', '读病历原文', '查找病历内容', '查指南和资料', '记录查到的事实', '整理结果', '处理其他步骤'] as const;
export function processPhase(tool: string): string {
  if (['prepare_record_materials', 'patient_record_overview', 'patient_record_list_records', 'patient_record_medication_list', 'read_skill_rules'].includes(tool)) return PROCESS_PHASES[0];
  if (tool === 'patient_record_read_original') return PROCESS_PHASES[1];
  if (tool === 'patient_record_search') return PROCESS_PHASES[2];
  if (/^(search_skill_kb|read_skill_kb_section|read_kb_section|search_knowledge|read_knowledge|query_drug|query_interaction)/.test(tool)) return PROCESS_PHASES[3];
  if (tool === 'record_finding') return PROCESS_PHASES[4];
  if (['finish_findings', 'submit_result', 'submit_check_result'].includes(tool)) return PROCESS_PHASES[5];
  return PROCESS_PHASES[6];
}
export function runDuration(ms?: number | null): string {
  if (ms == null || !Number.isFinite(ms)) return '—';
  if (ms < 1000) return '不到 1 秒';
  const seconds = Math.floor(ms / 1000);
  return seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}
export type ProcessCall = { start?: SkillRunProgressEvent; end?: SkillRunProgressEvent; event: SkillRunProgressEvent; phase: string; state: 'done' | 'rejected' | 'active' | 'unknown' };
export function pairProcessCalls(events: SkillRunProgressEvent[], status?: string | null): ProcessCall[] {
  const calls: ProcessCall[] = [];
  const ids = new Map<string, ProcessCall[]>();
  let legacy: ProcessCall[] = [];
  const terminal = isTerminalSkillRunStatus(status);
  for (const event of [...events].sort((a, b) => a.seq - b.seq)) {
    // Historical sequential calls may only match in one model round, within 64 events.
    if (event.event_type === 'llm_round_started' || event.event_type === 'completed') legacy = [];
    if (!['tool_call_started', 'tool_call_finished', 'tool_call_failed'].includes(event.event_type)) continue;
    const id = event.tool_call_id;
    if (event.event_type === 'tool_call_started') {
      const call: ProcessCall = { start: event, event, phase: processPhase(event.tool || ''), state: terminal ? 'unknown' : 'active' };
      calls.push(call);
      if (id) ids.set(id, [...(ids.get(id) || []), call]); else legacy.push(call);
      continue;
    }
    const candidates = id ? (ids.get(id) || []).filter(c => !c.end && c.start?.tool === event.tool)
      : legacy.filter(c => !c.end && !!event.tool && c.start?.tool === event.tool && event.seq - c.start.seq <= 64);
    const call = candidates.length === 1 ? candidates[0] : undefined;
    if (call) {
      call.end = event;
      call.event = { ...event, args: call.start?.args };
      call.state = event.event_type === 'tool_call_failed' || ['failed', 'error', 'blocked', 'cancelled'].includes(event.status) ? 'rejected'
        : ['success', 'succeeded', 'done', 'completed'].includes(event.status) ? 'done' : 'unknown';
    } else {
      calls.push({ end: event, event, phase: processPhase(event.tool || ''), state: 'unknown' });
      // Ambiguous starts must never be reused to make a later call appear confirmed.
      legacy = legacy.filter(c => id ? c.start?.tool !== event.tool : !candidates.includes(c));
    }
  }
  return calls;
}
export function callParameters(call: ProcessCall): string[] {
  const args = call.start?.args || {};
  const labels: string[] = [];
  if (typeof args.page_no === 'number' && Number.isInteger(args.page_no) && args.page_no > 0) labels.push(`第 ${args.page_no} 页`);
  if (Array.isArray(args.keywords)) labels.push(...args.keywords.filter((s): s is string => typeof s === 'string'));
  if (typeof args.query === 'string' && args.query) labels.push(args.query);
  return labels;
}
export function groupBusinessProgressEvents(events: SkillRunProgressEvent[]): SkillRunProgressEvent[] {
  const projected: SkillRunProgressEvent[] = [];
  const indices = new Map<string, number>();
  for (const event of [...events].sort((a, b) => a.seq - b.seq)) {
    const mergeable = event.event_type === 'packet_progress'
      || event.category === 'workflow' && event.group.startsWith('workflow_step:');
    const index = mergeable ? indices.get(event.group) : undefined;
    if (index === undefined) { projected.push(event); if (mergeable) indices.set(event.group, projected.length - 1); }
    else projected[index] = { ...event, seq: projected[index].seq, created_at: projected[index].created_at };
  }
  return projected;
}

export function phaseElapsed(calls: ProcessCall[]): number | null {
  if (!calls.length || calls.some(c => !c.start?.created_at || !c.end?.created_at)) return null;
  const starts = calls.map(c => Date.parse(c.start!.created_at!));
  const ends = calls.map(c => Date.parse(c.end!.created_at!));
  if ([...starts, ...ends].some(v => !Number.isFinite(v)) || starts.some((v, i) => ends[i] < v)) return null;
  return Math.max(...ends) - Math.min(...starts);
}
export function modelElapsed(calls: ProcessCall[], total?: number | null): number | null {
  if (total == null || !Number.isFinite(total) || total < 0 || !calls.length
      || calls.some(c => !c.start || !c.end || typeof c.end.duration_ms !== 'number' || !Number.isFinite(c.end.duration_ms) || c.end.duration_ms < 0)) return null;
  const tools = calls.reduce((n, c) => n + c.end!.duration_ms!, 0);
  return tools <= total ? total - tools : null;
}
