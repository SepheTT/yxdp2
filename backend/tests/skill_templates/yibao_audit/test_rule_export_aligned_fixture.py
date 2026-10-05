import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from . import fixtures  # noqa: E402
from ._base import REPO, SCRIPTS, SKILL_MODULES  # noqa: E402


RULE_EXPORT_DB = REPO / "backend/app/data/skill_templates/yibao_appeal/references/rule_export.db"


class TestRuleExportAlignedFixture(unittest.TestCase):
    """The bundled rule_export.db must be reachable by at least one synthetic ENC.

    The broader yibao fixture suite uses a synthetic rule database. This test
    covers the real bundled rule export so smoke runs do not silently produce
    zero matches/evaluations/evidence.
    """

    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        self.input, self.work, self.output = (self.tmp / d for d in ("input", "work", "output"))
        for directory in (self.input, self.work, self.output):
            directory.mkdir()
        self.enc_path = self.input / "ENC-rule-export-aligned.sqlite"
        fixtures.build_rule_export_aligned_enc(self.enc_path)
        os.environ.update({
            "APPEAL_INPUT_DIR": str(self.input),
            "APPEAL_WORK_DIR": str(self.work),
            "APPEAL_OUTPUT_DIR": str(self.output),
            "APPEAL_RULE_DB": str(RULE_EXPORT_DB),
            "APPEAL_REGION": "371500",
        })
        if str(SCRIPTS) not in sys.path:
            sys.path.insert(0, str(SCRIPTS))
        for module in SKILL_MODULES:
            sys.modules.pop(module, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        shutil.rmtree(self.tmp, ignore_errors=True)
        for module in SKILL_MODULES:
            sys.modules.pop(module, None)

    def test_bundled_rule_export_matches_and_collects_evidence(self):
        self.assertTrue(RULE_EXPORT_DB.exists(), RULE_EXPORT_DB)

        import collect_evidence
        import evaluate_deterministic
        import match_rules
        import resolve_context

        self.assertEqual(resolve_context.main(), 0)
        self.assertEqual(match_rules.main(), 0)

        matches = json.loads((self.work / "rule_matches.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(matches.get("matched_item_count", 0), 1)
        daily_match = next(
            item for item in matches["items"]
            if item["mi_code"] == fixtures.RULE_EXPORT_DAILY_FEE_CODE
        )
        self.assertEqual(daily_match["item_name"], fixtures.RULE_EXPORT_DAILY_FEE_NAME)
        self.assertIn(0, daily_match["surcharge_types"])
        self.assertIn(
            fixtures.RULE_EXPORT_DAILY_RULE_ID,
            {rule["id"] for rule in daily_match["rules"]},
        )

        self.assertEqual(evaluate_deterministic.main(), 0)
        evaluations = json.loads((self.work / "evaluations.json").read_text(encoding="utf-8"))
        daily_eval_item = next(
            item for item in evaluations["items"]
            if item["mi_code"] == fixtures.RULE_EXPORT_DAILY_FEE_CODE
        )
        repeat_eval = next(
            item for item in daily_eval_item["evaluations"]
            if item["rule_id"] == fixtures.RULE_EXPORT_DAILY_RULE_ID
        )
        self.assertEqual(repeat_eval["violation_type"], "一天内重复收费")
        self.assertEqual(repeat_eval["status"], "confirmed")
        self.assertEqual(repeat_eval["observed"], 2)
        self.assertEqual(repeat_eval["threshold"], 1)

        self.assertEqual(collect_evidence.main(), 0)
        evidence = json.loads((self.work / "evidence_candidates.json").read_text(encoding="utf-8"))
        evidence_item = next(
            item for item in evidence["items"]
            if item["mi_code"] == fixtures.RULE_EXPORT_DAILY_FEE_CODE
        )
        self.assertIn("一天内重复收费", evidence_item["violation_types"])
        self.assertIn(
            "EV-RULE-EXPORT-DAILY-FEE",
            {candidate["evidence_id"] for candidate in evidence_item["candidates"]},
        )


if __name__ == "__main__":
    unittest.main()
