import type { AuthorResultView } from '@/lib/api';

export type AttentionMessage = {text: string; sources: string[]; group?: 'coverage' | 'manual'; originals?: string[]};
export const ATTENTION_GROUPS = {coverage: '没查全的地方（需要人工核对）', manual: '需要人工核对的问题'} as const;
const words: Record<string, string> = {
  '结果已生成，覆盖范围待核对': '无法确认是否查全。',
  '这个技能没有可逐项对照的检查清单，平台无法确认是否全部查完，请人工核对覆盖范围': '这个技能没有逐项检查清单，无法确认是否查全。',
  '有方面没查成，已查出的问题照常列出': '部分内容没查完，已查出的问题仍保留。',
  '没查全的地方：有病历事实没对上原文': '部分病历内容没能对上原文，已查出的问题仍保留。',
  '没查全的地方：病历缺少所需记载': '病历里缺少判断所需的记载，已查出的问题仍保留。',
  patient_record_unreferenced_mentions: '部分病历内容没能对上原文，已查出的问题仍保留。',
  '平台底线规则变化：缺少本次已核对依据的判断改为需人工。': '有些判断缺少核对过的依据，已列为待人工判断。',
  consistency_review_incomplete: '结论没有完成二次核对，请药师核对。',
  tool_runtime_search_skill_kb_no_readable_docs: '这个技能还没有可查的依据资料，查资料这一步没有结果；请在技能里选好依据资料。',
};
// Mirrors backend SILENT_WARNINGS: recovered protocol slips and a spent input budget the stop reason already states.
const SILENT = new Set(['tool_call_protocol_recovered', 'tool_loop_cumulative_input_cap_reached']);
function silentWarning(raw: string, raws: string[]): boolean {
  return SILENT.has(raw) || (raw.startsWith('tool_runtime_protocol_error:') && raws.includes('tool_call_protocol_recovered'));
}
function plain(text: string): string {
  return words[text] || text.replace('病历事实部分未完整核对，需人工核实。', '部分病历内容还没核实清楚')
    .replace(/独立复核发现结论与技能规则或所引原文矛盾，需按规则重判或改判(?:需人工|人工)。?/g, '再次核对时发现判断与检查要求或所引原文不一致，需要重新判断。')
    .replace(/^经平台核对需人工确认的问题（(\d+) 条）：/, '以下 $1 条问题待核对：').replace(/^没查全的地方：/, '');
}
/** Backend projection is authoritative for page, Excel and Word. Fallback supports older responses. */
export function resultAttention(view: AuthorResultView, warnings: unknown[] = []): AttentionMessage[] {
  const messages = new Map<string, AttentionMessage>();
  function add(value: string | null | undefined, source: string, group: 'coverage' | 'manual' = 'manual', originals?: string[]) {
    const raw = value?.trim(); if (!raw) return;
    const text = plain(raw), key = text.replace(/\s+/g, ' ');
    const item = messages.get(key) || {text, sources: [], group, originals: []};
    if (!item.sources.includes(source)) item.sources.push(source);
    item.originals = [...new Set([...(item.originals || []), ...(originals || [raw])])];
    messages.set(key, item);
  }
  if (view.attention?.every(m => m.group)) {
    view.attention.forEach(m => m.sources.forEach(source => add(m.text, source, m.group, m.originals)));
  } else {
    const c = view.result_completion;
    if (c?.scope_note || !['complete', 'processing'].includes(c?.state || '')) add(c?.scope_note || c?.label, 'coverage', 'coverage', [c?.label, c?.scope_note].filter((v): v is string => !!v));
    c?.stop_reasons.forEach(r => add(`停止原因：${r}`, 'coverage', 'coverage'));
    for (const category of ['pending', 'manual'] as const) c?.[category].forEach(i => add(`${i.label}：${i.reason}${i.next_step && i.next_step !== '人工核对' ? `；下一步：${i.next_step}` : ''}`, category, category === 'pending' ? 'coverage' : 'manual'));
    const generic = '有方面没查成，已查出的问题照常列出', gaps = view.notes.filter(n => n.startsWith('没查全的地方：'));
    view.notes.forEach(n => {
      if (n === generic && gaps.length) return;
      let text = plain(n);
      if (gaps[0] === n && view.notes.includes(generic) && !text.includes('已查出的问题仍保留')) text += '；已查出的问题仍保留。';
      add(text, 'notes', gaps.includes(n) || n === generic ? 'coverage' : 'manual', [n, ...(gaps[0] === n && view.notes.includes(generic) ? [generic] : [])]);
    });
    if (view.state !== 'done') view.reasons.forEach(r => add(r, 'reasons'));
    view.warning_messages?.forEach(w => add(w, 'warnings', w === words.patient_record_unreferenced_mentions ? 'coverage' : 'manual'));
  }
  if (view.kind === 'sections') view.sections.filter(s => s.unverified).forEach(s =>
    add(`${s.title}：这一段的出处没有对上本次已核对的依据`, 'unverified'));
  const raws = warnings.map(w => typeof w === 'string' ? w : JSON.stringify(w));
  raws.forEach(raw => {
    if (silentWarning(raw, raws)) return;
    add(words[raw] || (/[\u3400-\u9fff]/.test(raw) ? raw : '运行留下了一条未说明原因的提示，请联系管理员查看。'), 'warnings', raw === 'patient_record_unreferenced_mentions' ? 'coverage' : 'manual', [raw]);
  });
  return [...messages.values()];
}
export function attentionGroups(messages: AttentionMessage[]) {
  return (Object.entries(ATTENTION_GROUPS) as ['coverage' | 'manual', string][]).map(([group, title]) => ({title, items: messages.filter(m => (m.group || 'manual') === group)})).filter(g => g.items.length);
}
