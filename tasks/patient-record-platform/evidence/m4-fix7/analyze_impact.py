"""Compare identical archived-input replays; audit absent selected-source values."""
import json
import os
import runpy
import unicodedata
from collections import Counter
from pathlib import Path
os.environ['YXDP2_TEST_MODE']='1'
from app.services import patient_record_facts as f
from app.services.patient_record_fact_text_rules import SIGNATURE
OUT=Path(__file__).resolve().parent
BASE=OUT.parents[1]/'evaluation'
rows=json.loads((OUT/'complete-disagreements.json').read_text())
current=json.loads((OUT/'replay-summary.json').read_text())
baseline=json.loads((OUT/'baseline/replay-summary.json').read_text())
new=set();lost=set();recalled=set();by_sample={}
for sample in current:
    additions=set(current[sample]['closed_ids'])-set(baseline[sample]['closed_ids'])
    removals=set(baseline[sample]['closed_ids'])-set(current[sample]['closed_ids'])
    recall=set(current[sample]['recalled_missed_ids'])-set(baseline[sample]['recalled_missed_ids'])
    new.update(additions);lost.update(removals);recalled.update(recall)
    by_sample[sample]={'fully_resolved_increment':len(additions),'lost_resolutions':len(removals),'new_recalled_missed':len(recall)}
signatures=[d for d in rows if d['type']=='extra' and d['dimension']=='basic_info' and SIGNATURE.fullmatch(f.ws(d['system']['fields']['name']))]
load=runpy.run_path('backend/tests/support/patient_record_eval_fixture.py')['load']
coverage=json.loads((BASE/'transcript-coverage.json').read_text());gaps=[]
keys={'basic_info':('value',),'diagnosis':('name',),'medication_order':('name','dose'),
      'lab_result':('name','result'),'vital_sign':('value',),'billing':('name','amount')}
def norm(x):return f.ws(unicodedata.normalize('NFKC',x))
for sample in coverage:
    pages=[int(pg) for pg,c in coverage[sample].items() if c['complete']]
    work=f.build_work(load(sample,pages))
    texts={pg:norm('\n'.join(a['text'] for w in work for a in w['atoms'] if a['page_no']==pg)) for pg in pages}
    for d in rows:
        if d['sample']!=sample or d['type']!='missed':continue
        missing={k:v for k in keys.get(d['dimension'],()) if (v:=d['gold']['fields'].get(k)) and norm(v) not in texts[d['page']]}
        if missing:gaps.append({'id':d['id'],'sample':sample,'page':d['page'],'dimension':d['dimension'],'missing_core_fields':missing})
(OUT/'selected-source-gaps.json').write_text(json.dumps(gaps,ensure_ascii=False,indent=2)+'\n')
report={'by_sample':by_sample,'fully_resolved_increment':len(new),'lost_resolutions':len(lost),
    'new_recalled_missed_including_partial':len(recalled),'signature_extras_excluded':len(signatures),
    'signature_ids':[x['id'] for x in signatures],'resolved_ids':sorted(new),
    'missed_with_absent_selected_core':len(gaps),
    'resolved_groups':[{'dimension':d,'type':t,'count':n} for (d,t),n in Counter((d['dimension'],d['type']) for d in rows if d['id'] in new).most_common()]}
(OUT/'impact-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:v for k,v in report.items() if not k.endswith('_ids')},ensure_ascii=False,indent=2))
