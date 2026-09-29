"""Inspect model-input changes from exported page fixtures, without model calls."""
import builtins, csv, json, os, sys
from pathlib import Path
from tests.support.patient_record_real_fixture import resolve_real_fixture
OUT=Path(__file__).parent;ROOT=OUT.parents[3]
os.environ['YXDP2_TEST_MODE']='1';sys.path.insert(0,str(ROOT/'backend'))
def guard(event,args):
    if event=='open' and isinstance(args[0],(str,bytes)) and Path(os.fsdecode(args[0])).name=='.env':raise RuntimeError('ENV_READ_BLOCKED')
    if event in {'socket.connect','socket.getaddrinfo','socket.bind'}:raise RuntimeError('NETWORK_BLOCKED')
sys.addaudithook(guard)
builtins._yxdp2_test_bootstrap_done=True
builtins._yxdp2_test_mode=True
from tests.support.patient_record_eval_fixture import load
from app.services import patient_record_facts as f
result={}
for sample,pages in [('s4',[4,6,7,12]),('s5',[4,5,7]),('s1',[3,5])]:
 if sample=='s1':snapshot=load(sample,pages)
 else:
  rows=json.loads((Path.home()/f'.yxdp2/prp-fact-failures/{sample}-work-items.json').read_text())
  atoms=[a for r in rows for a in (json.loads(r['input_json']) if isinstance(r['input_json'],str) else r['input_json'])['atoms']]
  owners={a['unit_id']:a for a in atoms};units=[];docs={}
  with (resolve_real_fixture(f'patient_record_facts/eval_pages/{sample}/content_units.csv')).open() as stream:
   for raw in csv.DictReader(stream):
    if int(raw['page_no']) not in pages or raw['unit_id'] not in owners:continue
    u={k:(int(v) if k in ('page_no','order_index') else v) for k,v in raw.items() if not k.endswith('_json')}
    u.update({k[:-5]:json.loads(v) if v else None for k,v in raw.items() if k.endswith('_json')});units.append(u)
    a=owners[u['unit_id']];d=docs.setdefault(a['document_id'],{'document_id':a['document_id'],'document_type':a['document_type'],'unit_ids':[],'start_page':min(pages),'end_page':max(pages)})
    d['unit_ids'].append(u['unit_id'])
  snapshot={'units':units,'documents':list(docs.values()),'selected_sources':{str(p):'text_layer' for p in pages}}
 work=f.build_work(snapshot)
 windows=[a for w in work for a in w['atoms'] if a.get('narrative_window')]
 result[sample]={'windows':[{'page':a['page_no'],'characters':len(a['text']),'physical_units':[s['unit_id'] for s in a.get('joined_sources',[])]} for a in windows], 'max_window_characters':max([len(a['text']) for a in windows] or [0])}
 if sample=='s4':
  audit=json.loads((OUT/'diagnostic-counts.json').read_text())['enumeration'];ds=json.loads((OUT.parent/'m4-electronic-v2/s4/disagreements/s4.json').read_text());byid={d['id']:d for d in ds}
  for row in audit:
   fields=byid[row['id']]['gold']['fields'];row['core_in_new_atom']=any(a['page_no']==row['page'] and all(f.ws(fields[k]) in f.ws(a['text']) for k in ('name','result')) for w in work for a in w['atoms'])
  result[sample]['comparison']=audit
(OUT/'window-audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
for k,v in result.items():print(k,len(v['windows']),v['max_window_characters'])
a=result['s4']['comparison'];print('core-in-one-atom',sum(x['core_in_one_atom'] for x in a),'->',sum(x['core_in_new_atom'] for x in a))
