from __future__ import annotations

import sys
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts import default_agent_kb_grounding_smoke as smoke  # noqa: E402


def _messages(payload: dict, assistant_text: str) -> list[dict]:
    return [
        {
            "seq": 1,
            "role": "assistant",
            "tool_name": "default_agent",
            "tool_result_json": payload,
            "content": "",
        },
        {
            "seq": 2,
            "role": "assistant",
            "tool_name": None,
            "tool_result_json": None,
            "content": assistant_text,
        },
    ]


def _payload(*, audit: dict | None, tool_error: bool = False) -> dict:
    steps = [{"step": 1, "tool": "search_skill_kb", "status": "error" if tool_error else "done"}]
    if audit:
        steps.append({"step": "kb_citation_audit", **audit})
    return {
        "_source": "default_agent_chat",
        "run_id": "run-1",
        "warnings": [],
        "trace": {"steps": steps},
    }


class TestDefaultAgentKbGroundingSmoke(unittest.TestCase):
    def _receipt(
        self,
        scenario: smoke.SmokeScenario,
        payload: dict,
        assistant_text: str,
        *,
        llm_audits: list[dict] | None = None,
    ) -> dict:
        effective_llm_audits = llm_audits if llm_audits is not None else (
            [
                {"task_name": "general_task"},
                {"task_name": "document_rag_answerability_v2"},
            ]
            if scenario.contract_version == "v2"
            else []
        )
        with patch.object(smoke, "_load_messages", return_value=_messages(payload, assistant_text)), patch.object(
            smoke, "_load_effective_doc_ids", return_value=["doc-1"]
        ), patch.object(
            smoke, "_load_llm_audits", return_value=effective_llm_audits
        ):
            return smoke.build_receipt(object(), session_id="s1", scenario=scenario)

    def test_hit_requires_search_and_citations_subset_of_returned(self) -> None:
        scenario = smoke.SmokeScenario(
            scenario_id="hit",
            prompt="p",
            expected_source_state="hit",
            require_search=True,
            require_citations_subset=True,
        )
        receipt = self._receipt(
            scenario,
            _payload(
                audit={
                    "returned": [{"doc_title": "PPI指南", "page_no": 3}],
                    "cited": [{"doc_title": "PPI指南", "page_no": 3}],
                    "verified": [{"doc_title": "PPI指南", "page_no": 3}],
                    "stripped": [],
                    "search_count": 1,
                    "empty_count": 0,
                    "error_count": 0,
                    "ok": True,
                }
            ),
            "结论。\n依据：《PPI指南》第 3 页",
        )

        self.assertTrue(receipt["passed"])
        self.assertTrue(receipt["citations_subset_ok"])
        self.assertEqual(receipt["source_state"], "hit")
        self.assertEqual(receipt["manual_relevance_review"][0]["relevance"], "")

    def test_llm_audit_timestamp_is_json_serializable(self) -> None:
        created_at = datetime(2026, 7, 24, tzinfo=timezone.utc)
        with patch.object(
            smoke,
            "fetch_all",
            return_value=[{"task_name": "document_rag_answerability_v2", "created_at": created_at}],
        ):
            rows = smoke._load_llm_audits(object(), "run-1")

        self.assertEqual(rows[0]["created_at"], created_at.isoformat())

    def test_execution_user_defaults_to_active_admin(self) -> None:
        with patch.object(smoke, "get_conn") as get_conn, patch.object(
            smoke,
            "fetch_all",
            return_value=[{"user_id": "admin-id"}],
        ):
            get_conn.return_value.__enter__.return_value = object()
            self.assertEqual(smoke._resolve_execution_user_id(None), "admin-id")

    def test_explicit_execution_user_is_not_rewritten(self) -> None:
        with patch.object(smoke, "get_conn") as get_conn:
            self.assertEqual(
                smoke._resolve_execution_user_id("explicit-user"),
                "explicit-user",
            )
        get_conn.assert_not_called()

    def test_fake_citation_takes_precedence_over_returned_hits(self) -> None:
        scenario = smoke.SmokeScenario(
            scenario_id="fake",
            prompt="p",
            expected_source_state="fake_citation",
            require_search=True,
        )
        receipt = self._receipt(
            scenario,
            _payload(
                audit={
                    "returned": [{"doc_title": "PPI指南", "page_no": 3}],
                    "cited": [{"doc_title": "不存在指南", "page_no": 9}],
                    "verified": [],
                    "stripped": [{"doc_title": "不存在指南", "page_no": 9}],
                    "search_count": 1,
                    "empty_count": 0,
                    "error_count": 0,
                    "ok": False,
                }
            ),
            f"{smoke.FAKE_NOTICE}\n\n结论。",
        )

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "fake_citation")
        self.assertTrue(receipt["banner_checks"]["fake_notice"])

    def test_miss_requires_miss_banner(self) -> None:
        scenario = smoke.SmokeScenario("miss", "p", "miss", require_search=True)
        receipt = self._receipt(
            scenario,
            _payload(audit={"returned": [], "cited": [], "verified": [], "stripped": [], "search_count": 1, "empty_count": 1, "error_count": 0, "ok": True}),
            smoke.MISS_BANNER,
        )

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "miss")

    def test_error_requires_error_banner_and_not_miss_banner(self) -> None:
        scenario = smoke.SmokeScenario("error", "p", "error", require_search=True)
        receipt = self._receipt(
            scenario,
            _payload(audit={"returned": [], "cited": [], "verified": [], "stripped": [], "search_count": 1, "empty_count": 0, "error_count": 1, "ok": True}, tool_error=True),
            smoke.ERROR_BANNER,
        )

        self.assertTrue(receipt["passed"])
        self.assertTrue(receipt["banner_checks"]["error"])
        self.assertFalse(receipt["banner_checks"]["miss"])

    def test_absent_requires_no_search_and_absent_text(self) -> None:
        scenario = smoke.SmokeScenario("absent", "p", "absent", require_search=False)
        payload = {"_source": "default_agent_chat", "run_id": "run-1", "warnings": [], "trace": {"steps": []}}
        receipt = self._receipt(scenario, payload, f"（{smoke.ABSENT_TEXT}）")

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "absent")
        self.assertEqual(receipt["tool_calls"], [])

    def test_absent_takes_precedence_over_generic_miss_banner_when_search_hidden(self) -> None:
        scenario = smoke.SmokeScenario("absent", "p", "absent", require_search=False)
        payload = {"_source": "default_agent_chat", "run_id": "run-1", "warnings": [], "trace": {"steps": []}}
        receipt = self._receipt(
            scenario,
            payload,
            f"{smoke.ABSENT_TEXT}\n{smoke.MISS_BANNER}",
        )

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "absent")
        self.assertTrue(receipt["banner_checks"]["miss"])
        self.assertTrue(receipt["banner_checks"]["absent"])

    def test_list_scenarios_contains_no_relevance_gate(self) -> None:
        self.assertGreaterEqual(len(smoke.SCENARIOS), 8)
        for scenario in smoke.SCENARIOS:
            self.assertNotIn("relevance", scenario.__dict__)

    def test_v2_source_check_rejects_both_missing_source_chunk(self) -> None:
        exact_quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        citation = {
            "candidate_id": "c-1",
            "exact_quote": exact_quote,
            "evidence_token_id": "evtk_123",
            "quote_hash": smoke.quote_hash(exact_quote),
            "doc_title": "PPI指南.pdf",
            "page_no": 7,
        }
        ledger_tokens = {
            "evtk_123": {
                "evidence_token_id": "evtk_123",
                "doc_title": "PPI指南.pdf",
                "page_no": 7,
                "quote_hash": smoke.quote_hash(exact_quote),
            }
        }

        check = smoke._exact_token_source_check(citation, ledger_tokens)

        self.assertFalse(check["source_fields_present"])
        self.assertFalse(check["ledger_source_matches"])

    def test_v2_receipt_verifies_terminal_exact_quote_token_and_legacy_bypass(self) -> None:
        exact_quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        scenario = smoke.SmokeScenario(
            "v2-hit",
            "p",
            "hit",
            require_search=True,
            expected_answerability="direct",
            contract_version="v2",
        )
        payload = {
            "_source": "default_agent_chat",
            "run_id": "run-v2",
            "output": f"- {exact_quote}",
            "warnings": [],
            "trace": {
                "total_duration_ms": 12000,
                "evidence_tokens": {
                    "status": "host_validated",
                    "minted_token_count": 1,
                    "tokens": [{
                        "evidence_token_id": "evtk_123",
                        "tool_name": "search_skill_kb",
                        "result_index": 0,
                        "doc_title": "PPI指南.pdf",
                        "page_no": 7,
                        "source_chunk_id": "chunk-7",
                        "quote_hash": smoke.quote_hash(exact_quote),
                    }],
                },
                "steps": [
                    {"step": 1, "tool": "search_skill_kb", "status": "done"},
                    {
                        "step": "default_agent_kb_grounding_v2_finalize",
                        "contract_version": "default_agent_kb_decision_v2",
                        "decision_status": "ok",
                        "answerability": "direct",
                        "resolved_claims": [{
                            "question_unit_id": "q1",
                            "text": exact_quote,
                            "citations": [{
                                "candidate_id": "c-1",
                                "exact_quote": exact_quote,
                                "evidence_token_id": "evtk_123",
                                "quote_hash": smoke.quote_hash(exact_quote),
                                "doc_title": "PPI指南.pdf",
                                "page_no": 7,
                                "source_chunk_id": "chunk-7",
                            }],
                        }],
                        "unresolved_claims": [],
                        "checked_candidate_ids": ["c-1"],
                        "fast_checked_candidate_ids": ["c-1"],
                        "deep_checked_candidate_ids": [],
                        "retrieval_meta": {
                            "adapter_timings_ms": {
                                "query_embedding": 800,
                                "approved_knowledge": 100,
                                "ordinary_kb": 200,
                                "document_source": 50,
                            }
                        },
                        "timings_ms": {
                            "hybrid_retrieval_total": 1150,
                            "fast_answerability": 9000,
                            "rerank": 0,
                            "deep_answerability": 0,
                            "host_validation_and_render": 1,
                            "tool_total": 10151,
                        },
                        "audit": {
                            "model_name": "qwen3.6-27b",
                            "model_id": "model-qwen",
                            "validation_status": "valid",
                            "fallback_used": False,
                        },
                    },
                ],
                "terminal_result": {
                    "terminal": True,
                    "terminal_reason": "default_agent_kb_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                },
            },
        }
        receipt = self._receipt(scenario, payload, f"- {exact_quote}")

        self.assertTrue(receipt["passed"])
        self.assertTrue(receipt["legacy_postprocessing_bypassed"])
        self.assertTrue(receipt["exact_token_checks"][0]["quote_hash_matches"])
        self.assertTrue(receipt["exact_token_checks"][0]["ledger_token_found"])
        self.assertTrue(receipt["exact_token_checks"][0]["source_fields_present"])
        self.assertTrue(receipt["exact_token_checks"][0]["ledger_source_matches"])
        self.assertEqual(receipt["llm_call_count"], 2)
        self.assertEqual(receipt["answerability"], "direct")
        self.assertEqual(smoke._v2_hit_performance_failures(receipt), [])

        missing_chunk_payload = deepcopy(payload)
        del missing_chunk_payload["trace"]["evidence_tokens"]["tokens"][0][
            "source_chunk_id"
        ]
        del missing_chunk_payload["trace"]["steps"][1]["resolved_claims"][0][
            "citations"
        ][0]["source_chunk_id"]
        missing_chunk_receipt = self._receipt(
            scenario,
            missing_chunk_payload,
            f"- {exact_quote}",
        )
        self.assertFalse(
            missing_chunk_receipt["exact_token_checks"][0][
                "source_fields_present"
            ]
        )
        self.assertFalse(
            missing_chunk_receipt["exact_token_checks"][0][
                "ledger_source_matches"
            ]
        )
        self.assertIn(
            "exact_quote_token_chain_invalid",
            missing_chunk_receipt["failures"],
        )
        self.assertFalse(missing_chunk_receipt["passed"])

        one_llm_receipt = self._receipt(
            scenario,
            payload,
            f"- {exact_quote}",
            llm_audits=[{"task_name": "general_task"}],
        )
        self.assertIn(
            "v2_direct_llm_call_sequence_not_exact",
            one_llm_receipt["failures"],
        )

        payload["trace"].pop("evidence_tokens")
        missing_ledger_receipt = self._receipt(
            scenario,
            payload,
            f"- {exact_quote}",
        )
        self.assertIn(
            "evidence_token_ledger_trace_missing",
            missing_ledger_receipt["failures"],
        )

    def test_v2_miss_does_not_require_legacy_miss_banner(self) -> None:
        scenario = smoke.SmokeScenario(
            "v2-miss",
            "p",
            "miss",
            require_search=True,
            expected_answerability="none",
            contract_version="v2",
        )
        payload = {
            "_source": "default_agent_chat",
            "run_id": "run-v2-miss",
            "output": "当前可读正式 KB/文档上下文未找到直接证据。",
            "warnings": [],
            "trace": {
                "evidence_tokens": {
                    "status": "host_validated",
                    "minted_token_count": 0,
                    "tokens": [],
                },
                "steps": [
                    {"step": 1, "tool": "search_skill_kb", "status": "done"},
                    {
                        "step": "default_agent_kb_grounding_v2_finalize",
                        "contract_version": "default_agent_kb_decision_v2",
                        "decision_status": "ok",
                        "answerability": "none",
                        "resolved_claims": [],
                        "unresolved_claims": [{
                            "question_unit_id": "q1",
                            "text": "missing",
                            "reason": "not_found",
                        }],
                        "checked_candidate_ids": ["c-1"],
                        "fast_checked_candidate_ids": ["c-1"],
                        "deep_checked_candidate_ids": ["c-1"],
                        "audit": {
                            "model_name": "qwen3.6-27b",
                            "model_id": "model-qwen",
                            "validation_status": "valid",
                            "fallback_used": False,
                        },
                    },
                ],
                "terminal_result": {
                    "terminal": True,
                    "terminal_reason": "default_agent_kb_v2",
                    "decision_status": "ok",
                    "answerability": "none",
                },
            },
        }

        receipt = self._receipt(scenario, payload, payload["output"])

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "miss")
        self.assertFalse(receipt["banner_checks"]["miss"])

    def test_v2_hit_performance_gate_requires_ten_receipts(self) -> None:
        scenario = smoke.SmokeScenario(
            "v2-hit",
            "p",
            "hit",
            contract_version="v2",
        )

        one = smoke._performance_gate(scenario, [{}])
        ten = smoke._performance_gate(scenario, [{} for _ in range(10)])

        self.assertTrue(one["enforced"])
        self.assertFalse(one["sample_count_met"])
        self.assertEqual(one["sample_count_required"], 10)
        self.assertTrue(ten["sample_count_met"])


if __name__ == "__main__":
    unittest.main()
