from __future__ import annotations

import io
import importlib.util
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from app.core.config import get_settings


_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "qc_catalog_ab.py"
_SPEC = importlib.util.spec_from_file_location("qc_catalog_ab_script", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
qc_catalog_ab = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(qc_catalog_ab)


class TestQcCatalogAbScript(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def test_loads_jsonl_sidecar_shadow_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sidecar_dir = root / "qc_catalog_shadow"
            sidecar_dir.mkdir()
            (sidecar_dir / "rr-1.json").write_text(
                json.dumps({"review_run_id": "rr-1", "shadow_findings": []}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "STORAGE_ROOT": str(root)}, clear=False):
                get_settings.cache_clear()
                payload = qc_catalog_ab.load_shadow_payload("rr-1")

        self.assertEqual(payload["review_run_id"], "rr-1")

    def test_derived_views_fallback_when_sidecar_absent(self) -> None:
        row = {
            "derived_views_json": json.dumps(
                {"chart_qc_review": {"catalog_shadow": {"review_run_id": "rr-2", "shadow_findings": []}}}
            )
        }
        with patch.object(qc_catalog_ab, "fetch_one", return_value=row):
            payload = qc_catalog_ab.load_shadow_payload("rr-2", conn=object())

        self.assertEqual(payload["review_run_id"], "rr-2")

    def test_live_persisted_findings_prefer_aggregated_json(self) -> None:
        row = {
            "aggregated_findings_json": json.dumps([{"rule_code": "ER-A", "qc_type": "form_qc", "subject_ref": "cdoc"}]),
            "analysis_result_json": None,
        }
        with patch.object(qc_catalog_ab, "fetch_one", return_value=row):
            findings, tier = qc_catalog_ab.load_live_findings("rr-3", conn=object())

        self.assertEqual(tier, "aggregated_findings_json")
        self.assertEqual(len(findings), 1)

    def test_live_persisted_findings_use_table_before_analysis_result(self) -> None:
        row = {
            "aggregated_findings_json": None,
            "analysis_result_json": json.dumps({"findings": [{"rule_code": "ER-ANALYSIS"}]}),
        }
        table_rows = [{"rule_code": "ER-TABLE"}]
        with patch.object(qc_catalog_ab, "fetch_one", return_value=row), patch.object(
            qc_catalog_ab,
            "fetch_all",
            return_value=table_rows,
        ):
            findings, tier = qc_catalog_ab.load_live_findings("rr-3b", conn=object())

        self.assertEqual(tier, "findings_table")
        self.assertEqual(findings, table_rows)

    def test_output_report_contains_drift_metrics_and_verdict_distribution(self) -> None:
        shadow = {
            "catalog_version": "v",
            "catalog_hash": "h",
            "shadow_findings": [
                {
                    "rule_code": "ER-A",
                    "qc_type": "form_qc",
                    "subject_type": "chart_document",
                    "subject_ref": "cdoc-1",
                    "shadow_verdict": "suppressed",
                }
            ],
            "shadow_summary": {"suppressed_count": 1, "unknown_subtype_count": 0, "blocked_count": 0},
            "warnings": [],
        }
        live = [{"rule_code": "ER-A", "qc_type": "form_qc", "subject_type": "chart_document", "subject_ref": "cdoc-1"}]

        report = qc_catalog_ab.build_diff_report(
            "rr-4",
            shadow_payload=shadow,
            live_findings=live,
            live_source_tier="aggregated_findings_json",
        )

        self.assertEqual(report["row_count_delta"], 0)
        self.assertEqual(report["jaccard_rule_subject"], 1.0)
        self.assertEqual(report["shadow_verdict_distribution"], {"suppressed": 1})
        self.assertEqual(report["live_source_tier"], "aggregated_findings_json")
        self.assertEqual(report["suppressed_count"], 1)

    def test_unmappable_live_keys_report_field_drift_instead_of_crashing(self) -> None:
        report = qc_catalog_ab.build_diff_report(
            "rr-5",
            shadow_payload={"shadow_findings": [], "shadow_summary": {}, "warnings": []},
            live_findings=[{"finding_id": "legacy"}],
            live_source_tier="findings_table",
        )

        self.assertEqual(report["field_drift"][0]["side"], "live")

    def test_empty_stdout_summary_does_not_report_perfect_jaccard(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            qc_catalog_ab._stdout_summary([])

        text = buf.getvalue()
        self.assertIn("review_runs=0", text)
        self.assertIn("status=no_runs_in_window", text)
        self.assertIn("jaccard=N/A", text)
        self.assertNotIn("jaccard=1.000", text)


if __name__ == "__main__":
    unittest.main()
