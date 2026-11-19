// Backend-derived display contract. Do not reconstruct coverage from lifecycle or issue count.
export type CheckCompletionValue = {
  runtime_limits?: import('./runtime-limit-visibility').RuntimeLimitVisibility;
  limit_codes?: string[]; limit_message?: string;
  state: 'complete' | 'incomplete' | 'coverage_unknown' | 'processing'; label: string;
  coverage_known: boolean; scope_note?: string | null; expected: number | null; checked: number; manual_count: number; issue_count: number;
  pending: {label: string; reason: string; next_step: string}[];
  manual: {label: string; reason: string; next_step: string}[];
  stop_reasons: string[]; can_claim_clear: boolean;
  record_writing?: { partial_delivery?: boolean };
  parts?: {node_id: string; child_run_id?: string; result_completion?: CheckCompletionValue}[];
};
export type CheckCompletionCounts = {total: number; completed: number; manual: number; incomplete: number;
  processing: number; coverage_unknown: number; label: string; manual_conclusion?: number};

export function completionText(value?: CheckCompletionValue): string {
  if (!value) return '覆盖未确认/历史结果';
  return [value.label, ...(value.scope_note ? [value.scope_note] : []), ...[...value.pending, ...value.manual].map(i =>
    `${i.label}：${i.reason}；下一步：${i.next_step}`)].join('；');
}

export function isPartialWritingCompletion(value?: CheckCompletionValue): boolean {
  return value?.state === 'incomplete' && value.record_writing?.partial_delivery === true;
}

/** Lifecycle success proves only that execution stopped normally. */
export function checkCompletionLabel(value?: CheckCompletionValue): string {
  if (!value || value.state === 'coverage_unknown') return '覆盖范围待核对';
  if (value.state === 'incomplete') return '没查完';
  if (value.state === 'processing') return '运行中';
  const parts = value.parts?.map(p => p.result_completion).filter((c): c is CheckCompletionValue => !!c);
  if (parts?.length) {
    const labels = parts.map(checkCompletionLabel);
    if (labels.includes('没查完')) return '没查完';
    if (labels.includes('覆盖范围待核对')) return '覆盖范围待核对';
    if (labels.includes('需人工')) return '需人工';
    if (labels.includes('有问题')) return '有问题';
    if (labels.every(l => l === '没有符合的对象')) return '没有符合的对象';
  }
  if (value.manual_count || value.manual?.length) return '需人工';
  if (value.issue_count) return '有问题';
  if (value.can_claim_clear && value.expected === 0) return '没有符合的对象';
  return value.can_claim_clear ? '完整无问题' : '覆盖范围待核对';
}
