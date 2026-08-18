"""Generic (non-Default) tool_runtime grounding: private `[[source:<ref>]]` markers.

A generic skill cites by opaque `source_ref`, so three things have to hold at
finalize time:

1. a ref this run actually minted is adopted into `knowledge_grounding`;
2. a ref minted by a *different* registry never resolves here, even though it is
   syntactically valid — it is rejected as cross-registry;
3. every marker is erased from the answer before the visible-title audit runs, so
   the audit sees the same clean text a user would, and no internal marker can
   survive into a stored answer or an export;
4. this run's `search_skill_kb` attempts are what the status is resolved from, so
   an empty search reads as `unavailable` and a failed one as `error` instead of
   collapsing into `not_used`.

Pure unit test: it drives the same two calls the runtime finalize block makes, with
no sandbox, DB or LLM.
"""
from __future__ import annotations

import unittest

from app.services.deep_agent_tool_runtime_service import (
    _build_generic_kb_receipt_minter,
)
from app.services.knowledge_source_projection_service import (
    SCOPE_SKILL_KB,
    HostReceiptRegistry,
    project_marker_citations,
)
from app.services.tool_runtime.kb_citation_audit import (
    KB_CITATION_UNVERIFIED_WARNING,
    audit_kb_citations,
    record_kb_search_accesses,
)

_TITLE = "抗菌药物临床应用指导原则"
_FAKE_TITLE = "根本不存在的院内规范"


def _registry(request_id: str = "run-generic") -> HostReceiptRegistry:
    return HostReceiptRegistry(
        request_id=request_id,
        scope=SCOPE_SKILL_KB,
        run_id=request_id,
    )


def _hit(**overrides) -> dict:
    hit = {
        "doc_id": "doc-1",
        "doc_title": _TITLE,
        "source_chunk_id": "chunk-1",
        "parse_run_id": "parse-1",
        "projection_id": "projection-1",
        "page_no": 7,
        "text": "围术期预防用药疗程一般不超过 24 小时。",
        "evidence_text_hash": "e" * 64,
    }
    hit.update(overrides)
    return hit


def _audit_events(*hits: dict) -> list[dict]:
    return [
        {
            "status": "success",
            "results": [
                {"doc_title": hit.get("doc_title"), "page_no": hit.get("page_no")}
                for hit in hits
            ],
        }
    ]


def _finalize(registry: HostReceiptRegistry, text: str, audit_events: list[dict]):
    """Mirror of the generic finalize order: accesses, markers, then title audit."""
    kb_accessed = record_kb_search_accesses(registry, audit_events)
    display_text, grounding, trace = project_marker_citations(registry, text)
    outcome = audit_kb_citations(display_text, audit_events)
    published = grounding if (registry.receipts or kb_accessed) else None
    return outcome, grounding, trace, published


class GenericKbMarkerGroundingTest(unittest.TestCase):
    def test_minter_returns_opaque_ref_without_leaking_host_identity(self):
        registry = _registry()
        ref = _build_generic_kb_receipt_minter(registry)(_hit())
        self.assertTrue(ref)
        self.assertNotIn("doc-1", ref)
        self.assertNotIn("chunk-1", ref)
        self.assertEqual(len(registry.receipts), 1)

    def test_seed_hit_uses_gateway_exact_scope_without_inventing_parse_identity(self):
        registry = _registry()
        hit = _hit(
            doc_id="seed-doc",
            source_chunk_id="seed-chunk",
            parse_run_id="",
            projection_id="",
            exact_evidence_scope={
                "doc_id": "seed-doc",
                "retrieval_tier": "seed",
                "lifecycle_identity": "seed-v1",
                "lifecycle_hash": "sha256:" + "f" * 64,
            },
        )

        ref = _build_generic_kb_receipt_minter(registry)(hit)

        self.assertTrue(ref)
        receipt = registry.receipts[0]
        self.assertEqual(receipt.retrieval_tier, "seed")
        self.assertIsNone(receipt.parse_run_id)
        self.assertIsNone(receipt.projection_id)

    def test_incomplete_hit_stays_uncitable(self):
        registry = _registry()
        mint = _build_generic_kb_receipt_minter(registry)
        no_doc_id = _hit(file_id="file-1")
        no_doc_id.pop("doc_id")
        self.assertIsNone(mint(no_doc_id))
        self.assertIsNone(mint(_hit(doc_title="")))
        no_chunk = _hit()
        no_chunk.pop("source_chunk_id")
        self.assertIsNone(mint(no_chunk))
        self.assertEqual(registry.receipts, ())

    def test_legal_marker_is_adopted_and_erased_from_the_answer(self):
        registry = _registry()
        hit = _hit()
        ref = _build_generic_kb_receipt_minter(registry)(hit)

        outcome, grounding, trace, _published = _finalize(
            registry,
            f"预防用药疗程不应超过 24 小时。[[source:{ref}]]",
            _audit_events(hit),
        )

        self.assertNotIn("[[source:", outcome.new_text)
        self.assertNotIn(ref, outcome.new_text)
        self.assertEqual(outcome.new_text, "预防用药疗程不应超过 24 小时。")
        self.assertEqual(outcome.warnings, [])

        self.assertEqual(grounding["status"], "used")
        self.assertEqual(grounding["scope"], SCOPE_SKILL_KB)
        self.assertEqual(len(grounding["sources"]), 1)
        source = grounding["sources"][0]
        self.assertEqual(source["document_id"], "doc-1")
        self.assertEqual(source["document_name"], _TITLE)
        self.assertEqual(source["chunk_id"], "chunk-1")
        self.assertEqual(source["page_no"], 7)
        self.assertEqual(source["runtime_owner"], "tool_runtime")
        self.assertEqual(source["evidence_text_hash"], "e" * 64)
        self.assertEqual(trace["adopted_source_count"], 1)
        self.assertEqual(trace["rejected_citations"], [])

    def test_foreign_marker_is_rejected_and_still_erased(self):
        """A ref minted by another run is syntactically fine but must not resolve."""
        other = _registry("run-other")
        foreign_ref = _build_generic_kb_receipt_minter(other)(_hit())

        registry = _registry()
        hit = _hit()
        _build_generic_kb_receipt_minter(registry)(hit)

        outcome, grounding, trace, _published = _finalize(
            registry,
            f"预防用药疗程不应超过 24 小时。[[source:{foreign_ref}]]",
            _audit_events(hit),
        )

        # Erased even though it was rejected: no internal marker reaches a user.
        self.assertNotIn("[[source:", outcome.new_text)
        self.assertNotIn(foreign_ref, outcome.new_text)

        # Receipts were served but nothing was adopted, so no source is displayed.
        self.assertEqual(grounding["sources"], [])
        self.assertEqual(grounding["status"], "not_used")
        self.assertEqual(trace["served_source_count"], 1)
        self.assertEqual(trace["adopted_source_count"], 0)
        self.assertEqual(
            [item["reason"] for item in trace["rejected_citations"]],
            ["cross_registry_source_ref"],
        )

    def test_unknown_ref_is_rejected_separately_from_a_foreign_one(self):
        """A ref that is not even well-formed is `unknown`, not `cross_registry`."""
        registry = _registry()
        hit = _hit()
        _build_generic_kb_receipt_minter(registry)(hit)

        outcome, grounding, trace, _published = _finalize(
            registry,
            "预防用药疗程不应超过 24 小时。[[source:made_up_ref]]",
            _audit_events(hit),
        )
        self.assertNotIn("[[source:", outcome.new_text)
        self.assertEqual(grounding["sources"], [])
        self.assertEqual(
            [item["reason"] for item in trace["rejected_citations"]],
            ["unknown_source_ref"],
        )

    def test_markers_are_stripped_before_the_fake_title_audit_runs(self):
        """The title audit must see clean text: it strips the invented 《…》 only."""
        registry = _registry()
        hit = _hit()
        ref = _build_generic_kb_receipt_minter(registry)(hit)

        answer = (
            f"预防用药疗程不应超过 24 小时。[[source:{ref}]]\n"
            f"依据：《{_FAKE_TITLE}》第 9 页"
        )
        outcome, grounding, _trace, _published = _finalize(
            registry, answer, _audit_events(hit)
        )

        self.assertNotIn("[[source:", outcome.new_text)
        self.assertNotIn(ref, outcome.new_text)
        # The fabricated visible citation is removed and flagged...
        self.assertNotIn(_FAKE_TITLE, outcome.new_text)
        self.assertEqual(outcome.warnings, [KB_CITATION_UNVERIFIED_WARNING])
        # ...while the marker-based grounding, which is independent of the visible
        # citation, still reports the source the host really served.
        self.assertEqual(
            [source["document_name"] for source in grounding["sources"]], [_TITLE]
        )

    def test_empty_search_reports_unavailable_with_no_sources(self):
        """Searched, nothing served: `unavailable`, not the ambiguous `not_used`."""
        registry = _registry()

        outcome, grounding, _trace, published = _finalize(
            registry,
            "知识库中没有查到相关规范，以下为一般性说明。",
            [{"query": "围术期", "status": "empty", "total": 0}],
        )

        self.assertEqual(outcome.warnings, [])
        self.assertIs(published, grounding)
        # Exact public shape: three keys, no diagnostics leaked into the payload.
        self.assertEqual(sorted(grounding), ["scope", "sources", "status"])
        self.assertEqual(grounding["status"], "unavailable")
        self.assertEqual(grounding["scope"], SCOPE_SKILL_KB)
        self.assertEqual(grounding["sources"], [])

    def test_failed_search_reports_error(self):
        registry = _registry()

        _outcome, grounding, _trace, published = _finalize(
            registry,
            "检索失败，以下内容未经知识库核验。",
            [{"query": "围术期", "status": "error", "error": "search_error"}],
        )

        self.assertIs(published, grounding)
        self.assertEqual(sorted(grounding), ["scope", "sources", "status"])
        self.assertEqual(grounding["status"], "error")
        self.assertEqual(grounding["sources"], [])

    def test_error_outranks_empty_when_both_happened(self):
        registry = _registry()

        _outcome, grounding, _trace, _published = _finalize(
            registry,
            "两次检索都没有可用依据。",
            [
                {"query": "a", "status": "empty", "total": 0},
                {"query": "b", "status": "error", "error": "search_error"},
            ],
        )
        self.assertEqual(grounding["status"], "error")

    def test_search_accesses_are_recorded_once(self):
        """A second finalize pass must not inflate the attempt counts."""
        registry = _registry()
        events = [{"query": "a", "status": "empty", "total": 0}]

        self.assertTrue(record_kb_search_accesses(registry, events))
        self.assertTrue(record_kb_search_accesses(registry, events))
        self.assertEqual(registry.access_counts()["attempts"], 1)

    def test_run_that_never_searched_publishes_nothing(self):
        registry = _registry()

        _outcome, grounding, _trace, published = _finalize(
            registry, "这是一个不需要知识库的回答。", []
        )
        self.assertIsNone(published)
        self.assertEqual(grounding["status"], "not_used")
        self.assertEqual(grounding["sources"], [])

    def test_served_but_unadopted_still_reports_not_used(self):
        """Recording accesses must not turn a served-but-unused run into `unavailable`."""
        registry = _registry()
        hit = _hit()
        _build_generic_kb_receipt_minter(registry)(hit)

        _outcome, grounding, trace, published = _finalize(
            registry, "无引用作答。", _audit_events(hit)
        )
        self.assertIs(published, grounding)
        self.assertEqual(grounding["status"], "not_used")
        self.assertEqual(grounding["sources"], [])
        self.assertEqual(trace["served_source_count"], 1)
        self.assertEqual(trace["access"]["success"], 1)

    def test_answer_without_markers_reports_no_adopted_source(self):
        registry = _registry()
        hit = _hit()
        _build_generic_kb_receipt_minter(registry)(hit)

        outcome, grounding, trace, _published = _finalize(
            registry, "预防用药疗程不应超过 24 小时。", _audit_events(hit)
        )
        self.assertEqual(outcome.new_text, "预防用药疗程不应超过 24 小时。")
        self.assertEqual(grounding["status"], "not_used")
        self.assertEqual(grounding["sources"], [])
        self.assertEqual(trace["rejected_citations"], [])


if __name__ == "__main__":
    unittest.main()
