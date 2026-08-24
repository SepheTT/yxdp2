from __future__ import annotations

import copy
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.services.document_dual_layer_rag_service import (
    DocumentRagAnswerabilityResult,
    assess_answerability,
)
from app.services.document_rag_answerability_runtime import (
    AnswerabilityRuntimeProfile,
    AnswerabilityRuntimeSession,
    DocumentRagAnswerabilityUnavailable,
    build_answerability_snapshot,
    latest_passing_answerability_qualification_row,
    resolve_qualified_answerability_profile,
)


def _profile(transport: str = "native_json_schema") -> AnswerabilityRuntimeProfile:
    return AnswerabilityRuntimeProfile.model_validate(
        {
            "profile_version": "document_rag_answerability_profile/v1",
            "structured_transport": transport,
            "thinking_mode": "disabled",
            "thinking_transports": [
                "top_level_enable_thinking",
                "chat_template_kwargs",
            ],
            "total_budget_seconds": 30,
            "max_attempts": 2,
            "max_tokens": 512,
            "temperature": 0,
            "top_p": 1,
            "seed": 0,
        }
    )


def _resolved() -> SimpleNamespace:
    return SimpleNamespace(
        provider_id="provider-1",
        provider_name="provider",
        provider_type="openai_compatible",
        api_base="https://model.example/v1",
        api_key="secret",
        api_base_fingerprint="fingerprint",
        model_id="model-1",
        model_alias="answerability",
        model_name="arbitrary-model-name",
        capability="chat",
        task_name="document_rag_answerability",
        config_version=7,
    )


def _raw_none() -> dict:
    return {
        "question_targets": [],
        "retrieval_focus_terms": [],
        "disposition_hint": "none",
        "clarifying_question": "",
        "resolved_claims": [],
        "unresolved_claims": [],
    }


def _response(raw: dict | None = None) -> dict:
    return {
        "model": "actual/model",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": json.dumps(raw or _raw_none())},
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    }


def _raw_support(
    *,
    question_target: str = "正文",
    candidate_id: str = "candidate-1",
    exact_quote: str = "正文内容。",
    evidence_subject: str = "正文",
    target_relation: str = "same_target",
    extra_supports: list[dict] | None = None,
) -> dict:
    supports = [
        {
            "candidate_id": candidate_id,
            "exact_quote": exact_quote,
            "evidence_subject": evidence_subject,
            "target_relation": target_relation,
        }
    ]
    supports.extend(extra_supports or [])
    return {
        "question_targets": [question_target],
        "retrieval_focus_terms": [],
        "disposition_hint": "none",
        "clarifying_question": "",
        "resolved_claims": [
            {
                "text": "结论",
                "question_span": question_target,
                "target_text": question_target,
                "supports": supports,
            }
        ],
        "unresolved_claims": [],
    }


def _snapshot() -> dict:
    return build_answerability_snapshot(
        question="正文说明了什么？",
        candidates=[
            {
                "candidate_id": "candidate-1",
                "evidence_tier": "source_document",
                "text": "正文内容。",
            }
        ],
    )


class DocumentRagAnswerabilityRuntimeTests(unittest.TestCase):
    def _session(self, transport: str = "native_json_schema") -> AnswerabilityRuntimeSession:
        return AnswerabilityRuntimeSession(
            resolved=_resolved(),
            profile=_profile(transport),
            output_model=DocumentRagAnswerabilityResult,
            deadline_monotonic=time.monotonic() + 30,
        )

    def test_native_schema_transport_and_thinking_are_profile_driven(self) -> None:
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            return_value=_response(),
        ) as post:
            raw, meta = self._session().call_snapshot(_snapshot(), stage="initial")

        self.assertEqual(raw["disposition_hint"], "none")
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["max_attempts"], 1)
        self.assertFalse(kwargs["apply_request_options"])
        self.assertEqual(kwargs["response_format"]["type"], "json_schema")
        self.assertNotIn("tools", kwargs["extra_payload"])
        self.assertFalse(kwargs["extra_payload"]["preserve_thinking"])
        self.assertFalse(kwargs["extra_payload"]["enable_thinking"])
        self.assertFalse(
            kwargs["extra_payload"]["chat_template_kwargs"]["enable_thinking"]
        )
        self.assertEqual(meta["answerability_transport"], "native_json_schema")
        self.assertEqual(meta["answerability_call_count"], 1)
        target = post.call_args.args[0]
        self.assertEqual(target.source_context["source_kind"], "unknown")
        self.assertNotIn("正文说明了什么", target.source_context["source_id"])
        self.assertIn("answerability_budget_exhausted", meta)
        self.assertLess(kwargs["timeout"], 30)

    def test_function_transport_is_selected_without_model_name_branching(self) -> None:
        function_response = _response()
        function_response["choices"][0]["message"] = {
            "content": None,
            "tool_calls": [
                {
                    "function": {
                        "name": "submit_structured_result",
                        "arguments": json.dumps(_raw_none()),
                    }
                }
            ],
        }
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            return_value=function_response,
        ) as post:
            self._session("function_tool").call_snapshot(_snapshot(), stage="initial")

        kwargs = post.call_args.kwargs
        self.assertIsNone(kwargs["response_format"])
        self.assertEqual(
            kwargs["extra_payload"]["tool_choice"]["function"]["name"],
            "submit_structured_result",
        )

    def test_interface_retry_replays_identical_snapshot_once(self) -> None:
        calls: list[dict] = []

        def post(_target, **kwargs):
            calls.append(copy.deepcopy(kwargs))
            if len(calls) == 1:
                raise httpx.ReadTimeout("slow")
            return _response()

        session = self._session()
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            side_effect=post,
        ):
            _raw, meta = session.call_snapshot(_snapshot(), stage="initial")

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["messages"], calls[1]["messages"])
        self.assertEqual(calls[0]["response_format"], calls[1]["response_format"])
        self.assertEqual(calls[0]["extra_payload"], calls[1]["extra_payload"])
        self.assertEqual(meta["structured_retry_count"], 1)
        self.assertEqual(meta["answerability_call_count"], 2)

    def test_schema_failure_is_not_retried(self) -> None:
        invalid = _response()
        invalid["choices"][0]["message"]["content"] = "{"
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            return_value=invalid,
        ) as post, self.assertRaises(DocumentRagAnswerabilityUnavailable) as raised:
            self._session().call_snapshot(_snapshot(), stage="initial")

        self.assertEqual(post.call_count, 1)
        self.assertEqual(raised.exception.telemetry["failure_kind"], "schema")
        self.assertEqual(
            raised.exception.telemetry["answerability_attempts"][0][
                "response_content_state"
            ],
            "present",
        )

    def test_host_validation_failure_does_not_retry(self) -> None:
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            return_value=_response(_raw_support(candidate_id="unknown")),
        ) as post, self.assertRaises(DocumentRagAnswerabilityUnavailable) as raised:
            assess_answerability(
                question="正文说明了什么？",
                candidates=[
                    {
                        "candidate_id": "candidate-1",
                        "evidence_tier": "source_document",
                        "text": "正文内容。",
                    }
                ],
                runtime_session=self._session(),
            )

        self.assertEqual(post.call_count, 1)
        self.assertEqual(raised.exception.code, "answerability_host_validation_failed")
        self.assertEqual(raised.exception.telemetry["failure_kind"], "host_validation")
        self.assertTrue(raised.exception.telemetry["schema_success"])
        self.assertFalse(raised.exception.telemetry["host_validation_success"])
        self.assertEqual(raised.exception.telemetry["structured_retry_count"], 0)
        self.assertIn(
            "candidate_unknown_or_not_visible",
            raised.exception.telemetry["host_validation_rejection_codes"],
        )

    def test_each_host_validation_rejection_fails_the_whole_qualified_result(self) -> None:
        cases = [
            (
                "quote_not_found",
                "正文说明了什么？",
                "正文内容。",
                _raw_support(exact_quote="不存在的引文"),
                "quote_not_found",
            ),
            (
                "subject_not_in_quote",
                "正文说明了什么？",
                "正文内容。",
                _raw_support(evidence_subject="别名"),
                "subject_not_in_quote",
            ),
            (
                "subject_identity_mismatch",
                "另一对象说明了什么？",
                "正文内容。",
                _raw_support(question_target="另一对象", evidence_subject="正文"),
                "subject_identity_mismatch",
            ),
            (
                "compound_subject_mismatch",
                "药物A是什么？",
                "药物A/药物B联合。",
                _raw_support(
                    question_target="药物A",
                    exact_quote="药物A/药物B联合。",
                    evidence_subject="药物A",
                ),
                "compound_subject_mismatch",
            ),
            (
                "mixed_valid_invalid",
                "正文说明了什么？",
                "正文内容。",
                _raw_support(
                    extra_supports=[
                        {
                            "candidate_id": "unknown",
                            "exact_quote": "正文内容。",
                            "evidence_subject": "正文",
                            "target_relation": "same_target",
                        }
                    ]
                ),
                "candidate_unknown_or_not_visible",
            ),
        ]
        for name, question, candidate_text, raw, expected_code in cases:
            with self.subTest(name=name), patch(
                "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
                return_value=_response(raw),
            ) as post, self.assertRaises(DocumentRagAnswerabilityUnavailable) as raised:
                assess_answerability(
                    question=question,
                    candidates=[
                        {
                            "candidate_id": "candidate-1",
                            "evidence_tier": "source_document",
                            "text": candidate_text,
                        }
                    ],
                    runtime_session=self._session(),
                )

            self.assertEqual(post.call_count, 1)
            self.assertIn(
                expected_code,
                raised.exception.telemetry["host_validation_rejection_codes"],
            )
            self.assertEqual(raised.exception.telemetry["structured_retry_count"], 0)

    def test_retry_uses_remaining_shared_budget(self) -> None:
        session = self._session()
        timeouts: list[float] = []

        def post(_target, **kwargs):
            timeouts.append(float(kwargs["timeout"]))
            if len(timeouts) == 1:
                session.deadline_monotonic = time.monotonic() + 10
                raise httpx.ReadTimeout("slow")
            return _response()

        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            side_effect=post,
        ):
            session.call_snapshot(_snapshot(), stage="initial")

        self.assertEqual(len(timeouts), 2)
        self.assertLess(timeouts[1], timeouts[0])
        self.assertLessEqual(timeouts[1], 10)

    def test_first_attempt_using_80_percent_budget_suppresses_retry(self) -> None:
        session = self._session()

        def post(_target, **_kwargs):
            session.deadline_monotonic = time.monotonic() + 5
            raise httpx.ReadTimeout("slow")

        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            side_effect=post,
        ) as mocked, self.assertRaises(DocumentRagAnswerabilityUnavailable) as raised:
            session.call_snapshot(_snapshot(), stage="initial")

        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(
            raised.exception.telemetry["answerability_attempts"][0][
                "retry_suppressed_reason"
            ],
            "first_attempt_consumed_80_percent_budget",
        )

    def test_retryable_5xx_is_retried_once(self) -> None:
        request = httpx.Request("POST", "https://model.example/v1/chat")
        response = httpx.Response(503, request=request)
        failure = httpx.HTTPStatusError(
            "unavailable",
            request=request,
            response=response,
        )
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            side_effect=[failure, _response()],
        ) as post:
            self._session().call_snapshot(_snapshot(), stage="initial")

        self.assertEqual(post.call_count, 2)

    def test_semantic_none_is_not_retried(self) -> None:
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            return_value=_response(),
        ) as post:
            session = self._session()
            result, meta = assess_answerability(
                question="正文说明了什么？",
                candidates=[
                    {
                        "candidate_id": "candidate-1",
                        "evidence_tier": "source_document",
                        "text": "正文内容。",
                    }
                ],
                runtime_session=session,
            )

        self.assertEqual(result["answerability"], "none")
        self.assertTrue(meta["host_validation_success"])
        self.assertEqual(post.call_count, 1)

    def test_total_budget_exhaustion_prevents_http_call(self) -> None:
        session = self._session()
        session.deadline_monotonic = time.monotonic() - 1
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target"
        ) as post, self.assertRaises(DocumentRagAnswerabilityUnavailable) as raised:
            session.call_snapshot(_snapshot(), stage="initial")

        post.assert_not_called()
        self.assertEqual(raised.exception.telemetry["failure_kind"], "timeout")
        self.assertTrue(raised.exception.telemetry["answerability_budget_exhausted"])

    def test_model_call_budget_counts_http_attempts(self) -> None:
        session = self._session()
        session.model_call_budget = 1
        with patch(
            "app.services.document_rag_answerability_runtime.post_chat_completion_to_target",
            side_effect=httpx.ReadTimeout("slow"),
        ) as post, self.assertRaises(DocumentRagAnswerabilityUnavailable):
            session.call_snapshot(_snapshot(), stage="initial")

        self.assertEqual(post.call_count, 1)
        self.assertEqual(session.http_call_count, 1)

    def test_snapshot_hash_is_stable_and_sensitive_to_candidate_text(self) -> None:
        first = _snapshot()
        second = _snapshot()
        self.assertEqual(first["model_visible_snapshot_hash"], second["model_visible_snapshot_hash"])
        changed = build_answerability_snapshot(
            question="正文说明了什么？",
            candidates=[
                {
                    "candidate_id": "candidate-1",
                    "evidence_tier": "source_document",
                    "text": "另一段正文。",
                }
            ],
        )
        self.assertNotEqual(
            first["candidate_snapshot_hash"],
            changed["candidate_snapshot_hash"],
        )

    def test_exact_route_requires_passed_profile_for_unchanged_configuration(self) -> None:
        row = {
            "passed": True,
            "config_version": 7,
            "case_results": [
                {
                    "suite": "document_rag_answerability_v1",
                    "case": "runtime_profile",
                    "passed": True,
                    "profile": _profile().model_dump(),
                }
            ],
        }
        with patch(
            "app.services.document_rag_answerability_runtime.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ), patch(
            "app.services.document_rag_answerability_runtime.latest_passing_answerability_qualification_row",
            return_value=row,
        ), patch(
            "app.services.document_rag_answerability_runtime.qualification_model_configuration_matches",
            return_value=True,
        ):
            resolved, profile = resolve_qualified_answerability_profile(object())

        self.assertEqual(resolved.model_name, "arbitrary-model-name")
        self.assertEqual(profile.structured_transport, "native_json_schema")

    def test_stale_profile_fails_closed(self) -> None:
        with patch(
            "app.services.document_rag_answerability_runtime.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ), patch(
            "app.services.document_rag_answerability_runtime.latest_passing_answerability_qualification_row",
            return_value={"passed": True, "config_version": 6, "case_results": []},
        ), patch(
            "app.services.document_rag_answerability_runtime.qualification_model_configuration_matches",
            return_value=False,
        ):
            with self.assertRaisesRegex(Exception, "profile_unqualified"):
                resolve_qualified_answerability_profile(object())

    def test_passing_profile_query_ignores_later_failed_rows(self) -> None:
        captured: dict[str, object] = {}

        def fetcher(_conn, query, params):
            captured["query"] = query
            captured["params"] = params
            return {"passed": True, "config_version": 7, "case_results": []}

        row = latest_passing_answerability_qualification_row(
            object(),
            _resolved(),
            fetcher=fetcher,
        )

        self.assertTrue(row["passed"])
        query = str(captured["query"])
        self.assertIn("passed = TRUE", query)
        self.assertIn("config_version = %s", query)
        self.assertIn("ORDER BY created_at DESC", query)
        self.assertEqual(captured["params"][2], 7)


if __name__ == "__main__":
    unittest.main()
