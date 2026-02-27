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


if __name__ == "__main__":
    unittest.main()
