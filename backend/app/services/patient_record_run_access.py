"""Read ACL for attached reports, independent of the actor who ran the skill."""
from fastapi import HTTPException
from app.core.database import fetch_one
from app.core.private_file_sources import patient_source_pair
from app.services import patient_record_access as access, patient_record_versions as versions
from app.services.patient_record_run_context import load_user


def bound_run_read_access(conn, run_id, user_id):
    """Return (is_bound, error); an attached run never falls through to run ACL."""
    binding = fetch_one(conn, 'SELECT encounter_id,version_id FROM encounter_run_bindings WHERE run_id=%s', (run_id,))
    if not binding:
        return False, None
    try:
        user = load_user(conn, user_id)
        encounter = access.encounter(conn, binding['encounter_id'], user)
        version = access.version(conn, binding['version_id'], user)
        if versions.resolve(conn, encounter['encounter_id']) != versions.resolve(conn, version['encounter_id']):
            return True, 'access_denied'
    except (HTTPException, ValueError):
        return True, 'access_denied'
    from app.services.material_blocks.supplements import check_report_access
    return True, check_report_access(conn, run_id, user_id)


def bound_run_read_where(*, user_id, run_alias='gr'):
    """SQL counterpart: current record owners/admin only, including list counts."""
    return f"""EXISTS (
        SELECT 1 FROM encounter_run_bindings b
        JOIN encounters e ON e.encounter_id=b.encounter_id
        JOIN encounter_versions v ON v.version_id=b.version_id
        JOIN documents d ON d.document_id=v.document_id
        JOIN files f ON f.file_id=v.file_id
        JOIN users u ON u.user_id=%s
        WHERE b.run_id={run_alias}.run_id
          AND u.is_active IS TRUE AND COALESCE(u.access_profile,'standard') <> 'chat_first'
          AND u.role IN ('viewer','member','admin')
          AND (u.role='admin' OR (e.uploaded_by=u.user_id AND v.uploaded_by=u.user_id))
          AND d.owner_kind='encounter' AND {patient_source_pair()}
          AND EXISTS (WITH RECURSIVE roots(origin,eid) AS (
              SELECT 'binding',e.encounter_id UNION ALL SELECT 'version',v.encounter_id
              UNION SELECT r.origin,m.target_encounter_id FROM roots r
                JOIN encounter_merges m ON m.source_encounter_id=r.eid)
              SELECT 1 FROM roots a JOIN roots z ON a.eid=z.eid
              WHERE a.origin='binding' AND z.origin='version')
    )""", [user_id]


def bound_run_version_status(conn, run_id):
    """Live lifecycle label, separate from the immutable saved report."""
    row = fetch_one(conn, '''SELECT v.status FROM encounter_run_bindings b
        JOIN encounter_versions v ON v.version_id=b.version_id WHERE b.run_id=%s''', (run_id,))
    return row['status'] if row else None


def formal_bound_runs_where(*, user_id):
    """Shared record history/list semantics, including record-batch children only."""
    acl, params = bound_run_read_where(user_id=user_id)
    return (f"{acl} AND gr.run_purpose='production_review'"
            " AND (gr.parent_run_id IS NULL OR EXISTS (SELECT 1 FROM workflow_v2_iteration_items i"
            " WHERE i.child_run_id=gr.run_id AND i.profile='encounter_batch_v1'))"), params


def latest_encounter_runs(conn, encounter_ids, *, skill_id, user_id, include_reports=True):
    """One query for all merge families, never a history request per row."""
    if not encounter_ids:
        return {}
    from app.core.database import fetch_all
    from app.services.skill_run_router_service import RUN_CONCLUSION_SQL
    condition, params = formal_bound_runs_where(user_id=user_id)
    family = """WITH RECURSIVE family(root, encounter_id) AS (
        SELECT e.encounter_id,e.encounter_id FROM encounters e WHERE e.encounter_id=ANY(%s)
        UNION SELECT f.root,m.source_encounter_id FROM family f
          JOIN encounter_merges m ON m.target_encounter_id=f.encounter_id)"""
    latest = f"""SELECT DISTINCT ON (family.root) family.root,gr.run_id
        FROM family JOIN encounter_run_bindings b ON b.encounter_id=family.encounter_id
        JOIN general_runs gr ON gr.run_id=b.run_id
        JOIN skill_versions sv ON sv.skill_version_id=gr.skill_version_id
        WHERE {condition} AND gr.skill_id=%s
        ORDER BY family.root,gr.created_at DESC,gr.run_id DESC"""
    projection = f"""SELECT latest.root,gr.run_id,gr.status,gr.created_at,gr.ended_at,
          gr.skill_id,gr.skill_version_id,sv.version_label,gr.output_object_json,gr.options_json,
          gr.skill_version_snapshot_json,({RUN_CONCLUSION_SQL}) AS conclusion
        FROM latest JOIN general_runs gr ON gr.run_id=latest.run_id
        JOIN skill_versions sv ON sv.skill_version_id=gr.skill_version_id
        """ if include_reports else "SELECT root,run_id FROM latest"
    rows = fetch_all(conn, family + f", latest AS MATERIALIZED ({latest}) " + projection,
                     (encounter_ids, *params, skill_id))
    return {row.pop('root'): row for row in rows}
