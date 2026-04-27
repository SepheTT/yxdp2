"""Worker-level tests for V2 blocked-path atomicity.

Locks down the invariant codified by ``45df837`` (commit message:
"tenth codex review pass — atomic blocked-path mark + commit"):

When ``execute_v2_declarative`` raises ``V2RunnerError`` with
``derived_status='blocked'``, the V2 driver has already RELEASEd its
savepoint, so audit_persist / persist_findings / finalize_run writes
are pending in the **primary** connection's outer transaction. Worker
must:

  1. Mark the current ``case_skill_run`` terminal **on the primary
     connection** (NOT a fresh conn) so the qc_run mark commits
     atomically with the V2 writes.
  2. Issue a single ``conn.commit()`` afterwards covering V2 writes +
     qc_run terminal + review_run_event.
  3. If the mark itself raises, roll back the primary tx (so V2 writes
     don't ship without a terminal qc_run) and fall back to a fresh
     conn just to mark the case_skill_run failed.

The window we are guarding against: review_runs flips to ``blocked``
and finding rows land, but ``qc_run`` stays ``running`` because the
mark happened *after* the commit. ``claim_review_run_for_execution``
only re-claims ``status='queued'`` rows, so a process crash in that
window leaves the run permanently stuck.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _make_primary_conn():
    """Build a tracked primary connection that records commit/rollback order."""
    primary = MagicMock(name="primary_conn")
    primary._calls = []

    def _record(name):
        def _impl(*a, **kw):
            primary._calls.append(name)
        return _impl

    primary.commit.side_effect = _record("commit")
    primary.rollback.side_effect = _record("rollback")
    return primary


def _ctx(value):
    """Wrap ``value`` in a context manager that returns it from __enter__."""
    cm = MagicMock()
    cm.__enter__.return_value = value
    cm.__exit__.return_value = False
    return cm


class V2BlockedPathAtomicMarkTests(unittest.TestCase):
    """Happy-path of the blocked branch: mark on primary conn before commit,
    so the V2 writes + qc_run terminal land in one transaction."""

    def _drive_one_blocked_run(self):
        """Drive _execute_review_workflow_sync once with V2 raising blocked.
        Returns (mark_calls, primary_conn, get_conn_calls).
        """
        from app.worker import _execute_review_workflow_sync
        from app.skills_runtime.v2_driver import V2RunnerError

        primary = _make_primary_conn()
        # _execute_review_workflow_sync opens the primary connection once.
        get_conn_mock = MagicMock(side_effect=[_ctx(primary)])

        # The single qc_run row that will be dispatched.
        csr_row = {
            "case_skill_run_id": "csr-blocked",
            "skill_id": "sk-1",
            "capability_type": "pharma_analysis",
            "status": "pending",
        }

        # Track the order in which mark_case_skill_run_terminal is called
        # relative to primary.commit().
        mark_calls: list[dict] = []

        def _mark(conn_arg, csr_id, *, status, error_text=None):
            mark_calls.append({
                "conn_is_primary": conn_arg is primary,
                "csr_id": csr_id,
                "status": status,
                "error_text": error_text,
                # Snapshot how many commits have happened on the primary
                # conn so far. The blocked-path mark MUST land before the
                # primary's final commit (which is the loop-tail commit).
                "primary_commits_seen_so_far": primary._calls.count("commit"),
            })

        # The ``raise`` simulates v2_driver releasing its savepoint and
        # then throwing back to the worker with derived_status='blocked'.
        # By the time this fires V2 writes (audit/findings/finalize) are
        # pending on the primary conn's outer tx. Mark + commit must come
        # next.
        def _raise_blocked(conn_arg, *_a, **_kw):
            raise V2RunnerError("V2 pipeline halted", derived_status="blocked")

        with patch("app.worker.get_conn", get_conn_mock), \
             patch("app.worker.claim_review_run_for_execution",
                   return_value={"claimed": True, "engine_profile": "medical_strict"}), \
             patch("app.worker._build_workflow_state",
                   return_value={"selected_skills": [{"skill_id": "sk-1"}]}), \
             patch("app.worker.freeze_catalog_snapshot_for_review", return_value="hash-1"), \
             patch("app.worker.ensure_initial_case_skill_runs", return_value=[csr_row]), \
             patch("app.worker.mark_case_skill_runs_running"), \
             patch("app.worker.mark_case_skill_run_execution_path"), \
             patch("app.worker.append_review_run_event"), \
             patch("app.worker._state_for_case_skill_run", return_value={"state": "x"}), \
             patch("app.worker._load_skill_version_for_dispatch", return_value={"skill_version_id": "v1"}), \
             patch("app.worker.should_use_v2_runner") as mock_decide, \
             patch("app.worker.execute_v2_declarative", side_effect=_raise_blocked), \
             patch("app.worker.mark_case_skill_run_terminal", side_effect=_mark), \
             patch("app.worker.persist_review_aggregate_status", return_value="blocked"), \
             patch("app.worker.push_event"), \
             patch("app.worker.push_complete"), \
             patch("app.worker.push_error"):
            mock_decide.return_value = MagicMock(use_v2=True, execution_path="v2_declarative")
            _execute_review_workflow_sync("rr-1")

        return mark_calls, primary, get_conn_mock

    def test_mark_terminal_runs_on_primary_conn_before_loop_commit(self) -> None:
        """The mark for the blocked case_skill_run must use the primary
        conn (so its row lands in the same transaction as V2 writes) and
        must come before the primary's loop-tail commit."""
        mark_calls, primary, get_conn_mock = self._drive_one_blocked_run()

        # Exactly one mark for this case_skill_run.
        csr_marks = [c for c in mark_calls if c["csr_id"] == "csr-blocked"]
        self.assertEqual(len(csr_marks), 1, f"expected one mark, got {csr_marks}")
        mark = csr_marks[0]

        # The mark used the PRIMARY conn — never a fresh conn — so the
        # qc_run terminal commit is bundled with the V2 writes.
        self.assertTrue(mark["conn_is_primary"],
                        "blocked-path mark must use primary conn, not fresh")

        # status is 'failed' for blocked V2 (worker maps workflow_status
        # 'failed' -> case_status 'failed' on V2RunnerError).
        self.assertEqual(mark["status"], "failed")

        # The mark was issued during the loop body. The loop body emits
        # commits at: (a) after mark_case_skill_runs_running, (b) after
        # mark_case_skill_run_execution_path, (c) the loop-tail commit
        # bundling V2 writes + terminal mark + skill_event. The mark must
        # land BEFORE the loop-tail commit — i.e. before the third commit.
        # We assert the mark was observed with at most 2 prior commits
        # (the running-mark + execution-path commits). Anything >= 3
        # would prove the mark slipped past the V2-writes commit window.
        self.assertLessEqual(
            mark["primary_commits_seen_so_far"], 2,
            "blocked-path mark observed AFTER the loop-tail commit; "
            "V2 writes would commit without a terminal qc_run",
        )

        # No extra fresh-conn was opened for the mark on the happy path
        # (only the primary get_conn at the top of the function).
        self.assertEqual(
            get_conn_mock.call_count, 1,
            "happy blocked path must NOT open a fresh conn for the mark",
        )


class V2BlockedPathFallbackTests(unittest.TestCase):
    """If ``mark_case_skill_run_terminal`` raises mid-transaction, worker
    must roll back the primary tx (so V2 writes don't ship orphaned) and
    re-mark on a fresh conn to keep state consistent."""

    def test_mark_failure_rolls_back_primary_then_marks_on_fresh_conn(self) -> None:
        from app.worker import _execute_review_workflow_sync
        from app.skills_runtime.v2_driver import V2RunnerError

        primary = _make_primary_conn()
        fresh = _make_primary_conn()

        # Two contexts: primary at top, fresh for the mark fallback. The
        # err handler at the bottom of _execute_review_workflow_sync would
        # also open a fresh conn if the outer try raised, so we provide a
        # third spare in case it gets there — the test still asserts on
        # what the blocked-path branch did.
        get_conn_mock = MagicMock(side_effect=[_ctx(primary), _ctx(fresh), _ctx(_make_primary_conn())])

        csr_row = {
            "case_skill_run_id": "csr-blocked-2",
            "skill_id": "sk-1",
            "capability_type": "pharma_analysis",
            "status": "pending",
        }

        marks: list[dict] = []
        attempt = {"n": 0}

        def _mark(conn_arg, csr_id, *, status, error_text=None):
            attempt["n"] += 1
            marks.append({
                "attempt": attempt["n"],
                "conn_is_primary": conn_arg is primary,
                "conn_is_fresh": conn_arg is fresh,
                "csr_id": csr_id,
            })
            # First call (on primary) raises mid-tx; fallback (on fresh)
            # succeeds.
            if attempt["n"] == 1:
                raise RuntimeError("simulated mid-tx mark failure")

        def _raise_blocked(conn_arg, *_a, **_kw):
            raise V2RunnerError("V2 pipeline halted", derived_status="blocked")

        with patch("app.worker.get_conn", get_conn_mock), \
             patch("app.worker.claim_review_run_for_execution",
                   return_value={"claimed": True, "engine_profile": "medical_strict"}), \
             patch("app.worker._build_workflow_state",
                   return_value={"selected_skills": [{"skill_id": "sk-1"}]}), \
             patch("app.worker.freeze_catalog_snapshot_for_review", return_value="hash-1"), \
             patch("app.worker.ensure_initial_case_skill_runs", return_value=[csr_row]), \
             patch("app.worker.mark_case_skill_runs_running"), \
             patch("app.worker.mark_case_skill_run_execution_path"), \
             patch("app.worker.append_review_run_event"), \
             patch("app.worker._state_for_case_skill_run", return_value={"state": "x"}), \
             patch("app.worker._load_skill_version_for_dispatch", return_value={"skill_version_id": "v1"}), \
             patch("app.worker.should_use_v2_runner") as mock_decide, \
             patch("app.worker.execute_v2_declarative", side_effect=_raise_blocked), \
             patch("app.worker.mark_case_skill_run_terminal", side_effect=_mark), \
             patch("app.worker.persist_review_aggregate_status", return_value="blocked"), \
             patch("app.worker.push_event"), \
             patch("app.worker.push_complete"), \
             patch("app.worker.push_error"):
            mock_decide.return_value = MagicMock(use_v2=True, execution_path="v2_declarative")
            _execute_review_workflow_sync("rr-1")

        # Two marks on the SAME case_skill_run: first on primary (raises),
        # second on fresh (succeeds).
        self.assertEqual(len(marks), 2)
        self.assertTrue(marks[0]["conn_is_primary"])
        self.assertTrue(marks[1]["conn_is_fresh"])
        self.assertEqual(marks[0]["csr_id"], "csr-blocked-2")
        self.assertEqual(marks[1]["csr_id"], "csr-blocked-2")

        # The primary conn was rolled back (so V2 writes do NOT ship
        # alongside a still-running qc_run).
        self.assertIn(
            "rollback", primary._calls,
            "blocked-path must roll back primary tx when mark fails",
        )

        # The fresh conn was committed (so the case_skill_run still ends
        # in a terminal state).
        self.assertIn(
            "commit", fresh._calls,
            "blocked-path fallback must commit the fresh conn",
        )


class V2FailedPathFreshConnFallbackTests(unittest.TestCase):
    """For non-blocked V2RunnerError (savepoint ROLLBACKed by v2_driver),
    primary conn may be in aborted-tx state. Worker must mark the
    case_skill_run terminal on a fresh conn — and explicitly rollback the
    primary so subsequent siblings can use it. This must NOT bubble up to
    the outer fresh-conn handler (which would mark ALL active siblings
    failed and break sibling isolation)."""

    def test_failed_path_marks_on_fresh_conn_and_rolls_back_primary(self) -> None:
        from app.worker import _execute_review_workflow_sync
        from app.skills_runtime.v2_driver import V2RunnerError

        primary = _make_primary_conn()
        fresh = _make_primary_conn()
        get_conn_mock = MagicMock(side_effect=[_ctx(primary), _ctx(fresh)])

        csr_row = {
            "case_skill_run_id": "csr-failed",
            "skill_id": "sk-1",
            "capability_type": "pharma_analysis",
            "status": "pending",
        }

        marks: list[dict] = []

        def _mark(conn_arg, csr_id, *, status, error_text=None):
            marks.append({
                "conn_is_primary": conn_arg is primary,
                "conn_is_fresh": conn_arg is fresh,
                "csr_id": csr_id,
                "status": status,
            })

        def _raise_failed(conn_arg, *_a, **_kw):
            raise V2RunnerError("V2 pipeline halted", derived_status="failed")

        with patch("app.worker.get_conn", get_conn_mock), \
             patch("app.worker.claim_review_run_for_execution",
                   return_value={"claimed": True, "engine_profile": "medical_strict"}), \
             patch("app.worker._build_workflow_state",
                   return_value={"selected_skills": [{"skill_id": "sk-1"}]}), \
             patch("app.worker.freeze_catalog_snapshot_for_review", return_value="hash-1"), \
             patch("app.worker.ensure_initial_case_skill_runs", return_value=[csr_row]), \
             patch("app.worker.mark_case_skill_runs_running"), \
             patch("app.worker.mark_case_skill_run_execution_path"), \
             patch("app.worker.append_review_run_event"), \
             patch("app.worker._state_for_case_skill_run", return_value={"state": "x"}), \
             patch("app.worker._load_skill_version_for_dispatch", return_value={"skill_version_id": "v1"}), \
             patch("app.worker.should_use_v2_runner") as mock_decide, \
             patch("app.worker.execute_v2_declarative", side_effect=_raise_failed), \
             patch("app.worker.mark_case_skill_run_terminal", side_effect=_mark), \
             patch("app.worker.persist_review_aggregate_status", return_value="failed"), \
             patch("app.worker.push_event"), \
             patch("app.worker.push_complete"), \
             patch("app.worker.push_error"):
            mock_decide.return_value = MagicMock(use_v2=True, execution_path="v2_declarative")
            _execute_review_workflow_sync("rr-1")

        # Exactly one terminal mark, on the FRESH conn (not primary).
        self.assertEqual(len(marks), 1)
        self.assertFalse(marks[0]["conn_is_primary"])
        self.assertTrue(marks[0]["conn_is_fresh"])
        self.assertEqual(marks[0]["status"], "failed")

        # The primary conn was explicitly rolled back so subsequent
        # siblings can reuse it.
        self.assertIn(
            "rollback", primary._calls,
            "failed-path must rollback primary to clear aborted tx state",
        )

        # The fresh conn was committed so the case_skill_run is terminal.
        self.assertIn("commit", fresh._calls)


if __name__ == "__main__":
    unittest.main()
