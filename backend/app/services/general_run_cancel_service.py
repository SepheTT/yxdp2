"""Durable cancellation independent of the executor's long run-row transaction."""
from app.core.database import fetch_one, utc_now_iso


def request_intent(conn, run_id, *, reason):
    # Deliberately no FK: a FK KEY SHARE wait would recreate the cancellation
    # deadlock when the executor owns FOR UPDATE on general_runs.
    return fetch_one(conn, '''INSERT INTO general_run_cancel_intents(run_id,attempt_key,requested_at,reason)
        SELECT run_id,created_at,%s,%s FROM general_runs
        WHERE run_id=%s AND status IN ('queued','running')
        ON CONFLICT(run_id,attempt_key) DO UPDATE SET reason=EXCLUDED.reason
        RETURNING requested_at''', (utc_now_iso(), reason, run_id))


def intent_requested(conn, run_id):
    # Children admitted just after Stop also observe their parent's intent.
    # Preview runs get a new run_id on every retry. created_at stays stable
    # across the queued -> running claim, including a concurrent Stop.
    row = fetch_one(conn, '''WITH RECURSIVE lineage AS (
        SELECT run_id,parent_run_id,started_at,created_at,0 AS depth FROM general_runs WHERE run_id=%s
        UNION ALL SELECT r.run_id,r.parent_run_id,r.started_at,r.created_at,l.depth+1
        FROM general_runs r JOIN lineage l ON r.run_id=l.parent_run_id WHERE l.depth<32)
        SELECT c.requested_at FROM lineage l JOIN general_run_cancel_intents c
        ON c.run_id=l.run_id AND c.attempt_key=l.created_at LIMIT 1''', (run_id,))
    return row.get('requested_at') if isinstance(row, dict) else None


def read_cancel_state(conn, run_id):
    """One read for the run state and its independently committed stop signal."""
    return fetch_one(conn, """WITH RECURSIVE lineage AS (
        SELECT run_id,parent_run_id,created_at,0 AS depth FROM general_runs WHERE run_id=%s
        UNION ALL SELECT r.run_id,r.parent_run_id,r.created_at,l.depth+1
        FROM general_runs r JOIN lineage l ON r.run_id=l.parent_run_id WHERE l.depth<32)
        SELECT r.status,COALESCE(r.cancel_requested_at,(
            SELECT c.requested_at FROM lineage l JOIN general_run_cancel_intents c
            ON c.run_id=l.run_id AND c.attempt_key=l.created_at LIMIT 1)) AS cancel_requested_at
        FROM general_runs r WHERE r.run_id=%s""", (run_id,run_id))
