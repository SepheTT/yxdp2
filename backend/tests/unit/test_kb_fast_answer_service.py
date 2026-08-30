from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_retrieval_gateway import RetrievedContextBundle
from app.services.kb_fast_answer_service import (
    CitationStreamNormalizer,
    FastAnswerCandidate,
    FastAnswerError,
    MAX_QUESTION_BYTES,
    build_fast_answer_messages,
    normalize_recent_context,
    prepare_fast_answer,
    validate_fast_answer_input,
)


def _candidate(
    *,
    index: int = 1,
    doc_id: str = "doc-1",
    title: str = "指南.pdf",
) -> dict:
    text = f"可核验原文 {index}"
    return {
        "doc_id": doc_id,
        "doc_title": title,
        "chunk_id": f"chunk-{index}",
        "child_id": f"chunk-{index}",
        "text": text,
        "evidence_text": text,
        "page_no": index,
        "retrieval_tier": "canonical",
        "retrieval_score": 1.0 / index,
        "source_identity": {
            "doc_id": doc_id,
            "page_no": index,
            "evidence_text_hash": f"sha256:{index:064x}",
        },
        "exact_evidence_scope": {
            "retrieval_tier": "canonical",
            "doc_id": doc_id,
            "active_parse_run_id": f"parse-{doc_id}",
            "active_projection_id": f"projection-{doc_id}",
        },
    }


def _bundle(candidates: list[dict], *, accessible_count: int = 1) -> RetrievedContextBundle:
    return RetrievedContextBundle(
        candidates=tuple(candidates),
        parent_contexts=(),
        resolved_scope=SimpleNamespace(
            doc_ids=tuple(f"doc-{index}" for index in range(accessible_count))
        ),
        trace={"provider": {"provider": "hybrid"}},
        receipt={"retrieval_status": "complete", "candidate_ids": [item["chunk_id"] for item in candidates]},
        limitations=(),
    )


class FastAnswerInputTests(unittest.TestCase):
    def test_recent_context_allows_only_two_per_role_and_4000_chars(self) -> None:
        values = [
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"},
        ]
        self.assertEqual(normalize_recent_context(values), values)
        with self.assertRaisesRegex(FastAnswerError, "role_limit"):
            normalize_recent_context(values + [{"role": "user", "content": "u3"}])
        with self.assertRaisesRegex(FastAnswerError, "too_large"):
            normalize_recent_context([
                {"role": "user", "content": "x" * 2001},
                {"role": "assistant", "content": "y" * 2000},
            ])

    def test_tool_result_shape_cannot_enter_recent_context(self) -> None:
        with self.assertRaisesRegex(FastAnswerError, "invalid"):
            normalize_recent_context([
                {"role": "assistant", "content": "摘要", "tool_result": "PRIVATE"}
            ])
        with self.assertRaisesRegex(FastAnswerError, "role_invalid"):
            normalize_recent_context([{"role": "tool", "content": "PRIVATE"}])

    def test_question_has_exact_128_kib_utf8_gate(self) -> None:
        exact = "x" * MAX_QUESTION_BYTES
        self.assertEqual(validate_fast_answer_input(exact, [])[0], exact)
        with self.assertRaisesRegex(FastAnswerError, "too_large"):
            validate_fast_answer_input(exact + "x", [])


class CitationNormalizerTests(unittest.TestCase):
    def test_unknown_ids_are_rejected_and_valid_ids_are_renumbered(self) -> None:
        candidates = [
            FastAnswerCandidate(1, _candidate(index=1), "src-1"),
            FastAnswerCandidate(5, _candidate(index=5), "src-5"),
        ]
        normalizer = CitationStreamNormalizer(candidates)
        text = normalizer.feed("结论 [") + normalizer.feed("5]，补充 [9]，再次 [5]。", final=True)
        self.assertEqual(text, "结论 [1]，补充 ，再次 [1]。")
        self.assertEqual([item.citation_id for item in normalizer.accepted], [5])
        self.assertEqual(normalizer.rejected_ids, [9])

    def test_split_marker_is_never_emitted_before_validation(self) -> None:
        normalizer = CitationStreamNormalizer([
            FastAnswerCandidate(1, _candidate(), "src-1")
        ])
        self.assertEqual(normalizer.feed("事实 ["), "事实 ")
        self.assertEqual(normalizer.feed("1]"), "[1]")


class FastAnswerRetrievalTests(unittest.TestCase):
    def _prepare(self, *, mode: str, accessible_count: int, rerank_fn=None, candidates=None):
        calls = []

        def search_fn(_conn, **kwargs):
            calls.append(kwargs)
            return _bundle(candidates or [_candidate()], accessible_count=accessible_count)

        kwargs = {}
        if rerank_fn is not None:
            kwargs["rerank_fn"] = rerank_fn
        prepared = prepare_fast_answer(
            object(),
            question="问题",
            recent_context=[],
            selected_document_ids=["doc-1"],
            selected_collection_ids=["folder-1"],
            session_id="session-1",
            actor_user_id="user-1",
            rerank_mode=mode,
            search_fn=search_fn,
            **kwargs,
        )
        return prepared, calls

    def test_scope_and_retrieval_are_resolved_once_without_agent_runtime(self) -> None:
        prepared, calls = self._prepare(mode="off", accessible_count=1)
        self.assertEqual(len(calls), 1)
        scope = calls[0]["requested_scope"]
        self.assertEqual(scope.requested_doc_ids, ("doc-1",))
        self.assertEqual(scope.folder_ids, ("folder-1",))
        self.assertFalse(scope.all_readable)
        self.assertEqual(prepared.telemetry["retrieval_invocation_count"], 1)
        self.assertEqual(prepared.telemetry["model_invocation_count"], 0)
        self.assertEqual(prepared.telemetry["agent_runtime_invocation_count"], 0)

    def test_auto_skips_small_library_and_runs_for_large_library(self) -> None:
        called = []

        def rerank_fn(_query, values, **_kwargs):
            called.append(len(values))
            return [{**value, "_rerank_score": 0.9} for value in values]

        small, _ = self._prepare(mode="auto", accessible_count=20, rerank_fn=rerank_fn)
        self.assertEqual(called, [])
        self.assertFalse(small.telemetry["reranker_applied"])
        self.assertEqual(small.telemetry["reranker_skipped_reason"], "small_accessible_library")
        large, _ = self._prepare(mode="auto", accessible_count=21, rerank_fn=rerank_fn)
        self.assertEqual(called, [1])
        self.assertTrue(large.telemetry["reranker_applied"])

    def test_explicit_on_and_off_are_stable(self) -> None:
        called = []

        def rerank_fn(_query, values, **_kwargs):
            called.append(True)
            return [{**value, "_rerank_score": 1.0} for value in values]

        off, _ = self._prepare(mode="off", accessible_count=100, rerank_fn=rerank_fn)
        self.assertEqual(called, [])
        self.assertEqual(off.telemetry["reranker_skipped_reason"], "explicit_off")
        on, _ = self._prepare(mode="on", accessible_count=1, rerank_fn=rerank_fn)
        self.assertEqual(called, [True])
        self.assertTrue(on.telemetry["reranker_applied"])

    def test_model_prompt_has_short_ids_but_no_internal_identity_or_tool_history(self) -> None:
        prepared, _ = self._prepare(mode="off", accessible_count=1)
        messages = build_fast_answer_messages(prepared)
        rendered = "\n".join(item["content"] for item in messages)
        self.assertIn("[1]", rendered)
        self.assertNotIn("doc-1", rendered)
        self.assertNotIn("chunk-1", rendered)
        self.assertNotIn("parse-doc-1", rendered)
        self.assertNotIn("source_ref", rendered)
        self.assertNotIn("Tool Result", rendered)

    def test_same_title_different_documents_is_fail_closed(self) -> None:
        prepared, _ = self._prepare(
            mode="off",
            accessible_count=2,
            candidates=[
                _candidate(index=1, doc_id="doc-a", title="同名指南.pdf"),
                _candidate(index=2, doc_id="doc-b", title="同名指南.pdf"),
            ],
        )
        self.assertEqual(prepared.ambiguous_source_names, ["同名指南.pdf"])


class FastAnswerStreamingTests(unittest.IsolatedAsyncioTestCase):
    def _prepared(self, candidates: list[dict] | None = None):
        selected = [_candidate()] if candidates is None else candidates
        return prepare_fast_answer(
            object(),
            question="问题",
            recent_context=[],
            selected_document_ids=[],
            selected_collection_ids=[],
            session_id="session-1",
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: _bundle(selected),
        )

    async def test_success_uses_one_model_and_projects_only_valid_short_ids(self) -> None:
        from app.llm.chat_stream import StreamEvent
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared()
        persisted = {}

        async def model_stream(*_args, **_kwargs):
            yield StreamEvent("text", "回答 [")
            yield StreamEvent("text", "1]，伪造 [9]。")
            yield StreamEvent("terminal_receipt", {
                "stop_reason": "stop",
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            })

        def persist(**kwargs):
            persisted.update(kwargs)
            return {"message_id": "assistant-1"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared), \
             patch.object(service, "resolve_chat_completion_target", return_value=SimpleNamespace(model_name="safe-model")) as resolve, \
             patch.object(service, "stream_chat_completion_to_target", side_effect=model_stream) as stream, \
             patch.object(service, "_persisted_fast_answer", side_effect=persist):
            output = "".join([
                chunk async for chunk in service.stream_fast_answer(
                    session_id="session-1",
                    source_user_message_id="user-message-1",
                    question="问题",
                    recent_context=[],
                    selected_document_ids=[],
                    selected_collection_ids=[],
                    actor_user_id="user-1",
                    answer_mode="fast_answer",
                    model_name=None,
                )
            ])

        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(stream.call_count, 1)
        self.assertIn('"finishReason": "stop"', output)
        self.assertEqual(persisted["final_text"], "回答 [1]，伪造 。")
        self.assertNotIn("[9]", persisted["final_text"])
        self.assertEqual(persisted["grounding"]["status"], "used")
        self.assertEqual(len(persisted["grounding"]["sources"]), 1)
        self.assertEqual(prepared.telemetry["model_invocation_count"], 1)
        self.assertEqual(prepared.telemetry["agent_runtime_invocation_count"], 0)
        self.assertEqual(prepared.telemetry["input_tokens"], 100)
        self.assertEqual(prepared.telemetry["output_tokens"], 20)

    async def test_evidence_first_and_empty_paths_do_not_call_model(self) -> None:
        from app.services import kb_fast_answer_service as service

        for prepared, mode, expected_status in (
            (self._prepared(), "evidence_first", "evidence_first"),
            (self._prepared([]), "fast_answer", "retrieval_empty"),
        ):
            persisted = {}

            def persist(**kwargs):
                persisted.update(kwargs)
                return {"message_id": "assistant-1"}

            with patch.object(service, "prepare_fast_answer", return_value=prepared), \
                 patch.object(service, "resolve_chat_completion_target") as resolve, \
                 patch.object(service, "_persisted_fast_answer", side_effect=persist):
                output = "".join([
                    chunk async for chunk in service.stream_fast_answer(
                        session_id="session-1",
                        source_user_message_id="user-message-1",
                        question="问题",
                        recent_context=[],
                        selected_document_ids=[],
                        selected_collection_ids=[],
                        actor_user_id="user-1",
                        answer_mode=mode,
                        model_name=None,
                    )
                ])
            resolve.assert_not_called()
            self.assertTrue(persisted["final_text"])
            self.assertEqual(persisted["status"], expected_status)
            self.assertIn('"finishReason": "stop"', output)

    async def test_model_error_falls_back_to_evidence_first_without_agent_retry(self) -> None:
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared()
        persisted = {}

        async def failed_model_stream(*_args, **_kwargs):
            raise RuntimeError("model unavailable")
            yield  # pragma: no cover - keeps this an async generator

        def persist(**kwargs):
            persisted.update(kwargs)
            return {"message_id": "assistant-1"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared), \
             patch.object(service, "resolve_chat_completion_target", return_value=SimpleNamespace(model_name="safe-model")) as resolve, \
             patch.object(service, "stream_chat_completion_to_target", side_effect=failed_model_stream) as stream, \
             patch.object(service, "_persisted_fast_answer", side_effect=persist):
            output = "".join([
                chunk async for chunk in service.stream_fast_answer(
                    session_id="session-1",
                    source_user_message_id="user-message-1",
                    question="问题",
                    recent_context=[],
                    selected_document_ids=[],
                    selected_collection_ids=[],
                    actor_user_id="user-1",
                    answer_mode="fast_answer",
                    model_name=None,
                )
            ])

        resolve.assert_called_once()
        stream.assert_called_once()
        self.assertEqual(persisted["status"], "model_error_evidence_first")
        self.assertIn("可核验原文节选", persisted["final_text"])
        self.assertEqual(persisted["grounding"]["status"], "used")
        self.assertEqual(prepared.telemetry["model_invocation_count"], 1)
        self.assertEqual(prepared.telemetry["agent_runtime_invocation_count"], 0)
        self.assertIn('"finishReason": "stop"', output)

    async def test_same_title_conflict_fails_closed_before_model_call(self) -> None:
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared([
            _candidate(index=1, doc_id="doc-a", title="同名指南.pdf"),
            _candidate(index=2, doc_id="doc-b", title="同名指南.pdf"),
        ])
        persisted = {}

        def persist(**kwargs):
            persisted.update(kwargs)
            return {"message_id": "assistant-1"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared), \
             patch.object(service, "resolve_chat_completion_target") as resolve, \
             patch.object(service, "stream_chat_completion_to_target") as stream, \
             patch.object(service, "_persisted_fast_answer", side_effect=persist):
            output = "".join([
                chunk async for chunk in service.stream_fast_answer(
                    session_id="session-1",
                    source_user_message_id="user-message-1",
                    question="问题",
                    recent_context=[],
                    selected_document_ids=[],
                    selected_collection_ids=[],
                    actor_user_id="user-1",
                    answer_mode="fast_answer",
                    model_name=None,
                )
            ])

        resolve.assert_not_called()
        stream.assert_not_called()
        self.assertEqual(persisted["status"], "source_ambiguous")
        self.assertEqual(persisted["grounding"]["status"], "not_used")
        self.assertIn("停止自动选源", persisted["final_text"])
        self.assertNotIn("同名指南.pdf", persisted["final_text"])
        self.assertIn('"finishReason": "stop"', output)


class FastAnswerApiIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_dispatches_direct_stream_without_default_agent_runtime(self) -> None:
        from app.api.v1.chat import api_fast_answer
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import FastAnswerRequest
        from app.services import kb_fast_answer_service as service

        conn = MagicMock()
        get_conn = MagicMock()
        get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        get_conn.return_value.__exit__ = MagicMock(return_value=False)
        captured = {}

        async def direct_stream(**kwargs):
            captured.update(kwargs)
            yield '0:"direct"\n'
            yield 'd:{"finishReason":"stop"}\n'

        request = FastAnswerRequest(
            question="当前问题",
            session_id="session-1",
            selected_document_ids=["doc-1"],
            selected_collection_ids=["collection-1"],
            recent_context=[
                {"role": "user", "content": "上一问"},
                {"role": "assistant", "content": "上一答摘要"},
            ],
            answer_mode="fast_answer",
            client_message_id="client-1",
        )
        session = {
            "session_id": "session-1",
            "runtime_kind": "pi_v1",
            "runtime_lifecycle_state": "open",
            "session_type": None,
            "status": "active",
            "message_count": 2,
            "model_name": "safe-model",
        }

        with patch("app.api.v1.chat.get_conn", get_conn), \
             patch("app.api.v1.chat._require_session_owner", return_value=session), \
             patch("app.api.v1.chat.append_message", return_value={"message_id": "user-message-1"}) as append, \
             patch.object(service, "stream_fast_answer", side_effect=direct_stream) as stream, \
             patch("app.api.v1.chat._handle_pi_default_agent_turn") as default_agent:
            response = await api_fast_answer(
                "session-1",
                request,
                CurrentUser("user-1", "member", "User", "debug"),
            )
            body = "".join([chunk async for chunk in response.body_iterator])

        append.assert_called_once()
        stream.assert_called_once()
        default_agent.assert_not_called()
        self.assertIn("direct", body)
        self.assertEqual(captured["selected_document_ids"], ["doc-1"])
        self.assertEqual(captured["selected_collection_ids"], ["collection-1"])
        self.assertEqual(captured["recent_context"], [
            {"role": "user", "content": "上一问"},
            {"role": "assistant", "content": "上一答摘要"},
        ])
        self.assertEqual(captured["answer_mode"], "fast_answer")


if __name__ == "__main__":
    unittest.main()
