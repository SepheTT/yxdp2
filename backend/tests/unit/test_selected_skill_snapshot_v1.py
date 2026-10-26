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













if __name__ == "__main__":
    unittest.main()
