from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestQcRunOverlaySchema(unittest.TestCase):
    def test_qc_run_overlay_has_unique_review_run_and_no_lifecycle_duplicates(self):
        from app.core.database_pg import qc_run

        self.assertIn("review_run_id", qc_run.c.keys())
        self.assertIn("run_type", qc_run.c.keys())
        self.assertIn("schema_version", qc_run.c.keys())

        unique_names = {constraint.name for constraint in qc_run.constraints if getattr(constraint, "name", None)}
        self.assertIn("uq_qc_run_review_run_id", unique_names)
        self.assertIn("qc_run_type_ck", unique_names)

        forbidden = {"status", "started_at", "ended_at", "duration_ms", "final_outcome"}
        self.assertEqual(set(qc_run.c.keys()) & forbidden, set())

    def test_qc_run_type_check_rejects_invalid_literal_in_db_sql(self):
        from app.core.database_pg import qc_run

        check = next(
            constraint for constraint in qc_run.constraints if getattr(constraint, "name", None) == "qc_run_type_ck"
        )
        self.assertIn("formal", str(check.sqltext))
        self.assertIn("replay", str(check.sqltext))
        self.assertNotIn("finalize_run", str(check.sqltext))

    def test_qc_run_type_check_rejects_invalid_literal_in_postgres(self):
        try:
            import psycopg
        except Exception as exc:  # pragma: no cover - dependency should exist in CI
            self.skipTest(f"psycopg unavailable: {exc}")

        from app.core.database_pg import qc_run

        dsn = os.environ.get("PG_DSN", "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
        try:
            conn = psycopg.connect(dsn, autocommit=True)
        except Exception as exc:
            self.skipTest(f"postgres unavailable: {exc}")

        check = next(
            constraint for constraint in qc_run.constraints if getattr(constraint, "name", None) == "qc_run_type_ck"
        )
        try:
            conn.execute("DROP TABLE IF EXISTS test_qc_run_check")
            conn.execute(
                f"""
                CREATE TABLE test_qc_run_check (
                    qc_run_id TEXT PRIMARY KEY,
                    review_run_id TEXT NOT NULL,
                    run_type TEXT NOT NULL,
                    CONSTRAINT test_qc_run_type_ck CHECK ({check.sqltext})
                )
                """
            )
            with self.assertRaises(Exception):
                conn.execute(
                    """
                    INSERT INTO test_qc_run_check(qc_run_id, review_run_id, run_type)
                    VALUES (%s, %s, %s)
                    """,
                    ("qc-run-1", "review-run-1", "finalize_run"),
                )
        finally:
            conn.execute("DROP TABLE IF EXISTS test_qc_run_check")
            conn.close()


if __name__ == "__main__":
    unittest.main()
