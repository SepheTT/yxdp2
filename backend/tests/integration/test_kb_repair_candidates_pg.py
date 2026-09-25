"""Real PostgreSQL coverage for KB repair candidate filtering.

Run with:
    KB_REPAIR_PG_INTEGRATION=1 python3 -m unittest \
        backend.tests.integration.test_kb_repair_candidates_pg -v
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import unittest
import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PG_DSN = os.environ.get(
    "PG_DSN",
    DEFAULT_TEST_PG_DSN,
)
RUN_INTEGRATION = os.environ.get("KB_REPAIR_PG_INTEGRATION", "") == "1"


def _pg_available() -> bool:
    if not RUN_INTEGRATION:
        return False
    try:
        import psycopg

        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _dsn_with_search_path(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


@unittest.skipUnless(
    _pg_available(),
    "Set KB_REPAIR_PG_INTEGRATION=1 + PG available",
)
class TestKbRepairCandidateQueriesPg(unittest.TestCase):
    def setUp(self) -> None:
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        self.schema = f"test_kb_repair_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(PG_DSN, autocommit=True) as admin_conn:
            admin_conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.conn = psycopg.connect(
            _dsn_with_search_path(PG_DSN, self.schema),
            row_factory=dict_row,
        )
        self.conn.execute(
            """
            CREATE TABLE files (
              file_id TEXT PRIMARY KEY,
              lifecycle_status TEXT,
              storage_backend TEXT,
              storage_status TEXT
            );
            CREATE TABLE kb_documents (
              doc_id TEXT PRIMARY KEY,
              source_file_id TEXT REFERENCES files(file_id),
              parse_status TEXT NOT NULL,
              index_status TEXT NOT NULL,
              active_job_id TEXT,
              created_at TIMESTAMPTZ NOT NULL,
              status_updated_at TIMESTAMPTZ
            );
            CREATE TABLE kb_chunks (
              kb_chunk_id TEXT PRIMARY KEY,
              doc_id TEXT NOT NULL REFERENCES kb_documents(doc_id)
            );
            """
        )

    def tearDown(self) -> None:
        import psycopg
        from psycopg import sql

        self.conn.close()
        with psycopg.connect(PG_DSN, autocommit=True) as admin_conn:
            admin_conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema))
            )

    def _insert_file(
        self,
        name: str,
        *,
        backend: str = "local",
        status: str = "available",
        lifecycle: str = "active",
    ) -> str:
        file_id = f"file-{name}"
        self.conn.execute(
            "INSERT INTO files VALUES (%s, %s, %s, %s)",
            (file_id, lifecycle, backend, status),
        )
        return file_id

    def _insert_doc(
        self,
        name: str,
        *,
        source_file_id: str | None,
        parse_status: str = "failed",
        index_status: str = "failed",
        active_job_id: str | None = None,
        age_minutes: int = 60,
        created_offset: int = 0,
    ) -> str:
        doc_id = f"doc-{name}"
        self.conn.execute(
            """
            INSERT INTO kb_documents(
              doc_id, source_file_id, parse_status, index_status, active_job_id,
              created_at, status_updated_at
            ) VALUES (
              %s, %s, %s, %s, %s,
              NOW() - (%s * INTERVAL '1 minute'),
              NOW() - (%s * INTERVAL '1 minute')
            )
            """,
            (
                doc_id,
                source_file_id,
                parse_status,
                index_status,
                active_job_id,
                1000 - created_offset,
                age_minutes,
            ),
        )
        return doc_id

    def test_full_parse_queries_filter_distribution_rows_and_page_past_unknowns(self) -> None:
        from app.services.kb_service import (
            KB_REPAIR_CANDIDATE_BATCH_SIZE,
            _fetch_no_chunk_repair_candidates,
            _fetch_orphan_repair_candidates,
            _iter_repair_candidates,
        )

        seed = self._insert_doc("seed", source_file_id=None)
        virtual = self._insert_doc(
            "virtual",
            source_file_id=self._insert_file("virtual", backend="virtual"),
        )
        inactive = self._insert_doc(
            "inactive",
            source_file_id=self._insert_file("inactive", lifecycle="deleted"),
        )
        missing = self._insert_doc(
            "missing",
            source_file_id=self._insert_file("missing", status="missing"),
        )
        unknown_docs = []
        for index in range(KB_REPAIR_CANDIDATE_BATCH_SIZE + 5):
            unknown_docs.append(
                self._insert_doc(
                    f"unknown-{index}",
                    source_file_id=self._insert_file(f"unknown-{index}", status="unknown"),
                    created_offset=index,
                )
            )
        valid = self._insert_doc(
            "valid",
            source_file_id=self._insert_file("valid"),
            created_offset=KB_REPAIR_CANDIDATE_BATCH_SIZE + 10,
        )
        orphan = self._insert_doc(
            "orphan",
            source_file_id=self._insert_file("orphan"),
            parse_status="pending",
            active_job_id=None,
        )

        no_chunk_ids = {
            row["doc_id"]
            for row in _iter_repair_candidates(
                self.conn,
                _fetch_no_chunk_repair_candidates,
            )
        }
        orphan_ids = {
            row["doc_id"]
            for row in _fetch_orphan_repair_candidates(
                self.conn,
                KB_REPAIR_CANDIDATE_BATCH_SIZE,
            )
        }

        self.assertNotIn(seed, no_chunk_ids)
        self.assertNotIn(virtual, no_chunk_ids)
        self.assertNotIn(inactive, no_chunk_ids)
        self.assertNotIn(missing, no_chunk_ids)
        self.assertTrue(set(unknown_docs).issubset(no_chunk_ids))
        self.assertIn(valid, no_chunk_ids)
        self.assertEqual(orphan_ids, {orphan})

    def test_stale_query_keeps_reindex_only_but_filters_parse_without_local_source(self) -> None:
        from app.services.kb_service import _fetch_stale_repair_candidates

        reindex_only = self._insert_doc(
            "reindex-only",
            source_file_id=None,
            parse_status="success",
            index_status="running",
        )
        parse_with_source = self._insert_doc(
            "parse-with-source",
            source_file_id=self._insert_file("parse-with-source"),
            parse_status="running",
            index_status="queued",
        )
        parse_seed = self._insert_doc(
            "parse-seed",
            source_file_id=None,
            parse_status="running",
            index_status="queued",
        )
        parse_missing = self._insert_doc(
            "parse-missing",
            source_file_id=self._insert_file("parse-missing", status="missing"),
            parse_status="running",
            index_status="queued",
        )

        ids = {
            row["doc_id"]
            for row in _fetch_stale_repair_candidates(self.conn, 200)
        }

        self.assertIn(reindex_only, ids)
        self.assertIn(parse_with_source, ids)
        self.assertNotIn(parse_seed, ids)
        self.assertNotIn(parse_missing, ids)


if __name__ == "__main__":
    unittest.main()
