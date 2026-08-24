from __future__ import annotations

import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

import psycopg
from psycopg.rows import dict_row

# Import the low-level stack before individual gateway tests temporarily patch
# app.core.config.get_settings. Otherwise pg_fts can first import that patched
# callable and leak a SimpleNamespace fixture into later test modules.
import app.retrieval.pg_qdrant_stack  # noqa: F401

from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    DocumentRetrievalGatewayError,
    RETRIEVAL_CONTRACT_VERSION,
    RETRIEVAL_RECEIPT_VERSION,
    RequestedScope,
    ResolvedRetrievalScope,
    fetch_evidence,
    resolve_retrieval_scope,
    search,
    traverse_structure,
    _explicit_clause_references,
    _is_exact_clause_prefix,
    _expand_parent_contexts,
    _evidence_text_hash,
    _hydrate_search_unit_groups,
    _DeadlineBudget,
    _PostgresDeadlineConnection,
    _RetrievalDeadlineExceeded,
    _resolve_authoritative_display_metadata,
    _token_count,
)
from app.services.document_ingest_contract import unicode_tokenizer_v1
from app.services.document_version_scope_service import (
    ApprovedDerivedScope,
    CanonicalDocumentScope,
    DocumentScopeError,
    DocumentVersionScope,
    SeedScope,
    active_kb_chunk_filter,
    active_version_predicate,
    kb_chunk_version_filter,
    resolve_document_version_scope,
)


class TypedDocumentScopeTests(unittest.TestCase):
    def test_non_table_candidate_does_not_gain_an_empty_structural_identity(self) -> None:
        from app.services import document_retrieval_gateway as gateway

        scope = gateway.ResolvedRetrievalScope(
            authorization_scope_hash="sha256:scope",
            authorization_kind="user_chat",
            actor_user_id="user-1",
            canonical_scopes=(
                CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
            ),
            approved_derived_scopes=(),
            seed_scopes=(),
            document_source_scopes=(),
            denied_requested_ids=(),
            denied_source_run_ids=(),
            _display_metadata=(
                gateway._DocumentDisplayMetadata("doc-1", "Document 1"),
            ),
            _seal=gateway._RESOLVED_SCOPE_SEAL,
        )
        candidates = gateway._validated_candidates(
            [{
                "doc_id": "doc-1",
                "parse_run_id": "parse-1",
                "projection_id": "projection-1",
                "retrieval_tier": "canonical",
                "chunk_id": "chunk-1",
                "source_unit_id": "unit-1",
                "evidence_text": "普通段落证据。",
                "evidence_text_hash": "sha256:" + "1" * 64,
                "page_no": 2,
                "paragraph_id": "block:block-1:window:1",
                "source_ref": {"unit_kind": "block", "block_id": "block-1"},
            }],
            scope,
        )

        self.assertEqual(len(candidates), 1)
        self.assertNotIn("structural_ref", candidates[0])
        self.assertNotIn("structural_ref", candidates[0]["source_identity"])

    def test_table_row_structural_ref_requires_matching_projection_identity(self) -> None:
        from app.services.document_retrieval_gateway import _trusted_structural_ref

        hit = {
            "paragraph_id": "table:table-1:row:row-2:window:1",
            "page_no": 4,
            "source_ref": {
                "unit_kind": "table_row",
                "table_id": "table-1",
                "row_id": "row-2",
                "cell_ids": ["c21", "c22", "c23"],
                "row_index": 2,
                "page_no": 4,
                "paired_structure_kind": "html",
                "paired_structure_hash": "sha256:" + "a" * 64,
            },
        }

        trusted = _trusted_structural_ref(hit)

        self.assertEqual(trusted["table_id"], "table-1")
        self.assertEqual(trusted["row_id"], "row-2")
        self.assertEqual(trusted["cell_ids"], ["c21", "c22", "c23"])
        self.assertEqual(trusted["paired_structure_kind"], "html")
        self.assertEqual(
            _trusted_structural_ref(
                {**hit, "paragraph_id": "table:table-1:row:row-other:window:1"}
            ),
            {},
        )

    def test_figure_edge_structural_ref_requires_matching_projection_identity(self) -> None:
        from app.services.document_retrieval_gateway import _trusted_structural_ref

        hit = {
            "paragraph_id": "figure:figure-1:edge:edge-2:window:1",
            "page_no": 9,
            "source_ref": {
                "unit_kind": "figure_edge",
                "figure_id": "figure-1",
                "edge_id": "edge-2",
                "from_node_id": "node-a",
                "to_node_id": "node-b",
                "page_no": 9,
                "graph_hash": "sha256:" + "b" * 64,
                "asset_hash": "sha256:" + "c" * 64,
                "paired_structure_kind": "mermaid",
                "paired_structure_hash": "sha256:" + "d" * 64,
            },
        }

        trusted = _trusted_structural_ref(hit)

        self.assertEqual(trusted["unit_kind"], "figure_edge")
        self.assertEqual(trusted["edge_id"], "edge-2")
        self.assertEqual(trusted["from_node_id"], "node-a")
        self.assertEqual(
            _trusted_structural_ref({**hit, "paragraph_id": "figure:figure-1:edge:edge-other:window:1"}),
            {},
        )

    @patch("app.services.document_retrieval_gateway.load_document_ir_view")
    def test_structure_hydration_attaches_exact_html_to_every_table_hit(self, load_ir) -> None:
        from app.services.document_retrieval_gateway import _hydrate_structural_refs

        html = "<table><tr><td>值</td></tr></table>"
        structure_hash = "sha256:" + "e" * 64
        load_ir.return_value = {
            "source_document_id": "doc-1",
            "document_ir": {
                "tables": [{
                    "table_id": "table-1",
                    "structure_html": html,
                    "structure_html_hash": structure_hash,
                }],
            },
        }
        candidates = [
            {
                "doc_id": "doc-1", "parse_run_id": "parse-1",
                "exact_evidence_scope": {"active_parse_run_id": "parse-1"},
                "structural_ref": {
                    "unit_kind": "table_row", "table_id": "table-1",
                    "paired_structure_hash": structure_hash,
                },
                "source_identity": {},
            },
            {
                "doc_id": "doc-1", "parse_run_id": "parse-1",
                "exact_evidence_scope": {"active_parse_run_id": "parse-1"},
                "structural_ref": {
                    "unit_kind": "table_row", "table_id": "table-1",
                    "paired_structure_hash": structure_hash,
                },
                "source_identity": {},
            },
        ]

        _hydrate_structural_refs(object(), candidates)

        self.assertEqual(candidates[0]["structural_ref"]["structure_raw"], html)
        self.assertEqual(candidates[1]["structural_ref"]["structure_raw"], html)
        self.assertEqual(candidates[1]["structural_ref"]["structure_hydration_status"], "exact")
        load_ir.assert_called_once_with(ANY, "parse-1")

    @patch("app.services.document_retrieval_gateway.load_document_ir_view")
    def test_structure_hydration_drops_only_the_tampered_structural_hit(self, load_ir) -> None:
        from app.services.document_retrieval_gateway import _hydrate_structural_refs

        load_ir.return_value = {
            "source_document_id": "doc-1",
            "document_ir": {
                "tables": [{
                    "table_id": "table-1",
                    "structure_html": "<table></table>",
                    "structure_html_hash": "sha256:" + "1" * 64,
                }],
            },
        }
        candidates = [
            {
                "doc_id": "doc-1", "parse_run_id": "parse-1",
                "structural_ref": {
                    "unit_kind": "table_row", "table_id": "table-1",
                    "paired_structure_hash": "sha256:" + "2" * 64,
                },
            },
            {"doc_id": "doc-1", "evidence_text": "普通正文"},
        ]

        _hydrate_structural_refs(object(), candidates)

        self.assertEqual(candidates, [{"doc_id": "doc-1", "evidence_text": "普通正文"}])

    @patch("app.services.document_retrieval_gateway.fetch_all")
    @patch("app.services.document_retrieval_gateway.load_document_ir_view")
    def test_structure_hydration_persisted_graph_rejection_overrides_embedded_acceptance(
        self, load_ir, fetch_reviews
    ) -> None:
        from app.services.document_retrieval_gateway import _hydrate_structural_refs

        mermaid = "flowchart TD\n  n1[开始] --> n2[结束]"
        structure_hash = "sha256:" + "d" * 64
        graph_hash = "sha256:" + "b" * 64
        load_ir.return_value = {
            "source_document_id": "doc-1",
            "document_ir": {
                "figures": [{
                    "figure_id": "figure-1",
                    "graph_extraction_status": "structured",
                    "graph_review_status": "accepted",
                    "graph_hash": graph_hash,
                    "structure_review": {
                        "decision": "accepted",
                        "graph_hash": graph_hash,
                        "reviewer_user_id": "admin-1",
                    },
                    "structure_mermaid": mermaid,
                    "structure_mermaid_hash": structure_hash,
                }],
            },
        }
        fetch_reviews.return_value = [{
            "review_id": "review-2",
            "figure_id": "figure-1",
            "graph_hash": graph_hash,
            "decision": "rejected",
            "reviewer_user_id": "admin-2",
            "reviewed_at": "2026-08-21T00:00:00Z",
        }]
        candidates = [{
            "doc_id": "doc-1",
            "parse_run_id": "parse-1",
            "exact_evidence_scope": {"active_parse_run_id": "parse-1"},
            "structural_ref": {
                "unit_kind": "figure_edge",
                "figure_id": "figure-1",
                "edge_id": "edge-1",
                "graph_hash": graph_hash,
                "paired_structure_hash": structure_hash,
            },
        }]

        _hydrate_structural_refs(object(), candidates)

        self.assertEqual(candidates, [])
        fetch_reviews.assert_called_once_with(ANY, ANY, ("parse-1",))

    @patch("app.services.document_retrieval_gateway.fetch_all")
    @patch("app.services.document_retrieval_gateway.load_document_ir_view")
    def test_graph_review_scan_failure_drops_graph_but_keeps_prose(
        self, load_ir, fetch_reviews
    ) -> None:
        graph_hash = "sha256:" + "b" * 64
        structure_hash = "sha256:" + "d" * 64
        load_ir.return_value = {
            "source_document_id": "doc-1",
            "document_ir": {
                "figures": [{
                    "figure_id": "figure-1",
                    "graph_extraction_status": "structured",
                    "graph_review_status": "accepted",
                    "graph_hash": graph_hash,
                    "structure_review": {
                        "decision": "accepted",
                        "graph_hash": graph_hash,
                        "reviewer_user_id": "admin-1",
                    },
                    "structure_mermaid": "flowchart TD",
                    "structure_mermaid_hash": structure_hash,
                }],
            },
        }
        fetch_reviews.side_effect = RuntimeError("review store unavailable")
        candidates = [
            {
                "doc_id": "doc-1",
                "parse_run_id": "parse-1",
                "exact_evidence_scope": {"active_parse_run_id": "parse-1"},
                "structural_ref": {
                    "unit_kind": "figure_edge",
                    "figure_id": "figure-1",
                    "edge_id": "edge-1",
                    "graph_hash": graph_hash,
                    "paired_structure_hash": structure_hash,
                },
            },
            {"doc_id": "doc-1", "evidence_text": "普通正文"},
        ]

        from app.services.document_retrieval_gateway import _hydrate_structural_refs
        _hydrate_structural_refs(object(), candidates)

        self.assertEqual(candidates, [{"doc_id": "doc-1", "evidence_text": "普通正文"}])

    def test_deadline_degradation_drops_only_unhydrated_structural_candidates(self) -> None:
        from app.services.document_retrieval_gateway import _drop_unhydrated_structural_candidates

        candidates = [
            {"chunk_id": "prose-1", "evidence_text": "普通正文"},
            {
                "chunk_id": "table-unverified",
                "structural_ref": {"unit_kind": "table_row"},
            },
            {
                "chunk_id": "flow-exact",
                "structural_ref": {
                    "unit_kind": "figure_edge",
                    "structure_hydration_status": "exact",
                    "structure_raw": "flowchart TD",
                },
            },
        ]

        _drop_unhydrated_structural_candidates(candidates)

        self.assertEqual(
            [candidate["chunk_id"] for candidate in candidates],
            ["prose-1", "flow-exact"],
        )

    def test_active_chunk_predicates_pin_parse_and_projection_as_one_pair(self) -> None:
        subquery = active_version_predicate(alias="kc")
        joined = active_kb_chunk_filter(alias="kc", doc_alias="d")

        self.assertIn("kc.parse_run_id IS NOT DISTINCT FROM", subquery)
        self.assertIn("kc.projection_id IS NOT DISTINCT FROM", subquery)
        self.assertIn("active_retrieval_projection_id", subquery)
        self.assertEqual(
            joined,
            "(kc.parse_run_id IS NOT DISTINCT FROM d.active_parse_run_id "
            "AND kc.projection_id IS NOT DISTINCT FROM "
            "d.active_retrieval_projection_id)",
        )

    def test_v3_scope_classifies_all_three_tiers(self) -> None:
        rows = [
            {
                "document_state": {
                    "doc_id": "canonical",
                    "active_parse_run_id": "parse-1",
                    "active_retrieval_projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                }
            },
            {
                "document_state": {
                    "doc_id": "approved",
                    "retrieval_tier": "approved_derived",
                    "lifecycle_identity": "version-1",
                    "lifecycle_hash": "hash-1",
                }
            },
            {
                "document_state": {
                    "doc_id": "seed",
                    "retrieval_tier": "seed",
                    "lifecycle_identity": "revision-1",
                    "lifecycle_hash": "hash-2",
                }
            },
        ]
        with patch("app.core.database.fetch_all", return_value=rows):
            scope = resolve_document_version_scope(
                object(), ["canonical", "approved", "seed"], require_projection=True
            )

        self.assertEqual(
            scope.canonical_triples,
            (("canonical", "parse-1", "projection-1"),),
        )
        self.assertEqual(scope.approved_derived_scopes[0].lifecycle_identity, "version-1")
        self.assertEqual(scope.seed_scopes[0].lifecycle_hash, "hash-2")
        predicate, params = kb_chunk_version_filter(scope, require_projection=True)
        self.assertIn("projection_id", predicate)
        self.assertIn("approved_derived", predicate)
        self.assertIn("lifecycle_identity", predicate)
        self.assertIn(["projection-1"], params)

    def test_v2_can_observe_parse_only_scope_but_v3_fails_closed(self) -> None:
        rows = [{
            "doc_id": "doc-1",
            "active_parse_run_id": "parse-1",
            "retrieval_tier": "canonical",
        }]
        with patch("app.core.database.fetch_all", return_value=rows):
            compatible = resolve_document_version_scope(object(), ["doc-1"])
        self.assertEqual(compatible.canonical_pairs, (("doc-1", "parse-1"),))
        self.assertEqual(compatible.missing_projection_doc_ids, ("doc-1",))

        with patch("app.core.database.fetch_all", return_value=rows):
            with self.assertRaisesRegex(DocumentScopeError, "projection_scope_missing"):
                resolve_document_version_scope(
                    object(), ["doc-1"], require_projection=True
                )

    def test_unclassified_null_run_is_v2_legacy_and_v3_rejected(self) -> None:
        rows = [{"doc_id": "legacy", "active_parse_run_id": None}]
        with patch("app.core.database.fetch_all", return_value=rows):
            compatible = resolve_document_version_scope(object(), ["legacy"])
        self.assertEqual(compatible.legacy_doc_ids, ("legacy",))
        with patch("app.core.database.fetch_all", return_value=rows):
            with self.assertRaisesRegex(DocumentScopeError, "unclassified_evidence_tier"):
                resolve_document_version_scope(
                    object(), ["legacy"], require_projection=True
                )

    def test_parse_and_projection_do_not_imply_a_v3_tier(self) -> None:
        rows = [{
            "doc_id": "old-canonical",
            "active_parse_run_id": "parse-1",
            "active_retrieval_projection_id": "projection-1",
        }]
        with patch("app.core.database.fetch_all", return_value=rows):
            compatible = resolve_document_version_scope(object(), ["old-canonical"])
        self.assertEqual(compatible.canonical_pairs, (("old-canonical", "parse-1"),))
        self.assertEqual(compatible.canonical_scopes, ())
        with patch("app.core.database.fetch_all", return_value=rows):
            with self.assertRaisesRegex(DocumentScopeError, "unclassified_evidence_tier"):
                resolve_document_version_scope(
                    object(), ["old-canonical"], require_projection=True
                )

    def test_linearrag_legacy_compatibility_never_reads_a_new_projection(self) -> None:
        from app.services.document_version_scope_service import linearrag_projection_filter

        scope = DocumentVersionScope(
            canonical_pairs=(("parse-only", "parse-1"),),
            legacy_doc_ids=("legacy",),
        )
        predicate, _params = linearrag_projection_filter(scope, alias="te")
        self.assertEqual(predicate.count("projection_id IS NULL"), 2)


class GatewayScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.authoritative_titles: dict[str, str] = {}

        def _metadata(_conn, version_scope):
            return tuple(
                SimpleNamespace(
                    doc_id=item.doc_id,
                    doc_title=self.authoritative_titles.get(
                        item.doc_id, f"当前标题-{item.doc_id}"
                    ),
                )
                for item in version_scope.exact_evidence_scopes
            )

        self.display_metadata_patcher = patch(
            "app.services.document_retrieval_gateway."
            "_resolve_authoritative_display_metadata",
            side_effect=_metadata,
        )
        self.display_metadata = self.display_metadata_patcher.start()
        self.addCleanup(self.display_metadata_patcher.stop)

    def _canonical_version_scope(self) -> DocumentVersionScope:
        canonical = CanonicalDocumentScope("readable", "parse-1", "projection-1")
        return DocumentVersionScope(
            canonical_pairs=(("readable", "parse-1"),),
            canonical_scopes=(canonical,),
        )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_rename_changes_display_snapshot_without_changing_scope_identity(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        resolve_version.return_value = self._canonical_version_scope()
        context = AuthorizationContext(kind="user_chat", actor_user_id="user-1")
        requested = RequestedScope(requested_doc_ids=("readable",))

        self.authoritative_titles["readable"] = "投影建立时的旧标题.pdf"
        before = resolve_retrieval_scope(object(), context, requested)
        self.authoritative_titles["readable"] = "用户重命名后的标题.pdf"
        after = resolve_retrieval_scope(object(), context, requested)

        self.assertEqual(before.authorization_scope_hash, after.authorization_scope_hash)
        self.assertEqual(before.document_version_scope, after.document_version_scope)
        self.assertEqual(
            before.authoritative_doc_title("readable"),
            "投影建立时的旧标题.pdf",
        )
        self.assertEqual(
            after.authoritative_doc_title("readable"),
            "用户重命名后的标题.pdf",
        )

    @patch("app.services.document_retrieval_gateway.fetch_all")
    def test_display_metadata_is_db_authoritative_for_canonical_and_typed_tiers(
        self,
        fetch_rows: MagicMock,
    ) -> None:
        canonical = CanonicalDocumentScope("canonical", "parse-1", "projection-1")
        approved = ApprovedDerivedScope("approved", "version-1", "hash-1")
        version_scope = DocumentVersionScope(
            canonical_pairs=(("canonical", "parse-1"),),
            canonical_scopes=(canonical,),
            approved_derived_scopes=(approved,),
        )
        fetch_rows.return_value = [
            {
                "doc_id": "canonical",
                "doc_title": "重命名后的原文.pdf",
                "active_parse_run_id": "parse-1",
                "active_retrieval_projection_id": "projection-1",
                "retrieval_tier": "canonical",
                "lifecycle_identity": None,
                "lifecycle_hash": None,
            },
            {
                "doc_id": "approved",
                "doc_title": "重命名后的审核知识",
                "active_parse_run_id": None,
                "active_retrieval_projection_id": None,
                "retrieval_tier": "approved_derived",
                "lifecycle_identity": "version-1",
                "lifecycle_hash": "hash-1",
            },
        ]

        # Exercise the real resolver rather than this class's default stub.
        self.display_metadata_patcher.stop()
        try:
            metadata = _resolve_authoritative_display_metadata(
                object(), version_scope
            )
        finally:
            self.display_metadata = self.display_metadata_patcher.start()

        self.assertEqual(
            [(item.doc_id, item.doc_title) for item in metadata],
            [
                ("canonical", "重命名后的原文.pdf"),
                ("approved", "重命名后的审核知识"),
            ],
        )
        self.assertIn("active_retrieval_projection_id", fetch_rows.call_args.args[1])

    @patch("app.services.document_retrieval_gateway.fetch_all")
    def test_display_metadata_fails_if_identity_changed_between_scope_reads(
        self,
        fetch_rows: MagicMock,
    ) -> None:
        canonical = CanonicalDocumentScope("canonical", "parse-1", "projection-1")
        fetch_rows.return_value = [{
            "doc_id": "canonical",
            "doc_title": "当前标题.pdf",
            "active_parse_run_id": "parse-2",
            "active_retrieval_projection_id": "projection-2",
            "retrieval_tier": "canonical",
        }]

        self.display_metadata_patcher.stop()
        try:
            with self.assertRaisesRegex(
                DocumentRetrievalGatewayError,
                "document_scope_changed_during_resolution",
            ):
                _resolve_authoritative_display_metadata(
                    object(),
                    DocumentVersionScope(
                        canonical_pairs=(("canonical", "parse-1"),),
                        canonical_scopes=(canonical,),
                    ),
                )
        finally:
            self.display_metadata = self.display_metadata_patcher.start()

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable", "also-readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_requested_scope_is_intersected_with_readable(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        resolve_version.return_value = self._canonical_version_scope()
        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(kind="user_chat", actor_user_id="user-1"),
            RequestedScope(requested_doc_ids=("readable", "private")),
        )
        self.assertEqual(resolved.doc_ids, ("readable",))
        self.assertEqual(resolved.denied_requested_ids, ("private",))
        resolve_version.assert_called_once_with(
            unittest.mock.ANY, ["readable"], require_projection=True
        )

    def test_all_readable_keeps_canonical_and_skips_unclassified_history(self) -> None:
        rows = [
            {
                "document_state": {
                    "doc_id": "canonical",
                    "active_parse_run_id": "parse-1",
                    "active_retrieval_projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                }
            },
            {
                "document_state": {
                    "doc_id": "legacy-unclassified",
                    "active_parse_run_id": None,
                    "retrieval_tier": None,
                }
            },
        ]
        with patch(
            "app.services.document_retrieval_gateway.fetch_one",
            return_value={"user_id": "user-1", "role": "member", "is_active": True},
        ), patch(
            "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
            return_value=["canonical", "legacy-unclassified"],
        ), patch("app.core.database.fetch_all", return_value=rows):
            resolved = resolve_retrieval_scope(
                object(),
                AuthorizationContext(kind="user_chat", actor_user_id="user-1"),
                RequestedScope(all_readable=True),
            )

        self.assertEqual(resolved.doc_ids, ("canonical",))
        self.assertEqual(
            resolved.document_version_scope.canonical_triples,
            (("canonical", "parse-1", "projection-1"),),
        )
        self.assertEqual(resolved.document_version_scope.legacy_doc_ids, ())
        self.assertEqual(resolved.document_version_scope.unclassified_doc_ids, ())

    def test_explicit_unclassified_document_still_fails_closed_with_all_readable(
        self,
    ) -> None:
        rows = [
            {
                "document_state": {
                    "doc_id": "legacy-unclassified",
                    "active_parse_run_id": None,
                    "retrieval_tier": None,
                }
            },
        ]
        with patch(
            "app.services.document_retrieval_gateway.fetch_one",
            return_value={"user_id": "user-1", "role": "member", "is_active": True},
        ), patch(
            "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
            return_value=["canonical", "legacy-unclassified"],
        ), patch("app.core.database.fetch_all", return_value=rows):
            with self.assertRaisesRegex(
                DocumentRetrievalGatewayError,
                "unclassified_evidence_tier",
            ):
                resolve_retrieval_scope(
                    object(),
                    AuthorizationContext(kind="user_chat", actor_user_id="user-1"),
                    RequestedScope(
                        requested_doc_ids=("legacy-unclassified",),
                        all_readable=True,
                    ),
                )

    def test_explicit_projectionless_document_still_fails_closed_with_all_readable(
        self,
    ) -> None:
        rows = [
            {
                "document_state": {
                    "doc_id": "projectionless",
                    "active_parse_run_id": "parse-1",
                    "active_retrieval_projection_id": None,
                    "retrieval_tier": "canonical",
                }
            },
        ]
        with patch(
            "app.services.document_retrieval_gateway.fetch_one",
            return_value={"user_id": "user-1", "role": "member", "is_active": True},
        ), patch(
            "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
            return_value=["canonical", "projectionless"],
        ), patch("app.core.database.fetch_all", return_value=rows):
            with self.assertRaisesRegex(
                DocumentRetrievalGatewayError,
                "projection_scope_missing",
            ):
                resolve_retrieval_scope(
                    object(),
                    AuthorizationContext(kind="user_chat", actor_user_id="user-1"),
                    RequestedScope(
                        requested_doc_ids=("projectionless",),
                        all_readable=True,
                    ),
                )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["pinned", "outside-run"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_all_readable_cannot_expand_a_persisted_run_scope(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "run_id": "run-1",
                    "owner_user_id": "user-1",
                    "runtime_options_json": {
                        "kb_scope": {"doc_ids": ["pinned"]},
                    },
                }
            },
        ]
        canonical = CanonicalDocumentScope("pinned", "parse-1", "projection-1")
        resolve_version.return_value = DocumentVersionScope(
            canonical_pairs=(("pinned", "parse-1"),),
            canonical_scopes=(canonical,),
        )

        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="review_run",
                actor_user_id="user-1",
                persisted_run_id="run-1",
            ),
            RequestedScope(all_readable=True),
        )

        self.assertEqual(resolved.doc_ids, ("pinned",))
        resolve_version.assert_called_once_with(
            unittest.mock.ANY,
            ["pinned"],
            require_projection=False,
        )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids_for_skill",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable", "not-bound"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_skill_run_reloads_published_version_and_intersects_frozen_binding(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
        skill_readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "run_id": "run-1",
                    "user_id": "user-1",
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                    "options_json": {
                        "skill_run_context": {
                            "kb_scope": {"doc_ids": ["readable", "not-bound"]}
                        }
                    },
                }
            },
            {
                "skill_version_id": "version-1",
                "skill_id": "skill-1",
                "is_published": 1,
            },
        ]
        resolve_version.return_value = self._canonical_version_scope()
        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="skill_run",
                actor_user_id="user-1",
                persisted_run_id="run-1",
                skill_version_id="version-1",
            ),
            RequestedScope(requested_doc_ids=("readable", "not-bound")),
        )
        self.assertEqual(resolved.doc_ids, ("readable",))
        self.assertEqual(resolved.skill_version_id, "version-1")
        skill_readable.assert_called_once_with(
            unittest.mock.ANY,
            user_id="user-1",
            is_admin=False,
            skill_id="skill-1",
        )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope",
        return_value=DocumentVersionScope(),
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids_for_skill",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_skill_run_accepts_explicit_empty_frozen_scope(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
        _skill_readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "user_id": "user-1",
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                    "options_json": {"kb_scope": {"doc_ids": []}},
                }
            },
            {
                "skill_version_id": "version-1",
                "skill_id": "skill-1",
                "is_published": 1,
            },
        ]
        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="skill_run",
                actor_user_id="user-1",
                persisted_run_id="run-1",
            ),
            RequestedScope(requested_doc_ids=("readable",)),
        )

        self.assertTrue(resolved.is_empty())
        resolve_version.assert_called_once_with(
            unittest.mock.ANY, [], require_projection=True
        )

    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_skill_run_rejects_unpublished_persisted_version(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "run_id": "run-1",
                    "user_id": "user-1",
                    "skill_id": "skill-1",
                    "skill_version_id": "draft-1",
                }
            },
            {"skill_version_id": "draft-1", "skill_id": "skill-1", "is_published": 0},
        ]
        with self.assertRaisesRegex(
            DocumentRetrievalGatewayError, "published_skill_version_required"
        ):
            resolve_retrieval_scope(
                object(),
                AuthorizationContext(
                    kind="skill_run",
                    actor_user_id="user-1",
                    persisted_run_id="run-1",
                ),
                RequestedScope(requested_doc_ids=("readable",)),
            )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable", "outside-run"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_review_run_accepts_persisted_legacy_frozen_scope(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "run_id": "run-1",
                    "owner_user_id": "user-1",
                    "runtime_options_json": {
                        "_accessible_kb_doc_ids": ["readable"],
                    },
                }
            },
        ]
        resolve_version.return_value = self._canonical_version_scope()
        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="review_run",
                actor_user_id="user-1",
                persisted_run_id="run-1",
            ),
            RequestedScope(requested_doc_ids=("readable", "outside-run")),
        )
        self.assertEqual(resolved.doc_ids, ("readable",))

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope",
        return_value=DocumentVersionScope(),
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_review_run_accepts_explicit_empty_legacy_scope(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
        _resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "owner_user_id": "user-1",
                    "runtime_options_json": {"_accessible_kb_doc_ids": []},
                }
            },
        ]
        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="review_run",
                actor_user_id="user-1",
                persisted_run_id="run-1",
            ),
            RequestedScope(requested_doc_ids=("readable",)),
        )

        self.assertTrue(resolved.is_empty())

    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable", "other"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_review_run_rejects_conflicting_persisted_scopes(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "owner_user_id": "user-1",
                    "runtime_options_json": {
                        "kb_scope": {"doc_ids": ["readable"]},
                        "_accessible_kb_doc_ids": ["other"],
                    },
                }
            },
        ]
        with self.assertRaisesRegex(
            DocumentRetrievalGatewayError, "persisted_run_scope_conflict"
        ):
            resolve_retrieval_scope(
                object(),
                AuthorizationContext(
                    kind="review_run",
                    actor_user_id="user-1",
                    persisted_run_id="run-1",
                ),
                RequestedScope(requested_doc_ids=("readable",)),
            )

    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_review_run_rejects_malformed_legacy_scope(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {
                "run_state": {
                    "owner_user_id": "user-1",
                    "runtime_options_json": {
                        "_accessible_kb_doc_ids": "readable",
                    },
                }
            },
        ]
        with self.assertRaisesRegex(
            DocumentRetrievalGatewayError, "legacy_run_scope_malformed"
        ):
            resolve_retrieval_scope(
                object(),
                AuthorizationContext(
                    kind="review_run",
                    actor_user_id="user-1",
                    persisted_run_id="run-1",
                ),
                RequestedScope(requested_doc_ids=("readable",)),
            )

    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_admin_diagnostic_role_is_resolved_from_db(self, _fetch_one: MagicMock) -> None:
        with self.assertRaisesRegex(
            DocumentRetrievalGatewayError, "admin_diagnostic_forbidden"
        ):
            resolve_retrieval_scope(
                object(),
                AuthorizationContext(kind="admin_diagnostic", actor_user_id="user-1"),
                RequestedScope(all_readable=True),
            )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope",
        return_value=DocumentVersionScope(),
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_all",
        return_value=[],
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=[],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_content_validation_recovers_active_actor_from_persisted_deployment(
        self,
        fetch_row: MagicMock,
        _readable: MagicMock,
        _fetch_all: MagicMock,
        _resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {
                "import_id": "deployment-1",
                "status": "validation_required",
                "job_generation": 4,
                "job_id": "owner-4",
                "created_by": "publisher-1",
            },
            {"user_id": "publisher-1", "role": "member", "is_active": True},
        ]
        scope = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="content_validation",
                actor_user_id="forged-admin",
                deployment_id="deployment-1",
                generation=4,
                owner_token="owner-4",
            ),
            RequestedScope(),
        )
        self.assertEqual(scope.actor_user_id, "publisher-1")
        self.assertEqual(scope.deployment_id, "deployment-1")
        self.assertEqual(scope.generation, 4)
        _readable.assert_called_once_with(
            unittest.mock.ANY, user_id="publisher-1", is_admin=False
        )

    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_content_validation_rejects_stale_owner_token(
        self, fetch_row: MagicMock
    ) -> None:
        fetch_row.return_value = {
            "import_id": "deployment-1",
            "status": "validation_required",
            "job_generation": 4,
            "job_id": "current-owner",
            "created_by": "publisher-1",
        }
        with self.assertRaisesRegex(
            DocumentRetrievalGatewayError, "content_validation_owner_mismatch"
        ):
            resolve_retrieval_scope(
                object(),
                AuthorizationContext(
                    kind="content_validation",
                    deployment_id="deployment-1",
                    generation=4,
                    owner_token="stale-owner",
                ),
                RequestedScope(),
            )

    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_content_validation_requires_persisted_actor_to_still_be_active(
        self, fetch_row: MagicMock
    ) -> None:
        fetch_row.side_effect = [
            {
                "import_id": "deployment-1",
                "status": "validation_required",
                "job_generation": 4,
                "job_id": "owner-4",
                "created_by": "publisher-1",
            },
            {"user_id": "publisher-1", "role": "admin", "is_active": False},
        ]
        with self.assertRaisesRegex(DocumentRetrievalGatewayError, "actor_not_authenticated"):
            resolve_retrieval_scope(
                object(),
                AuthorizationContext(
                    kind="content_validation",
                    deployment_id="deployment-1",
                    generation=4,
                    owner_token="owner-4",
                ),
                RequestedScope(),
            )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_search_resolves_scope_once_and_reuses_exact_triple(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        version_scope = self._canonical_version_scope()
        resolve_version.return_value = version_scope
        hit = {
            "chunk_id": "child-1",
            "doc_id": "readable",
            "run_id": "parse-1",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "canonical",
            "evidence_text": "可信原文。",
            "semantic_parent_id": "parent-1",
            "retrieval_score": 0.9,
        }
        parent_rows = [
            {
                "kb_chunk_id": "child-1",
                "doc_id": "readable",
                "parse_run_id": "parse-1",
                "projection_id": "projection-1",
                "semantic_parent_id": "parent-1",
                "child_order_in_parent": 0,
                "evidence_text": "可信原文。",
            }
        ]
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[hit],
        ) as hybrid, patch(
            "app.services.document_retrieval_gateway.fetch_all",
            return_value=parent_rows,
        ):
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("readable",)),
                candidate_budget=12,
                context_token_budget=20,
            )

        resolve_version.assert_called_once()
        self.assertEqual(
            hybrid.call_args.kwargs["doc_projection_triples"],
            [("readable", "parse-1", "projection-1")],
        )
        self.assertEqual(bundle.candidates[0]["child_id"], "child-1")
        self.assertEqual(
            bundle.candidates[0]["source_identity"]["exact_evidence_scope"][
                "active_projection_id"
            ],
            "projection-1",
        )
        self.assertFalse(bundle.parent_contexts[0]["context_is_evidence"])
        self.assertFalse(bundle.receipt["complete"])

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_cross_projection_hit_fails_closed(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        resolve_version.return_value = self._canonical_version_scope()
        bad_hit = {
            "chunk_id": "child-1",
            "doc_id": "readable",
            "parse_run_id": "parse-1",
            "projection_id": "projection-old",
            "retrieval_tier": "canonical",
            "evidence_text": "旧投影文本",
        }
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[bad_hit],
        ):
            with self.assertRaisesRegex(
                DocumentRetrievalGatewayError, "tier_scope_mismatch"
            ):
                search(
                    object(),
                    query="问题",
                    authorization_context=AuthorizationContext(
                        kind="user_chat", actor_user_id="user-1"
                    ),
                    requested_scope=RequestedScope(requested_doc_ids=("readable",)),
                )

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["derived"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_noncanonical_search_passes_exact_lifecycle_scope(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        derived = ApprovedDerivedScope("derived", "version-1", "hash-1")
        resolve_version.return_value = DocumentVersionScope(
            approved_derived_scopes=(derived,)
        )
        self.authoritative_titles["derived"] = "当前审核知识标题"
        hit = {
            "chunk_id": "derived-child",
            "doc_id": "derived",
            "retrieval_tier": "approved_derived",
            "lifecycle_identity": "version-1",
            "lifecycle_hash": "hash-1",
            "doc_title": "旧审核知识标题",
            "evidence_text": "审核后证据",
            "retrieval_score": 0.8,
        }
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[hit],
        ) as hybrid:
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("derived",)),
            )

        self.assertEqual(
            hybrid.call_args.kwargs["lifecycle_scopes"],
            [("derived", "approved_derived", "version-1", "hash-1")],
        )
        self.assertEqual(bundle.candidates[0]["child_id"], "derived-child")
        self.assertEqual(bundle.candidates[0]["doc_title"], "当前审核知识标题")
        self.assertNotIn("noncanonical_semantic_reader_unavailable", bundle.limitations)

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_authoritative_query_embedding_is_reused_without_linearrag_reembedding(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        resolve_version.return_value = self._canonical_version_scope()
        vector = [0.25, 0.5]
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=True),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[],
        ) as hybrid, patch(
            "app.retrieval.pg_qdrant_stack.search_kb_linearrag_with_meta",
        ) as linearrag:
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("readable",)),
                candidate_budget=36,
                query_vector=vector,
                query_embedding_status="remote_ok",
            )

        linearrag.assert_not_called()
        self.assertIs(hybrid.call_args.kwargs["query_vector"], vector)
        self.assertTrue(hybrid.call_args.kwargs["query_vector_is_authoritative"])
        self.assertEqual(hybrid.call_args.kwargs["query_embedding_status"], "remote_ok")
        self.assertEqual(bundle.trace["candidate_budget"], 36)

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope",
        return_value=DocumentVersionScope(),
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=[],
    )
    @patch("app.services.document_retrieval_gateway.fetch_all")
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_persisted_legacy_source_run_is_denied_after_library_acl_revocation(
        self,
        fetch_row: MagicMock,
        fetch_rows: MagicMock,
        _readable: MagicMock,
        _resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {"user_id": "user-1"},
            {
                "document_context_json": json.dumps(
                    {
                        "context_type": "distilled_document_set_qa",
                        "documents": [{"run_id": "legacy-run-1"}],
                    }
                )
            },
        ]
        fetch_rows.side_effect = [
            [
                {
                    "distillation_run_id": "legacy-run-1",
                    "source_document_id": "revoked-doc",
                }
            ],
            [],
        ]

        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="user_chat",
                actor_user_id="user-1",
                session_id="session-1",
            ),
            RequestedScope(document_source_run_ids=("legacy-run-1",)),
        )

        self.assertEqual(resolved.document_source_scopes, ())
        self.assertEqual(resolved.denied_source_run_ids, ("legacy-run-1",))

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope",
        return_value=DocumentVersionScope(),
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable-doc"],
    )
    @patch("app.services.document_retrieval_gateway.fetch_all")
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_persisted_legacy_source_run_keeps_authorized_library_access(
        self,
        fetch_row: MagicMock,
        fetch_rows: MagicMock,
        _readable: MagicMock,
        _resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {"user_id": "user-1"},
            {
                "document_context_json": json.dumps(
                    {
                        "context_type": "distilled_document_set_qa",
                        "documents": [{"run_id": "legacy-run-1"}],
                    }
                )
            },
        ]
        fetch_rows.side_effect = [
            [
                {
                    "distillation_run_id": "legacy-run-1",
                    "source_document_id": "readable-doc",
                }
            ],
            [],
        ]

        resolved = resolve_retrieval_scope(
            object(),
            AuthorizationContext(
                kind="user_chat",
                actor_user_id="user-1",
                session_id="session-1",
            ),
            RequestedScope(document_source_run_ids=("legacy-run-1",)),
        )

        self.assertEqual(
            [item.run_id for item in resolved.document_source_scopes],
            ["legacy-run-1"],
        )
        self.assertEqual(resolved.denied_source_run_ids, ())

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_gateway_centrally_clamps_candidate_context_and_deadline_budgets(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        resolve_version.return_value = self._canonical_version_scope()
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[],
        ) as hybrid:
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("readable",)),
                candidate_budget=200,
                context_token_budget=9999,
                deadline_monotonic=10**12,
                query_embedding_status="budget_exhausted",
                semantic_enabled=False,
            )

        self.assertEqual(hybrid.call_args.kwargs["top_k"], 36)
        self.assertEqual(bundle.trace["candidate_budget"], 36)
        self.assertEqual(bundle.trace["context_token_budget"], 3200)
        self.assertLessEqual(bundle.trace["deadline_ms"], 8000)
        self.assertEqual(bundle.receipt["retrieval_status"], "failed")
        self.assertIn("semantic_budget_exhausted_degraded", bundle.limitations)

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope",
        return_value=DocumentVersionScope(),
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=[],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_all",
        return_value=[],
    )
    @patch("app.services.document_retrieval_gateway.fetch_one")
    def test_document_source_run_is_loaded_only_from_persisted_chat_context(
        self,
        fetch_row: MagicMock,
        _fetch_all: MagicMock,
        _readable: MagicMock,
        _resolve_version: MagicMock,
    ) -> None:
        fetch_row.side_effect = [
            {"user_id": "user-1", "role": "member", "is_active": True},
            {"user_id": "user-1"},
            {
                "document_context_json": json.dumps(
                    {"context_type": "document_source_qa", "source_run_id": "source-run-1"}
                )
            },
        ]
        source_hit = {
            "chunk_id": "source-child-1",
            "run_id": "source-run-1",
            "file_id": "file-1",
            "paragraph_id": "block:1",
            "text": "原始文档证据",
            "retrieval_score": 0.7,
        }
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_document_source_hybrid",
            return_value=([source_hit], {"retrieval_mode": "hybrid"}),
        ) as source_search:
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat",
                    actor_user_id="user-1",
                    session_id="session-1",
                ),
                requested_scope=RequestedScope(
                    document_source_run_ids=("source-run-1",)
                ),
                candidate_budget=36,
                context_token_budget=0,
                query_vector=[0.1, 0.2],
                query_embedding_status="remote_ok",
            )

        self.assertEqual(source_search.call_args.kwargs["run_ids"], ["source-run-1"])
        self.assertEqual(bundle.candidates[0]["evidence_text"], "原始文档证据")
        self.assertEqual(
            bundle.candidates[0]["exact_evidence_scope"],
            {"run_id": "source-run-1", "retrieval_tier": "document_source"},
        )
        self.assertEqual(bundle.trace["candidate_budget"], 36)

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_parent_expansion_caps_four_and_receipts_omitted_parent(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        resolve_version.return_value = self._canonical_version_scope()
        hits = [
            {
                "chunk_id": f"child-{index}",
                "doc_id": "readable",
                "run_id": "parse-1",
                "parse_run_id": "parse-1",
                "projection_id": "projection-1",
                "retrieval_tier": "canonical",
                "evidence_text": f"证据{index}",
                "semantic_parent_id": f"parent-{index}",
                "retrieval_score": 1.0 - index / 100,
            }
            for index in range(1, 6)
        ]
        parent_rows = [
            {
                "kb_chunk_id": f"child-{index}",
                "doc_id": "readable",
                "parse_run_id": "parse-1",
                "projection_id": "projection-1",
                "semantic_parent_id": f"parent-{index}",
                "child_order_in_parent": 0,
                "evidence_text": "小段",
            }
            for index in range(1, 6)
        ]
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=hits
        ) as hybrid, patch(
            "app.services.document_retrieval_gateway.fetch_all",
            return_value=parent_rows,
        ):
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("readable",)),
            )

        self.assertEqual(len(bundle.parent_contexts), 4)
        self.assertEqual(bundle.receipt["omitted_parent_ids"], ["parent-5"])
        self.assertTrue(bundle.receipt["context_truncated"])
        self.assertIn("context_truncated", bundle.limitations)
        self.assertIsInstance(hybrid.call_args.kwargs["deadline_monotonic"], float)
        self.assertEqual(bundle.trace["deadline_ms"], 3500)

    @patch("app.services.document_retrieval_gateway.resolve_retrieval_scope")
    @patch("app.services.document_retrieval_gateway.time.monotonic")
    def test_default_deadline_expires_before_provider(
        self, monotonic: MagicMock, resolve_scope: MagicMock
    ) -> None:
        monotonic.side_effect = [10.0, 14.0, 14.0, 14.0]
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        resolve_scope.return_value = scope
        bundle = search(
            object(),
            query="问题",
            authorization_context=AuthorizationContext(
                kind="user_chat", actor_user_id="user-1"
            ),
            requested_scope=RequestedScope(requested_doc_ids=("readable",)),
        )

        self.assertEqual(bundle.candidates, ())
        self.assertEqual(bundle.limitations, ("retrieval_deadline_exceeded",))

    def test_gateway_token_budget_uses_canonical_unicode_tokenizer(self) -> None:
        text = "奥A12，美。"
        self.assertEqual(_token_count(text), len(unicode_tokenizer_v1(text)))

    def test_explicit_clause_reference_requires_context_and_exact_boundary(self) -> None:
        self.assertEqual(
            _explicit_clause_references("共识意见6.3认为主要治疗方法是什么？"),
            ("6.3",),
        )
        self.assertEqual(_explicit_clause_references("第6.3.6条如何处理？"), ("6.3.6",))
        self.assertEqual(_explicit_clause_references("请看6.3节"), ("6.3",))
        self.assertEqual(
            _explicit_clause_references("1.2.3 儿童患者质子泵抑制剂的应用"),
            ("1.2.3",),
        )
        self.assertEqual(_explicit_clause_references("剂量为2.5 mg"), ())
        self.assertEqual(_explicit_clause_references("调节6.3 mg"), ())
        self.assertTrue(_is_exact_clause_prefix("6.3 共识意见", "6.3"))
        self.assertFalse(_is_exact_clause_prefix("6.3.6 共识意见", "6.3"))
        self.assertFalse(_is_exact_clause_prefix("6.30 共识意见", "6.3"))

    @patch(
        "app.services.document_retrieval_gateway.resolve_document_version_scope"
    )
    @patch(
        "app.services.document_retrieval_gateway.resolve_readable_doc_ids",
        return_value=["readable"],
    )
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={"user_id": "user-1", "role": "member", "is_active": True},
    )
    def test_explicit_clause_anchor_precedes_semantic_subclauses(
        self,
        _fetch_one: MagicMock,
        _readable: MagicMock,
        resolve_version: MagicMock,
    ) -> None:
        resolve_version.return_value = self._canonical_version_scope()
        self.authoritative_titles["readable"] = "用户重命名后的共识.pdf"
        anchor_row = {
            "chunk_id": "clause-6-3",
            "doc_id": "readable",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "canonical",
            "doc_title": "",
            "evidence_text": "6.3 共识意见:药物治疗是主要方法。",
            "section_path_json": '["6 治疗","6.3 共识意见"]',
        }
        subsection_hit = {
            "chunk_id": "clause-6-3-6",
            "doc_id": "readable",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "canonical",
            "doc_title": "投影建立时的旧标题.pdf",
            "evidence_text": "6.3.6 共识意见:治疗效果不佳时优化用药。",
            "retrieval_score": 9.0,
        }
        with patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[subsection_hit],
        ), patch(
            "app.services.document_retrieval_gateway.fetch_all",
            return_value=[anchor_row],
        ) as fetch_rows:
            bundle = search(
                object(),
                query="共识意见6.3认为主要治疗方法是什么？",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("readable",)),
                context_token_budget=0,
            )

        self.assertIn("LIKE ANY", fetch_rows.call_args.args[1])
        self.assertEqual(bundle.candidates[0]["child_id"], "clause-6-3")
        self.assertTrue(bundle.candidates[0]["exact_clause_anchor"])
        self.assertEqual(bundle.candidates[0]["matched_clause_reference"], "6.3")
        self.assertEqual(
            bundle.candidates[0]["section_path_json"],
            ["6 治疗", "6.3 共识意见"],
        )
        self.assertEqual(
            bundle.candidates[0]["source_identity"]["section_path_json"],
            ["6 治疗", "6.3 共识意见"],
        )
        self.assertEqual(
            [item["doc_title"] for item in bundle.candidates],
            ["用户重命名后的共识.pdf", "用户重命名后的共识.pdf"],
        )
        self.assertEqual(
            [item["exact_evidence_scope"] for item in bundle.candidates],
            [
                {
                    "doc_id": "readable",
                    "active_parse_run_id": "parse-1",
                    "active_projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                },
                {
                    "doc_id": "readable",
                    "active_parse_run_id": "parse-1",
                    "active_projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                },
            ],
        )
        self.assertEqual(bundle.trace["explicit_clause_references"], ["6.3"])
        self.assertEqual(bundle.trace["explicit_clause_anchor_count"], 1)

    @patch("app.services.document_retrieval_gateway.fetch_all")
    def test_parent_expansion_shares_one_global_token_budget(
        self, fetch_rows: MagicMock
    ) -> None:
        fetch_rows.return_value = [
            {
                "kb_chunk_id": "child-1",
                "semantic_parent_id": "parent-1",
                "evidence_text": "中文",
            },
            {
                "kb_chunk_id": "child-2",
                "semantic_parent_id": "parent-2",
                "evidence_text": "证据",
            },
        ]
        scope = MagicMock()
        scope.canonical_scopes = (
            CanonicalDocumentScope("readable", "parse-1", "projection-1"),
        )
        contexts, truncated, omitted_parents = _expand_parent_contexts(
            object(),
            [
                {"chunk_id": "child-1", "semantic_parent_id": "parent-1"},
                {"chunk_id": "child-2", "semantic_parent_id": "parent-2"},
            ],
            scope,
            context_token_budget=2,
        )

        self.assertTrue(truncated)
        self.assertEqual(contexts[0]["included_child_ids"], ["child-1"])
        self.assertEqual(len(contexts), 1)
        self.assertEqual(omitted_parents, ["parent-2"])


class SemanticSearchUnitGatewayTests(unittest.TestCase):
    def _scope(self) -> ResolvedRetrievalScope:
        from app.services import document_retrieval_gateway as gateway

        canonical = CanonicalDocumentScope("doc-1", "parse-1", "projection-1")
        version_scope = DocumentVersionScope(
            canonical_pairs=(("doc-1", "parse-1"),),
            canonical_scopes=(canonical,),
        )
        return ResolvedRetrievalScope(
            authorization_scope_hash="sha256:scope",
            authorization_kind="user_chat",
            actor_user_id="user-1",
            canonical_scopes=(canonical,),
            approved_derived_scopes=(),
            seed_scopes=(),
            document_source_scopes=(),
            denied_requested_ids=(),
            denied_source_run_ids=(),
            _version_scope=version_scope,
            _display_metadata=(
                gateway._DocumentDisplayMetadata("doc-1", "Document 1"),
            ),
            _seal=gateway._RESOLVED_SCOPE_SEAL,
        )

    def _unit_hit(self, **overrides) -> dict:
        hit = {
            "chunk_id": "search-unit-1",
            "doc_id": "doc-1",
            "run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "semantic_search_unit",
            "is_citable": False,
            "source_ref": None,
            "evidence_text": None,
            "text": "聚合检索文本，绝不可引用。",
            "search_text_hash": _evidence_text_hash(
                "聚合检索文本，绝不可引用。"
            ),
            "member_count": 2,
            "retrieval_score": 0.91,
        }
        hit.update(overrides)
        return hit

    def _member_rows(self, count: int = 2) -> list[dict]:
        rows = []
        for order in range(count):
            text = f"第 {order + 1} 条原子证据。"
            evidence_hash = _evidence_text_hash(text)
            rows.append(
                {
                    "membership_projection_id": "projection-1",
                    "search_unit_id": "search-unit-1",
                    "member_chunk_id": f"atom-{order + 1}",
                    "member_order": order,
                    "membership_role": "body",
                    "member_evidence_text_hash": evidence_hash,
                    "membership_write_token": "write-token-1",
                    "unit_doc_id": "doc-1",
                    "unit_run_id": "parse-1",
                    "unit_projection_id": "projection-1",
                    "unit_retrieval_tier": "semantic_search_unit",
                    "unit_is_citable": False,
                    "unit_source_ref": None,
                    "unit_evidence_text": None,
                    "unit_search_text": "聚合检索文本，绝不可引用。",
                    "unit_search_text_hash": _evidence_text_hash(
                        "聚合检索文本，绝不可引用。"
                    ),
                    "unit_kind": "section_bundle",
                    "unit_page_start": 3,
                    "unit_page_end": 3 + count - 1,
                    "unit_member_count": count,
                    "unit_lifecycle_status": "active",
                    "unit_is_searchable": True,
                    "unit_write_token": "write-token-1",
                    "chunk_id": f"atom-{order + 1}",
                    "doc_id": "doc-1",
                    "parse_run_id": "parse-1",
                    "run_id": "parse-1",
                    "projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                    "doc_title": "stale title",
                    "doc_version": "v1",
                    "page_no": order + 3,
                    "paragraph_id": f"block:block-{order + 1}:window:1",
                    "file_id": "file-1",
                    "evidence_text": text,
                    "evidence_text_hash": evidence_hash,
                    "structure_annotation_id": "annotation-1",
                    "source_unit_id": f"block-{order + 1}",
                    "semantic_parent_id": None,
                    "child_order_in_parent": order,
                    "window_index": 0,
                    "window_count": 1,
                    "section_path_json": ["3 机制"],
                    "structure_source_kind": "block",
                    "source_ref_json": {
                        "unit_kind": "block",
                        "block_id": f"block-{order + 1}",
                        "page_no": order + 3,
                    },
                    "is_citable": True,
                    "atom_write_token": "write-token-1",
                }
            )
        return rows

    def _search(self, hits: list[dict], rows: list[dict], *, budget: int = 4):
        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=self._scope(),
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.services.document_retrieval_gateway.fetch_all",
            return_value=rows,
        ), patch(
            "app.services.document_retrieval_gateway._expand_parent_contexts",
            return_value=([], False, []),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=hits,
        ):
            return search(
                object(),
                query="抑酸机制是什么？",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
                candidate_budget=budget,
                context_token_budget=0,
                query_vector=[0.1, 0.2],
                query_embedding_status="remote_ok",
            )

    def test_search_unit_bypasses_direct_scope_path_and_hydrates_ordered_atoms(
        self,
    ) -> None:
        from app.services import document_retrieval_gateway as gateway

        direct_duplicate = {
            **self._member_rows()[1],
            "source_ref": self._member_rows()[1]["source_ref_json"],
            "retrieval_score": 0.6,
        }
        with patch(
            "app.services.document_retrieval_gateway._scope_for_hit",
            wraps=gateway._scope_for_hit,
        ) as scope_for_hit:
            bundle = self._search(
                [self._unit_hit(), direct_duplicate], self._member_rows()
            )

        self.assertEqual(
            [candidate["chunk_id"] for candidate in bundle.candidates],
            ["atom-1", "atom-2"],
        )
        self.assertTrue(
            all(
                call.args[0].get("retrieval_tier") == "canonical"
                for call in scope_for_hit.call_args_list
            )
        )
        self.assertTrue(
            all(
                candidate["retrieval_tier"] == "canonical"
                and candidate["exact_evidence_scope"]["active_projection_id"]
                == "projection-1"
                for candidate in bundle.candidates
            )
        )
        self.assertNotIn("search-unit-1", bundle.receipt["candidate_ids"])
        serialized = json.dumps(bundle.as_dict(), ensure_ascii=False)
        self.assertNotIn("聚合检索文本", serialized)
        self.assertNotIn("_internal_rerank_text", serialized)
        self.assertTrue(
            all("search_unit_id" not in candidate for candidate in bundle.candidates)
        )
        self.assertNotIn("search_text", bundle.candidate_groups[0]["retrieval_match"])
        self.assertEqual(bundle.as_dict()["candidate_groups"], [{
            "search_unit_id": "search-unit-1",
            "search_text_hash": self._unit_hit()["search_text_hash"],
            "membership_hash": bundle.candidate_groups[0]["membership_hash"],
            "member_chunk_ids": ["atom-1", "atom-2"],
        }])
        self.assertEqual(RETRIEVAL_CONTRACT_VERSION, "document_retrieval_gateway/v4")
        self.assertEqual(RETRIEVAL_RECEIPT_VERSION, "document_retrieval_receipt/v2")
        self.assertEqual(bundle.receipt["contract_version"], RETRIEVAL_RECEIPT_VERSION)
        self.assertEqual(
            bundle.receipt["matched_search_units"][0]["member_chunk_ids"],
            bundle.receipt["candidate_ids"],
        )
        self.assertEqual(bundle.trace["semantic_search_unit_hit_count"], 1)
        self.assertEqual(bundle.trace["hydrated_search_unit_group_count"], 1)
        self.assertEqual(bundle.trace["hydrated_atomic_evidence_count"], 2)
        self.assertEqual(bundle.trace["ignored_non_citable_unit_count"], 0)
        self.assertEqual(bundle.trace["duplicate_atomic_evidence_count"], 1)

    def test_invalid_search_unit_citation_fields_are_rejected(self) -> None:
        invalid_hits = (
            self._unit_hit(is_citable=True),
            self._unit_hit(source_ref={"page_no": 1}),
            self._unit_hit(evidence_text="伪造可引用文本"),
        )
        for hit in invalid_hits:
            with self.subTest(hit=hit):
                with patch(
                    "app.services.document_retrieval_gateway.fetch_all"
                ) as fetch_rows:
                    with self.assertRaisesRegex(
                        DocumentRetrievalGatewayError,
                        "semantic_search_unit_citation_leak",
                    ):
                        _hydrate_search_unit_groups(
                            object(), unit_hits=[hit], scope=self._scope()
                        )
                fetch_rows.assert_not_called()

    def test_search_unit_projection_mismatch_is_rejected(self) -> None:
        with self.assertRaisesRegex(
            DocumentRetrievalGatewayError, "semantic_search_unit_scope_mismatch"
        ):
            _hydrate_search_unit_groups(
                object(),
                unit_hits=[self._unit_hit(projection_id="projection-old")],
                scope=self._scope(),
            )

    def test_unknown_or_wrong_tier_members_fail_closed(self) -> None:
        cases = []
        unknown = self._member_rows()
        unknown[0] = {**unknown[0], "chunk_id": None, "doc_id": None}
        cases.append(unknown)
        wrong_tier = self._member_rows()
        wrong_tier[0] = {**wrong_tier[0], "retrieval_tier": "seed"}
        cases.append(wrong_tier)
        wrong_scope = self._member_rows()
        wrong_scope[0] = {**wrong_scope[0], "projection_id": "projection-old"}
        cases.append(wrong_scope)
        wrong_hash = self._member_rows()
        wrong_hash[0] = {
            **wrong_hash[0],
            "member_evidence_text_hash": "sha256:wrong",
        }
        cases.append(wrong_hash)

        for rows in cases:
            with self.subTest(rows=rows):
                with patch(
                    "app.services.document_retrieval_gateway.fetch_all",
                    return_value=rows,
                ):
                    with self.assertRaisesRegex(
                        DocumentRetrievalGatewayError,
                        "semantic_search_unit_membership_mismatch",
                    ):
                        _hydrate_search_unit_groups(
                            object(),
                            unit_hits=[self._unit_hit()],
                            scope=self._scope(),
                        )

    def test_candidate_budget_skips_whole_group_instead_of_partial_atoms(self) -> None:
        bundle = self._search([self._unit_hit()], self._member_rows(), budget=1)

        self.assertEqual(bundle.candidates, ())
        self.assertEqual(bundle.candidate_groups, ())
        self.assertEqual(bundle.trace["hydrated_search_unit_group_count"], 0)
        self.assertEqual(bundle.trace["hydrated_atomic_evidence_count"], 0)
        self.assertEqual(bundle.trace["ignored_non_citable_unit_count"], 1)

    def test_exact_anchor_is_preserved_when_complete_group_has_36_atoms(self) -> None:
        rows = self._member_rows(36)
        exact_anchor = {
            **rows[0],
            "source_ref": rows[0]["source_ref_json"],
            "exact_clause_anchor": True,
            "retrieval_score": 1.0,
        }
        bundle = self._search(
            [self._unit_hit(member_count=36), exact_anchor],
            rows,
            budget=36,
        )

        self.assertEqual(
            [candidate["chunk_id"] for candidate in bundle.candidates],
            ["atom-1"],
        )
        self.assertTrue(bundle.candidates[0]["exact_clause_anchor"])
        self.assertEqual(bundle.candidate_groups, ())
        self.assertEqual(bundle.trace["preserved_exact_anchor_count"], 1)
        self.assertEqual(bundle.trace["skipped_complete_group_count"], 1)
        self.assertEqual(bundle.trace["direct_singleton_count"], 1)

    def test_authoritative_search_text_hash_mismatch_fails_closed(self) -> None:
        rows = self._member_rows()
        rows[0] = {**rows[0], "unit_search_text": "被篡改的检索文本"}
        with patch(
            "app.services.document_retrieval_gateway.fetch_all",
            return_value=rows,
        ):
            with self.assertRaisesRegex(
                DocumentRetrievalGatewayError,
                "semantic_search_unit_identity_mismatch",
            ):
                _hydrate_search_unit_groups(
                    object(),
                    unit_hits=[self._unit_hit()],
                    scope=self._scope(),
                )


class _DeadlineFakeCursor:
    def __init__(self, row: dict | None = None):
        self._row = row

    def fetchone(self):
        return self._row


class _DeadlineFakeConnection:
    autocommit = False

    def __init__(self):
        self.calls: list[tuple[str, object]] = []

    def execute(self, query, params=None, **_kwargs):
        sql = str(query)
        self.calls.append((sql, params))
        if "current_setting('statement_timeout')" in sql:
            return _DeadlineFakeCursor({"statement_timeout": "750ms"})
        if sql == "SELECT slow_scope":
            raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
        return _DeadlineFakeCursor()


class GatewayHardDeadlineTests(unittest.TestCase):
    def test_query_cancel_rolls_back_savepoint_and_records_stage(self) -> None:
        conn = _DeadlineFakeConnection()
        budget = _DeadlineBudget(time.monotonic() + 1.0)
        guarded = _PostgresDeadlineConnection(conn, budget)

        with self.assertRaisesRegex(
            _RetrievalDeadlineExceeded, "retrieval_deadline_exceeded"
        ) as raised:
            with budget.in_stage("scope_acl_sql"):
                guarded.execute("SELECT slow_scope")

        self.assertEqual(raised.exception.stage, "scope_acl_sql")
        self.assertEqual(budget.cancelled_stage, "scope_acl_sql")
        sql_calls = [sql for sql, _params in conn.calls]
        self.assertTrue(any(sql.startswith("SAVEPOINT document_retrieval_deadline_") for sql in sql_calls))
        self.assertTrue(any(sql.startswith("ROLLBACK TO SAVEPOINT document_retrieval_deadline_") for sql in sql_calls))
        self.assertTrue(any(sql.startswith("RELEASE SAVEPOINT document_retrieval_deadline_") for sql in sql_calls))
        set_config = next(
            params
            for sql, params in conn.calls
            if "set_config('statement_timeout'" in sql
        )
        self.assertLessEqual(int(str(set_config[0]).removesuffix("ms")), 750)

    def test_anchor_deadline_stops_before_provider_with_limitation_trace(self) -> None:
        clock = {"now": 10.0}
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()

        def finish_anchor(*_args, **_kwargs):
            clock["now"] = 10.6
            return [], ("6.3",)

        with patch(
            "app.services.document_retrieval_gateway.time.monotonic",
            side_effect=lambda: clock["now"],
        ), patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            side_effect=finish_anchor,
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid"
        ) as provider:
            bundle = search(
                object(),
                query="共识意见6.3",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
                deadline_monotonic=10.5,
            )

        provider.assert_not_called()
        self.assertEqual(bundle.candidates, ())
        self.assertEqual(bundle.limitations, ("retrieval_deadline_exceeded",))
        self.assertTrue(bundle.trace["deadline_exceeded"])
        self.assertEqual(bundle.trace["deadline_stage"], "exact_clause_anchor_sql")
        self.assertEqual(bundle.receipt["deadline_stage"], "exact_clause_anchor_sql")

    def test_smaller_caller_deadline_is_forwarded_without_widening(self) -> None:
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()
        caller_deadline = time.monotonic() + 2.0

        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[]
        ) as provider:
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
                deadline_monotonic=caller_deadline,
            )

        self.assertAlmostEqual(
            provider.call_args.kwargs["deadline_monotonic"],
            caller_deadline,
            delta=0.001,
        )
        self.assertGreater(bundle.trace["deadline_ms"], 1900)
        self.assertLessEqual(bundle.trace["deadline_ms"], 2000)

    def test_linearrag_deadline_meta_becomes_fail_closed_gateway_limitation(self) -> None:
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()
        caller_deadline = time.monotonic() + 2.0

        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=True),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_linearrag_with_meta",
            return_value=(
                [],
                {
                    "fallback_reason": "retrieval_deadline_exceeded",
                    "deadline_exceeded": True,
                },
            ),
        ) as linearrag:
            bundle = search(
                object(),
                query="阿司匹林的禁忌",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
                deadline_monotonic=caller_deadline,
            )

        self.assertAlmostEqual(
            linearrag.call_args.kwargs["deadline_monotonic"],
            caller_deadline,
            delta=0.001,
        )
        self.assertEqual(bundle.candidates, ())
        self.assertEqual(bundle.limitations, ("retrieval_deadline_exceeded",))
        self.assertEqual(bundle.trace["deadline_stage"], "provider_retrieval")

    def test_user_chat_linearrag_deadline_preserves_lexical_baseline(self) -> None:
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()
        scope.authoritative_doc_title.return_value = "儿童流感诊疗及预防指南"
        hit = {
            "doc_id": "doc-1",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "canonical",
            "chunk_id": "dose-child",
            "evidence_text": "体重小于20 kg者，2 mg/kg单次口服。",
            "retrieval_score": 1.0,
        }
        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=True),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_linearrag_with_meta",
            return_value=([hit], {
                "fallback_reason": "retrieval_deadline_exceeded",
                "deadline_exceeded": True,
                "retrieval_mode": "lexical_only",
            }),
        ):
            bundle = search(
                object(),
                query="玛巴洛沙韦 儿童 用法用量",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
            )

        self.assertEqual([item["chunk_id"] for item in bundle.candidates], ["dose-child"])
        self.assertEqual(bundle.receipt["retrieval_status"], "degraded")
        self.assertTrue(bundle.receipt["deadline_exceeded"])
        self.assertIn("semantic_timeout_degraded", bundle.limitations)

    def test_review_run_linearrag_deadline_keeps_fail_closed_semantics(self) -> None:
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()
        hit = {
            "doc_id": "doc-1",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "canonical",
            "chunk_id": "child-1",
            "evidence_text": "证据",
        }
        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=True),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_linearrag_with_meta",
            return_value=([hit], {"deadline_exceeded": True}),
        ):
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="review_run", persisted_run_id="review-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
            )

        self.assertEqual(bundle.candidates, ())
        self.assertEqual(bundle.receipt["retrieval_status"], "failed")

    def test_tiny_caller_budget_fails_before_any_sync_provider_start(self) -> None:
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()
        caller_deadline = time.monotonic() + 0.4

        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.services.document_retrieval_gateway._expand_parent_contexts",
            return_value=([], False, []),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=True),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid"
        ) as hybrid, patch(
            "app.retrieval.pg_qdrant_stack.search_kb_linearrag_with_meta"
        ) as linearrag:
            bundle = search(
                object(),
                query="阿司匹林的禁忌",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
                deadline_monotonic=caller_deadline,
            )

        linearrag.assert_not_called()
        hybrid.assert_not_called()
        self.assertEqual(bundle.limitations, ("retrieval_deadline_exceeded",))
        self.assertTrue(bundle.trace["deadline_exceeded"])
        self.assertEqual(bundle.trace["deadline_stage"], "provider_retrieval")

    def test_tiny_remaining_budget_can_run_explicit_lexical_only_fallback(self) -> None:
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()
        scope.document_version_scope.canonical_triples = (
            ("doc-1", "parse-1", "projection-1"),
        )
        scope.document_version_scope.lifecycle_scopes = ()
        caller_deadline = time.monotonic() + 0.4

        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.services.document_retrieval_gateway._expand_parent_contexts",
            return_value=([], False, []),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=True),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=[],
        ) as hybrid, patch(
            "app.retrieval.pg_qdrant_stack.search_kb_linearrag_with_meta"
        ) as linearrag:
            bundle = search(
                object(),
                query="奥美拉唑 口服 适应",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
                deadline_monotonic=caller_deadline,
                query_embedding_status="skipped_supplemental_lexical",
                semantic_enabled=False,
            )

        hybrid.assert_called_once()
        linearrag.assert_not_called()
        self.assertEqual(bundle.limitations, ())

    def test_parent_hydration_postcheck_discards_partial_context_on_deadline(self) -> None:
        clock = {"now": 20.0}
        scope = MagicMock()
        scope.is_empty.return_value = False
        scope.authorization_scope_hash = "sha256:scope"
        scope.canonical_scopes = (
            CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
        )
        scope.approved_derived_scopes = ()
        scope.seed_scopes = ()
        scope.document_source_scopes = ()

        def late_parent(*_args, **_kwargs):
            clock["now"] = 22.6
            return ([{"semantic_parent_id": "partial"}], False, [])

        with patch(
            "app.services.document_retrieval_gateway.time.monotonic",
            side_effect=lambda: clock["now"],
        ), patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=scope,
        ), patch(
            "app.services.document_retrieval_gateway._explicit_clause_anchor_hits",
            return_value=([], ()),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(feature_linearrag=False),
        ), patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid", return_value=[]
        ), patch(
            "app.services.document_retrieval_gateway._expand_parent_contexts",
            side_effect=late_parent,
        ):
            bundle = search(
                object(),
                query="问题",
                authorization_context=AuthorizationContext(
                    kind="user_chat", actor_user_id="user-1"
                ),
                requested_scope=RequestedScope(requested_doc_ids=("doc-1",)),
                deadline_monotonic=22.5,
            )

        self.assertEqual(bundle.parent_contexts, ())
        self.assertEqual(bundle.limitations, ("retrieval_deadline_exceeded",))
        self.assertEqual(bundle.trace["deadline_stage"], "parent_hydration_sql")

    def test_real_postgres_slow_scope_is_cancelled_and_timeout_restored(self) -> None:
        from app.core.config import get_settings

        try:
            conn = psycopg.connect(
                get_settings().pg_dsn,
                connect_timeout=3,
                row_factory=dict_row,
            )
        except Exception as exc:  # pragma: no cover - environment-specific skip
            self.skipTest(f"local PostgreSQL unavailable: {exc}")

        with conn:
            conn.execute("SET LOCAL statement_timeout = '1200ms'")
            before = conn.execute(
                "SELECT current_setting('statement_timeout') AS value"
            ).fetchone()["value"]

            def slow_scope(guarded_conn, *_args, **_kwargs):
                guarded_conn.execute("SELECT pg_sleep(1)")
                self.fail("pg_sleep should have been cancelled")

            started = time.monotonic()
            with patch(
                "app.services.document_retrieval_gateway.resolve_retrieval_scope",
                side_effect=slow_scope,
            ):
                bundle = search(
                    conn,
                    query="问题",
                    authorization_context=AuthorizationContext(
                        kind="user_chat", actor_user_id="user-1"
                    ),
                    requested_scope=RequestedScope(all_readable=True),
                    deadline_monotonic=started + 0.18,
                )
            elapsed = time.monotonic() - started

            after = conn.execute(
                "SELECT current_setting('statement_timeout') AS value"
            ).fetchone()["value"]
            alive = conn.execute("SELECT 1 AS value").fetchone()["value"]

        self.assertGreaterEqual(elapsed, 0.10)
        self.assertLess(elapsed, 0.80)
        self.assertEqual(before, after)
        self.assertEqual(alive, 1)
        self.assertEqual(bundle.limitations, ("retrieval_deadline_exceeded",))
        self.assertEqual(bundle.trace["deadline_stage"], "scope_acl_sql")


class GatewayExactEvidenceTests(unittest.TestCase):
    @patch("app.services.document_retrieval_gateway.fetch_all")
    def test_approved_derived_fetch_uses_lifecycle_identity_without_projection(
        self, fetch_rows: MagicMock
    ) -> None:
        fetch_rows.return_value = [
            {
                "kb_chunk_id": "child-derived",
                "doc_id": "derived",
                "retrieval_tier": "approved_derived",
                "lifecycle_identity": "version-1",
                "lifecycle_hash": "hash-1",
                "evidence_text": "审核后证据",
            }
        ]
        scope = ApprovedDerivedScope("derived", "version-1", "hash-1")
        records = fetch_evidence(
            object(),
            exact_chunk_ids=["child-derived"],
            exact_evidence_scope=scope,
        )
        sql = fetch_rows.call_args.args[1]
        self.assertIn("projection_id IS NULL", sql)
        self.assertIn("lifecycle_identity", sql)
        self.assertEqual(records[0]["text"], "审核后证据")
        self.assertEqual(records[0]["source_identity"]["doc_id"], "derived")
        self.assertNotIn("projection_id", records[0]["exact_evidence_scope"])

    @patch("app.services.document_retrieval_gateway.fetch_all")
    @patch(
        "app.services.document_retrieval_gateway.fetch_one",
        return_value={
            "projection_id": "projection-1",
            "structure_annotation_id": "annotation-1",
        },
    )
    def test_section_traversal_uses_exact_node_bounds_not_label_path(
        self,
        _projection: MagicMock,
        fetch_rows: MagicMock,
    ) -> None:
        fetch_rows.side_effect = [
            [{
                "structure_node_id": "section-1",
                "start_page_order_index": 10,
                "end_page_order_index": 24,
            }],
            [{
                "kb_chunk_id": "child-1",
                "doc_id": "doc-1",
                "parse_run_id": "parse-1",
                "projection_id": "projection-1",
                "evidence_text": "章节证据",
            }],
        ]
        result = traverse_structure(
            object(),
            selector={"kind": "section", "structure_node_id": "section-1"},
            exact_document_scope=CanonicalDocumentScope(
                "doc-1", "parse-1", "projection-1"
            ),
        )
        node_sql = fetch_rows.call_args_list[0].args[1]
        chunk_sql = fetch_rows.call_args_list[1].args[1]
        self.assertIn("parent_expandable", node_sql)
        self.assertIn("page_order_index BETWEEN", chunk_sql)
        self.assertNotIn("section_path_json", chunk_sql)
        self.assertEqual((10, 24), fetch_rows.call_args_list[1].args[2][-2:])
        self.assertEqual(result["records"][0]["child_id"], "child-1")
        self.assertFalse(result["complete"])


class HybridLifecycleScopeTests(unittest.TestCase):
    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts", return_value=[])
    def test_pg_and_qdrant_receive_same_exact_lifecycle_tuple(
        self,
        lexical: MagicMock,
        semantic: MagicMock,
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        exact = [("derived", "approved_derived", "version-1", "hash-1")]
        self.assertEqual(
            search_kb_hybrid(
                query="问题",
                doc_ids=["derived"],
                lifecycle_scopes=exact,
                conn=object(),
            ),
            [],
        )
        self.assertEqual(lexical.call_args.kwargs["lifecycle_scopes"], exact)
        self.assertEqual(semantic.call_args.kwargs["lifecycle_scopes"], exact)


class LinearRagProjectionTests(unittest.TestCase):
    def test_canonical_builder_requires_projection(self) -> None:
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        with self.assertRaisesRegex(ValueError, "projection_scope_missing"):
            build_trigraph_for_document(
                object(), doc_id="doc-1", parse_run_id="parse-1"
            )

        with self.assertRaisesRegex(ValueError, "projection_scope_requires_parse_run"):
            build_trigraph_for_document(
                object(), doc_id="doc-1", projection_id="projection-1"
            )

    @patch(
        "app.retrieval.linearrag.query_router.should_use_linearrag",
        return_value=SimpleNamespace(use_linearrag=True, reason="test"),
    )
    @patch("app.retrieval.linearrag.entity_activation.activate_entities")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_linearrag_activation_deadline_returns_lexical_baseline(
        self, hybrid: MagicMock, activate: MagicMock, _router: MagicMock
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        baseline = [{
            "chunk_id": "lexical-1",
            "doc_id": "doc-1",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "canonical",
            "text": "玛巴洛沙韦剂量原文",
        }]
        hybrid.return_value = baseline
        activate.return_value = ({}, "deadline_timeout")
        scope = DocumentVersionScope(
            canonical_pairs=(("doc-1", "parse-1"),),
            canonical_scopes=(
                CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
            ),
        )

        hits, meta = search_kb_linearrag_with_meta(
            query="玛巴洛沙韦 儿童 用法用量",
            doc_ids=["doc-1"],
            conn=object(),
            resolved_scope=scope,
            deadline_monotonic=time.monotonic() + 1.0,
        )

        self.assertEqual(hits, baseline)
        self.assertTrue(meta["deadline_exceeded"])
        self.assertEqual(meta["retrieval_mode"], "lexical_only")
        self.assertFalse(hybrid.call_args_list[0].kwargs["semantic_enabled"])

    @patch("app.retrieval.linearrag.trigraph_builder.fetch_all", return_value=[])
    @patch("app.retrieval.linearrag.trigraph_builder.execute")
    def test_builder_deletes_and_reads_exact_projection(
        self, execute: MagicMock, _fetch_all: MagicMock
    ) -> None:
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        build_trigraph_for_document(
            object(),
            doc_id="doc-1",
            parse_run_id="parse-1",
            projection_id="projection-1",
        )
        self.assertTrue(
            all("projection_id = %s" in call.args[1] for call in execute.call_args_list)
        )

    @patch("app.retrieval.pg_qdrant_stack.enrich_kb_search_hits")
    @patch("app.retrieval.linearrag.passage_retrieval.retrieve_passages")
    @patch("app.retrieval.linearrag.entity_activation.activate_entities")
    def test_wrapper_passes_one_frozen_scope_to_both_graph_stages(
        self,
        activate: MagicMock,
        retrieve: MagicMock,
        enrich: MagicMock,
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        canonical = CanonicalDocumentScope("doc-1", "parse-1", "projection-1")
        scope = DocumentVersionScope(
            canonical_pairs=(("doc-1", "parse-1"),),
            canonical_scopes=(canonical,),
        )
        activate.return_value = ({"entity-1": 1.0}, None)
        hit = {
            "chunk_id": "child-1",
            "doc_id": "doc-1",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "text": "证据",
        }
        retrieve.return_value = [hit]
        enrich.return_value = [hit]
        deadline = time.monotonic() + 1.0
        search_kb_linearrag_with_meta(
            query="阿司匹林的禁忌",
            doc_ids=["doc-1"],
            conn=object(),
            resolved_scope=scope,
            deadline_monotonic=deadline,
        )
        self.assertIs(activate.call_args.kwargs["resolved_scope"], scope)
        self.assertEqual(activate.call_args.kwargs["deadline_monotonic"], deadline)
        self.assertIs(retrieve.call_args.kwargs["resolved_scope"], scope)
        self.assertEqual(enrich.call_args.kwargs["deadline_monotonic"], deadline)

    @patch("app.retrieval.linearrag.entity_activation.fetch_all")
    def test_semantic_activation_clamps_embedding_to_remaining_deadline(
        self,
        fetch_rows: MagicMock,
    ) -> None:
        import httpx

        from app.retrieval.linearrag.entity_activation import _semantic_activation

        fetch_rows.return_value = [{"entity_id": "entity-1", "entity_text": "aspirin"}]
        observed: dict[str, float] = {}

        def timeout_at_socket_budget(_texts, *, timeout):
            observed["timeout"] = float(timeout)
            time.sleep(float(timeout))
            raise httpx.ReadTimeout("deadline")

        started = time.monotonic()
        deadline = started + 0.12
        with patch(
            "app.llm.embedding.embed_texts",
            side_effect=timeout_at_socket_budget,
        ):
            status = _semantic_activation(
                object(),
                query="aspirin",
                doc_ids=["doc-1"],
                activated={},
                scope=DocumentVersionScope(legacy_doc_ids=("doc-1",)),
                deadline_monotonic=deadline,
            )
        elapsed = time.monotonic() - started

        self.assertEqual(status, "deadline_timeout")
        self.assertGreater(observed["timeout"], 0.0)
        self.assertLessEqual(observed["timeout"], 0.12)
        self.assertLess(elapsed, 0.35)

    @patch("app.retrieval.pg_qdrant_stack.enrich_kb_search_hits")
    @patch("app.retrieval.linearrag.passage_retrieval.retrieve_passages")
    @patch("app.retrieval.linearrag.entity_activation.activate_entities")
    def test_linearrag_smaller_deadline_stops_without_fallback_overrun(
        self,
        activate: MagicMock,
        retrieve: MagicMock,
        enrich: MagicMock,
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta

        scope = DocumentVersionScope(
            canonical_pairs=(("doc-1", "parse-1"),),
            canonical_scopes=(
                CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
            ),
        )
        started = time.monotonic()
        deadline = started + 0.12

        def exhaust_remaining(*_args, **kwargs):
            self.assertEqual(kwargs["deadline_monotonic"], deadline)
            time.sleep(max(0.0, deadline - time.monotonic()))
            return {}, "deadline_timeout"

        activate.side_effect = exhaust_remaining
        hits, meta = search_kb_linearrag_with_meta(
            query="阿司匹林的禁忌",
            doc_ids=["doc-1"],
            conn=object(),
            resolved_scope=scope,
            deadline_monotonic=deadline,
        )
        elapsed = time.monotonic() - started

        self.assertEqual(hits, [])
        self.assertTrue(meta["deadline_exceeded"])
        self.assertEqual(meta["fallback_reason"], "retrieval_deadline_exceeded")
        self.assertLess(elapsed, 0.35)
        retrieve.assert_not_called()
        enrich.assert_not_called()


if __name__ == "__main__":
    unittest.main()
