"""Offline only; strict request hashes, persisted work inputs, no external IO."""
import argparse, collections, copy, gzip, importlib, json, os, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[4]
os.environ['YXDP2_TEST_MODE']='1'
sys.path.insert(0,str(ROOT/'backend'))
def guard(event,args):
    if event=='open' and isinstance(args[0],(str,bytes)) and Path(os.fsdecode(args[0])).name=='.env':raise RuntimeError('ENV_READ_BLOCKED')
    if event in {'socket.connect','socket.getaddrinfo'}:raise RuntimeError('NETWORK_BLOCKED')
sys.addaudithook(guard)
from app.services import patient_record_facts as f
from app.services import patient_record_facts_replay as rp
parser=argparse.ArgumentParser();parser.add_argument('--label',required=True);parser.add_argument('--revision');parser.add_argument('--assertion-only',action='store_true');args=parser.parse_args()
if args.assertion_only:
    import ast
    revision=json.loads((Path(__file__).parent/'baseline-source.json').read_text())['revision']
    tree=ast.parse(subprocess.check_output(['git','show',revision+':backend/app/services/patient_record_facts.py'],text=True))
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='build_work')
    exec(compile(ast.Module(body=[node],type_ignores=[]),'frozen-build-work','exec'),f.__dict__)
if args.revision:
    exec(compile(subprocess.check_output(['git','show',args.revision+':backend/app/services/patient_record_facts.py'],text=True),'baseline','exec'),f.__dict__)
out=Path(__file__).parent/args.label;out.mkdir(exist_ok=True)
def decode(x):return json.loads(x) if isinstance(x,str) else x
inventory=json.loads((ROOT/'tasks/patient-record-platform/evidence/phase1-closeout/results/inventory.json').read_text())
def versions(x):
    if isinstance(x,dict):
        for k,v in x.items():
            if k=='version_id':yield v
            else:yield from versions(v)
    elif isinstance(x,list):
        for v in x:yield from versions(v)
summary={}
for sample,gid in [('s1',None),('s4','30cf6d7780e84386ab95463b31fffd4b'),('s5','ea88608a56454beebbc0e236977e3b91')]:
    trace=[];bad=[];current={};original=f.validate_fact
    def validate(c,a,lookup=None):
        try:return original(c,a,lookup)
        except ValueError as e:
            bad.append({'work_index':current.get('work_index'),'atom_id':a['atom_id'],'page':a['page_no'],'dimension':c['dimension'],'error':str(e),'detail':str(e.__cause__), 'fields':c['fields'],'text':a['text']});raise
    f.validate_fact=validate
    if gid:
        rows=json.loads((Path.home()/'.yxdp2/prp-fact-failures'/f'{sample}-work-items.json').read_text())
        work=[decode(r['input_json']) for r in rows]
        recording=Path.home()/'.yxdp2/storage-prp-dev/patient_record_facts'/gid/'calls.jsonl'
        records=[json.loads(x) for x in recording.read_text().splitlines()]
        w=next(w for w in work if w['kind']=='text');context={'units':[{'ref':'u'+str(i),'text':a['text'],'document_type':a['document_type'],'header':a.get('header_columns',[]),'report_fields':a.get('report_fields',{})} for i,a in enumerate(w['atoms'],1)]}
        version=next(v for v in set(versions(inventory)) if rp.request_key(f.FACT_GROUPS[0][0],context,f.Extraction,v)['request_hash'] in {r['request_hash'] for r in records})
        snapshot={'version_id':version};build=f.build_work;f.build_work=lambda _:copy.deepcopy(work)
    else:
        recording=Path.home()/'.yxdp2/prp-gold/replay-r17/s1.calls.jsonl';snapshot=json.loads((recording.parent/'s1.snapshot.json').read_text());build=f.build_work
    advance=f.advance
    def tracked(w,*pos,**kw):current['work_index']=w['work_index'];return advance(w,*pos,**kw)
    f.advance=tracked
    result=rp.replay(snapshot,recording)
    f.advance=advance;f.build_work=build;f.validate_fact=original
    for suffix,value in [('',result),('.invalid',bad)]:
        # Detailed source values remain private scratch; report only counts in repo.
        target=Path('/tmp')/f'prp-fix11-{args.label}-{sample}{suffix}.json'
        target.write_text(f.encode(value))
    summary[sample]={'facts':len(result['facts']),'matched_calls':result['stats']['matched_calls'],'missing_requests':result['stats']['missing_request_count'],'unreplayed_units':result['stats']['unreplayed_unit_count'],'invalid_candidates':len(bad),'coverage':{k:v for k,v in result['stats']['coverage'].items() if k!='units'}}
    print(sample,summary[sample],flush=True)
(out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
