from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app import document_distillation_worker as worker
from app.services import document_distillation_pipeline as pipeline


class DocumentDistillationWorkerTests(unittest.TestCase):
    def test_duplicate_start_reuses_one_active_deterministic_job(self):
        from arq.jobs import JobStatus

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(run_dir, run_id="run", attempt_no=1, stage="prepared", status="prepared")
            pool = AsyncMock()
            pool.enqueue_job.return_value = object()
            job = AsyncMock()
            job.status.return_value = JobStatus.queued
            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch(
                "arq.connections.create_pool", AsyncMock(return_value=pool)
            ), patch("arq.jobs.Job", return_value=job):
                first = asyncio.run(pipeline.enqueue_document_distillation("run"))
                second = asyncio.run(pipeline.enqueue_document_distillation("run"))
            self.assertEqual(first["job_id"], "document-distillation:run:1")
            self.assertTrue(second["already_active"])
            pool.enqueue_job.assert_awaited_once()

    def test_enqueue_persists_worker_identity_before_job_is_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(run_dir, run_id="run", attempt_no=1, stage="blocked", status="blocked")
            observed_state = {}
            pool = AsyncMock()

            async def enqueue_job(*args, **kwargs):
                del args, kwargs
                observed_state.update(pipeline.load_state(run_dir))
                return object()

            pool.enqueue_job.side_effect = enqueue_job
            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch(
                "arq.connections.create_pool", AsyncMock(return_value=pool)
            ):
                result = asyncio.run(pipeline.enqueue_document_distillation("run", retry=True))

            self.assertEqual(result["job_id"], "document-distillation:run:2")
            self.assertEqual(observed_state["job_id"], result["job_id"])
            self.assertEqual(observed_state["attempt_no"], 2)
            self.assertEqual(observed_state["stage"], "queued")

    def test_stale_worker_identity_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(run_dir, run_id="run", job_id="current", attempt_no=2, stage="queued", status="queued")
            with patch.object(worker, "resolve_run_dir", return_value=run_dir), patch.object(worker, "execute_pipeline_sync") as execute:
                result = asyncio.run(worker.run_document_distillation_job({}, "run", 1, "old"))
            self.assertEqual(result["status"], "stale_job_ignored")
            execute.assert_not_called()

    def test_worker_is_only_async_wrapper(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(run_dir, run_id="run", job_id="job", attempt_no=1, stage="queued", status="queued")
            def execute_pipeline(run_id: str):
                pipeline.write_state(
                    run_dir,
                    stage="awaiting_human_review",
                    status="waiting",
                    progress_percent=70,
                )
                return {"item_count": 2}

            with patch.object(worker, "resolve_run_dir", return_value=run_dir), patch.object(
                worker, "execute_pipeline_sync", side_effect=execute_pipeline
            ) as execute:
                result = asyncio.run(worker.run_document_distillation_job({}, "run", 1, "job"))
            execute.assert_called_once_with("run")
            self.assertEqual(result["item_count"], 2)
            self.assertEqual(pipeline.load_state(run_dir)["stage"], "awaiting_human_review")

    def test_worker_does_not_overwrite_pipeline_source_or_partial_terminal_state(self):
        for stage, status in (
            ("source_ready", "ready"),
            ("coverage_blocked", "blocked"),
        ):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                run_dir = Path(tmp) / "run"
                pipeline.write_state(
                    run_dir,
                    run_id="run",
                    job_id="job",
                    attempt_no=1,
                    stage="queued",
                    status="queued",
                )

                def execute_pipeline(_run_id: str):
                    pipeline.write_state(run_dir, stage=stage, status=status)
                    return {"stage": stage}

                with patch.object(
                    worker,
                    "resolve_run_dir",
                    return_value=run_dir,
                ), patch.object(
                    worker,
                    "execute_pipeline_sync",
                    side_effect=execute_pipeline,
                ):
                    asyncio.run(
                        worker.run_document_distillation_job(
                            {},
                            "run",
                            1,
                            "job",
                        )
                    )
                terminal = pipeline.load_state(run_dir)
                self.assertEqual(stage, terminal["stage"])
                self.assertEqual(status, terminal["status"])

    def test_unexpected_pipeline_error_writes_retryable_stable_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(run_dir, run_id="run", attempt_no=1, stage="prepared", status="prepared")
            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch.object(
                pipeline, "prepare_preflight", side_effect=RuntimeError("private provider detail")
            ):
                with self.assertRaises(RuntimeError):
                    pipeline.execute_pipeline_sync("run")
            state = pipeline.load_state(run_dir)
            self.assertEqual(state["stage"], "failed")
            self.assertEqual(state["error_code"], "internal_pipeline_error")
            self.assertTrue(state["retryable"])
            self.assertNotIn("private provider detail", json.dumps(state))


if __name__ == "__main__":
    unittest.main()
