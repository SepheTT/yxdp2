import type { QuestionAnswer, LibraryParsedContentItem } from "@/lib/api";

export const blankAnswer = (): QuestionAnswer => ({text: '', requested_disposition: 'author', scope: '', premise: '',
  reason: '', impact: '', pending_reason: '', responsibility: '', labels: [], sources: [], reference_question_id: null, dependency_question_ids: []});
export const questionResolved = (status: string) => ['confirmed_author', 'confirmed_source', 'confirmed_not_applicable'].includes(status);
export const questionStatus: Record<string, string> = {open: '尚未回答', draft: '已填待核对', pending: '待补资料',
  stale: '已过期，须重新核对', confirmed_author: '作者已确认', confirmed_source: '资料适用已确认', confirmed_not_applicable: '已说明不涉及'};
export const groupNames: Record<string, string> = {G1: '任务与范围', G2: '判断所需事实', G3: '来源与时间',
  G4: '身份、关联与计算', G5: '例外与冲突', G6: '字段与情形缺口', G7: '依据与定义', G8: '结论与交付',
  custom: '作者补充与资料疑问', scope: '停止检查申请'};
export const itemKinds = {aspect: '检查方面', field: '必要字段', scenario: '适用情形', condition: '条件或条件组合',
  source: '来源角色', relationship: '记录关联', calculation: '计算或转换', representation: '操作数或表示',
  expression: '原始表达或状态', rule: '规则', parameter: '参数', dispute: '口径争议', inventory: '应有清单'} as const;

// Compare DTO defaults without changing a single author-entered character.
export function answerSignature(value: unknown): string {
  function normalize(v: unknown): unknown {
    if (Array.isArray(v)) return v.map(normalize);
    if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b))
      .filter(([, v]) => v !== null && v !== undefined && v !== '' && v !== false && !(Array.isArray(v) && !v.length))
      .map(([k, v]) => [k, normalize(v)]));
    return v;
  }
  return JSON.stringify(normalize(value));
}
export function sourceItemSnapshot(item: LibraryParsedContentItem) {
  return {id: item.id, text: item.text ?? null, page_no: item.page_no ?? null};
}
export async function questionnaireDigest(value: unknown) {
  function ordered(v: unknown): unknown {
    if (Array.isArray(v)) return v.map(ordered);
    if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0).map(([k, v]) => [k, ordered(v)]));
    return v;
  }
  const bytes = new TextEncoder().encode(JSON.stringify(ordered(value)));
  const hash = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(hash)].map(b => b.toString(16).padStart(2, '0')).join('');
}
