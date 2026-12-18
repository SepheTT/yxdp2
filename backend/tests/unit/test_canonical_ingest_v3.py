from __future__ import annotations

import json
import copy
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import canonical_ingest_service as canonical
from app.services import document_ingest_contract as contract
from app.services import document_parse_orchestrator_service as orchestrator
from app.services import document_structure_repair_service as structure_repair
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_retrieval_projection_service import (
    build_document_retrieval_projection_v3,
)
from app.services.document_table_page_safety_service import (
    WARNING_TABLE_PAGES_EXCLUDED,
    build_table_page_safety_receipt,
)
from app.services.document_structure_annotation_service import (
    build_document_structure_annotation,
)


class _Cursor:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows if rows is not None else ([row] if row else [])

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, *, expected_count: int = 0):
        self.expected_count = expected_count
        self.queries: list[tuple[str, tuple]] = []

    def execute(self, query, params=()):
        flat = " ".join(str(query).split())
        self.queries.append((flat, tuple(params)))
        if "SELECT COUNT(*) AS n FROM kb_chunks" in flat:
            return _Cursor({"n": self.expected_count})
        return _Cursor()


def _ir() -> dict:
    blocks = [
        {
            "block_id": "h1",
            "page_no": 1,
            "page_order_index": 1,
            "order_index": 1,
            "block_kind": "section_heading",
            "role_hint": "heading",
            "text": "1 总则",
            "text_hash": sha256_uri("1 总则"),
            "block_hash": canonical_hash(["h1", "1 总则"]),
        },
        {
            "block_id": "b1",
            "page_no": 1,
            "page_order_index": 2,
            "order_index": 2,
            "block_kind": "paragraph",
            "role_hint": "body",
            "text": "奥美拉唑用于反流性食管炎。",
            "text_hash": sha256_uri("奥美拉唑用于反流性食管炎。"),
            "block_hash": canonical_hash(["b1", "奥美拉唑用于反流性食管炎。"]),
        },
    ]
    value = {
        "schema_version": "document_ir/v3",
        "parse_run_id": "prun-1",
        "source_title": "指南",
        "parser_backend": "fixture",
        "blocks": blocks,
        "tables": [],
        "table_rows": [],
        "table_cells": [],
        "figures": [],
    }
    value["ir_hash"] = canonical_hash({"blocks": blocks})
    return value


def _projection() -> dict:
    ir = _ir()
    annotation = build_document_structure_annotation(
        ir,
        source_document_id="doc-1",
        parse_run_id="prun-1",
        annotation_id="dsa-1",
    )
    return build_document_retrieval_projection_v3(
        ir,
        annotation,
        source_document_id="doc-1",
        parse_run_id="prun-1",
        projection_id="drp-1",
        embedding_identity={"model": "embed", "revision": "rev-1", "dimension": 16},
    )


def _empty_degraded_projection() -> dict:
    ir = _ir()
    annotation = build_document_structure_annotation(
        ir,
        source_document_id="doc-1",
        parse_run_id="prun-1",
        annotation_id="dsa-1",
    )
    receipt = build_table_page_safety_receipt(
        excluded_page_numbers=[1],
        checked_page_numbers=[1],
        checked_cell_count=0,
        minimum_similarity=None,
        threshold=0.9,
    )
    return build_document_retrieval_projection_v3(
        ir,
        annotation,
        source_document_id="doc-1",
        parse_run_id="prun-1",
        projection_id="drp-empty",
        embedding_identity={"model": "embed", "revision": "rev-1", "dimension": 16},
        table_page_safety=receipt,
    )


def _identity_row(chunk: dict, *, local: bool = False, source_ref=None) -> dict:
    return {
        "kb_chunk_id" if local else "chunk_id": chunk["chunk_id"],
        "evidence_text_hash": chunk["evidence_text_hash"],
        "search_text_hash": chunk["search_text_hash"],
        "source_unit_id": chunk["source_unit_id"],
        "semantic_parent_id": chunk.get("semantic_parent_id"),
        "child_order_in_parent": chunk.get("child_order_in_parent"),
        "source_ref_json" if local else "source_ref": (
            chunk["source_ref"] if source_ref is None else source_ref
        ),
        "projection_id": chunk["projection_id"],
        "projection_write_token": "pwt-1",
    }


def _active_pg_scope(
    canonical_count: int,
    *,
    doc_id: str = "doc-1",
    legacy_extension_count: int = 0,
) -> list[dict]:
    rows = [
        {
            "doc_id": doc_id,
            "retrieval_tier": "canonical",
            "lifecycle_status": "active",
            "is_searchable": True,
            "row_count": canonical_count,
        }
    ]
    if legacy_extension_count:
        rows.append(
            {
                "doc_id": doc_id,
                "retrieval_tier": "semantic_search_unit",
                "lifecycle_status": "active",
                "is_searchable": True,
                "row_count": legacy_extension_count,
            }
        )
    return rows


class CanonicalV3StagingTests(unittest.TestCase):
    def test_parse_source_preserves_structured_failure_code_and_receipt(self):
        detail = {
            "reason": "structured_table_matrix_empty",
            "page_numbers": [8],
            "suspect_item_count": 2,
        }
        with patch.object(orchestrator, "build_parse_plan", return_value={"effective_strategy": "mineru_table_first"}), patch.object(
            orchestrator,
            "execute_parse_plan",
            side_effect=orchestrator.DocumentParseOrchestratorError(
                "structured_table_matrix_empty",
                detail,
            ),
        ):
            with self.assertRaises(canonical.CanonicalIngestError) as raised:
                canonical._parse_source(
                    Path("/tmp/source.pdf"),
                    effective_strategy="mineru_table_first",
                    authorized=True,
                    trace={"run_id": "run-1"},
                )

        self.assertEqual(raised.exception.stage, contract.STAGE_PARSER_COMPLETED)
        self.assertEqual(raised.exception.code, "structured_table_matrix_empty")
        self.assertEqual(json.loads(raised.exception.detail), detail)

    def test_parser_contract_v12_invalidates_v11_parse_fact_identity(self):
        inputs = {
            "source_file_sha256": "sha256:file",
            "effective_parse_strategy": "mineru_table_first",
            "parse_policy_snapshot": {"external_transmission_authorized": True},
        }

        current_identity = contract.parse_fact_identity_hash(**inputs)
        legacy_identity = contract.parse_fact_identity_hash(
            **inputs,
            parser_contract_version="kb_parser/v11",
        )

        self.assertEqual(contract.PARSER_CONTRACT_VERSION, "kb_parser/v12")
        self.assertNotEqual(current_identity, legacy_identity)

    def test_ensure_does_not_reuse_v11_parse_fact_after_contract_bump(self):
        policy_snapshot = {"external_transmission_authorized": True}
        identity_inputs = {
            "source_file_sha256": "sha256:file",
            "effective_parse_strategy": "mineru_table_first",
            "parse_policy_snapshot": policy_snapshot,
        }
        current_identity = contract.parse_fact_identity_hash(**identity_inputs)
        legacy_identity = contract.parse_fact_identity_hash(
            **identity_inputs,
            parser_contract_version="kb_parser/v11",
        )
        conn = MagicMock()

        with patch.object(canonical, "fetch_one", return_value=None) as fetch, patch.object(
            canonical, "execute"
        ), patch.object(
            canonical.contract, "new_parse_run_id", return_value="prun-v12"
        ), patch.object(
            canonical.requests, "record_incremental_request_identity"
        ), patch.object(
            canonical, "_parse_source", side_effect=RuntimeError("v12_parse_started")
        ) as parse_source:
            with self.assertRaisesRegex(RuntimeError, "v12_parse_started"):
                canonical._resolve_parse_run(
                    conn,
                    claimed={"request_id": "request-ensure", "created_by": "admin-1"},
                    document={
                        "doc_id": "doc-1",
                        "active_parse_run_id": "prun-v11",
                        "source_file_id": "file-1",
                        "file_sha256": "sha256:file",
                        "owner_user_id": "admin-1",
                    },
                    operation=contract.OPERATION_ENSURE,
                    identity_hash=contract.parse_input_identity_hash(**identity_inputs),
                    parse_fact_identity_hash=current_identity,
                    resolved_policy={
                        "snapshot": policy_snapshot,
                        "effective_strategy": "mineru_table_first",
                    },
                    source_path=Path("/tmp/source.pdf"),
                    owner_token="owner-1",
                    lease_epoch=1,
                    write_token="pwt-v12",
                    heartbeat=MagicMock(),
                )

        self.assertNotEqual(current_identity, legacy_identity)
        # The new policy also checks whether a hash-verified saved MinerU
        # payload can replace an unnecessary provider call, and whether the
        # request already owns an unfinished parse run.
        self.assertEqual(fetch.call_count, 4)
        ensure_selector = fetch.call_args_list[1]
        self.assertIn("parse_fact_identity_hash = %s", ensure_selector.args[1])
        self.assertEqual(ensure_selector.args[2], ("doc-1", current_identity))
        self.assertNotIn(legacy_identity, ensure_selector.args[2])
        parse_source.assert_called_once()

    def test_chained_structure_repair_keeps_the_root_parse_fact_identity(self):
        root_identity = "sha256:root-parse-fact"
        first_repair_identity = "sha256:first-repair"
        repair = {
            "repair_hash": "sha256:second-repair-payload",
            "base_parse_run_id": "prun-repair-1",
            "source_document_id": "doc-1",
        }
        base_run = {
            "parse_fact_identity_hash": first_repair_identity,
            "base_parse_fact_identity_hash": root_identity,
            "parse_plan_hash": "sha256:plan",
            "parser_backend": "mineru,manual_structure_repair",
        }
        bundle = {
            "manifest": {},
            "source_packet": {},
            "document_ir": {"ir_hash": "sha256:ir-2", "tables": []},
            "structural_packet": {},
            "structure_map": {},
            "raw_ocr_payload": {},
            "coverage_ledger": {"coverage_state_hash": "sha256:coverage"},
        }
        conn = MagicMock()
        heartbeat = MagicMock()
        with patch.object(
            canonical, "fetch_one", side_effect=[repair, base_run]
        ) as fetch, patch.object(canonical, "execute") as execute, patch.object(
            canonical.contract, "new_parse_run_id", return_value="prun-repair-2"
        ), patch.object(
            canonical.requests, "record_incremental_request_identity"
        ), patch.object(
            canonical.requests, "record_stage"
        ), patch(
            "app.services.document_structure_repair_service.build_repaired_ir_bundle",
            return_value=bundle,
        ), patch.object(
            canonical.ir_repo,
            "persist_document_ir",
            return_value={"raw_artifact_hash": "sha256:raw", "artifact_paths": {}},
        ), patch.object(
            canonical.ir_repo, "artifact_paths_json", return_value="{}"
        ), patch(
            "app.services.document_parse_orchestrator_service.persist_document_ir_rows"
        ):
            parse_run_id, _, reused, effective_identity = canonical._resolve_parse_run(
                conn,
                claimed={
                    "request_id": "request-2",
                    "structure_repair_id": "repair-2",
                    "expected_old_active_parse_run_id": "prun-repair-1",
                    "created_by": "admin-1",
                },
                document={
                    "doc_id": "doc-1",
                    "active_parse_run_id": "prun-repair-1",
                    "source_file_id": "file-1",
                    "file_sha256": "sha256:file",
                },
                operation=contract.OPERATION_STRUCTURE_REPAIR,
                identity_hash="sha256:input",
                parse_fact_identity_hash=root_identity,
                resolved_policy={
                    "snapshot": {},
                    "effective_strategy": "mineru_table_first",
                },
                source_path=MagicMock(),
                owner_token="owner-1",
                lease_epoch=2,
                write_token="pwt-2",
                heartbeat=heartbeat,
            )

        expected_identity = contract.structure_repair_parse_fact_identity_hash(
            base_parse_fact_identity_hash=root_identity,
            repair_hash=repair["repair_hash"],
        )
        self.assertEqual("prun-repair-2", parse_run_id)
        self.assertFalse(reused)
        self.assertEqual(expected_identity, effective_identity)
        base_query = " ".join(fetch.call_args_list[1].args[1].split())
        self.assertIn("base_parse_fact_identity_hash", base_query)
        insert_call = next(
            call
            for call in execute.call_args_list
            if "INSERT INTO document_parse_runs" in call.args[1]
        )
        self.assertEqual(root_identity, insert_call.args[2][6])

    def test_ensure_reuses_active_chained_repair_by_root_identity(self):
        conn = MagicMock()
        heartbeat = MagicMock()
        active_repair = {
            "parse_run_id": "prun-repair-2",
            "parse_fact_identity_hash": "sha256:second-repair",
            "base_parse_fact_identity_hash": "sha256:root-parse-fact",
        }
        with patch.object(
            canonical, "fetch_one", return_value=active_repair
        ) as fetch, patch.object(
            canonical.ir_repo,
            "load_document_ir",
            return_value={"document_ir": {"ir_hash": "sha256:repaired-ir"}},
        ), patch.object(
            canonical.requests, "record_incremental_request_identity"
        ), patch.object(
            canonical.requests, "record_stage"
        ):
            parse_run_id, _, reused, effective_identity = canonical._resolve_parse_run(
                conn,
                claimed={"request_id": "request-ensure"},
                document={
                    "doc_id": "doc-1",
                    "active_parse_run_id": "prun-repair-2",
                },
                operation=contract.OPERATION_ENSURE,
                identity_hash="sha256:input",
                parse_fact_identity_hash="sha256:root-parse-fact",
                resolved_policy={},
                source_path=MagicMock(),
                owner_token="owner-1",
                lease_epoch=3,
                write_token="pwt-3",
                heartbeat=heartbeat,
            )

        self.assertEqual("prun-repair-2", parse_run_id)
        self.assertTrue(reused)
        self.assertEqual("sha256:second-repair", effective_identity)
        self.assertEqual(1, fetch.call_count)

    def test_ensure_identity_selector_never_reuses_superseded_projection(self):
        superseded = {
            "projection_id": "drp-old",
            "status": "superseded",
        }
        with patch.object(canonical, "fetch_one", return_value=superseded) as fetch:
            selected = canonical._find_reusable_retrieval_projection(
                object(),
                source_document_id="doc-1",
                parse_run_id="prun-1",
                projection_identity_hash="identity-1",
            )

        self.assertIsNone(selected)
        selector_sql = " ".join(fetch.call_args.args[1].split())
        self.assertIn("status IN ('verified','active')", selector_sql)
        self.assertNotIn("superseded", selector_sql)

        active = {"projection_id": "drp-current", "status": "active"}
        with patch.object(canonical, "fetch_one", return_value=active):
            selected = canonical._find_reusable_retrieval_projection(
                object(),
                source_document_id="doc-1",
                parse_run_id="prun-1",
                projection_identity_hash="identity-1",
            )
        self.assertEqual(selected, active)

    def test_embedding_identity_fails_closed_when_revision_is_missing(self):
        settings = SimpleNamespace(
            embedding_model_name="embed", embedding_model_revision="", embedding_dim=16
        )
        with patch("app.core.config.get_settings", return_value=settings):
            with self.assertRaises(canonical.CanonicalIngestError) as caught:
                canonical._embedding_identity_from_settings()
        self.assertEqual(caught.exception.code, "embedding_identity_incomplete")

    def test_local_stage_writes_all_v3_fields_without_deleting_other_projection(self):
        projection = _projection()
        conn = _FakeConn(expected_count=len(projection["chunks"]))

        count = canonical._stage_local_chunks_v3(
            conn,
            doc_id="doc-1",
            parse_run_id="prun-1",
            projection=projection,
            write_token="pwt-1",
        )

        self.assertEqual(count, len(projection["chunks"]))
        sql = "\n".join(query for query, _ in conn.queries)
        self.assertNotIn("DELETE FROM kb_chunks", sql)
        for column in (
            "projection_id",
            "structure_annotation_id",
            "source_unit_id",
            "semantic_parent_id",
            "evidence_text",
            "search_text",
            "evidence_text_hash",
            "search_text_hash",
            "section_path_json",
            "retrieval_tier",
        ):
            self.assertIn(column, sql)
        insert_params = next(params for query, params in conn.queries if "INSERT INTO kb_chunks" in query)
        self.assertIn("canonical", insert_params)
        self.assertNotIn("canonical_document", insert_params)

    def test_three_way_compares_dual_hash_parent_source_unit_and_source_ref(self):
        projection = _projection()
        local = [_identity_row(chunk, local=True) for chunk in projection["chunks"]]
        pg = [_identity_row(chunk) | {"source_ref_json": chunk["source_ref"]} for chunk in projection["chunks"]]
        qdrant = [_identity_row(chunk) for chunk in projection["chunks"]]
        settings = SimpleNamespace(vector_backend="qdrant", qdrant_url="http://qdrant")

        conn = object()
        with patch.object(canonical, "fetch_all", return_value=local), patch(
            "app.retrieval.pg_fts.list_retrieval_chunk_identities_by_run", return_value=pg
        ) as list_pg, patch(
            "app.retrieval.vector_qdrant.scroll_qdrant_chunk_identities_by_run",
            return_value=qdrant,
        ), patch("app.core.config.get_settings", return_value=settings):
            result = canonical._verify_three_way_v3(
                conn,
                doc_id="doc-1",
                parse_run_id="prun-1",
                projection=projection,
                write_token="pwt-1",
            )

        self.assertEqual(result["chunk_count"], len(projection["chunks"]))
        self.assertEqual(result["parent_count"], len(projection["semantic_parents"]))
        self.assertIs(list_pg.call_args.kwargs["conn"], conn)

        qdrant[0] = dict(qdrant[0], source_ref={"tampered": True})
        with patch.object(canonical, "fetch_all", return_value=local), patch(
            "app.retrieval.pg_fts.list_retrieval_chunk_identities_by_run", return_value=pg
        ), patch(
            "app.retrieval.vector_qdrant.scroll_qdrant_chunk_identities_by_run",
            return_value=qdrant,
        ), patch("app.core.config.get_settings", return_value=settings):
            with self.assertRaises(canonical.CanonicalIngestError) as caught:
                canonical._verify_three_way_v3(
                    object(),
                    doc_id="doc-1",
                    parse_run_id="prun-1",
                    projection=projection,
                    write_token="pwt-1",
                )
        self.assertEqual(caught.exception.code, "three_way_mismatch")

    def test_three_way_active_requires_literal_verified_local_and_searchable_pg(self):
        projection = _projection()
        local = [
            _identity_row(chunk, local=True) | {"evidence_text": chunk["evidence_text"], "projection_status": "verified"}
            for chunk in projection["chunks"]
        ]
        pg = [_identity_row(chunk) | {"is_searchable": True} for chunk in projection["chunks"]]
        settings = SimpleNamespace(vector_backend="pg", qdrant_url="")
        params = dict(doc_id="doc-1", parse_run_id="prun-1", projection=projection, write_token="pwt-1")

        with patch.object(canonical, "fetch_all", return_value=local) as fetch_local, patch(
            "app.retrieval.pg_fts.list_retrieval_chunk_identities_by_run", return_value=pg
        ), patch("app.core.config.get_settings", return_value=settings):
            canonical._verify_three_way_v3(object(), **params, require_active_evidence=True)
            self.assertIn(", evidence_text, projection_status", fetch_local.call_args.args[1])
            with patch.dict(pg[0], {"is_searchable": False}):
                canonical._verify_three_way_v3(object(), **params, require_verified_local=True)
            with patch.dict(local[0], {"projection_status": "staged"}):
                with self.assertRaises(canonical.CanonicalIngestError) as caught:
                    canonical._verify_three_way_v3(object(), **params, require_verified_local=True)
                self.assertEqual(caught.exception.code, "rollback_target_unavailable")
            for row, field, invalid in (
                (local[0], "evidence_text", "Different text with the same stored hash"),
                (local[0], "projection_status", "staged"),
                (pg[0], "is_searchable", False),
            ):
                with self.subTest(field=field), patch.dict(row, {field: invalid}):
                    canonical._verify_three_way_v3(object(), **params)
                    self.assertNotIn(", evidence_text, projection_status", fetch_local.call_args.args[1])
                    with self.assertRaises(canonical.CanonicalIngestError) as caught:
                        canonical._verify_three_way_v3(object(), **params, require_active_evidence=True)
                    self.assertEqual(caught.exception.code, "active_evidence_mismatch")

    def test_projection_payload_uses_canonical_tier_without_lifecycle_identity(self):
        payloads = canonical._retrieval_payloads_v3(_projection(), write_token="pwt-1")
        self.assertTrue(payloads)
        self.assertTrue(all(row["retrieval_tier"] == "canonical" for row in payloads))
        self.assertTrue(all(row["lifecycle_identity"] is None for row in payloads))
        self.assertTrue(all(row["lifecycle_hash"] is None for row in payloads))

    def test_repair_signature_ignores_new_version_ids_but_detects_content_drift(self):
        first = _projection()
        ir = _ir()
        annotation = build_document_structure_annotation(
            ir,
            source_document_id="doc-1",
            parse_run_id="prun-1",
            annotation_id="dsa-1",
        )
        second = build_document_retrieval_projection_v3(
            ir,
            annotation,
            source_document_id="doc-1",
            parse_run_id="prun-1",
            projection_id="drp-2",
            embedding_identity={"model": "embed", "revision": "rev-1", "dimension": 16},
        )
        self.assertNotEqual(first["projection_hash"], second["projection_hash"])
        self.assertEqual(
            canonical._projection_content_signature(first),
            canonical._projection_content_signature(second),
        )
        second["chunks"][0]["search_text_hash"] = "tampered"
        self.assertNotEqual(
            canonical._projection_content_signature(first),
            canonical._projection_content_signature(second),
        )


class TextSupplementParseIdentityTests(unittest.TestCase):
    def setUp(self):
        self.document = {
            "doc_id": "doc",
            "source_file_id": "file",
            "file_sha256": "sha256:pdf",
            "active_parse_run_id": "base-run",
        }
        self.repair = {
            "repair_kind": "text_supplement",
            "source_document_id": "doc",
            "source_file_id": "file",
            "source_file_sha256": "sha256:pdf",
            "base_parse_run_id": "base-run",
            "base_document_ir_hash": "sha256:confirmed-ir",
            "raw_artifact_hash": "sha256:confirmed-raw",
            "repair_hash": "sha256:confirmed-operations",
        }
        self.frozen_policy = {
            "effective_strategy": "mineru_table_first",
            "policy_mode": "external_authorized",
            "adapter": {"endpoint": "source"},
            "external_transmission_authorized": True,
        }
        self.root_identity = self.fact_identity(self.frozen_policy)
        self.base_run = {
            "parse_fact_identity_hash": self.root_identity,
            "parse_policy_snapshot_json": json.dumps(self.frozen_policy),
            "parse_strategy": "mineru_table_first",
            "source_file_id": "file",
            "source_file_sha256": "sha256:pdf",
            "parser_backend": "mineru",
        }

    def fact_identity(self, policy):
        return contract.parse_fact_identity_hash(
            source_file_sha256=self.document["file_sha256"],
            effective_parse_strategy=policy["effective_strategy"],
            parse_policy_snapshot=policy,
        )

    def resolve(self, current_policy, *, verify_artifacts=False):
        self.resolved = {
            "snapshot": current_policy,
            "effective_strategy": current_policy["effective_strategy"],
            "warning_codes": [],
        }
        bundle = {
            "manifest": {},
            "source_packet": {},
            "document_ir": {"ir_hash": "sha256:repaired"},
            "structural_packet": {},
            "structure_map": {},
            "raw_ocr_payload": {},
            "coverage_ledger": {},
        }
        with (
            patch.object(canonical, "fetch_one", side_effect=[self.repair, self.base_run]),
            patch.object(canonical, "execute") as self.db_write,
            patch.object(canonical.requests, "record_incremental_request_identity"),
            patch.object(canonical.requests, "record_stage"),
            patch.object(canonical, "_parse_source") as parse_source,
            patch.object(canonical.ir_repo, "persist_document_ir", return_value={"artifact_paths": {}}) as self.persist,
            patch.object(
                structure_repair, "build_repaired_ir_bundle", return_value=bundle,
                side_effect=structure_repair.build_repaired_ir_bundle if verify_artifacts else None,
            ),
            patch.object(orchestrator, "persist_document_ir_rows"),
        ):
            result = canonical._resolve_parse_run(
                MagicMock(),
                claimed={
                    "request_id": "request",
                    "structure_repair_id": "repair",
                    "expected_old_active_parse_run_id": "base-run",
                },
                document=self.document,
                operation=contract.OPERATION_STRUCTURE_REPAIR,
                identity_hash="sha256:current-input",
                parse_fact_identity_hash=self.fact_identity(current_policy),
                resolved_policy=self.resolved,
                source_path=Path("/tmp/source.pdf"),
                owner_token="owner",
                lease_epoch=1,
                write_token="token",
                heartbeat=MagicMock(),
            )
            parse_source.assert_not_called()
        return result

    def imported_target_policy(self):
        return {
            **self.frozen_policy,
            "policy_mode": "local_trusted",
            "adapter": {"endpoint": "target"},
        }

    def test_imported_baseline_uses_frozen_ocr_policy(self):
        target_policy = self.imported_target_policy()
        self.assertNotEqual(self.fact_identity(target_policy), self.root_identity)
        _, _, reused, _ = self.resolve(target_policy)
        self.assertFalse(reused)
        self.assertEqual(self.resolved["snapshot"], self.frozen_policy)
        inserted = self.db_write.call_args_list[0].args[2]
        self.assertEqual(json.loads(inserted[7]), self.frozen_policy)
        self.assertEqual(inserted[11], "mineru,manual_structure_repair")
        self.persist.assert_called_once()

    def test_second_supplement_in_same_environment_uses_root_identity(self):
        self.base_run.update(
            parse_fact_identity_hash=contract.structure_repair_parse_fact_identity_hash(
                base_parse_fact_identity_hash=self.root_identity, repair_hash="sha256:first-repair",
            ),
            base_parse_fact_identity_hash=self.root_identity,
        )
        _, _, _, result_identity = self.resolve(self.frozen_policy)
        inserted = self.db_write.call_args_list[0].args[2]
        self.assertEqual(inserted[6], self.root_identity)
        self.assertEqual(result_identity, contract.structure_repair_parse_fact_identity_hash(
            base_parse_fact_identity_hash=self.root_identity, repair_hash=self.repair["repair_hash"],
        ))

    def test_drifted_baseline_artifacts_still_fail(self):
        approved = {"document_ir": {"ir_hash": "sha256:confirmed-ir"}, "raw_artifact_hash": "sha256:confirmed-raw"}
        for drift in ({"document_ir": {"ir_hash": "sha256:new-ir"}}, {"raw_artifact_hash": "sha256:new-raw"}):
            with (
                self.subTest(drift=drift),
                patch.object(structure_repair, "fetch_one", return_value=self.repair),
                patch.object(structure_repair, "load_document_ir", return_value={**approved, **drift}),
                self.assertRaisesRegex(canonical.CanonicalIngestError, "structure_repair_stale_artifact"),
            ):
                self.resolve(self.imported_target_policy(), verify_artifacts=True)
            self.persist.assert_not_called()

    def test_changed_frozen_policy_still_fails_identity_check(self):
        self.base_run["parse_policy_snapshot_json"] = json.dumps(self.imported_target_policy())
        with self.assertRaisesRegex(canonical.CanonicalIngestError, "structure_repair_stale_identity"):
            self.resolve(self.frozen_policy)
        self.db_write.assert_not_called()

    def test_table_repair_still_checks_current_policy(self):
        self.repair["repair_kind"] = "table"
        with self.assertRaisesRegex(canonical.CanonicalIngestError, "structure_repair_stale_identity"):
            self.resolve(self.imported_target_policy())
        self.db_write.assert_not_called()


class CanonicalV3ActivationTests(unittest.TestCase):
    def test_ensure_and_repair_activation_cannot_revive_superseded_projection(self):
        projection = _projection()
        target = {
            "projection_id": "drp-1",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "structure_annotation_id": "dsa-1",
            "projection_identity_hash": projection["projection_identity_hash"],
            "projection_hash": projection["projection_hash"],
            "write_token": "pwt-1",
            "chunk_count": len(projection["chunks"]),
            "parent_count": len(projection["semantic_parents"]),
            "status": "superseded",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if "FROM kb_documents" in flat and "FOR UPDATE" in flat:
                return {
                    "doc_id": "doc-1",
                    "active_parse_run_id": "prun-1",
                    "active_retrieval_projection_id": "drp-current",
                    "current_ingest_request_id": "req-1",
                }
            if "SELECT * FROM document_retrieval_projections" in flat:
                return target
            return None

        for operation in (
            contract.OPERATION_ENSURE,
            contract.OPERATION_PROJECTION_REPAIR,
        ):
            with self.subTest(operation=operation), patch.object(
                canonical, "fetch_one", side_effect=fetch
            ), patch.object(canonical, "execute") as execute, patch.object(
                canonical.requests,
                "assert_lease",
                return_value={
                    "request_id": "req-1",
                    "operation_kind": operation,
                    "expected_old_active_parse_run_id": "prun-1",
                    "expected_old_active_retrieval_projection_id": "drp-current",
                },
            ), patch.object(canonical, "_verify_three_way_v3") as verify:
                with self.assertRaises(canonical.CanonicalIngestError) as caught:
                    canonical.activate_projection_pair(
                        MagicMock(),
                        request_id="req-1",
                        lease_owner_token="owner-1",
                        lease_epoch=7,
                        doc_id="doc-1",
                        parse_run_id="prun-1",
                        projection=projection,
                        write_token="pwt-1",
                        warning_codes=[],
                        graph_status="not_applicable",
                    )

            self.assertEqual(caught.exception.code, "projection_not_verified")
            verify.assert_not_called()
            execute.assert_not_called()

    def test_pair_activation_replays_receipt_and_finishes_with_exact_fence(self):
        projection = _projection()
        expected_count = len(projection["chunks"])
        target = {
            "projection_id": "drp-1",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "structure_annotation_id": "dsa-1",
            "projection_identity_hash": projection["projection_identity_hash"],
            "projection_hash": projection["projection_hash"],
            "write_token": "pwt-1",
            "chunk_count": expected_count,
            "parent_count": len(projection["semantic_parents"]),
            "status": "verified",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if "FROM kb_documents" in flat and "FOR UPDATE" in flat:
                return {
                    "doc_id": "doc-1",
                    "source_file_id": "file-1",
                    "active_parse_run_id": None,
                    "active_retrieval_projection_id": None,
                    "current_ingest_request_id": "req-1",
                }
            if "FROM document_retrieval_projections" in flat:
                return target
            if "FROM document_structure_annotations" in flat:
                return {"status": "verified"}
            if "COUNT(*) AS n FROM kb_chunks" in flat:
                return {"n": expected_count}
            return None

        request_row = {
            "request_id": "req-1",
            "operation_kind": contract.OPERATION_ENSURE,
            "expected_old_active_parse_run_id": None,
            "expected_old_active_retrieval_projection_id": None,
        }
        verification = {"projection_id": "drp-1", "chunk_count": expected_count}
        with patch.object(canonical, "fetch_one", side_effect=fetch), patch.object(
            canonical, "execute"
        ) as execute, patch.object(
            canonical.requests, "assert_lease", return_value=request_row
        ), patch.object(
            canonical.requests, "load_stage_receipts", return_value={contract.STAGE_VERIFIED: {}}
        ), patch.object(
            contract, "replay_stage_receipt", return_value={}
        ) as replay, patch.object(
            canonical, "_verify_three_way_v3", return_value=verification
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            return_value=expected_count,
        ), patch(
            "app.services.document_distillation_lifecycle_service.reconcile_reuploaded_source_document",
            return_value={"status": "no_candidate"},
        ), patch.object(
            canonical.requests, "record_stage", return_value={}
        ), patch.object(
            canonical.requests, "finish_request_fenced"
        ) as finish:
            result = canonical.activate_projection_pair(
                MagicMock(),
                request_id="req-1",
                lease_owner_token="owner-1",
                lease_epoch=7,
                doc_id="doc-1",
                parse_run_id="prun-1",
                projection=projection,
                write_token="pwt-1",
                warning_codes=[],
                graph_status="not_applicable",
            )

        self.assertEqual(result["active_retrieval_projection_id"], "drp-1")
        replay.assert_called_once()
        finish.assert_called_once_with(
            unittest.mock.ANY,
            request_id="req-1",
            lease_owner_token="owner-1",
            lease_epoch=7,
            status=contract.REQUEST_SUCCESS,
        )
        document_updates = [
            call.args[1]
            for call in execute.call_args_list
            if "UPDATE kb_documents" in call.args[1]
        ]
        self.assertTrue(document_updates)
        self.assertIn("retrieval_tier = 'canonical'", document_updates[-1])
        self.assertIn("lifecycle_identity = NULL", document_updates[-1])
        self.assertIn("last_parse_error_text = NULL", document_updates[-1])
        self.assertIn("last_index_error_text = NULL", document_updates[-1])

    def test_empty_degraded_projection_activates_with_warning(self):
        projection = _empty_degraded_projection()
        self.assertEqual(projection["chunks"], [])
        target = {
            "projection_id": projection["projection_id"],
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "structure_annotation_id": "dsa-1",
            "projection_identity_hash": projection["projection_identity_hash"],
            "projection_hash": projection["projection_hash"],
            "write_token": "pwt-1",
            "chunk_count": 0,
            "parent_count": 0,
            "status": "verified",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if "FROM kb_documents" in flat and "FOR UPDATE" in flat:
                return {
                    "doc_id": "doc-1",
                    "source_file_id": "file-1",
                    "active_parse_run_id": None,
                    "active_retrieval_projection_id": None,
                    "current_ingest_request_id": "req-1",
                }
            if "FROM document_retrieval_projections" in flat:
                return target
            if "FROM document_structure_annotations" in flat:
                return {"status": "verified"}
            if "COUNT(*) AS n FROM kb_chunks" in flat:
                return {"n": 0}
            return None

        request_row = {
            "request_id": "req-1",
            "operation_kind": contract.OPERATION_ENSURE,
            "expected_old_active_parse_run_id": None,
            "expected_old_active_retrieval_projection_id": None,
        }
        verification = {"projection_id": projection["projection_id"], "chunk_count": 0}
        with patch.object(canonical, "fetch_one", side_effect=fetch), patch.object(
            canonical, "execute"
        ), patch.object(
            canonical.requests, "assert_lease", return_value=request_row
        ), patch.object(
            canonical.requests,
            "load_stage_receipts",
            return_value={contract.STAGE_VERIFIED: {}},
        ), patch.object(
            contract, "replay_stage_receipt", return_value={}
        ), patch.object(
            canonical, "_verify_three_way_v3", return_value=verification
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            return_value=0,
        ), patch(
            "app.services.document_distillation_lifecycle_service.reconcile_reuploaded_source_document",
            return_value={"status": "no_candidate"},
        ), patch.object(
            canonical.requests, "record_stage", return_value={}
        ), patch.object(
            canonical.requests, "finish_request_fenced"
        ):
            result = canonical.activate_projection_pair(
                MagicMock(),
                request_id="req-1",
                lease_owner_token="owner-1",
                lease_epoch=7,
                doc_id="doc-1",
                parse_run_id="prun-1",
                projection=projection,
                write_token="pwt-1",
                warning_codes=[WARNING_TABLE_PAGES_EXCLUDED],
                graph_status="not_applicable",
            )

        self.assertEqual(result["active_retrieval_projection_id"], projection["projection_id"])
        self.assertEqual(result["availability_state"], contract.AVAILABILITY_READY_WITH_WARNINGS)
        self.assertEqual(result["excluded_page_numbers"], [1])

    def test_empty_degraded_active_projection_can_be_superseded(self):
        projection = _empty_degraded_projection()
        active = {
            "projection_id": projection["projection_id"],
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "write_token": "pwt-1",
            "chunk_count": 0,
            "status": "active",
            "stats_json": projection["stats"],
        }
        retired = {
            "projection_id": projection["projection_id"],
            "parse_run_id": "prun-1",
            "write_token": "pwt-1",
            "status": "superseded",
        }
        with patch.object(
            canonical, "fetch_one", side_effect=[active, retired]
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            return_value=0,
        ) as transition:
            updated = canonical._supersede_active_projection(
                MagicMock(),
                doc_id="doc-1",
                parse_run_id="prun-1",
                projection_id=projection["projection_id"],
            )

        self.assertEqual(updated, 0)
        self.assertEqual(transition.call_args.kwargs["lifecycle_status"], "superseded")

    def test_pair_activation_supersedes_exact_old_pg_rows_before_target_rows(self):
        projection = _projection()
        expected_count = len(projection["chunks"])
        target = {
            "projection_id": "drp-1",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "structure_annotation_id": "dsa-1",
            "projection_identity_hash": projection["projection_identity_hash"],
            "projection_hash": projection["projection_hash"],
            "write_token": "pwt-1",
            "chunk_count": expected_count,
            "parent_count": len(projection["semantic_parents"]),
            "status": "verified",
        }
        old = {
            "projection_id": "drp-old",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-old",
            "write_token": "pwt-old",
            "chunk_count": 3,
            "status": "active",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if "FROM kb_documents" in flat and "FOR UPDATE" in flat:
                return {
                    "doc_id": "doc-1",
                    "active_parse_run_id": "prun-old",
                    "active_retrieval_projection_id": "drp-old",
                    "current_ingest_request_id": "req-1",
                }
            if flat.startswith("SELECT projection_id, source_document_id"):
                return old
            if flat.startswith("UPDATE document_retrieval_projections") and "RETURNING" in flat:
                return {
                    "projection_id": "drp-old",
                    "parse_run_id": "prun-old",
                    "write_token": "pwt-old",
                    "status": "superseded",
                }
            if "SELECT * FROM document_retrieval_projections" in flat:
                return target
            if "FROM document_structure_annotations" in flat:
                return {"status": "verified"}
            if "COUNT(*) AS n FROM kb_chunks" in flat:
                return {"n": expected_count}
            return None

        request_row = {
            "request_id": "req-1",
            "operation_kind": contract.OPERATION_ENSURE,
            "expected_old_active_parse_run_id": "prun-old",
            "expected_old_active_retrieval_projection_id": "drp-old",
        }
        with patch.object(canonical, "fetch_one", side_effect=fetch), patch.object(
            canonical, "execute"
        ), patch.object(
            canonical.requests, "assert_lease", return_value=request_row
        ), patch.object(
            canonical.requests, "load_stage_receipts", return_value={contract.STAGE_VERIFIED: {}}
        ), patch.object(
            contract, "replay_stage_receipt", return_value={}
        ), patch.object(
            canonical,
            "_verify_three_way_v3",
            return_value={"projection_id": "drp-1", "chunk_count": expected_count},
        ), patch(
            "app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run",
            return_value=_active_pg_scope(3),
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            side_effect=[3, expected_count],
        ) as transition, patch(
            "app.services.document_distillation_lifecycle_service.reconcile_reuploaded_source_document",
            return_value={"status": "no_candidate"},
        ), patch.object(
            canonical.requests, "record_stage", return_value={}
        ), patch.object(
            canonical.requests, "finish_request_fenced"
        ):
            canonical.activate_projection_pair(
                MagicMock(),
                request_id="req-1",
                lease_owner_token="owner-1",
                lease_epoch=7,
                doc_id="doc-1",
                parse_run_id="prun-1",
                projection=projection,
                write_token="pwt-1",
                warning_codes=[],
                graph_status="not_applicable",
            )

        self.assertEqual(transition.call_count, 2)
        old_call, target_call = transition.call_args_list
        self.assertEqual(old_call.args, ("prun-old",))
        self.assertEqual(old_call.kwargs["projection_id"], "drp-old")
        self.assertEqual(old_call.kwargs["projection_write_token"], "pwt-old")
        self.assertFalse(old_call.kwargs["searchable"])
        self.assertEqual(old_call.kwargs["lifecycle_status"], "superseded")
        self.assertEqual(target_call.args, ("prun-1",))
        self.assertEqual(target_call.kwargs["projection_id"], "drp-1")
        self.assertEqual(target_call.kwargs["projection_write_token"], "pwt-1")
        self.assertTrue(target_call.kwargs["searchable"])
        self.assertEqual(target_call.kwargs["lifecycle_status"], "active")

    def test_pair_activation_old_pg_rowcount_mismatch_fails_before_target_and_commit(self):
        projection = _projection()
        expected_count = len(projection["chunks"])
        target = {
            "projection_id": "drp-1",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "structure_annotation_id": "dsa-1",
            "projection_identity_hash": projection["projection_identity_hash"],
            "projection_hash": projection["projection_hash"],
            "write_token": "pwt-1",
            "chunk_count": expected_count,
            "parent_count": len(projection["semantic_parents"]),
            "status": "verified",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if "FROM kb_documents" in flat and "FOR UPDATE" in flat:
                return {
                    "doc_id": "doc-1",
                    "active_parse_run_id": "prun-old",
                    "active_retrieval_projection_id": "drp-old",
                    "current_ingest_request_id": "req-1",
                }
            if flat.startswith("SELECT projection_id, source_document_id"):
                return {
                    "projection_id": "drp-old",
                    "source_document_id": "doc-1",
                    "parse_run_id": "prun-old",
                    "write_token": "pwt-old",
                    "chunk_count": 3,
                    "status": "active",
                }
            if "SELECT * FROM document_retrieval_projections" in flat:
                return target
            if "FROM document_structure_annotations" in flat:
                return {"status": "verified"}
            return None

        request_row = {
            "request_id": "req-1",
            "operation_kind": contract.OPERATION_ENSURE,
            "expected_old_active_parse_run_id": "prun-old",
            "expected_old_active_retrieval_projection_id": "drp-old",
        }
        conn = MagicMock()
        with patch.object(canonical, "fetch_one", side_effect=fetch), patch.object(
            canonical, "execute"
        ) as execute, patch.object(
            canonical.requests, "assert_lease", return_value=request_row
        ), patch.object(
            canonical.requests, "load_stage_receipts", return_value={contract.STAGE_VERIFIED: {}}
        ), patch.object(
            contract, "replay_stage_receipt", return_value={}
        ), patch.object(
            canonical,
            "_verify_three_way_v3",
            return_value={"projection_id": "drp-1", "chunk_count": expected_count},
        ), patch(
            "app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run",
            return_value=_active_pg_scope(3),
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            return_value=2,
        ) as transition:
            with self.assertRaises(canonical.CanonicalIngestError) as caught:
                canonical.activate_projection_pair(
                    conn,
                    request_id="req-1",
                    lease_owner_token="owner-1",
                    lease_epoch=7,
                    doc_id="doc-1",
                    parse_run_id="prun-1",
                    projection=projection,
                    write_token="pwt-1",
                    warning_codes=[],
                    graph_status="not_applicable",
                )

        self.assertEqual(caught.exception.code, "projection_scope_mismatch")
        self.assertEqual(transition.call_count, 1)
        self.assertFalse(transition.call_args.kwargs["searchable"])
        self.assertFalse(
            any("UPDATE kb_documents" in call.args[1] for call in execute.call_args_list)
        )
        conn.commit.assert_not_called()

    def test_old_projection_metadata_identity_mismatch_fails_closed_without_commit(self):
        old = {
            "projection_id": "drp-old",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-old",
            "write_token": "pwt-old",
            "chunk_count": 3,
            "status": "active",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if flat.startswith("SELECT projection_id, source_document_id"):
                return old
            if flat.startswith("UPDATE document_retrieval_projections") and "RETURNING" in flat:
                return {
                    "projection_id": "drp-old",
                    "parse_run_id": "prun-old",
                    "write_token": "wrong-token",
                    "status": "superseded",
                }
            return None

        conn = MagicMock()
        with patch.object(canonical, "fetch_one", side_effect=fetch), patch(
            "app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run",
            return_value=_active_pg_scope(3),
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            return_value=3,
        ):
            with self.assertRaises(canonical.CanonicalIngestError) as caught:
                canonical._supersede_active_projection(
                    conn,
                    doc_id="doc-1",
                    parse_run_id="prun-old",
                    projection_id="drp-old",
                )

        self.assertEqual(caught.exception.code, "projection_scope_mismatch")
        conn.commit.assert_not_called()

    def test_old_projection_legacy_extension_rows_are_safely_superseded(self):
        old = {
            "projection_id": "drp-old",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-old",
            "write_token": "pwt-old",
            "chunk_count": 3,
            "status": "active",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if flat.startswith("SELECT projection_id, source_document_id"):
                return old
            if flat.startswith("UPDATE document_retrieval_projections") and "RETURNING" in flat:
                return {
                    "projection_id": "drp-old",
                    "parse_run_id": "prun-old",
                    "write_token": "pwt-old",
                    "status": "superseded",
                }
            return None

        with patch.object(canonical, "fetch_one", side_effect=fetch), patch(
            "app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run",
            return_value=_active_pg_scope(3, legacy_extension_count=2),
        ) as inventory, patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            return_value=5,
        ) as transition:
            updated = canonical._supersede_active_projection(
                MagicMock(),
                doc_id="doc-1",
                parse_run_id="prun-old",
                projection_id="drp-old",
            )

        self.assertEqual(updated, 5)
        inventory.assert_called_once_with(
            "prun-old",
            projection_id="drp-old",
            projection_write_token="pwt-old",
            source_scope="kb",
            conn=unittest.mock.ANY,
        )
        self.assertEqual(transition.call_args.kwargs["lifecycle_status"], "superseded")

    def test_old_projection_unknown_extension_tier_fails_before_transition(self):
        old = {
            "projection_id": "drp-old",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-old",
            "write_token": "pwt-old",
            "chunk_count": 3,
            "status": "active",
        }
        invalid_scope = _active_pg_scope(3)
        invalid_scope.append(
            {
                "doc_id": "doc-1",
                "retrieval_tier": "unknown_extension",
                "lifecycle_status": "active",
                "is_searchable": True,
                "row_count": 2,
            }
        )
        with patch.object(canonical, "fetch_one", return_value=old), patch(
            "app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run",
            return_value=invalid_scope,
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run"
        ) as transition:
            with self.assertRaises(canonical.CanonicalIngestError) as caught:
                canonical._supersede_active_projection(
                    MagicMock(),
                    doc_id="doc-1",
                    parse_run_id="prun-old",
                    projection_id="drp-old",
                )

        self.assertEqual(caught.exception.code, "projection_scope_mismatch")
        transition.assert_not_called()

    def test_old_projection_canonical_inventory_mismatch_fails_before_transition(self):
        old = {
            "projection_id": "drp-old",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-old",
            "write_token": "pwt-old",
            "chunk_count": 3,
            "status": "active",
        }
        with patch.object(canonical, "fetch_one", return_value=old), patch(
            "app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run",
            return_value=_active_pg_scope(2, legacy_extension_count=2),
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run"
        ) as transition:
            with self.assertRaises(canonical.CanonicalIngestError) as caught:
                canonical._supersede_active_projection(
                    MagicMock(),
                    doc_id="doc-1",
                    parse_run_id="prun-old",
                    projection_id="drp-old",
                )

        self.assertEqual(caught.exception.code, "projection_scope_mismatch")
        self.assertIn("active_projection_canonical_rows:2/3", caught.exception.detail)
        transition.assert_not_called()

    def test_pair_rollback_supersedes_current_pg_before_reactivating_target(self):
        projection = _projection()
        expected_count = len(projection["chunks"])
        target = {
            "projection_id": "drp-1",
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "structure_annotation_id": "dsa-1",
            "write_token": "pwt-1",
            "chunk_count": expected_count,
            "parent_count": len(projection["semantic_parents"]),
            "status": "superseded",
        }

        def fetch(_conn, sql, _params=()):
            flat = " ".join(sql.split())
            if "FROM kb_documents" in flat and "FOR UPDATE" in flat:
                return {
                    "doc_id": "doc-1",
                    "active_parse_run_id": "prun-current",
                    "active_retrieval_projection_id": "drp-current",
                }
            if flat.startswith("SELECT projection_id, source_document_id"):
                return {
                    "projection_id": "drp-current",
                    "source_document_id": "doc-1",
                    "parse_run_id": "prun-current",
                    "write_token": "pwt-current",
                    "chunk_count": 4,
                    "status": "active",
                }
            if flat.startswith("UPDATE document_retrieval_projections") and "RETURNING" in flat:
                return {
                    "projection_id": "drp-current",
                    "parse_run_id": "prun-current",
                    "write_token": "pwt-current",
                    "status": "superseded",
                }
            if "SELECT * FROM document_retrieval_projections" in flat:
                return target
            if "FROM document_structure_annotations" in flat:
                return {"annotation_id": "dsa-1", "status": "verified"}
            if "COUNT(*) AS n FROM kb_chunks" in flat:
                return {"n": expected_count}
            if "SELECT graph_status FROM document_parse_runs" in flat:
                return {"graph_status": "verified"}
            return None

        with patch.object(canonical, "fetch_one", side_effect=fetch), patch.object(
            canonical, "execute"
        ) as execute, patch(
            "app.services.document_structure_annotation_repository_service.load_structure_annotation",
            return_value={"annotation_id": "dsa-1"},
        ), patch(
            "app.services.document_retrieval_projection_repository_service.load_retrieval_projection",
            return_value=projection,
        ), patch.object(
            canonical,
            "_verify_three_way_v3",
            return_value={"projection_id": "drp-1", "chunk_count": expected_count},
        ), patch(
            "app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run",
            return_value=_active_pg_scope(4),
        ), patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run",
            side_effect=[4, expected_count],
        ) as transition:
            result = canonical.rollback_active_projection_pair(
                MagicMock(),
                doc_id="doc-1",
                target_parse_run_id="prun-1",
                target_projection_id="drp-1",
                expected_current_active_parse_run_id="prun-current",
                expected_current_active_projection_id="drp-current",
            )

        self.assertEqual(result["active_retrieval_projection_id"], "drp-1")
        self.assertEqual(transition.call_count, 2)
        old_call, target_call = transition.call_args_list
        self.assertEqual(old_call.args, ("prun-current",))
        self.assertEqual(old_call.kwargs["projection_id"], "drp-current")
        self.assertEqual(old_call.kwargs["projection_write_token"], "pwt-current")
        self.assertFalse(old_call.kwargs["searchable"])
        self.assertEqual(old_call.kwargs["lifecycle_status"], "superseded")
        self.assertEqual(target_call.args, ("prun-1",))
        self.assertEqual(target_call.kwargs["projection_id"], "drp-1")
        self.assertEqual(target_call.kwargs["projection_write_token"], "pwt-1")
        self.assertTrue(target_call.kwargs["searchable"])
        self.assertEqual(target_call.kwargs["lifecycle_status"], "active")
        state_writes = [
            " ".join(call.args[1].split()) for call in execute.call_args_list
        ]
        gate_on = next(
            index
            for index, sql in enumerate(state_writes)
            if "allow_projection_rollback_reactivation', 'on'" in sql
        )
        reactivate = next(
            index
            for index, sql in enumerate(state_writes)
            if sql.startswith("UPDATE document_retrieval_projections")
            and "status IN ('verified','superseded')" in sql
        )
        gate_off = next(
            index
            for index, sql in enumerate(state_writes)
            if "allow_projection_rollback_reactivation', 'off'" in sql
        )
        self.assertLess(gate_on, reactivate)
        self.assertLess(reactivate, gate_off)

    def test_pair_activation_rejects_changed_old_projection_before_verification(self):
        projection = _projection()

        def fetch(_conn, sql, _params=()):
            if "FROM kb_documents" in sql and "FOR UPDATE" in sql:
                return {
                    "doc_id": "doc-1",
                    "active_parse_run_id": "prun-old",
                    "active_retrieval_projection_id": "drp-moved",
                    "current_ingest_request_id": "req-1",
                }
            return None

        request_row = {
            "request_id": "req-1",
            "operation_kind": contract.OPERATION_ENSURE,
            "expected_old_active_parse_run_id": "prun-old",
            "expected_old_active_retrieval_projection_id": "drp-expected",
        }
        with patch.object(canonical, "fetch_one", side_effect=fetch), patch.object(
            canonical.requests, "assert_lease", return_value=request_row
        ), patch.object(canonical, "_verify_three_way_v3") as verify:
            with self.assertRaises(canonical.CanonicalIngestError) as caught:
                canonical.activate_projection_pair(
                    MagicMock(),
                    request_id="req-1",
                    lease_owner_token="owner-1",
                    lease_epoch=7,
                    doc_id="doc-1",
                    parse_run_id="prun-1",
                    projection=projection,
                    write_token="pwt-1",
                    warning_codes=[],
                    graph_status="not_applicable",
                )
        self.assertEqual(caught.exception.code, "active_pointer_changed")
        verify.assert_not_called()


class TriGraphProjectionScopeTests(unittest.TestCase):
    def test_versioned_builder_passes_exact_projection_id(self):
        settings = SimpleNamespace(feature_linearrag=True, feature_linearrag_general_enabled=False)
        with patch("app.services.trigraph_orchestrator.get_settings", return_value=settings), patch(
            "app.core.config.get_settings", return_value=settings
        ), patch(
            "app.retrieval.linearrag.trigraph_builder.build_trigraph_for_document",
            return_value={"entities": 1, "contain_edges": 1, "mention_edges": 0},
        ) as build, patch("app.services.trigraph_orchestrator.execute"):
            from app.services.trigraph_orchestrator import build_versioned_trigraph

            build_versioned_trigraph(
                object(),
                doc_id="doc-1",
                parse_run_id="prun-1",
                projection_id="drp-1",
                projection_write_token="pwt-1",
            )
        self.assertEqual(build.call_args.kwargs["projection_id"], "drp-1")


class PinnedProjectionRepairIdentityTests(unittest.TestCase):
    def fixture(self):
        source = {"source_document_id": "doc", "source_file_id": "file", "source_file_sha256": "hash"}
        receipt = contract.stage_receipt(stage=contract.STAGE_IR_PERSISTED, request_id="origin",
            lease_owner_token="owner", lease_epoch=1, completed_at="2026-09-13T00:00:00Z",
            inputs={"parse_run_id": "parse", "parse_fact_identity_hash": "historical-identity"},
            outputs={"outcome": "built", "document_ir_hash": "ir-hash"})
        return {"document": {"doc_id": "doc", "source_file_id": "file", "file_sha256": "hash"},
            "claimed": {"target_parse_run_id": "parse"},
            "target_row": {"parse_fact_identity_hash": "historical-identity", "origin_ingest_request_id": "origin",
                "source_file_id": "file", "source_file_sha256": "hash", "parse_plan_hash": "plan", "parse_policy_snapshot_json": "{}"},
            "loaded": {"source_document_id": "doc", "parse_run_id": "parse",
                "manifest": {**source, "parse_run_id": "parse", "parse_plan_hash": "plan", "parse_policy_snapshot": {},
                    "projection_write_token": receipt["projection_write_token"]},
                "document_ir": {"source_id": "doc", "parse_run_id": "parse", "source_file_sha256": "hash", "ir_hash": "ir-hash"}},
            "origin": {**source, "request_id": "origin", "stage_receipts_json": json.dumps({contract.STAGE_IR_PERSISTED: receipt})}}

    def test_historical_parse_identity_is_replayed_not_recomputed_from_current_parser(self):
        self.assertEqual(canonical._verified_projection_repair_identity(**self.fixture()), "historical-identity")

    def test_pinned_repair_rejects_source_version_policy_and_requested_identity_drift(self):
        paths = [("document", "file_sha256"), ("document", "doc_id"), ("target_row", "source_file_id"),
                 ("target_row", "parse_fact_identity_hash"), ("target_row", "origin_ingest_request_id"),
                 ("loaded", "parse_run_id"), ("loaded", "document_ir", "ir_hash"),
                 ("loaded", "manifest", "parse_policy_snapshot"), ("loaded", "manifest", "projection_write_token"),
                 ("claimed", "requested_parse_fact_identity_hash")]
        for path in paths:
            data = copy.deepcopy(self.fixture())
            parent = data
            for key in path[:-1]: parent = parent[key]
            parent[path[-1]] = "changed"
            with self.subTest(path=path), self.assertRaises(canonical.CanonicalIngestError):
                canonical._verified_projection_repair_identity(**data)

    def test_missing_or_corrupted_original_receipt_is_not_accepted(self):
        data = self.fixture()
        ledger = json.loads(data["origin"]["stage_receipts_json"])
        receipt = ledger[contract.STAGE_IR_PERSISTED]
        receipt["receipt_hash"] = "corrupt"
        data["origin"]["stage_receipts_json"] = json.dumps(ledger)
        with self.assertRaises(ValueError):
            canonical._verified_projection_repair_identity(**data)
        data["origin"]["stage_receipts_json"] = "{}"
        with self.assertRaises(canonical.CanonicalIngestError):
            canonical._verified_projection_repair_identity(**data)


if __name__ == "__main__":
    unittest.main()
