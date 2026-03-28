from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from app.core.database import dumps_json, fetch_all, utc_now_iso

_PAYLOAD_HARD_LIMIT = 4096


def _guard_payload_size(payload: dict[str, Any]) -> dict[str, Any]:
    """Storage-level safety net: ensure payload_json won't exceed hard limit."""
    try:
        serialized = json.dumps(payload, ensure_ascii=False, default=str)
        if len(serialized) <= _PAYLOAD_HARD_LIMIT:
            return payload
    except (TypeError, ValueError):
        return {}
    # Emergency: strip to bare minimum
    return {"trimmed": True, "tool": str(payload.get("tool", ""))}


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
        "payload": _guard_payload_size(payload or {}),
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
                "payload": payload,
                "created_at": row["created_at"],
            }
        )
    return events
