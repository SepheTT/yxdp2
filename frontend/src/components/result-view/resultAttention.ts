import type { AuthorResultView } from '@/lib/api';

export type AttentionMessage = {text: string; sources: string[]; group?: 'coverage' | 'manual'; originals?: string[]; targets?: string[]};
export const ATTENTION_GROUPS = {coverage: '没查全的地方（需要人工核对）', manual: '需要人工核对的问题'} as const;
/** Wording, coverage and warning merging belong to the backend projection. */
export function resultAttention(view: AuthorResultView, _warnings: unknown[] = []): AttentionMessage[] {
  return view.attention || [];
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
    || manual.find(item => item.sources.includes("evidence") || item.text === "这份结果还有引用需要对照原文核对。")
    || manual.find(item => item.sources.includes("check_review"))
    || manual.find(item => !item.sources.includes("manual")) || manual[0];
  const primary = [coverageLine, evidenceLine].filter((item): item is AttentionMessage => !!item);
  return {primary, remaining: messages.filter(item => !primary.includes(item))};
}
