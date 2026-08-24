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
            "app.services.document_rag_answerability_runtime.latest_qualification_row",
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
            "app.services.document_rag_answerability_runtime.latest_qualification_row",
            return_value={"passed": True, "config_version": 6, "case_results": []},
        ), patch(
            "app.services.document_rag_answerability_runtime.qualification_model_configuration_matches",
            return_value=False,
        ):
            with self.assertRaisesRegex(Exception, "profile_unqualified"):
                resolve_qualified_answerability_profile(object())


if __name__ == "__main__":
    unittest.main()
