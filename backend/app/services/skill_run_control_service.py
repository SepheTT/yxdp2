"""Detail-page controls, reusing runtime ACL and creation paths."""
from copy import deepcopy

from fastapi import HTTPException
from app.core.config import get_settings
from app.core.database import fetch_one, loads_json
from app.services import skill_run_router_service as runs
from app.services.object_access_policy import check_object_read_access
from app.services.general_workflow_v2_executors import NodeFailure

TERMINAL = {'success', 'succeeded', 'done', 'failed', 'error', 'cancelled', 'blocked', 'partial_failed'}


def read_run(conn, run_id, *, user_id, role, department=None, is_department_head=False):
    base = runs._load_skill_run_base_row(conn, run_id) or runs._pinned_chat_read_base(conn, run_id) or runs._scheduled_read_base(conn, run_id) or runs._batch_trial_base(conn, run_id)
    if not base:
        raise runs.SkillRunRouteError(404, '运行不存在。')
    scope = base['runner_scope']
    if scope == 'general':
        runs._ensure_general_engine_enabled()
        error = check_object_read_access(conn, table_name='general_runs', id_column='run_id',
            id_value=run_id, user_id=user_id, role=role, owner_column='user_id')
        if error:
            raise runs.SkillRunRouteError(404 if error == 'not_found' else 403, '没有权限查看这次运行。')
        row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    else:
        row = runs._ensure_case_skill_run_access(conn, run_id, user_id=user_id, role=role,
            department=department, is_department_head=is_department_head, base_row=base)
    return scope, row


def prepare_rerun(conn, scope, row, *, user_id, role):
    """Validate frozen inputs before insertion; never fall back to latest version."""
    if row.get('external_run_id') or row.get('runtime_origin') == 'external_facade':
        raise ValueError('外部 API 调用不能从内部详情重跑，请返回外部 API 调用历史处理。')
    if scope == 'case':
        from app.services.review_service import _build_retry_review_payload
        from app.services.launch_input_validator import validate_retry_launch_input_files
        payload, _, _, snapshots = _build_retry_review_payload(conn, row['run_id'], user_id=user_id)
        case = fetch_one(conn, 'SELECT case_version, case_status FROM review_cases WHERE case_id=%s', (row['case_id'],))
        if not case or case.get('case_status') != 'active' or row.get('case_snapshot_version') != case.get('case_version'):
            raise ValueError('原病例版本已变化，无法按原输入重跑。')
        for snapshot in snapshots:
            version = fetch_one(conn, 'SELECT is_published FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                (snapshot['skill_id'], snapshot['skill_version_id']))
            if not version or not version['is_published']:
                raise ValueError('原能力版本已下线，无法重跑。')
        validate_retry_launch_input_files(conn, row['run_id'])
        return payload

    from app.services.skill_run_service import resolve_public_run_target
    from app.services.general_task_service import _resolve_runtime_files
    version_id = row.get('skill_version_id')
    inputs = loads_json(row.get('inputs_json'), None)
    if not version_id or not isinstance(inputs, dict) or 'input_text' not in inputs:
        raise ValueError('这次运行没有完整的输入快照，请从能力页重新填写输入。')
    if row.get('run_purpose') == 'pinned_skill_chat':
        raise ValueError('这次运行依赖原对话上下文，请返回对话重新运行。')
    target = resolve_public_run_target(conn, row['skill_id'], user_id=user_id, is_admin=role == 'admin', version_id=version_id)
    if not target['can_run']:
        raise ValueError('原能力版本已下线，或当前账号没有运行权限，请到能力页核查。')
    options = deepcopy(inputs.get('options') or {})
    # These belong to one execution, not the caller's input. Creation freezes
    # fresh packet/limits/ledger identities through the existing runtime.
    for key in ('_packet_execution', '_object_scope', '_packet_parent_started_at', '_packet_run_input_hash',
                '_runtime_input_pool', '_workflow_runtime_limits'):
        options.pop(key, None)
    general_input = deepcopy(inputs.get('general_input') or options.get('_workflow_inputs') or {})
    table = inputs.get('_table_review')
    batch = inputs.get('_batch_check')
    if table or batch:
        marker = table or batch
        general_input = deepcopy(marker['inputs'])
        from app.services.patient_record_publish_service import version_fingerprint
        expected = marker.get('version_fingerprint') if table else marker.get('wrapper_content_hash')
        if not expected or version_fingerprint(target['version']) != expected:
            raise ValueError('原流程版本已变化，无法按原版本重跑。')
        if table:
            from app.services.table_review_service import digest, read_material
            from app.services.user_table_review import read_material as read_user_material
            material = (read_user_material(conn, general_input, user_id) if table['kind'] == 'user_table_review/v1'
                        else read_material(conn, general_input, user_id, table))
            if digest(material) != table['material_hash']:
                raise ValueError('原表格内容已变化，无法按原输入重跑。')
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {})
    if snapshot.get('encounter_trial_content_hash'):
        from app.services.patient_record_publish_service import version_fingerprint
        if version_fingerprint(target['version']) != snapshot['encounter_trial_content_hash']:
            raise ValueError('原能力版本内容已变化，无法重跑。')
    files = list(inputs.get('input_files') or [])
    supplements = deepcopy(inputs.get('supplementary_files') or [])
    _resolve_runtime_files(conn, files + [f['file_id'] for f in supplements], user_id, is_admin=role == 'admin')
    return dict(skill_id=row['skill_id'], input_text=inputs['input_text'], input_files=files,
                general_input=general_input, supplementary_files=supplements, options=options)


def controls(conn, run_id, **actor):
    scope, row = read_run(conn, run_id, **actor)
    owner = row.get('owner_user_id') or row.get('user_id')
    permitted = actor['role'] in ('member', 'admin') and (actor['role'] == 'admin' or owner == actor['user_id'])
    terminal = row['status'] in TERMINAL
    reason = None if permitted else ('只读账号不能停止或重跑。' if actor['role'] == 'viewer' else '只有发起人或管理员可以停止或重跑。')
    rerun_reason = reason
    if permitted and terminal:
        if not get_settings().skill_runs_create_accept:
            rerun_reason = '运行入口维护中，请稍后重跑。'
        else:
            try:
                prepare_rerun(conn, scope, row, user_id=actor['user_id'], role=actor['role'])
            except (ValueError, HTTPException, NodeFailure) as exc:
                rerun_reason = unavailable_reason(exc)
    inputs = loads_json(row.get('inputs_json'), {}) or {}
    options = loads_json(row.get('options_json'), {}) or inputs.get('options') or {}
    session_id = options.get('chat_session_id')
    if session_id and not fetch_one(conn, 'SELECT session_id FROM chat_sessions WHERE session_id=%s AND user_id=%s', (session_id, actor['user_id'])):
        session_id = None
    return dict(chat_session_id=session_id, status=row['status'], can_stop=permitted and not terminal,
                stop_requested=bool(row.get('cancel_requested_at')),
                can_rerun=permitted and terminal and not rerun_reason,
                stop_reason=reason, rerun_reason=rerun_reason)


def unavailable_reason(exc):
    text = str(getattr(exc, 'detail', exc))
    if any(word in text for word in ('file', 'FILE', '附件')):
        return '原输入文件已删除、无法读取或没有访问权限，不能重跑。'
    if 'retry_inherit_snapshot_disabled' in text:
        return '平台尚未启用按原快照重跑，请联系管理员。'
    if 'snapshot' in text:
        return '原运行快照不可用，无法按原版本和输入重跑。'
    if 'encounter' in text.lower() or 'RECORD' in text:
        return '原病历版本已不可用或没有访问权限，不能重跑。'
    if any('\u4e00' <= char <= '\u9fff' for char in text):
        return text
    return '原版本或输入已不可用，请从能力页核查后重新运行。'


async def rerun(conn, run_id, **actor):
    scope, row = read_run(conn, run_id, **actor)
    owner = row.get('owner_user_id') or row.get('user_id')
    if actor['role'] not in ('member', 'admin') or (actor['role'] != 'admin' and owner != actor['user_id']):
        raise runs.SkillRunRouteError(403, '只有发起人或管理员可以重跑。')
    if row['status'] not in TERMINAL:
        raise runs.SkillRunRouteError(409, '请等本次运行结束后再重跑。')
    try:
        prepare = prepare_rerun(conn, scope, row, user_id=actor['user_id'], role=actor['role'])
        if scope == 'case':
            return await runs.retry_case_skill_run(conn, run_id, reason='manual_rerun', user_id=actor['user_id'], role=actor['role'])
        from app.services.general_task_service import create_general_task
        result = create_general_task(conn, prepare, user_id=actor['user_id'], is_admin=actor['role'] == 'admin',
                                     skill_version_id=row['skill_version_id'])
        return {**result, 'runner_scope': 'general'}
    except (ValueError, HTTPException, NodeFailure) as exc:
        raise runs.SkillRunRouteError(409, unavailable_reason(exc)) from exc
