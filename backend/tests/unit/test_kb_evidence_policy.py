from unittest import TestCase

from app.services.tool_runtime.kb_evidence_policy import (
    DOSAGE_EVIDENCE_NOT_FOUND_TEXT,
    DOSAGE_RETRIEVAL_FAILED_TEXT,
    enforce_dosage_evidence_policy,
)


class KbEvidencePolicyTests(TestCase):
    def test_timeout_replaces_model_authored_dosage(self) -> None:
        result = enforce_dosage_evidence_policy(
            "建议一次口服60 mg。",
            [{
                "query": "玛巴洛沙韦 儿童 用法用量",
                "status": "error",
                "retrieval_status": "failed",
                "error_code": "retrieval_deadline_exceeded",
            }],
        )
        self.assertEqual(result, DOSAGE_RETRIEVAL_FAILED_TEXT)
        self.assertNotIn("60 mg", result)

    def test_untyped_retrieval_error_also_blocks_model_authored_dosage(self) -> None:
        result = enforce_dosage_evidence_policy(
            "建议一次口服40 mg。",
            [{
                "query": "玛巴洛沙韦 剂量",
                "status": "error",
                "error": "search_error",
            }],
        )
        self.assertEqual(result, DOSAGE_RETRIEVAL_FAILED_TEXT)
        self.assertNotIn("40 mg", result)

    def test_complete_empty_replaces_model_authored_dosage(self) -> None:
        result = enforce_dosage_evidence_policy(
            "建议2 mg/kg。",
            [{
                "query": "玛巴洛沙韦 剂量",
                "status": "empty",
                "retrieval_status": "complete",
                "total": 0,
            }],
        )
        self.assertEqual(result, DOSAGE_EVIDENCE_NOT_FOUND_TEXT)

    def test_successful_evidence_or_historical_event_preserves_output(self) -> None:
        output = "依据指南回答。"
        self.assertEqual(
            enforce_dosage_evidence_policy(output, [{
                "query": "玛巴洛沙韦 剂量",
                "status": "success",
                "retrieval_status": "degraded",
                "results": [{"doc_title": "指南", "page_no": 8}],
            }]),
            output,
        )
        self.assertEqual(
            enforce_dosage_evidence_policy(output, [{
                "query": "玛巴洛沙韦 剂量", "status": "empty", "total": 0,
            }]),
            output,
        )

    def test_new_audit_sufficiency_bit_distinguishes_relevant_and_irrelevant_results(self) -> None:
        output = "建议一次口服40 mg。"
        self.assertEqual(
            enforce_dosage_evidence_policy(output, [{
                "query": "玛巴洛沙韦儿童剂量",
                "status": "success",
                "retrieval_status": "degraded",
                "results": [{"doc_title": "儿童流感指南", "page_no": 8}],
                "dosage_evidence_sufficient": True,
            }]),
            output,
        )
        blocked = enforce_dosage_evidence_policy(output, [{
            "query": "玛巴洛沙韦儿童剂量",
            "status": "success",
            "retrieval_status": "complete",
            "results": [{"doc_title": "网络安全规范", "page_no": 1}],
            "dosage_evidence_sufficient": False,
        }])
        self.assertEqual(blocked, DOSAGE_EVIDENCE_NOT_FOUND_TEXT)
        self.assertNotIn("40 mg", blocked)

    def test_non_dosage_query_is_out_of_scope(self) -> None:
        output = "模型回答。"
        self.assertEqual(
            enforce_dosage_evidence_policy(output, [{
                "query": "流感预防原则",
                "status": "error",
                "retrieval_status": "failed",
            }]),
            output,
        )
