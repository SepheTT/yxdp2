import type {CheckItem, CheckItemsReportValue, PacketReaderReport} from './CheckItemsReport';
import {defaultCheckStatusLabel, isPlatformResultState} from '@/lib/run-result-status';

export type PacketCategory = 'no_concern' | 'issue' | 'manual_required' | 'not_checked' | 'not_applicable';
export const packetCategories = ['no_concern', 'issue', 'manual_required', 'not_checked', 'not_applicable'];
export function packetLabel(report: PacketReaderReport, category: CheckItem['conclusion_code']) {
  const explicit = report.packet_presentation?.labels[category] || report.display?.labels?.[category];
  if (explicit) return explicit;
  const aliases = report.coverage_snapshot?.packet_v2?.answer_contract?.label_aliases || {};
  const words = Object.keys(aliases).filter(word => aliases[word] === category);
  if (words.length === 1 && !isPlatformResultState(words[0]) && words[0] !== '待人工') return words[0];
  return defaultCheckStatusLabel(category);
}
/** The saved adoption and execution receipt owns completion; an outer HTTP/run status never does. */
export function packetCategory(item: CheckItem): PacketCategory {
  if (item.adoption_status !== 'adopted' || !['completed','host_completed'].includes(item.execution_status || '')) return 'not_checked';
  if (item.origin === 'host_scope') return 'not_applicable';
  const label=item.normalized_label;
  if (label === 'not_applicable' || label === 'out_of_scope') return 'not_applicable';
  return label === 'no_concern' || label === 'issue' || label === 'manual_required' ? label : 'not_checked';
}
/** The saved basis_mode is derived from adopted citation roles; a cited author rule or bound reference is not "general". Saved results without the field keep the old rule. */
export function usesGeneralPolicy(item: CheckItem) {
  const category=packetCategory(item);
  // Only a conclusion (problem or normal) is "judged by the usual method"; a
  // needs-manual item reached no conclusion and states its own missing basis.
  return (category==='issue' || category==='no_concern') && item.policy_applied === true && !!item.policy_notice
    && (item.basis_mode === undefined || item.basis_mode === 'model_general');
}
const discardedNoticePattern = /^整理时有 (\d+) 条要点找不回原文或归属无效，已丢弃；不能据此认定原文没有相关记载。/;

export function discardedPreparationNotice(count: number | string) {
  return `有 ${count} 条要点的原文或归属无法核实，未列入结果，无法据此判断原文没有相关记载。`;
}

export function packetNotices(report: CheckItemsReportValue) {
  const general=report.items.filter(usesGeneralPolicy);
  const discarded=new Set<string>();const aspects=new Set<string>();const messages=new Set<string>();
  const warnings = report.items.flatMap(item => (item.preparation_warnings || []).map(warning => ({item, warning})));
  for (const {item,warning} of warnings) {
    aspects.add(item.check_label);
    for (const detail of warning.discarded || []) discarded.add(JSON.stringify([detail.segment_id,detail.proposal_index]));
  }
  // Do not sum discarded_count repeated per column/object/check. The run's unique total is authoritative.
  const count=report.preparation_coverage?.narrative?.counts?.rejected ?? discarded.size;
  for (const {warning} of warnings) {
    const notice = warning.notice?.trim() || '';
    const savedCount = warning.discarded_count ?? 0;
    const match = discardedNoticePattern.exec(notice);
    if (match) {
      if (count <= 0) messages.add(discardedPreparationNotice(match[1]));
      const remaining = notice.slice(match[0].length).trim();
      if (remaining) messages.add(remaining);
    } else if (notice) {
      messages.add(notice);
    } else if (count <= 0 && warning.code === 'narrative_proposals_discarded' && savedCount > 0) {
      messages.add(discardedPreparationNotice(savedCount));
    }
  }
  return {generalCount:general.length,generalNormalCount:general.filter(i=>packetCategory(i)==='no_concern').length,generalAspects:[...new Set(general.map(i=>i.check_label))],
    discardedCount:count,preparationAspects:[...aspects],preparationMessages:[...messages]};
}
type CapacityStop = 'input_cap' | 'cumulative_input_cap';
type UnfinishedExplanation = {title: string; reason: string; next: string; capacity?: CapacityStop | 'budget_exhausted'};

export function tableCapacityStop(report: CheckItemsReportValue): CapacityStop | undefined {
  const stop = report.completion.stop_reason;
  const incomplete = report.result_completion
    ? report.result_completion.state === 'incomplete' : report.completion.status === 'not_completed';
  if (report.table_review_contract && incomplete
    && (stop === 'input_cap' || stop === 'cumulative_input_cap')) return stop;
}

export function tableCapacityAttention(report: CheckItemsReportValue) {
  if (!tableCapacityStop(report)) return undefined;
  return report.result_completion?.reader_attention?.find(item =>
    item.sources.includes('runtime_limits') && item.sources.includes('stop_reasons'));
}

export function unfinishedExplanation(item: CheckItem, hasColumns=true): UnfinishedExplanation {
  const codes=[...(item.gap_reasons || []),...(item.execution_errors || []),...(item.hard_failures || []),...(item.format_errors || []),...(item.rejected_citations || []).map(r=>r.code)];
  if (codes.includes('reference_lookup_unbound')) return {title:'标准来源需要修改',reason:`未判断：${item.reason}`,next:item.recommendation || ''};
  if (codes.includes('reference_lookup_unavailable')) return {title:'没有取得可作标准的参考原文',reason:'这一项只用数据包里查到的原文作标准，这次没有查到可用的条目，所以没有判断。',next:'核对记录里的名称，或到数据包里确认对应条目后重新试跑。'};
  if (codes.includes('packet_reference_scope_reconfirmation_required')) return {title:'参考资料范围需要重新确认',reason:'参考资料内容或读取权限已变化，这一项没有继续判断。',next:'请在创建页查看原文、重新确认参考范围，再生成新版本试跑。'};
  if (codes.some(c=>['packet_single_object_capacity_blocked','packet_context_length_rejected','input_cap'].includes(c))) return {title:'资料太多，超出一次能处理的量',reason:'这项需要一起查看的材料太多，本次没有处理完。',next:'可以在技能里缩小参考资料或背景记录的范围后重新生成版本。',capacity:'input_cap'};
  if (hasColumns && codes.some(c=>c==='material_preparation_incomplete'||c.startsWith('narrative_'))) return {title:'病程整理未完成',reason:'相关病程还没有整理完成，这一项暂时没有结果。',next:'可稍后再次试跑；仍未完成时联系管理员。'};
  if (codes.some(c=>['cancelled','user_cancelled','cancel_requested'].includes(c))) return {title:'检查已停止',reason:'本次检查已停止，这一项尚未完成。',next:'可重新试跑；其他已完成的结果仍保留。'};
  if (codes.some(c=>['time_cap','object_timeout','record_object_parent_budget_exhausted'].includes(c))) return {title:'检查时间已用完',reason:'本次检查时间已用完，剩余项目未完成。',next:'查看已完成结果，可重新试跑。'};
  if (codes.some(c=>['cumulative_input_cap','total_token_cap','budget_exhausted'].includes(c))) return {title:'本次检查已达到使用限额',reason:'本次检查已达到使用限额，剩余项目未完成。',next:'查看已完成结果，可重新试跑。',
    capacity: codes.some(c=>c==='cumulative_input_cap'||c==='total_token_cap') ? 'cumulative_input_cap' : 'budget_exhausted'};
  const rejected:Record<string,string>={
    object_or_evidence_role_mismatch:'回答引用的原文与本条不符，未采用',
    invalid_basis_claim:'回答的出处说明不完整，未采用',basis_shape_invalid:'回答的出处说明不完整，未采用',basis_structure_incomplete:'回答的出处说明不完整，未采用',
    source_ref_unknown_or_unsent:'回答引用的出处未找到，未采用',
    explicit_range_not_sent:'回答引用的内容不在本次提供的原文中，未采用',source_range_not_sent:'回答引用的内容不在本次提供的原文中，未采用',
    cross_object_reference:'回答引用了其他对象的原文，未采用',
    invalid_label:'回答未使用已确认的结果用词，未采用',invalid_label_scope_combination:'回答与已确认的检查范围不符，未采用',
    answer_structure_incomplete:'回答内容不完整，未采用',determinate_reason_missing:'回答未说明判断原因，未采用',unverified_calculation:'回答中的计算未能核对，未采用',
  };
  const reasons=[...new Set(codes.map(code=>rejected[code]).filter(Boolean))];
  if (reasons.length) return {title:reasons[0],reason:reasons.join('；'),next:'请核对涉及的原文后重试；其他已完成的结果仍保留。'};
  if (item.adoption_status==='rejected'&&codes.some(code=>/evidence|citation|quote|source|basis|cross_object|unsent/.test(code))) return {title:'回答的出处无法核对，未采用',reason:'这项结果的出处无法核对，未采用这项结论。',next:'请核对涉及的原文后重试。'};
  if ((!hasColumns && codes.some(c=>c==='material_preparation_incomplete'||c.startsWith('narrative_'))) || codes.some(c=>/missing_material|read_incomplete|input_incomplete/.test(c))) return {title:'必需材料没有读全',reason:'这项需要的材料没有读全，暂时无法完成判断。',next:'核对材料后再次试跑。'};
  return {title:'尚未形成可用的检查结果',reason:'系统未能给出这项可用的结果。',next:'可再次试跑；已完成的其他结果仍保留。'};
}

export function referenceLookupNotes(item: CheckItem, report: CheckItemsReportValue) {
  return (report.preparation_coverage?.reference_lookups || []).flatMap(lookup => {
    if (lookup.check_ids && !lookup.check_ids.includes(item.check_id)) return [];
    return lookup.identities.filter(value => value.notice &&
      (value.state === 'unavailable' || value.sections_missing?.length) && value.object_ids.includes(item.object_id))
      .map(identity => ({id: lookup.id, notice: identity.notice, entry: identity.review_entry}));
  });
}
