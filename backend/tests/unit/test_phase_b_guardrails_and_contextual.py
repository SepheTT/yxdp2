from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))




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
