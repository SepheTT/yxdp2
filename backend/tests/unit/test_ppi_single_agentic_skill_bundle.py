import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "backend"))
SKILL_DIR = REPO_ROOT / "storage/skill-templates/ppi-single-agentic"
SKILL_V2_DIR = REPO_ROOT / "storage/skill-templates/ppi-single-agentic-v2"
BUILD_SCRIPT = SKILL_DIR / "scripts/build_ppi_distilled_kb.py"
TOOLS_SCRIPT = SKILL_DIR / "scripts/ppi_review_tools.py"
VALIDATE_SCRIPT = SKILL_DIR / "scripts/validate_result.py"


class PpiSingleAgenticSkillBundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmpdir.name) / "ppi_distilled_kb.sqlite"
        proc = subprocess.run(
            [sys.executable, str(BUILD_SCRIPT), "--output", str(cls.db_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise AssertionError(proc.stderr or proc.stdout)

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def _run_json(self, script: Path, *args: str, check: bool = True):
        proc = subprocess.run(
            [sys.executable, str(script), *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if check and proc.returncode != 0:
            self.fail(proc.stderr or proc.stdout)
        if not proc.stdout.strip():
            return None
        return json.loads(proc.stdout)

    def test_conditional_indication_requires_chemo_and_gi_signal(self):
        positive = self._run_json(
            TOOLS_SCRIPT,
            "query-indication",
            "--db",
            str(self.db_path),
            "--diagnosis",
            "肺癌化疗；慢性胃炎；上消化道出血",
            "--department",
            "肿瘤科",
            "--drug-name",
            "奥美拉唑肠溶胶囊",
        )

        self.assertIn("chemo_induced_gi_support", positive["matched_indication_tags"])
        self.assertEqual(
            "chemo_induced_gi_injury_or_symptoms",
            positive["conditional_matches"][0]["condition_id"],
        )
        evidence = positive["conditional_matches"][0]["evidence"][0]
        self.assertIn("质子泵抑制剂临床应用指导原则", evidence["doc_title"])
        self.assertEqual(8, evidence["page_no"])
        self.assertEqual("sem_p8_9", evidence["paragraph_id"])
        self.assertIn("胃黏膜损伤及出血", evidence["quote_text"])

        negative = self._run_json(
            TOOLS_SCRIPT,
            "query-indication",
            "--db",
            str(self.db_path),
            "--diagnosis",
            "肺癌化疗；慢性胃炎",
            "--department",
            "肿瘤科",
            "--drug-name",
            "奥美拉唑肠溶胶囊",
            "--include-misses",
        )

        self.assertEqual([], negative["conditional_matches"])
        self.assertEqual([], negative["matched_indication_tags"])
        self.assertEqual(
            "chemo_routine_prophylaxis_not_recommended",
            negative["negative_boundary_matches"][0]["boundary_id"],
        )
        self.assertNotIn("evidence", negative["conditional_misses"][0])

    def test_indication_concept_returns_matched_label_evidence(self):
        result = self._run_json(
            TOOLS_SCRIPT,
            "query-indication",
            "--db",
            str(self.db_path),
            "--diagnosis",
            "食管炎",
            "--department",
            "消化内科门诊",
            "--drug-name",
            "雷贝拉唑钠肠溶片",
            "--include-misses",
        )

        self.assertEqual(["GERD"], result["matched_indication_tags"])
        match = result["concept_matches"][0]
        self.assertEqual("GERD", match["concept_id"])
        evidence = match["evidence"][0]
        self.assertEqual("PPI_说明书包_精简版_20260511/雷贝拉唑.md", evidence["doc_title"])
        self.assertIn("反流性食管炎", evidence["quote_text"])
        self.assertNotIn("肿瘤化疗后的上消化道疾病", evidence["quote_text"])
        self.assertNotIn("evidence", result["conditional_misses"][0])

    def test_indication_miss_exposes_scope_evidence_without_conditional_miss_evidence(self):
        result = self._run_json(
            TOOLS_SCRIPT,
            "query-indication",
            "--db",
            str(self.db_path),
            "--diagnosis",
            "腹痛、慢性胃炎（可疑）",
            "--department",
            "消化内科门诊",
            "--drug-name",
            "奥美拉唑",
            "--include-misses",
        )

        self.assertEqual([], result["matched_indication_tags"])
        self.assertEqual([], result["concept_matches"])
        self.assertNotIn("evidence", result["conditional_misses"][0])
        scope_evidence = result["indication_scope_evidence"][0]
        self.assertEqual("PPI_说明书包_精简版_20260511/奥美拉唑.md", scope_evidence["doc_title"])
        self.assertIn("适应症", scope_evidence["quote_text"])
        self.assertNotIn("肿瘤化疗后的上消化道疾病", scope_evidence["quote_text"])

    def test_dose_regimen_returns_duration_and_source_evidence(self):
        result = self._run_json(
            TOOLS_SCRIPT,
            "query-dose-regimen",
            "--db",
            str(self.db_path),
            "--drug",
            "雷贝拉唑钠肠溶片",
            "--indication-tags",
            "gastric_ulcer",
            "--route",
            "oral",
        )

        regimen = result["matches"][0]
        self.assertEqual("rabeprazole_oral_gastric_reflux_anastomotic_adult_v1", regimen["regimen_id"])
        self.assertEqual(56, regimen["duration"]["max_days"])
        self.assertEqual("PPI_说明书包_精简版_20260511/雷贝拉唑.md", regimen["evidence"][0]["doc_title"])
        self.assertIn("疗程以8周为限", regimen["evidence"][0]["quote_text"])

    def test_ddi_query_returns_clopidogrel_source_evidence(self):
        result = self._run_json(
            TOOLS_SCRIPT,
            "query-ddi",
            "--db",
            str(self.db_path),
            "--drug",
            "奥美拉唑肠溶胶囊",
            "--drug",
            "氯吡格雷",
        )

        self.assertEqual("ddi_9_clopidogrel", result["matches"][0]["interaction_id"])
        self.assertEqual("high", result["matches"][0]["severity"])
        quotes = "\n".join(item["quote_text"] for item in result["matches"][0]["evidence"])
        self.assertIn("奥美拉唑和艾司奥美拉唑是CYP2C19的强效抑制剂", quotes)

    def test_normalize_prescription_accepts_duration_aliases(self):
        input_path = Path(self.tmpdir.name) / "prescription.json"
        input_path.write_text(
            json.dumps(
                [
                    {
                        "处方号": "RX1",
                        "患者姓名": "张三",
                        "疾病诊断": "胃溃疡",
                        "药品名称": "雷贝拉唑钠肠溶片",
                        "给药途径": "口服",
                        "疗程 / 天数": "840天",
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        result = self._run_json(TOOLS_SCRIPT, "normalize-prescription", "--input", str(input_path))
        drug = result["records"][0]["drugs"][0]
        self.assertEqual("oral", drug["route"])
        self.assertEqual(840, drug["duration_days"])

    def test_validate_result_requires_source_backed_evidence_for_non_pass(self):
        bad_path = Path(self.tmpdir.name) / "bad_result.json"
        bad_path.write_text(
            json.dumps(
                {
                    "schema_version": "ppi_single_agentic_findings_v1",
                    "records": [
                        {
                            "record_id": "RX1",
                            "findings": [
                                {
                                    "finding_id": "f1",
                                    "dimension": "indication",
                                    "status": "needs_review",
                                    "conclusion": "需复核",
                                    "reasoning": "缺少明确适应证。",
                                    "evidence": [],
                                }
                            ],
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        bad = self._run_json(VALIDATE_SCRIPT, "--input", str(bad_path), check=False)
        self.assertFalse(bad["ok"])
        self.assertTrue(any("evidence is required" in error for error in bad["errors"]))

        good_path = Path(self.tmpdir.name) / "good_result.json"
        good_path.write_text(
            json.dumps(
                {
                    "schema_version": "ppi_single_agentic_findings_v1",
                    "records": [
                        {
                            "record_id": "RX1",
                            "findings": [
                                {
                                    "finding_id": "f1",
                                    "dimension": "dose_frequency_route_duration",
                                    "status": "needs_review",
                                    "conclusion": "疗程超出说明书范围。",
                                    "reasoning": "输入疗程840天，说明书蒸馏依据为最多56天。",
                                    "evidence": [
                                        {
                                            "source_type": "table_cell",
                                            "quote_text": "疗程 / 天数：840",
                                        },
                                        {
                                            "source_type": "drug_label_kb_distillation",
                                            "doc_title": "PPI_说明书包_精简版_20260511/雷贝拉唑.md",
                                            "page_no": 1,
                                            "paragraph_id": "sem_p1_0",
                                            "quote_text": "胃溃疡、吻合口溃疡、反流性食管炎的疗程以8周为限。",
                                        },
                                    ],
                                }
                            ],
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        good = self._run_json(VALIDATE_SCRIPT, "--input", str(good_path))
        self.assertTrue(good["ok"])

    def test_original_ppi_single_demo_skill_contract_is_unchanged(self):
        demo_path = REPO_ROOT / "backend/app/chart_platform/demo_skills/ppi_single_json_v1.json"
        demo = json.loads(demo_path.read_text(encoding="utf-8"))
        self.assertEqual("platform-ppi-single-json-v1", demo["skill_code"])
        self.assertEqual("clinical_prescription_json", demo["runtime_adapter"])

    def test_bootstrap_helper_seeds_agentic_skill_without_sql_placeholder_drift(self):
        from app.services import bootstrap, seed_skill_policy

        calls = []

        def fake_fetch_one(_conn, sql, params=()):
            self.assertEqual(sql.count("%s"), len(params), sql)
            return None

        def fake_fetch_all(_conn, sql, params=()):
            self.assertEqual(sql.count("%s"), len(params), sql)
            return []

        def fake_execute(_conn, sql, params=()):
            self.assertEqual(sql.count("%s"), len(params), sql)
            calls.append((sql, params))

        with patch.object(bootstrap, "fetch_one", side_effect=fake_fetch_one), patch.object(
            bootstrap,
            "execute",
            side_effect=fake_execute,
        ), patch.object(seed_skill_policy, "fetch_one", side_effect=fake_fetch_one), patch.object(
            seed_skill_policy, "execute", side_effect=fake_execute,
        ), patch.object(seed_skill_policy, "fetch_all", side_effect=fake_fetch_all):
            skill_id = bootstrap._ensure_ppi_single_agentic_skill(object(), now="2026-06-05T00:00:00Z")

        self.assertTrue(skill_id)
        flattened_sql = "\n".join(sql for sql, _params in calls)
        self.assertIn("INSERT INTO skill_packages", flattened_sql)
        self.assertIn("INSERT INTO skills", flattened_sql)
        self.assertIn("INSERT INTO skill_versions", flattened_sql)
        self.assertIn("UPDATE skill_packages", flattened_sql)
        version_params = next(params for sql, params in calls if "INSERT INTO skill_versions" in sql)
        self.assertIn("deep_agent", version_params)
        self.assertIn("tool_runtime_v1", version_params)
        self.assertIn(bootstrap.PPI_SINGLE_AGENTIC_PACKAGE_ID, version_params)

    def test_v2_required_checks_are_observe_only_ppi_spike_schema(self):
        path = SKILL_V2_DIR / "references" / "required_checks.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        config = payload["required_checks"]

        self.assertEqual(config["schema_version"], "required_checks_v1")
        self.assertEqual(config["mode"], "observe")
        scope_note = config["scope_note"]
        self.assertIn("invocation coverage", scope_note)
        self.assertIn("observe-only", scope_note)
        self.assertIn("never blocks or changes findings", scope_note)
        self.assertIn("not a generic checklist standard", scope_note.lower())
        check_ids = {check["check_id"] for check in config["checks"]}
        self.assertEqual(
            check_ids,
            {
                "ppi.normalize",
                "ppi.indication_if_ppi_with_diagnosis",
                "ppi.ddi_if_multi_drug",
                "ppi.dose_regimen_if_duration_known",
                "ppi.administration_if_iv",
            },
        )
        for check in config["checks"]:
            self.assertEqual(check["on_missing"], "warning")
            self.assertNotIn("finding", json.dumps(check, ensure_ascii=False))
            self.assertNotIn("conclusion", json.dumps(check, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
