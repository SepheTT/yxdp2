import type { AuthorResultView } from '@/lib/api';

export type AttentionMessage = {text: string; sources: string[]; group?: 'coverage' | 'manual'; originals?: string[]};
export const ATTENTION_GROUPS = {coverage: '没查全的地方（需要人工核对）', manual: '需要人工核对的问题'} as const;
/** Wording, coverage and warning merging belong to the backend projection. */
export function resultAttention(view: AuthorResultView, _warnings: unknown[] = []): AttentionMessage[] {
  return view.attention || [];
}
export function attentionGroups(messages: AttentionMessage[], writing = false) {
  const titles = writing ? { coverage: '未完成原因', manual: '需要核对的内容' } : ATTENTION_GROUPS;
  return (Object.entries(titles) as ['coverage' | 'manual', string][]).map(([group, title]) => ({title, items: messages.filter(m => (m.group || 'manual') === group)})).filter(g => g.items.length);
}
