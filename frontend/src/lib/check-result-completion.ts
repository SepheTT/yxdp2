// Backend-derived display contract. Do not reconstruct coverage from lifecycle or issue count.
export type CheckCompletionValue = {
  reader_attention?: import('@/components/result-view/resultAttention').AttentionMessage[];
  runtime_limits?: import('./runtime-limit-visibility').RuntimeLimitVisibility;
  limit_codes?: string[]; limit_message?: string;
  state: 'complete' | 'incomplete' | 'coverage_unknown' | 'processing'; label: string;
  coverage_known: boolean; scope_note?: string | null; expected: number | null; checked: number; manual_count: number; issue_count: number;
  pending: {label: string; reason: string; next_step: string}[];
  manual: {label: string; reason: string; next_step: string}[];
  stop_reasons: string[]; can_claim_clear: boolean;
  record_writing?: { partial_delivery?: boolean };
  // Present when the run produced nothing a conclusion can rest on; the page then says one plain sentence.
  no_usable_result?: unknown;
  parts?: {node_id: string; child_run_id?: string; result_completion?: CheckCompletionValue}[];
};
export type CheckCompletionCounts = {total: number; completed: number; manual: number; incomplete: number;
  processing: number; coverage_unknown: number; label: string; manual_conclusion?: number};

export function completionText(value?: CheckCompletionValue): string {
  if (!value) return '检查范围待核对';
  if (value.reader_attention) return [value.label, ...value.reader_attention
    .filter(item => item.text !== value.label).map(item => item.text)].join('；');
  return [value.label, ...(value.scope_note ? [value.scope_note] : []), ...[...value.pending, ...value.manual].map(i =>
    `${i.label}：${i.reason}；下一步：${i.next_step}`)].join('；');
}

export function isPartialWritingCompletion(value?: CheckCompletionValue): boolean {
  return value?.state === 'incomplete' && value.record_writing?.partial_delivery === true;
}

const completionLabels = {
  incomplete: '没查完', unknown: '检查范围待核对', manual: '需人工', issue: '有问题',
  clear: '未见需要处理的问题', empty: '没有符合的对象', processing: '运行中',
} as const;
type CompletionKind = keyof typeof completionLabels;
const completionOrder: CompletionKind[] = ['incomplete', 'unknown', 'manual', 'issue', 'clear', 'empty', 'processing'];

function completionKind(value?: CheckCompletionValue): CompletionKind {
  if (!value || value.state === 'coverage_unknown') return 'unknown';
  if (value.state === 'incomplete' || value.state === 'processing') return value.state;
  const parts = (value.parts || []).flatMap(part => part.result_completion ? [completionKind(part.result_completion)] : []);
  for (const kind of ['incomplete', 'unknown', 'manual', 'issue'] as const) {
    if (parts.includes(kind)) return kind;
  }
  if (value.manual_count || value.manual?.length) return 'manual';
  if (value.issue_count) return 'issue';
  if (!value.can_claim_clear) return 'unknown';
  return value.expected === 0 || parts.length > 0 && parts.every(kind => kind === 'empty') ? 'empty' : 'clear';
}

export function checkCompletionRank(value?: CheckCompletionValue): number {
  return completionOrder.indexOf(completionKind(value));
}

/** Execution success is separate from the recorded check conclusions. */
export function checkCompletionLabel(value?: CheckCompletionValue): string {
  return completionLabels[completionKind(value)];
}
