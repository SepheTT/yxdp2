import hashlib,json,os,re,subprocess
from collections import Counter
from pathlib import Path
import psycopg
from app.core.config import get_settings
OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
settings=get_settings()
base=json.loads((OUT/'baseline.json').read_text())
listeners={}
for port in [8000,3000,8019,8119,6419]:
    result=subprocess.run(['lsof','-nP','-iTCP:'+str(port),'-sTCP:LISTEN','-Fp'],capture_output=True,text=True)
    listeners[str(port)]=sorted(set(line[1:] for line in result.stdout.splitlines() if line.startswith('p')))
with psycopg.connect(settings.pg_dsn) as conn:
    remaining=conn.execute("SELECT datname FROM pg_database WHERE datname LIKE 'reqbind_%_test'").fetchall()
    schema=conn.execute("SELECT schema_name FROM information_schema.schemata WHERE schema_name='agent_runtime_reqbind_20261011'").fetchall()
paths=['backend/app/services/chat_content_work_context_service.py','backend/app/services/tool_runtime/orchestration_tools.py','backend/tests/unit/test_skill_input_binds_original_request.py','backend/tests/unit/test_chat_skill_selection_recovery.py','backend/tests/unit/test_tool_runtime_orchestration_tools.py','backend/tests/unit/test_default_agent_capability_decision_protocol.py','scripts/acceptance/offline_manifest.json']
audit={'test_databases_remaining':len(remaining),'schema_retained_for_audit':bool(schema),'listeners':listeners,'main_listener_ids_unchanged':all(listeners[p]==base['main_listeners'][p] for p in ['8000','3000']),'private_ports_closed':all(not listeners[p] for p in ['8019','8119','6419']),'head_unchanged':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base['head'],'source_sha256':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in paths},'dist_changes':subprocess.check_output(['git','diff','--name-only','--','agent-runtime/dist'],text=True).splitlines()}
(OUT/'final-audit.json').write_text(json.dumps(audit,indent=2))
credential_values=[v for k,v in os.environ.items() if re.search(r'(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|SERVICE_TOKEN|SECRET|PASSWORD|DSN|STUDIO_PASS)',k,re.I) and len(v)>=8]
files=list((OUT/'captures').rglob('*.json'))
known_matches=0;suspicious_fields=0;url_credentials=0
for p in files:
    content=p.read_text();known_matches+=sum(v in content for v in credential_values)
    url_credentials+=len(re.findall(r'https?://[^\s/"\']+:[^\s/"\']+@',content))
    def walk(value):
        global suspicious_fields
        if isinstance(value,dict):
            for name,item in value.items():
                if re.fullmatch(r'(?i)(authorization|api_key|access_token|password|secret)',name) and item: suspicious_fields+=1
                walk(item)
        elif isinstance(value,list):
            for item in value: walk(item)
    walk(json.loads(content))
security={'capture_files':len(files),'known_credential_value_matches':known_matches,'suspicious_credential_fields':suspicious_fields,'urls_with_credentials':url_credentials}
(OUT/'capture-security-audit.json').write_text(json.dumps(security,indent=2))
live=json.loads((OUT/'live-verified.json').read_text())
print(json.dumps({'cleanup':{k:audit[k] for k in ['test_databases_remaining','private_ports_closed','main_listener_ids_unchanged','head_unchanged','dist_changes']},'security':security,'model_calls_by_run':dict(Counter(r['run_id'] for r in live['model_audits'])),'model_tasks':dict(Counter(r['task_name'] for r in live['model_audits']))}))
