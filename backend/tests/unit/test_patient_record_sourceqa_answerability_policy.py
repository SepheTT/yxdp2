"""Characterize upstream policy before choosing the patient-record policy.

No patient-record implementation is claimed by these tests.
"""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import document_dual_layer_rag_service as rag
from app.services.llm_registry_service import ProviderNotConfigured


class UpstreamAnswerabilityPolicyTests(unittest.TestCase):
    def run_policy(self, runtime_mode, prose_mode="legacy"):
        context = {}
        with patch.object(rag, "get_settings", return_value=SimpleNamespace(
            document_rag_prose_response_mode=prose_mode,
            document_rag_answerability_runtime_mode=runtime_mode,
        )), patch.object(rag, "resolve_qualified_answerability_profile",
            side_effect=ProviderNotConfigured(
                "document_rag_answerability_profile_unqualified")) as qualify, \
            patch.object(rag, "retrieve_dual_layer_candidates", return_value=([], {})) as retrieve, \
            patch.object(rag, "_assess_answerability_legacy", return_value=({
                "answerability": "none", "selected_candidate_ids": [], "resolved_claims": [],
                "unresolved_claims": [], "question_targets": [],
                "retrieval_focus_terms": [],
                "answer_text": "", "clarifying_question": "", "missing_information": "",
            }, {})) as legacy, \
            patch.object(rag, "open_answerability_runtime_session") as open_runtime:
            result = rag.run_dual_layer_rag(
                object(), question="测试", scope={},
                answerability_runtime_context=context,
            )
        open_runtime.assert_not_called()
        return result, context, qualify, retrieve, legacy

    def test_enforce_unqualified_fails_before_retrieval_or_generation(self):
        result, context, qualify, retrieve, legacy = self.run_policy("enforce")
        qualify.assert_called_once()
        retrieve.assert_not_called()
        legacy.assert_not_called()
        self.assertEqual(result["answer_status"], "generation_error")
        self.assertEqual(result["decision_status"], "model_error")
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(context["profile_status"], "unavailable")
        self.assertEqual(context["fallback_reason"], "qualified_profile_unavailable")

    def test_qualified_fallback_calls_legacy_without_claiming_qualification(self):
        _, context, qualify, retrieve, legacy = self.run_policy("qualified_fallback")
        qualify.assert_called_once()
        retrieve.assert_called_once()
        legacy.assert_called_once()
        self.assertEqual(context["profile_status"], "unavailable")
        self.assertEqual(context["fallback_reason"], "qualified_profile_unavailable")

    def test_legacy_does_not_check_qualification(self):
        _, _, qualify, retrieve, legacy = self.run_policy("legacy")
        qualify.assert_not_called()
        retrieve.assert_called_once()
        legacy.assert_called_once()

    def test_evidence_only_bypasses_both_qualification_and_answerability(self):
        result, context, qualify, retrieve, legacy = self.run_policy("enforce", "evidence_only")
        qualify.assert_not_called()
        retrieve.assert_called_once()
        legacy.assert_not_called()
        self.assertEqual(result["answer_status"], "evidence_review_required")
        self.assertEqual(context["profile_status"], "not_attempted_evidence_only")
