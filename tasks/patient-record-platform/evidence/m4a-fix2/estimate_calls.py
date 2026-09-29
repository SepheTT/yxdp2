from tests.support import test_env
import json
from unittest.mock import patch
from tests.unit.test_patient_record_pages import sample, FIXTURES, policy
from app.services import patient_record_pages as pages
from dataclasses import asdict
from app.services.patient_record_processing import content_units
from app.services.patient_record_reading import page_reading_view
from app.services import patient_record_facts as f,patient_record_structure as s
from tests.unit.test_patient_record_structure import semantic_double
samples={}
with patch('httpx.Client.post',side_effect=AssertionError('remote requests forbidden')):
 for n in (1,2,3):
  with patch.object(pages,'parse_ocr_batch',side_effect=pages.ReplayOCR(FIXTURES/f's{n}_mineru_table_first.json')):
   samples[n]=pages.parse_patient_record(sample(n),policy=policy())
output=[]
for n,result in samples.items():
 raw=[(asdict(p),content_units(p)) for p in result.pages]
 units,roles=s.reading_input(raw); state=s.initial_state(units,roles)
 while not state.get('complete'): state=s.advance(state,units,'replay',{},semantic_double)
 snap={'units':[u for t,us in raw for u in page_reading_view(t,us)['units']],
       'roles':roles,'selected_sources':{str(p.page_no):p.selected_source for p in result.pages},
       'documents':[{**d,'document_id':'s:'+str(i)} for i,d in enumerate(state['nodes'])],'failed_pages':[]}
 if n==1:
  from tests.unit.test_patient_record_facts_fix2 import lab_snapshot
  snap['units']=[u for u in snap['units'] if u['page_no'] not in range(24,28)]+lab_snapshot()['units']
  snap['units'].sort(key=lambda u:(u['page_no'],u['order_index'],u['unit_id']))
 work=f.build_work(snap)
 text=sum(w['kind']=='text' for w in work)
 tables=[w for w in work if w['kind']=='table']; maps=len({w['signature'] for w in tables})
 fallback=sum(any(a['irregular'] or len(a['cells'])!=len(w['header']) for a in w['atoms'] if not a.get('header_no_fact') and any(a['cells'])) for w in tables)
 output.append({'sample':n,'pages':len(result.pages),'documents_offline_fixture':len(snap['documents']),
                'reading_units':len(snap['units']),'work_items':len(work),'atoms':sum(len(w['atoms']) for w in work),
                'text_calls':text,'distinct_table_map_calls':maps,'table_windows':len(tables),
                'known_irregular_table_windows':fallback,'estimated_calls_min':text+maps,
                'estimated_calls_with_known_irregular_rows':text+maps+fallback,'estimated_calls_with_semantic_every_table':text+maps+len(tables),
                'estimated_calls_with_one_missing_followup_each':2*(text+len(tables))+maps,
                'parallel_work_items':4,'minimum_call_waves':__import__('math').ceil((text+maps)/4),
                'repeated_furniture_atoms':sum(len(w['atoms']) for w in work if w['kind']=='no_fact'),
                'reconstructed_rows':sum('cell_sources' in a and not a.get('header_no_fact') for w in work for a in w['atoms'])})
payload=json.dumps({'basis':'Actual M2 replay; M3 boundaries use existing offline semantic double. Native pages 24-27 replaced with supplied frozen text-layer fixture. Successful cached mappings assumed; simultaneous cold-cache mappings can add calls. Missing-unit followup shown separately; truncation and provider retries excluded. Four work items run concurrently, not four independent calls per batch. Not observed live latency.','samples':output},ensure_ascii=False,indent=2)
from pathlib import Path
Path(__file__).with_name('call-estimates.json').write_text(payload+'\n')
print(payload)
