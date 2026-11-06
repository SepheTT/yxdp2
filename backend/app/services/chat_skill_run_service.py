"""Host-owned association of formal runs with chat. No executor or copied reports."""
from dataclasses import dataclass
import hashlib
import json
import uuid

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one, dumps_json
from app.schemas.skill_runs import ChatRunOrigin
from app.services.patient_record_run_context import load_user

UI_MESSAGE_TYPES = frozenset({'skill_run_request', 'skill_run_card'})
ACTIVE = ('pending', 'queued', 'running', 'retrying', 'cancelling')


@dataclass(frozen=True)
class VerifiedChatRunOrigin:
    origin: ChatRunOrigin
    user_id: str
    requested_skill_id: str
    requested_version_id: str
    launch_kind: str
    request_hash: str


def chat_skill_launch_supported(conn):
    row = fetch_one(conn, "SELECT to_regclass('chat_skill_run_links') AS relation")
    return bool(row and row.get('relation'))


def validate_chat_origin(conn, origin, *, actor, requested_skill_id, requested_version_id,
                         launch_kind, business_request):
    if origin is None:
        return None
    if not chat_skill_launch_supported(conn):
        raise HTTPException(503, 'chat_skill_launch_unavailable')
    actor = load_user(conn, actor.user_id)
    if actor.role not in ('member', 'admin'):
        raise HTTPException(403, 'chat_skill_run_member_required')
    if not requested_version_id:
        raise HTTPException(422, 'chat_skill_run_version_required')
    if origin.requested_skill_id:
        original = (origin.requested_skill_id, origin.requested_version_id)
        if original != (requested_skill_id, requested_version_id):
            from app.services.platform_batch_wrapper import platform_batch_wrapper_child
            wrapper = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                                (requested_skill_id, requested_version_id))
            if (launch_kind != 'table' or not wrapper
                    or platform_batch_wrapper_child(conn, wrapper) != original):
                raise HTTPException(409, 'chat_skill_run_requested_target_mismatch')
        requested_skill_id, requested_version_id = original
    # The formal owner still validates the actual wrapper, materials and entitlement.
    from app.services.skill_runtime_policy import resolve_runtime_policy, enforce_runtime_policy
    policy = resolve_runtime_policy(conn, requested_skill_id, user_id=actor.user_id,
        is_admin=actor.role == 'admin', purpose='general_task', require_general=True,
        explicit_version_id=requested_version_id, require_published_version=True)
    enforce_runtime_policy(policy)
    if int((policy.get('version') or {}).get('is_published') or 0) != 1:
        raise HTTPException(409, 'chat_skill_run_published_version_required')
    identity = dict(kind=launch_kind, request=business_request, origin=origin.model_dump(exclude_none=True),
                    user_id=actor.user_id, skill_id=requested_skill_id, version_id=requested_version_id)
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    verified = VerifiedChatRunOrigin(origin, actor.user_id, requested_skill_id,
                                    requested_version_id, launch_kind, digest)
    _validate_session(conn, verified, lock=False)
    return verified


def _validate_session(conn, verified, *, lock):
    session = fetch_one(conn, 'SELECT * FROM chat_sessions WHERE session_id=%s AND user_id=%s'
        + (' FOR UPDATE' if lock else ''), (verified.origin.session_id, verified.user_id))
    if session is None:
        raise HTTPException(404, 'chat_session_not_found')
    if (session.get('status') not in ('active', 'idle') or session.get('runtime_lifecycle_state') != 'open'
        or session.get('runtime_kind') != 'pi_v1' or session.get('session_type') not in (None, 'chat')
        or session.get('pinned_skill_id') or session.get('document_context_json')
        or session.get('controlled_publication_contract_json')
        or fetch_one(conn, 'SELECT 1 FROM chat_patient_record_bindings WHERE session_id=%s AND is_bound=true',
                     (verified.origin.session_id,))):
        raise HTTPException(409, 'chat_skill_run_session_unavailable')
    return session


def authorized_detail(conn, run_id, *, current_user):
    # Always consult the formal read owner, including live bound-record ACL.
    from app.services.skill_run_router_service import get_skill_run_detail
    actor = load_user(conn, current_user.user_id)
    return get_skill_run_detail(conn, run_id, user_id=actor.user_id, role=actor.role,
        department=actor.department, is_department_head=actor.is_department_head)


def lock_and_replay_chat_launch(conn, verified):
    if verified is None:
        return None
    _validate_session(conn, verified, lock=True)
    row = fetch_one(conn, 'SELECT * FROM chat_skill_run_links WHERE session_id=%s AND client_request_id=%s',
                    (verified.origin.session_id, verified.origin.client_request_id))
    if row:
        if row['request_hash'] != verified.request_hash:
            raise HTTPException(409, 'chat_skill_run_request_conflict')
        detail = authorized_detail(conn, row['run_id'], current_user=load_user(conn, verified.user_id))
        return dict(run_id=row['run_id'], status=detail['status'], replayed=True)
    if verified.origin.selection_source_turn_id:
        # Reuse the persisted Host receipt validator; client claims never prove a recommendation.
        from app.services.agent_runtime_chat_adapter import _resolve_selection_origin, AgentChatAdapterError
        try:
            source = _resolve_selection_origin(conn, chat_session_id=verified.origin.session_id,
                selection_source_turn_id=verified.origin.selection_source_turn_id,
                skill_id=verified.requested_skill_id, skill_version_id=verified.requested_version_id)
            if source.get('content_source', {}).get('kind') not in (None, 'request', 'user_input', 'current_request'):
                raise HTTPException(409, 'chat_skill_run_source_materials_required')
        except AgentChatAdapterError as exc:
            raise HTTPException(409, exc.code) from exc
    return None


def attach_run_messages(conn, verified, *, run_id):
    if verified is None:
        return
    from app.services.chat_service import append_message
    link_id = str(uuid.uuid4())
    user = append_message(conn, verified.origin.session_id, 'user', verified.origin.user_text,
                          message_type='skill_run_request', commit=False)
    card = append_message(conn, verified.origin.session_id, 'assistant', '技能运行',
        message_type='skill_run_card', commit=False,
        artifact_json=dumps_json(dict(schema='chat_skill_run_card/v1', run_id=run_id, link_id=link_id)))
    execute(conn, '''INSERT INTO chat_skill_run_links(link_id,session_id,client_request_id,request_hash,
        run_id,user_message_id,card_message_id,requested_skill_id,requested_version_id,launch_kind,created_by)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (link_id, verified.origin.session_id, verified.origin.client_request_id, verified.request_hash,
         run_id, user['message_id'], card['message_id'], verified.requested_skill_id,
         verified.requested_version_id, verified.launch_kind, verified.user_id))


def require_no_active_runs(conn, session_id):
    if fetch_one(conn, '''SELECT 1 FROM chat_skill_run_links l JOIN general_runs r ON r.run_id=l.run_id
        WHERE l.session_id=%s AND r.status=ANY(%s) LIMIT 1''', (session_id, list(ACTIVE))):
        raise HTTPException(409, '请先停止本会话任务，再清空或删除会话')


def project_chat_run_card(conn, session_id, run_id, *, current_user):
    session = fetch_one(conn, 'SELECT user_id FROM chat_sessions WHERE session_id=%s', (session_id,))
    if not session or session['user_id'] != current_user.user_id:
        raise HTTPException(404, 'chat_session_not_found')
    link = fetch_one(conn, 'SELECT * FROM chat_skill_run_links WHERE session_id=%s AND run_id=%s',
                     (session_id, run_id))
    if not link:
        raise HTTPException(404, 'chat_skill_run_not_found')
    detail = authorized_detail(conn, run_id, current_user=current_user)
    from app.services.skill_run_card_presentation import present_card
    card = present_card(conn, link, detail, current_user=current_user)
    if detail['status'] in ACTIVE and not any((detail.get('analysis_result') or {}).get(k)
            for k in ('batch_check_summary', 'table_review_summary')):
        from app.services.skill_run_router_service import get_skill_run_progress
        progress = get_skill_run_progress(conn, run_id, after_seq=0, user_id=current_user.user_id,
            role=current_user.role, department=current_user.department,
            is_department_head=current_user.is_department_head)
        label = (progress.get('current_step') or {}).get('label')
        if label:
            card['progress_label'] = label
    return card


def card_lookup(conn, session_id, *, user_id):
    actor = load_user(conn, user_id) if user_id else None
    from app.services.skill_run_router_service import SkillRunRouteError
    from app.services.skill_result_view_service import ResultViewError
    result = {}
    for link in fetch_all(conn, 'SELECT * FROM chat_skill_run_links WHERE session_id=%s', (session_id,)):
        # Fail closed, including deleted or revoked records. No previous report is cached in the message.
        try:
            if actor is None:
                raise HTTPException(403)
            card = project_chat_run_card(conn, session_id, link['run_id'], current_user=actor)
        except (HTTPException, ValueError, SkillRunRouteError, ResultViewError):
            card = dict(schema='chat_skill_run_card/v1', link_id=link['link_id'], run_id=link['run_id'],
                        status='unavailable', title='当前无权查看此运行', counts=None, result_kind='other',
                        issues_preview=[], progress_label='当前无法查看此运行', report_href='',
                        can_cancel=False, can_export=False, can_continue=False)
        result[link['card_message_id']] = card
    return result
