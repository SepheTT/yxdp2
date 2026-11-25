import type { AuthorResultView } from '@/lib/api';

export type AttentionMessage = {text: string; sources: string[]; group?: 'coverage' | 'manual'; originals?: string[]; targets?: string[]};
export const ATTENTION_GROUPS = {coverage: '没查全的地方（需要人工核对）', manual: '需要人工核对的问题'} as const;
/** Use the backend projection, with a fallback for an older view carrying only a completion. */
export function resultAttention(view: AuthorResultView, _warnings: unknown[] = []): AttentionMessage[] {
  const completion = view.result_completion;
  if (view.attention) return view.attention;
  if (completion?.reader_attention) return completion.reader_attention;
  const limits = completion?.runtime_limits;
  if (!limits) return [];
  const message = readerLimitMessage(completion);
  return [...new Set([message, ...(limits.info_messages || [])])].filter(Boolean).map(text => ({
    text, sources: ["runtime_limits"], group: text === referenceReviewNotice ? "manual" : "coverage",
  }));
}

const referenceReviewNotice = '这份结果还有引用需要对照原文核对。';

export function readerLimitMessage(completion: AuthorResultView['result_completion']): string {
  const message = completion?.runtime_limits?.message || '';
  const stop = message.replace(/^停止原因：/, '');
  if (stop.startsWith('工具和参数连续重复')) {
    return completion?.state === 'complete' && completion.coverage_known && completion.pending?.length === 0
      ? '' : '部分内容没查完，请人工核对。';
  }
  if (stop.startsWith('一致性复核只查看了部分引用')) return referenceReviewNotice;
  return message;
}
export function attentionGroups(messages: AttentionMessage[], writing = false) {
  const titles = writing ? { coverage: '未完成原因', manual: '需要核对的内容' } : ATTENTION_GROUPS;
  return (Object.entries(titles) as ['coverage' | 'manual', string][]).map(([group, title]) => ({title, items: messages.filter(m => (m.group || 'manual') === group)})).filter(g => g.items.length);
}

export function readerAttentionLines(messages: AttentionMessage[], referenceReason?: string | null) {
  const referenceLine = referenceReason
    ? messages.find(item => item.text === referenceReason)
      ?? {text: referenceReason, sources: ["evidence"], group: "manual" as const}
    : undefined;
  const coverage = messages.filter(item => item.group === "coverage" && item !== referenceLine);
  const manual = messages.filter(item => item.group !== "coverage");
  const coverageLine = coverage.find(item => item.sources.includes("runtime_limits") || item.sources.includes("coverage_gap")) || coverage[0];
  const evidenceLine = referenceLine || manual.find(item => item.sources.includes("evidence_review"))
    || manual.find(item => item.sources.includes("evidence") || item.text === referenceReviewNotice)
    || manual.find(item => item.sources.includes("check_review"))
    || manual.find(item => !item.sources.includes("manual")) || manual[0];
  const primary = [coverageLine, evidenceLine].filter((item): item is AttentionMessage => !!item);
  return {primary, remaining: messages.filter(item => !primary.includes(item))};
}
