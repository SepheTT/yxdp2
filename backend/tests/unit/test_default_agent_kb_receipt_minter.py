"""Identity rules of the Default Agent KB receipt minter.

A projected `document_id` is later re-opened (and ACL-checked) by the grounding
resolver, so it must be a real KB document id. These tests pin the three ways
that can go wrong: substituting a different identifier space (`file_id`),
collapsing same-titled documents or wrong pages onto one receipt, and failing to
project a legitimately audited hit.
"""
from __future__ import annotations

import unittest

from app.services.deep_agent_tool_runtime_service import (
    _build_default_agent_kb_receipt_minter,
)
from app.services.document_dual_layer_rag_service import _normalize_hit
from app.services.knowledge_source_projection_service import (
    SCOPE_SYSTEM_KB,
    HostReceiptRegistry,
    project_marker_citations,
)
from app.services.tool_runtime.kb_citation_audit import (
    AuditOutcome,
    audit_kb_citations,
    project_audited_kb_citations,
)

_TITLE = "PPI 临床应用指导原则"


def _registry() -> HostReceiptRegistry:
    return HostReceiptRegistry(
        request_id="run-minter",
        scope=SCOPE_SYSTEM_KB,
        run_id="run-minter",
    )


def _hit(**overrides) -> dict:
    hit = {
        "doc_id": "doc-1",
        "doc_title": _TITLE,
        "source_chunk_id": "chunk-1",
        "parse_run_id": "parse-1",
        "projection_id": "projection-1",
        "page_no": 3,
        "text": "质子泵抑制剂的适应症……",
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


def _answer(page_no: int | None = 3) -> str:
    page = f"第 {page_no} 页" if page_no is not None else ""
    return f"建议按指南给药。来源：《{_TITLE}》{page}"


class DefaultAgentKbReceiptMinterTest(unittest.TestCase):
    def test_served_excerpt_overrides_raw_text_without_changing_evidence_hash(self):
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        source_ref = mint(_hit(
            text="raw canonical chunk text",
            _served_excerpt="model visible served excerpt",
            evidence_text_hash="f" * 64,
        ))

        receipt = registry.get(source_ref)
        self.assertEqual(receipt.excerpt, "model visible served excerpt")
        self.assertEqual(receipt.evidence_text_hash, "f" * 64)

    def test_missing_served_excerpt_preserves_legacy_default_agent_minter(self):
        registry = _registry()
        source_ref = _build_default_agent_kb_receipt_minter(registry)(_hit(text="legacy raw"))
        self.assertEqual(registry.get(source_ref).excerpt, "legacy raw")

    def test_gateway_candidate_promotes_canonical_doc_and_uses_exact_scope_only(self):
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        exact_scope = {
            "doc_id": "doc-1",
            "active_parse_run_id": "parse-1",
            "active_projection_id": "projection-1",
            "retrieval_tier": "canonical",
        }
        raw = _hit(
            exact_evidence_scope=exact_scope,
            source_identity={
                "doc_id": "doc-1",
                "evidence_text_hash": "e" * 64,
                "exact_evidence_scope": exact_scope,
            },
        )
        raw.pop("doc_id")

        candidate = _normalize_hit(raw, tier="source_document")
        self.assertEqual(candidate["doc_id"], "doc-1")
        # The normalized gateway hit still carries legacy-looking fields. The
        # minter must choose the typed exact scope instead of mixing both forms.
        self.assertEqual(candidate["parse_run_id"], "parse-1")
        self.assertEqual(candidate["projection_id"], "projection-1")
        source_ref = mint(candidate)

        self.assertTrue(source_ref)
        self.assertEqual(len(registry.receipts), 1)
        receipt = registry.receipts[0]
        self.assertEqual(receipt.document_id, "doc-1")
        self.assertEqual(vars(receipt.exact_evidence_scope), exact_scope)

    def test_gateway_identity_conflicts_remain_uncitable(self):
        exact_scope = {
            "doc_id": "doc-scope",
            "active_parse_run_id": "parse-1",
            "active_projection_id": "projection-1",
            "retrieval_tier": "canonical",
        }
        cases = (
            _hit(
                doc_id="doc-top",
                exact_evidence_scope={**exact_scope, "doc_id": "doc-top"},
                source_identity={"doc_id": "doc-nested"},
            ),
            _hit(
                doc_id="doc-top",
                exact_evidence_scope=exact_scope,
                source_identity={"doc_id": "doc-top"},
            ),
        )
        for raw in cases:
            with self.subTest(raw=raw):
                registry = _registry()
                candidate = _normalize_hit(raw, tier="source_document")
                self.assertIsNone(candidate["doc_id"])
                self.assertIsNone(_build_default_agent_kb_receipt_minter(registry)(candidate))
                self.assertEqual(registry.receipts, ())

    def test_hit_without_doc_id_is_not_minted_and_not_displayed(self):
        """file_id is a different identifier space: it must not stand in for doc_id."""
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        hit = _hit(file_id="file-1")
        hit.pop("doc_id")

        self.assertIsNone(mint(hit))
        self.assertEqual(registry.receipts, ())

        # The citation itself is verifiable against what the search returned, so
        # the audit keeps it in the text — but with no receipt it cannot become a
        # displayable source.
        outcome = audit_kb_citations(_answer(), _audit_events(hit))
        self.assertEqual(
            [item["doc_title"] for item in outcome.verified], [_TITLE]
        )
        self.assertEqual(outcome.warnings, [])

        grounding = project_audited_kb_citations(outcome, registry, _audit_events(hit))
        self.assertEqual(grounding.knowledge_grounding["sources"], [])
        self.assertEqual(grounding.knowledge_grounding["status"], "unavailable")

    def test_same_title_distinct_doc_ids_do_not_collapse(self):
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        first = _hit(doc_id="doc-1", source_chunk_id="chunk-1")
        second = _hit(doc_id="doc-2", source_chunk_id="chunk-2")
        mint(first)
        mint(second)
        self.assertEqual(
            sorted(receipt.document_id for receipt in registry.receipts),
            ["doc-1", "doc-2"],
        )

        outcome = audit_kb_citations(_answer(), _audit_events(first, second))
        grounding = project_audited_kb_citations(
            outcome, registry, _audit_events(first, second)
        )
        # Two documents share the visible title, so no single source is picked.
        self.assertEqual(grounding.knowledge_grounding["sources"], [])
        self.assertEqual(
            [item["reason"] for item in grounding.trace["rejected_citations"]],
            ["ambiguous_document_name"],
        )

    def test_page_the_host_never_served_does_not_map_to_a_receipt(self):
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        mint(_hit(page_no=3))

        outcome = AuditOutcome(
            new_text=_answer(4),
            warnings=[],
            trace_step=None,
            verified=({"doc_title": _TITLE, "page_no": 4},),
        )
        grounding = project_audited_kb_citations(
            outcome, registry, _audit_events(_hit(page_no=3))
        )
        self.assertEqual(grounding.knowledge_grounding["sources"], [])
        self.assertEqual(
            [item["reason"] for item in grounding.trace["rejected_citations"]],
            ["page_not_served"],
        )

    def test_real_doc_id_and_passing_audit_is_projected(self):
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        hit = _hit()
        source_ref = mint(hit)
        self.assertTrue(source_ref)

        outcome = audit_kb_citations(_answer(), _audit_events(hit))
        self.assertEqual(outcome.warnings, [])

        grounding = project_audited_kb_citations(outcome, registry, _audit_events(hit))
        payload = grounding.knowledge_grounding
        self.assertEqual(payload["status"], "used")
        self.assertEqual(payload["scope"], SCOPE_SYSTEM_KB)
        self.assertEqual(len(payload["sources"]), 1)
        source = payload["sources"][0]
        self.assertEqual(source["document_id"], "doc-1")
        self.assertEqual(source["document_name"], _TITLE)
        self.assertEqual(source["chunk_id"], "chunk-1")
        self.assertEqual(source["page_no"], 3)
        self.assertEqual(source["locator_kind"], "chunk")
        self.assertEqual(source["usage"], "citation")
        self.assertEqual(source["runtime_owner"], "tool_runtime")
        self.assertEqual(source["origin_run_id"], "run-minter")
        self.assertEqual(source["evidence_text_hash"], "e" * 64)

        display_text, marker_payload, _trace = project_marker_citations(
            registry,
            f"建议按指南给药。[[source:{source_ref}]]",
        )
        self.assertEqual(display_text, "建议按指南给药。")
        self.assertEqual(marker_payload["status"], "used")
        self.assertEqual(marker_payload["sources"][0]["source_ref"], source_ref)

    def test_unicode_equivalent_visible_title_is_verified(self):
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        hit = _hit(doc_title="质子泵抑制剂临床应用指导原则(2020年版).pdf")
        self.assertTrue(mint(hit))
        outcome = audit_kb_citations(
            "根据《质子泵抑制剂临床应用指导原则（2020年版）》可知。",
            _audit_events(hit),
        )

        self.assertEqual(outcome.warnings, [])
        self.assertEqual(len(outcome.verified), 1)
        grounding = project_audited_kb_citations(
            outcome,
            registry,
            _audit_events(hit),
        )
        self.assertEqual(grounding.knowledge_grounding["status"], "used")
        self.assertEqual(
            grounding.knowledge_grounding["sources"][0]["document_name"],
            hit["doc_title"],
        )

    def test_unique_canonical_title_projects_authoritative_served_receipt(self):
        registry = _registry()
        mint = _build_default_agent_kb_receipt_minter(registry)
        hit = _hit(
            doc_title="【2026年发布】国家基本药物目录（2026年版）.pdf",
            page_no=14,
        )
        self.assertTrue(mint(hit))
        outcome = audit_kb_citations(
            "依据：《国家基本药物目录（2026年版）》第 14 页",
            _audit_events(hit),
        )

        self.assertEqual(outcome.warnings, [])
        grounding = project_audited_kb_citations(
            outcome,
            registry,
            _audit_events(hit),
        )
        self.assertEqual(grounding.knowledge_grounding["status"], "used")
        self.assertEqual(
            grounding.knowledge_grounding["sources"][0]["document_name"],
            hit["doc_title"],
        )


if __name__ == "__main__":
    unittest.main()
