#!/usr/bin/env python3
"""Read-only gateway shadow benchmark; --compare needs no backend or services.

PYTHONPATH=backend:. backend/.venv/bin/python scripts/dev/scoped_retrieval_bench.py \
    --questions questions.json --doc-ids doc-a doc-b --out after.json
Use the same questions, scope and options before/after; the gateway keeps its
normal 3.5-second deadline. Input is an array of strings or {id, query} objects.
No initialization, schema changes, warming requests or retries are performed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
from pathlib import Path
import sys
import time


def load_questions(raw) -> list[str]:
    if isinstance(raw, dict):
        raw = raw.get("questions")
    if not isinstance(raw, list) or not raw:
        raise ValueError("questions must be a nonempty array")
    questions = [item.get("query", item.get("question")) if isinstance(item, dict) else item for item in raw]
    if not all(isinstance(q, str) and q.strip() for q in questions):
        raise ValueError("each question must contain nonempty text")
    return questions


def summary(rows: list[dict]) -> dict:
    values = sorted(row["elapsed_ms"] for row in rows)
    def percentile(fraction):
        # Nearest-rank p95: at least 95% must actually meet the budget.
        return values[max(0, math.ceil(len(values) * fraction) - 1)] if values else None
    return {"questions": len(rows), "p50_ms": percentile(.5), "p95_ms": percentile(.95),
            "complete_within_1500ms": sum(r["elapsed_ms"] <= 1500 and r["retrieval_status"] == "complete"
                                           and r["deadline_exceeded"] is False for r in rows),
            "failed": sum(r["retrieval_status"] == "failed" for r in rows),
            "degraded": sum(r["retrieval_status"] == "degraded" for r in rows),
            "deadline_exceeded": sum(r["deadline_exceeded"] is True for r in rows)}


def benchmark(questions: list[str], doc_ids: list[str], *, actor_user_id: str | None = None,
              candidate_budget: int = 20, lexical_only: bool = False) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from app.core.database import get_conn
    from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, search

    docs = list(dict.fromkeys(doc_ids))
    if not docs:
        raise ValueError("explicit doc_ids required")
    rows = []
    with get_conn() as conn:
        if actor_user_id is None:
            with conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                actor = conn.execute("SELECT user_id FROM users WHERE role='admin' AND is_active IS TRUE ORDER BY user_id LIMIT 1").fetchone()
                if not actor:
                    raise ValueError("active administrator required")
                actor_user_id = actor["user_id"]
        for number, question in enumerate(questions, 1):
            row = {"question_index": number,
                   "question_sha256": hashlib.sha256(question.encode("utf-8")).hexdigest()}
            started = time.perf_counter()
            try:
                # One transaction per question: a timed-out SQL statement is
                # rolled back before the next question, never retried here.
                with conn.transaction():
                    conn.execute("SET TRANSACTION READ ONLY")
                    bundle = search(conn, query=question,
                        authorization_context=AuthorizationContext(kind="admin_diagnostic", actor_user_id=actor_user_id),
                        requested_scope=RequestedScope(requested_doc_ids=tuple(docs)),
                        candidate_budget=candidate_budget, semantic_enabled=not lexical_only)
                    row.update(retrieval_status=bundle.trace.get("retrieval_status"),
                               deadline_exceeded=bundle.trace.get("deadline_exceeded"),
                               chunk_ids=[c["chunk_id"] for c in bundle.candidates],
                               scores=[c.get("retrieval_score") for c in bundle.candidates])
            except Exception as exc:
                # Never log SQL parameters, connection configuration or source text.
                row.update(retrieval_status="failed", deadline_exceeded=None, chunk_ids=[], scores=[],
                           error_type=type(exc).__name__)
            row["elapsed_ms"] = (time.perf_counter() - started) * 1000
            rows.append(row)
    return {"format": "scoped_retrieval_bench/v1", "doc_ids": docs,
            "options": {"candidate_budget": candidate_budget, "lexical_only": lexical_only,
                        "actor_user_id": actor_user_id},
            "results": rows, "summary": summary(rows)}


def compare(before: dict, after: dict) -> dict:
    for report in (before, after):
        if report.get("format") != "scoped_retrieval_bench/v1":
            raise ValueError("unexpected benchmark format")
        indices = [r["question_index"] for r in report["results"]]
        if len(indices) != len(set(indices)):
            raise ValueError("duplicate question indices")
    a = {r["question_index"]: r for r in before["results"]}
    b = {r["question_index"]: r for r in after["results"]}
    indices = sorted(a.keys() | b.keys())
    def differences(fields):
        return [i for i in indices if i not in a or i not in b or any(a[i].get(f) != b[i].get(f) for f in fields)]
    mismatches = differences(["question_sha256", "chunk_ids", "scores"])
    statuses = differences(["question_sha256", "retrieval_status", "deadline_exceeded", "error_type"])
    return {"same_scope_and_options": set(before["doc_ids"]) == set(after["doc_ids"])
            and before["options"] == after["options"],
            "total_questions": len(indices), "result_mismatched_indices": mismatches,
            "status_changed_indices": statuses,
            "before": summary(list(a.values())), "after": summary(list(b.values())),
            "per_question": [{"question_index": i,
                              "before_ms": a.get(i, {}).get("elapsed_ms"),
                              "after_ms": b.get(i, {}).get("elapsed_ms")} for i in indices]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    expanded_path = lambda value: Path(value).expanduser()
    parser.add_argument("--questions", type=expanded_path)
    parser.add_argument("--doc-ids", nargs="+")
    parser.add_argument("--actor-user-id")
    parser.add_argument("--candidate-budget", type=int, default=20)
    parser.add_argument("--lexical-only", action="store_true", help="same gateway with semantic retrieval disabled")
    parser.add_argument("--out", type=expanded_path)
    parser.add_argument("--compare", nargs=2, type=expanded_path, metavar=("BEFORE", "AFTER"))
    args = parser.parse_args(argv)
    if args.compare:
        if args.questions or args.doc_ids or args.out or args.actor_user_id or args.lexical_only or args.candidate_budget != 20:
            parser.error("--compare cannot be combined with benchmark options")
    elif not args.questions or not args.doc_ids or not args.out or not 1 <= args.candidate_budget <= 36:
        parser.error("--questions, --doc-ids and --out are required; candidate budget must be 1..36")
    previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        if args.compare:
            report = compare(*(json.loads(p.read_text()) for p in args.compare))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return int(not report["same_scope_and_options"] or bool(report["result_mismatched_indices"]))
        questions = load_questions(json.loads(args.questions.read_text()))
        report = benchmark(questions, args.doc_ids, actor_user_id=args.actor_user_id,
                           candidate_budget=args.candidate_budget, lexical_only=args.lexical_only)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        for row in report["results"]:
            print(json.dumps(row, ensure_ascii=False))
        print(json.dumps(report["summary"], ensure_ascii=False))
        return int(any(r.get("error_type") for r in report["results"]))
    except Exception as exc:
        print(f"scoped_retrieval_bench failed: {type(exc).__name__}", file=sys.stderr)
        return 2
    finally:
        logging.disable(previous_logging_disable)


if __name__ == "__main__":
    raise SystemExit(main())
