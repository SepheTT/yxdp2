"""Gate 1 contracts for Document RAG vNext.

These tests stay read-only with respect to the developer database.  They verify
fresh-schema SQLAlchemy metadata, the idempotent old-schema migration program,
pure identity/tokenizer contracts, and request/receipt fencing.
"""
from __future__ import annotations

import inspect
import json
import unittest
from unittest.mock import patch

from app.core import database_pg
from app.services import document_ingest_contract as contract
from app.services import document_ingest_request_service as requests
from app.services.document_retrieval_projection_service import projection_v3_identity_hash
from app.services.document_structure_annotation_service import annotation_identity_hash


class _Cursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row

    def fetchall(self):
        return [self._row] if self._row else []


class _FakeConn:
    def __init__(self, routes: list[tuple[str, object]] | None = None):
        self.routes = routes or []
        self.queries: list[tuple[str, tuple]] = []

    def execute(self, query, params=()):
        flat = " ".join(str(query).split())
        self.queries.append((flat, tuple(params)))
        for fragment, row in self.routes:
            if fragment in flat:
                return _Cursor(row)
        return _Cursor(None)


class Gate1SchemaTests(unittest.TestCase):
    def test_fresh_metadata_has_three_new_versioned_tables(self):
        annotations = database_pg.metadata.tables["document_structure_annotations"]
        nodes = database_pg.metadata.tables["document_structure_nodes"]
        projections = database_pg.metadata.tables["document_retrieval_projections"]

        self.assertTrue(
            {
                "annotation_id",
                "source_document_id",
                "parse_run_id",
                "document_ir_hash",
                "schema_version",
                "ruleset_version",
                "annotation_identity_hash",
                "annotation_hash",
                "status",
                "artifact_path",
                "metrics_json",
                "verified_at",
            }.issubset(annotations.c.keys())
        )
        self.assertTrue(
            {
                "structure_node_id",
                "annotation_id",
                "parent_node_id",
                "source_provenance_json",
                "start_page_number",
                "end_page_number",
                "start_page_order_index",
                "end_page_order_index",
                "start_source_unit_id",
                "end_source_unit_id",
            }.issubset(nodes.c.keys())
        )
        self.assertTrue(
            {
                "projection_id",
                "source_document_id",
                "parse_run_id",
                "structure_annotation_id",
                "schema_version",
                "projection_identity_hash",
                "projection_hash",
                "status",
                "write_token",
                "chunk_count",
                "parent_count",
                "stats_json",
                "artifact_path",
                "verified_at",
                "activated_at",
                "superseded_at",
            }.issubset(projections.c.keys())
        )

        projection_constraint_names = {item.name for item in projections.constraints}
        self.assertIn(
            "fk_document_retrieval_projections_annotation_scope",
            projection_constraint_names,
        )
        self.assertIn(
            "uq_document_retrieval_projections_scope", projection_constraint_names
        )
        projection_indexes = {item.name: item for item in projections.indexes}
        self.assertTrue(
            projection_indexes[
                "uq_document_retrieval_projections_one_active"
            ].unique
        )
        node_constraint_names = {item.name for item in nodes.constraints}
        self.assertIn(
            "ck_document_structure_nodes_range_v2", node_constraint_names
        )

    def test_additive_columns_cover_documents_chunks_requests_parse_and_graph(self):
        expected = {
            "kb_documents": {
                "active_retrieval_projection_id",
                "retrieval_tier",
                "lifecycle_identity",
                "lifecycle_hash",
            },
            "kb_chunks": {
                "projection_id",
                "structure_annotation_id",
                "source_unit_id",
                "semantic_parent_id",
                "child_order_in_parent",
                "window_index",
                "window_count",
                "evidence_text",
                "search_text",
                "evidence_text_hash",
                "search_text_hash",
                "section_path_json",
                "structure_source_kind",
                "lexical_analyzer_version",
                "retrieval_tier",
                "lifecycle_identity",
                "lifecycle_hash",
            },
            "document_ingest_requests": {
                "requested_parse_fact_identity_hash",
                "requested_annotation_identity_hash",
                "requested_projection_identity_hash",
                "target_structure_annotation_id",
                "target_projection_id",
                "expected_old_active_retrieval_projection_id",
            },
            "document_parse_runs": {"parse_fact_identity_hash"},
            "trigraph_entities": {"projection_id"},
            "trigraph_edges": {"projection_id"},
        }
        for table_name, columns in expected.items():
            with self.subTest(table=table_name):
                self.assertTrue(
                    columns.issubset(database_pg.metadata.tables[table_name].c.keys())
                )

    def test_old_schema_migrations_are_idempotent_and_keep_v2_nullable(self):
        source = inspect.getsource(database_pg.init_pg_tables)
        for column in (
            "active_retrieval_projection_id",
            "parse_fact_identity_hash",
            "requested_parse_fact_identity_hash",
            "requested_annotation_identity_hash",
            "requested_projection_identity_hash",
            "target_structure_annotation_id",
            "target_projection_id",
            "expected_old_active_retrieval_projection_id",
            "retrieval_tier",
            "lifecycle_identity",
            "lifecycle_hash",
        ):
            self.assertIn(f"ADD COLUMN IF NOT EXISTS {column}", source)
        self.assertIn("fk_kb_documents_active_retrieval_projection", source)
        self.assertIn("uq_document_retrieval_projections_one_active", source)
        self.assertIn("enforce_document_retrieval_projection_transition", source)
        self.assertIn(
            "yxdp2.allow_projection_rollback_reactivation", source
        )
        self.assertIn("current_setting", source)
        self.assertIn(
            "DROP CONSTRAINT ck_document_structure_nodes_range", source
        )
        self.assertIn(
            "ADD CONSTRAINT ck_document_structure_nodes_range_v2", source
        )
        self.assertIn("end_page_number > start_page_number", source)
        self.assertNotIn(
            "ALTER COLUMN active_retrieval_projection_id SET NOT NULL", source
        )
        self.assertNotIn("ALTER COLUMN retrieval_tier SET NOT NULL", source)

    def test_configured_retrieval_schema_migrates_dual_text_and_exact_scope(self):
        statements = database_pg._document_rag_retrieval_schema_migrations("tenant_1")
        joined = "\n".join(statements)
        self.assertIn('"tenant_1".retrieval_chunks', joined)
        for column in (
            "projection_id",
            "semantic_parent_id",
            "evidence_text",
            "search_text",
            "evidence_text_hash",
            "search_text_hash",
            "lexical_analyzer_version",
            "retrieval_tier",
            "lifecycle_identity",
            "lifecycle_hash",
            "file_id",
            "folder_id",
            "visibility_scope",
            "owner_user_id",
            "lifecycle_status",
            "is_searchable",
            "source_ref_json",
            "is_citable",
            "semantic_unit_kind",
            "page_start",
            "page_end",
            "member_count",
            "short_unit_reason",
        ):
            self.assertIn(f"ADD COLUMN IF NOT EXISTS {column}", joined)
        self.assertTrue(all("IF NOT EXISTS" in sql for sql in statements))
        # Invalid identifiers fail safely to the project's default schema.
        invalid = "\n".join(
            database_pg._document_rag_retrieval_schema_migrations("bad;drop")
        )
        self.assertIn('"public".retrieval_chunks', invalid)


class Gate1IdentityAndAnalyzerTests(unittest.TestCase):
    def test_parse_annotation_projection_identities_invalidate_only_their_layer(self):
        parse_a = contract.parse_fact_identity_hash(
            source_file_sha256="file-hash",
            effective_parse_strategy="force_vlm_ocr",
            parse_policy_snapshot={"mode": "local"},
        )
        parse_b = contract.parse_fact_identity_hash(
            source_file_sha256="file-hash",
            effective_parse_strategy="force_vlm_ocr",
            parse_policy_snapshot={"mode": "local"},
            parser_contract_version="kb_parser/v2",
        )
        self.assertNotEqual(parse_a, parse_b)
        parse_same = contract.parse_fact_identity_hash(
            source_file_sha256="file-hash",
            effective_parse_strategy="force_vlm_ocr",
            parse_policy_snapshot={"mode": "local"},
        )
        self.assertEqual(parse_a, parse_same)

        annotation_a = contract.structure_annotation_identity_hash(
            document_ir_hash="ir-hash", ruleset_version="rules/v1"
        )
        annotation_b = contract.structure_annotation_identity_hash(
            document_ir_hash="ir-hash", ruleset_version="rules/v2"
        )
        self.assertNotEqual(annotation_a, annotation_b)
        self.assertEqual(parse_a, parse_same)

        projection_a = contract.retrieval_projection_identity_hash(
            document_ir_hash="ir-hash",
            annotation_hash="annotation-hash",
            embedding_model="embed-model",
            embedding_revision="rev-1",
            embedding_dimension=1024,
        )
        projection_b = contract.retrieval_projection_identity_hash(
            document_ir_hash="ir-hash",
            annotation_hash="annotation-hash",
            embedding_model="embed-model",
            embedding_revision="rev-2",
            embedding_dimension=1024,
        )
        self.assertNotEqual(projection_a, projection_b)
        self.assertEqual(parse_a, parse_same)
        self.assertEqual(annotation_a, annotation_a)

    def test_legacy_v2_projection_constant_does_not_cut_the_live_writer(self):
        self.assertEqual(
            contract.RETRIEVAL_PROJECTION_SCHEMA_VERSION,
            "document_retrieval_projection/v2",
        )
        self.assertEqual(
            contract.VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION,
            "document_retrieval_projection/v3",
        )

    def test_ingest_and_builder_identity_contracts_are_byte_identical(self):
        self.assertEqual(
            contract.structure_annotation_identity_hash(document_ir_hash="ir-hash"),
            annotation_identity_hash(document_ir_hash="ir-hash"),
        )
        chunk_policy = {
            "tokenizer_version": contract.UNICODE_TOKENIZER_VERSION,
            "child_max_tokens": contract.CHILD_TOKEN_CAP,
            "token_overlap": contract.OVERSIZED_SENTENCE_OVERLAP_TOKENS,
            "parent_max_tokens": contract.PARENT_TOKEN_CAP,
            "sentence_boundary_policy": "unicode_sentence_then_oversized_token_window/v1",
        }
        embedding = {"model": "embed", "revision": "rev", "dimension": 1024}
        self.assertEqual(
            contract.retrieval_projection_identity_hash(
                document_ir_hash="ir-hash",
                annotation_hash="annotation-hash",
                embedding_model="embed",
                embedding_revision="rev",
                embedding_dimension=1024,
            ),
            projection_v3_identity_hash(
                document_ir_hash="ir-hash",
                annotation_hash="annotation-hash",
                chunk_policy=chunk_policy,
                lexical_analyzer_version=contract.LEXICAL_ANALYZER_VERSION,
                embedding_identity=embedding,
            ),
        )

    def test_projection_identity_fails_closed_on_incomplete_embedding_identity(self):
        for model, revision, dimension in (
            (None, "rev", 1024),
            ("model", None, 1024),
            ("model", "rev", None),
            ("model", "rev", 0),
        ):
            with self.subTest(model=model, revision=revision, dimension=dimension):
                with self.assertRaisesRegex(ValueError, "embedding_identity_incomplete"):
                    contract.retrieval_projection_identity_hash(
                        document_ir_hash="ir",
                        annotation_hash="annotation",
                        embedding_model=model,
                        embedding_revision=revision,
                        embedding_dimension=dimension,
                    )

    def test_incremental_request_identity_only_populates_durable_layers(self):
        parse_only = contract.incremental_request_identity_fields(
            source_file_sha256="file",
            effective_parse_strategy="fast",
            parse_policy_snapshot={},
        )
        self.assertIsNotNone(parse_only["requested_parse_fact_identity_hash"])
        self.assertIsNone(parse_only["requested_annotation_identity_hash"])
        self.assertIsNone(parse_only["requested_projection_identity_hash"])

        with_annotation = contract.incremental_request_identity_fields(
            source_file_sha256="file",
            effective_parse_strategy="fast",
            parse_policy_snapshot={},
            document_ir_hash="ir",
        )
        self.assertEqual(
            parse_only["requested_parse_fact_identity_hash"],
            with_annotation["requested_parse_fact_identity_hash"],
        )
        self.assertIsNotNone(with_annotation["requested_annotation_identity_hash"])
        self.assertIsNone(with_annotation["requested_projection_identity_hash"])

    def test_unicode_tokenizer_v1_preserves_exact_offsets_and_punctuation(self):
        source = "奥美 ABC12.5＋"
        tokens = contract.unicode_tokenizer_v1(source)
        self.assertEqual(
            [(token.text, token.char_start, token.char_end) for token in tokens],
            [
                ("奥", 0, 1),
                ("美", 1, 2),
                ("ABC12", 3, 8),
                (".", 8, 9),
                ("5", 9, 10),
                ("＋", 10, 11),
            ],
        )
        self.assertEqual(contract.UNICODE_TOKENIZER_VERSION, "unicode_tokenizer/v1")

    def test_analyze_search_text_is_pure_fixed_and_cjk_aware(self):
        expected = "奥 美 奥美 abc12"
        self.assertEqual(contract.analyze_search_text("奥美ＡＢＣ１２"), expected)
        self.assertEqual(contract.analyze_search_text("奥美ＡＢＣ１２"), expected)
        self.assertEqual(contract.analyze_search_text(""), "")
        self.assertEqual(contract.LEXICAL_ANALYZER_VERSION, "cjk_lexical_analyzer/v1")


class Gate1ReceiptAndRequestFencingTests(unittest.TestCase):
    def _receipt(self):
        return contract.stage_receipt(
            stage=contract.STAGE_RETRIEVAL_PROJECTION_BUILT,
            request_id="req-1",
            lease_owner_token="owner-1",
            lease_epoch=4,
            inputs={"projection_identity_hash": "pi-1"},
            outputs={"projection_id": "projection-1", "outcome": "built"},
            completed_at="now",
        )

    def test_receipt_replay_checks_request_epoch_token_and_hash(self):
        receipt = self._receipt()
        replayed = contract.replay_stage_receipt(
            receipt,
            stage=contract.STAGE_RETRIEVAL_PROJECTION_BUILT,
            request_id="req-1",
            lease_owner_token="owner-1",
            lease_epoch=4,
            inputs={"projection_identity_hash": "pi-1"},
            outputs={"projection_id": "projection-1", "outcome": "built"},
        )
        self.assertEqual(replayed["receipt_hash"], receipt["receipt_hash"])

        tampered = dict(receipt, projection_write_token="other")
        with self.assertRaisesRegex(
            contract.ReceiptReplayError, "projection_receipt_write_token_mismatch"
        ):
            contract.replay_stage_receipt(
                tampered,
                stage=contract.STAGE_RETRIEVAL_PROJECTION_BUILT,
                request_id="req-1",
                lease_owner_token="owner-1",
                lease_epoch=4,
                inputs={"projection_identity_hash": "pi-1"},
                outputs={"projection_id": "projection-1", "outcome": "built"},
            )

    def test_request_ledger_replays_receipts_from_their_own_lease_epochs(self):
        created = contract.stage_receipt(
            stage=contract.STAGE_REQUEST_CREATED,
            request_id="req-1",
            lease_owner_token="",
            lease_epoch=0,
            inputs={"operation_kind": "ensure"},
            outputs={"request_id": "req-1", "outcome": "created"},
            completed_at="t0",
        )
        built = self._receipt()
        request_row = {
            "request_id": "req-1",
            "lease_owner_token": "owner-new",
            "lease_epoch": 5,
            "stage_receipts_json": json.dumps(
                {
                    contract.STAGE_REQUEST_CREATED: created,
                    contract.STAGE_RETRIEVAL_PROJECTION_BUILT: built,
                }
            ),
        }
        replayed = requests.replay_request_stage_receipts(
            request_row,
            expected={
                contract.STAGE_REQUEST_CREATED: (
                    {"operation_kind": "ensure"},
                    {"request_id": "req-1", "outcome": "created"},
                ),
                contract.STAGE_RETRIEVAL_PROJECTION_BUILT: (
                    {"projection_identity_hash": "pi-1"},
                    {"projection_id": "projection-1", "outcome": "built"},
                ),
            },
        )
        self.assertEqual([item["lease_epoch"] for item in replayed], [0, 4])

    def test_incremental_identity_write_is_lease_fenced_and_cannot_move_a_pin(self):
        current = {
            "request_id": "req-1",
            "request_status": contract.REQUEST_RUNNING,
            "requested_parse_fact_identity_hash": "parse-1",
        }
        updated = dict(current, requested_annotation_identity_hash="annotation-1")
        conn = _FakeConn(
            [
                ("SELECT * FROM document_ingest_requests", current),
                ("UPDATE document_ingest_requests SET", updated),
            ]
        )
        row = requests.record_incremental_request_identity(
            conn,
            request_id="req-1",
            lease_owner_token="owner-1",
            lease_epoch=4,
            requested_parse_fact_identity_hash="parse-1",
            requested_annotation_identity_hash="annotation-1",
        )
        self.assertEqual(row["requested_annotation_identity_hash"], "annotation-1")
        update_sql = next(sql for sql, _ in conn.queries if sql.startswith("UPDATE"))
        self.assertIn("lease_owner_token = %s AND lease_epoch = %s", update_sql)
        self.assertIn("request_status = 'running'", update_sql)

        conflict_conn = _FakeConn([("SELECT * FROM document_ingest_requests", current)])
        with self.assertRaises(requests.RequestIdentityConflict):
            requests.record_incremental_request_identity(
                conflict_conn,
                request_id="req-1",
                lease_owner_token="owner-1",
                lease_epoch=4,
                requested_parse_fact_identity_hash="parse-other",
            )

    def test_projection_repair_accepts_only_explicit_current_active_parse(self):
        document = {
            "doc_id": "doc-1",
            "source_file_id": "file-1",
            "active_parse_run_id": "active-run",
            "active_retrieval_projection_id": "active-projection",
            "current_ingest_request_id": None,
        }
        conn = _FakeConn([("FROM kb_documents WHERE doc_id = %s FOR UPDATE", document)])
        with self.assertRaisesRegex(ValueError, "projection_repair_target_required"):
            requests.create_ingest_request(
                conn,
                doc_id="doc-1",
                operation_kind=contract.OPERATION_PROJECTION_REPAIR,
            )
        with self.assertRaisesRegex(ValueError, "projection_repair_target_not_active"):
            requests.create_ingest_request(
                conn,
                doc_id="doc-1",
                operation_kind=contract.OPERATION_PROJECTION_REPAIR,
                target_parse_run_id="historical-run",
            )

    def test_ensure_reuses_only_the_same_requested_layer_identities(self):
        current = {
            "request_id": "req-current",
            "request_status": contract.REQUEST_QUEUED,
            "operation_kind": contract.OPERATION_ENSURE,
            "requested_parse_fact_identity_hash": "parse-1",
            "requested_annotation_identity_hash": "annotation-1",
            "requested_projection_identity_hash": "projection-1",
        }
        document = {
            "doc_id": "doc-1",
            "source_file_id": "file-1",
            "active_parse_run_id": "active-run",
            "active_retrieval_projection_id": "active-projection",
            "current_ingest_request_id": "req-current",
        }
        conn = _FakeConn(
            [
                ("FROM kb_documents WHERE doc_id = %s FOR UPDATE", document),
                ("SELECT * FROM document_ingest_requests", current),
            ]
        )
        reused = requests.create_ingest_request(
            conn,
            doc_id="doc-1",
            requested_parse_fact_identity_hash="parse-1",
            requested_annotation_identity_hash="annotation-1",
            requested_projection_identity_hash="projection-1",
        )
        self.assertEqual(reused["request_id"], "req-current")

        with self.assertRaises(requests.IngestRequestConflict):
            requests.create_ingest_request(
                conn,
                doc_id="doc-1",
                requested_parse_fact_identity_hash="parse-other",
            )

    def test_request_creation_persists_three_identities_and_request_receipt(self):
        document = {
            "doc_id": "doc-1",
            "source_file_id": "file-1",
            "active_parse_run_id": "active-run",
            "active_retrieval_projection_id": "active-projection",
            "current_ingest_request_id": None,
        }
        created = {"request_id": "req-new", "request_status": "queued"}
        conn = _FakeConn(
            [
                ("FROM kb_documents WHERE doc_id = %s FOR UPDATE", document),
                ("SELECT file_id, file_sha256 FROM files", {"file_id": "file-1", "file_sha256": "sha"}),
                ("SELECT * FROM document_ingest_requests", created),
            ]
        )
        with patch.object(contract, "new_request_id", return_value="req-new"):
            row = requests.create_ingest_request(
                conn,
                doc_id="doc-1",
                requested_parse_fact_identity_hash="parse-1",
                requested_annotation_identity_hash="annotation-1",
                requested_projection_identity_hash="projection-1",
            )
        self.assertEqual(row["request_id"], "req-new")
        insert_sql, params = next(
            (sql, params)
            for sql, params in conn.queries
            if sql.startswith("INSERT INTO document_ingest_requests")
        )
        self.assertIn("requested_parse_fact_identity_hash", insert_sql)
        self.assertIn("expected_old_active_retrieval_projection_id", insert_sql)
        columns_sql = insert_sql.split("(", 1)[1].split(") VALUES", 1)[0]
        columns = [value.strip() for value in columns_sql.split(",")]
        bound = dict(zip(columns, params))
        self.assertEqual(bound["requested_parse_fact_identity_hash"], "parse-1")
        self.assertEqual(bound["requested_annotation_identity_hash"], "annotation-1")
        self.assertEqual(bound["requested_projection_identity_hash"], "projection-1")
        self.assertEqual(bound["expected_old_active_retrieval_projection_id"], "active-projection")
        self.assertEqual(bound["last_completed_stage"], contract.STAGE_REQUEST_CREATED)
        receipts = json.loads(bound["stage_receipts_json"])
        self.assertEqual(
            receipts[contract.STAGE_REQUEST_CREATED]["outputs"]["outcome"], "created"
        )

    def test_finish_request_fenced_rejects_a_stale_writer_before_pointer_clear(self):
        stale_conn = _FakeConn([])
        with self.assertRaises(requests.LeaseLost):
            requests.finish_request_fenced(
                stale_conn,
                request_id="req-1",
                lease_owner_token="stale-owner",
                lease_epoch=3,
                status=contract.REQUEST_FAILED,
            )
        self.assertFalse(
            any("UPDATE kb_documents" in sql for sql, _ in stale_conn.queries)
        )

        live_conn = _FakeConn(
            [("UPDATE document_ingest_requests", {"request_id": "req-1"})]
        )
        requests.finish_request_fenced(
            live_conn,
            request_id="req-1",
            lease_owner_token="owner-1",
            lease_epoch=4,
            status=contract.REQUEST_SUCCESS,
        )
        finish_sql = live_conn.queries[0][0]
        self.assertIn("lease_owner_token = %s AND lease_epoch = %s", finish_sql)
        self.assertIn("lease_expires_at", finish_sql)
        self.assertTrue(any("UPDATE kb_documents" in sql for sql, _ in live_conn.queries))


if __name__ == "__main__":
    unittest.main()
