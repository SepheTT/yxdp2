from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestQcRunClaimLifecycle(unittest.TestCase):
    def _payload(self):
        from app.schemas.skill_runs import SkillRunCreateRequest

        return SkillRunCreateRequest(skill_id="sk-1", case_id="case-1")

    def test_chart_qc_skill_writes_overlay_after_review_run_created(self):
        from app.services.skill_run_router_service import create_skill_run

        mock_conn = MagicMock()
        with (
            patch("app.services.skill_run_router_service._load_skill_route_meta") as mock_skill,
            patch("app.services.skill_run_router_service._validate_case_request"),
            patch("app.services.skill_run_router_service._build_case_review_request", return_value=(MagicMock(), "case-1")),
            patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock) as mock_create,
            patch("app.services.skill_run_router_service.upsert_qc_run_overlay") as mock_overlay,
            patch("app.services.skill_run_router_service.write_run_manifest") as mock_manifest,
        ):
            mock_skill.return_value = {
                "skill_id": "sk-1",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
                "runtime_adapter": "workflow",
                "domain_engine": "clinical",
            }
            mock_create.return_value = ("run-1", "queued")
            mock_overlay.return_value = {"qc_run_id": "run-1", "review_run_id": "run-1"}

            result = asyncio.run(create_skill_run(mock_conn, self._payload(), user_id="u1", is_admin=False))

        self.assertEqual(result["run_id"], "run-1")
        mock_overlay.assert_called_once_with(
            mock_conn,
            review_run_id="run-1",
            run_type="full",
            skill_id="sk-1",
            capability_type="chart_qc",
        )
        mock_manifest.assert_called_once()

    def test_non_chart_qc_skill_does_not_write_overlay(self):
        from app.services.skill_run_router_service import create_skill_run

        mock_conn = MagicMock()
        with (
            patch("app.services.skill_run_router_service._load_skill_route_meta") as mock_skill,
            patch("app.services.skill_run_router_service._validate_case_request"),
            patch("app.services.skill_run_router_service._build_case_review_request", return_value=(MagicMock(), "case-1")),
            patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock) as mock_create,
            patch("app.services.skill_run_router_service.upsert_qc_run_overlay") as mock_overlay,
            patch("app.services.skill_run_router_service.write_run_manifest") as mock_manifest,
        ):
            mock_skill.return_value = {
                "skill_id": "sk-1",
                "skill_scope": "case",
                "capability_type": "medication_review",
                "execution_profile": "medical_strict",
                "runtime_adapter": "workflow",
                "domain_engine": "clinical",
            }
            mock_create.return_value = ("run-2", "queued")

            result = asyncio.run(create_skill_run(mock_conn, self._payload(), user_id="u1", is_admin=False))

        self.assertEqual(result["run_id"], "run-2")
        mock_overlay.assert_not_called()
        mock_manifest.assert_not_called()


if __name__ == "__main__":
    unittest.main()
