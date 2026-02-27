"""PR1 regression tests: label-text gate, placeholder interception, read-only mismatch check."""
from __future__ import annotations

import unittest


class TestLabelTextConsistencyGate(unittest.TestCase):
    """PR1-A: _correct_label_mismatch strong consistency gate."""

    def _postprocess(self, findings):
        from app.graph.nodes.finding_postprocess import postprocess_findings
        return postprocess_findings(findings)

    def _make_finding(self, finding_type, reasoning_path, **kwargs):
        base = {
            "finding_id": "test_1",
            "finding_type": finding_type,
            "risk_level": "medium",
            "reasoning_path": reasoning_path,
            "recommendation": kwargs.pop("recommendation", ""),
            "conclusion": kwargs.pop("conclusion", ""),
            "trigger_conditions": kwargs.pop("trigger_conditions", {
                "rule_id": "test_rule",
                "rule_type": "medication_review",
                "title": "测试规则",
                "dedupe_key": "test_rule",
                "target_medications": ["aspirin"],
                "evidence_spans": ["some evidence"],
            }),
            "target_medication": "aspirin",
        }
        base.update(kwargs)
        return base

    def test_needs_plan_with_strong_issue_no_evidence_sanitizes_wording(self):
        """needs_plan + '判定不合理' + no evidence → wording sanitized, stays needs_plan."""
        f = self._make_finding(
            "needs_plan",
            "该方案判定不合理，存在禁忌冲突风险",
            trigger_conditions={
                "rule_id": "test_rule", "rule_type": "medication_review",
                "title": "测试", "dedupe_key": "test_rule",
                "target_medications": ["aspirin"], "evidence_spans": ["ev"],
            },
        )
        results = self._postprocess([f])
        self.assertEqual(len(results), 1)
        result = results[0]
        # Should NOT contain strong issue wording after sanitization
        self.assertNotIn("判定不合理", result.get("reasoning_path", ""))
        self.assertNotIn("禁忌冲突", result.get("reasoning_path", ""))

    def test_needs_plan_with_strong_issue_and_evidence_upgrades(self):
        """needs_plan + '判定不合理' + valid dual-source evidence → upgrades to issue."""
        f = self._make_finding(
            "needs_plan",
            "该方案判定不合理，存在严重冲突",
            evidence=[
                {"source_scope": "case", "quote_text": "病历记录"},
                {"source_scope": "kb", "quote_text": "guideline says no"},
            ],
            trigger_conditions={
                "rule_id": "test_rule", "rule_type": "medication_review",
                "title": "测试", "dedupe_key": "test_rule",
                "target_medications": ["aspirin"], "evidence_spans": ["ev"],
            },
        )
        results = self._postprocess([f])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["finding_type"], "issue")
        self.assertEqual(results[0].get("_reclassified_from"), "needs_plan")

    def test_issue_with_insufficient_semantics_downgrades(self):
        """issue + '信息不足无法判定' → downgrades to needs_plan."""
        f = self._make_finding(
            "issue",
            "当前信息不足无法判定，需进一步核实",
            trigger_conditions={
                "rule_id": "test_rule", "rule_type": "medication_review",
                "title": "测试", "dedupe_key": "test_rule",
                "target_medications": ["aspirin"], "evidence_spans": ["ev"],
            },
            risk_level="high",
        )
        results = self._postprocess([f])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["finding_type"], "needs_plan")
        self.assertEqual(results[0].get("_reclassified_from"), "issue")
        self.assertEqual(results[0]["risk_level"], "medium")


class TestPlaceholderInterception(unittest.TestCase):
    """PR1-B: placeholder checkpoint detection and replacement."""

    def test_md_import_rule_is_placeholder(self):
        from app.graph.nodes.load_skill_version import _is_placeholder_checkpoint
        self.assertTrue(_is_placeholder_checkpoint("md_import_rule"))
        self.assertTrue(_is_placeholder_checkpoint("rule_1"))
        self.assertTrue(_is_placeholder_checkpoint("check_42"))
        self.assertTrue(_is_placeholder_checkpoint("abc"))

    def test_chinese_checkpoint_not_placeholder(self):
        from app.graph.nodes.load_skill_version import _is_placeholder_checkpoint
        self.assertFalse(_is_placeholder_checkpoint("阿司匹林用量检查"))
        self.assertFalse(_is_placeholder_checkpoint("抗栓治疗方案合理性"))

    def test_normalize_replaces_placeholder_checkpoint(self):
        from app.graph.nodes.load_skill_version import normalize_rules
        rules = [
            {
                "id": "test_1",
                "check": "md_import_rule",
                "condition": "阿司匹林应在发病24h内给予",
                "action": "verify aspirin timing",
            }
        ]
        result = normalize_rules(rules)
        # checkpoint should be replaced with condition content
        self.assertNotEqual(result[0].get("checkpoint"), "md_import_rule")
        self.assertIn("阿司匹林", result[0].get("checkpoint", ""))

    def test_all_placeholder_fields_mark_draft(self):
        from app.graph.nodes.load_skill_version import normalize_rules
        rules = [
            {
                "id": "rule_1",
                "check": "rule_1",
                "condition": "abc",
                "action": "def",
            }
        ]
        result = normalize_rules(rules)
        self.assertEqual(result[0].get("_draft_reason"), "placeholder_checkpoint")
        self.assertFalse(result[0].get("emits_finding", True))


class TestSemanticMismatchCheck(unittest.TestCase):
    """PR1-R2: read-only semantic mismatch check in review_service."""

    def test_needs_plan_with_issue_wording_warns(self):
        from app.services.review_service import _check_semantic_mismatch
        finding = {
            "finding_type": "needs_plan",
            "reasoning_path": "该方案判定不合理，建议复查",
            "recommendation": "",
        }
        result = _check_semantic_mismatch(finding)
        self.assertIsNotNone(result)
        self.assertIn("冲突", result)

    def test_issue_with_insufficient_wording_warns(self):
        from app.services.review_service import _check_semantic_mismatch
        finding = {
            "finding_type": "issue",
            "reasoning_path": "当前信息不足无法判定合理性",
            "recommendation": "",
        }
        result = _check_semantic_mismatch(finding)
        self.assertIsNotNone(result)

    def test_consistent_finding_no_warning(self):
        from app.services.review_service import _check_semantic_mismatch
        finding = {
            "finding_type": "issue",
            "reasoning_path": "阿司匹林剂量过高，存在出血风险",
            "recommendation": "建议减量至100mg",
        }
        result = _check_semantic_mismatch(finding)
        self.assertIsNone(result)

    def test_ok_finding_no_warning(self):
        from app.services.review_service import _check_semantic_mismatch
        finding = {
            "finding_type": "ok",
            "reasoning_path": "用药方案合理",
            "recommendation": "",
        }
        result = _check_semantic_mismatch(finding)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
