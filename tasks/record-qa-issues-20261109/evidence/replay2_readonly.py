"""Read-only material preparation boundaries. No model, receipt or run writes.

Historical terminal runs only supply frozen input; they are never re-executed.
Every SQL connection defaults read-only, allows only SELECT/SHOW and rejects locks.
Run from the worktree root, with its backend on PYTHONPATH and the main venv.
"""
import json
import os
import re
import sys
import time
import statistics
from pathlib import Path
from contextlib import contextmanager, ExitStack
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict
import app
from app.core.config import get_settings
import app.core.database as db

ROOT=Path(__file__).resolve().parents[3]
assert Path(app.__file__).resolve()==ROOT/'backend/app/__init__.py'
# Use the already verified local collection only, without changing any config.
os.environ['QDRANT_COLLECTION']='pharmacy_review_chunks_rebuilt_20260923'
get_settings.cache_clear()
DSN=get_settings().pg_dsn
parts=conninfo_to_dict(DSN)
assert parts.get('host') in ('127.0.0.1','localhost','::1') and str(parts.get('port','5432'))=='5432'

class ReadOnly:
    def __init__(self,c):self.raw=c
    def execute(self,query,params=None):
        q=str(query)
        assert q.lstrip().upper().startswith(('SELECT ','SHOW ','SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY','SET LOCAL DEFAULT_TRANSACTION_READ_ONLY=ON'))
        assert not re.search(r'\b(FOR UPDATE|INSERT|DELETE|TRUNCATE|ALTER|CREATE|DROP|UPDATE)\b',q,re.I),'WRITE_BOUNDARY'
        return self.raw.execute(query,params)
    def commit(self):self.raw.commit()
    def __getattr__(self,name):return getattr(self.raw,name)

@contextmanager
def readonly():
    c=psycopg.connect(DSN,row_factory=dict_row,options='-c default_transaction_read_only=on -c statement_timeout=30000 -c lock_timeout=1000')
    try:yield ReadOnly(c)
    finally:c.rollback();c.close()

db.get_conn=readonly
from app.services import patient_record_sourceqa_reading as reading,patient_record_sourceqa_facts as facts
from app.services import patient_record_medication_tool as med,patient_record_runtime_source as runtime
from app.services import patient_record_sourceqa_index as index,patient_record_snapshots as his
from app.services import patient_record_qa_evidence as evidence,patient_record_slim_tools as slim
from app.services.patient_record_qa_contract import ToolInput
from app.services.material_blocks.assembly import Preparation,DeliverySet
from app.services.material_blocks.run_budget import RunBudget
from app.services.patient_record_sourceqa_names import named_selection
from app.services.source_qa_contract import validate_frozen
from app.services.document_source_reading_service import ReadingBudget

class BeforeWrite(Exception):pass

def run(run_prefix):
    calls=[];receipts=[];counts=dict(load_snapshot=0,snapshot_directory=0)
    def stop(*args,**kwargs):
        receipts.append((args,kwargs));raise BeforeWrite()
    def count(name,fn):
        def wrapped(*a,**kw):counts[name]+=1;return fn(*a,**kw)
        return wrapped
    with readonly() as conn:
        row=conn.execute('SELECT qa_run_id,binding_id,state_json FROM patient_record_qa_runs WHERE qa_run_id LIKE %s',(run_prefix+'%',)).fetchone()
        state=json.loads(row['state_json']);frozen=state['source_qa_context'];validate_frozen(frozen)
        saved_receipts=conn.execute('SELECT count(*) AS n FROM patient_record_returned_sources WHERE qa_run_id=%s',(row['qa_run_id'],)).fetchone()['n']
    ctx=frozen['patient_record_context']
    assert row['binding_id'] in {'97020dfb-6d45-40e4-990d-0d170efa4122','b84cbcf0-ad0a-44c3-b225-90d35e9a9aa4'}
    light=[];historical_status=state['status']
    def check():
        start=time.perf_counter()
        with readonly() as conn:
            # Observe terminal status, do not pretend this historical run is running.
            live=conn.execute('SELECT cancel_requested,state_json FROM patient_record_qa_runs WHERE qa_run_id=%s',(row['qa_run_id'],)).fetchone()
            assert json.loads(live['state_json'])['status']==historical_status
            reading.live(conn,frozen)
        light.append(time.perf_counter()-start)
    original_call=Preparation.call
    def call(prep,name,params,**kw):
        start=time.perf_counter();item=dict(tool=name,detail=bool(params.get('detail')),cursor=params.get('cursor'))
        calls.append(item)
        try:
            result=original_call(prep,name,params,**kw)
            item.update(returned=True,items=len(result.get('items',[])))
            return result
        finally:item['seconds']=time.perf_counter()-start
    started=time.perf_counter()
    with ExitStack() as stack:
        stack.enter_context(patch.object(evidence,'register',side_effect=stop))
        stack.enter_context(patch.object(his,'load_snapshot',side_effect=count('load_snapshot',his.load_snapshot)))
        stack.enter_context(patch.object(his,'snapshot_directory',side_effect=count('snapshot_directory',his.snapshot_directory)))
        stack.enter_context(patch.object(Preparation,'call',call))
        session=stack.enter_context(runtime.qa_validation_session(frozen))
        with readonly() as conn:
            t=time.perf_counter();current,version,parse=reading.live(conn,frozen);initial=time.perf_counter()-t
            t=time.perf_counter()
            try:
                prepared_units,prepared_audit=facts.prepare(conn,frozen,version,parse,ReadingBudget(max_total_bytes=100000,max_actions=100),check)
                boundary='returned_without_receipt'
            except BeforeWrite:boundary='first_receipt_before_insert'
            except Exception as exc:
                boundary=type(exc).__name__
                if boundary=='BudgetExceeded':boundary+=':'+str(exc)
                else:raise
            preparation=time.perf_counter()-t
            boundary_calls=json.loads(json.dumps(calls))
            boundary_counts=dict(counts)
            boundary_metrics=json.loads(json.dumps(session.metrics))
            boundary_light=list(light)
            # Separately plan exact production selection and measure *each*
            # original up to its first register. No fake refs, no assembly claim.
            t=time.perf_counter();projection=med.SourceQAMedications(facts.medication_view(med.load_list(ctx),frozen['question']))
            selection=named_selection(projection.navigation,frozen['question'],candidates=projection.name_candidates())
            selected,_,_=facts.select_medications(projection.navigation,frozen['question'])
            if selection and selection['selected_ids']:
                selected=[r for r in projection.navigation if r['entry_id'] in selection['selected_ids']]
            projection.select({r['entry_id'] for r in selected})
            planning=time.perf_counter()-t
            with runtime.full_validation():
                baseline=med.SourceQAMedications(facts.medication_view(med.load_list(ctx),frozen['question']))
            assert baseline.navigation==projection.navigation and baseline.result['list_id']==projection.result['list_id']
            def dispatch(name,params):check();return projection.page(med.MedicationInput(**params),navigation_only=not params.get('detail'))
            prep=Preparation(dispatch,RunBudget(),DeliverySet(ctx))
            navigation=list(prep.rows('patient_record_medication_list',{}))
            details=list(prep.rows('patient_record_medication_list',{'detail':True})) if selected else []
            # The observed main prepare already stopped at the first write.
            # These are isolated read-only components, not a resumed preparation.
            locations=[]
            for detail,_ in details:
                for loc in detail.get('sources',[])[:2]:
                    loc={k:loc[k] for k in ('page_no','unit_id') if loc.get(k) is not None}
                    if loc not in locations:locations.append(loc)
            originals=[]
            for loc in locations:
                check();t=time.perf_counter()
                try:slim.read_original(conn,ctx,version,parse,ToolInput(tool='patient_record_read_original',binding_revision=ctx['revision'],**loc),'readonly-no-receipt')
                except BeforeWrite:pass
                seconds=time.perf_counter()-t
                args,kw=receipts[-1]
                prov={k:v for k,v in kw.items() if k not in ('unit_id','page_no','representation','start','end','text','quality','citation_eligible','text_start')}
                t=time.perf_counter();runtime.receipt_provenance(conn,ctx,kw['unit_id'],kw['start'],kw['end'],kw['text'][kw['start']:kw['end']],kw['representation'],prov,citable=kw['citation_eligible'])
                originals.append(dict(chars=kw['end']-kw['start'],seconds=seconds,provenance_seconds=time.perf_counter()-t))
            t=time.perf_counter();mapped=index.page_units(conn,ctx,version,parse,None);mapping=time.perf_counter()-t
            with runtime.full_validation():full=index.page_units(conn,ctx,version,parse,None)
            assert mapped==full
        metrics=json.loads(json.dumps(session.metrics))
        session_counts=dict(counts)
    with readonly() as conn:
        after=conn.execute('SELECT state_json FROM patient_record_qa_runs WHERE qa_run_id=%s',(row['qa_run_id'],)).fetchone()
        assert json.loads(after['state_json'])==state
        assert conn.execute('SELECT count(*) AS n FROM patient_record_returned_sources WHERE qa_run_id=%s',(row['qa_run_id'],)).fetchone()['n']==saved_receipts
        readonly_flags={k:conn.execute('SHOW '+k).fetchone()[k] for k in ('transaction_read_only','default_transaction_read_only')}
    return dict(binding_id=row['binding_id'],historical_status=historical_status,boundary=boundary,
        initial_live_seconds=initial,actual_prepare_to_first_write_seconds=preparation,calls_to_boundary=boundary_calls,
        complete_validation_counts_at_boundary=boundary_counts,metrics_at_boundary=boundary_metrics,
        checks_at_boundary=dict(count=len(boundary_light),mean_seconds=statistics.mean(boundary_light),max_seconds=max(boundary_light)),
        preparation_metrics=metrics,counts_including_full_mapping_comparison=session_counts,
        planned_navigation_detail_responses=prep.budget.responses,planned_original_responses=len(originals),
        planned_total_responses=prep.budget.responses+len(originals),navigation_entries=len(navigation),selected_entries=len(selected),
        named=bool(selection and selection['selected_ids']),baseline_navigation_and_list_identity_equal=True,original_components=originals,
        light_checks=dict(count=len(light),mean_seconds=statistics.mean(light),p95_seconds=sorted(light)[int(.95*(len(light)-1))]),
        independent_planning_seconds=planning,mapping_seconds=mapping,mapping_units=len(mapped),full_mapping_equal=True,
        elapsed_all_components_seconds=time.perf_counter()-started,read_only=readonly_flags,
        limitations='No receipt writes/assembly/model/checkpoint locks or updates measured; terminal historical input only.')

if __name__=='__main__':
    try:
        result=dict(app_file=app.__file__,cases=[run('d94f0e8b'),run('7fbb47ab')])
        out=Path(__file__).with_name('replay2-readonly.json');out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(result,ensure_ascii=False))
    except Exception as exc:
        import traceback
        print('REPLAY_FAILED:'+type(exc).__name__)
        for frame in traceback.extract_tb(exc.__traceback__):print(f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}')
        sys.exit(1)
