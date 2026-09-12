"""Read-only persisted Chat display acceptance. No HTTP mutations or model calls.

PYTHONPATH=backend backend/.venv/bin/python scripts/chat_evidence_display_replay.py
Use --messages to emit the tested UI DTOs for local DOM replay, otherwise metrics only.
"""
import argparse
from collections import Counter
import hashlib
import json
from time import perf_counter
from unittest.mock import patch

from app.core.database import get_conn
from app.services.chat_service import build_session_ui_messages, get_session_messages_core
from app.services.chat_evidence_display_service import build_evidence_display_lookup
from app.services import document_ir_repository_service as ir_repository
from app.services import document_retrieval_projection_repository_service as projection_repository

DEFAULT_SESSIONS = [
    "ac7e6d8d-94e5-453f-a243-531d1e0b526c",  # ordinary prose
    "265ce04d-d50c-4c7c-8b7e-5a4cfa3ecff2",  # two tables / seven source refs
    "3d3f3cde-1927-4d4e-b212-60596fb75188",  # independent prose + tables / multi-doc
    "0238c866-6d12-48d1-b3ec-3a5e5b8bd24f",  # pinned single source
    "2d4b96c8-73b6-4445-b905-34bb83cbe1c9",  # pinned multiple sources
]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class ReadOnlyCounter:
    def __init__(self, conn):
        self.conn = conn
        self.queries = 0

    def execute(self, query, params=()):
        assert str(query).lstrip().upper().startswith("SELECT"), "Display must remain read-only"
        self.queries += 1
        return self.conn.execute(query, params)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", action="append")
    parser.add_argument("--messages", action="store_true")
    args = parser.parse_args()
    results = []
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        counts_before = {table: conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
                         for table in ("agent_host_runs", "domain_tool_jobs", "review_runs")}
        for sid in args.session or DEFAULT_SESSIONS:
            session = conn.execute("SELECT user_id,document_context_json,controlled_publication_contract_json FROM chat_sessions WHERE session_id=%s", (sid,)).fetchone()
            rows = get_session_messages_core(conn, sid)
            before = digest(rows)
            reader = ReadOnlyCounter(conn)
            with patch.object(ir_repository, "load_document_ir_view", wraps=ir_repository.load_document_ir_view) as ir_load, \
                 patch.object(projection_repository, "load_retrieval_projection", wraps=projection_repository.load_retrieval_projection) as projection_load:
                start = perf_counter()
                lookup = build_evidence_display_lookup(reader, rows, session_id=sid, user_id=session["user_id"])
                elapsed = round((perf_counter() - start) * 1000, 2)
            ir_counts = Counter(call.args[1] for call in ir_load.call_args_list)
            projection_counts = Counter(call.args[0]["projection_id"] for call in projection_load.call_args_list)
            assert all(n == 1 for n in [*ir_counts.values(), *projection_counts.values()])
            ui = build_session_ui_messages(conn, sid, document_feedback_user_id=session["user_id"])
            assert before == digest(get_session_messages_core(conn, sid))
            assert before == digest(rows)
            assert {m["id"]: m["evidenceDisplay"] for m in ui if m.get("evidenceDisplay")} == lookup
            pubs = [p for values in lookup.values() for p in values]
            result = {"session_id": sid, "pinned": bool(session["document_context_json"] or session["controlled_publication_contract_json"]),
                      "display_ms": elapsed, "display_queries": reader.queries,
                      "ir_loads": len(ir_counts), "projection_loads": len(projection_counts),
                      "sidecar_bytes": len(json.dumps(lookup, ensure_ascii=False).encode()),
                      "message_digest_unchanged": before,
                      "publications": [{"hash": p["publication_hash"], "groups": len(p["groups"]),
                                        "refs": sum(len(g["items"]) for g in p["groups"]),
                                        "fallback_groups": sum(g["kind"] == "fallback" for g in p["groups"])} for p in pubs]}
            if args.messages:
                result["messages"] = [m for m in ui if m.get("evidenceDisplay")]
            results.append(result)
        counts_after = {table: conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] for table in counts_before}
        assert counts_after == counts_before, "Business job counts changed during replay"
    print(json.dumps({"results": results, "new_business_jobs": 0, "real_model_calls": 0,
                      "generation_review_tokens": 0}, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
