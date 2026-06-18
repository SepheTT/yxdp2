#!/usr/bin/env python3
"""Read-only retrieval index integrity check (PG + Qdrant, both sides).

Used by scripts/hospital-offline-verify.sh as the `retrieval_index_summary`
producer, and runnable standalone on a dev machine. Checks BOTH sides of the
retrieval stack:

  PG side:     kb_documents counts (parse_status / index_status /
               is_searchable), retrieval_chunks counts (total + source_scope
               ='kb'), and whether every searchable KB doc has chunks.
  Qdrant side: collection existence, total point count, kb-scoped point count
               (payload filter source_scope='kb'), and a PG-vs-Qdrant
               mismatch tolerance check.

Status contract (consumed by verify.sh):
  pass    - KB docs exist and chunks / Qdrant points line up.
  warn    - no KB docs at all (empty index is acceptable), OR docs are still
            in flight ("已入队/处理中未完成" must NEVER be reported as pass:
            parse_status in pending/running, index_status in queued/pending/
            running), OR counts mismatch beyond tolerance.
  fail    - KB docs exist but chunks or Qdrant points are missing, or any doc
            has parse_status='failed' / index_status='failed'.
  skipped - Qdrant unreachable, vector retrieval disabled, or the kb-scope
            point count failed even though the collection GET succeeded
            (reason given); PG-side failures still win over skipped.

Code facts this script relies on (do not "fix" without checking the worker):
  - kb_worker.py marks success as index_status='success' (NOT 'indexed'),
    failure as index_status='failed'; parse_status is
    pending/running/failed/success and index_status passes through
    queued/pending/running while the worker is processing.
  - scripts/reindex_kb.py enqueue resets parse_status='pending',
    index_status='queued' -> such docs are in-flight, not done.
  - Qdrant points carry payload source_scope; the same collection also stores
    run/case-scope points, so KB comparisons must filter source_scope='kb'
    (see backend/app/retrieval/vector_qdrant.py).

HARD RULES:
  - Strictly read-only: the PG session is forced READ ONLY; Qdrant access is
    GET /collections/<name> plus POST /points/count (a read API).
  - No secrets in the output: the DSN is password-masked; only counts, doc
    ids/titles and truncated error texts are emitted.
  - Exit code 0 = the check itself completed (even when status=fail);
    exit code 1 = the check crashed. verify.sh reads the `status` field.

Usage (inside the backend container, PYTHONPATH=/app):
    python scripts/check_retrieval_index_integrity.py [--output report.json]
Environment: PG_DSN, QDRANT_URL, QDRANT_COLLECTION (default
pharmacy_review_chunks), PG_SCHEMA (default public), VECTOR_BACKEND.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

REPORT_SCHEMA_VERSION = "retrieval-index-integrity/v1"

# warn when kb-scoped Qdrant points deviate from PG kb chunks by more than
# this ratio (stale points after re-chunking, partial upserts, ...).
MISMATCH_TOLERANCE_RATIO = 0.10
SAMPLE_LIMIT = 20

# In-flight (enqueued or actively processing) statuses. kb_worker.py sets
# parse_status='running' / index_status='running' while working; reindex_kb.py
# enqueues with parse_status='pending', index_status='queued'. None of these
# may ever count as done.
IN_FLIGHT_PARSE_STATUSES = ("pending", "running")
IN_FLIGHT_INDEX_STATUSES = ("queued", "pending", "running")

# Remediation prerequisites quoted in next_actions. Listed explicitly so the
# operator does not blindly reindex into a broken pipeline.
REINGEST_PREREQS = (
    "重建索引前提：KB 原始文件仍在 storage 卷内、kb-worker 容器运行中、"
    "Redis 可达、embedding 配置可用（EMBEDDING_API_BASE/EMBEDDING_MODEL_NAME）；"
    "扫描件/图片型 PDF 还需 OCR adapter 可用"
)
REINGEST_COMMAND = (
    "在 backend 容器内执行: python scripts/reindex_kb.py --all"
)
REINGEST_WAIT = (
    "重建为异步任务：等待目标 KB 文档 is_searchable=true 且 index_status='success' "
    "后复跑 verify.sh（入队 ≠ 完成）"
)


def _mask_dsn(dsn: str) -> str:
    masked = re.sub(r"://([^:/@]+):([^@]*)@", r"://\1:***@", dsn)
    masked = re.sub(r"(password\s*=\s*)[^\s]+", r"\1***", masked, flags=re.IGNORECASE)
    return masked


def _connect_read_only(dsn: str):
    import psycopg
    from psycopg.rows import dict_row

    conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=True)
    # Defense in depth: force the session read-only so even an accidental
    # write statement would be rejected by PostgreSQL.
    # NOTE: `conn.read_only = True` would be a no-op here - psycopg3 only
    # applies connection characteristics when it sends a BEGIN, and in
    # autocommit mode no BEGIN is ever issued. Set the session default
    # explicitly instead (keeps autocommit; every implicit transaction is
    # then READ ONLY).
    conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    return conn


def _safe_schema(raw: str) -> str:
    # Same identifier discipline as backend/app/retrieval/pg_fts.py.
    value = (raw or "public").strip()
    if not value or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        return "public"
    return value


# --------------------------------------------------------------------------
# PG side
# --------------------------------------------------------------------------

def collect_pg_summary(dsn: str, schema: str) -> dict:
    """Collect kb_documents / retrieval_chunks counts. Read-only."""
    import psycopg

    chunks_table = f"{schema}.retrieval_chunks"
    summary: dict = {
        "reachable": False,
        "dsn": _mask_dsn(dsn),
        "docs_total": 0,
        "docs_by_parse_status": {},
        "docs_by_index_status": {},
        "searchable_docs": 0,
        "pending_docs": 0,
        "pending_samples": [],
        "skipped_docs": 0,
        "skipped_samples": [],
        "failed_docs": 0,
        "failed_samples": [],
        "chunks_total": 0,
        "kb_chunks": 0,
        "chunks_table_exists": True,
        "searchable_docs_without_chunks": 0,
        "searchable_docs_without_chunks_samples": [],
        "error": None,
    }
    try:
        conn = _connect_read_only(dsn)
    except Exception as exc:  # noqa: BLE001 - report, do not crash
        summary["error"] = f"cannot connect to PostgreSQL: {exc}"
        return summary
    try:
        summary["reachable"] = True
        row = conn.execute("SELECT COUNT(*) AS n FROM kb_documents").fetchone()
        summary["docs_total"] = int(row["n"])
        for r in conn.execute(
            "SELECT COALESCE(parse_status, '') AS k, COUNT(*) AS n"
            " FROM kb_documents GROUP BY 1 ORDER BY 1"
        ).fetchall():
            summary["docs_by_parse_status"][r["k"] or "(null)"] = int(r["n"])
        for r in conn.execute(
            "SELECT COALESCE(index_status, '') AS k, COUNT(*) AS n"
            " FROM kb_documents GROUP BY 1 ORDER BY 1"
        ).fetchall():
            summary["docs_by_index_status"][r["k"] or "(null)"] = int(r["n"])
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM kb_documents WHERE is_searchable IS TRUE"
        ).fetchone()
        summary["searchable_docs"] = int(row["n"])

        # In-flight: enqueued by reindex_kb.py (index_status='queued'),
        # still parsing (parse_status='pending'/'running'), or actively
        # indexing (index_status='running'). Must never count as done.
        pending_rows = conn.execute(
            """
            SELECT doc_id, doc_title, parse_status, index_status
              FROM kb_documents
             WHERE parse_status = ANY(%s)
                OR index_status = ANY(%s)
             ORDER BY doc_id
            """,
            (list(IN_FLIGHT_PARSE_STATUSES), list(IN_FLIGHT_INDEX_STATUSES)),
        ).fetchall()
        summary["pending_docs"] = len(pending_rows)
        summary["pending_samples"] = [
            {
                "doc_id": r["doc_id"],
                "doc_title": str(r["doc_title"] or "")[:120],
                "parse_status": r["parse_status"],
                "index_status": r["index_status"],
            }
            for r in pending_rows[:SAMPLE_LIMIT]
        ]

        skipped_rows = conn.execute(
            """
            SELECT doc_id, doc_title, parse_status, index_status,
                   last_parse_error_text, last_index_error_text
              FROM kb_documents
             WHERE parse_status = 'skipped' OR index_status = 'skipped'
             ORDER BY doc_id
            """
        ).fetchall()
        summary["skipped_docs"] = len(skipped_rows)
        summary["skipped_samples"] = [
            {
                "doc_id": r["doc_id"],
                "doc_title": str(r["doc_title"] or "")[:120],
                "parse_status": r["parse_status"],
                "index_status": r["index_status"],
                "reason": str(
                    r["last_index_error_text"] or r["last_parse_error_text"] or ""
                )[:200],
            }
            for r in skipped_rows[:SAMPLE_LIMIT]
        ]

        failed_rows = conn.execute(
            """
            SELECT doc_id, doc_title, parse_status, index_status,
                   last_parse_error_text, last_index_error_text
              FROM kb_documents
             WHERE parse_status = 'failed' OR index_status = 'failed'
             ORDER BY doc_id
            """
        ).fetchall()
        summary["failed_docs"] = len(failed_rows)
        summary["failed_samples"] = [
            {
                "doc_id": r["doc_id"],
                "doc_title": str(r["doc_title"] or "")[:120],
                "parse_status": r["parse_status"],
                "index_status": r["index_status"],
                "last_error": str(
                    r["last_index_error_text"] or r["last_parse_error_text"] or ""
                )[:200],
            }
            for r in failed_rows[:SAMPLE_LIMIT]
        ]

        try:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM {chunks_table}"
            ).fetchone()
            summary["chunks_total"] = int(row["n"])
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM {chunks_table} WHERE source_scope = 'kb'"
            ).fetchone()
            summary["kb_chunks"] = int(row["n"])
            missing_rows = conn.execute(
                f"""
                SELECT d.doc_id, d.doc_title
                  FROM kb_documents d
                 WHERE d.is_searchable IS TRUE
                   AND NOT EXISTS (
                       SELECT 1 FROM {chunks_table} c
                        WHERE c.doc_id = d.doc_id AND c.source_scope = 'kb'
                   )
                 ORDER BY d.doc_id
                """
            ).fetchall()
            summary["searchable_docs_without_chunks"] = len(missing_rows)
            summary["searchable_docs_without_chunks_samples"] = [
                {
                    "doc_id": r["doc_id"],
                    "doc_title": str(r["doc_title"] or "")[:120],
                }
                for r in missing_rows[:SAMPLE_LIMIT]
            ]
        except psycopg.errors.UndefinedTable:
            # Fresh DB before the first index run: table is created lazily by
            # pg_fts.ensure_pg_schema. Equivalent to "no chunks at all".
            summary["chunks_table_exists"] = False
    except Exception as exc:  # noqa: BLE001
        summary["error"] = f"PG query failed: {exc}"
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return summary


# --------------------------------------------------------------------------
# Qdrant side (plain HTTP API; QDRANT_URL env)
# --------------------------------------------------------------------------

def _qdrant_request(url: str, payload: dict | None = None, timeout: int = 10):
    data = None
    headers = {"Content-Type": "application/json"}
    # Send the Qdrant API key when configured (compose passes QDRANT_API_KEY to
    # the backend). Without it, an auth-enabled Qdrant returns 401/403 and the
    # integrity check would otherwise silently skip the vector side.
    api_key = os.environ.get("QDRANT_API_KEY", "").strip()
    if api_key:
        headers["api-key"] = api_key
    method = "GET"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def collect_qdrant_summary(qdrant_url: str, collection: str, vector_backend: str) -> dict:
    summary: dict = {
        "enabled": True,
        "reachable": False,
        "url": qdrant_url,
        "collection": collection,
        "collection_exists": False,
        "points_total": None,
        "kb_points": None,
        "error": None,
    }
    if vector_backend != "qdrant" or not qdrant_url:
        summary["enabled"] = False
        summary["error"] = (
            f"vector retrieval disabled (VECTOR_BACKEND={vector_backend or 'unset'},"
            f" QDRANT_URL={'set' if qdrant_url else 'unset'})"
        )
        return summary
    base = qdrant_url.rstrip("/")
    try:
        status, data = _qdrant_request(f"{base}/collections/{collection}")
        summary["reachable"] = True
        result = data.get("result") if isinstance(data, dict) else {}
        if isinstance(result, dict):
            summary["collection_exists"] = True
            summary["points_total"] = int(result.get("points_count") or 0)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # Qdrant answered: server up, collection missing.
            summary["reachable"] = True
            summary["collection_exists"] = False
        elif exc.code in (401, 403):
            summary["error"] = (
                f"Qdrant auth failed (HTTP {exc.code}); set QDRANT_API_KEY so the "
                "integrity check can read the collection"
            )
            return summary
        else:
            summary["error"] = f"Qdrant HTTP {exc.code} on GET /collections/{collection}"
            return summary
    except Exception as exc:  # noqa: BLE001
        summary["error"] = f"cannot reach Qdrant at {qdrant_url}: {exc}"
        return summary

    if summary["collection_exists"]:
        try:
            # KB-scoped exact count: the collection also holds run/case-scope
            # points, so the PG comparison must filter source_scope='kb'.
            status, data = _qdrant_request(
                f"{base}/collections/{collection}/points/count",
                {
                    "filter": {
                        "must": [
                            {"key": "source_scope", "match": {"value": "kb"}}
                        ]
                    },
                    "exact": True,
                },
            )
            result = data.get("result") if isinstance(data, dict) else {}
            if isinstance(result, dict):
                summary["kb_points"] = int(result.get("count") or 0)
        except Exception as exc:  # noqa: BLE001
            summary["error"] = f"Qdrant kb-scope count failed: {exc}"
    return summary


# --------------------------------------------------------------------------
# Judgment matrix (pure function; unit-tested with mock summaries)
# --------------------------------------------------------------------------

def decide(pg: dict, qdrant: dict) -> tuple[str, list[str], list[str]]:
    """Map (pg_summary, qdrant_summary) -> (status, reasons, next_actions).

    Priority: fail > skipped (qdrant unreachable/disabled) > warn > pass.
    """
    reasons: list[str] = []
    next_actions: list[str] = []
    failed = False
    skipped = False
    warned = False

    def _fail(reason: str) -> None:
        nonlocal failed
        failed = True
        reasons.append(reason)

    def _warn(reason: str) -> None:
        nonlocal warned
        warned = True
        reasons.append(reason)

    def _need_reingest() -> None:
        for action in (REINGEST_PREREQS, REINGEST_COMMAND, REINGEST_WAIT):
            if action not in next_actions:
                next_actions.append(action)

    if not pg.get("reachable"):
        _fail(f"PostgreSQL unreachable, cannot verify index: {pg.get('error')}")
        next_actions.append("检查 postgres 容器与 PG_DSN 后复跑 verify.sh")
        return "fail", reasons, next_actions
    if pg.get("error"):
        _fail(f"PG-side check incomplete: {pg.get('error')}")
        next_actions.append("排查 PG 查询失败原因后复跑 verify.sh")
        return "fail", reasons, next_actions

    docs_total = int(pg.get("docs_total") or 0)
    searchable = int(pg.get("searchable_docs") or 0)
    kb_chunks = int(pg.get("kb_chunks") or 0)
    pending = int(pg.get("pending_docs") or 0)
    failed_docs = int(pg.get("failed_docs") or 0)
    missing_chunk_docs = int(pg.get("searchable_docs_without_chunks") or 0)

    # ---- PG-side findings -------------------------------------------------
    if failed_docs > 0:
        _fail(
            f"{failed_docs} 个 KB 文档 parse_status/index_status='failed'"
            "（排查 embedding 配置、OCR adapter、kb-worker 日志）"
        )
        next_actions.append(
            "排查失败文档: docker compose logs kb-worker；确认 embedding/OCR 配置后重建索引"
        )
        _need_reingest()
    if docs_total == 0:
        _warn("没有 KB 文档：索引为空可接受（如本次交付包含 KB，需先完成导入与重建索引）")
    else:
        if missing_chunk_docs > 0:
            _fail(
                f"{missing_chunk_docs} 个 is_searchable=true 的 KB 文档在 retrieval_chunks"
                "（source_scope='kb'）中没有任何 chunk"
            )
            _need_reingest()
        if searchable > 0 and kb_chunks == 0:
            _fail(
                f"有 {searchable} 个可检索 KB 文档但 retrieval_chunks 中没有 kb chunk"
                + ("" if pg.get("chunks_table_exists", True) else "（retrieval_chunks 表不存在）")
            )
            _need_reingest()
        if pending > 0:
            # Enqueued-but-not-finished must never pass.
            _warn(
                f"{pending} 个 KB 文档已入队但尚未完成"
                "（parse_status in ('pending','running') 或"
                " index_status in ('queued','pending','running')）；"
                "入队 ≠ 完成，不能视为部署就绪"
            )
            if REINGEST_WAIT not in next_actions:
                next_actions.append(REINGEST_WAIT)

    # ---- Qdrant-side findings ---------------------------------------------
    if not qdrant.get("enabled"):
        skipped = True
        reasons.append(f"Qdrant 检查跳过: {qdrant.get('error')}")
    elif not qdrant.get("reachable"):
        # Qdrant is the configured vector backend but we could not verify it
        # (unreachable, auth failure, error). If there are searchable KB docs
        # that REQUIRE vectors, an unverifiable Qdrant must FAIL, not silently
        # skip - otherwise verify passes while vector retrieval may be broken.
        if docs_total > 0 and searchable > 0:
            _fail(
                f"Qdrant 是向量后端但无法验证（{qdrant.get('error')}），"
                f"且存在 {searchable} 个可检索 KB 文档；无法证明向量索引完好"
            )
            next_actions.append(
                "检查 qdrant 容器、QDRANT_URL 与 QDRANT_API_KEY（鉴权）后复跑 verify.sh"
            )
        else:
            skipped = True
            reasons.append(f"Qdrant 不可达: {qdrant.get('error')}")
            next_actions.append("检查 qdrant 容器与 QDRANT_URL 后复跑 verify.sh")
    elif docs_total > 0 and searchable > 0:
        kb_points = qdrant.get("kb_points")
        if not qdrant.get("collection_exists"):
            _fail(
                f"Qdrant collection '{qdrant.get('collection')}' 不存在但存在可检索 KB 文档"
            )
            _need_reingest()
        elif kb_points is None and qdrant.get("error"):
            # Collection GET succeeded but the kb-scope count call failed
            # (timeout, transient error, ...). The point count is unknown,
            # not proven missing - attribute the error instead of failing.
            skipped = True
            reasons.append(
                f"Qdrant kb-scope 点数未知，检查跳过: {qdrant.get('error')}"
            )
            next_actions.append("排查 Qdrant count 超时/负载后复跑 verify.sh")
        elif kb_chunks > 0 and (kb_points is None or int(kb_points) == 0):
            _fail(
                f"PG 中有 {kb_chunks} 个 kb chunk，但 Qdrant kb-scope points="
                f"{kb_points if kb_points is not None else 'unknown'}"
            )
            _need_reingest()
        elif kb_points is not None and kb_chunks > 0:
            diff = abs(int(kb_points) - kb_chunks)
            tolerance = max(1, int(kb_chunks * MISMATCH_TOLERANCE_RATIO))
            if diff > tolerance:
                _warn(
                    f"PG kb chunks={kb_chunks} 与 Qdrant kb points={kb_points} 明显不匹配"
                    f"（差 {diff} > 容差 {tolerance}），可能存在部分索引失败或陈旧向量"
                )
                _need_reingest()

    if failed:
        return "fail", reasons, next_actions
    if skipped:
        return "skipped", reasons, next_actions
    if warned:
        return "warn", reasons, next_actions
    reasons.append(
        f"KB docs={docs_total} (searchable={searchable}), kb chunks={kb_chunks},"
        f" Qdrant kb points={qdrant.get('kb_points')}"
    )
    return "pass", reasons, next_actions


def build_report(pg_dsn: str, qdrant_url: str, collection: str, schema: str,
                 vector_backend: str) -> dict:
    pg = collect_pg_summary(pg_dsn, schema)
    qdrant = collect_qdrant_summary(qdrant_url, collection, vector_backend)
    status, reasons, next_actions = decide(pg, qdrant)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "status": status,
        "reasons": reasons,
        "next_actions": next_actions,
        "pg": pg,
        "qdrant": qdrant,
        "mismatch_tolerance_ratio": MISMATCH_TOLERANCE_RATIO,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pg-dsn", default=os.environ.get("PG_DSN", ""))
    parser.add_argument("--qdrant-url", default=os.environ.get("QDRANT_URL", ""))
    parser.add_argument(
        "--collection",
        default=os.environ.get("QDRANT_COLLECTION", "").strip() or "pharmacy_review_chunks",
    )
    parser.add_argument("--pg-schema", default=os.environ.get("PG_SCHEMA", "public"))
    parser.add_argument(
        "--vector-backend",
        default=(os.environ.get("VECTOR_BACKEND", "qdrant").strip().lower() or "qdrant"),
    )
    parser.add_argument("--output", default="-", help="output path, '-' for stdout")
    args = parser.parse_args()

    if not args.pg_dsn:
        print("[retrieval-index] PG_DSN is not set (env or --pg-dsn)", file=sys.stderr)
        return 1

    report = build_report(
        args.pg_dsn,
        args.qdrant_url.strip(),
        args.collection,
        _safe_schema(args.pg_schema),
        args.vector_backend,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.output == "-":
        print(rendered)
    else:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(rendered + "\n")
        print(f"[retrieval-index] status={report['status']} report written: {args.output}",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
