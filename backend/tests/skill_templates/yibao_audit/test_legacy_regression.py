# test_legacy_regression.py  —— 证明 legacy 文本申诉链路未被破坏
import os, sys, shutil, tempfile, unittest
from pathlib import Path
SCRIPTS = Path(__file__).resolve().parents[4] / "backend/app/data/skill_templates/yibao_appeal/scripts"
sys.path.insert(0, str(SCRIPTS))


class TestLegacyRegression(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("input", "work", "output"):
            (self.tmp / d).mkdir()
        (self.tmp / "input" / "违规通知.txt").write_text("医保违规：某项目超范围收费，不予支付。", encoding="utf-8")
        (self.tmp / "input" / "case.parsed.txt").write_text(
            "入院记录\n现病史：患者诉不适。\n医嘱：某项目。\n诊断：待查。", encoding="utf-8")
        os.environ.update({"APPEAL_INPUT_DIR": str(self.tmp/"input"), "APPEAL_WORK_DIR": str(self.tmp/"work"),
                           "APPEAL_OUTPUT_DIR": str(self.tmp/"output")})
        for m in ["appeal_utils", "scan_inputs", "parse_notice", "index_case_text", "search_evidence"]:
            sys.modules.pop(m, None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env); shutil.rmtree(self.tmp, ignore_errors=True)

    def test_legacy_chain_runs(self):
        import scan_inputs, parse_notice, index_case_text, search_evidence
        self.assertEqual(scan_inputs.main(), 0)
        self.assertEqual(parse_notice.main(), 0)
        self.assertEqual(index_case_text.main(), 0)
        self.assertEqual(search_evidence.main(), 0)
        self.assertTrue((self.tmp / "work" / "evidence_candidates.json").exists())
