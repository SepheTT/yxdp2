from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_run_router_service import _load_skill_route_meta


class TestLoadSkillRouteMetaNoDraftFallback(unittest.TestCase):
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_returns_none_when_only_draft_exists(self, mock_fetch_one) -> None:
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "execution_profile": "medical_strict",
            "domain_engine": "clinical",
            "runtime_adapter": None,
            "runtime_mode": None,
        }

        result = _load_skill_route_meta(object(), "skill-1")

        self.assertEqual(result["skill_id"], "skill-1")
        self.assertIsNone(result["runtime_mode"])
        self.assertNotIn("skill_version_id", result)
        self.assertEqual(result["_launch_contract"]["mode"], "job")
        self.assertIn("AND is_published = 1", mock_fetch_one.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
