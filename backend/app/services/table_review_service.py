"""Shared access and lifecycle for generic workflow table runs."""

from app.services.general_run_persistence import execute_run_write as execute

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from fastapi import HTTPException
from app.core.database import fetch_all, fetch_one, loads_json, utc_now_iso
from app.services.general_workflow_v2_executors import NodeFailure

logger = logging.getLogger(__name__)

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

# A table parent row holds the whole batch result; an access check reads only these.
ACCESS_COLUMNS = 'user_id, inputs_json, options_json, skill_version_snapshot_json'

def marker_for(conn, run_id, columns='*'):
    row = fetch_one(conn, f'SELECT {columns} FROM general_runs WHERE run_id=%s', (run_id,))
    return row, loads_json((row or {}).get('inputs_json'), {}).get('_table_review')

def authorize(conn, run_id, user_id, *, columns='*'):
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    row, marker = marker_for(conn, run_id, columns)
    if not marker or marker.get('kind') != 'user_table_review/v1':
        raise HTTPException(409, 'TABLE_REVIEW_REQUIRED')
    if row['user_id'] != actor.user_id and actor.role != 'admin':
        raise HTTPException(403, 'TABLE_REVIEW_ACCESS_DENIED')
    return row, marker

def frozen_file_hashes(conn, run_id):
    """Per object, the workbook bytes it was frozen from, as recorded in its cell references."""
    return [set(r['hashes']) | ({r['source_hash']} if r.get('source_hash') else set())
        for r in fetch_all(conn, '''SELECT CASE WHEN i.frozen_input_json::json->'unreadable_cells' IS NOT NULL
        THEN i.frozen_input_json::json->>'file_hash' END AS source_hash, ARRAY(SELECT DISTINCT c.ref->>'file_hash'
        FROM json_each(CASE WHEN json_typeof(i.frozen_input_json::json->'cell_refs') = 'object'
                            THEN i.frozen_input_json::json->'cell_refs' ELSE '{}'::json END) AS c(key, ref)) AS hashes
        FROM workflow_v2_iteration_items i WHERE i.parent_run_id=%s''', (run_id,))]

def cited_sources(conn, run_id):
    """Each document an object's review cited, with the skill version that reviewed it."""
    return fetch_all(conn, '''SELECT DISTINCT s->>'document_id' AS document_id, x.child->>'skill_version_id' AS skill_version_id
        FROM workflow_v2_iteration_items i
        CROSS JOIN LATERAL (SELECT i.result_json::json->'child_run' AS child) x
        CROSS JOIN LATERAL json_array_elements(CASE WHEN json_typeof(x.child->'source_refs') = 'array'
                                                    THEN x.child->'source_refs' ELSE '[]'::json END) s
        WHERE i.parent_run_id=%s''', (run_id,))

def read_access(conn, run_id, user_id, *, projection=False):
    """Saved results use run ACL; original bytes are only required to execute."""
    return _access(conn, run_id, user_id, verify_material=False, projection=projection)


def _require_original_table(conn, marker, *, user_id, role):
    from app.services.table_review_entry_service import file_path

    try:
        return file_path(conn, marker['inputs']['file'], user_id, role == 'admin')
    except (HTTPException, KeyError, TypeError, ValueError, OSError):
        raise HTTPException(403, '主资料不可用') from None


def bound_item_read_error(conn, run, *, user_id, role, projection=False):
    from app.services.workspace_material_binding import LEGACY_KEY

    parent_id = run.get('parent_run_id')
    if not parent_id:
        return None
    options = loads_json(run.get('options_json'), {}) or {}
    binding = options.get(LEGACY_KEY)
    if binding is None:
        return None
    if not isinstance(binding, dict):
        return 'TABLE_REVIEW_ACCESS_DENIED'
    if binding.get('kind') == 'workspace_trial':
        return None
    if binding.get('parent_run_id') != parent_id or not binding.get('item_key'):
        return 'TABLE_REVIEW_ACCESS_DENIED'
    authorized, error = read_access(conn, parent_id, user_id, projection=projection)
    if not authorized or error:
        return error or 'TABLE_REVIEW_ACCESS_DENIED'
    _, marker = marker_for(conn, parent_id, 'inputs_json')
    try:
        _require_original_table(conn, marker, user_id=user_id, role=role)
    except HTTPException:
        return 'TABLE_REVIEW_ACCESS_DENIED'
    return None


def execution_access(conn, run_id, user_id):
    return _access(conn, run_id, user_id, verify_material=True)


def _access(conn, run_id, user_id, *, verify_material, projection=False):
    from app.services.general_workflow_v2_service import DependencyUnavailable
    row, marker = marker_for(conn, run_id, ACCESS_COLUMNS)
    if not marker:
        return False, None
    stage = 'authorize'
    try:
        authorize(conn, run_id, user_id, columns=ACCESS_COLUMNS)
        from app.services import workspace_material_binding as bindings
        if bindings.requires_result_readback(row) and (saved := bindings.saved_row(conn, run_id)):
            # A workspace-bound table batch is read through its current material grant first;
            # the cited sources below are still checked as for every table run.
            stage = 'workspace_material'
            if error := bindings.read_access(conn, saved, user_id=user_id, projection=projection):
                if error == bindings.WORKSPACE_STEP_UNAVAILABLE:
                    return True, error
                raise ValueError('workspace_material_unavailable')
        from app.services.patient_record_run_context import load_user
        actor = load_user(conn, user_id)
        if verify_material:
            stage = 'material'
            from app.services.table_review_entry_service import file_path
            path = Path(file_path(conn, marker['inputs']['file'], user_id, actor.role == 'admin'))
            current = {hashlib.sha256(path.read_bytes()).hexdigest()}
            objects = frozen_file_hashes(conn, run_id)
            if not objects or any(hashes != current for hashes in objects):
                raise ValueError('table_changed')
        stage = 'sources'
        from app.services.general_workflow_v2_service import DbDependencyResolver
        resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=actor.role == 'admin')
        for source in marker.get('sources',[]):
            resolver._readable_document(source['doc_id'])
        for source in cited_sources(conn, run_id):
            # The item's own skill rules are not a KB document; they belong to the version that ran.
            if not source['document_id']:
                raise ValueError('cited_source_invalid')
            if source['document_id'] != f"skill_rule:{source['skill_version_id']}":
                resolver._readable_document(source['document_id'])
    except (HTTPException, ValueError, OSError, NodeFailure, DependencyUnavailable) as exc:
        # The caller only sees a generic denial; keep the real cause diagnosable.
        logger.warning('table review access denied: run=%s stage=%s error=%s:%s', run_id, stage,
                       type(exc).__name__, str(getattr(exc, 'detail', None) or getattr(exc, 'code', None) or exc)[:200])
        return True, 'TABLE_REVIEW_ACCESS_DENIED'
    return True, None


def original_material_notice(conn, marker):
    """Call only after run authorization. Do not resolve an admin's file visibility as existence."""
    from app.core.storage import require_local_path
    from app.core.private_file_sources import PRIVATE_SOURCE_CHANNELS
    row = fetch_one(conn, 'SELECT * FROM files WHERE file_id=%s', (marker.get('inputs', {}).get('file'),))
    try:
        if not row or row.get('lifecycle_status') != 'active' or row.get('source_channel') in PRIVATE_SOURCE_CHANNELS:
            raise ValueError('original_unavailable')
        path = require_local_path(row)
        if not path.is_file() or (row.get('file_sha256') and hashlib.sha256(path.read_bytes()).hexdigest() != row['file_sha256']):
            raise ValueError('original_unavailable')
    except (ValueError, OSError):
        return '原始表格文件已不可用'
    return None

def continue_table(conn, run_id, *, user_id, janitor_claimed=False):
    _, marker = authorize(conn,run_id,user_id)
    from app.services.user_table_review import continue_table as continue_user_table
    return continue_user_table(conn, run_id, user_id=user_id, janitor_claimed=janitor_claimed)

def rerun_failed(conn, run_id, *, user_id):
    authorize(conn, run_id, user_id)
    from app.services.user_table_review import rerun_failed as rerun_user_table_failed
    return rerun_user_table_failed(conn, run_id, user_id=user_id)

def summary(conn, run_id, *, user_id):
    row, marker = authorize(conn, run_id, user_id)
    from app.services.user_table_review import summary as user_summary
    return {**user_summary(conn,run_id,user_id=user_id), 'owner_user_id': row['user_id']}

HEADER_FIELDS = ('item_index', 'item_key', 'group_key', 'row_indices', 'status', 'execution_status',
                 'attempt', 'error_code', 'safe_reason')


def summary_view(full):
    """The page list: one header per object. Reports load per object (summary_item); export keeps the full projection."""
    from app.services.runtime_limit_visibility import safe_list_summary as list_summary
    def header(item):
        result = item.get('result') or {}
        child = item.get('child_run') or {}
        return {**{k: item.get(k) for k in HEADER_FIELDS},
                **{k:item[k] for k in ('retry_available','retry_block_reason','coverage_flags','group_unknown') if k in item},
                **({'runtime_limits_error': item['runtime_limits_error']} if item.get('runtime_limits_error') else {}),
                **({'result_completion': list_summary(item['result_completion'])} if item.get('result_completion') else {}),
                'verdict': result.get('verdict') or (result.get('check_items_report') or {}).get('overall_verdict'),
                'child_run': {k: child.get(k) for k in ('run_id', 'skill_id', 'skill_version_id')} if child else None}
    view = {k: v for k, v in full.items() if k != 'items'}
    if full.get('completion'):
        view['completion'] = {k: v for k, v in full['completion'].items() if k != 'items'}
    view['items'] = [header(i) for i in full['items']]
    return view


def summary_item(conn, run_id, item_index, *, user_id):
    # Bind the displayed item and the review controls to the same saved report.
    if conn is not None:
        authorize(conn, run_id, user_id)
        saved = fetch_one(conn, '''SELECT result_json FROM workflow_v2_iteration_items
            WHERE parent_run_id=%s AND item_index=%s AND profile='user_table_review/v1' FOR SHARE''', (run_id, item_index))
    full = summary(conn, run_id, user_id=user_id)
    found = next((i for i in full['items'] if i['item_index'] == item_index), None)
    if found is None:
        raise HTTPException(404, '对象不存在。')
    result = found.get('result') or {}
    if not (result.get('check_items_report') or result.get('check_runner_report')):
        # Older findings list only submitted results; the host's coverage holds the missing checks.
        pending = [dict(label=row['label'], reason=row['reason'])
                   for row in (full.get('completion') or {}).get('items', [])
                   if row.get('object_id') == str(item_index) and row.get('status') == 'not_checked']
        if pending:
            found = {**found, 'unchecked_checks': pending}
    if conn is None:
        return found
    from app.services.result_item_review_service import table_report
    from app.services.author_result_edits import result_hash
    return {**found, 'item_review_report_hash': result_hash(table_report(loads_json((saved or {}).get('result_json'), {})))}


def item_blueprint(conn, run_id, item, *, user_id, role):
    """Use the existing adopted item and require current access to its original table."""
    from app.schemas.report_blueprint import from_version
    from app.services.report_blueprint_read import render_for_run

    report = (item.get('result') or {}).get('check_items_report')
    child_id = (item.get('child_run') or {}).get('run_id')
    if not report or not child_id:
        return None, None
    child = fetch_one(conn, """SELECT run_id, status, skill_id, skill_version_id, run_purpose,
        author_result_json, skill_version_snapshot_json, ended_at
        FROM general_runs WHERE run_id=%s AND parent_run_id=%s""", (child_id, run_id))
    if not child or from_version(loads_json(child['skill_version_snapshot_json'], {}) or {}) is None:
        return None, None
    _, marker = marker_for(conn, run_id, 'inputs_json')
    _require_original_table(conn, marker, user_id=user_id, role=role)
    view = render_for_run(conn, child, report, user_id=user_id, role=role)
    return child, view


def item_source_table(conn, run_id, item_index, *, user_id, role, additional_headers=()):
    from app.services.table_review_entry_service import frozen_source_table

    child = None
    if item_index == 'current':
        from app.services.object_access_policy import check_object_read_access

        if check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=run_id,
                                    user_id=user_id, role=role, owner_column='user_id'):
            raise HTTPException(404, '对象不存在。')
        child = fetch_one(conn, '''SELECT run_id, parent_run_id, skill_version_id,
            options_json::json->'_table_object_binding' AS object_binding,
            options_json::json->'_table_object_binding'->>'item_key' AS bound_item_key,
            options_json::json->'_table_object_binding'->>'parent_run_id' AS bound_parent_run_id
            FROM general_runs WHERE run_id=%s''', (run_id,))
        binding = loads_json(child.get('object_binding'), {}) if child else {}
        if binding and binding.get('kind') == 'workspace_trial':
            from app.services.authoring_workspace_table import frozen_run_source
            from app.services.check_items_contract import ItemIdentityError
            try:
                marker, frozen = frozen_run_source(conn, run_id, binding, user_id=user_id, is_admin=role == 'admin')
            except ItemIdentityError:
                raise HTTPException(404, '对象不存在。') from None
            source = frozen_source_table(conn, marker, frozen, user_id=user_id, is_admin=role == 'admin',
                                         additional_headers=additional_headers)
            return {'source_table': source} if source else {}
        if not child or not child['parent_run_id'] or not child['bound_item_key']:
            raise HTTPException(404, '对象不存在。')
        run_id = child['parent_run_id']
    authorized, error = read_access(conn, run_id, user_id)
    if not authorized or error:
        raise HTTPException(403, 'TABLE_REVIEW_ACCESS_DENIED')
    _, marker = marker_for(conn, run_id, ACCESS_COLUMNS)
    if child:
        from app.services.check_items_batch_report import _child_id
        from app.services.skill_result_view_service import ResultViewError, _child_matches, _frozen_child_versions

        items = fetch_all(conn, '''SELECT profile, item_key, child_run_id, result_json, frozen_input_json
            FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='user_table_review/v1'
            AND item_key=%s LIMIT 2''', (run_id, child['bound_item_key']))
        if len(items) != 1:
            raise HTTPException(404, '对象不存在。')
        item = items[0]
        try:
            adopted = _child_id(item, loads_json(item['result_json'], {}) or {})
        except ResultViewError:
            adopted = None
        version = _frozen_child_versions(conn, run_id).get(item['profile'])
        if adopted != child['run_id'] or not _child_matches(item, child, None, run_id, version):
            raise HTTPException(404, '对象不存在。')
    else:
        item = fetch_one(conn, '''SELECT frozen_input_json FROM workflow_v2_iteration_items
            WHERE parent_run_id=%s AND item_index=%s AND profile='user_table_review/v1' ''', (run_id, item_index))
        if not item:
            raise HTTPException(404, '对象不存在。')
    frozen = loads_json(item['frozen_input_json'], {}) or {}
    source = frozen_source_table(conn, marker, frozen, user_id=user_id, is_admin=role == 'admin',
                                 additional_headers=additional_headers)
    return {'source_table': source} if source else {}


def cancel_table(conn, run_id, *, user_id):
    row, _ = authorize(conn, run_id, user_id)
    if row['status'] in ('queued', 'running'):
        execute(conn, """UPDATE general_runs SET cancel_requested_at=COALESCE(cancel_requested_at,%s),
            status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END WHERE run_id=%s""", (utc_now_iso(), run_id))
    current = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (run_id,))
    conn.commit()
    if current['status'] == 'cancelled' and row['status'] == 'queued':
        from app.services.batch_report_service import ensure_batch_report
        ensure_batch_report(run_id)
    return {'run_id': run_id, 'status': current['status'], 'cancel_requested': bool(current['cancel_requested_at'])}

def active_long_table(row, now=None):
    from app.services.batch_check_service import recently_active
    marker = loads_json(row.get('inputs_json'), {}).get('_table_review')
    if not marker or marker.get('kind') != 'user_table_review/v1' or row['status'] != 'running':
        return False
    try:
        from app.services.user_table_review import budget_seconds
        elapsed = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(marker['started_at'])).total_seconds()
        # A resume restarts the clock for its unfinished objects only.
        expected = budget_seconds(marker.get('budget_items', marker['item_count']), marker)
        return marker['budget_seconds'] == expected and elapsed < marker['budget_seconds'] and recently_active(row, now)
    except (TypeError, ValueError, KeyError):
        return False
