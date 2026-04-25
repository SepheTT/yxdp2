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
             patch.object(orchestrator, "execute") as mock_execute:
            rows = orchestrator.ensure_initial_case_skill_runs(
                object(),
                "rr",
                [{"skill_id": "a", "capability_type": "chart_qc", "sequence_no": 0}],
            )

        self.assertEqual(rows, existing)
        self.assertEqual(mock_fetch.call_count, 2)
        self.assertIn("worker_restart_resume", mock_execute.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
