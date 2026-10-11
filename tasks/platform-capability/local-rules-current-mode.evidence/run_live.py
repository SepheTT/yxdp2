"""Four real ordinary-loop runs with private writes and content-free outputs.

Model configuration is loaded only by the main run-with-local-env.sh wrapper.
The only public write is the explicitly requested new unpublished test version.
"""
from preflight import *
from prepare_live import sha,PRIVATE
from copy import deepcopy
from contextlib import contextmanager
import fcntl, re, subprocess, socket, time, uuid, shutil, threading
from io import BytesIO

SELECTED=(1,3,6,7)
RULES=(
    ('LR_TEST_QD','每日一次口径（仅测试）','本院规定（仅测试用，非正式临床规范）：本测试的门诊口服PPI处方给药频次以每日一次（qd）为准；每日两次（bid）判问题提示。','check_3'),
    ('LR_TEST_ORAL','口服途径口径（仅测试）','本院规定（仅测试用，非正式临床规范）：本测试的PPI给药途径以口服（po）为准；肠溶片或肠溶胶囊按口服给药判本检查项未见可疑；非口服或途径未记录须人工核查。','check_5'),
)
TABLES=('general_runs','workflow_v2_iteration_items','llm_call_audit','llm_shadow_diff','general_run_events','retrieval_trace','retrieval_traces')

def draft(real_conn,base_api):
    from app.schemas.skills import CreateSkillVersionRequest
    from app.services.skill_service import create_skill_version
    from app.services.skill_rule_basis_service import validate_rule_declaration
    marker=HERE/'draft-identity.json'
    if marker.exists():
        saved=json.loads(marker.read_text())
        v=real_conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(saved['version_id'],)).fetchone()
        if not v or v['is_published']:raise RuntimeError('draft_identity_conflict')
        return v
    if (HERE/'draft-write-started.json').exists():raise RuntimeError('uncertain_draft_creation')
    payload={k:deepcopy(base_api[k]) for k in CreateSkillVersionRequest.model_fields if k in base_api}
    payload['agent_policy']=deepcopy(base_api.get('agent_policy') or json.loads(base_api.get('agent_policy_json') or 'null'))
    payload['tool_runtime_tools']=base_api.get('tool_runtime_tools') or json.loads(base_api.get('tool_runtime_tools_json') or 'null')
    payload['version_label']='PPI 本院规则 测试资料 Claude 代确认（现行长循环）'
    payload['logic_notes']=str(base_api['logic_notes'])+'\n\n## 明确确认的本院规则（仅测试）\n以下两条由用户本任务授权 Claude 代确认，仅用于接线验证，不是正式临床规范。\n'
    rules=[]
    for rid,label,text,check_id in RULES:
        start=len(payload['logic_notes']);payload['logic_notes']+=text+'\n'
        rules.append(dict(rule_id=rid,label=label,text=text,check_ids=[check_id],source_locator=dict(path='logic_notes',start=start,end=start+len(text),text_hash=sha(text.encode()))))
    payload['skill_config']['local_rules']=rules
    # Only these two test checks are declared to use the local test criteria.
    for c in payload['output_schema']['result_contract']['checks']:
        if c['check_id'] in ('check_3','check_5'):
            c['no_concern_allows_local_rule']=True
            c['no_concern_basis_roles']=['object_original','reference_original']
            c['instruction']+=' 本测试本项以明确声明的关联本院测试规则为准；原文已由宿主交付，可引用该原文，不混同指南。'
    validate_rule_declaration(payload)
    (HERE/'draft-write-started.json').write_text(json.dumps(dict(payload_sha256=sha(payload))))
    vid=create_skill_version(real_conn,SKILL,payload,caller_is_admin=True)
    real_conn.commit()
    v=real_conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(vid,)).fetchone()
    if v['is_published']:raise RuntimeError('draft_unexpectedly_published')
    (HERE/'draft-identity.json').write_text(json.dumps(dict(version_id=vid,base_version_id=BASE,published=False,label=payload['version_label'],
        rules=rules,no_concern_allows_local_rule_checks=['check_3','check_5'],test_checks_require_normative_original=True,payload_sha256=sha(payload)),ensure_ascii=False,indent=2))
    return v


def main():
    if (HERE/'live-started.json').exists():raise RuntimeError('trial_already_started')
    lock=Path('/tmp/yxdp2-offline-suite.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    prepared=json.loads((PRIVATE/'prepared.json').read_text());samples=[s for s in prepared['samples'] if s['prescription_no'] in SELECTED]
    if len(samples)!=4:raise RuntimeError('sample_count_invalid')
    app_schema='localrules_app_'+uuid.uuid4().hex[:12];agent_schema='localrules_agent_'+uuid.uuid4().hex[:12]
    os.environ.update(STORAGE_ROOT=str(PRIVATE/'storage'),ALLOW_UNSAFE_REPO_STORAGE='true',SANDBOX_STAGED_DIR=str(PRIVATE/'staged'),
        EXTERNAL_ARTIFACT_ROOT=str(PRIVATE/'artifacts'),LLM_EVALUATION_CAPTURE_DIR=str(PRIVATE/'captures'),AGENT_RUNTIME_PG_SCHEMA=agent_schema)
    from app.core.config import get_settings
    settings=get_settings()
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row
    from psycopg.conninfo import make_conninfo
    import redis
    capacity=[];redis_process=None;shadow_created=False;results=[]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));redis_port=sock.getsockname()[1]
    os.environ['REDIS_URL']=f'redis://127.0.0.1:{redis_port}/1'
    settings=get_settings.cache_clear() or get_settings()
    raw_connect=psycopg.connect
    real=raw_connect(settings.pg_dsn,row_factory=dict_row)
    original_tables={};public_before={}
    try:
        while True:
            n=real.execute('SELECT count(*) n FROM pg_stat_activity').fetchone()['n'];real.commit();capacity.append(n)
            if n<45:break
            time.sleep(60)
        login=api('/api/v1/auth/login',dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS']))
        token=login.get('token') or login.get('access_token')
        versions=api('/api/v1/skills/'+SKILL+'/versions',auth=token)
        if isinstance(versions,dict):versions=versions.get('items',versions.get('versions',[]))
        base_api=next(x for x in versions if x.get('skill_version_id')==BASE)
        published=real.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(BASE,)).fetchone()
        if sha(published)!=sha({k:prepared['version'][k] for k in published}):raise RuntimeError('published_base_drift')
        selected_ids=[s['baseline_run_id'] for s in samples];parent_ids=list({s['parent_run_id'] for s in samples})
        ids=selected_ids+parent_ids
        public_before['runs']=sha(real.execute('SELECT * FROM general_runs WHERE run_id=ANY(%s) ORDER BY run_id',(ids,)).fetchall())
        public_before['published_version']=sha(published)
        public_before['selected_audits']=sha(real.execute('SELECT * FROM llm_call_audit WHERE run_id=ANY(%s) ORDER BY audit_call_id',(ids,)).fetchall())
        v=draft(real,base_api)
        real.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(app_schema)))
        real.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(agent_schema)))
        shadow_created=True
        tables=[]
        for table in TABLES:
            if real.execute('SELECT to_regclass(%s) t',('public.'+table,)).fetchone()['t']:
                real.execute(sql.SQL('CREATE TABLE {}.{} (LIKE public.{} INCLUDING DEFAULTS INCLUDING INDEXES)').format(sql.Identifier(app_schema),sql.Identifier(table),sql.Identifier(table)))
                tables.append(table)
        real.execute(sql.SQL('INSERT INTO {}.general_runs SELECT * FROM public.general_runs WHERE run_id=ANY(%s)').format(sql.Identifier(app_schema)),(ids,))
        real.execute(sql.SQL('INSERT INTO {}.workflow_v2_iteration_items SELECT * FROM public.workflow_v2_iteration_items WHERE parent_run_id=ANY(%s)').format(sql.Identifier(app_schema)),(parent_ids,))
        for rid in selected_ids:
            row=real.execute(sql.SQL('SELECT * FROM {}.general_runs WHERE run_id=%s').format(sql.Identifier(app_schema)),(rid,)).fetchone()
            original_tables[rid]=row
            snap=json.loads(row.get('skill_version_snapshot_json') or '{}');snap.update({k:v[k] for k in ('skill_version_id','skill_id','skill_config_json','output_schema_json','logic_notes')})
            real.execute(sql.SQL("UPDATE {}.general_runs SET skill_version_id=%s,skill_version_snapshot_json=%s,status='running',run_purpose='studio_eval',output=NULL,output_object_json=NULL,trace_json=NULL,agent_trace_json=NULL,cancel_requested_at=NULL WHERE run_id=%s").format(sql.Identifier(app_schema)),(v['skill_version_id'],json.dumps(snap,ensure_ascii=False,default=str),rid))
        real.commit();shadow_created=True
        # Redis is a distinct temporary server, not another logical DB on 6379.
        (PRIVATE/'redis').mkdir()
        redis_log=(PRIVATE/'redis.log').open('wb')
        redis_process=subprocess.Popen(['redis-server','--bind','127.0.0.1','--port',str(redis_port),'--save','','--appendonly','no','--dir',str(PRIVATE/'redis')],stdout=redis_log,stderr=subprocess.STDOUT)
        rc=redis.Redis.from_url(os.environ['REDIS_URL'])
        for _ in range(100):
            try:
                if rc.ping():break
            except redis.RedisError:time.sleep(.1)
        if rc.dbsize():raise RuntimeError('isolated_redis_not_empty')
        # Import the business runtime only after private connection factories exist.
        class GuardCursor(psycopg.Cursor):
            def execute(self,query,params=None,**kwargs):
                q=query.as_string(self.connection) if hasattr(query,'as_string') else str(query)
                clean=re.sub(r"'(?:''|[^'])*'", "''",q)
                clean=re.sub(r'FOR\s+(?:NO\s+KEY\s+)?UPDATE\b','',clean,flags=re.I)
                if re.search(r'\b(CREATE|DROP|ALTER|TRUNCATE|COPY|GRANT|REVOKE)\b',clean,re.I) or re.search(r'SET\s+(?:LOCAL\s+)?search_path',clean,re.I):
                    raise RuntimeError('isolation_ddl_or_schema_denied')
                for m in re.finditer(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+([\w".]+)',clean,re.I):
                    name=m[1].replace('"','');parts=name.split('.')
                    if parts[-1] not in tables or len(parts)>1 and parts[0]!=app_schema:
                        raise RuntimeError('isolation_nonshadow_write_denied')
                return super().execute(query,params,**kwargs)
            def executemany(self,*args,**kwargs):raise RuntimeError('isolation_bulk_write_denied')
        @contextmanager
        def private_conn():
            with raw_connect(settings.pg_dsn,row_factory=dict_row,cursor_factory=GuardCursor,options=f'-c search_path={app_schema},public') as c:
                yield c
        from app.core import database
        database.close_pool();database.get_conn=private_conn
        from app.llm import registry_runtime
        from app.core.forbidden_models import assert_model_allowed,assert_api_base_allowed
        target=registry_runtime.resolve_chat_completion_target(task_name='general_task',source_context=dict(source_kind='admin_test',source_id='local-rules-trial'))
        assert_model_allowed(target.model_name,where="local_rules_trial");assert_api_base_allowed(target.api_base,where="local_rules_trial")
        from app.services import general_task_service
        version=dict(v);version.update({k:prepared['version'].get(k) for k in ('execution_profile','skill_scope','capability_type','applicable_review_type')})
        # Capture only provenance/check IDs. No provider credentials or patient text.
        attempt_lock=threading.Lock();prior_counts=json.loads((HERE/'attempt-1-live-count.json').read_text()) if (HERE/'attempt-1-live-count.json').exists() else {};counts={k:prior_counts.get(k,0) for k in ('total','generation','other_model')};request_provenance=[];capture_dir=PRIVATE/'captures';capture_dir.mkdir()
        import httpx
        real_send=httpx.Client.send
        def counted_send(client,request,*args,**kwargs):
            remote=request.url.host not in ('127.0.0.1','localhost','::1')
            try:payload=json.loads(request.content) if request.method=='POST' else {}
            except Exception:payload={}
            model_request = isinstance(payload,dict) and ('messages' in payload or 'model' in payload)
            if request.method=='POST' and (remote or model_request):
                assert_api_base_allowed(str(request.url),where="local_rules_trial_request")
                if payload.get('model'):assert_model_allowed(payload['model'],where='local_rules_trial_request')
                category='generation' if 'messages' in payload else 'other_model'
                with attempt_lock:
                    if counts['total']>=80:raise RuntimeError('trial_model_call_cap')
                    counts['total']+=1;counts[category]+=1
                    (HERE/'live-count.json').write_text(json.dumps(dict(counts,limit=80)))
                    local=next((json.loads(m['content'])['local_rule_originals'] for m in payload.get('messages',[]) if m.get('role')=='user' and 'local_rule_originals' in (m.get('content') or '')),[])
                    record=dict(request_number=counts['total'],request_sha256=sha(payload),category=category,
                        local_rule_ids=[x['source']['rule_id'] for x in local],local_before_object=bool(payload.get('messages') and len(payload['messages'])>1 and 'local_rule_originals' in str(payload['messages'][1].get('content',''))))
                    request_provenance.append(record)
                    (HERE/'live-request-provenance.json').write_text(json.dumps(request_provenance,indent=2))
            return real_send(client,request,*args,**kwargs)
        httpx.Client.send=counted_send
        registry_runtime._write_evaluation_capture=lambda **kw:None
        (HERE/'live-started.json').write_text(json.dumps(dict(selected=list(SELECTED),max_model_calls=80,
            app_schema=app_schema,agent_runtime_schema=agent_schema,redis_port=redis_port,redis_db=1,capacity=capacity,private_write_guard=True,
            execution_entry='_execute_deep_agent ordinary tool_runtime_v1',node_runtime_started=False,model_route_sha256=sha([target.model_name,target.resolved.config_version if target.resolved else None]))))
        from app.services.common_result_exit_service import verify_submission
        from app.services.check_items_contract import validate_saved
        from app.services.table_review_export_service import check_items_workbook_bytes
        from openpyxl import load_workbook
        sanitized=[]
        for s in samples:
            rid=s['baseline_run_id'];old=original_tables[rid];started=time.monotonic()
            options=json.loads(old.get('options_json') or '{}')
            if options.get('_packet_execution'):raise RuntimeError('packet_mode_out_of_scope')
            with private_conn() as c:
                result=general_task_service._execute_deep_agent(rid,version,old['input_text'],old.get('bound_files_snapshot_json'),conn=c,
                    runtime_files=[],runtime_options=options,run_user_id=old['user_id'],run_is_admin=bool(old.get('caller_is_admin')),run_department_id=old.get('department_id'),run_purpose='studio_eval')
                report=result['output_object'];validate_saved(report)
                inputs=json.loads(old.get('inputs_json') or '{}')
                sealed=verify_submission(result,run_id=rid,version_id=v['skill_version_id'],original_input=inputs,check_input=True)
                audits=c.execute('SELECT logical_call_id,model_name,config_version,prompt_tokens,cached_prompt_tokens,completion_tokens,error_kind FROM llm_call_audit WHERE run_id=%s',(rid,)).fetchall()
                for a in audits:assert_model_allowed(a['model_name'],where='local_rules_trial_audit')
                audit_route_matches=all(a['model_name']==target.model_name and a['config_version']==(target.resolved.config_version if target.resolved else None) for a in audits)
                if not audit_route_matches:raise RuntimeError('model_route_drift')
                xlsx=check_items_workbook_bytes(report);book=load_workbook(BytesIO(xlsx));source_rows=list(book['原文依据'].values)
                rule_rows=[r for r in source_rows if r[3]=='本院规则原文']
                windows=result['trace']['document_delivery_snapshot']['windows'];actual=[w for w in windows if w['source']['source_kind']=='skill_rule' and w['actually_sent']]
                summary=dict(prescription_no=s['prescription_no'],gold_code=s['expected_code'],test_qd_trigger=s['features']['bid'],status=result['status'],
                    ordinary_mode='execution_mode' not in report,saved_validated=True,seal_verified=bool(sealed),seconds=round(time.monotonic()-started,2),
                    audit_calls=len(audits),logical_calls=len({a['logical_call_id'] for a in audits}),route_matches=audit_route_matches,
                    actual_rule_ids=[w['source']['rule_id'] for w in actual],rule_sent_in_full=all(w['sent_ranges']==[[0,len(w['text'])]] for w in actual),
                    output_contains_local_rule_label='本院规则原文' in result['output'],export_rule_rows=len(rule_rows),
                    export_rule_ids_and_version_valid=all(r[12] in [x[0] for x in RULES] and r[13]==v['skill_version_id'] for r in rule_rows),
                    export_no_fabricated_rule_pages=all(r[5] is None and r[10] is None for r in rule_rows),workbook_sha256=sha(xlsx),items=[])
                for item in report['items']:
                    summary['items'].append(dict(check_id=item['check_id'],conclusion_code=item['conclusion_code'],proposed_conclusion_code=item.get('proposed_conclusion_code'),
                        gap_codes=item['gap_reasons'],basis_roles=[b['role'] for b in item['basis']],rule_ids=[b['rule_id'] for b in item['basis'] if b['role']=='local_rule_original']))
                results.append(summary);(HERE/'live-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
                # Same actual report structure, explicit allowlist, masked object prose.
                projection=dict(schema_version=report['schema_version'],table_review_contract=report['table_review_contract'],table_ref=dict(file_id='test',sheet='测试对象',row_indices=[1],source_type='entered_text'),
                    clinical_review_status=report['clinical_review_status'],completion={k:report['completion'][k] for k in ('status','expected_pairs','addressed_pairs','resolved_pairs','model_submitted_pairs','host_missing_pairs','counts')},
                    coverage_snapshot=dict(local_rule_snapshot=True),overall_verdict=report['overall_verdict'],items=[])
                projection['completion']['stop_reason']=None
                for i,item in enumerate(report['items']):
                    projected={k:item[k] for k in ('check_id','check_label','conclusion_code','basis_status','gap_reasons','evidence_floor_verdict','clinical_review_status')}
                    projected.update(object_id='test-object',object_name='测试对象',conclusion='正文已按隐私白名单移除',reason='正文已按隐私白名单移除',recommendation='请药师核对',basis=[])
                    for b in item['basis']:
                        visible={k:b[k] for k in ('role','rule_id','skill_version_id') if k in b}
                        visible.update(source_ref=f'test-source-{i}-{len(projected["basis"])}',quote=b['quote'] if b['role']=='local_rule_original' else '对象或指南原文已移除',excerpt='隐私白名单替代',document_name='本院测试规则' if b['role']=='local_rule_original' else '原文来源')
                        projected['basis'].append(visible)
                    projection['items'].append(projected)
                sanitized.append(projection)
        (HERE/'live-dom-input.json').write_text(json.dumps(sanitized,ensure_ascii=False))
        (HERE/'live-summary.json').write_text(json.dumps(dict(samples=len(results),counts=counts,all_sealed=all(x['seal_verified'] for x in results),all_rule_pages_absent=all(x['export_no_fabricated_rule_pages'] for x in results)),indent=2))
    finally:
        if redis_process:
            redis_process.terminate()
            try:redis_process.wait(timeout=10)
            except subprocess.TimeoutExpired:redis_process.kill();redis_process.wait()
            redis_log.close()
        real.rollback()
        if shadow_created:
            real.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(app_schema)))
            real.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(agent_schema)))
            real.commit()
        if public_before:
            after=dict(runs=sha(real.execute('SELECT * FROM general_runs WHERE run_id=ANY(%s) ORDER BY run_id',(ids,)).fetchall()),
                published_version=sha(real.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(BASE,)).fetchone()),
                selected_audits=sha(real.execute('SELECT * FROM llm_call_audit WHERE run_id=ANY(%s) ORDER BY audit_call_id',(ids,)).fetchall()))
            (HERE/'public-integrity.json').write_text(json.dumps(dict(before=public_before,after=after,unchanged=public_before==after),indent=2))
        real.close()
        shutil.rmtree(PRIVATE)
        (HERE/'live-cleanup.json').write_text(json.dumps(dict(private_bodies_removed=not PRIVATE.exists(),app_schema_removed=shadow_created,agent_schema_removed=shadow_created,
            redis_server_stopped=redis_process is None or redis_process.poll() is not None),indent=2))

if __name__=='__main__':
    try:main()
    except Exception as e:
        import traceback
        failure=dict(error_type=type(e).__name__,error_hash=sha(str(e)),frames=[dict(file=Path(f.filename).name,line=f.lineno,function=f.name) for f in traceback.extract_tb(e.__traceback__)])
        # Exact known codes are safe; never emit arbitrary error text.
        if re.fullmatch(r'[a-z_]{3,100}',str(e)):failure['code']=str(e)
        (HERE/'live-failure.json').write_text(json.dumps(failure,indent=2));sys.exit(1)
