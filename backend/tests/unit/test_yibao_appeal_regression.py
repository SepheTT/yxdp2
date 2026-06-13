from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def _load_runner():
    path = Path(__file__).resolve().parents[3] / "scripts" / "run_yibao_appeal_regression.py"
    spec = importlib.util.spec_from_file_location("run_yibao_appeal_regression", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _args(module, **overrides):
    base = {
        "golden_assertions": module.repo_root()
        / "tasks/regression/yibao-appeal/golden-assertions-v1.json",
        "fixture_only": True,
        "secure_live": False,
        "external_smoke": False,
        "base_url": "http://127.0.0.1",
        "external_token": "",
        "external_token_file": "",
        "profile": "hospital-core-qc",
        "environment": "unit-test",
        "smoke_file": "",
        "smoke_timeout": 1,
        "request_timeout": 1,
        "poll_interval": 0.01,
        "output": None,
        "report_dir": None,
        "publish_report": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class YibaoAppealRegressionRunnerTests(unittest.TestCase):
    def test_fixture_only_enforces_product_assertions_and_not_clinical(self):
        module = _load_runner()

        report = module.build_report(_args(module))

        self.assertTrue(report["ok"])
        self.assertEqual(report["schema_version"], "business-regression-report/v1")
        self.assertEqual(report["result_layers"]["deterministic_fixture"], "pass")
        self.assertEqual(report["result_layers"]["secure_live_replay"], "not_run")
        self.assertEqual(report["result_layers"]["external_smoke"], "not_run")
        self.assertEqual(len(report["cases"]), 6)
        self.assertTrue(all(case["status"] == "pass" for case in report["cases"]))
        product_ids = {
            case["assertions"][0]["assertion_id"]
            for case in report["cases"]
            if case.get("assertions")
        }
        self.assertEqual(product_ids, {f"YA-P-{idx:03d}" for idx in range(1, 7)})
        self.assertEqual(len(report["clinical_assertions"]), 6)
        self.assertTrue(all(item["enforced"] is False for item in report["clinical_assertions"]))
        self.assertTrue(all(item["blocks_pr4_2"] is False for item in report["clinical_assertions"]))

    def test_external_smoke_missing_token_is_skipped_without_failing_fixture(self):
        module = _load_runner()

        with patch.dict("os.environ", {"EXTERNAL_API_TOKEN": ""}, clear=False):
            report = module.build_report(_args(module, external_smoke=True))

        self.assertTrue(report["ok"])
        self.assertEqual(report["result_layers"]["deterministic_fixture"], "pass")
        self.assertEqual(report["result_layers"]["external_smoke"], "skipped")
        self.assertEqual(report["external_smoke"]["status"], "skipped")
        self.assertEqual(report["chart_qc_smoke"]["status"], "skipped")
        self.assertTrue(any("EXTERNAL_API_TOKEN" in item for item in report["warnings"]))

    def test_fixture_regression_failure_blocks_with_specific_assertion(self):
        module = _load_runner()

        def broken_case(assertion):
            return module._case_result(
                assertion["case_alias"],
                assertion,
                [
                    module._check(
                        "forced_regression",
                        False,
                        "deterministic expectation",
                        "regressed output",
                    )
                ],
            )

        with patch.dict(module.CASE_RUNNERS, {"YA-P-003": broken_case}):
            report = module.build_report(_args(module))

        rendered = json.dumps(report, ensure_ascii=False)
        failed_case = next(case for case in report["cases"] if case["case_alias"] == "case-yibao-03")

        self.assertFalse(report["ok"])
        self.assertEqual(report["result_layers"]["deterministic_fixture"], "failed")
        self.assertEqual(failed_case["status"], "failed")
        self.assertEqual(failed_case["assertions"][0]["assertion_id"], "YA-P-003")
        self.assertIn("forced_regression", rendered)
        self.assertIn("case-yibao-03", rendered)
        self.assertIn("YA-P-003", rendered)

    def test_secure_live_placeholder_is_manual_data_required_and_blocks_when_requested(self):
        module = _load_runner()

        report = module.build_report(_args(module, secure_live=True))

        self.assertFalse(report["ok"])
        self.assertEqual(report["result_layers"]["secure_live_replay"], "manual_data_required")
        self.assertTrue(any("PR4-3" in item for item in report["next_actions"]))

    def test_report_is_deidentified_and_does_not_emit_paths(self):
        module = _load_runner()

        report = module.build_report(_args(module))
        rendered = json.dumps(report, ensure_ascii=False)

        forbidden = [
            "ENC-IP",
            "ZY",
            ".sqlite",
            "/tmp/",
            "/var/",
            "docs/yibao",
            "stored_path",
            "patient_name",
        ]
        for token in forbidden:
            self.assertNotIn(token, rendered)
        for idx in range(1, 7):
            self.assertIn(f"case-yibao-{idx:02d}", rendered)

    def test_output_file_is_machine_readable(self):
        module = _load_runner()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "business-regression.json"
            args = _args(module, output=output)
            report = module.build_report(args)
            module._write_report(report, args)

            parsed = json.loads(output.read_text(encoding="utf-8"))

        self.assertEqual(parsed["schema_version"], "business-regression-report/v1")
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["golden_matrix"]["product_assertion_count"], 6)


if __name__ == "__main__":
    unittest.main()
