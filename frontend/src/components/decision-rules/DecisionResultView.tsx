'use client';
import { useState } from 'react';
import type { ReactNode } from 'react';
import type { AuthorResultView, ResultSource } from '@/lib/api';
import { SourcePanel } from '@/components/result-view/AuthorResult';
import { MarkdownRenderer } from '@/components/chat/MarkdownRenderer';
import { calculationText, ratioTraceText, selectedScoreText, conditionText, conclusionRuleText, inputDependencies, inputValueText, ruleIndex, statusText, timeStandardText, operandText, resultScoreNodes, decisionApplicability, decisionGaps, gapGroups, gapSummary, decisionScoreChapters } from './presentation';
import type { ScoreLine } from './presentation';
import type { DecisionResult, RuleNode, Operand } from './types';

export function DecisionResultView({decision: d, view, objectLabel, children, onProblem, reviewDisabled}: {decision: DecisionResult; view?: AuthorResultView | null; objectLabel?: string; children?: ReactNode; onProblem?: (ruleId: string) => void; reviewDisabled?: boolean}) {
  const [selected, setSelected] = useState<string | null>(null);
  const [selectedSources,setSelectedSources]=useState<string[]>([]);
  const nodes = ruleIndex(d.rules);
  const applicability = decisionApplicability(d);
  const gaps = decisionGaps(d, applicability);
  const chapters = decisionScoreChapters(d);
  const excludedFacts = d.input_audit?.filter(a => a.applicability === 'not_applicable') || [];
  const dependencies = (node: RuleNode) => inputDependencies(node, d.rules, applicability.dependencies);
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
    dependencies(node).forEach(id => collect(d.accepted_facts[id]));return [...found];
  };
  function defaultReason(id: string, status?: string) {
    const audit=d.input_audit?.find(a => a.input_id===id);
    if(status==='incomplete') return audit?.reported == null ? '未提供资料' : '本次未找到依据（尚未查完）';
    return statusText[status || ''] || '本次未找到依据';
  }
  function sources(ids: string[]) {
    return ids.map(id => <button type="button" key={id} className="ml-2 text-primary underline" onClick={() => setSelected(id)}>{refs[id]?.document_name || '本次原文'}{refs[id]?.page_no ? ` 第${refs[id].page_no}页` : ''}</button>);
  }
  function itemActions(n: RuleNode) {
    const ids=sourceIds(n);
    const openSource = () => {setSelectedSources(ids);setSelected(ids[0] || `missing:${n.id}`);};
    return onProblem ? <div className="flex gap-3 pt-2"><button type="button" className="text-primary underline" onClick={openSource}>查看原文</button><button type="button" className="text-primary underline" disabled={reviewDisabled} onClick={()=>onProblem(n.id)}>有问题</button></div>
      : ids.length ? sources(ids) : <button type="button" className="text-primary underline" onClick={openSource}>查看原文</button>;
  }
  const manual = d.conclusion.id === 'manual';
  const edit = view?.conclusion?.edit;
  const selectedRow = [...d.trace].reverse().find(t => t.step === 'selected' && (t.node_id === 'conclusion' || t.id === 'conclusion'));
  const conclusionRule = d.rules.conclusion.rows.find(r => r.id === selectedRow?.row_id);
  const scoreNodes = resultScoreNodes(d.rules);
  const displayedScores = scoreNodes.summary.filter(n => !applicability.inactive.has(n.id));
  const known = displayedScores.filter(n => d.calculations[n.id] != null && !Array.isArray(d.calculations[n.id]));
  const totals = known.filter(n => scoreNodes.totals.includes(n));
  const checkRows = d.rules.checks;
  const good = checkRows.filter(n => d.checks[n.id]?.hit === false && d.checks[n.id]?.unknown_count === 0);
  const attention = checkRows.filter(n => !good.includes(n));
  const defaults = d.trace.filter(t => t.step === 'default' && applicability.active.has((t.id || '').split('.')[0]));
  const title = objectLabel || '本次对象';
  function checkCard(n: RuleNode) { const c=d.checks[n.id];return <article key={n.id} className="rounded border p-3"><h3 className="font-medium">{n.label} {c?.hit_count ? `· 已确认 ${c.hit_count} 次` : ''}{c?.unknown_count !== 0 || c?.hit == null ? ' · 待人工判断' : ''}</h3><p>{n.when ? conditionText(n.when, d.rules) : ''}</p>{c?.reasons?.length ? <p>{c.reasons.join('；')}</p> : null}{itemActions(n)}</article>; }
  const times = d.rules.calculations.filter(n => n.op === 'elapsed' && !applicability.inactive.has(n.id));
  function normalTime(n: RuleNode) {
    const related = checkRows.filter(c => JSON.stringify(c.when).includes(`"${n.id}"`));
    return related.length > 0 && related.every(c => good.includes(c));
  }
  const activeTimes = times.filter(n => !normalTime(n));
  function timeLabel(value: Operand) {const label=operandText(value,d.rules), meaning='ref' in value?nodes[value.ref]?.meaning:undefined;return meaning && meaning!==label?`${label} · ${meaning}`:label;}
  function timeCard(n: RuleNode) {
    const steps = d.trace.filter(t => t.step === 'elapsed' && t.id === n.id);
    return <section key={n.id} className="rounded border p-3" aria-label={n.label}>
      <h3>{n.label}</h3>
      {steps.length ? steps.map((t,i) => {
        const args = Array.isArray(t.operands) ? t.operands : [];
        return <p key={i}>起点（{n.from ? timeLabel(n.from) : '未说明'}）：{String(args[0] ?? '待人工判断')}；终点（{n.to ? timeLabel(n.to) : '未说明'}）：{String(args[1] ?? '待人工判断')}；相隔：{String(t.result ?? '待人工判断')} {({hours:'小时', days:'天', minutes:'分钟'}[n.unit || ''])}；标准要求：{timeStandardText(n, d.rules)}</p>;
      }) : <p>起点（{n.from ? timeLabel(n.from) : '未说明'}） / 终点（{n.to ? timeLabel(n.to) : '未说明'}） / 相隔：待人工判断；标准要求：{timeStandardText(n, d.rules)}</p>}
      {itemActions(n)}
    </section>;
  }
  function scoreRow(line: ScoreLine) {
    return <tr key={line.key} data-score-kind={line.kind} className="border-t align-top">
      <td className="py-3">{line.node.label}{line.kind !== 'item' && <small>（{{subtotal:'子小计',chapter:'章合计',total:'总分'}[line.kind]}）</small>}</td>
      <td>{line.tier || (line.kind === 'item' ? '未记录实际档位' : '—')}</td>
      <td data-score-value={line.score ?? ''}>{line.score ?? ''}{line.note && <p className="text-sm">{line.note}</p>}</td>
      <td>{line.maximum ?? '标准未记录上限'}</td>
      <td>{(line.kind === 'item' ? dependencies(line.node) : []).map(id => {
        const fact = d.accepted_facts[id], fallback = defaults.find(t => t.id === id);
        return <div key={id}>
          <p>{nodes[id]?.label}：{fallback ? `证据不足，按标准采用 ${inputValueText(nodes[id],fallback.result)}（非已确认事实）`
            : fact?.status === 'value' ? inputValueText(nodes[id],fact.value) : statusText[fact?.status || ''] || '尚未核清'}</p>
          {fact?.sources?.map((source,i) => {
            const quote = source.quote || d.source_catalog[source.source_ref]?.[0]?.quote || d.source_catalog[source.source_ref]?.[0]?.excerpt;
            return quote ? <blockquote key={i} className="border-l pl-2" aria-label={fact.status === 'value' ? '事实原文' : '待核验原文'}>{quote}</blockquote> : null;
          })}
          {nodes[id]?.basis?.quote && <p>标准依据：{nodes[id].basis!.quote}</p>}
        </div>;
      })}{line.node.basis?.quote && <p>标准依据：{line.node.basis.quote}</p>}{itemActions(line.node)}</td>
    </tr>;
  }
  return <div data-testid="decision-result" className="flex flex-wrap items-start gap-4">
    <div className="min-w-0 flex-[999_1_560px] space-y-4">
      <section className="rounded-xl border bg-secondary p-5" aria-label="本次评价结论"><p className="text-sm text-muted-foreground">{title} · 本次评价</p>
        {edit ? <><p>人工改判</p><h2 className="text-3xl font-semibold">{view?.conclusion?.value || '待人工判断'}</h2><p>{edit.reason}</p><p>系统计算原值：{manual ? '待人工判断' : d.conclusion.label}；原值和依据保留如下。</p></>
          : <h2 className="text-3xl font-semibold">{!d.completed ? '未完成' : manual ? '待人工判断' : d.conclusion.label}</h2>}
        {!d.completed ? <p>本次运行未完成，已保存的计算仅供核对，尚未形成正式结论。</p> : manual ? <>{d.confirmed_summary && <p>已确认扣分 {d.confirmed_summary.confirmed_deductions} 分，暂得 {d.confirmed_summary.provisional_score} 分；{d.confirmed_summary.message}</p>}<p>{edit ? '系统当时已确认部分：' : '已确认部分：'}{known.length ? known.map(n => `${n.label} ${d.calculations[n.id]}${n.unit || ''}`).join('；') : '尚无可确认的分数'}</p><p>{edit ? '系统当时待核对：' : '还需核对：'}{gapSummary(d) || '有判断依据尚未核清'}</p></>
          : <p>{edit ? '系统计算依据：' : ''}{(totals.length ? totals : known).slice(-2).map(n => `${n.label} ${d.calculations[n.id]}${n.unit || ''}`).join('；')}{conclusionRule ? `；${conclusionRuleText(conclusionRule, d.rules)}` : ''}</p>}
        {defaults.map((t, i) => <p key={i} className="mt-2 text-warning-fg">{nodes[t.id || '']?.label || '本项'}：{defaultReason(t.id || '', t.status)}（证据不足），按评分标准采用 {inputValueText(nodes[t.id || ''], t.result)}。默认档位只用于计分，不代表已确认事实。</p>)}
      </section>
      {gaps.length > 0 && <section aria-label="计算待人工原因" className="space-y-3 rounded border p-3"><h3>还需核对 · {gaps.length} 项</h3>{[...new Set(gaps.map(g => g.category))].map(category => <section key={category} aria-label={gapGroups[category].label}><h4 className="font-medium">{gapGroups[category].label}</h4><ul className="space-y-3">{gaps.filter(g => g.category === category).map(({key,node,message,next,chapters:affected}) => <li key={key} data-warning-key={key}><p>{message}</p><p className="text-sm">下一步：{next}</p><p className="text-sm text-muted-foreground">影响：{affected.join('、') || '综合结论'}</p>{itemActions(node)}</li>)}</ul></section>)}</section>}
      {checkRows.length ? <section aria-label="质控问题" className="space-y-2">{attention.map(checkCard)}<details className="rounded border p-3"><summary>已检查，未发现问题 {good.length} 项（可展开抽查）</summary>{good.map(checkCard)}{times.filter(normalTime).map(timeCard)}</details></section> : null}
      {displayedScores.length > 0 && <table aria-label="各章小计与总分" className="w-full text-left text-sm"><thead><tr><th>评分项</th><th>得分 / 满分</th><th>依据</th></tr></thead><tbody>{displayedScores.filter(n => !/扣/.test(n.label) || d.calculations[n.id] !== 0).map(n => {
        const field = view?.fields.find(f => f.key === n.id || f.label === n.label);
        const full = n.max ?? (n.op === 'select' ? n.rows?.length && n.rows.every(r=>typeof r.value==='number') ? Math.max(...n.rows.map(r => r.value as number)) : null : n.init && n.terms?.every(t => (t.weight ?? 1) < 0) ? n.init : null);
        return <tr key={n.id} className="border-t"><td className="py-3">{n.label}</td><td>{field?.edit ? <>{String(field.value)}（人工修改；系统原值 {String(d.calculations[n.id] ?? '待人工判断')}）</> : String(d.calculations[n.id] ?? '待人工判断')} / {full ?? '标准未设满分'}</td><td>{itemActions(n)}{dependencies(n).filter(id=>nodes[id]?.type==='choice' && d.accepted_facts[id]?.status==='value').map(id=><p key={id}>{nodes[id].label}：{inputValueText(nodes[id],d.accepted_facts[id].value)}</p>)}{defaults.filter(t => dependencies(n).includes(t.id || '')).map((t,i) => <p key={i}>{nodes[t.id || '']?.label}：{defaultReason(t.id || '', t.status)}，按评分标准采用 {inputValueText(nodes[t.id || ''], t.result)}</p>)}{n.basis?.quote && <p>标准依据：{n.basis.quote}</p>}</td></tr>;
      })}</tbody></table>}
      {chapters.length > 0 && <section aria-label="逐项得分表" className="space-y-4">
        <h3>逐项得分与依据</h3>
        <p className="text-sm">分项用于核对；子小计、章合计和总分分别展示，不重复相加。空白表示尚未核清，不按 0 分处理。</p>
        {chapters.map(chapter => <section key={chapter.node.id} aria-label={`${chapter.label}计分明细`}>
          <h4>{chapter.label}</h4>
          <table className="w-full text-left text-sm">
            <thead><tr><th>计分项</th><th>实际档位</th><th>得分</th><th>上限</th><th>事实原文与标准依据</th></tr></thead>
            <tbody>{chapter.lines.map(scoreRow)}</tbody>
          </table>
        </section>)}
      </section>}
      {activeTimes.map(timeCard)}
      <details className="rounded border p-4"><summary>计算明细</summary><p>根据本次已核对的内容，按评分规则逐步计算。</p><ol className="list-decimal pl-5">{d.rules.calculations.filter(n => !applicability.inactive.has(n.id)).map(n => <li key={n.id}>{n.label}：{calculationText(n, d.rules)}；本次结果 {String(d.calculations[n.id] ?? '待人工判断')}{n.op === 'select' && d.trace.filter(t=>t.step==='selected' && (t.node_id===n.id || t.id===n.id)).map((t,i)=><p key={`select-${i}`}>{selectedScoreText(t,n,d.rules)}</p>)}{n.op === 'ratio' && d.trace.filter(t => t.step === 'ratio' && t.id === n.id).map((t,i) => <p key={i}>{ratioTraceText(t,n.unit)}</p>)}{d.calculation_details?.[n.id]?.reasons?.map((reason,i)=><p key={`reason-${i}`}>{reason}</p>)}{itemActions(n)}</li>)}</ol></details>
      {(applicability.inactive.size > 0 || excludedFacts.length > 0) && <details className="rounded border p-4" aria-label="本次不适用的评分项"><summary>不适用 {applicability.inactive.size + excludedFacts.length} 项（可展开查看）</summary><ul>{d.rules.calculations.filter(n => applicability.inactive.has(n.id)).map(n => <li key={n.id}>{n.label}：不适用（本次未采用此分支）<p>{calculationText(n, d.rules)}</p>{itemActions(n)}</li>)}{excludedFacts.map(a => <li key={`${a.input_id}:${a.event_index ?? ''}`}>{nodes[a.input_id]?.label || '本项'}：不适用<p>{a.applicability_reason || '宿主已确认本次不适用。'}</p></li>)}</ul></details>}
      <details className="rounded border p-4"><summary>补充评价说明（不参与评分）</summary>{view?.supplementary_sections?.length ? view.supplementary_sections.map(s => <section key={s.key}><h3>{s.title}</h3><MarkdownRenderer content={s.text} />{sources(s.sources)}</section>) : <><MarkdownRenderer content={d.supplementary_output || '无补充说明'} />{sources(Array.from(new Set(Array.from((d.supplementary_output || '').matchAll(/\[\[source:([^\]\s]+)\]\]/g)).flatMap(m => (d.source_catalog[m[1]] || []).map((_, i) => `${m[1]}:${i}`)))))}</>}</details>
      <details className="rounded border p-4"><summary>作者核对记录与技术说明</summary><pre className="whitespace-pre-wrap text-xs">{JSON.stringify({input_audit:d.input_audit, conclusion:d.conclusion, defaults:d.trace.filter(t => t.step === 'default'), rules:d.rules}, null, 2)}</pre></details>
      {children}
    </div><aside className="min-w-0 flex-[1_1_320px] rounded border p-4" aria-label="出处">{onProblem && selected && <nav aria-label="本项原文">{sources(selectedSources)}</nav>}{selected?.startsWith('missing:') ? <p>本项未提供可定位的原文出处。</p> : <SourcePanel id={selected} source={selected ? refs[selected] : undefined} refs={refs} />}</aside>
  </div>;
}
