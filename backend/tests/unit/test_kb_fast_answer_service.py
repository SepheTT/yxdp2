from __future__ import annotations

import asyncio
import sys
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_retrieval_gateway import RetrievedContextBundle
from app.services.kb_fast_answer_service import (
    CandidateSourceEligibility,
    CitationStreamNormalizer,
    FastAnswerCandidate,
    FastAnswerError,
    MAX_QUESTION_BYTES,
    SERVED_EXCERPT_CHARS,
    _candidate_source_payload,
    _clean_id_list,
    _preflight_candidate_source,
    build_release_replay_fingerprint,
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
    page_no: int | None = None,
    chunk_id: str | None = None,
    text: str | None = None,
    evidence_hash: str | None = None,
    file_sha256: str | None = None,
) -> dict:
    text = text or f"可核验原文 {index}"
    page_no = index if page_no is None else page_no
    chunk_id = chunk_id or f"chunk-{index}"
    evidence_hash = evidence_hash or f"sha256:{index:064x}"
    return {
        "doc_id": doc_id,
        "doc_title": title,
        "chunk_id": chunk_id,
        "child_id": chunk_id,
        "text": text,
        "evidence_text": text,
        "page_no": page_no,
        "retrieval_tier": "canonical",
        "retrieval_score": 1.0 / index,
        "source_identity": {
            "doc_id": doc_id,
            "page_no": page_no,
            "evidence_text_hash": evidence_hash,
        },
        "exact_evidence_scope": {
            "retrieval_tier": "canonical",
            "doc_id": doc_id,
            "active_parse_run_id": f"parse-{doc_id}",
            "active_projection_id": f"projection-{doc_id}",
        },
        "_test_file_sha256": file_sha256 or f"file-{doc_id}",
    }


def _navigable_preflight(_conn, candidate, **_kwargs) -> CandidateSourceEligibility:
    return CandidateSourceEligibility(
        True,
        file_id=f"file-id-{candidate['doc_id']}",
        file_sha256=candidate.get("_test_file_sha256"),
    )


def _bundle(
    candidates: list[dict],
    *,
    accessible_count: int = 1,
    scope_revision: str = "v1",
    retrieval_status: str = "complete",
) -> RetrievedContextBundle:
    doc_ids = tuple(f"doc-{index}" for index in range(accessible_count))
    return RetrievedContextBundle(
        candidates=tuple(candidates),
        parent_contexts=(),
        resolved_scope=SimpleNamespace(
            doc_ids=doc_ids,
            canonical_scopes=(),
            approved_derived_scopes=(),
            seed_scopes=(),
            denied_requested_ids=(),
            authorization_kind="user_chat",
            document_version_scope=SimpleNamespace(
                canonical_triples=tuple(
                    (doc_id, f"parse-{doc_id}", f"projection-{doc_id}-{scope_revision}")
                    for doc_id in doc_ids
                ),
                lifecycle_scopes=(),
            ),
        ),
        trace={"provider": {"provider": "hybrid"}},
        receipt={"retrieval_status": retrieval_status, "candidate_ids": [item["chunk_id"] for item in candidates]},
        limitations=(),
    )


class FastAnswerInputTests(unittest.TestCase):
    def test_scope_ids_are_string_only_stable_unique_and_bounded(self) -> None:
        values = [" doc-1 ", "doc-1", "", None, 7]
        values.extend(f"doc-{index}" for index in range(2, 105))
        cleaned = _clean_id_list(values)
        self.assertEqual(cleaned[0], "doc-1")
        self.assertEqual(len(cleaned), 100)
        self.assertNotIn("7", cleaned)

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


class FastAnswerReplayFingerprintTests(unittest.TestCase):
    def _prepared(self, *, session_id: str = "session-1"):
        return prepare_fast_answer(
            object(),
            question="  胃溃疡   疗程？ ",
            recent_context=[{"role": "user", "content": " 上一问  "}],
            selected_document_ids=["doc-1"],
            selected_collection_ids=[],
            session_id=session_id,
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: _bundle([_candidate()]),
            source_preflight_fn=_navigable_preflight,
        )

    @staticmethod
    def _target(*, model_name: str = "deepseek-v4-flash"):
        return SimpleNamespace(
            model_name=model_name,
            api_base="https://provider.example/v1",
            resolved=SimpleNamespace(
                provider_id="provider-1",
                api_base_fingerprint="a" * 64,
                config_version=7,
            ),
        )

    def _fingerprint(self, prepared, **overrides):
        kwargs = {
            "actor_user_id": "user-1",
            "actor_is_admin": False,
            "selected_document_ids": ["doc-1"],
            "selected_collection_ids": [],
            "model_config_version": "deepseek-v4-flash-thinking-v1",
            "max_tokens": 4096,
        }
        kwargs.update(overrides)
        return build_release_replay_fingerprint(
            prepared,
            self._target(),
            **kwargs,
        )

    def test_run_scoped_source_ref_does_not_enter_stable_fingerprint(self) -> None:
        first = self._prepared(session_id="session-a")
        second = self._prepared(session_id="session-b")
        second.candidates = [
            FastAnswerCandidate(
                citation_id=item.citation_id,
                candidate=item.candidate,
                source_ref="src1-another-current-run-token",
                served_excerpt=item.served_excerpt,
                file_id=item.file_id,
                file_sha256=item.file_sha256,
                collapsed_aliases=item.collapsed_aliases,
            )
            for item in second.candidates
        ]
        first_hash, first_material = self._fingerprint(first)
        second_hash, second_material = self._fingerprint(second)
        self.assertEqual(first_hash, second_hash)
        self.assertEqual(first_material, second_material)
        serialized = json.dumps(first_material, ensure_ascii=False)
        self.assertNotIn("source_ref", serialized)
        self.assertNotIn(first.run_id, serialized)

    def test_every_request_identity_boundary_changes_the_fingerprint(self) -> None:
        baseline = self._prepared()
        baseline_hash, _ = self._fingerprint(baseline)
        variants = []

        changed_question = self._prepared()
        changed_question.question = "十二指肠溃疡疗程？"
        variants.append(self._fingerprint(changed_question)[0])

        changed_context = self._prepared()
        changed_context.recent_context = [{"role": "user", "content": "另一问"}]
        variants.append(self._fingerprint(changed_context)[0])

        changed_lifecycle = prepare_fast_answer(
            object(),
            question=baseline.question,
            recent_context=baseline.recent_context,
            selected_document_ids=["doc-1"],
            selected_collection_ids=[],
            session_id="session-1",
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: _bundle(
                [_candidate()], scope_revision="v2"
            ),
            source_preflight_fn=_navigable_preflight,
        )
        variants.append(self._fingerprint(changed_lifecycle)[0])

        variants.append(self._fingerprint(baseline, actor_user_id="user-2")[0])
        variants.append(
            self._fingerprint(baseline, selected_document_ids=["doc-2"])[0]
        )
        variants.append(
            self._fingerprint(
                baseline,
                model_config_version="deepseek-v4-flash-thinking-v2",
            )[0]
        )
        variants.append(self._fingerprint(baseline, max_tokens=2048)[0])
        self.assertTrue(all(item != baseline_hash for item in variants))

    def test_candidate_variance_is_not_in_request_key_but_prompt_and_model_are(self) -> None:
        from app.services import kb_fast_answer_service as service

        first = prepare_fast_answer(
            object(),
            question="问题",
            recent_context=[],
            selected_document_ids=[],
            selected_collection_ids=[],
            session_id="session-1",
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: _bundle(
                [_candidate(index=1), _candidate(index=2, doc_id="doc-2")]
            ),
            source_preflight_fn=_navigable_preflight,
        )
        first_hash, material = self._fingerprint(first, selected_document_ids=[])
        reversed_prepared = self._prepared()
        reversed_prepared.question = first.question
        reversed_prepared.recent_context = []
        reversed_prepared.candidates = list(reversed(first.candidates))
        second_hash, _ = self._fingerprint(
            reversed_prepared,
            selected_document_ids=[],
        )
        self.assertEqual(first_hash, second_hash)
        changed_non_adopted = self._prepared()
        changed_non_adopted.question = first.question
        changed_non_adopted.recent_context = []
        changed_non_adopted.candidates = [
            first.candidates[0],
            FastAnswerCandidate(
                citation_id=2,
                candidate=_candidate(index=3, doc_id="doc-3"),
                source_ref="src-new",
                served_excerpt="新增的非采用证据",
                file_id="file-id-doc-3",
                file_sha256="file-doc-3",
            ),
        ]
        third_hash, third_material = self._fingerprint(
            changed_non_adopted,
            selected_document_ids=[],
        )
        self.assertEqual(first_hash, third_hash)
        self.assertNotIn("ordered_stable_evidence", material)
        self.assertNotIn("ordered_stable_evidence", third_material)
        self.assertIn("resolved_scope_lifecycle_fingerprint", material)
        self.assertIn("retrieval_contract_version", material)
        self.assertIn("retrieval_policy_version", material)
        self.assertEqual(
            material["retrieval_policy_version"],
            "kb_fast_retrieval_policy/v3",
        )
        self.assertEqual(material["prompt_hash"], __import__("hashlib").sha256(
            Path(__file__).resolve().parents[2].joinpath(
                "app/llm/prompts/tasks/kb_fast_answer.md"
            ).read_text(encoding="utf-8").strip().encode("utf-8")
        ).hexdigest())
        with patch.object(service, "_prompt_text", return_value="changed prompt"):
            changed_prompt_hash, _ = self._fingerprint(
                first,
                selected_document_ids=[],
            )
        self.assertNotEqual(first_hash, changed_prompt_hash)
        changed_model_hash, _ = build_release_replay_fingerprint(
            first,
            self._target(model_name="another-model"),
            actor_user_id="user-1",
            actor_is_admin=False,
            selected_document_ids=[],
            selected_collection_ids=[],
            model_config_version="deepseek-v4-flash-thinking-v1",
            max_tokens=4096,
        )
        self.assertNotEqual(first_hash, changed_model_hash)


    def test_named_topic_policy_invalidates_v2_answer_cache(self) -> None:
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared()
        with patch.object(service, "FAST_ANSWER_RETRIEVAL_POLICY_VERSION", "kb_fast_retrieval_policy/v2"):
            old_fingerprint, _ = self._fingerprint(prepared)
        current_fingerprint, _ = self._fingerprint(prepared)
        self.assertNotEqual(old_fingerprint, current_fingerprint)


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
            source_preflight_fn=_navigable_preflight,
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
        self.assertTrue(calls[0]["prioritize_query_terms"])
        self.assertTrue(calls[0]["query_title_context"])
        self.assertEqual(calls[0]["named_doc_ids"], ("doc-1",))
        self.assertEqual(calls[0]["candidate_budget"], 18)
        self.assertEqual(prepared.telemetry["lexical_term_mode"], "prioritized")
        self.assertLessEqual(prepared.telemetry["selected_term_count"], 24)
        self.assertEqual(len(prepared.telemetry["priority_terms_hash"]), 64)
        self.assertNotIn("question", prepared.telemetry)
        self.assertNotIn("lexical_terms", prepared.telemetry)

    def test_multi_document_scope_does_not_name_every_selected_document(self) -> None:
        search = MagicMock(return_value=_bundle([_candidate()]))
        prepare_fast_answer(
            object(), question="甲资料的维护周期是什么？", recent_context=[],
            selected_document_ids=["doc-a", "doc-b"], selected_collection_ids=[],
            session_id="session-1", actor_user_id="user-1", rerank_mode="off",
            search_fn=search, source_preflight_fn=_navigable_preflight,
        )
        self.assertTrue(search.call_args.kwargs["query_title_context"])
        self.assertEqual(search.call_args.kwargs["named_doc_ids"], ())

    def test_empty_answer_uses_the_source_opening_label(self) -> None:
        from app.services.kb_fast_answer_service import FAST_ANSWER_EMPTY_TEXT
        self.assertNotIn("Evidence Preview", FAST_ANSWER_EMPTY_TEXT)
        self.assertIn("查看原文", FAST_ANSWER_EMPTY_TEXT)

    def test_unknown_relation_telemetry_is_counted_and_hashed_only(self) -> None:
        def search_fn(_conn, **_kwargs):
            return _bundle([_candidate()])

        prepared = prepare_fast_answer(
            object(),
            question="奥美拉唑的适应症",
            recent_context=[],
            selected_document_ids=["doc-1"],
            selected_collection_ids=[],
            session_id="session-1",
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=search_fn,
            source_preflight_fn=_navigable_preflight,
        )

        self.assertEqual(
            prepared.telemetry["selected_residual_relation_count"],
            2,
        )
        self.assertEqual(len(prepared.telemetry["residual_relation_hash"]), 64)
        self.assertNotIn("适应", repr(prepared.telemetry))

    def test_auto_runs_for_small_and_large_library(self) -> None:
        called = []

        def rerank_fn(_query, values, **_kwargs):
            called.append(len(values))
            return [{**value, "_rerank_score": 0.9} for value in values]

        small, _ = self._prepare(mode="auto", accessible_count=20, rerank_fn=rerank_fn)
        self.assertEqual(called, [1])
        self.assertTrue(small.telemetry["reranker_applied"])
        large, _ = self._prepare(mode="auto", accessible_count=21, rerank_fn=rerank_fn)
        self.assertEqual(called, [1, 1])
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

    def test_exact_dedupe_and_served_excerpt_precede_reranker(self) -> None:
        captured = {}

        def rerank_fn(_query, values, **kwargs):
            captured["count"] = len(values)
            captured["texts"] = [value[kwargs["text_key"]] for value in values]
            return [{**value, "_rerank_score": 1.0} for value in values]

        evidence_hash = "sha256:" + "a" * 64
        prepared, _ = self._prepare(
            mode="on",
            accessible_count=3,
            rerank_fn=rerank_fn,
            candidates=[
                _candidate(
                    index=1,
                    doc_id="doc-a",
                    page_no=3,
                    text="甲" * 900,
                    evidence_hash=evidence_hash,
                    file_sha256="same-file",
                ),
                _candidate(
                    index=2,
                    doc_id="doc-b",
                    page_no=3,
                    text="甲" * 900,
                    evidence_hash=evidence_hash,
                    file_sha256="same-file",
                ),
                _candidate(index=3, doc_id="doc-c", text="乙" * 700),
            ],
        )

        self.assertEqual(captured["count"], 2)
        self.assertTrue(
            all(len(text.split("\n", 1)[-1]) <= 600 for text in captured["texts"])
        )
        self.assertEqual(prepared.telemetry["reranker_input_candidate_count"], 2)
        self.assertTrue(prepared.telemetry["source_eligibility_before_reranker"])
        self.assertTrue(prepared.telemetry["duplicate_collapse_before_reranker"])
        self.assertEqual(prepared.telemetry["collapsed_duplicate_count"], 1)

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

    def test_same_title_different_page_is_not_a_conflict(self) -> None:
        prepared, _ = self._prepare(
            mode="off",
            accessible_count=2,
            candidates=[
                _candidate(index=1, doc_id="doc-a", title="同名指南.pdf"),
                _candidate(index=2, doc_id="doc-b", title="同名指南.pdf"),
            ],
        )
        self.assertEqual(prepared.conflict_groups, [])

    def test_exact_file_duplicate_is_collapsed_and_backfilled(self) -> None:
        duplicate_hash = "sha256:" + "a" * 64
        prepared, _ = self._prepare(
            mode="off",
            accessible_count=3,
            candidates=[
                _candidate(
                    index=1,
                    doc_id="doc-a",
                    title="同名指南.pdf",
                    page_no=3,
                    evidence_hash=duplicate_hash,
                    file_sha256="same-file",
                ),
                _candidate(
                    index=2,
                    doc_id="doc-b",
                    title="同名指南.pdf",
                    page_no=3,
                    evidence_hash=duplicate_hash,
                    file_sha256="same-file",
                ),
                _candidate(index=3, doc_id="doc-c", title="补位指南.pdf"),
            ],
        )
        self.assertEqual(len(prepared.candidates), 2)
        self.assertEqual(prepared.telemetry["collapsed_duplicate_count"], 1)
        self.assertEqual(len(prepared.candidates[0].collapsed_aliases), 1)
        self.assertEqual(prepared.conflict_groups, [])

    def test_phase1_17_case_duplicate_fixture_no_longer_forms_conflicts(self) -> None:
        for index in range(1, 18):
            evidence_hash = "sha256:" + f"{index:064x}"
            file_sha = f"phase1-file-{index}"
            prepared, _ = self._prepare(
                mode="off",
                accessible_count=2,
                candidates=[
                    _candidate(
                        index=1,
                        doc_id=f"phase1-{index}-a",
                        title=f"phase1-title-{index}.pdf",
                        page_no=index,
                        evidence_hash=evidence_hash,
                        file_sha256=file_sha,
                    ),
                    _candidate(
                        index=2,
                        doc_id=f"phase1-{index}-b",
                        title=f"phase1-title-{index}.pdf",
                        page_no=index,
                        evidence_hash=evidence_hash,
                        file_sha256=file_sha,
                    ),
                ],
            )
            self.assertEqual(len(prepared.candidates), 1)
            self.assertEqual(prepared.telemetry["collapsed_duplicate_count"], 1)
            self.assertEqual(prepared.conflict_groups, [])

    def test_same_title_same_page_different_evidence_is_real_conflict(self) -> None:
        prepared, _ = self._prepare(
            mode="off",
            accessible_count=2,
            candidates=[
                _candidate(index=1, doc_id="doc-a", title="同名指南.pdf", page_no=2),
                _candidate(index=2, doc_id="doc-b", title="同名指南.pdf", page_no=2),
            ],
        )
        self.assertEqual(len(prepared.conflict_groups), 1)
        self.assertEqual(prepared.conflict_groups[0]["citation_ids"], [1, 2])

    def test_non_navigable_candidates_are_removed_before_prompt(self) -> None:
        calls = []

        def preflight(_conn, candidate, **_kwargs):
            calls.append(candidate["doc_id"])
            if candidate["doc_id"] == "doc-a":
                return CandidateSourceEligibility(False, reason="stale_projection")
            return _navigable_preflight(_conn, candidate)

        prepared = prepare_fast_answer(
            object(),
            question="问题",
            recent_context=[],
            selected_document_ids=[],
            selected_collection_ids=[],
            session_id="session-1",
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: _bundle([
                _candidate(index=1, doc_id="doc-a"),
                _candidate(index=2, doc_id="doc-b"),
            ]),
            source_preflight_fn=preflight,
        )
        self.assertEqual(calls, ["doc-a", "doc-b"])
        self.assertEqual([item.candidate["doc_id"] for item in prepared.candidates], ["doc-b"])
        self.assertEqual(prepared.telemetry["non_navigable_candidate_count"], 1)
        self.assertEqual(prepared.telemetry["non_navigable_reasons"], {"stale_projection": 1})

    def test_served_excerpt_is_one_normalized_600_character_value(self) -> None:
        for size in (599, 600, 601):
            candidate = _candidate(text=" 文本  " + "甲" * size)
            prepared, _ = self._prepare(
                mode="off",
                accessible_count=1,
                candidates=[candidate],
            )
            item = prepared.candidates[0]
            receipt = prepared.registry.get(item.source_ref)
            prompt = build_fast_answer_messages(prepared)[1]["content"]
            self.assertLessEqual(len(item.served_excerpt), SERVED_EXCERPT_CHARS)
            self.assertEqual(receipt.excerpt, item.served_excerpt)
            self.assertIn(item.served_excerpt, prompt)
            self.assertEqual(
                receipt.evidence_text_hash,
                candidate["source_identity"]["evidence_text_hash"],
            )

    def test_missing_evidence_hash_is_not_fabricated(self) -> None:
        candidate = _candidate()
        candidate["source_identity"].pop("evidence_text_hash")
        prepared, _ = self._prepare(
            mode="off",
            accessible_count=1,
            candidates=[candidate],
        )
        receipt = prepared.registry.get(prepared.candidates[0].source_ref)
        self.assertIsNone(receipt.evidence_text_hash)


class FastAnswerSourcePreflightTests(unittest.TestCase):
    def test_canonical_source_preflight_uses_exact_lifecycle_and_hash(self) -> None:
        from app.services import kb_fast_answer_service as service

        candidate = _candidate()
        captured = {}

        def resolve(_conn, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                document_id="doc-1",
                file_id="file-1",
                file_sha256="f" * 64,
            )

        with patch.object(
            service,
            "resolve_live_knowledge_source_pointer",
            side_effect=resolve,
        ):
            result = _preflight_candidate_source(
                object(),
                candidate,
                actor_user_id="user-1",
                actor_is_admin=False,
            )

        self.assertTrue(result.navigable)
        source = captured["source"]
        self.assertEqual(source["parse_run_id"], "parse-doc-1")
        self.assertEqual(source["projection_id"], "projection-doc-1")
        self.assertEqual(source["evidence_text_hash"], candidate["source_identity"]["evidence_text_hash"])
        self.assertEqual(captured["user_id"], "user-1")
        self.assertFalse(captured["is_admin"])

    def test_lifecycle_sources_keep_approved_and_seed_identity(self) -> None:
        for tier in ("approved_derived", "seed"):
            candidate = _candidate()
            candidate["retrieval_tier"] = tier
            candidate["exact_evidence_scope"] = {
                "retrieval_tier": tier,
                "doc_id": "doc-1",
                "lifecycle_identity": f"{tier}-identity",
                "lifecycle_hash": f"sha256:{tier}",
            }
            source = _candidate_source_payload(candidate)
            self.assertIsNone(source["parse_run_id"])
            self.assertIsNone(source["projection_id"])
            self.assertEqual(source["lifecycle_identity"], f"{tier}-identity")
            self.assertEqual(source["lifecycle_hash"], f"sha256:{tier}")

    def test_stale_or_wrong_hash_source_is_not_model_eligible(self) -> None:
        from app.services import kb_fast_answer_service as service

        for error in ("KNOWLEDGE_SOURCE_UNAVAILABLE", "wrong_evidence_hash"):
            with patch.object(
                service,
                "resolve_live_knowledge_source_pointer",
                side_effect=ValueError(error),
            ):
                result = _preflight_candidate_source(
                    object(),
                    _candidate(),
                    actor_user_id="user-1",
                    actor_is_admin=False,
                )
            self.assertFalse(result.navigable)
            self.assertEqual(result.reason, error)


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
            source_preflight_fn=_navigable_preflight,
        )

    async def test_every_terminal_path_persists_the_cleaned_request_scope(self) -> None:
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared([])
        persisted = {}

        def persist(**kwargs):
            persisted.update(kwargs)
            return {"message_id": "assistant-1"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared) as prepare, \
             patch.object(service, "_persisted_fast_answer", side_effect=persist):
            output = "".join([
                chunk async for chunk in service.stream_fast_answer(
                    session_id="session-1",
                    source_user_message_id="user-message-1",
                    question="问题",
                    recent_context=[],
                    selected_document_ids=[" doc-a ", "doc-a", "", 9],
                    selected_collection_ids=[" folder-a ", "folder-a"],
                    actor_user_id="user-1",
                    answer_mode="fast_answer",
                    model_name=None,
                )
            ])

        self.assertEqual(prepare.call_args.kwargs["selected_document_ids"], ("doc-a",))
        self.assertEqual(prepare.call_args.kwargs["selected_collection_ids"], ("folder-a",))
        self.assertEqual(persisted["selected_document_ids"], ("doc-a",))
        self.assertEqual(persisted["selected_collection_ids"], ("folder-a",))
        self.assertEqual(persisted["status"], "retrieval_empty")
        self.assertIn('"selected_document_ids": ["doc-a"]', output)
        self.assertIn('"selected_collection_ids": ["folder-a"]', output)

    async def test_unknown_citation_rejects_the_entire_model_body(self) -> None:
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
        self.assertEqual(persisted["status"], "citation_invalid")
        self.assertNotIn("伪造", persisted["final_text"])
        self.assertNotIn("[9]", persisted["final_text"])
        self.assertNotIn(json.dumps("伪造", ensure_ascii=True)[1:-1], output)
        self.assertEqual(persisted["grounding"]["status"], "not_used")
        self.assertEqual(persisted["grounding"]["sources"], [])
        self.assertEqual(persisted["fallback_reason"], "citation_invalid")
        self.assertNotIn("可核验原文 1", persisted["final_text"])
        self.assertEqual(prepared.telemetry["model_invocation_count"], 1)
        self.assertEqual(prepared.telemetry["agent_runtime_invocation_count"], 0)
        self.assertEqual(prepared.telemetry["input_tokens"], 100)
        self.assertEqual(prepared.telemetry["output_tokens"], 20)
        self.assertTrue(prepared.telemetry["buffered_generation"])
        self.assertIsNotNone(prepared.telemetry["model_completed_at"])
        self.assertIsNotNone(prepared.telemetry["public_first_token_at"])

    async def test_valid_citation_is_released_after_buffered_generation(self) -> None:
        from app.llm.chat_stream import StreamEvent
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared()
        persisted = {}
        completed = False

        async def model_stream(*_args, **_kwargs):
            nonlocal completed
            yield StreamEvent("text", "合法回答 [1]。")
            completed = True
            yield StreamEvent("terminal_receipt", {"stop_reason": "stop", "usage": {}})

        def persist(**kwargs):
            self.assertTrue(completed)
            persisted.update(kwargs)
            return {"message_id": "assistant-1"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared), \
             patch.object(service, "resolve_chat_completion_target", return_value=SimpleNamespace(model_name="safe-model")), \
             patch.object(service, "stream_chat_completion_to_target", side_effect=model_stream), \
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

        self.assertEqual(persisted["status"], "succeeded")
        self.assertEqual(persisted["final_text"], "合法回答 [1]。")
        self.assertIn('0:"', output)

    async def test_factual_answer_without_citation_is_not_released(self) -> None:
        from app.llm.chat_stream import StreamEvent
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared()
        persisted = {}

        async def model_stream(*_args, **_kwargs):
            yield StreamEvent("text", "没有引用的事实回答。")
            yield StreamEvent("terminal_receipt", {"stop_reason": "stop", "usage": {}})

        def persist(**kwargs):
            persisted.update(kwargs)
            return {"message_id": "assistant-1"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared), \
             patch.object(service, "resolve_chat_completion_target", return_value=SimpleNamespace(model_name="safe-model")), \
             patch.object(service, "stream_chat_completion_to_target", side_effect=model_stream), \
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

        self.assertEqual(persisted["status"], "citation_missing")
        self.assertNotIn("没有引用的事实回答", persisted["final_text"])
        self.assertNotIn(
            json.dumps("没有引用的事实回答", ensure_ascii=True)[1:-1],
            output,
        )

    async def test_source_that_becomes_stale_during_generation_is_not_released(self) -> None:
        from app.llm.chat_stream import StreamEvent
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared()
        prepared.revalidate_sources_before_release = True
        persisted = {}

        async def model_stream(*_args, **_kwargs):
            yield StreamEvent("text", "模型事实 [1]。")
            yield StreamEvent("terminal_receipt", {"stop_reason": "stop", "usage": {}})

        def persist(**kwargs):
            persisted.update(kwargs)
            return {"message_id": "assistant-1"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared), \
             patch.object(service, "resolve_chat_completion_target", return_value=SimpleNamespace(model_name="safe-model")), \
             patch.object(service, "stream_chat_completion_to_target", side_effect=model_stream), \
             patch.object(service, "_revalidate_candidate_sources", return_value=(False, {"stale_projection": 1})), \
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

        self.assertEqual(persisted["status"], "source_unavailable")
        self.assertEqual(persisted["final_text"], service.FAST_ANSWER_EMPTY_TEXT)
        self.assertEqual(persisted["grounding"]["status"], "not_used")
        self.assertNotIn(json.dumps("模型事实", ensure_ascii=True)[1:-1], output)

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

    async def test_model_error_returns_short_safe_fallback_without_agent_retry(self) -> None:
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
        self.assertEqual(persisted["status"], "model_error")
        self.assertEqual(persisted["final_text"], service.FAST_ANSWER_SAFE_FALLBACK_TEXT)
        self.assertIn("按原文重新查询", persisted["final_text"])
        self.assertNotIn("查看相关原文", persisted["final_text"])
        self.assertNotIn("可核验原文 1", persisted["final_text"])
        self.assertEqual(persisted["grounding"]["status"], "not_used")
        self.assertEqual(persisted["grounding"]["sources"], [])
        self.assertEqual(persisted["fallback_reason"], "model_error")
        self.assertEqual(prepared.telemetry["model_invocation_count"], 1)
        self.assertEqual(prepared.telemetry["agent_runtime_invocation_count"], 0)
        self.assertIn('"finishReason": "stop"', output)

    async def test_terminal_states_are_atomic_and_progress_is_transient(self) -> None:
        from app.llm.chat_stream import StreamEvent
        from app.services import kb_fast_answer_service as service

        cases = (
            ("length", "截断回答 [1]。", {"completion_tokens": 2048}, "generation_incomplete"),
            ("error", "局部回答 [1]。", {"completion_tokens": 20}, "model_error"),
            ("stop", "", {"completion_tokens": 20}, "model_visible_output_empty"),
        )
        for stop_reason, body, usage, expected in cases:
            with self.subTest(stop_reason=stop_reason, expected=expected):
                prepared = self._prepared()
                persisted = {}

                async def model_stream(*_args, **_kwargs):
                    if body:
                        yield StreamEvent("text", body)
                    yield StreamEvent(
                        "terminal_receipt",
                        {
                            "stop_reason": stop_reason,
                            "error_code": "provider_error" if stop_reason == "error" else None,
                            "usage": usage,
                        },
                    )

                def persist(**kwargs):
                    persisted.update(kwargs)
                    return {"message_id": "assistant-1"}

                settings = SimpleNamespace(
                    kb_fast_max_output_tokens=2048,
                    llm_enable_thinking=False,
                )
                target = SimpleNamespace(
                    model_name="deepseek-v4-flash",
                    settings=settings,
                )
                with patch.object(service, "prepare_fast_answer", return_value=prepared), \
                     patch.object(service, "resolve_chat_completion_target", return_value=target), \
                     patch.object(service, "stream_chat_completion_to_target", side_effect=model_stream) as stream, \
                     patch.object(service, "get_settings", return_value=settings), \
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

                self.assertEqual(stream.call_args.kwargs["max_tokens"], 2048)
                self.assertEqual(persisted["status"], expected)
                self.assertEqual(persisted["fallback_reason"], expected)
                self.assertEqual(persisted["final_text"], service.FAST_ANSWER_SAFE_FALLBACK_TEXT)
                self.assertEqual(persisted["grounding"]["status"], "not_used")
                self.assertEqual(persisted["grounding"]["sources"], [])
                if body:
                    self.assertNotIn(body, persisted["final_text"])
                self.assertLess(output.index('"stage": "retrieving"'), output.index('"stage": "generating"'))
                self.assertLess(output.index('"stage": "generating"'), output.index('"stage": "validating"'))
                self.assertLess(output.index('"stage": "validating"'), output.index('"stage": "fallback"'))
                self.assertNotIn("kb_answer_progress", str(persisted.get("prepared", {}).telemetry if isinstance(persisted.get("prepared"), dict) else persisted["prepared"].telemetry))
                self.assertEqual(prepared.telemetry["model_stop_reason"], stop_reason)
                self.assertEqual(prepared.telemetry["provider_completion_tokens"], usage["completion_tokens"])
                self.assertEqual(
                    prepared.telemetry["model_output_truncated"],
                    stop_reason == "length",
                )
                self.assertEqual(
                    prepared.telemetry["model_output_empty"],
                    not body,
                )
                self.assertEqual(
                    prepared.telemetry["effective_thinking_mode"],
                    "provider_default",
                )
                self.assertFalse(prepared.telemetry["thinking_transport_injected"])

    async def test_real_conflict_fails_closed_only_when_adopted(self) -> None:
        from app.llm.chat_stream import StreamEvent
        from app.services import kb_fast_answer_service as service

        prepared = self._prepared([
            _candidate(index=1, doc_id="doc-a", title="同名指南.pdf", page_no=2),
            _candidate(index=2, doc_id="doc-b", title="同名指南.pdf", page_no=2),
            _candidate(index=3, doc_id="doc-c", title="其他指南.pdf", page_no=3),
        ])
        self.assertEqual(len(prepared.conflict_groups), 1)

        async def run(answer: str):
            persisted = {}

            async def model_stream(*_args, **_kwargs):
                yield StreamEvent("text", answer)
                yield StreamEvent("terminal_receipt", {"stop_reason": "stop", "usage": {}})

            def persist(**kwargs):
                persisted.update(kwargs)
                return {"message_id": "assistant-1"}

            with patch.object(service, "prepare_fast_answer", return_value=prepared), \
                 patch.object(service, "resolve_chat_completion_target", return_value=SimpleNamespace(model_name="safe-model")) as resolve, \
                 patch.object(service, "stream_chat_completion_to_target", side_effect=model_stream), \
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
            return persisted, output

        conflict, conflict_output = await run("模型选择了第一份 [1]。")
        self.assertEqual(conflict["status"], "source_conflict")
        self.assertNotIn("模型选择了第一份", conflict["final_text"])
        self.assertIn("内容不同", conflict["final_text"])
        self.assertEqual(len(conflict["grounding"]["sources"]), 2)
        self.assertNotIn("模型选择了第一份", conflict_output)

        safe, safe_output = await run("只采用无关的第三份 [3]。")
        self.assertEqual(safe["status"], "succeeded")
        self.assertEqual(safe["final_text"], "只采用无关的第三份 [1]。")
        self.assertEqual(len(safe["grounding"]["sources"]), 1)
        self.assertIn('0:"', safe_output)


class FastAnswerReleaseReplayTests(unittest.IsolatedAsyncioTestCase):
    def _prepared(
        self,
        *,
        session_id: str,
        candidates: list[dict] | None = None,
        retrieval_status: str = "complete",
    ):
        selected_candidates = candidates if candidates is not None else [_candidate()]
        prepared = prepare_fast_answer(
            object(),
            question="胃溃疡和十二指肠溃疡使用常规剂量PPI时，推荐疗程分别是多少？",
            recent_context=[],
            selected_document_ids=[],
            selected_collection_ids=[],
            session_id=session_id,
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: _bundle(
                selected_candidates,
                retrieval_status=retrieval_status,
            ),
            source_preflight_fn=_navigable_preflight,
        )
        prepared.revalidate_sources_before_release = True
        return prepared

    @staticmethod
    def _settings():
        return SimpleNamespace(
            kb_fast_max_output_tokens=4096,
            kb_fast_validated_replay_cache_enabled=True,
            kb_fast_validated_replay_cache_ttl_seconds=86400,
            kb_fast_model_config_version="deepseek-v4-flash-thinking-v1",
            llm_enable_thinking=False,
        )

    @classmethod
    def _target(cls):
        return SimpleNamespace(
            model_name="deepseek-v4-flash",
            api_base="https://provider.example/v1",
            registry_mode="true",
            settings=cls._settings(),
            resolved=SimpleNamespace(
                provider_id="provider-1",
                api_base_fingerprint="a" * 64,
                config_version=7,
            ),
        )

    async def _run(
        self,
        *,
        session_id: str,
        load_result,
        model_text: str = "胃溃疡4周，十二指肠溃疡2周 [1]。",
        stop_reason: str = "stop",
        bypass: bool = False,
        prepared=None,
        revalidate_result=(True, {}),
        audit_drift=(False, "matched"),
    ):
        from app.llm.chat_stream import StreamEvent
        from app.services import kb_fast_answer_service as service

        prepared = prepared or self._prepared(session_id=session_id)
        persisted = {}
        stored = {}

        async def model_stream(*_args, **_kwargs):
            if model_text:
                yield StreamEvent("text", model_text)
            yield StreamEvent(
                "terminal_receipt",
                {
                    "audit_call_id": "audit-1",
                    "stop_reason": stop_reason,
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                },
            )

        async def store(fingerprint, value):
            stored["fingerprint"] = fingerprint
            stored["value"] = value
            return True

        def persist(**kwargs):
            persisted.update(kwargs)
            return {"message_id": f"assistant-{session_id}"}

        with patch.object(service, "prepare_fast_answer", return_value=prepared), \
             patch.object(service, "resolve_chat_completion_target", return_value=self._target()), \
             patch.object(service, "stream_chat_completion_to_target", side_effect=model_stream) as model, \
             patch.object(service, "load_release_validated_answer", AsyncMock(return_value=load_result)) as load, \
             patch.object(service, "store_release_validated_answer", side_effect=store) as cache_store, \
             patch.object(service, "delete_release_validated_answer", AsyncMock(return_value=True)) as delete, \
             patch.object(service, "_revalidate_candidate_sources", side_effect=revalidate_result if isinstance(revalidate_result, list) else None, return_value=revalidate_result if not isinstance(revalidate_result, list) else None) as revalidate, \
             patch.object(service, "_model_audit_drift", return_value=audit_drift), \
             patch.object(service, "get_settings", return_value=self._settings()), \
             patch.object(service, "_persisted_fast_answer", side_effect=persist):
            output = "".join([
                chunk async for chunk in service.stream_fast_answer(
                    session_id=session_id,
                    source_user_message_id=f"user-{session_id}",
                    question=prepared.question,
                    recent_context=[],
                    selected_document_ids=[],
                    selected_collection_ids=[],
                    actor_user_id="user-1",
                    answer_mode="fast_answer",
                    model_name=None,
                    bypass_validated_replay=bypass,
                )
            ])
        return SimpleNamespace(
            prepared=prepared,
            persisted=persisted,
            stored=stored,
            output=output,
            model_calls=model.call_count,
            load_calls=load.call_count,
            store_calls=cache_store.call_count,
            delete_calls=delete.call_count,
            revalidate_calls=revalidate.call_count,
        )

    async def test_cold_success_then_new_chat_hit_uses_current_sources_and_no_model(self) -> None:
        cold = await self._run(session_id="cold", load_result=(None, "miss"))
        self.assertEqual(cold.model_calls, 1)
        self.assertEqual(cold.persisted["status"], "succeeded")
        self.assertEqual(cold.store_calls, 1)
        cached_json = json.dumps(cold.stored["value"], ensure_ascii=False)
        self.assertNotIn(cold.prepared.run_id, cached_json)
        self.assertNotIn("source_ref", cached_json)
        self.assertNotIn("grounding", cached_json)
        self.assertNotIn("message_id", cached_json)
        self.assertNotIn("rank", cached_json)

        hit = await self._run(
            session_id="hit",
            load_result=(cold.stored["value"], "loaded"),
        )
        self.assertEqual(hit.model_calls, 0)
        self.assertEqual(hit.store_calls, 0)
        self.assertEqual(hit.revalidate_calls, 1)
        self.assertTrue(hit.prepared.telemetry["cache_hit"])
        self.assertTrue(hit.prepared.telemetry["replay_lookup_attempted"])
        self.assertTrue(hit.prepared.telemetry["replay_eligible"])
        self.assertTrue(hit.prepared.telemetry["replay_cache_hit"])
        self.assertIsNone(hit.prepared.telemetry["replay_ineligible_reason"])
        self.assertEqual(hit.prepared.telemetry["model_invocation_count"], 0)
        self.assertEqual(hit.persisted["status"], "succeeded")
        self.assertEqual(hit.persisted["final_text"], cold.persisted["final_text"])
        self.assertNotEqual(
            hit.prepared.candidates[0].source_ref,
            cold.prepared.candidates[0].source_ref,
        )
        self.assertEqual(
            hit.persisted["grounding"]["sources"][0]["source_ref"],
            hit.prepared.candidates[0].source_ref,
        )
        self.assertNotEqual(
            hit.persisted["grounding"]["sources"][0]["source_ref"],
            cold.persisted["grounding"]["sources"][0]["source_ref"],
        )

    async def test_non_adopted_candidate_order_variance_still_hits(self) -> None:
        first = _candidate(index=1, chunk_id="adopted")
        second = _candidate(index=2, doc_id="doc-2", chunk_id="unused-2")
        third = _candidate(index=3, doc_id="doc-3", chunk_id="unused-3")
        cold = await self._run(
            session_id="order-cold",
            load_result=(None, "miss"),
            prepared=self._prepared(
                session_id="order-cold",
                candidates=[first, second, third],
            ),
            model_text="采用第一条 [1]。",
        )
        varied = self._prepared(
            session_id="order-varied",
            candidates=[first, third, second],
        )
        hit = await self._run(
            session_id="order-varied",
            load_result=(cold.stored["value"], "loaded"),
            prepared=varied,
        )
        self.assertEqual(hit.model_calls, 0)
        self.assertTrue(hit.prepared.telemetry["replay_eligible"])
        self.assertTrue(hit.prepared.telemetry["replay_cache_hit"])
        self.assertEqual(hit.persisted["final_text"], "采用第一条 [1]。")
        self.assertEqual(
            hit.persisted["grounding"]["sources"][0]["chunk_id"],
            "adopted",
        )

    async def test_adopted_rank_variance_hits_and_remaps_current_source(self) -> None:
        first = _candidate(index=1, chunk_id="unused")
        adopted = _candidate(index=2, doc_id="doc-2", chunk_id="adopted")
        cold = await self._run(
            session_id="rank-cold",
            load_result=(None, "miss"),
            prepared=self._prepared(
                session_id="rank-cold",
                candidates=[first, adopted],
            ),
            model_text="采用第二条 [2]。",
        )
        varied = self._prepared(
            session_id="rank-varied",
            candidates=[adopted, first],
        )
        hit = await self._run(
            session_id="rank-varied",
            load_result=(cold.stored["value"], "loaded"),
            prepared=varied,
        )
        self.assertEqual(hit.model_calls, 0)
        self.assertEqual(hit.persisted["final_text"], "采用第二条 [1]。")
        self.assertEqual(
            hit.persisted["grounding"]["sources"][0]["chunk_id"],
            "adopted",
        )
        self.assertEqual(
            hit.persisted["grounding"]["sources"][0]["source_ref"],
            varied.candidates[0].source_ref,
        )

    async def test_missing_adopted_evidence_is_true_miss_and_calls_model(self) -> None:
        first = _candidate(index=1, chunk_id="unused")
        adopted = _candidate(index=2, doc_id="doc-2", chunk_id="adopted")
        cold = await self._run(
            session_id="missing-cold",
            load_result=(None, "miss"),
            prepared=self._prepared(
                session_id="missing-cold",
                candidates=[first, adopted],
            ),
            model_text="采用第二条 [2]。",
        )
        current = self._prepared(
            session_id="missing-current",
            candidates=[first, _candidate(index=3, doc_id="doc-3")],
        )
        miss = await self._run(
            session_id="missing-current",
            load_result=(cold.stored["value"], "loaded"),
            prepared=current,
            model_text="当前证据 [1]。",
        )
        self.assertEqual(miss.model_calls, 1)
        self.assertEqual(miss.delete_calls, 1)
        self.assertFalse(miss.prepared.telemetry["replay_eligible"])
        self.assertFalse(miss.prepared.telemetry["replay_cache_hit"])
        self.assertEqual(
            miss.prepared.telemetry["replay_ineligible_reason"],
            "adopted_evidence_not_current",
        )

    async def test_adopted_evidence_hash_change_is_true_miss(self) -> None:
        adopted = _candidate(index=1, chunk_id="adopted")
        cold = await self._run(
            session_id="hash-cold",
            load_result=(None, "miss"),
            prepared=self._prepared(
                session_id="hash-cold",
                candidates=[adopted],
            ),
        )
        changed = _candidate(
            index=1,
            chunk_id="adopted",
            evidence_hash="sha256:" + "f" * 64,
        )
        current = self._prepared(
            session_id="hash-current",
            candidates=[changed],
        )
        miss = await self._run(
            session_id="hash-current",
            load_result=(cold.stored["value"], "loaded"),
            prepared=current,
        )
        self.assertEqual(miss.model_calls, 1)
        self.assertFalse(miss.prepared.telemetry["replay_eligible"])
        self.assertEqual(
            miss.prepared.telemetry["replay_ineligible_reason"],
            "adopted_evidence_not_current",
        )

    async def test_retrieval_error_is_not_replay_eligible_or_model_backed(self) -> None:
        failed = await self._run(
            session_id="retrieval-error",
            load_result=(None, "should-not-load"),
            prepared=self._prepared(
                session_id="retrieval-error",
                candidates=[],
                retrieval_status="failed",
            ),
        )
        self.assertEqual(failed.load_calls, 0)
        self.assertEqual(failed.model_calls, 0)
        self.assertEqual(failed.persisted["status"], "retrieval_error")
        self.assertFalse(failed.prepared.telemetry["replay_lookup_attempted"])
        self.assertFalse(failed.prepared.telemetry["replay_eligible"])
        self.assertTrue(failed.prepared.telemetry["retrieval_error_before_replay"])
        self.assertEqual(
            failed.prepared.telemetry["replay_ineligible_reason"],
            "retrieval_error_before_replay",
        )

    async def test_invalid_cached_citation_is_deleted_then_current_model_runs(self) -> None:
        cold = await self._run(session_id="cold-invalid", load_result=(None, "miss"))
        invalid = dict(cold.stored["value"])
        invalid["final_text"] = "失效正文 [9]。"
        invalid["final_text_hash"] = __import__("hashlib").sha256(
            invalid["final_text"].encode("utf-8")
        ).hexdigest()
        recovered = await self._run(
            session_id="recovered",
            load_result=(invalid, "loaded"),
        )
        self.assertEqual(recovered.delete_calls, 1)
        self.assertEqual(recovered.model_calls, 1)
        self.assertEqual(recovered.persisted["status"], "succeeded")
        self.assertNotIn("失效正文", recovered.output)

    async def test_redis_unavailable_is_a_normal_cache_miss(self) -> None:
        from app.services import kb_fast_answer_service as service

        with patch.object(
            service,
            "_release_replay_redis_client",
            side_effect=OSError("redis unavailable"),
        ):
            self.assertEqual(
                await service.load_release_validated_answer("a" * 64),
                (None, "unavailable"),
            )
        result = await self._run(
            session_id="redis-down",
            load_result=(None, "unavailable"),
        )
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(result.persisted["status"], "succeeded")
        self.assertEqual(result.prepared.telemetry["cache_lookup_status"], "unavailable")

    async def test_bypass_failure_preserves_existing_successful_entry(self) -> None:
        result = await self._run(
            session_id="bypass",
            load_result=(None, "should-not-load"),
            stop_reason="length",
            bypass=True,
        )
        self.assertEqual(result.load_calls, 0)
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(result.store_calls, 0)
        self.assertEqual(result.delete_calls, 0)
        self.assertEqual(result.persisted["status"], "generation_incomplete")

    async def test_bypass_success_replaces_the_same_fingerprint(self) -> None:
        result = await self._run(
            session_id="bypass-success",
            load_result=(None, "should-not-load"),
            bypass=True,
        )
        self.assertEqual(result.load_calls, 0)
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(result.store_calls, 1)
        self.assertEqual(
            result.stored["fingerprint"],
            result.prepared.telemetry["cache_fingerprint"],
        )

    async def test_cached_source_revalidation_failure_deletes_and_calls_model(self) -> None:
        cold = await self._run(session_id="source-cold", load_result=(None, "miss"))
        recovered = await self._run(
            session_id="source-recovered",
            load_result=(cold.stored["value"], "loaded"),
            revalidate_result=[
                (False, {"source_stale": 1}),
                (True, {}),
            ],
        )
        self.assertEqual(recovered.delete_calls, 1)
        self.assertEqual(recovered.model_calls, 1)
        self.assertEqual(recovered.revalidate_calls, 2)
        self.assertEqual(recovered.persisted["status"], "succeeded")

    async def test_explicit_model_audit_drift_answers_but_does_not_cache(self) -> None:
        result = await self._run(
            session_id="drift",
            load_result=(None, "miss"),
            audit_drift=(True, "audit_mismatch:model_name"),
        )
        self.assertEqual(result.persisted["status"], "succeeded")
        self.assertTrue(result.prepared.telemetry["model_config_drift"])
        self.assertEqual(result.store_calls, 0)

    async def test_non_release_results_never_enter_cache(self) -> None:
        for stop_reason, text, expected in (
            ("length", "截断 [1]。", "generation_incomplete"),
            ("error", "错误 [1]。", "model_error"),
            ("stop", "没有引用。", "citation_missing"),
            ("stop", "未知 [9]。", "citation_invalid"),
        ):
            with self.subTest(expected=expected):
                result = await self._run(
                    session_id=f"failure-{expected}",
                    load_result=(None, "miss"),
                    model_text=text,
                    stop_reason=stop_reason,
                )
                self.assertEqual(result.persisted["status"], expected)
                self.assertEqual(result.store_calls, 0)

        conflict_prepared = prepare_fast_answer(
            object(),
            question="冲突问题",
            recent_context=[],
            selected_document_ids=[],
            selected_collection_ids=[],
            session_id="conflict",
            actor_user_id="user-1",
            rerank_mode="off",
            search_fn=lambda _conn, **_kwargs: _bundle(
                [
                    _candidate(index=1, doc_id="doc-a", title="同名.pdf", page_no=2),
                    _candidate(index=2, doc_id="doc-b", title="同名.pdf", page_no=2),
                ]
            ),
            source_preflight_fn=_navigable_preflight,
        )
        conflict_prepared.revalidate_sources_before_release = True
        conflict = await self._run(
            session_id="conflict",
            load_result=(None, "miss"),
            model_text="采用第一份 [1]。",
            prepared=conflict_prepared,
        )
        self.assertEqual(conflict.persisted["status"], "source_conflict")
        self.assertEqual(conflict.store_calls, 0)

    async def test_concurrent_cache_sets_publish_only_complete_json_values(self) -> None:
        from app.services import kb_fast_answer_service as service

        cold = await self._run(session_id="concurrent", load_result=(None, "miss"))
        client = SimpleNamespace(
            set=AsyncMock(return_value=True),
            aclose=AsyncMock(return_value=None),
        )
        with patch.object(service, "_release_replay_redis_client", return_value=client), \
             patch.object(service, "get_settings", return_value=self._settings()):
            results = await asyncio.gather(
                service.store_release_validated_answer(
                    cold.stored["fingerprint"], cold.stored["value"]
                ),
                service.store_release_validated_answer(
                    cold.stored["fingerprint"], cold.stored["value"]
                ),
            )
        self.assertEqual(results, [True, True])
        self.assertEqual(client.set.call_count, 2)
        for call in client.set.call_args_list:
            payload = json.loads(call.args[1])
            self.assertEqual(payload["schema_version"], service.RELEASE_REPLAY_CACHE_VALUE_VERSION)
            self.assertEqual(payload["final_text"], cold.persisted["final_text"])
            self.assertTrue(payload["adopted_evidence"])


class FastAnswerApiIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_owned_session_rejects_before_fast_write_or_retrieval(self) -> None:
        from app.api.v1.chat import api_fast_answer
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import FastAnswerRequest
        from app.services import kb_fast_answer_service as service
        from fastapi import HTTPException

        conn = MagicMock()
        get_conn = MagicMock()
        get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        get_conn.return_value.__exit__ = MagicMock(return_value=False)
        with patch(
            "app.api.v1.chat.get_settings",
            return_value=SimpleNamespace(kb_fast_answer_enabled=True),
        ), patch("app.api.v1.chat.get_conn", get_conn), patch(
            "app.api.v1.chat._require_session_owner",
            return_value={
                "session_id": "chat-1",
                "runtime_kind": "pi_v1",
                "session_type": "chat",
            },
        ), patch("app.api.v1.chat.append_message") as append, patch.object(
            service,
            "stream_fast_answer",
        ) as stream:
            with self.assertRaises(HTTPException) as raised:
                await api_fast_answer(
                    "chat-1",
                    FastAnswerRequest(question="问题", session_id="chat-1"),
                    CurrentUser("user-1", "member", "User", "debug"),
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, "chat_session_fast_answer_not_allowed")
        append.assert_not_called()
        stream.assert_not_called()

    async def test_disabled_fast_answer_rejects_before_session_or_runtime_work(self) -> None:
        from app.api.v1.chat import api_fast_answer
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import FastAnswerRequest
        from fastapi import HTTPException

        request = FastAnswerRequest(question="问题", session_id="session-1")
        conn = MagicMock()
        get_conn = MagicMock()
        get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        get_conn.return_value.__exit__ = MagicMock(return_value=False)
        with patch(
            "app.api.v1.chat.get_settings",
            return_value=SimpleNamespace(kb_fast_answer_enabled=False),
        ), patch("app.api.v1.chat.get_conn", get_conn), patch(
            "app.api.v1.chat._require_session_owner",
            return_value={
                "session_id": "session-1",
                "runtime_kind": "legacy",
                "session_type": "knowledge_query",
            },
        ), patch("app.api.v1.chat.append_message") as append, patch(
            "app.services.kb_fast_answer_service.stream_fast_answer",
        ) as stream:
            with self.assertRaises(HTTPException) as raised:
                await api_fast_answer(
                    "session-1",
                    request,
                    CurrentUser("user-1", "member", "User", "debug"),
                )

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail, "kb_fast_answer_disabled")
        get_conn.assert_called_once()
        append.assert_not_called()
        stream.assert_not_called()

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
            bypass_validated_replay=True,
        )
        session = {
            "session_id": "session-1",
            "runtime_kind": "legacy",
            "runtime_lifecycle_state": "open",
            "session_type": "knowledge_query",
            "status": "active",
            "message_count": 2,
            "model_name": "safe-model",
        }

        with patch(
            "app.api.v1.chat.get_settings",
            return_value=SimpleNamespace(kb_fast_answer_enabled=True),
        ), patch("app.api.v1.chat.get_conn", get_conn), \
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
        self.assertTrue(captured["bypass_validated_replay"])
        self.assertFalse(captured["actor_is_admin"])

    async def test_disabled_fast_feature_keeps_evidence_first_available(self) -> None:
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
            yield '0:"evidence"\n'

        session = {
            "session_id": "session-1",
            "title": "新对话",
            "runtime_kind": "pi_v1",
            "runtime_lifecycle_state": "open",
            "session_type": None,
            "status": "active",
            "message_count": 2,
            "model_name": "safe-model",
        }
        with patch(
            "app.api.v1.chat.get_settings",
            return_value=SimpleNamespace(kb_fast_answer_enabled=False),
        ), patch("app.api.v1.chat.get_conn", get_conn), patch(
            "app.api.v1.chat._require_session_owner",
            return_value=session,
        ), patch(
            "app.api.v1.chat.append_message",
            return_value={"message_id": "user-message-1"},
        ), patch.object(
            service,
            "stream_fast_answer",
            side_effect=direct_stream,
        ):
            response = await api_fast_answer(
                "session-1",
                FastAnswerRequest(
                    question="原文",
                    session_id="session-1",
                    answer_mode="evidence_first",
                ),
                CurrentUser("user-1", "member", "User", "debug"),
            )
            body = "".join([chunk async for chunk in response.body_iterator])

        self.assertIn("evidence", body)
        self.assertEqual(captured["answer_mode"], "evidence_first")

    async def test_first_fast_turn_schedules_local_title_without_llm_title(self) -> None:
        from app.api.v1.chat import api_fast_answer
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import FastAnswerRequest
        from app.services import chat_service, kb_fast_answer_service as service

        conn = MagicMock()
        get_conn = MagicMock()
        get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        get_conn.return_value.__exit__ = MagicMock(return_value=False)
        executor = MagicMock()

        async def direct_stream(**_kwargs):
            yield '0:"direct"\n'
            yield 'd:{"finishReason":"stop"}\n'

        request = FastAnswerRequest(question="  首个问题？ ", session_id="session-1")
        session = {
            "session_id": "session-1",
            "title": "新对话",
            "runtime_kind": "pi_v1",
            "runtime_lifecycle_state": "open",
            "session_type": None,
            "status": "active",
            "message_count": 0,
            "model_name": "safe-model",
        }

        with patch(
            "app.api.v1.chat.get_settings",
            return_value=SimpleNamespace(kb_fast_answer_enabled=True),
        ), patch("app.api.v1.chat.get_conn", get_conn), patch(
            "app.api.v1.chat._require_session_owner",
            return_value=session,
        ), patch(
            "app.api.v1.chat.append_message",
            return_value={"message_id": "user-message-1"},
        ), patch.object(
            service,
            "stream_fast_answer",
            side_effect=direct_stream,
        ), patch(
            "app.api.v1.chat.asyncio.get_running_loop",
            return_value=SimpleNamespace(run_in_executor=executor),
        ), patch(
            "app.services.chat_service.auto_generate_title",
        ) as auto_title:
            response = await api_fast_answer(
                "session-1",
                request,
                CurrentUser("user-1", "member", "User", "debug"),
            )
            body = "".join([chunk async for chunk in response.body_iterator])

        self.assertIn("direct", body)
        executor.assert_called_once_with(
            None,
            chat_service.update_fast_chat_title_if_default,
            "session-1",
            "首个问题？",
        )
        auto_title.assert_not_called()

    async def test_explicit_fast_session_title_is_not_overwritten(self) -> None:
        from app.api.v1.chat import api_fast_answer
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import FastAnswerRequest
        from app.services import kb_fast_answer_service as service

        conn = MagicMock()
        get_conn = MagicMock()
        get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        get_conn.return_value.__exit__ = MagicMock(return_value=False)
        executor = MagicMock()

        async def direct_stream(**_kwargs):
            yield '0:"direct"\n'

        session = {
            "session_id": "session-1",
            "title": "用户指定标题",
            "runtime_kind": "pi_v1",
            "runtime_lifecycle_state": "open",
            "session_type": None,
            "status": "active",
            "message_count": 0,
            "model_name": "safe-model",
        }
        with patch(
            "app.api.v1.chat.get_settings",
            return_value=SimpleNamespace(kb_fast_answer_enabled=True),
        ), patch("app.api.v1.chat.get_conn", get_conn), patch(
            "app.api.v1.chat._require_session_owner",
            return_value=session,
        ), patch(
            "app.api.v1.chat.append_message",
            return_value={"message_id": "user-message-1"},
        ), patch.object(
            service,
            "stream_fast_answer",
            side_effect=direct_stream,
        ), patch(
            "app.api.v1.chat.asyncio.get_running_loop",
            return_value=SimpleNamespace(run_in_executor=executor),
        ):
            response = await api_fast_answer(
                "session-1",
                FastAnswerRequest(question="问题", session_id="session-1"),
                CurrentUser("user-1", "member", "User", "debug"),
            )
            _ = "".join([chunk async for chunk in response.body_iterator])

        executor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
