from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.database import close_pool, execute, fetch_all, fetch_one, get_conn, init_db, utc_now_iso

if "arq" not in sys.modules:
    sys.modules["arq"] = types.ModuleType("arq")
if "arq.connections" not in sys.modules:
    connections = types.ModuleType("arq.connections")

    class RedisSettings:  # pragma: no cover - simple import stub
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

        @classmethod
        def from_dsn(cls, dsn: str):
            return cls(dsn=dsn)

    async def create_pool(*args, **kwargs):  # pragma: no cover - patched in tests
        raise RuntimeError("create_pool should be patched in tests")

    connections.RedisSettings = RedisSettings  # type: ignore[attr-defined]
    connections.create_pool = create_pool  # type: ignore[attr-defined]
    sys.modules["arq.connections"] = connections
    sys.modules["arq"].connections = connections  # type: ignore[attr-defined]
elif not hasattr(sys.modules["arq.connections"], "create_pool"):
    async def create_pool(*args, **kwargs):  # pragma: no cover - patched in tests
        raise RuntimeError("create_pool should be patched in tests")

    sys.modules["arq.connections"].create_pool = create_pool  # type: ignore[attr-defined]

if not hasattr(sys.modules["arq"], "connections"):
    sys.modules["arq"].connections = sys.modules["arq.connections"]  # type: ignore[attr-defined]
if not hasattr(sys.modules["arq"], "cron"):
    sys.modules["arq"].cron = lambda *args, **kwargs: ("cron", args, kwargs)  # type: ignore[attr-defined]

if "arq.constants" not in sys.modules:
    constants = types.ModuleType("arq.constants")
    constants.default_queue_name = "arq:queue"  # type: ignore[attr-defined]
    sys.modules["arq.constants"] = constants

import app.worker  # noqa: E402,F401 - ensure patch("app.worker.*") resolves after arq stubs.


def _insert_review_case(conn, case_id: str) -> None:
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO review_cases(
          case_id, case_name, patient_id_masked, source_type, visit_date, patient_context_json,
          owner_user_id, department_id, case_status, case_version, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            case_id,
            f"case-{case_id[:8]}",
            "P-TEST",
            "inpatient",
            None,
            "{}",
            "test-worker-idempotency",
            None,
            "active",
            1,
            now,
        ),
    )


def _insert_case_file(conn, case_id: str, file_id: str) -> None:
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO files(
          file_id, original_name, stored_path, storage_backend, storage_key, storage_status,
          file_sha256, file_size_bytes, owner_user_id, source_channel, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            file_id,
            "worker-test.pdf",
            f"/tmp/{file_id}.pdf",
            "local",
            f"uploads/{file_id}.pdf",
            "available",
            "sha",
            1,
            "test-worker-idempotency",
            "test_fixture",
            now,
        ),
    )
    execute(
        conn,
        """
        INSERT INTO review_case_files(case_file_id, case_id, file_id, file_order, created_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (str(uuid.uuid4()), case_id, file_id, 1, now),
    )


def _insert_skill(conn, skill_id: str, *, capability_type: str = "chart_qc") -> None:
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO skills(
          skill_id, skill_name, skill_code, skill_category, applicable_review_type,
          skill_scope, capability_type, status, created_at, updated_at, execution_profile
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (skill_id) DO NOTHING
        """,
        (
            skill_id,
            f"skill-{skill_id[:8]}",
            f"code-{skill_id[:8]}",
            "test",
            f"{capability_type}_case_review",
            "case",
            capability_type,
            "published",
            now,
            now,
            "medical_strict",
        ),
    )


def _insert_review_run(
    conn,
    run_id: str,
    case_id: str,
    *,
    status: str = "queued",
    selected_skills: list[dict] | None = None,
) -> None:
    now = utc_now_iso()
    selected_skill_ids = [str(item.get("skill_id")) for item in (selected_skills or []) if item.get("skill_id")]
    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
          department_id, approval_status, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            json.dumps([]),
            json.dumps(selected_skill_ids),
            json.dumps(selected_skills or []),
            "case",
            selected_skill_ids[0] if len(selected_skill_ids) == 1 else None,
            status,
            "normal",
            json.dumps({}),
            "medical_strict",
            1,
            "test-worker-idempotency",
            "user",
            None,
            "none",
            now,
        ),
    )


def _cleanup_review_fixture(run_id: str, case_id: str, file_id: str | None = None) -> None:
    with get_conn() as conn:
        execute(
            conn,
            "DELETE FROM evidence_links WHERE finding_id IN (SELECT finding_id FROM findings WHERE run_id = %s)",
            (run_id,),
        )
        execute(conn, "DELETE FROM review_run_events WHERE run_id = %s", (run_id,))
        execute(conn, "DELETE FROM findings WHERE run_id = %s", (run_id,))
        execute(conn, "DELETE FROM audit_runs WHERE run_id = %s", (run_id,))
        execute(conn, "DELETE FROM case_structured_facts WHERE case_id = %s", (case_id,))
        execute(conn, "DELETE FROM review_runs WHERE run_id = %s", (run_id,))
        execute(conn, "DELETE FROM review_case_files WHERE case_id = %s", (case_id,))
        execute(conn, "DELETE FROM review_cases WHERE case_id = %s", (case_id,))
        if file_id is not None:
            execute(conn, "DELETE FROM files WHERE file_id = %s", (file_id,))
        conn.commit()


def tearDownModule() -> None:
    close_pool()














class TestReviewWorkflowFailureSmokeDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()





class TestReviewRunJanitorDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()



class TestReviewWorkerFailureRecoveryDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()






    def test_ensure_initial_case_skill_runs_resets_running_retry_attempt(self) -> None:
        from app.skill_runtime.orchestrator import ensure_initial_case_skill_runs

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        skill_a = f"skill-a-{uuid.uuid4()}"
        selected_skills = [
            {
                "skill_id": skill_a,
                "skill_version_id": "sv-a",
                "version_label": "A v1",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
            },
        ]

        with get_conn() as conn:
            _insert_skill(conn, skill_a, capability_type="chart_qc")
            _insert_review_case(conn, case_id)
            _insert_review_run(conn, run_id, case_id, selected_skills=selected_skills)
            execute(
                conn,
                """
                INSERT INTO qc_run(
                  qc_run_id, review_run_id, run_type, skill_id, capability_type,
                  status, sequence_no, attempt_no, is_active, superseded_by
                ) VALUES
                  (%s, %s, 'full', %s, 'chart_qc', 'failed', 0, 1, FALSE, %s),
                  (%s, %s, 'full', %s, 'chart_qc', 'running', 0, 2, TRUE, NULL)
                """,
                (
                    f"{run_id}::{skill_a}::attempt-1",
                    run_id,
                    skill_a,
                    f"{run_id}::{skill_a}::attempt-2",
                    f"{run_id}::{skill_a}::attempt-2",
                    run_id,
                    skill_a,
                ),
            )
            conn.commit()

        try:
            with get_conn() as conn:
                rows = ensure_initial_case_skill_runs(conn, run_id, selected_skills, catalog_hash="hash-1")
                conn.commit()
                retry_row = fetch_one(
                    conn,
                    """
                    SELECT status, error_text
                    FROM case_skill_run
                    WHERE review_run_id = %s
                      AND skill_id = %s
                      AND attempt_no = 2
                    """,
                    (run_id, skill_a),
                )

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["attempt_no"], 2)
            self.assertEqual(retry_row["status"], "pending")
            self.assertEqual(retry_row["error_text"], "worker_restart_resume")
        finally:
            _cleanup_review_fixture(run_id, case_id)
            with get_conn() as conn:
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_a,))
                conn.commit()


if __name__ == "__main__":
    unittest.main()
