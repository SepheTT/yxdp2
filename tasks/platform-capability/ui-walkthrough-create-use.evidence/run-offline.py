import fcntl, json, os, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import quote
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from app.core.config import get_settings
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
NODE = '/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
lock = open('/tmp/yxdp2-test-all.lock', 'w'); fcntl.flock(lock, fcntl.LOCK_EX)
parts = conninfo_to_dict(get_settings().pg_dsn); parts['dbname'] = 'postgres'
admin = make_conninfo(**parts)
name = 'uiwalk_' + str(os.getpid()) + '_test'
parts['dbname'] = name
uri = 'postgresql://' + quote(parts.get('user', 'postgres'), safe='') + ':' + quote(parts.get('password', ''), safe='') + '@' + parts.get('host', '127.0.0.1') + ':' + parts.get('port', '5432') + '/' + name
sensitive = [v for k,v in os.environ.items() if re.search(r'(?i)(key|token|secret|password|dsn|studio_pass)', k) and v]
def scrub(line):
    for value in sorted(sensitive + [uri, admin], key=len, reverse=True): line = line.replace(value, '[redacted]')
    return re.sub(r'(?:postgres(?:ql)?|redis)://[^\s]+', '[redacted connection]', line)
env = dict({key:os.environ[key] for key in ['HOME','PATH','TMPDIR','LANG','USER'] if key in os.environ}, TEST_PG_DSN=uri, PG_DSN=uri, AGENT_RUNTIME_TEST_PG_DSN=uri, PYTHON_BIN=sys.executable, AGENT_RUNTIME_TEST_NODE_BIN=NODE, PHASE6_CAPACITY_PYTHON_EXECUTABLE=str(ROOT/'backend/.venv/bin/python'), YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true', MODEL_REGISTRY_ENABLED='false', PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT), PYTHONPYCACHEPREFIX='/tmp/skillselect-offline-pycache', FRONTEND_TEST_NODE_MODULES=str(ROOT/'frontend/node_modules'))
env['NODE_OPTIONS']='--test-reporter=spec'
env['TZ']='Asia/Shanghai'
env['PYTHONPYCACHEPREFIX']='/tmp/uiwalk-test-pycache'
env['FRONTEND_TEST_NODE_MODULES']=str(OUT/'node_modules')
env['PATH'] = str(Path(NODE).parent)+':'+str(Path(sys.executable).parent)+':'+env['PATH']
checks=[]; results=[]; created=False

def gate(label):
    while True:
        with psycopg.connect(admin) as conn: count=conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
        checks.append({'suite':label,'at':time.time(),'pg_stat_activity':count})
        print(label, 'pg_stat_activity', count, flush=True)
        if count < 45: return
        time.sleep(60)
try:
    gate('create_database')
    with psycopg.connect(admin,autocommit=True) as conn: conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    created=True
    for label,cmd,cwd in [
        ('related',[sys.executable,'-m','unittest','backend.tests.unit.test_ui_walkthrough_create_use',
            'backend.tests.unit.test_skill_runtime_policy','backend.tests.unit.test_capability_library_service',
            'backend.tests.unit.test_authoring_form_assembler','backend.tests.unit.test_authoring_form_compile_pg',
            'backend.tests.unit.test_authoring_binary_consistency_pg','backend.tests.unit.test_runtime_capability_catalog',
            'backend.tests.unit.test_skill_service_bundle_validation','backend.tests.unit.test_skill_service_lifecycle',
            'backend.tests.unit.test_skill_service_launch_contract','backend.tests.unit.test_mcp_general_task',
            'backend.tests.unit.test_tool_runtime_host_case_context','backend.tests.unit.test_tool_runtime_host_search_kb',
            'backend.tests.unit.test_content_release_general_export','backend.tests.unit.test_content_release_service',
            'backend.tests.unit.test_content_release_contract','backend.tests.unit.test_content_release_general_pr5','-v'],ROOT),
        ('frontend',['npm','run','test:authoring-forms'],ROOT/'frontend'),
        ('tsc',[str(ROOT/'frontend/node_modules/.bin/tsc'),'--noEmit','--incremental','false'],ROOT/'frontend'),
        ('output-adapter',[sys.executable,'-m','unittest','backend.tests.unit.test_workflow_form_page_frontend','backend.tests.unit.test_ability_details','backend.tests.unit.test_deep_retrieval_post_explain_failure','backend.tests.unit.test_workflow_cards_runs_frontend','backend.tests.unit.test_workflow_detail_runs_frontend','backend.tests.unit.test_authoring_walkthrough_ux','-v'],ROOT),
        ('batch-lifecycle',[sys.executable,'-m','unittest','backend.tests.unit.test_content_general_lifecycle','-v'],ROOT),
        ('seeded-ecl',[sys.executable,str(OUT/'run-seeded-ecl.py')],ROOT),
        ('additional',[sys.executable,'-m','unittest',*json.loads((OUT/'additional-modules.json').read_text()),'-v'],ROOT),
        ('referencing',[sys.executable,'-m','unittest',*json.loads((OUT/'referencing-modules.json').read_text()),'-v'],ROOT),
        ('acceptance',['/bin/bash','scripts/acceptance/run_platform_acceptance.sh'],ROOT),
    ]:
        if len(sys.argv)>1 and label not in sys.argv[1:]: continue
        gate(label); start=time.monotonic(); print('START',label,flush=True)
        env['TEST_ISOLATION_REPORT_DIR']=str(OUT/('isolation-'+label))
        with (OUT/(label+('-retry' if len(sys.argv)>1 else '')+'.log')).open('w') as log:
            proc=subprocess.Popen(cmd,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            (OUT/(label+'-child.json')).write_text(json.dumps({'pid':proc.pid,'at':time.time()}))
            for line in proc.stdout: log.write(scrub(line));log.flush()
            code=proc.wait()
        results.append({'suite':label,'exit_code':code,'seconds':round(time.monotonic()-start,3)})
        print('DONE',results[-1],flush=True)
finally:
    if created:
        with psycopg.connect(admin,autocommit=True) as conn:
            conn.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s',(name,))
            conn.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
            absent=conn.execute('SELECT count(*) FROM pg_database WHERE datname=%s',(name,)).fetchone()[0]==0
    else: absent=True
    (OUT/('offline-summary'+('-retry' if len(sys.argv)>1 else '')+'.json')).write_text(json.dumps({'database':name,'database_deleted':absent,'idle_checks':checks,'results':results},indent=2))
    print('database_deleted',absent,flush=True)
