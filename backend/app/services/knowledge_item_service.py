from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services import document_distillation_workbench as workbench
from app.services.knowledge_item_source_adapters import (
    SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
    STABLE_IDENTITY_SCHEME_VERSION,
    adapt_clinical_dictionaries_json_dir,
)
from app.services.knowledge_asset_v3a0 import build_ppi_clopidogrel_state
from app.skills_runtime.prescription_review_engine.asset_loader import compute_asset_content_hash
from app.skills_runtime.prescription_review_engine.facts import (
    CLINICAL_DICTIONARY_FILES,
    load_builtin_clinical_dictionaries,
)
from app.skills_runtime.structured_asset_provenance import quote_hash

import jieba


ALLOWED_ITEM_TYPES = {
    "ddi",
    "dose",
    "admin",
    "conditional_indication",
    "recommendation",
    "evidence_summary",
    "definition",
    "policy_constraint",
    "other",
}

SOURCE_GROUNDING_STOP_UNITS = {
    "这份", "本文", "文档", "指南", "推荐", "意见", "什么", "哪些", "如何", "是否",
    "相关", "进行", "可以", "应该", "注意", "问题", "内容", "介绍", "说明",
}
SOURCE_GROUNDING_STOP_PHRASES = {
    "这份", "本文", "文档", "指南", "推荐意见", "什么", "哪些", "怎么", "如何", "是否",
    "进行", "可以", "应该", "相关",
}
SOURCE_GROUNDING_LOW_VALUE_CONTEXT = {"患者", "治疗", "用药", "药物", "使用", "期间", "需要", "相关"}
SOURCE_GROUNDING_GENERIC_ANCHORS = {"asm", "不良反应", "不良", "事件", "心血管", "风险", "因素", "评估", "监测"}
SOURCE_GROUNDING_ALIASES = {
    "抗癫痫发作药物": "asm",
    "抗癫痫药物": "asm",
    "抗癫痫药": "asm",
}
SOURCE_GROUNDING_ANALYZER_VERSION = "source_grounding_terms_v2"
SOURCE_GROUNDING_APPROVED_COVERAGE_FLOOR = 0.50
SOURCE_GROUNDING_RAW_COVERAGE_FLOOR = 0.35
ALLOWED_MAX_EXECUTION_CLASSES = {
    "executable",
    "support_only",
    "conflict_pending",
    "archival_only",
}
ALLOWED_USAGE_TAGS = {
    "validator",
    "checklist",
    "structured_rag",
    "source_rag",
    "definition",
}
SUPPORTED_SIGNAL_OPS = {"exists", "contains", "equals", "in"}
DEFERRED_SIGNAL_OPS = {"gt", "gte", "lt", "lte", "between", "regex", "unsupported"}
ENGINE_REQUIRED_DDI_FIELDS = {
    "drug",
    "aliases",
    "severity",
    "mechanism",
    "ppi_management",
    "monitoring",
    "anchor_ppis",
    "applies_class_wide",
}
WORKBENCH_SOURCE_DOC_TYPE_TO_DB = {
    "expert_consensus": "review_consensus",
    "review_consensus": "review_consensus",
    "drug_label": "drug_label",
    "guideline": "guideline",
    "local_policy": "local_policy",
    "insurance_policy": "local_policy",
    "study": "study",
}
WORKBENCH_ITEM_TYPE_TO_DB = {
    "dose": "dose",
    "ddi": "ddi",
    "administration": "admin",
    "admin": "admin",
    "contraindication": "conditional_indication",
    "conditional_indication": "conditional_indication",
    "monitoring_recommendation": "recommendation",
    "risk_factor": "other",
    "policy_constraint": "policy_constraint",
    "evidence_summary": "evidence_summary",
    "definition": "definition",
}
WORKBENCH_DB_VALIDATOR_ITEM_TYPES = {"dose", "ddi", "admin", "policy_constraint"}


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class KnowledgeImportResult:
    collection_id: str
    item_count: int
    capsule_count: int
    content_hash: str


@dataclass(frozen=True)
class DdiAssetProjection:
    collection_id: str
    item_id: str
    rules: dict[str, dict[str, Any]]
    dictionaries: dict[str, Any]
    content_hash: str


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return copy.deepcopy(default)
    if isinstance(value, (dict, list)):
        return copy.deepcopy(value)
    try:
        return json.loads(str(value))
    except json.JSONDecodeError:
        return copy.deepcopy(default)


def _preserve_existing_item_review_state(item_row: dict[str, Any], existing: dict[str, Any]) -> None:
    """Keep human review and activation state during an idempotent base re-import."""
    item_row["review_status"] = _text(existing.get("review_status") or "pending")
    item_row["stale"] = bool(existing.get("stale"))


def canonical_hash(value: Any) -> str:
    encoded = dumps_json(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def source_ref_complete(ref: dict[str, Any]) -> bool:
    quote = _text(ref.get("quote_text"))
    return bool(
        _text(ref.get("doc_id"))
        and _text(ref.get("source_chunk_id"))
        and quote
        and _text(ref.get("quote_hash")) == quote_hash(quote)
    )


def source_refs_complete(refs: list[dict[str, Any]]) -> bool:
    return bool(refs) and all(isinstance(ref, dict) and source_ref_complete(ref) for ref in refs)


V3A1B1_REQUIRED_SOURCE_REF_FIELDS = {
    "doc_id",
    "doc_title",
    "source_chunk_id",
    "quote_text",
    "quote_hash",
    "owner_type",
    "owner_id",
    "paragraph_id",
    "source_type",
}


def source_ref_provenance_complete(ref: dict[str, Any]) -> bool:
    if not source_ref_complete(ref):
        return False
    return all(_text(ref.get(field)) for field in V3A1B1_REQUIRED_SOURCE_REF_FIELDS)


def source_refs_provenance_complete(refs: list[dict[str, Any]]) -> bool:
    return bool(refs) and all(isinstance(ref, dict) and source_ref_provenance_complete(ref) for ref in refs)


def source_ref_from_capsule(capsule: dict[str, Any]) -> dict[str, Any]:
    return {
        "doc_id": _text(capsule.get("source_doc_id")),
        "doc_title": _text(capsule.get("source_title")),
        "source_chunk_id": _text(capsule.get("source_chunk_id")),
        "page_no": capsule.get("page_no"),
        "paragraph_id": _text(capsule.get("paragraph_id")),
        "section": _text(capsule.get("section")),
        "quote_text": _text(capsule.get("quote_text")),
        "quote_hash": _text(capsule.get("quote_hash")),
        "owner_type": _text(capsule.get("owner_type")),
        "owner_id": _text(capsule.get("owner_id")),
        "source_type": _text(capsule.get("source_type")),
        "retrieval_score": capsule.get("retrieval_score"),
    }


def compute_item_hash(item: dict[str, Any]) -> str:
    payload = {
        "item_id": _text(item.get("item_id")),
        "item_type": _text(item.get("item_type")),
        "subject": loads_json(item.get("subject_json"), item.get("subject") or {}),
        "claim_text": _text(item.get("claim_text") or item.get("title")),
        "normalized_payload": loads_json(item.get("normalized_payload_json"), item.get("normalized_payload") or {}),
        "applicability": loads_json(item.get("applicability_json"), item.get("applicability") or {}),
        "condition_expression": loads_json(
            item.get("condition_expression_json"), item.get("condition_expression") or {}
        ),
        "required_facts": loads_json(item.get("required_facts_json"), item.get("required_facts") or []),
        "evidence_grade": _text(item.get("evidence_grade")),
        "alert_level": _text(item.get("alert_level")),
        "source_refs": loads_json(item.get("source_refs_json"), item.get("source_refs") or []),
        "max_execution_class": _text(item.get("max_execution_class")),
        "usage_tags": loads_json(item.get("usage_tags_json"), item.get("usage_tags") or []),
        "normalization_status": _text(item.get("normalization_status")),
    }
    return canonical_hash(payload)


def compute_collection_content_hash(capsules: list[dict[str, Any]], items: list[dict[str, Any]]) -> str:
    capsule_payload = [
        {
            "capsule_id": row.get("capsule_id"),
            "source_doc_id": row.get("source_doc_id"),
            "source_doc_type": row.get("source_doc_type"),
            "source_chunk_id": row.get("source_chunk_id"),
            "page_no": row.get("page_no"),
            "section": row.get("section"),
            "quote_hash": row.get("quote_hash"),
            "review_status": row.get("review_status"),
        }
        for row in sorted(capsules, key=lambda row: str(row.get("capsule_id") or ""))
    ]
    item_payload = [
        {
            "item_id": row.get("item_id"),
            "item_hash": row.get("item_hash") or compute_item_hash(row),
            "review_status": row.get("review_status"),
            "stale": bool(row.get("stale")),
        }
        for row in sorted(items, key=lambda row: str(row.get("item_id") or ""))
    ]
    return canonical_hash({"capsules": capsule_payload, "items": item_payload})


def compute_knowledge_staging_collection_hash_v3a1b1(
    collection_summary: dict[str, Any],
    capsules: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> str:
    capsule_payload = [
        {
            "capsule_id": row.get("capsule_id"),
            "source_doc_id": row.get("source_doc_id"),
            "source_doc_type": row.get("source_doc_type"),
            "source_title": row.get("source_title"),
            "source_chunk_id": row.get("source_chunk_id"),
            "page_no": row.get("page_no"),
            "section": row.get("section"),
            "quote_hash": row.get("quote_hash"),
            "review_status": row.get("review_status"),
            "owner_type": row.get("owner_type"),
            "owner_id": row.get("owner_id"),
            "paragraph_id": row.get("paragraph_id"),
            "source_type": row.get("source_type"),
            "retrieval_score": row.get("retrieval_score"),
        }
        for row in sorted(capsules, key=lambda row: str(row.get("capsule_id") or ""))
    ]
    item_payload = [
        {
            "item_id": row.get("item_id"),
            "source_authority": row.get("source_authority"),
            "source_manifest_id": row.get("source_manifest_id"),
            "source_record_id": row.get("source_record_id"),
            "stable_item_key": row.get("stable_item_key"),
            "identity_quality": row.get("identity_quality"),
            "item_hash": row.get("item_hash") or compute_item_hash(row),
            "review_status": row.get("review_status"),
            "stale": bool(row.get("stale")),
        }
        for row in sorted(items, key=lambda row: str(row.get("item_id") or ""))
    ]
    summary_payload = {
        key: collection_summary.get(key)
        for key in (
            "source_authority",
            "source_manifest_id",
            "source_sha256",
            "schema_fingerprint",
            "normalization_map_sha256",
            "stable_identity_scheme_version",
        )
    }
    return canonical_hash({"source_summary": summary_payload, "capsules": capsule_payload, "items": item_payload})


def compute_workbench_source_manifest_id(
    *,
    source_authority: str,
    source_packet_hash: str,
    prompt_hash: str,
    raw_output_hash: str,
    source_doc_type_db: str,
) -> str:
    return canonical_hash(
        {
            "source_authority": source_authority,
            "source_packet_hash": source_packet_hash,
            "prompt_hash": prompt_hash,
            "raw_output_hash": raw_output_hash,
            "source_doc_type_db": source_doc_type_db,
        }
    )


def compute_workbench_staging_collection_hash(
    collection_summary: dict[str, Any],
    capsules: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> str:
    capsule_payload = [
        {
            "capsule_id": row.get("capsule_id"),
            "source_doc_id": row.get("source_doc_id"),
            "source_doc_type": row.get("source_doc_type"),
            "source_title": row.get("source_title"),
            "source_chunk_id": row.get("source_chunk_id"),
            "page_no": row.get("page_no"),
            "section": row.get("section"),
            "quote_hash": row.get("quote_hash"),
            "review_status": row.get("review_status"),
            "owner_type": row.get("owner_type"),
            "owner_id": row.get("owner_id"),
            "paragraph_id": row.get("paragraph_id"),
            "source_type": row.get("source_type"),
        }
        for row in sorted(capsules, key=lambda row: str(row.get("capsule_id") or ""))
    ]
    item_payload = [
        {
            "item_id": row.get("item_id"),
            "source_authority": row.get("source_authority"),
            "source_manifest_id": row.get("source_manifest_id"),
            "source_record_id": row.get("source_record_id"),
            "stable_item_key": row.get("stable_item_key"),
            "item_type": row.get("item_type"),
            "item_hash": row.get("item_hash") or compute_item_hash(row),
            "source_refs_hash": row.get("source_refs_hash"),
            "review_status": row.get("review_status"),
            "stale": bool(row.get("stale")),
        }
        for row in sorted(items, key=lambda row: str(row.get("item_id") or ""))
    ]
    summary_payload = {
        key: collection_summary.get(key)
        for key in (
            "source_id",
            "source_authority",
            "source_manifest_id",
            "source_packet_hash",
            "prompt_hash",
            "raw_output_hash",
            "source_doc_type",
            "source_doc_type_db",
            "go_qualified",
        )
    }
    return canonical_hash({"source_summary": summary_payload, "capsules": capsule_payload, "items": item_payload})


def import_v3a0_fixtures_to_db(
    conn: Any,
    fixtures_dir: str | Path,
    *,
    collection_id: str | None = None,
    owner_user_id: str = "system",
) -> KnowledgeImportResult:
    fixtures_path = Path(fixtures_dir)
    items = load_json(fixtures_path / "knowledge_items.json")
    source_docs = {row["source_doc_id"]: row for row in load_json(fixtures_path / "source_docs.json")}
    collection_id = collection_id or f"knowledge-v3a1-fixtures-{hashlib.sha256(str(fixtures_path).encode()).hexdigest()[:12]}"
    now = utc_now_iso()

    execute(
        conn,
        """
        INSERT INTO knowledge_item_collections(
          collection_id, collection_name, domain, knowledge_scope, source_batch_id,
          source_summary_json, status, version, content_hash, signed_by, signed_at,
          stale, owner_user_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            collection_id,
            "Knowledge asset v3a1 fixture collection",
            "pharmacy",
            "ppi_medication_review",
            "v3a0-fixtures",
            dumps_json({"source_doc_count": len(source_docs), "item_count": len(items)}),
            "signed",
            "v3a1-fixture",
            "",
            owner_user_id,
            now,
            False,
            owner_user_id,
            now,
            now,
        ),
    )

    inserted_capsules: list[dict[str, Any]] = []
    inserted_items: list[dict[str, Any]] = []
    for item in items:
        capsules = _capsules_for_fixture_item(
            collection_id=collection_id,
            item=item,
            source_docs=source_docs,
            now=now,
        )
        for capsule in capsules:
            _insert_capsule(conn, capsule)
        inserted_capsules.extend(capsules)

        item_row = _item_row_for_fixture(
            collection_id=collection_id,
            item=item,
            capsules=capsules,
            now=now,
        )
        validation = validate_knowledge_item_row(item_row, capsules)
        if validation.errors:
            raise ValueError(";".join(validation.errors))
        _insert_item(conn, item_row)
        inserted_items.append(item_row)

    content_hash = compute_collection_content_hash(inserted_capsules, inserted_items)
    execute(
        conn,
        "UPDATE knowledge_item_collections SET content_hash = %s, updated_at = %s WHERE collection_id = %s",
        (content_hash, now, collection_id),
    )
    return KnowledgeImportResult(
        collection_id=collection_id,
        item_count=len(inserted_items),
        capsule_count=len(inserted_capsules),
        content_hash=content_hash,
    )


def import_clinical_dictionary_source_to_knowledge_staging(
    conn: Any,
    source_dir: str | Path,
    normalization_map_path: str | Path | None = None,
    *,
    collection_id: str | None = None,
    owner_user_id: str = "system",
    dry_run: bool = False,
    expected_source_manifest_id: str | None = None,
) -> dict[str, Any]:
    normalization_map_sha = _normalization_map_sha256(normalization_map_path)
    adapter_result = adapt_clinical_dictionaries_json_dir(
        source_dir,
        source_authority=SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
        normalization_map_sha256=normalization_map_sha,
    )
    manifest = adapter_result["source_manifest"]
    source_manifest = _text(manifest.get("source_manifest_id"))
    if expected_source_manifest_id and expected_source_manifest_id != source_manifest:
        raise ValueError(f"source_manifest_mismatch:{expected_source_manifest_id}:{source_manifest}")
    if _text(manifest.get("stable_identity_scheme_version")) != STABLE_IDENTITY_SCHEME_VERSION:
        raise ValueError("stable_identity_scheme_version_mismatch")
    if _text(manifest.get("source_authority")) != SOURCE_AUTHORITY_CLINICAL_DICTIONARIES:
        raise ValueError("source_authority_mismatch")

    records = list(adapter_result.get("canonical_records") or [])
    importable: list[dict[str, Any]] = []
    unimportable: list[dict[str, Any]] = []
    source_ref_failures: list[dict[str, Any]] = []
    for record in records:
        refs = record.get("source_refs") if isinstance(record.get("source_refs"), list) else []
        if not refs:
            unimportable.append(_unimportable_record(record, "missing_source_refs"))
            continue
        bad_refs = [
            {"index": index, "missing_fields": _missing_provenance_fields(ref)}
            for index, ref in enumerate(refs)
            if not isinstance(ref, dict) or not source_ref_provenance_complete(ref)
        ]
        if bad_refs:
            failure = _unimportable_record(record, "source_ref_incomplete")
            failure["bad_refs"] = bad_refs
            unimportable.append(failure)
            source_ref_failures.append(failure)
            continue
        importable.append(record)

    collection_id = collection_id or _staging_collection_id(source_manifest)
    collection_summary = _source_summary(manifest, adapter_result, len(importable), len(unimportable))
    now = utc_now_iso()
    report: dict[str, Any] = {
        "writes_db": not dry_run,
        "committed": False,
        "rolled_back": False,
        "collection_id": collection_id,
        "source_manifest": manifest,
        "source_manifest_id": source_manifest,
        "canonical_record_count": len(records),
        "importable_record_count": len(importable),
        "skipped_unimportable_count": len(unimportable),
        "unimportable_records": unimportable,
        "source_ref_failures": source_ref_failures,
        "inserted_items": [],
        "updated_items": [],
        "preserved_review_status": [],
        "carryover_candidates": [],
        "stale_due_to_quote_change": [],
        "rule_assets_inserted": 0,
        "rule_collections_inserted": 0,
        "items_by_execution_class": {},
        "items_by_review_status": {},
        "capsules_by_review_status": {},
    }
    if dry_run:
        return report

    execute(
        conn,
        """
        INSERT INTO knowledge_item_collections(
          collection_id, collection_name, domain, knowledge_scope, source_batch_id,
          source_summary_json, status, version, content_hash, stale, owner_user_id,
          created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (collection_id) DO UPDATE SET
          collection_name = EXCLUDED.collection_name,
          domain = EXCLUDED.domain,
          knowledge_scope = EXCLUDED.knowledge_scope,
          source_batch_id = EXCLUDED.source_batch_id,
          source_summary_json = EXCLUDED.source_summary_json,
          status = EXCLUDED.status,
          version = EXCLUDED.version,
          stale = EXCLUDED.stale,
          owner_user_id = EXCLUDED.owner_user_id,
          updated_at = EXCLUDED.updated_at
        """,
        (
            collection_id,
            "Knowledge asset v3a1b1 clinical dictionaries staging",
            "pharmacy",
            "ppi_medication_review",
            source_manifest,
            dumps_json(collection_summary),
            "in_review",
            source_manifest[:19],
            "",
            False,
            owner_user_id,
            now,
            now,
        ),
    )

    built_capsules: list[dict[str, Any]] = []
    built_items: list[dict[str, Any]] = []
    for record in importable:
        existing_same_stable = fetch_one(
            conn,
            """
            SELECT item_id, review_status, source_manifest_id
            FROM knowledge_items
            WHERE collection_id = %s AND stable_item_key = %s AND item_id <> %s
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (collection_id, record["stable_item_key"], record["versioned_item_id_candidate"]),
        )
        if existing_same_stable:
            report["carryover_candidates"].append(
                {
                    "stable_item_key": record["stable_item_key"],
                    "from_item_id": existing_same_stable["item_id"],
                    "to_item_id": record["versioned_item_id_candidate"],
                    "from_review_status": existing_same_stable["review_status"],
                    "from_source_manifest_id": existing_same_stable["source_manifest_id"],
                    "to_source_manifest_id": source_manifest,
                }
            )

        capsules = _capsules_for_canonical_record(collection_id=collection_id, record=record, now=now)
        item_row = _item_row_for_canonical_record(
            collection_id=collection_id,
            record=record,
            capsules=capsules,
            manifest=manifest,
            now=now,
        )
        validation = validate_knowledge_item_row(item_row, capsules)
        if validation.errors:
            raise ValueError(";".join(validation.errors))

        existing = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id = %s", (item_row["item_id"],))
        if existing:
            item_row["review_status"] = _text(existing.get("review_status") or "pending")
            if _text(existing.get("source_refs_hash")) != item_row["source_refs_hash"]:
                item_row["stale"] = True
                report["stale_due_to_quote_change"].append(item_row["item_id"])
            else:
                _preserve_existing_item_review_state(item_row, existing)
            if item_row["review_status"] != "pending":
                report["preserved_review_status"].append(
                    {"item_id": item_row["item_id"], "review_status": item_row["review_status"]}
                )
            report["updated_items"].append(item_row["item_id"])
        else:
            report["inserted_items"].append(item_row["item_id"])

        for capsule in capsules:
            existing_capsule = fetch_one(
                conn, "SELECT review_status FROM evidence_capsules WHERE capsule_id = %s", (capsule["capsule_id"],)
            )
            if existing_capsule:
                capsule["review_status"] = _text(existing_capsule.get("review_status") or "pending")
            _upsert_capsule(conn, capsule)
        _upsert_item(conn, item_row)
        built_capsules.extend(capsules)
        built_items.append(item_row)

    content_hash = compute_knowledge_staging_collection_hash_v3a1b1(collection_summary, built_capsules, built_items)
    execute(
        conn,
        "UPDATE knowledge_item_collections SET content_hash = %s, updated_at = %s WHERE collection_id = %s",
        (content_hash, now, collection_id),
    )
    report["content_hash"] = content_hash
    report["item_count"] = len(built_items)
    report["capsule_count"] = len(built_capsules)
    report["items_by_execution_class"] = _count_by(built_items, "max_execution_class")
    report["items_by_review_status"] = _count_by(built_items, "review_status")
    report["capsules_by_review_status"] = _count_by(built_capsules, "review_status")
    return report


def import_workbench_run_to_knowledge_staging(
    conn: Any,
    run_dir: str | Path,
    *,
    collection_id: str | None = None,
    owner_user_id: str = "system",
    dry_run: bool = False,
    expected_source_manifest_id: str | None = None,
    accepted_subset: bool = False,
) -> dict[str, Any]:
    run_path = Path(run_dir)
    manifest = workbench.load_manifest(run_path)
    scope_subset = accepted_subset and _text(manifest.get("artifact_mode")) == "scope_driven_v1"
    if accepted_subset and not scope_subset:
        raise ValueError("accepted_subset_requires_scope_driven_run")
    if scope_subset:
        coverage = load_json(run_path / "coverage_ledger.json")
        if coverage.get("review_ready") is not True:
            raise ValueError("coverage_not_review_ready")
        quality = {
            "go_qualified": False,
            "source_doc_type": manifest.get("source_doc_type"),
            "coverage_hash": coverage.get("coverage_hash"),
            "accepted_subset": True,
        }
    else:
        quality = workbench.validate_pack(run_path)
        if quality.get("go_qualified") is not True:
            raise ValueError("workbench_pack_not_go_qualified")
    if scope_subset:
        drafts = load_json(run_path / "knowledge_item_drafts.json")
        capsule_drafts = load_json(run_path / "evidence_capsule_drafts.json")
        routing = load_json(run_path / "usage_routing_report.json")
        artifacts = {
            "knowledge_items": list(drafts.get("items") or []),
            "evidence_capsules": list(capsule_drafts.get("capsules") or []),
            "usage_routes": list(routing.get("routes") or []),
        }
    else:
        artifacts = workbench.ensure_parsed_artifacts(run_path)
    receipt = (
        {"distillation_output_hash": manifest.get("distillation_output_hash")}
        if scope_subset
        else workbench.validate_raw_receipt(run_path, manifest)
    )
    decisions_payload = load_json(workbench.reviewer_decisions_path(run_path, manifest["source_id"]))
    decisions = decisions_payload.get("decisions") if isinstance(decisions_payload.get("decisions"), list) else []
    decisions_by_item_id = {
        _text(decision.get("item_id")): decision
        for decision in decisions
        if isinstance(decision, dict) and _text(decision.get("item_id"))
    }

    tracked = _git_tracked_files_under(run_path)
    if tracked:
        raise ValueError(f"local_only_artifacts_tracked:{','.join(tracked[:5])}")

    source_id = _text(manifest.get("source_id"))
    source_authority = _text(manifest.get("source_authority") or source_id)
    workbench_source_doc_type = _text(manifest.get("source_doc_type") or quality.get("source_doc_type") or "other")
    source_doc_type_db = map_workbench_source_doc_type(workbench_source_doc_type)
    provenance_output_hash = _text(
        receipt.get("distillation_output_hash")
        or receipt.get("raw_output_hash")
        or quality.get("distillation_output_hash")
    )
    source_manifest_id = compute_workbench_source_manifest_id(
        source_authority=source_authority,
        source_packet_hash=_text(manifest.get("source_packet_hash")),
        prompt_hash=_text(manifest.get("prompt_hash")),
        raw_output_hash=provenance_output_hash,
        source_doc_type_db=source_doc_type_db,
    )
    if expected_source_manifest_id and expected_source_manifest_id != source_manifest_id:
        raise ValueError(f"source_manifest_mismatch:{expected_source_manifest_id}:{source_manifest_id}")

    collection_id = collection_id or _workbench_collection_id(source_manifest_id)
    collection_summary = _workbench_source_summary(
        manifest=manifest,
        quality=quality,
        receipt=receipt,
        decisions_payload=decisions_payload,
        source_authority=source_authority,
        source_doc_type_db=source_doc_type_db,
        source_manifest_id=source_manifest_id,
        run_path=run_path,
    )
    items = list(artifacts.get("knowledge_items") or [])
    capsules_by_item_id: dict[str, list[dict[str, Any]]] = {}
    now = utc_now_iso()
    built_items: list[dict[str, Any]] = []
    built_capsules: list[dict[str, Any]] = []
    skipped_rejected: list[dict[str, Any]] = []
    skipped_merge: list[dict[str, Any]] = []
    skipped_revise: list[dict[str, Any]] = []
    skipped_missing_decision: list[dict[str, Any]] = []
    accepted_only = _text(manifest.get("artifact_mode")) == "multi_unit_v1" or scope_subset

    for item in items:
        if not isinstance(item, dict):
            continue
        if scope_subset:
            item = copy.deepcopy(item)
            item["source_refs"] = [
                {**ref, "quote_hash": quote_hash(ref.get("quote_text"))}
                for ref in item.get("source_refs") or []
                if isinstance(ref, dict)
            ]
        workbench_item_id = _text(item.get("item_id"))
        decision = decisions_by_item_id.get(workbench_item_id)
        action = _text(decision.get("action") if isinstance(decision, dict) else "")
        if not decision:
            skipped_missing_decision.append({"workbench_item_id": workbench_item_id})
            continue
        if action == "reject":
            skipped_rejected.append(
                {
                    "workbench_item_id": workbench_item_id,
                    "source_record_id": _text(item.get("source_record_id")),
                    "workbench_item_type": _text(item.get("item_type")),
                }
            )
            continue
        if action == "merge":
            skipped_merge.append(
                {
                    "workbench_item_id": workbench_item_id,
                    "source_record_id": _text(item.get("source_record_id")),
                    "workbench_item_type": _text(item.get("item_type")),
                }
            )
            continue
        if action == "revise" and accepted_only:
            skipped_revise.append(
                {
                    "workbench_item_id": workbench_item_id,
                    "source_record_id": _text(item.get("source_record_id")),
                    "workbench_item_type": _text(item.get("item_type")),
                }
            )
            continue
        if action not in {"accept", "revise"}:
            skipped_missing_decision.append({"workbench_item_id": workbench_item_id, "action": action})
            continue
        revised_statement = _text(decision.get("revised_statement_text"))
        if action == "accept" and revised_statement:
            item = copy.deepcopy(item)
            item["claim_text"] = revised_statement

        capsules = _capsules_for_workbench_item(
            collection_id=collection_id,
            item=item,
            manifest=manifest,
            source_authority=source_authority,
            source_doc_type_db=source_doc_type_db,
            source_manifest_id=source_manifest_id,
            now=now,
        )
        item_row = _item_row_for_workbench_item(
            collection_id=collection_id,
            item=item,
            capsules=capsules,
            manifest=manifest,
            quality=quality,
            decision=decision,
            source_authority=source_authority,
            source_doc_type_db=source_doc_type_db,
            source_manifest_id=source_manifest_id,
            now=now,
        )
        validation = validate_knowledge_item_row(item_row, capsules)
        if validation.errors:
            raise ValueError(";".join(validation.errors))
        capsules_by_item_id[item_row["item_id"]] = capsules
        built_items.append(item_row)
        built_capsules.extend(capsules)

    report: dict[str, Any] = {
        "writes_db": not dry_run,
        "committed": False,
        "rolled_back": False,
        "collection_id": collection_id,
        "source_manifest_id": source_manifest_id,
        "source_id": source_id,
        "source_doc_type": source_doc_type_db,
        "workbench_source_doc_type": workbench_source_doc_type,
        "canonical_item_count": len(items),
        "importable_item_count": len(built_items),
        "skipped_workbench_rejected_count": len(skipped_rejected),
        "skipped_workbench_merge_count": len(skipped_merge),
        "skipped_workbench_revise_count": len(skipped_revise),
        "skipped_missing_decision_count": len(skipped_missing_decision),
        "skipped_workbench_rejected": skipped_rejected,
        "skipped_workbench_merge": skipped_merge,
        "skipped_workbench_revise": skipped_revise,
        "skipped_missing_decision": skipped_missing_decision,
        "inserted_items": [],
        "updated_items": [],
        "preserved_review_status": [],
        "downgraded_decision_drift": [],
        "rule_assets_inserted": 0,
        "rule_collections_inserted": 0,
        "items_by_execution_class": {},
        "items_by_review_status": {},
        "items_by_type": {},
        "capsules_by_review_status": {},
    }
    existing_collection_items = load_collection_items(conn, collection_id) if scope_subset else []
    for existing_item in existing_collection_items:
        normalized_payload = loads_json(existing_item.get("normalized_payload_json"), {})
        workbench_meta = normalized_payload.get("_workbench") if isinstance(normalized_payload, dict) else {}
        workbench_item_id = _text((workbench_meta or {}).get("workbench_item_id"))
        action = _text((decisions_by_item_id.get(workbench_item_id) or {}).get("action"))
        if action not in {"revise", "reject"}:
            continue
        report["downgraded_decision_drift"].append({"item_id": existing_item["item_id"], "action": action})

    for item_row in built_items:
        existing_identity = fetch_one(
            conn,
            "SELECT item_id, collection_id FROM knowledge_items WHERE item_id = %s",
            (item_row["item_id"],),
        )
        if existing_identity and _text(existing_identity.get("collection_id")) != collection_id:
            raise ValueError(
                f"knowledge_item_collection_conflict:{item_row['item_id']}:{existing_identity.get('collection_id')}:{collection_id}"
            )

    if dry_run:
        report["content_hash"] = compute_workbench_staging_collection_hash(collection_summary, built_capsules, built_items)
        report["item_count"] = len(built_items)
        report["capsule_count"] = len(built_capsules)
        report["items_by_execution_class"] = _count_by(built_items, "max_execution_class")
        report["items_by_review_status"] = _count_by(built_items, "review_status")
        report["items_by_type"] = _count_by(built_items, "item_type")
        report["capsules_by_review_status"] = _count_by(built_capsules, "review_status")
        return report

    execute(
        conn,
        """
        INSERT INTO knowledge_item_collections(
          collection_id, collection_name, domain, knowledge_scope, source_batch_id,
          source_summary_json, status, version, content_hash, stale, owner_user_id,
          created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (collection_id) DO UPDATE SET
          collection_name = EXCLUDED.collection_name,
          domain = EXCLUDED.domain,
          knowledge_scope = EXCLUDED.knowledge_scope,
          source_batch_id = EXCLUDED.source_batch_id,
          source_summary_json = EXCLUDED.source_summary_json,
          status = EXCLUDED.status,
          version = EXCLUDED.version,
          stale = EXCLUDED.stale,
          owner_user_id = EXCLUDED.owner_user_id,
          updated_at = EXCLUDED.updated_at
        """,
        (
            collection_id,
            f"Document distillation workbench staging: {source_id}",
            "clinical",
            "document_distillation",
            source_manifest_id,
            dumps_json(collection_summary),
            "in_review",
            source_manifest_id[:19],
            "",
            False,
            owner_user_id,
            now,
            now,
        ),
    )

    for downgrade in report["downgraded_decision_drift"]:
        existing = fetch_one(conn, "SELECT quality_flags_json FROM knowledge_items WHERE item_id = %s", (downgrade["item_id"],)) or {}
        flags = loads_json(existing.get("quality_flags_json"), [])
        if not isinstance(flags, list):
            flags = []
        if "content_decision_changed_after_staging" not in flags:
            flags.append("content_decision_changed_after_staging")
        execute(
            conn,
            "UPDATE knowledge_items SET review_status = 'needs_revision', stale = TRUE, quality_flags_json = %s, updated_at = %s WHERE item_id = %s",
            (dumps_json(flags), now, downgrade["item_id"]),
        )

    for item_row in built_items:
        existing = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id = %s", (item_row["item_id"],))
        if existing:
            if _text(existing.get("collection_id")) != collection_id:
                raise ValueError(
                    f"knowledge_item_collection_conflict:{item_row['item_id']}:{existing.get('collection_id')}:{collection_id}"
                )
            if _text(existing.get("source_refs_hash")) != item_row["source_refs_hash"]:
                raise ValueError(f"source_refs_hash_changed_same_collection:{item_row['item_id']}")
            _preserve_existing_item_review_state(item_row, existing)
            if item_row["review_status"] != "pending":
                report["preserved_review_status"].append(
                    {"item_id": item_row["item_id"], "review_status": item_row["review_status"]}
                )
            report["updated_items"].append(item_row["item_id"])
        else:
            report["inserted_items"].append(item_row["item_id"])

        for capsule in capsules_by_item_id[item_row["item_id"]]:
            existing_capsule = fetch_one(
                conn,
                "SELECT review_status FROM evidence_capsules WHERE capsule_id = %s",
                (capsule["capsule_id"],),
            )
            if existing_capsule:
                capsule["review_status"] = _text(existing_capsule.get("review_status") or "pending")
            _upsert_capsule(conn, capsule)
        _upsert_item(conn, item_row)
        execute(
            conn,
            "UPDATE knowledge_items SET review_decision_json = %s, updated_at = %s WHERE item_id = %s",
            (item_row["review_decision_json"], now, item_row["item_id"]),
        )

    content_hash = compute_workbench_staging_collection_hash(collection_summary, built_capsules, built_items)
    execute(
        conn,
        "UPDATE knowledge_item_collections SET content_hash = %s, updated_at = %s WHERE collection_id = %s",
        (content_hash, now, collection_id),
    )
    report["content_hash"] = content_hash
    report["item_count"] = len(built_items)
    report["capsule_count"] = len(built_capsules)
    report["items_by_execution_class"] = _count_by(built_items, "max_execution_class")
    report["items_by_review_status"] = _count_by(built_items, "review_status")
    report["items_by_type"] = _count_by(built_items, "item_type")
    report["capsules_by_review_status"] = _count_by(built_capsules, "review_status")
    return report


def load_collection_items(conn: Any, collection_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        "SELECT * FROM knowledge_items WHERE collection_id = %s ORDER BY item_id ASC",
        (collection_id,),
    )


def load_collection_capsules(conn: Any, collection_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        "SELECT * FROM evidence_capsules WHERE collection_id = %s ORDER BY capsule_id ASC",
        (collection_id,),
    )


def load_capsules_for_item(conn: Any, item: dict[str, Any]) -> list[dict[str, Any]]:
    capsule_ids = loads_json(item.get("evidence_capsule_ids_json"), [])
    if not capsule_ids:
        return []
    return fetch_all(
        conn,
        "SELECT * FROM evidence_capsules WHERE capsule_id = ANY(%s) ORDER BY capsule_id ASC",
        (capsule_ids,),
    )


def validate_knowledge_item_row(item: dict[str, Any], capsules: list[dict[str, Any]]) -> ValidationResult:
    result = ValidationResult()
    item_id = _text(item.get("item_id"))
    item_type = _text(item.get("item_type"))
    max_execution_class = _text(item.get("max_execution_class"))
    review_status = _text(item.get("review_status") or "pending")
    normalization_status = _text(item.get("normalization_status") or "partial")
    usage_tags = {_text(tag) for tag in loads_json(item.get("usage_tags_json"), item.get("usage_tags") or []) if _text(tag)}
    source_refs = loads_json(item.get("source_refs_json"), item.get("source_refs") or [])
    capsule_statuses = {_text(capsule.get("review_status") or "pending") for capsule in capsules}

    if item_type not in ALLOWED_ITEM_TYPES:
        result.errors.append(f"item_type_unsupported:{item_type or '<missing>'}")
    if max_execution_class not in ALLOWED_MAX_EXECUTION_CLASSES:
        result.errors.append(f"max_execution_class_unsupported:{item_id or '<missing>'}:{max_execution_class or '<missing>'}")
    unknown_tags = sorted(tag for tag in usage_tags if tag not in ALLOWED_USAGE_TAGS)
    if unknown_tags:
        result.warnings.append(f"usage_tags_unknown:{item_id}:{','.join(unknown_tags)}")
    if max_execution_class == "executable" and normalization_status != "complete":
        result.errors.append(f"normalization_not_complete:{item_id or '<missing>'}")
    if review_status == "approved" or max_execution_class == "executable":
        if not capsules or capsule_statuses != {"approved"}:
            result.errors.append(f"capsules_not_approved:{item_id or '<missing>'}")
    if {"rejected", "needs_revision", "pending"} & capsule_statuses and (
        review_status == "approved" or max_execution_class == "executable"
    ):
        result.errors.append(f"capsule_status_blocks_item:{item_id or '<missing>'}")

    needs_source_ref = (
        max_execution_class == "executable"
        or "validator" in usage_tags
        or bool({"structured_rag", "source_rag", "definition"} & usage_tags)
    )
    if needs_source_ref and not source_refs_complete(source_refs):
        result.errors.append(f"source_refs_incomplete:{item_id or '<missing>'}")

    subject = loads_json(item.get("subject_json"), item.get("subject") or {})
    unresolved = subject.get("unresolved_terms") if isinstance(subject, dict) else None
    if max_execution_class == "executable" and unresolved:
        result.errors.append(f"subject_unresolved:{item_id or '<missing>'}")

    if item_type == "ddi":
        projection = ddi_engine_projection(item)
        missing = sorted(key for key in ENGINE_REQUIRED_DDI_FIELDS if key not in projection)
        if missing:
            result.errors.append(f"ddi_engine_projection_missing:{item_id or '<missing>'}:{','.join(missing)}")
        if not _text(projection.get("drug")):
            result.errors.append(f"ddi_engine_drug_missing:{item_id or '<missing>'}")

    for index, signal in enumerate(_condition_signals(item)):
        fact_ref = _text(signal.get("fact_ref"))
        op = _text(signal.get("op"))
        if not fact_ref:
            result.errors.append(f"condition_signal_fact_ref_missing:{item_id or '<missing>'}:{index}")
        if op not in SUPPORTED_SIGNAL_OPS and op not in DEFERRED_SIGNAL_OPS:
            result.errors.append(f"condition_signal_op_unknown:{item_id or '<missing>'}:{op or '<missing>'}")
    return result


def route_item_for_consumer(
    item: dict[str, Any],
    consumer_inventory: dict[str, Any],
    capsules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    capsules = capsules or []
    validation = validate_knowledge_item_row(item, capsules)
    if any(error.startswith(("capsules_not_approved", "capsule_status_blocks_item", "source_refs_incomplete")) for error in validation.errors):
        return _route(
            item,
            "fail_closed_no_executable",
            "blocked",
            failure_reasons=validation.errors,
        )
    if item.get("stale"):
        return _route(item, "fail_closed_no_executable", "blocked", failure_reasons=["item_stale"])

    available = {_text(value) for value in consumer_inventory.get("available_facts") or [] if _text(value)}
    required = [_text(value) for value in loads_json(item.get("required_facts_json"), item.get("required_facts") or []) if _text(value)]
    usage_tags = {_text(value) for value in loads_json(item.get("usage_tags_json"), item.get("usage_tags") or []) if _text(value)}
    max_execution_class = _text(item.get("max_execution_class"))
    missing = [fact for fact in required if fact not in available]
    unsupported_ops = sorted(
        {
            _text(signal.get("op"))
            for signal in _condition_signals(item)
            if _text(signal.get("op")) in DEFERRED_SIGNAL_OPS
        }
    )
    if missing or unsupported_ops:
        return _route(
            item,
            "fact_gap",
            "checklist_or_insufficient_info",
            missing_facts=missing,
            unsupported_ops=unsupported_ops,
        )

    subject = loads_json(item.get("subject_json"), item.get("subject") or {})
    if isinstance(subject, dict) and subject.get("unresolved_terms"):
        return _route(item, "fact_gap", "checklist_or_insufficient_info", failure_reasons=["subject_unresolved"])

    if max_execution_class == "executable" and "validator" in usage_tags and _text(item.get("item_type")) == "ddi":
        if validation.errors:
            return _route(item, "fail_closed_no_executable", "blocked", failure_reasons=validation.errors)
        return _route(item, "hard_rule_candidate", "hard_finding", can_emit_hard_finding=True)

    if "structured_rag" in usage_tags or "source_rag" in usage_tags or "definition" in usage_tags:
        return _route(item, "source_rag_candidate", "grounded_answer")

    return _route(item, "material_only", "none")


def route_collection_for_consumer(conn: Any, collection_id: str, consumer_inventory: dict[str, Any]) -> list[dict[str, Any]]:
    now = utc_now_iso()
    decisions: list[dict[str, Any]] = []
    for item in load_collection_items(conn, collection_id):
        capsules = load_capsules_for_item(conn, item)
        decision = route_item_for_consumer(item, consumer_inventory, capsules)
        quality_flags = []
        if decision["consumer_execution"] in {"fact_gap", "fail_closed_no_executable"}:
            quality_flags.append(decision["consumer_execution"])
        item = dict(item)
        item["runtime_projection_json"] = dumps_json(decision)
        item["capability_match_json"] = dumps_json(
            {
                "consumer_id": consumer_inventory.get("consumer_id"),
                "matched": decision["consumer_execution"] in {"hard_rule_candidate", "source_rag_candidate"},
                "consumer_execution": decision["consumer_execution"],
            }
        )
        item["quality_flags_json"] = dumps_json(quality_flags)
        item["item_hash"] = compute_item_hash(item)
        execute(
            conn,
            """
            UPDATE knowledge_items
            SET runtime_projection_json = %s, capability_match_json = %s,
                quality_flags_json = %s, item_hash = %s, updated_at = %s
            WHERE item_id = %s
            """,
            (
                item["runtime_projection_json"],
                item["capability_match_json"],
                item["quality_flags_json"],
                item["item_hash"],
                now,
                item["item_id"],
            ),
        )
        decisions.append(decision)

    capsules = load_collection_capsules(conn, collection_id)
    items = load_collection_items(conn, collection_id)
    content_hash = compute_collection_content_hash(capsules, items)
    execute(
        conn,
        "UPDATE knowledge_item_collections SET content_hash = %s, updated_at = %s WHERE collection_id = %s",
        (content_hash, now, collection_id),
    )
    return decisions


def build_source_rag_candidates(conn: Any, collection_id: str) -> list[dict[str, Any]]:
    """Build pre-review source-RAG candidates.

    This helper intentionally predates reviewed knowledge consumption. It is
    useful for authoring/probing, but it must not be exposed as a reviewed
    source-grounding gate because it does not check item/capsule approval.
    """
    candidates: list[dict[str, Any]] = []
    for item in load_collection_items(conn, collection_id):
        usage_tags = {_text(tag) for tag in loads_json(item.get("usage_tags_json"), [])}
        if not ({"structured_rag", "source_rag", "definition"} & usage_tags):
            continue
        for ref in loads_json(item.get("source_refs_json"), []):
            if not isinstance(ref, dict) or not source_ref_complete(ref):
                continue
            candidates.append(
                {
                    "item_id": item["item_id"],
                    "item_type": item["item_type"],
                    "doc_id": ref["doc_id"],
                    "source_chunk_id": ref["source_chunk_id"],
                    "page_no": ref.get("page_no"),
                    "section": ref.get("section") or "",
                    "quote_text": ref["quote_text"],
                    "quote_hash": ref["quote_hash"],
                    "usage_tags": sorted(usage_tags),
                }
            )
    return candidates


def build_approved_source_grounding_candidates(
    conn: Any,
    collection_id: str,
    *,
    query: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,))
    if not collection:
        return []
    if bool(collection.get("stale")) or _text(collection.get("status")) == "archived":
        return []

    scored: list[tuple[int, str, dict[str, Any]]] = []
    query_text = _text(query)
    query_analysis = analyze_source_grounding_text(query_text)
    query_units = source_grounding_query_units(query_text)
    for item in load_collection_items(conn, collection_id):
        if not _approved_source_grounding_item_is_consumable(conn, item):
            continue
        source_refs = loads_json(item.get("source_refs_json"), [])
        score, matched_units = _source_grounding_match(item, source_refs, query_text, query_units)
        if query_text and score <= 0:
            continue
        match_details = _source_grounding_match_details(
            query_analysis,
            _source_grounding_claim_haystack(item),
            coverage_floor=SOURCE_GROUNDING_APPROVED_COVERAGE_FLOOR,
        )
        scored.append(
            (
                score,
                _text(item.get("item_id")),
                {
                    "item_id": item.get("item_id"),
                    "collection_id": item.get("collection_id"),
                    "item_type": item.get("item_type"),
                    "claim_text": item.get("claim_text"),
                    "source_refs": source_refs,
                    "can_emit_hard_finding": False,
                    "consumer_surface": "source_grounding",
                    "review_status": item.get("review_status"),
                    "max_execution_class": item.get("max_execution_class"),
                    "score": score,
                    "match_strength": {
                        "matched_unit_count": len(matched_units),
                        "query_unit_count": len(query_analysis.terms),
                        "coverage": round(match_details["coverage"], 3),
                        "matched_terms": sorted(matched_units),
                        "missing_high_weight_terms": sorted(
                            group.primary
                            for group in query_analysis.terms
                            if group.clinical_anchor and group not in match_details["matched_groups"]
                        ),
                        "analyzer_version": query_analysis.analyzer_version,
                    },
                },
            )
        )
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [row[2] for row in scored[: max(0, int(limit or 0))]]


def _approved_source_grounding_item_is_consumable(conn: Any, item: dict[str, Any]) -> bool:
    if _text(item.get("review_status")) != "approved":
        return False
    if _text(item.get("max_execution_class")) != "support_only":
        return False
    if bool(item.get("stale")):
        return False
    source_refs = loads_json(item.get("source_refs_json"), [])
    if _text(item.get("source_refs_hash")) != canonical_hash(source_refs):
        return False
    if not source_refs_complete(source_refs):
        return False
    runtime_projection = loads_json(item.get("runtime_projection_json"), {})
    if _runtime_projection_can_emit_hard_finding(runtime_projection):
        return False

    capsule_ids = [_text(value) for value in loads_json(item.get("evidence_capsule_ids_json"), []) if _text(value)]
    if not capsule_ids:
        return False
    capsules = load_capsules_for_item(conn, item)
    if len(capsules) != len(set(capsule_ids)):
        return False
    if any(_text(capsule.get("review_status") or "pending") != "approved" for capsule in capsules):
        return False
    if any(not _capsule_quote_hash_complete(capsule) for capsule in capsules):
        return False
    return all(_source_ref_backed_by_approved_capsule(ref, capsules) for ref in source_refs)


def _runtime_projection_can_emit_hard_finding(runtime_projection: Any) -> bool:
    if not isinstance(runtime_projection, dict):
        return False
    if runtime_projection.get("can_emit_hard_finding") is True:
        return True
    surface = _text(runtime_projection.get("result_surface") or runtime_projection.get("consumer_execution"))
    return surface in {"hard_finding", "hard_rule", "hard_rule_candidate"}


def _capsule_quote_hash_complete(capsule: dict[str, Any]) -> bool:
    quote = _text(capsule.get("quote_text"))
    return bool(quote and _text(capsule.get("quote_hash")) == quote_hash(quote))


def _source_ref_backed_by_approved_capsule(ref: dict[str, Any], capsules: list[dict[str, Any]]) -> bool:
    if not isinstance(ref, dict) or not source_ref_complete(ref):
        return False
    for capsule in capsules:
        if _text(capsule.get("review_status") or "pending") != "approved":
            continue
        if not _capsule_quote_hash_complete(capsule):
            continue
        if _source_ref_matches_capsule(ref, capsule):
            return True
    return False


def _source_ref_matches_capsule(ref: dict[str, Any], capsule: dict[str, Any]) -> bool:
    stable_match = (
        _text(ref.get("doc_id")) == _text(capsule.get("source_doc_id"))
        and _text(ref.get("source_chunk_id")) == _text(capsule.get("source_chunk_id"))
        and _text(ref.get("quote_hash")) == _text(capsule.get("quote_hash"))
    )
    owner_match = True
    if _text(ref.get("owner_type")) or _text(capsule.get("owner_type")):
        owner_match = _text(ref.get("owner_type")) == _text(capsule.get("owner_type"))
    if owner_match and (_text(ref.get("owner_id")) or _text(capsule.get("owner_id"))):
        owner_match = _text(ref.get("owner_id")) == _text(capsule.get("owner_id"))
    return stable_match and owner_match and _text(ref.get("quote_text")) == _text(capsule.get("quote_text"))


@dataclass(frozen=True)
class SourceGroundingTermGroup:
    primary: str
    variants: tuple[str, ...]
    weight: float
    clinical_anchor: bool
    origin: str


@dataclass(frozen=True)
class SourceGroundingAnalysis:
    normalized_text: str
    terms: tuple[SourceGroundingTermGroup, ...]
    discarded_question_terms: tuple[str, ...]
    analyzer_version: str = SOURCE_GROUNDING_ANALYZER_VERSION


def _normalize_source_grounding_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", _text(text)).lower()
    for phrase, alias in sorted(SOURCE_GROUNDING_ALIASES.items(), key=lambda row: len(row[0]), reverse=True):
        normalized = normalized.replace(phrase, f" {alias} ")
    return re.sub(r"\s+", " ", normalized).strip()


def _source_grounding_term_weight(primary: str, *, fallback: bool = False) -> float:
    if primary in SOURCE_GROUNDING_STOP_UNITS or primary in SOURCE_GROUNDING_STOP_PHRASES:
        return 0.0
    if primary in SOURCE_GROUNDING_LOW_VALUE_CONTEXT:
        return 1.0
    if fallback:
        return 1.0
    if re.fullmatch(r"[a-z0-9]+", primary):
        return 3.0
    return 3.0 if len(primary) >= 3 else 2.0


def _merge_single_cjk_tokens(tokens: list[str]) -> list[str]:
    merged: list[str] = []
    singles: list[str] = []

    def flush() -> None:
        if len(singles) >= 2:
            merged.append("".join(singles))
        elif singles and re.search(r"\d", singles[0]):
            merged.append(singles[0])
        singles.clear()

    for token in tokens:
        if len(token) == 1 and re.fullmatch(r"[\u4e00-\u9fff]", token):
            singles.append(token)
            continue
        flush()
        merged.append(token)
    flush()
    return merged


def analyze_source_grounding_text(text: str) -> SourceGroundingAnalysis:
    normalized = _normalize_source_grounding_text(text)
    stop_pattern = "|".join(
        sorted((re.escape(value) for value in SOURCE_GROUNDING_STOP_PHRASES), key=len, reverse=True)
    )
    discarded: set[str] = set()
    groups: dict[tuple[str, str], SourceGroundingTermGroup] = {}
    for raw_segment in re.findall(r"[a-z0-9\u4e00-\u9fff]+", normalized):
        pieces = re.split(stop_pattern, raw_segment) if stop_pattern else [raw_segment]
        discarded.update(value for value in SOURCE_GROUNDING_STOP_PHRASES if value in raw_segment)
        for piece in pieces:
            if not piece:
                continue
            if re.fullmatch(r"[a-z0-9]+", piece):
                if len(piece) < 2:
                    continue
                weight = _source_grounding_term_weight(piece)
                groups[(piece, "ascii")] = SourceGroundingTermGroup(
                    primary=piece,
                    variants=(piece,),
                    weight=weight,
                    clinical_anchor=weight >= 2.0 and piece not in SOURCE_GROUNDING_LOW_VALUE_CONTEXT,
                    origin="alias" if piece in SOURCE_GROUNDING_ALIASES.values() else "ascii",
                )
                continue
            tokens = _merge_single_cjk_tokens(
                [token.strip() for token in jieba.cut(piece, HMM=False) if token.strip()]
            )
            for token in tokens:
                if len(token) == 1 and not re.search(r"\d", token):
                    continue
                if token in SOURCE_GROUNDING_STOP_UNITS:
                    discarded.add(token)
                    continue
                variants = (token,)
                origin = "jieba"
                if len(token) >= 4 and len(tokens) == 1 and token == piece:
                    variants = (token, *(token[index : index + 2] for index in range(len(token) - 1)))
                    origin = "jieba_with_fallback"
                weight = _source_grounding_term_weight(token)
                groups[(token, origin)] = SourceGroundingTermGroup(
                    primary=token,
                    variants=tuple(dict.fromkeys(variants)),
                    weight=weight,
                    clinical_anchor=weight >= 2.0 and token not in SOURCE_GROUNDING_LOW_VALUE_CONTEXT,
                    origin=origin,
                )
    ordered = tuple(sorted(groups.values(), key=lambda value: (value.primary, value.origin)))
    return SourceGroundingAnalysis(
        normalized_text=normalized,
        terms=ordered,
        discarded_question_terms=tuple(sorted(discarded)),
    )


def source_grounding_query_units(text: str) -> set[str]:
    return {
        variant
        for group in analyze_source_grounding_text(text).terms
        for variant in group.variants
        if variant
    }


def _source_grounding_match_details(
    query: SourceGroundingAnalysis,
    candidate_text: str,
    *,
    coverage_floor: float,
) -> dict[str, Any]:
    candidate = analyze_source_grounding_text(candidate_text)
    candidate_text_normalized = candidate.normalized_text
    candidate_terms = {
        variant
        for group in candidate.terms
        for variant in group.variants
        if variant
    }
    matched_groups = [
        group
        for group in query.terms
        if any(variant in candidate_terms or variant in candidate_text_normalized for variant in group.variants)
    ]
    total_weight = sum(group.weight for group in query.terms if group.weight > 0)
    matched_weight = sum(group.weight for group in matched_groups)
    coverage = matched_weight / total_weight if total_weight else 0.0
    matched_anchors = [group for group in matched_groups if group.clinical_anchor]
    exact_phrase = any(
        len(group.primary) >= 2 and group.primary in candidate_text_normalized
        for group in query.terms
        if group.origin != "jieba_with_fallback" or group.primary in candidate_text_normalized
    )
    admitted = len({group.primary for group in matched_anchors}) >= 2 and coverage >= coverage_floor
    return {
        "admitted": admitted,
        "coverage": coverage,
        "matched_weight": matched_weight,
        "total_weight": total_weight,
        "matched_groups": matched_groups,
        "matched_anchors": matched_anchors,
        "exact_phrase": exact_phrase,
        "candidate_analysis": candidate,
    }


def score_source_grounding_text(
    query: SourceGroundingAnalysis,
    candidate_text: str,
    *,
    coverage_floor: float,
) -> dict[str, Any]:
    return _source_grounding_match_details(query, candidate_text, coverage_floor=coverage_floor)


def _source_grounding_claim_haystack(item: dict[str, Any]) -> str:
    claim_parts = [
        item.get("claim_text"),
        item.get("item_type"),
        dumps_json(loads_json(item.get("subject_json"), {})),
    ]
    return "\n".join(_text(part) for part in claim_parts if part is not None)


def _source_grounding_match(
    item: dict[str, Any],
    source_refs: list[dict[str, Any]],
    query_text: str,
    query_units: set[str],
) -> tuple[int, set[str]]:
    del source_refs, query_units
    if not query_text:
        return 0, set()
    details = _source_grounding_match_details(
        analyze_source_grounding_text(query_text),
        _source_grounding_claim_haystack(item),
        coverage_floor=SOURCE_GROUNDING_APPROVED_COVERAGE_FLOOR,
    )
    matched = {
        group.primary
        for group in details["matched_groups"]
    }
    if not details["admitted"]:
        return 0, matched
    matched_primary = {group.primary for group in details["matched_groups"]}
    required_high_weight = {group.primary for group in analyze_source_grounding_text(query_text).terms if group.weight >= 3.0}
    if not required_high_weight.issubset(matched_primary):
        return 0, matched
    specific_entity_match = any(
        group.primary in matched_primary
        and group.weight >= 3.0
        and group.origin != "alias"
        and group.primary not in SOURCE_GROUNDING_GENERIC_ANCHORS
        for group in analyze_source_grounding_text(query_text).terms
    )
    if details["coverage"] < 0.60 and not specific_entity_match:
        return 0, matched
    score = round(
        100 * details["coverage"]
        + 10 * len({group.primary for group in details["matched_anchors"]})
        + (5 if details["exact_phrase"] else 0)
    )
    return score, matched


def _source_grounding_score(
    item: dict[str, Any],
    source_refs: list[dict[str, Any]],
    query_text: str,
    query_terms: list[str],
) -> int:
    del query_terms
    score, _matched = _source_grounding_match(
        item,
        source_refs,
        query_text,
        source_grounding_query_units(query_text),
    )
    return score


def project_db_ddi_item_to_asset(conn: Any, item_id: str) -> DdiAssetProjection:
    item = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id = %s", (item_id,))
    if not item:
        raise ValueError(f"knowledge_item_missing:{item_id}")
    if item.get("stale"):
        raise ValueError(f"knowledge_item_stale:{item_id}")
    if _text(item.get("review_status")) != "approved":
        raise ValueError(f"knowledge_item_not_approved:{item_id}")
    capsules = load_capsules_for_item(conn, item)
    validation = validate_knowledge_item_row(item, capsules)
    if validation.errors:
        raise ValueError(";".join(validation.errors))
    capability = loads_json(item.get("capability_match_json"), {})
    runtime_projection = loads_json(item.get("runtime_projection_json"), {})
    if capability.get("consumer_execution") != "hard_rule_candidate":
        raise ValueError(f"knowledge_item_not_hard_rule_candidate:{item_id}")
    if runtime_projection.get("consumer_execution") != "hard_rule_candidate":
        raise ValueError(f"knowledge_item_not_hard_rule_candidate:{item_id}")

    entry = _ddi_catalog_entry(item)
    dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
    missing = sorted(key for key in CLINICAL_DICTIONARY_FILES if key not in dictionaries)
    if missing:
        raise ValueError(f"builtin_dictionaries_missing_keys:{','.join(missing)}")
    dictionaries.setdefault("ddi_catalog", {}).setdefault("interacting_drugs", []).append(entry)
    rule = _ddi_rule_card(item, entry)
    rules = {rule["rule_id"]: rule}
    return DdiAssetProjection(
        collection_id=item["collection_id"],
        item_id=item_id,
        rules=rules,
        dictionaries=dictionaries,
        content_hash=compute_asset_content_hash(rules=rules, dictionaries=dictionaries),
    )


def mark_capsule_quote_updated(conn: Any, capsule_id: str, quote_text: str) -> dict[str, Any]:
    now = utc_now_iso()
    capsule = fetch_one(conn, "SELECT * FROM evidence_capsules WHERE capsule_id = %s", (capsule_id,))
    if not capsule:
        raise ValueError(f"evidence_capsule_missing:{capsule_id}")
    new_hash = quote_hash(quote_text)
    execute(
        conn,
        """
        UPDATE evidence_capsules
        SET quote_text = %s, quote_hash = %s, review_status = 'pending', updated_at = %s
        WHERE capsule_id = %s
        """,
        (quote_text, new_hash, now, capsule_id),
    )
    rows = fetch_all(
        conn,
        """
        SELECT item_id, collection_id
        FROM knowledge_items
        WHERE evidence_capsule_ids_json LIKE %s
        """,
        (f"%{capsule_id}%",),
    )
    collection_ids = {row["collection_id"] for row in rows}
    for row in rows:
        execute(
            conn,
            "UPDATE knowledge_items SET stale = TRUE, updated_at = %s WHERE item_id = %s",
            (now, row["item_id"]),
        )
    for collection_id in collection_ids:
        execute(
            conn,
            "UPDATE knowledge_item_collections SET stale = TRUE, updated_at = %s WHERE collection_id = %s",
            (now, collection_id),
        )
    return {"capsule_id": capsule_id, "quote_hash": new_hash, "stale_item_count": len(rows)}


def set_capsule_review_status(conn: Any, capsule_id: str, review_status: str) -> None:
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE evidence_capsules SET review_status = %s, updated_at = %s WHERE capsule_id = %s",
        (review_status, now, capsule_id),
    )


def dry_run_497_source(path: str | Path) -> dict[str, Any]:
    source_path = Path(path)
    if not source_path.exists():
        return {"status": "source_missing", "path": str(source_path), "writes_db": False}
    if source_path.suffix.lower() != ".json":
        return {
            "status": "source_schema_not_confirmed",
            "path": str(source_path),
            "writes_db": False,
            "reason": "v3a-1 only dry-runs structured JSON inputs; this path is not the confirmed 497 source schema.",
        }
    data = load_json(source_path)
    rows = data if isinstance(data, list) else data.get("items", []) if isinstance(data, dict) else []
    coverage: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if value not in (None, "", [], {}):
                coverage[key] = coverage.get(key, 0) + 1
    return {
        "status": "ok",
        "path": str(source_path),
        "writes_db": False,
        "row_count": len(rows),
        "field_coverage": coverage,
    }


def map_workbench_source_doc_type(value: str) -> str:
    return WORKBENCH_SOURCE_DOC_TYPE_TO_DB.get(_text(value), "other")


def map_workbench_item_type(value: str) -> str:
    return WORKBENCH_ITEM_TYPE_TO_DB.get(_text(value), "other")


def cap_workbench_max_execution_class(workbench_item_type: str, db_item_type: str, workbench_max_execution_class: str) -> str:
    if _text(workbench_max_execution_class) != "executable":
        return "support_only"
    if db_item_type not in WORKBENCH_DB_VALIDATOR_ITEM_TYPES:
        return "support_only"
    # v3b-1b is staging-only: keep validator-looking items as support material
    # until a later explicit publish/projection gate can approve runtime semantics.
    return "support_only"


def generate_collection_report(conn: Any, collection_id: str, *, dry_run_497: dict[str, Any] | None = None) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,))
    if not collection:
        raise ValueError(f"knowledge_collection_missing:{collection_id}")
    items = load_collection_items(conn, collection_id)
    capsules = load_collection_capsules(conn, collection_id)
    decisions = [loads_json(item.get("runtime_projection_json"), {}) for item in items]
    return {
        "collection_id": collection_id,
        "collection_status": collection.get("status"),
        "content_hash": collection.get("content_hash"),
        "stale": bool(collection.get("stale")),
        "item_count": len(items),
        "capsule_count": len(capsules),
        "items_by_execution_class": _count_by(items, "max_execution_class"),
        "items_by_review_status": _count_by(items, "review_status"),
        "capsules_by_review_status": _count_by(capsules, "review_status"),
        "routing_by_consumer_execution": _count_by(decisions, "consumer_execution"),
        "rule_assets_inserted": 0,
        "dry_run_497": dry_run_497 or {"status": "not_run", "writes_db": False},
    }


def export_knowledge_item_reviewer_pack(conn: Any, collection_id: str) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,))
    if not collection:
        raise ValueError(f"knowledge_collection_missing:{collection_id}")
    source_summary = loads_json(collection.get("source_summary_json"), {})
    items = load_collection_items(conn, collection_id)
    capsules = load_collection_capsules(conn, collection_id)
    capsules_by_id = {str(capsule.get("capsule_id")): capsule for capsule in capsules}
    grouped_counts: dict[str, dict[str, int]] = {}
    item_entries: list[dict[str, Any]] = []
    for item in items:
        item_type = _text(item.get("item_type") or "other")
        lane = _review_lane(item_type)
        grouped_counts.setdefault(lane, {})
        grouped_counts[lane][item_type] = grouped_counts[lane].get(item_type, 0) + 1
        capsule_ids = [_text(value) for value in loads_json(item.get("evidence_capsule_ids_json"), []) if _text(value)]
        item_capsules = [capsules_by_id[capsule_id] for capsule_id in capsule_ids if capsule_id in capsules_by_id]
        subject = loads_json(item.get("subject_json"), {})
        unresolved_terms = subject.get("unresolved_terms") if isinstance(subject, dict) else []
        if not isinstance(unresolved_terms, list):
            unresolved_terms = [unresolved_terms] if unresolved_terms else []
        quality_flags = loads_json(item.get("quality_flags_json"), [])
        if not isinstance(quality_flags, list):
            quality_flags = []
        source_refs = loads_json(item.get("source_refs_json"), [])
        normalized_payload = loads_json(item.get("normalized_payload_json"), {})
        workbench_meta = normalized_payload.get("_workbench") if isinstance(normalized_payload, dict) else {}
        item_entries.append(
            {
                "item_id": item.get("item_id"),
                "workbench_item_id": _text((workbench_meta or {}).get("workbench_item_id")),
                "stable_item_key": item.get("stable_item_key"),
                "source_manifest_id": item.get("source_manifest_id"),
                "source_record_id": item.get("source_record_id"),
                "item_type": item_type,
                "claim_text": item.get("claim_text"),
                "source_doc_id": item.get("source_doc_id"),
                "source_doc_type": item.get("source_doc_type"),
                "review_status": item.get("review_status"),
                "max_execution_class": item.get("max_execution_class"),
                "quality_flags": quality_flags,
                "candidate_executable_pending_review": "candidate_executable_pending_review" in quality_flags,
                "normalization_status": item.get("normalization_status"),
                "unresolved_terms": unresolved_terms,
                "subject": subject if isinstance(subject, dict) else {},
                "source_type_counts": _source_type_counts(source_refs),
                "source_refs": source_refs,
                "capsules": [_capsule_review_summary(capsule) for capsule in item_capsules],
                "review_lane": lane,
                "drift_guard": {
                    "collection_id": item.get("collection_id"),
                    "source_manifest_id": item.get("source_manifest_id"),
                    "item_id": item.get("item_id"),
                    "stable_item_key": item.get("stable_item_key"),
                    "item_hash": item.get("item_hash"),
                    "source_refs_hash": item.get("source_refs_hash"),
                    "stale": bool(item.get("stale")),
                },
            }
        )
    return {
        "collection": {
            "collection_id": collection.get("collection_id"),
            "collection_name": collection.get("collection_name"),
            "status": collection.get("status"),
            "domain": collection.get("domain"),
            "knowledge_scope": collection.get("knowledge_scope"),
            "source_manifest_id": source_summary.get("source_manifest_id") or _first_non_empty(items, "source_manifest_id"),
            "content_hash": collection.get("content_hash"),
            "stale": bool(collection.get("stale")),
            "item_count": len(items),
            "capsule_count": len(capsules),
            "items_by_review_status": _count_by(items, "review_status"),
            "items_by_execution_class": _count_by(items, "max_execution_class"),
            "capsules_by_review_status": _count_by(capsules, "review_status"),
            "source_summary": source_summary,
        },
        "grouped_item_counts": grouped_counts,
        "items": item_entries,
    }


def render_reviewer_pack_markdown(pack: dict[str, Any]) -> str:
    collection = pack.get("collection") or {}
    lines = [
        "# Knowledge Asset v3a-1b2 Reviewer Pack",
        "",
        f"- collection_id: `{collection.get('collection_id')}`",
        f"- source_manifest_id: `{collection.get('source_manifest_id')}`",
        f"- status: `{collection.get('status')}`",
        f"- item_count: `{collection.get('item_count')}`",
        f"- capsule_count: `{collection.get('capsule_count')}`",
        f"- items_by_review_status: `{dumps_json(collection.get('items_by_review_status') or {})}`",
        f"- items_by_execution_class: `{dumps_json(collection.get('items_by_execution_class') or {})}`",
        "",
        "Items remain `support_only`; approving them does not publish runtime rules.",
        "Support-only approval does not require normalization to be complete.",
        "",
    ]
    items = sorted(
        pack.get("items") or [],
        key=lambda item: (
            _text(item.get("review_lane")),
            _text(item.get("item_type")),
            _text(item.get("item_id")),
        ),
    )
    current_group: tuple[str, str] | None = None
    for item in items:
        group = (_text(item.get("review_lane")), _text(item.get("item_type")))
        if group != current_group:
            lines.extend(["", f"## {group[0]} / {group[1]}", ""])
            current_group = group
        source_type_counts = item.get("source_type_counts") or {}
        unresolved_terms = item.get("unresolved_terms") or []
        quotes = [
            _shorten(_text(ref.get("quote_text")), 160)
            for ref in item.get("source_refs") or []
            if isinstance(ref, dict) and _text(ref.get("quote_text"))
        ][:2]
        lines.extend(
            [
                f"### `{item.get('item_id')}`",
                "",
                f"- review_status: `{item.get('review_status')}`",
                f"- max_execution_class: `{item.get('max_execution_class')}`",
                f"- candidate_executable_pending_review: `{item.get('candidate_executable_pending_review')}`",
                f"- normalization_status: `{item.get('normalization_status')}`",
                f"- unresolved_terms: `{dumps_json(unresolved_terms)}`",
                f"- source_doc_type: `{item.get('source_doc_type')}`",
                f"- source_type_counts: `{dumps_json(source_type_counts)}`",
                f"- item_hash: `{(item.get('drift_guard') or {}).get('item_hash')}`",
                f"- source_refs_hash: `{(item.get('drift_guard') or {}).get('source_refs_hash')}`",
                f"- stale: `{(item.get('drift_guard') or {}).get('stale')}`",
                "",
                _shorten(_text(item.get("claim_text")), 240),
                "",
            ]
        )
        if quotes:
            lines.append("Evidence snippets:")
            for quote in quotes:
                lines.append(f"- {quote}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_evidence_repair_pack(
    unimportable_records: list[dict[str, Any]],
    *,
    canonical_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    canonical_by_stable_key = {
        _text(record.get("stable_item_key")): record
        for record in canonical_records or []
        if _text(record.get("stable_item_key"))
    }
    items: list[dict[str, Any]] = []
    for record in unimportable_records:
        stable_key = _text(record.get("stable_item_key"))
        canonical = canonical_by_stable_key.get(stable_key, {})
        raw_payload = record.get("raw_payload") if isinstance(record.get("raw_payload"), dict) else None
        if raw_payload is None:
            raw_payload = canonical.get("raw_payload") if isinstance(canonical.get("raw_payload"), dict) else {}
        item_type = _text(record.get("item_type_hint") or canonical.get("item_type_hint") or "other")
        source_file = _text(record.get("source_file") or (raw_payload or {}).get("relative_path"))
        items.append(
            {
                "source_file": source_file,
                "item_type_hint": item_type,
                "source_record_id": _text(record.get("source_record_id") or canonical.get("source_record_id")),
                "stable_item_key": stable_key or _text(canonical.get("stable_item_key")),
                "claim_text": _text(record.get("claim_text") or canonical.get("claim_text")),
                "reason": _text(record.get("reason") or "unknown"),
                "priority": "higher" if item_type in {"dose", "conditional_indication"} else "normal",
                "suggested_evidence_repair_action": _repair_action_for_item_type(item_type),
                "raw_payload": raw_payload or {},
                "raw_payload_available": bool(raw_payload),
            }
        )
    return {
        "record_count": len(items),
        "items_by_reason": _count_by(items, "reason"),
        "items_by_type": _count_by(items, "item_type_hint"),
        "items_by_priority": _count_by(items, "priority"),
        "items": sorted(
            items,
            key=lambda item: (
                _text(item.get("source_file")),
                _text(item.get("item_type_hint")),
                _text(item.get("source_record_id")),
            ),
        ),
        "writes_db": False,
    }


def render_evidence_repair_pack_markdown(pack: dict[str, Any]) -> str:
    lines = [
        "# Knowledge Asset v3a-1b2 Evidence Repair Pack",
        "",
        f"- record_count: `{pack.get('record_count')}`",
        f"- items_by_type: `{dumps_json(pack.get('items_by_type') or {})}`",
        f"- items_by_reason: `{dumps_json(pack.get('items_by_reason') or {})}`",
        f"- writes_db: `{pack.get('writes_db')}`",
        "",
    ]
    current_group: tuple[str, str] | None = None
    for item in pack.get("items") or []:
        group = (_text(item.get("source_file")), _text(item.get("item_type_hint")))
        if group != current_group:
            lines.extend(["", f"## {group[0]} / {group[1]}", ""])
            current_group = group
        lines.extend(
            [
                f"### `{item.get('source_record_id')}`",
                "",
                f"- reason: `{item.get('reason')}`",
                f"- priority: `{item.get('priority')}`",
                f"- raw_payload_available: `{item.get('raw_payload_available')}`",
                f"- action: {item.get('suggested_evidence_repair_action')}",
                "",
                _shorten(_text(item.get("claim_text")), 240),
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def apply_knowledge_item_review_decisions(
    conn: Any,
    decision_pack: dict[str, Any],
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    collection_id = _text(decision_pack.get("collection_id"))
    source_manifest_id = _text(decision_pack.get("source_manifest_id"))
    reviewer_user_id = _text(decision_pack.get("reviewer_user_id") or "system")
    decisions = decision_pack.get("decisions") if isinstance(decision_pack.get("decisions"), list) else []
    now = utc_now_iso()
    report: dict[str, Any] = {
        "dry_run": dry_run,
        "collection_id": collection_id,
        "source_manifest_id": source_manifest_id,
        "reviewer_user_id": reviewer_user_id,
        "applied": [],
        "would_apply": [],
        "blocked": [],
        "skipped": [],
        "rule_assets_written": 0,
        "rule_collections_written": 0,
    }
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,))
    if not collection:
        for decision in decisions:
            _block_review_decision(report, decision, "collection_missing")
        _finalize_review_report_counts(report)
        return report
    source_summary = loads_json(collection.get("source_summary_json"), {})
    collection_manifest = _text(source_summary.get("source_manifest_id") or source_manifest_id)
    if source_manifest_id and collection_manifest and source_manifest_id != collection_manifest:
        for decision in decisions:
            _block_review_decision(report, decision, "source_manifest_mismatch")
        _finalize_review_report_counts(report)
        return report

    for decision in decisions:
        item_id = _text(decision.get("item_id") if isinstance(decision, dict) else "")
        if not isinstance(decision, dict):
            _block_review_decision(report, {"item_id": item_id}, "decision_not_object")
            continue
        desired_status = _text(decision.get("decision"))
        if desired_status not in {"approved", "rejected", "needs_revision"}:
            _block_review_decision(report, decision, f"decision_unsupported:{desired_status or '<missing>'}")
            continue
        item = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id = %s", (item_id,))
        if not item:
            _block_review_decision(report, decision, "item_missing")
            continue
        repair_stale_authorized = False
        if item.get("stale"):
            from app.services.document_distillation_repair_service import repair_review_authorized

            repair_stale_authorized = repair_review_authorized(conn, item)
        block_reason = _review_decision_drift_reason(
            item,
            decision,
            collection_id,
            source_manifest_id,
            repair_stale_authorized=repair_stale_authorized,
        )
        if block_reason:
            _block_review_decision(report, decision, block_reason)
            continue
        capsules = load_capsules_for_item(conn, item)
        expected_capsule_ids = [_text(value) for value in loads_json(item.get("evidence_capsule_ids_json"), []) if _text(value)]
        if len(capsules) != len(expected_capsule_ids):
            _block_review_decision(report, decision, "capsule_missing")
            continue

        if desired_status == "approved":
            blocked_statuses = sorted(
                {
                    _text(capsule.get("review_status") or "pending")
                    for capsule in capsules
                    if _text(capsule.get("review_status") or "pending") in {"rejected", "needs_revision"}
                }
            )
            if blocked_statuses:
                _block_review_decision(report, decision, f"capsule_status_blocks_item:{','.join(blocked_statuses)}")
                continue
            prospective_capsules = []
            for capsule in capsules:
                row = dict(capsule)
                if _text(row.get("review_status") or "pending") == "pending":
                    row["review_status"] = "approved"
                prospective_capsules.append(row)
            prospective_item = dict(item)
            prospective_item["review_status"] = "approved"
            validation = validate_knowledge_item_row(prospective_item, prospective_capsules)
            if validation.errors:
                _block_review_decision(report, decision, ";".join(validation.errors))
                continue
            if not dry_run:
                capsule_decision_json = dumps_json(
                    {
                        "decision": "approved",
                        "item_id": item_id,
                        "reviewer_user_id": reviewer_user_id,
                        "reviewed_at": now,
                        "review_note": _text(decision.get("review_note")),
                    }
                )
                execute(
                    conn,
                    """
                    UPDATE evidence_capsules
                    SET review_status = 'approved',
                        reviewer_user_id = %s,
                        reviewed_at = %s,
                        review_note = %s,
                        review_decision_json = %s,
                        updated_at = %s
                    WHERE capsule_id = ANY(%s)
                      AND review_status = 'pending'
                    """,
                    (
                        reviewer_user_id,
                        now,
                        _text(decision.get("review_note")),
                        capsule_decision_json,
                        now,
                        expected_capsule_ids,
                    ),
                )

        decision_json = dumps_json(
            {
                "decision": desired_status,
                "reviewer_user_id": reviewer_user_id,
                "reviewed_at": now,
                "review_note": _text(decision.get("review_note")),
                "expected_item_hash": _text(decision.get("expected_item_hash")),
                "expected_source_refs_hash": _text(decision.get("expected_source_refs_hash")),
            }
        )
        if not dry_run:
            execute(
                conn,
                """
                UPDATE knowledge_items
                SET review_status = %s,
                    reviewer_user_id = %s,
                    reviewed_at = %s,
                    review_note = %s,
                    review_decision_json = %s,
                    updated_at = %s
                WHERE item_id = %s
                """,
                (
                    desired_status,
                    reviewer_user_id,
                    now,
                    _text(decision.get("review_note")),
                    decision_json,
                    now,
                    item_id,
                ),
            )
            report["applied"].append({"item_id": item_id, "decision": desired_status})
        else:
            report["would_apply"].append({"item_id": item_id, "decision": desired_status})
    _finalize_review_report_counts(report)
    return report


def _review_lane(item_type: str) -> str:
    if item_type in {"ddi", "dose", "admin", "policy_constraint"}:
        return "candidate_rule_review"
    if item_type in {"conditional_indication", "recommendation"}:
        return "conditional_or_recommendation_review"
    return "support_material_review"


def _source_type_counts(source_refs: Any) -> dict[str, int]:
    refs = source_refs if isinstance(source_refs, list) else []
    counts: dict[str, int] = {}
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        value = _text(ref.get("source_type") or "<missing>")
        counts[value] = counts.get(value, 0) + 1
    return counts


def _capsule_review_summary(capsule: dict[str, Any]) -> dict[str, Any]:
    return {
        "capsule_id": capsule.get("capsule_id"),
        "review_status": capsule.get("review_status"),
        "extraction_status": capsule.get("extraction_status"),
        "source_doc_id": capsule.get("source_doc_id"),
        "source_doc_type": capsule.get("source_doc_type"),
        "source_title": capsule.get("source_title"),
        "source_chunk_id": capsule.get("source_chunk_id"),
        "page_no": capsule.get("page_no"),
        "section": capsule.get("section"),
        "owner_type": capsule.get("owner_type"),
        "owner_id": capsule.get("owner_id"),
        "paragraph_id": capsule.get("paragraph_id"),
        "source_type": capsule.get("source_type"),
        "retrieval_score": capsule.get("retrieval_score"),
        "quote_hash": capsule.get("quote_hash"),
        "quote_text": capsule.get("quote_text"),
    }


def _first_non_empty(rows: list[dict[str, Any]], key: str) -> str:
    for row in rows:
        value = _text(row.get(key))
        if value:
            return value
    return ""


def _shorten(value: str, limit: int) -> str:
    value = " ".join(value.split())
    if len(value) <= limit:
        return value
    return value[: max(limit - 1, 0)].rstrip() + "…"


def _repair_action_for_item_type(item_type: str) -> str:
    if item_type in {"dose", "conditional_indication"}:
        return "High priority: recover complete source_refs from the original document before re-running the v3a-1b1 importer."
    if item_type == "definition":
        return "Support material: add complete source_refs before import if this definition should be reviewer-visible."
    return "Add complete source_refs, then re-run the v3a-1b1 importer; do not insert directly into DB."


def _block_review_decision(report: dict[str, Any], decision: dict[str, Any], reason: str) -> None:
    report["blocked"].append(
        {
            "item_id": _text(decision.get("item_id")),
            "decision": _text(decision.get("decision")),
            "reason": reason,
        }
    )


def _finalize_review_report_counts(report: dict[str, Any]) -> None:
    report["applied_count"] = len(report.get("applied") or [])
    report["would_apply_count"] = len(report.get("would_apply") or [])
    report["blocked_count"] = len(report.get("blocked") or [])
    report["skipped_count"] = len(report.get("skipped") or [])


def _review_decision_drift_reason(
    item: dict[str, Any],
    decision: dict[str, Any],
    collection_id: str,
    source_manifest_id: str,
    *,
    repair_stale_authorized: bool = False,
) -> str:
    if _text(item.get("collection_id")) != collection_id:
        return "collection_mismatch"
    if source_manifest_id and _text(item.get("source_manifest_id")) != source_manifest_id:
        return "source_manifest_mismatch"
    if item.get("stale") and not repair_stale_authorized:
        return "item_stale"
    expected_item_hash = _text(decision.get("expected_item_hash"))
    if expected_item_hash and expected_item_hash != _text(item.get("item_hash")):
        return "item_hash_mismatch"
    expected_source_refs_hash = _text(decision.get("expected_source_refs_hash"))
    if expected_source_refs_hash and expected_source_refs_hash != _text(item.get("source_refs_hash")):
        return "source_refs_hash_mismatch"
    return ""


def _capsules_for_fixture_item(
    *,
    collection_id: str,
    item: dict[str, Any],
    source_docs: dict[str, dict[str, Any]],
    now: str,
) -> list[dict[str, Any]]:
    capsules: list[dict[str, Any]] = []
    for index, ref in enumerate(item.get("source_refs") or []):
        if not isinstance(ref, dict):
            continue
        source_doc_id = _text(ref.get("doc_id") or item.get("source_doc_id"))
        source_doc = source_docs.get(source_doc_id, {})
        capsule_id = _stable_id("capsule", collection_id, _text(item.get("item_id")), str(index))
        capsules.append(
            {
                "capsule_id": capsule_id,
                "collection_id": collection_id,
                "source_doc_id": source_doc_id,
                "source_doc_type": _text(source_doc.get("source_doc_type") or item.get("source_doc_type") or "other"),
                "source_title": _text(source_doc.get("title")),
                "page_no": ref.get("page_no") if isinstance(ref.get("page_no"), int) else None,
                "section": _text(ref.get("section")),
                "source_chunk_id": _text(ref.get("source_chunk_id")),
                "quote_text": _text(ref.get("quote_text")),
                "quote_hash": _text(ref.get("quote_hash")),
                "evidence_grade": _text(item.get("evidence_grade")),
                "detected_topics_json": dumps_json({"item_id": item.get("item_id"), "item_type": item.get("item_type")}),
                "extraction_status": "ok",
                "review_status": "approved",
                "quality_flags_json": dumps_json([]),
                "created_at": now,
                "updated_at": now,
            }
        )
    return capsules


def _item_row_for_fixture(
    *,
    collection_id: str,
    item: dict[str, Any],
    capsules: list[dict[str, Any]],
    now: str,
) -> dict[str, Any]:
    source_refs = [source_ref_from_capsule(capsule) for capsule in capsules]
    subject = item.get("subject") if isinstance(item.get("subject"), dict) else {}
    row = {
        "item_id": _text(item.get("item_id")),
        "collection_id": collection_id,
        "source_doc_id": _text(item.get("source_doc_id")),
        "domain": "pharmacy",
        "knowledge_scope": "ppi_medication_review",
        "source_doc_type": _source_doc_type_for_item(capsules),
        "evidence_capsule_ids_json": dumps_json([capsule["capsule_id"] for capsule in capsules]),
        "item_type": _text(item.get("item_type")),
        "subject_json": dumps_json(subject),
        "claim_text": _text(item.get("title") or item.get("claim_text")),
        "normalized_payload_json": dumps_json(item.get("normalized_payload") or {}),
        "applicability_json": dumps_json(item.get("applicability") or {}),
        "condition_expression_json": dumps_json(item.get("condition_expression") or {}),
        "required_facts_json": dumps_json(item.get("required_facts") or []),
        "evidence_grade": _text(item.get("evidence_grade")),
        "alert_level": _text(item.get("alert_level")),
        "source_refs_json": dumps_json(source_refs),
        "source_refs_hash": canonical_hash(source_refs),
        "max_execution_class": _text(item.get("max_execution_class")),
        "usage_tags_json": dumps_json(item.get("usage_tags") or []),
        "runtime_projection_json": dumps_json({}),
        "capability_match_json": dumps_json({}),
        "intended_consumers_json": dumps_json(["ppi_prescription_review_engine"]),
        "review_status": "approved",
        "quality_flags_json": dumps_json([]),
        "normalization_status": _normalization_status(subject),
        "stale": False,
        "created_at": now,
        "updated_at": now,
    }
    row["item_hash"] = compute_item_hash(row)
    return row


def _normalization_map_sha256(path: str | Path | None) -> str | None:
    if not path:
        return None
    payload = load_json(path)
    if isinstance(payload, dict) and _text(payload.get("normalization_map_sha256")):
        return _text(payload["normalization_map_sha256"])
    return canonical_hash(payload)


def _unimportable_record(record: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "reason": reason,
        "source_authority": _text(record.get("source_authority")),
        "source_record_id": _text(record.get("source_record_id")),
        "stable_item_key": _text(record.get("stable_item_key")),
        "item_type_hint": _text(record.get("item_type_hint")),
        "claim_text": _text(record.get("claim_text")),
        "source_file": _text((record.get("raw_payload") or {}).get("relative_path")) if isinstance(record.get("raw_payload"), dict) else "",
        "raw_payload": copy.deepcopy(record.get("raw_payload") or {}) if isinstance(record.get("raw_payload"), dict) else {},
    }


def _missing_provenance_fields(ref: dict[str, Any]) -> list[str]:
    if not isinstance(ref, dict):
        return sorted(V3A1B1_REQUIRED_SOURCE_REF_FIELDS)
    missing = [field for field in sorted(V3A1B1_REQUIRED_SOURCE_REF_FIELDS) if not _text(ref.get(field))]
    quote = _text(ref.get("quote_text"))
    if quote and _text(ref.get("quote_hash")) != quote_hash(quote) and "quote_hash" not in missing:
        missing.append("quote_hash_mismatch")
    return missing


def _workbench_source_summary(
    *,
    manifest: dict[str, Any],
    quality: dict[str, Any],
    receipt: dict[str, Any],
    decisions_payload: dict[str, Any],
    source_authority: str,
    source_doc_type_db: str,
    source_manifest_id: str,
    run_path: Path,
) -> dict[str, Any]:
    source_id = _text(manifest.get("source_id"))
    return {
        "source_id": source_id,
        "source_authority": source_authority,
        "source_manifest_id": source_manifest_id,
        "source_doc_type": _text(manifest.get("source_doc_type") or quality.get("source_doc_type")),
        "source_doc_type_db": source_doc_type_db,
        "source_title": _text(manifest.get("source_title") or quality.get("source_title") or manifest.get("source_document")),
        "source_packet_hash": _text(manifest.get("source_packet_hash")),
        "prompt_hash": _text(manifest.get("prompt_hash")),
        "raw_output_hash": _text(receipt.get("raw_output_hash") or quality.get("raw_output_hash")),
        "distillation_output_hash": _text(receipt.get("distillation_output_hash") or quality.get("distillation_output_hash")),
        "unit_call_set_hash": _text(receipt.get("unit_call_set_hash") or quality.get("unit_call_set_hash")),
        "distiller_session_id": _text(receipt.get("distiller_session_id") or receipt.get("distillation_session_id")),
        "reviewer_session_id": _text(decisions_payload.get("reviewer_session_id")),
        "reviewer_id": _text(decisions_payload.get("reviewer_id")),
        "go_qualified": bool(quality.get("go_qualified")),
        "workbench_run_dir": _repo_relative_path(run_path),
        "single_document_real_run": bool(quality.get("single_document_real_run")),
        "cross_document_generality": bool(quality.get("cross_document_generality")),
        "raw_pdf_ingestion_proven": bool(quality.get("raw_pdf_ingestion_proven")),
        "parsed_item_count": quality.get("parsed_item_count"),
        "accepted_count": quality.get("accepted_count"),
        "revise_count": quality.get("revise_count"),
        "reject_count": quality.get("reject_count"),
        "workbench_item_type_counts": quality.get("item_type_counts") or {},
    }


def _capsules_for_workbench_item(
    *,
    collection_id: str,
    item: dict[str, Any],
    manifest: dict[str, Any],
    source_authority: str,
    source_doc_type_db: str,
    source_manifest_id: str,
    now: str,
) -> list[dict[str, Any]]:
    item_id = _db_item_id_for_workbench_item(source_manifest_id, _text(item.get("stable_item_key")))
    source_id = _text(manifest.get("source_id"))
    capsules: list[dict[str, Any]] = []
    for index, ref in enumerate(item.get("source_refs") or []):
        if not isinstance(ref, dict):
            continue
        if not source_ref_provenance_complete(ref):
            raise ValueError(f"source_ref_incomplete:{item_id}:{index}:{','.join(_missing_provenance_fields(ref))}")
        capsule_id = _stable_id("capsule", collection_id, item_id, str(index), _text(ref.get("quote_hash")))
        capsules.append(
            {
                "capsule_id": capsule_id,
                "collection_id": collection_id,
                "source_doc_id": _text(ref.get("doc_id") or manifest.get("source_doc_id") or source_id),
                "source_doc_type": source_doc_type_db,
                "source_title": _text(ref.get("doc_title") or manifest.get("source_title") or manifest.get("source_document")),
                "page_no": _int_or_none(ref.get("page_no")),
                "section": _text(ref.get("section")),
                "source_chunk_id": _text(ref.get("source_chunk_id")),
                "quote_text": _text(ref.get("quote_text")),
                "quote_hash": _text(ref.get("quote_hash")),
                "owner_type": _text(ref.get("owner_type")),
                "owner_id": _text(ref.get("owner_id")),
                "paragraph_id": _text(ref.get("paragraph_id")),
                "source_type": _text(ref.get("source_type")),
                "retrieval_score": ref.get("retrieval_score"),
                "evidence_grade": "",
                "detected_topics_json": dumps_json(
                    {
                        "source_authority": source_authority,
                        "source_manifest_id": source_manifest_id,
                        "source_id": source_id,
                        "workbench_item_id": _text(item.get("item_id")),
                        "workbench_item_type": _text(item.get("item_type")),
                        "db_item_type": _map_workbench_item_type_for_item(item),
                        "source_record_id": _text(item.get("source_record_id")),
                    }
                ),
                "extraction_status": "ok",
                "review_status": "pending",
                "quality_flags_json": dumps_json([]),
                "created_at": now,
                "updated_at": now,
            }
        )
    return capsules


def _item_row_for_workbench_item(
    *,
    collection_id: str,
    item: dict[str, Any],
    capsules: list[dict[str, Any]],
    manifest: dict[str, Any],
    quality: dict[str, Any],
    decision: dict[str, Any],
    source_authority: str,
    source_doc_type_db: str,
    source_manifest_id: str,
    now: str,
) -> dict[str, Any]:
    workbench_item_type = _text(item.get("item_type") or "other")
    db_item_type = _map_workbench_item_type_for_item(item)
    workbench_max_execution_class = _text(item.get("max_execution_class") or "support_only")
    source_id = _text(manifest.get("source_id"))
    stable_item_key = _text(item.get("stable_item_key"))
    original_refs = [ref for ref in item.get("source_refs") or [] if isinstance(ref, dict)]
    source_refs = [
        {
            **copy.deepcopy(ref),
            **source_ref_from_capsule(capsule),
        }
        for ref, capsule in zip(original_refs, capsules)
    ]
    subject = item.get("subject") if isinstance(item.get("subject"), dict) else {}
    normalized_payload = copy.deepcopy(item.get("normalized_payload") if isinstance(item.get("normalized_payload"), dict) else {})
    normalized_payload["_workbench"] = {
        "workbench_item_id": _text(item.get("item_id")),
        "workbench_item_type": workbench_item_type,
        "workbench_source_doc_type": _text(item.get("source_doc_type") or manifest.get("source_doc_type")),
        "workbench_max_execution_class": workbench_max_execution_class,
        "workbench_usage_tags": item.get("usage_tags") if isinstance(item.get("usage_tags"), list) else [],
        "workbench_proposed_outlets": item.get("proposed_outlets") if isinstance(item.get("proposed_outlets"), list) else [],
        "distillation_model_or_agent": quality.get("model_or_agent_used"),
        "reviewer_id": decision.get("reviewer_id"),
        "review_action": decision.get("action"),
        "original_statement_text": _text(decision.get("original_statement_text")),
        "revised_statement_text": _text(decision.get("revised_statement_text")),
        "reviewer_attested_source_support": bool(
            decision.get("reviewer_attested_source_support")
        ),
    }
    quality_flags: list[str] = []
    if workbench_max_execution_class == "executable":
        quality_flags.append("candidate_executable_pending_review")
    if db_item_type != workbench_item_type:
        quality_flags.append("workbench_type_mapped")
    if decision.get("action") == "revise":
        quality_flags.append("workbench_revise")
    if subject.get("unresolved_terms"):
        quality_flags.append("unresolved_terms")
    row = {
        "item_id": _db_item_id_for_workbench_item(source_manifest_id, stable_item_key),
        "collection_id": collection_id,
        "source_doc_id": _text(manifest.get("source_doc_id") or source_id),
        "source_authority": source_authority,
        "source_manifest_id": source_manifest_id,
        "source_record_id": _text(item.get("source_record_id")),
        "stable_item_key": stable_item_key,
        "identity_quality": "source_record_id",
        "domain": "clinical",
        "knowledge_scope": "document_distillation",
        "source_doc_type": source_doc_type_db,
        "evidence_capsule_ids_json": dumps_json([capsule["capsule_id"] for capsule in capsules]),
        "item_type": db_item_type,
        "subject_json": dumps_json(subject),
        "claim_text": _text(item.get("claim_text")),
        "normalized_payload_json": dumps_json(normalized_payload),
        "applicability_json": dumps_json({}),
        "condition_expression_json": dumps_json(item.get("condition_expression") if isinstance(item.get("condition_expression"), dict) else {}),
        "required_facts_json": dumps_json(item.get("required_facts") if isinstance(item.get("required_facts"), list) else []),
        "evidence_grade": "",
        "alert_level": "",
        "source_refs_json": dumps_json(source_refs),
        "source_refs_hash": canonical_hash(source_refs),
        "max_execution_class": cap_workbench_max_execution_class(workbench_item_type, db_item_type, workbench_max_execution_class),
        "usage_tags_json": dumps_json(_allowed_workbench_usage_tags(item, db_item_type)),
        "runtime_projection_json": dumps_json({}),
        "capability_match_json": dumps_json({}),
        "intended_consumers_json": dumps_json([]),
        "review_status": "pending",
        "quality_flags_json": dumps_json(sorted(set(quality_flags))),
        "normalization_status": _normalization_status(subject),
        "stale": False,
        "created_at": now,
        "updated_at": now,
        "review_decision_json": dumps_json(
            {
                "source": "document_distillation_workbench",
                "workbench_item_id": _text(item.get("item_id")),
                "workbench_item_type": workbench_item_type,
                "workbench_source_doc_type": _text(item.get("source_doc_type") or manifest.get("source_doc_type")),
                "action": _text(decision.get("action")),
                "original_statement_text": _text(
                    decision.get("original_statement_text")
                ),
                "revised_statement_text": _text(
                    decision.get("revised_statement_text")
                ),
                "final_statement_text": _text(
                    decision.get("final_statement_text")
                    or item.get("claim_text")
                ),
                "reviewer_attested_source_support": bool(
                    decision.get("reviewer_attested_source_support")
                ),
                "evidence_support": _text(decision.get("evidence_support")),
                "medical_usefulness": _text(decision.get("medical_usefulness")),
                "outlet_correctness": _text(decision.get("outlet_correctness")),
                "field_quality": _text(decision.get("field_quality")),
                "reviewer_id": _text(decision.get("reviewer_id")),
                "reviewed_at": _text(decision.get("reviewed_at")),
                "review_independent_from_distiller": bool(decision.get("review_independent_from_distiller")),
                "review_note": _text(decision.get("review_note")),
            }
        ),
    }
    row["item_hash"] = compute_item_hash(row)
    return row


def _allowed_workbench_usage_tags(item: dict[str, Any], db_item_type: str) -> list[str]:
    proposed = {_text(value) for value in item.get("proposed_outlets") or [] if _text(value)}
    usage = {_text(value) for value in item.get("usage_tags") or [] if _text(value)}
    tags: set[str] = set()
    if "structured_rag" in proposed or "structured_rag" in usage:
        tags.add("structured_rag")
    if "source_rag_only" in proposed or "source_rag" in usage or "source_rag_only" in usage:
        tags.add("source_rag")
    if db_item_type == "definition":
        tags.add("definition")
    if "checklist" in usage or "checklist_candidate" in proposed:
        tags.add("checklist")
    return sorted(tags)


def _map_workbench_item_type_for_item(item: dict[str, Any]) -> str:
    workbench_item_type = _text(item.get("item_type"))
    if workbench_item_type != "ddi":
        return map_workbench_item_type(workbench_item_type)
    payload = item.get("normalized_payload") if isinstance(item.get("normalized_payload"), dict) else {}
    projection = payload.get("engine_projection") if isinstance(payload.get("engine_projection"), dict) else {}
    if projection and _text(projection.get("drug")) and not (ENGINE_REQUIRED_DDI_FIELDS - set(projection)):
        return "ddi"
    # DB item_type='ddi' is currently coupled to engine projection validation.
    # Workbench DDI-shaped narrative items stay support material until a later
    # compiler can split/normalize them into engine-ready DDI rows.
    return "recommendation"


# ─── narrow surface for the merge materializer ───────────────────────
#
# 合并发布 builds one collection from several already-saved target results, so it
# cannot use `import_workbench_run_to_knowledge_staging` (single run directory,
# single accepted-item mapping). It still must build *exactly* the same kind of
# rows, so the row-shape rules stay here and are exported rather than copied.


def db_item_type_for_workbench_item(item: dict[str, Any]) -> str:
    """The DB `item_type` a workbench/target candidate is allowed to become."""
    return _map_workbench_item_type_for_item(item)


def normalization_status_for_subject(subject: dict[str, Any]) -> str:
    return _normalization_status(subject if isinstance(subject, dict) else {})


def allowed_workbench_usage_tags(item: dict[str, Any], db_item_type: str) -> list[str]:
    return _allowed_workbench_usage_tags(item, db_item_type)


def upsert_evidence_capsule_row(conn: Any, capsule: dict[str, Any]) -> None:
    _upsert_capsule(conn, capsule)


def upsert_knowledge_item_row(conn: Any, item: dict[str, Any]) -> None:
    _upsert_item(conn, item)


def _workbench_collection_id(source_manifest_id: str) -> str:
    digest = source_manifest_id.split(":", 1)[-1][:24]
    return f"knowledge-v3b1b-{digest}"


def _db_item_id_for_workbench_item(source_manifest_id: str, stable_item_key: str) -> str:
    return "workbench_item_" + hashlib.sha256(f"{source_manifest_id}|{stable_item_key}".encode("utf-8")).hexdigest()[:32]


def _repo_relative_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(workbench.ROOT).as_posix()
    except ValueError:
        return str(path)


def _git_tracked_files_under(path: Path) -> list[str]:
    try:
        relative = path.resolve().relative_to(workbench.ROOT).as_posix()
    except ValueError:
        return []
    result = subprocess.run(
        ["git", "ls-files", f"{relative}/*"],
        cwd=str(workbench.ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"git_ls_files_failed:{result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    text = _text(value)
    if text.isdigit():
        return int(text)
    return None


def _source_summary(
    manifest: dict[str, Any],
    adapter_result: dict[str, Any],
    imported_count: int,
    skipped_count: int,
) -> dict[str, Any]:
    total = int(adapter_result.get("canonical_record_count") or 0)
    per_file_coverage = _per_file_importable_coverage(adapter_result.get("canonical_records") or [])
    return {
        "source_authority": manifest.get("source_authority"),
        "source_manifest_id": manifest.get("source_manifest_id"),
        "source_sha256": manifest.get("source_sha256"),
        "schema_fingerprint": manifest.get("schema_fingerprint"),
        "normalization_map_sha256": manifest.get("normalization_map_sha256"),
        "stable_identity_scheme_version": manifest.get("stable_identity_scheme_version"),
        "canonical_record_count": total,
        "imported_item_count": imported_count,
        "skipped_unimportable_count": skipped_count,
        "source_ref_coverage": imported_count / total if total else 0.0,
        "per_file_source_ref_coverage": per_file_coverage,
        "per_file_canonical_record_counts": adapter_result.get("per_file_canonical_record_counts") or {},
    }


def _per_file_importable_coverage(records: list[dict[str, Any]]) -> dict[str, float]:
    totals: dict[str, int] = {}
    importable: dict[str, int] = {}
    for record in records:
        raw_payload = record.get("raw_payload") if isinstance(record.get("raw_payload"), dict) else {}
        relative_path = _text(raw_payload.get("relative_path") or "<unknown>")
        totals[relative_path] = totals.get(relative_path, 0) + 1
        refs = record.get("source_refs") if isinstance(record.get("source_refs"), list) else []
        if source_refs_provenance_complete(refs):
            importable[relative_path] = importable.get(relative_path, 0) + 1
    return {key: importable.get(key, 0) / total if total else 0.0 for key, total in sorted(totals.items())}


def _staging_collection_id(source_manifest_id: str) -> str:
    digest = source_manifest_id.split(":", 1)[-1][:24]
    return f"knowledge-v3a1b1-{digest}"


def _capsules_for_canonical_record(
    *,
    collection_id: str,
    record: dict[str, Any],
    now: str,
) -> list[dict[str, Any]]:
    item_id = _text(record.get("versioned_item_id_candidate"))
    capsules: list[dict[str, Any]] = []
    for index, ref in enumerate(record.get("source_refs") or []):
        capsule_id = _stable_id("capsule", collection_id, item_id, str(index), _text(ref.get("quote_hash")))
        capsules.append(
            {
                "capsule_id": capsule_id,
                "collection_id": collection_id,
                "source_doc_id": _text(ref.get("doc_id")),
                "source_doc_type": _text(record.get("source_doc_type") or "other"),
                "source_title": _text(ref.get("doc_title")),
                "page_no": ref.get("page_no") if isinstance(ref.get("page_no"), int) else None,
                "section": _text(ref.get("section")),
                "source_chunk_id": _text(ref.get("source_chunk_id")),
                "quote_text": _text(ref.get("quote_text")),
                "quote_hash": _text(ref.get("quote_hash")),
                "owner_type": _text(ref.get("owner_type")),
                "owner_id": _text(ref.get("owner_id")),
                "paragraph_id": _text(ref.get("paragraph_id")),
                "source_type": _text(ref.get("source_type")),
                "retrieval_score": ref.get("retrieval_score"),
                "evidence_grade": "",
                "detected_topics_json": dumps_json(
                    {
                        "item_id": item_id,
                        "item_type": _text(record.get("item_type_hint")),
                        "source_record_id": _text(record.get("source_record_id")),
                    }
                ),
                "extraction_status": "ok",
                "review_status": "pending",
                "quality_flags_json": dumps_json([]),
                "created_at": now,
                "updated_at": now,
            }
        )
    return capsules


def _item_row_for_canonical_record(
    *,
    collection_id: str,
    record: dict[str, Any],
    capsules: list[dict[str, Any]],
    manifest: dict[str, Any],
    now: str,
) -> dict[str, Any]:
    source_refs = [dict(ref) for ref in record.get("source_refs") or []]
    normalization = record.get("normalization") if isinstance(record.get("normalization"), dict) else {}
    subject = normalization.get("subject") if isinstance(normalization.get("subject"), dict) else {}
    payload = record.get("raw_payload", {}).get("payload", {}) if isinstance(record.get("raw_payload"), dict) else {}
    item_type = _text(record.get("item_type_hint") or "other")
    usage_tags = ["definition"] if item_type == "definition" else []
    quality_flags: list[str] = []
    if item_type in {"ddi", "dose", "admin", "policy_constraint"}:
        quality_flags.append("candidate_executable_pending_review")
    if subject.get("unresolved_terms"):
        quality_flags.append("unresolved_terms")
    row = {
        "item_id": _text(record.get("versioned_item_id_candidate")),
        "collection_id": collection_id,
        "source_doc_id": _text(record.get("source_doc_id")),
        "source_authority": _text(record.get("source_authority")),
        "source_manifest_id": _text(manifest.get("source_manifest_id")),
        "source_record_id": _text(record.get("source_record_id")),
        "stable_item_key": _text(record.get("stable_item_key")),
        "identity_quality": _text(record.get("identity_quality") or "source_record_id"),
        "domain": "pharmacy",
        "knowledge_scope": "ppi_medication_review",
        "source_doc_type": _text(record.get("source_doc_type") or "other"),
        "evidence_capsule_ids_json": dumps_json([capsule["capsule_id"] for capsule in capsules]),
        "item_type": item_type,
        "subject_json": dumps_json(subject),
        "claim_text": _text(record.get("claim_text")),
        "normalized_payload_json": dumps_json(payload if isinstance(payload, dict) else {}),
        "applicability_json": dumps_json({}),
        "condition_expression_json": dumps_json({}),
        "required_facts_json": dumps_json([]),
        "evidence_grade": "",
        "alert_level": "",
        "source_refs_json": dumps_json(source_refs),
        "source_refs_hash": canonical_hash(source_refs),
        "max_execution_class": "support_only",
        "usage_tags_json": dumps_json(usage_tags),
        "runtime_projection_json": dumps_json({}),
        "capability_match_json": dumps_json({}),
        "intended_consumers_json": dumps_json([]),
        "review_status": "pending",
        "quality_flags_json": dumps_json(sorted(set(quality_flags))),
        "normalization_status": _text(normalization.get("normalization_status") or "partial"),
        "stale": False,
        "created_at": now,
        "updated_at": now,
    }
    row["item_hash"] = compute_item_hash(row)
    return row


def _insert_capsule(conn: Any, capsule: dict[str, Any]) -> None:
    execute(
        conn,
        """
        INSERT INTO evidence_capsules(
          capsule_id, collection_id, source_doc_id, source_doc_type, source_title,
          page_no, section, source_chunk_id, quote_text, quote_hash, evidence_grade,
          detected_topics_json, extraction_status, review_status, quality_flags_json,
          created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            capsule["capsule_id"],
            capsule["collection_id"],
            capsule["source_doc_id"],
            capsule["source_doc_type"],
            capsule["source_title"],
            capsule["page_no"],
            capsule["section"],
            capsule["source_chunk_id"],
            capsule["quote_text"],
            capsule["quote_hash"],
            capsule["evidence_grade"],
            capsule["detected_topics_json"],
            capsule["extraction_status"],
            capsule["review_status"],
            capsule["quality_flags_json"],
            capsule["created_at"],
            capsule["updated_at"],
        ),
    )


def _insert_item(conn: Any, item: dict[str, Any]) -> None:
    execute(
        conn,
        """
        INSERT INTO knowledge_items(
          item_id, collection_id, source_doc_id, domain, knowledge_scope, source_doc_type,
          evidence_capsule_ids_json, item_type, subject_json, claim_text,
          normalized_payload_json, applicability_json, condition_expression_json,
          required_facts_json, evidence_grade, alert_level, source_refs_json,
          source_refs_hash, item_hash, max_execution_class, usage_tags_json,
          runtime_projection_json, capability_match_json, intended_consumers_json,
          review_status, quality_flags_json, normalization_status, stale, created_at, updated_at
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
        """,
        (
            item["item_id"],
            item["collection_id"],
            item["source_doc_id"],
            item["domain"],
            item["knowledge_scope"],
            item["source_doc_type"],
            item["evidence_capsule_ids_json"],
            item["item_type"],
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
            item["max_execution_class"],
            item["usage_tags_json"],
            item["runtime_projection_json"],
            item["capability_match_json"],
            item["intended_consumers_json"],
            item["review_status"],
            item["quality_flags_json"],
            item["normalization_status"],
            item["stale"],
            item["created_at"],
            item["updated_at"],
        ),
    )


def _upsert_capsule(conn: Any, capsule: dict[str, Any]) -> None:
    execute(
        conn,
        """
        INSERT INTO evidence_capsules(
          capsule_id, collection_id, source_doc_id, source_doc_type, source_title,
          page_no, section, source_chunk_id, quote_text, quote_hash,
          owner_type, owner_id, paragraph_id, source_type, retrieval_score,
          evidence_grade, detected_topics_json, extraction_status, review_status,
          quality_flags_json, created_at, updated_at
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s
        )
        ON CONFLICT (capsule_id) DO UPDATE SET
          collection_id = EXCLUDED.collection_id,
          source_doc_id = EXCLUDED.source_doc_id,
          source_doc_type = EXCLUDED.source_doc_type,
          source_title = EXCLUDED.source_title,
          page_no = EXCLUDED.page_no,
          section = EXCLUDED.section,
          source_chunk_id = EXCLUDED.source_chunk_id,
          quote_text = EXCLUDED.quote_text,
          quote_hash = EXCLUDED.quote_hash,
          owner_type = EXCLUDED.owner_type,
          owner_id = EXCLUDED.owner_id,
          paragraph_id = EXCLUDED.paragraph_id,
          source_type = EXCLUDED.source_type,
          retrieval_score = EXCLUDED.retrieval_score,
          evidence_grade = EXCLUDED.evidence_grade,
          detected_topics_json = EXCLUDED.detected_topics_json,
          extraction_status = EXCLUDED.extraction_status,
          review_status = EXCLUDED.review_status,
          quality_flags_json = EXCLUDED.quality_flags_json,
          updated_at = EXCLUDED.updated_at
        """,
        (
            capsule["capsule_id"],
            capsule["collection_id"],
            capsule["source_doc_id"],
            capsule["source_doc_type"],
            capsule["source_title"],
            capsule["page_no"],
            capsule["section"],
            capsule["source_chunk_id"],
            capsule["quote_text"],
            capsule["quote_hash"],
            capsule["owner_type"],
            capsule["owner_id"],
            capsule["paragraph_id"],
            capsule["source_type"],
            capsule["retrieval_score"],
            capsule["evidence_grade"],
            capsule["detected_topics_json"],
            capsule["extraction_status"],
            capsule["review_status"],
            capsule["quality_flags_json"],
            capsule["created_at"],
            capsule["updated_at"],
        ),
    )


def _upsert_item(conn: Any, item: dict[str, Any]) -> None:
    execute(
        conn,
        """
        INSERT INTO knowledge_items(
          item_id, collection_id, source_doc_id, source_authority, source_manifest_id,
          source_record_id, stable_item_key, identity_quality, domain, knowledge_scope,
          source_doc_type, evidence_capsule_ids_json, item_type, subject_json, claim_text,
          normalized_payload_json, applicability_json, condition_expression_json,
          required_facts_json, evidence_grade, alert_level, source_refs_json,
          source_refs_hash, item_hash, max_execution_class, usage_tags_json,
          runtime_projection_json, capability_match_json, intended_consumers_json,
          review_status, quality_flags_json, normalization_status, stale, created_at, updated_at
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s
        )
        ON CONFLICT (item_id) DO UPDATE SET
          collection_id = EXCLUDED.collection_id,
          source_doc_id = EXCLUDED.source_doc_id,
          source_authority = EXCLUDED.source_authority,
          source_manifest_id = EXCLUDED.source_manifest_id,
          source_record_id = EXCLUDED.source_record_id,
          stable_item_key = EXCLUDED.stable_item_key,
          identity_quality = EXCLUDED.identity_quality,
          domain = EXCLUDED.domain,
          knowledge_scope = EXCLUDED.knowledge_scope,
          source_doc_type = EXCLUDED.source_doc_type,
          evidence_capsule_ids_json = EXCLUDED.evidence_capsule_ids_json,
          item_type = EXCLUDED.item_type,
          subject_json = EXCLUDED.subject_json,
          claim_text = EXCLUDED.claim_text,
          normalized_payload_json = EXCLUDED.normalized_payload_json,
          applicability_json = EXCLUDED.applicability_json,
          condition_expression_json = EXCLUDED.condition_expression_json,
          required_facts_json = EXCLUDED.required_facts_json,
          evidence_grade = EXCLUDED.evidence_grade,
          alert_level = EXCLUDED.alert_level,
          source_refs_json = EXCLUDED.source_refs_json,
          source_refs_hash = EXCLUDED.source_refs_hash,
          item_hash = EXCLUDED.item_hash,
          max_execution_class = EXCLUDED.max_execution_class,
          usage_tags_json = EXCLUDED.usage_tags_json,
          runtime_projection_json = EXCLUDED.runtime_projection_json,
          capability_match_json = EXCLUDED.capability_match_json,
          intended_consumers_json = EXCLUDED.intended_consumers_json,
          review_status = EXCLUDED.review_status,
          quality_flags_json = EXCLUDED.quality_flags_json,
          normalization_status = EXCLUDED.normalization_status,
          stale = EXCLUDED.stale,
          updated_at = EXCLUDED.updated_at
        """,
        (
            item["item_id"],
            item["collection_id"],
            item["source_doc_id"],
            item["source_authority"],
            item["source_manifest_id"],
            item["source_record_id"],
            item["stable_item_key"],
            item["identity_quality"],
            item["domain"],
            item["knowledge_scope"],
            item["source_doc_type"],
            item["evidence_capsule_ids_json"],
            item["item_type"],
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
            item["max_execution_class"],
            item["usage_tags_json"],
            item["runtime_projection_json"],
            item["capability_match_json"],
            item["intended_consumers_json"],
            item["review_status"],
            item["quality_flags_json"],
            item["normalization_status"],
            item["stale"],
            item["created_at"],
            item["updated_at"],
        ),
    )


def _ddi_catalog_entry(item: dict[str, Any]) -> dict[str, Any]:
    projection = ddi_engine_projection(item)
    source_refs = loads_json(item.get("source_refs_json"), item.get("source_refs") or [])
    aliases = [_text(value) for value in projection.get("aliases") or [] if _text(value)]
    drug = _text(projection.get("drug"))
    if drug and drug not in aliases:
        aliases.insert(0, drug)
    return {
        "drug": drug,
        "aliases": aliases,
        "severity": _text(projection.get("severity") or "medium"),
        "mechanism": _text(projection.get("mechanism")),
        "ppi_management": _text(projection.get("ppi_management")),
        "monitoring": _text(projection.get("monitoring")),
        "anchor_ppis": [_text(value) for value in projection.get("anchor_ppis") or [] if _text(value)],
        "applies_class_wide": bool(projection.get("applies_class_wide")),
        "source_refs": source_refs,
    }


def _ddi_rule_card(item: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    item_id = _text(item.get("item_id"))
    aliases = [_text(value) for value in entry.get("aliases") or [] if _text(value)]
    return {
        "rule_id": f"v3a1_{item_id}_rule",
        "rule_code": f"V3A1-DDI-{item_id}",
        "rule_name": _text(item.get("claim_text")) or "v3a1 DDI knowledge item",
        "capability_type": "medication_analysis",
        "scope": "case",
        "severity": _text(entry.get("severity") or "medium"),
        "dimension": "ddi",
        "runtime_enabled": True,
        "emits_finding": True,
        "rule_group": "ddi_pair_hit",
        "finding_suffix": item_id,
        "focus_terms": sorted(set(["PPI", "DDI", *aliases])),
        "evidence_fields": ["medications.raw_name", "diagnoses"],
        "evaluation": {
            "logic": "all",
            "conditions": [
                {
                    "op": "ddi_pair_in_catalog",
                    "args": {
                        "anchor_drug_class": "PPI",
                        "interacting_drugs": aliases,
                    },
                }
            ],
        },
        "evidence_grade": _text(item.get("evidence_grade") or "fixture"),
        "alert_level": _text(item.get("alert_level") or "warning"),
        "recommendation": {
            "action": "verify_interaction_management",
            "text": _text(entry.get("ppi_management")) or "Review this PPI interaction before accepting the prescription.",
        },
        "source_refs": loads_json(item.get("source_refs_json"), []),
    }


def ddi_engine_projection(item: dict[str, Any]) -> dict[str, Any]:
    payload = loads_json(item.get("normalized_payload_json"), item.get("normalized_payload") or {})
    projection = payload.get("engine_projection") if isinstance(payload, dict) else {}
    if isinstance(projection, dict):
        return projection
    return payload if isinstance(payload, dict) else {}


def _condition_signals(item: dict[str, Any]) -> list[dict[str, Any]]:
    expression = loads_json(item.get("condition_expression_json"), item.get("condition_expression") or {})
    signals = expression.get("signals") if isinstance(expression, dict) else None
    return [signal for signal in signals if isinstance(signal, dict)] if isinstance(signals, list) else []


def _route(
    item: dict[str, Any],
    consumer_execution: str,
    result_surface: str,
    *,
    can_emit_hard_finding: bool = False,
    missing_facts: list[str] | None = None,
    unsupported_ops: list[str] | None = None,
    failure_reasons: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "item_id": _text(item.get("item_id")),
        "consumer_execution": consumer_execution,
        "result_surface": result_surface,
        "can_emit_hard_finding": can_emit_hard_finding,
        "missing_facts": missing_facts or [],
        "unsupported_ops": unsupported_ops or [],
        "failure_reasons": failure_reasons or [],
    }


def _normalization_status(subject: dict[str, Any]) -> str:
    if subject.get("unresolved_terms"):
        return "unresolved"
    if any(str(key).endswith("_ids") and subject.get(key) for key in subject):
        return "complete"
    return "partial"


def _source_doc_type_for_item(capsules: list[dict[str, Any]]) -> str:
    for capsule in capsules:
        value = _text(capsule.get("source_doc_type"))
        if value:
            return value
    return "other"


def _count_by(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = _text(row.get(key) or "<missing>")
        counts[value] = counts.get(value, 0) + 1
    return counts


def _stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("::".join(parts).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


def _text(value: Any) -> str:
    return str(value or "").strip()


__all__ = [
    "ALLOWED_MAX_EXECUTION_CLASSES",
    "SOURCE_GROUNDING_RAW_COVERAGE_FLOOR",
    "SourceGroundingAnalysis",
    "SourceGroundingTermGroup",
    "DdiAssetProjection",
    "KnowledgeImportResult",
    "apply_knowledge_item_review_decisions",
    "analyze_source_grounding_text",
    "build_evidence_repair_pack",
    "build_approved_source_grounding_candidates",
    "build_ppi_clopidogrel_state",
    "build_source_rag_candidates",
    "canonical_hash",
    "compute_knowledge_staging_collection_hash_v3a1b1",
    "compute_collection_content_hash",
    "compute_item_hash",
    "compute_workbench_source_manifest_id",
    "compute_workbench_staging_collection_hash",
    "dry_run_497_source",
    "export_knowledge_item_reviewer_pack",
    "generate_collection_report",
    "import_clinical_dictionary_source_to_knowledge_staging",
    "import_workbench_run_to_knowledge_staging",
    "import_v3a0_fixtures_to_db",
    "load_capsules_for_item",
    "load_collection_capsules",
    "load_collection_items",
    "map_workbench_item_type",
    "map_workbench_source_doc_type",
    "project_db_ddi_item_to_asset",
    "render_evidence_repair_pack_markdown",
    "render_reviewer_pack_markdown",
    "route_collection_for_consumer",
    "route_item_for_consumer",
    "set_capsule_review_status",
    "source_ref_complete",
    "source_grounding_query_units",
    "score_source_grounding_text",
    "source_ref_provenance_complete",
    "source_ref_from_capsule",
    "source_refs_provenance_complete",
    "validate_knowledge_item_row",
    "mark_capsule_quote_updated",
]
