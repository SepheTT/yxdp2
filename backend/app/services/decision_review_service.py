"""Explicit review progress on an existing child run; invalidated by new result/edits."""
from app.core.database import fetch_one, execute, dumps_json, loads_json, utc_now_iso
from app.services.skill_result_view_service import batch_rows, ResultViewError
from app.services.decision_result_presentation import review_fingerprint, review_state
from app.services.author_result_edits import run_edits


def mark_review(conn, parent_run_id, item_index, *, user_id, role, stage, result_hash):
    if stage not in ('opened', 'complete'):
        raise ResultViewError('review_stage_invalid', 422)
    parent = fetch_one(conn, 'SELECT user_id FROM general_runs WHERE run_id=%s', (parent_run_id,))
    if role == 'viewer' or (role != 'admin' and (parent or {}).get('user_id') != user_id):
        raise ResultViewError('access_denied', 403)
    rows, _ = batch_rows(conn, parent_run_id, user_id=user_id, role=role)
    row = next((r for r in rows if r['item_index'] == item_index), None)
    if not row or not row.get('decision'):
        raise ResultViewError('review_result_unavailable', 409)
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (row['child_run_id'],))
    revision = max((int(e['revision']) for e in run_edits(conn, child['run_id'])), default=0)
    digest = review_fingerprint(child, revision)
    if result_hash != digest:
        raise ResultViewError('review_result_changed', 409)
    options = loads_json(child.get('options_json'), {}) or {}
    progress = options.get('_decision_review') or {}
    if progress.get('result_hash') != digest:
        progress = dict(result_hash=digest, opened_by={})
    if stage == 'opened':
        progress.setdefault('opened_by', {})[user_id] = utc_now_iso()
    elif user_id not in progress.get('opened_by', {}):
        raise ResultViewError('review_open_required', 409)
    else:
        progress.update(completed_by=user_id, completed_at=utc_now_iso())
    options['_decision_review'] = progress
    execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), child['run_id']))
    conn.commit()
    return review_state(dict(child, options_json=dumps_json(options)), revision)
