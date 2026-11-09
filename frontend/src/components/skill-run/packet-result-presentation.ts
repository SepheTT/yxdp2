import type {CheckItem, CheckItemsReportValue} from './CheckItemsReport';

export type PacketCategory = 'no_concern' | 'issue' | 'manual_required' | 'not_checked' | 'not_applicable';
export const packetLabels: Record<PacketCategory, string> = {no_concern:'正常',issue:'有问题',manual_required:'需人工',not_checked:'未完成',not_applicable:'按范围无需检查'};
/** The saved adoption and execution receipt owns completion; an outer HTTP/run status never does. */
export function packetCategory(item: CheckItem): PacketCategory {
  if (item.adoption_status !== 'adopted' || !['completed','host_completed'].includes(item.execution_status || '')) return 'not_checked';
  if (item.origin === 'host_scope') return 'not_applicable';
  const label=item.normalized_label;
  if (label === 'not_applicable' || label === 'out_of_scope') return 'not_applicable';
  return label === 'no_concern' || label === 'issue' || label === 'manual_required' ? label : 'not_checked';
}
export function packetAuthorWord(item: CheckItem, report: CheckItemsReportValue) {
  const category=packetCategory(item), aliases=report.coverage_snapshot?.packet_v2?.answer_contract?.label_aliases || {};
  const raw=item.raw_answer?.label;
  if (raw && aliases[raw] === category) return {word:raw,corresponding:[]};
  const words=Object.entries(aliases).filter(([,code])=>code===category).map(([word])=>word);
  if (words.length === 1) return {word:words[0],corresponding:[]};
  return {word:packetLabels[category],corresponding:words};
}
export function usesGeneralPolicy(item: CheckItem) {
  const category=packetCategory(item);
  return category!=='not_checked' && category!=='not_applicable' && item.policy_applied === true && !!item.policy_notice;
}
export function packetNotices(report: CheckItemsReportValue) {
  const general=report.items.filter(usesGeneralPolicy);
  const discarded=new Set<string>();const aspects=new Set<string>();const messages=new Set<string>();
  for (const item of report.items) for (const warning of item.preparation_warnings || []) {
    aspects.add(item.check_label);
    if (warning.notice) messages.add(warning.notice);
    for (const detail of warning.discarded || []) discarded.add(JSON.stringify([detail.segment_id,detail.proposal_index]));
  }
  // Do not sum discarded_count repeated per column/object/check. The run's unique total is authoritative.
  const count=report.preparation_coverage?.narrative?.counts?.rejected ?? discarded.size;
  return {generalCount:general.length,generalNormalCount:general.filter(i=>packetCategory(i)==='no_concern').length,generalAspects:[...new Set(general.map(i=>i.check_label))],
    discardedCount:count,preparationAspects:[...aspects],preparationMessages:[...messages]};
}
export function unfinishedExplanation(item: CheckItem, hasColumns=true) {
  const codes=[...(item.gap_reasons || []),...(item as CheckItem & {execution_errors?:string[]}).execution_errors || []];
  if (codes.some(c=>['packet_single_object_capacity_blocked','input_cap'].includes(c))) return {title:'资料过长，未处理完',reason:'这项需要一起查看的材料太多，本次没有处理完。',next:'请联系管理员检查资料处理范围，再重新试跑。'};
  if (hasColumns && codes.some(c=>c==='material_preparation_incomplete'||c.startsWith('narrative_'))) return {title:'病程整理未完成',reason:'相关病程还没有整理完成，这一项暂时没有结果。',next:'可稍后再次试跑；仍未完成时联系管理员。'};
  if (codes.some(c=>['cancelled','user_cancelled','cancel_requested'].includes(c))) return {title:'试跑已停止',reason:'本次试跑已停止，这一项尚未完成。',next:'可重新选择病历试跑。'};
  if (codes.includes('time_cap')) return {title:'未得到可用结果',reason:'本次检查时间已用完，剩余项目未完成。',next:'查看已完成结果；按已有规则重新试跑'};
  if (codes.some(c=>['cumulative_input_cap','total_token_cap','budget_exhausted'].includes(c))) return {title:'未得到可用结果',reason:'本次检查已达到使用限额，剩余项目未完成。',next:'查看已完成结果；按已有规则重新试跑'};
  if (item.adoption_status==='rejected'&&codes.some(code=>/evidence|citation|quote|source|basis|cross_object|unsent/.test(code))) return {title:'未得到可用结果',reason:'这项结果的出处无法核对，未采用这项结论。',next:'查看涉及材料，联系管理员处理'};
  if (!hasColumns && codes.some(c=>c==='material_preparation_incomplete'||c.startsWith('narrative_')) || codes.some(c=>/missing_material|read_incomplete|input_incomplete/.test(c))) return {title:'必需材料没有读全',reason:'这项需要的材料没有读全，暂时无法完成判断。',next:'核对材料后再次试跑'};
  return {title:'未得到可用结果',reason:'系统未能给出这项可用的结果。',next:'可再次试跑；已完成的其他结果仍保留。'};
}
