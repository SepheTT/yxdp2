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
if 'PASTEMATRIX_SHARED_LOCK_FD' in os.environ:
    inherited_fd = int(os.environ['PASTEMATRIX_SHARED_LOCK_FD'])
    assert os.fstat(inherited_fd).st_ino == os.stat('/tmp/yxdp2-test-all.lock').st_ino
    lock = os.fdopen(inherited_fd, 'w', closefd=False)
else:
    lock = open('/tmp/yxdp2-test-all.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX)
parts = conninfo_to_dict(get_settings().pg_dsn); parts['dbname'] = 'postgres'
admin = make_conninfo(**parts)
name = 'titlefix_' + str(os.getpid()) + '_test'
parts['dbname'] = name
uri = 'postgresql://' + quote(parts.get('user', 'postgres'), safe='') + ':' + quote(parts.get('password', ''), safe='') + '@' + parts.get('host', '127.0.0.1') + ':' + parts.get('port', '5432') + '/' + name
sensitive = [v for k,v in os.environ.items() if re.search(r'(?i)(key|token|secret|password|dsn|studio_pass)', k) and v]
def scrub(line):
    if re.search(r'(?i)signature|binding_id|binding_key|authorization|bearer',line): return '[internal value omitted]\n'
    for value in sorted(sensitive + [uri, admin], key=len, reverse=True): line = line.replace(value, '[redacted]')
    return re.sub(r'(?:postgres(?:ql)?|redis)://[^\s]+', '[redacted connection]', line)
env = dict({key:os.environ[key] for key in ['HOME','PATH','TMPDIR','LANG','USER'] if key in os.environ}, TEST_PG_DSN=uri, PG_DSN=uri, AGENT_RUNTIME_TEST_PG_DSN=uri, PYTHON_BIN=sys.executable, AGENT_RUNTIME_TEST_NODE_BIN=NODE, PHASE6_CAPACITY_PYTHON_EXECUTABLE=str(ROOT/'backend/.venv/bin/python'), YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true', MODEL_REGISTRY_ENABLED='false', PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT), PYTHONPYCACHEPREFIX='/tmp/skillselect-offline-pycache', FRONTEND_TEST_NODE_MODULES=str(ROOT/'frontend/node_modules'))
env['NODE_OPTIONS']='--test-reporter=spec'
env['TZ']='Asia/Shanghai'
env['PATH'] = str(Path(NODE).parent)+':'+str(ROOT/'backend/.venv/bin')+':'+env['PATH']
checks=[]; results=[]; created=False
env['YXDP2_TEST_MODE']='1'; env['LLM_MOCK_MODE']='true'; env['NODE_PATH']=str(ROOT/'frontend/node_modules')
env['PYTHON_BIN']=sys.executable; env['AGENT_RUNTIME_TEST_NODE_BIN']=NODE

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
        ('history-before',[sys.executable,str(OUT/'check-child-history.py'),'f87e80609^'],ROOT),
        ('history-after',[sys.executable,str(OUT/'check-child-history.py'),'f87e80609'],ROOT),
        ('baseline',[sys.executable,'-m','unittest','tests.unit.test_selected_copy_title','tests.unit.test_composable_review_fix_scope','tests.unit.test_chat_pasted_content_followups','tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_child_failure_is_observed_and_locks_native_side_effects','tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_child_cancelled_terminates_parent_without_continuation','tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_child_success_is_observed_and_parent_continues','tests.unit.test_agent_runtime_contract_inventory','-v'],ROOT),
        ('focused',[sys.executable,'-m','unittest','tests.unit.test_selected_copy_title','tests.unit.test_composable_review_fix_scope','tests.unit.test_chat_pasted_content_followups','tests.unit.test_deep_agent_runtime','tests.unit.test_agent_runtime_contract_inventory','tests.unit.test_title_selection_and_child_runs','-v'],ROOT),
        ('lint',[NODE,'node_modules/typescript/bin/tsc','-p','tsconfig.json','--noEmit'],ROOT/'agent-runtime'),
        ('build',[NODE,'node_modules/typescript/bin/tsc','-p','tsconfig.json'],ROOT/'agent-runtime'),
        ('node',['/bin/bash','-c','"$AGENT_RUNTIME_TEST_NODE_BIN" --test --test-concurrency=1 dist/test/*.test.js'],ROOT/'agent-runtime'),
        ('node-followup',[NODE,'--test','dist/test/gateway-provider.test.js'],ROOT/'agent-runtime'),
        ('node-focused',[NODE,'--test','--test-concurrency=1','dist/test/isolated-review-context.test.js','dist/test/composable-boundary-contract.test.js','dist/test/contracts.test.js'],ROOT/'agent-runtime'),
        ('frontend-followups',[NODE,'node_modules/tsx/dist/cli.mjs','src/lib/chat-review-failure.test.ts'],ROOT/'frontend'),
        ('frontend-view',[NODE,'node_modules/tsx/dist/cli.mjs','src/lib/assistantTurnView.test.ts'],ROOT/'frontend'),
        ('frontend-actual-length',[NODE,'node_modules/tsx/dist/cli.mjs',str(OUT/'render-actual-length.ts')],ROOT/'frontend'),
        ('frontend-typecheck',[NODE,'node_modules/typescript/bin/tsc','--noEmit','--incremental','false'],ROOT/'frontend'),
        ('python-related',[sys.executable,'-m','unittest','backend.tests.unit.test_chat_pasted_content_followups','backend.tests.unit.test_composable_delivery_boundary','backend.tests.unit.test_chat_content_work_context_service','backend.tests.unit.test_agent_model_gateway','backend.tests.unit.test_agent_runtime_phase6_host_policy','backend.tests.unit.test_agent_runtime_phase6_chat_adapter','backend.tests.unit.test_default_agent_kb_scope_service','-v'],ROOT),
        ('python-timeout',[sys.executable,'-m','unittest','backend.tests.unit.test_user_table_call_skill.CallSkillPG.test_child_timeout_isolated_and_other_object_trace_survives','-v'],ROOT),
        ('frontend-related',[sys.executable,'-m','unittest','backend.tests.unit.test_ability_details.AbilityDetailsFrontendTests','backend.tests.unit.test_workflow_form_page_frontend','backend.tests.unit.test_deep_retrieval_post_explain_failure','backend.tests.unit.test_workflow_cards_runs_frontend','backend.tests.unit.test_workflow_detail_runs_frontend','backend.tests.unit.test_authoring_walkthrough_ux.AuthoringWalkthroughFrontendTests','-v'],ROOT),
        ('acceptance',['/bin/bash','scripts/acceptance/run_platform_acceptance.sh'],ROOT),
        ('test-all',['/bin/bash','scripts/test-all.sh'],ROOT),
    ]:
        if len(sys.argv)>1 and label not in sys.argv[1:]: continue
        gate(label); start=time.monotonic(); print('START',label,flush=True)
        import hashlib
        source_files = subprocess.check_output(['git','diff','--name-only'],cwd=ROOT,text=True).splitlines() + ['backend/tests/unit/test_chat_pasted_content_followups.py','backend/tests/unit/test_title_selection_and_child_runs.py']
        (OUT/('suite-'+label+'-source-hashes.json')).write_text(json.dumps({name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in source_files if (ROOT/name).is_file()},indent=2))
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
    (OUT/('offline-summary-'+ '-'.join(sys.argv[1:])+'.json')).write_text(json.dumps({'database':name,'database_deleted':absent,'idle_checks':checks,'results':results},indent=2))
    print('database_deleted',absent,flush=True)
