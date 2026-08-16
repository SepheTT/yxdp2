"""Generic-chat visible-citation audit.

The audit is the last gate before chat text can be streamed or persisted: a
citation that does not resolve to a host receipt must be gone from the text, and
the public projection must be buildable only from receipts.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.knowledge_source_projection_service import (  # noqa: E402
    LOCATOR_KIND_PAGE,
    RUNTIME_OWNER_CHAT,
    STATUS_NOT_USED,
    STATUS_USED,
    USAGE_CITATION,
    HostReceiptRegistry,
)
from app.services.tool_runtime.kb_citation_audit import (  # noqa: E402
    CHAT_VISIBLE_CITATION_REMOVED_WARNING,
    KB_CITATION_UNVERIFIED_NOTICE,
    KB_CITATION_UNVERIFIED_WARNING,
    audit_chat_visible_citations,
    audit_kb_citations,
)


def _registry(**kwargs) -> HostReceiptRegistry:
    kwargs.setdefault("request_id", "req-1")
    kwargs.setdefault("registry_token", "tok1")
    return HostReceiptRegistry(**kwargs)


def _mint(registry: HostReceiptRegistry, *, name: str, page: int, document_id: str | None = None):
    return registry.mint(
        document_id=document_id or f"doc-{name}",
        document_name=name,
        usage=USAGE_CITATION,
        runtime_owner=RUNTIME_OWNER_CHAT,
        locator_kind=LOCATOR_KIND_PAGE,
        page_no=page,
        excerpt="host excerpt",
    )


class ChatVisibleCitationAuditTest(unittest.TestCase):
    def test_lifecycle_receipt_is_citable_without_a_canonical_pair(self):
        registry = _registry()
        registry.record_access(channel="search_kb", status="success")
        receipt = registry.mint(
            document_id="doc-approved",
            document_name="审核知识.pdf",
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_CHAT,
            locator_kind=LOCATOR_KIND_PAGE,
            page_no=8,
            excerpt="审核依据",
            exact_evidence_scope={
                "doc_id": "doc-approved",
                "lifecycle_identity": "version-1",
                "lifecycle_hash": "sha256:approved",
                "retrieval_tier": "approved_derived",
            },
        )

        result = audit_chat_visible_citations(
            "来源：《审核知识.pdf》第 8 页", registry
        )

        self.assertEqual(result.knowledge_grounding["status"], STATUS_USED)
        source = result.knowledge_grounding["sources"][0]
        self.assertEqual(source["source_ref"], receipt.source_ref)
        self.assertEqual(source["retrieval_tier"], "approved_derived")
        self.assertEqual(source["lifecycle_identity"], "version-1")
        self.assertEqual(source["lifecycle_hash"], "sha256:approved")
        self.assertIsNone(source["parse_run_id"])
        self.assertIsNone(source["projection_id"])

    def test_verified_citation_survives_and_becomes_a_receipt_source(self):
        registry = _registry()
        registry.record_access(channel="search_kb", status="success")
        receipt = _mint(registry, name="PPI用药指南.pdf", page=12)

        result = audit_chat_visible_citations(
            "建议按指南调整。来源：《PPI用药指南.pdf》第 12 页", registry
        )

        self.assertEqual(result.new_text, "建议按指南调整。来源：《PPI用药指南.pdf》第 12 页")
        self.assertEqual(result.warnings, [])
        self.assertEqual(result.knowledge_grounding["status"], STATUS_USED)
        self.assertEqual(
            [source["source_ref"] for source in result.knowledge_grounding["sources"]],
            [receipt.source_ref],
        )
        source = result.knowledge_grounding["sources"][0]
        self.assertEqual(source["document_id"], receipt.document_id)
        self.assertEqual(source["document_name"], "PPI用药指南.pdf")
        self.assertEqual(source["page_no"], 12)
        self.assertEqual(source["excerpt"], "host excerpt")
        self.assertEqual(
            sorted(result.knowledge_grounding.keys()), ["scope", "sources", "status"]
        )

    def test_forged_title_is_stripped_and_yields_no_source(self):
        registry = _registry()
        registry.record_access(channel="search_kb", status="success")
        _mint(registry, name="PPI用药指南.pdf", page=12)

        result = audit_chat_visible_citations(
            "结论如下。\n来源：《不存在的国家指南.pdf》第 3 页", registry
        )

        self.assertEqual(result.new_text, "结论如下。")
        self.assertNotIn("不存在的国家指南", result.new_text)
        self.assertEqual(result.warnings, [CHAT_VISIBLE_CITATION_REMOVED_WARNING])
        self.assertEqual(result.knowledge_grounding["status"], STATUS_NOT_USED)
        self.assertEqual(result.knowledge_grounding["sources"], [])
        self.assertEqual(
            [item["reason"] for item in result.trace["rejected_citations"]],
            ["unknown_document_name"],
        )

    def test_no_user_facing_banner_is_injected_into_chat_text(self):
        registry = _registry()
        _mint(registry, name="PPI用药指南.pdf", page=12)

        result = audit_chat_visible_citations("来源：《伪造.pdf》第 1 页", registry)

        self.assertNotIn(KB_CITATION_UNVERIFIED_NOTICE, result.new_text)
        self.assertNotIn(KB_CITATION_UNVERIFIED_WARNING, result.warnings)

    def test_wrong_page_is_stripped_and_not_widened_to_the_document(self):
        registry = _registry()
        registry.record_access(channel="search_kb", status="success")
        _mint(registry, name="PPI用药指南.pdf", page=12)

        result = audit_chat_visible_citations(
            "结论如下。\n来源：《PPI用药指南.pdf》第 999 页", registry
        )

        self.assertEqual(result.new_text, "结论如下。")
        self.assertEqual(result.knowledge_grounding["sources"], [])
        self.assertEqual(result.knowledge_grounding["status"], STATUS_NOT_USED)
        self.assertEqual(
            [item["reason"] for item in result.trace["rejected_citations"]],
            ["page_not_served"],
        )

    def test_same_title_ambiguity_is_stripped_and_yields_no_source(self):
        registry = _registry()
        registry.record_access(channel="search_kb", status="success")
        _mint(registry, name="共享标题.pdf", page=4, document_id="doc-a")
        _mint(registry, name="共享标题.pdf", page=9, document_id="doc-b")

        result = audit_chat_visible_citations(
            "结论如下。\n来源：《共享标题.pdf》", registry
        )

        self.assertEqual(result.new_text, "结论如下。")
        self.assertEqual(result.knowledge_grounding["sources"], [])
        self.assertEqual(
            [item["reason"] for item in result.trace["rejected_citations"]],
            ["ambiguous_document_name"],
        )

    def test_title_only_citation_is_accepted_when_resolution_is_unique(self):
        registry = _registry()
        registry.record_access(channel="search_kb", status="success")
        receipt = _mint(registry, name="唯一指南.pdf", page=7)

        result = audit_chat_visible_citations("来源：《唯一指南.pdf》", registry)

        self.assertEqual(result.new_text, "来源：《唯一指南.pdf》")
        self.assertEqual(result.warnings, [])
        self.assertEqual(
            [source["source_ref"] for source in result.knowledge_grounding["sources"]],
            [receipt.source_ref],
        )
        # The page comes off the receipt, not off the model's silence about it.
        self.assertEqual(result.knowledge_grounding["sources"][0]["page_no"], 7)

    def test_mixed_valid_and_invalid_citations_keep_only_the_verified_one(self):
        registry = _registry()
        registry.record_access(channel="search_kb", status="success")
        receipt = _mint(registry, name="真实指南.pdf", page=5)

        result = audit_chat_visible_citations(
            "结论一。来源：《真实指南.pdf》第 5 页、《伪造指南.pdf》第 2 页\n"
            "结论二。来源：《真实指南.pdf》第 88 页",
            registry,
        )

        self.assertIn("《真实指南.pdf》第 5 页", result.new_text)
        self.assertNotIn("伪造指南", result.new_text)
        self.assertNotIn("第 88 页", result.new_text)
        self.assertEqual(result.warnings, [CHAT_VISIBLE_CITATION_REMOVED_WARNING])
        self.assertEqual(result.knowledge_grounding["status"], STATUS_USED)
        self.assertEqual(
            [source["source_ref"] for source in result.knowledge_grounding["sources"]],
            [receipt.source_ref],
        )
        self.assertEqual(
            [(item["doc_title"], item["page_no"]) for item in result.trace["visible_citations"]["removed"]],
            [("伪造指南.pdf", 2), ("真实指南.pdf", 88)],
        )
        self.assertFalse(result.trace["visible_citations"]["ok"])

    def test_status_follows_the_registry_helper_for_empty_error_and_not_used(self):
        served = _registry()
        _mint(served, name="真实指南.pdf", page=5)
        served.record_access(channel="search_kb", status="success")
        self.assertEqual(
            audit_chat_visible_citations("无引用正文。", served).knowledge_grounding["status"],
            STATUS_NOT_USED,
        )

        empty = _registry()
        empty.record_access(channel="search_kb", status="empty")
        self.assertEqual(
            audit_chat_visible_citations("无引用正文。", empty).knowledge_grounding["status"],
            "unavailable",
        )

        failed = _registry()
        failed.record_access(channel="search_kb", status="error", detail="timeout")
        self.assertEqual(
            audit_chat_visible_citations("无引用正文。", failed).knowledge_grounding["status"],
            "error",
        )

        untouched = _registry()
        self.assertEqual(
            audit_chat_visible_citations("无引用正文。", untouched).knowledge_grounding["status"],
            STATUS_NOT_USED,
        )

    def test_registry_is_required(self):
        with self.assertRaises(TypeError):
            audit_chat_visible_citations("来源：《x.pdf》", None)


class LegacyAuditUnchangedTest(unittest.TestCase):
    """The Default Agent / deep-agent path must be byte-for-byte unaffected."""

    def _events(self):
        return [
            {
                "status": "success",
                "results": [{"doc_title": "真实指南.pdf", "page_no": 5}],
            }
        ]

    def test_verified_citation_output_unchanged(self):
        text = "结论。来源：《真实指南.pdf》第 5 页"
        outcome = audit_kb_citations(text, self._events())
        self.assertEqual(outcome.new_text, text)
        self.assertEqual(outcome.warnings, [])
        self.assertEqual(outcome.trace_step["step"], "kb_citation_audit")
        self.assertTrue(outcome.trace_step["ok"])
        self.assertEqual(outcome.trace_step["verified"], [{"doc_title": "真实指南.pdf", "page_no": 5}])
        self.assertEqual(outcome.trace_step["stripped"], [])

    def test_unverified_citation_still_gets_banner_and_warning(self):
        outcome = audit_kb_citations("结论。\n来源：《伪造.pdf》第 2 页", self._events())
        self.assertEqual(
            outcome.new_text, f"{KB_CITATION_UNVERIFIED_NOTICE}\n\n结论。"
        )
        self.assertEqual(outcome.warnings, [KB_CITATION_UNVERIFIED_WARNING])
        self.assertEqual(outcome.trace_step["stripped"], [{"doc_title": "伪造.pdf", "page_no": 2}])
        self.assertFalse(outcome.trace_step["ok"])

    def test_no_citation_and_no_event_returns_no_trace_step(self):
        outcome = audit_kb_citations("普通回答。", [])
        self.assertEqual(outcome.new_text, "普通回答。")
        self.assertEqual(outcome.warnings, [])
        self.assertIsNone(outcome.trace_step)


if __name__ == "__main__":
    unittest.main()
