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


class TestAggregateFindingsUsesValidEvidence(unittest.TestCase):
    """Verify aggregate_findings respects cross-domain exclusion."""

    def test_degrade_when_only_cross_domain_kb(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-xd-1",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "存在禁忌",
            "recommendation": "停药",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
            ],
            "trigger_conditions": {"target_medications": ["药品A"]},
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        # Should be downgraded because cross-domain kb doesn't count
        self.assertIsNotNone(reason)
        self.assertEqual(finding["finding_type"], "needs_plan")

    def test_no_degrade_with_valid_dual_source(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-xd-2",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "存在禁忌",
            "recommendation": "停药",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "valid指南"},
            ],
            "trigger_conditions": {"target_medications": ["药品A"]},
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        self.assertIsNone(reason)
        self.assertEqual(finding["finding_type"], "issue")


class TestCitationMixExcludesCrossDomain(unittest.TestCase):
    """Verify review_service citation mix excludes cross-domain KB."""

    def test_cross_domain_kb_not_counted_in_citations(self) -> None:
        from app.services.review_service import _compute_citation_mix

        findings = [
            {
                "evidence": [
                    {"source_scope": "case", "quote_text": "..."},
                    {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
                    {"source_scope": "kb", "quote_text": "valid指南"},
                ]
            }
        ]

        result = _compute_citation_mix(findings)
        self.assertEqual(result["case_record_citation_count"], 1)
        self.assertEqual(result["skill_kb_citation_count"], 1)  # only valid kb
        # ratio = 1/(1+1) = 0.5
        self.assertAlmostEqual(result["citation_mix_ratio"], 0.5, places=3)

    def test_all_cross_domain_yields_zero_kb(self) -> None:
        from app.services.review_service import _compute_citation_mix

        findings = [
            {
                "evidence": [
                    {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
                ]
            }
        ]

        result = _compute_citation_mix(findings)
        self.assertEqual(result["skill_kb_citation_count"], 0)
        self.assertEqual(result["citation_mix_ratio"], 0.0)


class TestClampActionableFinding(unittest.TestCase):
    """Step 3: Verify unified clamp for recovery + fallback."""

    def _make_state(self) -> dict:
        return {"runtime_options": {}, "warnings": []}

    def test_clamp_issue_to_insufficient_in_insufficient_only_mode(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _clamp_actionable_finding
        import unittest.mock as mock

        finding = {"finding_type": "issue", "risk_level": "high", "rule_id": "r1"}
        state = self._make_state()

        settings_mock = mock.MagicMock()
        settings_mock.coverage_recovery_mode = "insufficient_only"
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            _clamp_actionable_finding(finding, state, source="test")

        self.assertEqual(finding["finding_type"], "insufficient")
        self.assertEqual(finding["risk_level"], "low")
        clamp_warnings = [w for w in state["warnings"] if w.get("type") == "recovery_clamp_applied"]
        self.assertEqual(len(clamp_warnings), 1)

    def test_clamp_needs_plan_to_insufficient(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _clamp_actionable_finding
        import unittest.mock as mock

        finding = {"finding_type": "needs_plan", "risk_level": "medium", "rule_id": "r2"}
        state = self._make_state()

        settings_mock = mock.MagicMock()
        settings_mock.coverage_recovery_mode = "insufficient_only"
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            _clamp_actionable_finding(finding, state, source="test")

        self.assertEqual(finding["finding_type"], "insufficient")

    def test_clamp_ok_not_affected(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _clamp_actionable_finding
        import unittest.mock as mock

        finding = {"finding_type": "ok", "risk_level": "low"}
        state = self._make_state()

        settings_mock = mock.MagicMock()
        settings_mock.coverage_recovery_mode = "insufficient_only"
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            _clamp_actionable_finding(finding, state, source="test")

        self.assertEqual(finding["finding_type"], "ok")

    def test_full_mode_no_clamp(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _clamp_actionable_finding
        import unittest.mock as mock

        finding = {"finding_type": "issue", "risk_level": "high"}
        state = self._make_state()

        settings_mock = mock.MagicMock()
        settings_mock.coverage_recovery_mode = "full"
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            _clamp_actionable_finding(finding, state, source="test")

        self.assertEqual(finding["finding_type"], "issue")

    def test_legacy_type_normalized_before_clamp(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _clamp_actionable_finding
        import unittest.mock as mock

        finding = {"finding_type": "unreasonable", "risk_level": "high"}
        state = self._make_state()

        settings_mock = mock.MagicMock()
        settings_mock.coverage_recovery_mode = "insufficient_only"
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            _clamp_actionable_finding(finding, state, source="test")

        # unreasonable → issue → clamped to insufficient
        self.assertEqual(finding["finding_type"], "insufficient")


class TestNegationInIssue(unittest.TestCase):
    """Step 4a: Negation semantics in issue findings."""

    def test_negation_without_risk_downgrades(self) -> None:
        from app.graph.nodes.finding_postprocess import _correct_label_mismatch

        finding = {
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "经审查暂未发现该组合的禁忌问题。",
            "recommendation": "维持当前方案。",
            "conclusion": "",
        }
        _correct_label_mismatch(finding)
        self.assertEqual(finding["finding_type"], "needs_plan")
        self.assertEqual(finding["risk_level"], "medium")

    def test_negation_with_strong_risk_preserved(self) -> None:
        """Negation + strong risk keyword → do NOT downgrade."""
        from app.graph.nodes.finding_postprocess import _correct_label_mismatch

        finding = {
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "虽然未见A冲突，但存在出血高风险。",
            "recommendation": "立即调整方案。",
            "conclusion": "",
        }
        _correct_label_mismatch(finding)
        # Should stay issue because of strong risk keyword
        self.assertEqual(finding["finding_type"], "issue")

    def test_negation_patterns_cover_key_phrases(self) -> None:
        from app.graph.nodes.finding_postprocess import _NEGATION_IN_ISSUE

        phrases = [
            "未构成禁忌冲突",
            "未见明确冲突",
            "不支持该命中结论",
            "不足以定性为不合理",
            "尚不能认定为问题",
            "暂未发现禁忌问题",
        ]
        for phrase in phrases:
            self.assertTrue(
                bool(_NEGATION_IN_ISSUE.search(phrase)),
                f"Should match: {phrase}",
            )

    def test_needs_plan_upgrade_requires_dual_source(self) -> None:
        """needs_plan → issue upgrade now requires valid case+kb evidence."""
        from app.graph.nodes.finding_postprocess import _correct_label_mismatch

        # Only case evidence → should NOT upgrade
        finding = {
            "finding_type": "needs_plan",
            "risk_level": "medium",
            "reasoning_path": "判定为不合理，存在禁忌症冲突。",
            "recommendation": "停药",
            "conclusion": "",
            "evidence": [{"source_scope": "case", "quote_text": "..."}],
        }
        _correct_label_mismatch(finding)
        self.assertEqual(finding["finding_type"], "needs_plan")  # not upgraded

    def test_needs_plan_upgrade_with_dual_source(self) -> None:
        """needs_plan → issue upgrade with valid case+kb evidence."""
        from app.graph.nodes.finding_postprocess import _correct_label_mismatch

        finding = {
            "finding_type": "needs_plan",
            "risk_level": "medium",
            "reasoning_path": "判定为不合理，存在禁忌症冲突。",
            "recommendation": "停药",
            "conclusion": "",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "..."},
            ],
        }
        _correct_label_mismatch(finding)
        self.assertEqual(finding["finding_type"], "issue")


class TestCompoundRuleFilter(unittest.TestCase):
    """Step 4b: Compound condition for rule suppression in normalize_rules."""

    def test_requires_med_no_target_no_drug_cue_suppressed(self) -> None:
        from app.graph.nodes.load_skill_version import normalize_rules

        rules = [
            {
                "rule_id": "r-strategy",
                "rule_type": "decision",
                "requires_medication": True,
                "target_med_group": None,
                "target_medications": [],
                "checkpoint": "权衡风险与获益进行个体化方案",
                "condition": "综合评估临床决策",
                "action": "多学科讨论",
            }
        ]
        result = normalize_rules(rules)
        self.assertFalse(result[0].get("emits_finding", True))

    def test_requires_med_with_drug_cue_not_suppressed(self) -> None:
        from app.graph.nodes.load_skill_version import normalize_rules

        rules = [
            {
                "rule_id": "r-real",
                "rule_type": "decision",
                "requires_medication": True,
                "target_med_group": None,
                "target_medications": [],
                "checkpoint": "阿司匹林双抗治疗时限评估",
                "condition": "需要评估双抗时限",
                "action": "调整阿司匹林方案",
            }
        ]
        result = normalize_rules(rules)
        # Should NOT be suppressed because checkpoint mentions 阿司匹林
        self.assertNotEqual(result[0].get("emits_finding"), False)

    def test_requires_med_with_target_group_not_suppressed(self) -> None:
        from app.graph.nodes.load_skill_version import normalize_rules

        rules = [
            {
                "rule_id": "r-grouped",
                "rule_type": "decision",
                "requires_medication": True,
                "target_med_group": "antithrombotic",
                "target_medications": [],
                "checkpoint": "综合评估治疗方案",
                "condition": "",
                "action": "",
            }
        ]
        result = normalize_rules(rules)
        self.assertNotEqual(result[0].get("emits_finding"), False)

    def test_framework_strategy_pattern_suppressed(self) -> None:
        from app.graph.nodes.load_skill_version import normalize_rules

        rules = [
            {
                "rule_id": "r-meta",
                "checkpoint": "权衡风险与获益",
                "condition": "个体化治疗策略",
                "action": "",
            }
        ]
        result = normalize_rules(rules)
        self.assertFalse(result[0].get("emits_finding", True))


class TestLayeredEvidenceGate(unittest.TestCase):
    """Step 2: Verify layered evidence gate for all finding tiers."""

    def test_issue_high_no_med_downgraded(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-1",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "存在禁忌",
            "recommendation": "停药",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "..."},
            ],
            "trigger_conditions": {"target_medications": []},  # no med
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNotNone(reason)
        self.assertEqual(finding["finding_type"], "needs_plan")

    def test_issue_high_valid_passes(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-2",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "...",
            "recommendation": "...",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "..."},
            ],
            "trigger_conditions": {"target_medications": ["阿司匹林"]},
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNone(reason)
        self.assertEqual(finding["finding_type"], "issue")

    def test_issue_medium_no_kb_downgraded(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-3",
            "finding_type": "issue",
            "risk_level": "medium",
            "reasoning_path": "...",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
            ],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNotNone(reason)
        self.assertEqual(finding["finding_type"], "needs_plan")
        self.assertIn("指南", reason)

    def test_issue_medium_dual_source_passes(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-4",
            "finding_type": "issue",
            "risk_level": "medium",
            "reasoning_path": "...",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "..."},
            ],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNone(reason)

    def test_issue_low_no_evidence_downgraded(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-5",
            "finding_type": "issue",
            "risk_level": "low",
            "reasoning_path": "...",
            "evidence": [],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNotNone(reason)
        self.assertEqual(finding["finding_type"], "needs_plan")

    def test_issue_low_case_only_passes(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-6",
            "finding_type": "issue",
            "risk_level": "low",
            "reasoning_path": "...",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
            ],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNone(reason)

    def test_needs_plan_no_case_downgraded(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-7",
            "finding_type": "needs_plan",
            "risk_level": "medium",
            "reasoning_path": "...",
            "evidence": [
                {"source_scope": "kb", "quote_text": "..."},
            ],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNotNone(reason)
        self.assertEqual(finding["finding_type"], "insufficient")
        self.assertEqual(finding["risk_level"], "low")

    def test_needs_plan_with_case_passes(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-8",
            "finding_type": "needs_plan",
            "risk_level": "medium",
            "reasoning_path": "...",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
            ],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNone(reason)

    def test_ok_not_affected(self) -> None:
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-9",
            "finding_type": "ok",
            "risk_level": "low",
            "reasoning_path": "...",
            "evidence": [],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNone(reason)

    def test_cross_domain_kb_triggers_issue_medium_downgrade(self) -> None:
        """Issue/medium with only cross-domain KB should downgrade."""
        from app.graph.nodes.aggregate_findings import _apply_evidence_gate

        finding = {
            "finding_id": "g-10",
            "finding_type": "issue",
            "risk_level": "medium",
            "reasoning_path": "...",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
            ],
        }
        reason = _apply_evidence_gate(finding)
        self.assertIsNotNone(reason)
        self.assertEqual(finding["finding_type"], "needs_plan")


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


class TestHasEvidenceWithValidity(unittest.TestCase):
    """Verify _has_evidence uses is_valid_evidence_item properly."""

    def test_only_cross_domain_returns_false(self) -> None:
        from app.graph.nodes.aggregate_findings import _has_evidence
        finding = {
            "evidence": [
                {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
            ]
        }
        self.assertFalse(_has_evidence(finding))

    def test_valid_evidence_returns_true(self) -> None:
        from app.graph.nodes.aggregate_findings import _has_evidence
        finding = {
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
            ]
        }
        self.assertTrue(_has_evidence(finding))

    def test_evidence_links_with_is_cross_domain_returns_false(self) -> None:
        from app.graph.nodes.aggregate_findings import _has_evidence
        finding = {
            "evidence": [],
            "evidence_links": [
                {"source_scope": "kb", "quote_text": "...", "is_cross_domain": True},
            ],
        }
        self.assertFalse(_has_evidence(finding))

    def test_evidence_links_valid_returns_true(self) -> None:
        from app.graph.nodes.aggregate_findings import _has_evidence
        finding = {
            "evidence": [],
            "evidence_links": [
                {"source_scope": "case", "quote_text": "..."},
            ],
        }
        self.assertTrue(_has_evidence(finding))


class TestChainDowngradeAndDedupe(unittest.TestCase):
    """T1-T6, T8-T10: Chain downgrade + dedupe + gate switch separation."""

    def _run_aggregate(
        self,
        findings: list[dict[str, Any]],
        strict_high_risk_gate: bool = True,
        strict_evidence_gate: bool = True,
    ) -> dict[str, Any]:
        import unittest.mock as mock
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state: dict[str, Any] = {
            "findings": findings,
            "gating_missing_info": [],
            "runtime_options": {
                "strict_high_risk_gate": strict_high_risk_gate,
                "cross_bucket_dedup": True,
            },
            "warnings": [],
        }
        settings_mock = mock.MagicMock()
        settings_mock.strict_evidence_gate = strict_evidence_gate
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            result = aggregate_findings(state)
        return result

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
    def test_t1_issue_high_only_kb_chain_to_insufficient(self) -> None:
        f = self._make_finding("issue", "high", [self._kb_ev()])
        result = self._run_aggregate([f])
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 0)
        self.assertEqual(len(sections.get("needs_plan", [])), 0)
        # Should end up in insufficient
        warnings = result.get("warnings", [])
        gate_warnings = [w for w in warnings if w.get("type") == "evidence_gate_downgraded"]
        # Two downgrades: issue→needs_plan, then needs_plan→insufficient
        self.assertEqual(len(gate_warnings), 2)

    # T2: issue/medium missing KB + existing same dk needs_plan → dedupe merge
    def test_t2_issue_medium_no_kb_dedupe_merge(self) -> None:
        np = self._make_finding("needs_plan", "medium",
                                [self._case_ev()], dedupe_key="dk_shared")
        issue = self._make_finding("issue", "medium",
                                   [self._case_ev()], dedupe_key="dk_shared")
        result = self._run_aggregate([np, issue])
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 0)
        # needs_plan should have exactly 1 (merged, not duplicated)
        self.assertEqual(len(sections.get("needs_plan", [])), 1)

    # T3: issue/medium missing KB + no same dk → normal insertion
    def test_t3_issue_medium_no_kb_new_entry(self) -> None:
        issue = self._make_finding("issue", "medium",
                                   [self._case_ev()], dedupe_key="dk_unique")
        result = self._run_aggregate([issue])
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 0)
        self.assertEqual(len(sections.get("needs_plan", [])), 1)

    # T4: issue/high + case+KB dual source → no downgrade
    def test_t4_issue_high_dual_source_no_downgrade(self) -> None:
        f = self._make_finding("issue", "high", [self._case_ev(), self._kb_ev()])
        result = self._run_aggregate([f])
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 1)

    # T5: needs_plan + case evidence → no downgrade
    def test_t5_needs_plan_with_case_no_downgrade(self) -> None:
        f = self._make_finding("needs_plan", "medium", [self._case_ev()])
        result = self._run_aggregate([f])
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("needs_plan", [])), 1)

    # T6: issue/high missing case + existing same dk needs_plan → chain to insufficient, no merge
    def test_t6_issue_high_no_case_chain_no_merge(self) -> None:
        np = self._make_finding("needs_plan", "medium",
                                [self._case_ev()], dedupe_key="dk_t6")
        issue = self._make_finding("issue", "high",
                                   [self._kb_ev()], dedupe_key="dk_t6")
        result = self._run_aggregate([np, issue])
        sections = result.get("report_sections", {})
        # needs_plan keeps its original entry unchanged
        self.assertEqual(len(sections.get("needs_plan", [])), 1)
        # issue chain-downgraded to insufficient, not merged with needs_plan
        self.assertEqual(len(sections.get("issue", [])), 0)
        warnings = result.get("warnings", [])
        gate_warnings = [w for w in warnings if w.get("type") == "evidence_gate_downgraded"]
        self.assertEqual(len(gate_warnings), 2)  # issue→np, np→insufficient

    # T8a: strict_high_risk_gate=true, STRICT_EVIDENCE_GATE=false, issue/high missing case
    #   → high gate ON → issue→needs_plan, but needs_plan gate OFF → stays needs_plan
    def test_t8a_high_gate_on_env_gate_off(self) -> None:
        f = self._make_finding("issue", "high", [self._kb_ev()])
        result = self._run_aggregate([f], strict_high_risk_gate=True,
                                     strict_evidence_gate=False)
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 0)
        self.assertEqual(len(sections.get("needs_plan", [])), 1)  # stays needs_plan

    # T8b: strict_high_risk_gate=false, STRICT_EVIDENCE_GATE=true, issue/high missing case
    #   → high gate OFF → no downgrade
    def test_t8b_high_gate_off_env_gate_on(self) -> None:
        f = self._make_finding("issue", "high", [self._kb_ev()])
        result = self._run_aggregate([f], strict_high_risk_gate=False,
                                     strict_evidence_gate=True)
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 1)

    # T8c: both gates off, issue/high missing case → no downgrade
    def test_t8c_both_gates_off(self) -> None:
        f = self._make_finding("issue", "high", [self._kb_ev()])
        result = self._run_aggregate([f], strict_high_risk_gate=False,
                                     strict_evidence_gate=False)
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 1)

    # T9: strict_high_risk_gate=false, STRICT_EVIDENCE_GATE=true, issue/medium missing KB
    #   → medium gate ON → issue→needs_plan
    def test_t9_medium_gate_on_high_gate_off(self) -> None:
        f = self._make_finding("issue", "medium", [self._case_ev()])
        result = self._run_aggregate([f], strict_high_risk_gate=False,
                                     strict_evidence_gate=True)
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 0)
        self.assertEqual(len(sections.get("needs_plan", [])), 1)

    # T10: strict_high_risk_gate=true, STRICT_EVIDENCE_GATE=false, issue/medium missing KB
    #   → medium gate OFF → no downgrade
    def test_t10_medium_gate_off_high_gate_on(self) -> None:
        f = self._make_finding("issue", "medium", [self._case_ev()])
        result = self._run_aggregate([f], strict_high_risk_gate=True,
                                     strict_evidence_gate=False)
        sections = result.get("report_sections", {})
        self.assertEqual(len(sections.get("issue", [])), 1)


class TestDedupeMapRebuild(unittest.TestCase):
    """T11: needs_plan removed by 1d-a must not cause merge-into-void in 1d-b."""

    def _run_aggregate(self, findings, **kwargs):
        import unittest.mock as mock
        from app.graph.nodes.aggregate_findings import aggregate_findings
        state: dict[str, Any] = {
            "findings": findings,
            "gating_missing_info": [],
            "runtime_options": {
                "strict_high_risk_gate": kwargs.get("strict_high_risk_gate", True),
                "cross_bucket_dedup": True,
            },
            "warnings": [],
        }
        settings_mock = mock.MagicMock()
        settings_mock.strict_evidence_gate = kwargs.get("strict_evidence_gate", True)
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            return aggregate_findings(state)

    def test_t11_stale_dedupe_ref_does_not_lose_finding(self) -> None:
        """needs_plan(dk=X, no case) removed by 1d-a + issue(dk=X, has case) downgraded.

        Before fix: issue merges into stale ref → lost.
        After fix: dedupe map rebuilt → issue creates new needs_plan entry.
        """
        # needs_plan with only KB (no case) — will be removed by 1d-a
        np = {
            "finding_id": "np-stale",
            "finding_type": "needs_plan",
            "risk_level": "medium",
            "reasoning_path": "需核实",
            "recommendation": "建议",
            "evidence": [{"source_scope": "kb", "quote_text": "指南"}],
            "trigger_conditions": {
                "rule_id": "r1", "rule_type": "medication_review",
                "title": "测试", "dedupe_key": "dk_stale",
                "target_medications": ["阿司匹林"],
                "evidence_spans": [{"quote": "ev"}],
            },
        }
        # issue/medium with only case (no KB) — will be downgraded to needs_plan
        issue = {
            "finding_id": "iss-downgrade",
            "finding_type": "issue",
            "risk_level": "medium",
            "reasoning_path": "存在问题",
            "recommendation": "调整",
            "evidence": [{"source_scope": "case", "quote_text": "病历"}],
            "trigger_conditions": {
                "rule_id": "r1", "rule_type": "medication_review",
                "title": "测试", "dedupe_key": "dk_stale",
                "target_medications": ["阿司匹林"],
                "evidence_spans": [{"quote": "ev"}],
            },
        }
        result = self._run_aggregate([np, issue])
        sections = result.get("report_sections", {})
        # np was removed to insufficient (no case); issue downgraded to needs_plan
        # With dedupe rebuild, the downgraded issue should create a new entry
        self.assertEqual(len(sections.get("needs_plan", [])), 1,
                         "Downgraded issue must appear in needs_plan, not be lost")
        self.assertEqual(sections["needs_plan"][0]["finding_id"], "iss-downgrade")


class TestCitationConsistency(unittest.TestCase):
    """T12a/T12b: citation summary and mix must agree on cross-domain exclusion."""

    def test_t12a_summary_excludes_cross_domain(self) -> None:
        from app.services.review_service import _build_citation_summary
        evidence = [
            {"source_scope": "case", "quote_text": "病历证据", "doc_title": "病历"},
            {"source_scope": "kb", "quote_text": "跨域指南", "doc_title": "跨域文献",
             "_cross_domain": True},
            {"source_scope": "kb", "quote_text": "本域指南", "doc_title": "正确文献"},
        ]
        summaries = _build_citation_summary(evidence)
        combined = " ".join(summaries)
        self.assertNotIn("跨域", combined)
        self.assertIn("正确文献", combined)

    def test_t12b_summary_kb_count_leq_mix_kb_count(self) -> None:
        """Summary KB refs must not exceed mix KB count (consistency)."""
        from app.services.review_service import _build_citation_summary, _compute_citation_mix
        evidence = [
            {"source_scope": "case", "quote_text": "...", "doc_title": "病历"},
            {"source_scope": "kb", "quote_text": "valid", "doc_title": "指南A"},
            {"source_scope": "kb", "quote_text": "cross", "doc_title": "跨域B",
             "is_cross_domain": True},
        ]
        summaries = _build_citation_summary(evidence)
        mix = _compute_citation_mix([{"evidence": evidence}])
        # Count KB refs in summary (lines containing 指南/文献 or kb-sourced)
        summary_kb_count = sum(1 for s in summaries if "指南" in s)
        self.assertLessEqual(summary_kb_count, mix["skill_kb_citation_count"])


class TestHasEvidenceLinksUnified(unittest.TestCase):
    """T13: _has_evidence must reject cross-domain evidence_links via unified helper."""

    def test_t13_evidence_links_runtime_cross_domain_rejected(self) -> None:
        from app.graph.nodes.aggregate_findings import _has_evidence
        finding = {
            "evidence": [],
            "evidence_links": [
                {"source_scope": "kb", "quote_text": "...", "_cross_domain": True},
            ],
        }
        self.assertFalse(_has_evidence(finding))

    def test_t13b_evidence_links_db_cross_domain_rejected(self) -> None:
        from app.graph.nodes.aggregate_findings import _has_evidence
        finding = {
            "evidence": [],
            "evidence_links": [
                {"source_scope": "kb", "quote_text": "...", "is_cross_domain": True},
            ],
        }
        self.assertFalse(_has_evidence(finding))


if __name__ == "__main__":
    unittest.main()
