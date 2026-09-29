from __future__ import annotations

import copy
import unittest

from app.core.database_pg import metadata
from app.services.document_rag_reset_service import (
    SAGA_STEPS,
    DocumentRagResetError,
    build_audit_evidence_escrow,
    build_preserved_cohort_receipt,
    build_reset_manifest,
    build_reset_manifest_from_repositories,
    build_restore_receipt,
    build_snapshot_receipt,
    build_write_quiesce_probe,
    build_write_quiesce_receipt,
    canonical_hash,
    compare_preserved_cohort_receipts,
    expected_execution_token,
    run_reset_saga,
    text_hash,
    validate_audit_evidence_escrow,
    validate_reset_manifest,
    validate_restore_receipt,
    validate_snapshot_receipt,
    validate_write_quiesce_receipt,
)


def _inventory() -> dict:
    return {
        "documents": [{"doc_id": "doc-1", "hash": "h-doc"}],
        "files": [{"file_id": "file-1", "file_sha256": "h-file"}],
        "parse_runs": [{"parse_run_id": "run-1", "document_ir_hash": "h-ir"}],
        "repairs": [{"repair_id": "repair-1", "repair_hash": "h-repair"}],
        "annotations": [{"annotation_id": "ann-1", "annotation_hash": "h-ann"}],
        "projections": [{"projection_id": "proj-1", "projection_hash": "h-proj"}],
        "local_chunks": [{"kb_chunk_id": "chunk-1", "text_hash": "h-text", "source_scope": "kb"}],
        "pg_chunks": [{"chunk_id": "chunk-1", "text_hash": "h-text", "source_scope": "kb"}],
        "qdrant_points": [{"point_id": "point-1", "hash": "h-point", "source_scope": "kb"}],
        "graph_entities": [{"entity_id": "entity-1", "hash": "h-entity"}],
        "graph_edges": [{"edge_id": "edge-1", "hash": "h-edge"}],
        "ir_rows": [{"document_block_id": "block-1", "hash": "h-block"}],
        "coverage_rows": [{"coverage_unit_id": "coverage-1", "hash": "h-coverage"}],
        "artifacts": [{"artifact_path": "/disposable/doc-1/ir.json", "hash": "h-artifact"}],
    }


def _preserved() -> dict:
    return {
        "cases": [{"case_id": "case-1", "hash": "h-case"}],
        "reviews": [{"run_id": "review-1", "hash": "h-review"}],
        "seed": [{"doc_id": "seed-1", "hash": "h-seed"}],
        "approved": [{"doc_id": "approved-1", "hash": "h-approved"}],
        "users": [{"user_id": "user-1", "hash": "h-user"}],
        "skills": [{"skill_id": "skill-1", "hash": "h-skill"}],
    }


def _catalog_fks() -> list[dict]:
    roots = {
        "documents",
        "kb_documents",
        "files",
        "document_parse_runs",
        "kb_chunks",
    }
    return [
        {
            "source_table": table.name,
            "source_column": fk.parent.name,
            "target_table": fk.column.table.name,
            "target_column": fk.column.name,
        }
        for table in metadata.tables.values()
        for fk in table.foreign_keys
        if fk.column.table.name in roots
    ]


def _manifest(**overrides) -> dict:
    values = {
        "reset_operation_id": "reset-1",
        "inventory": _inventory(),
        "catalog_fks": _catalog_fks(),
        "semantic_references": [
            {"registry_key": "skill_versions.source_documents", "object_id": "sv-1"}
        ],
        "dependency_records": {
            "skill_versions.source_documents": [{"skill_version_id": "sv-1"}],
            "evidence_capsules.source_refs": [{"capsule_id": "cap-1"}],
        },
        "preserved_inventory": _preserved(),
        "catalog_scan_complete": True,
        "semantic_scan_complete": True,
        "generated_at": "2026-08-16T00:00:00Z",
    }
    values.update(overrides)
    return build_reset_manifest(**values)


def _quiesce_state() -> dict:
    return {
        "maintenance_mode": True,
        "active_backend_writer_ids": [],
        "active_frontend_writer_ids": [],
        "active_worker_ids": [],
        "active_scheduler_ids": [],
        "pg_writer_transactions": [],
        "redis_queues": {"arq:queue": {"depth": 0, "consumed": 12}},
        "pg_business_revisions": {"cases": {"count": 5, "revision": 11}},
        "qdrant_point_ids": {"case": ["case-point-1"], "kb": ["point-1"]},
    }


def _quiesce_receipt() -> dict:
    return build_write_quiesce_receipt(
        build_write_quiesce_probe(observed_at="t1", state=_quiesce_state()),
        build_write_quiesce_probe(observed_at="t2", state=_quiesce_state()),
    )


def _snapshot(*, valid: bool = True) -> dict:
    return build_snapshot_receipt(
        reset_operation_id="reset-1",
        assets={
            "postgresql": {"id": "pg-snapshot", "hash": "h-pg"},
            "qdrant": {"id": "qdrant-snapshot", "hash": "h-qdrant"},
            "artifacts": {"id": "artifact-snapshot", "hash": "h-artifacts"},
            "code_config": {"id": "code-snapshot", "hash": "h-code"},
        },
        restore_drill_validated=valid,
        validated_at="2026-08-16T00:01:00Z",
    )


def _restore(snapshot: dict | None = None) -> dict:
    value = snapshot or _snapshot()
    return build_restore_receipt(
        value,
        restored_assets=copy.deepcopy(value["assets"]),
        restored_at="2026-08-16T00:02:00Z",
    )


def _receipt_repository(saved: list[dict] | None = None):
    def persist(receipt: dict) -> dict:
        if saved is not None:
            saved.append(copy.deepcopy(receipt))
        return {
            "stored": True,
            "immutable": True,
            "receipt_hash": receipt["receipt_hash"],
        }

    return persist


class DocumentRagResetManifestTests(unittest.TestCase):
    def test_encounter_references_are_preserved_and_shared_sources_are_registered(self) -> None:
        from app.services.document_rag_reset_service import dependency_registry

        entries = {entry["key"]: entry for entry in dependency_registry()["entries"]}
        for key in ("files.encounter_versions", "documents.encounter_versions",
                    "document_parse_runs.patient_records", "patient_record_content.page_run",
                    "patient_record_content.page_number", "artifact_paths.patient_record_pages",
                    "patient_record_structures.version", "artifact_paths.patient_record_structures"):
            self.assertEqual(entries[key]["action"], "preserve")
        for table in ("document_parse_runs", "document_ingest_requests",
                      "document_structure_annotations", "document_structure_repairs"):
            # Keep existing keys for stored registry references, update FK targets.
            self.assertEqual(entries[f"kb_documents.{table}"]["target_table"], "documents")
        self.assertTrue(_manifest()["ready"])

    def test_m4_and_merge_protection_registry_and_contamination(self):
        from app.services.document_rag_reset_service import dependency_registry
        entries = {r['key']: r for r in dependency_registry()['entries']}
        for key in ('patient_record_facts.version', 'patient_record_facts.structure',
                    'patient_record_facts.generations', 'patient_record_facts.sources',
                    'patient_record_facts.coverage', 'artifact_paths.patient_record_fact_calls',
                    'patient_record_merges.encounters'):
            self.assertEqual(entries[key]['action'], 'preserve')
        for category, record in (
            ('documents', {'doc_id': 'prp', 'owner_kind': 'encounter'}),
            ('files', {'file_id': 'prp', 'source_channel': 'patient_record_upload', 'status': 'voided'}),
            ('parse_runs', {'parse_run_id': 'prp', 'source_scope': 'encounter'}),
            ('artifacts', {'artifact_path': '/patient/calls.jsonl', 'owner_kind': 'encounter'}),
        ):
            inventory = _inventory()
            inventory[category].append(record)
            manifest = _manifest(inventory=inventory)
            self.assertFalse(manifest['ready'], category)
            self.assertTrue(manifest['patient_record_contamination'])

    def test_patient_reference_overlap_blocks_untagged_reset_inventory(self):
        # Inventory adapters commonly return IDs/hashes without owner_kind.
        for key, records in (
            ('files.encounter_versions', [{'file_id':'file-1','status':'voided'}]),
            ('documents.encounter_versions', [{'document_id':'doc-1'}]),
            ('document_parse_runs.patient_records', [{'parse_run_id':'run-1'}]),
            ('artifact_paths.patient_record_fact_calls', [{'path':'/disposable/doc-1/ir.json'}]),
            ('artifact_paths.patient_record_pages', [{'previous_artifact':{'path':'/disposable/doc-1/ir.json'}}]),
        ):
            manifest = _manifest(dependency_records={key:records})
            self.assertFalse(manifest['ready'],key)
            self.assertTrue(manifest['patient_record_contamination'])

    def test_manifest_covers_current_schema_and_exact_inventory(self) -> None:
        manifest = _manifest()
        self.assertTrue(manifest["ready"])
        self.assertEqual(manifest["unclassified_dependency_count"], 0)
        self.assertEqual(manifest["objects"]["documents"]["ids"], ["doc-1"])
        self.assertEqual(manifest["objects"]["pg_chunks"]["count"], 1)
        self.assertEqual(manifest["objects"]["qdrant_points"]["ids"], ["point-1"])
        self.assertEqual(manifest["objects"]["artifacts"]["item_hashes"]["/disposable/doc-1/ir.json"], "h-artifact")
        self.assertEqual(validate_reset_manifest(manifest), manifest)
        self.assertEqual(manifest["preserved_cohort_receipt"]["cohorts"]["cases"]["count"], 1)

        collected = build_reset_manifest_from_repositories(
            reset_operation_id="reset-1",
            inventory_loader=_inventory,
            catalog_fk_loader=_catalog_fks,
            semantic_reference_loader=lambda: [
                {"registry_key": "skill_versions.source_documents", "object_id": "sv-1"}
            ],
            dependency_record_loader=lambda: {},
            preserved_inventory_loader=_preserved,
            generated_at="2026-08-16T00:00:00Z",
        )
        self.assertTrue(collected["ready"])

    def test_unclassified_fk_or_semantic_reference_blocks_readiness(self) -> None:
        extra_fk = {
            "source_table": "new_table",
            "source_column": "doc_id",
            "target_table": "kb_documents",
            "target_column": "doc_id",
        }
        manifest = _manifest(
            catalog_fks=[*_catalog_fks(), extra_fk],
            semantic_references=[{"registry_key": "unknown.semantic", "object_id": "x"}],
        )
        self.assertFalse(manifest["ready"])
        self.assertEqual(manifest["unclassified_dependency_count"], 2)
        self.assertTrue(any(item["kind"] == "unregistered_postgres_fk" for item in manifest["unclassified_dependencies"]))
        self.assertTrue(any(item["kind"] == "unregistered_semantic_reference" for item in manifest["unclassified_dependencies"]))

    def test_case_cohort_contamination_and_manifest_tamper_fail_closed(self) -> None:
        inventory = _inventory()
        inventory["qdrant_points"].append(
            {"point_id": "case-point", "hash": "h-case-point", "source_scope": "case"}
        )
        manifest = _manifest(inventory=inventory)
        self.assertFalse(manifest["ready"])
        self.assertEqual(manifest["case_cohort_contamination"][0]["id"], "case-point")

        tampered = copy.deepcopy(_manifest())
        tampered["objects"]["documents"]["ids"] = []
        with self.assertRaisesRegex(DocumentRagResetError, "manifest_hash_mismatch"):
            validate_reset_manifest(tampered)

    def test_preserved_before_after_receipts_require_exact_counts_ids_and_hashes(self) -> None:
        before = build_preserved_cohort_receipt(_preserved())
        after = build_preserved_cohort_receipt(copy.deepcopy(_preserved()))
        self.assertTrue(compare_preserved_cohort_receipts(before, after)["stable"])
        changed = _preserved()
        changed["reviews"][0]["hash"] = "changed"
        comparison = compare_preserved_cohort_receipts(
            before, build_preserved_cohort_receipt(changed)
        )
        self.assertFalse(comparison["stable"])
        self.assertEqual(comparison["mismatched_cohorts"], ["reviews"])


class DocumentRagAuditEscrowTests(unittest.TestCase):
    def test_escrow_is_exact_immutable_and_nonretrievable(self) -> None:
        bundle = build_audit_evidence_escrow(
            [{
                "source_document_id": "doc-1",
                "parse_run_id": "run-1",
                "projection_id": "proj-1",
                "chunk_id": "chunk-1",
                "source_unit_id": "unit-1",
                "evidence_text": "原始证据。",
                "evidence_text_hash": text_hash("原始证据。"),
                "locator": "page:2:block:3",
                "page_no": 2,
                "bbox": [1, 2, 3, 4],
                "referencing_object_type": "finding",
                "referencing_object_id": "finding-1",
            }],
            reset_operation_id="reset-1",
            created_at="2026-08-16T00:00:00Z",
        )
        validated = validate_audit_evidence_escrow(bundle)
        snapshot = validated["snapshots"][0]
        self.assertFalse(snapshot["searchable"])
        self.assertFalse(snapshot["indexable"])
        self.assertEqual(snapshot["storage_purpose"], "audit_only")

        tampered = copy.deepcopy(bundle)
        tampered["snapshots"][0]["evidence_text"] = "changed"
        with self.assertRaisesRegex(DocumentRagResetError, "bundle_hash_mismatch"):
            validate_audit_evidence_escrow(tampered)

        retrievable = copy.deepcopy(bundle)
        retrievable["snapshots"][0]["searchable"] = True
        snapshot = retrievable["snapshots"][0]
        snapshot["snapshot_hash"] = canonical_hash(
            {key: item for key, item in snapshot.items() if key != "snapshot_hash"}
        )
        retrievable["bundle_hash"] = canonical_hash(
            {key: item for key, item in retrievable.items() if key != "bundle_hash"}
        )
        with self.assertRaisesRegex(DocumentRagResetError, "must_be_nonretrievable"):
            validate_audit_evidence_escrow(retrievable)


class DocumentRagResetGateAndSagaTests(unittest.TestCase):
    def test_two_probe_quiesce_detects_writer_and_state_drift(self) -> None:
        receipt = _quiesce_receipt()
        self.assertTrue(validate_write_quiesce_receipt(receipt)["stable"])

        drift = _quiesce_state()
        drift["active_worker_ids"] = ["worker-1"]
        drift["redis_queues"]["arq:queue"]["consumed"] = 13
        drift["qdrant_point_ids"]["kb"] = []
        blocked = build_write_quiesce_receipt(
            build_write_quiesce_probe(observed_at="t1", state=_quiesce_state()),
            build_write_quiesce_probe(observed_at="t2", state=drift),
        )
        self.assertFalse(blocked["stable"])
        self.assertIn("second:active_worker_ids_not_empty", blocked["violations"])
        self.assertIn("write_quiesce_drift:redis_queues", blocked["violations"])
        self.assertIn("write_quiesce_drift:qdrant_point_ids", blocked["violations"])
        with self.assertRaisesRegex(DocumentRagResetError, "not_stable"):
            validate_write_quiesce_receipt(blocked)

    def test_snapshot_restore_and_execution_gates_fail_closed(self) -> None:
        snapshot = _snapshot()
        self.assertTrue(validate_snapshot_receipt(snapshot)["validated"])
        restored = build_restore_receipt(
            snapshot,
            restored_assets=copy.deepcopy(snapshot["assets"]),
            restored_at="2026-08-16T01:00:00Z",
        )
        self.assertTrue(validate_restore_receipt(restored, snapshot_receipt=snapshot)["validated"])
        mismatch = copy.deepcopy(snapshot["assets"])
        mismatch["qdrant"]["hash"] = "changed"
        self.assertFalse(
            build_restore_receipt(snapshot, restored_assets=mismatch, restored_at="t")["validated"]
        )
        with self.assertRaisesRegex(DocumentRagResetError, "not_validated"):
            validate_snapshot_receipt(_snapshot(valid=False))

        manifest = _manifest()
        with self.assertRaisesRegex(DocumentRagResetError, "physical_delete_confirmation"):
            run_reset_saga(
                manifest,
                dry_run=False,
                execution_token=expected_execution_token(manifest),
                snapshot_receipt=snapshot,
                restore_receipt=restored,
                write_quiesce_receipt=_quiesce_receipt(),
                step_executor=lambda _step, _manifest: {"ok": True},
                receipt_repository=_receipt_repository(),
            )
        with self.assertRaisesRegex(DocumentRagResetError, "execution_token_invalid"):
            run_reset_saga(
                manifest,
                dry_run=False,
                physical_delete_confirmed=True,
                execution_token="wrong",
                snapshot_receipt=snapshot,
                restore_receipt=restored,
                write_quiesce_receipt=_quiesce_receipt(),
                step_executor=lambda _step, _manifest: {"ok": True},
                receipt_repository=_receipt_repository(),
            )
        with self.assertRaisesRegex(DocumentRagResetError, "not_validated"):
            run_reset_saga(
                manifest,
                dry_run=False,
                physical_delete_confirmed=True,
                execution_token=expected_execution_token(manifest),
                snapshot_receipt=_snapshot(valid=False),
                restore_receipt=restored,
                write_quiesce_receipt=_quiesce_receipt(),
                step_executor=lambda _step, _manifest: {"ok": True},
                receipt_repository=_receipt_repository(),
            )
        bad_restore_assets = copy.deepcopy(snapshot["assets"])
        bad_restore_assets["artifacts"]["hash"] = "changed"
        bad_restore = build_restore_receipt(
            snapshot,
            restored_assets=bad_restore_assets,
            restored_at="t",
        )
        with self.assertRaisesRegex(DocumentRagResetError, "restore_drill_not_validated"):
            run_reset_saga(
                manifest,
                dry_run=False,
                physical_delete_confirmed=True,
                execution_token=expected_execution_token(manifest),
                snapshot_receipt=snapshot,
                restore_receipt=bad_restore,
                write_quiesce_receipt=_quiesce_receipt(),
                step_executor=lambda _step, _manifest: {"ok": True},
                receipt_repository=_receipt_repository(),
            )
        drift_state = _quiesce_state()
        drift_state["pg_business_revisions"]["cases"]["revision"] = 12
        unstable = build_write_quiesce_receipt(
            build_write_quiesce_probe(observed_at="t1", state=_quiesce_state()),
            build_write_quiesce_probe(observed_at="t2", state=drift_state),
        )
        with self.assertRaisesRegex(DocumentRagResetError, "write_quiesce_not_stable"):
            run_reset_saga(
                manifest,
                dry_run=False,
                physical_delete_confirmed=True,
                execution_token=expected_execution_token(manifest),
                snapshot_receipt=snapshot,
                restore_receipt=restored,
                write_quiesce_receipt=unstable,
                step_executor=lambda _step, _manifest: {"ok": True},
                receipt_repository=_receipt_repository(),
            )
        mutation_calls: list[str] = []
        with self.assertRaisesRegex(DocumentRagResetError, "durable_receipt_repository_required"):
            run_reset_saga(
                manifest,
                dry_run=False,
                physical_delete_confirmed=True,
                execution_token=expected_execution_token(manifest),
                snapshot_receipt=snapshot,
                restore_receipt=restored,
                write_quiesce_receipt=_quiesce_receipt(),
                step_executor=lambda step, _manifest: mutation_calls.append(step) or {"ok": True},
            )
        self.assertEqual(mutation_calls, [])
        with self.assertRaisesRegex(DocumentRagResetError, "durable_receipt_persistence_failed"):
            run_reset_saga(
                manifest,
                dry_run=False,
                physical_delete_confirmed=True,
                execution_token=expected_execution_token(manifest),
                snapshot_receipt=snapshot,
                restore_receipt=restored,
                write_quiesce_receipt=_quiesce_receipt(),
                step_executor=lambda step, _manifest: mutation_calls.append(step) or {"ok": True},
                receipt_repository=lambda receipt: {
                    "stored": True,
                    "immutable": False,
                    "receipt_hash": receipt["receipt_hash"],
                },
            )
        self.assertEqual(mutation_calls, [])

    def test_default_dry_run_never_calls_mutation_callback(self) -> None:
        calls: list[str] = []
        result = run_reset_saga(
            _manifest(),
            step_executor=lambda step, _manifest: calls.append(step) or {"ok": True},
        )
        self.assertEqual(result["status"], "dry_run_ready")
        self.assertEqual(calls, [])

    def test_qdrant_and_artifact_failures_resume_from_idempotent_receipt(self) -> None:
        manifest = _manifest()
        for failing_step in ("qdrant_projection_deleted", "artifacts_deleted"):
            with self.subTest(failing_step=failing_step):
                first_calls: list[str] = []

                def fail_once(step: str, _manifest: dict) -> dict:
                    first_calls.append(step)
                    if step == failing_step:
                        return {"ok": False, "error": f"injected:{step}"}
                    return {"ok": True, "step": step}

                failed = run_reset_saga(
                    manifest,
                    dry_run=False,
                    physical_delete_confirmed=True,
                    execution_token=expected_execution_token(manifest),
                    snapshot_receipt=_snapshot(),
                    restore_receipt=_restore(),
                    write_quiesce_receipt=_quiesce_receipt(),
                    step_executor=fail_once,
                    receipt_repository=_receipt_repository(),
                )
                self.assertEqual(failed["status"], "failed")
                self.assertEqual(failed["failed_step"], failing_step)
                resumed_calls: list[str] = []
                complete = run_reset_saga(
                    manifest,
                    dry_run=False,
                    physical_delete_confirmed=True,
                    execution_token=expected_execution_token(manifest),
                    snapshot_receipt=_snapshot(),
                    restore_receipt=_restore(),
                    write_quiesce_receipt=_quiesce_receipt(),
                    step_executor=lambda step, _manifest: resumed_calls.append(step) or {"ok": True, "step": step},
                    receipt_repository=_receipt_repository(),
                    previous_receipt=failed,
                )
                self.assertEqual(complete["status"], "complete")
                self.assertEqual(complete["completed_steps"], list(SAGA_STEPS))
                self.assertEqual(resumed_calls[0], failing_step)
                self.assertFalse(set(first_calls[:-1]) & set(resumed_calls))


if __name__ == "__main__":
    unittest.main()
