"""Exact patient-record routing. Never creates providers or changes the default."""
import os
from app.core.database import fetch_all, fetch_one, get_conn
from app.core.config import get_settings
from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed

MODEL = 'qwen3.8-27b'
COMPARISON_MODEL = 'deepseek-v4-flash'
COMPARISON_ENV = 'PATIENT_RECORD_QA_COMPARISON_MODEL'
IDENTITY_TASK = 'patient_record_identity_v1'
BOUNDARY_TASK = 'patient_record_boundary_v1'
TYPE_TASK = 'patient_record_type_v1'
FACT_MAP_TASK = 'patient_record_fact_table_map_v1'
FACT_EXTRACT_TASK = 'patient_record_fact_extract_v1'
FACT_GROUPS = (
    ('patient_record_fact_clinical_v1', ('diagnosis','procedure','exam_report')),
    ('patient_record_fact_observations_v1', ('medication_order','lab_result','vital_sign')),
    ('patient_record_fact_admin_v1', ('basic_info','billing')),
)
QA_TASKS = tuple('patient_record_qa_'+step+'_v1' for step in ('expand','select','extract','compose','followup','verify'))
SKILL_RUN_TASK = 'patient_record_skill_run'
TASKS = QA_TASKS + (IDENTITY_TASK, BOUNDARY_TASK, TYPE_TASK, FACT_MAP_TASK, FACT_EXTRACT_TASK, SKILL_RUN_TASK) + tuple(task for task, _ in FACT_GROUPS)


def qa_model_choice():
    value = os.getenv(COMPARISON_ENV)
    if value is None or value == '':
        return {'model_name': MODEL, 'comparison': False}
    if value != COMPARISON_MODEL:
        raise ValueError('PATIENT_RECORD_QA_COMPARISON_MODEL_INVALID')
    return {'model_name': COMPARISON_MODEL, 'comparison': True}


def _comparison_target(conn, task):
    from app.services.llm_registry_service import _capability_json, _resolved_from_row, get_config_version
    # An exact name, enabled on both sides. No task route is read or updated.
    rows = fetch_all(conn, """SELECT p.*,m.model_id,m.model_name,m.model_alias,m.capabilities
        FROM llm_model_registry m JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE m.model_name=%s AND m.status='enabled' AND p.status='enabled'""", (COMPARISON_MODEL,))
    rows = [row for row in rows if row['model_name'] == COMPARISON_MODEL and 'chat' in _capability_json(row['capabilities'])]
    if not rows:
        raise ValueError('PATIENT_RECORD_QA_COMPARISON_MODEL_NOT_REGISTERED')
    if len(rows) != 1:
        raise ValueError('PATIENT_RECORD_QA_COMPARISON_MODEL_AMBIGUOUS')
    row = rows[0]
    assert_model_allowed(row['model_name'], row.get('model_alias'), where='patient_record_qa_comparison')
    assert_api_base_allowed(row['api_base'], where='patient_record_qa_comparison')
    return _resolved_from_row(row, task_name=task, capability='chat', config_version=get_config_version(conn))


def ensure_patient_record_task_routes(conn):
    from app.services.llm_registry_service import seed_task_route_if_missing, _capability_json
    routes = {task: fetch_one(conn,'''SELECT r.model_id,r.capability,m.model_name,m.model_alias,p.api_base
        FROM llm_task_routing r LEFT JOIN llm_model_registry m ON m.model_id=r.model_id
        LEFT JOIN llm_provider p ON p.provider_id=m.provider_id WHERE r.task_name=%s''',(task,))
              for task in TASKS}
    for route in routes.values():
        if route:
            assert_model_allowed(route.get('model_name'),route.get('model_alias'),where='patient_record_existing_route')
            assert_api_base_allowed(route.get('api_base'),where='patient_record_existing_route')
    missing = [task for task, route in routes.items() if route is None]
    if not missing:
        return routes[TASKS[0]]['model_id']
    rows = fetch_all(conn, """SELECT m.model_id,m.model_name,m.model_alias,m.capabilities,p.api_base
        FROM llm_model_registry m JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE m.model_name=%s AND m.status='enabled' AND p.status='enabled' ORDER BY m.model_id""", (MODEL,))
    rows = [r for r in rows if 'chat' in _capability_json(r['capabilities'])]
    if not rows:
        raise ValueError('PATIENT_RECORD_QWEN_NOT_REGISTERED')
    # Multiple providers require an existing unambiguous explicit choice.
    selected = {r['model_id'] for r in routes.values() if r and r['model_id'] in {v['model_id'] for v in rows}}
    if len(rows)>1 and len(selected)!=1:
        raise ValueError('PATIENT_RECORD_QWEN_AMBIGUOUS')
    target = next((r for r in rows if r['model_id'] in selected),rows[0])
    assert_model_allowed(target['model_name'],target['model_alias'],where='patient_record_route')
    assert_api_base_allowed(target['api_base'],where='patient_record_route')
    for task in missing:
        seed_task_route_if_missing(conn, task_name=task, model_id=target['model_id'], capability='chat',
                                   description='病历专用：qwen3.8-27b，关闭 thinking，禁止回退')
    return target['model_id']


def resolve_model(conn, task):
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route
    if task not in TASKS:
        raise ValueError('PATIENT_RECORD_TASK_UNKNOWN')
    if task == SKILL_RUN_TASK:
        return resolve_skill_run_model(conn)
    if task in QA_TASKS and qa_model_choice()['comparison']:
        target = _comparison_target(conn, task)
        assert_model_allowed(target.model_name, where='patient_record_qa_comparison')
        assert_api_base_allowed(target.api_base, where='patient_record_qa_comparison')
        if target.model_name != COMPARISON_MODEL:
            raise ValueError('PATIENT_RECORD_MODEL_MISMATCH')
        return target
    # Runtime also provisions, for dedicated workers/CLI and installations without API startup.
    ensure_patient_record_task_routes(conn)
    target=resolve_provider_for_exact_task_route(conn,task_name=task,capability='chat')
    assert_model_allowed(target.model_name,where='patient_record_model')
    assert_api_base_allowed(target.api_base,where='patient_record_model')
    if target.model_name != MODEL:
        raise ValueError('PATIENT_RECORD_MODEL_MISMATCH')
    return target


def resolve_skill_run_model(conn):
    """Read only: startup seeds this route; a launch/call must never repair it."""
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route
    rows = fetch_all(conn, '''SELECT r.model_id FROM llm_task_routing r
        JOIN llm_model_registry m ON m.model_id=r.model_id
        JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE r.task_name=%s AND r.capability='chat'
        AND m.status='enabled' AND p.status='enabled' ''', (SKILL_RUN_TASK,))
    if not rows:
        raise ValueError('PATIENT_RECORD_SKILL_ROUTE_MISSING')
    if len(rows) != 1:
        raise ValueError('PATIENT_RECORD_SKILL_ROUTE_AMBIGUOUS')
    target = resolve_provider_for_exact_task_route(conn, task_name=SKILL_RUN_TASK, capability='chat')
    assert_model_allowed(target.model_name, where=SKILL_RUN_TASK)
    assert_api_base_allowed(target.api_base, where=SKILL_RUN_TASK)
    if target.model_name != MODEL or target.task_name != SKILL_RUN_TASK or target.capability != 'chat':
        raise ValueError('PATIENT_RECORD_SKILL_MODEL_MISMATCH')
    return target


def skill_run_target(*, run_id, source_context, settings=None):
    """The same exact target for the outer loop, nested QA and all transport retries."""
    from app.llm.registry_runtime import ChatCompletionTarget
    from app.services.patient_record_identity import _authorize_transmission
    from app.services import patient_record_run_context as contexts
    from app.services.patient_record_processing import processing_policy
    settings = settings or get_settings()
    if settings.llm_mock_mode or not settings.llm_enabled:
        raise ValueError('MODEL_MOCK_REJECTED')
    with get_conn() as conn:
        contexts.start_run_context(conn, run_id)
        target = resolve_skill_run_model(conn)
        policy = processing_policy(conn)
    _authorize_transmission(policy, 'model', target.api_base)
    return ChatCompletionTarget(settings=settings, task_name=SKILL_RUN_TASK,
        source_context={**(source_context or {}), 'general_run_id': run_id, 'run_id': run_id},
        model_name=target.model_name, api_base=target.api_base, api_key=target.api_key,
        registry_mode='true', resolved=target, exact_route=True,
        qwen36_thinking_mode='disabled', qwen36_thinking_source='patient_record_required')


def validate_meta(meta, *, task=None):
    from app.services.patient_record_identity import validate_model_meta
    validate_model_meta(meta)
    expected = qa_model_choice()['model_name'] if task in QA_TASKS else MODEL
    if meta.get('llm_mode')!='remote_exact' or meta.get('model_name')!=expected:
        raise ValueError('PATIENT_RECORD_MODEL_MISMATCH')


def call_model(task, context, schema, version_id, policy):
    from app.llm.client import get_llm_client
    from app.services.patient_record_identity import _authorize_transmission
    settings=get_settings()
    if not settings.llm_enabled or settings.llm_mock_mode:
        raise ValueError('MODEL_MOCK_REJECTED')
    with get_conn() as conn:
        target=resolve_model(conn,task)
        conn.commit()
    _authorize_transmission(policy,'model',target.api_base)
    source={'source_kind':'patient_record','source_id':version_id}
    data,meta=get_llm_client().call_structured_exact(task_name=task,context={**context,**source},
        output_model=schema,resolved=target,source_context=source,deterministic=True)
    validate_meta(meta, task=task)
    return schema.model_validate(data).model_dump(), {k:meta.get(k) for k in
        ('llm_mode','model_name','model_id','provider_id','config_version','prompt_hash')}
