from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "docs" / "skill-authoring" / "validator"))

from evaluate_weak_llm_readiness import evaluate_weak_llm_readiness


ROOT = Path(__file__).resolve().parents[3]
PPI_V1 = ROOT / "storage" / "skill-templates" / "ppi-single-agentic"
TOKEN_DEMO = ROOT / "storage" / "skill-templates" / "search-kb-evidence-token-demo-v1"


class TestSkillAuthoringWeakLlmReadiness(unittest.TestCase):
    def test_token_demo_is_static_ready_for_weak_llm_execution(self):
        result = evaluate_weak_llm_readiness(TOKEN_DEMO)

        self.assertTrue(result["ok"], result)
        facts = result["facts"]["weak_llm_readiness"]
        self.assertEqual(facts["check_type"], "static_artifact_presence")
        self.assertTrue(facts["uses_search_skill_kb"])
        self.assertTrue(facts["has_output_result_path"])
        self.assertFalse(facts["has_script_guidance"])

    def test_script_heavy_ppi_is_static_ready_but_warns_about_high_step_budget(self):
        # PPI v1 is script-heavy with max_steps > 60 but ships no required_checks.json;
        # a copy with that file added covers the required-checks branch the retired v2
        # package used to exercise.
        result = evaluate_weak_llm_readiness(PPI_V1)

        self.assertTrue(result["ok"], result)
        self.assertFalse(result["facts"]["weak_llm_readiness"]["has_required_checks"])
        warning_codes = {item["code"] for item in result["warnings"]}
        self.assertIn("weak_high_step_budget", warning_codes)
        self.assertIn("weak_script_flow_without_required_checks", warning_codes)

        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "with_required_checks"
            shutil.copytree(PPI_V1, package)
            (package / "references" / "required_checks.json").write_text(
                json.dumps({"required_checks": {"schema_version": "required_checks_v1",
                                                "mode": "observe", "checks": []}}),
                encoding="utf-8",
            )

            result = evaluate_weak_llm_readiness(package)

        self.assertTrue(result["ok"], result)
        self.assertTrue(result["facts"]["weak_llm_readiness"]["has_required_checks"])
        warning_codes = {item["code"] for item in result["warnings"]}
        self.assertIn("weak_high_step_budget", warning_codes)
        self.assertNotIn("weak_script_flow_without_required_checks", warning_codes)

    def test_upload_skill_without_input_path_guidance_is_not_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "bad"
            shutil.copytree(TOKEN_DEMO, package)
            manifest_path = package / "skill.pkg.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["launch_contract"]["requires_upload"] = True
            manifest["launch_contract"]["accepts_file_types"] = ["xlsx"]
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            skill_path = package / "SKILL.md"
            skill_path.write_text("Write /output/result.json.\n", encoding="utf-8")
            contract_path = package / "references" / "output_contract.md"
            contract_path.write_text("Write /output/result.json.\n", encoding="utf-8")

            result = evaluate_weak_llm_readiness(package)

        self.assertFalse(result["ok"])
        self.assertIn(
            "weak_missing_input_path_guidance",
            {item["code"] for item in result["errors"]},
        )


if __name__ == "__main__":
    unittest.main()
