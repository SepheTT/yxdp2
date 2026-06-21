import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SCRIPTS = REPO / "backend/app/data/skill_templates/yibao_appeal/scripts"
RULE_EXPORT_DB = REPO / "backend/app/data/skill_templates/yibao_appeal/references/rule_export.db"
FIXTURES_DIR = Path(__file__).resolve().parent

if str(FIXTURES_DIR) not in sys.path:
    sys.path.insert(0, str(FIXTURES_DIR))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fixtures  # noqa: E402

SKILL_MODULES = [
    "appeal_utils",
    "patient_db",
    "rule_db",
    "resolve_context",
    "match_rules",
    "evaluate_deterministic",
    "collect_evidence",
]


def _clear_skill_modules() -> None:
    for module_name in SKILL_MODULES:
        sys.modules.pop(module_name, None)


class BundleRuleAlignmentTests(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp(prefix="yibao-bundle-rule-alignment-"))
        self.input_dir = self.tmp / "input"
        self.work_dir = self.tmp / "work"
        self.output_dir = self.tmp / "output"
        for directory in (self.input_dir, self.work_dir, self.output_dir):
            directory.mkdir(parents=True, exist_ok=True)
        fixtures.build_bundle_rule_aligned_enc(self.input_dir / "ENC-bundle-rule-aligned.sqlite")
        os.environ.update(
            {
                "APPEAL_INPUT_DIR": str(self.input_dir),
                "APPEAL_WORK_DIR": str(self.work_dir),
                "APPEAL_OUTPUT_DIR": str(self.output_dir),
                "APPEAL_RULE_DB": str(RULE_EXPORT_DB),
                "APPEAL_REGION": "371500",
            }
        )
        _clear_skill_modules()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        _clear_skill_modules()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read_work_json(self, name: str):
        return json.loads((self.work_dir / name).read_text(encoding="utf-8"))

    def test_bundled_rule_export_db_produces_non_empty_structured_chain(self):
        import collect_evidence
        import evaluate_deterministic
        import match_rules
        import resolve_context

        self.assertEqual(resolve_context.main(), 0)
        self.assertEqual(match_rules.main(), 0)
        self.assertEqual(evaluate_deterministic.main(), 0)
        self.assertEqual(collect_evidence.main(), 0)

        ctx = self._read_work_json("audit_context.json")
        self.assertEqual(ctx["source_kind"], "structured")

        matches = self._read_work_json("rule_matches.json")
        self.assertEqual(matches["matched_item_count"], 2)
        matched_codes = {item["mi_code"] for item in matches["items"]}
        self.assertEqual(matched_codes, {"012302030020000", "013112020010000"})

        evaluations = self._read_work_json("evaluations.json")
        self.assertEqual(len(evaluations["items"]), 2)
        by_code_and_type = {
            (item["mi_code"], evaluation["violation_type"]): evaluation
            for item in evaluations["items"]
            for evaluation in item["evaluations"]
        }
        self.assertEqual(
            by_code_and_type[
                ("012302030020000", "医疗服务项目限定单价收费")
            ]["status"],
            "confirmed",
        )
        self.assertEqual(
            by_code_and_type[
                ("013112020010000", "医疗服务项目限性别使用")
            ]["status"],
            "confirmed",
        )

        evidence = self._read_work_json("evidence_candidates.json")
        self.assertEqual(len(evidence["items"]), 2)
        evidence_ids = {
            candidate["evidence_id"]
            for item in evidence["items"]
            for candidate in item["candidates"]
        }
        self.assertEqual(evidence_ids, {"EV-YIBAO-PRICE", "EV-YIBAO-GENDER"})
