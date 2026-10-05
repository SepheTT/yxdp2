from __future__ import annotations

import hashlib
import json
import unittest

from app.services.knowledge_source_projection_service import (
    ACCESS_STATUS_EMPTY,
    ACCESS_STATUS_ERROR,
    ACCESS_STATUS_SUCCESS,
    EXCERPT_MAX_CHARS,
    LOCATOR_KIND_CHUNK,
    LOCATOR_KIND_PAGE,
    LOCATOR_KIND_REFERENCE_FILE,
    REJECT_AMBIGUOUS_DOCUMENT_NAME,
    REJECT_CROSS_REGISTRY_SOURCE_REF,
    REJECT_MISSING_SOURCE_REF,
    REJECT_PAGE_NOT_SERVED,
    REJECT_UNKNOWN_DOCUMENT_NAME,
    REJECT_UNKNOWN_SOURCE_REF,
    RUNTIME_OWNER_CHAT,
    RUNTIME_OWNER_CLINICAL_GRAPH,
    SCOPE_CASE_AND_SKILL_KB,
    SCOPE_SKILL_KB,
    SCOPE_SYSTEM_KB,
    SOURCE_KIND_KB,
    STATUS_ERROR,
    STATUS_NOT_USED,
    STATUS_UNAVAILABLE,
    STATUS_USED,
    USAGE_CITATION,
    USAGE_DETERMINISTIC,
    USAGE_FORMAL_EVIDENCE,
    HostReceiptRegistry,
    build_grounding_trace,
    build_model_source_catalog,
    parse_citation_claims,
    parse_visible_citations,
    project_knowledge_grounding,
    project_model_citations,
    project_visible_citations,
    RECEIPT_SEAL_VERSION,
    validate_citation_claims,
    verify_persisted_source_receipt_seal,
)

PUBLIC_SOURCE_KEYS = {
    "source_ref",
    "source_kind",
    "document_id",
    "document_name",
    "chunk_id",
    "page_no",
    "parse_run_id",
    "projection_id",
    "locator_kind",
    "excerpt",
    "usage",
    "runtime_owner",
    "origin_run_id",
    "evidence_text_hash",
    "receipt_seal_version",
    "receipt_seal",
}

# Anything the display projection must never leak.
FORBIDDEN_DISPLAY_KEYS = {
    "registry_id",
    "access",
    "available_source_count",
    "served_source_count",
    "rejected_citations",
    "ignored_model_fields",
    "rank",
    "score",
    "query",
    "schema_version",
}


def _registry(**kwargs) -> HostReceiptRegistry:
    kwargs.setdefault("request_id", "req-1")
    return HostReceiptRegistry(**kwargs)


def _mint_kb(
    registry: HostReceiptRegistry,
    *,
    document_id="doc-1",
    document_name="《抗菌药物临床应用指导原则》",
    page_no=12,
    chunk_id="chunk-12",
    usage=USAGE_CITATION,
    runtime_owner=RUNTIME_OWNER_CHAT,
    origin_run_id="run-1",
):
    registry.record_access(channel="kb_search", status=ACCESS_STATUS_SUCCESS)
    return registry.mint(
        document_id=document_id,
        document_name=document_name,
        usage=usage,
        runtime_owner=runtime_owner,
        locator_kind=LOCATOR_KIND_CHUNK,
        chunk_id=chunk_id,
        page_no=page_no,
        excerpt="围手术期预防用药应在切皮前 0.5-1 小时给药。",
        origin_run_id=origin_run_id,
        channel="kb_search",
    )


class PublicSchemaTests(unittest.TestCase):
    def test_projection_has_exactly_status_scope_sources(self) -> None:
        registry = _registry(scope=SCOPE_SKILL_KB)
        receipt = _mint_kb(registry)

        payload = project_model_citations(registry, [{"source_ref": receipt.source_ref}])

        self.assertEqual(set(payload), {"status", "scope", "sources"})
        self.assertEqual(payload["status"], STATUS_USED)
        self.assertEqual(payload["scope"], SCOPE_SKILL_KB)

    def test_source_entry_matches_the_frozen_field_set(self) -> None:
        registry = _registry(scope=SCOPE_CASE_AND_SKILL_KB)
        receipt = _mint_kb(registry, usage=USAGE_FORMAL_EVIDENCE, runtime_owner=RUNTIME_OWNER_CLINICAL_GRAPH)

        source = project_model_citations(registry, [receipt.source_ref])["sources"][0]

        self.assertEqual(set(source), PUBLIC_SOURCE_KEYS)
        self.assertEqual(source["source_kind"], SOURCE_KIND_KB)
        self.assertEqual(source["document_id"], "doc-1")
        self.assertEqual(source["document_name"], receipt.document_name)
        self.assertEqual(source["chunk_id"], "chunk-12")
        self.assertEqual(source["page_no"], 12)
        self.assertEqual(source["locator_kind"], LOCATOR_KIND_CHUNK)
        self.assertEqual(source["usage"], USAGE_FORMAL_EVIDENCE)
        self.assertEqual(source["runtime_owner"], RUNTIME_OWNER_CLINICAL_GRAPH)
        self.assertEqual(source["origin_run_id"], "run-1")
        self.assertEqual(source["receipt_seal_version"], RECEIPT_SEAL_VERSION)
        self.assertTrue(verify_persisted_source_receipt_seal(source))

    def test_plain_recomputable_digest_cannot_replace_the_server_hmac(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry)
        source = receipt.to_public()
        source["excerpt"] = "被替换的摘录"
        source["receipt_seal"] = hashlib.sha256(
            json.dumps(source, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()

        self.assertFalse(verify_persisted_source_receipt_seal(source))

    def test_display_projection_carries_no_diagnostics(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry)
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_ERROR, detail="timeout")

        payload = project_model_citations(
            registry,
            [
                {"source_ref": receipt.source_ref, "rank": 1, "query": "围手术期"},
                {"source_ref": "src9-forged"},
            ],
        )

        self.assertEqual(set(payload), {"status", "scope", "sources"})
        for key in FORBIDDEN_DISPLAY_KEYS:
            self.assertNotIn(key, payload)
            self.assertNotIn(key, payload["sources"][0])
        self.assertNotIn("timeout", str(payload))
        self.assertNotIn("围手术期", str(payload["sources"][0]["source_ref"]))

    def test_diagnostics_live_in_the_host_only_trace(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry)
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_ERROR, detail="timeout")

        claims, _ = parse_citation_claims(
            [{"source_ref": receipt.source_ref, "rank": 3}, {"source_ref": "src9-forged"}]
        )
        trace = build_grounding_trace(registry, validate_citation_claims(registry, claims))

        self.assertEqual(trace["registry_id"], registry.registry_id)
        self.assertEqual(trace["served_source_count"], 1)
        self.assertEqual(trace["adopted_source_count"], 1)
        self.assertEqual(trace["ignored_model_fields"], ["rank"])
        self.assertEqual(trace["rejected_citations"][0]["reason"], REJECT_CROSS_REGISTRY_SOURCE_REF)
        self.assertEqual(trace["access"]["error"], 1)
        self.assertEqual(trace["access"]["channels"], ["kb_search"])


class ModelTamperingTests(unittest.TestCase):
    def test_model_owned_fields_are_ignored_and_never_reach_the_output(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry)

        claims, ignored = parse_citation_claims(
            [
                {
                    "source_ref": receipt.source_ref,
                    "document_id": "doc-forged",
                    "document_name": "《模型自己编的指南》",
                    "page_no": 999,
                    "excerpt": "模型编造的原文",
                    "url": "https://example.invalid/fake",
                }
            ]
        )

        self.assertEqual(
            ignored, ["document_id", "document_name", "excerpt", "page_no", "url"]
        )
        payload = project_knowledge_grounding(registry, validate_citation_claims(registry, claims))
        source = payload["sources"][0]

        self.assertEqual(source["document_id"], "doc-1")
        self.assertEqual(source["document_name"], receipt.document_name)
        self.assertEqual(source["page_no"], 12)
        self.assertEqual(source["excerpt"], receipt.excerpt)
        self.assertNotIn("doc-forged", str(payload))
        self.assertNotIn("模型自己编的指南", str(payload))

    def test_model_catalog_exposes_no_host_origin_identifiers(self) -> None:
        registry = _registry()
        _mint_kb(registry)

        catalog = build_model_source_catalog(registry)

        self.assertEqual(len(catalog), 1)
        self.assertEqual(
            set(catalog[0]), {"source_ref", "document_name", "page_no", "locator_kind"}
        )
        self.assertNotIn("doc-1", str(catalog[0]))

    def test_forged_and_cross_registry_refs_are_rejected(self) -> None:
        other = HostReceiptRegistry(request_id="req-2", registry_token="tokenother")
        other_receipt = _mint_kb(other)

        registry = HostReceiptRegistry(request_id="req-1", registry_token="tokenlocal")
        local_receipt = _mint_kb(registry)
        self.assertNotEqual(other_receipt.source_ref, local_receipt.source_ref)

        claims, _ = parse_citation_claims(
            [{"source_ref": other_receipt.source_ref}, {"source_ref": "《随便一本书》"}, {}]
        )
        validation = validate_citation_claims(registry, claims)

        self.assertEqual(validation.accepted, ())
        self.assertEqual(
            [item["reason"] for item in validation.rejected],
            [
                REJECT_CROSS_REGISTRY_SOURCE_REF,
                REJECT_UNKNOWN_SOURCE_REF,
                REJECT_MISSING_SOURCE_REF,
            ],
        )
        self.assertEqual(project_knowledge_grounding(registry, validation)["status"], STATUS_NOT_USED)

    def test_excerpt_is_host_text_capped_at_4000_chars(self) -> None:
        registry = _registry()
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_SUCCESS)
        receipt = registry.mint(
            document_id="doc-1",
            document_name="长文档",
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_CHAT,
            chunk_id="chunk-1",
            excerpt="药" * (EXCERPT_MAX_CHARS + 50),
        )

        self.assertEqual(len(receipt.excerpt), EXCERPT_MAX_CHARS)


class VisibleCitationTests(unittest.TestCase):
    """Generic chat validates a visible title/page, not a model-emitted ref."""

    def test_visible_title_resolves_to_the_host_receipt(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry)

        payload = project_visible_citations(
            registry, [{"document_name": receipt.document_name, "page_no": 12}]
        )

        self.assertEqual(payload["status"], STATUS_USED)
        self.assertEqual(payload["sources"][0]["source_ref"], receipt.source_ref)
        self.assertEqual(payload["sources"][0]["page_no"], 12)

    def test_unserved_page_rejects_the_whole_citation_without_a_document_fallback(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry, page_no=12)

        claims, _ = parse_visible_citations(
            [{"document_name": receipt.document_name, "page_no": 999}]
        )
        validation = validate_citation_claims(registry, claims)
        payload = project_knowledge_grounding(registry, validation)

        # A cited page the host never served is unverifiable as a whole: it must
        # not silently degrade into "we served this document, close enough".
        self.assertEqual(validation.accepted, ())
        self.assertEqual(payload["status"], STATUS_NOT_USED)
        self.assertEqual(payload["sources"], [])
        self.assertEqual(validation.rejected[0]["reason"], REJECT_PAGE_NOT_SERVED)
        self.assertEqual(validation.rejected[0]["page_no"], 999)
        self.assertNotIn("999", str(payload))
        self.assertEqual(build_grounding_trace(registry, validation)["served_source_count"], 1)

    def test_title_only_citation_resolves_when_exactly_one_receipt_matches(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry)

        payload = project_visible_citations(registry, [receipt.document_name])

        self.assertEqual(payload["status"], STATUS_USED)
        self.assertEqual(payload["sources"][0]["source_ref"], receipt.source_ref)

    def test_title_only_citation_across_two_documents_adopts_nothing(self) -> None:
        registry = _registry()
        shared_title = "《抗菌药物临床应用指导原则》"
        first = _mint_kb(registry, document_id="doc-1", document_name=shared_title, chunk_id="chunk-12", page_no=12)
        second = _mint_kb(registry, document_id="doc-2", document_name=shared_title, chunk_id="chunk-7", page_no=7)
        self.assertNotEqual(first.source_ref, second.source_ref)

        claims, _ = parse_visible_citations([{"document_name": shared_title}])
        validation = validate_citation_claims(registry, claims)
        payload = project_knowledge_grounding(registry, validation)

        self.assertEqual(validation.accepted, ())
        self.assertEqual(payload["status"], STATUS_NOT_USED)
        self.assertEqual(payload["sources"], [])
        self.assertEqual(validation.rejected[0]["reason"], REJECT_AMBIGUOUS_DOCUMENT_NAME)

    def test_title_only_citation_across_passages_of_one_document_adopts_nothing(self) -> None:
        registry = _registry()
        first = _mint_kb(registry, chunk_id="chunk-12", page_no=12)
        _mint_kb(registry, chunk_id="chunk-15", page_no=15)

        validation = validate_citation_claims(
            registry, parse_visible_citations([first.document_name])[0]
        )

        # Two served passages, no page in the citation: the host must not pick one.
        self.assertEqual(validation.accepted, ())
        self.assertEqual(validation.rejected[0]["reason"], REJECT_AMBIGUOUS_DOCUMENT_NAME)

    def test_same_title_and_page_on_several_receipts_adopts_nothing(self) -> None:
        registry = _registry()
        shared_title = "《抗菌药物临床应用指导原则》"
        _mint_kb(registry, document_id="doc-1", document_name=shared_title, chunk_id="chunk-a", page_no=12)
        _mint_kb(registry, document_id="doc-2", document_name=shared_title, chunk_id="chunk-b", page_no=12)

        claims, _ = parse_visible_citations([{"document_name": shared_title, "page_no": 12}])
        validation = validate_citation_claims(registry, claims)
        payload = project_knowledge_grounding(registry, validation)

        self.assertEqual(validation.accepted, ())
        self.assertEqual(payload["status"], STATUS_NOT_USED)
        self.assertEqual(validation.rejected[0]["reason"], REJECT_AMBIGUOUS_DOCUMENT_NAME)

    def test_exact_page_citation_collapses_same_document_passages_to_page_receipt(self) -> None:
        registry = _registry()
        first = _mint_kb(registry, chunk_id="chunk-a", page_no=12)
        _mint_kb(registry, chunk_id="chunk-b", page_no=12)

        claims, _ = parse_visible_citations([
            {"document_name": first.document_name, "page_no": 12},
        ])
        validation = validate_citation_claims(registry, claims)
        payload = project_knowledge_grounding(registry, validation)

        self.assertEqual(len(validation.accepted), 1)
        self.assertEqual(validation.accepted[0].locator_kind, LOCATOR_KIND_PAGE)
        self.assertIsNone(validation.accepted[0].chunk_id)
        self.assertIsNone(validation.accepted[0].excerpt)
        self.assertEqual(payload["status"], STATUS_USED)
        self.assertEqual(payload["sources"][0]["page_no"], 12)

    def test_ambiguous_title_stays_resolvable_by_the_opaque_ref(self) -> None:
        registry = _registry()
        shared_title = "《抗菌药物临床应用指导原则》"
        first = _mint_kb(registry, document_id="doc-1", document_name=shared_title, chunk_id="chunk-a", page_no=12)
        _mint_kb(registry, document_id="doc-2", document_name=shared_title, chunk_id="chunk-b", page_no=12)

        payload = project_model_citations(registry, [first.source_ref])

        self.assertEqual(payload["status"], STATUS_USED)
        self.assertEqual(payload["sources"][0]["document_id"], "doc-1")

    def test_unknown_visible_title_is_rejected(self) -> None:
        registry = _registry()
        _mint_kb(registry)

        claims, ignored = parse_visible_citations(
            [{"document_name": "《不存在的指南》", "document_id": "doc-forged"}]
        )
        validation = validate_citation_claims(registry, claims)

        self.assertEqual(ignored, ["document_id"])
        self.assertEqual(validation.accepted, ())
        self.assertEqual(validation.rejected[0]["reason"], REJECT_UNKNOWN_DOCUMENT_NAME)


class ReferenceFileTests(unittest.TestCase):
    def test_reference_file_is_kb_kind_with_null_locator_fields(self) -> None:
        registry = _registry()
        registry.record_access(channel="uploaded_file", status=ACCESS_STATUS_SUCCESS)
        receipt = registry.mint(
            document_id="file-1",
            document_name="患者化验单.txt",
            usage=USAGE_DETERMINISTIC,
            runtime_owner=RUNTIME_OWNER_CHAT,
            locator_kind=LOCATOR_KIND_REFERENCE_FILE,
            # Host passes these; a reference file has no pinpoint, so they null out.
            chunk_id="chunk-9",
            page_no=3,
            excerpt="不应出现",
        )

        source = project_model_citations(registry, [receipt.source_ref])["sources"][0]

        self.assertEqual(source["source_kind"], SOURCE_KIND_KB)
        self.assertEqual(source["locator_kind"], LOCATOR_KIND_REFERENCE_FILE)
        self.assertIsNone(source["chunk_id"])
        self.assertIsNone(source["page_no"])
        self.assertIsNone(source["excerpt"])
        self.assertEqual(source["usage"], USAGE_DETERMINISTIC)


class DeduplicationTests(unittest.TestCase):
    def test_serving_the_same_passage_twice_mints_one_receipt(self) -> None:
        registry = _registry()
        first = _mint_kb(registry, chunk_id="chunk-12")
        second = _mint_kb(registry, chunk_id="chunk-12")

        self.assertEqual(first.source_ref, second.source_ref)
        self.assertEqual(len(registry.receipts), 1)

    def test_distinct_chunks_of_one_document_are_distinct_sources(self) -> None:
        registry = _registry()
        first = _mint_kb(registry, chunk_id="chunk-12", page_no=12)
        second = _mint_kb(registry, chunk_id="chunk-15", page_no=15)

        self.assertNotEqual(first.source_ref, second.source_ref)
        payload = project_model_citations(
            registry, [first.source_ref, second.source_ref, first.source_ref]
        )
        self.assertEqual([item["page_no"] for item in payload["sources"]], [12, 15])

    def test_repeated_citations_of_one_ref_project_a_single_source(self) -> None:
        registry = _registry()
        receipt = _mint_kb(registry)

        payload = project_model_citations(
            registry, [receipt.source_ref, receipt.source_ref, receipt.source_ref]
        )

        self.assertEqual(len(payload["sources"]), 1)


class GroundingStatusTests(unittest.TestCase):
    def test_not_used_when_no_knowledge_access_was_attempted(self) -> None:
        payload = project_knowledge_grounding(_registry())

        self.assertEqual(payload["status"], STATUS_NOT_USED)
        self.assertEqual(payload["sources"], [])
        self.assertEqual(payload["scope"], SCOPE_SYSTEM_KB)

    def test_not_used_when_receipts_exist_but_nothing_was_adopted(self) -> None:
        registry = _registry()
        _mint_kb(registry)

        payload = project_knowledge_grounding(registry)

        self.assertEqual(payload["status"], STATUS_NOT_USED)
        self.assertEqual(payload["sources"], [])

    def test_unavailable_when_every_attempt_came_back_empty(self) -> None:
        registry = _registry()
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_EMPTY)
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_EMPTY)

        payload = project_knowledge_grounding(registry)

        self.assertEqual(payload["status"], STATUS_UNAVAILABLE)
        self.assertEqual(payload["sources"], [])

    def test_error_when_an_attempt_failed_and_nothing_was_adopted(self) -> None:
        registry = _registry()
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_EMPTY)
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_ERROR, detail="timeout")

        payload = project_knowledge_grounding(registry)

        self.assertEqual(payload["status"], STATUS_ERROR)
        self.assertEqual(payload["sources"], [])

    def test_used_wins_over_a_failed_attempt_when_a_source_was_adopted(self) -> None:
        registry = _registry()
        registry.record_access(channel="kb_search", status=ACCESS_STATUS_ERROR, detail="timeout")
        receipt = _mint_kb(registry)

        payload = project_model_citations(registry, [receipt.source_ref])

        self.assertEqual(payload["status"], STATUS_USED)


class RegistryGuardTests(unittest.TestCase):
    def test_registry_requires_a_request_id_and_a_known_scope(self) -> None:
        with self.assertRaises(ValueError):
            HostReceiptRegistry(request_id="  ")
        with self.assertRaises(ValueError):
            HostReceiptRegistry(request_id="req-1", scope="whole_internet")

    def test_mint_refuses_unknown_enums(self) -> None:
        registry = _registry()
        base = {
            "document_id": "doc-1",
            "document_name": "指南",
            "usage": USAGE_CITATION,
            "runtime_owner": RUNTIME_OWNER_CHAT,
            "chunk_id": "chunk-1",
        }
        with self.assertRaises(ValueError):
            registry.mint(**{**base, "usage": "model_memory"})
        with self.assertRaises(ValueError):
            registry.mint(**{**base, "runtime_owner": "somewhere_else"})
        with self.assertRaises(ValueError):
            registry.mint(**{**base, "locator_kind": "paragraph"})
        with self.assertRaises(ValueError):
            registry.record_access(channel="kb_search", status="maybe")

    def test_mint_requires_document_identity_and_a_real_locator(self) -> None:
        registry = _registry()
        base = {
            "document_id": "doc-1",
            "document_name": "指南",
            "usage": USAGE_CITATION,
            "runtime_owner": RUNTIME_OWNER_CHAT,
        }
        with self.assertRaises(ValueError):
            registry.mint(**{**base, "document_id": "   ", "chunk_id": "chunk-1"})
        with self.assertRaises(ValueError):
            registry.mint(**{**base, "document_name": "   ", "chunk_id": "chunk-1"})
        with self.assertRaises(ValueError):
            # locator_kind=chunk without a chunk_id would be an invented locator.
            registry.mint(**base)
        with self.assertRaises(ValueError):
            registry.mint(**{**base, "locator_kind": LOCATOR_KIND_PAGE})

    def test_typed_canonical_and_lifecycle_scopes_are_preserved_exactly(self) -> None:
        scopes = (
            (
                {
                    "doc_id": "doc-canonical",
                    "active_parse_run_id": "parse-1",
                    "active_projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                },
                ("canonical", "parse-1", "projection-1", None, None),
            ),
            (
                {
                    "doc_id": "doc-approved",
                    "lifecycle_identity": "version-1",
                    "lifecycle_hash": "sha256:approved",
                    "retrieval_tier": "approved_derived",
                },
                ("approved_derived", None, None, "version-1", "sha256:approved"),
            ),
            (
                {
                    "doc_id": "doc-seed",
                    "lifecycle_identity": "revision-1",
                    "lifecycle_hash": "sha256:seed",
                    "retrieval_tier": "seed",
                },
                ("seed", None, None, "revision-1", "sha256:seed"),
            ),
        )
        for index, (scope, expected) in enumerate(scopes, start=1):
            with self.subTest(tier=scope["retrieval_tier"]):
                registry = _registry(request_id=f"typed-{index}")
                receipt = registry.mint(
                    document_id=scope["doc_id"],
                    document_name=f"文档 {index}",
                    usage=USAGE_CITATION,
                    runtime_owner=RUNTIME_OWNER_CHAT,
                    chunk_id=f"chunk-{index}",
                    exact_evidence_scope=scope,
                )
                self.assertEqual(
                    (
                        receipt.retrieval_tier,
                        receipt.parse_run_id,
                        receipt.projection_id,
                        receipt.lifecycle_identity,
                        receipt.lifecycle_hash,
                    ),
                    expected,
                )
                public = project_model_citations(registry, [receipt.source_ref])["sources"][0]
                self.assertEqual(public["retrieval_tier"], expected[0])
                restored_registry = _registry(request_id=f"restored-{index}")
                restored = restored_registry.restore_public(public)
                self.assertEqual(restored.to_public(), public)
                self.assertEqual(public["lifecycle_identity"], expected[3])
                self.assertEqual(public["lifecycle_hash"], expected[4])

    def test_restore_public_round_trips_legacy_receipt_and_rejects_tampered_seal(self) -> None:
        registry = _registry(request_id="legacy-source")
        source = _mint_kb(registry).to_public()
        restored = _registry(request_id="legacy-restored").restore_public(source)
        self.assertEqual(restored.to_public(), source)

        tampered = {**source, "document_name": "篡改后的标题"}
        with self.assertRaisesRegex(ValueError, "host_receipt_restore_seal_invalid"):
            _registry(request_id="tampered-restored").restore_public(tampered)

    def test_restore_public_deduplicates_equivalent_cross_request_aliases(self) -> None:
        first = _registry(request_id="search-1", registry_token="searchone")
        second = _registry(request_id="search-2", registry_token="searchtwo")
        first_public = _mint_kb(first).to_public()
        second_public = _mint_kb(second).to_public()
        self.assertNotEqual(first_public["source_ref"], second_public["source_ref"])

        restored = _registry(request_id="finalizer")
        canonical = restored.restore_public(first_public)
        alias = restored.restore_public(second_public)
        self.assertIs(alias, canonical)
        self.assertEqual(len(restored.receipts), 1)
        self.assertIs(restored.get(first_public["source_ref"]), canonical)
        self.assertIs(restored.get(second_public["source_ref"]), canonical)
        visible, reason = restored.find_by_document_name(canonical.document_name, canonical.page_no)
        self.assertIs(visible, canonical)
        self.assertEqual(reason, "")

        conflicting = _registry(request_id="search-3", registry_token="searchthree").mint(
            document_id=canonical.document_id,
            document_name=canonical.document_name,
            usage=canonical.usage,
            runtime_owner=canonical.runtime_owner,
            chunk_id=canonical.chunk_id,
            page_no=canonical.page_no,
            parse_run_id=canonical.parse_run_id,
            projection_id=canonical.projection_id,
            excerpt="different host-served excerpt",
        ).to_public()
        with self.assertRaisesRegex(ValueError, "host_receipt_restore_identity_conflict"):
            restored.restore_public(conflicting)

        same_ref_conflict = _registry(
            request_id="search-4", registry_token="searchone",
        ).mint(
            document_id=canonical.document_id,
            document_name=canonical.document_name,
            usage=canonical.usage,
            runtime_owner=canonical.runtime_owner,
            chunk_id=canonical.chunk_id,
            page_no=canonical.page_no,
            excerpt="different content behind the same opaque ref",
        ).to_public()
        self.assertEqual(same_ref_conflict["source_ref"], first_public["source_ref"])
        with self.assertRaisesRegex(ValueError, "host_receipt_restore_identity_conflict"):
            restored.restore_public(same_ref_conflict)

    def test_typed_scope_missing_mixed_or_tampered_identity_fails_closed(self) -> None:
        registry = _registry()
        base = {
            "document_id": "doc-1",
            "document_name": "指南",
            "usage": USAGE_CITATION,
            "runtime_owner": RUNTIME_OWNER_CHAT,
            "chunk_id": "chunk-1",
        }
        invalid_scopes = (
            {
                "doc_id": "doc-other",
                "active_parse_run_id": "parse-1",
                "active_projection_id": "projection-1",
                "retrieval_tier": "canonical",
            },
            {
                "doc_id": "doc-1",
                "lifecycle_identity": "version-1",
                "lifecycle_hash": "",
                "retrieval_tier": "approved_derived",
            },
            {
                "doc_id": "doc-1",
                "lifecycle_identity": "version-1",
                "lifecycle_hash": "sha256:x",
                "retrieval_tier": "approved_derived",
                "active_parse_run_id": "parse-forged",
            },
        )
        for scope in invalid_scopes:
            with self.subTest(scope=scope):
                with self.assertRaises(ValueError):
                    registry.mint(**base, exact_evidence_scope=scope)
        with self.assertRaisesRegex(ValueError, "mixed_evidence_scope"):
            registry.mint(
                **base,
                parse_run_id="parse-1",
                projection_id="projection-1",
                exact_evidence_scope={
                    "doc_id": "doc-1",
                    "lifecycle_identity": "version-1",
                    "lifecycle_hash": "sha256:x",
                    "retrieval_tier": "approved_derived",
                },
            )


if __name__ == "__main__":
    unittest.main()
