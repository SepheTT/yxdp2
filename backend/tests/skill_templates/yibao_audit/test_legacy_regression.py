# test_legacy_regression.py  —— 证明 legacy 文本申诉链路未被破坏
import os, sys, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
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
        for m in ["appeal_utils", "scan_inputs", "parse_notice", "index_case_text", "search_evidence",
                  "simulate_appeal", "assemble_report"]:
            sys.modules.pop(m, None)
        if any(part.startswith('.') for part in self.tmp.parts):
            import appeal_utils
            selector = patch.object(appeal_utils, 'list_input_files', side_effect=lambda: [
                p for root in (self.tmp / 'input', self.tmp / 'work') for p in sorted(root.rglob('*'))
                if p.is_file() and not any(part.startswith('.') for part in p.relative_to(root).parts)])
            selector.start()
            self.addCleanup(selector.stop)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env); shutil.rmtree(self.tmp, ignore_errors=True)

    def test_legacy_chain_runs(self):
        import scan_inputs, parse_notice, index_case_text, search_evidence
        self.assertEqual(scan_inputs.main(), 0)
        self.assertEqual(parse_notice.main(), 0)
        self.assertEqual(index_case_text.main(), 0)
        self.assertEqual(search_evidence.main(), 0)
        self.assertTrue((self.tmp / "work" / "evidence_candidates.json").exists())

    def test_legacy_assemble_report_renders_simulated_argument_for_no_evidence_only(self):
        (self.tmp / "work" / "appeal_validation.json").write_text(
            '{"valid": true, "errors": []}', encoding="utf-8"
        )
        (self.tmp / "output" / "appeal_basis.json").write_text(
            """
{
  "notice_summary": "追溯码未上传扣款",
  "policy_basis_status": "not_provided",
  "appeal_items": [
    {
      "item_id": "A1",
      "target_item": "甲磺酸倍他司汀片",
      "support_status": "insufficient_info",
      "violation_point": "甲磺酸倍他司汀片追溯码未及时上传",
      "time_window": "",
      "alleged_reason": "追溯码未上传",
      "facts_to_prove": [],
      "reasoning": "未找到可直接引用证据",
      "suggested_argument": "这段模型草稿不应成为正式申诉依据",
      "evidence": [],
      "missing_materials": [],
      "risk_notes": []
    }
  ],
  "manual_review_required": [],
  "overall_assessment": "证据不足"
}
""",
            encoding="utf-8",
        )
        import assemble_report
        self.assertEqual(assemble_report.main(), 0)
        rep = (self.tmp / "output" / "医保申诉依据报告.md").read_text(encoding="utf-8")
        self.assertIn("模拟申诉理由，仅供医生训练/参考，不代表已核实事实", rep)
        self.assertIn("可按以下方向核实", rep)
        self.assertIn("真实证据不足，未生成正式申诉依据", rep)
        self.assertIn("真实证据不足，未生成正式申诉文本", rep)
        self.assertNotIn("这段模型草稿不应成为正式申诉依据", rep)
        self.assertNotIn("经核实，", rep)
