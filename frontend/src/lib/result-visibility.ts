/** Shared presentation policy; the full input ledger is never modified. */
export type ResultStatus = 'issue' | 'manual_required' | 'not_checked' | 'no_concern' | 'not_applicable' | 'out_of_scope';
export type ResultDisplay = {shown: readonly ResultStatus[]; counts: readonly ResultStatus[]; labels?: Partial<Record<ResultStatus, string>>};
export const DEFAULT_RESULT_DISPLAY: ResultDisplay = Object.freeze({
  shown: Object.freeze(['issue', 'manual_required', 'not_checked'] as const),
  counts: Object.freeze(['no_concern', 'not_applicable', 'out_of_scope'] as const),
});
export type StatusItem = {code?: string; conclusion_code?: string; verdict?: string; completion_state?: string};
export function resultStatus(item: StatusItem): string {
  let code = item.conclusion_code || item.code || item.verdict || '';
  if (code.startsWith('issue:')) code = 'issue';
  code = ({合理:'no_concern', 不合理:'issue', 需人工:'manual_required', 未检查:'not_checked', 未见可疑:'no_concern', 不适用:'not_applicable', 范围外:'out_of_scope', class_confirmation_required:'manual_required', partial_checked:'manual_required', checked:'no_concern', clear:'no_concern'} as Record<string,string>)[code] || code;
  return code !== 'issue' && ['manual_required','not_checked'].includes(item.completion_state || '') ? item.completion_state! : code;
}
export function resultVisibility<T>(items: readonly T[], display: ResultDisplay = DEFAULT_RESULT_DISPLAY,
  statusOf: (item: T) => string = item => resultStatus(item as StatusItem)) {
  const shown: T[] = [];
  const counts: Record<string, number> = {};
  for (const item of items) {
    const status = statusOf(item);
    counts[status] = (counts[status] || 0) + 1;
    // Unknown statuses and failures stay visible, including on old/malformed saved reports.
    if (!display.counts.includes(status as ResultStatus) || DEFAULT_RESULT_DISPLAY.shown.includes(status as ResultStatus)) shown.push(item);
  }
  return {shown, counts};
}
export function resultVisibilityNotice(counts: Record<string,number>, total: number): string {
  const unfinished = counts.not_checked || 0;
  if (unfinished) return `没查成 ${unfinished} 项，请核对原因与出处`;
  if (total > 0 && (counts.no_concern || 0) === total) return `未发现问题（共 ${total} 项）`;
  return '';
}
