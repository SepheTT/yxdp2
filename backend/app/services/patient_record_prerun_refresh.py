"""Refresh only at a new user launch; never during frozen execution or replay."""
from datetime import datetime, timezone
import uuid

from fastapi import HTTPException
from app.core.database import get_conn, fetch_one
from app.services import patient_record_snapshots as snapshots

HIS_PRERUN_REFRESH_SECONDS = 10 * 60


def expired(read_at, now):
    try:
        stamp = datetime.fromisoformat(str(read_at).replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (now - stamp).total_seconds() > HIS_PRERUN_REFRESH_SECONDS
    except (ValueError, TypeError):
        return True


def can_refresh(version, user):
    # Admin read access is not authority to import on behalf of the owner.
    return version.get('uploaded_by') == user.user_id and user.role in {'member', 'admin'}


def refresh(version, user):
    if version.get('source_kind') != 'mda_medcase':
        return {'status': 'not_needed', 'version_id': version['version_id']}
    source = version['source_metadata_json']['source']
    result = {'status': 'fresh', 'version_id': version['version_id'],
              'read_at': source['source_read_completed_at']}
    if not can_refresh(version, user):
        return {**result, 'status': 'failed', 'reason': 'owner_required'}
    try:
        # import_snapshot owns commits; isolate it from launch/session transactions.
        with get_conn() as conn:
            latest = fetch_one(conn, """SELECT s.version_id,s.source_identity_json->>'read_completed_at' AS read_at
                FROM patient_record_snapshot_imports s
                WHERE s.actor_id=%s AND s.version_id IS NOT NULL
                  AND s.source_identity_json->>'inst_id'=%s
                  AND s.source_identity_json->>'source_record_key'=%s
                ORDER BY s.source_identity_json->>'read_completed_at' DESC NULLS LAST,
                         s.started_at DESC,s.operation_id DESC LIMIT 1""",
                (user.user_id, source['inst_id'], source['source_record_key']))
            checked_at = (latest or {}).get('read_at') or result['read_at']
            if expired(checked_at, datetime.now(timezone.utc)):
                operation = snapshots.import_snapshot(conn, user.user_id, source['source_record_key'],
                                                      'prerun:' + uuid.uuid4().hex)
                latest = {'version_id': operation['version_id']}
                result['status'] = 'refreshed'
            if latest and latest['version_id'] != version['version_id']:
                return {**result, 'status': 'updated', 'new_version_id': latest['version_id']}
            return result
    except Exception:
        # No database/source exception text or clinical payload reaches the UI.
        return {**result, 'status': 'failed', 'reason': 'source_unavailable'}


def require_current(result):
    if result['status'] == 'updated':
        raise HTTPException(409, {'error': 'HIS_SOURCE_UPDATED',
            'message': '院内数据有更新，新版本准备中，完成后再运行。请在病历中心核对并确认新版本。',
            'new_version_id': result['new_version_id']})


def before_launch(version, user):
    result = refresh(version, user)
    require_current(result)
    return result
