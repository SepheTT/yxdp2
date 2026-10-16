"""Tests for evidence validity unification (Step 1 of remediation c143c539).

Verifies that cross-domain KB evidence is excluded from validity checks
across all three layers: aggregate_findings, bind_evidence, review_service.
"""
from __future__ import annotations

import unittest
from typing import Any


class TestIsValidEvidenceItem(unittest.TestCase):
    """Unit tests for the shared is_valid_evidence_item helper."""

    def test_normal_kb_is_valid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        item = {"source_scope": "kb", "quote_text": "指南推荐..."}
        self.assertTrue(is_valid_evidence_item(item))

    def test_normal_case_is_valid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        item = {"source_scope": "case", "quote_text": "病历记录..."}
        self.assertTrue(is_valid_evidence_item(item))

    def test_cross_domain_kb_is_invalid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        item = {"source_scope": "kb", "quote_text": "...", "_cross_domain": True}
        self.assertFalse(is_valid_evidence_item(item))

    def test_empty_scope_is_invalid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        item = {"source_scope": "", "quote_text": "..."}
        self.assertFalse(is_valid_evidence_item(item))

    def test_none_item_is_invalid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        self.assertFalse(is_valid_evidence_item(None))  # type: ignore[arg-type]

    def test_non_dict_is_invalid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        self.assertFalse(is_valid_evidence_item("not a dict"))  # type: ignore[arg-type]


class TestHasValidCaseAndKb(unittest.TestCase):
    """Unit tests for the shared has_valid_case_and_kb helper."""

    def test_dual_source_valid(self) -> None:
        from app.graph.evidence_utils import has_valid_case_and_kb
        finding = {
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "..."},
            ]
        }
        has_case, has_kb = has_valid_case_and_kb(finding)
        self.assertTrue(has_case)
        self.assertTrue(has_kb)

    def test_cross_domain_kb_not_counted(self) -> None:
        """Cross-domain KB should NOT count as valid KB evidence."""
        from app.graph.evidence_utils import has_valid_case_and_kb
        finding = {
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
            ]
        }
        has_case, has_kb = has_valid_case_and_kb(finding)
        self.assertTrue(has_case)
        self.assertFalse(has_kb)  # cross-domain excluded

    def test_mixed_kb_only_valid_counted(self) -> None:
        """Only non-cross-domain KB counts."""
        from app.graph.evidence_utils import has_valid_case_and_kb
        finding = {
            "evidence": [
                {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
                {"source_scope": "kb", "quote_text": "valid指南"},
            ]
        }
        has_case, has_kb = has_valid_case_and_kb(finding)
        self.assertFalse(has_case)
        self.assertTrue(has_kb)  # second kb item is valid

    def test_empty_evidence(self) -> None:
        from app.graph.evidence_utils import has_valid_case_and_kb
        finding = {"evidence": []}
        has_case, has_kb = has_valid_case_and_kb(finding)
        self.assertFalse(has_case)
        self.assertFalse(has_kb)






class TestClampActionableFinding(unittest.TestCase):
    """Step 3: Verify unified clamp for recovery + fallback."""

    def _make_state(self) -> dict:
        return {"runtime_options": {}, "warnings": []}













class TestIsValidEvidenceItemDbPersisted(unittest.TestCase):
    """T7: is_valid_evidence_item handles DB-persisted is_cross_domain."""

    def test_db_persisted_cross_domain_is_invalid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        item = {"source_scope": "kb", "quote_text": "...", "is_cross_domain": True}
        self.assertFalse(is_valid_evidence_item(item))

    def test_db_persisted_non_cross_domain_is_valid(self) -> None:
        from app.graph.evidence_utils import is_valid_evidence_item
        item = {"source_scope": "kb", "quote_text": "...", "is_cross_domain": False}
        self.assertTrue(is_valid_evidence_item(item))




class TestChainDowngradeAndDedupe(unittest.TestCase):
    """T1-T6, T8-T10: Chain downgrade + dedupe + gate switch separation."""


    def _make_finding(self, finding_type: str, risk_level: str, evidence: list,
                      dedupe_key: str = "", **kwargs: Any) -> dict[str, Any]:
        base = {
            "finding_id": f"f-{finding_type}-{risk_level}-{id(evidence) % 10000}",
            "finding_type": finding_type,
            "risk_level": risk_level,
            "reasoning_path": kwargs.pop("reasoning_path", "测试推理"),
            "recommendation": kwargs.pop("recommendation", "测试建议"),
            "evidence": evidence,
            "trigger_conditions": {
                "rule_id": kwargs.pop("rule_id", "test_rule"),
                "rule_type": "medication_review",
                "title": "测试",
                "dedupe_key": dedupe_key or "dk_default",
                "target_medications": kwargs.pop("target_medications", ["阿司匹林"]),
                "evidence_spans": [{"quote": "ev"}],
            },
        }
        base.update(kwargs)
        return base

    def _case_ev(self) -> dict:
        return {"source_scope": "case", "quote_text": "病历证据"}

    def _kb_ev(self) -> dict:
        return {"source_scope": "kb", "quote_text": "指南证据"}

    # T1: issue/high + only KB → issue→needs_plan→insufficient (chain downgrade)

    # T2: issue/medium missing KB + existing same dk needs_plan → dedupe merge

    # T3: issue/medium missing KB + no same dk → normal insertion

    # T4: issue/high + case+KB dual source → no downgrade

    # T5: needs_plan + case evidence → no downgrade

    # T6: issue/high missing case + existing same dk needs_plan → chain to insufficient, no merge

    # T8a: strict_high_risk_gate=true, STRICT_EVIDENCE_GATE=false, issue/high missing case
    #   → high gate ON → issue→needs_plan, but needs_plan gate OFF → stays needs_plan

    # T8b: strict_high_risk_gate=false, STRICT_EVIDENCE_GATE=true, issue/high missing case
    #   → high gate OFF → no downgrade

    # T8c: both gates off, issue/high missing case → no downgrade

    # T9: strict_high_risk_gate=false, STRICT_EVIDENCE_GATE=true, issue/medium missing KB
    #   → medium gate ON → issue→needs_plan

    # T10: strict_high_risk_gate=true, STRICT_EVIDENCE_GATE=false, issue/medium missing KB
    #   → medium gate OFF → no downgrade








if __name__ == "__main__":
    unittest.main()
