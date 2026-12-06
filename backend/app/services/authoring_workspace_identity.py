"""Resolve server-owned version provenance for editor, preview and review surfaces."""
from urllib.parse import urlencode

from app.core.database import fetch_one, loads_json
from app.services.skill_reference_scope_service import meta


def version_root(conn, version, *, lock=False, allow_legacy_read=False):
    source = meta(version).get('form_source') or {}
    root_id = source.get('workspace_root_id')
    if not root_id:
        return None
    root = fetch_one(conn, '''SELECT root.form_draft_id,root.owner_user_id,root.state,root.assist_json,root.form_json
        FROM authoring_form_drafts root JOIN authoring_form_drafts source
          ON source.assist_json->'workspace_source'->>'root_id'=root.form_draft_id::text
         AND source.owner_user_id=root.owner_user_id
        WHERE root.form_draft_id=%s AND source.form_draft_id=%s''' + (' FOR UPDATE OF root' if lock else ''),
        (root_id, source.get('form_draft_id')))
    if not root:
        return {}
    ws = (root.get('assist_json') or {}).get('workspace') or {}
    if ws.get('root_id') != root_id:
        return {}
    attempts = [attempt for attempt in ws.get('attempts', {}).values()
        if attempt.get('skill_id') == version['skill_id'] and attempt.get('version_id') == version['skill_version_id']
        and attempt.get('source_draft_id') == source['form_draft_id']]
    if not attempts:
        return {}
    from app.services.authoring_form_service import AuthoringFormError
    from app.services.authoring_workspace_service import _resolve_attempt_source
    try:
        _, _, legacy = _resolve_attempt_source(conn, ws, attempts[0], user_id=root['owner_user_id'],
                                              is_admin=False, allow_legacy_read=allow_legacy_read)
    except (AuthoringFormError, KeyError, TypeError, ValueError):
        return {}
    return dict(root, workspace=ws, attempts=attempts, **({'legacy_source': True} if legacy else {}))


def editor(conn, version, *, user_id, explicit):
    root = version_root(conn, version, allow_legacy_read=True)
    if root is None:
        return None
    if not root or root['owner_user_id'] != user_id or root['state'] == 'archived':
        return dict(editor_kind='none', editor_url=None, blocked_reason='not_owner')
    params = {'draft_id': root['form_draft_id']}
    if explicit:
        params['version_id'] = version['skill_version_id']
    return dict(editor_kind='form', editor_url='/skill-studio/create?' + urlencode(params), blocked_reason=None)


def allowed_review(conn, version, run_id=None, *, lock=False, review_digest=None):
    root = version_root(conn, version, lock=lock)
    if root is None:
        return True, run_id
    if not root or root['state'] == 'archived':
        return False, run_id
    ws = root['workspace']
    target = ws.get('review_target') or {}
    run_id = run_id or target.get('run_id')
    if (ws.get('skill_id') != version['skill_id'] or target.get('version_id') != version['skill_version_id']
            or (ws.get('current') or {}).get('version_id') != version['skill_version_id']
            or target.get('run_id') != run_id or not run_id):
        return False, run_id
    if not any(attempt['run_id'] == run_id and attempt.get('execution_scope') != 'partial'
               for attempt in root['attempts']):
        return False, run_id
    run = fetch_one(conn, '''SELECT user_id,skill_id,skill_version_id,run_purpose,parent_run_id,external_run_id
        FROM general_runs WHERE run_id=%s''', (run_id,))
    allowed = (run and run['user_id'] == root['owner_user_id'] and run['skill_id'] == version['skill_id']
        and run['skill_version_id'] == version['skill_version_id'] and run['run_purpose'] == 'studio_eval'
        and not run['parent_run_id'] and not run['external_run_id'])
    if not allowed:
        return False, run_id
    effective, _ = _review_state(conn, root)
    return bool(effective and effective.get('status') != 'needs_update' and (
        not lock or review_digest and target.get('review_digest') == review_digest)), run_id


def _review_state(conn, root):
    from app.services.authoring_workspace_service import _project_workspace
    from app.services.workspace_workflow_material import read_once

    actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (root['owner_user_id'],)) or {}
    with read_once():
        return _project_workspace(conn, root, user_id=root['owner_user_id'],
                                  is_admin=actor.get('role') == 'admin', advance=False, review_only=True)


def review_adapter(conn, version):
    root = version_root(conn, version)
    if not root:
        return None
    from app.services.authoring_workspace_adapters import ADAPTERS

    adapter = ADAPTERS.get(root['workspace']['adapter_key'])
    return adapter if getattr(adapter, 'REVIEW_ON_PUBLISH', False) else None


def review_readiness(conn, version):
    root = version_root(conn, version, allow_legacy_read=True)
    if not root:
        return None
    from app.services.authoring_review_loop import LEGACY_RECEIPT

    ws = root['workspace']
    submitted = ws.get('review_target') or {}
    current_receipt = (root['state'] != 'archived'
                       and submitted.get('version_id') == version['skill_version_id']
                       and (ws.get('current') or {}).get('version_id') == version['skill_version_id'])
    legacy = 'review_digest' not in submitted
    if root.get('legacy_source'):
        run_id = submitted.get('run_id')
        if current_receipt and legacy and any(attempt['run_id'] == run_id for attempt in root['attempts']):
            return dict(run_id=run_id, ready=False, message=LEGACY_RECEIPT, legacy_notice=LEGACY_RECEIPT,
                        review_items=[])
        return None
    if not current_receipt:
        return dict(run_id=None, ready=False, message='请作者选择本版本的一次完整试跑提交核对。')
    target, _ = _review_state(conn, root)
    run_id = submitted['run_id']
    row = fetch_one(conn, 'SELECT ended_at FROM general_runs WHERE run_id=%s', (run_id,))
    ready = bool(target and target.get('status') != 'needs_update')
    message = ('作者已提交本版本的核对清单。' if ready else (target or {}).get('message')
               or (LEGACY_RECEIPT if legacy else '交审待更新。请作者选择一次完整试跑重新提交。'))
    return dict(run_id=run_id, ready=ready, trial_ended_at=(row or {}).get('ended_at'),
                limits=submitted.get('limits', []), message=message, review_items=(target or {}).get('review_items', []),
                **({'review_digest': submitted['review_digest']} if ready else {}),
                **({'legacy_notice': LEGACY_RECEIPT} if legacy else {}))


def preview_attempt(conn, row, *, include_adapter=False):
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    if not snapshot.get('_workspace_root_id'):
        return None
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (row['skill_id'], row['skill_version_id']))
    if not version:
        return False
    root = version_root(conn, version, allow_legacy_read=True)
    if not root:
        return False
    attempt = next((a for a in root['attempts'] if a['run_id'] == row['run_id']), None)
    current = (root['workspace'].get('current') or {}).get('run_id') == row['run_id']
    result = dict(current=current, purpose=attempt['purpose']) if attempt else {}
    if attempt and root.get('legacy_source'):
        result['legacy_source'] = True
    if include_adapter:
        result['adapter_key'] = root['workspace']['adapter_key']
    return result


def validate_trial_material_read(conn, run, *, user_id, is_admin):
    """Recheck private adapter material in addition to the common file ACL."""
    from app.services.authoring_workspace_adapters import ADAPTERS

    attempt = preview_attempt(conn, run, include_adapter=True)
    if attempt is False:
        raise ValueError('workspace_trial_not_found')
    adapter = ADAPTERS.get(attempt.get('adapter_key')) if attempt else None
    if validate := getattr(adapter, 'validate_material_read', None):
        validate(conn, run, user_id=user_id, is_admin=is_admin)
