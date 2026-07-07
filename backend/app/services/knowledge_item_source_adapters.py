from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.skills_runtime.structured_asset_provenance import quote_hash


SOURCE_AUTHORITY_CLINICAL_DICTIONARIES = "ppi_table_batch_v1_clinical_dictionaries"
SOURCE_AUTHORITY_DISTILLED_SQLITE = "ppi_single_agentic_distilled_sqlite"
SOURCE_AUTHORITY_CONSENSUS_TEXT = "ppi_consensus_text_distillation"
SOURCE_AUTHORITY_LOCAL_491_DUMP = "ppi_consensus_text_dump"
STABLE_IDENTITY_SCHEME_VERSION = "stable_item_key_v1_source_authority_record_type_nfkc"

RAW_COUNT_UNITS = {
    "json_dir": "json_top_level_entry",
    "sqlite": "sqlite_table_row",
    "markdown": "markdown_detected_record",
    "db_collection": "db_collection_row",
    "missing": "unknown",
}

JSON_RECORD_PATHS: dict[str, tuple[str, ...]] = {
    "administration_constraints.json": ("entries",),
    "conditional_indications.json": ("entries",),
    "ddi_catalog.json": ("interacting_drugs",),
    "dose_regimens.json": ("entries",),
    "dose_table.json": ("entries",),
    "drug_classes.json": ("classes",),
    "drug_master.json": ("entries",),
    "gastroprotection_risk_model.json": ("entries", "risk_factors", "medication_triggers"),
    "hp_eradication_regimens.json": ("entries",),
    "indication_concepts.json": ("concepts",),
    "negative_boundaries.json": ("entries",),
    "special_population_flags.json": ("keywords",),
    "special_population_guidance.json": ("entries",),
    "sup_risk_factors.json": ("entries",),
}

SOURCE_KIND_BY_CANDIDATE = {
    "clinical_dictionaries_json": "json_dir",
    "ppi_single_agentic_sqlite": "sqlite",
    "distilled_discussion_markdown": "markdown",
    "scratchpad_491_dump": "markdown",
    "db_collection_39b67e70": "db_collection",
}


@dataclass(frozen=True)
class SourceCandidate:
    candidate_id: str
    path: Path | None
    source_authority: str
    source_kind: str
    target_kind: str
    is_authoritative_candidate: bool
    notes: tuple[str, ...] = ()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_uri_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def sha256_uri_text(value: str) -> str:
    return sha256_uri_bytes(value.encode("utf-8"))


def canonical_hash(value: Any) -> str:
    return sha256_uri_text(canonical_json(value))


def canonical_dir_hash(path: str | Path) -> tuple[str, list[dict[str, Any]]]:
    root = Path(path)
    entries: list[dict[str, Any]] = []
    for file_path in sorted(p for p in root.rglob("*") if p.is_file()):
        raw = file_path.read_bytes()
        entries.append(
            {
                "relative_path": file_path.relative_to(root).as_posix(),
                "file_sha256": sha256_uri_bytes(raw),
                "size_bytes": len(raw),
            }
        )
    return canonical_hash(entries), entries


def file_sha256(path: str | Path) -> str:
    return sha256_uri_bytes(Path(path).read_bytes())


def _connect_sqlite_readonly(path: str | Path) -> sqlite3.Connection:
    resolved = Path(path).resolve()
    return sqlite3.connect(f"file:{quote(str(resolved), safe='/:')}?mode=ro", uri=True)


def source_manifest_id(
    *,
    source_authority: str,
    source_sha256: str,
    schema_fingerprint: str,
    normalization_map_sha256: str | None = None,
    stable_identity_scheme_version: str = STABLE_IDENTITY_SCHEME_VERSION,
) -> str:
    return canonical_hash(
        {
            "normalization_map_sha256": normalization_map_sha256,
            "schema_fingerprint": schema_fingerprint,
            "source_authority": source_authority,
            "source_sha256": source_sha256,
            "stable_identity_scheme_version": stable_identity_scheme_version,
        }
    )


def stable_item_key(source_authority: str, source_record_id: str, item_type_hint: str) -> str:
    return canonical_hash(
        {
            "item_type_hint": item_type_hint,
            "source_authority": source_authority,
            "source_record_id": source_record_id,
        }
    )


def degraded_stable_item_key(
    *,
    source_authority: str,
    item_type_hint: str,
    claim_text: str,
    quote_hashes: list[str],
) -> str:
    return canonical_hash(
        {
            "claim_text": normalize_claim_text(claim_text),
            "item_type_hint": item_type_hint,
            "quote_hashes": sorted(_text(value) for value in quote_hashes if _text(value)),
            "source_authority": source_authority,
        }
    )


def versioned_item_id(source_manifest_id_value: str, stable_item_key_value: str) -> str:
    return canonical_hash(
        {
            "source_manifest_id": source_manifest_id_value,
            "stable_item_key": stable_item_key_value,
        }
    )


def normalize_claim_text(value: Any) -> str:
    normalized = unicodedata.normalize("NFKC", _text(value))
    return re.sub(r"\s+", " ", normalized).strip()


def audit_source_candidate(candidate: SourceCandidate) -> dict[str, Any]:
    path = candidate.path
    exists = bool(path and path.exists())
    if not exists:
        return _missing_candidate(candidate)

    if candidate.source_kind == "json_dir":
        return _audit_json_dir(candidate, path)
    if candidate.source_kind == "sqlite":
        return _audit_sqlite(candidate, path)
    if candidate.source_kind == "markdown":
        return _audit_markdown(candidate, path)
    if candidate.source_kind == "db_collection":
        return _audit_db_collection_placeholder(candidate)
    return _missing_candidate(candidate, note=f"unsupported_source_kind:{candidate.source_kind}")


def build_default_source_candidates(repo_root: str | Path) -> list[SourceCandidate]:
    root = Path(repo_root)
    return [
        SourceCandidate(
            candidate_id="clinical_dictionaries_json",
            path=root / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries",
            source_authority=SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
            source_kind="json_dir",
            target_kind="structured_dictionary",
            is_authoritative_candidate=True,
            notes=("source_of_truth_named_by_build_ppi_distilled_kb",),
        ),
        SourceCandidate(
            candidate_id="ppi_single_agentic_sqlite",
            path=root / "storage/skill-templates/ppi-single-agentic/references/ppi_distilled_kb.sqlite",
            source_authority=SOURCE_AUTHORITY_DISTILLED_SQLITE,
            source_kind="sqlite",
            target_kind="derived_reference",
            is_authoritative_candidate=False,
            notes=("derived_from_clinical_dictionaries_json",),
        ),
        SourceCandidate(
            candidate_id="distilled_discussion_markdown",
            path=root / "tasks/distilled-content-usage-and-issues-2026-07-06.md",
            source_authority=SOURCE_AUTHORITY_CONSENSUS_TEXT,
            source_kind="markdown",
            target_kind="not_authoritative",
            is_authoritative_candidate=False,
            notes=("discussion_document_not_confirmed_source_schema",),
        ),
        SourceCandidate(
            candidate_id="scratchpad_491_dump",
            path=root / "scratchpad/distilled_491_dump.txt",
            source_authority=SOURCE_AUTHORITY_LOCAL_491_DUMP,
            source_kind="markdown",
            target_kind="text_record全集",
            is_authoritative_candidate=False,
            notes=("local_dump_may_not_exist_in_repo",),
        ),
        SourceCandidate(
            candidate_id="db_collection_39b67e70",
            path=None,
            source_authority=SOURCE_AUTHORITY_CONSENSUS_TEXT,
            source_kind="db_collection",
            target_kind="text_record全集",
            is_authoritative_candidate=False,
            notes=("db_read_optional_not_required_for_zero_write_probe",),
        ),
    ]


def build_source_audit(repo_root: str | Path) -> dict[str, Any]:
    root = Path(repo_root)
    candidates = [audit_source_candidate(candidate) for candidate in build_default_source_candidates(root)]
    supporting_files = [
        _supporting_file_status(
            root / "storage/skill-templates/ppi-single-agentic/scripts/build_ppi_distilled_kb.py",
            "build_ppi_distilled_kb",
        )
    ]
    return {
        "status": "ok" if any(row["exists"] and row["is_authoritative_candidate"] for row in candidates) else "no_authoritative_candidate",
        "writes_db": False,
        "candidates": candidates,
        "supporting_files": supporting_files,
    }


def adapt_clinical_dictionaries_json_dir(
    path: str | Path,
    *,
    source_authority: str = SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
    normalization_map_sha256: str | None = None,
) -> dict[str, Any]:
    root = Path(path)
    source_sha, files = canonical_dir_hash(root)
    schema = json_dir_schema_fingerprint(root)
    manifest_id = source_manifest_id(
        source_authority=source_authority,
        source_sha256=source_sha,
        schema_fingerprint=schema,
        normalization_map_sha256=normalization_map_sha256,
    )
    records: list[dict[str, Any]] = []
    per_file_counts: dict[str, int] = {}
    for json_path in sorted(root.glob("*.json")):
        data = _load_json(json_path)
        count = 0
        for record_path, source_record_id, payload, identity_quality in _iter_json_records(json_path.name, data):
            if not isinstance(payload, dict):
                payload = {"value": payload}
            item_type_hint = _item_type_hint(json_path.name, record_path)
            claim_text = _claim_text(json_path.name, payload, record_path, source_record_id)
            refs = _canonical_source_refs(payload.get("source_refs"), item_type_hint, source_record_id)
            quote_hashes = [ref["quote_hash"] for ref in refs if ref.get("quote_hash")]
            stable = (
                stable_item_key(source_authority, source_record_id, item_type_hint)
                if identity_quality == "source_record_id"
                else degraded_stable_item_key(
                    source_authority=source_authority,
                    item_type_hint=item_type_hint,
                    claim_text=claim_text or canonical_json(payload),
                    quote_hashes=quote_hashes,
                )
            )
            records.append(
                {
                    "source_authority": source_authority,
                    "source_record_id": source_record_id or "",
                    "stable_item_key": stable,
                    "versioned_item_id_candidate": versioned_item_id(manifest_id, stable),
                    "item_type_hint": item_type_hint,
                    "claim_text": claim_text,
                    "source_doc_id": _source_doc_id(refs),
                    "source_doc_type": _source_doc_type(payload, refs),
                    "source_title": _source_title(refs),
                    "source_refs": refs,
                    "normalization": _normalization_stub(payload),
                    "raw_payload": {
                        "relative_path": json_path.relative_to(root).as_posix(),
                        "record_path": record_path,
                        "payload": payload,
                    },
                    "identity_quality": identity_quality,
                }
            )
            count += 1
        per_file_counts[json_path.name] = count
    return {
        "source_manifest": {
            "source_id": "clinical_dictionaries_json",
            "source_authority": source_authority,
            "source_manifest_id": manifest_id,
            "source_kind": "json_dir",
            "source_path": str(root),
            "source_sha256": source_sha,
            "raw_record_count": sum(per_file_counts.values()),
            "raw_record_count_unit": RAW_COUNT_UNITS["json_dir"],
            "raw_per_file_counts": per_file_counts,
            "schema_fingerprint": schema,
            "normalization_map_sha256": normalization_map_sha256,
            "stable_identity_scheme_version": STABLE_IDENTITY_SCHEME_VERSION,
            "target_kind": "structured_dictionary",
            "is_authoritative": True,
            "dir_files": files,
            "notes": ["source_of_truth_named_by_build_ppi_distilled_kb"],
        },
        "canonical_records": records,
        "canonical_record_count": len(records),
        "canonical_record_count_unit": "canonical_source_record",
        "per_file_canonical_record_counts": per_file_counts,
    }


def build_probe_report(adapter_result: dict[str, Any]) -> dict[str, Any]:
    records = adapter_result["canonical_records"]
    source_ref_counts = [len(row.get("source_refs") or []) for row in records]
    records_with_refs = sum(1 for count in source_ref_counts if count)
    records_with_quotes = sum(
        1
        for row in records
        if any(_text(ref.get("quote_text")) for ref in row.get("source_refs") or [])
    )
    skipped = skipped_unimportable_records(records)
    stable_keys = [_text(row.get("stable_item_key")) for row in records]
    collision_count = len(stable_keys) - len(set(stable_keys))
    return {
        "writes_db": False,
        "source_manifest": adapter_result["source_manifest"],
        "canonical_record_count": len(records),
        "canonical_record_count_unit": "canonical_source_record",
        "per_file_canonical_record_counts": adapter_result["per_file_canonical_record_counts"],
        "field_coverage": _field_coverage(records),
        "source_ref_coverage": _ratio(records_with_refs, len(records)),
        "quote_text_coverage": _ratio(records_with_quotes, len(records)),
        "per_file_source_ref_coverage": _per_file_coverage(records, require_quote=False),
        "per_file_quote_text_coverage": _per_file_coverage(records, require_quote=True),
        "adapter_computed_quote_hash_coverage": _ratio(records_with_quotes, len(records)),
        "item_type_hint_distribution": _count_by(records, "item_type_hint"),
        "target_kind_distribution": {"structured_dictionary": len(records)},
        "skipped_unimportable_reason_distribution": _count_by(skipped, "reason"),
        "stable_item_key_collision_count": collision_count,
        "degraded_identity_count": sum(1 for row in records if row.get("identity_quality") == "degraded_identity"),
        "db_mapping_recommendation": {
            "owner_type": "json_or_column",
            "owner_id": "json_or_column",
            "doc_title": "json_or_column",
            "paragraph_id": "json_or_column",
            "source_type": "json_or_column",
            "retrieval_score": "json_or_column",
            "decision": "defer_to_v3a1b1_before_db_import",
        },
        "canonical_records_preview": records[:5],
        "skipped_unimportable_records": skipped,
    }


def skipped_unimportable_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    skipped: list[dict[str, Any]] = []
    for row in records:
        refs = row.get("source_refs") or []
        if not refs:
            skipped.append(
                {
                    "stable_item_key": row.get("stable_item_key"),
                    "source_record_id": row.get("source_record_id"),
                    "item_type_hint": row.get("item_type_hint"),
                    "reason": "missing_source_refs",
                }
            )
            continue
        if not all(_source_ref_complete(ref) for ref in refs):
            skipped.append(
                {
                    "stable_item_key": row.get("stable_item_key"),
                    "source_record_id": row.get("source_record_id"),
                    "item_type_hint": row.get("item_type_hint"),
                    "reason": "incomplete_source_ref",
                }
            )
    return skipped


def build_normalization_draft(records: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    terms: dict[str, set[str]] = {"drug": set(), "condition": set(), "population": set()}
    for row in records:
        payload = row.get("raw_payload", {}).get("payload", {})
        if not isinstance(payload, dict):
            continue
        for key in ("drug", "canonical_name", "display_name"):
            value = _text(payload.get(key))
            if value:
                terms["drug" if key in {"drug", "canonical_name"} else "condition"].add(value)
        for tag in payload.get("indication_tags") or []:
            if _text(tag):
                terms["condition"].add(_text(tag))
        for value in payload.get("flags") or []:
            if _text(value):
                terms["population"].add(_text(value))
    mapping = {
        "status": "draft",
        "scope": "v3a-1b0_probe_only",
        "drug_terms": {term: {"canonical_id": "", "status": "unresolved"} for term in sorted(terms["drug"])},
        "condition_terms": {term: {"canonical_id": "", "status": "unresolved"} for term in sorted(terms["condition"])},
        "population_terms": {term: {"canonical_id": "", "status": "unresolved"} for term in sorted(terms["population"])},
    }
    unresolved = [
        {"term_type": term_type, "term": term}
        for term_type, values in terms.items()
        for term in sorted(values)
    ]
    mapping["normalization_map_sha256"] = canonical_hash(mapping)
    return mapping, unresolved


def normalization_status_from_subject(subject: dict[str, Any], allowed_ids_by_type: dict[str, set[str]]) -> str:
    ids_seen = False
    for key, allowed in allowed_ids_by_type.items():
        values = subject.get(key)
        if not isinstance(values, list):
            continue
        for value in values:
            ids_seen = True
            if _text(value) not in allowed:
                return "unresolved"
    return "complete" if ids_seen else "partial"


def json_dir_schema_fingerprint(path: str | Path) -> str:
    root = Path(path)
    schemas: list[dict[str, Any]] = []
    for json_path in sorted(root.glob("*.json")):
        data = _load_json(json_path)
        for record_path, _, payload, _ in _iter_json_records(json_path.name, data):
            schemas.append(
                {
                    "relative_path": json_path.relative_to(root).as_posix(),
                    "record_path": record_path,
                    "field_types": _field_types(payload),
                }
            )
    return canonical_hash(schemas)


def sqlite_schema_fingerprint(path: str | Path) -> tuple[str, list[dict[str, Any]]]:
    schema: list[dict[str, Any]] = []
    with _connect_sqlite_readonly(path) as conn:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        for table in tables:
            columns = [
                {
                    "name": row[1],
                    "type": row[2],
                    "notnull": bool(row[3]),
                    "primary_key": bool(row[5]),
                }
                for row in conn.execute(f"PRAGMA table_info({table})")
            ]
            schema.append({"table": table, "columns": columns})
    return canonical_hash(schema), schema


def _audit_json_dir(candidate: SourceCandidate, path: Path) -> dict[str, Any]:
    source_sha, files = canonical_dir_hash(path)
    schema = json_dir_schema_fingerprint(path)
    raw_counts: dict[str, int] = {}
    for json_path in sorted(path.glob("*.json")):
        data = _load_json(json_path)
        raw_counts[json_path.name] = sum(1 for _ in _iter_json_records(json_path.name, data))
    normalization_map_sha256 = None
    return _candidate_row(
        candidate,
        exists=True,
        source_sha256=source_sha,
        raw_record_count=sum(raw_counts.values()),
        raw_record_count_unit=RAW_COUNT_UNITS["json_dir"],
        raw_per_file_counts=raw_counts,
        schema_fingerprint=schema,
        source_manifest_id_value=source_manifest_id(
            source_authority=candidate.source_authority,
            source_sha256=source_sha,
            schema_fingerprint=schema,
            normalization_map_sha256=normalization_map_sha256,
        ),
        normalization_map_sha256=normalization_map_sha256,
        has_stable_record_id=True,
        source_ref_coverage=_json_dir_source_ref_coverage(path),
        quote_text_coverage=_json_dir_quote_text_coverage(path),
        notes=tuple(candidate.notes) + (f"dir_file_count:{len(files)}",),
    )


def _audit_sqlite(candidate: SourceCandidate, path: Path) -> dict[str, Any]:
    schema_hash, schema = sqlite_schema_fingerprint(path)
    table_counts: dict[str, int] = {}
    with _connect_sqlite_readonly(path) as conn:
        for row in schema:
            table = row["table"]
            table_counts[table] = int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    source_sha = file_sha256(path)
    return _candidate_row(
        candidate,
        exists=True,
        source_sha256=source_sha,
        raw_record_count=sum(table_counts.values()),
        raw_record_count_unit=RAW_COUNT_UNITS["sqlite"],
        raw_per_file_counts=table_counts,
        schema_fingerprint=schema_hash,
        source_manifest_id_value=source_manifest_id(
            source_authority=candidate.source_authority,
            source_sha256=source_sha,
            schema_fingerprint=schema_hash,
            normalization_map_sha256=None,
        ),
        normalization_map_sha256=None,
        has_stable_record_id=True,
        source_ref_coverage=1.0 if table_counts.get("evidence_refs") else 0.0,
        quote_text_coverage=1.0 if table_counts.get("evidence_refs") else 0.0,
        notes=tuple(candidate.notes) + (f"table_counts:{canonical_json(table_counts)}",),
    )


def _audit_markdown(candidate: SourceCandidate, path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    source_sha = file_sha256(path)
    sections = [line for line in text.splitlines() if line.startswith("#")]
    schema = canonical_hash({"kind": "markdown", "section_heading_count": len(sections)})
    return _candidate_row(
        candidate,
        exists=True,
        source_sha256=source_sha,
        raw_record_count=len(sections),
        raw_record_count_unit=RAW_COUNT_UNITS["markdown"],
        raw_per_file_counts={path.name: len(sections)},
        schema_fingerprint=schema,
        source_manifest_id_value=source_manifest_id(
            source_authority=candidate.source_authority,
            source_sha256=source_sha,
            schema_fingerprint=schema,
            normalization_map_sha256=None,
        ),
        normalization_map_sha256=None,
        has_stable_record_id=False,
        source_ref_coverage=0.0,
        quote_text_coverage=0.0,
        notes=tuple(candidate.notes) + ("markdown_schema_not_confirmed",),
    )


def _audit_db_collection_placeholder(candidate: SourceCandidate) -> dict[str, Any]:
    return _candidate_row(
        candidate,
        exists=False,
        source_sha256="unknown",
        raw_record_count=0,
        raw_record_count_unit=RAW_COUNT_UNITS["missing"],
        raw_per_file_counts={},
        schema_fingerprint="unknown",
        source_manifest_id_value="unknown",
        normalization_map_sha256=None,
        has_stable_record_id=False,
        source_ref_coverage=0.0,
        quote_text_coverage=0.0,
        notes=tuple(candidate.notes) + ("db_collection_not_checked_by_default_zero_write_script",),
    )


def _missing_candidate(candidate: SourceCandidate, note: str = "source_missing") -> dict[str, Any]:
    return _candidate_row(
        candidate,
        exists=False,
        source_sha256="",
        raw_record_count=0,
        raw_record_count_unit=RAW_COUNT_UNITS["missing"],
        raw_per_file_counts={},
        schema_fingerprint="unknown",
        source_manifest_id_value="unknown",
        normalization_map_sha256=None,
        has_stable_record_id=False,
        source_ref_coverage=0.0,
        quote_text_coverage=0.0,
        notes=tuple(candidate.notes) + (note,),
    )


def _candidate_row(
    candidate: SourceCandidate,
    *,
    exists: bool,
    source_sha256: str,
    raw_record_count: int,
    raw_record_count_unit: str,
    raw_per_file_counts: dict[str, int],
    schema_fingerprint: str,
    source_manifest_id_value: str,
    normalization_map_sha256: str | None,
    has_stable_record_id: bool,
    source_ref_coverage: float,
    quote_text_coverage: float,
    notes: tuple[str, ...],
) -> dict[str, Any]:
    return {
        "candidate_id": candidate.candidate_id,
        "source_authority": candidate.source_authority,
        "source_manifest_id": source_manifest_id_value,
        "path": str(candidate.path) if candidate.path else "",
        "exists": exists,
        "source_kind": candidate.source_kind,
        "source_sha256": source_sha256,
        "raw_record_count": raw_record_count,
        "raw_record_count_unit": raw_record_count_unit,
        "raw_per_file_counts": raw_per_file_counts,
        "schema_fingerprint": schema_fingerprint,
        "normalization_map_sha256": normalization_map_sha256,
        "has_stable_record_id": has_stable_record_id,
        "source_ref_coverage": source_ref_coverage,
        "quote_text_coverage": quote_text_coverage,
        "target_kind": candidate.target_kind,
        "is_authoritative_candidate": candidate.is_authoritative_candidate,
        "notes": list(notes),
    }


def _supporting_file_status(path: Path, file_id: str) -> dict[str, Any]:
    return {
        "file_id": file_id,
        "path": str(path),
        "exists": path.exists(),
        "source_sha256": file_sha256(path) if path.exists() else "",
        "notes": ["supporting_script_not_source_records"],
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _iter_json_records(file_name: str, data: Any) -> list[tuple[str, str, Any, str]]:
    if not isinstance(data, dict):
        return []
    records: list[tuple[str, str, Any, str]] = []
    for path in JSON_RECORD_PATHS.get(file_name, ("entries",)):
        value = data.get(path)
        if isinstance(value, list):
            for index, item in enumerate(value):
                source_record_id, identity_quality = _source_record_identity(file_name, path, item, index)
                records.append((path, source_record_id, item, identity_quality))
        elif isinstance(value, dict):
            for key in sorted(value):
                payload = value[key]
                if isinstance(payload, dict):
                    payload = {"_dict_key": key, **payload}
                source_record_id, identity_quality = _source_record_identity(file_name, path, payload, 0, key)
                records.append((path, source_record_id, payload, identity_quality))
    return records


def _source_record_identity(
    file_name: str,
    record_path: str,
    payload: Any,
    index: int,
    dict_key: str | None = None,
) -> tuple[str, str]:
    if dict_key:
        return f"{file_name}:{record_path}:{dict_key}", "source_record_id"
    if isinstance(payload, dict):
        for key in (
            "constraint_id",
            "condition_id",
            "interaction_id",
            "regimen_id",
            "entry_id",
            "class_id",
            "factor_id",
            "model_id",
            "population_id",
            "boundary_id",
            "drug",
            "canonical_name",
            "display_name",
        ):
            value = _text(payload.get(key))
            if value:
                return f"{file_name}:{record_path}:{value}", "source_record_id"
    else:
        value = normalize_claim_text(payload)
        if value:
            return f"{file_name}:{record_path}:{value}", "source_record_id"
    return f"{file_name}:{record_path}:index_{index + 1}", "degraded_identity"


def _item_type_hint(file_name: str, record_path: str) -> str:
    if file_name == "ddi_catalog.json":
        return "ddi"
    if file_name in {"dose_regimens.json", "dose_table.json", "hp_eradication_regimens.json"}:
        return "dose"
    if file_name == "administration_constraints.json":
        return "admin"
    if file_name in {
        "conditional_indications.json",
        "gastroprotection_risk_model.json",
        "sup_risk_factors.json",
    }:
        return "conditional_indication"
    if file_name == "negative_boundaries.json":
        return "policy_constraint"
    if file_name in {"special_population_guidance.json"}:
        return "recommendation"
    return "definition"


def _claim_text(file_name: str, payload: dict[str, Any], record_path: str, source_record_id: str) -> str:
    for key in ("display_name", "drug", "canonical_name", "generic_name", "description", "screening_message", "source_note"):
        value = _text(payload.get(key))
        if value:
            return value
    if record_path == "keywords":
        return _text(payload.get("value")) or source_record_id
    return source_record_id


def _canonical_source_refs(value: Any, item_type_hint: str, source_record_id: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    refs: list[dict[str, Any]] = []
    for index, raw_ref in enumerate(value):
        if not isinstance(raw_ref, dict):
            continue
        quote = _text(raw_ref.get("quote_text"))
        refs.append(
            {
                "owner_type": _text(raw_ref.get("owner_type")) or item_type_hint,
                "owner_id": _text(raw_ref.get("owner_id")) or source_record_id,
                "doc_id": _text(raw_ref.get("doc_id")),
                "doc_title": _text(raw_ref.get("doc_title")),
                "page_no": raw_ref.get("page_no"),
                "paragraph_id": _text(raw_ref.get("paragraph_id")),
                "section": _text(raw_ref.get("section")),
                "quote_text": quote,
                "quote_hash": quote_hash(quote) if quote else "",
                "source_chunk_id": _text(raw_ref.get("source_chunk_id")) or f"{source_record_id}:ref_{index + 1}",
                "source_type": _text(raw_ref.get("source_type")),
                "retrieval_score": raw_ref.get("retrieval_score"),
            }
        )
    return refs


def _normalization_stub(payload: dict[str, Any]) -> dict[str, Any]:
    unresolved_terms: list[str] = []
    for key in ("drug", "canonical_name", "display_name"):
        value = _text(payload.get(key))
        if value:
            unresolved_terms.append(value)
    return {
        "subject": {"unresolved_terms": sorted(set(unresolved_terms))},
        "normalization_status": "unresolved" if unresolved_terms else "partial",
        "unresolved_terms": sorted(set(unresolved_terms)),
    }


def _source_doc_id(refs: list[dict[str, Any]]) -> str:
    for ref in refs:
        value = _text(ref.get("doc_id"))
        if value:
            return value
    return ""


def _source_title(refs: list[dict[str, Any]]) -> str:
    for ref in refs:
        value = _text(ref.get("doc_title"))
        if value:
            return value
    return ""


def _source_doc_type(payload: dict[str, Any], refs: list[dict[str, Any]]) -> str:
    for ref in refs:
        source_type = _text(ref.get("source_type"))
        if "label" in source_type:
            return "drug_label"
        if "guideline" in source_type:
            return "guideline"
    source = _text(payload.get("source"))
    if "label" in source:
        return "drug_label"
    if "guideline" in source:
        return "guideline"
    return "other"


def _source_ref_complete(ref: dict[str, Any]) -> bool:
    quote = _text(ref.get("quote_text"))
    return bool(
        _text(ref.get("doc_title"))
        and quote
        and _text(ref.get("quote_hash")) == quote_hash(quote)
        and _text(ref.get("source_chunk_id"))
    )


def _json_dir_source_ref_coverage(path: Path) -> float:
    records = [
        payload if isinstance(payload, dict) else {}
        for json_path in sorted(path.glob("*.json"))
        for _, _, payload, _ in _iter_json_records(json_path.name, _load_json(json_path))
    ]
    return _ratio(sum(1 for payload in records if payload.get("source_refs")), len(records))


def _json_dir_quote_text_coverage(path: Path) -> float:
    records = [
        payload if isinstance(payload, dict) else {}
        for json_path in sorted(path.glob("*.json"))
        for _, _, payload, _ in _iter_json_records(json_path.name, _load_json(json_path))
    ]
    return _ratio(
        sum(
            1
            for payload in records
            if any(_text(ref.get("quote_text")) for ref in payload.get("source_refs") or [] if isinstance(ref, dict))
        ),
        len(records),
    )


def _field_types(value: Any, prefix: str = "") -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    if isinstance(value, dict):
        for key in sorted(value):
            child = value[key]
            path = f"{prefix}.{key}" if prefix else key
            fields.append({"path": path, "type": _type_name(child)})
            if isinstance(child, dict):
                fields.extend(_field_types(child, path))
            elif isinstance(child, list):
                sample = next((item for item in child if item is not None), None)
                if isinstance(sample, dict):
                    fields.extend(_field_types(sample, f"{path}[]"))
    elif isinstance(value, list):
        fields.append({"path": prefix or "[]", "type": "list"})
    else:
        fields.append({"path": prefix or "$", "type": _type_name(value)})
    return fields


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int) and not isinstance(value, bool):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


def _field_coverage(records: list[dict[str, Any]]) -> dict[str, int]:
    coverage: dict[str, int] = {}
    for row in records:
        for key, value in row.items():
            if value not in (None, "", [], {}):
                coverage[key] = coverage.get(key, 0) + 1
    return coverage


def _per_file_coverage(records: list[dict[str, Any]], *, require_quote: bool) -> dict[str, dict[str, Any]]:
    totals: dict[str, dict[str, int]] = {}
    for row in records:
        relative_path = _text(row.get("raw_payload", {}).get("relative_path")) or "<unknown>"
        bucket = totals.setdefault(relative_path, {"covered": 0, "total": 0})
        bucket["total"] += 1
        refs = row.get("source_refs") or []
        if require_quote:
            covered = any(_text(ref.get("quote_text")) for ref in refs if isinstance(ref, dict))
        else:
            covered = bool(refs)
        if covered:
            bucket["covered"] += 1
    return {
        relative_path: {
            "covered": values["covered"],
            "total": values["total"],
            "coverage": _ratio(values["covered"], values["total"]),
        }
        for relative_path, values in sorted(totals.items())
    }


def _count_by(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = _text(row.get(key)) or "<missing>"
        counts[value] = counts.get(value, 0) + 1
    return counts


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()
