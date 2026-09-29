"""Offline reconstruction; requests are accepted only by recorded prompt/context hashes."""
import builtins, collections, copy, csv, json, os, sys, subprocess
from pathlib import Path
from tests.support.patient_record_real_fixture import resolve_real_fixture
OUT=Path(__file__).parent;ROOT=OUT.parents[3]
os.environ['YXDP2_TEST_MODE']='1';sys.path.insert(0,str(ROOT/'backend'))
builtins._yxdp2_test_bootstrap_done=True;builtins._yxdp2_test_mode=True
def guard(event,args):
    if event=='open' and isinstance(args[0],(str,bytes)) and Path(os.fsdecode(args[0])).name=='.env': raise RuntimeError('ENV_READ_BLOCKED')
    if event in {'socket.connect','socket.getaddrinfo','socket.bind'}:raise RuntimeError('NETWORK_BLOCKED')
sys.addaudithook(guard)
# libpq's native socket path does not emit Python socket audit events.
import psycopg
def no_database(*args,**kwargs):raise RuntimeError('DATABASE_BLOCKED')
psycopg.connect=no_database
psycopg.Connection.connect=classmethod(no_database)
psycopg.AsyncConnection.connect=classmethod(no_database)
from app.services import patient_record_facts as f
from app.services import patient_record_facts_replay as rp
GIDS={'s1':'8e96434c0b3846adb019efb96c502363','s4':'2f6115c655364da291a3a38c7ab6758d','s5':'876624141b264293af3af6139050816e'}
VERSIONS={'s1':'4f2d10ca-71a4-4c76-90a3-e3aae6fd8823','s4':'9f89575d-cac2-46bf-9f61-7c88a581281e','s5':'9542cb05-3e08-4009-be48-9bff945c23f6'}
def read(p):return json.loads(Path(p).read_text())
def decode(x):return json.loads(x) if isinstance(x,str) else x
def snapshot(sample):
    if sample=='s1':
        s=read(Path.home()/'.yxdp2/prp-gold/replay-r17/s1.snapshot.json')
        s=decode(s.get('snapshot_json',s));s['version_id']=VERSIONS[sample];return s
    rows=read(Path.home()/f'.yxdp2/prp-fact-failures/{sample}-work-items.json')
    old=[a for r in rows for a in decode(r['input_json'])['atoms']];owners={};docs={}
    for a in old:
        for uid in [a['unit_id'],*a.get('owned_unit_ids',[])]: owners[uid]=a
        for b in a.get('joined_sources',[])+a.get('context_sources',[])+[b for cell in a.get('cell_sources',[])+a.get('header_sources',[]) for b in cell]: owners[b['unit_id']]=a
        d=docs.setdefault(a['document_id'],{'document_id':a['document_id'],'document_type':a['document_type'],'unit_ids':[],'start_page':a['page_no'],'end_page':a['page_no']})
        d['start_page']=min(d['start_page'],a['page_no']);d['end_page']=max(d['end_page'],a['page_no'])
    units=[]
    with (resolve_real_fixture(f'patient_record_facts/eval_pages/{sample}/content_units.csv')).open() as stream:
        for r in csv.DictReader(stream):
            u={k:(int(v) if k in ('page_no','order_index') else v) for k,v in r.items() if not k.endswith('_json')}
            u.update({k[:-5]:json.loads(v) if v else None for k,v in r.items() if k.endswith('_json')})
            units.append(u)
            a=owners.get(u['unit_id']);d=docs[a['document_id']] if a else next((d for d in docs.values() if d['start_page']<=u['page_no']<=d['end_page']),None)
            if d:d['unit_ids'].append(u['unit_id'])
    from app.services.patient_record_reading import page_reading_view
    projected=[];selected={}
    for page in sorted({u['page_no'] for u in units}):
        method=collections.Counter(a['method'] for a in old if a['page_no']==page).most_common(1)[0][0]
        selected[str(page)]=method
        page_units=[u for u in units if u['page_no']==page]
        first=next(u for u in page_units if u['source']['method']==method)
        projected+=page_reading_view({'selected_source':method,'page_no':page,'raw_response_page_no':first['source'].get('raw_response_page_no'),'geometry':first['coordinates']['geometry']},page_units)['units']
    furniture={a['text'] for a in old if a.get('no_fact_reason')=='REPEATED_PAGE_HEADER'}
    roles={a['unit_id']:{'role':'header'} for a in old if a.get('no_fact_reason')=='REPEATED_PAGE_HEADER'}
    for value in furniture:
        first=next((u for u in projected if u['full_text']==value),None)
        if first:roles[first['unit_id']]={'role':'header'}
    return {'version_id':VERSIONS[sample],'units':projected,'documents':list(docs.values()),'selected_sources':selected,'roles':roles}

def run(sample,label):
    snap=snapshot(sample);work=f.build_work(copy.deepcopy(snap));calls=[];invalid=[];current={}
    engineclass=rp.Replay;validate=f.validate_fact
    class Traced(engineclass):
        def __call__(self,task,context,schema,version,policy):
            row={'work_index':self.work_index,**rp.request_key(task,context,schema,version),'context':copy.deepcopy(context)};calls.append(row);current['work_index']=self.work_index
            try:
                result=super().__call__(task,context,schema,version,policy);row['result']=copy.deepcopy(result[0]);return result
            except Exception as e:row['error']=str(e);raise
    def checked(c,a,lookup=None):
        try:return validate(c,a,lookup)
        except ValueError as e:invalid.append({'work_index':current.get('work_index'),'candidate':copy.deepcopy(c),'error':str(e),'cause':str(e.__cause__)});raise
    rp.Replay=Traced;f.validate_fact=checked
    try:result=rp.replay(snap,Path.home()/f'.yxdp2/storage-prp-dev/patient_record_facts/{GIDS[sample]}/calls.jsonl')
    finally:rp.Replay=engineclass;f.validate_fact=validate
    target=Path('/tmp')/f'prp-fix13-{label}-{sample}.json';target.write_text(f.encode({'snapshot':snap,'work':work,'calls':calls,'invalid':invalid,**result}))
    summary={'facts':len(result['facts']),'matched_calls':result['stats']['matched_calls'],'missing_requests':result['stats']['missing_request_count'],'unreplayed_units':result['stats']['unreplayed_unit_count'],'invalid_candidates':len(invalid)}
    print(sample,summary,flush=True);return summary
if __name__=='__main__':
    label=sys.argv[1]
    if label not in ('before','after'):raise SystemExit('Use before or after')
    if label=='before':
        from app.services import patient_record_fact_horizontal as horizontal
        for module,name in [(f,'patient_record_facts'),(horizontal,'patient_record_fact_horizontal')]:
            source=subprocess.check_output(['git','show',f'6096f03bf8ff93b95a42fd1b4b9ae17217490b08:backend/app/services/{name}.py'],cwd=ROOT,text=True)
            exec(compile(source,'rule21-baseline-'+name,'exec'),module.__dict__)
    summary={s:run(s,label) for s in GIDS};(OUT/f'{label}-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
