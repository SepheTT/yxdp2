"""Focused read-only QFO capture. Run in the target backend environment.

Only named Chat sessions and their execution evidence are exported. No registry
credentials, environment values, unrelated sessions or database dumps.
stdout is a private diagnostic JSON artifact, not a provider-wire capture.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings


def capture(session_ids: list[str]) -> dict:
    output = {"captured_at": datetime.now(timezone.utc).isoformat(),
              "capture_layer": "persisted Host receipts and Harness entries (not provider wire)",
              "sessions": []}
    with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row,
                         options="-c default_transaction_read_only=on") as conn:
        for session_id in session_ids:
            messages = conn.execute(
                "SELECT message_id,seq,role,message_type,content,artifact_json,created_at,runtime_session_id "
                "FROM chat_messages WHERE session_id=%s ORDER BY seq", (session_id,)).fetchall()
            runs = []
            for message in messages:
                if message["message_type"] != "tool_result":
                    continue
                try:
                    terminal = json.loads(message["content"])
                except (TypeError, ValueError):
                    continue
                run_id = terminal.get("run_id")
                if not run_id:
                    continue
                receipts = conn.execute(
                    "SELECT i.invocation_id,i.attempt_id,i.tool_batch_id,i.tool_name,i.args_json,"
                    "r.result_json,r.error_code,r.status,r.created_at FROM domain_tool_invocations i "
                    "JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at",
                    (run_id,)).fetchall()
                rounds = conn.execute("SELECT round,attempt_id,response_json,created_at FROM agent_host_rounds "
                                      "WHERE runtime_run_id=%s ORDER BY round", (run_id,)).fetchall()
                finalizers = conn.execute("SELECT * FROM assistant_finalization_receipts WHERE run_id=%s",
                                          (run_id,)).fetchall()
                completions = conn.execute("SELECT * FROM completion_receipts WHERE run_id=%s",
                                           (run_id,)).fetchall()
                runs.append({"run_id": run_id, "terminal": terminal, "receipts": receipts,
                             "rounds": rounds, "finalizers": finalizers, "completions": completions})
            runtime_ids = sorted({m["runtime_session_id"] for m in messages if m["runtime_session_id"]})
            entries = []
            for runtime_id in runtime_ids:
                entries.extend(conn.execute(
                    "SELECT session_id,seq,timestamp_ms,payload FROM agent_runtime.agent_entries "
                    "WHERE session_id=%s AND entry_type='message' ORDER BY seq", (runtime_id,)).fetchall())
            output["sessions"].append({"session_id": session_id, "messages": messages,
                                       "runs": runs, "entries": entries})
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sessions", nargs="+")
    args = parser.parse_args()
    print(json.dumps(capture(args.sessions), ensure_ascii=False, default=str, indent=2))
