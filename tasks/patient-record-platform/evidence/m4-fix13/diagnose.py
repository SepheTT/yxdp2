"""Same-page/value audit; raw text stays in /tmp. No cross-id adjudication reuse."""
import json,re,collections
from pathlib import Path
OUT=Path(__file__).parent; B=OUT.parents[1]
def read(p):return json.loads(Path(p).read_text())
def norm(v):return re.sub(r'\s+','',str(v or ''))
def sig(d):return (d['page'],d['dimension'],tuple(sorted((k,norm(v)) for k,v in d['gold']['fields'].items())))
rows=[]
for sample in ['s4','s5']:
 x=read(f'/tmp/prp-fix13-before-{sample}.json');ds=read(B/f'evidence/m4-fix12/real-score/disagreements/{sample}.json')
 pages=read(B/'evidence/m4-fix12/real-score/metrics.json')[sample]['电子版完整页（验收线适用）']['pages']
 adj=read(B/f'evaluation/adjudication-draft/{sample}.json');old=read(B/f'evidence/m4-electronic-v2/{sample}/disagreements/{sample}.json')
 judges={sig(d):(d['id'],adj[d['id']]['verdict']) for d in old if d.get('gold') and d['id'] in adj}
 prev=read(B/'evidence/m4-fix12/missed-ledger.json')['rows']
 for d in ds:
  if d['type']!='missed' or d['page'] not in pages or d['dimension'] not in (['basic_info','lab_result'] if sample=='s4' else ['basic_info','diagnosis','procedure','vital_sign']):continue
  p=d['page'];dim=d['dimension'];g=d['gold']['fields'];name=g['name'];judge=judges.get(sig(d));chosen=[]
  previous=next((r for r in prev if r['sample']==sample and r['page']==p and r['dimension']==dim and r['name']==name),None)
  forced={e['unit_id'] for e in previous['entries']} if previous else set()
  overrides={(3,'呼吸衰竭'):[27,28],(3,'气管插管呼吸机辅助通气'):[21,22],(3,'神经导航下颅内动静脉瘘切除术+颅骨切开减压术'):[24,25],(8,'神经导航下颅内动静脉瘘切除术+颅骨切开减压术'):[22,23],(12,'动静脉瘘切除术后'):[42,43],(14,'震动松筋疗法'):[24,25],(14,'作业疗法（促醒）'):[25,26],(17,'右上肢静脉血栓形成'):[11,12]}
  if sample=='s5' and (p,name) in overrides:forced={f'{p}:blocks:{i}' for i in overrides[p,name]}
  for w in x['work']:
   for a in w['atoms']:
    if a['page_no']!=p:continue
    match=norm(name) in norm(a['text']) or a['unit_id'] in forced or norm(name) in norm(a.get('header_text',''))
    if w['kind']=='horizontal':
     fields=a.get('horizontal_fields') or {}
     rowtext=a.get('source_text','').splitlines()[a['row_no']]
     match=(norm(name) in norm(rowtext) and norm(a['text'])==norm(g.get('value')))
     if g.get('time'):match=match and fields.get('time')==g['time']
    elif a['row_no'] is not None and previous and a['unit_id'] in forced:
     match=match and any(e['unit_id']==a['unit_id'] and e['row_no']==a['row_no'] for e in previous['entries'])
    if match:chosen.append((w,a))
  # Retain exact same-baseline result units for fragmented report rows.
  fragment=sample=='s4' and dim=='lab_result' and p in [30,31,33,37,38,39,40,41,47]
  if fragment:
   boxes=[a['coordinates'].get('bbox') for w,a in chosen]
   for w in x['work']:
    for a in w['atoms']:
     box=a['coordinates'].get('bbox')
     if a['page_no']==p and box and any(z and min(box[3],z[3])-max(box[1],z[1])>=.5*min(box[3]-box[1],z[3]-z[1]) for z in boxes) and all(a['atom_id']!=aa['atom_id'] for _,aa in chosen):chosen.append((w,a))
  entries=[]
  for w,a in chosen:
   calls=[]
   for ci,c in enumerate(x['calls']):
    if c['work_index']!=w['work_index']:continue
    refs=[u['ref'] for u in c['context'].get('units',[]) if norm(u['text'])==norm(a['text'])]
    if not refs:continue
    rr=c.get('result',{});facts=[f for f in rr.get('facts',[]) if f['ref'] in refs]
    calls.append({'call_index':ci,'task':c['task'],'request_hash':c['request_hash'],'prompt_hash':c['prompt_hash'],'refs':refs,'input_units':len(c['context']['units']),'input_chars':sum(len(u['text']) for u in c['context']['units']),'error':c.get('error'),'returned':[{'dimension':f['dimension'],'fields':f['fields'] if dim!='basic_info' else {'name':f['fields'].get('name')},'additional_sources':f.get('additional_sources',[])} for f in facts],'statuses':{k:[v for v in rr.get(k,[]) if v in refs] for k in ['no_fact','failed','needs_review']}})
   rejects=[{'error':r['error'],'dimension':r['candidate']['dimension'],'name':r['candidate']['fields'].get('name')} for r in x['invalid'] if r['candidate']['atom_id']==a['atom_id']]
   result=x['results'][w['work_index']]
   outcome=next((o for o in result['outcomes'] if o['atom_id']==a['atom_id']),{})
   pub=[{'dimension':f['dimension'],'fields':f['fields'] if dim!='basic_info' else {'name':f['fields'].get('name')},'fact_id':f['fact_id']} for f in x['facts'] if f['atom_id']==a['atom_id']]
   entries.append({'work_index':w['work_index'],'unit_id':a['unit_id'],'row_no':a['row_no'],'cell_index':a.get('cell_index'),'bbox':a['coordinates'].get('bbox'),'kind':w['kind'],'calls':calls,'gate_rejections':rejects,'outcome':outcome,'published':pub})
  cause='not_output_or_unresolved'
  if judge and judge[1] in ['system_correct','not_countable']:cause='adjudication_excluded'
  elif dim=='basic_info' and name in ['住院天数','手术后天数'] and any(w['kind']=='horizontal' for w,a in chosen):cause='horizontal_counter'
  elif dim=='vital_sign' and any(w['kind']=='horizontal' for w,a in chosen) and any(e['gate_rejections'] for e in entries):cause='horizontal_excerpt'
  elif fragment:cause='fragmented_lab'
  elif any(norm(name) in norm(f['fields'].get('name')) and f['dimension']==dim for e in entries for f in e['published']):cause='published_mismatch'
  elif any(norm(name) in norm(f['fields'].get('name')) and f['dimension']==dim for e in entries for c in e['calls'] for f in c['returned']):cause='returned_but_unpublished'
  elif not entries:cause='source_alignment_pending'
  rows.append({'sample':sample,'id':d['id'],'page':p,'dimension':dim,'name':name,'location':d['gold'].get('location'),'old_id':judge[0] if judge else None,'verdict':judge[1] if judge else '未判定','cause':cause,'image':f'~/.yxdp2/prp-gold/pages/{sample}/p{p:03}.png','entries':entries})
(OUT/'missed-ledger.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
for s in ['s4','s5']:
 print(s,collections.Counter(r['cause'] for r in rows if r['sample']==s))
print('pending',[(r['sample'],r['page'],r['name']) for r in rows if r['cause']=='source_alignment_pending'])
