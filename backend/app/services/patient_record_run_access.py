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
