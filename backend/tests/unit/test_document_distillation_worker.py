from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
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


class DocumentDistillationWorkerControlledInterleavingTests(unittest.TestCase):
    """Deterministic, sleep-free proof that a worker's read of run identity is
    only trustworthy when it happens inside the same ``run_lock`` critical
    section the producer used to commit a new attempt.

    ``synced_load_state`` stands in for the worker's real ``load_state``
    call. It captures whatever is on disk the instant it runs, then blocks
    until the producer has fully committed and released ``run_lock``. This
    forces the exact TOCTOU window a lock-free read would race through,
    without depending on real thread-scheduling luck:

    - If the worker reads before acquiring ``run_lock`` (the pre-fix shape),
      its capture happens as soon as the producer signals it holds the lock,
      i.e. strictly before the producer's write -- so it observes the old
      identity and must incorrectly self-declare stale.
    - If the worker reads only after acquiring ``run_lock`` (the fixed
      shape), it cannot reach ``load_state`` until the producer releases, so
      the producer's bounded wait for the capture signal times out and it
      proceeds anyway -- the worker then observes the committed identity.
    """

    def test_new_attempt_claims_only_with_producer_committed_identity_old_attempt_writes_nothing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(
                run_dir, run_id="run", job_id="job-old", attempt_no=1, stage="queued", status="queued"
            )

            producer_ready = threading.Event()
            read_captured = threading.Event()
            producer_committed = threading.Event()
            real_load_state = pipeline.load_state

            def synced_load_state(target_dir):
                snapshot = real_load_state(target_dir)
                read_captured.set()
                self.assertTrue(
                    producer_committed.wait(timeout=5),
                    "producer never committed/released run_lock",
                )
                return snapshot

            def producer():
                with pipeline.run_lock(run_dir):
                    producer_ready.set()
                    # Bounded wait, not a correctness sleep: a locked worker
                    # can never signal this before the lock is released, so
                    # this is expected to time out for the fixed shape.
                    read_captured.wait(timeout=2)
                    pipeline.write_state(
                        run_dir, job_id="job-new", attempt_no=2, stage="queued", status="queued"
                    )
                producer_committed.set()

            def execute_pipeline(run_id):
                pipeline.write_state(run_dir, stage="parsing_stub_ran", status="running")
                return {"run_id": run_id, "ok": True}

            results: dict[str, dict] = {}

            def run_new_attempt():
                results["new"] = asyncio.run(worker.run_document_distillation_job({}, "run", 2, "job-new"))

            def run_old_attempt():
                results["old"] = asyncio.run(worker.run_document_distillation_job({}, "run", 1, "job-old"))

            with patch.object(worker, "resolve_run_dir", return_value=run_dir), patch.object(
                worker, "load_state", side_effect=synced_load_state
            ), patch.object(worker, "execute_pipeline_sync", side_effect=execute_pipeline) as execute:
                producer_thread = threading.Thread(target=producer)
                producer_thread.start()
                self.assertTrue(producer_ready.wait(timeout=5), "producer never took run_lock")

                new_thread = threading.Thread(target=run_new_attempt)
                new_thread.start()
                new_thread.join(timeout=5)
                producer_thread.join(timeout=5)

                # The superseded attempt arrives after the producer has
                # already committed; it must be turned away without writing.
                old_thread = threading.Thread(target=run_old_attempt)
                old_thread.start()
                old_thread.join(timeout=5)

            self.assertEqual(
                results["new"].get("status"),
                None,
                f"current attempt was incorrectly self-declared stale: {results['new']}",
            )
            self.assertTrue(results["new"].get("ok"))
            execute.assert_called_once_with("run")
            self.assertEqual(results["old"]["status"], "stale_job_ignored")

            final_state = pipeline.load_state(run_dir)
            self.assertEqual(final_state["job_id"], "job-new")
            self.assertEqual(final_state["attempt_no"], 2)


class WorkerAttemptGuardTests(unittest.TestCase):
    """The existing ``worker_attempt``/``write_state`` identity guard must keep
    rejecting writes from a claimed-but-superseded attempt; this must hold
    regardless of the Phase 0 locking fix, so it is asserted independently.
    """

    def test_worker_attempt_guard_rejects_write_after_producer_supersedes_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(
                run_dir, run_id="run", job_id="job-old", attempt_no=1, stage="queued", status="queued"
            )

            worker_claimed = threading.Event()
            producer_done = threading.Event()

            def mid_pipeline(run_id):
                worker_claimed.set()
                self.assertTrue(producer_done.wait(timeout=5), "producer never superseded the run")
                pipeline.write_state(run_dir, stage="unitizing", status="running", progress_percent=40)
                return {"run_id": run_id, "ok": True}

            def producer():
                self.assertTrue(worker_claimed.wait(timeout=5), "worker never claimed the run")
                with pipeline.run_lock(run_dir):
                    pipeline.write_state(
                        run_dir, job_id="job-new", attempt_no=2, stage="queued", status="queued"
                    )
                producer_done.set()

            outcome: dict[str, object] = {}

            def run_worker():
                try:
                    outcome["result"] = asyncio.run(
                        worker.run_document_distillation_job({}, "run", 1, "job-old")
                    )
                except pipeline.DocumentDistillationError as exc:
                    outcome["error"] = exc

            with patch.object(worker, "resolve_run_dir", return_value=run_dir), patch.object(
                worker, "execute_pipeline_sync", side_effect=mid_pipeline
            ):
                worker_thread = threading.Thread(target=run_worker)
                producer_thread = threading.Thread(target=producer)
                worker_thread.start()
                producer_thread.start()
                worker_thread.join(timeout=5)
                producer_thread.join(timeout=5)

            self.assertIsInstance(outcome.get("error"), pipeline.DocumentDistillationError)
            self.assertEqual(outcome["error"].code, "worker_attempt_stale")
            self.assertNotIn("result", outcome)

            final_state = pipeline.load_state(run_dir)
            self.assertEqual(final_state["job_id"], "job-new")
            self.assertEqual(final_state["attempt_no"], 2)
            self.assertEqual(final_state["stage"], "queued")


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@unittest.skipUnless(shutil.which("redis-server"), "redis-server binary not available in this environment")
class DocumentDistillationWorkerRealArqTests(unittest.TestCase):
    """Exercises real ARQ job serialization and the worker wrapper end to end
    against a throwaway, single-use Redis instance on a random loopback
    port -- never the developer's Redis on 6379.
    """

    def setUp(self) -> None:
        self._redis_proc: subprocess.Popen | None = None
        self._redis_data_dir: tempfile.TemporaryDirectory | None = None

    def tearDown(self) -> None:
        if self._redis_proc is not None:
            self._redis_proc.terminate()
            try:
                self._redis_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._redis_proc.kill()
                self._redis_proc.wait(timeout=5)
        if self._redis_data_dir is not None:
            self._redis_data_dir.cleanup()

    def _start_isolated_redis(self) -> int:
        port = _free_tcp_port()
        self._redis_data_dir = tempfile.TemporaryDirectory(prefix="doc-distill-arq-redis-")
        data_dir = self._redis_data_dir.name
        self._redis_proc = subprocess.Popen(
            [
                "redis-server",
                "--port", str(port),
                "--bind", "127.0.0.1",
                "--protected-mode", "yes",
                "--save", "",
                "--appendonly", "no",
                "--dir", data_dir,
                "--logfile", str(Path(data_dir) / "redis.log"),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self._redis_proc.poll() is not None:
                raise RuntimeError("isolated redis-server exited before becoming ready")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return port
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("isolated redis-server did not become ready in time")

    def test_real_arq_enqueue_and_worker_claims_the_current_attempt(self) -> None:
        port = self._start_isolated_redis()
        from arq.connections import RedisSettings
        from arq.worker import Worker as ArqWorker

        redis_settings = RedisSettings(host="127.0.0.1", port=port, database=0)

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            pipeline.write_state(run_dir, run_id="run", stage="prepared", status="prepared")

            def execute_pipeline(run_id):
                pipeline.write_state(run_dir, stage="completed", status="completed", progress_percent=100)
                return {"run_id": run_id, "completed": True}

            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch.object(
                worker, "resolve_run_dir", return_value=run_dir
            ), patch.object(worker, "execute_pipeline_sync", side_effect=execute_pipeline), patch(
                "app.services.sandbox_arq_utils.get_arq_redis_settings", return_value=redis_settings
            ):
                enqueue_result = asyncio.run(pipeline.enqueue_document_distillation("run"))

                async def run_burst():
                    arq_worker = ArqWorker(
                        functions=[worker.run_document_distillation_job],
                        queue_name=pipeline.DOCUMENT_DISTILLATION_QUEUE,
                        redis_settings=redis_settings,
                        burst=True,
                        handle_signals=False,
                        poll_delay=0.05,
                        max_jobs=1,
                    )
                    try:
                        await arq_worker.main()
                    finally:
                        await arq_worker.close()

                asyncio.run(run_burst())

            final_state = pipeline.load_state(run_dir)

        self.assertTrue(enqueue_result["job_id"].startswith("document-distillation:run:"))
        self.assertEqual(final_state["job_id"], enqueue_result["job_id"])
        self.assertEqual(final_state["stage"], "completed")
        self.assertEqual(final_state["status"], "completed")


if __name__ == "__main__":
    unittest.main()
