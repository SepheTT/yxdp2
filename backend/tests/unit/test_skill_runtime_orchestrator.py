from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class SkillRuntimeOrchestratorTests(unittest.TestCase):
    def test_validate_rejects_duplicate_skill_id(self) -> None:
        from app.skill_runtime.orchestrator import ensure_initial_case_skill_runs

        with self.assertRaisesRegex(ValueError, "duplicate skill_id"):
            ensure_initial_case_skill_runs(
                object(),
                "rr",
                [
                    {"skill_id": "a", "capability_type": "chart_qc", "sequence_no": 0},
                    {"skill_id": "a", "capability_type": "chart_qc", "sequence_no": 1},
                ],
            )

    def test_validate_rejects_duplicate_sequence_no(self) -> None:
        from app.skill_runtime.orchestrator import ensure_initial_case_skill_runs

        with self.assertRaisesRegex(ValueError, "duplicate sequence_no"):
            ensure_initial_case_skill_runs(
                object(),
                "rr",
                [
                    {"skill_id": "a", "capability_type": "chart_qc", "sequence_no": 0},
                    {"skill_id": "b", "capability_type": "pharma_analysis", "sequence_no": 0},
                ],
            )

    def test_reentry_returns_existing_and_marks_running_pending(self) -> None:
        from app.skill_runtime import orchestrator

        existing = [
            {
                "case_skill_run_id": "csr-1",
                "skill_id": "a",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
                "status": "running",
                "is_active": True,
            }
        ]
        with patch.object(orchestrator, "fetch_case_skill_runs", side_effect=[existing, existing]) as mock_fetch, \
             patch.object(orchestrator, "fetch_all", return_value=[]), \
             patch.object(orchestrator, "execute") as mock_execute:
            rows = orchestrator.ensure_initial_case_skill_runs(
                object(),
                "rr",
                [{"skill_id": "a", "capability_type": "chart_qc", "sequence_no": 0}],
            )

        self.assertEqual(rows, existing)
        self.assertEqual(mock_fetch.call_count, 2)
        self.assertIn("worker_restart_resume", mock_execute.call_args.args[1])

    def test_initialization_fills_missing_selected_skills_when_overlay_exists(self) -> None:
        from app.skill_runtime import orchestrator

        existing = [
            {
                "case_skill_run_id": "rr",
                "skill_id": "chart",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
                "status": "pending",
                "is_active": True,
            }
        ]
        final_rows = [
            *existing,
            {
                "case_skill_run_id": "rr::pharma::attempt-1",
                "skill_id": "pharma",
                "capability_type": "pharma_analysis",
                "sequence_no": 1,
                "attempt_no": 1,
                "status": "pending",
                "is_active": True,
            },
        ]
        selected = [
            {"skill_id": "chart", "capability_type": "chart_qc", "sequence_no": 0},
            {"skill_id": "pharma", "capability_type": "pharma_analysis", "sequence_no": 1},
        ]
        with patch.object(orchestrator, "fetch_case_skill_runs", side_effect=[existing, final_rows]), \
             patch.object(orchestrator, "fetch_all", return_value=[]), \
             patch.object(orchestrator, "execute") as mock_execute:
            rows = orchestrator.ensure_initial_case_skill_runs(object(), "rr", selected, catalog_hash="hash-1")

        self.assertEqual(rows, final_rows)
        insert_calls = [
            call
            for call in mock_execute.call_args_list
            if "INSERT INTO qc_run" in call.args[1]
        ]
        self.assertEqual(len(insert_calls), 1)
        self.assertEqual(insert_calls[0].args[2][4], "pharma")

    def test_freeze_catalog_snapshot_reuses_existing_hash(self) -> None:
        from app.skill_runtime import orchestrator

        with patch.object(orchestrator, "fetch_one", return_value={"catalog_snapshot_hash": "hash-1"}), \
             patch.object(orchestrator, "execute") as mock_execute, \
             patch("app.qc_rules.loader.load_active_catalog") as mock_load:
            result = orchestrator.freeze_catalog_snapshot_for_review(object(), "rr")

        self.assertEqual(result, "hash-1")
        mock_execute.assert_not_called()
        mock_load.assert_not_called()

    def test_freeze_catalog_snapshot_writes_new_hash_once(self) -> None:
        from app.skill_runtime import orchestrator

        with patch.object(orchestrator, "fetch_one", return_value={"catalog_snapshot_hash": None}), \
             patch.object(orchestrator, "execute") as mock_execute, \
             patch("app.qc_rules.loader.load_active_catalog", return_value={"catalog_hash": "hash-2"}):
            result = orchestrator.freeze_catalog_snapshot_for_review(object(), "rr")

        self.assertEqual(result, "hash-2")
        self.assertIn("catalog_snapshot_hash", mock_execute.call_args.args[1])

    def test_create_retry_case_skill_run_attempt_supersedes_old_row(self) -> None:
        from app.skill_runtime import orchestrator

        old = {
            "case_skill_run_id": "rr::skill-a::attempt-1",
            "review_run_id": "rr",
            "run_type": "full",
            "rulebase_version": "cat-hash",
            "skill_id": "skill-a",
            "capability_type": "chart_qc",
            "status": "failed",
            "sequence_no": 0,
            "attempt_no": 1,
            "is_active": True,
        }
        latest = {"max_attempt": 1}
        with patch.object(orchestrator, "fetch_one", side_effect=[old, latest]), \
             patch.object(orchestrator, "execute") as mock_execute:
            result = orchestrator.create_retry_case_skill_run_attempt(object(), "rr", "rr::skill-a::attempt-1")

        self.assertEqual(result["case_skill_run_id"], "rr::skill-a::attempt-2")
        self.assertEqual(result["attempt_no"], 2)
        self.assertEqual(mock_execute.call_count, 3)
        self.assertIn("INSERT INTO qc_run", mock_execute.call_args_list[0].args[1])
        self.assertIn("superseded_by", mock_execute.call_args_list[1].args[1])
        self.assertIn("is_active = TRUE", mock_execute.call_args_list[2].args[1])

    def test_deactivate_orphan_case_skill_runs_marks_unselected_inactive(self) -> None:
        from app.skill_runtime import orchestrator

        orphan_rows = [{"case_skill_run_id": "rr::orphan::attempt-1"}]
        with patch.object(orchestrator, "fetch_all", return_value=orphan_rows) as mock_fetch_all, \
             patch.object(orchestrator, "execute") as mock_execute:
            ids = orchestrator.deactivate_orphan_case_skill_runs(
                object(),
                "rr",
                [
                    {"skill_id": "chart", "capability_type": "chart_qc", "sequence_no": 0},
                    {"skill_id": "pharma", "capability_type": "pharma_analysis", "sequence_no": 1},
                ],
            )

        self.assertEqual(ids, ["rr::orphan::attempt-1"])
        select_call = mock_fetch_all.call_args
        self.assertIn("SELECT", select_call.args[1])
        self.assertIn("is_active = TRUE", select_call.args[1])
        # NULL skill_id rows must be caught too — leaving them active would let the
        # worker iterate a blank-skill row and misattribute findings/artifacts.
        self.assertIn("skill_id IS NULL", select_call.args[1])
        self.assertIn("skill_id NOT IN", select_call.args[1])
        # selected_ids passed in sorted order (chart, pharma)
        self.assertEqual(select_call.args[2], ("rr", "chart", "pharma"))

        update_call = mock_execute.call_args
        self.assertIn("UPDATE qc_run", update_call.args[1])
        self.assertIn("SET is_active = FALSE", update_call.args[1])
        self.assertIn("skill_id IS NULL", update_call.args[1])
        self.assertIn("skill_id NOT IN", update_call.args[1])
        self.assertEqual(update_call.args[2], ("rr", "chart", "pharma"))

    def test_deactivate_orphan_case_skill_runs_noop_when_no_orphans(self) -> None:
        from app.skill_runtime import orchestrator

        with patch.object(orchestrator, "fetch_all", return_value=[]) as mock_fetch_all, \
             patch.object(orchestrator, "execute") as mock_execute:
            ids = orchestrator.deactivate_orphan_case_skill_runs(
                object(),
                "rr",
                [{"skill_id": "chart", "capability_type": "chart_qc", "sequence_no": 0}],
            )

        self.assertEqual(ids, [])
        mock_fetch_all.assert_called_once()
        mock_execute.assert_not_called()

    def test_ensure_initial_case_skill_runs_invokes_orphan_guard(self) -> None:
        from app.skill_runtime import orchestrator

        existing = [
            {
                "case_skill_run_id": "csr-chart",
                "skill_id": "chart",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
                "status": "pending",
                "is_active": True,
            }
        ]
        selected = [{"skill_id": "chart", "capability_type": "chart_qc", "sequence_no": 0}]
        with patch.object(orchestrator, "deactivate_orphan_case_skill_runs") as mock_guard, \
             patch.object(orchestrator, "fetch_case_skill_runs", side_effect=[existing, existing]), \
             patch.object(orchestrator, "execute"):
            orchestrator.ensure_initial_case_skill_runs(object(), "rr", selected)

        mock_guard.assert_called_once()
        # First positional arg is conn, second is review_run_id, third is normalized selected
        self.assertEqual(mock_guard.call_args.args[1], "rr")
        self.assertEqual(
            [s["skill_id"] for s in mock_guard.call_args.args[2]],
            ["chart"],
        )


if __name__ == "__main__":
    unittest.main()
