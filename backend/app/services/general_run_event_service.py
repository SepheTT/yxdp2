from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from app.core.database import dumps_json, fetch_all, utc_now_iso
from app.services.material_blocks.supplements import public_projection


def append_general_run_event(
    conn: Any,
    run_id: str,
    *,
    event_type: str,
    status: str,
    label: str = "",
    detail: str = "",
    payload: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    event = {
        "event_id": str(uuid.uuid4()),
        "run_id": run_id,
        "seq": 0,
        "event_type": event_type,
        "status": status,
        "label": label,
        "detail": detail[:1000] if detail else "",
        "payload": public_projection(payload or {}),
        "created_at": utc_now_iso(),
    }
    insert_sql = """
        INSERT INTO general_run_events
           (event_id, run_id, seq, event_type, status, label, detail, payload_json, created_at)
        SELECT %s, %s, COALESCE(MAX(seq), 0) + 1, %s, %s, %s, %s, %s, %s
          FROM general_run_events
         WHERE run_id = %s
        ON CONFLICT (run_id, seq) DO NOTHING
        RETURNING seq
    """
    for _ in range(5):
        row = conn.execute(
            insert_sql,
            (
                event["event_id"],
                run_id,
                event_type,
                status,
                label,
                event["detail"] or None,
                dumps_json(event["payload"]) if event["payload"] else None,
                event["created_at"],
                run_id,
            ),
        ).fetchone()
        if row is not None:
            event["seq"] = int(row[0] if not isinstance(row, dict) else row["seq"])
            return event
        event["event_id"] = str(uuid.uuid4())

    raise RuntimeError(f"failed to append general_run_event for run {run_id}")


def list_general_run_events(conn: Any, run_id: str, *, after_seq: int = 0) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """SELECT event_id, run_id, seq, event_type, status, label, detail, payload_json, created_at
           FROM general_run_events
           WHERE run_id = %s AND seq > %s
           ORDER BY seq ASC""",
        (run_id, after_seq),
    )
    events: list[dict[str, Any]] = []
    for row in rows:
        payload = {}
        if row.get("payload_json"):
            try:
                payload = json.loads(row["payload_json"])
            except (ValueError, TypeError):
                payload = {}
        events.append(
            {
                "event_id": row["event_id"],
                "run_id": row["run_id"],
                "seq": row["seq"],
                "event_type": row["event_type"],
                "status": row["status"],
                "label": row.get("label") or "",
                "detail": row.get("detail") or "",
                "payload": public_projection(payload),
                "created_at": row["created_at"],
            }
        )
    return events


def summarize_general_run_events(
    conn: Any,
    run_id: str,
    *,
    run_status: str,
) -> dict[str, Any]:
    """Return bounded progress metadata without hydrating the full event log."""
    totals = fetch_all(
        conn,
        """SELECT COUNT(1) AS event_count
           FROM general_run_events
           WHERE run_id = %s""",
        (run_id,),
    )
    total = totals[0] if totals else {}
    success = str(run_status or "").lower() in {"success", "succeeded", "done", "completed"}
    rows = fetch_all(
        conn,
        """SELECT event_id, run_id, seq, event_type, status, label, detail, payload_json, created_at
           FROM general_run_events
           WHERE run_id = %s
           ORDER BY
             CASE
               WHEN %s AND event_type IN ('completed', 'complete', 'skill_succeeded') THEN 1000
               WHEN status IN ('failed', 'error', 'cancelled', 'blocked') THEN 900
               WHEN event_type IN ('completed', 'complete', 'skill_succeeded') THEN 800
               WHEN event_type IN ('tool_call_started', 'workflow_node_retry') THEN 700
               WHEN event_type IN ('llm_round_started', 'workflow_node_started') THEN 600
               WHEN status IN ('running', 'progress', 'start', 'queued', 'enqueueing') THEN 500
               ELSE 100
             END DESC,
             seq DESC
           LIMIT 1""",
        (run_id, success),
    )
    current = _general_event_from_row(rows[0]) if rows else None
    return {
        "event_count": int(total.get("event_count") or 0),
        "current_event": current,
    }


def _general_event_from_row(row: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if row.get("payload_json"):
        try:
            parsed = json.loads(row["payload_json"])
            payload = parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            payload = {}
    return {
        "event_id": row["event_id"],
        "run_id": row["run_id"],
        "seq": row["seq"],
        "event_type": row["event_type"],
        "status": row["status"],
        "label": row.get("label") or "",
        "detail": row.get("detail") or "",
        "payload": public_projection(payload),
        "created_at": row["created_at"],
    }
