"""MCP general task tests — AC 12, 21, 22, 23."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, ANY

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestGeneralTaskAutoMatch(unittest.TestCase):
    """AC 12, 21-23: auto-match skill when skill_id not provided."""

    # AC 12: MCP run_general_task without skill_id + available general skill → auto-match
    @patch("app.services.general_task_service._run_task")
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.execute")
    @patch("app.services.general_task_service.fetch_one")
    def test_ac12_auto_match_success(self, mock_fetch_one, mock_execute, mock_executor, mock_run):
        from app.services.general_task_service import create_general_task

        conn = MagicMock()

        # _resolve_general_skill query returns a match
        # Then Gate 1-5 queries
        mock_fetch_one.side_effect = [
            # _resolve_general_skill: found skill
            {"skill_id": "sk1"},
            # Gate 1: skill exists
            {"skill_id": "sk1", "execution_profile": "general_flexible",
             "status": "published", "skill_name": "Test Skill"},
            # Gate 4: installed
            {"install_id": "i1"},
            # Gate 5: published version
            {"skill_version_id": "sv1", "clinical_intent": "test", "skill_md_path": None},
        ]

        result = create_general_task(conn, {"input_text": "summarize this"})
        self.assertEqual(result["status"], "queued")
        self.assertIn("run_id", result)

    # AC 21: HTTP POST without skill_id + available skill → success
    # (Same as AC12 — service layer is unified)
    @patch("app.services.general_task_service._run_task")
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.execute")
    @patch("app.services.general_task_service.fetch_one")
    def test_ac21_http_auto_match(self, mock_fetch_one, mock_execute, mock_executor, mock_run):
        from app.services.general_task_service import create_general_task

        conn = MagicMock()
        mock_fetch_one.side_effect = [
            {"skill_id": "sk1"},
            {"skill_id": "sk1", "execution_profile": "general_flexible",
             "status": "published", "skill_name": "Test"},
            {"install_id": "i1"},
            {"skill_version_id": "sv1", "clinical_intent": "test", "skill_md_path": None},
        ]

        # Simulate HTTP request (payload from model_dump with skill_id=None)
        payload = {"skill_id": None, "input_text": "test", "input_files": [], "options": {}}
        result = create_general_task(conn, payload)
        self.assertEqual(result["status"], "queued")

    # AC 22: HTTP POST without skill_id + no available skill → NO_MATCHING_SKILL
    @patch("app.services.general_task_service.fetch_one")
    def test_ac22_no_matching_skill(self, mock_fetch_one):
        from app.services.general_task_service import create_general_task

        conn = MagicMock()
        # _resolve_general_skill returns None
        mock_fetch_one.return_value = None

        with self.assertRaises(ValueError) as ctx:
            create_general_task(conn, {"input_text": "test"})
        self.assertIn("NO_MATCHING_SKILL", str(ctx.exception))

    # AC 23: MCP and HTTP get same match semantics (consistency)
    @patch("app.services.general_task_service._run_task")
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.execute")
    @patch("app.services.general_task_service.fetch_one")
    def test_ac23_mcp_http_consistency(self, mock_fetch_one, mock_execute, mock_executor, mock_run):
        """Both MCP (no skill_id key) and HTTP (skill_id=None) go through same path."""
        from app.services.general_task_service import create_general_task

        conn = MagicMock()

        def reset_mocks():
            mock_fetch_one.reset_mock()
            mock_fetch_one.side_effect = [
                {"skill_id": "sk1"},
                {"skill_id": "sk1", "execution_profile": "general_flexible",
                 "status": "published", "skill_name": "Test"},
                {"install_id": "i1"},
                {"skill_version_id": "sv1", "clinical_intent": "test", "skill_md_path": None},
            ]

        # MCP-style: no skill_id in payload
        reset_mocks()
        r1 = create_general_task(conn, {"input_text": "test"})

        # HTTP-style: skill_id=None in payload
        reset_mocks()
        r2 = create_general_task(conn, {"skill_id": None, "input_text": "test"})

        # Both succeed
        self.assertEqual(r1["status"], "queued")
        self.assertEqual(r2["status"], "queued")


if __name__ == "__main__":
    unittest.main()
