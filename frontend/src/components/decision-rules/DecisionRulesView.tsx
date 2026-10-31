'use client';
import { useState } from 'react';
import type { DecisionRules } from './types';
import { ruleSections } from './presentation';
export function DecisionRulesView({rules}: {rules: DecisionRules}) {
  const [search, setSearch] = useState('');
  const [group, setGroup] = useState('');
  const sections = ruleSections(rules);
  const groups = Array.from(new Set(sections.flatMap(s => s.rows.map(n => n.group).filter((g): g is string => !!g))));
  return <section className="space-y-4" aria-label="评分规则"><h2 className="font-semibold">{rules.title}</h2>
    <div className="flex gap-3"><input aria-label="搜索规则" placeholder="搜索规则" className="rounded border p-2" value={search} onChange={e => setSearch(e.target.value)} />
      <select aria-label="按标准章节筛选" value={group} onChange={e => setGroup(e.target.value)}><option value="">全部章节</option>{groups.map(g => <option key={g}>{g}</option>)}</select></div>
    {rules.conclusion.mode === 'first_match' && <p className="text-sm">等级 / 建议按下列顺序判断，采用首个满足的条件；后面的条件不再采用。</p>}
    {sections.map(s => {const rows = s.rows.filter(n => (!group || n.group === group) && `${n.label} ${n.text} ${n.group || ''} ${n.basis?.quote || ''}`.includes(search));
      return rows.length ? <details key={s.title} open={!!search || !!group || s.title.startsWith('等级')} className="rounded border p-4"><summary className="cursor-pointer font-medium">{s.title} · {rows.length} 项</summary>
        {Array.from(new Set(rows.map(n => n.group || '其他'))).map(g => <section key={g} className="mt-3 space-y-2"><h3>{g}</h3>{rows.filter(n => (n.group || '其他') === g).map(n => <article key={n.id} className="border-t py-2"><h4 className="font-medium">{n.label}</h4><p>{n.text}</p>{n.basis?.quote && <p className="text-sm text-muted-foreground">标准依据：{n.basis.quote}</p>}{(n.instruction || n.basis?.author_text || n.missing?.basis?.author_text) && <details><summary>作者口径与技术采集说明</summary>{n.basis?.author_text && <p>{n.basis.author_text}</p>}{n.instruction && <p>{n.instruction}</p>}{n.missing?.basis?.author_text && <p>{n.missing.basis.author_text}</p>}</details>}</article>)}</section>)}
      </details> : null;})}
  </section>;
}
