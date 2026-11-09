"""Original full-detail-before-selection algorithm, on the unchanged public output.
Adapted from the approved prefetch probe; only read-only live checkpoints.
"""
from readonly_probe import *
from app.services import patient_record_sourceqa_reading as reading
from app.services import patient_record_sourceqa_facts as facts
from app.services import patient_record_medication_tool as med
from app.services.material_blocks.assembly import Preparation, DeliverySet
from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded
from app.services import patient_record_medication_service as ms, patient_record_snapshots as his
METRICS=[]
def timed(name, fn, *args, **kw):
    start=time.perf_counter(); q=len(SQL)
    try:return fn(*args,**kw)
    finally:METRICS.append(dict(name=name,seconds=time.perf_counter()-start,sql_count=len(SQL)-q,sql_seconds=sum(x['seconds'] for x in SQL[q:])))
def profile_wrap(mod, name):
    orig=getattr(mod,name)
    def wrapper(*a,**kw):return timed(mod.__name__.split('.')[-1]+'.'+name,orig,*a,**kw)
    setattr(mod,name,wrapper)
for mod,names in [(ms,['load_medication_snapshot','compute_medication_list']), (his,['load_snapshot','snapshot_directory','read_original','build_units','build_directory']), (med,['load_list','slim_list'])]:
    for name in names:profile_wrap(mod,name)

def probe(rid,label,check_each=True):
    global METRICS
    METRICS=[];SQL.clear()
    _,context,state=load_run(rid); frozen=state['source_qa_context']; question=state['question']
    counts=dict(directory_items=len(context['directory']['items']),detail_ids=sum(len(d.get('detail_ids',[])) for d in context['directory']['items']),expected_detail_count=context.get('expected_detail_count'))
    with ro_conn() as c:
        timed('initial_live',reading.live,c,frozen)
    budget=RunBudget(); pages=[];check_calls=0
    def read_check():
        nonlocal check_calls
        check_calls+=1
        with ro_conn() as c:timed('checkpoint_read_only_live',reading.live,c,frozen)
    def dispatch(name,params):
        assert name=='patient_record_medication_list','STOP_BEFORE_RECEIPT_WRITE'
        # execute_run.checkpoint writes state; only its read-only live validation is measured.
        if check_each:read_check()
        projection=timed('material_list',med.material_list,context)
        view=timed('medication_view',facts.medication_view,projection,question)
        result=timed('bounded_list',med.bounded_list,view,med.MedicationInput(**params),material_sources=True)
        assert 'source_ref' not in json.dumps(result), 'STOP_BEFORE_RECEIPT_ACTIVATION'
        pages.append(dict(cursor=params['cursor'],page=result.get('page'),page_count=result.get('page_count'),has_more=result.get('has_more'),items=len(result['items']),chars=len(json.dumps(result,ensure_ascii=False))))
        return result
    p=Preparation(dispatch,budget,DeliverySet(context));pairs=[];error=None;start=time.perf_counter()
    try:
        pairs=list(p.rows('patient_record_medication_list',{'detail':True}))
        selected,unknown,excluded=timed('select_medications',facts.select_medications,[r for r,_ in pairs],question)
        counts.update(enumerated=len(pairs),selected=len(selected),unknown=len(unknown),excluded=len(excluded))
    except BudgetExceeded as e:error=str(e)
    elapsed=time.perf_counter()-start
    groups=defaultdict(lambda:dict(count=0,seconds=0.0))
    for q in SQL:groups[q['query']]['count']+=1;groups[q['query']]['seconds']+=q['seconds']
    sums=defaultdict(lambda:dict(count=0,seconds=0.0,sql_count=0,sql_seconds=0.0))
    for m in METRICS:
        g=sums[m['name']];g['count']+=1
        for k in ('seconds','sql_count','sql_seconds'):g[k]+=m[k]
    result=dict(label=label,run_id=rid,scope='read-only medication enumeration component; no checkpoints/receipts/model/network retrieval executed',counts=counts,error=error,enumeration_seconds=elapsed,
                check_calls=check_calls,budget={k:v for k,v in vars(budget).items() if k not in ('clock','started','prefetch_started')},
                phases=dict(sums),page_results=pages,metrics=METRICS,sql_total=len(SQL),sql_seconds=sum(q['seconds'] for q in SQL),sql_groups=[dict(query=q,**v) for q,v in groups.items()])
    write('before-'+label+'.json',result)
    print(json.dumps({k:result[k] for k in ('label','counts','error','enumeration_seconds','check_calls','sql_total','sql_seconds','phases')},ensure_ascii=False),flush=True)
if __name__=='__main__':
    try:
        probe(RUNS[2],'MC00941')
        probe(RUNS[0],'MC02321')
    except Exception as e:
        # No exception value/locals: driver/config errors may contain credentials.
        import traceback
        print('PROBE_FAILED:'+type(e).__name__)
        for frame in traceback.extract_tb(e.__traceback__):print(f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}')
        raise SystemExit(1)
