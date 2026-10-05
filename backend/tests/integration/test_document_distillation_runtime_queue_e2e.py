"""Real cross-worktree isolation: shell env -> fresh processes -> one Redis.

The bug this closes was never reproducible in a single process. Two checkouts of
the same code each started a document worker; both resolved the same hard-coded
``arq:document_distillation``; the stale one won the race for a job the canonical
backend had just submitted and returned ``stale_job_ignored`` without parsing
anything.

So the wiring is exercised end to end, with nothing faked in the path under test:

* the runtime id comes from the real Bash helper in ``lib-local-stack.sh``,
  evaluated from two genuinely different filesystem paths;
* the producer and both workers run in **fresh Python subprocesses**, so each one
  imports ``app.core.config`` and ``DocumentDistillationWorkerSettings`` for the
  first time under its own environment — a single process flipping env vars and
  reloading modules would prove nothing about import-time resolution;
* the workers are built with ARQ's own ``create_worker(WorkerSettings)``, so the
  queue actually listened on is the class attribute, not a test argument;
* all three share one throwaway Redis on a random port — never 6379.

The assertions are about observable Redis and disk state (queue membership,
global job/result keys, persisted run identity), not about helper return values.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

_REPO_ROOT = _BACKEND_DIR.parent
_LIB_LOCAL_STACK = _REPO_ROOT / "scripts" / "dev" / "lib-local-stack.sh"

from tests.support.isolated_redis import IsolatedRedis, redis_server_available  # noqa: E402

#: Same run id and attempt number in both namespaces on purpose: ARQ's job,
#: in-progress, result and retry keys are global, so this is exactly the case
#: where isolating only the queue ZSET would still collide.
SHARED_RUN_ID = "distill-crossworktree"

_PRODUCER_SCRIPT = """
import asyncio, json, os, sys
from pathlib import Path

from app.services import document_distillation_pipeline as pipeline
from app.services.document_distillation_queue_identity import (
    get_document_distillation_queue_identity,
)

run_dir = Path(os.environ["TEST_RUN_DIR"])
run_dir.mkdir(parents=True, exist_ok=True)
# Redirect only run *storage*; the queue identity path stays untouched.
pipeline.resolve_run_dir = lambda run_id: run_dir

identity = get_document_distillation_queue_identity()
pipeline.write_state(run_dir, run_id=run_dir.name, stage="prepared", status="prepared")
result = asyncio.run(pipeline.enqueue_document_distillation(run_dir.name))
print(json.dumps({
    "identity": identity.receipt(),
    "enqueue": result,
    "state": pipeline.load_state(run_dir),
}))
"""

_WORKER_SCRIPT = """
import asyncio, json, os, sys
from pathlib import Path

from arq.worker import create_worker

from app import document_distillation_worker as worker
from app.services import document_distillation_pipeline as pipeline
from app.document_distillation_worker import DocumentDistillationWorkerSettings

run_dir = Path(os.environ["TEST_RUN_DIR"])
run_dir.mkdir(parents=True, exist_ok=True)
worker.resolve_run_dir = lambda run_id: run_dir


def _fake_pipeline(run_id):
    # Stand-in for the real parse: it must still go through write_state, so the
    # attempt guard and the persisted identity are exercised for real.
    pipeline.write_state(run_dir, stage="source_ready", status="ready", progress_percent=100)
    return {"run_id": run_id, "source_ready": True}


worker.execute_pipeline_sync = _fake_pipeline


async def main():
    # ARQ's own settings-class entry point: the queue listened on is whatever
    # DocumentDistillationWorkerSettings resolved at import time.
    arq_worker = create_worker(
        DocumentDistillationWorkerSettings,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
    )
    try:
        await arq_worker.main()
    finally:
        await arq_worker.close()
    return {
        "queue_name": DocumentDistillationWorkerSettings.queue_name,
        "jobs_complete": arq_worker.jobs_complete,
        "jobs_failed": arq_worker.jobs_failed,
        "state": pipeline.load_state(run_dir),
    }


print(json.dumps(asyncio.run(main())))
"""

_LIVE_IDENTITY_SCRIPT = """
import json, sys
from pathlib import Path

from app.document_distillation_worker import DocumentDistillationWorkerSettings
from app.services.document_distillation_process_identity import (
    WORKER_ROLE,
    write_worker_process_identity_receipt,
)
from app.services.document_distillation_queue_identity import (
    get_document_distillation_queue_identity,
)

identity = get_document_distillation_queue_identity()
# Exactly what the real on_startup hook records: the class attribute, not a
# second, independent resolution.
write_worker_process_identity_receipt(
    queue_name=DocumentDistillationWorkerSettings.queue_name, identity=identity
)
print(json.dumps({
    "queue_name": DocumentDistillationWorkerSettings.queue_name,
    "identity": identity.receipt(),
}))
sys.stdout.flush()
# Stay alive so the parent can verify the receipt against a *live* process.
sys.stdin.readline()
"""


def _shell_runtime_id(worktree_root: Path) -> str:
    """The runtime id exactly as the local start scripts derive it."""
    lib = worktree_root / "scripts" / "dev" / "lib-local-stack.sh"
    completed = subprocess.run(
        ["bash", "-c", f'source "{lib}" >/dev/null 2>&1; document_distillation_runtime_id'],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return completed.stdout.strip()


@unittest.skipUnless(redis_server_available(), "redis-server binary not available in this environment")
@unittest.skipUnless(_LIB_LOCAL_STACK.exists(), "lib-local-stack.sh not found")
class DocumentDistillationRuntimeQueueE2ETests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        self.redis_box = IsolatedRedis(prefix="doc-distill-e2e-redis-")
        self.redis_box.start()
        # `tearDown` does not run when `setUp` raises, so everything after the
        # server is started has to clean it up itself or the throwaway
        # redis-server outlives the test run.
        self.addCleanup(self.redis_box.stop)
        self.tmp = tempfile.TemporaryDirectory(prefix="doc-distill-e2e-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)

        self.worktree_a = self._make_worktree(root / "worktree-a")
        self.worktree_b = self._make_worktree(root / "worktree-b")
        self.runtime_a = _shell_runtime_id(self.worktree_a)
        self.runtime_b = _shell_runtime_id(self.worktree_b)
        self.assertNotEqual(self.runtime_a, self.runtime_b)

        # Same run id in both namespaces, in separate storage.
        self.run_dir_a = self.worktree_a / "runs" / SHARED_RUN_ID
        self.run_dir_b = self.worktree_b / "runs" / SHARED_RUN_ID
        self.receipts_a = self.worktree_a / "receipts"
        self.receipts_b = self.worktree_b / "receipts"

    @staticmethod
    def _make_worktree(path: Path) -> Path:
        (path / "scripts" / "dev").mkdir(parents=True, exist_ok=True)
        shutil.copy2(_LIB_LOCAL_STACK, path / "scripts" / "dev" / "lib-local-stack.sh")
        return path.resolve()

    def _env(self, *, runtime_id: str, run_dir: Path, receipts: Path, cwd: Path) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            {
                "DOCUMENT_DISTILLATION_RUNTIME_ID": runtime_id,
                "REDIS_URL": f"redis://127.0.0.1:{self.redis_box.port}",
                "PYTHONPATH": str(_BACKEND_DIR),
                "PYTHONPYCACHEPREFIX": str(Path(self.tmp.name) / "pycache"),
                "TEST_RUN_DIR": str(run_dir),
                "DOCUMENT_DISTILLATION_PROCESS_IDENTITY_DIR": str(receipts),
                "LLM_MOCK_MODE": "true",
            }
        )
        env.pop("DOCUMENT_DISTILLATION_WORKER_TIMEOUT_SECONDS", None)
        del cwd
        return env

    def _run_subprocess(self, script: str, *, runtime_id: str, run_dir: Path, receipts: Path, cwd: Path):
        completed = subprocess.run(
            [sys.executable, "-c", script],
            env=self._env(runtime_id=runtime_id, run_dir=run_dir, receipts=receipts, cwd=cwd),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=180,
        )
        if completed.returncode != 0:
            self.fail(f"subprocess failed ({completed.returncode}):\n{completed.stderr}")
        return json.loads(completed.stdout.strip().splitlines()[-1])

    # ── Redis helpers (read-only unless stated) ──────────────────────────
    def _redis_call(self, coroutine_factory):
        async def run():
            from arq.connections import create_pool

            redis = await create_pool(self.redis_box.redis_settings())
            try:
                return await coroutine_factory(redis)
            finally:
                await redis.close()

        return asyncio.run(run())

    def _all_keys(self) -> set[str]:
        async def fetch(redis):
            return {key.decode() if isinstance(key, bytes) else str(key) for key in await redis.keys("*")}

        return self._redis_call(fetch)

    def _queue_members(self, queue_name: str) -> set[str]:
        async def fetch(redis):
            members = await redis.zrange(queue_name, 0, -1)
            return {m.decode() if isinstance(m, bytes) else str(m) for m in members}

        return self._redis_call(fetch)

    def _result_info(self, job_id: str, queue_name: str):
        async def fetch(redis):
            from arq.jobs import Job

            return await Job(job_id, redis, _queue_name=queue_name).result_info()

        return self._redis_call(fetch)

    def _read_identity_line(self, proc: subprocess.Popen, label: str) -> dict:
        for _ in range(50):
            line = proc.stdout.readline()
            if not line:
                break
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue  # import-time banner, not the identity line
        self.fail(f"worker {label} never reported its import-time identity")

    # ── tests ────────────────────────────────────────────────────────────
    def test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts(self) -> None:
        """Import-time resolution, proven per process, with a live receipt."""
        from app.services.document_distillation_process_identity import process_started_at
        if not process_started_at(os.getpid()):
            self.skipTest("OS ps lstart is unavailable; live cross-process receipt binding requires host process metadata")
        procs = {}
        try:
            for label, runtime_id, worktree, receipts in (
                ("a", self.runtime_a, self.worktree_a, self.receipts_a),
                ("b", self.runtime_b, self.worktree_b, self.receipts_b),
            ):
                procs[label] = subprocess.Popen(
                    [sys.executable, "-c", _LIVE_IDENTITY_SCRIPT],
                    env=self._env(
                        runtime_id=runtime_id,
                        run_dir=self.worktree_a / "unused",
                        receipts=receipts,
                        cwd=worktree,
                    ),
                    cwd=str(worktree),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )

            reported = {}
            for label, proc in procs.items():
                # Importing the pipeline emits third-party banners on stdout, so
                # read until the identity line. Never touch `proc.stderr` here:
                # the child is still alive by design, so reading it would block
                # forever waiting for a stream that is never closed.
                reported[label] = self._read_identity_line(proc, label)

            queue_a = reported["a"]["queue_name"]
            queue_b = reported["b"]["queue_name"]
            self.assertEqual(queue_a, f"arq:document_distillation:{self.runtime_a}")
            self.assertNotEqual(queue_a, queue_b)
            self.assertEqual(reported["a"]["identity"]["job_prefix"], f"document-distillation:{self.runtime_a}")
            self.assertNotEqual(
                reported["a"]["identity"]["job_prefix"], reported["b"]["identity"]["job_prefix"]
            )

            from app.services.document_distillation_process_identity import (
                WORKER_ROLE,
                verify_process_identity_receipt,
            )

            for label, receipts, runtime_id, worktree in (
                ("a", self.receipts_a, self.runtime_a, self.worktree_a),
                ("b", self.receipts_b, self.runtime_b, self.worktree_b),
            ):
                verdict = verify_process_identity_receipt(
                    WORKER_ROLE,
                    expected_pid=procs[label].pid,
                    expected_runtime_id=runtime_id,
                    expected_queue_name=f"arq:document_distillation:{runtime_id}",
                    expected_cwd=str(worktree),
                    receipt_dir=receipts,
                )
                # Bound to this live process: pid, start time, cwd and the
                # namespace it actually resolved at import time.
                self.assertTrue(verdict["ok"], f"{label}: {verdict['problems']}")
                self.assertEqual(verdict["receipt"]["queue_name"], reported[label]["queue_name"])

            # ...and neither receipt is proof for the other worktree.
            cross = verify_process_identity_receipt(
                WORKER_ROLE,
                expected_pid=procs["a"].pid,
                expected_runtime_id=self.runtime_a,
                expected_queue_name=f"arq:document_distillation:{self.runtime_a}",
                receipt_dir=self.receipts_b,
            )
            self.assertFalse(cross["ok"])
        finally:
            for proc in procs.values():
                try:
                    proc.stdin.write("\n")
                    proc.stdin.flush()
                except (OSError, ValueError):
                    pass
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:  # pragma: no cover
                    proc.kill()
                    proc.wait(timeout=10)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        stream.close()

    def test_foreign_worker_cannot_consume_and_global_keys_do_not_collide(self) -> None:
        queue_a = f"arq:document_distillation:{self.runtime_a}"
        queue_b = f"arq:document_distillation:{self.runtime_b}"

        produced_a = self._run_subprocess(
            _PRODUCER_SCRIPT,
            runtime_id=self.runtime_a,
            run_dir=self.run_dir_a,
            receipts=self.receipts_a,
            cwd=self.worktree_a,
        )
        produced_b = self._run_subprocess(
            _PRODUCER_SCRIPT,
            runtime_id=self.runtime_b,
            run_dir=self.run_dir_b,
            receipts=self.receipts_b,
            cwd=self.worktree_b,
        )

        job_a = produced_a["enqueue"]["job_id"]
        job_b = produced_b["enqueue"]["job_id"]
        self.assertEqual(job_a, f"document-distillation:{self.runtime_a}:{SHARED_RUN_ID}:1")
        self.assertEqual(job_b, f"document-distillation:{self.runtime_b}:{SHARED_RUN_ID}:1")
        # Identical run id and attempt number, yet no shared global key.
        self.assertNotEqual(job_a, job_b)

        self.assertEqual(self._queue_members(queue_a), {job_a})
        self.assertEqual(self._queue_members(queue_b), {job_b})
        keys = self._all_keys()
        self.assertIn(f"arq:job:{job_a}", keys)
        self.assertIn(f"arq:job:{job_b}", keys)

        # The persisted run state carries the same namespace as the job id.
        self.assertEqual(
            produced_a["state"]["queue_identity"],
            {
                "schema_version": "document_distillation_queue/v1",
                "runtime_id": self.runtime_a,
                "queue_name": queue_a,
            },
        )
        self.assertEqual(produced_a["state"]["job_id"], job_a)

        # ── the actual defect: worktree B must not be able to take A's job ──
        worker_b = self._run_subprocess(
            _WORKER_SCRIPT,
            runtime_id=self.runtime_b,
            run_dir=self.run_dir_b,
            receipts=self.receipts_b,
            cwd=self.worktree_b,
        )
        self.assertEqual(worker_b["queue_name"], queue_b)
        self.assertEqual(self._queue_members(queue_a), {job_a}, "B drained A's queue")
        self.assertNotIn(f"arq:result:{job_a}", self._all_keys())
        state_a = json.loads((self.run_dir_a / "run_state.json").read_text(encoding="utf-8"))
        self.assertEqual(state_a["stage"], "queued", "B advanced A's run")
        # B did consume its own job, so this is isolation, not a dead worker.
        self.assertEqual(worker_b["state"]["stage"], "source_ready")
        self.assertEqual(self._queue_members(queue_b), set())

        # ── and worktree A must be able to take it ──
        worker_a = self._run_subprocess(
            _WORKER_SCRIPT,
            runtime_id=self.runtime_a,
            run_dir=self.run_dir_a,
            receipts=self.receipts_a,
            cwd=self.worktree_a,
        )
        self.assertEqual(worker_a["queue_name"], queue_a)
        self.assertEqual(worker_a["state"]["stage"], "source_ready")
        self.assertEqual(self._queue_members(queue_a), set())

        result_a = self._result_info(job_a, queue_a)
        self.assertIsNotNone(result_a)
        self.assertTrue(result_a.success)
        # The result is stamped with A's queue, which is what the recovery path
        # checks before it will believe a result belongs to this namespace.
        self.assertEqual(result_a.queue_name, queue_a)
        self.assertEqual(result_a.result, {"run_id": SHARED_RUN_ID, "source_ready": True})

        result_b = self._result_info(job_b, queue_b)
        self.assertIsNotNone(result_b)
        self.assertEqual(result_b.queue_name, queue_b)

        # ── every key belongs to one namespace or the other ──
        expected_prefixes = tuple(
            f"arq:{kind}:{job}" for kind in ("job", "result", "in-progress", "retry") for job in (job_a, job_b)
        )
        for key in self._all_keys():
            self.assertTrue(
                key in {queue_a, queue_b, f"{queue_a}:health-check", f"{queue_b}:health-check"}
                or key in expected_prefixes,
                f"unexpected/unattributable key left in Redis: {key}",
            )

        # Precise cleanup, then prove nothing of ours survived.
        async def cleanup(redis):
            keys = [queue_a, queue_b, f"{queue_a}:health-check", f"{queue_b}:health-check"]
            keys.extend(expected_prefixes)
            await redis.delete(*keys)

        self._redis_call(cleanup)
        self.assertEqual(self._all_keys(), set())


if __name__ == "__main__":
    unittest.main()
