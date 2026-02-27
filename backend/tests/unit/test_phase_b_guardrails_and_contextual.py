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


class TestContextualEnrichmentSafeMode(unittest.TestCase):
    @patch("app.retrieval.contextual_enrichment.get_settings")
    def test_contextual_enrichment_disabled_passthrough(self, mock_get_settings) -> None:
        from app.retrieval.contextual_enrichment import enrich_chunks_with_context, generate_document_summary

        mock_get_settings.return_value = SimpleNamespace(contextual_enrichment_enabled=False)

        chunks = [{"text": "片段A", "page_no": 1}]
        out = enrich_chunks_with_context(chunks, full_document_title="卒中指南")

        self.assertEqual(out[0].get("context_prefix"), "")
        self.assertEqual(out[0].get("enriched_text"), "片段A")
        self.assertEqual(generate_document_summary("长文本内容"), "")

    @patch("app.retrieval.contextual_enrichment.get_settings")
    def test_contextual_enrichment_enabled_lightweight_prefix(self, mock_get_settings) -> None:
        from app.retrieval.contextual_enrichment import enrich_chunks_with_context, generate_document_summary

        mock_get_settings.return_value = SimpleNamespace(contextual_enrichment_enabled=True)

        chunks = [{"text": "片段B", "page_no": 2}]
        out = enrich_chunks_with_context(
            chunks,
            full_document_title="脑卒中诊疗规范",
            full_document_summary="本文讨论急性期抗栓、降脂与出血风险平衡。",
        )

        self.assertTrue(str(out[0].get("context_prefix") or "").startswith("本段来自《脑卒中诊疗规范》"))
        self.assertIn("片段B", str(out[0].get("enriched_text") or ""))

        summary = generate_document_summary("A" * 500)
        self.assertTrue(len(summary) <= 160)


if __name__ == "__main__":
    unittest.main()
