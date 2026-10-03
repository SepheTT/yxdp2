"""Offline adapters for frozen local snapshots. No SQL or network execution."""
import json
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch
from app.services import patient_record_tools as old, patient_record_run_context as contexts
from app.services import patient_record_medication_tool as medication, patient_record_qa_evidence as evidence
from app.services.patient_record_medication_service import compute_medication_list
from app.services.patient_record_medication_projection import catalog_from_text
from app.services.tool_runtime import patient_record_tool_catalog as catalog


@contextmanager
def frozen_dispatch(snapshot_path, kb_results=()):
    frozen=json.loads(Path(snapshot_path).read_text())
    context={k:frozen[k] for k in ('encounter_id','version_id','parse_run_id','structure_id','generation_id','file_sha256')}
    context.update(document_id='offline-document',general_run_id='offline-run',qa_run_id='offline-qa',
        user_id='offline-owner',directory={'items':frozen['documents']})
    version={'version_id':context['version_id']};run={'parse_run_id':context['parse_run_id']}
    resources=Path(medication.__file__).resolve().parents[1]/'retrieval/linearrag/resources'
    drugs=catalog_from_text((resources/'drug_names.txt').read_text(),(resources/'drug_aliases.txt').read_text())
    projected=compute_medication_list({**frozen,'facts':[{**f,'fact_id':f.get('fact_id') or f['payload']['fact_id']} for f in frozen['facts'] if f['dimension']=='medication_order']},drugs,computed_at='offline-fixed')
    receipts={}
    def write(conn,sql,params):
        if 'INSERT' in sql:receipts[params[0]]=json.loads(params[2])
        else:
            for ref in params[1]:receipts[ref]['returned']=True
    def lookup(conn,sql,params):
        row=receipts.get(params[0])
        return {'payload_json':json.dumps(row)} if row and row['qa_run_id']==params[1] else None
    def facts(conn,version,run,category,*,page=1,page_size=200,**kw):
        rows=[f for f in frozen['facts'] if f['dimension']==category]
        rows=sorted(rows,key=lambda f:(f['sources'][0]['page_no'],f['sources'][0]['unit_id'],f['sources'][0].get('row_no') or -1,f['occurrence_id']))
        selected=rows[(page-1)*page_size:page*page_size]
        return {'items':[{**f['payload'],'occurrence_id':f['occurrence_id'],'sources':f['sources']} for f in selected],'total':len(rows)}
    def page_content(conn,version,run,page_no,view='all'):
        status=next(p for p in frozen['page_statuses'] if p['page_no']==page_no)
        return {'page':{**status,'quality_grade':'needs_review'},'units':sorted(
            [u for u in frozen['units'] if u['page_no']==page_no],key=lambda u:(u['order_index'],u['unit_id']))}
    def dispatch(name,args):
        if name=='search_skill_kb':return {'ok':True,'results':list(kb_results)[:args.get('top_k',3)]}
        return {'ok':True,**catalog.execute_general_tool(None,'offline-run',name,args)}
    with ExitStack() as stack:
        for method in ('new_qa_context','receipt_context','revalidate'):
            stack.enter_context(patch.object(contexts,method,return_value=(context,version,run)))
        stack.enter_context(patch.object(evidence,'execute',side_effect=write))
        stack.enter_context(patch.object(evidence,'fetch_one',side_effect=lookup))
        stack.enter_context(patch.object(old.facts,'list_facts',side_effect=facts))
        stack.enter_context(patch.object(old.access,'page_content',side_effect=page_content))
        stack.enter_context(patch.object(medication,'load_list',return_value=projected))
        yield context,dispatch
