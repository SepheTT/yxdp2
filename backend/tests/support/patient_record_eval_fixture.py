import csv,json,sys
from pathlib import Path
from app.services.patient_record_reading import page_reading_view
from app.services import patient_record_facts as f
from tests.support.patient_record_real_fixture import resolve_real_fixture
def load(sample,pages):
    root=resolve_real_fixture(f'patient_record_facts/eval_pages/{sample}', required='content_units.csv')
    with (root/'content_units.csv').open() as stream:
        raw=list(csv.DictReader(stream))
    units=[]; selected={}
    for page in pages:
        transcript=json.loads((root/f'p{page:03d}_transcript.json').read_text())
        decoded=[]
        for u in raw:
            if int(u['page_no'])!=page: continue
            d={k:(int(v) if k in ('page_no','order_index') else v) for k,v in u.items() if not k.endswith('_json')}
            d.update({k[:-5]:json.loads(v) if v else None for k,v in u.items() if k.endswith('_json')})
            decoded.append(d)
        units+=page_reading_view(transcript,decoded)['units']; selected[str(page)]=transcript['selected_source']
    structure=json.loads((root/'structure_result.json').read_text())
    return {'units':units,'selected_sources':selected,'documents':structure['items'],'roles':structure['roles'],'failed_pages':[]}
