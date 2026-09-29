"""Read-only exported evidence audit. No application imports, network or database."""
import collections, hashlib, json, re
from pathlib import Path
OUT=Path(__file__).parent; ROOT=OUT.parents[3]; BASE=ROOT/'tasks/patient-record-platform'
def read(p):return json.loads(p.read_text())
def decode(v):return json.loads(v) if isinstance(v,str) else v
def compact(v):return re.sub(r'\s+','',v)
terms=re.compile(r'不|无|未|否认|拒绝|不用|停用|疑似|可能|考虑|排除|拟|计划')
summary={};audit=[]; enumeration=[];works=[]
for sample in ('s1','s4','s5'):
 dp=BASE/f'evidence/m4-electronic-v2/{sample}/disagreements/{sample}.json'; ap=BASE/f'evaluation/adjudication-draft/{sample}.json'
 ds=read(dp);ad=read(ap)
 summary[sample]={'disagreement_count':len(ds),'adjudication_count':len(ad),'sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (dp,ap)}}
 for d in ds:
  g=(d.get('gold') or {}).get('fields',{});s=(d.get('system') or {}).get('fields',{});j=ad.get(d['id'],{})
  if terms.search(json.dumps([g,s,j],ensure_ascii=False)):
   # Keep IDs rather than unrelated patient identity values in the repo.
   audit.append({'sample':sample,'id':d['id'],'page':d['page'],'dimension':d['dimension'],'type':d['type'],'adjudication_present':bool(j), 'assertion_difference':g.get('assertion')!=s.get('assertion')})
 if sample=='s1':continue
 rows=read(Path.home()/f'.yxdp2/prp-fact-failures/{sample}-work-items.json')
 gid={'s4':'30cf6d7780e84386ab95463b31fffd4b','s5':'ea88608a56454beebbc0e236977e3b91'}[sample]
 records=[json.loads(x) for x in (Path.home()/f'.yxdp2/storage-prp-dev/patient_record_facts/{gid}/calls.jsonl').read_text().splitlines()]
 atoms=[a for r in rows for a in decode(r['input_json'])['atoms']]
 if sample=='s4':
  for r in rows:
   w=decode(r['input_json'])
   if w['kind']!='text' or not any(a['page_no'] in (4,6,7,12) for a in w['atoms']):continue
   calls=[x for x in records if x['work_index']==r['work_index']]
   works.append({'work_index':r['work_index'],'pages':sorted({a['page_no'] for a in w['atoms']}),'atoms':len(w['atoms']),'characters':sum(len(a['text']) for a in w['atoms']),'max_atom_characters':max(len(a['text']) for a in w['atoms']), 'calls':[{'task':c['task'],'facts':len(c.get('result',{}).get('facts',[])), 'labs':sum(f['dimension']=='lab_result' for f in c.get('result',{}).get('facts',[])), 'error':c.get('error'), 'finish_reason':c.get('meta',{}).get('finish_reason')} for c in calls]})
  for d in ds:
   if d['page'] not in (4,6,7,12) or d['dimension']!='lab_result' or d['type'] not in ('missed','field_mismatch'):continue
   g=d['gold']['fields']; aa=[a for a in atoms if a['page_no']==d['page'] and a['row_no'] is None]; text=compact(''.join(a['text'] for a in aa))
   core=[g[k] for k in ('name','result') if g.get(k)]
   literal=all(compact(v) in text for v in core)
   one=any(all(compact(v) in compact(a['text']) for v in core) for a in aa)
   enumeration.append({'id':d['id'],'page':d['page'],'type':d['type'],'name':g.get('name'),'core_in_page':literal,'core_in_one_atom':one,'adjudication':ad.get(d['id'],{}).get('verdict')})
(OUT/'diagnostic-counts.json').write_text(json.dumps({'inputs':summary,'keyword_audit':audit,'enumeration':enumeration,'work_items':works},ensure_ascii=False,indent=2)+'\n')
print('enumeration',dict(collections.Counter((x['page'],x['type']) for x in enumeration)))
print('core page/one atom',dict(collections.Counter((x['core_in_page'],x['core_in_one_atom']) for x in enumeration)))
print('keyword audit',dict(collections.Counter(x['sample'] for x in audit)))
