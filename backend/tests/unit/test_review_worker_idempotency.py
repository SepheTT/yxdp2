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


class TestClaimReviewRunForExecution(unittest.TestCase):
    @patch("app.services.review_service.fetch_one")
    def test_claim_review_run_for_execution_marks_queued_run_running(self, mock_fetch_one):
        from app.services.review_service import claim_review_run_for_execution

        conn = MagicMock()
        mock_fetch_one.return_value = {
            "status": "running",
            "engine_profile": "medical_strict",
            "started_at": "2026-04-16T01:00:00+00:00",
        }

        result = claim_review_run_for_execution(conn, "run-1")

        self.assertEqual(result["claimed"], True)
        self.assertEqual(result["status"], "running")
        self.assertEqual(result["engine_profile"], "medical_strict")
        conn.commit.assert_called_once()
        first_query = mock_fetch_one.call_args_list[0].args[1]
        self.assertIn("UPDATE review_runs", first_query)
        self.assertIn("cancel_requested_at IS NULL", first_query)

    @patch("app.services.review_service.fetch_one")
    def test_claim_review_run_for_execution_skips_non_queued_run(self, mock_fetch_one):
        from app.services.review_service import claim_review_run_for_execution

        conn = MagicMock()
        mock_fetch_one.side_effect = [
            None,
            {
                "status": "running",
                "engine_profile": "medical_strict",
                "started_at": "2026-04-16T01:00:00+00:00",
            },
        ]

        result = claim_review_run_for_execution(conn, "run-1")

        self.assertEqual(result["claimed"], False)
        self.assertEqual(result["status"], "running")
        conn.commit.assert_not_called()
        self.assertEqual(mock_fetch_one.call_count, 2)


class TestAssertReviewTypes(unittest.TestCase):
    def test_assert_review_types_accepts_chart_qc_and_medication_analysis(self):
        from app.services.review_service import _assert_review_types

        _assert_review_types(["chart_qc_case_review"])
        _assert_review_types(["medication_analysis_case_review"])


class TestEnqueueReviewWorkflowJob(unittest.IsolatedAsyncioTestCase):
    @patch("arq.connections.create_pool", new_callable=AsyncMock)
    async def test_enqueue_review_workflow_job_uses_run_id_as_job_id(self, mock_create_pool):
        from app.services.review_service import _enqueue_review_workflow_job

        pool = AsyncMock()
        pool.aclose = AsyncMock()
        mock_create_pool.return_value = pool

        await _enqueue_review_workflow_job("redis://127.0.0.1:6379/0", "run-1")

        pool.enqueue_job.assert_awaited_once_with(
            "run_review_workflow",
            "run-1",
            _job_id="run-1",
        )
        pool.aclose.assert_awaited_once()

    @patch("arq.connections.create_pool", new_callable=AsyncMock)
    async def test_enqueue_review_workflow_job_accepts_unique_retry_job_id(self, mock_create_pool):
        from app.services.review_service import _enqueue_review_workflow_job

        pool = AsyncMock()
        pool.aclose = AsyncMock()
        mock_create_pool.return_value = pool

        await _enqueue_review_workflow_job(
            "redis://127.0.0.1:6379/0",
            "run-1",
            job_id="run-1:retry:csr-2",
        )

        pool.enqueue_job.assert_awaited_once_with(
            "run_review_workflow",
            "run-1",
            _job_id="run-1:retry:csr-2",
        )
        pool.aclose.assert_awaited_once()


class TestCreateReviewQueued(unittest.IsolatedAsyncioTestCase):
    @patch("app.services.review_service._append_review_terminal_event")
    @patch("app.services.system_settings_service.get_kb_default_pdf_parse_strategy", return_value="vlm_ocr")
    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=[])
    @patch("app.services.review_service.push_event")
    @patch("app.services.review_service._enqueue_review_workflow_job", new_callable=AsyncMock)
    @patch("app.services.review_service._resolve_review_approval_and_dept", return_value=("none", None))
    @patch("app.services.review_service._assert_kb_bindings_ready")
    @patch("app.services.review_service._ensure_review_case", return_value=("case-1", 1))
    @patch("app.services.review_service._apply_engine_routing", return_value="medical_strict")
    @patch("app.services.review_service._load_files")
    @patch("app.services.review_service._resolve_review_input", return_value=(["chart_qc_case_review"], ["skill-1"]))
    @patch("app.services.review_service.get_settings")
    @patch("app.services.review_service.execute")
    async def test_create_review_queued_transitions_to_queued_after_enqueue(
        self,
        mock_execute,
        mock_settings,
        _mock_resolve_input,
        _mock_load_files,
        _mock_apply_engine,
        _mock_ensure_case,
        _mock_assert_kb,
        _mock_approval,
        mock_enqueue,
        mock_push_event,
        _mock_accessible_docs,
        _mock_parse_strategy,
        _mock_append_event,
    ):
        from app.schemas.reviews import CreateReviewRequest
        from app.services.review_service import create_review_queued

        conn = MagicMock()
        mock_settings.return_value.redis_url = "redis://127.0.0.1:6379/0"
        mock_settings.return_value.feature_selected_skill_snapshot_v1 = False

        payload = CreateReviewRequest(
            case_name="case",
            patient_id_masked="p-1",
            file_ids=["file-1"],
            source_type="inpatient",
            patient_context={},
            skill_ids=["skill-1"],
        )

        run_id, status = await create_review_queued(conn, payload, user_id="system", role="member")

        self.assertEqual(status, "queued")
        self.assertTrue(run_id)
        self.assertGreaterEqual(mock_execute.call_count, 2)
        self.assertIn("INSERT INTO review_runs", mock_execute.call_args_list[0].args[1])
        self.assertEqual(mock_execute.call_args_list[0].args[2][7], "enqueueing")
        self.assertIn("UPDATE review_runs", mock_execute.call_args_list[1].args[1])
        self.assertEqual(mock_execute.call_args_list[1].args[2][0], "queued")
        self.assertEqual(conn.commit.call_count, 3)
        mock_enqueue.assert_awaited_once()
        mock_push_event.assert_called_once()

    @patch("app.services.review_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.review_service.fetch_all", return_value=[{"file_id": "f1"}])
    @patch("app.services.review_service.fetch_one")
    async def test_retry_review_queued_reuses_existing_case_and_enqueue_path(
        self,
        mock_fetch_one,
        _mock_fetch_all,
        mock_create_review_queued,
    ):
        from app.services.review_service import retry_review_queued

        mock_create_review_queued.return_value = ("run-2", "queued")
        mock_fetch_one.side_effect = [
            {
                "case_id": "case-1",
                "runtime_options_json": '{"_user_id": "alice", "strict_mode": true}',
                "review_types_json": '["stroke_medication_review"]',
                "skill_ids_json": '["skill-1"]',
                "selected_skills_json": json.dumps(
                    [
                        {
                            "skill_id": "skill-1",
                            "skill_version_id": "sv-1",
                            "version_label": "v1",
                            "capability_type": "chart_qc",
                            "review_type": "stroke_medication_review",
                            "sequence_no": 0,
                            "attempt_no": 1,
                            "snapshot_schema_version": "v1",
                            "product_id": "chart_qc_legacy",
                            "runtime_adapter": "clinical_case",
                            "authoring_bundle_snapshot": {
                                "launch_contract": {
                                    "contract_schema_version": "v2",
                                    "mode": "job",
                                    "result_surface": "review_detail",
                                }
                            },
                        }
                    ]
                ),
            },
            {
                "case_name": "test",
                "patient_id_masked": "anon",
                "source_type": "other",
                "visit_date": None,
                "patient_context_json": "{}",
            },
        ]

        conn = MagicMock()
        with patch("app.services.review_service.get_settings") as mock_settings:
            mock_settings.return_value.feature_retry_inherit_snapshot = True
            run_id, status = await retry_review_queued(conn, "run-1", user_id="bob", role="member")

        self.assertEqual((run_id, status), ("run-2", "queued"))
        self.assertEqual(mock_create_review_queued.call_args.kwargs["user_id"], "alice")
        self.assertEqual(mock_create_review_queued.call_args.kwargs["case_id_override"], "case-1")
        self.assertEqual(mock_create_review_queued.call_args.kwargs["role"], "member")
        inherited = mock_create_review_queued.call_args.kwargs["inherited_snapshot"]
        self.assertEqual(inherited[0]["skill_version_id"], "sv-1")
        self.assertEqual(inherited[0]["attempt_no"], 1)


class TestReviewEnqueueFailureObservability(unittest.TestCase):
    @patch("app.services.review_service.execute")
    @patch("app.services.review_service.get_conn")
    def test_mark_review_run_enqueue_failed_updates_queued_run(self, mock_get_conn, mock_execute):
        from app.services.review_service import _mark_review_run_enqueue_failed

        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn

        _mark_review_run_enqueue_failed("run-1", "redis unavailable")

        mock_execute.assert_called_once()
        sql = mock_execute.call_args.args[1]
        params = mock_execute.call_args.args[2]
        self.assertIn("UPDATE review_runs", sql)
        self.assertEqual(params[0], "failed")
        self.assertIn("redis unavailable", params[1])
        self.assertEqual(params[-2], "run-1")
        self.assertEqual(params[-1], "queued")
        conn.commit.assert_called_once()

    @patch("app.services.review_service._mark_review_run_enqueue_failed")
    @patch("app.services.review_service._logger")
    def test_log_review_enqueue_failure_records_db_state(self, mock_logger, mock_mark_failed):
        from app.services.review_service import _log_review_enqueue_failure

        exc = RuntimeError("redis boom")
        _log_review_enqueue_failure("run-1", exc)

        mock_logger.exception.assert_called()
        mock_mark_failed.assert_called_once_with("run-1", "redis boom", only_if_status="queued")

    @patch("app.services.review_service._logger")
    def test_consume_review_enqueue_result_logs_double_failure(self, mock_logger):
        from app.services.review_service import _consume_review_enqueue_result

        done_task = MagicMock()
        done_task.result.side_effect = RuntimeError("callback boom")

        _consume_review_enqueue_result(done_task)

        mock_logger.exception.assert_called_once()

    @patch("app.services.review_service._logger")
    def test_consume_review_enqueue_result_skips_already_logged_failures(self, mock_logger):
        from app.services.review_service import _consume_review_enqueue_result

        done_task = MagicMock()
        exc = RuntimeError("callback boom")
        setattr(exc, "_review_enqueue_logged", True)
        done_task.result.side_effect = exc

        _consume_review_enqueue_result(done_task)

        mock_logger.exception.assert_not_called()

    @patch("app.services.review_service._logger")
    def test_consume_review_enqueue_result_ignores_cancelled_task(self, mock_logger):
        from app.services.review_service import _consume_review_enqueue_result

        done_task = MagicMock()
        done_task.result.side_effect = asyncio.CancelledError()

        _consume_review_enqueue_result(done_task)

        mock_logger.exception.assert_not_called()


class TestReviewWorkerIdempotency(unittest.TestCase):
    @patch("app.worker.append_review_run_event")
    @patch("app.worker.get_conn")
    def test_record_live_progress_event_uses_fresh_connection(self, mock_get_conn, mock_append_event):
        from app.graph.progress import ProgressEvent
        from app.worker import _record_live_progress_event

        event_conn = MagicMock()
        cm = MagicMock()
        cm.__enter__.return_value = event_conn
        cm.__exit__.return_value = False
        mock_get_conn.return_value = cm

        event = ProgressEvent(
            node="run_reasoning_units.unit",
            status="start",
            label="质控单元 1/2：入院记录",
            detail="",
            step_index=0,
            total_steps=2,
            phase=3,
        )

        _record_live_progress_event("run-live", event)

        mock_append_event.assert_called_once()
        self.assertIs(mock_append_event.call_args.args[0], event_conn)
        self.assertEqual(mock_append_event.call_args.args[1], "run-live")
        self.assertEqual(mock_append_event.call_args.kwargs["event_type"], "start")
        self.assertEqual(mock_append_event.call_args.kwargs["status"], "start")
        event_conn.commit.assert_called_once()

    @patch("app.worker.append_review_run_event")
    @patch("app.worker.push_error")
    @patch("app.worker.execute")
    @patch("app.worker.run_engine_workflow")
    @patch("app.worker._build_workflow_state")
    @patch("app.worker.claim_review_run_for_execution")
    @patch("app.worker.get_conn")
    def test_execute_review_workflow_sync_marks_failed_with_fresh_connection(
        self,
        mock_get_conn,
        mock_claim,
        mock_build_state,
        mock_run_engine_workflow,
        mock_execute,
        mock_push_error,
        _mock_append_event,
    ):
        from app.worker import _execute_review_workflow_sync

        conn = MagicMock()
        err_conn = MagicMock()
        primary_cm = MagicMock()
        primary_cm.__enter__.return_value = conn
        primary_cm.__exit__.return_value = False
        error_cm = MagicMock()
        error_cm.__enter__.return_value = err_conn
        error_cm.__exit__.return_value = False
        mock_get_conn.side_effect = [primary_cm, error_cm]
        mock_claim.return_value = {"claimed": True, "status": "running", "engine_profile": "medical_strict"}
        mock_build_state.return_value = {"run_id": "run-1"}
        mock_run_engine_workflow.side_effect = RuntimeError("db blew up")

        with self.assertRaisesRegex(RuntimeError, "db blew up"):
            _execute_review_workflow_sync("run-1")

        mock_execute.assert_called_once_with(
            err_conn,
            "UPDATE review_runs SET status = %s, error_text = %s WHERE run_id = %s",
            ("failed", "db blew up", "run-1"),
        )
        err_conn.commit.assert_called_once()
        mock_push_error.assert_called_once_with("run-1", "db blew up")

    @patch("app.worker.append_review_run_event")
    @patch("app.worker.run_engine_workflow")
    @patch("app.worker._build_workflow_state")
    @patch("app.worker.claim_review_run_for_execution")
    @patch("app.worker.get_conn")
    def test_execute_review_workflow_sync_skips_already_claimed_run(
        self,
        mock_get_conn,
        mock_claim,
        mock_build_state,
        mock_run_engine_workflow,
        _mock_append_event,
    ):
        from app.worker import _execute_review_workflow_sync

        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_claim.return_value = {"claimed": False, "status": "running"}

        result = _execute_review_workflow_sync("run-1")

        self.assertEqual(
            result,
            {
                "run_id": "run-1",
                "status": "skipped",
                "reason": "already_running",
            },
        )
        mock_build_state.assert_not_called()
        mock_run_engine_workflow.assert_not_called()


class TestReviewWorkflowFailureSmokeDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def test_review_workflow_error_path_marks_run_failed(self) -> None:
        from app.graph.workflow import ReviewWorkflow

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())

        with get_conn() as conn:
            _insert_review_case(conn, case_id)
            _insert_review_run(conn, run_id, case_id)
            conn.commit()

        try:
            with patch("app.graph.workflow.ingest_case", side_effect=RuntimeError("boom at ingest")), \
                 patch("app.graph.workflow.audit_persist", return_value=None):
                with get_conn() as conn:
                    workflow = ReviewWorkflow(conn)
                    final_state = workflow.run(
                        {
                            "run_id": run_id,
                            "case_id": case_id,
                            "case_version": 1,
                            "findings": [],
                            "aggregated_findings": [],
                            "missing_facts_raw": {},
                            "errors": [],
                            "warnings": [],
                            "flags": {"blocked": False, "insufficient_info": False},
                        }
                    )
                    conn.commit()
                    row = fetch_one(
                        conn,
                        "SELECT status, final_outcome, error_text FROM review_runs WHERE run_id = %s",
                        (run_id,),
                    )

            self.assertEqual(final_state["status"], "failed")
            self.assertEqual(final_state["final_outcome"], "blocked")
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["final_outcome"], "blocked")
            self.assertIn('"node": "workflow"', row["error_text"])
            self.assertIn("boom at ingest", row["error_text"])
        finally:
            _cleanup_review_fixture(run_id, case_id)
            with get_conn() as conn:
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", ("skill-a",))
                conn.commit()


class TestReviewRunJanitor(unittest.TestCase):
    @patch("app.services.review_service._append_review_terminal_event")
    @patch("app.services.review_service.fetch_all")
    def test_janitor_cleanup_stale_review_runs_marks_failed(self, mock_fetch_all, mock_append_event):
        from app.services.review_service import janitor_cleanup_stale_review_runs

        conn = MagicMock()
        conn.execute.return_value.rowcount = 1
        mock_fetch_all.return_value = [
            {
                "run_id": "run-1",
                "status": "running",
                "activity_at": "2026-04-16T00:00:00+00:00",
            }
        ]

        cleaned = janitor_cleanup_stale_review_runs(conn, max_age_minutes=40)

        self.assertEqual(cleaned, 1)
        self.assertEqual(conn.execute.call_count, 2)
        sql = conn.execute.call_args_list[0].args[0]
        self.assertIn("UPDATE review_runs", sql)
        self.assertIn("UPDATE qc_run", conn.execute.call_args_list[1].args[0])
        mock_append_event.assert_called_once()
        conn.commit.assert_called_once()

    @patch("app.services.review_service._append_review_terminal_event")
    @patch("app.services.review_service.fetch_all")
    def test_janitor_cleanup_stale_review_runs_marks_stale_enqueueing_failed(
        self,
        mock_fetch_all,
        mock_append_event,
    ):
        from app.services.review_service import janitor_cleanup_stale_review_runs

        conn = MagicMock()
        conn.execute.return_value.rowcount = 1
        mock_fetch_all.return_value = [
            {
                "run_id": "run-enqueueing-1",
                "status": "enqueueing",
                "activity_at": "2026-04-16T00:00:00+00:00",
            }
        ]

        cleaned = janitor_cleanup_stale_review_runs(conn, max_enqueue_minutes=5)

        self.assertEqual(cleaned, 1)
        self.assertEqual(conn.execute.call_count, 2)
        params = conn.execute.call_args_list[0].args[1]
        self.assertIn("enqueue timeout", params[0])
        self.assertEqual(params[-1], "enqueueing")
        mock_append_event.assert_called_once()
        self.assertEqual(mock_append_event.call_args.kwargs["label"], "排队超时")
        conn.commit.assert_called_once()

    @patch("app.services.review_service._append_review_terminal_event")
    @patch("app.services.review_service.fetch_all", return_value=[])
    def test_janitor_cleanup_stale_review_runs_noop_when_empty(self, _mock_fetch_all, mock_append_event):
        from app.services.review_service import janitor_cleanup_stale_review_runs

        conn = MagicMock()
        cleaned = janitor_cleanup_stale_review_runs(conn, max_age_minutes=40)

        self.assertEqual(cleaned, 0)
        conn.execute.assert_not_called()
        mock_append_event.assert_not_called()
        conn.commit.assert_not_called()


class TestReviewRunJanitorDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def test_janitor_cleanup_stale_review_runs_updates_real_row(self) -> None:
        from app.services.review_service import janitor_cleanup_stale_review_runs
        from app.services.trace_view_service import PHASE1_TRACE_VERSION

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())

        with get_conn() as conn:
            _insert_skill(conn, "skill-a")
            _insert_review_case(conn, case_id)
            _insert_review_run(conn, run_id, case_id, status="running")
            execute(
                conn,
                "UPDATE review_runs SET started_at = %s WHERE run_id = %s",
                ("2026-04-16T00:00:00+00:00", run_id),
            )
            execute(
                conn,
                """
                INSERT INTO qc_run(
                  qc_run_id, review_run_id, run_type, schema_version, dirty_tree,
                  skill_id, capability_type, status, sequence_no, attempt_no, is_active
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    f"{run_id}::skill-a::attempt-1",
                    run_id,
                    "full",
                    "test",
                    False,
                    "skill-a",
                    "chart_qc",
                    "running",
                    0,
                    1,
                    True,
                ),
            )
            conn.commit()

        try:
            with get_conn() as conn:
                cleaned = janitor_cleanup_stale_review_runs(conn, max_age_minutes=40)
                row = fetch_one(
                    conn,
                    "SELECT status, error_text, trace_json, trace_version, ended_at FROM review_runs WHERE run_id = %s",
                    (run_id,),
                )
                csr = fetch_one(
                    conn,
                    "SELECT status, error_text, completed_at FROM qc_run WHERE review_run_id = %s",
                    (run_id,),
                )

            self.assertGreaterEqual(cleaned, 1)
            self.assertEqual(row["status"], "failed")
            self.assertEqual(csr["status"], "failed")
            self.assertIn("stale review run auto-recovered", csr["error_text"])
            self.assertIsNotNone(csr["completed_at"])
            self.assertIn("stale review run auto-recovered after 40m timeout", row["error_text"])
            self.assertEqual(row["trace_version"], PHASE1_TRACE_VERSION)
            self.assertIn('"error_stage": "startup_recovery"', row["trace_json"])
            self.assertIsNotNone(row["ended_at"])
        finally:
            _cleanup_review_fixture(run_id, case_id)


class TestReviewWorkerFailureRecoveryDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    @patch("app.worker.append_review_run_event")
    def test_execute_review_workflow_sync_marks_failed_after_transaction_abort(self, _mock_append_event) -> None:
        from app.worker import _execute_review_workflow_sync

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        file_id = str(uuid.uuid4())

        with get_conn() as conn:
            _insert_review_case(conn, case_id)
            _insert_case_file(conn, case_id, file_id)
            _insert_review_run(conn, run_id, case_id)
            conn.commit()

        def _abort_transaction(_engine_profile, conn, _state, *, progress_callback=None):
            del progress_callback
            conn.execute("SELECT * FROM __codex_missing_table_for_worker_failure_test__")

        try:
            with patch("app.worker.run_engine_workflow", side_effect=_abort_transaction):
                with self.assertRaises(Exception):
                    _execute_review_workflow_sync(run_id)

            with get_conn() as conn:
                row = fetch_one(
                    conn,
                    "SELECT status, error_text, started_at FROM review_runs WHERE run_id = %s",
                    (run_id,),
                )

            self.assertEqual(row["status"], "failed")
            self.assertIsNotNone(row["started_at"])
            self.assertIn("__codex_missing_table_for_worker_failure_test__", row["error_text"])
        finally:
            _cleanup_review_fixture(run_id, case_id, file_id)

    @patch("app.worker.run_engine_workflow")
    def test_execute_review_workflow_sync_marks_cancelled_after_cancel_signal(self, mock_run_engine_workflow) -> None:
        from app.graph.cancellation import ReviewRunCancelled
        from app.worker import _execute_review_workflow_sync

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        file_id = str(uuid.uuid4())

        with get_conn() as conn:
            _insert_review_case(conn, case_id)
            _insert_case_file(conn, case_id, file_id)
            _insert_review_run(conn, run_id, case_id)
            conn.commit()

        mock_run_engine_workflow.side_effect = ReviewRunCancelled(run_id)

        try:
            result = _execute_review_workflow_sync(run_id)

            with get_conn() as conn:
                row = fetch_one(
                    conn,
                    "SELECT status, started_at, ended_at FROM review_runs WHERE run_id = %s",
                    (run_id,),
                )
                event = fetch_one(
                    conn,
                    """
                    SELECT event_type, status
                    FROM review_run_events
                    WHERE run_id = %s AND event_type = 'cancelled'
                    ORDER BY seq DESC
                    LIMIT 1
                    """,
                    (run_id,),
                )

            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(row["status"], "cancelled")
            self.assertIsNotNone(row["started_at"])
            self.assertIsNotNone(row["ended_at"])
            self.assertIsNotNone(event)
            self.assertEqual(event["status"], "cancelled")
        finally:
            _cleanup_review_fixture(run_id, case_id, file_id)

    @patch("app.worker.run_engine_workflow")
    def test_execute_review_workflow_sync_creates_case_skill_run_statuses(self, mock_run_engine_workflow) -> None:
        from app.worker import _execute_review_workflow_sync

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        skill_a = f"skill-a-{uuid.uuid4()}"
        skill_b = f"skill-b-{uuid.uuid4()}"
        selected_skills = [
            {
                "skill_id": skill_a,
                "skill_version_id": "sv-a",
                "version_label": "A v1",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
            },
            {
                "skill_id": skill_b,
                "skill_version_id": "sv-b",
                "version_label": "B v1",
                "capability_type": "pharma_analysis",
                "sequence_no": 1,
                "attempt_no": 1,
            },
        ]
        mock_run_engine_workflow.return_value = {"status": "success", "final_outcome": "normal"}

        with get_conn() as conn:
            _insert_skill(conn, skill_a, capability_type="chart_qc")
            _insert_skill(conn, skill_b, capability_type="pharma_analysis")
            _insert_review_case(conn, case_id)
            _insert_review_run(conn, run_id, case_id, selected_skills=selected_skills)
            conn.commit()

        try:
            result = _execute_review_workflow_sync(run_id)

            self.assertEqual(result["status"], "success")
            self.assertEqual(mock_run_engine_workflow.call_count, 2)
            first_state = mock_run_engine_workflow.call_args_list[0].args[2]
            second_state = mock_run_engine_workflow.call_args_list[1].args[2]
            self.assertEqual(first_state["current_skill_id"], skill_a)
            self.assertEqual(first_state["current_capability_type"], "chart_qc")
            self.assertEqual(first_state["runtime_options"]["selected_skill_ids"], [skill_a])
            self.assertEqual(second_state["current_skill_id"], skill_b)
            self.assertEqual(second_state["current_capability_type"], "pharma_analysis")
            self.assertEqual(second_state["runtime_options"]["selected_skill_ids"], [skill_b])
            with get_conn() as conn:
                rows = fetch_all(
                    conn,
                    """
                    SELECT skill_id, capability_type, status, run_type, attempt_no, is_active
                    FROM case_skill_run
                    WHERE review_run_id = %s
                    ORDER BY sequence_no ASC
                    """,
                    (run_id,),
                )
                events = fetch_all(
                    conn,
                    """
                    SELECT event_type, status
                    FROM review_run_events
                    WHERE run_id = %s
                      AND event_type IN ('skill_started', 'skill_succeeded')
                    ORDER BY created_at ASC, event_id ASC
                    """,
                    (run_id,),
                )

            self.assertEqual([row["skill_id"] for row in rows], [skill_a, skill_b])
            self.assertEqual([row["capability_type"] for row in rows], ["chart_qc", "pharma_analysis"])
            self.assertEqual([row["status"] for row in rows], ["succeeded", "succeeded"])
            self.assertEqual([row["run_type"] for row in rows], ["full", "full"])
            self.assertEqual([row["attempt_no"] for row in rows], [1, 1])
            self.assertEqual([bool(row["is_active"]) for row in rows], [True, True])
            self.assertEqual(
                [row["event_type"] for row in events],
                ["skill_started", "skill_succeeded", "skill_started", "skill_succeeded"],
            )
        finally:
            _cleanup_review_fixture(run_id, case_id)
            with get_conn() as conn:
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_a,))
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_b,))
                conn.commit()

    @patch("app.worker.run_engine_workflow")
    def test_execute_review_workflow_sync_aggregates_partial_failed(self, mock_run_engine_workflow) -> None:
        from app.worker import _execute_review_workflow_sync

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        skill_a = f"skill-a-{uuid.uuid4()}"
        skill_b = f"skill-b-{uuid.uuid4()}"
        selected_skills = [
            {
                "skill_id": skill_a,
                "skill_version_id": "sv-a",
                "version_label": "A v1",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
            },
            {
                "skill_id": skill_b,
                "skill_version_id": "sv-b",
                "version_label": "B v1",
                "capability_type": "pharma_analysis",
                "sequence_no": 1,
                "attempt_no": 1,
            },
        ]
        mock_run_engine_workflow.side_effect = [
            {"status": "success", "final_outcome": "normal"},
            {"status": "failed", "final_outcome": "normal"},
        ]

        with get_conn() as conn:
            _insert_skill(conn, skill_a, capability_type="chart_qc")
            _insert_skill(conn, skill_b, capability_type="pharma_analysis")
            _insert_review_case(conn, case_id)
            _insert_review_run(conn, run_id, case_id, selected_skills=selected_skills)
            conn.commit()

        try:
            result = _execute_review_workflow_sync(run_id)

            self.assertEqual(result["status"], "partial_failed")
            with get_conn() as conn:
                review = fetch_one(conn, "SELECT status FROM review_runs WHERE run_id = %s", (run_id,))
                rows = fetch_all(
                    conn,
                    """
                    SELECT skill_id, status
                    FROM case_skill_run
                    WHERE review_run_id = %s
                    ORDER BY sequence_no ASC
                    """,
                    (run_id,),
                )

            self.assertEqual(review["status"], "partial_failed")
            self.assertEqual([row["skill_id"] for row in rows], [skill_a, skill_b])
            self.assertEqual([row["status"] for row in rows], ["succeeded", "failed"])
        finally:
            _cleanup_review_fixture(run_id, case_id)
            with get_conn() as conn:
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_a,))
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_b,))
                conn.commit()

    @patch("app.worker.run_engine_workflow")
    def test_execute_review_workflow_sync_runs_active_retry_attempt(self, mock_run_engine_workflow) -> None:
        from app.worker import _execute_review_workflow_sync

        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        skill_a = f"skill-a-{uuid.uuid4()}"
        skill_b = f"skill-b-{uuid.uuid4()}"
        selected_skills = [
            {
                "skill_id": skill_a,
                "skill_version_id": "sv-a",
                "version_label": "A v1",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
            },
            {
                "skill_id": skill_b,
                "skill_version_id": "sv-b",
                "version_label": "B v1",
                "capability_type": "pharma_analysis",
                "sequence_no": 1,
                "attempt_no": 1,
            },
        ]
        mock_run_engine_workflow.return_value = {"status": "success", "final_outcome": "normal"}

        with get_conn() as conn:
            _insert_skill(conn, skill_a, capability_type="chart_qc")
            _insert_skill(conn, skill_b, capability_type="pharma_analysis")
            _insert_review_case(conn, case_id)
            _insert_review_run(conn, run_id, case_id, selected_skills=selected_skills)
            execute(
                conn,
                """
                INSERT INTO qc_run(
                  qc_run_id, review_run_id, run_type, skill_id, capability_type,
                  status, sequence_no, attempt_no, is_active, superseded_by
                ) VALUES
                  (%s, %s, 'full', %s, 'chart_qc', 'succeeded', 0, 1, TRUE, NULL),
                  (%s, %s, 'full', %s, 'pharma_analysis', 'failed', 1, 1, FALSE, %s),
                  (%s, %s, 'full', %s, 'pharma_analysis', 'pending', 1, 2, TRUE, NULL)
                """,
                (
                    f"{run_id}::{skill_a}::attempt-1",
                    run_id,
                    skill_a,
                    f"{run_id}::{skill_b}::attempt-1",
                    run_id,
                    skill_b,
                    f"{run_id}::{skill_b}::attempt-2",
                    f"{run_id}::{skill_b}::attempt-2",
                    run_id,
                    skill_b,
                ),
            )
            conn.commit()

        try:
            result = _execute_review_workflow_sync(run_id)

            self.assertEqual(result["status"], "success")
            self.assertEqual(mock_run_engine_workflow.call_count, 1)
            state = mock_run_engine_workflow.call_args.args[2]
            self.assertEqual(state["current_skill_id"], skill_b)
            self.assertEqual(state["current_case_skill_run_id"], f"{run_id}::{skill_b}::attempt-2")
            with get_conn() as conn:
                rows = fetch_all(
                    conn,
                    """
                    SELECT skill_id, attempt_no, status, is_active
                    FROM case_skill_run
                    WHERE review_run_id = %s
                    ORDER BY skill_id ASC, attempt_no ASC
                    """,
                    (run_id,),
                )

            self.assertEqual(
                [(row["skill_id"], row["attempt_no"], row["status"], bool(row["is_active"])) for row in rows],
                [
                    (skill_a, 1, "succeeded", True),
                    (skill_b, 1, "failed", False),
                    (skill_b, 2, "succeeded", True),
                ],
            )
        finally:
            _cleanup_review_fixture(run_id, case_id)
            with get_conn() as conn:
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_a,))
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_b,))
                conn.commit()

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
