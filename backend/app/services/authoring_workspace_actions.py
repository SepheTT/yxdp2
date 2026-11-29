"""Reserve, execute and publish actions declared by workspace adapters."""
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

from app.services import authoring_form_service as forms
from app.services import authoring_workspace_service as workspace
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.skill_reference_scope_service import digest


def _identify(conn, row, ws, *, user_id, is_admin):
    from app.services.authoring_form_describe_service import draft_form_from_text

    form = forms.parse_form(row['form_json'])
    suggestion = draft_form_from_text(conn, text=form.authoring_entry.original_text, user_id=user_id,
                                      workspace=True)
    for key, adapter in ADAPTERS.items():
        candidate = adapter.identify(form, suggestion)
        if candidate is not None:
            adapter.check_entry(is_admin=is_admin)
            form, fields = candidate
            ws.update(fields, adapter_key=key)
            return form, None
    ws['identification'] = dict(question=(suggestion.get('task_intent') or {}).get('clarification_question')
        or '请说清要处理一份什么材料，以及希望得到什么结果。')
    return None, None


def _action_available(ws, adapter, action):
    if adapter is None:
        return ws['adapter_key'] is None and action == 'identify'
    return action in getattr(adapter, 'ACTIONS', ())


def execute_action(conn, *, root_id, action, request_id, expected_workspace_revision, base, payload,
                   user_id, is_admin):
    workspace.require_workspace_writes()
    row, ws, adapter = workspace._owned(conn, root_id, user_id, lock=True)
    request_hash = digest([action, expected_workspace_revision, base, payload])
    receipts = ws.setdefault('action_receipts', {})
    previous = receipts.get(request_id)
    if previous and request_hash != previous['request_hash']:
        raise forms.AuthoringFormError('workspace_request_conflict', 409)
    if previous and previous.get('complete'):
        result = None
        if ws['workspace_revision'] == previous['revision'] and adapter and hasattr(adapter, 'replay_action'):
            result = adapter.replay_action(conn, row, ws, action, payload, user_id=user_id, is_admin=is_admin)
        return dict(draft=forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin), result=result)
    workspace._expect(ws, expected_workspace_revision)
    if not _action_available(ws, adapter, action) or (adapter is None and (base is not None or payload)):
        raise forms.AuthoringFormError('workspace_action_unavailable', 409)
    if base and (ws['current'] or base) != base:
        raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    now = datetime.now(timezone.utc)
    if previous and datetime.fromisoformat(previous['expires_at']) > now:
        raise forms.AuthoringFormError('workspace_action_pending', 409)
    token = str(uuid4())
    reservation = dict(request_hash=request_hash, token=token, expires_at=(now + timedelta(minutes=10)).isoformat())
    receipts[request_id] = reservation
    workspace._write(conn, row, ws)
    conn.commit()
    try:
        if adapter:
            form, result = adapter.perform_action(conn, row, ws, action, payload, base=base,
                request_id=request_id, user_id=user_id, is_admin=is_admin)
        else:
            form, result = _identify(conn, row, ws, user_id=user_id, is_admin=is_admin)
        live, saved, _ = workspace._owned(conn, root_id, user_id, lock=True)
        workspace._expect(saved, expected_workspace_revision)
        if saved['action_receipts'].get(request_id) != reservation or live['form_json'] != row['form_json']:
            raise forms.AuthoringFormError('workspace_action_changed', 409)
        validate = getattr(adapter, 'validate_action', None)
        if validate:
            validate(conn, ws, user_id=user_id, is_admin=is_admin)
        revision = expected_workspace_revision + 1
        ws['action_receipts'] = saved['action_receipts']
        ws['action_receipts'][request_id] = dict(request_hash=request_hash, complete=True, revision=revision)
        ws.update(workspace_revision=revision, active_attempt_key=None)
        if len(json.dumps(ws, ensure_ascii=False).encode()) > 16 * 1024 * 1024:
            raise forms.AuthoringFormError('workspace_capacity_exceeded', 422)
        if form is not None:
            forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
        workspace._write(conn, live, ws, form=form)
        conn.commit()
    except Exception:
        conn.rollback()
        live, saved, _ = workspace._owned(conn, root_id, user_id, lock=True)
        if saved.get('action_receipts', {}).get(request_id) == reservation:
            saved['action_receipts'].pop(request_id)
            workspace._write(conn, live, saved)
        conn.commit()
        raise
    return dict(draft=forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin), result=result)
