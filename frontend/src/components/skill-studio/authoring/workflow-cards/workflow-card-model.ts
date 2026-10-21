import type { WorkflowCards, WorkflowCardIssue } from './workflow-card-types';
import { workflowV2ReasonMessage } from '@/components/skill-editor/workflow-mode/v2/workflow-v2-copy';

/** Pure editing preserves pins and refs; only the server certifies executability. */
export function moveWorkflowCard(draft: WorkflowCards, stepId: string, toIndex: number): WorkflowCards {
  const from = draft.steps.findIndex(step => step.step_id === stepId);
  if (from < 0 || !Number.isInteger(toIndex) || toIndex < 0 || toIndex >= draft.steps.length || from === toIndex) return draft;
  const steps = [...draft.steps];
  const [step] = steps.splice(from, 1);
  steps.splice(toIndex, 0, step);
  return { ...draft, steps };
}
const messages: Record<string, string> = {
  cards_skill_missing: '这一步还没有已发布能力。请选择或创建并发布后返回。',
  workflow_skill_unavailable: '这个能力版本当前不能作为该流程步骤调用。请选择可调用版本或回能力模式处理。',
  cards_contract_unsupported: '当前流程卡片不能确认此输入。请选择其他能力或使用专业编辑。',
  cards_handling_missing: '请选择逐个处理或整体处理。',
  cards_items_source_required: '逐个处理需要一个对象列表，请选择列表来源。',
  workflow_iteration_input_invalid: '所选来源不是对象列表（例如单个文件）。整张表格请建成表格技能，发布后用自动生成的“·表格批量”入口逐张运行。',
  workflow_skill_input_invalid: '这一步的输入尚未接好。请选择兼容来源。',
  cards_encoding_required: '该结果是一组数据。请确认按 JSON 文本交接，或选择其他兼容输入。',
  cards_encoding_invalid: '该结果不能按所选方式交接。请确认数据与目标输入兼容，或选择其他输入。',
  cards_handoff_missing: '请选择这一步实际交出的结果，并指定一个最终主要输出。',
  workflow_output_missing: '请选择这一步实际交出的结果，并指定一个最终主要输出。',
  cards_source_not_upstream: '这个输入只能来自本步之前或当前对象。请重新选择来源。',
  cards_collect_invalid: '合并需要两个至十个不同上游结果；同一步的多个字段请直接对应输入。',
  workflow_merge_invalid: '合并需要两个至十个不同上游结果；同一步的多个字段请直接对应输入。',
  cards_graph_limit: '这个组合超出当前流程范围。请减少步骤或使用专业编辑支持的结构。',
  workflow_iteration_body_invalid: '这个组合超出当前流程范围。请减少步骤或使用专业编辑支持的结构。',
  cards_return_conflict: '流程已被修改，请核对当前步骤后再选择新能力。',
  base_version_conflict: '流程已被修改，请核对当前步骤后再选择新能力。',
  cards_path_requires_trial: '所选字段或列表需要试跑确认。字段缺失或内容为空时，试跑会提示具体失败。',
  cards_items_source_invalid: '整体处理不使用逐个对象来源。请核对处理方式和输入。',
  cards_identity_invalid: '步骤或交付结果有重复标识，请核对后重新保存。',
  cards_dto_invalid: '流程原稿中的选择不完整或不受支持，请核对填写项。',
};
export function workflowCardIssueMessage(issue: WorkflowCardIssue): string {
  // params never carry free-form host errors into ordinary user copy.
  return messages[issue.code] || workflowV2ReasonMessage(issue.code);
}
