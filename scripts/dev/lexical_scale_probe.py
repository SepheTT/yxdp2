#!/usr/bin/env python3
"""Read-only KB lexical benchmark and EXPLAIN; uses process PG_DSN only."""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch


def plan_nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from plan_nodes(child)


def probe(query: str, *, top: int = 36, limit: int = 180,
          prioritize: bool = True, facets: bool = False,
          title_context: bool = False) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from app.core import config
    # No application startup, dotenv, models, DDL, or credential-file fallback.
    with patch.object(config, "_load_env_file", side_effect=RuntimeError("env file loading disabled")):
        import psycopg
        from psycopg.rows import dict_row
        from app.retrieval import pg_fts, pg_qdrant_stack as stack

        dsn = os.environ["PG_DSN"]
        settings = SimpleNamespace(pg_dsn=dsn, pg_schema=os.environ.get("PG_SCHEMA") or "public")
        with psycopg.connect(dsn, passfile="/dev/null", row_factory=dict_row,
                             options="-c default_transaction_read_only=on",
                             connect_timeout=5) as conn, patch.object(pg_fts, "get_settings", return_value=settings):
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            docs = [r["doc_id"] for r in conn.execute(
                "SELECT DISTINCT doc_id FROM retrieval_chunks "
                "WHERE lifecycle_status='active' AND is_searchable")]
            captures = []

            class Capture:
                info = conn.info
                def cursor(self):
                    return self
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def execute(self, sql, params=None):
                    if sql.lstrip().startswith("WITH query_input"):
                        captures.append((sql, params))
                    self.cur = conn.execute(sql, params)
                    return self
                def fetchall(self):
                    return self.cur.fetchall()

            trace = {}
            started = time.perf_counter()
            hits = stack.search_kb_hybrid(
                query=query, doc_ids=docs, top_k=top, candidate_pool_multiplier=limit // top,
                conn=Capture(), semantic_enabled=False, prioritize_query_terms=prioritize,
                query_facet_ranking=facets, query_title_context=title_context,
                deadline_monotonic=time.monotonic() + 60, retrieval_trace=trace)
            elapsed_ms = (time.perf_counter() - started) * 1000
            plans = []
            for sql, params in captures:
                plan = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()["QUERY PLAN"][0]
                nodes = list(plan_nodes(plan["Plan"]))
                details = {"execution_ms": plan["Execution Time"], "jit": plan.get("JIT"),
                           "stages": [{"stage": n["Subplan Name"][4:], "rows": n["Actual Rows"],
                                       "loops": n["Actual Loops"], "inclusive_ms": n["Actual Total Time"],
                                       "temp_written_blocks": n.get("Temp Written Blocks", 0)}
                                      for n in nodes if n.get("Subplan Name", "").startswith("CTE ")],
                           "scans": [{k: n[k] for k in (
                               "Node Type", "Relation Name", "Index Name", "Index Cond", "Actual Rows",
                               "Actual Loops", "Rows Removed by Filter", "Heap Fetches", "Exact Heap Blocks",
                               "Lossy Heap Blocks") if k in n}
                                     for n in nodes if "Relation Name" in n or "Index Name" in n]}
                # Additional diagnostics run after the timed search, in the same snapshot.
                if "selected_terms AS MATERIALIZED" in sql:
                    prefix = sql[:sql.index("), selected_terms AS MATERIALIZED")] + ") "
                    details["term_probes"] = conn.execute(prefix + """
                        SELECT term_query::text AS condition, raw_count,
                               cardinality(ids) AS eligible_rows FROM term_probes
                        ORDER BY raw_count, term_query::text
                    """, params[:prefix.count("%s")]).fetchall()
                plans.append(details)
            return {"elapsed_ms": elapsed_ms, "scope_documents": len(docs),
                    "lexical_sql_ms": trace.get("lexical_ms"),
                    "database": conn.info.dbname, "retrieval_module": str(Path(pg_fts.__file__).resolve()),
                    "candidate_limit": limit, "returned_results": len(hits),
                    "explain_runs": plans,
                    "top": [{"chunk_id": h["chunk_id"], "title": h.get("doc_title"),
                             "score": h.get("_lexical_score")} for h in hits]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--limit", type=int, default=180)
    parser.add_argument("--top", type=int, default=36)
    parser.add_argument("--no-prioritize", action="store_false", dest="prioritize")
    parser.add_argument("--prioritize", action="store_true", dest="prioritize", default=True)
    parser.add_argument("--facets", action="store_true")
    parser.add_argument("--title-context", action="store_true")
    args = parser.parse_args(argv)
    if not 40 <= args.limit <= 360 or args.top <= 0 or args.limit % args.top:
        parser.error("--limit must be 40..360 and an integer multiple of --top")
    logging.disable(logging.CRITICAL)
    try:
        print(json.dumps(probe(args.query, top=args.top, limit=args.limit,
                               prioritize=args.prioritize, facets=args.facets,
                               title_context=args.title_context), ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        # Never echo a connection string or exception message containing one.
        print(f"lexical_scale_probe failed: {type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
