#!/usr/bin/env python3
"""Read-only lexical benchmark; artifacts contain hashes, never question text."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
from pathlib import Path


def benchmark(questions: list[str]) -> dict:
    # Keep --compare usable without backend dependencies or database access.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from app.core.database import get_conn
    from app.retrieval.pg_qdrant_stack import (
        _grouped_lexical_candidates,
        _resolve_kb_version_scope,
    )

    results = []
    with get_conn() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            docs = conn.execute(
                "SELECT doc_id FROM kb_documents WHERE is_searchable IS TRUE "
                "AND default_retrieval_excluded IS NOT TRUE ORDER BY doc_id"
            ).fetchall()
            # Cap every statement so a plan regression fails fast instead of
            # running for minutes; SET LOCAL ends with this read-only transaction.
            conn.execute("SET LOCAL statement_timeout = '15s'")
            scope = _resolve_kb_version_scope(conn, [str(row["doc_id"]) for row in docs])
            for number, question in enumerate(questions, 1):
                started = time.perf_counter()
                hits = _grouped_lexical_candidates(
                    question, scope=scope, candidate_limit=40,
                    require_searchable=True, prioritize_query_terms=True,
                    query_facet_ranking=False, query_title_context=True,
                    query_facet_doc_ids=[], conn=conn, deadline_monotonic=None,
                )
                results.append({
                    "question_index": number,
                    "question_sha256": hashlib.sha256(question.encode("utf-8")).hexdigest(),
                    "elapsed_ms": (time.perf_counter() - started) * 1000,
                    "chunk_ids": [hit["chunk_id"] for hit in hits],
                    "lexical_scores": [float(hit["_lexical_score"]) for hit in hits],
                })
    return {"format": "lexical_bench/v1", "results": results}


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def compare(before: dict, after: dict) -> dict:
    a = {row["question_index"]: row for row in before["results"]}
    b = {row["question_index"]: row for row in after["results"]}
    indices = sorted(a.keys() | b.keys())
    mismatches = [i for i in indices if i not in a or i not in b
                  or a[i]["question_sha256"] != b[i]["question_sha256"]
                  or a[i]["chunk_ids"] != b[i]["chunk_ids"]]
    score_mismatches = [i for i in indices if i not in a or i not in b
                        or a[i]["question_sha256"] != b[i]["question_sha256"]
                        or a[i]["lexical_scores"] != b[i]["lexical_scores"]
                        or a[i]["chunk_ids"] != b[i]["chunk_ids"]]
    def timings(rows):
        values = [row["elapsed_ms"] for row in rows.values()]
        return {"p50_ms": percentile(values, 0.50), "p95_ms": percentile(values, 0.95)}
    return {"identical_questions": len(indices) - len(mismatches),
            "total_questions": len(indices), "mismatched_indices": mismatches,
            "score_mismatched_indices": score_mismatches,
            "before": timings(a), "after": timings(b)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    def expanded_path(value: str) -> Path:
        return Path(value).expanduser()
    parser.add_argument("--questions", type=expanded_path)
    parser.add_argument("--out", type=expanded_path)
    parser.add_argument("--compare", nargs=2, type=expanded_path, metavar=("BEFORE", "AFTER"))
    args = parser.parse_args(argv)
    if args.compare:
        if args.questions or args.out:
            parser.error("--compare cannot be combined with --questions/--out")
    elif not args.questions or not args.out:
        parser.error("--questions and --out are required")
    # Dependency failures must not echo connection settings or question text.
    previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        if args.compare:
            report = compare(*(json.loads(path.read_text()) for path in args.compare))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return int(bool(report["mismatched_indices"] or report["score_mismatched_indices"]))
        questions = json.loads(args.questions.read_text())
        if not isinstance(questions, list) or not all(isinstance(q, str) for q in questions):
            print("questions must be a JSON array of strings", file=sys.stderr)
            return 2
        report = benchmark(questions)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:
        print(f"lexical_bench failed: {type(exc).__name__}", file=sys.stderr)
        return 2
    finally:
        logging.disable(previous_logging_disable)


if __name__ == "__main__":
    raise SystemExit(main())
