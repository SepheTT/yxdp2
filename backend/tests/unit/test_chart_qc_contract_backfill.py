from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestChartQcContractBackfill(unittest.TestCase):
    def test_resolves_from_facts_contract_json_first(self) -> None:
        from backend.scripts.backfill_chart_qc_contract_columns import resolve_contract

        contract_id, source = resolve_contract(
            {
                "facts_contract_json": '{"contract_id":"chart_qc_inpatient_v1"}',
                "report_template_json": '{"template_id":"shandong_chart_qc_v1"}',
                "applicable_review_type": "chart_qc_case_review",
            }
        )

        self.assertEqual(contract_id, "chart_qc_inpatient_v1")
        self.assertEqual(source, "facts_contract_json.contract_id")

    def test_resolves_shandong_from_report_template_before_registry_default(self) -> None:
        from backend.scripts.backfill_chart_qc_contract_columns import resolve_contract

        contract_id, source = resolve_contract(
            {
                "facts_contract_json": "{}",
                "report_template_json": '{"template_id":"shandong_chart_qc_v1"}',
                "applicable_review_type": "chart_qc_case_review",
            }
        )

        self.assertEqual(contract_id, "shandong_chart_qc_v1")
        self.assertEqual(source, "report_template_json.template_id")

    def test_resolves_legacy_metadata_columns_for_chart_qc_v1(self) -> None:
        from backend.scripts.backfill_chart_qc_contract_columns import resolve_metadata

        metadata = resolve_metadata(
            {
                "facts_contract_json": '{"contract_id":"chart_qc_inpatient_v1"}',
                "report_template_json": "{}",
                "applicable_review_type": "chart_qc_case_review",
            }
        )

        self.assertEqual(metadata["facts_contract_id"], "chart_qc_inpatient_v1")
        self.assertEqual(metadata["catalog_id"], "__legacy_no_catalog__")
        self.assertIsNone(metadata["catalog_version"])
        self.assertIsNone(metadata["catalog_hash"])
        self.assertEqual(metadata["report_template_id"], "chart_qc_inpatient_v1")

    def test_resolves_v2_catalog_metadata_from_authoring_meta(self) -> None:
        from backend.scripts.backfill_chart_qc_contract_columns import resolve_metadata

        metadata = resolve_metadata(
            {
                "facts_contract_json": '{"contract_id":"chart_qc_inpatient_v2"}',
                "report_template_json": '{"template_id":"chart_qc_inpatient_v1"}',
                "authoring_meta_json": (
                    '{"catalog_selection":{"catalog_id":"chart_qc_shandong_inpatient_v1",'
                    '"catalog_version":"1.0.0","catalog_hash":"sha256:abc"}}'
                ),
                "applicable_review_type": "chart_qc_case_review",
            }
        )

        self.assertEqual(metadata["facts_contract_id"], "chart_qc_inpatient_v2")
        self.assertEqual(metadata["catalog_id"], "chart_qc_shandong_inpatient_v1")
        self.assertEqual(metadata["catalog_version"], "1.0.0")
        self.assertEqual(metadata["catalog_hash"], "sha256:abc")
        self.assertEqual(metadata["report_template_id"], "chart_qc_inpatient_v1")

    def test_resolves_from_authoring_meta(self) -> None:
        from backend.scripts.backfill_chart_qc_contract_columns import resolve_contract

        contract_id, source = resolve_contract(
            {
                "facts_contract_json": "{}",
                "report_template_json": "{}",
                "authoring_meta_json": '{"preset_refs":{"facts_contract_id":"generic_clinical_facts_contract_v1"}}',
            }
        )

        self.assertEqual(contract_id, "generic_clinical_facts_contract_v1")
        self.assertEqual(source, "authoring_meta_json.preset_refs.facts_contract_id")

    def test_resolves_unknown_when_no_registry_default_exists(self) -> None:
        from backend.scripts.backfill_chart_qc_contract_columns import UNKNOWN_LEGACY_CONTRACT, resolve_contract

        with patch("backend.scripts.backfill_chart_qc_contract_columns.get_review_type_entry", return_value=None):
            contract_id, source = resolve_contract({"applicable_review_type": "unknown_review"})

        self.assertEqual(contract_id, UNKNOWN_LEGACY_CONTRACT)
        self.assertEqual(source, "unknown")

    def test_check_mode_fails_when_rows_still_need_backfill(self) -> None:
        from backend.scripts import backfill_chart_qc_contract_columns as script

        with patch.object(sys, "argv", ["backfill", "--check"]), patch.object(
            script,
            "run_backfill",
            return_value={"scanned": 2, "updated": 1, "unknown": 0},
        ):
            with self.assertRaises(SystemExit) as ctx:
                script.main()

        self.assertEqual(ctx.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
