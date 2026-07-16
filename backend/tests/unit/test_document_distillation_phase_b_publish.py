from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.core.database import dumps_json, execute, fetch_one, get_conn, utc_now_iso
from app.services import document_distillation_publish_service as publish
from app.services.document_distillation_lifecycle_service import (
    activate_version,
    create_document,
    mark_in_review,
    projected_kb_doc_id,
    register_version,
    resolve_chat_context,
)
from app.services.document_distillation_skill_projection_service import (
    projection_asset_id,
    projected_chunk_id,
    stage_version_projection,
)
from app.services.document_source_coverage_service import MUTABLE_COVERAGE_FIELDS, finalize_coverage_ledger
from app.services.knowledge_item_service import canonical_hash, compute_item_hash, quote_hash
from app.services.library_access_service import resolve_readable_doc_ids
from app.retrieval.pg_qdrant_stack import enrich_kb_search_hits


class DocumentDistillationPhaseBPublishTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn_ctx = get_conn()
        self.conn = self.conn_ctx.__enter__()
        self.token = uuid.uuid4().hex
        self.now = utc_now_iso()
        self.run_id = f"phase-b-run-{self.token}"
        self.file_id = f"phase-b-file-{self.token}"
        self.parse_run_id = f"phase-b-parse-{self.token}"
        self.collection_id = f"phase-b-collection-{self.token}"
        self.manifest_id = f"phase-b-manifest-{self.token}"
        self.workbench_item_id = f"phase-b-workbench-{self.token}"
        self.db_item_id = f"phase-b-item-{self.token}"
        self.table_id = f"phase-b-table-{self.token}"
        self.document = create_document(
            self.conn,
            title="Phase B table guideline",
            owner_user_id="phase-b-admin",
            source_authority="phase-b-test",
            logical_source_key=self.token,
        )
        execute(
            self.conn,
            """INSERT INTO files(file_id,original_name,stored_path,storage_backend,storage_key,storage_status,file_sha256,
                 file_size_bytes,uploaded_by,created_at,visibility_scope,owner_user_id,source_channel,lifecycle_status)
               VALUES(%s,'phase-b.pdf',%s,'local',%s,'available',%s,100,'phase-b-admin',%s,'user','phase-b-admin','document_distillation','active')""",
            (self.file_id, f"/tmp/{self.file_id}.pdf", f"tests/{self.file_id}.pdf", f"sha256:{self.token}", self.now),
        )
        self.coverage = finalize_coverage_ledger(
            {
                "schema_version": "document_source_coverage/v1",
                "parse_run_id": self.parse_run_id,
                "document_ir_hash": f"sha256:ir-{self.token}",
                "units": [
                    {
                        "coverage_unit_id": f"coverage-{self.token}",
                        "unit_type": "table_row",
                        "source_ref": {
                            "source_type": "document_table_row",
                            "parse_run_id": self.parse_run_id,
                            "table_id": self.table_id,
                            "row_id": "row-1",
                            "page_no": 3,
                        },
                        "coverage_status": "extracted",
                        "reason": "",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "candidate_item_ids_json": [self.workbench_item_id],
                        "spot_check_decision": None,
                        "value_tier_override": "high",
                    },
                    {
                        "coverage_unit_id": f"coverage-table-{self.token}",
                        "unit_type": "table",
                        "source_ref": {
                            "source_type": "document_table",
                            "parse_run_id": self.parse_run_id,
                            "table_id": self.table_id,
                            "page_no": 3,
                            "coverage_derivation_policy": "child_units",
                        },
                        "coverage_status": "extracted",
                        "reason": "derived_from_child_coverage",
                        "reviewed_by": "phase-b-admin",
                        "reviewed_at": self.now,
                        "candidate_item_ids_json": [self.workbench_item_id],
                        "spot_check_decision": "confirmed",
                        "value_tier_override": "high",
                    }
                ],
            }
        )
        execute(
            self.conn,
            """INSERT INTO document_parse_runs(parse_run_id,distillation_run_id,document_id,source_file_id,
                 source_file_sha256,parse_strategy,parser_backend,parse_plan_hash,parse_status,document_ir_hash,
                 raw_artifact_hash,table_asset_hash,coverage_state_hash,artifact_paths_json,created_by,created_at,updated_at)
               VALUES(%s,%s,%s,%s,%s,'mineru_table_first','mineru','sha256:plan','success',%s,NULL,%s,%s,'{}','phase-b-admin',%s,%s)""",
            (
                self.parse_run_id,
                self.run_id,
                self.document["document_id"],
                self.file_id,
                f"sha256:{self.token}",
                f"sha256:ir-{self.token}",
                f"sha256:tables-{self.token}",
                self.coverage["coverage_state_hash"],
                self.now,
                self.now,
            ),
        )
        self._persist_coverage(self.coverage)
        execute(
            self.conn,
            """INSERT INTO document_tables(document_table_id,parse_run_id,table_id,page_no,page_numbers_json,
                 order_index,bbox_json,caption_json,footnote_json,header_rows_json,structure_status,parser_backend,
                 table_asset_hash,raw_artifact_hash,source_block_ids_json)
               VALUES(%s,%s,%s,3,'[3]',1,NULL,%s,'[]',%s,'structured','mineru',%s,NULL,'[]')""",
            (
                f"document-table-{self.token}",
                self.parse_run_id,
                self.table_id,
                dumps_json(["Pregnancy antiseizure medicine principles"]),
                dumps_json([["Population", "Recommendation"]]),
                f"sha256:table-{self.token}",
            ),
        )
        execute(
            self.conn,
            """INSERT INTO knowledge_item_collections(collection_id,collection_name,domain,knowledge_scope,status,
                 content_hash,stale,owner_user_id,created_at,updated_at)
               VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'phase-b-admin',%s,%s)""",
            (self.collection_id, self.collection_id, f"hash-{self.token}", self.now, self.now),
        )
        self.source_ref = self._insert_consumable_item()

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn_ctx.__exit__(None, None, None)

    def _persist_coverage(self, coverage: dict) -> None:
        execute(
            self.conn,
            "DELETE FROM document_coverage_units WHERE parse_run_id=%s",
            (self.parse_run_id,),
        )
        for unit in coverage.get("units") or []:
            execute(
                self.conn,
                """INSERT INTO document_coverage_units(coverage_unit_id,parse_run_id,unit_type,source_ref_json,
                     coverage_status,reason,reviewed_by,reviewed_at,candidate_item_ids_json,spot_check_decision_json,
                     value_tier_override,state_hash,created_at,updated_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    unit["coverage_unit_id"],
                    self.parse_run_id,
                    unit["unit_type"],
                    dumps_json(unit["source_ref"]),
                    unit["coverage_status"],
                    unit.get("reason") or None,
                    unit.get("reviewed_by"),
                    unit.get("reviewed_at"),
                    dumps_json(unit.get("candidate_item_ids_json") or []),
                    dumps_json(unit["spot_check_decision"]) if unit.get("spot_check_decision") else None,
                    unit.get("value_tier_override"),
                    canonical_hash({field: unit.get(field) for field in MUTABLE_COVERAGE_FIELDS}),
                    self.now,
                    self.now,
                ),
            )
        execute(
            self.conn,
            "UPDATE document_parse_runs SET coverage_state_hash=%s WHERE parse_run_id=%s",
            (coverage["coverage_state_hash"], self.parse_run_id),
        )
        self.coverage = coverage

    def _insert_consumable_item(
        self,
        *,
        collection_id: str | None = None,
        source_manifest_id: str | None = None,
        item_id: str | None = None,
        workbench_item_id: str | None = None,
        suffix: str | None = None,
        drug_ids: list[str] | None = None,
        population_ids: list[str] | None = None,
        table_ref: bool = True,
    ) -> dict:
        collection_id = collection_id or self.collection_id
        source_manifest_id = source_manifest_id or self.manifest_id
        item_id = item_id or self.db_item_id
        workbench_item_id = workbench_item_id or self.workbench_item_id
        suffix = suffix or self.token
        quote = "Use the lowest effective antiseizure medicine dose during pregnancy."
        source_ref = {
            "doc_id": f"document:{self.file_id}",
            "doc_title": "Phase B table guideline",
            "source_chunk_id": f"table-row-source-{suffix}",
            "page_no": 3,
            "paragraph_id": f"table-row-{suffix}",
            "section": "Pregnancy",
            "quote_text": quote,
            "quote_hash": quote_hash(quote),
            "owner_type": "recommendation",
            "owner_id": item_id,
            "source_type": "document_table_row",
            "parse_run_id": self.parse_run_id,
            "table_id": self.table_id,
            "row_id": "row-1",
            "row_index": 1,
            "cell_ids": ["cell-1", "cell-2"],
        }
        if not table_ref:
            source_ref = {
                key: value
                for key, value in source_ref.items()
                if key not in {"parse_run_id", "table_id", "row_id", "row_index", "cell_ids"}
            }
            source_ref.update(
                {
                    "source_type": "document_paragraph",
                    "source_chunk_id": f"paragraph-source-{suffix}",
                    "paragraph_id": f"paragraph-{suffix}",
                }
            )
        capsule_id = f"phase-b-capsule-{suffix}"
        execute(
            self.conn,
            """INSERT INTO evidence_capsules(capsule_id,collection_id,source_doc_id,source_doc_type,source_title,
                 page_no,section,source_chunk_id,quote_text,quote_hash,owner_type,owner_id,paragraph_id,source_type,
                 extraction_status,review_status,created_at,updated_at)
               VALUES(%s,%s,%s,'guideline','Phase B table guideline',3,'Pregnancy',%s,%s,%s,'recommendation',%s,%s,
                 %s,'ok','approved',%s,%s)""",
            (
                capsule_id,
                collection_id,
                source_ref["doc_id"],
                source_ref["source_chunk_id"],
                quote,
                source_ref["quote_hash"],
                item_id,
                source_ref["paragraph_id"],
                source_ref["source_type"],
                self.now,
                self.now,
            ),
        )
        item = {
            "item_id": item_id,
            "item_type": "recommendation",
            "subject_json": dumps_json(
                {
                    "drug_ids": drug_ids or ["asm"],
                    "population_ids": population_ids or ["pregnancy"],
                }
            ),
            "claim_text": "Use the lowest effective dose in pregnancy.",
            "normalized_payload_json": dumps_json({"_workbench": {"workbench_item_id": workbench_item_id}}),
            "applicability_json": dumps_json({}),
            "condition_expression_json": dumps_json({}),
            "required_facts_json": dumps_json([]),
            "source_refs_json": dumps_json([source_ref]),
            "source_refs_hash": canonical_hash([source_ref]),
            "evidence_grade": "test",
            "alert_level": "info",
        }
        item["item_hash"] = compute_item_hash(item)
        execute(
            self.conn,
            """INSERT INTO knowledge_items(item_id,collection_id,source_doc_id,source_authority,source_manifest_id,
                 stable_item_key,item_type,subject_json,claim_text,normalized_payload_json,applicability_json,
                 condition_expression_json,required_facts_json,evidence_grade,alert_level,source_refs_json,
                 source_refs_hash,item_hash,evidence_capsule_ids_json,max_execution_class,usage_tags_json,
                 runtime_projection_json,review_status,normalization_status,stale,created_at,updated_at)
               VALUES(%s,%s,%s,'phase-b-test',%s,%s,'recommendation',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                 'support_only',%s,%s,'approved','complete',false,%s,%s)""",
            (
                item_id,
                collection_id,
                source_ref["doc_id"],
                source_manifest_id,
                f"stable-{suffix}",
                item["subject_json"],
                item["claim_text"],
                item["normalized_payload_json"],
                item["applicability_json"],
                item["condition_expression_json"],
                item["required_facts_json"],
                item["evidence_grade"],
                item["alert_level"],
                item["source_refs_json"],
                item["source_refs_hash"],
                item["item_hash"],
                dumps_json([capsule_id]),
                dumps_json(["source_rag"]),
                dumps_json({}),
                self.now,
                self.now,
            ),
        )
        return source_ref

    def _seed_current_version(self, *, item_count: int, broad_subject: bool = True) -> dict:
        suffix = f"old-{self.token}"
        collection_id = f"phase-b-old-collection-{self.token}"
        manifest_id = f"phase-b-old-manifest-{self.token}"
        execute(
            self.conn,
            """INSERT INTO knowledge_item_collections(collection_id,collection_name,domain,knowledge_scope,status,
                 content_hash,stale,owner_user_id,created_at,updated_at)
               VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'phase-b-admin',%s,%s)""",
            (collection_id, collection_id, f"old-hash-{self.token}", self.now, self.now),
        )
        for index in range(item_count):
            self._insert_consumable_item(
                collection_id=collection_id,
                source_manifest_id=manifest_id,
                item_id=f"phase-b-old-item-{index}-{self.token}",
                workbench_item_id=f"phase-b-old-workbench-{index}-{self.token}",
                suffix=f"{suffix}-{index}",
                drug_ids=["asm", "broad-drug"] if broad_subject and index == 0 else ["asm"],
                population_ids=["pregnancy", "broad-population"] if broad_subject and index == 0 else ["pregnancy"],
                table_ref=False,
            )
        version = register_version(
            self.conn,
            document_id=self.document["document_id"],
            run_id=f"phase-b-old-run-{self.token}",
            collection_id=collection_id,
            source_manifest_id=manifest_id,
            source_file_sha256=f"sha256:old-{self.token}",
            coverage_complete=True,
            created_by="phase-b-admin",
        )
        version = mark_in_review(
            self.conn,
            self.document["document_id"],
            version["version_id"],
            actor="phase-b-admin",
        )
        stage_version_projection(self.conn, document=self.document, version=version, searchable=False)
        return activate_version(
            self.conn,
            self.document["document_id"],
            version["version_id"],
            actor="phase-b-admin",
            reason="Phase B old current fixture",
        )

    def _publish(self, *, allow_coverage_regression: bool = False) -> dict:
        manifest = {
            "artifact_mode": "scope_driven_v1",
            "source_id": f"document:{self.file_id}",
            "source_file_id": self.file_id,
            "source_file_sha256": f"sha256:{self.token}",
            "source_title": "Phase B table guideline",
            "document_governance": {"document_id": self.document["document_id"]},
            "parse_run_id": self.parse_run_id,
            "parse_strategy": "mineru_table_first",
            "model_id": "test-model",
        }
        progress = {
            "complete": True,
            "accepted_count": 1,
            "decisions": [{"item_id": self.workbench_item_id, "action": "accept"}],
        }
        pack = {
            "collection": {"source_manifest_id": self.manifest_id},
            "items": [{"item_id": self.db_item_id, "drift_guard": {"item_hash": "x", "source_refs_hash": "y"}}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / self.run_id
            run_dir.mkdir()
            with patch.object(publish, "load_manifest", return_value=manifest), patch.object(
                publish, "_coverage_inputs", return_value=({"scope_hash": "scope-phase-b"}, {"review_ready": True})
            ), patch.object(publish, "human_decision_progress", return_value=progress), patch.object(
                publish, "validate_scope_run", return_value={"go_qualified": True}
            ), patch.object(publish, "reviewed_decisions_hash", return_value="sha256:decisions"), patch.object(
                publish,
                "import_workbench_run_to_knowledge_staging",
                return_value={"collection_id": self.collection_id, "source_manifest_id": self.manifest_id},
            ), patch.object(publish, "export_knowledge_item_reviewer_pack", return_value=pack), patch.object(
                publish,
                "apply_knowledge_item_review_decisions",
                return_value={"blocked_count": 0, "applied_count": 1},
            ):
                return publish.publish_reviewed_distillation_version(
                    self.conn,
                    document_id=self.document["document_id"],
                    run_dir=run_dir,
                    actor_user_id="phase-b-admin",
                    expected_parse_run_id=self.parse_run_id,
                    expected_coverage_state_hash=self.coverage["coverage_state_hash"],
                    expected_table_asset_hash=f"sha256:tables-{self.token}",
                    allow_coverage_regression=allow_coverage_regression,
                )

    def test_publish_binds_hashes_projects_tables_and_exposes_exact_system_context(self) -> None:
        result = self._publish()
        version = fetch_one(self.conn, "SELECT * FROM distilled_document_versions WHERE version_id=%s", (result["version_id"],))
        self.assertEqual(self.parse_run_id, version["parse_run_id"])
        self.assertEqual(result["coverage_hash"], version["coverage_hash"])
        self.assertEqual(f"sha256:tables-{self.token}", version["table_asset_hash"])
        document = fetch_one(self.conn, "SELECT * FROM kb_documents WHERE doc_id=%s", (result["projected_kb_doc_id"],))
        self.assertEqual("system", document["kb_tier"])
        self.assertEqual("system", document["visibility_scope"])
        self.assertEqual("system", document["owner_user_id"])
        self.assertTrue(document["is_searchable"])
        self.assertEqual(2, result["chunk_count"])
        self.assertEqual(2, result["asset_count"])
        row_chunk_id = projected_chunk_id(result["version_id"], self.db_item_id, self.source_ref)
        asset = fetch_one(
            self.conn,
            "SELECT * FROM document_projection_assets WHERE projection_asset_id=%s",
            (projection_asset_id(row_chunk_id),),
        )
        self.assertEqual(self.table_id, asset["table_id"])
        metadata = json.loads(asset["metadata_json"])
        self.assertEqual(row_chunk_id, metadata["kb_chunk_id"])
        self.assertEqual(self.table_id, metadata["source_refs"][0]["table_id"])
        hits = enrich_kb_search_hits(
            self.conn,
            [{"chunk_id": row_chunk_id, "doc_id": result["projected_kb_doc_id"], "text": "table evidence"}],
            version_by_doc={result["projected_kb_doc_id"]: version},
            distilled_doc_ids={result["projected_kb_doc_id"]},
        )
        self.assertEqual(projection_asset_id(row_chunk_id), hits[0]["ref_id"])
        self.assertEqual("table", hits[0]["source_type"])
        self.assertEqual(result["version_id"], hits[0]["version_id"])
        context = resolve_chat_context(self.conn, self.document["document_id"])
        self.assertEqual(result["projected_kb_doc_id"], context["kb_doc_id"])
        self.assertIn(result["projected_kb_doc_id"], resolve_readable_doc_ids(self.conn, user_id="ordinary-member", is_admin=False))
        repeated = self._publish()
        self.assertTrue(repeated["already_applied"])
        self.assertEqual(result["projected_kb_doc_id"], repeated["projected_kb_doc_id"])
        self.assertEqual(result["chunk_count"], len(repeated["_semantic_payload"]))

    def test_all_non_publishable_source_coverage_states_block_before_projection(self) -> None:
        for coverage_status in ("pending", "needs_human_review", "parse_failed"):
            with self.subTest(coverage_status=coverage_status):
                unit = dict(self.coverage["units"][0])
                unit.update(
                    {
                        "coverage_status": coverage_status,
                        "reason": "",
                        "candidate_item_ids_json": [],
                    }
                )
                blocked = finalize_coverage_ledger(
                    {
                        "schema_version": self.coverage["schema_version"],
                        "parse_run_id": self.parse_run_id,
                        "units": [
                            unit,
                            *[
                                dict(value)
                                for value in self.coverage["units"][1:]
                            ],
                        ],
                    }
                )
                self._persist_coverage(blocked)
                with self.assertRaisesRegex(ValueError, "distilled_publish_coverage_blocked"):
                    self._publish()

        empty = finalize_coverage_ledger(
            {
                "schema_version": self.coverage["schema_version"],
                "parse_run_id": self.parse_run_id,
                "units": [],
            }
        )
        execute(
            self.conn,
            "DELETE FROM document_coverage_units WHERE parse_run_id=%s",
            (self.parse_run_id,),
        )
        execute(
            self.conn,
            "UPDATE document_parse_runs SET coverage_state_hash=%s WHERE parse_run_id=%s",
            (empty["coverage_state_hash"], self.parse_run_id),
        )
        self.coverage = empty
        with self.assertRaisesRegex(ValueError, "distilled_publish_coverage_empty"):
            self._publish()
        self.assertIsNone(fetch_one(self.conn, "SELECT version_id FROM distilled_document_versions WHERE run_id=%s", (self.run_id,)))

    def test_coverage_candidate_mapping_drift_blocks_before_version(self) -> None:
        drifted = finalize_coverage_ledger(
            {
                "schema_version": self.coverage["schema_version"],
                "parse_run_id": self.parse_run_id,
                "units": [
                    {
                        **dict(value),
                        "candidate_item_ids_json": [f"missing-workbench-{self.token}"],
                    }
                    for value in self.coverage["units"]
                ],
            }
        )
        self._persist_coverage(drifted)
        with self.assertRaisesRegex(ValueError, "distilled_publish_coverage_item_drift"):
            self._publish()
        self.assertIsNone(fetch_one(self.conn, "SELECT version_id FROM distilled_document_versions WHERE run_id=%s", (self.run_id,)))

    def test_rejected_coverage_candidates_do_not_block_accepted_subset(self) -> None:
        rejected_id = f"rejected-workbench-{self.token}"
        reviewed = finalize_coverage_ledger(
            {
                "schema_version": self.coverage["schema_version"],
                "parse_run_id": self.parse_run_id,
                "units": [
                    {
                        **dict(value),
                        "candidate_item_ids_json": [
                            self.workbench_item_id,
                            rejected_id,
                        ],
                    }
                    for value in self.coverage["units"]
                ],
            }
        )
        self._persist_coverage(reviewed)
        result = self._publish()
        self.assertEqual(1, result["accepted_count"])
        approved = fetch_one(
            self.conn,
            """SELECT normalized_payload_json
               FROM knowledge_items
               WHERE collection_id=%s AND review_status='approved' AND stale IS FALSE""",
            (result["collection_id"],),
        )
        self.assertEqual(
            self.workbench_item_id,
            json.loads(approved["normalized_payload_json"])["_workbench"]["workbench_item_id"],
        )

    def test_regression_gate_uses_only_the_four_planned_dimensions(self) -> None:
        diff = publish._coverage_regression(  # noqa: SLF001 - Phase B contract
            {"approved_item_count": 8, "drug_ids": ["a", "b"], "population_ids": ["adult"], "structured_table_count": 3},
            {"approved_item_count": 3, "drug_ids": ["a"], "population_ids": ["adult"], "structured_table_count": 2},
        )
        self.assertTrue(diff["regression"])
        self.assertEqual(
            {"approved_item_count_decreased", "drug_ids_removed", "structured_table_count_decreased"},
            set(diff["reasons"]),
        )

    def test_broad_to_narrow_is_blocked_until_explicit_override(self) -> None:
        old = self._seed_current_version(item_count=2)
        old_doc_id = projected_kb_doc_id(old["version_id"])
        with self.assertRaisesRegex(ValueError, "distilled_publish_coverage_regression"):
            self._publish()
        current = fetch_one(
            self.conn,
            "SELECT version_id FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
            (self.document["document_id"],),
        )
        self.assertEqual(old["version_id"], current["version_id"])
        self.assertTrue(fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (old_doc_id,))["is_searchable"])

        published = self._publish(allow_coverage_regression=True)
        self.assertTrue(published["coverage_regression"]["regression"])
        self.assertFalse(fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (old_doc_id,))["is_searchable"])
        self.assertTrue(
            fetch_one(
                self.conn,
                "SELECT is_searchable FROM kb_documents WHERE doc_id=%s",
                (published["projected_kb_doc_id"],),
            )["is_searchable"]
        )

    def test_projection_stage_failure_rolls_back_without_disabling_old_current(self) -> None:
        old = self._seed_current_version(item_count=1, broad_subject=False)
        old_doc_id = projected_kb_doc_id(old["version_id"])
        execute(self.conn, "SAVEPOINT phase_b_publish_failure")
        try:
            with patch.object(publish, "stage_version_projection", side_effect=RuntimeError("projection failed")):
                with self.assertRaisesRegex(RuntimeError, "projection failed"):
                    self._publish()
            execute(self.conn, "ROLLBACK TO SAVEPOINT phase_b_publish_failure")
        finally:
            execute(self.conn, "RELEASE SAVEPOINT phase_b_publish_failure")
        current = fetch_one(
            self.conn,
            "SELECT version_id FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
            (self.document["document_id"],),
        )
        self.assertEqual(old["version_id"], current["version_id"])
        self.assertTrue(fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (old_doc_id,))["is_searchable"])
        self.assertIsNone(fetch_one(self.conn, "SELECT version_id FROM distilled_document_versions WHERE run_id=%s", (self.run_id,)))


if __name__ == "__main__":
    unittest.main()
