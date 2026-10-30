"""本机取证辅助：不加载应用配置；病历正文只在内存核对，落盘仅白名单摘要。"""
import ast
import collections
import hashlib
import json
from pathlib import Path
import subprocess
import urllib.request
import urllib.error
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[4]
OUT = Path(__file__).resolve().parent
OLD = Path('/Users/ryan/.yxdp2/acceptance-record-20261021')
API = 'http://127.0.0.1:8000'
BINDINGS = ['input.encounter:authoring', 'input.list<encounter>:workflow_v2',
 'material.compute.medication_math:material_plan', 'material.record.basics:material_plan',
 'material.record.diagnoses:material_plan', 'material.record.medications:material_plan',
 'template.check_one_record:v1:general_record_check', 'tool.patient_record_read_original:deep_agent']

def dump(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str)+'\n')

def obj(value):
    return json.loads(value) if isinstance(value, str) else value or {}

@contextmanager
def db():
    with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review', row_factory=dict_row, options='-c default_transaction_read_only=on') as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        yield conn

def api(path, payload=None, user=None):
    headers = {'Content-Type':'application/json'}
    if user: headers['X-User-Id'] = user
    req = urllib.request.Request(API+path, data=json.dumps(payload).encode() if payload is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as res: return res.status, json.load(res)
    except urllib.error.HTTPError as exc: return exc.code, json.load(exc)

def dataset():
    original = json.loads((OLD/'dataset-identity.json').read_text())
    result = {}
    records = []
    with db() as c:
        for label, vid in original['mapping'].items():
            row = c.execute('SELECT encounter_id,version_id,file_sha256,source_kind FROM encounter_versions WHERE version_id=%s',(vid,)).fetchone()
            rh = hashlib.sha256(('yxdp2-record-acceptance-20261021|'+vid+'|'+(row['file_sha256'] or '')).encode()).hexdigest()
            expected = next(r['record_hash'] for r in original['records'] if r['label']==label)
            assert rh == expected
            records.append(dict(version_prefix=vid[:8],record_hash=rh,source_kind=row['source_kind']))
            result[label] = dict(encounter_id=row['encounter_id'],version_id=vid)
    digest = hashlib.sha256(json.dumps([r['record_hash'] for r in records],separators=(',',':')).encode()).hexdigest()
    assert digest == original['dataset_hash']
    dump('dataset.json',dict(dataset_hash=digest,records=records))
    return result

def snapshot(name):
    status, wrapped = api('/api/v1/skills/runtime-capability-catalog')
    assert status==200
    cat = wrapped['data']
    service = ROOT/'backend/app/services/runtime_capability_catalog_service.py'
    tree = ast.parse(service.read_text())
    paths = ast.literal_eval(next(n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and any(isinstance(t,ast.Name) and t.id=='dependency_paths' for t in n.targets)))
    deps = {p:hashlib.sha256((service.parent/p).read_bytes()).hexdigest() for p in paths}
    rows = {}
    for e in cat['entries']:
        for b in e['bindings']:
            if b['id'] in BINDINGS:
                rows[b['id']] = dict(entry_ref={k:e[k] for k in ('id','version','variant') if k in e},implementation_hash=b['implementation_hash'],status=b.get('status'),acceptance_status=[r.get('status') for r in b.get('acceptance_refs',[])])
    assert len(rows)==8
    # 同时核验真实监听服务所在主检出和本工作区的依赖字节。
    active = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
    same = all((active/'backend/app/services'/p).read_bytes()==(service.parent/p).read_bytes() for p in deps)
    result = dict(code_revision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
      service_revision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=active,text=True).strip(),
      catalog_revision=cat['catalog_revision'],dependencies=deps,
      dependencies_hash=hashlib.sha256(json.dumps(deps,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
      bindings=rows,service_dependency_bytes_match=same)
    dump(name,result)
    return result

def route_check():
    with db() as c:
        rows=c.execute("""SELECT t.task_name,m.model_name,m.status model_status,p.status provider_status,
          lower(p.api_base) LIKE '%%minimax%%' forbidden_endpoint
          FROM llm_task_routing t JOIN llm_model_registry m USING(model_id)
          JOIN llm_provider p USING(provider_id) WHERE t.task_name LIKE 'patient_record%%'""").fetchall()
        assert all(r['model_name']=='qwen3.8-27b' and not r['forbidden_endpoint'] and r['model_status']=='enabled' and r['provider_status']=='enabled' for r in rows)
        assert any(r['task_name']=='patient_record_skill_run' for r in rows)
        dump('routes-before.json',rows)

def old_request(name):
    return json.loads((OLD/'final-94f4a3ef6/runs'/name).read_text())

def launch(name, request):
    route_check()
    status, response = api('/api/v1/skill-runs',request)
    result = dict(name=name,http=status,skill_id=request['skill_id'],skill_version_id=request.get('skill_version_id'))
    if status==200: result['run_id']=response['data']['run_id']
    else:
        detail=response.get('detail'); result['error_code']=detail.get('error') if isinstance(detail,dict) else detail
    inventory = json.loads((OUT/'inventory.json').read_text()) if (OUT/'inventory.json').exists() else []
    inventory.append(result);dump('inventory.json',inventory)
    print(json.dumps(result,ensure_ascii=False))
    return result

def progress():
    inventory=json.loads((OUT/'inventory.json').read_text())
    with db() as c:
        for item in inventory:
            if 'run_id' not in item: continue
            r=c.execute('SELECT status,started_at,ended_at,output_object_json FROM general_runs WHERE run_id=%s',(item['run_id'],)).fetchone()
            output=obj(r['output_object_json']); print(item['name'],item['run_id'],r['status'],output.get('analysis_completion'),r['started_at'],r['ended_at'])

def preview(name, request):
    route_check()
    req=urllib.request.Request(API+f"/api/v1/skill-editor/{request['skill_id']}/versions/{request['skill_version_id']}/preview-stream",
        data=json.dumps({'inputs':request['general_input']}).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=1800) as res:
            item=dict(name=name,http=res.status,run_id=res.headers['X-Run-Id'],skill_id=request['skill_id'],skill_version_id=request['skill_version_id'],purpose='studio_eval')
            inventory=json.loads((OUT/'inventory.json').read_text());inventory.append(item);dump('inventory.json',inventory)
            print(json.dumps(item,ensure_ascii=False),flush=True)
            n=0
            while block:=res.read(65536): n+=len(block)
            print('试跑流已结束',item['run_id'],'字节',n,flush=True)
    except urllib.error.HTTPError as exc:
        detail=json.load(exc).get('detail');print('试跑拒绝',exc.code,detail if isinstance(detail,str) else type(detail).__name__,flush=True)

if __name__=='__main__':
    import sys
    if sys.argv[1]=='init':
        dataset();snapshot('snapshot-before.json');route_check()
        with db() as c: dump('window.json',dict(start=c.execute('SELECT now() t').fetchone()['t']))
    elif sys.argv[1]=='launch': launch(sys.argv[2],old_request(sys.argv[3]))
    elif sys.argv[1]=='progress': progress()
    elif sys.argv[1]=='preview': preview(sys.argv[2],old_request(sys.argv[3]))
