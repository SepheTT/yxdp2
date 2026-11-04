// Backend-derived display contract. Do not reconstruct coverage from lifecycle or issue count.
export type CheckCompletionValue = {
  runtime_limits?: import('./runtime-limit-visibility').RuntimeLimitVisibility;
  limit_codes?: string[]; limit_message?: string;
  state: 'complete' | 'incomplete' | 'coverage_unknown' | 'processing'; label: string;
  coverage_known: boolean; scope_note?: string | null; expected: number | null; checked: number; manual_count: number; issue_count: number;
  pending: {label: string; reason: string; next_step: string}[];
  manual: {label: string; reason: string; next_step: string}[];
  stop_reasons: string[]; can_claim_clear: boolean;
};
export type CheckCompletionCounts = {total: number; completed: number; manual: number; incomplete: number;
  processing: number; coverage_unknown: number; label: string; manual_conclusion?: number};

export function completionText(value?: CheckCompletionValue): string {
  if (!value) return '覆盖未确认/历史结果';
  return [value.label, ...(value.scope_note ? [value.scope_note] : []), ...[...value.pending, ...value.manual].map(i =>
    `${i.label}：${i.reason}；下一步：${i.next_step}`)].join('；');
}
