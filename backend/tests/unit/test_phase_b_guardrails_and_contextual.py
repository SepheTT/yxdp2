from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestGuardrailsToggle(unittest.TestCase):
    @patch("app.graph.nodes.assess_findings_with_llm.get_settings")
    def test_guardrails_enabled_applies_annotations(self, mock_get_settings) -> None:
        from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm

        mock_get_settings.return_value = SimpleNamespace(guardrails_enabled=True)

        state = {
            "runtime_options": {},
            "patient_facts": {},
            "findings": [
                {
                    "finding_id": "f-guard-1",
                    "finding_type": "reasonable",
                    "risk_level": "medium",
                    "reasoning_path": "结合病历信息给出建议。",
                    "recommendation": "建议立即停药并长期禁用。",
                    "evidence": [],
                }
            ],
            "warnings": [],
        }

        out = assess_findings_with_llm(state)
        finding = (out.get("findings") or [{}])[0]

        self.assertEqual(str(finding.get("risk_level") or "").lower(), "high")
        self.assertTrue(bool(finding.get("_guardrail_warnings")))
        self.assertTrue(
            any(item.get("type") == "guardrails_applied" for item in (out.get("warnings") or []))
        )

    @patch("app.graph.nodes.assess_findings_with_llm.get_settings")
    def test_runtime_override_can_disable_guardrails(self, mock_get_settings) -> None:
        from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm

        mock_get_settings.return_value = SimpleNamespace(guardrails_enabled=True)

        state = {
            "runtime_options": {"enable_guardrails": False},
            "patient_facts": {},
            "findings": [
                {
                    "finding_id": "f-guard-2",
                    "finding_type": "reasonable",
                    "risk_level": "medium",
                    "reasoning_path": "结合病历信息给出建议。",
                    "recommendation": "建议立即停药并长期禁用。",
                    "evidence": [],
                }
            ],
            "warnings": [],
        }

        out = assess_findings_with_llm(state)
        finding = (out.get("findings") or [{}])[0]

        self.assertEqual(str(finding.get("risk_level") or "").lower(), "medium")
        self.assertFalse(bool(finding.get("_guardrail_warnings")))
        self.assertFalse(
            any(item.get("type") == "guardrails_applied" for item in (out.get("warnings") or []))
        )


class TestGuardrailsRiskVariableBug(unittest.TestCase):
    """Regression: dangerous language upgrades risk_level to high,
    then confidence threshold should use the UPDATED risk_level."""

    def test_dangerous_language_low_confidence_triggers_insufficient(self) -> None:
        from app.llm.guardrails import _check_finding

        finding = {
            "finding_id": "f-risk-bug",
            "finding_type": "issue",
            "risk_level": "medium",  # NOT high initially
            "reasoning_path": "正常推理。",
            "recommendation": "建议立即停药。",  # triggers dangerous pattern → risk=high
            "confidence_score": 0.3,  # below 0.6 threshold
        }

        warnings = _check_finding(finding)

        # Step 2 should have upgraded risk to high
        self.assertEqual(finding["risk_level"], "high")
        # Step 3 should then fire (high risk + low confidence) → insufficient
        self.assertEqual(finding["finding_type"], "insufficient")
        self.assertTrue(any("高风险但置信度低" in w for w in warnings))

    def test_original_high_risk_low_confidence_still_works(self) -> None:
        from app.llm.guardrails import _check_finding

        finding = {
            "finding_id": "f-risk-orig",
            "finding_type": "issue",
            "risk_level": "high",  # already high
            "reasoning_path": "正常推理。",
            "recommendation": "继续用药观察。",
            "confidence_score": 0.4,
        }

        warnings = _check_finding(finding)

        self.assertEqual(finding["finding_type"], "insufficient")
        self.assertTrue(any("高风险但置信度低" in w for w in warnings))


class TestRerankerFailureSentinel(unittest.TestCase):
    """Regression: reranker load failure should set sentinel,
    subsequent calls must NOT retry loading."""

    def setUp(self) -> None:
        import app.retrieval.reranker as mod
        self._mod = mod
        self._orig_reranker = mod._reranker
        self._orig_failed = mod._reranker_load_failed
        self._orig_last_error = mod._reranker_last_error
        mod._reranker = None
        mod._reranker_load_failed = False
        mod._reranker_last_error = ""

    def tearDown(self) -> None:
        self._mod._reranker = self._orig_reranker
        self._mod._reranker_load_failed = self._orig_failed
        self._mod._reranker_last_error = self._orig_last_error

    @patch("app.retrieval.reranker.get_settings")
    def test_sentinel_set_after_first_failure(self, mock_settings) -> None:
        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="test-model",
        )
        # Mock FlagEmbedding import to raise deterministic error
        import builtins
        real_import = builtins.__import__
        def _mock_import(name, *args, **kwargs):
            if name == "FlagEmbedding":
                raise ImportError("mock: FlagEmbedding not available")
            return real_import(name, *args, **kwargs)
        with patch("builtins.__import__", side_effect=_mock_import):
            result = self._mod._get_reranker()
        self.assertIsNone(result)
        self.assertTrue(self._mod._reranker_load_failed)

    @patch("app.retrieval.reranker.get_settings")
    def test_sentinel_prevents_retry(self, mock_settings) -> None:
        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="test-model",
        )
        # Mock FlagEmbedding import to raise deterministic error
        import builtins
        real_import = builtins.__import__
        def _mock_import(name, *args, **kwargs):
            if name == "FlagEmbedding":
                raise ImportError("mock: FlagEmbedding not available")
            return real_import(name, *args, **kwargs)
        with patch("builtins.__import__", side_effect=_mock_import):
            self._mod._get_reranker()
        self.assertTrue(self._mod._reranker_load_failed)

        # Second call still reads remote/local policy, but must not retry the failed local import.
        mock_settings.reset_mock()
        with patch("builtins.__import__", side_effect=lambda name, *a, **kw: (_ for _ in ()).throw(AssertionError("local model retry")) if name == "FlagEmbedding" else real_import(name, *a, **kw)):
            result = self._mod._get_reranker()
        self.assertIsNone(result)
        mock_settings.assert_called_once()


class TestToVerifyMappingConsistency(unittest.TestCase):
    """Regression: to_verify must map to insufficient everywhere."""

    def test_generate_report_canonical_maps_to_insufficient(self) -> None:
        from app.graph.nodes.generate_report import _FINDING_TYPE_CANONICAL
        self.assertEqual(_FINDING_TYPE_CANONICAL["to_verify"], "insufficient")

    def test_review_service_canonical_maps_to_insufficient(self) -> None:
        import json
        from app.services.review_service import _build_doctor_report

        finding = {
            "finding_id": "f-tv-1",
            "finding_type": "to_verify",
            "risk_level": "medium",
            "reasoning_path": "测试推理。",
            "recommendation": "测试建议内容。",
            "evidence": [],
            "trigger_conditions": {"dedupe_key": "dk1", "rule_id": "r1"},
        }
        detail = {
            "run_id": "test-run",
            "case_id": "test-case",
            "status": "completed",
            "review_types": ["stroke"],
            "aggregated_findings_json": json.dumps([finding]),
            "report": {"final_outcome": "normal", "overall_summary": "测试", "overall_risk_level": "low"},
        }
        report = _build_doctor_report(detail)
        items = report.get("items", [])
        self.assertTrue(len(items) > 0)
        self.assertEqual(items[0]["finding_type"], "insufficient")

    def test_guardrails_downgrades_to_insufficient_not_to_verify(self) -> None:
        from app.llm.guardrails import _check_finding
        # Scope check triggers downgrade
        finding = {
            "finding_id": "f-tv-2",
            "finding_type": "issue",
            "risk_level": "low",
            "reasoning_path": "建议手术方案调整。",
            "recommendation": "正常用药。",
            "confidence_score": 0.9,
        }
        _check_finding(finding)
        self.assertEqual(finding["finding_type"], "insufficient")


if __name__ == "__main__":
    unittest.main()
