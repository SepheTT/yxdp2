"""Compare assertion-only replay as multisets, retaining every changed instance."""
import collections,json
from pathlib import Path
OUT=Path(__file__).parent
summary={};changes=[]
def key(f):
    return (f['dimension'],f['atom_id'],json.dumps({k:v for k,v in f['fields'].items() if k!='assertion'},sort_keys=True))
for sample in ('s1','s4','s5'):
 before=json.loads(Path(f'/tmp/prp-fix11-before-{sample}.json').read_text())['facts']
 after=json.loads(Path(f'/tmp/prp-fix11-assertion-after-{sample}.json').read_text())['facts']
 groups=collections.defaultdict(list)
 for f in after:groups[key(f)].append(f)
 local=[];removed=[]
 for f in before:
  group=groups[key(f)]
  if not group:removed.append(f['fact_id']);continue
  exact=next((i for i,g in enumerate(group) if g['fields']==f['fields'] and g['quality']==f['quality']),0)
  g=group.pop(exact)
  if f['fields'].get('assertion')!=g['fields'].get('assertion') or f['quality']!=g['quality']:
   local.append({'sample':sample,'page':f['source']['page_no'],'dimension':f['dimension'],'name':f['fields']['name'], 'before_fact_id':f['fact_id'],'after_fact_id':g['fact_id'], 'before_assertion':f['fields'].get('assertion'),'after_assertion':g['fields'].get('assertion'),'before_quality':f['quality'],'after_quality':g['quality'], 'assertion_changed':f['fields'].get('assertion')!=g['fields'].get('assertion'), 'assertion_sources':[{'unit_id':x['unit_id'],'page':x['page_no'],'span':x['field_spans']['assertion']} for x in g['sources'] if 'assertion' in x['field_spans']]})
 added=[f['fact_id'] for group in groups.values() for f in group]
 summary[sample]={'before':len(before),'after':len(after),'assertion_changes':sum(x['assertion_changed'] for x in local),'quality_only_changes':sum(not x['assertion_changed'] for x in local),'removed':removed,'added':added}
 changes+=local
(OUT/'comparison.json').write_text(json.dumps({'summary':summary,'changes':changes},ensure_ascii=False,indent=2)+'\n')
lines=['# 离线属性回归逐条清单','','保持旧build_work输入和原提示词hash，仅比较新的确定性门禁。未录制请求仍明确缺失；不表示真实召回已改善。','', '|样例|原事实|新事实|assertion变化|仅提示变化|增/删|','|---|---:|---:|---:|---:|---|']
for sn,r in summary.items():lines.append(f"|{sn}|{r['before']}|{r['after']}|{r['assertion_changes']}|{r['quality_only_changes']}|{len(r['added'])}/{len(r['removed'])}|")
lines+=['','|样例/页|维度/项目|原assertion|新assertion|提示变化|','|---|---|---|---|---|']
for r in changes:lines.append(f"|{r['sample']}/{r['page']}|{r['dimension']} {r['name'].replace('|','/')}|{r['before_assertion'] or '未提供'}|{r['after_assertion'] or '未提供'}|{r['before_quality']} → {r['after_quality']}|")
lines+=['','“未提供”不是原文肯定，不能把所有缺assertion的事实统计为确诊。精确fact_id与原文限定词出处在 comparison.json。已提供且未变的疑似属性改为待核对，属于提示变化。']
(OUT/'OFFLINE-CHANGES.md').write_text('\n'.join(lines)+'\n')
print(json.dumps(summary,ensure_ascii=False))
