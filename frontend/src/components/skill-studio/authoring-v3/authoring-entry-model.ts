import type { AuthoringEntry, AuthoringRoute, AuthoringFormTextDraft } from '@/lib/api';

export const routeLabels: Record<AuthoringRoute, string> = {
  material: '阅读一份材料并整理结果', table: '核对表格中的每行或每组记录',
  encounter: '围绕一次住院病历，按你写的要求进行检查并整理报告',
  document: '将选定资料分段整理，再汇总', batch: '逐份或逐行处理，再汇总', workflow: '按几个先后步骤完成工作',
};
export function suggestedRoute(suggestion?: AuthoringEntry['suggestion']): AuthoringRoute | null {
  if (!suggestion || suggestion.fallback) return null;
  if (suggestion.batch_plan) return 'batch';
  return suggestion.processing;
}
export function entrySuggestion(result: AuthoringFormTextDraft): NonNullable<AuthoringEntry['suggestion']> {
  const { sections: _sections, ...suggestion } = result;
  return suggestion;
}
