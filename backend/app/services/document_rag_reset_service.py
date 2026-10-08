"""Fail-closed planning contracts for the Document RAG clean reset.

This module contains no database, filesystem, Redis, or Qdrant client.  Live
inventory and mutation are deliberately supplied by repository callbacks so a
dry-run can be reviewed independently.  Live execution additionally requires
an adapter that durably stores every saga checkpoint in immutable storage;
without that precondition no mutation callback is invoked.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Mapping, Sequence


RESET_MANIFEST_VERSION = "document_rag_reset_manifest/v1"
DEPENDENCY_REGISTRY_VERSION = "document_rag_dependency_registry/v1"
ESCROW_SNAPSHOT_VERSION = "audit_evidence_snapshot/v1"
ESCROW_BUNDLE_VERSION = "audit_evidence_snapshot_bundle/v1"
QUIESCE_PROBE_VERSION = "document_rag_write_quiesce_probe/v1"
QUIESCE_RECEIPT_VERSION = "document_rag_write_quiesce_receipt/v1"
SNAPSHOT_RECEIPT_VERSION = "document_rag_reset_snapshot_receipt/v1"
RESTORE_RECEIPT_VERSION = "document_rag_reset_restore_receipt/v1"
SAGA_RECEIPT_VERSION = "document_rag_reset_saga_receipt/v1"


class DocumentRagResetError(ValueError):
    pass


PG_CATALOG_FK_SCAN_SQL = """
SELECT source_table.relname AS source_table,
       source_attribute.attname AS source_column,
       target_table.relname AS target_table,
       target_attribute.attname AS target_column
  FROM pg_catalog.pg_constraint constraint_row
  JOIN pg_catalog.pg_class source_table
    ON source_table.oid = constraint_row.conrelid
  JOIN pg_catalog.pg_class target_table
    ON target_table.oid = constraint_row.confrelid
  JOIN LATERAL unnest(constraint_row.conkey, constraint_row.confkey)
       WITH ORDINALITY AS key_pair(source_attnum, target_attnum, position)
    ON TRUE
  JOIN pg_catalog.pg_attribute source_attribute
    ON source_attribute.attrelid = source_table.oid
   AND source_attribute.attnum = key_pair.source_attnum
  JOIN pg_catalog.pg_attribute target_attribute
    ON target_attribute.attrelid = target_table.oid
   AND target_attribute.attnum = key_pair.target_attnum
 WHERE constraint_row.contype = 'f'
   AND target_table.relname = ANY(%s)
 ORDER BY source_table.relname, key_pair.position
""".strip()


def canonical_hash(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def text_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _spec(
    key: str,
    *,
    storage: str,
    owner: str,
    fields: Sequence[str],
    action: str,
    resolver: str,
    restore_source: str,
    target: tuple[str, str] | None = None,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "key": key,
        "storage": storage,
        "owner": owner,
        "fields": list(fields),
        "action": action,
        "post_reset_resolver": resolver,
        "restore_source": restore_source,
    }
    if target is not None:
        value["target_table"], value["target_column"] = target
    return value


# This registry is intentionally declarative.  It covers both database FKs and
# references hidden in JSON/text/artifacts that pg_catalog cannot discover.
DEPENDENCY_REGISTRY: tuple[dict[str, Any], ...] = (
    # M2-B: patient transcription and its immutable artifacts survive KB resets.
    _spec("document_parse_runs.patient_records", storage="postgres_fk", owner="encounter_versions|document_content_units|document_parse_pages|patient_record_parse_batches|patient_record_structures|encounter_fact_generations|terminology_occurrences", fields=("parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("patient_record_content.page_run", storage="postgres_fk", owner="document_content_units", fields=("parse_run_id",), target=("document_parse_pages", "parse_run_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("patient_record_content.page_number", storage="postgres_fk", owner="document_content_units", fields=("page_no",), target=("document_parse_pages", "page_no"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("patient_record_snapshots.version", storage="postgres_fk", owner="patient_record_snapshot_imports", fields=("version_id",), target=("encounter_versions", "version_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("artifact_paths.patient_record_snapshots", storage="artifact", owner="document_parse_runs", fields=("artifact_paths_json",), action="preserve", resolver="file_or_snapshot", restore_source="artifact_snapshot"),
    _spec("artifact_paths.patient_record_pages", storage="artifact", owner="document_parse_pages", fields=("artifact_path", "raw_response_path", "previous_artifact"), action="preserve", resolver="file_or_snapshot", restore_source="artifact_snapshot"),
    # M3: structure annotations and their frozen read input belong to uploads, never KB.
    _spec("patient_record_structures.version", storage="postgres_fk", owner="patient_record_structures", fields=("version_id",), target=("encounter_versions", "version_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("artifact_paths.patient_record_structures", storage="artifact", owner="patient_record_structures", fields=("artifact_path",), action="preserve", resolver="file_or_snapshot", restore_source="artifact_snapshot"),
    # M4/M5: all generations, including superseded and voided-upload references.
    _spec("patient_record_facts.version", storage="postgres_fk", owner="encounter_fact_generations", fields=("version_id",), target=("encounter_versions", "version_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("patient_record_facts.structure", storage="postgres_fk", owner="encounter_fact_generations", fields=("structure_id",), target=("patient_record_structures", "structure_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("patient_record_facts.generations", storage="postgres_fk", owner="encounter_facts|encounter_fact_work_items", fields=("generation_id",), target=("encounter_fact_generations", "generation_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("patient_record_facts.sources", storage="postgres_semantic", owner="encounter_fact_sources|encounter_facts|terminology_occurrences", fields=("source_id", "unit_id", "page_no", "row_no", "document_id", "payload_json", "source_ref_json", "observations_json"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("patient_record_facts.coverage", storage="postgres_semantic", owner="encounter_fact_generations|document_parse_pages|patient_record_structures", fields=("snapshot_json", "state_json", "coverage_json", "failures_json", "quality_signals_json", "quality_reasons_json", "result_json"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("artifact_paths.patient_record_fact_calls", storage="artifact", owner="encounter_fact_generations", fields=("storage_root/patient_record_facts/{generation_id}/calls.jsonl",), action="preserve", resolver="file_or_snapshot", restore_source="artifact_snapshot"),
    _spec("patient_record_merges.encounters", storage="postgres_fk", owner="encounter_merges", fields=("source_encounter_id", "target_encounter_id"), target=("encounters", "encounter_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    # M1.1: encounter originals are preserved; KB identity cleanup is performed
    # by the database trigger within the existing KB deletion transaction.
    _spec("files.encounter_versions", storage="postgres_fk", owner="encounter_versions", fields=("file_id",), target=("files", "file_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("documents.encounter_versions", storage="postgres_fk", owner="encounter_versions", fields=("document_id",), target=("documents", "document_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("documents.kb_documents", storage="postgres_fk", owner="kb_documents", fields=("doc_id",), target=("documents", "document_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("files.kb_documents", storage="postgres_fk", owner="kb_documents", fields=("source_file_id",), target=("files", "file_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("files.document_parse_runs", storage="postgres_fk", owner="document_parse_runs", fields=("source_file_id",), target=("files", "file_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("files.document_structure_repairs", storage="postgres_fk", owner="document_structure_repairs", fields=("source_file_id",), target=("files", "file_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("files.skill_versions", storage="postgres_fk", owner="skill_versions", fields=("skill_md_file_id",), target=("files", "file_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("files.review_case_files", storage="postgres_fk", owner="review_case_files", fields=("file_id",), target=("files", "file_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("files.source_file", storage="postgres_fk", owner="source_file", fields=("storage_file_id",), target=("files", "file_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    _spec("files.rule_asset_sources", storage="postgres_fk", owner="rule_asset_sources", fields=("source_file_id",), target=("files", "file_id"), action="escrow_then_block_or_rebind", resolver="republished_rule_asset_or_escrow", restore_source="postgres_snapshot"),
    _spec("files.rule_asset_candidate_rows", storage="postgres_fk", owner="rule_asset_candidate_rows", fields=("source_file_id",), target=("files", "file_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("files.library_saved_artifacts", storage="postgres_fk", owner="library_saved_artifacts", fields=("file_id",), target=("files", "file_id"), action="classify_by_source_cohort", resolver="preserved_file_or_delete", restore_source="postgres_snapshot"),
    _spec("files.sandbox_runs", storage="postgres_fk", owner="sandbox_runs", fields=("test_file_id",), target=("files", "file_id"), action="classify_by_source_cohort", resolver="preserved_file_or_delete", restore_source="postgres_snapshot"),
    _spec("files.skill_data_tables", storage="postgres_fk", owner="skill_data_tables", fields=("source_file_id",), target=("files", "file_id"), action="preserve", resolver="file_or_snapshot", restore_source="postgres_snapshot"),
    # Identity events follow their uploaded source; replacement pointers are
    # explicit source references, never patient-record or derived knowledge.
    _spec("kb_documents.identity_events", storage="postgres_fk", owner="kb_document_identity_events", fields=("doc_id",), target=("kb_documents", "doc_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.replacement_pointer", storage="postgres_fk", owner="kb_documents", fields=("replaced_by_doc_id", "replacement_target_doc_id"), target=("kb_documents", "doc_id"), action="clear_pointer_before_delete", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.skill_kb_bindings", storage="postgres_fk", owner="skill_kb_bindings", fields=("doc_id",), target=("kb_documents", "doc_id"), action="delete_binding", resolver="explicit_rebind", restore_source="postgres_snapshot"),
    _spec("kb_documents.rule_collections", storage="postgres_fk", owner="rule_collections", fields=("asset_doc_id",), target=("kb_documents", "doc_id"), action="block_or_rebind", resolver="republished_rule_asset", restore_source="postgres_snapshot"),
    _spec("kb_documents.rule_asset_sources", storage="postgres_fk", owner="rule_asset_sources", fields=("kb_doc_id",), target=("kb_documents", "doc_id"), action="escrow_then_block_or_rebind", resolver="active_evidence_or_escrow", restore_source="postgres_snapshot"),
    _spec("kb_documents.document_ingest_requests", storage="postgres_fk", owner="document_ingest_requests", fields=("source_document_id",), target=("documents", "document_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.document_parse_runs", storage="postgres_fk", owner="document_parse_runs", fields=("source_document_id",), target=("documents", "document_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.distilled_documents", storage="postgres_fk", owner="distilled_documents", fields=("source_document_id",), target=("kb_documents", "doc_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.kb_chunks", storage="postgres_fk", owner="kb_chunks", fields=("doc_id",), target=("kb_documents", "doc_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.document_structure_annotations", storage="postgres_fk", owner="document_structure_annotations", fields=("source_document_id",), target=("documents", "document_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.document_retrieval_projections", storage="postgres_fk", owner="document_retrieval_projections", fields=("source_document_id",), target=("kb_documents", "doc_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_documents.document_structure_repairs", storage="postgres_fk", owner="document_structure_repairs", fields=("source_document_id",), target=("documents", "document_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_structure_annotations.nodes", storage="postgres_fk", owner="document_structure_nodes", fields=("annotation_id",), target=("document_structure_annotations", "annotation_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.annotation", storage="postgres_fk", owner="document_structure_annotations", fields=("parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.distilled_versions", storage="postgres_fk", owner="distilled_document_versions", fields=("parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.projection", storage="postgres_fk", owner="document_retrieval_projections", fields=("parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.ir_rows", storage="postgres_fk", owner="document_blocks|document_tables|document_table_cells|document_figures|document_figure_nodes|document_figure_edges|document_figure_structure_reviews|document_coverage_units", fields=("parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.projection_assets", storage="postgres_fk", owner="document_projection_assets", fields=("parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.ingest_target", storage="postgres_fk", owner="document_ingest_requests", fields=("target_parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.kb_document_pointers", storage="postgres_fk", owner="kb_documents", fields=("active_parse_run_id", "latest_parse_run_id"), target=("document_parse_runs", "parse_run_id"), action="clear_pointer_before_delete", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_parse_runs.structure_repairs", storage="postgres_fk", owner="document_structure_repairs", fields=("base_parse_run_id",), target=("document_parse_runs", "parse_run_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_structure_repairs.ingest_requests", storage="postgres_fk", owner="document_ingest_requests", fields=("structure_repair_id",), target=("document_structure_repairs", "repair_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_structure_repairs.parse_runs", storage="postgres_fk", owner="document_parse_runs", fields=("structure_repair_id",), target=("document_structure_repairs", "repair_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("kb_chunks.projection", storage="postgres_fk", owner="kb_chunks", fields=("projection_id", "structure_annotation_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("skill_versions.source_documents", storage="postgres_semantic", owner="skill_versions", fields=("method_source_doc_id", "source_doc_ids_json", "skill_config_json", "authoring_meta_json", "runtime_bundle_json", "authoring_bundle_json"), action="escrow_then_block_or_rebind", resolver="republished_skill_version_or_escrow", restore_source="postgres_snapshot"),
    _spec("distillation.source_assets", storage="postgres_semantic", owner="distilled_documents|distilled_document_versions|distilled_document_version_events|document_projection_assets", fields=("source_file_id", "source_document_id", "parse_run_id", "source_manifest_id", "artifact_path", "metadata_json"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot+artifact_snapshot"),
    _spec("targeted_derivation.source_refs", storage="postgres_semantic", owner="document_target_results", fields=("source_document_id", "parse_run_id", "document_ir_hash", "result_items_json"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_chat.source_refs", storage="postgres_semantic", owner="chat_sessions|chat_messages|document_chat_message_feedback|document_distillation_remediation_cases", fields=("document_context_json", "tool_args_json", "tool_result_json", "context_json", "source_ref_hashes_json"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("chat_sessions.messages", storage="postgres_fk", owner="chat_messages", fields=("session_id",), target=("chat_sessions", "session_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("document_chat.paired_tool_calls", storage="postgres_derived", owner="chat_messages", fields=("session_id", "tool_call_id"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("evidence_capsules.source_refs", storage="postgres_semantic", owner="evidence_capsules", fields=("source_doc_id", "source_chunk_id", "quote_text", "quote_hash", "paragraph_id"), action="escrow_then_preserve", resolver="active_evidence_or_escrow", restore_source="audit_escrow+postgres_snapshot"),
    _spec("knowledge_items.source_refs", storage="postgres_semantic", owner="knowledge_items", fields=("source_doc_id", "source_refs_json", "evidence_capsule_ids_json", "source_manifest_id"), action="escrow_then_preserve", resolver="active_evidence_or_escrow", restore_source="audit_escrow+postgres_snapshot"),
    _spec("findings.evidence_links", storage="postgres_semantic", owner="findings|evidence_links|artifact_block_evidence|review_document_access_log", fields=("source_id", "source_chunk_id", "source_parse_run_id", "kb_chunk_id", "provenance_json"), action="escrow_then_preserve", resolver="active_evidence_or_escrow", restore_source="audit_escrow+postgres_snapshot"),
    _spec("qc_evidence.source_refs", storage="postgres_semantic", owner="qc_evidence|qc_finding", fields=("source_kind", "source_id", "evidence_payload", "finding_payload"), action="escrow_then_preserve", resolver="active_evidence_or_escrow", restore_source="audit_escrow+postgres_snapshot"),
    _spec("local_projection.chunks", storage="local_projection", owner="kb_chunks", fields=("doc_id", "parse_run_id", "projection_id", "kb_chunk_id"), action="tombstone_then_delete", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("pg_projection.chunks", storage="pg_projection", owner="retrieval_chunks", fields=("doc_id", "run_id", "projection_id", "chunk_id", "source_scope"), action="tombstone_then_delete", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("qdrant_projection.points", storage="qdrant", owner="kb_chunks_collection", fields=("doc_id", "run_id", "projection_id", "chunk_id", "source_scope"), action="delete_exact_ids", resolver="not_applicable", restore_source="qdrant_snapshot"),
    _spec("graph_projection.entities", storage="postgres_semantic", owner="trigraph_entities", fields=("doc_id", "parse_run_id", "projection_id", "source_chunk_ids_json"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("graph_projection.edges", storage="postgres_semantic", owner="trigraph_edges", fields=("doc_id", "parse_run_id", "projection_id", "evidence_chunk_ids_json"), action="delete_with_source", resolver="not_applicable", restore_source="postgres_snapshot"),
    _spec("artifact_paths.document_ir", storage="artifact", owner="document_parse_runs|document_projection_assets|document_structure_annotations|document_retrieval_projections", fields=("artifact_paths_json", "artifact_path"), action="delete_exact_paths", resolver="not_applicable", restore_source="artifact_snapshot"),
)


_INVENTORY_ID_FIELDS: dict[str, tuple[str, ...]] = {
    "documents": ("doc_id", "source_document_id", "id"),
    "files": ("file_id", "id"),
    "parse_runs": ("parse_run_id", "id"),
    "repairs": ("repair_id", "id"),
    "annotations": ("annotation_id", "structure_annotation_id", "id"),
    "projections": ("projection_id", "id"),
    "local_chunks": ("kb_chunk_id", "chunk_id", "id"),
    "pg_chunks": ("chunk_id", "id"),
    "qdrant_points": ("point_id", "chunk_id", "id"),
    "graph_entities": ("entity_id", "id"),
    "graph_edges": ("edge_id", "id"),
    "ir_rows": ("document_block_id", "document_table_id", "document_table_cell_id", "document_figure_id", "document_figure_node_id", "document_figure_edge_id", "review_id", "id"),
    "coverage_rows": ("coverage_unit_id", "id"),
    "artifacts": ("artifact_path", "path", "id"),
}
_PRESERVED_ID_FIELDS: dict[str, tuple[str, ...]] = {
    "cases": ("case_id", "id"),
    "reviews": ("run_id", "review_id", "id"),
    "seed": ("doc_id", "item_id", "id"),
    "approved": ("doc_id", "item_id", "id"),
    "users": ("user_id", "id"),
    "skills": ("skill_id", "skill_version_id", "id"),
}
REQUIRED_INVENTORY_CATEGORIES = tuple(_INVENTORY_ID_FIELDS)
REQUIRED_PRESERVED_CATEGORIES = ("cases", "reviews", "seed", "approved", "users", "skills")
_ROOT_CATALOG_TARGETS = {
    "documents",
    "kb_documents",
    "files",
    "document_parse_runs",
    "document_structure_repairs",
    "kb_chunks",
}


def dependency_registry() -> dict[str, Any]:
    specs = [dict(item) for item in DEPENDENCY_REGISTRY]
    payload = {"contract_version": DEPENDENCY_REGISTRY_VERSION, "entries": specs}
    payload["registry_hash"] = canonical_hash(payload)
    return payload


def _record_id(category: str, record: Mapping[str, Any]) -> str:
    for field in _INVENTORY_ID_FIELDS.get(
        category, _PRESERVED_ID_FIELDS.get(category, ("id",))
    ):
        value = str(record.get(field) or "").strip()
        if value:
            return value
    raise DocumentRagResetError(f"reset_inventory_identity_missing:{category}")


def _summarize_records(category: str, records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in records:
        value = dict(raw)
        identity = _record_id(category, value)
        if identity in seen:
            raise DocumentRagResetError(f"reset_inventory_duplicate_identity:{category}:{identity}")
        seen.add(identity)
        item_hash = str(
            value.get("hash")
            or value.get("content_hash")
            or value.get("text_hash")
            or value.get("file_sha256")
            or value.get("projection_hash")
            or value.get("annotation_hash")
            or value.get("document_ir_hash")
            or ""
        ).strip() or canonical_hash(value)
        normalized.append({"id": identity, "hash": item_hash, "record": value})
    normalized.sort(key=lambda item: item["id"])
    return {
        "count": len(normalized),
        "ids": [item["id"] for item in normalized],
        "item_hashes": {item["id"]: item["hash"] for item in normalized},
        "records_hash": canonical_hash(normalized),
    }


def _summarize_generic(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    values = [dict(item) for item in records]
    values.sort(key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
    return {"count": len(values), "records": values, "records_hash": canonical_hash(values)}


def _fk_identity(item: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(item.get("source_table") or item.get("table") or "").strip(),
        str(item.get("source_column") or item.get("column") or "").strip(),
        str(item.get("target_table") or "").strip(),
        str(item.get("target_column") or "").strip(),
    )


def _registered_fk_identities() -> set[tuple[str, str, str, str]]:
    identities: set[tuple[str, str, str, str]] = set()
    for spec in DEPENDENCY_REGISTRY:
        if spec["storage"] != "postgres_fk" or not spec.get("target_table"):
            continue
        owners = str(spec["owner"]).split("|")
        for owner in owners:
            for field in spec["fields"]:
                identities.add((owner, str(field), str(spec["target_table"]), str(spec["target_column"])))
    return identities


def build_preserved_cohort_receipt(
    preserved_inventory: Mapping[str, Sequence[Mapping[str, Any]]],
) -> dict[str, Any]:
    missing = [key for key in REQUIRED_PRESERVED_CATEGORIES if key not in preserved_inventory]
    cohorts = {
        key: _summarize_records(key, list(preserved_inventory.get(key) or []))
        for key in REQUIRED_PRESERVED_CATEGORIES
    }
    receipt = {
        "contract_version": "document_rag_preserved_cohort_receipt/v1",
        "cohorts": cohorts,
        "missing_categories": missing,
        "valid": not missing,
    }
    receipt["receipt_hash"] = canonical_hash(receipt)
    return receipt


def validate_preserved_cohort_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(receipt)
    expected = str(value.get("receipt_hash") or "")
    if (
        value.get("contract_version") != "document_rag_preserved_cohort_receipt/v1"
        or expected
        != canonical_hash({key: item for key, item in value.items() if key != "receipt_hash"})
    ):
        raise DocumentRagResetError("preserved_cohort_receipt_hash_mismatch")
    if value.get("valid") is not True or value.get("missing_categories"):
        raise DocumentRagResetError("preserved_cohort_receipt_invalid")
    return value


def compare_preserved_cohort_receipts(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> dict[str, Any]:
    left = validate_preserved_cohort_receipt(before)
    right = validate_preserved_cohort_receipt(after)
    mismatches = [
        key
        for key in REQUIRED_PRESERVED_CATEGORIES
        if dict(left.get("cohorts") or {}).get(key)
        != dict(right.get("cohorts") or {}).get(key)
    ]
    receipt = {
        "contract_version": "document_rag_preserved_cohort_comparison/v1",
        "before_receipt_hash": left["receipt_hash"],
        "after_receipt_hash": right["receipt_hash"],
        "mismatched_cohorts": mismatches,
        "stable": not mismatches,
    }
    receipt["receipt_hash"] = canonical_hash(receipt)
    return receipt


def build_reset_manifest(
    *,
    reset_operation_id: str,
    inventory: Mapping[str, Sequence[Mapping[str, Any]]],
    catalog_fks: Sequence[Mapping[str, Any]],
    semantic_references: Sequence[Mapping[str, Any]],
    dependency_records: Mapping[str, Sequence[Mapping[str, Any]]],
    preserved_inventory: Mapping[str, Sequence[Mapping[str, Any]]],
    catalog_scan_complete: bool,
    semantic_scan_complete: bool,
    generated_at: str,
) -> dict[str, Any]:
    operation_id = str(reset_operation_id or "").strip()
    if not operation_id:
        raise DocumentRagResetError("reset_operation_id_required")
    missing_inventory = [key for key in REQUIRED_INVENTORY_CATEGORIES if key not in inventory]
    objects = {
        key: _summarize_records(key, list(inventory.get(key) or []))
        for key in REQUIRED_INVENTORY_CATEGORIES
    }
    registry = dependency_registry()
    registry_by_key = {str(item["key"]): item for item in registry["entries"]}
    actual_fks = {
        identity
        for item in catalog_fks
        if (identity := _fk_identity(item))[2] in _ROOT_CATALOG_TARGETS
    }
    registered_fks = _registered_fk_identities()
    unclassified: list[dict[str, Any]] = []
    if not catalog_scan_complete:
        unclassified.append({"kind": "catalog_scan_incomplete"})
    if not semantic_scan_complete:
        unclassified.append({"kind": "semantic_scan_incomplete"})
    for identity in sorted(actual_fks - registered_fks):
        unclassified.append({
            "kind": "unregistered_postgres_fk",
            "source_table": identity[0],
            "source_column": identity[1],
            "target_table": identity[2],
            "target_column": identity[3],
        })
    for item in semantic_references:
        registry_key = str(item.get("registry_key") or "").strip()
        if not registry_key or registry_key not in registry_by_key:
            unclassified.append({"kind": "unregistered_semantic_reference", "reference": dict(item)})
    for key in dependency_records:
        if key not in registry_by_key:
            unclassified.append({"kind": "unregistered_dependency_record", "registry_key": key})
    dependencies: dict[str, Any] = {}
    for key, records in dependency_records.items():
        if key not in registry_by_key:
            continue
        spec = registry_by_key[key]
        dependencies[key] = {
            "disposition": spec["action"],
            "post_reset_resolver": spec["post_reset_resolver"],
            "restore_source": spec["restore_source"],
            **_summarize_generic(list(records or [])),
        }
    contamination: list[dict[str, Any]] = []
    for category in ("local_chunks", "pg_chunks", "qdrant_points"):
        for record in inventory.get(category) or []:
            if str(record.get("source_scope") or "") == "case":
                contamination.append({"kind": "case_cohort_contamination", "category": category, "id": _record_id(category, record)})
    # A patient upload is never in the disposable knowledge cohort, even voided.
    protected_ids: dict[str, set[str]] = {}
    for key, category, field in (
        ('files.encounter_versions', 'files', 'file_id'),
        ('documents.encounter_versions', 'documents', 'document_id'),
        ('document_parse_runs.patient_records', 'parse_runs', 'parse_run_id'),
    ):
        protected_ids[category] = {str(r[field]) for r in dependency_records.get(key, []) if r.get(field)}

    def artifact_paths(value):
        if isinstance(value, Mapping):
            for key, item in value.items():
                if key in {'path', 'artifact_path', 'raw_response_path'} and isinstance(item, str):
                    yield item
                elif isinstance(item, (Mapping, list)):
                    yield from artifact_paths(item)
        elif isinstance(value, list):
            for item in value:
                yield from artifact_paths(item)

    protected_ids['artifacts'] = {
        path for key, records in dependency_records.items()
        if key.startswith('artifact_paths.patient_record_')
        for record in records for path in artifact_paths(record)
    }
    patient_contamination = []
    for category, records in inventory.items():
        for record in records:
            if (record.get('owner_kind') == 'encounter'
                    or record.get('source_channel') in {'patient_record_upload','patient_record_snapshot'}
                    or record.get('source_scope') in {'encounter', 'patient_record'}
                    or _record_id(category, record) in protected_ids.get(category, set())):
                patient_contamination.append({'kind': 'patient_record_contamination',
                                              'category': category, 'id': _record_id(category, record)})
    unclassified.sort(key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
    contamination.sort(key=lambda item: (item["category"], item["id"]))
    preserved = build_preserved_cohort_receipt(preserved_inventory)
    catalog_fk_records = [
        {
            "source_table": item[0],
            "source_column": item[1],
            "target_table": item[2],
            "target_column": item[3],
        }
        for item in sorted(actual_fks)
    ]
    semantic_scan = _summarize_generic(list(semantic_references))
    blockers = [
        *(f"missing_inventory:{key}" for key in missing_inventory),
        *(f"unclassified:{index}" for index, _ in enumerate(unclassified, start=1)),
        *(f"contamination:{item['category']}:{item['id']}" for item in contamination),
        *(f"patient_record_contamination:{item['category']}:{item['id']}" for item in patient_contamination),
    ]
    if not preserved["valid"]:
        blockers.append("preserved_cohort_receipt_invalid")
    manifest = {
        "contract_version": RESET_MANIFEST_VERSION,
        "reset_operation_id": operation_id,
        "generated_at": str(generated_at or ""),
        "dry_run": True,
        "registry": registry,
        "objects": objects,
        "dependencies": dependencies,
        "catalog_fk_scan": {
            "complete": bool(catalog_scan_complete),
            "count": len(actual_fks),
            "foreign_keys": catalog_fk_records,
            "hash": canonical_hash(catalog_fk_records),
        },
        "semantic_reference_scan": {
            "complete": bool(semantic_scan_complete),
            **semantic_scan,
            "hash": semantic_scan["records_hash"],
        },
        "unclassified_dependencies": unclassified,
        "unclassified_dependency_count": len(unclassified),
        "case_cohort_contamination": contamination,
        "patient_record_contamination": patient_contamination,
        "preserved_cohort_receipt": preserved,
        "blockers": blockers,
        "ready": not blockers,
    }
    manifest["manifest_hash"] = canonical_hash(manifest)
    return manifest


def build_reset_manifest_from_repositories(
    *,
    reset_operation_id: str,
    inventory_loader: Callable[[], Mapping[str, Sequence[Mapping[str, Any]]]],
    catalog_fk_loader: Callable[[], Sequence[Mapping[str, Any]]],
    semantic_reference_loader: Callable[[], Sequence[Mapping[str, Any]]],
    dependency_record_loader: Callable[[], Mapping[str, Sequence[Mapping[str, Any]]]],
    preserved_inventory_loader: Callable[[], Mapping[str, Sequence[Mapping[str, Any]]]],
    generated_at: str,
) -> dict[str, Any]:
    """Collect a dry-run exclusively through caller-owned read-only adapters."""
    return build_reset_manifest(
        reset_operation_id=reset_operation_id,
        inventory=dict(inventory_loader()),
        catalog_fks=list(catalog_fk_loader()),
        semantic_references=list(semantic_reference_loader()),
        dependency_records=dict(dependency_record_loader()),
        preserved_inventory=dict(preserved_inventory_loader()),
        catalog_scan_complete=True,
        semantic_scan_complete=True,
        generated_at=generated_at,
    )


def validate_reset_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(manifest)
    if value.get("contract_version") != RESET_MANIFEST_VERSION:
        raise DocumentRagResetError("reset_manifest_contract_mismatch")
    expected = str(value.get("manifest_hash") or "")
    payload = {key: item for key, item in value.items() if key != "manifest_hash"}
    if not expected or expected != canonical_hash(payload):
        raise DocumentRagResetError("reset_manifest_hash_mismatch")
    blockers = list(value.get("blockers") or [])
    if bool(value.get("ready")) != (not blockers):
        raise DocumentRagResetError("reset_manifest_readiness_mismatch")
    if int(value.get("unclassified_dependency_count") or 0) != len(value.get("unclassified_dependencies") or []):
        raise DocumentRagResetError("reset_manifest_unclassified_count_mismatch")
    registry = dict(value.get("registry") or {})
    registry_hash = str(registry.pop("registry_hash", ""))
    if registry.get("contract_version") != DEPENDENCY_REGISTRY_VERSION or registry_hash != canonical_hash(registry):
        raise DocumentRagResetError("reset_manifest_registry_hash_mismatch")
    preserved = dict(value.get("preserved_cohort_receipt") or {})
    preserved_hash = str(preserved.pop("receipt_hash", ""))
    if (
        preserved.get("contract_version")
        != "document_rag_preserved_cohort_receipt/v1"
        or preserved_hash != canonical_hash(preserved)
    ):
        raise DocumentRagResetError("preserved_cohort_receipt_hash_mismatch")
    if value.get("ready") and (
        value.get("unclassified_dependencies")
        or value.get("case_cohort_contamination")
        or preserved.get("valid") is not True
        or value.get("catalog_fk_scan", {}).get("complete") is not True
        or value.get("semantic_reference_scan", {}).get("complete") is not True
    ):
        raise DocumentRagResetError("reset_manifest_ready_with_unclosed_gate")
    catalog_scan = dict(value.get("catalog_fk_scan") or {})
    foreign_keys = list(catalog_scan.get("foreign_keys") or [])
    if catalog_scan.get("count") != len(foreign_keys) or catalog_scan.get("hash") != canonical_hash(foreign_keys):
        raise DocumentRagResetError("reset_manifest_catalog_scan_mismatch")
    semantic_scan = dict(value.get("semantic_reference_scan") or {})
    references = list(semantic_scan.get("records") or [])
    if (
        semantic_scan.get("count") != len(references)
        or semantic_scan.get("records_hash") != canonical_hash(references)
        or semantic_scan.get("hash") != semantic_scan.get("records_hash")
    ):
        raise DocumentRagResetError("reset_manifest_semantic_scan_mismatch")
    return value


def build_audit_evidence_escrow(
    records: Sequence[Mapping[str, Any]],
    *,
    reset_operation_id: str,
    created_at: str,
) -> dict[str, Any]:
    if not str(reset_operation_id or "").strip():
        raise DocumentRagResetError("reset_operation_id_required")
    snapshots: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    for raw in records:
        source = dict(raw)
        required = {
            "source_document_id": str(source.get("source_document_id") or "").strip(),
            "parse_run_id": str(source.get("parse_run_id") or "").strip(),
            "projection_id": str(source.get("projection_id") or "").strip(),
            "chunk_id": str(source.get("chunk_id") or "").strip(),
            "source_unit_id": str(source.get("source_unit_id") or "").strip(),
            "referencing_object_type": str(source.get("referencing_object_type") or "").strip(),
            "referencing_object_id": str(source.get("referencing_object_id") or "").strip(),
        }
        missing = [key for key, item in required.items() if not item]
        if missing:
            raise DocumentRagResetError("audit_escrow_identity_missing:" + ",".join(missing))
        evidence_text = str(source.get("evidence_text") or "")
        evidence_hash = str(source.get("evidence_text_hash") or "").strip()
        if not evidence_text or evidence_hash != text_hash(evidence_text):
            raise DocumentRagResetError("audit_escrow_evidence_hash_mismatch")
        identity = (
            required["referencing_object_type"],
            required["referencing_object_id"],
            required["source_document_id"],
            required["parse_run_id"],
            required["projection_id"],
            required["chunk_id"],
        )
        if identity in seen:
            raise DocumentRagResetError("audit_escrow_duplicate_identity")
        seen.add(identity)
        snapshot = {
            "contract_version": ESCROW_SNAPSHOT_VERSION,
            **required,
            "evidence_text": evidence_text,
            "evidence_text_hash": evidence_hash,
            "locator": source.get("locator"),
            "page_no": source.get("page_no"),
            "bbox": source.get("bbox"),
            "created_at": str(created_at or ""),
            "reset_operation_id": str(reset_operation_id or ""),
            "storage_purpose": "audit_only",
            "searchable": False,
            "indexable": False,
        }
        snapshot["snapshot_hash"] = canonical_hash(snapshot)
        snapshots.append(snapshot)
    snapshots.sort(key=lambda item: (item["referencing_object_type"], item["referencing_object_id"], item["chunk_id"]))
    bundle = {
        "contract_version": ESCROW_BUNDLE_VERSION,
        "reset_operation_id": str(reset_operation_id or ""),
        "created_at": str(created_at or ""),
        "snapshot_count": len(snapshots),
        "snapshots": snapshots,
    }
    bundle["bundle_hash"] = canonical_hash(bundle)
    return bundle


def validate_audit_evidence_escrow(bundle: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(bundle)
    expected = str(value.get("bundle_hash") or "")
    if value.get("contract_version") != ESCROW_BUNDLE_VERSION or expected != canonical_hash({key: item for key, item in value.items() if key != "bundle_hash"}):
        raise DocumentRagResetError("audit_escrow_bundle_hash_mismatch")
    snapshots = list(value.get("snapshots") or [])
    if int(value.get("snapshot_count") or 0) != len(snapshots):
        raise DocumentRagResetError("audit_escrow_snapshot_count_mismatch")
    for item in snapshots:
        snapshot = dict(item)
        snapshot_hash = str(snapshot.pop("snapshot_hash", ""))
        if snapshot.get("contract_version") != ESCROW_SNAPSHOT_VERSION or snapshot_hash != canonical_hash(snapshot):
            raise DocumentRagResetError("audit_escrow_snapshot_hash_mismatch")
        if snapshot.get("searchable") is not False or snapshot.get("indexable") is not False or snapshot.get("storage_purpose") != "audit_only":
            raise DocumentRagResetError("audit_escrow_must_be_nonretrievable")
        if text_hash(str(snapshot.get("evidence_text") or "")) != str(snapshot.get("evidence_text_hash") or ""):
            raise DocumentRagResetError("audit_escrow_evidence_hash_mismatch")
    return value


_PROBE_FIELDS = (
    "maintenance_mode",
    "active_backend_writer_ids",
    "active_frontend_writer_ids",
    "active_worker_ids",
    "active_scheduler_ids",
    "pg_writer_transactions",
    "redis_queues",
    "pg_business_revisions",
    "qdrant_point_ids",
)


def build_write_quiesce_probe(*, observed_at: str, state: Mapping[str, Any]) -> dict[str, Any]:
    missing = [field for field in _PROBE_FIELDS if field not in state]
    normalized = {field: state.get(field) for field in _PROBE_FIELDS}
    probe = {
        "contract_version": QUIESCE_PROBE_VERSION,
        "observed_at": str(observed_at or ""),
        "missing_fields": missing,
        "state": normalized,
    }
    probe["probe_hash"] = canonical_hash(probe)
    return probe


def _validate_probe(probe: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(probe)
    expected = str(value.get("probe_hash") or "")
    if value.get("contract_version") != QUIESCE_PROBE_VERSION or expected != canonical_hash({key: item for key, item in value.items() if key != "probe_hash"}):
        raise DocumentRagResetError("write_quiesce_probe_hash_mismatch")
    return value


def build_write_quiesce_receipt(first: Mapping[str, Any], second: Mapping[str, Any]) -> dict[str, Any]:
    left = _validate_probe(first)
    right = _validate_probe(second)
    violations: list[str] = []
    if not left.get("observed_at") or not right.get("observed_at") or left.get("observed_at") == right.get("observed_at"):
        violations.append("write_quiesce_requires_two_distinct_probes")
    if left.get("missing_fields") or right.get("missing_fields"):
        violations.append("write_quiesce_probe_incomplete")
    for label, probe in (("first", left), ("second", right)):
        state = dict(probe.get("state") or {})
        if state.get("maintenance_mode") is not True:
            violations.append(f"{label}:maintenance_mode_not_active")
        for field in (
            "active_backend_writer_ids",
            "active_frontend_writer_ids",
            "active_worker_ids",
            "active_scheduler_ids",
            "pg_writer_transactions",
        ):
            if state.get(field):
                violations.append(f"{label}:{field}_not_empty")
    left_state = dict(left.get("state") or {})
    right_state = dict(right.get("state") or {})
    for field in ("redis_queues", "pg_business_revisions", "qdrant_point_ids"):
        if left_state.get(field) != right_state.get(field):
            violations.append(f"write_quiesce_drift:{field}")
    receipt = {
        "contract_version": QUIESCE_RECEIPT_VERSION,
        "first_probe_hash": left["probe_hash"],
        "second_probe_hash": right["probe_hash"],
        "violations": violations,
        "stable": not violations,
    }
    receipt["receipt_hash"] = canonical_hash(receipt)
    return receipt


def validate_write_quiesce_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(receipt)
    expected = str(value.get("receipt_hash") or "")
    if value.get("contract_version") != QUIESCE_RECEIPT_VERSION or expected != canonical_hash({key: item for key, item in value.items() if key != "receipt_hash"}):
        raise DocumentRagResetError("write_quiesce_receipt_hash_mismatch")
    if not value.get("stable") or value.get("violations"):
        raise DocumentRagResetError("write_quiesce_not_stable")
    return value


_SNAPSHOT_ASSETS = ("postgresql", "qdrant", "artifacts", "code_config")


def build_snapshot_receipt(
    *,
    reset_operation_id: str,
    assets: Mapping[str, Mapping[str, Any]],
    restore_drill_validated: bool,
    validated_at: str,
) -> dict[str, Any]:
    if not str(reset_operation_id or "").strip():
        raise DocumentRagResetError("reset_operation_id_required")
    normalized: dict[str, dict[str, str]] = {}
    for key in _SNAPSHOT_ASSETS:
        asset = dict(assets.get(key) or {})
        asset_id = str(asset.get("snapshot_id") or asset.get("id") or "").strip()
        asset_hash = str(asset.get("hash") or "").strip()
        if not asset_id or not asset_hash:
            raise DocumentRagResetError(f"reset_snapshot_asset_invalid:{key}")
        normalized[key] = {"snapshot_id": asset_id, "hash": asset_hash}
    receipt = {
        "contract_version": SNAPSHOT_RECEIPT_VERSION,
        "reset_operation_id": str(reset_operation_id or ""),
        "assets": normalized,
        "restore_drill_validated": bool(restore_drill_validated),
        "validated_at": str(validated_at or ""),
        "validated": bool(restore_drill_validated),
    }
    receipt["receipt_hash"] = canonical_hash(receipt)
    return receipt


def validate_snapshot_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(receipt)
    expected = str(value.get("receipt_hash") or "")
    if value.get("contract_version") != SNAPSHOT_RECEIPT_VERSION or expected != canonical_hash({key: item for key, item in value.items() if key != "receipt_hash"}):
        raise DocumentRagResetError("reset_snapshot_receipt_hash_mismatch")
    if value.get("validated") is not True or value.get("restore_drill_validated") is not True:
        raise DocumentRagResetError("reset_snapshot_not_validated")
    return value


def build_restore_receipt(
    snapshot_receipt: Mapping[str, Any],
    *,
    restored_assets: Mapping[str, Mapping[str, Any]],
    restored_at: str,
) -> dict[str, Any]:
    snapshot = validate_snapshot_receipt(snapshot_receipt)
    mismatches: list[str] = []
    for key, expected in dict(snapshot["assets"]).items():
        actual = dict(restored_assets.get(key) or {})
        if str(actual.get("snapshot_id") or actual.get("id") or "") != expected["snapshot_id"] or str(actual.get("hash") or "") != expected["hash"]:
            mismatches.append(key)
    receipt = {
        "contract_version": RESTORE_RECEIPT_VERSION,
        "reset_operation_id": snapshot["reset_operation_id"],
        "snapshot_receipt_hash": snapshot["receipt_hash"],
        "restored_at": str(restored_at or ""),
        "mismatched_assets": mismatches,
        "validated": not mismatches,
    }
    receipt["receipt_hash"] = canonical_hash(receipt)
    return receipt


def validate_restore_receipt(
    receipt: Mapping[str, Any],
    *,
    snapshot_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    value = dict(receipt)
    expected = str(value.get("receipt_hash") or "")
    if (
        value.get("contract_version") != RESTORE_RECEIPT_VERSION
        or expected
        != canonical_hash({key: item for key, item in value.items() if key != "receipt_hash"})
    ):
        raise DocumentRagResetError("reset_restore_receipt_hash_mismatch")
    if value.get("validated") is not True or value.get("mismatched_assets"):
        raise DocumentRagResetError("reset_restore_drill_not_validated")
    if snapshot_receipt is not None:
        snapshot = validate_snapshot_receipt(snapshot_receipt)
        if (
            value.get("snapshot_receipt_hash") != snapshot["receipt_hash"]
            or value.get("reset_operation_id") != snapshot["reset_operation_id"]
        ):
            raise DocumentRagResetError("reset_restore_snapshot_mismatch")
    return value


SAGA_STEPS = (
    "audit_escrow_verified",
    "cohort_tombstoned",
    "postgres_projection_deleted",
    "qdrant_projection_deleted",
    "artifacts_deleted",
    "preserved_cohort_verified",
    "post_reset_verified",
)


def expected_execution_token(manifest: Mapping[str, Any]) -> str:
    value = validate_reset_manifest(manifest)
    return f"execute-document-rag-reset:{value['reset_operation_id']}:{value['manifest_hash']}"


def _saga_receipt(payload: dict[str, Any]) -> dict[str, Any]:
    value = {"contract_version": SAGA_RECEIPT_VERSION, **payload}
    value["receipt_hash"] = canonical_hash(value)
    return value


def _persist_saga_checkpoint(
    repository: Callable[[Mapping[str, Any]], Mapping[str, Any]],
    receipt: Mapping[str, Any],
) -> None:
    acknowledgement = dict(repository(dict(receipt)) or {})
    if (
        acknowledgement.get("stored") is not True
        or acknowledgement.get("immutable") is not True
        or acknowledgement.get("receipt_hash") != receipt.get("receipt_hash")
    ):
        raise DocumentRagResetError("reset_durable_receipt_persistence_failed")


def _validate_saga_receipt(receipt: Mapping[str, Any], manifest_hash: str) -> dict[str, Any]:
    value = dict(receipt)
    expected = str(value.get("receipt_hash") or "")
    if value.get("contract_version") != SAGA_RECEIPT_VERSION or expected != canonical_hash({key: item for key, item in value.items() if key != "receipt_hash"}):
        raise DocumentRagResetError("reset_saga_receipt_hash_mismatch")
    if str(value.get("manifest_hash") or "") != manifest_hash:
        raise DocumentRagResetError("reset_saga_manifest_mismatch")
    if value.get("status") not in {"executing", "failed", "complete"}:
        raise DocumentRagResetError("reset_saga_resume_status_invalid")
    completed = [str(item) for item in value.get("completed_steps") or []]
    if completed != list(SAGA_STEPS[: len(completed)]):
        raise DocumentRagResetError("reset_saga_completed_steps_invalid")
    step_receipts = [dict(item) for item in value.get("step_receipts") or []]
    if [str(item.get("step") or "") for item in step_receipts] != completed:
        raise DocumentRagResetError("reset_saga_step_receipts_invalid")
    for item in step_receipts:
        output = dict(item.get("output") or {})
        if item.get("output_hash") != canonical_hash(output) or output.get("ok") is not True:
            raise DocumentRagResetError("reset_saga_step_output_invalid")
    return value


def run_reset_saga(
    manifest: Mapping[str, Any],
    *,
    dry_run: bool = True,
    physical_delete_confirmed: bool = False,
    execution_token: str | None = None,
    snapshot_receipt: Mapping[str, Any] | None = None,
    restore_receipt: Mapping[str, Any] | None = None,
    write_quiesce_receipt: Mapping[str, Any] | None = None,
    step_executor: Callable[[str, Mapping[str, Any]], Mapping[str, Any]] | None = None,
    receipt_repository: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None,
    previous_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    checked_manifest = validate_reset_manifest(manifest)
    if dry_run:
        return _saga_receipt({
            "reset_operation_id": checked_manifest["reset_operation_id"],
            "manifest_hash": checked_manifest["manifest_hash"],
            "status": "dry_run_ready" if checked_manifest["ready"] else "dry_run_blocked",
            "dry_run": True,
            "attempt": 0,
            "completed_steps": [],
            "step_receipts": [],
            "failed_step": None,
        })
    if not checked_manifest.get("ready"):
        raise DocumentRagResetError("reset_manifest_not_ready")
    if physical_delete_confirmed is not True:
        raise DocumentRagResetError("reset_physical_delete_confirmation_required")
    if execution_token != expected_execution_token(checked_manifest):
        raise DocumentRagResetError("reset_execution_token_invalid")
    if snapshot_receipt is None:
        raise DocumentRagResetError("reset_snapshot_receipt_required")
    snapshot = validate_snapshot_receipt(snapshot_receipt)
    if snapshot.get("reset_operation_id") != checked_manifest["reset_operation_id"]:
        raise DocumentRagResetError("reset_snapshot_operation_mismatch")
    if restore_receipt is None:
        raise DocumentRagResetError("reset_restore_receipt_required")
    validate_restore_receipt(restore_receipt, snapshot_receipt=snapshot)
    if write_quiesce_receipt is None:
        raise DocumentRagResetError("write_quiesce_receipt_required")
    validate_write_quiesce_receipt(write_quiesce_receipt)
    if step_executor is None:
        raise DocumentRagResetError("reset_step_executor_required")
    if receipt_repository is None:
        raise DocumentRagResetError("reset_durable_receipt_repository_required")

    completed: list[str] = []
    step_receipts: list[dict[str, Any]] = []
    attempt = 1
    if previous_receipt is not None:
        previous = _validate_saga_receipt(previous_receipt, checked_manifest["manifest_hash"])
        completed = [str(item) for item in previous.get("completed_steps") or []]
        step_receipts = [dict(item) for item in previous.get("step_receipts") or []]
        attempt = int(previous.get("attempt") or 0) + 1
    checkpoint = _saga_receipt({
        "reset_operation_id": checked_manifest["reset_operation_id"],
        "manifest_hash": checked_manifest["manifest_hash"],
        "status": "executing",
        "dry_run": False,
        "attempt": attempt,
        "completed_steps": completed,
        "step_receipts": step_receipts,
        "failed_step": None,
    })
    _persist_saga_checkpoint(receipt_repository, checkpoint)
    for step in SAGA_STEPS:
        if step in completed:
            continue
        try:
            output = dict(step_executor(step, checked_manifest) or {})
            if output.get("ok") is not True:
                raise DocumentRagResetError(str(output.get("error") or "reset_step_failed"))
        except Exception as exc:  # noqa: BLE001 - external compensation boundary
            failed_receipt = _saga_receipt({
                "reset_operation_id": checked_manifest["reset_operation_id"],
                "manifest_hash": checked_manifest["manifest_hash"],
                "status": "failed",
                "dry_run": False,
                "attempt": attempt,
                "completed_steps": completed,
                "step_receipts": step_receipts,
                "failed_step": step,
                "error": f"{type(exc).__name__}:{exc}",
            })
            _persist_saga_checkpoint(receipt_repository, failed_receipt)
            return failed_receipt
        step_receipts.append({
            "step": step,
            "output": output,
            "output_hash": canonical_hash(output),
        })
        completed.append(step)
        checkpoint = _saga_receipt({
            "reset_operation_id": checked_manifest["reset_operation_id"],
            "manifest_hash": checked_manifest["manifest_hash"],
            "status": "executing",
            "dry_run": False,
            "attempt": attempt,
            "completed_steps": completed,
            "step_receipts": step_receipts,
            "failed_step": None,
        })
        _persist_saga_checkpoint(receipt_repository, checkpoint)
    complete_receipt = _saga_receipt({
        "reset_operation_id": checked_manifest["reset_operation_id"],
        "manifest_hash": checked_manifest["manifest_hash"],
        "status": "complete",
        "dry_run": False,
        "attempt": attempt,
        "completed_steps": completed,
        "step_receipts": step_receipts,
        "failed_step": None,
    })
    _persist_saga_checkpoint(receipt_repository, complete_receipt)
    return complete_receipt


__all__ = [
    "DEPENDENCY_REGISTRY",
    "DocumentRagResetError",
    "SAGA_STEPS",
    "PG_CATALOG_FK_SCAN_SQL",
    "build_audit_evidence_escrow",
    "build_preserved_cohort_receipt",
    "build_reset_manifest",
    "build_reset_manifest_from_repositories",
    "build_restore_receipt",
    "build_snapshot_receipt",
    "build_write_quiesce_probe",
    "build_write_quiesce_receipt",
    "canonical_hash",
    "compare_preserved_cohort_receipts",
    "dependency_registry",
    "expected_execution_token",
    "run_reset_saga",
    "text_hash",
    "validate_audit_evidence_escrow",
    "validate_preserved_cohort_receipt",
    "validate_reset_manifest",
    "validate_restore_receipt",
    "validate_snapshot_receipt",
    "validate_write_quiesce_receipt",
]
