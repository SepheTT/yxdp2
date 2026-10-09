import { readWorkflowV2Trace, type WorkflowV2TraceNode } from '@/components/skill-editor/workflow-mode/v2/workflow-v2-run';

/** Only public display fields, supplied by this run's immutable version snapshot. */
export type WorkflowCardsDisplaySnapshot = {
  steps: Array<{
    step_id: string; label: string; skill_name: string; version_label: string;
    skill_id: string; skill_version_id: string;
    node_map: { container: string; skill: string; merge: string | null; extracts: string[] };
  }>;
};
export type CardRunStatus = 'success' | 'partial' | 'failed' | 'cancelled' | 'running' | 'waiting' | 'not_executed';
export const cardRunStatusLabel: Record<CardRunStatus, string> = {
  success: '已完成', partial: '部分对象未完成', failed: '失败', cancelled: '已取消',
  running: '运行中', waiting: '等待执行', not_executed: '未执行',
};
export type CardRunResult = {
  step: WorkflowCardsDisplaySnapshot['steps'][number]; status: CardRunStatus;
  entries: WorkflowV2TraceNode[];
  items: Array<{ index: number; status: CardRunStatus; entries: WorkflowV2TraceNode[] }>;
  total: number | null; incompleteRange: boolean;
};
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);

export function readCardsDisplaySnapshot(raw: unknown): WorkflowCardsDisplaySnapshot | null {
  if (!object(raw) || !Array.isArray(raw.steps) || !raw.steps.length) return null;
  const ids = new Set<string>();
  for (const step of raw.steps) {
    if (!object(step) || !['step_id', 'label', 'skill_name', 'version_label', 'skill_id', 'skill_version_id'].every(k => typeof step[k] === 'string')
      || ids.has(step.step_id as string) || !object(step.node_map)) return null;
    const map = step.node_map;
    if (typeof map.container !== 'string' || typeof map.skill !== 'string' || !(map.merge === null || typeof map.merge === 'string')
      || !Array.isArray(map.extracts) || !map.extracts.every(id => typeof id === 'string')) return null;
    ids.add(step.step_id as string);
  }
  return raw as WorkflowCardsDisplaySnapshot;
}

function groupStatus(entries: WorkflowV2TraceNode[], required: string[], runStatus: string): CardRunStatus {
  // Preserve execution order: the first persisted failure/cancellation owns the verdict.
  const stopped = entries.find(e => ['failed', 'error', 'cancelled', 'canceled'].includes(String(e.status)));
  if (stopped) return stopped.status === 'failed' || stopped.status === 'error' ? 'failed' : 'cancelled';
  if (required.every(id => entries.some(e => e.node_id === id && e.status === 'success'))) return 'success';
  if (entries.some(e => ['running', 'pending', 'queued'].includes(String(e.status)))) return 'running';
  if (runStatus === 'cancelled' && entries.length) return 'cancelled';
  return ['running', 'queued'].includes(runStatus) ? (entries.length ? 'running' : 'waiting') : 'not_executed';
}

export function projectCardRunResults(snapshot: unknown, rawTrace: unknown, runStatus: string): CardRunResult[] | null {
  const display = readCardsDisplaySnapshot(snapshot);
  const trace = readWorkflowV2Trace(rawTrace);
  if (!display) return null;
  // Repeated events/retries replace only the same (node,index), never another object.
  const final = new Map<string, WorkflowV2TraceNode>();
  for (const entry of trace?.nodes || []) final.set(`${entry.node_id}:${entry.iteration_index ?? ''}`, entry);
  const nodes = [...final.values()];
  return display.steps.map(step => {
    const map = step.node_map;
    const required = [...new Set([map.container, map.skill, ...map.extracts, ...(map.merge ? [map.merge] : [])])];
    const entries = nodes.filter(e => required.includes(e.node_id));
    const top = entries.filter(e => e.iteration_index == null);
    const container = top.find(e => e.node_id === map.container);
    const each = map.container !== map.skill;
    const declared = Array.isArray(container?.item_statuses) ? container.item_statuses.filter(object) : [];
    const total = each && typeof container?.item_count === 'number' ? container.item_count : null;
    const indices = new Set(entries.flatMap(e => typeof e.iteration_index === 'number' ? [e.iteration_index] : []));
    for (const item of declared) if (typeof item.index === 'number') indices.add(item.index);
    // item_statuses is bounded to 20 by the runtime; the persisted body trace covers later items.
    if (total !== null) for (let i = 0; i < Math.min(total, 50); i++) indices.add(i);
    const items = [...indices].sort((a, b) => a - b).map(index => {
      const own = entries.filter(e => e.iteration_index === index);
      const fact = declared.find(i => i.index === index);
      let status = groupStatus(own, [map.skill, ...map.extracts], runStatus);
      if (fact && ['failed', 'cancelled', 'skipped'].includes(String(fact.status))) {
        status = fact.status === 'failed' ? 'failed' : fact.status === 'cancelled' ? 'cancelled' : 'not_executed';
      }
      return { index, status, entries: own };
    });
    let status = groupStatus(top, each ? [map.container, ...(map.merge ? [map.merge] : [])] : required, runStatus);
    const incompleteRange = each && (total === null || items.length !== total || items.some(i => i.status === 'not_executed'));
    const failedItems = items.some(i => i.status === 'failed' || i.status === 'cancelled');
    if (each && status === 'success' && (failedItems || typeof container?.failed_index === 'number')) status = 'partial';
    else if (each && status === 'success' && incompleteRange) status = 'not_executed';
    else if (each && status !== 'failed' && status !== 'cancelled' && runStatus === 'cancelled' && items.length) status = 'cancelled';
    return { step, entries, items, status, total, incompleteRange };
  });
}
