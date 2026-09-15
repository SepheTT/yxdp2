"""Replay one existing Chat question in a fresh session, without answer hints.

Explicit live validation, never a unit test. Copies the original model and
frozen document scope. A saved request is never resent. Does not alter the
source session, documents, model routes, or publication gates.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

import httpx

from app.core.database import get_conn

ROOT = Path(__file__).resolve().parents[1]


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n")


def verify_source_history(client, source_session, out, before):
    after = client.get(f"/api/v1/chat/sessions/{source_session}")
    after.raise_for_status()
    current = after.json()
    # This endpoint includes a fresh response clock even when nothing changed.
    changed_keys = [key for key in set(before) | set(current)
                    if key != "server_now" and before.get(key) != current.get(key)]
    proof = {"source_session": source_session, "unchanged": not changed_keys,
             "changed_keys": sorted(changed_keys), "ignored_response_fields": ["server_now"]}
    save(out / "source-history-verification.json", proof)
    assert not changed_keys, "Original session changed during validation: " + repr(changed_keys)
    return proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-session", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--verify-source-only", action="store_true", help="Read the original session again; no messages or model calls")
    args = parser.parse_args()
    out = args.out
    if args.verify_source_only:
        with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=30) as client:
            print(json.dumps(verify_source_history(client, args.source_session, out,
                json.loads((out / "source-history.json").read_text()))), flush=True)
        return
    assert not (out / "request.json").exists(), "A saved or uncertain request must not be resent"
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        source = conn.execute("SELECT model_name FROM chat_sessions WHERE session_id=%s", (args.source_session,)).fetchone()
        host = conn.execute("SELECT h.frozen_target_json FROM agent_host_runs h JOIN chat_agent_turns t ON t.runtime_run_id=h.runtime_run_id WHERE t.chat_session_id=%s ORDER BY t.created_at DESC LIMIT 1", (args.source_session,)).fetchone()
        frozen = host["frozen_target_json"]
        question = frozen["current_user_message"]
        context = frozen["composable_qfo_contract"]["document_context"]
        docs = [d["source_document_id"] for d in context.get("documents", [context])]
    changed = subprocess.check_output(["git", "diff", "--name-only"], cwd=ROOT, text=True).splitlines()
    source_hashes = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in changed}
    pid = (ROOT / "storage/dev-processes/review-worker.pid").read_text().strip()
    worker_started = subprocess.check_output(["ps", "-p", pid, "-o", "lstart="], text=True).strip()
    started_epoch = time.mktime(time.strptime(worker_started, "%a %b %d %H:%M:%S %Y"))
    assert all(started_epoch >= (ROOT / p).stat().st_mtime for p in changed if p.startswith("backend/app/")), "Worker predates source changes"
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=1200) as client:
        before = client.get(f"/api/v1/chat/sessions/{args.source_session}")
        before.raise_for_status()
        save(out / "source-history.json", before.json())
        reply = client.post("/api/v1/chat/sessions", json={"title": "Find 范围与完整性修复验证", "model_name": source["model_name"], "session_type": "chat"})
        reply.raise_for_status()
        sid = reply.json()["session_id"]
        body = {"content": question, "selected_document_ids": docs, "client_message_id": "find-scope-" + uuid.uuid4().hex}
        save(out / "request.json", {"source_session": args.source_session, "session_id": sid, "body": body,
            "model_name": source["model_name"], "source_hashes": source_hashes,
            "worker": {"pid": pid, "started_at": worker_started}, "started_at": datetime.now(timezone.utc).isoformat(),
            "answer_hints_injected": False, "clinical_gold": False})
        print("START " + sid, flush=True)
        started, error = time.monotonic(), None
        try:
            with (out / "sse.txt").open("xb") as stream:
                with client.stream("POST", f"/api/v1/chat/sessions/{sid}/messages", json=body) as response:
                    response.raise_for_status()
                    for chunk in response.iter_raw():
                        stream.write(chunk)
                        stream.flush()
        except Exception as exc:
            error = type(exc).__name__
        with get_conn() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            turn = conn.execute("SELECT * FROM chat_agent_turns WHERE chat_session_id=%s AND client_message_id=%s", (sid, body["client_message_id"])).fetchone()
            run_id = turn["runtime_run_id"] if turn else None
            records = {"turn": turn, "elapsed_seconds": round(time.monotonic() - started, 2), "transport_error": error}
            if run_id:
                records["tools"] = conn.execute("SELECT i.invocation_id,i.tool_name,i.args_json,r.status,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at", (run_id,)).fetchall()
                records["audit"] = conn.execute("SELECT task_name,model_name,status_code,error_kind,prompt_tokens,completion_tokens,elapsed_ms FROM llm_call_audit WHERE source_id=%s ORDER BY created_at", (run_id,)).fetchall()
                records["completion"] = conn.execute("SELECT * FROM completion_receipts WHERE run_id=%s", (run_id,)).fetchall()
        save(out / "records.json", records)
        history = client.get(f"/api/v1/chat/sessions/{sid}")
        history.raise_for_status()
        save(out / "history.json", history.json())
        verify_source_history(client, args.source_session, out, before.json())
        print(json.dumps({"session_id": sid, "run_id": run_id, "state": (turn or {}).get("state"),
            "seconds": records["elapsed_seconds"], "tools": len(records.get("tools", [])), "error": error}), flush=True)


if __name__ == "__main__":
    main()
