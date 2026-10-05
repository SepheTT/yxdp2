"""Private L7 model report drafts: same DB, bound-report ACL and run lifecycle."""
import json
import logging
from app.core.database import execute, fetch_all, utc_now_iso, get_conn
from app.services.patient_record_run_access import bound_run_read_access
from fastapi import HTTPException

logger = logging.getLogger(__name__)


def save(conn, run_id, round_no, content):
    execute(conn, '''INSERT INTO patient_record_report_drafts(run_id,round_no,model_content,created_at,review_status,review_json)
        VALUES(%s,%s,%s,%s,'pending','{}')''', (run_id,round_no,content,utc_now_iso()))


def review(conn, run_id, round_no, status, audit):
    # Only structured host reasons; neither prompt, supplier body nor think field.
    details = {key:audit.get(key,[]) for key in ('rejections','local_rejections','repairs')}
    execute(conn, '''UPDATE patient_record_report_drafts SET review_status=%s,review_json=%s
        WHERE run_id=%s AND round_no=%s''', (status,json.dumps(details,ensure_ascii=False),run_id,round_no))


def persist(run_id, round_no, content=None, *, status=None, audit=None):
    try:
        with get_conn() as conn:
            if status is None:
                save(conn,run_id,round_no,content)
            else:
                review(conn,run_id,round_no,status,audit or {})
            conn.commit()
    except Exception:
        # Drafts exist for after-the-fact review only: a storage failure is
        # logged loudly but never fails the clinical report itself. No
        # provider/model text goes into the log.
        logger.error('PATIENT_RECORD_DRAFT_STORAGE_FAILED run_id=%s round=%s', run_id, round_no)
        return False
    return True


def read(conn, run_id, user_id):
    bound, error = bound_run_read_access(conn,run_id,user_id)
    if not bound or error:
        raise HTTPException(403 if error and error.startswith('SUPPLEMENT_') else 404, error if error and error.startswith('SUPPLEMENT_') else 'Run not found')
    return fetch_all(conn, '''SELECT round_no,model_content,created_at,review_status,review_json
        FROM patient_record_report_drafts WHERE run_id=%s ORDER BY round_no''',(run_id,))
