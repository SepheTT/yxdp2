import type {DecisionNode as AuthorNode, DecisionRules as AuthorRules} from '@/lib/api';
import type { Condition, DecisionResult, DecisionRules, GapCategory, InputAudit, Operand, RuleNode } from './types';
export const unitText = (unit?: string | null) => ({hours:'小时',minutes:'分钟',days:'天'}[unit || ''] || unit || '');
export const statusText: Record<string, string> = { absent: '本次未找到依据', incomplete: '未提供资料或本次未查完', conflict: '原文互相矛盾', unreadable: '原文或出处尚未核实', value: '已有资料' };
export function ruleIndex(rules: DecisionRules): Record<string, RuleNode> {
  return Object.fromEntries([...rules.inputs.flatMap(n => [n, ...(n.items || []).map(i => ({...i, id: `${n.id}.${i.id}`}))]), ...rules.calculations, ...rules.checks].map(n => [n.id, n]));
}

/** Structural refs only: labels, instructions and basis text never establish dependencies. */
export function calculationReferences(value: unknown): string[] {
  if (Array.isArray(value)) return value.flatMap(calculationReferences);
  if (!value || typeof value !== 'object') return [];
  return Object.entries(value).flatMap(([key, child]) =>
    (key === 'ref' || key === 'state_is') && typeof child === 'string' ? [child.split('.')[0]]
      : (key === 'each' || key === 'of') && typeof child === 'string' ? [child.split('.')[0]]
      : key === 'refs' && Array.isArray(child) ? child.map(ref => String(ref).split('.')[0])
      : ['when', 'all', 'any', 'not', 'left', 'right', 'rows', 'value', 'terms', 'numerator', 'denominator', 'from', 'to', 'where'].includes(key) ? calculationReferences(child) : []);
}

/** Project saved execution evidence, without evaluating conditions or changing scores.
 * A selected row is decisive even when its referenced score is still unknown.
 * Reachability protects shared dependencies and independent outputs from being hidden.
 */
export function decisionApplicability(d: DecisionResult) {
  const excludedInputs = new Set(d.input_audit?.filter(a => a.applicability === 'not_applicable' && a.event_index == null).map(a => a.input_id));
  const nodes: RuleNode[] = [...d.rules.inputs, ...d.rules.calculations, ...d.rules.checks,
    ...d.rules.manual, {id:'conclusion', ...d.rules.conclusion}];
  const structural = new Map(nodes.map(n => [n.id, calculationReferences(n)]));
  const dependencies = new Map(structural);
  for (const n of d.rules.calculations.filter(n => n.op === 'select')) {
    const selected = d.trace.filter(t => t.step === 'selected' && (t.node_id || t.id) === n.id && t.event_index == null);
    if (selected.length !== 1) continue;
    const t = selected[0], row = n.rows?.find(r => r.id === t.row_id);
    if (!row || (t.selected_ref && (typeof row.value !== 'object' || row.value.ref !== t.selected_ref))) continue;
    const rows = n.mode === 'first_match' ? n.rows!.slice(0, n.rows!.indexOf(row) + 1) : n.rows!;
    dependencies.set(n.id, calculationReferences({...n, rows:rows.map(r => r === row ? r : {...r, value:undefined})}));
  }
  const consumed = new Set([...structural.values()].flat());
  const roots = [...d.rules.calculations.filter(n => !consumed.has(n.id)), ...d.rules.checks,
    ...d.rules.manual, {id:'conclusion'}];
  const active = new Set<string>();
  function visit(id: string) {
    if (active.has(id) || excludedInputs.has(id)) return;
    active.add(id); (dependencies.get(id) || []).forEach(visit);
  }
  roots.forEach(n => visit(n.id));
  return {active, dependencies, excludedInputs, inactive:new Set(d.rules.calculations.filter(n => !active.has(n.id)).map(n => n.id))};
}

export type DecisionWarning = {key: string; node: RuleNode; reasons: string[]; affected: RuleNode[]};

/** Executor input trace IDs establish fact identity; identical labels never do.
 * Non-fact diagnostics (e.g. a zero denominator) remain visible as distinct reasons.
 */
export function decisionWarnings(d: DecisionResult, context = decisionApplicability(d)) {
  const index = ruleIndex(d.rules);
  const inputs = d.trace.filter(t => t.step === 'input' && t.id && t.reasons?.length).map(t => ({
    key:`fact:${t.id}:${t.event_index ?? ''}`, id:t.id!, node:index[t.id!] || index[t.id!.split('.')[0]], reasons:t.reasons!,
  })).filter(t => t.node);
  const warnings = new Map<string, DecisionWarning>();
  function add(key: string, node: RuleNode, reasons: string[], affected: RuleNode) {
    const item = warnings.get(key) || {key, node, reasons:[], affected:[]};
    item.reasons = [...new Set([...item.reasons, ...reasons])];
    if (!item.affected.some(n => n.id === affected.id)) item.affected.push(affected);
    warnings.set(key, item);
  }
  function collect(node: RuleNode, reasons: string[]) {
    const dependencies = new Set(inputDependencies(node, d.rules, context.dependencies));
    for (const reason of reasons) {
      const matches = inputs.filter(t => dependencies.has(t.id.split('.')[0]) && t.reasons.includes(reason));
      const facts = matches.filter(t => context.active.has(t.id.split('.')[0]));
      if (facts.length) facts.forEach(t => add(t.key, t.node, [reason], node));
      else if (!matches.length) add(`reason:${reason}`, node, [reason], node);
    }
  }
  d.rules.calculations.filter(n => !context.inactive.has(n.id)).forEach(n => collect(n, d.calculation_details?.[n.id]?.reasons || []));
  d.rules.checks.forEach(n => collect(n, d.checks[n.id]?.reasons || []));
  const covered = new Set<string>();
  d.rules.manual.forEach(n => d.trace.filter(t => t.step === 'manual' && (t.node_id || t.id) === n.id && t.result == null && t.reasons?.length).forEach(t => {
    collect(n, t.reasons!);
    // The executor wraps these same fact reasons in a manual-rule sentence.
    covered.add(`${n.label}还没核清：${t.reasons!.join('；')}`);
  }));
  d.trace.filter(t => t.step === 'row' && t.node_id === 'conclusion' && t.result == null && t.reasons?.length)
    .forEach(t => collect({id:'conclusion', ...d.rules.conclusion}, t.reasons!));
  const reasons = new Set([...warnings.values()].flatMap(w => w.reasons));
  const inactiveReasons = new Set(inputs.filter(t => !context.active.has(t.id.split('.')[0])).flatMap(t => t.reasons));
  const summary = [...warnings.values()].map(w => w.reasons.join('；'));
  summary.push(...new Set(d.conclusion.reasons.filter(r => !covered.has(r) && !reasons.has(r) && !inactiveReasons.has(r))));
  return {warnings:[...warnings.values()], summary};
}

export const gapGroups: Record<GapCategory | 'unclassified', {label: string; next: string}> = {
  author_material: {label:'作者补资料', next:'请作者补充可核对的依据资料，再重新运行。'},
  user_input: {label:'使用者补输入', next:'请补齐或修正本次运行输入，再重新运行。'},
  author_policy: {label:'需作者口径', next:'请作者明确判断标准，再重新运行。'},
  submission: {label:'提交或引用需修正', next:'请作者核对事实格式和引用原文，修正后重新运行。'},
  execution: {label:'执行被中断或预算卡住', next:'请重试；若仍未完成，请作者检查执行记录。'},
  unreadable: {label:'原文确实不可读', next:'请提供清晰的原文或重新解析资料。'},
  unclassified: {label:'原因尚未分类（历史结果）', next:'请作者核对执行记录，确认缺资料、缺口径还是尚未查完。'},
};
export type ResultGap = DecisionWarning & {category: keyof typeof gapGroups; message: string; next: string; chapters: string[]; priority: number};
export function auditFor(d: DecisionResult, id: string, eventIndex?: number) {
  return d.input_audit?.find(a => a.input_id === id && a.event_index === eventIndex);
}
function gapCategory(node: RuleNode, audit?: InputAudit): ResultGap['category'] {
  if (audit?.reason_category && audit.reason_category in gapGroups) return audit.reason_category;
  // Legacy host evidence: use machine-readable provenance, never Chinese diagnostics.
  if (audit?.source_errors?.length || (audit?.reported && !Object.keys(statusText).includes(audit.reported.status))) return 'submission';
  if (node.source === 'user_field') return 'user_input';
  return 'unclassified';
}
/** Public gaps are a separate projection from verbatim executor diagnostics. */
export function decisionGaps(d: DecisionResult, context = decisionApplicability(d)): ResultGap[] {
  const {warnings:raw, summary:legacySummary} = decisionWarnings(d, context);
  const index = ruleIndex(d.rules);
  // New host reasons may exist without an input trace (e.g. interrupted collection).
  for (const a of d.input_audit || []) {
    const key = `fact:${a.input_id}:${a.event_index ?? ''}`;
    if (a.reason_category && a.accepted.status !== 'value' && index[a.input_id] && !raw.some(w => w.key === key)) {
      raw.push({key, node:index[a.input_id], reasons:[], affected:d.rules.calculations.filter(n => !context.inactive.has(n.id) && inputDependencies(n,d.rules,context.dependencies).includes(a.input_id))});
    }
  }
  const manualInputs = d.rules.manual.flatMap(n => inputDependencies(n, d.rules, context.dependencies));
  const gaps = raw.flatMap((w): ResultGap[] => {
    const isFact = w.key.startsWith('fact:');
    if (!isFact) {
      const deps = inputDependencies(w.node,d.rules,context.dependencies);
      const explained = raw.some(f => f.key.startsWith('fact:') && deps.includes(f.node.id));
      const ratio = d.trace.find(t => t.step === 'ratio' && (t.node_id || t.id) === w.node.id);
      // Missing operands propagate fact gaps; a zero denominator is a distinct error.
      if (explained && w.node.op === 'ratio' && ratio && ratio.denominator !== 0 && (ratio.numerator == null || ratio.denominator == null)) return [];
    }
    const eventPart = isFact ? w.key.split(':')[2] : '';
    const a = isFact ? auditFor(d, w.node.id, eventPart ? Number(eventPart) : undefined) : undefined;
    if (a?.applicability === 'not_applicable' || (isFact && !context.active.has(w.node.id.split('.')[0]))) return [];
    const category = gapCategory(w.node, a);
    const status = a?.accepted.status || d.accepted_facts[w.node.id]?.status;
    const zeroDenominator = !isFact && d.trace.some(t => t.step === 'ratio' && (t.node_id || t.id) === w.node.id && t.denominator === 0);
    const state = category === 'submission' ? '事实格式或引用尚未通过核对' : category === 'unreadable' ? '原文确实不可读'
      : zeroDenominator ? '计算分母为 0，无法计分'
      : status === 'unreadable' ? '原文或出处尚未核实' : status === 'incomplete' ? '资料还没查完'
      : statusText[status || ''] || '计算条件尚未核清';
    const chapters = a?.affected_chapters?.length ? [...new Set(a.affected_chapters)]
      : [...new Set(w.affected.map(n => n.group || (n.id === 'conclusion' || d.rules.manual.some(m => m.id === n.id) ? '综合结论' : n.label)))];
    return [{...w, key:isFact ? w.key : `calculation:${w.node.id}`, category, chapters, message:`${w.node.label}：${a?.reason_detail || state}`, next:gapGroups[category].next,
      priority:a?.priority === 'safety' ? 0 : manualInputs.includes(w.node.id) ? 1 + manualInputs.indexOf(w.node.id) : 100}];
  });
  // A triggered manual rule must stay visible even without unknown input reasons.
  for (const n of d.rules.manual) {
    if (!d.trace.some(t => t.step === 'manual' && (t.node_id || t.id) === n.id && t.result === true)) continue;
    gaps.unshift({key:`manual:${n.id}`, node:n, reasons:[], affected:[n], category:'author_policy',
      message:n.label, next:gapGroups.author_policy.next, chapters:[n.group || '综合结论'], priority:0});
  }
  // Old/custom results may have only a conclusion reason. Keep the block visible,
  // but never promote author/model prose into a public gap description.
  if (!gaps.length && d.conclusion.id === 'manual' && legacySummary.length) {
    gaps.push({key:'conclusion', node:{id:'conclusion', ...d.rules.conclusion}, reasons:[], affected:[], category:'unclassified',
      message:'综合结论的判断依据尚未核清', next:gapGroups.unclassified.next, chapters:['综合结论'], priority:2});
  }
  const unique = new Map<string, ResultGap>();
  for (const gap of gaps) {
    const previous = unique.get(gap.key);
    unique.set(gap.key, previous ? {...previous, reasons:[...new Set([...previous.reasons,...gap.reasons])], chapters:[...new Set([...previous.chapters,...gap.chapters])]} : gap);
  }
  return [...unique.values()].sort((a,b) => a.priority - b.priority);
}
export function gapSummary(d: DecisionResult): string {
  const gaps = decisionGaps(d);
  return [...new Set(gaps.map(g => g.category))].map(category => `${gapGroups[category].label} ${gaps.filter(g => g.category === category).length} 项`).join('；');
}

/** decision/v1 has no output-role flag. Use explicit score bounds and the dependency graph,
 * with the same group strings used by ruleSections/DecisionRulesView as chapter boundaries.
 * A total is a sum referenced by the conclusion, or an ungrouped terminal sum. Chapter
 * subtotals are grouped sums not consumed inside their own group. No label/ID matching.
 */
export function resultScoreNodes(rules: DecisionRules): {summary: RuleNode[]; totals: RuleNode[]; details: RuleNode[]} {
  const candidates = rules.calculations.filter(n => !n.each && (n.unit === '分' || ['sum', 'select', 'ratio'].includes(n.op || '')));
  const refs = new Map(rules.calculations.map(n => [n.id, calculationReferences(n)]));
  const conclusionRefs = new Set(calculationReferences(rules.conclusion));
  const totals = candidates.filter(n => n.op === 'sum' && (conclusionRefs.has(n.id) ||
    (!n.group && !rules.calculations.some(parent => refs.get(parent.id)?.includes(n.id)))));
  const totalRefs = new Set(totals.flatMap(n => refs.get(n.id) || []));
  const guardedRatios = new Set(candidates.filter(n => n.op === 'ratio' && rules.calculations.some(p => p.op === 'select' && p.rows?.some(r => typeof r.value === 'object' && r.value.ref === n.id))).map(n => n.id));
  const summary = candidates.filter(n => !guardedRatios.has(n.id) && (n.max != null || totals.includes(n) || conclusionRefs.has(n.id) || totalRefs.has(n.id) ||
    (n.op === 'sum' && !!n.group && !rules.calculations.some(parent => parent.group === n.group && refs.get(parent.id)?.includes(n.id)))));
  return {summary, totals, details: rules.calculations.filter(n => !summary.includes(n))};
}

export type ScoreLine = {key: string; node: RuleNode; kind: 'item' | 'subtotal' | 'chapter' | 'total'; score: number | null; maximum?: number; tier: string; note?: string};
export type ScoreChapter = {label: string; node: RuleNode; lines: ScoreLine[]};
/** Expand the saved sum operands/selected rows, never evaluate a condition or total.
 * Multiplying a saved operand by its saved weight only formats that contribution;
 * subtotals, clipping and final scores always come from calculations.
 */
export function decisionScoreChapters(d: DecisionResult): ScoreChapter[] {
  const context = decisionApplicability(d), index = ruleIndex(d.rules);
  const {totals, summary} = resultScoreNodes(d.rules);
  const parents = new Map(d.rules.calculations.map(n => [n.id, calculationReferences(n)]));
  const chapters = summary.filter(n => !context.inactive.has(n.id) && !totals.includes(n) &&
    !d.rules.calculations.some(p => !context.inactive.has(p.id) && !totals.includes(p) && p.group === n.group && parents.get(p.id)?.includes(n.id)));
  function savedSelection(n: RuleNode) {
    const selected = d.trace.filter(t => t.step === 'selected' && (t.node_id || t.id) === n.id && t.event_index == null);
    if (selected.length !== 1) return;
    const t = selected[0], row = n.rows?.find(r => r.id === t.row_id);
    if (t.selected_ref && (typeof row?.value !== 'object' || row.value.ref !== t.selected_ref)) return;
    return row;
  }
  function maximum(ref: string, seen = new Set<string>()): number | undefined {
    const id = ref.replace(/\.value$/, ''), n = index[id];
    if (!n || seen.has(id)) return;
    if (n.max != null) return n.max;
    if (n.type === 'boolean') return 1;
    if (n.type === 'choice') {
      const scores = n.options?.map(o => o.value);
      return scores?.length && scores.every(v => typeof v === 'number') ? Math.max(...scores as number[]) : undefined;
    }
    const next = new Set(seen).add(id);
    if (n.op === 'sum' && (n.init ?? 0) >= 0 && n.terms?.every(t => (t.weight ?? 1) >= 0)) {
      const values = n.terms.map(t => t.literal ?? (t.ref ? maximum(t.ref, next) : undefined));
      if (values.every(v => v != null)) return (n.init ?? 0) + values.reduce<number>((sum,v,i) => sum + v! * (n.terms![i].weight ?? 1), 0);
    }
    if (n.op === 'sum' && (n.init ?? 0) > 0 && n.terms?.every(t => (t.weight ?? 1) < 0)) return n.init;
    if (n.op === 'select') {
      const values = n.rows?.map(r => typeof r.value === 'number' ? r.value : r.value ? maximum(r.value.ref, next) : undefined);
      if (values?.length && values.every(v => v != null)) return Math.max(...values as number[]);
    }
  }
  const number = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? value : null;
  function line(n: RuleNode, key: string, kind: ScoreLine['kind']): ScoreLine {
    const row = savedSelection(n), score = number(d.calculations[n.id]);
    return {key, node:n, kind, score, maximum:maximum(n.id), tier:row?.label || '', note:score == null ? '尚未核清，未计分；请查看缺口与原文。' : undefined};
  }
  function expand(n: RuleNode, key: string, kind: ScoreLine['kind'], seen = new Set<string>()): ScoreLine[] {
    if (seen.has(n.id) || context.inactive.has(n.id)) return [];
    const next = new Set(seen).add(n.id), current = line(n,key,kind);
    if (n.op === 'select') {
      const row = savedSelection(n), ref = row && typeof row.value === 'object' ? row.value.ref : undefined;
      const child = ref ? index[ref.replace(/\.value$/, '')] : undefined;
      if (child?.op === 'sum') return [...expand(child,`${key}/${child.id}`,'subtotal',next).slice(0,-1), {...current, node:{...n,label:child.label}}];
      if (child?.type) current.node = {...n, label:child.label};
      if (child?.type) {
        const fact = d.accepted_facts[child.id], fallback = d.trace.find(t => t.step === 'default' && t.id === child.id);
        current.tier = fallback ? `证据不足，按标准采用 ${inputValueText(child,fallback.result)}`
          : fact?.status === 'value' ? inputValueText(child,fact.value) : current.tier;
      }
      if (kind === 'subtotal') current.kind = 'item';
      return [current]; // Ratio dependencies stay in calculation details, not as scores.
    }
    if (n.op !== 'sum') return [{...current, kind:kind === 'subtotal' ? 'item' : kind}];
    const saved = d.trace.filter(t => t.step === 'sum' && (t.node_id || t.id) === n.id && t.event_index == null);
    const operands = saved.length === 1 && Array.isArray(saved[0].operands) ? saved[0].operands as {ref?: string | null; value?: unknown; weight?: number}[] : [];
    const children = (n.terms || []).flatMap((term,i): ScoreLine[] => {
      const ref = term.ref, child = ref ? index[ref.replace(/\.value$/, '')] : undefined;
      const childKey = `${key}/${i}`;
      if (child?.op && (term.weight ?? 1) === 1) return expand(child,childKey,'subtotal',next);
      if (!child && term.literal == null) return [];
      const operand = operands[i];
      const valid = operand && (operand.ref ?? undefined) === ref && (operand.weight ?? 1) === (term.weight ?? 1);
      const raw = valid ? (typeof operand.value === 'boolean' ? Number(operand.value) : number(operand.value)) : null;
      const score = raw == null ? null : raw * (operand.weight ?? 1);
      const fact = ref ? d.accepted_facts[ref.replace(/\.value$/, '')] : undefined;
      const defaulted = ref ? d.trace.find(t => t.step === 'default' && t.id === ref.replace(/\.value$/, '')) : undefined;
      const cap = ref ? maximum(ref) : term.literal;
      return [{key:childKey, node:child || {id:n.id, label:'固定计分'}, kind:'item', score,
        maximum:cap == null || (term.weight ?? 1) < 0 ? undefined : cap * (term.weight ?? 1),
        tier:defaulted ? `证据不足，按标准采用 ${inputValueText(child,defaulted.result)}` : fact?.status === 'value' ? inputValueText(child,fact.value) : term.literal != null ? '固定值' : '',
        note:score == null ? '未记录可核对的计分值；未知留空。' : undefined}];
    });
    return [...children, current];
  }
  return [...chapters.map(n => ({label:n.group || '评分', node:n, lines:expand(n,n.id,'chapter')})),
    ...totals.filter(n => !context.inactive.has(n.id)).map(n => ({label:'总分', node:n, lines:[line(n,n.id,'total')]}))];
}
const valueText = (v: unknown): string => v === true ? '有' : v === false ? '没有' : Array.isArray(v) ? v.map(valueText).join('、') : String(v ?? '待人工判断');
export function operandText(value: Operand, rules: DecisionRules): string {
  if ('literal' in value) return valueText(value.literal);
  const suffix = /\.(hit_count|unknown_count|hit|value)$/.exec(value.ref);
  const key = suffix ? value.ref.slice(0, -suffix[0].length) : value.ref;
  return (ruleIndex(rules)[key]?.label || key) + (suffix ? ({hit: '是否出现', hit_count: '出现次数', unknown_count: '未核清次数', value: '得分'}[suffix[1]]) : '');
}
export function conditionText(c: Condition | undefined, rules: DecisionRules): string {
  if (!c) return '';
  if ('all' in c) return c.all.map((item, index) => {
    const text=conditionText(item,rules), previous=c.all[index-1];
    const range=(v:Condition | undefined)=>v && 'op' in v && ['lt','lte','gt','gte'].includes(v.op) && 'ref' in v.left ? v.left.ref : null;
    const key=range(item);
    return index && key && key===range(previous) ? `、${text.slice(operandText({ref:key},rules).length).trimStart()}` : `${index?'，且':''}${text}`;
  }).join('');
  if ('any' in c) return c.any.map(i => `（${conditionText(i, rules)}）`).join('，或者');
  if ('not' in c) {
    if ('op' in c.not && c.not.op === 'eq' && 'literal' in c.not.right && typeof c.not.right.literal === 'boolean') return conditionText({...c.not, right: {literal: !c.not.right.literal}}, rules);
    return `不满足“${conditionText(c.not, rules)}”`;
  }
  if ('state_is' in c) return `${operandText({ref: c.state_is}, rules)}：${statusText[c.status] || c.status}`;
  if ('literal' in c.left && 'literal' in c.right && c.op === 'eq' && c.left.literal === true && c.right.literal === true) return '其他情况';
  if ('literal' in c.left && 'ref' in c.right && c.op !== 'in') {
    const reverse: Record<string, string> = {gt:'lt', gte:'lte', lt:'gt', lte:'gte', eq:'eq', ne:'ne'};
    return conditionText({op:reverse[c.op] || c.op, left:c.right, right:c.left}, rules);
  }
  const left = operandText(c.left, rules);
  const ref = 'ref' in c.left ? ruleIndex(rules)[c.left.ref] : undefined;
  if (ref?.type!=='choice' && 'literal' in c.right && typeof c.right.literal === 'boolean' && ['eq', 'ne'].includes(c.op)) {
    const yes = c.op === 'eq' ? c.right.literal : !c.right.literal;
    // "临床是否有替代药" reads naturally only as a question with an answer.
    if (/是否/.test(left.replace(/^是否/, ''))) return `${left}：${yes ? '是' : '否'}`;
    const label=left.replace(/^是否/, '');
    return yes ? label : /^有/.test(label) ? `不存在“${label}”的情况` : `没有${label}`;
  }
  const right = c.op === 'in' && 'literal' in c.right && Array.isArray(c.right.literal)
    ? c.right.literal.map(v => inputValueText(ref, v)).join('、') : 'literal' in c.right ? inputValueText(ref, c.right.literal) : operandText(c.right, rules);
  const unit = ref?.unit ? ` ${unitText(ref.unit)}` : '';
  const text: Record<string, string> = {eq: `${left}为${right}${unit}`, ne: `${left}不是${right}${unit}`, gte: `${left} ${right}${unit}及以上`, gt: `${left}超过 ${right}${unit}`, lt: `${left}不足 ${right}${unit}`, lte: `${left} ${right}${unit}及以下`, in: `${left}属于${right}`};
  if (['eq','ne'].includes(c.op) && ['是','否'].includes(right)) {
    const yes=(c.op==='eq')===(right==='是');
    return yes ? left.replace(/^是否/, '') : `不是${left.replace(/^是否/, '')}`;
  }
  return text[c.op] || left;
}
export function inputValueText(node: RuleNode | undefined, value: unknown): string {
  const byId=node?.options?.find(o => o.id === value);
  const byValue=node?.options?.filter(o => o.value !== undefined && typeof o.value === typeof value && o.value === value);
  return byId?.label || (byValue?.length===1 ? byValue[0].label : valueText(value));
}
export function missingText(node: RuleNode): string {
  const m = node.missing;
  return m?.action === 'use_value' ? `${(m.statuses || []).map(s => statusText[s]).join('、')}时，按 ${inputValueText(node, m.value)} 处理（证据不足）${m.basis?.quote ? `；依据：${m.basis.quote}` : ''}` : '找不到判断依据、看不清或原文互相矛盾时，待人工判断';
}
export function scoreValueText(value: RuleNode['value'], rules: DecisionRules): string {
  if (value && typeof value === 'object') return `取 ${operandText(value, rules)}${value.ref.endsWith('.value') || /得分$/.test(operandText(value,rules)) ? '' : '得分'}`;
  return `${value} 分`;
}
export function selectedScoreText(t: {row_id?: string; selected_ref?: string; result?: unknown; reasons?: string[]}, node: RuleNode, rules: DecisionRules): string {
  const row=node.rows?.find(r=>r.id===t.row_id);
  return `本次${row?.when ? `：${conditionText(row.when,rules)}时，` : '：'}${t.selected_ref ? scoreValueText({ref:t.selected_ref},rules) : `得 ${String(t.result ?? '待人工判断')} 分`}；取到 ${String(t.result ?? '待人工判断')} 分${t.reasons?.length ? `；${t.reasons.join('；')}` : ''}`;
}
export function calculationText(n: RuleNode, rules: DecisionRules): string {
  if (n.op === 'select') return `${n.mode === 'first_match' ? '按以下顺序，以首个满足的条件计分；后面的不再采用。' : ''}${(n.rows || []).map(r => `${r.when ? conditionText(r.when, rules) : r.label}时，${typeof r.value==='object'?scoreValueText(r.value,rules):`${r.value} ${unitText(n.unit) || '分'}`}`).join('；')}`;
  if (n.op === 'ratio') return `${operandText(n.numerator!, rules)} ÷ ${operandText(n.denominator!, rules)} × ${n.scale ?? 1}${n.max != null ? `，最高 ${n.max} ${unitText(n.unit)}` : ''}${n.min != null ? `，最低 ${n.min} ${unitText(n.unit)}` : ''}${n.round != null ? `，先截取上下限，再四舍五入保留 ${n.round} 位小数` : ''}`;
  if (n.op === 'elapsed') return `从${operandText(n.from!, rules)}到${operandText(n.to!, rules)}，按${{hours:'小时', minutes:'分钟', days:'天'}[n.unit || ''] || n.unit}计算相隔时间`;
  if (n.op === 'count') return `统计${n.of ? operandText({ref:n.of}, rules) : (n.refs || []).map(ref => operandText({ref}, rules)).join('、')}${n.where ? `中${conditionText(n.where, rules)}` : ''}的次数`;
  if (n.op==='sum' && !(n.init ?? 0) && n.terms?.every(t=>(t.weight ?? 1)===1)) {
    const derived=simpleSumMaximum(n,rules);
    const maximum=n.max ?? (derived===undefined?undefined:Math.max(derived,n.min ?? -Infinity));
    const terms=n.terms.map(t=>t.ref?operandText({ref:t.ref},rules):String(t.literal)).join('、');
    return `由 ${terms} 相加${maximum!=null?`，最高 ${maximum} ${unitText(n.unit) || '分'}`:''}${n.min!=null?`，最低 ${n.min} ${unitText(n.unit) || '分'}`:''}`;
  }
  const terms = (n.terms || []).map(t => {
    const weight = t.weight ?? 1;
    const amount = t.ref ? operandText({ref:t.ref}, rules) : String(t.literal);
    return `${weight < 0 ? '减去' : '加上'}${amount}${Math.abs(weight) !== 1 ? `的 ${Math.abs(weight)} 倍` : ''}`;
  });
  return `从 ${n.init || 0} ${unitText(n.unit)}开始，${terms.join('，')}${n.max != null ? `；${/扣/.test(n.label) ? '每类最多扣' : '最高得'} ${n.max} ${unitText(n.unit)}` : ''}${n.min != null ? `；最低 ${n.min} ${unitText(n.unit)}` : ''}`;

}
export function simpleSumMaximum(n:RuleNode,rules:DecisionRules):number | undefined {
  if(n.op!=='sum' || (n.init ?? 0)!==0 || !n.terms?.every(t=>(t.weight ?? 1)===1))return;
  const index=ruleIndex(rules);
  // Highest reachable score, following score references; undefined when not provable.
  const highest=(ref:string,seen:Set<string>):number | undefined=>{
    const id=ref.replace(/\.value$/,''), node=index[id];
    if(!node || seen.has(id))return;
    const next=new Set(seen).add(id);
    if(ref.endsWith('.value')){const v=node.options?.map(o=>o.value);return v?.length && v.every(x=>typeof x==='number')?Math.max(...v as number[]):undefined;}
    if(node.type==='boolean')return 1;
    let value:number | undefined;
    if(node.op==='select'){
      const v=(node.rows || []).map(r=>typeof r.value==='number'?r.value:r.value && typeof r.value==='object' && 'ref' in r.value?highest(String(r.value.ref),next):undefined);
      value=v.length && v.every(x=>x!==undefined)?Math.max(...v as number[]):undefined;
    } else if(node.op==='sum'){
      let total=node.init ?? 0;
      for(const t of node.terms || []){
        const w=t.weight ?? 1, x=t.literal!==undefined?t.literal:t.ref?highest(t.ref,next):undefined;
        if(x===undefined || w<0){total=NaN;break;}
        total+=w*x;
      }
      value=Number.isNaN(total)?undefined:total;
    }
    if(node.max!=null)return value===undefined?node.max:Math.min(value,node.max);
    return value;
  };
  let total=0;
  for(const t of n.terms){
    const x=t.literal!==undefined?t.literal:t.ref?highest(t.ref,new Set([n.id])):undefined;
    if(x===undefined)return;
    total+=x;
  }
  return total;
}

export function ratioTraceText(t: {numerator?: number | null; denominator?: number | null; scale?: number; raw_result?: number | null; clipped_result?: number | null; result?: unknown; reasons?: string[]}, unit?: string | null): string {
  const value = (v: unknown) => v == null ? '待人工判断' : String(v);
  return `本次代入：${value(t.numerator)} ÷ ${value(t.denominator)} × ${t.scale ?? 1}；计算值 ${value(t.raw_result)}；截取后 ${value(t.clipped_result)}；最终 ${value(t.result)} ${unitText(unit)}${t.reasons?.length ? `；${t.reasons.join('；')}` : ''}`;
}
export function conclusionRuleText(n: RuleNode, rules: DecisionRules): string {
  return `${n.label.includes('否决') ? '单项否决：' : ''}${n.when ? conditionText(n.when, rules) : n.label}，评为${rules.conclusion.options.find(o => o.id === n.result)?.label || n.result}`;
}
export function ruleSections(rules: DecisionRules) {
  return [
    {title:'要从材料里找的内容', rows:rules.inputs.flatMap(n => [n, ...(n.items || []).map(i => ({...i, id:`${n.id}.${i.id}`, label:`${n.label} · ${i.label}`, group:i.group || n.group}))]).map(n => ({...n, text:`${n.meaning || n.label}${n.options?.length ? `；可选：${n.options.map(o => o.label).join('、')}` : ''}。${missingText(n)}`}))},
    {title:'评分 / 扣分标准', rows:rules.calculations.map(n => ({...n, text:calculationText(n, rules)}))},
    {title:'质控问题', rows:rules.checks.map(n => ({...n, text:n.when ? conditionText(n.when, rules) : ''}))},
    {title:'等级 / 建议标准（含单项否决）', rows:rules.conclusion.rows.map(n => ({...n, text:conclusionRuleText(n, rules)}))},
    {title:'哪些情况需要人工判断', rows:[...rules.manual.map(n => ({...n, text:`${n.when ? conditionText(n.when, rules) : ''}：${n.reason}`})), {id:'unmatched', label:'没有符合的等级 / 建议', text:'待人工判断'}]},
  ];
}

/** Dependencies are for locating saved sources/default notices, never for evaluating a rule. */
export function inputDependencies(node: RuleNode, rules: DecisionRules, dependencies?: Map<string, string[]>): string[] {
  const index={...ruleIndex(rules), [node.id]:node};const seen=new Set<string>();const inputs=new Set<string>();
  function visit(key: string) {
    key=key.replace(/\.(hit|hit_count|unknown_count|value)$/, '');
    if(seen.has(key)) return;seen.add(key);
    if(rules.inputs.some(n => n.id === key)) inputs.add(key);
    const n=index[key];if(!n) {if(key.includes('.')) visit(key.split('.')[0]);return;}
    (dependencies?.get(key) || calculationReferences(n)).forEach(visit);
  }
  visit(node.id);return [...inputs];
}

export function timeStandardText(n: RuleNode, rules: DecisionRules): string {
  const matches = rules.checks.filter(c => JSON.stringify(c.when).includes(`"${n.id}"`));
  return matches.map(c => {
    const w=c.when;
    if(w && 'op' in w && 'ref' in w.left && w.left.ref === n.id && 'literal' in w.right) {
      const word: Record<string,string>={gt:'不超过',gte:'少于',lt:'至少',lte:'超过'};
      if(word[w.op]) return `${n.label}${word[w.op]} ${String(w.right.literal)} ${{hours:'小时',minutes:'分钟',days:'天'}[n.unit || ''] || n.unit || ''}`;
    }
    return w ? `出现问题的条件：${conditionText(w,rules)}` : c.label;
  }).join('；') || '见评分标准';
}

export function ruleNodes(rules: AuthorRules): AuthorNode[] {
  return [...rules.inputs,...rules.calculations,...rules.checks,...rules.manual,
    {id:'conclusion',...rules.conclusion}];
}
export function findRule(rules: AuthorRules, id: string): AuthorNode | undefined {
  for(const node of ruleNodes(rules)) {
    if(node.id===id)return node;
    const child=[...(node.rows || [])].find(n=>n.id===id) || node.items?.find(n=>`${node.id}.${n.id}`===id);
    if(child)return child;
  }
  const [parent,field]=id.split('.');
  const check=rules.checks.find(n=>n.id===parent);
  const suffix=({hit:'是否发生',hit_count:'发生次数',unknown_count:'尚未核清的次数'} as Record<string,string>)[field];
  if(check && suffix)return {id,label:`${check.label}的${suffix}`};
}
export function replaceRule(rules: AuthorRules, id: string, value: AuthorNode): AuthorRules {
  const copy=structuredClone(rules);
  if(id==='conclusion') { const {id:_,...content}=value;copy.conclusion=content as AuthorRules['conclusion'];return copy; }
  for(const key of ['inputs','calculations','checks','manual'] as const) {
    copy[key]=copy[key].map(node=>node.id===id?value:{...node,
      ...(node.rows?{rows:node.rows.map(n=>n.id===id?value:n)}:{}),...(node.items?{items:node.items.map(n=>n.id===id?value:n)}:{})});
  }
  copy.conclusion.rows=copy.conclusion.rows.map(n=>n.id===id?value:n);
  return copy;
}

export function ruleSummary(node: AuthorNode, rules: AuthorRules): string {
  if(node.when)return conditionText(node.when,rules)+(node.value!==undefined?`，${typeof node.value==='number'?`得 ${node.value} 分`:scoreValueText(node.value,rules)}`:node.result?`，${rules.conclusion.options.find(o=>o.id===node.result)?.label || ''}`:'');
  if(node.instruction)return node.instruction;
  if(node.rows)return node.rows.slice(0,4).map(n=>n.label).join(' · ')+(node.rows.length>4?`等 ${node.rows.length} 种情况`:'');
  if(node.op==='ratio')return calculationText(node,rules);
  if(node.op==='sum')return calculationText(node,rules);
  if(node.op==='elapsed')return `${node.from?operandText(node.from,rules):''}到${node.to?operandText(node.to,rules):''}，按${{minutes:'分钟',hours:'小时',days:'天'}[node.unit as 'hours'] || '实际时间'}计算`;
  if(node.op==='count')return '按已核对的资料统计次数';
  return node.reason || node.label;
}

export function rowConditionText(row: AuthorNode, rules: AuthorRules): string {
  const text=conditionText(row.when,rules), label=row.label.trim();
  const flat=(v:string)=>v.replace(/[\s，,：:。；;]/g,'');
  if(!text || flat(label)===flat(text))return label || text;
  const c=row.when;
  if(c && 'op' in c && c.op==='eq') {
    const ref='ref' in c.left?c.left.ref:'ref' in c.right?c.right.ref:undefined;
    const literal='literal' in c.right?c.right.literal:'literal' in c.left?c.left.literal:undefined;
    if(ref && flat(label)===flat(inputValueText(ruleIndex(rules)[ref],literal)))return label;
    if(typeof literal==='boolean' && (literal?['是','有','符合']:['否','没有','不符合']).includes(label))return label;
  }
  return `${label}：${text}`;
}

export function authorSentence(quote:string | undefined, authorText:string):string {
  if(!quote || quote.replace(/\s/g,'').length>400)return '';
  const flat=quote.replace(/\s/g,'');
  return authorText.split(/(?<=[。！？!?；;])|\n/).find(s=>s.length<=400 && s.replace(/\s/g,'').includes(flat))?.trim() || '';
}
