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

    def test_run_micro_regression_replay_requires_traces(self):
        root = Path(__file__).resolve().parents[3]
        env = dict(os.environ)
        env.update({"QC_LLM_MODE": "replay", "QC_LLM_TRACE_DIR": str(root / "missing-traces")})
        result = subprocess.run(
            ["bash", str(root / "scripts" / "run_micro_regression.sh")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing replay traces", result.stderr)


if __name__ == "__main__":
    unittest.main()
