"""Contract for the live backend/worker identity receipts.

Neither an open port nor ARQ's own ``<queue>:health-check`` key proves which
namespace a *running* process resolved: the health key carries no pid, cwd or
commit, and a process started before a config change keeps serving the old queue
while every script reports the new one. So each managed process publishes what it
itself resolved, and ``status`` only calls the stack healthy when those receipts
bind to the live processes.

Every check here is a refusal test: a receipt that cannot be tied to a live
process with a matching start time, cwd and namespace proves nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services import document_distillation_process_identity as identity_module  # noqa: E402
from app.services.document_distillation_process_identity import (  # noqa: E402
    PROCESS_IDENTITY_SCHEMA_VERSION,
    WORKER_ROLE,
    build_process_identity,
    process_started_at,
    read_process_identity_receipt,
    receipt_path,
    verify_process_identity_receipt,
    write_process_identity_receipt,
)
from app.services.document_distillation_queue_identity import resolve_queue_identity  # noqa: E402

_IDENTITY = resolve_queue_identity("local-aaaa")
_OTHER_IDENTITY = resolve_queue_identity("local-bbbb")


class ReceiptWriteTests(unittest.TestCase):
    def test_receipt_records_the_frozen_non_sensitive_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_process_identity_receipt(
                WORKER_ROLE, identity=_IDENTITY, receipt_dir=Path(tmp)
            )
            payload = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(payload["schema_version"], PROCESS_IDENTITY_SCHEMA_VERSION)
        for field in (
            "role",
            "pid",
            "process_started_at",
            "cwd",
            "mode",
            "runtime_id",
            "queue_name",
            "job_prefix",
            "git_commit",
            "worktree_dirty",
        ):
            self.assertIn(field, payload, field)
        self.assertEqual(payload["pid"], os.getpid())
        self.assertEqual(payload["queue_name"], _IDENTITY.queue_name)
        # Nothing that could leak a secret: no env dump, no argv, no api keys.
        serialized = json.dumps(payload)
        self.assertNotIn("API_KEY", serialized)
        self.assertNotIn("environ", serialized)

    def test_worker_receipt_records_the_queue_the_settings_class_exposes(self) -> None:
        """Not what the resolver would answer if asked again.

        A worker whose ARQ settings were built from a different resolution than
        the one the receipt reports is exactly the drift status must catch.
        """
        with tempfile.TemporaryDirectory() as tmp:
            identity_module.write_worker_process_identity_receipt(
                queue_name="arq:document_distillation:local-from-class",
                identity=_IDENTITY,
                receipt_dir=Path(tmp),
            )
            payload = read_process_identity_receipt(WORKER_ROLE, receipt_dir=Path(tmp))
        assert payload is not None
        self.assertEqual(payload["queue_name"], "arq:document_distillation:local-from-class")

    def test_write_is_atomic_and_leaves_no_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write_process_identity_receipt(WORKER_ROLE, identity=_IDENTITY, receipt_dir=Path(tmp))
            write_process_identity_receipt(WORKER_ROLE, identity=_IDENTITY, receipt_dir=Path(tmp))
            entries = sorted(p.name for p in Path(tmp).iterdir())
        # A half-written receipt would be read as a mismatch and reported as an
        # unhealthy stack, so the swap must be rename-based.
        self.assertEqual(entries, [f"{WORKER_ROLE}.identity.json"])

    def test_a_new_process_overwrites_only_its_own_role(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write_process_identity_receipt("backend", identity=_IDENTITY, receipt_dir=Path(tmp))
            write_process_identity_receipt(WORKER_ROLE, identity=_IDENTITY, receipt_dir=Path(tmp))
            write_process_identity_receipt(WORKER_ROLE, identity=_OTHER_IDENTITY, receipt_dir=Path(tmp))
            backend = read_process_identity_receipt("backend", receipt_dir=Path(tmp))
            worker = read_process_identity_receipt(WORKER_ROLE, receipt_dir=Path(tmp))
        assert backend is not None and worker is not None
        self.assertEqual(backend["runtime_id"], "local-aaaa")
        self.assertEqual(worker["runtime_id"], "local-bbbb")


class ReceiptVerificationTests(unittest.TestCase):
    def setUp(self):
        # Contract tests supply process metadata; real OS binding is tested below.
        for name, value in (("process_started_at", "synthetic-start"),
                            ("process_elapsed_seconds", 100), ("process_cwd", os.getcwd())):
            fixture = patch.object(identity_module, name, return_value=value)
            fixture.start()
            self.addCleanup(fixture.stop)

    def test_unknown_process_start_time_is_not_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp, process_started_at="")
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_start_time_missing", result["problems"])

    def _write(self, tmp: str, **overrides) -> Path:
        payload = build_process_identity(WORKER_ROLE, identity=_IDENTITY)
        payload.update(overrides)
        path = receipt_path(WORKER_ROLE, receipt_dir=Path(tmp))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _verify(self, tmp: str, **kwargs):
        defaults = {
            "expected_pid": os.getpid(),
            "expected_runtime_id": _IDENTITY.runtime_id,
            "expected_queue_name": _IDENTITY.queue_name,
            "expected_cwd": os.getcwd(),
            "receipt_dir": Path(tmp),
        }
        defaults.update(kwargs)
        return verify_process_identity_receipt(WORKER_ROLE, **defaults)

    def test_a_live_self_written_receipt_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write_process_identity_receipt(WORKER_ROLE, identity=_IDENTITY, receipt_dir=Path(tmp))
            result = self._verify(tmp)
        self.assertTrue(result["ok"], result["problems"])

    def test_missing_receipt_is_not_healthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_missing_or_unreadable", result["problems"])

    def test_unreadable_receipt_is_not_healthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = receipt_path(WORKER_ROLE, receipt_dir=Path(tmp))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{not json", encoding="utf-8")
            result = self._verify(tmp)
        self.assertFalse(result["ok"])

    def test_receipt_for_a_dead_pid_is_rejected(self) -> None:
        dead_pid = _spawn_and_reap()
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp, pid=dead_pid, process_started_at="whenever")
            result = self._verify(tmp, expected_pid=dead_pid)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_pid_not_running", result["problems"])

    def test_pid_reuse_is_caught_by_the_recorded_start_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Same live pid, a start time from a previous process generation.
            self._write(tmp, process_started_at="Mon Jan  1 00:00:00 1990")
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_pid_reused", result["problems"])

    def test_receipt_bound_to_another_pid_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write_process_identity_receipt(WORKER_ROLE, identity=_IDENTITY, receipt_dir=Path(tmp))
            result = self._verify(tmp, expected_pid=os.getpid() + 1)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_pid_not_the_live_process", result["problems"])

    def test_receipt_from_another_worktree_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp, cwd="/some/other/worktree")
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertTrue(
            {"receipt_cwd_mismatch", "receipt_cwd_not_expected_worktree"} & set(result["problems"]),
            result["problems"],
        )

    def test_namespace_drift_between_script_and_process_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write_process_identity_receipt(WORKER_ROLE, identity=_OTHER_IDENTITY, receipt_dir=Path(tmp))
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_runtime_id_mismatch", result["problems"])
        self.assertIn("receipt_queue_name_mismatch", result["problems"])

    def test_code_commit_drift_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp, git_commit="0000000000000000000000000000000000000000")
            result = self._verify(tmp, expected_git_commit="1111111111111111111111111111111111111111")
        self.assertFalse(result["ok"])
        self.assertIn("receipt_git_commit_mismatch", result["problems"])

    def test_unknown_schema_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp, schema_version="document_distillation_process_identity/v99")
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_schema_unknown", result["problems"])

    def test_receipt_written_before_the_process_started_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = receipt_path(WORKER_ROLE, receipt_dir=Path(tmp))
            write_process_identity_receipt(WORKER_ROLE, identity=_IDENTITY, receipt_dir=Path(tmp))
            # A receipt older than the process claiming it belongs to a previous
            # generation of that process, however plausible its contents look.
            stale = time.time() - 86_400
            os.utime(path, (stale, stale))
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_older_than_process", result["problems"])

    def test_role_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp, role="backend")
            result = self._verify(tmp)
        self.assertFalse(result["ok"])
        self.assertIn("receipt_role_mismatch", result["problems"])


class LiveSubprocessBindingTests(unittest.TestCase):
    """A receipt must bind to the pid/start time/cwd of a *real* other process."""

    def test_receipt_written_by_a_fresh_subprocess_binds_to_that_process(self) -> None:
        if not process_started_at(os.getpid()):
            self.skipTest("OS ps lstart is unavailable in this sandbox; real process receipt binding cannot be proven")
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as workdir:
            ready = Path(tmp) / "ready"
            script = f"""
import sys, time
from pathlib import Path
sys.path.insert(0, {str(_BACKEND_DIR)!r})
from app.services.document_distillation_process_identity import write_process_identity_receipt
from app.services.document_distillation_queue_identity import resolve_queue_identity
write_process_identity_receipt({WORKER_ROLE!r}, identity=resolve_queue_identity('local-aaaa'), receipt_dir=Path({tmp!r}))
Path({str(ready)!r}).write_text('1')
time.sleep(30)
"""
            proc = subprocess.Popen(
                [sys.executable, "-c", script],
                cwd=workdir,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and not ready.exists():
                    time.sleep(0.05)
                self.assertTrue(ready.exists(), "subprocess never wrote its receipt")

                receipt = read_process_identity_receipt(WORKER_ROLE, receipt_dir=Path(tmp))
                assert receipt is not None
                self.assertEqual(receipt["pid"], proc.pid)
                self.assertEqual(receipt["process_started_at"], process_started_at(proc.pid))
                self.assertEqual(receipt["cwd"], str(Path(workdir).resolve()))

                good = verify_process_identity_receipt(
                    WORKER_ROLE,
                    expected_pid=proc.pid,
                    expected_runtime_id="local-aaaa",
                    expected_queue_name=_IDENTITY.queue_name,
                    receipt_dir=Path(tmp),
                )
                self.assertTrue(good["ok"], good["problems"])

                # ...and this test process is *not* the worker the receipt names.
                wrong = verify_process_identity_receipt(
                    WORKER_ROLE,
                    expected_pid=os.getpid(),
                    expected_runtime_id="local-aaaa",
                    expected_queue_name=_IDENTITY.queue_name,
                    receipt_dir=Path(tmp),
                )
                self.assertFalse(wrong["ok"])
                self.assertIn("receipt_pid_not_the_live_process", wrong["problems"])
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:  # pragma: no cover
                    proc.kill()
                    proc.wait(timeout=10)

            # Once that process is gone the same receipt must stop being proof.
            after_exit = verify_process_identity_receipt(
                WORKER_ROLE,
                expected_pid=proc.pid,
                expected_runtime_id="local-aaaa",
                expected_queue_name=_IDENTITY.queue_name,
                receipt_dir=Path(tmp),
            )
            self.assertFalse(after_exit["ok"])
            self.assertIn("receipt_pid_not_running", after_exit["problems"])


def _spawn_and_reap() -> int:
    """A pid that is guaranteed to be dead and fully reaped."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=30)
    return proc.pid


if __name__ == "__main__":
    unittest.main()
