"""Structured Evidence Tokens → `formal_evidence` knowledge sources.

Covers the whole host chain: a served hit mints a receipt, the token carries that
receipt's opaque `source_ref`, and only tokens the *validated* final result really
referenced may be projected — under `usage=formal_evidence`. A source that was also
marked in prose this turn stays a single entry whose usage is upgraded to
`formal_evidence`; a marker citation the tokens do not reference is left alone.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.knowledge_source_projection_service import (
    LOCATOR_KIND_CHUNK,
    RUNTIME_OWNER_TOOL_RUNTIME,
    SCOPE_SKILL_KB,
    USAGE_CITATION,
    USAGE_FORMAL_EVIDENCE,
    HostReceiptRegistry,
    project_marker_citations,
    project_receipt_refs_with_usage,
    verify_persisted_source_receipt_seal,
)
from app.services.tool_runtime.evidence_contract import (
    finalize_result_json_evidence_contract,
)
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger


class FakeSession:
    def __init__(self, content: str | None):
        self.files = {}
        if content is not None:
            self.files["/output/result.json"] = content

    def read_text_file(self, path: str, max_chars: int = 12000, offset: int = 0):
        if path not in self.files:
            return False, "not found"
        content = self.files[path]
        return True, content[offset:offset + max_chars]

    def write_text_file(self, path: str, content: str, append: bool = False):
        self.files[path] = self.files.get(path, "") + content if append else content
        return True, ""


def _registry() -> HostReceiptRegistry:
    return HostReceiptRegistry(request_id="run-1", scope=SCOPE_SKILL_KB, run_id="run-1")


def _mint_receipt(registry: HostReceiptRegistry, *, doc: str, chunk: str, page: int) -> str:
    receipt = registry.mint(
        document_id=f"doc-{doc}",
        document_name=doc,
        usage=USAGE_CITATION,
        runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
        locator_kind=LOCATOR_KIND_CHUNK,
        chunk_id=chunk,
        page_no=page,
        excerpt="host owned excerpt",
        origin_run_id="run-1",
        channel="search_skill_kb",
    )
    return receipt.source_ref


def _mint_token(ledger: EvidenceTokenLedger, *, doc: str, page: int, source_ref: str | None):
    # Mirrors the production path: the minter attaches `source_ref` to the
    # returned hit, then the ledger canonicalizes that same hit.
    return ledger.mint_search_result(
        tool_name="search_skill_kb",
        query="ppi",
        result_index=0,
        result={
            "doc_title": doc,
            "page_no": page,
            "content": f"{doc} 原文",
            "source_chunk_id": f"chunk-{doc}",
            "score": 0.9,
            **({"source_ref": source_ref} if source_ref else {}),
        },
    )


def _finalize(result_obj, ledger: EvidenceTokenLedger) -> dict:
    return finalize_result_json_evidence_contract(
        session=FakeSession(json.dumps(result_obj, ensure_ascii=False)),
        ledger=ledger,
    )


class TestFormalEvidenceProjection(unittest.TestCase):
    def test_referenced_token_projects_as_formal_evidence(self):
        registry = _registry()
        ledger = EvidenceTokenLedger(run_id="run-1")
        ref = _mint_receipt(registry, doc="指南A", chunk="chunk-指南A", page=3)
        token = _mint_token(ledger, doc="指南A", page=3, source_ref=ref)

        summary = _finalize(
            {"findings": [{"evidence": [{"evidence_token_id": token.token_id}]}]},
            ledger,
        )
        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["referenced_token_ids"], [token.token_id])

        projection = project_receipt_refs_with_usage(
            registry,
            [ledger.resolve(tid).source_ref for tid in summary["referenced_token_ids"]],
            usage=USAGE_FORMAL_EVIDENCE,
        )
        self.assertEqual(projection["status"], "used")
        self.assertEqual(projection["scope"], SCOPE_SKILL_KB)
        self.assertEqual(len(projection["sources"]), 1)
        source = projection["sources"][0]
        self.assertEqual(source["usage"], USAGE_FORMAL_EVIDENCE)
        # Identity is the receipt's, not anything the token/model carried.
        self.assertEqual(source["document_id"], "doc-指南A")
        self.assertEqual(source["document_name"], "指南A")
        self.assertEqual(source["chunk_id"], "chunk-指南A")
        self.assertEqual(source["page_no"], 3)
        self.assertEqual(source["excerpt"], "host owned excerpt")
        self.assertTrue(verify_persisted_source_receipt_seal(source))

    def test_tampering_upgraded_usage_breaks_the_receipt_seal(self):
        registry = _registry()
        ref = _mint_receipt(registry, doc="指南A", chunk="chunk-指南A", page=3)
        source = project_receipt_refs_with_usage(
            registry,
            [ref],
            usage=USAGE_FORMAL_EVIDENCE,
        )["sources"][0]
        self.assertTrue(verify_persisted_source_receipt_seal(source))

        tampered = dict(source)
        tampered["usage"] = USAGE_CITATION
        self.assertFalse(verify_persisted_source_receipt_seal(tampered))

    def test_minted_but_unreferenced_token_is_not_projected(self):
        registry = _registry()
        ledger = EvidenceTokenLedger(run_id="run-1")
        cited_ref = _mint_receipt(registry, doc="指南A", chunk="chunk-指南A", page=3)
        _mint_receipt(registry, doc="指南B", chunk="chunk-指南B", page=7)
        cited = _mint_token(ledger, doc="指南A", page=3, source_ref=cited_ref)
        _mint_token(ledger, doc="指南B", page=7, source_ref=cited_ref.replace("src1", "src2"))

        summary = _finalize(
            {"findings": [{"evidence": [{"evidence_token_id": cited.token_id}]}]},
            ledger,
        )
        self.assertEqual(summary["minted_token_count"], 2)
        self.assertEqual(summary["referenced_token_ids"], [cited.token_id])

        projection = project_receipt_refs_with_usage(
            registry,
            [ledger.resolve(tid).source_ref for tid in summary["referenced_token_ids"]],
            usage=USAGE_FORMAL_EVIDENCE,
        )
        self.assertEqual(
            [source["document_name"] for source in projection["sources"]], ["指南A"]
        )

    def test_token_without_source_ref_or_foreign_ref_is_not_projected(self):
        registry = _registry()
        other_registry = HostReceiptRegistry(
            request_id="run-2", scope=SCOPE_SKILL_KB, run_id="run-2"
        )
        foreign_ref = _mint_receipt(other_registry, doc="指南C", chunk="chunk-指南C", page=1)
        ledger = EvidenceTokenLedger(run_id="run-1")
        bare = _mint_token(ledger, doc="指南A", page=3, source_ref=None)
        foreign = _mint_token(ledger, doc="指南C", page=1, source_ref=foreign_ref)

        summary = _finalize(
            {
                "findings": [
                    {
                        "evidence": [
                            {"evidence_token_id": bare.token_id},
                            {"evidence_token_id": foreign.token_id},
                        ]
                    }
                ]
            },
            ledger,
        )
        self.assertEqual(summary["status"], "passed")
        refs = [
            ledger.resolve(tid).source_ref
            for tid in summary["referenced_token_ids"]
            if ledger.resolve(tid).source_ref
        ]
        self.assertEqual(refs, [foreign_ref])

        projection = project_receipt_refs_with_usage(
            registry, refs, usage=USAGE_FORMAL_EVIDENCE
        )
        self.assertEqual(projection["sources"], [])

    def test_marker_and_token_on_one_source_collapse_to_one_formal_evidence(self):
        """A source adopted both ways is one entry, and the stronger usage wins."""
        registry = _registry()
        ledger = EvidenceTokenLedger(run_id="run-1")
        marker_only_ref = _mint_receipt(registry, doc="指南A", chunk="chunk-指南A", page=3)
        shared_ref = _mint_receipt(registry, doc="指南B", chunk="chunk-指南B", page=7)
        formal_only_ref = _mint_receipt(registry, doc="指南C", chunk="chunk-指南C", page=9)
        shared = _mint_token(ledger, doc="指南B", page=7, source_ref=shared_ref)
        extra = _mint_token(ledger, doc="指南C", page=9, source_ref=formal_only_ref)

        _display, base, _trace = project_marker_citations(
            registry, f"结论。[[source:{marker_only_ref}]][[source:{shared_ref}]]"
        )
        self.assertEqual(
            [(s["source_ref"], s["usage"]) for s in base["sources"]],
            [(marker_only_ref, USAGE_CITATION), (shared_ref, USAGE_CITATION)],
        )

        summary = _finalize(
            {
                "findings": [
                    {
                        "evidence": [
                            {"evidence_token_id": shared.token_id},
                            {"evidence_token_id": extra.token_id},
                        ]
                    }
                ]
            },
            ledger,
        )
        merged = project_receipt_refs_with_usage(
            registry,
            [ledger.resolve(tid).source_ref for tid in summary["referenced_token_ids"]],
            usage=USAGE_FORMAL_EVIDENCE,
            base=base,
        )
        # `shared_ref` keeps its display position and is *not* duplicated; the
        # marker-only source keeps `citation`; the token-only source is appended.
        self.assertEqual(
            [(s["source_ref"], s["usage"]) for s in merged["sources"]],
            [
                (marker_only_ref, USAGE_CITATION),
                (shared_ref, USAGE_FORMAL_EVIDENCE),
                (formal_only_ref, USAGE_FORMAL_EVIDENCE),
            ],
        )
        # The upgraded entry still carries host identity read off the receipt.
        upgraded = merged["sources"][1]
        self.assertEqual(upgraded["document_id"], "doc-指南B")
        self.assertEqual(upgraded["chunk_id"], "chunk-指南B")
        self.assertEqual(upgraded["page_no"], 7)
        self.assertEqual(
            merged["sources"][0]["receipt_seal"],
            base["sources"][0]["receipt_seal"],
        )
        self.assertTrue(
            all(
                verify_persisted_source_receipt_seal(source)
                for source in merged["sources"]
            )
        )
        self.assertEqual(merged["status"], "used")

    def test_unknown_token_still_fails_validation_and_projects_nothing(self):
        registry = _registry()
        ledger = EvidenceTokenLedger(run_id="run-1")
        ref = _mint_receipt(registry, doc="指南A", chunk="chunk-指南A", page=3)
        _mint_token(ledger, doc="指南A", page=3, source_ref=ref)

        with self.assertRaises(ValueError) as ctx:
            _finalize(
                {"findings": [{"evidence": [{"evidence_token_id": "evtk_forged"}]}]},
                ledger,
            )
        self.assertIn("unknown_evidence_token", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
