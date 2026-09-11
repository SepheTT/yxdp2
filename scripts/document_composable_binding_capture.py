"""Read-only, named-session source/Host identity capture; no credentials."""
import json
import sys
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings

with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row,
                     options="-c default_transaction_read_only=on") as conn:
    session = conn.execute(
        "SELECT session_id,runtime_kind,document_context_json FROM chat_sessions WHERE session_id=%s",
        (sys.argv[1],),
    ).fetchone()
    runs = conn.execute(
        "SELECT t.turn_id,t.runtime_run_id,t.state AS turn_state,t.error_code,"
        "t.dispatch_context_json->'document_composable_context' AS dispatch_source,"
        "h.attempt_id,h.state AS host_state,h.current_round,h.frozen_target_json "
        "FROM chat_agent_turns t LEFT JOIN agent_host_runs h USING(runtime_run_id) "
        "WHERE t.chat_session_id=%s ORDER BY t.created_at", (sys.argv[1],),
    ).fetchall()
    for run in runs:
        frozen = run.pop("frozen_target_json") or {}
        run["host_source"] = (frozen.get("composable_qfo_contract") or {}).get("document_context")
        run["tool_names"] = [tool["name"] for tool in frozen.get("tool_specs", [])]
        run["model_name"] = frozen.get("model_name")
        run["model_route_binding_id"] = frozen.get("model_route_binding_id")
        run["model_route_fingerprint"] = frozen.get("model_route_fingerprint")
    print(json.dumps({"captured_at": datetime.now(timezone.utc).isoformat(),
                      "capture_layer": "read-only persisted session/dispatch/Host identities",
                      "session": session, "runs": runs}, ensure_ascii=False, default=str, indent=2))
