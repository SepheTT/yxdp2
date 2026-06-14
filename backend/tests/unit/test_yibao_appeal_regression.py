from __future__ import annotations

import importlib.util
import json
import sqlite3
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
        "secure_live_root": None,
        "case_map": None,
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


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _build_secure_live_root(module, root: Path) -> None:
    module._prepare_import_paths()
    import fixtures  # type: ignore  # noqa: import-not-found

    enc_path = root / "live-case.db"
    rule_path = root / "rules.db"
    fixtures.build_enc(enc_path)
    fixtures.add_same_type_nursing_reversal_case(enc_path)
    fixtures.build_rules(rule_path)
    fixtures.add_drug_indication_case(enc_path, rule_path)
    with sqlite3.connect(enc_path) as conn:
        conn.execute("ALTER TABLE patient ADD COLUMN patient_name TEXT")
        conn.execute("UPDATE patient SET patient_id=?, patient_name=?", ("ZY0010000099999", "张三"))
        conn.execute(
            "INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)",
            (
                "PHI1",
                "EV-PHI",
                fixtures.ENC_ID,
                "note_section",
                "fake phi",
                "张三 ZY0010000099999 /tmp/real-live-case.sqlite",
                "note_section",
            ),
        )
        conn.commit()
    notice = root / "notice.txt"
    notice.write_text(fixtures.SAME_TYPE_NURSING_NOTICE + "\n患者张三，住院号ZY0010000099999。", encoding="utf-8")
    indication_notice = root / "indication-notice.txt"
    indication_notice.write_text(fixtures.DRUG_INDICATION_NOTICE + "\n患者张三，住院号ZY0010000099999。", encoding="utf-8")

    _write_json(
        root / "audit-insufficient.json",
        {
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "氨糖美辛肠溶片",
                    "support_status": "insufficient_info",
                    "reasoning": "缺少药品禁用依据。",
                    "required_materials": ["补充说明书或医保限制用药规则"],
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    _write_json(
        root / "audit-partial.json",
        {
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic partial-support item",
                    "policy_limit": "synthetic policy limit",
                    "support_status": "partial_support",
                    "reasoning": "some evidence supports appeal",
                    "evidence": [{"evidence_id": "EV-DIAG", "excerpt": "synthetic evidence"}],
                }
            ],
            "reconciliation": [],
        },
    )
    _write_json(
        root / "audit-finalize.json",
        {
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic count item",
                    "support_status": "strong_support",
                    "reasoning": "deterministic count mismatch",
                    "suggested_argument": "formal argument based on deterministic count mismatch",
                    "policy_basis": "synthetic local policy basis string",
                    "evidence": [{"evidence_id": "EV-FEE-FX-RDUP", "excerpt": "synthetic fee evidence"}],
                }
            ],
            "reconciliation": [],
        },
    )
    _write_json(
        root / "reconciliation.json",
        {
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-count",
                    "check_type": "count",
                    "discrepancy": True,
                    "status": "valid",
                }
            ]
        },
    )
    base_entry = {"enc_sqlite": "live-case.db", "rule_db": "rules.db", "notice_file": "notice.txt"}
    indication_entry = {"enc_sqlite": "live-case.db", "rule_db": "rules.db", "notice_file": "indication-notice.txt"}
    _write_json(
        root / "secure-live-map.json",
        {
            "schema_version": "yibao-secure-live-map/v1",
            "default_rule_db": "rules.db",
            "region": "371500",
            "cases": {
                "case-yibao-01": base_entry,
                "case-yibao-02": base_entry,
                "case-yibao-03": base_entry,
                "case-yibao-04": base_entry | {"audit_result_file": "audit-insufficient.json"},
                "case-yibao-05": base_entry | {"audit_result_file": "audit-partial.json"},
                "case-yibao-06": base_entry | {"audit_result_file": "audit-finalize.json", "reconciliation_file": "reconciliation.json"},
                "case-yibao-07": indication_entry,
            },
        },
    )


class YibaoAppealRegressionRunnerTests(unittest.TestCase):
    def test_fixture_only_enforces_product_assertions_and_not_clinical(self):
        module = _load_runner()

        report = module.build_report(_args(module))

        self.assertTrue(report["ok"])
        self.assertEqual(report["schema_version"], "business-regression-report/v1")
        self.assertEqual(report["result_layers"]["deterministic_fixture"], "pass")
        self.assertEqual(report["result_layers"]["secure_live_replay"], "not_run")
        self.assertEqual(report["result_layers"]["external_smoke"], "not_run")
        self.assertEqual(len(report["cases"]), 7)
        self.assertTrue(all(case["status"] == "pass" for case in report["cases"]))
        product_ids = {
            case["assertions"][0]["assertion_id"]
            for case in report["cases"]
            if case.get("assertions")
        }
        self.assertEqual(product_ids, {f"YA-P-{idx:03d}" for idx in range(1, 8)})
        self.assertEqual(len(report["clinical_assertions"]), 7)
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

    def test_case_07_regression_failure_blocks_with_specific_assertion(self):
        module = _load_runner()

        def broken_case(assertion):
            return module._case_result(
                assertion["case_alias"],
                assertion,
                [
                    module._check(
                        "forced_drug_indication_regression",
                        False,
                        "drug indication basis gate",
                        "promoted without basis",
                    )
                ],
            )

        with patch.dict(module.CASE_RUNNERS, {"YA-P-007": broken_case}):
            report = module.build_report(_args(module))

        rendered = json.dumps(report, ensure_ascii=False)
        failed_case = next(case for case in report["cases"] if case["case_alias"] == "case-yibao-07")

        self.assertFalse(report["ok"])
        self.assertEqual(report["result_layers"]["deterministic_fixture"], "failed")
        self.assertEqual(failed_case["status"], "failed")
        self.assertEqual(failed_case["assertions"][0]["assertion_id"], "YA-P-007")
        self.assertIn("forced_drug_indication_regression", rendered)
        self.assertIn("case-yibao-07", rendered)
        self.assertIn("YA-P-007", rendered)

    def test_secure_live_placeholder_is_manual_data_required_and_blocks_when_requested(self):
        module = _load_runner()

        report = module.build_report(_args(module, secure_live=True))

        self.assertFalse(report["ok"])
        self.assertEqual(report["result_layers"]["secure_live_replay"], "manual_data_required")
        self.assertTrue(any("secure-live-root" in item for item in report["next_actions"]))

    def test_secure_live_compatible_sqlite_runs_and_stays_deidentified(self):
        module = _load_runner()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_secure_live_root(module, root)

            report = module.build_report(_args(module, secure_live=True, secure_live_root=root))

        secure_cases = [case for case in report["cases"] if case.get("execution_layer") == "secure-live"]
        rendered = json.dumps(report, ensure_ascii=False)

        self.assertIn(report["result_layers"]["secure_live_replay"], {"pass", "failed"})
        self.assertEqual(len(secure_cases), 7)
        self.assertTrue(all(case["case_alias"].startswith("case-yibao-") for case in secure_cases))
        self.assertTrue(all(case["execution_layer"] == "secure-live" for case in secure_cases))
        modes = {
            case["assertions"][0]["assertion_id"]: case["assertions"][0]["check_mode"]
            for case in secure_cases
        }
        self.assertEqual(modes["YA-P-001"], "secure_live_reconciliation_projection")
        self.assertEqual(modes["YA-P-002"], "secure_live_reconciliation_projection")
        self.assertEqual(modes["YA-P-003"], "secure_live_reconciliation_projection")
        self.assertEqual(modes["YA-P-004"], "secure_live_assembler_projection")
        self.assertEqual(modes["YA-P-005"], "secure_live_assembler_projection")
        self.assertEqual(modes["YA-P-006"], "secure_live_finalize_projection")
        self.assertEqual(modes["YA-P-007"], "secure_live_reconciliation_projection")
        for token in ["张三", "ZY0010000099999", "live-case.db", "rules.db", "notice.txt", "indication-notice.txt", "secure-live-map.json", "/tmp/", ".sqlite"]:
            self.assertNotIn(token, rendered)
        self.assertIn("case-yibao-01", rendered)

    def test_secure_live_schema_unmatched_is_reported_without_crashing(self):
        module = _load_runner()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_sqlite = root / "bad.db"
            with sqlite3.connect(bad_sqlite) as conn:
                conn.execute("CREATE TABLE patient(patient_id TEXT, gender TEXT, age INTEGER)")
                conn.commit()
            rule_path = root / "rules.db"
            module._prepare_import_paths()
            import fixtures  # type: ignore  # noqa: import-not-found

            fixtures.build_rules(rule_path)
            _write_json(
                root / "secure-live-map.json",
                {
                    "schema_version": "yibao-secure-live-map/v1",
                    "default_rule_db": "rules.db",
                    "cases": {
                        "case-yibao-01": {"enc_sqlite": "bad.db", "rule_db": "rules.db"},
                    },
                },
            )

            report = module.build_report(_args(module, secure_live=True, secure_live_root=root))

        secure_cases = [case for case in report["cases"] if case.get("execution_layer") == "secure-live"]
        rendered = json.dumps(report, ensure_ascii=False)

        self.assertFalse(report["ok"])
        self.assertEqual(report["result_layers"]["secure_live_replay"], "schema_unmatched")
        self.assertTrue(any(case["status"] == "schema_unmatched" for case in secure_cases))
        self.assertIn("fee_item", rendered)
        self.assertNotIn("bad.db", rendered)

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
        for idx in range(1, 8):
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
        self.assertEqual(parsed["golden_matrix"]["product_assertion_count"], 7)


if __name__ == "__main__":
    unittest.main()
