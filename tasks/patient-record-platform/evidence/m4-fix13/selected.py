"""Final 30-row causal ledger: literal page/field matching, no id guessing."""
import json,re,collections
from pathlib import Path
OUT=Path(__file__).parent;B=OUT.parents[1]
def read(p):return json.loads(Path(p).read_text())
def norm(v):return re.sub(r'\s+','',str(v or ''))
def sig(d):return d['page'],d['dimension'],tuple(sorted((k,norm(v)) for k,v in d['gold']['fields'].items()))
rows=[]
for sample in ['s4','s5']:
 old=read(f'/tmp/prp-fix13-before-{sample}.json');new=read(f'/tmp/prp-fix13-after-{sample}.json');ids={f['fact_id'] for f in old['facts']}
 ds=read(B/f'evidence/m4-fix12/real-score/disagreements/{sample}.json')
 adj=read(B/f'evaluation/adjudication-draft/{sample}.json');historic=read(B/f'evidence/m4-electronic-v2/{sample}/disagreements/{sample}.json')
 judges={sig(d):(d['id'],adj[d['id']]['verdict']) for d in historic if d.get('gold') and d['id'] in adj}
 for f in new['facts']:
  if f['fact_id'] in ids:continue
  matches=[d for d in ds if d['type']=='missed' and d['page']==f['page_no'] and d['dimension']==f['dimension'] and all(norm(v)==norm(f['fields'].get(k)) for k,v in d['gold']['fields'].items())]
  assert len(matches)==1,(sample,f['fields'],matches)
  d=matches[0];judge=judges.get(sig(d));w,a=next((w,a) for w in old['work'] for a in w['atoms'] if a['atom_id']==f['atom_id'])
  invalid=[r['error'] for r in old['invalid'] if r['candidate']['atom_id']==a['atom_id']]
  outcome=next(o for o in old['results'][w['work_index']]['outcomes'] if o['atom_id']==a['atom_id'])
  source_lines=a['source_text'].splitlines()
  rejected=[r['candidate']['excerpt'] for r in old['invalid'] if r['candidate']['atom_id']==a['atom_id']]
  rows.append({'sample':sample,'id':d['id'],'page':d['page'],'dimension':d['dimension'],'fields':f['fields'],'gold_location':d['gold']['location'],'verdict':judge[1] if judge else '未判定','old_id':judge[0] if judge else None,'cause':'counter_skipped' if f['dimension']=='basic_info' else 'literal_date_missing_in_excerpt','unit_id':a['unit_id'],'work_index':w['work_index'],'row_no':a['row_no'],'cell_index':a['cell_index'],'atom_id':a['atom_id'],'source_date_row':source_lines[0],'source_value_row':source_lines[a['row_no']],'original_horizontal_fields':a['horizontal_fields'],'original_time_parts':a['time_parts'],'model_calls':[],'original_outcome':outcome,'gate_rejections':invalid,'rejected_excerpt':rejected,'new_fact_id':f['fact_id'],'new_quality':f['quality'],'image':f'~/.yxdp2/prp-gold/pages/{sample}/p{d["page"]:03}.png'})
assert len(rows)==30
(OUT/'selected-ledger.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
print(collections.Counter((r['sample'],r['cause'],r['verdict']) for r in rows))
md=['# 最终两类逐条索引','','全部按页+维度+全部字段值精确匹配。模型调用均为0；详情见selected-ledger.json。','','|样例/页|评分id|维度/名称|值/日期|工作项/行/格|根因|旧判定|','|---|---|---|---|---|---|---|']
for r in rows:
 f=r['fields'];md.append('|'+ '|'.join([r['sample']+'/p'+str(r['page']),r['id'],r['dimension']+'/'+f['name'],f['value']+'/'+f.get('date',f.get('time','')),f"{r['work_index']}/{r['row_no']}/{r['cell_index']}",r['cause'],r['verdict']])+'|')
(OUT/'MISSED.md').write_text('\n'.join(md)+'\n')
