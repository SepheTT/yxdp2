"""Human edits over an author result. The organized result is never rewritten.

An edit names one part (结论 / one field / one section), carries the value the
editor saw, and is bound to the exact result it edits. When the result itself
changes later, older edits are reported as not carried over instead of being
silently applied to different content.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.schemas.author_shape import AuthorShape, PENDING

MAX_TEXT = 4000


class EditError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def result_hash(author_result) -> str:
    return hashlib.sha256(json.dumps(author_result, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()


def _current(result, path):
    part, _, key = path.partition('.')
    if part == 'conclusion':
        return result.get('conclusion')
    return (result.get(part) or {}).get(key)


def _validated(shape: AuthorShape, path, value):
    part, _, key = path.partition('.')
    if part == 'conclusion' and not key and shape.conclusion:
        if value not in list(shape.conclusion.options) + [PENDING]:
            raise EditError('result_edit_value_invalid')
        return value
    if part == 'values':
        field = next((f for f in shape.fields if f.key == key), None)
        if field is None:
            raise EditError('result_edit_path_invalid')
        if field.type == 'choice':
            picked = value if isinstance(value, list) else [value]
            if (not field.multi and len(picked) != 1) or any(v not in field.options for v in picked):
                raise EditError('result_edit_value_invalid')
            return picked if field.multi else picked[0]
    elif part == 'sections':
        if not any(s.key == key for s in shape.sections):
            raise EditError('result_edit_path_invalid')
    else:
        raise EditError('result_edit_path_invalid')
    if not isinstance(value, str) or len(value) > MAX_TEXT or '\x00' in value:
        raise EditError('result_edit_value_invalid')
    return value.strip()


def effective(author_result, edits) -> dict:
    """The result as people see it: latest edit per part on top of the organized values."""
    view = json.loads(json.dumps(author_result or {}, ensure_ascii=False))
    view['edits'], view['stale_edits'] = {}, []
    view['revision'] = max([int(e['revision']) for e in edits], default=0)
    digest = result_hash(author_result)
    for edit in sorted(edits, key=lambda e: int(e['revision'])):
        if edit['result_hash'] != digest:
            view['stale_edits'].append(edit['path'])
            continue
        after = loads_json(edit['after_json'], None)
        part, _, key = edit['path'].partition('.')
        if part == 'conclusion':
            view['conclusion'] = None if after == PENDING else after
        else:
            view.setdefault(part, {})[key] = after
        first = view['edits'].get(edit['path'])
        view['edits'][edit['path']] = dict(user_id=edit['user_id'], at=edit['created_at'], reason=edit.get('reason'),
            original=first['original'] if first else loads_json(edit['before_json'], None))
    if 'conclusion' in view['edits']:
        view['state'] = 'manual_required' if view.get('conclusion') is None else 'done'
    view['stale_edits'] = sorted(set(view['stale_edits']))
    return view


def run_edits(conn, run_id) -> list[dict]:
    return fetch_all(conn, 'SELECT * FROM result_edits WHERE run_id=%s ORDER BY revision', (run_id,))


def author_result_editable(run, *, user_id, role, managed=False):
    return not managed and (role == 'admin' or run['user_id'] == user_id)


def record_edit(conn, *, run_id, user_id, role, path, value, reason=None, expected_revision, request_id):
    """Write one edit; only the runner or an admin may edit, and only the latest revision."""
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
        raise EditError('result_edit_request_invalid')
    if reason is not None and (not isinstance(reason, str) or len(reason) > 500):
        raise EditError('result_edit_reason_invalid')
    run = fetch_one(conn, '''SELECT r.run_id, r.user_id, r.author_result_json, r.skill_version_snapshot_json, r.options_json,
        NULLIF(v.authoring_meta_json,'')::jsonb->'form_source'->'workspace_material' AS current_material_declaration
        FROM general_runs r LEFT JOIN skill_versions v USING (skill_id,skill_version_id)
        WHERE r.run_id=%s FOR UPDATE OF r''', (run_id,))
    if not run:
        raise EditError('result_not_found', 404)
    if not author_result_editable(run, user_id=user_id, role=role):
        raise EditError('result_edit_forbidden', 403)
    from fastapi import HTTPException
    from app.services.workspace_material_binding import KEY, STEP_KEY, result_readback

    options = loads_json(run.get('options_json'), {}) or {}
    if STEP_KEY in options or (options.get(KEY) or {}).get('workflow_hashes'):
        raise EditError('result_not_editable', 409)

    try:
        readback = result_readback(conn, run, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError) as exc:
        raise EditError('result_not_editable', 409) from exc
    if not author_result_editable(run, user_id=user_id, role=role, managed=readback is not None):
        raise EditError('result_not_editable', 409)
    result = loads_json(run.get('author_result_json'), None)
    if not isinstance(result, dict) or not result.get('shape'):
        raise EditError('result_not_editable', 409)
    shape = AuthorShape.model_validate(result['shape'])
    clean = _validated(shape, path, value)
    note = (reason or '').strip() or None
    # Checked under the run lock, so a concurrent twin has either committed or not started. A replay is
    # the same request only when it is the same change by the same person to the same result.
    prior = fetch_one(conn, '''SELECT run_id, path, after_json, reason, user_id, result_hash, revision
        FROM result_edits WHERE request_id=%s''', (request_id,))
    if prior:
        same = (prior['run_id'], prior['path'], prior['user_id'], prior['reason'], prior['result_hash']) == (
            run_id, path, user_id, note, result_hash(result)) and loads_json(prior['after_json'], None) == clean
        if not same:
            raise EditError('result_edit_request_invalid')
        return prior['revision']
    edits = run_edits(conn, run_id)
    current = effective(result, edits)
    revision = current['revision']
    if expected_revision != revision:
        raise EditError('result_edit_conflict', 409)
    before = _current(current, path)
    # A conclusion is "before" as people saw it: while the platform state is not done that is 待人工判断,
    # so confirming the arranged value is a real decision, not a no-op.
    if path == 'conclusion' and (before is None or current.get('state') != 'done'):
        before = PENDING
    if before == clean:
        return revision
    execute(conn, '''INSERT INTO result_edits(edit_id, run_id, path, before_json, after_json, reason, result_hash,
        revision, user_id, request_id, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (str(uuid.uuid4()), run_id, path, dumps_json(before), dumps_json(clean), note,
         result_hash(result), revision + 1, user_id, request_id, utc_now_iso()))
    return revision + 1
