"""Read-only existing owner projections; never print or store record text."""
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
logging.disable(logging.CRITICAL)
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
from app.core.database import get_conn
from app.services.patient_record_run_context import start_run_context
from app.services.tool_runtime.bound_record_reader import BoundRecordReader
from app.services.patient_record_search import physical_text
from app.services.patient_record_tools import unit_recognition
from draft_context import DECLARATIONS

result=[]
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    ctx,version,run=start_run_context(conn,'79f4c88f-6623-4c02-b733-f20563870776')
    from app.services import patient_record_facts_storage as facts
    batch=facts.list_facts(conn,version,run,'procedure',page=1,page_size=200,generation_id=ctx.get('generation_id')) if ctx.get('generation_id') else dict(items=[],total=0)
    procedure_summary=dict(generation_available=bool(ctx.get('generation_id')),total=batch['total'],page_items=len(batch['items']),unique_occurrences=len({i.get('occurrence_id') for i in batch['items']}),source_units=len({s.get('unit_id') for i in batch['items'] for s in i.get('sources',[])}))
    Path(__file__).with_name('association-preflight.json').write_text(json.dumps(procedure_summary))
    docs=BoundRecordReader.sections(ctx)
    procedure_summary['associated_documents']=[dict(document_type=d['document_type'],start_page=d['start_page'],end_page=d['end_page'],occurrences=sum(bool(set(d['unit_ids']) & {s.get('unit_id') for s in i.get('sources',[])}) for i in batch['items'])) for d in docs if d['document_type']=='手术记录']
    Path(__file__).with_name('association-preflight.json').write_text(json.dumps(procedure_summary,ensure_ascii=False))
    types={t for fields in DECLARATIONS.values() for f in fields for t in f['record_source']['document_types']}
    for doc in docs:
        if doc['document_type'] not in types:continue
        units=[]
        ocr_units=0
        for page in range(doc['start_page'],doc['end_page']+1):
            view=BoundRecordReader.page(SimpleNamespace(conn=conn),ctx,version,run,page)
            units.extend(u for u in view['units'] if u['unit_id'] in doc['unit_ids'])
            ocr_units+=sum(unit_recognition(u,view['page'],
                'full_text' if physical_text(u,'full_text') else 'table_text',physical=True)=='ocr'
                for u in view['units'] if u['unit_id'] in doc['unit_ids'])
        texts=[physical_text(u,'full_text') or physical_text(u,'table_text') for u in units]
        fields=[]
        for declared in DECLARATIONS.values():
            for field in declared:
                source=field['record_source']
                if doc['document_type'] not in source['document_types']:continue
                fields.append(dict(field_key=field['field_key'],matching_units=sum(any(w in text for w in source['keywords']) for text in texts),association_anchor_occurrences=sum(text.count('手术名称') for text in texts) if doc['document_type']=='手术记录' else None))
        result.append(dict(document_type=doc['document_type'],start_page=doc['start_page'],end_page=doc['end_page'],units=len(units),ocr_units=ocr_units,fields=fields))
Path(__file__).with_name('context-preflight.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print('context_preflight_saved')
