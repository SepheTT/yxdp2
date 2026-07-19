from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.agent_catalog_service import (
    _candidate_row,
    _candidate_rows,
    get_agent_catalog_detail,
    list_agent_catalog,
)
from app.services.agent_product_profile_service import validate_agent_product_profile
from tests.unit.test_agent_exposure_service import SUBJECT, profile


def exposure(skill_id: str, *, can_browse: bool = True, can_launch: bool = True) -> dict:
    return {
        "skill_id": skill_id,
        "visibility_scope": "system",
        "can_browse": can_browse,
        "can_launch": can_launch,
        "profile": {"validation": {"valid": True, "profile": profile()}},
        "launch_contract": {
            "mode": "job",
            "runner_scope": "case",
            "result_surface": "table_batch_report",
            "requires_upload": True,
            "accepts_file_types": ["xlsx", "xls", "csv"],
        },
        "entry_shell_policy": "case_workspace",
        "output_object_types": ["table_batch_report"],
        "resolved_version_id": "v1",
        "relationship": "system_distribution",
    }


class AgentCatalogServiceTests(unittest.TestCase):
    def test_candidate_queries_hard_gate_on_explicitly_enabled_profile(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = None
        conn = MagicMock()
        conn.execute.return_value = cursor

        self.assertEqual(_candidate_rows(conn, user_id="member"), [])
        list_query, list_params = conn.execute.call_args.args
        self.assertIn("s.agent_product_profile_json IS NOT NULL", list_query)
        self.assertIn("s.agent_product_profile_json->>'agent_enabled' = 'true'", list_query)
        self.assertEqual(list_params, ("member",))

        conn.execute.reset_mock()
        self.assertIsNone(_candidate_row(conn, "ppi", user_id="member"))
        detail_query, detail_params = conn.execute.call_args.args
        self.assertIn("s.agent_product_profile_json IS NOT NULL", detail_query)
        self.assertIn("s.agent_product_profile_json->>'agent_enabled' = 'true'", detail_query)
        self.assertEqual(detail_params, ("member", "ppi"))

    def test_approved_ppi_profile_is_valid_and_disabled(self):
        profile_path = Path(__file__).resolve().parents[3] / "tasks" / "v2-ppi-agent-product-profile.json"
        validation = validate_agent_product_profile(json.loads(profile_path.read_text(encoding="utf-8")))
        self.assertTrue(validation["valid"])
        self.assertFalse(validation["profile"]["agent_enabled"])

    @patch("app.services.agent_catalog_service.evaluate_agent_exposure")
    @patch("app.services.agent_catalog_service._candidate_rows")
    def test_list_only_projects_browsable_enabled_candidates(self, candidates, evaluate):
        candidates.return_value = [
            {"skill_id": "ppi", "owner_user_id": "system", "visibility_scope": "system", "installed": False},
            {"skill_id": "hidden", "owner_user_id": "system", "visibility_scope": "system", "installed": False},
        ]
        evaluate.side_effect = [exposure("ppi"), exposure("hidden", can_browse=False, can_launch=False)]

        result = list_agent_catalog(object(), subject=SUBJECT)

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["agent_key"], "ppi")
        self.assertNotIn("skill_code", result["items"][0])
        self.assertNotIn("operations", result["items"][0])

    @patch("app.services.agent_catalog_service.evaluate_agent_exposure")
    @patch("app.services.agent_catalog_service._candidate_rows")
    def test_filters_use_real_relationships_and_profile_copy(self, candidates, evaluate):
        candidates.return_value = [
            {"skill_id": "ppi", "owner_user_id": "member", "visibility_scope": "system", "installed": True},
        ]
        evaluate.return_value = exposure("ppi")

        result = list_agent_catalog(
            object(),
            subject=SUBJECT,
            query="处方",
            category="medication_review",
            catalog_filter="installed",
        )

        self.assertEqual(result["total"], 1)
        self.assertTrue(result["items"][0]["relations"]["installed"])

    def test_unknown_filter_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "agent_catalog_filter_invalid"):
            list_agent_catalog(object(), subject=SUBJECT, catalog_filter="department")

    def test_unfrozen_shared_filter_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "agent_catalog_filter_invalid"):
            list_agent_catalog(object(), subject=SUBJECT, catalog_filter="shared")

    @patch("app.services.agent_catalog_service.evaluate_agent_exposure")
    @patch("app.services.agent_catalog_service._candidate_row")
    def test_admin_detail_adds_version_summary_only_after_exposure(self, candidate, evaluate):
        candidate.return_value = {
            "skill_id": "ppi",
            "owner_user_id": "system",
            "visibility_scope": "system",
            "installed": False,
        }
        evaluate.return_value = exposure("ppi")

        result = get_agent_catalog_detail(object(), "ppi", subject={**SUBJECT, "role": "admin"})

        self.assertEqual(result["operations"]["resolved_version_id"], "v1")


if __name__ == "__main__":
    unittest.main()
