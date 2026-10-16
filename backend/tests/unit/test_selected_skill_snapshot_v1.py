from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


class SelectedSkillSnapshotV1Tests(unittest.TestCase):
    def _row(self, **overrides):
        row = {
            "skill_id": "skill-1",
            "skill_code": "ppi-table",
            "applicable_review_type": "ppi_medication_review",
            "execution_profile": "medical_strict",
            "skill_scope": "case",
            "domain_engine": "clinical",
            "default_launch_contract_json": None,
            "capability_type": "medication_analysis",
            "skill_version_id": "sv-1",
            "version_label": "v1",
            "runtime_mode": "default",
            "runtime_adapter": "clinical_table_batch",
            "authoring_bundle_json": json.dumps(
                {
                    "product_id": "clinical_table_batch_review",
                    "runtime_adapter": "clinical_table_batch",
                    "capability_bundle": {
                        "facts_contract_preset": "ppi_prescription_facts_v1",
                        "report_template_preset": "table_batch_report_v1",
                    },
                    "parser_preset": {
                        "sheet_strategy": "user_select",
                    },
                }
            ),
            "authoring_meta_json": "{}",
            "runtime_bundle_json": None,
            "launch_contract_json": None,
        }
        row.update(overrides)
        return row











    @patch("backend.scripts.backfill_selected_skills_v0_to_v1.fetch_all")
    def test_backfill_uses_exact_skill_version_when_present(self, mock_fetch_all):
        from backend.scripts.backfill_selected_skills_v0_to_v1 import _snapshot_for_backfill

        mock_fetch_all.return_value = [self._row(skill_version_id="sv-pinned")]
        row = {
            "run_id": "run-1",
            "skill_ids_json": '["skill-1"]',
            "selected_skills_json": json.dumps(
                [
                    {
                        "skill_id": "skill-1",
                        "skill_version_id": "sv-pinned",
                    }
                ]
            ),
        }

        snapshot = _snapshot_for_backfill(MagicMock(), row)

        self.assertEqual(snapshot[0]["skill_version_id"], "sv-pinned")
        self.assertEqual(snapshot[0]["sequence_no"], 0)
        self.assertEqual(snapshot[0]["snapshot_schema_version"], "v1")


if __name__ == "__main__":
    unittest.main()
