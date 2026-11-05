#!/usr/bin/env python3
"""Local, opt-in real-service smoke through current form creation and studio_eval.

Default --plan imports no application code and reads no environment files. Real
execution uses the application configuration loader, never tests.support or shared servers.
This is direct service acceptance, not model-driven skill execution.
Credentials, provider objects, material and raw exceptions are never exported.
"""
from __future__ import annotations

from app.services.general_run_persistence import execute_run_write

import argparse
import builtins
import json
import os
from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4


class SmokeStop(RuntimeError):
    pass


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
OUTPUT = '输出实际执行的命令和读取范围、首尾标记是否见到，以及仍未完成的步骤；没有实际读取的内容不得声称读完。'
# Explicit show avoids the form loader's legacy-confirmation default. Hash and
# stored form must describe the same shape before prepare validates it.
SHAPE = dict(kind='sections', show='all', sections=[dict(key='receipt', title='执行回执', cited=False),
    dict(key='remaining', title='尚未完成', cited=False)])
STEPS = '''本版本承载宿主服务验收回执，当前material文本合同不提供沙箱工具。
脚本直接调用真实execute_command/read_file执行器及流程document_extract服务，全部使用合成材料、关闭网络。
只记录真实阈值、已交付范围和缺口，不调用模型，不表示模型自主执行技能或临床检查通过。'''


def plan():
    return dict(goal='验证真实工具输出截断、文件窗口与终态限额可见性',
        input='仅新生成的16001字文件；stdout分别4001/16001字；stderr2001字',
        output=OUTPUT, correctness='真实trace有对应命中、真实值和未读范围；不以模型自称完成作为宿主完整性证明',
        judgement='N/A：不含临床、药物或其他业务判断',
        route='现行create/prepare/generate建回执技能 → 真实沙箱dispatch/流程document_extract服务 → 本机studio_eval持久化',
        inventory='执行前实时查询 actor brief catalog、可用资产、创建模型资格及启用的非禁用模型；任何门禁不满足即停止',
        reuse='4份独立回执：stdout4001/16001+stderr2001、read_file窗口、document_extract16001；不调用模型',
        later='此少量试跑不替代51/300对象、长表格length、分页SQL等隔离测试',
        facts=False, shared_services='不启动、停止或重启任何服务',
        worktree=str(ROOT))


def require_local(url, *, scheme=None):
    value = urlsplit(url)
    if value.hostname not in ('127.0.0.1', 'localhost', '::1') or (scheme and value.scheme != scheme):
        raise SmokeStop('local_endpoint_required')


def synthetic_input(stdout_chars, stderr_chars=2001):
    # No source files, shell interpolation or credentials enter this command.
    body = "from pathlib import Path; import sys; Path('/work/limitvis-window.txt').write_text('START'+('x'*15993)+'END',encoding='utf-8'); sys.stdout.write('o'*%d); sys.stderr.write('e'*%d)" % (stdout_chars, stderr_chars)
    return '合成限额验收。请按技能步骤实际运行，不要模拟回执。\npython3 -c ' + "'" + body.replace("'", "'\"'\"'") + "'"


def smoke_form(stdout_chars):
    from app.schemas.authoring_form import AuthoringFormInput
    from app.schemas.author_shape import shape_hash, output_hash
    return AuthoringFormInput(name='限额可见性合成验收-'+str(stdout_chars)+'-'+uuid4().hex[:8], processing='material',
        purpose='保存通用限额真实服务验收回执；不作业务结论', input='宿主脚本生成的合成材料与服务用例',
        steps=STEPS, output=OUTPUT, notes='无需事实生成、外部资料或规则资产。仅作为服务验收的正式版本和回执锚点。',
        author_shape=SHAPE, author_shape_confirmation=dict(shape_hash=shape_hash(SHAPE),output_hash=output_hash(OUTPUT)))


def prepare_diagnostic(draft, prepared):
    """Export host identifiers and static messages, never raw issue text/assets."""
    from app.schemas.authoring_form import AuthoringFormInput
    from app.services.authoring_form_compile_service import RULES
    messages = {code: rule[0] for code, rule in RULES.items()}
    messages['decision_confirmation_required'] = '请先处理并确认评分规则。'
    issues = []
    for item in prepared['issues']:
        item = item if isinstance(item, dict) else {}
        code = item.get('code')
        if not isinstance(code, str) or code not in messages:
            code = 'unknown_prepare_issue'
        fields = item.get('field_keys') or item.get('sections') or []
        if not isinstance(fields, list):
            fields = []
        message = messages.get(code, '核对被阻断，请在草稿页查看。')
        issues.append(dict(code=code, field=[key for key in fields
            if isinstance(key, str) and key in AuthoringFormInput.model_fields],
            message=message if len(message) <= 80 else message[:79]+'…'))
    return dict(status='stopped', code='current_form_prepare_blocked',
        form_draft_id=draft['form_draft_id'], issues=issues)


PREFLIGHT_FLAGS = (
    'live_mode', 'settings_loaded', 'postgres_configured', 'redis_configured', 'registry_key_present',
    'registry_enabled', 'real_model_enabled', 'facts_disabled', 'runtime_enabled',
    'local_postgres', 'business_database', 'local_redis', 'local_sandbox', 'sandbox_ready',
    'user_selected', 'model_selected', 'forbidden_candidates_excluded',
    'authoring_route_qualified', 'runtime_catalog_loaded', 'ready',
)
PREFLIGHT_IDS = ('user_id', 'execution_model_id', 'authoring_model_id')


def emit_preflight(state):
    # Never serialize a Settings/ResolvedProvider or a DB row, even on failure.
    public = {key: state.get(key) is True for key in PREFLIGHT_FLAGS}
    public.update({key: state[key] for key in PREFLIGHT_IDS if isinstance(state.get(key), str)})
    print(json.dumps(dict(preflight=public), ensure_ascii=False), flush=True)
    return public


def assert_live_mode(environ, *, isolated=False):
    if environ.get('YXDP2_TEST_MODE') == '1' or isolated:
        raise SmokeStop('real_smoke_refuses_test_mode')


def apply_config_root(config, config_root):
    """Explicit file source only; normal loader precedence and path resolution remain."""
    if config_root is None:
        return
    root = Path(config_root).resolve()
    # This task supports its own checkout and the user's main checkout only.
    if root not in (ROOT, ROOT.parent / 'yxdp2'):
        raise SmokeStop('config_root_must_be_this_or_main_checkout')
    config._load_env_file(root / '.env')
    config._load_env_file(root / 'backend' / '.env')


def local_business_postgres(dsn, environ):
    from psycopg.conninfo import conninfo_to_dict
    parts = conninfo_to_dict(dsn)
    host = parts.get('host') or environ.get('PGHOST') or ''
    address = parts.get('hostaddr') or environ.get('PGHOSTADDR') or ''
    local = (host in ('', '127.0.0.1', 'localhost', '::1') or host.startswith('/'))
    local = local and address in ('', '127.0.0.1', '::1')
    database = parts.get('dbname') or environ.get('PGDATABASE') or ''
    return local, not database.casefold().endswith('_test')


def local_sandbox(settings):
    if settings.sandbox_backend == 'nsjail':
        from app.services.sandbox_backend_adapter import _check_nsjail_runnable
        return _check_nsjail_runnable()  # A missing native backend may not fall back remotely.
    if settings.sandbox_backend != 'docker':
        return False
    # Respect Docker's actual context precedence. Inspection is local config
    # only; stdout/stderr are captured and never exported.
    if not os.environ.get('DOCKER_CONTEXT') and os.environ.get('DOCKER_HOST'):
        return os.environ['DOCKER_HOST'].startswith('unix://')
    try:
        command = ['docker', 'context', 'inspect']
        if os.environ.get('DOCKER_CONTEXT'):
            command.append(os.environ['DOCKER_CONTEXT'])
        result = subprocess.run(command + ['--format', '{{.Endpoints.docker.Host}}'],
            capture_output=True, text=True, timeout=5, check=False)
        return result.returncode == 0 and result.stdout.strip().startswith('unix://')
    except (OSError, subprocess.SubprocessError):
        return False


def sandbox_ready(settings):
    if settings.sandbox_backend == 'nsjail':
        return True  # local_sandbox already proved this native backend runnable.
    try:
        # Refuse to let docker run implicitly pull an absent image. The local
        # context was already checked; output stays private to this process.
        return subprocess.run(['docker', 'image', 'inspect', 'skill-runtime:latest', '--format', '{{.Id}}'],
            capture_output=True, timeout=5, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def smoke_model_allowed(row):
    # User requests the entire provider/model family excluded for this smoke.
    return not any('minimax' in str(row.get(key) or '').casefold()
        for key in ('model_id', 'model_name', 'model_alias', 'provider_name', 'provider_type', 'api_base'))


def choose_execution_model(rows, requested_id=None):
    from app.services.llm_registry_service import _capability_json
    candidates = [row for row in rows if requested_id is None or row['model_id'] == requested_id]
    if requested_id and candidates and not smoke_model_allowed(candidates[0]):
        raise SmokeStop('forbidden_model_family')
    return next((row for row in candidates if smoke_model_allowed(row)
        and 'chat' in _capability_json(row.get('capabilities'))), None)


def preflight(args):
    import logging
    logging.disable(logging.CRITICAL)  # safe receipt only; no provider traceback
    state = {}
    try:
        isolated = bool(getattr(builtins, '_yxdp2_test_isolated', False)
            or getattr(builtins, '_yxdp2_test_mode', False))
        state['live_mode'] = os.environ.get('YXDP2_TEST_MODE') != '1' and not isolated
        assert_live_mode(os.environ, isolated=isolated)
        # Explicitly approved process-local facts policy; no other configuration
        # or model routing is overwritten by the smoke.
        os.environ['PATIENT_RECORD_FACTS_ENABLED'] = 'false'
        sys.path.insert(0, str(BACKEND))
        import app
        if Path(app.__file__).resolve().parent != BACKEND / 'app':
            raise SmokeStop('wrong_worktree_backend')
        from app.core import config
        apply_config_root(config, args.config_root)
        state['live_mode'] = os.environ.get('YXDP2_TEST_MODE') != '1' and not isolated
        assert_live_mode(os.environ, isolated=isolated)
        settings = config.get_settings()
        state.update(settings_loaded=True, postgres_configured=bool(settings.pg_dsn),
            redis_configured=bool(settings.redis_url), registry_key_present=settings.settings_encryption_key_present,
            registry_enabled=settings.model_registry_enabled == 'true',
            real_model_enabled=settings.llm_enabled and not settings.llm_mock_mode,
            facts_disabled=not settings.patient_record_facts_enabled,
            runtime_enabled=settings.feature_general_engine and settings.feature_skill_studio
                and settings.deep_agent_tool_runtime_enabled)
        state['local_postgres'], state['business_database'] = local_business_postgres(settings.pg_dsn, os.environ)
        require_local(settings.redis_url)
        state['local_redis'] = True
        require_local(args.ui_base, scheme='http')
        state['local_sandbox'] = local_sandbox(settings)
        state['sandbox_ready'] = state['local_sandbox'] and sandbox_ready(settings)
        if not all(state.values()):
            raise SmokeStop('local_live_configuration_required')
        from app.core.database import get_conn, fetch_one, fetch_all
        from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
        from app.services import general_authoring_session_service as sessions
        from app.services.llm_registry_service import resolve_provider_for_model_name, effective_model_registry_mode
        with get_conn() as conn:
            conn.execute('BEGIN READ ONLY')
            try:
                state['registry_enabled'] = effective_model_registry_mode(conn, settings) == 'true'
                if not state['registry_enabled']:
                    raise SmokeStop('registry_must_be_effectively_enabled')
                database = fetch_one(conn, 'SELECT current_database() AS name')
                state['business_database'] = not database['name'].casefold().endswith('_test')
                if not state['business_database']:
                    raise SmokeStop('real_smoke_refuses_test_database')
                if args.user_id:
                    actor = fetch_one(conn, 'SELECT user_id,role,is_active FROM users WHERE user_id=%s', (args.user_id,))
                else:
                    actor = fetch_one(conn, """SELECT user_id,role,is_active FROM users
                        WHERE role='admin' AND is_active=TRUE ORDER BY created_at,user_id LIMIT 1""")
                state['user_selected'] = bool(actor and actor['is_active'] is True
                    and actor['role'] in ('admin', 'member', 'dev'))
                if not state['user_selected']:
                    raise SmokeStop('active_authoring_actor_required')
                args.user_id = actor['user_id']
                state['user_id'] = args.user_id
                args.is_admin = actor['role'] == 'admin'
                rows = fetch_all(conn, """SELECT m.model_id,m.model_alias,m.model_name,m.capabilities,
                    p.provider_name,p.provider_type,p.api_base FROM llm_model_registry m
                    JOIN llm_provider p ON p.provider_id=m.provider_id
                    WHERE m.status='enabled' AND p.status='enabled'
                    ORDER BY m.is_default_chat DESC,m.sort_order,m.created_at,m.model_id""")
                state['forbidden_candidates_excluded'] = any(not smoke_model_allowed(row) for row in rows)
                selected = choose_execution_model(rows, args.model_id)
                state['model_selected'] = selected is not None
                if selected is None:
                    raise SmokeStop('enabled_non_forbidden_chat_model_required')
                route = resolve_provider_for_model_name(conn, model_name=selected['model_id'],
                    task_name='general_skill', capability='chat')
                author_route = sessions._resolve_route(conn)
                for resolved in (author_route, route):
                    if not smoke_model_allowed(vars(resolved)):
                        raise SmokeStop('forbidden_model_family')
                    assert_model_allowed(resolved.model_name, resolved.model_alias, where='limitvis_local_smoke')
                    assert_api_base_allowed(resolved.api_base, where='limitvis_local_smoke')
                args.model_id = route.model_id
                state['execution_model_id'] = route.model_id
                state['authoring_model_id'] = author_route.model_id
                state['authoring_route_qualified'] = sessions.route_is_qualified(conn, author_route)
                if not state['authoring_route_qualified']:
                    raise SmokeStop('existing_authoring_route_must_be_qualified')
                catalog = sessions._brief_catalog(conn, user_id=args.user_id, is_admin=args.is_admin)
                state['runtime_catalog_loaded'] = bool(catalog.get('catalog_revision'))
                if not state['runtime_catalog_loaded']:
                    raise SmokeStop('runtime_catalog_required')
                state['ready'] = True
            finally:
                conn.rollback()
    finally:
        public = emit_preflight(state)
    return public


SERVICE_CASES = ('stdout_4001', 'stdout_16001', 'read_file', 'document_extract')


def service_observation(args, case, run_id, skill_id):
    """Real service calls; never mock a model, sandbox, extractor or its hit."""
    if case == 'document_extract':
        import hashlib
        from app.core.database import get_conn, fetch_one, execute as sql
        from app.core.storage import get_storage, build_file_storage_key
        from app.services.upload_service import register_stored_file
        from app.services.general_workflow_v2_executors import (
            ExecutionContext, ValueResolver, RuntimeValue, WorkflowReceiptRegistry, exec_document_extract)
        from app.services.knowledge_source_projection_service import SCOPE_SKILL_KB
        from app.core.database import utc_now_iso
        data = ('START'+'x'*15993+'END').encode()
        file_id = str(uuid4())
        key = build_file_storage_key('uploads', file_id, 'limitvis-synthetic.txt')
        get_storage().save(key, data)
        with get_conn() as conn:
            register_stored_file(conn, file_id=file_id, storage_key=key, original_name='limitvis-synthetic.txt',
                file_sha256=hashlib.sha256(data).hexdigest(), file_size_bytes=len(data), user_id=args.user_id,
                source_channel='authoring_form_upload', created_at=utc_now_iso())
            row = fetch_one(conn, 'SELECT * FROM files WHERE file_id=%s', (file_id,))
            sql(conn, "UPDATE general_runs SET input_files_json=%s,inputs_json=%s WHERE run_id=%s AND user_id=%s AND status='running'",
                (json.dumps([file_id]), json.dumps(dict(service_case=case, file_id=file_id)), run_id, args.user_id))
            conn.commit()
        ctx = ExecutionContext(parent_skill_id=skill_id, parent_run_id=run_id, user_id=args.user_id,
            is_admin=args.is_admin, run_purpose='studio_eval', safe_mode=True, lifecycle_enforcement='allow_non_active',
            registry=WorkflowReceiptRegistry(request_id='limitvis-service:'+run_id, run_id=run_id, scope=SCOPE_SKILL_KB),
            manifest={}, runtime_file_ids=[file_id],
            runtime_files=[row], workflow_inputs=None, input_text='', runtime_options={}, conn_factory=get_conn)
        node = dict(id='extract', type='document_extract', config=dict(input_mode='single',
            file_ref=dict(scope='node', node_id='start', output_key='file')))
        result = exec_document_extract(ctx, node, ValueResolver(dict(start=dict(file=RuntimeValue(file_id)))))
        text = result.outputs['text'].value
        observed = result.trace
        if len(text) != 16000 or not observed.get('limit_hits'):
            raise SmokeStop('document_extract_missing_actual_window_hit')
        return dict(steps=[dict(tool='document_extract', node_id='extract', **observed)],
            observations=dict(file_id=file_id, delivered_chars=len(text), tail_marker_visible=text.endswith('END')))

    from app.services.sandbox_backend_adapter import create_sandbox_session
    from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool
    from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
    with TemporaryDirectory(prefix='limitvis-input-') as directory, create_sandbox_session(
            image='skill-runtime:latest', input_dir=directory, timeout=60, network_disabled=True, run_id=run_id) as session:
        ctx = SandboxDispatchContext(session=session, warnings=[], trace_steps=[], emit=lambda *a, **k: None,
            strategy={}, version_meta={})
        count = 0 if case == 'read_file' else int(case.split('_')[1])
        command = synthetic_input(count, stderr_chars=0 if case == 'read_file' else 2001).split('\n', 1)[1]
        result = _dispatch_sandbox_tool('execute_command', dict(command=command, timeout_seconds=10), dispatch_ctx=ctx).payload
        if not result.get('ok'):
            raise SmokeStop('real_sandbox_command_failed')
        steps = [dict(tool='execute_command', limit_hits=result.get('limit_hits') or [])]
        observations = dict(sandbox_backend=session.backend_name, stdout_original_chars=result.get('stdout_original_chars'),
            stderr_original_chars=result.get('stderr_original_chars'), model_called=False)
        if case == 'read_file':
            result = _dispatch_sandbox_tool('read_file', dict(path='/work/limitvis-window.txt', offset=0, max_chars=12000),
                dispatch_ctx=ctx).payload
            if not result.get('ok') or not result.get('has_more') or len(result.get('content', '')) != 12000:
                raise SmokeStop('real_read_file_window_not_observed')
            steps.append(dict(tool='read_file', limit_hits=result.get('limit_hits') or []))
            observations.update(delivered_chars=len(result['content']), has_more=result['has_more'], eof=result['eof'])
        else:
            if not result.get('stdout_truncated') or not result.get('stderr_truncated'):
                raise SmokeStop('real_command_truncation_not_observed')
            for stream, expected in (('stdout', count), ('stderr', 2001)):
                path = result.get(stream+'_offload_path')
                if not path:
                    raise SmokeStop('real_command_offload_missing')
                # Verify the offloaded full stream through the real file reader,
                # retaining no stream text in the public receipt.
                offset, chars = 0, 0
                while True:
                    read = _dispatch_sandbox_tool('read_file', dict(path=path, offset=offset, max_chars=12000), dispatch_ctx=ctx).payload
                    if not read.get('ok'):
                        raise SmokeStop('real_command_offload_unreadable')
                    chars += len(read['content'])
                    steps.append(dict(tool='read_file', purpose='verify_offload', limit_hits=read.get('limit_hits') or []))
                    if read['eof']:
                        break
                    offset = read['next_offset']
                if chars != expected:
                    raise SmokeStop('real_command_offload_size_mismatch')
                observations[stream+'_offload_verified'] = True
        return dict(steps=steps, observations=observations)


def persist_service_observation(args, case, draft, created, version, form, save_anchor):
    from app.core.database import get_conn, fetch_one, execute as sql, dumps_json, utc_now_iso
    from app.services.general_task_service import _insert_general_run, build_skill_version_snapshot
    from app.services.common_result_exit_service import submit_result
    from app.services.trace_view_service import build_general_run_trace_payload
    from app.services.check_result_completion import for_saved_run
    run_id = str(uuid4())
    with get_conn() as conn:
        snapshot = build_skill_version_snapshot(version, conn=conn)
        _insert_general_run(conn, run_id=run_id, skill_id=created['skill_id'], skill_version_id=created['version_id'],
            user_id=args.user_id, input_text='合成真实服务验收：'+case, input_files=[],
            task_options=dict(service_acceptance=case, model_called=False, facts=False),
            skill_snapshot=dict(skill_id=created['skill_id'], display_name='限额可见性合成服务验收'),
            skill_version_snapshot_json=dumps_json(snapshot), inputs_snapshot_json=dumps_json(dict(service_case=case)),
            runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', bound_files_snapshot=None,
            caller_is_admin=args.is_admin, file_role_context_snapshot=None, department_id=None, visibility_scope='user',
            run_purpose='studio_eval', external_run_id=None, runtime_origin='internal', created_at=utc_now_iso())
        execute_run_write(conn, "UPDATE general_runs SET status='running',started_at=%s WHERE run_id=%s", (utc_now_iso(), run_id))
        conn.commit()
    save_anchor(run_id)
    try:
        observed = service_observation(args, case, run_id, created['skill_id'])
        result = dict(status='success', runtime_mode='deep_agent', output=json.dumps(dict(
            service_case=case, execution='真实服务函数验收；未调用模型，不代表模型自主执行技能已通过',
            **observed['observations']), ensure_ascii=False), trace=dict(steps=observed['steps'],
                service_acceptance=dict(case=case, model_called=False, model_input_delivery='not_applicable')))
        result = submit_result(result, version=version, run_id=run_id, original_input='合成真实服务验收：'+case, source_required=False)
        trace = build_general_run_trace_payload(runtime_mode='deep_agent', agent_trace=result['trace'], result=result,
            version=version, status=result['status'], run_id=run_id)
        with get_conn() as conn:
            execute_run_write(conn, """UPDATE general_runs SET status=%s,output=%s,agent_trace_json=%s,trace_json=%s,trace_version=%s,
                ended_at=%s WHERE run_id=%s AND status='running' AND user_id=%s""", (result['status'], result['output'],
                dumps_json(result['trace']), dumps_json(trace), trace['trace_version'], utc_now_iso(), run_id, args.user_id))
            from app.services import authoring_form_service as forms
            forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=form, user_id=args.user_id, is_admin=args.is_admin, preview_run_id=run_id)
            conn.commit()
            row = fetch_one(conn, 'SELECT run_id,status,trace_json,agent_trace_json,output_object_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (run_id,))
        visibility = for_saved_run(row)['runtime_limits']
        hits = visibility['hits']
        expected = ({'sandbox.stdout.max_chars': (4000, int(case.split('_')[1])), 'sandbox.stderr.max_chars': (2000, 2001)}
            if case.startswith('stdout_') else {'read_file.max_chars': (12000, None)} if case == 'read_file'
            else {'document_extract.max_chars': (16000, 16001)})
        if row['status'] != 'success' or any(not any(h['limit_key'] == key and h.get('effective_value') == cap
                and (attempt is None or h.get('attempted') == attempt) for h in hits) for key, (cap, attempt) in expected.items()):
            raise SmokeStop('persisted_service_evidence_mismatch')
        return dict(run_id=run_id, status=row['status'], service_case=case, model_called=False, evidence='observed',
            form_draft_id=draft['form_draft_id'], runtime_limits=visibility, observations=observed['observations'],
            result_url=args.ui_base.rstrip('/')+'/skill-studio/create?draft_id='+draft['form_draft_id']+'&authoring_step=3')
    except Exception:
        with get_conn() as conn:
            execute_run_write(conn, "UPDATE general_runs SET status='failed',error_text='limitvis_service_acceptance_failed',ended_at=%s WHERE run_id=%s AND status='running'",
                (utc_now_iso(), run_id))
            conn.commit()
        raise


def execute(args):
    inventory = preflight(args)
    if args.preflight:
        return
    from app.core.database import get_conn, fetch_one
    from app.services import authoring_form_service as forms
    from app.services import authoring_form_compile_service as compile
    admin = args.is_admin

    receipt = dict(plan=plan(),preflight=inventory,runs=[])
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    def save():
        args.receipt.write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    save()
    for case in SERVICE_CASES:
        receipt.update(active_service_case=case, active_phase='create_form')
        save()
        form = smoke_form(case)
        with get_conn() as conn:
            draft = forms.create_form(conn,create_request_id=str(uuid4()),form=form,user_id=args.user_id,is_admin=admin)
            conn.commit()  # Same durable create boundary as the current form API.
            receipt['active_form_draft_id'] = draft['form_draft_id']
            receipt['active_phase'] = 'prepare_form'
            save()
            prepared = compile.prepare_form(conn,form_draft_id=draft['form_draft_id'],expected_revision=draft['revision'],
                user_id=args.user_id,is_admin=admin)
            if prepared.get('issues'):
                diagnostic = prepare_diagnostic(draft, prepared)
                receipt['prepare_blocked'] = diagnostic
                save()
                print(json.dumps(diagnostic, ensure_ascii=False), flush=True)
                raise SmokeStop('current_form_prepare_blocked')
            receipt['active_phase'] = 'generate_form'
            save()
            created = compile.generate_form(conn,form_draft_id=draft['form_draft_id'],expected_revision=draft['revision'],
                prepared_hash=prepared['prepared_hash'],checks_review_hash=prepared['checks_review_hash'],
                user_id=args.user_id,is_admin=admin)
            version = fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(created['version_id'],))
            if (version['runtime_mode'],version['execution_protocol']) != ('deep_agent','tool_runtime_v1'):
                raise SmokeStop('current_tool_runtime_required')
            conn.commit()
        receipt['active_form_draft_id'] = draft['form_draft_id']
        receipt['active_skill_id'] = created['skill_id']
        save()
        def save_anchor(run_id):
            receipt['active_run_id'] = run_id
            receipt['active_phase'] = 'real_service_and_persistence'
            save()
        receipt['active_phase'] = 'create_service_run'
        save()
        run_receipt = persist_service_observation(args, case, draft, created, version, form, save_anchor)
        receipt['runs'].append(run_receipt)
        receipt['active_phase'] = 'verified'
        save()
        print(json.dumps({k:run_receipt[k] for k in ('run_id','status','service_case','evidence','result_url')},ensure_ascii=False),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--plan',action='store_true')
    mode.add_argument('--execute',action='store_true')
    mode.add_argument('--preflight',action='store_true')
    parser.add_argument('--user-id')
    parser.add_argument('--model-id')
    parser.add_argument('--config-root', type=Path, help='Explicit configuration-file root; application loader only')
    parser.add_argument('--ui-base',default='http://127.0.0.1:13030')
    parser.add_argument('--receipt',type=Path,default=Path('/tmp/limitvis-local-smoke.json'))
    args=parser.parse_args()
    if not (args.execute or args.preflight):
        print(json.dumps(plan(),ensure_ascii=False,indent=2))
        return
    try:
        execute(args)
    except Exception as exc:
        # Registry/config exceptions may contain endpoint credentials. Only the
        # exception class leaves this boundary; inspect saved safe receipts next.
        if not args.preflight:
            print(json.dumps(dict(status='stopped',error_type=type(exc).__name__,
                code=str(exc) if isinstance(exc,SmokeStop) else 'inspect_safe_receipt_or_preflight'),ensure_ascii=False),file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
