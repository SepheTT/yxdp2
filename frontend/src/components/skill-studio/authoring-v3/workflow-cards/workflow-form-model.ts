import type { WorkflowAuthoringFormInput, WorkflowV2CallContract } from '@/lib/api';
import type { WorkflowCard, WorkflowCards, CardValueRef } from '../../authoring/workflow-cards/workflow-card-types';

export function emptyCard(stepId: string): WorkflowCard {
  return { step_id: stepId, description: '', skill_ref: null, handling: null, items_source: null, inputs: {}, handoff_text: '', handoff: [], collect_sources: [] };
}
export function emptyWorkflowForm(): WorkflowAuthoringFormInput {
  return { mode: 'workflow', name: '', purpose: '', input: '', checks: '', steps: '', output: '', basis: '', notes: '', assets: [], basis_file_ids: [],
    cards: { schema_version: 'workflow_cards/v1', form_revision: 0, start_fields: [], steps: [], output_fields: [] } };
}
export function selectCardVersion(card: WorkflowCard, pin: NonNullable<WorkflowCard['skill_ref']>): WorkflowCard {
  // All typed choices were made against the previous version. Never carry them to another pin.
  return { ...card, skill_ref: pin, inputs: {}, handoff: [] };
}
export type SourceChoice = { label: string; source: CardValueRef };
export function cardSources(cards: WorkflowCards, index: number, includeItem = true): SourceChoice[] {
  const sources: SourceChoice[] = cards.start_fields.map(f => ({ label: `开始输入 · ${f.label}`, source: { scope: 'start', output_key: f.key, path: [] } }));
  cards.steps.slice(0, index).forEach((s, i) => {
    if (s.handling === 'each' && s.handoff.length) sources.push({ label: `步骤 ${i + 1} · 全部结果`, source: { scope: 'step', step_id: s.step_id, output_key: 'items', path: [] } });
    else s.handoff.forEach(h => sources.push({ label: `步骤 ${i + 1} · ${h.label}`, source: h.source }));
  });
  if (includeItem && cards.steps[index]?.handling === 'each') sources.push({ label: '当前逐个对象', source: { scope: 'iteration', output_key: 'item', path: [] } });
  if (includeItem && cards.steps[index]?.collect_sources.length) sources.push({ label: '整合后的全部结果', source: { scope: 'collect', output_key: 'values', path: [] } });
  return sources;
}
export function contractForPin(card: WorkflowCard, contract?: WorkflowV2CallContract): WorkflowV2CallContract | undefined {
  return contract?.callable && contract.skill_id === card.skill_ref?.skill_id && contract.version_id === card.skill_ref.skill_version_id ? contract : undefined;
}

/** Handling changes the container ports, not the pinned child or its outputs.
 * Keep confirmed bindings verbatim; never guess a replacement for a removed port.
 */
export function changeCardHandling(cards: WorkflowCards, stepId: string, handling: WorkflowCard['handling'], contracts: WorkflowV2CallContract[] = []) {
  const original = cards.steps.find(s => s.step_id === stepId);
  if (!original || original.handling === handling) return { cards, cleared: [] as string[] };
  const cleared: string[] = [];
  const changed = { ...original, handling };
  if (handling !== 'each' && changed.items_source) {
    changed.items_source = null; cleared.push('本步的对象列表');
  }
  if (handling === 'each' && changed.collect_sources.length) {
    changed.collect_sources = []; cleared.push('本步的整合来源（逐个处理不支持整合节点）');
  }
  if (handling === 'each' && changed.handoff.length > 1) {
    changed.handoff = changed.handoff.slice(0, 1); cleared.push('本步多余的交付结果（逐个处理只交出一个结果）');
  }
  function valid(source: CardValueRef, owner: WorkflowCard | null) {
    if (owner?.step_id === stepId && source.scope === 'iteration') return handling === 'each';
    if (owner?.step_id === stepId && source.scope === 'collect') return changed.collect_sources.length > 0;
    if (source.scope !== 'step' || source.step_id !== stepId) return true;
    if (handling === 'each') return ['items', 'item_statuses', 'count'].includes(source.output_key);
    return changed.handoff.some(h => h.source.output_key === source.output_key
      && h.source.path.every((part, i) => source.path[i] === part));
  }
  const steps = cards.steps.map((s, index) => {
    const step = s.step_id === stepId ? changed : s;
    const label = s.step_id === stepId ? '本步' : `步骤 ${index + 1}`;
    const collect_sources = step.collect_sources.filter((item, i) => {
      if (valid(item.source, step)) return true;
      cleared.push(`${label}的整合来源 ${i + 1}`); return false;
    });
    const inputs = Object.fromEntries(Object.entries(step.inputs).filter(([key, binding]) => {
      if (valid(binding.source, step) && !(binding.source.scope === 'collect' && step.collect_sources.length && !collect_sources.length)) return true;
      const contract = contracts.find(c => c.skill_id === step.skill_ref?.skill_id && c.version_id === step.skill_ref?.skill_version_id);
      const fieldLabel = contract?.input_fields?.find(f => f.key === key)?.label || `第 ${Object.keys(step.inputs).indexOf(key) + 1} 项`;
      cleared.push(`${label}的本次输入「${fieldLabel}」`); return false;
    }));
    let items_source = step.items_source;
    if (items_source && !valid(items_source, step)) { items_source = null; cleared.push(`${label}的对象列表`); }
    return { ...step, inputs, items_source, collect_sources };
  });
  const output_fields = cards.output_fields.filter(field => {
    if (valid(field.source, null)) return true;
    cleared.push(field.primary ? '最终主要结果' : `最终交付「${field.label}」`); return false;
  });
  return { cards: { ...cards, steps, output_fields }, cleared };
}
