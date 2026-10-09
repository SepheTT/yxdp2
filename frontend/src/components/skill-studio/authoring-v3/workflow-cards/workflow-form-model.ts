import type { WorkflowAuthoringFormInput, WorkflowV2CallContract } from '@/lib/api';
import type { WorkflowCard, WorkflowCards, CardValueRef } from '../../authoring/workflow-cards/workflow-card-types';

export function emptyCard(stepId: string): WorkflowCard {
  return { step_id: stepId, description: '', skill_ref: null, handling: null, items_source: null, inputs: {}, handoff_text: '', handoff: [], collect_sources: [] };
}
export function emptyWorkflowForm(): WorkflowAuthoringFormInput {
  return { mode: 'workflow', name: '未命名流程', purpose: '', input: '', checks: '', steps: '', output: '', basis: '', notes: '', assets: [], basis_file_ids: [],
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
