from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestChartQcMicroRegression(unittest.TestCase):
    def test_fixture_set_matches_expected(self):
        fixture_dir = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc"
        expected = {
            "urinalysis.json",
            "ct_chest.json",
            "ecg.json",
            "cbc.json",
            "true_pathology.json",
        }
        self.assertEqual({path.name for path in fixture_dir.glob("*.json")}, expected)

    def test_fixtures_are_valid_json(self):
        fixture_dir = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc"
        for path in fixture_dir.glob("*.json"):
            with self.subTest(path=path.name):
                payload = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(payload["schema_version"], "v1")
                self.assertIn("expected_verdicts", payload)

    def test_fixture_subtype_hint_matches_expected_document_subtype(self):
        fixture_dir = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc"
        for path in fixture_dir.glob("*.json"):
            with self.subTest(path=path.name):
                payload = json.loads(path.read_text(encoding="utf-8"))
                expected_subtype = payload["expected_verdicts"]["document_subtype"]
                for document in payload["documents"]:
                    self.assertEqual(document["subtype_hint"], expected_subtype)

    def test_run_micro_regression_list(self):
        root = Path(__file__).resolve().parents[3]
        result = subprocess.run(
            ["bash", str(root / "scripts" / "run_micro_regression.sh"), "--list"],
            capture_output=True,
            text=True,
            check=True,
        )
        listed = set(filter(None, result.stdout.splitlines()))
        self.assertEqual(listed, {"urinalysis", "ct_chest", "ecg", "cbc", "true_pathology"})

    def test_run_micro_regression_replay_skips_without_traces(self):
        root = Path(__file__).resolve().parents[3]
        env = dict(os.environ)
        env.update({"QC_LLM_MODE": "replay", "QC_LLM_TRACE_DIR": str(root / "missing-traces")})
        result = subprocess.run(
            ["bash", str(root / "scripts" / "run_micro_regression.sh")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("missing replay traces", result.stderr)
        self.assertIn("skipping replay-only micro regression", result.stderr)

    def test_run_micro_regression_ab_expected_map(self):
        root = Path(__file__).resolve().parents[3]
        result = subprocess.run(
            ["bash", str(root / "scripts" / "run_micro_regression.sh"), "--mode=ab"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.returncode, 0)

        out_dir = root / "storage" / "qc_rule_gate_ab"
        false_p1a1 = out_dir / "false" / "p1a1_utility_probe"
        true_p1a1 = out_dir / "true" / "p1a1_utility_probe"
        false_p1a2 = out_dir / "false" / "p1a2_er34_evaluator_probe"
        true_p1a2 = out_dir / "true" / "p1a2_er34_evaluator_probe"
        self.assertTrue(false_p1a1.is_dir())
        self.assertTrue(true_p1a1.is_dir())
        self.assertTrue(false_p1a2.is_dir())
        self.assertTrue(true_p1a2.is_dir())

        for fixture in ("urinalysis", "ct_chest", "ecg", "cbc", "true_pathology"):
            with self.subTest(fixture=fixture):
                false_payload = json.loads((false_p1a2 / f"{fixture}.json").read_text(encoding="utf-8"))
                true_payload = json.loads((true_p1a2 / f"{fixture}.json").read_text(encoding="utf-8"))
                self.assertEqual(false_payload["er34_probe"]["action"], "pass_through")
                if fixture == "true_pathology":
                    self.assertEqual(true_payload["er34_probe"]["action"], "pass_through")
                    self.assertEqual(true_payload["er34_probe"]["cause"], "er34_applicable")
                else:
                    self.assertEqual(true_payload["er34_probe"]["action"], "suppress")
                    self.assertEqual(
                        true_payload["er34_probe"]["suppressed_reason"],
                        "er34_subtype_not_applicable",
                    )
                self.assertEqual(true_payload["no_context_probe"]["action"], "pass_through")
                self.assertEqual(
                    true_payload["no_context_probe"]["warning"]["type"],
                    "er34_subtype_context_missing",
                )


if __name__ == "__main__":
    unittest.main()
