from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.agent_exposure_service import evaluate_agent_exposure, list_agent_exposure_diagnostics
from backend.tests.unit.test_agent_exposure_service import SUBJECT, skill, version


class AgentExposureResolverParityTests(unittest.TestCase):
    def test_list_and_detail_share_the_same_evaluator_and_resolver_result(self):
        runtime = {"can_run": True, "version_id": "pinned-v1", "relationship": "user_install", "reason": None}
        with (
            patch("app.services.agent_exposure_service.fetch_one", return_value=skill()),
            patch("app.services.agent_exposure_service.fetch_all", side_effect=[[version("pinned-v1")], [], [{"skill_id": "skill-1"}], [version("pinned-v1")], []]),
            patch("app.services.agent_exposure_service.resolve_runtime_policy", return_value=runtime),
        ):
            detail = evaluate_agent_exposure(object(), "skill-1", subject=SUBJECT)
            listing = list_agent_exposure_diagnostics(object(), subject=SUBJECT)
        self.assertEqual(detail["resolved_version_id"], listing["items"][0]["resolved_version_id"])
        self.assertEqual(detail["relationship"], listing["items"][0]["relationship"])


if __name__ == "__main__":
    unittest.main()
