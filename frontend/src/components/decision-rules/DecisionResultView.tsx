'use client';
import { useState } from 'react';
import type { ReactNode } from 'react';
import type { AuthorResultView, ResultSource } from '@/lib/api';
import { SourcePanel } from '@/components/result-view/AuthorResult';
import { MarkdownRenderer } from '@/components/chat/MarkdownRenderer';
import { calculationText, conditionText, conclusionRuleText, inputDependencies, inputValueText, ruleIndex, statusText, timeStandardText } from './presentation';
import type { DecisionResult, RuleNode } from './types';

export function DecisionResultView({decision: d, view, objectLabel, children}: {decision: DecisionResult; view?: AuthorResultView | null; objectLabel?: string; children?: ReactNode}) {
  const [selected, setSelected] = useState<string | null>(null);
  const nodes = ruleIndex(d.rules);
  const refs: Record<string, ResultSource> = {...view?.refs};
  Object.entries(d.source_catalog || {}).forEach(([key, values]) => values.forEach((s, i) => {refs[`${key}:${i}`] = {...s, quote:s.quote || s.excerpt};}));
  const sourceIds = (node: RuleNode): string[] => {
    const found = new Set<string>();
    function collect(value: unknown) {
      if (!value || typeof value !== 'object') return;
      if (Array.isArray(value)) {value.forEach(collect); return;}
      const item = value as Record<string, unknown>;
      if (Array.isArray(item.sources)) item.sources.forEach(s => { if (s && typeof s.source_ref === 'string') (d.source_catalog[s.source_ref] || []).forEach((_, i) => found.add(`${s.source_ref}:${i}`)); });
      if (item.value && typeof item.value === 'object') Object.values(item.value).forEach(collect);
    }
    inputDependencies(node, d.rules).forEach(id => collect(d.accepted_facts[id]));return [...found];
  };
  function defaultReason(id: string, status?: string) {
    const audit=d.input_audit?.find(a => a.input_id===id);
    if(status==='incomplete') return audit?.reported == null ? '未提供资料' : '本次未找到依据（尚未查完）';
    return statusText[status || ''] || '本次未找到依据';
  }
  function sources(ids: string[]) {
    return ids.map(id => <button type="button" key={id} className="ml-2 text-primary underline" onClick={() => setSelected(id)}>{refs[id]?.document_name || '本次原文'}{refs[id]?.page_no ? ` 第${refs[id].page_no}页` : ''}</button>);
  }
  const manual = d.conclusion.id === 'manual';
  const edit = view?.conclusion?.edit;
  const selectedRow = [...d.trace].reverse().find(t => t.step === 'selected' && (t.node_id === 'conclusion' || t.id === 'conclusion'));
  const conclusionRule = d.rules.conclusion.rows.find(r => r.id === selectedRow?.row_id);
  const scores = d.rules.calculations.filter(n => n.unit === '分');
  const displayedScores = scores.length ? scores : d.rules.calculations.filter(n => ['sum','select'].includes(n.op || ''));
  const known = displayedScores.filter(n => d.calculations[n.id] != null && !Array.isArray(d.calculations[n.id]));
  const totals = known.filter(n => n.op === 'sum');
  const checkRows = d.rules.checks;
  const good = checkRows.filter(n => d.checks[n.id]?.hit === false && d.checks[n.id]?.unknown_count === 0);
  const attention = checkRows.filter(n => !good.includes(n));
  const defaults = d.trace.filter(t => t.step === 'default');
  const title = objectLabel || '本次对象';
  function checkCard(n: RuleNode) { const c=d.checks[n.id];return <article key={n.id} className="rounded border p-3"><h3 className="font-medium">{n.label} {c?.hit_count ? `· 已确认 ${c.hit_count} 次` : ''}{c?.unknown_count !== 0 || c?.hit == null ? ' · 待人工判断' : ''}</h3><p>{n.when ? conditionText(n.when, d.rules) : ''}</p>{c?.reasons?.length ? <p>{c.reasons.join('；')}</p> : null}{sources(sourceIds(n))}</article>; }
  const times = d.rules.calculations.filter(n => n.op === 'elapsed');
  function normalTime(n: RuleNode) {
    const related = checkRows.filter(c => JSON.stringify(c.when).includes(`"${n.id}"`));
    return related.length > 0 && related.every(c => good.includes(c));
  }
  const activeTimes = times.filter(n => !normalTime(n));
  function timeCard(n: RuleNode) {
    const steps = d.trace.filter(t => t.step === 'elapsed' && t.id === n.id);
    return <section key={n.id} className="rounded border p-3" aria-label={n.label}>
      <h3>{n.label}</h3>
      {steps.length ? steps.map((t,i) => {
        const args = Array.isArray(t.operands) ? t.operands : [];
        return <p key={i}>起点：{String(args[0] ?? '待人工判断')}；终点：{String(args[1] ?? '待人工判断')}；相隔：{String(t.result ?? '待人工判断')} {({hours:'小时', days:'天', minutes:'分钟'}[n.unit || ''])}；标准要求：{timeStandardText(n, d.rules)}</p>;
      }) : <p>起点 / 终点 / 相隔：待人工判断；标准要求：{timeStandardText(n, d.rules)}</p>}
      {sources(sourceIds(n))}
    </section>;
  }
  return <div data-testid="decision-result" className="flex flex-wrap items-start gap-4">
    <div className="min-w-0 flex-[999_1_560px] space-y-4">
      <section className="rounded-xl border bg-secondary p-5" aria-label="本次评价结论"><p className="text-sm text-muted-foreground">{title} · 本次{d.rules.title}</p>
        {edit ? <><p>人工改判</p><h2 className="text-3xl font-semibold">{view?.conclusion?.value || '待人工判断'}</h2><p>{edit.reason}</p><p>系统计算原值：{manual ? '待人工判断' : d.conclusion.label}；原值和依据保留如下。</p></>
          : <h2 className="text-3xl font-semibold">{!d.completed ? '未完成' : manual ? '待人工判断' : d.conclusion.label}</h2>}
        {!d.completed ? <p>本次运行未完成，已保存的计算仅供核对，尚未形成正式结论。</p> : manual ? <><p>{edit ? '系统当时已确认部分：' : '已确认部分：'}{known.length ? known.map(n => `${n.label} ${d.calculations[n.id]}${n.unit || ''}`).join('；') : '尚无可确认的分数'}</p><p>{edit ? '系统当时待核对：' : '还需核对：'}{d.conclusion.reasons?.join('；') || '有判断依据尚未核清'}</p></>
          : <p>{edit ? '系统计算依据：' : ''}{(totals.length ? totals : known).slice(-2).map(n => `${n.label} ${d.calculations[n.id]}${n.unit || ''}`).join('；')}{conclusionRule ? `；${conclusionRuleText(conclusionRule, d.rules)}` : ''}</p>}
        {defaults.map((t, i) => <p key={i} className="mt-2 text-warning-fg">{nodes[t.id || '']?.label || '本项'}：{defaultReason(t.id || '', t.status)}（证据不足），按评分标准采用 {inputValueText(nodes[t.id || ''], t.result)}。{t.basis?.author_text || t.basis?.quote}</p>)}
      </section>
      {checkRows.length ? <section aria-label="质控问题" className="space-y-2">{attention.map(checkCard)}<details className="rounded border p-3"><summary>已检查，未发现问题 {good.length} 项（可展开抽查）</summary>{good.map(checkCard)}{times.filter(normalTime).map(timeCard)}</details></section> : null}
      {displayedScores.length > 0 && <table className="w-full text-left text-sm"><thead><tr><th>评分项</th><th>得分 / 满分</th><th>依据</th></tr></thead><tbody>{displayedScores.filter(n => !/扣/.test(n.label) || d.calculations[n.id] !== 0).map(n => {
        const field = view?.fields.find(f => f.key === n.id || f.label === n.label);
        const full = n.max ?? (n.op === 'select' ? Math.max(...(n.rows || []).map(r => r.value ?? 0)) : n.init && n.terms?.every(t => (t.weight ?? 1) < 0) ? n.init : null);
        return <tr key={n.id} className="border-t"><td className="py-3">{n.label}</td><td>{field?.edit ? <>{String(field.value)}（人工修改；系统原值 {String(d.calculations[n.id] ?? '待人工判断')}）</> : String(d.calculations[n.id] ?? '待人工判断')} / {full ?? '标准未设满分'}</td><td>{sources(sourceIds(n))}{inputDependencies(n,d.rules).filter(id=>nodes[id]?.type==='choice' && d.accepted_facts[id]?.status==='value').map(id=><p key={id}>{nodes[id].label}：{inputValueText(nodes[id],d.accepted_facts[id].value)}</p>)}{defaults.filter(t => inputDependencies(n, d.rules).includes(t.id || '')).map((t,i) => <p key={i}>{nodes[t.id || '']?.label}：{defaultReason(t.id || '', t.status)}（证据不足），按评分标准采用 {inputValueText(nodes[t.id || ''], t.result)}</p>)}{n.basis && <p>{n.basis.quote || n.basis.author_text}</p>}</td></tr>;
      })}</tbody></table>}
      {activeTimes.map(timeCard)}
      <details className="rounded border p-4"><summary>怎么算的</summary><p>根据本次已核对的内容，按评分规则逐步计算。</p><ol className="list-decimal pl-5">{d.rules.calculations.map(n => <li key={n.id}>{n.label}：{calculationText(n, d.rules)}；本次结果 {String(d.calculations[n.id] ?? '待人工判断')}</li>)}</ol></details>
      <details className="rounded border p-4"><summary>补充评价说明（不参与评分）</summary>{view?.supplementary_sections?.length ? view.supplementary_sections.map(s => <section key={s.key}><h3>{s.title}</h3><MarkdownRenderer content={s.text} />{sources(s.sources)}</section>) : <><MarkdownRenderer content={d.supplementary_output || '无补充说明'} />{sources(Array.from(new Set(Array.from((d.supplementary_output || '').matchAll(/\[\[source:([^\]\s]+)\]\]/g)).flatMap(m => (d.source_catalog[m[1]] || []).map((_, i) => `${m[1]}:${i}`)))))}</>}</details>
      {children}
    </div><aside className="min-w-0 flex-[1_1_320px] rounded border p-4" aria-label="出处"><SourcePanel id={selected} source={selected ? refs[selected] : undefined} refs={refs} /></aside>
  </div>;
}
