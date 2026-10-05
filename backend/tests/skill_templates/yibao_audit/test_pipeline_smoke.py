# test_pipeline_smoke.py
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase


class TestPipelineSmoke(SkillTestCase):
    def test_full_pipeline_until_evidence(self):
        import resolve_context, match_rules, evaluate_deterministic, collect_evidence
        self.assertEqual(resolve_context.main(), 0)
        self.assertEqual(match_rules.main(), 0)
        self.assertEqual(evaluate_deterministic.main(), 0)
        self.assertEqual(collect_evidence.main(), 0)
        ec = json.loads((self.work / "evidence_candidates.json").read_text())
        self.assertGreaterEqual(len(ec["items"]), 1)

    def test_min_e2e_validate_then_assemble(self):
        # 最小确定性闭环：审计结果 → validate_result → assemble_self_audit_report
        import resolve_context, validate_result, assemble_self_audit_report
        resolve_context.main()
        (self.output / "audit_result.json").write_text(json.dumps({"mode": "self_audit", "findings": [
            {"item_id": "X1", "mi_code": "P-OVER", "item_name": "超限检查项目",
             "violation_type": "医疗服务项目限定单价收费", "support_status": "confirmed_violation",
             "rule_id": "R-POVER", "basis": "依据A", "observed": 300.0, "threshold": 240.0,
             "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目", "location": "fee_item"}],
             "reasoning": "单价 300 超限价 240", "suggested_argument": "建议核减至限价"}]}, ensure_ascii=False))
        self.assertEqual(validate_result.main(), 0)
        self.assertEqual(assemble_self_audit_report.main(), 0)
        self.assertTrue((self.output / "医保自查报告.md").exists())
