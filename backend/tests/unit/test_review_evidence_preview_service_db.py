from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import unittest
import uuid

import psycopg
from psycopg.rows import dict_row

from app.core.database import init_db, utc_now_iso
from app.services.review_evidence_preview_service import record_review_document_access

PG_DSN = os.environ.get("PG_DSN", DEFAULT_TEST_PG_DSN)


def _pg_available() -> bool:
    try:
        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


@unittest.skipUnless(
    os.environ.get("RUN_DB_TESTS", "").lower() in {"1", "true", "yes"} and _pg_available(),
    "Skipped: set RUN_DB_TESTS=1 and ensure PostgreSQL is available",
)
class TestReviewEvidencePreviewServiceDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("PG_DSN", PG_DSN)
        init_db()

    def test_failed_audit_insert_does_not_abort_outer_transaction(self) -> None:
        run_id = f"review-audit-savepoint-{uuid.uuid4()}"
        access_id = str(uuid.uuid4())

        try:
            with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
                conn.execute(
                    """
                    INSERT INTO review_document_access_log(
                      access_id, run_id, user_id, client_ip, user_agent, evidence_id,
                      source_kind, source_id, source_chunk_id, requested_page_no,
                      access_type, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        access_id,
                        run_id,
                        "viewer-preexisting",
                        "127.0.0.1",
                        "pytest",
                        None,
                        "case",
                        "file-existing",
                        None,
                        2,
                        "meta",
                        utc_now_iso(),
                    ),
                )

                record_review_document_access(
                    conn,
                    run_id=run_id,
                    user_id="viewer-failing",
                    source_kind="case",
                    source_id="file-failing",
                    access_type="download",
                    requested_page_no="not-an-integer",  # type: ignore[arg-type]
                )

                conn.commit()

            with psycopg.connect(PG_DSN, row_factory=dict_row) as verify_conn:
                rows = verify_conn.execute(
                    """
                    SELECT user_id, source_id, requested_page_no, access_type
                    FROM review_document_access_log
                    WHERE run_id = %s
                    ORDER BY created_at ASC
                    """,
                    (run_id,),
                ).fetchall()

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["user_id"], "viewer-preexisting")
            self.assertEqual(rows[0]["source_id"], "file-existing")
            self.assertEqual(rows[0]["requested_page_no"], 2)
            self.assertEqual(rows[0]["access_type"], "meta")
        finally:
            with psycopg.connect(PG_DSN, row_factory=dict_row) as cleanup_conn:
                cleanup_conn.execute(
                    "DELETE FROM review_document_access_log WHERE run_id = %s",
                    (run_id,),
                )
                cleanup_conn.commit()
