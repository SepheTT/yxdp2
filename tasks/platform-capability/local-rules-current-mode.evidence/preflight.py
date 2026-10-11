"""Read live inventory without emitting patient text, binding ids or credentials."""
import json, os, sys, urllib.request, hashlib, logging
from pathlib import Path
logging.disable(logging.CRITICAL)
ROOT=Path(__file__).resolve().parents[3];sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
HERE=Path(__file__).resolve().parent
SKILL='3bf06e57-fdab-41a1-9e67-190650b90d08';BASE='0d2b9708-8c18-43ce-8f5f-899786cefbff'
def api(path,payload=None,auth=None):
    headers={'Content-Type':'application/json'}
    if auth:headers['Authorization']='Bearer '+auth
    req=urllib.request.Request('http://127.0.0.1:8000'+path,data=None if payload is None else json.dumps(payload).encode(),headers=headers)
    with urllib.request.urlopen(req,timeout=30) as r:
        d=json.load(r);return d.get('data',d) if isinstance(d,dict) else d

def main():
    login=api('/api/v1/auth/login',dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS']))
    token=login.get('token') or login.get('access_token')
    versions=api('/api/v1/skills/'+SKILL+'/versions',auth=token)
    if isinstance(versions,dict):versions=versions.get('items',versions.get('versions',[]))
    v=next(x for x in versions if x.get('skill_version_id',x.get('version_id'))==BASE)
    gold=Path.home()/'.yxdp2/ppi-gold/claude-provisional-v6.json'
    d=dict(base_published=bool(v['is_published']),runtime_mode=v['runtime_mode'],execution_protocol=v['execution_protocol'],
        schema_version=v['output_schema']['result_contract']['schema_version'],object_collection=v['output_schema']['result_contract']['object_collection'],
        checks=[{k:c.get(k) for k in ('check_id','label','no_concern_basis_roles')} for c in v['output_schema']['result_contract']['checks']],
        local_rules_declared=bool(v['skill_config'].get('local_rules')),gold_available=gold.is_file(),gold_sha256=hashlib.sha256(gold.read_bytes()).hexdigest())
    from app.core.database import get_conn
    with get_conn() as c:
        c.execute('SET TRANSACTION READ ONLY')
        for table in ('skills','skill_packages','rule_collections'):
            d[table+'_count']=c.execute('SELECT count(*) n FROM '+table).fetchone()['n']
        d['reference_binding_count']=c.execute('SELECT count(*) n FROM skill_kb_bindings WHERE skill_id=%s AND enabled IS TRUE',(SKILL,)).fetchone()['n']
    (HERE/'preflight.json').write_text(json.dumps(d,ensure_ascii=False,indent=2))
    print(json.dumps(d,ensure_ascii=False))
if __name__=='__main__':
    try:main()
    except Exception as e:
        print(json.dumps(dict(error_type=type(e).__name__,error_sha256=hashlib.sha256(str(e).encode()).hexdigest())));sys.exit(1)
