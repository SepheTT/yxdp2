"""Regression tests for Codex remediation plan P0-1/P0-2/P0-3 (run 0ed87fcc).

P0-1: Recovery candidates must pass rule_meta filter + postprocess gate.
P0-2: Downgraded needs_plan must not contain strong issue wording.
P0-3: clinical_outcome derivation must align with findings.
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestRecoveryFiltering(unittest.TestCase):
    """P0-1: _apply_coverage_recovery must filter via rule_meta."""

    def _make_state(self, findings: list[dict] | None = None) -> dict[str, Any]:
        return {
            "runtime_options": {},
            "findings": findings or [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

    def _make_skill_bundle(self, review_type: str, rules: list[dict]) -> dict:
        return {review_type: {"rules": rules}}

    def test_info_check_rule_excluded_from_actionable(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _apply_coverage_recovery

        state = self._make_state()
        rules = [
            {"rule_id": "r1", "rule_type": "info_check", "emits_finding": True},
            {"rule_id": "r2", "rule_type": "decision", "emits_finding": True},
        ]
        skill_bundle = self._make_skill_bundle("stroke", rules)

        # Mock run_rules to return candidates for both rules
        import unittest.mock as mock

        candidates = [
            {"rule_id": "r1", "finding_type": "insufficient", "risk_level": "low",
             "reasoning_path": "check", "recommendation": "check"},
            {"rule_id": "r2", "finding_type": "issue", "risk_level": "high",
             "reasoning_path": "real finding", "recommendation": "act"},
        ]

        with mock.patch("app.skills_runtime.rule_engine.run_rules", return_value=candidates):
            added = _apply_coverage_recovery(
                state=state,
                review_type="stroke",
                decision_count=8,
                produced_count=0,
                all_findings=[],
                patient_facts={},
                skill_dsl_bundle=skill_bundle,
            )

        # r1 (info_check) should be excluded, only r2 should be added
        self.assertEqual(added, 1)
        actionable_rule_ids = [f.get("rule_id") for f in state.get("findings", []) if f.get("rule_id")]
        # all_findings is passed by reference but we also check state indirectly
        self.assertNotIn("r1", actionable_rule_ids)

    def test_non_emitting_rule_excluded_from_actionable(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _apply_coverage_recovery

        state = self._make_state()
        all_findings: list[dict] = []
        rules = [
            {"rule_id": "r-nonemit", "rule_type": "decision", "emits_finding": False},
        ]
        skill_bundle = self._make_skill_bundle("stroke", rules)

        import unittest.mock as mock

        candidates = [
            {"rule_id": "r-nonemit", "finding_type": "ok", "risk_level": "low",
             "reasoning_path": "ok", "recommendation": "none"},
        ]

        with mock.patch("app.skills_runtime.rule_engine.run_rules", return_value=candidates):
            added = _apply_coverage_recovery(
                state=state,
                review_type="stroke",
                decision_count=8,
                produced_count=0,
                all_findings=all_findings,
                patient_facts={},
                skill_dsl_bundle=skill_bundle,
            )

        self.assertEqual(added, 0)
        self.assertEqual(len(all_findings), 0)

    def test_valid_candidate_passes_through(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _apply_coverage_recovery

        state = self._make_state()
        all_findings: list[dict] = []
        rules = [
            {"rule_id": "r-valid", "rule_type": "decision", "emits_finding": True},
        ]
        skill_bundle = self._make_skill_bundle("stroke", rules)

        import unittest.mock as mock

        candidates = [
            {"rule_id": "r-valid", "finding_type": "issue", "risk_level": "medium",
             "reasoning_path": "real", "recommendation": "act"},
        ]

        with mock.patch("app.skills_runtime.rule_engine.run_rules", return_value=candidates):
            added = _apply_coverage_recovery(
                state=state,
                review_type="stroke",
                decision_count=8,
                produced_count=0,
                all_findings=all_findings,
                patient_facts={},
                skill_dsl_bundle=skill_bundle,
            )

        self.assertEqual(added, 1)
        self.assertEqual(len(all_findings), 1)
        # Should have trigger_conditions from postprocess
        self.assertIn("trigger_conditions", all_findings[0])


class TestDowngradeSanitization(unittest.TestCase):
    """P0-2: downgraded needs_plan must not contain strong issue wording."""

    _STRONG_PATTERNS = re.compile(
        r"(判定不合理|判定为不合理|明确不合理|禁忌症冲突|禁忌冲突|"
        r"明确不推荐|严重冲突|用药错误|方案错误|必须停用|立即停药)"
    )

    def test_downgrade_sanitizes_reasoning(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-san-1",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "经审查判定为不合理，存在禁忌症冲突。",
            "recommendation": "建议立即停药并更换方案。",
            "evidence": [],
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        self.assertIsNotNone(reason)
        self.assertEqual(finding["finding_type"], "needs_plan")
        self.assertEqual(finding["risk_level"], "medium")

        # Strong wording must be sanitized
        self.assertFalse(
            bool(self._STRONG_PATTERNS.search(finding["reasoning_path"])),
            f"Strong wording found in reasoning: {finding['reasoning_path']}",
        )
        self.assertFalse(
            bool(self._STRONG_PATTERNS.search(finding["recommendation"])),
            f"Strong wording found in recommendation: {finding['recommendation']}",
        )

    def test_no_downgrade_when_dual_evidence_present(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-san-2",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "判定为不合理",
            "recommendation": "停药",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "..."},
            ],
            "trigger_conditions": {"target_medications": ["药品A"]},
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        self.assertIsNone(reason)
        # Original wording preserved when not downgraded
        self.assertEqual(finding["finding_type"], "issue")


class TestClinicalOutcome(unittest.TestCase):
    """P0-3: clinical_outcome derivation."""

    def _make_detail(
        self,
        status: str = "success",
        final_outcome: str = "normal",
        findings: list[dict] | None = None,
    ) -> dict:
        return {
            "status": status,
            "final_outcome": final_outcome,
            "findings": findings or [],
        }

    def test_blocked_status_yields_blocked(self) -> None:
        from app.services.review_service import _derive_clinical_outcome

        detail = self._make_detail(status="blocked", final_outcome="blocked")
        self.assertEqual(_derive_clinical_outcome(detail), "blocked")

    def test_blocked_final_outcome_yields_blocked(self) -> None:
        from app.services.review_service import _derive_clinical_outcome

        detail = self._make_detail(status="success", final_outcome="blocked")
        self.assertEqual(_derive_clinical_outcome(detail), "blocked")

    def test_issue_present(self) -> None:
        from app.services.review_service import _derive_clinical_outcome

        detail = self._make_detail(findings=[
            {"finding_type": "issue", "risk_level": "high"},
            {"finding_type": "ok", "risk_level": "low"},
        ])
        self.assertEqual(_derive_clinical_outcome(detail), "issue_present")

    def test_needs_plan_without_issue(self) -> None:
        from app.services.review_service import _derive_clinical_outcome

        detail = self._make_detail(findings=[
            {"finding_type": "needs_plan", "risk_level": "medium"},
            {"finding_type": "ok", "risk_level": "low"},
        ])
        self.assertEqual(_derive_clinical_outcome(detail), "needs_plan")

    def test_ok_only(self) -> None:
        from app.services.review_service import _derive_clinical_outcome

        detail = self._make_detail(findings=[
            {"finding_type": "ok", "risk_level": "low"},
        ])
        self.assertEqual(_derive_clinical_outcome(detail), "ok")

    def test_empty_findings_yields_insufficient(self) -> None:
        from app.services.review_service import _derive_clinical_outcome

        detail = self._make_detail(findings=[])
        self.assertEqual(_derive_clinical_outcome(detail), "insufficient")

    def test_normal_with_issue_shows_issue_present_not_normal(self) -> None:
        """Regression: the exact contradiction from run 0ed87fcc."""
        from app.services.review_service import _derive_clinical_outcome

        detail = self._make_detail(
            status="success",
            final_outcome="normal",
            findings=[
                {"finding_type": "issue", "risk_level": "high"},
            ],
        )
        # clinical_outcome must NOT be "normal" — must reflect findings
        result = _derive_clinical_outcome(detail)
        self.assertEqual(result, "issue_present")
        self.assertNotEqual(result, "normal")


class TestClinicalOutcomeLabel(unittest.TestCase):
    """P0-3: label helper coverage."""

    def test_all_outcomes_have_labels(self) -> None:
        from app.services.review_service import _clinical_outcome_label

        for outcome in ("blocked", "issue_present", "needs_plan", "ok", "insufficient"):
            label = _clinical_outcome_label(outcome)
            self.assertNotEqual(label, outcome, f"No Chinese label for {outcome}")
            self.assertTrue(len(label) > 0)


if __name__ == "__main__":
    unittest.main()
