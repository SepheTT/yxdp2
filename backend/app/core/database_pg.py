"""PostgreSQL data access layer using SQLAlchemy Core.

Provides engine, table definitions, and helper functions.

Usage:
    from app.core.database_pg import get_engine
    engine = get_engine()
    with engine.begin() as conn:
        result = conn.execute(tables.review_runs.select())
"""
from __future__ import annotations

import json
import hashlib
from functools import lru_cache, wraps
from contextlib import contextmanager
import logging
from pathlib import Path
import re
import time
from typing import Any, Optional

from sqlalchemy import (
    Numeric,
    Boolean,
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from app.core.config import get_settings, normalize_stored_path
from app.core.storage import derive_storage_key_from_stored_path
from app.schemas.skill_runs import BATCH_OBJECT_MAX

metadata = MetaData()
logger = logging.getLogger(__name__)

SCHEMA_MIGRATION_LOCK_ID = 2026040501
SCHEMA_DDL_LOCK_TIMEOUT = "250ms"
SCHEMA_DDL_ATTEMPTS = 3
PDF_CONVERT_TO_WORD_SKILL_ID = "48470b5d-b9b8-45b7-8079-c7bb9fbba9c9"
PDF_CONVERT_TO_WORD_VERSION_ID = "cea4497f-00d0-4ff1-a2ae-6662679a76e8"
PDF_CONVERT_TO_WORD_MIN_MAX_STEPS = 60
PDF_CONVERT_TO_WORD_MIN_TIMEOUT_SECONDS = 600


def _merge_sandbox_desired_packages_with_defaults(current: Any) -> dict[str, Any]:
    from app.services.sandbox_package_metadata import (
        DEFAULT_NPM_PACKAGES,
        DEFAULT_PYTHON_PACKAGES,
        build_manifest_hash,
        deduplicate_npm_packages,
        deduplicate_python_packages,
        extract_python_name,
        normalize_python_name,
    )

    current_dict = current if isinstance(current, dict) else {}
    current_python = current_dict.get("python")
    current_npm = current_dict.get("npm")
    current_python_list = [str(p) for p in current_python] if isinstance(current_python, list) else []
    current_npm_list = [str(p) for p in current_npm] if isinstance(current_npm, list) else []
    pdf_runtime_keys = {"pymupdf", "pdf2docx"}
    python_without_old_pdf_runtime = [
        pkg for pkg in current_python_list
        if normalize_python_name(extract_python_name(pkg)) not in pdf_runtime_keys
    ]
    default_pdf_runtime = [
        pkg for pkg in DEFAULT_PYTHON_PACKAGES
        if normalize_python_name(extract_python_name(pkg)) in pdf_runtime_keys
    ]
    default_non_pdf_runtime = [
        pkg for pkg in DEFAULT_PYTHON_PACKAGES
        if normalize_python_name(extract_python_name(pkg)) not in pdf_runtime_keys
    ]
    python_packages = deduplicate_python_packages(
        [*python_without_old_pdf_runtime, *default_pdf_runtime, *default_non_pdf_runtime]
    )
    npm_packages = deduplicate_npm_packages(
        [*current_npm_list, *DEFAULT_NPM_PACKAGES]
    )
    return {
        "python": python_packages,
        "npm": npm_packages,
        "manifest_hash": build_manifest_hash(python_packages, npm_packages),
    }


def _normalize_pdf_convert_to_word_policy(policy_json: Any) -> tuple[str, bool]:
    if isinstance(policy_json, dict):
        policy = dict(policy_json)
    else:
        try:
            policy = json.loads(policy_json or "{}")
        except Exception:
            policy = {}
        if not isinstance(policy, dict):
            policy = {}

    changed = False
    for key, minimum in (
        ("max_steps", PDF_CONVERT_TO_WORD_MIN_MAX_STEPS),
        ("timeout_seconds", PDF_CONVERT_TO_WORD_MIN_TIMEOUT_SECONDS),
    ):
        current = policy.get(key)
        if not isinstance(current, (int, float)) or int(current) < minimum:
            policy[key] = minimum
            changed = True
    return json.dumps(policy, ensure_ascii=False), changed


def _ensure_sandbox_desired_packages_include_defaults(conn: Any) -> int:
    row = conn.execute(
        text(
            "SELECT setting_value_json "
            "FROM system_settings "
            "WHERE setting_key = 'sandbox_desired_packages'"
        )
    ).mappings().first()
    current: dict[str, Any] | None = None
    if row:
        try:
            parsed = json.loads(row.get("setting_value_json") or "{}")
            current = parsed if isinstance(parsed, dict) else {}
        except Exception:
            current = {}

    desired = _merge_sandbox_desired_packages_with_defaults(current)
    if current and all(
        current.get(key) == desired.get(key)
        for key in ("python", "npm", "manifest_hash")
    ):
        return 0

    conn.execute(
        text(
            """
            INSERT INTO system_settings (setting_key, setting_value_json, updated_at, updated_by)
            VALUES ('sandbox_desired_packages', :val, NOW()::text, 'system-migration')
            ON CONFLICT (setting_key) DO UPDATE
            SET setting_value_json = EXCLUDED.setting_value_json,
                updated_at = EXCLUDED.updated_at,
                updated_by = EXCLUDED.updated_by
            """
        ),
        {"val": json.dumps(desired, ensure_ascii=False)},
    )
    return 1


def _backfill_pdf_convert_to_word_agent_policy(conn: Any) -> int:
    row = conn.execute(
        text(
            """
            SELECT agent_policy_json
            FROM skill_versions
            WHERE skill_version_id = :version_id
              AND skill_id = :skill_id
            """
        ),
        {"version_id": PDF_CONVERT_TO_WORD_VERSION_ID, "skill_id": PDF_CONVERT_TO_WORD_SKILL_ID},
    ).mappings().first()
    if not row:
        return 0

    policy_json, changed = _normalize_pdf_convert_to_word_policy(row.get("agent_policy_json"))
    if not changed:
        return 0
    conn.execute(
        text(
            """
            UPDATE skill_versions
            SET agent_policy_json = :policy_json
            WHERE skill_version_id = :version_id
              AND skill_id = :skill_id
            """
        ),
        {
            "policy_json": policy_json,
            "version_id": PDF_CONVERT_TO_WORD_VERSION_ID,
            "skill_id": PDF_CONVERT_TO_WORD_SKILL_ID,
        },
    )
    return 1


def _sync_local_storage_keys_from_existing_paths(conn: Any) -> int:
    rows = conn.execute(text("""
        SELECT file_id, stored_path, storage_key
        FROM files
        WHERE COALESCE(storage_backend, 'local') <> 'virtual'
          AND stored_path IS NOT NULL
        ORDER BY file_id
    """)).mappings().all()
    updates: list[dict[str, str]] = []
    for row in rows:
        file_id = str(row.get("file_id") or "").strip()
        if not file_id:
            continue
        derived_key = derive_storage_key_from_stored_path(str(row.get("stored_path") or ""), require_exists=True)
        if not derived_key:
            continue
        current_key = str(row.get("storage_key") or "").strip()
        if current_key == derived_key:
            continue
        updates.append({
            "file_id": file_id,
            "storage_key": derived_key,
        })
    if updates:
        conn.execute(
            text("UPDATE files SET storage_key = :storage_key WHERE file_id = :file_id"),
            updates,
        )
    return len(updates)


def _sync_skill_md_file_ids_from_existing_paths(conn: Any) -> int:
    rows = conn.execute(
        text(
            """
            SELECT sv.skill_version_id, sv.skill_md_path
            FROM skill_versions sv
            WHERE sv.skill_md_file_id IS NULL
              AND sv.skill_md_path IS NOT NULL
            ORDER BY sv.skill_version_id
            """
        )
    ).mappings().all()
    updates: list[dict[str, str]] = []
    unmatched_count = 0
    for row in rows:
        version_id = str(row.get("skill_version_id") or "").strip()
        skill_md_path = str(row.get("skill_md_path") or "").strip()
        if not version_id or not skill_md_path:
            continue
        file_row = None
        derived_key = derive_storage_key_from_stored_path(skill_md_path, require_exists=True)
        if derived_key:
            file_row = conn.execute(
                text(
                    """
                    SELECT file_id
                    FROM files
                    WHERE storage_key = :storage_key
                      AND COALESCE(lifecycle_status, 'active') = 'active'
                    ORDER BY created_at DESC, file_id DESC
                    LIMIT 1
                    """
                ),
                {"storage_key": derived_key},
            ).mappings().first()
        if not file_row:
            candidate_paths: list[str] = []
            for candidate in (
                skill_md_path,
                normalize_stored_path(skill_md_path),
                str(Path(normalize_stored_path(skill_md_path)).resolve(strict=False)),
            ):
                value = str(candidate or "").strip()
                if value and value not in candidate_paths:
                    candidate_paths.append(value)
            for candidate_path in candidate_paths:
                file_row = conn.execute(
                    text(
                        """
                        SELECT file_id
                        FROM files
                        WHERE stored_path = :stored_path
                          AND COALESCE(lifecycle_status, 'active') = 'active'
                        ORDER BY created_at DESC, file_id DESC
                        LIMIT 1
                        """
                    ),
                    {"stored_path": candidate_path},
                ).mappings().first()
                if file_row:
                    break
        file_id = str((file_row or {}).get("file_id") or "").strip()
        if not file_id:
            unmatched_count += 1
            continue
        updates.append(
            {
                "skill_version_id": version_id,
                "skill_md_file_id": file_id,
            }
        )
    if updates:
        conn.execute(
            text(
                """
                UPDATE skill_versions
                SET skill_md_file_id = :skill_md_file_id
                WHERE skill_version_id = :skill_version_id
                """
            ),
            updates,
        )
    if unmatched_count:
        logger.info(
            "Could not backfill skill_md_file_id for %s skill_versions rows from legacy skill_md_path values",
            unmatched_count,
        )
    return len(updates)


# ─── Table Definitions ───────────────────────────────────────────────

files = Table(
    "files",
    metadata,
    Column("file_id", String, primary_key=True),
    Column("original_name", String, nullable=False),
    Column("stored_path", String),
    Column("storage_backend", String, nullable=False, server_default="local"),
    Column("storage_key", String),
    Column("storage_status", String, nullable=False, server_default="unknown"),
    Column("storage_last_checked_at", String),
    Column("storage_missing_detected_at", String),
    Column("file_sha256", String, nullable=False),
    Column("file_size_bytes", Integer, nullable=False),
    Column("uploaded_by", String, server_default="default"),
    Column("created_at", String, nullable=False),
    # Unified library columns (PR1-library)
    Column("visibility_scope", String, server_default="user"),
    Column("owner_user_id", String),
    Column("folder_id", String),
    Column("source_channel", String, server_default="legacy"),
    Column("lifecycle_status", String, server_default="active"),
    Column("department_id", String),
    Column("inline_context", Text),
)

skills = Table(
    "skills",
    metadata,
    Column("skill_id", String, primary_key=True),
    Column("seq", Integer),
    Column("tag", Text, nullable=False, server_default=""),
    Column("skill_name", String, nullable=False),
    Column("skill_code", String, nullable=False, unique=True),
    Column("skill_category", String, nullable=False),
    Column("applicable_review_type", String, nullable=False),
    Column("skill_scope", String, nullable=False, server_default="general"),
    Column("capability_type", String),
    Column("status", String, nullable=False, server_default="draft"),
    Column("archived_from_status", String),
    Column("lifecycle_history_json", Text, nullable=False, server_default="[]"),
    Column("updated_by", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("execution_profile", String, server_default="general_flexible"),
    Column("skill_kind", String),
    Column("domain_engine", String),
    Column("capability_family", String),
    Column("domain_profile_json", Text),
    Column("default_launch_contract_json", Text),
    Column("agent_product_profile_json", JSONB),
    Column("publish_restricted", Boolean, nullable=False, server_default="false"),
    Column("replaced_by_skill_id", String),
    Column("replaced_at", String),
    Column("replacement_reason", Text),
)

skill_packages = Table(
    "skill_packages",
    metadata,
    Column("package_id", String, primary_key=True),
    Column("owner_user_id", String, nullable=False),
    Column("source_type", String, nullable=False),
    Column("source_ref", Text),
    Column("source_repo", Text),
    Column("source_path", Text),
    Column("source_branch", Text),
    Column("source_commit_sha", Text),
    Column("pack_format", String),
    Column("bundle_root_path", Text),
    Column("manifest_json", Text),
    Column("file_manifest_json", Text),
    Column("compatibility_status", String),
    Column("compatibility_report_json", Text),
    Column("import_status", String, nullable=False, server_default="detected"),
    Column("materialized_skill_id", String, ForeignKey("skills.skill_id")),
    Column("materialized_version_id", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_skill_packages_owner_status", "owner_user_id", "import_status", "updated_at"),
    Index("idx_skill_packages_materialized_skill", "materialized_skill_id"),
    Index("idx_skill_packages_source_type", "source_type", "updated_at"),
)

skill_versions = Table(
    "skill_versions",
    metadata,
    Column("skill_version_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("package_id", String, ForeignKey("skill_packages.package_id")),
    Column("version_label", String, nullable=False),
    Column("clinical_intent", Text),
    Column("logic_notes", Text),
    Column("contraindication_notes", Text),
    Column("input_schema_json", Text),
    Column("output_schema_json", Text),
    Column("skill_config_json", Text),
    Column("section_schema_json", Text),
    Column("facts_contract_json", Text),
    Column("report_template_json", Text),
    Column("authoring_meta_json", Text),
    Column("authoring_source", String, nullable=False, server_default="manual"),
    Column("source_type", String),
    Column("method_source_doc_id", String),
    Column("source_doc_ids_json", Text),
    Column("method_version", String),
    Column("method_compile_hash", String),
    Column("facts_contract_id", String),
    Column("catalog_id", String),
    Column("catalog_version", String),
    Column("catalog_hash", String),
    Column("report_template_id", String),
    Column("preview_json", Text),
    Column("mapping_coverage_json", Text),
    Column("last_dryrun_run_id", String),
    Column("dryrun_approved_at", DateTime),
    Column("reasoning_schema_json", Text),
    Column("rule_templates_json", Text),
    Column("risk_mapping_rules_json", Text),
    Column("compiled_dsl_json", Text),
    Column("validation_result", String),
    Column("validation_messages_json", Text),
    Column("is_published", Integer, nullable=False, server_default="0"),
    Column("default_agent_auto_select_enabled", Boolean, nullable=False, server_default="false"),
    Column("release_note", Text),
    Column("pack_format", String, server_default="native_json"),
    Column("skill_md_path", Text),
    Column("skill_md_file_id", String, ForeignKey("files.file_id")),
    Column("runtime_mode", String, server_default="default"),
    Column("execution_protocol", String, server_default="code_block_v1"),
    Column("agent_policy_json", Text),
    Column("runtime_status", String),
    Column("runtime_error_text", Text),
    # External skill import columns
    Column("bundle_root_path", Text),
    Column("source_ref", String),
    Column("compatibility_status", String),
    Column("compatibility_report_json", Text),
    Column("origin_listing_id", String),
    Column("bundle_status", String),
    Column("runtime_adapter", String),
    Column("runtime_bundle_json", Text),
    Column("authoring_bundle_json", Text),
    Column("launch_contract_json", Text),
    Column("entry_shell_policy", String, nullable=False, server_default="auto"),
    Column("output_object_types_json", Text),
    Column("snapshot_digest", String),
    Column("snapshot_path", Text),
    Column("asset_source_mode", String),
    # Evidence Convergence Layer (ECL) per-skill config (private, nullable, opt-in)
    Column("evidence_convergence_json", Text),
    Column("tool_runtime_tools_json", Text),
    Column("created_at", String, nullable=False),
    Index("idx_skill_versions_skill_id", "skill_id"),
    Index("idx_skill_versions_package_id", "package_id"),
    Index("idx_skill_versions_runtime_adapter", "runtime_adapter"),
)

# M1.1: neutral source identity only; business ACL and active pointers stay
# with their respective owners. KB document_id is exactly the existing doc_id.
documents = Table(
    "documents", metadata,
    Column("document_id", String, primary_key=True),
    Column("owner_kind", String, nullable=False),
    Column("created_by", String),
    Column("created_at", String, nullable=False),
    CheckConstraint("owner_kind IN ('knowledge','encounter')", name="ck_documents_owner_kind"),
)

encounters = Table(
    "encounters", metadata,
    Column("encounter_id", String, primary_key=True),
    Column("uploaded_by", String, nullable=False),
    Column("hospital", String),
    Column("source", String),
    Column("display_summary", Text),
    Column("encounter_time", String),
    Column("latest_active_version_id", String),
    Column("default_readable_version_id", String),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("created_at", String, nullable=False),
    CheckConstraint("revision > 0", name="ck_encounters_revision"),
    Index("idx_encounters_uploader", "uploaded_by", "created_at"),
)

def _snapshot_location_check(column: str, *, unit=False) -> str:
    loc = f"{column}::jsonb->'locator'"
    present = ' AND '.join(f"COALESCE({loc}->>'{key}','') <> ''" for key in
        ('version_id','parse_run_id','snapshot_sha256','manifest_sha256','detail_id','unit_id','field'))
    present += f" AND {loc}->>'field'='data_content' AND COALESCE({loc}->>'snapshot_sha256','') ~ '^[0-9a-f]{{64}}$' AND COALESCE({loc}->>'manifest_sha256','') ~ '^[0-9a-f]{{64}}$'"
    bounds = ' AND '.join(f"COALESCE({loc}->>'{key}','') ~ '^[0-9]+$'" for key in
        ('segment_index','start','end','detail_start','detail_end'))
    ranges = f"({loc}->>'end')::numeric > ({loc}->>'start')::numeric AND ({loc}->>'detail_end')::numeric > ({loc}->>'detail_start')::numeric"
    membership = f" AND {loc}->>'parse_run_id'=parse_run_id AND {loc}->>'unit_id'=unit_id AND ({loc}->>'end')::numeric <= char_length(full_text) AND ({loc}->>'detail_end')::numeric-({loc}->>'detail_start')::numeric=char_length(full_text)" if unit else ''
    return f"COALESCE((page_no > 0 AND COALESCE({loc}->>'kind','pdf_page')='pdf_page') OR (page_no IS NULL AND {loc}->>'kind'='snapshot_detail' AND {present} AND CASE WHEN {bounds} THEN {ranges}{membership} ELSE false END), false)"


encounter_versions = Table(
    "encounter_versions", metadata,
    Column("version_id", String, primary_key=True),
    Column("encounter_id", String, ForeignKey("encounters.encounter_id")),
    Column("document_id", String, ForeignKey("documents.document_id"), nullable=False, unique=True),
    Column("file_id", String, ForeignKey("files.file_id"), nullable=False),
    Column("file_sha256", String, nullable=False),
    Column("uploaded_by", String, nullable=False),
    Column("upload_sequence", Integer, nullable=False),
    Column("idempotency_key", String, nullable=False),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id")),
    Column("current_fact_generation_id", String),
    Column("source_kind", String, nullable=False, server_default="pdf"),
    Column("source_metadata_json", JSONB, nullable=False, server_default="{}"),
    CheckConstraint("source_kind IN ('pdf','mda_medcase')", name="ck_encounter_versions_source_kind"),
    Column("status", String, nullable=False, server_default="active"),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("created_at", String, nullable=False),
    CheckConstraint("status IN ('active','voided')", name="ck_encounter_versions_status"),
    CheckConstraint("revision > 0", name="ck_encounter_versions_revision"),
    CheckConstraint("upload_sequence > 0", name="ck_encounter_versions_sequence"),
    UniqueConstraint("uploaded_by", "idempotency_key", name="uq_encounter_versions_idempotency"),
    UniqueConstraint("encounter_id", "upload_sequence", name="uq_encounter_versions_sequence"),
    UniqueConstraint("encounter_id", "version_id", name="uq_encounter_versions_scope"),
    Index("idx_encounter_versions_uploader", "uploaded_by", "created_at"),
)
# Scoped pointers cannot accidentally select another encounter's upload.
for _pointer in ("latest_active_version_id", "default_readable_version_id"):
    encounters.append_constraint(ForeignKeyConstraint(
        ["encounter_id", _pointer],
        ["encounter_versions.encounter_id", "encounter_versions.version_id"],
        name=f"fk_encounters_{_pointer}", use_alter=True,
    ))

encounter_identifiers = Table(
    "encounter_identifiers", metadata,
    Column("identifier_id", String, primary_key=True),
    Column("encounter_id", String, ForeignKey("encounters.encounter_id"), nullable=False),
    Column("identifier_type", String, nullable=False),
    Column("raw_value", Text, nullable=False),
    Column("normalized_value", Text, nullable=False),
    Column("source", String, nullable=False),
    Column("source_version_id", String, ForeignKey("encounter_versions.version_id")),
    Column("source_ref_json", Text),
    Column("confirmed_by", String, nullable=False),
    Column("confirmed_at", String, nullable=False),
    # Numbers intentionally are not globally unique.
    Index("idx_encounter_identifiers_lookup", "identifier_type", "normalized_value"),
)

# S2 terminology: mutable, CAS-ed drafts and append-only effective snapshots.
terminology_scopes = Table(
    "terminology_scopes", metadata,
    Column("scope_id", String, primary_key=True),
    Column("kind", String, nullable=False),
    Column("hospital_name_key", String, unique=True),
    Column("hospital_name_raw", Text),
    Column("approval_basis", Text),
    Column("draft_json", JSONB, nullable=False),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("active_release_id", String),
    Column("updated_by", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint("revision > 0", name="ck_terminology_revision"),
    CheckConstraint("(kind='public' AND scope_id='public' AND hospital_name_key IS NULL) OR "
                    "(kind='hospital' AND scope_id<>'public' AND length(hospital_name_key)>0 "
                    "AND hospital_name_key IS NOT NULL AND approval_basis IS NOT NULL AND length(approval_basis)>0)", name="ck_terminology_scope_kind"),
)
terminology_releases = Table(
    "terminology_releases", metadata,
    Column("release_id", String, primary_key=True),
    Column("scope_id", String, ForeignKey("terminology_scopes.scope_id"), nullable=False),
    Column("base_public_release_id", String, ForeignKey("terminology_releases.release_id")),
    Column("schema_version", String, nullable=False),
    Column("matcher_version", String, nullable=False),
    Column("effective_payload_json", JSONB, nullable=False),
    Column("content_hash", String, nullable=False),
    Column("draft_hash", String, nullable=False),
    Column("published_by", String, nullable=False),
    Column("published_at", String, nullable=False),
    UniqueConstraint("scope_id", "draft_hash", name="uq_terminology_draft_release"),
    UniqueConstraint("scope_id", "release_id", name="uq_terminology_scope_release"),
)
terminology_scopes.append_constraint(ForeignKeyConstraint(
    ["scope_id", "active_release_id"],
    ["terminology_releases.scope_id", "terminology_releases.release_id"],
    name="fk_terminology_active_release", use_alter=True,
))

# S4 inventory queue. Collection never changes a decision or publishes an alias.
terminology_candidates = Table(
    "terminology_candidates", metadata,
    Column("candidate_id", String, primary_key=True),
    Column("scope_id", String, nullable=False),  # approved scope or unknown-source
    Column("dimension", String, nullable=False),
    Column("raw_text", Text, nullable=False),
    Column("raw_hash", String, nullable=False),
    Column("match_key", Text, nullable=False),
    Column("status", String, nullable=False, server_default="pending"),
    Column("suggestion_json", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("reviewed_by", String),
    Column("reviewed_at", String),
    Column("decision", String),
    Column("reason", Text),
    Column("draft_alias_id", String),
    Column("release_id", String, ForeignKey("terminology_releases.release_id")),
    Column("created_at", String, nullable=False),
    UniqueConstraint("scope_id", "dimension", "raw_hash", name="uq_terminology_candidate_raw"),
    CheckConstraint("dimension IN ('frequency','route','unclassified')", name="ck_terminology_candidate_dimension"),
    CheckConstraint("status IN ('pending','approved','rejected','draft','published') AND revision>0", name="ck_terminology_candidate_review"),
    CheckConstraint("length(raw_text) BETWEEN 1 AND 80 AND length(raw_hash)=64 AND suggestion_json='{}'::jsonb", name="ck_terminology_candidate_minimal"),
)

terminology_occurrences = Table(
    "terminology_occurrences", metadata,
    Column("occurrence_key", String, primary_key=True),
    Column("candidate_id", String, ForeignKey("terminology_candidates.candidate_id")),
    Column("scope_id", String, nullable=False),
    Column("dimension", String, nullable=False),
    Column("raw_text", Text, nullable=False),
    Column("raw_hash", String, nullable=False),
    Column("owner_id", String, nullable=False),
    Column("source_kind", String, nullable=False),
    Column("version_id", String, ForeignKey("encounter_versions.version_id")),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id")),
    Column("generation_id", String, ForeignKey("encounter_fact_generations.generation_id")),
    Column("source_ref_json", JSONB, nullable=False),
    Column("observations_json", JSONB, nullable=False),
    Column("created_at", String, nullable=False),
    CheckConstraint("dimension IN ('frequency','route','unclassified')", name="ck_terminology_occurrence_dimension"),
    CheckConstraint("source_kind IN ('patient_record','table_material')", name="ck_terminology_occurrence_source"),
    CheckConstraint("length(raw_text) BETWEEN 1 AND 80 AND length(raw_hash)=64", name="ck_terminology_occurrence_minimal"),
    Index("idx_terminology_occurrence_candidate", "candidate_id", "version_id"),
)

encounter_identity_confirmations = Table(
    "encounter_identity_confirmations", metadata,
    Column("confirmation_id", String, primary_key=True),
    Column("version_id", String, ForeignKey("encounter_versions.version_id"), nullable=False),
    Column("candidates_json", Text, nullable=False),
    Column("confirmed_values_json", Text, nullable=False),
    Column("modification_basis", Text),
    Column("config_version", String, nullable=False),
    Column("match_result_json", Text, nullable=False),
    Column("confirmed_by", String, nullable=False),
    Column("confirmed_at", String, nullable=False),
)

# Durable identity-only task/outbox, independent of M2 document processing.
encounter_identity_tasks = Table(
    "encounter_identity_tasks", metadata,
    Column("version_id", String, ForeignKey("encounter_versions.version_id"), primary_key=True),
    Column("status", String, nullable=False, server_default="not_started"),
    Column("result_json", Text, nullable=False, server_default="{}"),
    Column("error_code", String),
    Column("updated_at", String, nullable=False),
    CheckConstraint("status IN ('not_started','running','found','not_found','failed')",
                    name="ck_encounter_identity_task_status"),
    Index("idx_encounter_identity_tasks_pending", "status", "updated_at"),
)

# Immutable aliases: one outgoing merge per encounter; source provenance survives.
encounter_merges = Table(
    "encounter_merges", metadata,
    Column("merge_id", String, primary_key=True),
    Column("source_encounter_id", String, ForeignKey("encounters.encounter_id"), nullable=False, unique=True),
    Column("target_encounter_id", String, ForeignKey("encounters.encounter_id"), nullable=False),
    Column("confirmed_by", String, nullable=False),
    Column("reason", Text, nullable=False),
    Column("source_revision", Integer, nullable=False),
    Column("target_revision", Integer, nullable=False),
    Column("confirmation_basis_json", Text, nullable=False),
    Column("created_at", String, nullable=False),
    CheckConstraint("source_encounter_id <> target_encounter_id", name="ck_encounter_merge_not_self"),
    Index("idx_encounter_merges_target", "target_encounter_id"),
)

encounter_lifecycle_events = Table(
    "encounter_lifecycle_events", metadata,
    Column("event_id", String, primary_key=True),
    Column("encounter_id", String, ForeignKey("encounters.encounter_id")),
    Column("target_version_id", String, ForeignKey("encounter_versions.version_id")),
    Column("affected_version_ids_json", Text, nullable=False),
    Column("action", String, nullable=False),
    Column("actor_id", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("before_state_json", Text, nullable=False),
    Column("after_state_json", Text, nullable=False),
    CheckConstraint("action IN ('void','restore')", name="ck_encounter_lifecycle_events_action"),
    CheckConstraint("encounter_id IS NOT NULL OR target_version_id IS NOT NULL", name="ck_encounter_lifecycle_events_target"),
)

kb_documents = Table(
    "kb_documents",
    metadata,
    Column("doc_id", String, ForeignKey("documents.document_id", name="fk_kb_documents_document", deferrable=True, initially="DEFERRED"), primary_key=True),
    Column("doc_title", String, nullable=False),
    Column("doc_type", String, nullable=False),
    Column("version_label", String),
    Column("effective_date", String),
    Column("source_file_id", String, ForeignKey("files.file_id")),
    Column("upload_status", String, nullable=False),
    Column("parse_status", String, nullable=False),
    Column("index_status", String, nullable=False),
    Column("total_pages", Integer),
    Column("ocr_pages", Integer),
    Column("parse_failed_pages", Integer),
    Column("quality_score", Float),
    Column("created_at", String, nullable=False),
    # Unified library columns (PR1-library)
    Column("visibility_scope", String, server_default="user"),
    Column("owner_user_id", String),
    Column("source_channel", String, server_default="legacy"),
    Column("parse_sources_json", Text),
    Column("graph_status", String, server_default="pending"),
    Column("graph_built_at", String),
    Column("graph_domain", String),
    Column("graph_domain_stale", Boolean, server_default="false"),
    Column("graph_entity_count", Integer, server_default="0"),
    Column("is_searchable", Boolean, server_default="false"),
    # KB PDF engine upgrade
    Column("parse_strategy", String),
    Column("last_parse_error_text", Text),
    Column("last_index_error_text", Text),
    Column("status_updated_at", DateTime(timezone=True)),
    Column("active_job_id", String),
    Column("kb_tier", String),
    Column("department_id", String),
    # D8: latest attempt vs. active (retrievable) parse run are separate pointers.
    # A failed reparse must never clear the version users are still searching.
    Column("latest_parse_run_id", String),
    Column("active_parse_run_id", String),
    # Gate 1 is additive: the v2 reader still resolves active_parse_run_id.
    # v3 readers must later resolve the exact (doc, parse, projection) triple.
    Column("active_retrieval_projection_id", String),
    Column("active_projection_hash", String),
    Column("last_ingest_stage", String),
    Column("current_ingest_request_id", String),
    Column("availability_state", String, server_default="processing"),
    Column("ingest_warning_codes_json", Text),
    # Document-level typed retrieval authority.  Nullable through Gate 1 so
    # legacy rows can be classified and reported before v3 fail-closed reads.
    Column("retrieval_tier", String),
    Column("lifecycle_identity", String),
    Column("lifecycle_hash", String),
    Column("identity_card_json", JSONB),
    Column("identity_card_draft_json", JSONB),
    Column("identity_card_revision", Integer, nullable=False, server_default="0"),
    Column("identity_card_state", String, nullable=False, server_default="pending"),
    Column("identity_confirmed_by", String),
    Column("identity_confirmed_at", String),
    Column("document_family_key", String),
    Column("source_version_state", String, nullable=False, server_default="current"),
    Column("replaced_by_doc_id", String, ForeignKey("kb_documents.doc_id")),
    Column("replacement_target_doc_id", String, ForeignKey("kb_documents.doc_id")),
    Column("default_retrieval_excluded", Boolean, nullable=False, server_default="false"),
    Index("idx_kb_documents_retrieval_lifecycle", "retrieval_tier", "lifecycle_identity"),
)

# Document identity is additive; no existing source/ACL/search field is rewritten.
kb_document_identity_events = Table(
    "kb_document_identity_events", metadata,
    Column("event_id", String, primary_key=True),
    Column("doc_id", String, ForeignKey("kb_documents.doc_id", ondelete="CASCADE"), nullable=False),
    Column("operation_id", String, nullable=False, unique=True),
    Column("action", String, nullable=False),
    Column("actor", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("reason", Text, nullable=False),
    Column("before_revision", Integer, nullable=False),
    Column("after_revision", Integer, nullable=False),
    Column("before_hash", String),
    Column("after_hash", String),
    Column("source_snapshot", JSONB, nullable=False),
    Column("payload_json", JSONB, nullable=False),
    Index("idx_kb_identity_events_doc", "doc_id", "created_at"),
)

IDENTITY_CARD_COLUMNS = {
    "identity_card_json": "JSONB",
    "identity_card_draft_json": "JSONB",
    "identity_card_revision": "INTEGER NOT NULL DEFAULT 0",
    "identity_card_state": "VARCHAR NOT NULL DEFAULT 'pending'",
    "identity_confirmed_by": "VARCHAR",
    "identity_confirmed_at": "VARCHAR",
    "document_family_key": "VARCHAR",
    "source_version_state": "VARCHAR NOT NULL DEFAULT 'current'",
    "replaced_by_doc_id": "VARCHAR REFERENCES kb_documents(doc_id)",
    "replacement_target_doc_id": "VARCHAR REFERENCES kb_documents(doc_id)",
    "default_retrieval_excluded": "BOOLEAN NOT NULL DEFAULT false",
}


def migrate_document_identity_cards(conn) -> None:
    """Idempotent additive DDL. NULL family means independent doc_id family."""
    for name, ddl in IDENTITY_CARD_COLUMNS.items():
        conn.execute(text(f"ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS {name} {ddl}"))
    conn.execute(text("""CREATE UNIQUE INDEX IF NOT EXISTS idx_kb_identity_current_family
        ON kb_documents(document_family_key) WHERE document_family_key IS NOT NULL
        AND source_version_state='current' AND NOT default_retrieval_excluded"""))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_kb_identity_family ON kb_documents(document_family_key,source_version_state)"))
    conn.execute(text("""CREATE INDEX IF NOT EXISTS idx_kb_identity_label ON kb_documents
        ((identity_card_json->'product'->>'generic_name'),(identity_card_json->'product'->>'dosage_form'))
        WHERE doc_type='drug_label' AND identity_card_state='confirmed'"""))


system_settings = Table(
    "system_settings",
    metadata,
    Column("setting_key", String, primary_key=True),
    Column("setting_value_json", Text, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("updated_by", String),
)

# ─── KB Upload Requests (Phase 1 approval flow) ─────────────────

kb_upload_requests = Table(
    "kb_upload_requests",
    metadata,
    Column("request_id", String, primary_key=True),
    Column("source_file_id", String, nullable=False),
    Column("submitter_user_id", String, nullable=False),
    Column("submitter_department_id", String),
    Column("requested_kb_tier", String, nullable=False),
    Column("requested_department_id", String),
    Column("doc_title", String, nullable=False),
    Column("doc_type", String, nullable=False),
    Column("version_label", String),
    Column("effective_date", String),
    Column("approval_mode_snapshot", String, nullable=False),
    Column("approval_status", String, nullable=False),
    Column("approved_by", String),
    Column("approved_at", String),
    Column("rejected_by", String),
    Column("rejected_at", String),
    Column("rejection_reason", String),
    Column("created_doc_id", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
)

sandbox_build_jobs = Table(
    "sandbox_build_jobs",
    metadata,
    Column("build_id", String, primary_key=True),
    Column("job_id", String, unique=True, nullable=False),
    Column("action_type", String, nullable=False),          # build | rollback
    Column("status", String, nullable=False),               # queued | building | ready | failed
    Column("snapshot_python_json", Text),
    Column("snapshot_npm_json", Text),
    Column("snapshot_manifest_hash", String),
    Column("image_tag", String),
    Column("image_digest", String),
    Column("log_path", String),
    Column("log_tail", Text),
    Column("error_text", Text),
    Column("requested_by", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("started_at", String),
    Column("finished_at", String),
)

kb_chunks = Table(
    "kb_chunks",
    metadata,
    Column("kb_chunk_id", String, primary_key=True),
    Column("doc_id", String, ForeignKey("kb_documents.doc_id"), nullable=False),
    Column("chunk_order", Integer, nullable=False),
    Column("page_no", Integer),
    Column("paragraph_id", String),
    Column("chunk_text", Text, nullable=False),
    Column("created_at", String, nullable=False),
    # D7: kb_chunks is a *versioned local projection* of one parse run.
    # parse_run_id stays nullable at the column level because approved derived
    # KB, seed rows and legacy producers are not source parse projections; the
    # application enforces non-null for canonical source documents.
    Column("parse_run_id", String),
    Column("chunk_kind", String),
    Column("page_order_index", Integer),
    Column("unit_index", Integer),
    Column("source_ref_json", Text),
    Column("text_hash", String),
    Column("projection_hash", String),
    Column("projection_status", String),  # staged | verified
    Column("projection_write_token", String),
    # Document retrieval projection v3 (nullable during the additive gate).
    Column("projection_id", String, ForeignKey("document_retrieval_projections.projection_id")),
    Column(
        "structure_annotation_id",
        String,
        ForeignKey("document_structure_annotations.annotation_id"),
    ),
    Column("source_unit_id", String),
    Column("semantic_parent_id", String),
    Column("child_order_in_parent", Integer),
    Column("window_index", Integer),
    Column("window_count", Integer),
    Column("evidence_text", Text),
    Column("search_text", Text),
    Column("evidence_text_hash", String),
    Column("search_text_hash", String),
    Column("section_path_json", JSONB),
    Column("structure_source_kind", String),
    Column("lexical_analyzer_version", String),
    # Typed non-canonical evidence identity.  Legacy rows remain NULL until the
    # unclassified=0 backfill gate; Gate 1 must not change v2 visibility.
    Column("retrieval_tier", String),
    Column("lifecycle_identity", String),
    Column("lifecycle_hash", String),
    Index("idx_kb_chunks_doc_id", "doc_id"),
    Index("idx_kb_chunks_doc_order", "doc_id", "chunk_order"),
    Index("idx_kb_chunks_doc_run_order", "doc_id", "parse_run_id", "chunk_order"),
    Index("idx_kb_chunks_run_chunk", "parse_run_id", "kb_chunk_id"),
    Index("idx_kb_chunks_projection_order", "doc_id", "parse_run_id", "projection_id", "chunk_order"),
    Index("idx_kb_chunks_projection_parent", "projection_id", "semantic_parent_id", "child_order_in_parent"),
    Index("idx_kb_chunks_tier_lifecycle", "retrieval_tier", "lifecycle_identity", "lifecycle_hash"),
)

skill_kb_bindings = Table(
    "skill_kb_bindings",
    metadata,
    Column("binding_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("doc_id", String, ForeignKey("kb_documents.doc_id"), nullable=False),
    Column("binding_scope", String, nullable=False),
    Column("enabled", Boolean, server_default="true"),
    Column("priority", Integer, server_default="0"),
    Column("binding_role", String, nullable=True),  # NULL/"reference"/"sample"; data_source uses skill_data_tables
    Column("created_at", String, nullable=False),
)

review_cases = Table(
    "review_cases",
    metadata,
    Column("case_id", String, primary_key=True),
    Column("case_name", String, nullable=False),
    Column("patient_id_masked", String, nullable=False),
    Column("source_type", String),
    Column("visit_date", String),
    Column("patient_context_json", Text),
    Column("case_status", String, nullable=False, server_default="active"),
    Column("case_version", Integer, nullable=False, server_default="1"),
    Column("last_structured_at", String),
    Column("last_ingest_error_text", Text),
    Column("created_at", String, nullable=False),
)

review_case_files = Table(
    "review_case_files",
    metadata,
    Column("case_file_id", String, primary_key=True),
    Column("case_id", String, ForeignKey("review_cases.case_id"), nullable=False),
    Column("file_id", String, ForeignKey("files.file_id"), nullable=False),
    Column("file_order", Integer),
    Column("created_at", String, nullable=False),
    Index("idx_review_case_files_case_file", "case_id", "file_id"),
)

source_file = Table(
    "source_file",
    metadata,
    Column("source_file_id", String, primary_key=True),
    Column("storage_file_id", String, ForeignKey("files.file_id"), nullable=False),
    Column("display_name", String, nullable=False, server_default=""),
    Column("mime_type", String),
    Column("page_count", Integer),
    UniqueConstraint("storage_file_id", name="uq_source_file_storage_file_id"),
)

pdf_page = Table(
    "pdf_page",
    metadata,
    Column("pdf_page_id", String, primary_key=True),
    Column("source_file_id", String, ForeignKey("source_file.source_file_id"), nullable=False),
    Column("page_number", Integer, nullable=False),
    Column("raw_text", Text),
    Column("ocr_text", Text),
    Column("text_source", String),
    UniqueConstraint("source_file_id", "page_number", name="uq_pdf_page_source_page"),
    CheckConstraint(
        "raw_text IS NOT NULL OR ocr_text IS NOT NULL",
        name="ck_pdf_page_has_text",
    ),
)

chart_document = Table(
    "chart_document",
    metadata,
    Column("chart_document_id", String, primary_key=True),
    Column("source_file_id", String, ForeignKey("source_file.source_file_id"), nullable=False),
    Column("normalized_title", String, nullable=False, server_default=""),
    Column("document_type", String),
    Column("start_page", Integer, nullable=False),
    Column("end_page", Integer, nullable=False),
    Column("issued_at", String),
    Column("page_spans", JSONB, nullable=False),
    Column("text_hash", String),
    UniqueConstraint(
        "source_file_id",
        "start_page",
        "end_page",
        "normalized_title",
        name="uq_chart_document_instance",
    ),
    Index("idx_chart_document_source_file", "source_file_id"),
    Index("idx_chart_document_text_hash", "text_hash"),
)

chart_section = Table(
    "chart_section",
    metadata,
    Column("chart_section_id", String, primary_key=True),
    Column("chart_document_id", String, ForeignKey("chart_document.chart_document_id"), nullable=False),
    Column("section_order", Integer, nullable=False),
    Column("section_title", String, nullable=False, server_default=""),
    Column("section_type", String),
    Column("page_spans", JSONB, nullable=False),
    Column("section_text", Text),
    Index("idx_chart_section_document_order", "chart_document_id", "section_order"),
)

document_subtype_audit = Table(
    "document_subtype_audit",
    metadata,
    Column("subtype_audit_id", String, primary_key=True),
    Column("chart_document_id", String, ForeignKey("chart_document.chart_document_id"), nullable=False),
    Column("rule_based_subtype", String),
    Column("llm_subtype", String),
    Column("final_subtype", String),
    Column("decision_source", String),
    Column("audit_payload", JSONB),
    UniqueConstraint("chart_document_id", name="uq_document_subtype_audit_document"),
)

qc_rule = Table(
    "qc_rule",
    metadata,
    Column("rule_id", String, primary_key=True),
    Column("rule_code", String, nullable=False),
    Column("rule_name", String, nullable=False),
    Column("qc_type", String, nullable=False),
    Column("severity", String),
    Column("applicability_scope", String, nullable=False),
    Column("applicable_subtypes", JSONB),
    Column("clinical_reviewer", String),
    Column("is_active", Boolean, nullable=False, server_default="false"),
    CheckConstraint(
        "("
        "  (applicability_scope = 'listed_subtypes'"
        "   AND applicable_subtypes IS NOT NULL"
        "   AND jsonb_typeof(applicable_subtypes) = 'array'"
        "   AND jsonb_array_length(applicable_subtypes) > 0)"
        "  OR"
        "  (applicability_scope <> 'listed_subtypes' AND applicable_subtypes IS NULL)"
        ")",
        name="qc_rule_subtype_consistency",
    ),
    CheckConstraint(
        "(is_active = FALSE) OR (clinical_reviewer IS NOT NULL AND btrim(clinical_reviewer) <> '')",
        name="qc_rule_signoff_gate",
    ),
)

review_runs = Table(
    "review_runs",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("case_id", String, ForeignKey("review_cases.case_id"), nullable=False),
    Column("review_types_json", Text, nullable=False),
    Column("runner_scope", String, nullable=False, server_default="case"),
    Column("primary_skill_id", String),
    Column("status", String, nullable=False),
    Column("final_outcome", String, nullable=False, server_default="normal"),
    Column("runtime_options_json", Text),
    Column("overall_risk_level", String),
    Column("overall_summary", Text),
    Column("error_text", Text),
    Column("warning_text", Text),
    Column("started_at", String),
    Column("enqueued_at", DateTime(timezone=True)),
    Column("ended_at", String),
    Column("cancel_requested_at", DateTime(timezone=True)),
    Column("duration_ms", Integer),
    Column("aggregated_findings_json", Text),
    Column("missing_facts_raw_json", Text),
    Column("result_schema_version", String),
    Column("case_snapshot_version", Integer),
    Column("analysis_result_json", Text),
    Column("derived_views_json", Text),
    Column("derived_views_status", String, server_default="skipped"),
    Column("engine_profile", String, server_default="general_flexible"),
    Column("skill_snapshot_json", Text),
    Column("trace_json", Text),
    Column("trace_version", String),
    Column("selected_skills_json", Text),
    Column("catalog_snapshot_hash", String),
    Column("run_purpose", String, nullable=False, server_default="production_review"),
    Column("external_run_id", String),
    Column("runtime_origin", Text, nullable=False, server_default="internal"),
    Column("created_at", String, nullable=False),
    Index("idx_review_runs_created_at", "created_at"),
    Index(
        "uq_review_runs_external_run_id",
        "external_run_id",
        unique=True,
        postgresql_where=text("external_run_id IS NOT NULL"),
    ),
)

qc_run = Table(
    "qc_run",
    metadata,
    Column("qc_run_id", String, primary_key=True),
    Column("review_run_id", String, ForeignKey("review_runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("source_file_id", String, ForeignKey("source_file.source_file_id")),
    Column("run_type", String, nullable=False),
    Column("schema_version", String),
    Column("parser_version", String),
    Column("rulebase_version", String),
    Column("prompt_version", String),
    Column("model_name", String),
    Column("git_sha", String),
    Column("branch", String),
    Column("dirty_tree", Boolean, nullable=False, server_default="false"),
    Column("skill_id", String, ForeignKey("skills.skill_id")),
    Column("capability_type", String),
    Column("status", String, server_default="pending"),
    Column("sequence_no", Integer, server_default="0"),
    Column("started_at", DateTime(timezone=True)),
    Column("completed_at", DateTime(timezone=True)),
    Column("error_text", Text),
    Column("attempt_no", Integer, server_default="1"),
    Column("is_active", Boolean, server_default="true"),
    Column("superseded_by", String, ForeignKey("qc_run.qc_run_id")),
    # Fresh schema enforces NOT NULL with a 'v1' default — execution_path is
    # an audit field and a freshly-init DB has no historical NULL rows to
    # migrate. Existing prod DBs follow the staged backfill in
    # scripts/migrations/qc_run_execution_path_backfill.md (the loose CHECK
    # added by init_pg_tables only fires when no constraint exists yet).
    Column("execution_path", String, nullable=False, server_default="v1"),
    CheckConstraint(
        "run_type IN ('formal','content','cross','full','replay')",
        name="qc_run_type_ck",
    ),
    CheckConstraint(
        "(status IS NULL) OR (status IN ('pending','running','succeeded','failed','cancelled'))",
        name="ck_case_skill_run_status",
    ),
    CheckConstraint(
        "execution_path IN ('v1','v2_declarative')",
        name="ck_qc_run_execution_path",
    ),
)

qc_projection_manifest = Table(
    "qc_projection_manifest",
    metadata,
    Column("review_run_id", String, ForeignKey("review_runs.run_id", ondelete="CASCADE"), primary_key=True, nullable=False),
    Column("kind", String, primary_key=True, nullable=False),
    Column("last_qc_run_id", String, ForeignKey("qc_run.qc_run_id", ondelete="RESTRICT"), nullable=False),
    Column("projected_finding_ids", JSONB, nullable=False),
    Column("projected_evidence_ids", JSONB, nullable=False),
    Column("projected_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint(
        "kind IN ('primary','shadow')",
        name="ck_qc_projection_manifest_kind",
    ),
    Index("idx_qc_projection_manifest_last_qc_run", "last_qc_run_id"),
)

qc_finding = Table(
    "qc_finding",
    metadata,
    Column("qc_finding_id", String, primary_key=True),
    Column("qc_run_id", String, ForeignKey("qc_run.qc_run_id"), nullable=False),
    Column("review_run_id", String, ForeignKey("review_runs.run_id"), nullable=False),
    Column("qc_type", String, nullable=False),
    Column("rule_id", String, ForeignKey("qc_rule.rule_id")),
    Column("rule_code", String, nullable=False),
    Column("rule_name", String),
    Column("rule_summary", Text),
    Column("subject_type", String, nullable=False, server_default="document"),
    Column("subject_ref", String),
    Column("chart_document_id", String, ForeignKey("chart_document.chart_document_id")),
    Column("chart_section_id", String, ForeignKey("chart_section.chart_section_id")),
    Column("source_file_id", String, ForeignKey("source_file.source_file_id")),
    Column("bundle_fingerprint", String),
    Column("severity", String),
    Column("status", String, nullable=False),
    Column("verifier_status", String, nullable=False, server_default="confirmed"),
    Column("suppressed_reason", String),
    Column("finding_title", Text),
    Column("finding_detail", Text),
    Column("recommended_action", Text),
    Column("confidence", Float),
    Column("pre_suppress_finding_type", String),
    Column("suppressed_original_reasoning_path", Text),
    Column("suppressed_original_conclusion", Text),
    Column("suppressed_original_recommendation", Text),
    Column("suppressed_by_rule_gate", Boolean, nullable=False, server_default="false"),
    Column("finding_payload", JSONB),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "status IN ('pass', 'fail', 'na', 'blocked')",
        name="ck_qc_finding_status",
    ),
    CheckConstraint(
        "verifier_status IN ('confirmed', 'needs_review', 'suppressed')",
        name="ck_qc_finding_verifier_status",
    ),
    Index("idx_qc_finding_qc_run", "qc_run_id"),
    Index("idx_qc_finding_review_run", "review_run_id"),
    Index("idx_qc_finding_verifier_status", "verifier_status"),
    Index("idx_qc_finding_status", "status"),
    Index("idx_qc_finding_rule", "rule_code"),
    Index("idx_qc_finding_subject", "subject_type", "subject_ref"),
    Index("idx_qc_finding_chart_document", "chart_document_id"),
)

qc_evidence = Table(
    "qc_evidence",
    metadata,
    Column("qc_evidence_id", String, primary_key=True),
    Column("qc_finding_id", String, ForeignKey("qc_finding.qc_finding_id"), nullable=False),
    Column("source_file_id", String, ForeignKey("source_file.source_file_id")),
    Column("chart_document_id", String, ForeignKey("chart_document.chart_document_id")),
    Column("chart_section_id", String, ForeignKey("chart_section.chart_section_id")),
    Column("source_kind", String),
    Column("source_id", String),
    Column("source_chunk_id", String),
    Column("source_parse_run_id", String),  # D11
    Column("page_number", Integer),
    Column("quote_text", Text),
    Column("evidence_payload", JSONB),
    Column("created_at", String, nullable=False),
    Index("idx_qc_evidence_finding", "qc_finding_id"),
    Index("idx_qc_evidence_chart_document", "chart_document_id"),
    Index("idx_qc_evidence_source_ref", "source_kind", "source_id"),
)

qc_finding_targets = Table(
    "qc_finding_targets",
    metadata,
    Column("qc_finding_target_id", String, primary_key=True),
    Column("qc_finding_id", String, ForeignKey("qc_finding.qc_finding_id"), nullable=False),
    Column("chart_document_id", String, ForeignKey("chart_document.chart_document_id")),
    Column("chart_section_id", String, ForeignKey("chart_section.chart_section_id")),
    Column("source_file_id", String, ForeignKey("source_file.source_file_id")),
    Column("target_role", String, nullable=False, server_default="primary"),
    Column("target_payload", JSONB),
    Column("created_at", String, nullable=False),
    Index("idx_qc_finding_targets_finding", "qc_finding_id"),
    Index("idx_qc_finding_targets_chart_document", "chart_document_id"),
)

review_run_events = Table(
    "review_run_events",
    metadata,
    Column("event_id", String, primary_key=True),
    Column("run_id", String, ForeignKey("review_runs.run_id"), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("event_type", String, nullable=False),
    Column("status", String, nullable=False),
    Column("label", String),
    Column("detail", Text),
    Column("payload_json", Text),
    Column("created_at", String, nullable=False),
    Index("idx_review_run_events_run_seq", "run_id", "seq", unique=True),
)


case_document_sections = Table(
    "case_document_sections",
    metadata,
    Column("case_id", String, ForeignKey("review_cases.case_id"), primary_key=True),
    Column("section_schema_hash", String(64), primary_key=True),
    Column("case_version", Integer, nullable=False),
    Column("sections_json", Text, nullable=False),
    Column("scan_summary_json", Text),
    Column("source_run_id", String, ForeignKey("review_runs.run_id")),
    Column("section_status", String, nullable=False, server_default="pending"),
    Column("error_text", Text),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_case_doc_sections_status", "section_status"),
    Index("idx_case_doc_sections_source_run", "source_run_id"),
)


rule_collections = Table(
    "rule_collections",
    metadata,
    Column("collection_id", String, primary_key=True),
    Column("collection_name", String, nullable=False),
    Column("capability_type", String),
    Column("scope", String, nullable=False, server_default="case"),
    Column("description", Text),
    Column("status", String, nullable=False, server_default="draft"),
    Column("asset_doc_id", String, ForeignKey("kb_documents.doc_id")),
    Column("version", String),
    Column("content_hash", String),
    Column("signed_by", String),
    Column("signed_at", DateTime(timezone=True)),
    Column("stale", Boolean, nullable=False, server_default="false"),
    Column("clinical_dictionaries_json", Text),
    Column("draft_dictionaries_json", Text),
    Column("owner_user_id", String, nullable=False, server_default="system"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "status IN ('draft','in_review','signed','published','archived','deprecated')",
        name="ck_rule_collections_status",
    ),
    Index("idx_rule_collections_owner", "owner_user_id", "created_at"),
)

rule_assets = Table(
    "rule_assets",
    metadata,
    Column("rule_id", String, primary_key=True),
    Column("collection_id", String, ForeignKey("rule_collections.collection_id"), nullable=False),
    Column("rule_code", String),
    Column("rule_name", String, nullable=False),
    Column("capability_type", String),
    Column("scope", String, nullable=False),
    Column("severity", String, nullable=False),
    Column("rule_card_json", Text, nullable=False),
    Column("status", String, nullable=False, server_default="published"),
    Column("evidence_grade", String),
    Column("alert_level", String),
    Column("owner_user_id", String, nullable=False, server_default="system"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "status IN ('draft','pending','published','rejected','deprecated')",
        name="ck_rule_assets_status",
    ),
    Index("idx_rule_assets_collection", "collection_id", "status"),
    Index("idx_rule_assets_code", "collection_id", "rule_code"),
)

rule_asset_candidate_rows = Table(
    "rule_asset_candidate_rows",
    metadata,
    Column("candidate_row_id", String, primary_key=True),
    Column("collection_id", String, ForeignKey("rule_collections.collection_id"), nullable=False),
    Column("source_file_id", String, ForeignKey("files.file_id")),
    Column("source_sheet_name", String),
    Column("source_row_number", Integer),
    Column("raw_row_json", Text, nullable=False),
    Column("mapped_rule_json", Text, nullable=False),
    Column("review_status", String, nullable=False, server_default="pending"),
    Column("review_note", Text),
    Column("reviewer_user_id", String),
    Column("reviewed_at", DateTime(timezone=True)),
    Column("published_rule_id", String, ForeignKey("rule_assets.rule_id")),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_rule_candidate_collection", "collection_id", "review_status"),
)

rule_asset_sources = Table(
    "rule_asset_sources",
    metadata,
    Column("source_id", String, primary_key=True),
    Column("rule_id", String, ForeignKey("rule_assets.rule_id"), nullable=False),
    Column("source_file_id", String, ForeignKey("files.file_id")),
    Column("kb_doc_id", String, ForeignKey("kb_documents.doc_id")),
    Column("source_sheet_name", String),
    Column("source_row_number", Integer),
    Column("source_text", Text),
    Column("source_trace_json", Text, nullable=False),
    Column("created_at", String, nullable=False),
    Index("idx_rule_asset_sources_rule", "rule_id"),
)

knowledge_item_collections = Table(
    "knowledge_item_collections",
    metadata,
    Column("collection_id", String, primary_key=True),
    Column("collection_name", String, nullable=False),
    Column("domain", String, nullable=False, server_default="pharmacy"),
    Column("knowledge_scope", String, nullable=False, server_default="ppi_medication_review"),
    Column("source_batch_id", String),
    Column("source_summary_json", Text),
    Column("status", String, nullable=False, server_default="draft"),
    Column("version", String),
    Column("content_hash", String),
    Column("signed_by", String),
    Column("signed_at", DateTime(timezone=True)),
    Column("stale", Boolean, nullable=False, server_default="false"),
    Column("owner_user_id", String, nullable=False, server_default="system"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "status IN ('draft','in_review','signed','archived')",
        name="ck_knowledge_item_collections_status",
    ),
    Index("idx_knowledge_item_collections_scope", "domain", "knowledge_scope", "status"),
    Index("idx_knowledge_item_collections_owner", "owner_user_id", "created_at"),
)

distilled_documents = Table(
    "distilled_documents", metadata,
    Column("document_id", String, primary_key=True),
    Column("title", Text, nullable=False),
    Column("owner_user_id", String, nullable=False),
    Column("source_authority", String, nullable=False),
    Column("logical_source_key", String, nullable=False),
    # D2: the workbench document points *at* the canonical document; the parse
    # run no longer belongs to it.
    Column("source_document_id", String, ForeignKey("kb_documents.doc_id")),
    Column("status", String, nullable=False, server_default="active"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint("status IN ('active','archived')", name="ck_distilled_documents_status"),
    UniqueConstraint("owner_user_id", "source_authority", "logical_source_key", name="uq_distilled_document_identity"),
)

distilled_document_versions = Table(
    "distilled_document_versions", metadata,
    Column("version_id", String, primary_key=True),
    Column("document_id", String, ForeignKey("distilled_documents.document_id"), nullable=False),
    Column("version_number", Integer, nullable=False),
    Column("parent_version_id", String),
    Column("run_id", String, nullable=False),
    Column("collection_id", String, ForeignKey("knowledge_item_collections.collection_id"), nullable=False),
    Column("source_manifest_id", String, nullable=False),
    Column("source_file_sha256", String, nullable=False),
    Column("scope_hash", String),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id")),
    Column("coverage_hash", String),
    Column("table_asset_hash", String),
    Column("distillation_config_hash", String),
    Column("collection_content_hash", String),
    # Merge-only lineage. A version produced by 合并发布 records which saved target
    # results (and at which revision) it was built from; every other version
    # leaves both columns NULL.
    Column("merge_target_result_refs_json", Text),
    Column("merge_hash", String),
    Column("coverage_complete", Boolean, nullable=False, server_default="false"),
    Column("structure_blocker_count", Integer, nullable=False, server_default="0"),
    Column("unsupported_table_count", Integer, nullable=False, server_default="0"),
    Column("lifecycle_status", String, nullable=False, server_default="staged"),
    Column("blocked_reason", Text),
    Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("activated_at", String),
    Column("superseded_at", String),
    CheckConstraint("lifecycle_status IN ('staged','in_review','current','superseded','archived','blocked')", name="ck_distilled_document_version_status"),
    UniqueConstraint("document_id", "version_number", name="uq_distilled_document_version_number"),
    UniqueConstraint("document_id", "source_manifest_id", name="uq_distilled_document_manifest"),
    UniqueConstraint("collection_id", name="uq_distilled_document_collection"),
    UniqueConstraint("run_id", name="uq_distilled_document_run"),
    Index("idx_distilled_document_versions_document", "document_id", "lifecycle_status"),
    Index("idx_distilled_document_versions_parse_run", "parse_run_id"),
)

distilled_document_version_events = Table(
    "distilled_document_version_events", metadata,
    Column("event_id", String, primary_key=True),
    Column("document_id", String, ForeignKey("distilled_documents.document_id"), nullable=False),
    Column("from_version_id", String),
    Column("to_version_id", String),
    Column("action", String, nullable=False),
    Column("actor_user_id", String, nullable=False),
    Column("reason", Text),
    Column("before_state_hash", String),
    Column("after_state_hash", String),
    Column("operation_id", String),
    Column("created_at", String, nullable=False),
    CheckConstraint("action IN ('register','activate','supersede','rollback','archive','block','migrate')", name="ck_distilled_document_event_action"),
    Index("idx_distilled_document_events_document", "document_id", "created_at"),
    Index("idx_distilled_document_events_operation", "operation_id", unique=True),
)

# One mutable saved work result per targeted derivation run.
#
# Deliberately *not* a `distilled_document_versions` row: many of these may
# coexist for one document, each can be re-saved after further review, and none
# of them is the document's current 整理结果. Only 合并发布 produces that.
document_target_results = Table(
    "document_target_results", metadata,
    Column("target_result_id", String, primary_key=True),
    Column("document_id", String, ForeignKey("distilled_documents.document_id"), nullable=False),
    Column("target_run_id", String, nullable=False),
    Column("objective_text", Text, nullable=False),
    Column("objective_hash", String, nullable=False),
    # Source anchor: the only thing that may stale a saved target result.
    # Legacy targets keep source_run_id. Canonical targets are anchored by
    # source_document_id + parse_run_id + document_ir_hash and leave this NULL.
    Column("source_run_id", String, nullable=True),
    Column("source_document_id", String, nullable=True),
    Column("parse_run_id", String, nullable=False),
    Column("document_ir_hash", String, nullable=False),
    Column("coverage_state_hash", String),
    Column("table_asset_hash", String),
    # Review anchor.
    Column("scope_hash", String, nullable=False),
    Column("decisions_hash", String, nullable=False),
    Column("accepted_item_count", Integer, nullable=False, server_default="0"),
    Column("result_items_json", Text, nullable=False),
    Column("result_payload_hash", String, nullable=False),
    # Lifecycle and optimistic concurrency. `revision` exists for CAS and merge
    # input identity only; there is no target-result history UI.
    Column("status", String, nullable=False, server_default="saved"),
    Column("stale_reason", String),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("saved_by", String, nullable=False),
    Column("saved_at", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint("status IN ('saved','stale')", name="ck_document_target_results_status"),
    UniqueConstraint("target_run_id", name="uq_document_target_results_run"),
    Index("idx_document_target_results_document", "document_id", "status"),
)

# D2: the operational layer. One row per ingest *operation* (queue delivery,
# lease, stage receipts, replay), separate from the parse *version* below.
document_ingest_requests = Table(
    "document_ingest_requests", metadata,
    Column("request_id", String, primary_key=True),
    Column("source_document_id", String, ForeignKey("documents.document_id"), nullable=False),
    Column("source_file_id", String),
    Column("source_file_sha256", String),
    Column("operation_kind", String, nullable=False),
    Column("requested_identity_hash", String),
    # vNext identities are layer-specific.  requested_identity_hash remains a
    # read-only compatibility field for v2 requests.
    Column("requested_parse_fact_identity_hash", String),
    Column("requested_annotation_identity_hash", String),
    Column("requested_projection_identity_hash", String),
    # FK added by migration after document_parse_runs exists (avoids create-order deadlock).
    Column("target_parse_run_id", String),
    Column("target_structure_annotation_id", String),
    Column("target_projection_id", String),
    # Manual structure correction is immutable input; request status remains
    # the single lifecycle source of truth.
    Column("structure_repair_id", String),
    Column("expected_old_active_parse_run_id", String),
    Column("expected_old_active_retrieval_projection_id", String),
    Column("request_status", String, nullable=False, server_default="queued"),
    Column("last_completed_stage", String),
    Column("stage_receipts_json", Text),
    Column("queue_job_id", String),
    Column("lease_owner_token", String),
    Column("lease_epoch", Integer, nullable=False, server_default="0"),
    Column("lease_expires_at", DateTime(timezone=True)),
    Column("failure_stage", String),
    Column("failure_code", String),
    Column("failure_detail", Text),
    Column("created_by", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "operation_kind IN ('ensure','reparse','projection_repair','structure_repair','migration')",
        name="ck_document_ingest_requests_operation",
    ),
    CheckConstraint(
        "request_status IN ('queued','running','success','partial','failed')",
        name="ck_document_ingest_requests_status",
    ),
    CheckConstraint(
        "operation_kind <> 'projection_repair' OR target_parse_run_id IS NOT NULL",
        name="ck_document_ingest_requests_repair_target",
    ),
    CheckConstraint(
        "operation_kind <> 'structure_repair' OR structure_repair_id IS NOT NULL",
        name="ck_document_ingest_requests_structure_repair_target",
    ),
    CheckConstraint(
        "requested_projection_identity_hash IS NULL OR requested_annotation_identity_hash IS NOT NULL",
        name="ck_document_ingest_requests_projection_identity_parent",
    ),
    CheckConstraint(
        "requested_annotation_identity_hash IS NULL OR requested_parse_fact_identity_hash IS NOT NULL",
        name="ck_document_ingest_requests_annotation_identity_parent",
    ),
    Index("idx_document_ingest_requests_document", "source_document_id", "created_at"),
    Index("idx_document_ingest_requests_status", "request_status", "lease_expires_at"),
)

document_parse_runs = Table(
    "document_parse_runs", metadata,
    Column("parse_run_id", String, primary_key=True),
    # Legacy distillation ownership is nullable from here on: a canonical parse
    # run belongs to a neutral documents identity, not a distillation run.
    Column("distillation_run_id", String),
    Column("document_id", String, ForeignKey("distilled_documents.document_id")),
    Column("source_document_id", String, ForeignKey("documents.document_id", name="fk_document_parse_runs_source_document")),
    Column("origin_ingest_request_id", String),
    Column("parse_input_identity_hash", String),
    # Identity of parse facts only; legacy parse_input_identity_hash is not
    # rewritten because it included the v2 projection schema version.
    Column("parse_fact_identity_hash", String),
    Column("structure_repair_id", String),
    Column("base_parse_fact_identity_hash", String),
    Column("parse_policy_snapshot_json", Text),
    Column("graph_status", String, server_default="not_applicable"),
    Column("graph_error_code", String),
    Column("source_file_id", String, ForeignKey("files.file_id"), nullable=False),
    Column("source_file_sha256", String, nullable=False),
    Column("parse_strategy", String, nullable=False),
    # Filled in when the matching stage receipt completes; the application layer
    # enforces non-null at that point (D2 item 6).
    Column("parser_backend", String),
    Column("parse_plan_hash", String),
    Column("parse_status", String, nullable=False),
    Column("document_ir_hash", String),
    Column("raw_artifact_hash", String),
    Column("table_asset_hash", String),
    Column("coverage_state_hash", String),
    Column("ocr_quality_json", JSONB),
    Column("artifact_paths_json", Text),
    Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "parse_status IN ('queued','running','success','partial','failed')",
        name="ck_document_parse_runs_status",
    ),
    CheckConstraint(
        "graph_status IS NULL OR graph_status IN ('not_applicable','pending','verified','failed')",
        name="ck_document_parse_runs_graph_status",
    ),
    Index("idx_document_parse_runs_document", "document_id", "created_at"),
    Index("idx_document_parse_runs_source_file", "source_file_id", "created_at"),
    Index("idx_document_parse_runs_source_document", "source_document_id", "created_at"),
    Index("idx_document_parse_runs_identity", "parse_input_identity_hash"),
    Index("idx_document_parse_runs_fact_identity", "source_document_id", "parse_fact_identity_hash", "created_at"),
)

# Complete transcription is separate from KB projection/quality filtering.
document_parse_pages = Table(
    "document_parse_pages", metadata,
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id"), primary_key=True),
    Column("page_no", Integer, primary_key=True),
    Column("status", String, nullable=False, server_default="pending"),
    Column("recognition_method", String),
    Column("quality_grade", String),
    Column("quality_signals_json", Text, nullable=False, server_default="[]"),
    Column("quality_reasons_json", Text, nullable=False, server_default="[]"),
    Column("geometry_json", Text),
    Column("artifact_path", Text),
    Column("artifact_sha256", String),
    Column("raw_response_path", Text),
    Column("raw_response_hash", String),
    Column("raw_response_sha256", String),
    Column("failure_reason", Text),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("retry_count", Integer, nullable=False, server_default="0"),
    Column("updated_at", String, nullable=False),
    CheckConstraint("page_no > 0 AND attempts >= 0 AND retry_count >= 0", name="ck_parse_page_numbers"),
    CheckConstraint("status IN ('pending','running','retry_pending','success','low_confidence','suspected_blank','failed')", name="ck_parse_page_status"),
)

document_content_units = Table(
    "document_content_units", metadata,
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", name="fk_content_units_parse_run"), primary_key=True),
    Column("unit_id", String, primary_key=True),
    Column("page_no", Integer),
    CheckConstraint(_snapshot_location_check("source_json", unit=True), name="ck_document_content_units_location"),
    Column("order_index", Integer, nullable=False),
    Column("unit_type", String, nullable=False),
    Column("full_text", Text, nullable=False),
    Column("table_ref_json", Text),
    Column("coordinates_json", Text),
    Column("quality_json", Text, nullable=False),
    Column("usage_restrictions_json", Text, nullable=False),
    Column("source_json", Text, nullable=False),
    Column("content_json", Text, nullable=False),
    ForeignKeyConstraint(["parse_run_id", "page_no"], ["document_parse_pages.parse_run_id", "document_parse_pages.page_no"]),
    Index("idx_content_units_order", "parse_run_id", "order_index", "unit_id"),
    Index("idx_content_units_page", "parse_run_id", "page_no", "order_index"),
)

patient_record_parse_batches = Table(
    "patient_record_parse_batches", metadata,
    Column("batch_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id"), nullable=False),
    Column("pages_json", Text, nullable=False),
    Column("status", String, nullable=False, server_default="pending"),
    Column("lease_token", String),
    Column("lease_until", Float, nullable=False, server_default="0"),
    Column("available_at", Float, nullable=False, server_default="0"),
    Column("deliveries", Integer, nullable=False, server_default="0"),
    Column("updated_at", String, nullable=False),
    CheckConstraint("status IN ('pending','running','done')", name="ck_patient_parse_batch_status"),
    Index("idx_patient_parse_batch_dispatch", "status", "available_at"),
)


# Regenerable patient-only structure: checkpoints and immutable reading artifact.
# KB nodes remain chapter annotations with their existing eligibility contract.
patient_record_structures = Table(
    "patient_record_structures", metadata,
    Column("structure_id", String, primary_key=True),
    Column("version_id", String, ForeignKey("encounter_versions.version_id"), nullable=False),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id"), nullable=False),
    Column("input_hash", String, nullable=False),
    Column("status", String, nullable=False, server_default="pending"),
    Column("state_json", Text, nullable=False, server_default="{}"),
    Column("result_json", Text),
    Column("artifact_path", Text),
    Column("artifact_sha256", String),
    Column("lease_token", String),
    Column("lease_until", Float, nullable=False, server_default="0"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("error_code", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    UniqueConstraint("version_id", "parse_run_id", "input_hash", name="uq_patient_structure_input"),
    CheckConstraint("status IN ('pending','running','failed','complete','superseded')", name="ck_patient_structure_status"),
    Index("idx_patient_structure_dispatch", "status", "lease_until"),
)


# Legacy successful pointers default to complete; queued rows explicitly use pending.
patient_record_sourceqa_indexes = Table(
    "patient_record_sourceqa_indexes", metadata,
    Column("version_id", String, ForeignKey("encounter_versions.version_id"), primary_key=True),
    Column("projection_id", Text, nullable=False),
    Column("chunk_count", Integer, nullable=False),
    Column("collection_name", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("status", Text, nullable=False, server_default="complete"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("error_code", Text),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("lease_token", Text),
    Column("lease_until", Float, nullable=False, server_default="0"),
)


# M4 internal generations retain all facts and provenance after pointer changes.
encounter_fact_generations = Table(
    "encounter_fact_generations", metadata,
    Column("generation_id", String, primary_key=True),
    Column("version_id", String, ForeignKey("encounter_versions.version_id"), nullable=False),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id"), nullable=False),
    Column("structure_id", String, ForeignKey("patient_record_structures.structure_id"), nullable=False),
    Column("input_hash", String, nullable=False),
    Column("ruleset", String, nullable=False),
    Column("model_name", String, nullable=False),
    Column("status", String, nullable=False, server_default="pending"),
    Column("snapshot_json", Text, nullable=False),
    Column("state_json", Text, nullable=False, server_default="{}"),
    Column("coverage_json", Text),
    Column("failures_json", Text, nullable=False, server_default="[]"),
    Column("lease_token", String),
    Column("lease_until", Float, nullable=False, server_default="0"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("error_code", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    UniqueConstraint("version_id", "input_hash", name="uq_fact_generation_input"),
    UniqueConstraint("version_id", "generation_id", name="uq_fact_generation_scope"),
    CheckConstraint("status IN ('pending','running','failed','published','superseded')", name="ck_fact_generation_status"),
    Index("idx_fact_generation_dispatch", "status", "lease_until"),
)
encounter_fact_work_items = Table(
    "encounter_fact_work_items", metadata,
    Column("generation_id", String, ForeignKey("encounter_fact_generations.generation_id"), primary_key=True),
    Column("work_index", Integer, primary_key=True),
    Column("document_id", String),
    Column("input_hash", String, nullable=False),
    Column("input_json", Text, nullable=False),
    Column("status", String, nullable=False, server_default="pending"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("error_code", String),
    Column("result_json", Text),
    CheckConstraint("status IN ('pending','complete','failed')", name="ck_fact_work_status"),
)
encounter_facts = Table(
    "encounter_facts", metadata,
    Column("generation_id", String, ForeignKey("encounter_fact_generations.generation_id"), primary_key=True),
    Column("occurrence_id", String, primary_key=True),
    Column("fact_id", String, nullable=False),
    Column("dimension", String, nullable=False),
    Column("quality", String, nullable=False),
    Column("payload_json", Text, nullable=False),
    CheckConstraint("quality IN ('confirmed','needs_review')", name="ck_fact_quality"),
    Index("idx_fact_dimension", "generation_id", "dimension", "quality"),
)
encounter_fact_sources = Table(
    "encounter_fact_sources", metadata,
    Column("generation_id", String, primary_key=True),
    Column("occurrence_id", String, primary_key=True),
    Column("source_index", Integer, primary_key=True),
    Column("source_id", String, nullable=False, unique=True),
    Column("unit_id", String, nullable=False),
    Column("page_no", Integer),
    CheckConstraint(_snapshot_location_check("payload_json", unit=False), name="ck_encounter_fact_sources_location"),
    Column("row_no", Integer),
    Column("document_id", String),
    Column("payload_json", Text, nullable=False),
    ForeignKeyConstraint(["generation_id","occurrence_id"], ["encounter_facts.generation_id","encounter_facts.occurrence_id"]),
)
ForeignKeyConstraint([encounter_versions.c.version_id,encounter_versions.c.current_fact_generation_id],
    [encounter_fact_generations.c.version_id,encounter_fact_generations.c.generation_id],
    name="fk_version_fact_generation", use_alter=True)


# All revisions and authority events are append-only. Images are immutable server PNGs.
text_supplement_drafts = Table(
    "text_supplement_drafts",
    metadata,
    Column("draft_id", String, primary_key=True),
    Column("revision", Integer, primary_key=True),
    Column("doc_id", String, nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("payload_hash", String, nullable=False),
    Column("import_key", String),
    Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False),
    Index("idx_text_supplement_drafts_document", "doc_id", "draft_id", "revision"),
)
text_supplement_events = Table(
    "text_supplement_events",
    metadata,
    Column("event_id", String, primary_key=True),
    Column("event_kind", String, nullable=False),
    Column("subject_id", String, nullable=False),
    Column("doc_id", String),
    Column("payload_json", Text, nullable=False),
    Column("actor_user_id", String, nullable=False),
    Column("created_at", String, nullable=False),
    Index("idx_text_supplement_events_subject", "subject_id", "created_at"),
    Index("idx_text_supplement_events_document", "doc_id", "created_at"),
)
text_supplement_page_images = Table(
    "text_supplement_page_images",
    metadata,
    Column("render_id", String, primary_key=True),
    Column("doc_id", String, nullable=False),
    Column("file_sha256", String, nullable=False),
    Column("page_no", Integer, nullable=False),
    Column("metadata_json", Text, nullable=False),
    Column("png_base64", Text, nullable=False),
    Column("created_at", String, nullable=False),
)

document_structure_repairs = Table(
    "document_structure_repairs",
    metadata,
    Column("repair_id", String, primary_key=True),
    Column("source_document_id", String, ForeignKey("documents.document_id"), nullable=False),
    Column("source_file_id", String, ForeignKey("files.file_id"), nullable=False),
    Column("source_file_sha256", String, nullable=False),
    Column("base_parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id"), nullable=False),
    Column("base_document_ir_hash", String, nullable=False),
    Column("raw_artifact_hash", String, nullable=False),
    Column("source_item_id", String, nullable=False),
    Column("source_blocks_json", Text, nullable=False),
    Column("candidate_hash", String, nullable=False),
    Column("repair_kind", String, nullable=False),
    Column("repair_payload_json", Text, nullable=False),
    Column("source_span_receipts_json", Text, nullable=False),
    Column("repair_hash", String, nullable=False),
    Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False),
    CheckConstraint(
        "repair_kind IN ('table','figure_graph','text_supplement','page_text')",
        name="ck_document_structure_repairs_kind",
    ),
    UniqueConstraint(
        "source_document_id",
        "base_parse_run_id",
        "source_item_id",
        "repair_hash",
        name="uq_document_structure_repairs_idempotency",
    ),
    Index("idx_document_structure_repairs_document", "source_document_id", "created_at"),
)


document_structure_annotations = Table(
    "document_structure_annotations", metadata,
    Column("annotation_id", String, primary_key=True),
    Column("source_document_id", String, ForeignKey("documents.document_id"), nullable=False),
    Column(
        "parse_run_id",
        String,
        ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("document_ir_hash", String, nullable=False),
    Column("schema_version", String, nullable=False),
    Column("ruleset_version", String, nullable=False),
    Column("annotation_identity_hash", String, nullable=False),
    Column("annotation_hash", String),
    Column("status", String, nullable=False, server_default="staged"),
    Column("artifact_path", Text),
    Column("metrics_json", Text),
    Column("failure_code", String),
    Column("failure_detail", Text),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("verified_at", String),
    Column("failed_at", String),
    CheckConstraint(
        "status IN ('staged','verified','failed')",
        name="ck_document_structure_annotations_status",
    ),
    UniqueConstraint(
        "annotation_id", "source_document_id", "parse_run_id",
        name="uq_document_structure_annotations_scope",
    ),
    Index(
        "uq_document_structure_annotations_verified_identity",
        "parse_run_id", "annotation_identity_hash",
        unique=True,
        postgresql_where=text("status = 'verified'"),
    ),
    Index(
        "idx_document_structure_annotations_document",
        "source_document_id", "parse_run_id", "created_at",
    ),
)


document_structure_nodes = Table(
    "document_structure_nodes", metadata,
    Column("structure_node_id", String, primary_key=True),
    Column(
        "annotation_id",
        String,
        ForeignKey("document_structure_annotations.annotation_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("node_kind", String, nullable=False),
    Column("parent_node_id", String),
    Column("label", Text),
    Column("level", Integer),
    Column("path_json", JSONB, nullable=False, server_default="[]"),
    Column("source_kind", String, nullable=False),
    Column("source_provenance_json", Text, nullable=False, server_default="[]"),
    Column("eligibility", String, nullable=False),
    Column("heading_block_id", String),
    Column("start_page_number", Integer, nullable=False),
    Column("end_page_number", Integer, nullable=False),
    Column("start_page_order_index", Integer, nullable=False),
    Column("end_page_order_index", Integer, nullable=False),
    Column("start_source_unit_id", String, nullable=False),
    Column("end_source_unit_id", String, nullable=False),
    Column("created_at", String, nullable=False),
    CheckConstraint(
        "node_kind IN ('section','semantic_group','list_group')",
        name="ck_document_structure_nodes_kind",
    ),
    CheckConstraint(
        "eligibility IN ('parent_expandable','exhaustive_eligible','unresolved')",
        name="ck_document_structure_nodes_eligibility",
    ),
    CheckConstraint(
        "end_page_number > start_page_number OR "
        "(end_page_number = start_page_number AND end_page_order_index >= start_page_order_index)",
        name="ck_document_structure_nodes_range_v2",
    ),
    UniqueConstraint(
        "annotation_id", "structure_node_id",
        name="uq_document_structure_nodes_annotation_node",
    ),
    ForeignKeyConstraint(
        ["annotation_id", "parent_node_id"],
        ["document_structure_nodes.annotation_id", "document_structure_nodes.structure_node_id"],
        name="fk_document_structure_nodes_scoped_parent",
    ),
    Index("idx_document_structure_nodes_annotation", "annotation_id", "start_page_order_index"),
    Index("idx_document_structure_nodes_parent", "annotation_id", "parent_node_id"),
)


document_retrieval_projections = Table(
    "document_retrieval_projections", metadata,
    Column("projection_id", String, primary_key=True),
    Column("source_document_id", String, ForeignKey("kb_documents.doc_id"), nullable=False),
    Column(
        "parse_run_id",
        String,
        ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("structure_annotation_id", String, nullable=False),
    Column("schema_version", String, nullable=False),
    Column("projection_identity_hash", String, nullable=False),
    Column("projection_hash", String),
    Column("status", String, nullable=False, server_default="staged"),
    Column("write_token", String, nullable=False),
    Column("chunk_count", Integer, nullable=False, server_default="0"),
    Column("parent_count", Integer, nullable=False, server_default="0"),
    Column("stats_json", Text),
    Column("artifact_path", Text),
    Column("failure_code", String),
    Column("failure_detail", Text),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("verified_at", String),
    Column("activated_at", String),
    Column("superseded_at", String),
    Column("failed_at", String),
    CheckConstraint(
        "status IN ('staged','verified','active','superseded','failed')",
        name="ck_document_retrieval_projections_status",
    ),
    CheckConstraint(
        "chunk_count >= 0 AND parent_count >= 0",
        name="ck_document_retrieval_projections_counts",
    ),
    UniqueConstraint(
        "projection_id", "source_document_id", "parse_run_id",
        name="uq_document_retrieval_projections_scope",
    ),
    ForeignKeyConstraint(
        ["structure_annotation_id", "source_document_id", "parse_run_id"],
        [
            "document_structure_annotations.annotation_id",
            "document_structure_annotations.source_document_id",
            "document_structure_annotations.parse_run_id",
        ],
        name="fk_document_retrieval_projections_annotation_scope",
    ),
    Index(
        "idx_document_retrieval_projections_identity_status",
        "source_document_id", "parse_run_id", "projection_identity_hash", "status",
    ),
    Index(
        "uq_document_retrieval_projections_one_active",
        "source_document_id",
        unique=True,
        postgresql_where=text("status = 'active'"),
    ),
)

document_blocks = Table(
    "document_blocks", metadata,
    Column("document_block_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("block_id", String, nullable=False),
    Column("source_block_id", String),
    Column("page_no", Integer),
    Column("order_index", Integer, nullable=False),
    Column("block_kind", String, nullable=False),
    Column("role_hint", String),
    Column("locator", Text),
    Column("text_hash", String, nullable=False),
    Column("block_hash", String, nullable=False),
    Column("source_ref_json", Text),
    UniqueConstraint("parse_run_id", "block_id", name="uq_document_blocks_parse_block"),
    Index("idx_document_blocks_parse_page", "parse_run_id", "page_no", "order_index"),
)

document_tables = Table(
    "document_tables", metadata,
    Column("document_table_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("table_id", String, nullable=False),
    Column("page_no", Integer),
    Column("page_numbers_json", Text, nullable=False),
    Column("order_index", Integer, nullable=False),
    Column("bbox_json", Text),
    Column("caption_json", Text, nullable=False),
    Column("footnote_json", Text, nullable=False),
    Column("header_rows_json", Text, nullable=False, server_default="[]"),
    Column("structure_status", String, nullable=False),
    Column("row_count", Integer),
    Column("column_count", Integer),
    Column("matrix_status", String),
    Column("slot_map_hash", String),
    Column("parser_backend", String, nullable=False),
    Column("table_asset_hash", String, nullable=False),
    Column("raw_artifact_hash", String),
    Column("source_block_ids_json", Text, nullable=False),
    UniqueConstraint("parse_run_id", "table_id", name="uq_document_tables_parse_table"),
    Index("idx_document_tables_parse_page", "parse_run_id", "page_no", "order_index"),
)

document_table_cells = Table(
    "document_table_cells", metadata,
    Column("document_table_cell_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("table_id", String, nullable=False),
    Column("row_id", String, nullable=False),
    Column("cell_id", String, nullable=False),
    Column("page_no", Integer),
    Column("row_index", Integer, nullable=False),
    Column("column_index", Integer, nullable=False),
    Column("rowspan", Integer, nullable=False, server_default="1"),
    Column("colspan", Integer, nullable=False, server_default="1"),
    Column("is_header", Boolean, nullable=False, server_default="false"),
    Column("header_path_json", Text, nullable=False, server_default="[]"),
    Column("text_hash", String, nullable=False),
    Column("cell_value_state", String),
    Column("bbox_json", Text),
    Column("locator", Text),
    UniqueConstraint("parse_run_id", "cell_id", name="uq_document_table_cells_parse_cell"),
    Index("idx_document_table_cells_table_row", "parse_run_id", "table_id", "row_index", "column_index"),
)

document_figures = Table(
    "document_figures", metadata,
    Column("document_figure_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("figure_id", String, nullable=False),
    Column("page_no", Integer),
    Column("page_order_index", Integer),
    Column("bbox_json", Text),
    Column("bbox_space", String),
    Column("crop_transform_json", Text),
    Column("figure_kind", String, nullable=False),
    Column("asset_ref", Text),
    Column("asset_hash", String),
    Column("graph_extraction_status", String, nullable=False),
    Column("graph_review_status", String, nullable=False),
    Column("graph_hash", String),
    Column("qa_eligible", Boolean, nullable=False, server_default="false"),
    Column("source_block_id", String),
    Column("extractor_receipt_json", Text),
    UniqueConstraint("parse_run_id", "figure_id", name="uq_document_figures_parse_figure"),
    Index("idx_document_figures_parse_page", "parse_run_id", "page_no", "page_order_index"),
)

document_figure_nodes = Table(
    "document_figure_nodes", metadata,
    Column("document_figure_node_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("figure_id", String, nullable=False),
    Column("node_id", String, nullable=False),
    Column("node_kind", String, nullable=False),
    Column("text", Text),
    Column("text_hash", String),
    Column("bbox_json", Text),
    UniqueConstraint("parse_run_id", "node_id", name="uq_document_figure_nodes_parse_node"),
    Index("idx_document_figure_nodes_figure", "parse_run_id", "figure_id"),
)

document_figure_edges = Table(
    "document_figure_edges", metadata,
    Column("document_figure_edge_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("figure_id", String, nullable=False),
    Column("edge_id", String, nullable=False),
    Column("from_node_id", String, nullable=False),
    Column("to_node_id", String, nullable=False),
    Column("condition_label", Text),
    Column("label_hash", String),
    Column("source_bbox_json", Text),
    UniqueConstraint("parse_run_id", "edge_id", name="uq_document_figure_edges_parse_edge"),
    Index("idx_document_figure_edges_figure", "parse_run_id", "figure_id"),
)

document_figure_structure_reviews = Table(
    "document_figure_structure_reviews", metadata,
    Column("review_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("figure_id", String, nullable=False),
    Column("graph_hash", String, nullable=False),
    Column("decision", String, nullable=False),
    Column("reason", Text),
    Column("reviewer_user_id", String, nullable=False),
    Column("reviewed_at", String, nullable=False),
    UniqueConstraint("review_id", name="uq_document_figure_reviews_id"),
    Index("idx_document_figure_reviews_exact", "parse_run_id", "figure_id", "graph_hash", "reviewed_at"),
)

document_coverage_units = Table(
    "document_coverage_units", metadata,
    Column("coverage_unit_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id", ondelete="CASCADE"), nullable=False),
    Column("unit_type", String, nullable=False),
    Column("source_ref_json", Text, nullable=False),
    Column("coverage_status", String, nullable=False),
    Column("reason", Text),
    Column("reviewed_by", String),
    Column("reviewed_at", String),
    Column("candidate_item_ids_json", Text, nullable=False),
    Column("spot_check_decision_json", Text),
    Column("value_tier_override", String),
    Column("state_hash", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "coverage_status IN ('pending','extracted','no_eligible_knowledge','excluded_with_reason','needs_human_review','parse_failed')",
        name="ck_document_coverage_units_status",
    ),
    Index("idx_document_coverage_units_parse_status", "parse_run_id", "coverage_status", "unit_type"),
)

document_projection_assets = Table(
    "document_projection_assets", metadata,
    Column("projection_asset_id", String, primary_key=True),
    Column("parse_run_id", String, ForeignKey("document_parse_runs.parse_run_id"), nullable=False),
    Column("version_id", String, ForeignKey("distilled_document_versions.version_id")),
    Column("collection_id", String, ForeignKey("knowledge_item_collections.collection_id")),
    Column("table_id", String),
    Column("asset_kind", String, nullable=False),
    Column("asset_hash", String, nullable=False),
    Column("artifact_path", Text),
    Column("metadata_json", Text),
    Column("created_at", String, nullable=False),
    UniqueConstraint("parse_run_id", "asset_kind", "asset_hash", name="uq_document_projection_assets_parse_asset"),
    Index("idx_document_projection_assets_version", "version_id", "asset_kind"),
)

evidence_capsules = Table(
    "evidence_capsules",
    metadata,
    Column("capsule_id", String, primary_key=True),
    Column("collection_id", String, ForeignKey("knowledge_item_collections.collection_id"), nullable=False),
    Column("source_doc_id", String, nullable=False),
    Column("source_doc_type", String),
    Column("source_title", Text),
    Column("page_no", Integer),
    Column("section", Text),
    Column("source_chunk_id", String),
    Column("quote_text", Text, nullable=False),
    Column("quote_hash", String, nullable=False),
    Column("owner_type", String),
    Column("owner_id", String),
    Column("paragraph_id", String),
    Column("source_type", String),
    Column("retrieval_score", Float),
    Column("evidence_grade", String),
    Column("detected_topics_json", Text),
    Column("extraction_status", String, nullable=False, server_default="ok"),
    Column("review_status", String, nullable=False, server_default="pending"),
    Column("reviewer_user_id", String),
    Column("reviewed_at", DateTime(timezone=True)),
    Column("review_note", Text),
    Column("review_decision_json", Text),
    Column("quality_flags_json", Text),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "source_doc_type IS NULL OR source_doc_type IN ('review_consensus','drug_label','local_policy','guideline','study','other')",
        name="ck_evidence_capsules_source_doc_type",
    ),
    CheckConstraint(
        "extraction_status IN ('ok','needs_review','rejected')",
        name="ck_evidence_capsules_extraction_status",
    ),
    CheckConstraint(
        "review_status IN ('pending','approved','rejected','needs_revision')",
        name="ck_evidence_capsules_review_status",
    ),
    Index("idx_evidence_capsules_collection", "collection_id", "review_status"),
    Index("idx_evidence_capsules_source", "source_doc_id", "source_chunk_id"),
    Index("idx_evidence_capsules_owner", "owner_type", "owner_id"),
    Index("idx_evidence_capsules_source_type", "source_type"),
    Index("idx_evidence_capsules_reviewed_at", "review_status", "reviewed_at"),
)

knowledge_items = Table(
    "knowledge_items",
    metadata,
    Column("item_id", String, primary_key=True),
    Column("collection_id", String, ForeignKey("knowledge_item_collections.collection_id"), nullable=False),
    Column("source_doc_id", String),
    Column("source_authority", String),
    Column("source_manifest_id", String),
    Column("source_record_id", String),
    Column("stable_item_key", String),
    Column("identity_quality", String),
    Column("domain", String, nullable=False, server_default="pharmacy"),
    Column("knowledge_scope", String, nullable=False, server_default="ppi_medication_review"),
    Column("source_doc_type", String),
    Column("evidence_capsule_ids_json", Text),
    Column("item_type", String, nullable=False),
    Column("subject_json", Text),
    Column("claim_text", Text, nullable=False),
    Column("normalized_payload_json", Text),
    Column("applicability_json", Text),
    Column("condition_expression_json", Text),
    Column("required_facts_json", Text),
    Column("evidence_grade", String),
    Column("alert_level", String),
    Column("source_refs_json", Text),
    Column("source_refs_hash", String),
    Column("item_hash", String),
    Column("max_execution_class", String, nullable=False),
    Column("usage_tags_json", Text),
    Column("runtime_projection_json", Text),
    Column("capability_match_json", Text),
    Column("intended_consumers_json", Text),
    Column("review_status", String, nullable=False, server_default="pending"),
    Column("reviewer_user_id", String),
    Column("reviewed_at", DateTime(timezone=True)),
    Column("review_note", Text),
    Column("review_decision_json", Text),
    Column("quality_flags_json", Text),
    Column("normalization_status", String, nullable=False, server_default="partial"),
    Column("stale", Boolean, nullable=False, server_default="false"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "item_type IN ('ddi','dose','admin','conditional_indication','recommendation','evidence_summary','definition','policy_constraint','other')",
        name="ck_knowledge_items_item_type",
    ),
    CheckConstraint(
        "source_doc_type IS NULL OR source_doc_type IN ('review_consensus','drug_label','local_policy','guideline','study','other')",
        name="ck_knowledge_items_source_doc_type",
    ),
    CheckConstraint(
        "max_execution_class IN ('executable','support_only','conflict_pending','archival_only')",
        name="ck_knowledge_items_max_execution_class",
    ),
    CheckConstraint(
        "review_status IN ('pending','approved','rejected','needs_revision')",
        name="ck_knowledge_items_review_status",
    ),
    CheckConstraint(
        "normalization_status IN ('complete','partial','unresolved')",
        name="ck_knowledge_items_normalization_status",
    ),
    CheckConstraint(
        "identity_quality IS NULL OR identity_quality IN ('source_record_id','degraded_identity')",
        name="ck_knowledge_items_identity_quality",
    ),
    Index("idx_knowledge_items_collection", "collection_id", "review_status"),
    Index("idx_knowledge_items_routing", "max_execution_class", "item_type", "review_status"),
    Index("idx_knowledge_items_scope", "domain", "knowledge_scope", "item_type"),
    Index("idx_knowledge_items_stable_identity", "collection_id", "stable_item_key"),
    Index("idx_knowledge_items_source_record", "source_authority", "source_record_id"),
    Index("idx_knowledge_items_source_manifest", "source_manifest_id"),
    Index("idx_knowledge_items_reviewed_at", "review_status", "reviewed_at"),
)

findings = Table(
    "findings",
    metadata,
    Column("finding_id", String, primary_key=True),
    Column("run_id", String, ForeignKey("review_runs.run_id"), nullable=False),
    Column("finding_type", String, nullable=False),
    Column("risk_level", String),
    Column("trigger_conditions_json", Text),
    Column("reasoning_path", Text),
    Column("recommendation", Text),
    Column("confidence_score", Float),
    Column("blocked", Integer, nullable=False, server_default="0"),
    Column("case_skill_run_id", String, ForeignKey("qc_run.qc_run_id")),
    Column("capability_type", String),
    Column("source", String, server_default="llm"),
    Column("evidence_status", String, server_default="anchored"),
    Column("parent_finding_id", String, ForeignKey("findings.finding_id", ondelete="SET NULL")),
    Column("severity", String),
    Column("title", Text),
    Column("payload_json", Text),
    Column("created_at", String, nullable=False),
    Index("idx_findings_run_id", "run_id"),
    Index("idx_findings_case_skill_run", "case_skill_run_id"),
    Index("idx_findings_capability", "capability_type"),
    Index("idx_findings_evidence_status", "evidence_status"),
)

evidence_links = Table(
    "evidence_links",
    metadata,
    Column("evidence_id", String, primary_key=True),
    Column("finding_id", String, ForeignKey("findings.finding_id")),
    Column("doc_title", String),
    Column("doc_version", String),
    Column("page_no", Integer),
    Column("paragraph_id", String),
    Column("quote_text", Text),
    Column("source_scope", String),
    Column("source_kind", String),
    Column("source_subkind", String),
    Column("source_id", String),
    Column("source_chunk_id", String),
    # D11: KB evidence is pinned to the exact parse version it was read from, so
    # a later reparse cannot silently move a finding onto different text.
    Column("source_parse_run_id", String),
    Column("provenance_json", Text),
    Column("chart_document_id", String, ForeignKey("chart_document.chart_document_id")),
    Column("chart_section_id", String, ForeignKey("chart_section.chart_section_id")),
    Column("kb_chunk_id", String),
    Column("anchor_owner_kind", String),
    Column("anchor_owner_id", String),
    Column("retrieval_score", Float),
    Column("is_cross_domain", Boolean, server_default="false"),
    Column("created_at", String, nullable=False),
    Index("idx_evidence_links_finding_id", "finding_id"),
    Index("idx_evidence_links_anchor_owner", "anchor_owner_kind", "anchor_owner_id"),
    Index("idx_evidence_links_chart_section", "chart_section_id"),
    Index(
        "idx_evidence_links_source_ref",
        "source_kind",
        "source_id",
        postgresql_where=text("source_id IS NOT NULL"),
    ),
)

audit_runs = Table(
    "audit_runs",
    metadata,
    Column("audit_id", String, primary_key=True),
    Column("run_id", String, ForeignKey("review_runs.run_id"), nullable=False),
    Column("skill_version_bundle_json", Text, nullable=False),
    Column("kb_snapshot_id", String, nullable=False),
    Column("model_name", String, nullable=False),
    Column("model_version", String),
    Column("prompt_hash", String),
    Column("retrieval_trace_json", Text),
    Column("final_report_hash", String),
    Column("insufficient_judgement_count", Integer, nullable=False, server_default="0"),
    Column("evidence_status_breakdown_json", Text),
    Column("evidence_link_rate", Float),
    Column("error_type", String),
    Column("config_version", BigInteger),
    Column("created_at", String, nullable=False),
    Index("idx_audit_runs_run_id", "run_id"),
)

llm_provider = Table(
    "llm_provider",
    metadata,
    Column("provider_id", String, primary_key=True),
    Column("provider_name", String, nullable=False, unique=True),
    Column("display_name", String, nullable=False),
    Column("provider_type", String, nullable=False, server_default="openai_compatible"),
    Column("api_base", Text, nullable=False),
    Column("api_key_cipher", Text, nullable=False),
    Column("api_key_kid", String, nullable=False),
    Column("status", String, nullable=False, server_default="enabled"),
    Column("is_bootstrap", Boolean, nullable=False, server_default="false"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("provider_type IN ('openai_compatible')", name="ck_llm_provider_type"),
    CheckConstraint("status IN ('enabled','disabled','archived')", name="ck_llm_provider_status"),
    Index("idx_llm_provider_status", "status"),
)

web_search_provider_config = Table(
    "web_search_provider_config",
    metadata,
    Column("provider_id", String, primary_key=True),
    Column("provider_name", String, nullable=False, unique=True),
    Column("display_name", String, nullable=False),
    Column("api_base", Text, nullable=False),
    Column("api_key_cipher", Text),
    Column("api_key_kid", String),
    Column("status", String, nullable=False, server_default="disabled"),
    Column("settings_json", JSONB, nullable=False, server_default=text("'{\"max_results_default\": 5}'::jsonb")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_by", String),
    CheckConstraint("provider_name IN ('tavily')", name="ck_web_search_provider_name"),
    CheckConstraint("status IN ('enabled','disabled','archived')", name="ck_web_search_provider_status"),
    CheckConstraint("jsonb_typeof(settings_json) = 'object'", name="ck_web_search_provider_settings_object"),
    Index("idx_web_search_provider_status", "status"),
)

llm_model_registry = Table(
    "llm_model_registry",
    metadata,
    Column("model_id", String, primary_key=True),
    Column("provider_id", String, ForeignKey("llm_provider.provider_id", ondelete="RESTRICT"), nullable=False),
    Column("model_alias", String, nullable=False, unique=True),
    Column("model_capacity", JSONB),
    Column("model_name", String, nullable=False),
    Column("display_name", String, nullable=False),
    Column("capabilities", JSONB, nullable=False, server_default=text("'[\"chat\", \"reasoning\"]'::jsonb")),
    Column("status", String, nullable=False, server_default="enabled"),
    Column("is_default_chat", Boolean, nullable=False, server_default="false"),
    Column("is_bootstrap", Boolean, nullable=False, server_default="false"),
    Column("sort_order", Integer, nullable=False, server_default="0"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("status IN ('enabled','disabled','archived')", name="ck_llm_model_status"),
    CheckConstraint("jsonb_typeof(capabilities) = 'array'", name="ck_llm_model_capabilities_array"),
    UniqueConstraint("provider_id", "model_name", name="uq_llm_model_provider_name"),
    Index("idx_llm_model_provider", "provider_id"),
    Index("idx_llm_model_status", "status"),
)

llm_task_routing = Table(
    "llm_task_routing",
    metadata,
    Column("task_name", String, primary_key=True),
    Column("capability", String, nullable=False, server_default="chat"),
    Column("model_id", String, ForeignKey("llm_model_registry.model_id", ondelete="RESTRICT"), nullable=False),
    Column("description", Text),
    Column("is_bootstrap", Boolean, nullable=False, server_default="false"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("capability IN ('chat','reasoning','vision')", name="ck_llm_task_routing_capability"),
    Index("idx_llm_task_routing_model", "model_id"),
)

llm_config_version = Table(
    "llm_config_version",
    metadata,
    Column("singleton", Boolean, primary_key=True, nullable=False, server_default="true"),
    Column("version", BigInteger, nullable=False, server_default="1"),
    Column("audit_readonly", Boolean, nullable=False, server_default="false"),
    Column("registry_forced_disabled", Boolean, nullable=False, server_default="false"),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("singleton = true", name="ck_llm_config_version_singleton"),
)

llm_capability_health = Table(
    "llm_capability_health",
    metadata,
    Column("health_id", String, primary_key=True),
    Column("provider_id", String, nullable=False),
    Column("model_id", String, nullable=False),
    Column("config_version", BigInteger, nullable=False),
    Column("gate_phase", String, nullable=False, server_default="manual"),
    Column("passed", Boolean, nullable=False),
    Column("case_results", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("budget_unit_count", Integer, nullable=False, server_default="0"),
    Column("mfe_result", JSONB),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("gate_phase IN ('manual','daily','preflight','postflight','mfe')", name="ck_llm_capability_health_gate_phase"),
    Index("idx_llm_capability_health_provider_created", "provider_id", "created_at"),
    Index("idx_llm_capability_health_gate", "gate_phase", "passed", "created_at"),
)

llm_config_snapshot = Table(
    "llm_config_snapshot",
    metadata,
    Column("config_version", BigInteger, primary_key=True),
    Column("snapshot_json", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
)

llm_call_audit = Table(
    "llm_call_audit",
    metadata,
    Column("audit_call_id", String, primary_key=True),
    Column("logical_call_id", String, nullable=False),
    Column("retry_index", Integer, nullable=False, server_default="0"),
    Column("source_kind", String, nullable=False),
    Column("source_id", String, nullable=False),
    Column("user_id", String),
    Column("run_id", String),
    Column("qc_run_id", String),
    Column("task_name", String, nullable=False),
    Column("capability", String, nullable=False),
    Column("provider_id", String, nullable=False),
    Column("provider_name", String, nullable=False),
    Column("api_base_fingerprint", String, nullable=False),
    Column("api_base_raw", Text),
    Column("model_id", String, nullable=False),
    Column("model_alias", String, nullable=False),
    Column("model_name", String, nullable=False),
    Column("config_version", BigInteger, nullable=False),
    Column("task_routing_version", BigInteger),
    Column("request_hash", String),
    Column("generation_params_json", JSONB),
    Column("llm_seed_support", String),
    Column("status_code", Integer),
    Column("elapsed_ms", Integer),
    Column("prompt_tokens", Integer),
    Column("cached_prompt_tokens", Integer),
    Column("completion_tokens", Integer),
    Column("error_kind", String),
    Column("error_text", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint(
        "source_kind IN ('review_run','qc_run','chat_session','general_run','admin_test','sandbox','unknown','document_distillation','agent_runtime_run','patient_record','patient_record_identity','patient_record_pages')",
        name="ck_llm_call_audit_source_kind",
    ),
    CheckConstraint("capability IN ('chat','reasoning','vision')", name="ck_llm_call_audit_capability"),
    CheckConstraint("retry_index >= 0", name="ck_llm_call_audit_retry_index"),
    Index("idx_llm_call_audit_source", "source_kind", "source_id", "created_at"),
    Index("idx_llm_call_audit_run", "run_id", "created_at"),
    Index("idx_llm_call_audit_task_created", "task_name", "created_at"),
    Index("idx_llm_call_audit_config_version", "config_version"),
    Index("idx_llm_call_audit_logical", "logical_call_id", "retry_index"),
)

agent_session_bindings = Table(
    "agent_session_bindings",
    metadata,
    Column("session_id", String, primary_key=True),
    Column("request_id", String, nullable=False, unique=True),
    Column("subject_user_id", String, nullable=False),
    Column("department_id", String, nullable=False),
    Column("resource_kind", String, nullable=False),
    Column("resource_id", String, nullable=False),
    Column("runtime_profile", String, nullable=False),
    Column("state", String, nullable=False, server_default="provisioning"),
    Column("provisioning_owner_id", String),
    Column("provisioning_lease_expires_at", DateTime(timezone=True)),
    Column("absence_observed_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("activated_at", DateTime(timezone=True)),
    Column("failed_at", DateTime(timezone=True)),
    Column("revoked_at", DateTime(timezone=True)),
    CheckConstraint("resource_kind IN ('authoring_draft','effect_probe','chat_session')", name="ck_agent_session_binding_resource_kind"),
    CheckConstraint("runtime_profile IN ('authoring_revision_v1','effect_probe_v1','default_agent_v1')", name="ck_agent_session_binding_profile"),
    CheckConstraint("state IN ('provisioning','active','failed','revoked')", name="ck_agent_session_binding_state"),
    Index("idx_agent_session_bindings_state_lease", "state", "provisioning_lease_expires_at"),
    Index("idx_agent_session_bindings_subject", "subject_user_id", "department_id", "resource_kind", "resource_id"),
)

capability_grants = Table(
    "capability_grants",
    metadata,
    Column("grant_id", String, primary_key=True),
    Column("parent_grant_id", String, ForeignKey("capability_grants.grant_id"), unique=True),
    Column("resume_request_id", String, unique=True),
    Column("token_nonce", String, nullable=False),
    Column("scope_hash", String, nullable=False),
    Column("grant_token_hash", String, nullable=False, unique=True),
    Column("derivation_key_fingerprint", String, nullable=False),
    Column("subject_user_id", String, nullable=False),
    Column("department_id", String, nullable=False),
    Column("allowed_tools", JSONB, nullable=False),
    Column("resource_scope", JSONB, nullable=False),
    Column("max_effect", String, nullable=False),
    Column("issued_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True)),
    Column("superseded_at", DateTime(timezone=True)),
    CheckConstraint("max_effect IN ('read','draft_write','artifact_write','external_write')", name="ck_capability_grant_max_effect"),
    Index("idx_capability_grants_subject_expiry", "subject_user_id", "department_id", "expires_at"),
    Index("idx_capability_grants_parent", "parent_grant_id"),
)

agent_run_bindings = Table(
    "agent_run_bindings",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("session_id", String, ForeignKey("agent_session_bindings.session_id"), nullable=False),
    Column("request_id", String, nullable=False, unique=True),
    Column("prepare_request_hash", String, nullable=False),
    Column("initial_grant_id", String, ForeignKey("capability_grants.grant_id"), nullable=False),
    Column("operation_id", String),
    Column("attempt_id", String),
    Column("state", String, nullable=False, server_default="provisioning"),
    Column("provisioning_owner_id", String),
    Column("provisioning_lease_expires_at", DateTime(timezone=True)),
    Column("absence_observed_at", DateTime(timezone=True)),
    Column("prepare_attempt_count", Integer, nullable=False, server_default="0"),
    Column("last_prepare_attempt_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("activated_at", DateTime(timezone=True)),
    Column("start_owner_id", String),
    Column("start_lease_expires_at", DateTime(timezone=True)),
    Column("started_at", DateTime(timezone=True)),
    Column("terminal_confirmed_at", DateTime(timezone=True)),
    Column("failed_at", DateTime(timezone=True)),
    CheckConstraint("state IN ('provisioning','active','failed')", name="ck_agent_run_binding_state"),
    CheckConstraint("prepare_attempt_count >= 0 AND prepare_attempt_count <= 3", name="ck_agent_run_prepare_attempt_count"),
    Index("idx_agent_run_bindings_session", "session_id", "created_at"),
    Index("idx_agent_run_bindings_reconcile", "state", "provisioning_lease_expires_at", "start_lease_expires_at"),
)

agent_run_prepare_envelopes = Table(
    "agent_run_prepare_envelopes",
    metadata,
    Column(
        "run_id",
        String,
        ForeignKey("agent_run_bindings.run_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("request_id", String, nullable=False, unique=True),
    Column("prepare_request_hash", String, nullable=False),
    Column("prepare_body_cipher", Text, nullable=False),
    Column("derivation_key_fingerprint", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("length(prepare_request_hash) = 64", name="ck_agent_run_prepare_envelope_hash"),
    Index("idx_agent_run_prepare_envelopes_request", "request_id"),
)

agent_host_runs = Table(
    "agent_host_runs",
    metadata,
    Column(
        "runtime_run_id",
        String,
        ForeignKey("agent_run_bindings.run_id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Column("runtime_session_id", String, nullable=False),
    Column("attempt_id", String, nullable=False),
    Column("state", String, nullable=False, server_default="active"),
    Column("state_version", BigInteger, nullable=False, server_default="0"),
    Column("current_round", BigInteger, nullable=False, server_default="0"),
    Column("capability_state_json", JSONB, nullable=False),
    Column("capability_state_hash", String, nullable=False),
    Column("orchestration_state_json", JSONB, nullable=False),
    Column("orchestration_state_hash", String, nullable=False),
    Column("runtime_counters_json", JSONB, nullable=False),
    Column("runtime_counters_hash", String, nullable=False),
    Column("frozen_target_json", JSONB, nullable=False),
    Column("frozen_target_hash", String, nullable=False),
    Column("sandbox_workspace_ref", String),
    Column("sandbox_generation", BigInteger, nullable=False, server_default="0"),
    Column("last_heartbeat_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("terminal_at", DateTime(timezone=True)),
    CheckConstraint(
        "state IN ('active','finalizing','terminal','lifecycle_blocked')",
        name="ck_agent_host_run_state",
    ),
    CheckConstraint("state_version >= 0 AND current_round >= 0", name="ck_agent_host_run_versions"),
    CheckConstraint("sandbox_generation >= 0", name="ck_agent_host_run_sandbox_generation"),
    CheckConstraint("length(capability_state_hash) = 64", name="ck_agent_host_run_capability_hash"),
    CheckConstraint("length(orchestration_state_hash) = 64", name="ck_agent_host_run_orchestration_hash"),
    CheckConstraint("length(runtime_counters_hash) = 64", name="ck_agent_host_run_counters_hash"),
    CheckConstraint("length(frozen_target_hash) = 64", name="ck_agent_host_run_target_hash"),
    CheckConstraint(
        "current_round = ((capability_state_json ->> 'current_round')::BIGINT)",
        name="ck_agent_host_run_current_round",
    ),
    CheckConstraint("state <> 'terminal' OR terminal_at IS NOT NULL", name="ck_agent_host_run_terminal_at"),
    Index("idx_agent_host_runs_state_heartbeat", "state", "last_heartbeat_at"),
)

agent_host_rounds = Table(
    "agent_host_rounds",
    metadata,
    Column(
        "runtime_run_id",
        String,
        ForeignKey("agent_host_runs.runtime_run_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("attempt_id", String, primary_key=True),
    Column("round", BigInteger, primary_key=True),
    Column("request_hash", String, nullable=False),
    Column("response_json", JSONB, nullable=False),
    Column("state_version", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("round > 0 AND state_version > 0", name="ck_agent_host_round_positive"),
    CheckConstraint("length(request_hash) = 64", name="ck_agent_host_round_request_hash"),
)

agent_model_route_bindings = Table(
    "agent_model_route_bindings",
    metadata,
    Column("route_binding_id", String, primary_key=True),
    Column("session_id", String, ForeignKey("agent_session_bindings.session_id"), nullable=False),
    Column("task_name", String, nullable=False),
    Column("binding_epoch", Integer, nullable=False),
    Column("state", String, nullable=False, server_default="active"),
    Column("provider_id", String, nullable=False),
    Column("model_id", String, nullable=False),
    Column("model_name", String, nullable=False),
    Column("api_base_fingerprint", String, nullable=False),
    Column("technical_config_fingerprint", String, nullable=False),
    Column("route_fingerprint", String, nullable=False),
    Column("qualification_config_version", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("superseded_at", DateTime(timezone=True)),
    CheckConstraint("binding_epoch > 0", name="ck_agent_model_route_binding_epoch"),
    CheckConstraint("state IN ('active','superseded')", name="ck_agent_model_route_binding_state"),
    UniqueConstraint("session_id", "task_name", "binding_epoch", name="uq_agent_model_route_binding_epoch"),
    Index(
        "uq_agent_model_route_binding_active",
        "session_id",
        "task_name",
        unique=True,
        postgresql_where=text("state = 'active'"),
    ),
)

domain_tool_invocations = Table(
    "domain_tool_invocations",
    metadata,
    Column("invocation_id", UUID(as_uuid=False), primary_key=True),
    Column("run_id", String, ForeignKey("agent_run_bindings.run_id"), nullable=False),
    Column("attempt_id", String, nullable=False),
    Column("tool_batch_id", String, nullable=False),
    Column("tool_batch_size", Integer, nullable=False),
    Column("tool_batch_index", Integer, nullable=False),
    Column("tool_name", String, nullable=False),
    Column("args_json", JSONB, nullable=False),
    Column("args_hash", String, nullable=False),
    Column("grant_id", String, ForeignKey("capability_grants.grant_id"), nullable=False),
    Column("deadline_at", DateTime(timezone=True), nullable=False),
    Column("cancellation_id", String, nullable=False),
    Column("replay_policy", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("tool_batch_size >= 1 AND tool_batch_size <= 128", name="ck_domain_tool_invocation_batch_size"),
    CheckConstraint(
        "tool_batch_index >= 0 AND tool_batch_index < tool_batch_size",
        name="ck_domain_tool_invocation_batch_index",
    ),
    CheckConstraint("replay_policy IN ('safe','never')", name="ck_domain_tool_invocation_replay"),
    CheckConstraint("length(args_hash) = 64", name="ck_domain_tool_invocation_args_hash"),
    Index("idx_domain_tool_invocations_run", "run_id", "created_at"),
    Index("idx_domain_tool_invocations_batch", "run_id", "tool_batch_id", "tool_batch_index"),
)

domain_tool_jobs = Table(
    "domain_tool_jobs",
    metadata,
    Column(
        "invocation_id",
        UUID(as_uuid=False),
        ForeignKey("domain_tool_invocations.invocation_id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Column("state", String, nullable=False, server_default="accepted"),
    Column("worker_job_id", String),
    Column("lease_owner_id", String),
    Column("lease_expires_at", DateTime(timezone=True)),
    Column("cancel_requested_at", DateTime(timezone=True)),
    Column("started_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("terminal_at", DateTime(timezone=True)),
    Column("error_code", String),
    CheckConstraint(
        "state IN ('accepted','running','terminal','suspended_manual')",
        name="ck_domain_tool_job_state",
    ),
    CheckConstraint(
        "state NOT IN ('terminal','suspended_manual') OR terminal_at IS NOT NULL",
        name="ck_domain_tool_job_terminal_at",
    ),
    Index("idx_domain_tool_jobs_reconcile", "state", "lease_expires_at", "updated_at"),
)

agent_host_evidence_tokens = Table(
    "agent_host_evidence_tokens",
    metadata,
    Column("token_id", String, primary_key=True),
    Column(
        "runtime_run_id",
        String,
        ForeignKey("agent_host_runs.runtime_run_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "source_invocation_id",
        UUID(as_uuid=False),
        ForeignKey("domain_tool_invocations.invocation_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("sequence", BigInteger, nullable=False),
    Column("canonical_payload_json", JSONB, nullable=False),
    Column("canonical_payload_hash", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("sequence > 0", name="ck_agent_host_evidence_sequence"),
    CheckConstraint("length(canonical_payload_hash) = 64", name="ck_agent_host_evidence_hash"),
    UniqueConstraint("runtime_run_id", "sequence", name="uq_agent_host_evidence_run_sequence"),
    Index("idx_agent_host_evidence_invocation", "source_invocation_id"),
)

domain_tool_receipts = Table(
    "domain_tool_receipts",
    metadata,
    Column("receipt_id", String, primary_key=True),
    Column(
        "invocation_id",
        UUID(as_uuid=False),
        ForeignKey("domain_tool_invocations.invocation_id"),
        nullable=False,
        unique=True,
    ),
    Column("tool_name", String, nullable=False),
    Column("args_hash", String, nullable=False),
    Column("status", String, nullable=False),
    Column("replay_policy", String, nullable=False),
    Column("effect_committed", Boolean, nullable=False),
    Column("termination_eligible", Boolean, nullable=False),
    Column("result_json", JSONB, nullable=False),
    Column("error_code", String),
    Column("error_message_safe", Text),
    Column("business_refs", JSONB, nullable=False),
    Column("evidence_refs", JSONB, nullable=False),
    Column("artifact_refs", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint(
        "status IN ('succeeded','failed','rejected','cancelled')",
        name="ck_domain_tool_receipt_status",
    ),
    CheckConstraint("replay_policy IN ('safe','never')", name="ck_domain_tool_receipt_replay"),
    CheckConstraint(
        "NOT termination_eligible OR (status = 'succeeded' AND effect_committed)",
        name="ck_domain_tool_receipt_termination",
    ),
    Index("idx_domain_tool_receipts_created", "created_at"),
)

domain_outbox = Table(
    "domain_outbox",
    metadata,
    Column("outbox_id", String, primary_key=True),
    Column(
        "invocation_id",
        UUID(as_uuid=False),
        ForeignKey("domain_tool_invocations.invocation_id"),
        nullable=False,
        unique=True,
    ),
    Column("event_type", String, nullable=False),
    Column("aggregate_kind", String, nullable=False),
    Column("aggregate_id", String, nullable=False),
    Column("payload_json", JSONB, nullable=False),
    Column("state", String, nullable=False, server_default="pending"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("published_at", DateTime(timezone=True)),
    CheckConstraint("state IN ('pending','published')", name="ck_domain_outbox_state"),
    Index("idx_domain_outbox_pending", "state", "created_at"),
)

agent_effect_probes = Table(
    "agent_effect_probes",
    metadata,
    Column("probe_id", UUID(as_uuid=False), primary_key=True),
    Column("owner_user_id", String, nullable=False),
    Column("owner_department_id", String),
    Column("effect_count", Integer, nullable=False, server_default="0"),
    Column(
        "source_invocation_id",
        UUID(as_uuid=False),
        ForeignKey("domain_tool_invocations.invocation_id"),
        unique=True,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("effect_count IN (0,1)", name="ck_agent_effect_probe_count"),
    Index("idx_agent_effect_probes_owner", "owner_user_id", "owner_department_id"),
)

# A material the author ran a skill on, with the verdict the author holds right, kept to rerun later.
authoring_examples = Table(
    "authoring_examples",
    metadata,
    Column("example_id", UUID(as_uuid=False), primary_key=True),
    Column("skill_id", String, nullable=False),
    Column("owner_user_id", String, nullable=False),
    Column("label", String, nullable=False),
    # The trial input, replayed as is: a record reference, a file or a text.
    Column("input_json", JSONB, nullable=False),
    # The author's own verdict: the conclusion and a note.
    Column("expected_json", JSONB, nullable=False),
    Column("source_run_id", String),
    Column("archived_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Index("idx_authoring_examples_skill", "skill_id", "owner_user_id"),
)

authoring_form_drafts = Table(
    "authoring_form_drafts",
    metadata,
    Column("form_draft_id", UUID(as_uuid=False), primary_key=True),
    Column("owner_user_id", String, nullable=False),
    Column("create_request_id", UUID(as_uuid=False), nullable=False),
    Column("schema_version", String, nullable=False, server_default="authoring_form_v1"),
    Column("revision", Integer, nullable=False, server_default="0"),
    Column("form_json", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("generation_json", JSONB),
    # What the creation assistant said and what the author chose; beside the form, never part of it.
    Column("assist_json", JSONB),
    Column("state", String, nullable=False, server_default="editing"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("revision >= 0", name="ck_authoring_form_revision"),
    CheckConstraint("state IN ('editing','generated','applied','published','archived')", name="ck_authoring_form_state"),
    UniqueConstraint("owner_user_id", "create_request_id", name="uq_authoring_form_owner_request"),
    Index("idx_authoring_form_owner_state_updated", "owner_user_id", "state", "updated_at"),
)


authoring_drafts = Table(
    "authoring_drafts",
    metadata,
    Column("draft_id", UUID(as_uuid=False), primary_key=True),
    Column("create_request_id", UUID(as_uuid=False), nullable=False),
    Column("object_type", String, nullable=False),
    Column("owner_user_id", String, nullable=False),
    Column("owner_department_id", String, nullable=False),
    Column("state", String, nullable=False, server_default="active"),
    Column("current_revision", Integer, nullable=False, server_default="0"),
    Column("applied_at", DateTime(timezone=True)),
    Column("published_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("object_type = 'skill'", name="ck_authoring_draft_object_type"),
    CheckConstraint("state IN ('active','archived')", name="ck_authoring_draft_state"),
    CheckConstraint("current_revision >= 0", name="ck_authoring_draft_current_revision"),
    UniqueConstraint("owner_user_id", "create_request_id", name="uq_authoring_draft_owner_request"),
    Index("idx_authoring_drafts_owner", "owner_user_id", "owner_department_id", "state"),
)

authoring_draft_revisions = Table(
    "authoring_draft_revisions",
    metadata,
    Column(
        "draft_id",
        UUID(as_uuid=False),
        ForeignKey("authoring_drafts.draft_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("revision", Integer, primary_key=True),
    Column("snapshot_json", JSONB, nullable=False),
    Column("content_hash", String, nullable=False),
    Column("editable_projection_hash", String, nullable=False),
    Column("validation_status", String, nullable=False),
    Column("validation_refs", JSONB, nullable=False),
    Column("source_kind", String, nullable=False),
    Column(
        "source_invocation_id",
        UUID(as_uuid=False),
        ForeignKey("domain_tool_invocations.invocation_id"),
    ),
    Column("created_by_user_id", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("revision >= 0", name="ck_authoring_draft_revision_nonnegative"),
    CheckConstraint("length(content_hash) = 64", name="ck_authoring_draft_revision_content_hash"),
    CheckConstraint(
        "length(editable_projection_hash) = 64",
        name="ck_authoring_draft_revision_projection_hash",
    ),
    CheckConstraint("validation_status = 'qualified'", name="ck_authoring_draft_revision_validation"),
    CheckConstraint("source_kind IN ('initial','agent_tool')", name="ck_authoring_draft_revision_source"),
    UniqueConstraint(
        "draft_id",
        "source_invocation_id",
        name="uq_authoring_draft_revision_source_invocation",
    ),
    Index("idx_authoring_draft_revisions_created", "draft_id", "created_at"),
)

completion_receipts = Table(
    "completion_receipts",
    metadata,
    Column("completion_receipt_id", String, primary_key=True),
    Column("verification_id", String, nullable=False),
    Column("request_hash", String, nullable=False),
    Column("run_id", String, ForeignKey("agent_run_bindings.run_id"), nullable=False),
    Column("completion_kind", String, nullable=False),
    Column("qualified", Boolean, nullable=False),
    Column("tool_receipt_refs", JSONB, nullable=False),
    Column("model_receipt_refs", JSONB, nullable=False),
    Column("business_refs", JSONB, nullable=False),
    Column("validation_refs", JSONB, nullable=False),
    Column("failure_codes", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint(
        "completion_kind IN ('effect_probe_v1','authoring_revision_v1','default_agent_turn_v1')",
        name="ck_completion_receipt_kind",
    ),
    CheckConstraint("length(request_hash) = 64", name="ck_completion_receipt_request_hash"),
    UniqueConstraint(
        "run_id",
        "completion_kind",
        "verification_id",
        name="uq_completion_receipt_verification",
    ),
    Index(
        "uq_completion_receipt_qualified",
        "run_id",
        "completion_kind",
        unique=True,
        postgresql_where=text("qualified = TRUE"),
    ),
    Index("idx_completion_receipts_run", "run_id", "created_at"),
)

assistant_finalization_receipts = Table(
    "assistant_finalization_receipts",
    metadata,
    Column("receipt_id", String, primary_key=True),
    Column("request_id", String, nullable=False),
    Column("request_hash", String, nullable=False),
    Column("run_id", String, ForeignKey("agent_run_bindings.run_id", ondelete="RESTRICT"), nullable=False),
    Column("attempt_id", String, nullable=False),
    Column("finalization_kind", String, nullable=False),
    Column("final_text", Text, nullable=False),
    Column("final_text_hash", String, nullable=False),
    Column("artifact_projection_json", JSONB, nullable=False),
    Column("evidence_refs", JSONB, nullable=False),
    Column("tool_receipt_refs", JSONB, nullable=False),
    Column("model_receipt_refs", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint(
        "finalization_kind IN ('generic_citation_audit','default_agent_kb_v2','default_agent_controlled_excerpt_v1','default_agent_controlled_protocol_incomplete_v1','default_agent_composable_evidence_v1','default_agent_composable_evidence_unavailable_v1','default_agent_composable_mixed_v1','default_agent_composable_partial_v1','default_agent_composable_evidence_v2','default_agent_composable_evidence_unavailable_v2','default_agent_composable_mixed_v2','default_agent_composable_ordinary_v2')",
        name="ck_assistant_finalization_kind",
    ),
    CheckConstraint("length(request_hash) = 64", name="ck_assistant_finalization_request_hash"),
    CheckConstraint("length(final_text_hash) = 64", name="ck_assistant_finalization_text_hash"),
    UniqueConstraint("run_id", "attempt_id", name="uq_assistant_finalization_attempt"),
    UniqueConstraint("run_id", "attempt_id", "request_id", name="uq_assistant_finalization_request"),
    Index("idx_assistant_finalization_run", "run_id", "attempt_id", "created_at"),
)

llm_shadow_diff = Table(
    "llm_shadow_diff",
    metadata,
    Column("diff_id", String, primary_key=True),
    Column("source_kind", String),
    Column("source_id", String),
    Column("task_name", String, nullable=False),
    Column("capability", String, nullable=False),
    Column("old_model", String),
    Column("old_source", String),
    Column("new_model", String),
    Column("new_model_id", String),
    Column("old_api_base", Text),
    Column("new_api_base", Text),
    Column("match", Boolean, nullable=False),
    Column("new_path_error", String),
    Column("config_version", BigInteger),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Index("idx_llm_shadow_diff_match", "match", "created_at"),
    Index("idx_llm_shadow_diff_source", "source_kind", "source_id"),
)

nl_authoring_events = Table(
    "nl_authoring_events",
    metadata,
    Column("event_id", String, primary_key=True),
    Column("event_type", String, nullable=False),
    Column("skill_version_id", String, ForeignKey("skill_versions.skill_version_id")),
    Column("payload_json", Text),
    Column("success", Boolean, nullable=False, server_default="true"),
    Column("failure_kind", String),
    Column("created_at", String, nullable=False),
    Index("idx_nl_authoring_events_type_created", "event_type", "created_at"),
    Index("idx_nl_authoring_events_version_created", "skill_version_id", "created_at"),
)


nl_authoring_alerts = Table(
    "nl_authoring_alerts",
    metadata,
    Column("alert_id", String, primary_key=True),
    Column("skill_version_id", String, ForeignKey("skill_versions.skill_version_id"), nullable=False),
    Column("metric_name", String, nullable=False),
    Column("threshold", Float, nullable=False),
    Column("observed_value", Float, nullable=False),
    Column("created_at", String, nullable=False),
    Column("resolved_at", String),
    Column("resolved_by", String),
    Column("resolved_action", String),
    Column("resolve_note", Text),
    Index(
        "idx_nl_authoring_alerts_unresolved_metric",
        "skill_version_id",
        "metric_name",
        unique=True,
        postgresql_where=text("resolved_at IS NULL"),
    ),
    Index("idx_nl_authoring_alerts_version_created", "skill_version_id", "created_at"),
    Index("idx_nl_authoring_alerts_resolved_at", "resolved_at"),
)

skill_publish_approval_tokens = Table(
    "skill_publish_approval_tokens",
    metadata,
    Column("token_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("granted_by", String, nullable=False),
    Column("granted_at", String, nullable=False),
    Column("consumed_at", String),
    Column("expires_at", String),
    Index("idx_skill_publish_tokens_skill", "skill_id", "granted_at"),
    Index("idx_skill_publish_tokens_consumed", "consumed_at"),
)


artifact_template = Table(
    "artifact_template",
    metadata,
    Column("template_id", String, primary_key=True),
    Column("artifact_kind", String, nullable=False),
    Column("version", Integer, nullable=False),
    Column("schema_json", Text, nullable=False),
    Column("render_config_json", Text),
    Column("is_current", Boolean, nullable=False, server_default="false"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    UniqueConstraint("artifact_kind", "version", name="uq_artifact_template_kind_version"),
    Index(
        "uq_artifact_template_current",
        "artifact_kind",
        unique=True,
        postgresql_where=text("is_current = TRUE"),
    ),
)

review_artifact = Table(
    "review_artifact",
    metadata,
    Column("artifact_id", String, primary_key=True),
    Column("review_run_id", String, ForeignKey("review_runs.run_id"), nullable=False),
    Column("case_skill_run_id", String, ForeignKey("qc_run.qc_run_id", ondelete="CASCADE"), nullable=False),
    Column("artifact_kind", String, nullable=False),
    Column("template_id", String, ForeignKey("artifact_template.template_id")),
    Column("title", String),
    Column("status", String, nullable=False, server_default="draft"),
    Column("content_json", Text, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_review_artifact_review_run", "review_run_id"),
    Index("idx_review_artifact_case_skill_run", "case_skill_run_id"),
)

artifact_block_evidence = Table(
    "artifact_block_evidence",
    metadata,
    Column("block_evidence_id", String, primary_key=True),
    Column("artifact_id", String, ForeignKey("review_artifact.artifact_id", ondelete="CASCADE"), nullable=False),
    Column("block_id", String, nullable=False),
    Column("evidence_id", String, ForeignKey("evidence_links.evidence_id")),
    Column("created_at", String, nullable=False),
    Index("idx_artifact_block_evidence_artifact", "artifact_id"),
)

review_document_access_log = Table(
    "review_document_access_log",
    metadata,
    Column("access_id", String, primary_key=True),
    Column("run_id", String, nullable=False),
    Column("user_id", String, nullable=False),
    Column("client_ip", String),
    Column("user_agent", Text),
    Column("evidence_id", String),
    Column("source_kind", String, nullable=False),
    Column("source_id", String, nullable=False),
    Column("source_chunk_id", String),
    Column("requested_page_no", Integer),
    Column("access_type", String, nullable=False),
    Column("created_at", String, nullable=False),
    Index("idx_review_doc_access_run_created", "run_id", "created_at"),
    Index("idx_review_doc_access_source_created", "source_kind", "source_id", "created_at"),
)

storage_integrity_scan_runs = Table(
    "storage_integrity_scan_runs",
    metadata,
    Column("scan_run_id", String, primary_key=True),
    Column("scan_mode", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("ended_at", String),
    Column("total_files", Integer, nullable=False),
    Column("missing_count", Integer, nullable=False),
    Column("newly_missing_count", Integer, nullable=False),
    Column("notes_json", Text),
    CheckConstraint(
        "scan_mode IN ('manual', 'scheduled', 'pre_cutover')",
        name="ck_storage_integrity_scan_runs_mode",
    ),
    Index("idx_storage_integrity_scan_runs_started_at", "started_at"),
)


publish_attempt_audit = Table(
    "publish_attempt_audit",
    metadata,
    Column("attempt_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("skill_version_id", String, ForeignKey("skill_versions.skill_version_id")),
    Column("caller", Text, nullable=False),
    Column("authoring_source", Text),
    Column("decision", Text, nullable=False),
    Column("contract_id_source", Text),
    Column("contract_id", Text),
    Column("reject_reason", Text),
    Column("attempted_by", String, ForeignKey("users.user_id")),
    Column("ts", DateTime(timezone=True), nullable=False),
    Index("idx_publish_attempt_audit_skill_ts", "skill_id", "ts"),
    Index("idx_publish_attempt_audit_decision_ts", "decision", "ts"),
)


permission_grant_audit = Table(
    "permission_grant_audit",
    metadata,
    Column("grant_audit_id", String, primary_key=True),
    Column("user_id", String, ForeignKey("users.user_id"), nullable=False),
    Column("capability", Text, nullable=False),
    Column("granted_by", String, ForeignKey("users.user_id")),
    Column("granted", Boolean, nullable=False),
    Column("reason", Text),
    Column("ts", DateTime(timezone=True), nullable=False),
    Index("idx_permission_grant_audit_user_ts", "user_id", "ts"),
)


# ─── PR1: New Tables ─────────────────────────────────────────────────

# One definition for fresh tables and the startup upgrade of existing ones.
_WORKFLOW_ITERATION_PROFILE_CHECK = (
    f"item_index >= 0 AND ((profile='encounter_batch_v1' AND item_index<{BATCH_OBJECT_MAX} AND encounter_id IS NOT NULL AND version_id IS NOT NULL)"
    f" OR (profile='user_table_review/v1' AND item_index<{BATCH_OBJECT_MAX} AND item_key IS NOT NULL AND frozen_input_json IS NOT NULL AND encounter_id IS NULL AND version_id IS NULL)"
    " OR (profile IN ('record_per_object/v1','object_scope/v1') AND item_index<60 AND (profile<>'record_per_object/v1' OR item_index<50) AND item_key IS NOT NULL AND frozen_input_json IS NOT NULL AND encounter_id IS NULL AND version_id IS NULL)"
    " OR (profile IN ('per_check_packet/v1','per_check_packet/v2','narrative_prepare/v1') AND item_index<10000 AND item_key IS NOT NULL AND frozen_input_json IS NOT NULL AND encounter_id IS NULL AND version_id IS NULL)"
    " OR (profile='document_sections/v1' AND item_index<50 AND item_key IS NOT NULL AND frozen_input_json IS NOT NULL AND encounter_id IS NULL AND version_id IS NULL))"
)

record_narrative_preparations = Table(
    'record_narrative_preparations', metadata,
    Column('retry_json', Text, nullable=False, server_default='{}'),
    Column('preparation_key', String, primary_key=True),
    Column('owner_run_id', String, ForeignKey('general_runs.run_id'), nullable=False),
    Column('plan_json', Text, nullable=False),
    Column('result_json', Text),
    Column('created_at', String, nullable=False),
    Column('updated_at', String, nullable=False),
)

workflow_v2_iteration_items = Table(
    "workflow_v2_iteration_items",
    metadata,
    Column("parent_run_id", String, ForeignKey("general_runs.run_id"), primary_key=True),
    Column("iteration_node_id", String, primary_key=True),
    Column("item_index", Integer, primary_key=True),
    Column("encounter_id", String),
    Column("version_id", String),
    Column("child_run_id", String, ForeignKey("general_runs.run_id")),
    Column("profile", String, nullable=False, server_default="encounter_batch_v1"),
    Column("item_key", String),
    Column("frozen_input_json", Text),
    Column("result_json", Text),
    Column("cost_json", Text, nullable=False, server_default="{}"),
    Column("status", String, nullable=False),
    Column("attempt", Integer, nullable=False, server_default="0"),
    Column("attempts_json", Text, nullable=False, server_default="[]"),
    Column("error_code", String),
    Column("safe_reason", Text),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(_WORKFLOW_ITERATION_PROFILE_CHECK, name="workflow_iteration_profile_check"),
    CheckConstraint("status IN ('pending','running','success','failed')"),
    UniqueConstraint("child_run_id"),
)

general_runs = Table(
    "general_runs",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("skill_version_id", String, ForeignKey("skill_versions.skill_version_id")),
    Column("user_id", String, nullable=False, server_default="system"),
    Column("engine_profile", String, nullable=False, server_default="general_flexible"),
    Column("input_text", Text, nullable=False),
    Column("input_files_json", Text),
    Column("inputs_json", Text),
    Column("options_json", Text),
    Column("packet_shared_json", Text),
    Column("process_cleared_at", String),
    Column("output", Text),
    Column("output_object_json", Text),
    Column("completion_state", String),
    Column("limit_codes", ARRAY(Text)),
    Column("completion_summary_json", Text),
    Column("output_file_id", String),
    Column("output_file_name", String),
    Column("output_file_size_bytes", Integer),
    Column("output_file_sha256", String),
    Column("output_file_storage_key", String),
    Column("output_file_content_type", String),
    Column("output_file_storage_backend", String),
    Column("status", String, nullable=False, server_default="queued"),
    Column("error_text", Text),
    Column("skill_snapshot_json", Text),
    Column("skill_version_snapshot_json", Text),
    Column("runtime_mode", String, server_default="default"),
    Column("execution_protocol", String, server_default="code_block_v1"),
    Column("sandbox_session_id", String),
    Column("bound_files_snapshot_json", Text),
    Column("caller_is_admin", Integer, server_default="0"),
    Column("agent_trace_json", Text),
    Column("output_artifacts_json", Text),
    Column("warnings_json", Text),
    Column("workflow_trace_json", Text),
    Column("file_role_context_snapshot", Text),
    Column("trace_json", Text),
    Column("trace_version", String),
    Column("error_stage", String),
    Column("started_at", String),
    Column("enqueued_at", DateTime(timezone=True)),
    Column("ended_at", String),
    Column("cancel_requested_at", DateTime(timezone=True)),
    Column("last_heartbeat_at", DateTime(timezone=True)),
    Column("duration_ms", Integer),
    Column("created_at", String, nullable=False),
    Column("parent_run_id", String, ForeignKey("general_runs.run_id")),
    # Phase 2: department access control
    Column("department_id", String),
    Column("visibility_scope", String, server_default="user"),
    Column("external_run_id", String),
    Column("runtime_origin", Text, nullable=False, server_default="internal"),
    Column("archived_at", DateTime(timezone=True)),
    # The run's result arranged into the author's confirmed shape; kept apart from
    # the sealed output_object_json so the original result and its seal never change.
    Column("author_result_json", Text),
    Index("idx_general_runs_status", "status"),
    Index("idx_general_runs_completion", "completion_state", "created_at"),
    Index("idx_general_runs_limit_codes", "limit_codes", postgresql_using="gin"),
    Index("idx_general_runs_skill", "skill_id"),
    Index("idx_general_runs_parent_run_id", "parent_run_id"),
    Index(
        "uq_general_runs_external_run_id",
        "external_run_id",
        unique=True,
        postgresql_where=text("external_run_id IS NOT NULL"),
    ),
)

# One replaceable report per parent; previous content-addressed files stay on disk.
batch_reports = Table(
    'batch_reports', metadata,
    Column('parent_run_id', String, ForeignKey('general_runs.run_id'), primary_key=True),
    Column('status', String, nullable=False),
    Column('failure_code', String), Column('reason', Text),
    Column('trigger', String, nullable=False),
    Column('row_count', Integer), Column('snapshot_hash', String),
    Column('docx_path', Text), Column('xlsx_path', Text),
    Column('model_name', String), Column('duration_ms', Integer),
    Column('started_at', String, nullable=False), Column('ended_at', String),
    Column('requested_by', String, nullable=False),
    CheckConstraint("status IN ('pending','running','done','failed','not_supported')", name='ck_batch_reports_status'),
    CheckConstraint("trigger IN ('auto','manual')", name='ck_batch_reports_trigger'),
)

# Human edits over an author result; the result itself is never rewritten.
result_edits = Table(
    "result_edits",
    metadata,
    Column("edit_id", String, primary_key=True),
    Column("run_id", String, ForeignKey("general_runs.run_id"), nullable=False),
    Column("path", String, nullable=False),
    Column("before_json", Text),
    Column("after_json", Text),
    Column("reason", Text),
    Column("result_hash", String, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("user_id", String, nullable=False),
    Column("request_id", String, nullable=False, unique=True),
    Column("created_at", String, nullable=False),
    UniqueConstraint("run_id", "revision", name="uq_result_edits_run_revision"),
    Index("idx_result_edits_run", "run_id"),
)

result_item_reviews = Table(
    'result_item_reviews', metadata,
    Column('review_id', String, primary_key=True),
    Column('run_id', String, ForeignKey('general_runs.run_id'), nullable=False),
    Column('item_key', String, nullable=False), Column('item_hash', String, nullable=False),
    Column('status', String, nullable=False), Column('note', Text, nullable=False),
    Column('user_id', String, nullable=False), Column('user_label', String, nullable=False),
    Column('revision', Integer, nullable=False), Column('created_at', String, nullable=False),
    CheckConstraint("status IN ('pending','confirmed','dismissed','resolved')", name='ck_item_review_status'),
    UniqueConstraint('run_id', 'item_key', 'revision', name='uq_item_review_revision'),
    Index('idx_item_review_run', 'run_id'),
)

general_run_events = Table(
    "general_run_events",
    metadata,
    Column("event_id", String, primary_key=True),
    Column("run_id", String, ForeignKey("general_runs.run_id"), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("event_type", String, nullable=False),
    Column("status", String, nullable=False),
    Column("label", String),
    Column("detail", Text),
    Column("payload_json", Text),
    Column("created_at", String, nullable=False),
    Index("idx_general_run_events_run_seq", "run_id", "seq", unique=True),
)

# The single owner of hospital-managed external systems shared by general
# Skills and general_workflow_v2. Columns are exactly the frozen minimum set:
# no per-connection ACL, no capability hash, no secret versioning, no retry or
# idempotency configuration. Secret material only ever lives in
# encrypted_secret_json (AES-GCM via the settings key manager) and is never
# projected back out of the service layer.
managed_external_connections = Table(
    "managed_external_connections",
    metadata,
    Column("connection_id", String, primary_key=True),
    Column("display_name", String, nullable=False),
    Column("status", String, nullable=False, server_default="active"),
    Column("base_url", Text, nullable=False),
    Column("auth_type", String, nullable=False, server_default="none"),
    Column("auth_config_json", Text),
    Column("encrypted_secret_json", Text),
    Column("operations_json", Text),
    Column("config_revision", Integer, nullable=False, server_default="1"),
    Column("last_checked_revision", Integer, nullable=False, server_default="0"),
    Column("last_check_status", String, nullable=False, server_default="needs_recheck"),
    Column("last_checked_at", String),
    Column("created_by", String),
    Column("updated_by", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_managed_external_connections_status", "status"),
)

library_saved_artifacts = Table(
    "library_saved_artifacts",
    metadata,
    Column("saved_artifact_id", String, primary_key=True),
    Column("owner_user_id", String, nullable=False),
    Column("run_id", String, ForeignKey("general_runs.run_id"), nullable=False),
    Column("artifact_path", Text, nullable=False),
    Column("artifact_name", Text),
    Column("file_id", String, ForeignKey("files.file_id"), nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index(
        "uq_library_saved_artifacts_owner_run_path",
        "owner_user_id", "run_id", "artifact_path",
        unique=True,
    ),
)

skill_market_listings = Table(
    "skill_market_listings",
    metadata,
    Column("listing_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("version_id", String, ForeignKey("skill_versions.skill_version_id")),
    Column("publisher_id", String, nullable=False, server_default="system"),
    Column("source_type", String, nullable=False, server_default="github"),
    Column("source_repo", Text),
    Column("source_path", Text),
    Column("status", String, nullable=False, server_default="draft"),
    Column("trust_level", String, nullable=False, server_default="untrusted"),
    Column("display_name", Text),
    Column("display_description", Text),
    Column("source_ref", Text),
    Column("tags", Text),
    Column("install_count", Integer, server_default="0"),
    Column("extra_meta_json", Text),
    Column("published_at", String),
    # External skill import columns
    Column("compatibility_status", String),
    Column("compatibility_report_json", Text),
    Column("latest_imported_version_id", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_listings_status", "status"),
)

skill_installs = Table(
    "skill_installs",
    metadata,
    Column("install_id", String, primary_key=True),
    Column("user_id", String, nullable=False, server_default="system"),
    Column("listing_id", String, ForeignKey("skill_market_listings.listing_id"), nullable=False),
    Column("installed_skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("installed_version_id", String, ForeignKey("skill_versions.skill_version_id")),
    Column("pin_version", Boolean, server_default="false"),
    Column("status", String, nullable=False, server_default="active"),
    Column("installed_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_installs_user", "user_id"),
    Index("idx_installs_listing", "listing_id"),
)

skill_data_tables = Table(
    "skill_data_tables",
    metadata,
    Column("table_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("source_file_id", String, ForeignKey("files.file_id"), nullable=False),
    Column("pg_table_name", String, nullable=False),
    Column("original_name", Text, nullable=False),
    Column("sheet_name", Text),
    Column("column_names", Text, nullable=False),
    Column("row_count", Integer, nullable=False, server_default="0"),
    Column("enabled", Boolean, nullable=False, server_default="true"),
    Column("owner_user_id", String, server_default="default"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("uq_skill_data_tables_skill_pg_table", "skill_id", "pg_table_name", unique=True),
    Index("idx_skill_data_tables_skill", "skill_id"),
    Index("idx_skill_data_tables_file", "source_file_id"),
)

data_table_query_log = Table(
    "data_table_query_log",
    metadata,
    Column("query_id", String, primary_key=True),
    Column("run_id", String),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("table_ids", Text, nullable=False),
    Column("sql_query", Text, nullable=False),
    Column("row_count", Integer),
    Column("success", Boolean, nullable=False, server_default="true"),
    Column("error_message", Text),
    Column("executed_at", String, nullable=False),
    Index("idx_data_table_query_log_skill", "skill_id"),
)


# ─── PR7: LinearRAG Tri-Graph Tables ────────────────────────────────

trigraph_entities = Table(
    "trigraph_entities",
    metadata,
    Column("entity_id", Text, primary_key=True),
    Column("entity_text", Text, nullable=False),
    Column("entity_type", Text, nullable=False),
    Column("doc_id", Text, nullable=False),
    Column("canonical_name", Text, nullable=True),  # PR13: DRUG canonical form
    # D14: the graph is a projection of one parse run, fenced by the same token
    # as every other projection of that run.
    Column("parse_run_id", Text),
    Column("projection_id", Text),
    Column("projection_write_token", Text),
    Column("created_at", DateTime(timezone=True)),
    Index("idx_tg_entities_doc", "doc_id"),
    Index("idx_tg_entities_doc_run", "doc_id", "parse_run_id"),
    Index("idx_tg_entities_projection", "doc_id", "parse_run_id", "projection_id"),
)

trigraph_edges = Table(
    "trigraph_edges",
    metadata,
    Column("edge_id", Text, primary_key=True),
    Column("source_id", Text, nullable=False),
    Column("entity_id", Text, nullable=False),
    Column("edge_type", Text, nullable=False),
    Column("doc_id", Text, nullable=False),
    Column("weight", Float, server_default="1.0"),
    Column("parse_run_id", Text),
    Column("projection_id", Text),
    Column("projection_write_token", Text),
    Column("created_at", DateTime(timezone=True)),
    Index("idx_tg_edges_doc", "doc_id"),
    Index("idx_tg_edges_doc_run", "doc_id", "parse_run_id"),
    Index("idx_tg_edges_projection", "doc_id", "parse_run_id", "projection_id"),
)

# ─── Departments ──────────────────────────────────────────────────

departments = Table(
    "departments",
    metadata,
    Column("department_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("is_active", Boolean, server_default="true"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
)

# ─── User & Auth Tables ────────────────────────────────────────────

users = Table(
    "users",
    metadata,
    Column("user_id", String, primary_key=True),
    Column("med_ext_id", String(40)),
    Column("username", String, nullable=False, unique=True),
    Column("display_name", String),
    Column("email", String, unique=True),
    Column("password_hash", String, nullable=False),
    Column("role", String, nullable=False, server_default="member"),
    Column("access_profile", String, nullable=False, server_default="standard"),
    Column("department", String),
    Column("is_clinical_reviewer", Boolean, nullable=False, server_default="false"),
    Column("is_active", Boolean, nullable=False, server_default="true"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
)

user_api_tokens = Table(
    "user_api_tokens",
    metadata,
    Column("token_id", String, primary_key=True),
    Column("user_id", String, ForeignKey("users.user_id"), nullable=False),
    Column("token_prefix", String, nullable=False),
    Column("token_hash", String, nullable=False),
    Column("name", String, server_default="default"),
    Column("last_used_at", String),
    Column("created_at", String, nullable=False),
    Column("revoked_at", String),
    Index("idx_api_tokens_user", "user_id"),
)


# ─── External Skill Facade V0 Tables ─────────────────────────────────────

external_tenants = Table(
    "external_tenants",
    metadata,
    Column("tenant_id", String, primary_key=True),
    Column("tenant_name", String, nullable=False),
    Column("status", String, nullable=False, server_default="active"),
    Column("metadata_json", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("idx_external_tenants_status", "status"),
)

external_api_keys = Table(
    "external_api_keys",
    metadata,
    Column("api_key_id", String, primary_key=True),
    Column("tenant_id", String, ForeignKey("external_tenants.tenant_id"), nullable=False),
    Column("key_prefix", String, nullable=False),
    Column("key_hash", String, nullable=False),
    Column("display_name", String),
    Column("status", String, nullable=False, server_default="active"),
    Column("allowed_modes_json", Text),
    Column("scopes_json", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True)),
    Column("last_used_at", DateTime(timezone=True)),
    Index("idx_external_api_keys_tenant_status", "tenant_id", "status"),
    Index("uq_external_api_keys_hash", "key_hash", unique=True),
)

external_skill_exposures = Table(
    "external_skill_exposures",
    metadata,
    Column("exposure_id", String, primary_key=True),
    Column("tenant_id", String, ForeignKey("external_tenants.tenant_id")),
    Column("external_skill_id", String, nullable=False),
    Column("display_name", String, nullable=False),
    Column("skill_id", String, ForeignKey("skills.skill_id"), nullable=False),
    Column("skill_version_id", String, ForeignKey("skill_versions.skill_version_id")),
    Column("adapter_kind", String, nullable=False),
    Column("status", String, nullable=False, server_default="draft"),
    Column("input_schema_json", Text),
    Column("output_schema_json", Text),
    Column("file_policy_json", Text),
    Column("runtime_options_json", Text),
    Column("created_by", String, ForeignKey("users.user_id")),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("tenant_id", "external_skill_id", name="uq_external_exposures_tenant_skill"),
    Index("idx_external_exposures_status", "status"),
    Index("idx_external_exposures_skill", "skill_id", "skill_version_id"),
    Index(
        "uq_external_exposures_global_skill",
        "external_skill_id",
        unique=True,
        postgresql_where=text("tenant_id IS NULL"),
    ),
)

external_skill_runs = Table(
    "external_skill_runs",
    metadata,
    Column("external_run_id", String, primary_key=True),
    Column("tenant_id", String, ForeignKey("external_tenants.tenant_id"), nullable=False),
    Column("api_key_id", String, ForeignKey("external_api_keys.api_key_id"), nullable=False),
    Column("exposure_id", String, ForeignKey("external_skill_exposures.exposure_id"), nullable=False),
    Column("external_skill_id", String, nullable=False),
    Column("mode", String, nullable=False),
    Column("status", String, nullable=False, server_default="accepted"),
    Column("idempotency_key", String, nullable=False),
    Column("facade_user_id", String, ForeignKey("users.user_id"), nullable=False),
    Column("request_json", Text),
    Column("result_json", Text),
    Column("error_json", Text),
    Column("internal_run_ref_json", Text),
    Column("adapter_trace_json", Text),
    Column("request_fingerprint_json", Text),
    Column("worker_id", String),
    Column("worker_claimed_at", DateTime(timezone=True)),
    Column("worker_heartbeat_at", DateTime(timezone=True)),
    Column("worker_attempts", Integer, nullable=False, server_default="0"),
    Column("cancel_requested_at", DateTime(timezone=True)),
    Column("cancel_reason", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("completed_at", DateTime(timezone=True)),
    UniqueConstraint("tenant_id", "external_run_id", name="uq_external_runs_tenant_run"),
    Index("idx_external_runs_tenant_status_created", "tenant_id", "status", "created_at"),
    Index("idx_external_runs_exposure_status", "exposure_id", "status"),
    Index("idx_external_runs_worker", "worker_id", "worker_claimed_at"),
)

external_idempotency_keys = Table(
    "external_idempotency_keys",
    metadata,
    Column("api_key_id", String, ForeignKey("external_api_keys.api_key_id"), primary_key=True),
    Column("idempotency_key", String, primary_key=True),
    Column("tenant_id", String, ForeignKey("external_tenants.tenant_id"), nullable=False),
    Column("external_skill_id", String, nullable=False),
    Column("external_run_id", String, ForeignKey("external_skill_runs.external_run_id"), nullable=False),
    Column("response_json", Text, nullable=False),
    Column("first_request_fingerprint_json", Text),
    Column("replay_warning_json", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("idx_external_idempotency_run", "external_run_id"),
)

external_run_artifacts = Table(
    "external_run_artifacts",
    metadata,
    Column("artifact_id", String, primary_key=True),
    Column("external_run_id", String, ForeignKey("external_skill_runs.external_run_id", ondelete="CASCADE"), nullable=False),
    Column("tenant_id", String, ForeignKey("external_tenants.tenant_id"), nullable=False),
    Column("client_file_id", String),
    Column("original_name", String, nullable=False),
    Column("storage_key", String, nullable=False),
    Column("content_type", String),
    Column("sha256", String, nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("imported_file_id", String),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Reserved for V1 retention cleanup; V0 does not write this column.
    Column("deleted_at", DateTime(timezone=True)),
    Index("idx_external_artifacts_run", "external_run_id"),
    Index("idx_external_artifacts_tenant_created", "tenant_id", "created_at"),
    Index(
        "uq_external_artifacts_imported_file_id",
        "imported_file_id",
        unique=True,
        postgresql_where=text("imported_file_id IS NOT NULL"),
    ),
    Index(
        "uq_external_artifacts_run_client_file",
        "external_run_id",
        "client_file_id",
        unique=True,
        postgresql_where=text("client_file_id IS NOT NULL"),
    ),
)

skill_version_external_interfaces = Table(
    "skill_version_external_interfaces",
    metadata,
    Column("skill_version_id", Text, ForeignKey("skill_versions.skill_version_id"), primary_key=True),
    Column("skill_id", Text, ForeignKey("skills.skill_id"), nullable=False),
    Column("schema_version", Text, nullable=False),
    Column("interface_json", JSONB, nullable=False),
    Column("source", Text, nullable=False, server_default="manual"),
    Column("created_by", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("idx_skill_version_external_interfaces_skill", "skill_id"),
    Index("idx_skill_version_external_interfaces_schema_version", "schema_version"),
)

skill_asset_exports = Table(
    "skill_asset_exports",
    metadata,
    Column("export_id", String, primary_key=True),
    Column("export_type", String, nullable=False),
    Column("source_env", String, nullable=False),
    Column("target_env", String),
    Column("status", String, nullable=False, server_default="draft"),
    Column("git_repo", Text),
    Column("git_branch", Text),
    Column("git_commit_sha", Text),
    Column("manifest_path", Text),
    Column("strict", Boolean, nullable=False, server_default="true"),
    Column("items_json", Text, nullable=False),
    Column("result_json", Text),
    Column("error_text", Text),
    # Offline content release V1 header fields. Legacy skill export rows leave
    # these nullable and keep their existing behavior.
    Column("target_environment_key", String),
    Column("based_on_receipt_id", String),
    Column("base_desired_state_hash", Text),
    Column("desired_state_hash", Text),
    Column("manifest_hash", Text),
    Column("package_hash", Text),
    Column("accepted_receipt_id", String),
    Column("accepted_receipt_kind", String),
    Column("accepted_receipt_json", Text),
    Column("is_receipt_head", Boolean, nullable=False, server_default="false"),
    Column("idempotency_key", String),
    Column("row_version", Integer, nullable=False, server_default="1"),
    Column("created_by", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_skill_asset_exports_status", "status", "updated_at"),
    Index("idx_skill_asset_exports_created_by", "created_by", "updated_at"),
    Index("idx_skill_asset_exports_target", "target_environment_key", "updated_at"),
    Index(
        "uq_skill_asset_exports_receipt_head",
        "target_environment_key",
        unique=True,
        postgresql_where=text("is_receipt_head = true"),
    ),
    Index(
        "uq_skill_asset_exports_idempotency",
        "target_environment_key",
        "idempotency_key",
        unique=True,
        postgresql_where=text("idempotency_key IS NOT NULL"),
    ),
)

skill_asset_imports = Table(
    "skill_asset_imports",
    metadata,
    Column("import_id", String, primary_key=True),
    Column("source_export_id", String),
    Column("source_git_repo", Text),
    Column("source_git_commit_sha", Text),
    Column("manifest_path", Text),
    Column("package_hash", Text),
    Column("status", String, nullable=False, server_default="pending"),
    Column("result_json", Text),
    # Offline content deployment V1 header fields. The actual archive remains
    # immutable; mutable per-asset state lives in content_deployment_items.
    Column("release_id", String),
    Column("target_environment_key", String),
    Column("base_desired_state_hash", Text),
    Column("desired_state_hash", Text),
    Column("manifest_hash", Text),
    Column("archive_path", Text),
    Column("archive_bytes", BigInteger),
    Column("expanded_bytes", BigInteger),
    Column("file_count", Integer),
    Column("is_current", Boolean, nullable=False, server_default="false"),
    Column("job_generation", Integer, nullable=False, server_default="0"),
    Column("job_id", String),
    Column("lease_until", DateTime(timezone=True)),
    Column("activation_snapshot_json", Text),
    Column("error_code", String),
    Column("error_detail", Text),
    Column("idempotency_key", String),
    Column("row_version", Integer, nullable=False, server_default="1"),
    Column("created_by", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_skill_asset_imports_status", "status", "updated_at"),
    Index("idx_skill_asset_imports_source", "source_export_id", "source_git_commit_sha"),
    Index("idx_skill_asset_imports_target", "target_environment_key", "updated_at"),
    Index(
        "uq_skill_asset_imports_current",
        "target_environment_key",
        unique=True,
        postgresql_where=text("is_current = true"),
    ),
    Index(
        "uq_skill_asset_imports_idempotency",
        "target_environment_key",
        "idempotency_key",
        unique=True,
        postgresql_where=text("idempotency_key IS NOT NULL"),
    ),
)

content_deployment_items = Table(
    "content_deployment_items",
    metadata,
    Column("import_id", String, ForeignKey("skill_asset_imports.import_id", ondelete="CASCADE"), primary_key=True),
    Column("asset_type", String, primary_key=True),
    Column("asset_key", Text, primary_key=True),
    Column("family", String, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("required", Boolean, nullable=False, server_default="true"),
    Column("status", String, nullable=False, server_default="uploaded"),
    Column("target_refs_json", Text),
    Column("error_code", String),
    Column("error_detail", Text),
    Column("job_generation", Integer, nullable=False, server_default="0"),
    Column("job_id", String),
    Column("lease_until", DateTime(timezone=True)),
    Column("attempt_count", Integer, nullable=False, server_default="0"),
    Column("proof_refs_json", Text),
    Column("row_version", Integer, nullable=False, server_default="1"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_content_deployment_items_status", "import_id", "status", "updated_at"),
    Index("idx_content_deployment_items_job", "job_id", "job_generation"),
)

content_managed_assets = Table(
    "content_managed_assets",
    metadata,
    Column("target_environment_key", String, primary_key=True),
    Column("asset_type", String, primary_key=True),
    Column("asset_key", Text, primary_key=True),
    Column("current_content_hash", Text, nullable=False),
    Column("target_refs_json", Text, nullable=False),
    Column("managed_release_id", String, nullable=False),
    Column("managed_desired_state_hash", Text, nullable=False),
    Column("last_import_id", String, ForeignKey("skill_asset_imports.import_id"), nullable=False),
    Column("lifecycle_state", String, nullable=False, server_default="active"),
    Column("row_version", Integer, nullable=False, server_default="1"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_content_managed_assets_release", "target_environment_key", "managed_release_id"),
    Index("idx_content_managed_assets_lifecycle", "target_environment_key", "lifecycle_state"),
)

# ─── Scheduled Tasks ──────────────────────────────────────────────────

scheduled_tasks = Table(
    "scheduled_tasks",
    metadata,
    Column("task_id", String, primary_key=True),
    Column("user_id", String, nullable=False, server_default="system"),
    Column("task_name", String, nullable=False),
    # Schedule config
    Column("trigger_type", String, nullable=False, server_default="cron"),
    Column("cron_expression", String),
    Column("interval_seconds", Integer),
    Column("run_at", String),
    Column("completed_at", String),
    Column("timezone", String, nullable=False, server_default="Asia/Shanghai"),
    # Execution target
    Column("skill_id", String, nullable=False),
    Column("input_text", String, nullable=False, server_default=""),
    Column("input_config_json", Text),
    Column("network_enabled", Boolean, server_default="false"),
    Column("timeout_seconds", Integer, server_default="600"),
    # Execution policy
    Column("overlap_policy", String, server_default="skip"),
    Column("max_retries", Integer, server_default="0"),
    Column("retry_delay_seconds", Integer, server_default="60"),
    # Notification
    Column("notify_on", String, server_default="failure"),
    # Lease (overlap control)
    Column("current_run_id", String),
    Column("lease_acquired_at", String),
    # Runtime stats
    Column("is_active", Boolean, nullable=False, server_default="true"),
    Column("last_run_id", String),
    Column("last_run_status", String),
    Column("last_run_at", String),
    Column("last_skip_at", String),
    Column("last_skip_reason", String),
    Column("next_run_at", String),
    Column("total_runs", Integer, server_default="0"),
    Column("total_failures", Integer, server_default="0"),
    # Timestamps
    Column("config_updated_at", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_scheduled_tasks_user", "user_id"),
    Index("idx_scheduled_tasks_active", "is_active"),
)

# ─── AI Writing ─────────────────────────────────────────────────────

writing_drafts = Table(
    "writing_drafts",
    metadata,
    Column("user_id", String, primary_key=True),
    Column("title", String, nullable=False, server_default="无标题草稿"),
    Column("content", Text, nullable=False, server_default=""),
    Column("character_count", Integer, nullable=False, server_default="0"),
    Column("generation", Integer, nullable=False, server_default="0"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
)

# ─── MCP Tables ─────────────────────────────────────────────────────

im_user_bindings = Table(
    "im_user_bindings",
    metadata,
    Column("binding_id", String, primary_key=True),
    Column("im_platform", String, nullable=False),
    Column("im_user_id", String, nullable=False),
    Column("platform_user_id", String, nullable=False),
    Column("role", String, nullable=False, server_default="viewer"),
    Column("display_name", String),
    Column("is_active", Boolean, server_default="true"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
)

mcp_audit_log = Table(
    "mcp_audit_log",
    metadata,
    Column("audit_id", String, primary_key=True),
    Column("im_platform", String, nullable=False),
    Column("im_user_id", String, nullable=False),
    Column("mcp_tool_name", String, nullable=False),
    Column("source_skill", String),
    Column("params_hash", String),
    Column("result_status", String, nullable=False),
    Column("error_code", String),
    Column("run_id", String),
    Column("matched_skill_id", String),
    Column("skill_match_method", String),
    Column("duration_ms", Integer),
    Column("created_at", String, nullable=False),
    Index("idx_mcp_audit_created_at", "created_at"),
)


# ─── Chat Tables ────────────────────────────────────────────────────

chat_sessions = Table(
    "chat_sessions",
    metadata,
    Column("session_id", String, primary_key=True),
    Column("title", String, nullable=False, server_default="新对话"),
    Column("user_id", String, nullable=False, server_default="default"),
    Column("model_name", String),
    Column("status", String, nullable=False, server_default="active"),
    Column("message_count", Integer, server_default="0"),
    Column("last_message_at", String),
    Column("metrics_json", Text),
    Column("document_context_json", Text),
    Column("runtime_kind", String, nullable=False, server_default="legacy"),
    Column("runtime_lifecycle_state", String, nullable=False, server_default="open"),
    Column("runtime_assigned_at", DateTime(timezone=True)),
    Column("source_qa_preferences", JSONB),
    Column("controlled_publication_contract_json", JSONB),
    Column("controlled_publication_contract_hash", String),
    Column("controlled_publication_enrolled_at", DateTime(timezone=True)),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint("runtime_kind IN ('legacy','pi_v1')", name="ck_chat_session_runtime_kind"),
    CheckConstraint(
        "runtime_lifecycle_state IN ('open','resetting','deleting','lifecycle_failed')",
        name="ck_chat_session_runtime_lifecycle_state",
    ),
    Index("idx_chat_sessions_user", "user_id"),
    Index("idx_chat_sessions_updated", "updated_at"),
    Index("idx_chat_sessions_owner_visible_updated", "user_id", "status", "updated_at"),
)

# M1: immutable chat version bindings and exact returned-content receipts.
# metadata.create_all(checkfirst=True, SQLAlchemy default) skips existing tables.
chat_patient_record_bindings = Table(
    "chat_patient_record_bindings", metadata,
    Column("binding_id", String, primary_key=True),
    Column("session_id", String, ForeignKey("chat_sessions.session_id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("encounter_id", String, ForeignKey("encounters.encounter_id"), nullable=False),
    Column("medcase_id", String(40)),
    Column("version_id", String, ForeignKey("encounter_versions.version_id"), nullable=False),
    Column("bound_by", String, nullable=False),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("is_bound", Boolean, nullable=False, server_default="true"),
    Column("created_at", String, nullable=False),
)
patient_record_report_drafts = Table(
    "patient_record_report_drafts", metadata,
    Column("run_id", String, ForeignKey("general_runs.run_id", ondelete="CASCADE"), primary_key=True),
    Column("round_no", Integer, primary_key=True),
    Column("model_content", Text, nullable=False),
    Column("created_at", String, nullable=False),
    Column("review_status", String, nullable=False),
    Column("review_json", Text, nullable=False),
)

encounter_run_bindings = Table(
    "encounter_run_bindings", metadata,
    Column("run_id", String, ForeignKey("general_runs.run_id", ondelete="CASCADE"), primary_key=True),
    Column("encounter_id", String, ForeignKey("encounters.encounter_id"), nullable=False),
    Column("version_id", String, ForeignKey("encounter_versions.version_id"), nullable=False),
    Column("context_json", Text, nullable=False),
    Column("created_at", String, nullable=False),
    Index("idx_encounter_run_bindings_version", "encounter_id", "version_id"),
)
patient_record_qa_runs = Table(
    "patient_record_qa_runs", metadata,
    Column("qa_run_id", String, primary_key=True),
    Column("binding_id", String, ForeignKey("chat_patient_record_bindings.binding_id", ondelete="CASCADE")),
    Column("general_run_id", String, ForeignKey("encounter_run_bindings.run_id", ondelete="CASCADE", name="fk_patient_record_qa_general_run")),
    Column("context_json", Text, nullable=False),
    Column("state_json", Text, nullable=False, server_default="{}"),
    Column("cancel_requested", Boolean, nullable=False, server_default="false"),
    Column("created_at", String, nullable=False),
    CheckConstraint("(binding_id IS NOT NULL) <> (general_run_id IS NOT NULL)", name="ck_patient_record_qa_consumer"),
)
patient_record_returned_sources = Table(
    "patient_record_returned_sources", metadata,
    Column("source_ref", String, primary_key=True),
    Column("qa_run_id", String, ForeignKey("patient_record_qa_runs.qa_run_id", ondelete="CASCADE"), nullable=False),
    Column("payload_json", Text, nullable=False),
    Index("idx_patient_record_sources_run", "qa_run_id"),
)

document_distillation_remediation_cases = Table(
    "document_distillation_remediation_cases",
    metadata,
    Column("case_id", String, primary_key=True),
    Column("run_id", String, nullable=False),
    Column("collection_id", String),
    Column("version_id", String, ForeignKey("distilled_document_versions.version_id")),
    Column("chat_session_id", String, ForeignKey("chat_sessions.session_id", ondelete="CASCADE"), nullable=False),
    Column("chat_message_id", String, ForeignKey("chat_messages.message_id", ondelete="CASCADE"), nullable=False),
    Column("case_type", String, nullable=False),
    Column("triage_action", String),
    Column("status", String, nullable=False, server_default="reported"),
    Column("question_hash", String),
    Column("answer_status", String),
    Column("item_ids_json", Text),
    Column("source_ref_hashes_json", Text),
    Column("structural_block_ids_json", Text),
    Column("context_json", Text),
    Column("note", Text),
    Column("reported_by", String, nullable=False),
    Column("resolved_by", String),
    Column("disposition_note", Text),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint(
        "case_type IN ('missing_knowledge','knowledge_claim_incorrect','citation_mismatch','source_structure_error','answer_synthesis_error','outside_document')",
        name="ck_document_distillation_remediation_case_type",
    ),
    CheckConstraint(
        "triage_action IS NULL OR triage_action IN ('knowledge_repair','retrieval_followup','redistill','no_action')",
        name="ck_document_distillation_remediation_triage_action",
    ),
    CheckConstraint(
        "status IN ('reported','triaged','deferred_for_repair','dismissed','blocked','resolved')",
        name="ck_document_distillation_remediation_status",
    ),
    Index("idx_document_distillation_remediation_run", "run_id", "status"),
    Index("idx_document_distillation_remediation_session", "chat_session_id", "created_at"),
)

document_distillation_repair_revisions = Table(
    "document_distillation_repair_revisions",
    metadata,
    Column("repair_revision_id", String, primary_key=True),
    Column("case_id", String, ForeignKey("document_distillation_remediation_cases.case_id", ondelete="CASCADE"), nullable=False),
    Column("run_id", String, nullable=False),
    Column("collection_id", String, ForeignKey("knowledge_item_collections.collection_id"), nullable=False),
    Column("version_id", String, ForeignKey("distilled_document_versions.version_id")),
    Column("repair_type", String, nullable=False),
    Column("target_item_id", String),
    Column("target_stable_item_key", String),
    Column("target_structure_node_ids_json", Text),
    Column("proposal_hash", String, nullable=False),
    Column("source_manifest_id_before", String),
    Column("source_manifest_id_after", String),
    Column("replacement_item_id", String),
    Column("status", String, nullable=False, server_default="draft"),
    Column("proposal_json", Text, nullable=False),
    Column("decision_json", Text),
    Column("created_by", String, nullable=False),
    Column("reviewed_by", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("activated_at", String),
    CheckConstraint(
        "status IN ('draft','awaiting_review','staged','approved','activated','rejected','failed')",
        name="ck_document_distillation_repair_revision_status",
    ),
    Index("idx_document_distillation_repair_case", "case_id", "status"),
    Index("idx_document_distillation_repair_collection", "collection_id", "target_stable_item_key"),
)


document_chat_message_feedback = Table(
    "document_chat_message_feedback",
    metadata,
    Column("feedback_id", String, primary_key=True),
    Column("chat_session_id", String, ForeignKey("chat_sessions.session_id", ondelete="CASCADE"), nullable=False),
    Column("chat_message_id", String, ForeignKey("chat_messages.message_id", ondelete="CASCADE"), nullable=False),
    Column("reported_by", String, nullable=False),
    Column("reaction", String),
    Column("issue_type", String),
    Column("note", Text),
    Column("remediation_case_id", String, ForeignKey("document_distillation_remediation_cases.case_id")),
    Column("status", String, nullable=False, server_default="active"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    UniqueConstraint("chat_message_id", "reported_by", name="uq_document_chat_message_feedback_reporter"),
    CheckConstraint("reaction IS NULL OR reaction IN ('up','down')", name="ck_document_chat_feedback_reaction"),
    CheckConstraint("status IN ('active','cancelled')", name="ck_document_chat_feedback_status"),
    CheckConstraint(
        "(status='active' AND reaction IN ('up','down')) OR (status='cancelled' AND reaction IS NULL)",
        name="ck_document_chat_feedback_state",
    ),
    Index("idx_document_chat_feedback_session", "chat_session_id", "updated_at"),
)


chat_messages = Table(
    "chat_messages",
    metadata,
    Column("message_id", String, primary_key=True),
    Column("session_id", String, ForeignKey("chat_sessions.session_id", ondelete="CASCADE"), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("role", String, nullable=False),
    Column("message_type", String, nullable=False, server_default="text"),
    Column("content", Text, nullable=False),
    Column("tool_name", String),
    Column("tool_args_json", Text),
    Column("tool_call_id", String),
    Column("tool_result_json", Text),
    Column("token_count", Integer),
    Column("duration_ms", Integer),
    Column("model_name", String),
    Column("client_message_id", String),
    Column("runtime_session_id", String),
    Column("runtime_ref_id", String),
    Column("runtime_cursor_epoch", BigInteger),
    Column("runtime_event_seq", BigInteger),
    Column("created_at", String, nullable=False),
    Index("idx_chat_messages_session", "session_id"),
    Index("idx_chat_messages_order", "session_id", "seq", unique=True),
    Index(
        "uq_chat_messages_client_message",
        "session_id",
        "client_message_id",
        unique=True,
        postgresql_where=text("client_message_id IS NOT NULL"),
    ),
    Index(
        "uq_chat_messages_runtime_ref",
        "runtime_session_id",
        "runtime_ref_id",
        unique=True,
        postgresql_where=text("runtime_session_id IS NOT NULL AND runtime_ref_id IS NOT NULL"),
    ),
    Index(
        "uq_chat_messages_runtime_event",
        "runtime_session_id",
        "runtime_cursor_epoch",
        "runtime_event_seq",
        unique=True,
        postgresql_where=text(
            "runtime_session_id IS NOT NULL AND runtime_cursor_epoch IS NOT NULL AND runtime_event_seq IS NOT NULL"
        ),
    ),
)

chat_agent_turns = Table(
    "chat_agent_turns",
    metadata,
    Column("turn_id", String, primary_key=True),
    Column(
        "chat_session_id",
        String,
        ForeignKey("chat_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("client_message_id", String, nullable=False),
    Column("message_hash", String, nullable=False),
    Column("dispatch_context_json", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column(
        "runtime_session_id",
        String,
        ForeignKey("agent_session_bindings.session_id", ondelete="RESTRICT"),
    ),
    Column(
        "runtime_run_id",
        String,
        ForeignKey("agent_run_bindings.run_id", ondelete="RESTRICT"),
    ),
    Column(
        "user_message_id",
        String,
        ForeignKey("chat_messages.message_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("state", String, nullable=False, server_default="accepted"),
    Column("state_version", BigInteger, nullable=False, server_default="0"),
    Column("last_cursor_epoch", BigInteger),
    Column("last_event_seq", BigInteger),
    Column("last_heartbeat_at", DateTime(timezone=True)),
    Column("error_code", String),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("terminal_at", DateTime(timezone=True)),
    CheckConstraint("length(message_hash) = 64", name="ck_chat_agent_turn_message_hash"),
    CheckConstraint("state_version >= 0", name="ck_chat_agent_turn_state_version"),
    CheckConstraint(
        "state IN ('accepted','provisioning','running','waiting','terminal','projection_failed','lifecycle_blocked')",
        name="ck_chat_agent_turn_state",
    ),
    CheckConstraint(
        "state IN ('accepted','provisioning') OR (runtime_session_id IS NOT NULL AND runtime_run_id IS NOT NULL) OR (runtime_session_id IS NOT NULL AND runtime_run_id IS NULL AND COALESCE(dispatch_context_json->'source_qa'->>'version' IN ('source-qa/v1','source-qa/v2') AND dispatch_context_json->'source_qa'->>'allowed_effect' = 'read_text' AND dispatch_context_json->'source_qa'->>'chat_session_id' = chat_session_id AND length(dispatch_context_json->'source_qa'->>'hash') = 64 AND (dispatch_context_json->'source_qa_execution'->>'token') ~ '^[0-9a-f-]{36}$', false))",
        name="ck_chat_agent_turn_runtime_identity",
    ),
    CheckConstraint("state <> 'terminal' OR terminal_at IS NOT NULL", name="ck_chat_agent_turn_terminal_at"),
    UniqueConstraint("chat_session_id", "client_message_id", name="uq_chat_agent_turn_client_message"),
    Index(
        "uq_chat_agent_turn_runtime_run",
        "runtime_run_id",
        unique=True,
        postgresql_where=text("runtime_run_id IS NOT NULL"),
    ),
    Index("idx_chat_agent_turn_reconcile", "state", "last_heartbeat_at", "updated_at"),
)

agent_session_lifecycle_operations = Table(
    "agent_session_lifecycle_operations",
    metadata,
    Column("operation_id", String, primary_key=True),
    Column("request_id", String, nullable=False),
    Column("resource_session_id", String, nullable=False),
    Column(
        "chat_session_id",
        String,
        ForeignKey("chat_sessions.session_id", ondelete="SET NULL"),
    ),
    Column("subject_user_id", String, nullable=False),
    Column("department_id", String),
    Column("action", String, nullable=False),
    Column("expected_runtime_session_id", String),
    Column("state", String, nullable=False, server_default="accepted"),
    Column("attempt_count", Integer, nullable=False, server_default="0"),
    Column("lease_owner_id", String),
    Column("lease_expires_at", DateTime(timezone=True)),
    Column("error_code", String),
    Column("incident_json", JSONB),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("completed_at", DateTime(timezone=True)),
    Column("retain_until", DateTime(timezone=True), nullable=False),
    CheckConstraint("action IN ('reset','delete')", name="ck_agent_session_lifecycle_action"),
    CheckConstraint(
        "state IN ('accepted','cancelling','reconciling','deleting_runtime','clearing_projection','succeeded','lifecycle_failed')",
        name="ck_agent_session_lifecycle_state",
    ),
    CheckConstraint("attempt_count >= 0", name="ck_agent_session_lifecycle_attempt_count"),
    CheckConstraint(
        "state NOT IN ('succeeded','lifecycle_failed') OR completed_at IS NOT NULL",
        name="ck_agent_session_lifecycle_completed_at",
    ),
    UniqueConstraint(
        "resource_session_id", "request_id", "action",
        name="uq_agent_session_lifecycle_request",
    ),
    Index("idx_agent_session_lifecycle_reconcile", "state", "lease_expires_at", "updated_at"),
    Index("idx_agent_session_lifecycle_retention", "retain_until"),
)

chat_session_bulk_lifecycle_requests = Table(
    "chat_session_bulk_lifecycle_requests",
    metadata,
    Column("subject_user_id", String, primary_key=True),
    Column("request_id", String, primary_key=True),
    Column("action", String, primary_key=True),
    Column("filter_hash", String, nullable=False),
    Column("state", String, nullable=False, server_default="accepted"),
    Column("result_json", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("completed_at", DateTime(timezone=True)),
    Column("retain_until", DateTime(timezone=True), nullable=False),
    CheckConstraint("action = 'delete'", name="ck_chat_session_bulk_lifecycle_action"),
    CheckConstraint("state IN ('accepted','completed','lifecycle_failed')", name="ck_chat_session_bulk_lifecycle_state"),
    CheckConstraint("length(filter_hash) = 64", name="ck_chat_session_bulk_lifecycle_filter_hash"),
    Index("idx_chat_session_bulk_lifecycle_retention", "retain_until"),
)


# ─── Unified Library Tables ─────────────────────────────────────────

library_folders = Table(
    "library_folders",
    metadata,
    Column("folder_id", String, primary_key=True),
    Column("visibility_scope", String, nullable=False, server_default="user"),
    Column("owner_user_id", String),
    Column("parent_folder_id", String),
    Column("department_id", String),
    Column("folder_name", String, nullable=False),
    Column("sort_order", Integer, server_default="0"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("deleted_at", String),
    Column("lifecycle_status", String, nullable=False, server_default="active"),
    Column("lifecycle_history_json", Text, nullable=False, server_default="[]"),
    Index("idx_library_folders_owner", "visibility_scope", "owner_user_id"),
)


# ─── Skill Regression Suite Tables ───────────────────────────────────

skill_regression_suites = Table(
    "skill_regression_suites",
    metadata,
    Column("suite_id", String, primary_key=True),
    Column("skill_id", String, ForeignKey("skills.skill_id", ondelete="CASCADE"), nullable=False),
    Column("archetype", String(40), nullable=False),
    Column("suite_name", String(160), nullable=False),
    Column("cases_json", Text, nullable=False),
    Column("is_default", Boolean, nullable=False, server_default="false"),
    Column("created_by", String),
    Column("updated_by", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_skill_regression_suites_skill", "skill_id", "archetype"),
    Index(
        "uq_skill_regression_suites_default",
        "skill_id",
        "archetype",
        unique=True,
        postgresql_where=text("is_default = true"),
    ),
)


# ─── Engine Management ───────────────────────────────────────────────

@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Get or create the SQLAlchemy engine (PostgreSQL only, psycopg v3)."""
    settings = get_settings()
    dsn = settings.pg_dsn
    # Ensure we use psycopg v3 dialect, not the legacy psycopg2
    if dsn.startswith("postgresql://"):
        dsn = dsn.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(
        dsn,
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,
        echo=False,
    )


def _seed_default_pdf_parse_strategy_setting(conn, *, default_strategy: str) -> None:
    """Seed or upgrade only system-owned default PDF parser settings."""
    conn.execute(text(
        "INSERT INTO system_settings (setting_key, setting_value_json, updated_at) "
        "VALUES ('kb_default_pdf_parse_strategy', :val, NOW()::text) "
        "ON CONFLICT (setting_key) DO NOTHING"
    ), {"val": json.dumps(default_strategy)})
    conn.execute(text("""
        UPDATE system_settings
        SET setting_value_json = :val,
            updated_at = NOW()::text
        WHERE setting_key = 'kb_default_pdf_parse_strategy'
          AND setting_value_json IN ('"legacy"', '"adaptive"', '"opendataloader"', 'legacy', 'adaptive', 'opendataloader')
          AND updated_by IS NULL
    """), {"val": json.dumps("vlm_ocr")})
    conn.execute(text("""
        UPDATE system_settings
        SET setting_value_json = :val,
            updated_at = NOW()::text
        WHERE setting_key = 'kb_default_pdf_parse_strategy'
          AND setting_value_json IN ('"vlm_ocr"', 'vlm_ocr')
          AND updated_by IS NULL
    """), {"val": json.dumps("force_vlm_ocr")})


def _document_rag_retrieval_schema_migrations(schema_name: str) -> tuple[str, ...]:
    """Add v3 projection columns to the configured PG retrieval index.

    ``retrieval_chunks`` is owned by the retrieval adapter rather than
    SQLAlchemy metadata.  Keeping this helper here lets ``init_pg_tables``
    migrate both a fresh and an existing configured schema without importing
    or changing the live v2 reader/writer.
    """
    normalized = str(schema_name or "public").strip() or "public"
    if not (
        (normalized[0].isalpha() or normalized[0] == "_")
        and all(char.isalnum() or char == "_" for char in normalized)
    ):
        normalized = "public"
    quoted_schema = '"' + normalized.replace('"', '""') + '"'
    table_name = f"{quoted_schema}.retrieval_chunks"
    return (
        f"CREATE SCHEMA IF NOT EXISTS {quoted_schema}",
        f"""CREATE TABLE IF NOT EXISTS {table_name} (
          chunk_id TEXT PRIMARY KEY,
          source_scope TEXT NOT NULL,
          run_id TEXT,
          case_id TEXT,
          case_version INTEGER,
          doc_id TEXT,
          doc_title TEXT,
          doc_version TEXT,
          page_no INTEGER,
          paragraph_id TEXT,
          chunk_text TEXT NOT NULL,
          chunk_tsv tsvector NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS projection_id TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS structure_annotation_id TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS source_unit_id TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS semantic_parent_id TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS child_order_in_parent INTEGER",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS window_index INTEGER",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS window_count INTEGER",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS evidence_text TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS search_text TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS evidence_text_hash TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS search_text_hash TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS section_path_json JSONB",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS structure_source_kind TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lexical_analyzer_version TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS retrieval_tier TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lifecycle_identity TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lifecycle_hash TEXT",
        # The shared retrieval adapter reads these ACL, citation, and semantic
        # membership fields on every query.  Fresh isolated databases must have
        # the same columns as long-lived databases that acquired them through
        # earlier migrations; otherwise an exact active snapshot cannot be
        # exercised without weakening identity or manufacturing defaults.
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS file_id TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS folder_id TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS visibility_scope TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS owner_user_id TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lifecycle_status TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS is_searchable BOOLEAN",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS text_hash TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS projection_write_token TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS source_ref_json JSONB",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS is_citable BOOLEAN",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS semantic_unit_kind TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS semantic_builder_version TEXT",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS page_start INTEGER",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS page_end INTEGER",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS member_count INTEGER",
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS short_unit_reason TEXT",
        f"CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_doc_run_projection ON {table_name}(source_scope,doc_id,run_id,projection_id)",
        f"CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_parent ON {table_name}(projection_id,semantic_parent_id,child_order_in_parent)",
        f"CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_tier_lifecycle ON {table_name}(retrieval_tier,lifecycle_identity,lifecycle_hash)",
    )


def _ensure_kb_document_identities(conn: Any) -> None:
    """Backfill and protect every SQL insertion path in the startup transaction.

    The table lock closes the backfill/trigger installation race with writers.
    A conflicting encounter identity fails closed rather than being reassigned.
    Delete cleanup preserves the old NO ACTION source-dependency restriction.
    """
    identity_ddl = (
        """CREATE OR REPLACE FUNCTION sync_kb_document_identity()
        RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                DELETE FROM documents WHERE document_id=OLD.doc_id AND owner_kind='knowledge';
                RETURN OLD;
            END IF;
            INSERT INTO documents(document_id,owner_kind,created_by,created_at)
                VALUES (NEW.doc_id,'knowledge',NEW.owner_user_id,NEW.created_at)
                ON CONFLICT (document_id) DO NOTHING;
            IF NOT EXISTS (SELECT 1 FROM documents WHERE document_id=NEW.doc_id AND owner_kind='knowledge') THEN
                RAISE EXCEPTION 'KB document identity belongs to another owner' USING ERRCODE='23514';
            END IF;
            IF TG_OP = 'UPDATE' AND OLD.doc_id IS DISTINCT FROM NEW.doc_id THEN
                DELETE FROM documents WHERE document_id=OLD.doc_id AND owner_kind='knowledge';
            END IF;
            RETURN NEW;
        END $$""",
        """CREATE TRIGGER trg_kb_document_identity_write
        AFTER INSERT OR UPDATE OF doc_id ON kb_documents
        FOR EACH ROW EXECUTE FUNCTION sync_kb_document_identity()""",
        """CREATE TRIGGER trg_kb_document_identity_cleanup
        AFTER DELETE ON kb_documents
        FOR EACH ROW EXECUTE FUNCTION sync_kb_document_identity()""",
    )
    # Preserve the original backfill/install race protection whenever any
    # trigger/function/FK needs repair, without locking a completed schema.
    identity_ready = all(_startup_ddl_satisfied(conn, ddl) for ddl in identity_ddl)
    fk_ready = _startup_ddl_satisfied(conn, "ALTER TABLE kb_documents ALTER CONSTRAINT fk_kb_documents_document DEFERRABLE INITIALLY DEFERRED")
    if not identity_ready or not fk_ready:
        conn.execute(text("LOCK TABLE kb_documents IN SHARE ROW EXCLUSIVE MODE"))
    # Older installations acquire this library column later in init_pg_tables.
    conn.execute(text("ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS owner_user_id VARCHAR"))
    conn.execute(text("""
        INSERT INTO documents (document_id, owner_kind, created_by, created_at)
        SELECT doc_id, 'knowledge', owner_user_id, created_at FROM kb_documents
        ON CONFLICT (document_id) DO NOTHING
    """))
    conn.execute(text("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM kb_documents k JOIN documents d ON d.document_id=k.doc_id
                   WHERE d.owner_kind <> 'knowledge') THEN
            RAISE EXCEPTION 'KB document identity belongs to another owner' USING ERRCODE='23514';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='kb_documents'::regclass
                       AND conname='fk_kb_documents_document') THEN
            ALTER TABLE kb_documents ADD CONSTRAINT fk_kb_documents_document
                FOREIGN KEY (doc_id) REFERENCES documents(document_id) DEFERRABLE INITIALLY DEFERRED;
        END IF;
    END $$"""))
    # AFTER INSERT avoids orphan identities when another KB unique key causes
    # ON CONFLICT DO NOTHING. The deferred FK still enforces identity at commit.
    conn.execute(text("""ALTER TABLE kb_documents ALTER CONSTRAINT fk_kb_documents_document
        DEFERRABLE INITIALLY DEFERRED"""))
    conn.execute(text(identity_ddl[0]))
    conn.execute(text(identity_ddl[1]))
    conn.execute(text(identity_ddl[2]))


def _migrate_document_source_ownership(conn: Any) -> None:
    """Replace only the four M1 source FKs, including legacy unnamed FKs.

    Inspect by relation and column, not a guessed historical constraint name.
    All new FKs are validated; an orphan aborts the entire startup transaction.
    """
    for table in ("document_ingest_requests", "document_parse_runs",
                  "document_structure_annotations", "document_structure_repairs"):
        conn.execute(text(f"""DO $$ DECLARE old_fk record; BEGIN
            FOR old_fk IN
                SELECT conname FROM pg_constraint
                WHERE conrelid='{table}'::regclass AND contype='f'
                  AND confrelid='kb_documents'::regclass
                  AND conkey=ARRAY[(SELECT attnum FROM pg_attribute
                      WHERE attrelid='{table}'::regclass AND attname='source_document_id')]
            LOOP
                EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', old_fk.conname);
            END LOOP;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid='{table}'::regclass AND contype='f'
                  AND confrelid='documents'::regclass
                  AND conkey=ARRAY[(SELECT attnum FROM pg_attribute
                      WHERE attrelid='{table}'::regclass AND attname='source_document_id')]) THEN
                ALTER TABLE {table} ADD CONSTRAINT fk_{table}_source_document
                    FOREIGN KEY (source_document_id) REFERENCES documents(document_id);
            END IF;
        END $$"""))


_ADD_COLUMN_DDL = re.compile(
    r'^ALTER\s+TABLE\s+((?:"[A-Za-z_]\w*"|[A-Za-z_]\w*)(?:\.(?:"[A-Za-z_]\w*"|[A-Za-z_]\w*))?)\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+(\w+)\b',
    re.IGNORECASE,
)
_CREATE_INDEX_DDL = re.compile(
    r'^CREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+(\w+)\s+ON\s+((?:"[A-Za-z_]\w*"|[A-Za-z_]\w*)(?:\.(?:"[A-Za-z_]\w*"|[A-Za-z_]\w*))?)(?=\s|\()',
    re.IGNORECASE,
)


def _schema_object_exists(conn: Any, kind: str, relation: str, name: str) -> bool:
    if kind == "nullable":
        return bool(conn.execute(text("""
            SELECT 1 FROM pg_attribute
            WHERE attrelid = to_regclass(:relation) AND attname = :name
              AND attnum > 0 AND NOT attisdropped AND NOT attnotnull
        """), {"relation": relation, "name": name}).scalar())
    if kind == "column":
        return bool(conn.execute(text("""
            SELECT 1 FROM pg_attribute
            WHERE attrelid = to_regclass(:relation) AND attname = :name
              AND attnum > 0 AND NOT attisdropped
        """), {"relation": relation, "name": name}).scalar())
    if kind == "index":
        return bool(conn.execute(text("""
            SELECT 1 FROM pg_class
            WHERE oid = to_regclass(:name) AND relkind IN ('i', 'I')
        """), {"name": name}).scalar())
    if kind == "constraint":
        return bool(conn.execute(text("""
            SELECT 1 FROM pg_constraint
            WHERE conrelid = to_regclass(:relation) AND conname = :name
        """), {"relation": relation, "name": name}).scalar())
    if kind == "validated_constraint":
        return bool(conn.execute(text("""
            SELECT 1 FROM pg_constraint
            WHERE conrelid = to_regclass(:relation) AND conname = :name AND convalidated
        """), {"relation": relation, "name": name}).scalar())
    raise ValueError(f"Unsupported schema object kind: {kind}")


def _ensure_schema_ddl(conn: Any, sql: str, *, kind: str, relation: str, name: str) -> None:
    """Avoid table locks for existing objects; bound lock waits for missing ones.

    The owning startup connection supplies the timeout and transaction boundary.
    Lock conflicts abort/defer the pass rather than retrying inside a transaction.
    """
    if isinstance(conn, _StartupMigrationConnection):
        if not _schema_object_exists(conn, kind, relation, name):
            conn.execute(text(sql))
        return
    # Explicit callers own their transaction. Preserve their bounded
    # savepoint/error contract; only startup services use best-effort deferral.
    for attempt in range(1, SCHEMA_DDL_ATTEMPTS + 1):
        if _schema_object_exists(conn, kind, relation, name):
            return
        try:
            with conn.begin_nested():
                prior_timeout = conn.execute(text("SHOW lock_timeout")).scalar_one()
                conn.execute(text("SELECT set_config('lock_timeout', :timeout, true)"),
                             {"timeout": SCHEMA_DDL_LOCK_TIMEOUT})
                conn.execute(text(sql))
                conn.execute(text("SELECT set_config('lock_timeout', :timeout, true)"),
                             {"timeout": prior_timeout})
            return
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) not in ("55P03", "40P01"):
                raise
            if attempt == SCHEMA_DDL_ATTEMPTS:
                raise RuntimeError(
                    f"Schema migration could not create {kind} {relation}.{name} "
                    f"after {attempt} attempts (lock_timeout={SCHEMA_DDL_LOCK_TIMEOUT}): {exc.orig}"
                ) from exc
            time.sleep(0.1 * attempt)


def _ensure_patient_record_sourceqa_schema(conn: Any) -> None:
    # create_all(checkfirst=True) handles new tables; old trial tables only need columns.
    for name, definition in (
        ("status", "TEXT NOT NULL DEFAULT 'complete'"),
        ("attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("error_code", "TEXT"),
        ("updated_at", "TIMESTAMPTZ NOT NULL DEFAULT now()"),
        ("lease_token", "TEXT"),
        ("lease_until", "DOUBLE PRECISION NOT NULL DEFAULT 0"),
    ):
        _ensure_schema_ddl(conn, f"ALTER TABLE patient_record_sourceqa_indexes ADD COLUMN {name} {definition}",
                           kind="column", relation="patient_record_sourceqa_indexes", name=name)


def _ensure_patient_record_run_schema(conn: Any) -> None:
    # Existing rows have binding_id NOT NULL, so adding a NULL general_run_id
    # satisfies XOR without rewriting receipts or their chat identity.
    relation="patient_record_qa_runs"
    _ensure_schema_ddl(conn,"ALTER TABLE patient_record_qa_runs ADD COLUMN general_run_id VARCHAR",
                       kind="column",relation=relation,name="general_run_id")
    _ensure_schema_ddl(conn,"ALTER TABLE patient_record_qa_runs ALTER COLUMN binding_id DROP NOT NULL",
                       kind="nullable",relation=relation,name="binding_id")
    for name, definition in (
        ("fk_patient_record_qa_general_run", "FOREIGN KEY (general_run_id) REFERENCES encounter_run_bindings(run_id) ON DELETE CASCADE"),
        ("ck_patient_record_qa_consumer", "CHECK ((binding_id IS NOT NULL) <> (general_run_id IS NOT NULL))"),
    ):
        _ensure_schema_ddl(conn,f"ALTER TABLE {relation} ADD CONSTRAINT {name} {definition}",
                           kind="constraint",relation=relation,name=name)


def _execute_additive_migration(conn: Any, sql: str) -> bool:
    statement = sql.strip()
    column = _ADD_COLUMN_DDL.match(statement)
    if column:
        _ensure_schema_ddl(conn, sql, kind="column", relation=column[1], name=column[2])
        return True
    index = _CREATE_INDEX_DDL.match(statement)
    if index:
        table = index[2]
        schema = table.rsplit(".", 1)[0] if "." in table else ""
        index_name = f"{schema}.{index[1]}" if schema else index[1]
        _ensure_schema_ddl(conn, sql, kind="index", relation=table, name=index_name)
        return True
    return False


# PostgreSQL 16 canonical definitions of the existing migration targets.
# Exact comparison preserves the old replacement semantics (including drift),
# while avoiding DROP/ADD on a schema already at the target.
_STARTUP_CONSTRAINT_TARGETS = {
    ('skills', 'ck_skills_execution_profile'): "CHECK ((((execution_profile)::text = 'general_flexible'::text) OR ((status)::text = 'archived'::text))) NOT VALID",
    ('chat_agent_turns', 'ck_chat_agent_turn_runtime_identity'): ' '.join("""CHECK ((((state)::text = ANY ((ARRAY['accepted'::character varying, 'provisioning'::character
        varying])::text[])) OR ((runtime_session_id IS NOT NULL) AND (runtime_run_id IS NOT NULL)) OR
        ((runtime_session_id IS NOT NULL) AND (runtime_run_id IS NULL) AND COALESCE(((((dispatch_context_json
        -> 'source_qa'::text) ->> 'version'::text) = ANY (ARRAY['source-qa/v1'::text, 'source-qa/v2'::text]))
        AND (((dispatch_context_json -> 'source_qa'::text) ->> 'allowed_effect'::text) = 'read_text'::text)
        AND (((dispatch_context_json -> 'source_qa'::text) ->> 'chat_session_id'::text) =
        (chat_session_id)::text) AND (length(((dispatch_context_json -> 'source_qa'::text) ->> 'hash'::text))
        = 64) AND (((dispatch_context_json -> 'source_qa_execution'::text) ->> 'token'::text) ~
        '^[0-9a-f-]{36}$'::text)), false))))""".split()),
    ('skill_regression_suites', 'ck_skill_regression_suites_archetype'): "CHECK (((archetype)::text = ANY ((ARRAY['decision_tree'::character varying, 'weighted_scoring'::character varying])::text[])))",
    ('qc_run', 'qc_run_review_run_id_fkey'): 'FOREIGN KEY (review_run_id) REFERENCES review_runs(run_id) ON DELETE CASCADE',
    ('review_runs', 'ck_review_runs_status'): ' '.join("""CHECK (((status)::text = ANY ((ARRAY['enqueueing'::character varying, 'queued'::character varying,
        'running'::character varying, 'success'::character varying, 'failed'::character varying,
        'cancelled'::character varying, 'blocked'::character varying, 'partial_failed'::character
        varying])::text[])))""".split()),
    ('document_parse_runs', 'ck_document_parse_runs_status'): "CHECK (((parse_status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying, 'success'::character varying, 'partial'::character varying, 'failed'::character varying])::text[])))",
    ('document_distillation_remediation_cases', 'ck_document_distillation_remediation_status'): "CHECK (((status)::text = ANY ((ARRAY['reported'::character varying, 'triaged'::character varying, 'deferred_for_repair'::character varying, 'dismissed'::character varying, 'blocked'::character varying, 'resolved'::character varying])::text[])))",
    ('document_ingest_requests', 'ck_document_ingest_requests_operation'): "CHECK (((operation_kind)::text = ANY ((ARRAY['ensure'::character varying, 'reparse'::character varying, 'projection_repair'::character varying, 'structure_repair'::character varying, 'migration'::character varying])::text[])))",
}


# pg_get_viewdef on PostgreSQL 16, from the unchanged canonical SELECTs below.
_STARTUP_VIEW_TARGET_HASHES = {
    'case_skill_run': '46ca7b12b939682bbcddf3aa932877d64ec49c3f2b599bb2086b44eb16f930c6',
    'production_skill_runs_view': '8db228729fe13304f1306bc1f3b238a4ee26fac6e23c35f5078c31a180cce12a',
    'skill_runs_view': 'c73abb80a2404e7f84520bcaef5c643c2eb151986dd50c666fc59790eaacee00',
    'visible_skill_versions': 'fd72f6b2d865308b33da2160423e43841fc5ee0af29b52c35c9a9eed140ca9db',
}


def _startup_view_matches(conn, name):
    definition = conn.execute(text("""SELECT pg_get_viewdef(oid) FROM pg_class
        WHERE oid=to_regclass(:name) AND relkind='v'"""), {'name': name}).scalar()
    return definition is not None and hashlib.sha256(definition.encode()).hexdigest() == _STARTUP_VIEW_TARGET_HASHES[name]


def _normalize_startup_constraint(definition):
    # VARCHAR and TEXT legacy columns produce the same check with different
    # redundant casts. Normalize those casts only; preserve logical grouping.
    definition = definition.replace('::character varying', '::text')
    definition = re.sub(r'\((\w+)\)::text', r'\1', definition)
    return re.sub(r'\(\((ARRAY\[[^\]]+\])\)::text\[\]\)', r'(\1)', definition)


def _startup_constraint_matches(conn, relation, name):
    target = _STARTUP_CONSTRAINT_TARGETS[(relation, name)]
    current = conn.execute(text("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid=to_regclass(:relation) AND conname=:name"""),
        {'relation': relation, 'name': name}).scalar()
    return current is not None and _normalize_startup_constraint(current) == _normalize_startup_constraint(target)


def _startup_ddl_satisfied(conn: Any, sql: str) -> bool:
    """Catalog checks for the direct DDL forms used by startup migrations."""
    statement = sql.strip().rstrip(';')
    match = _ADD_COLUMN_DDL.match(statement)
    if match:
        return _schema_object_exists(conn, "column", match[1], match[2])
    match = _CREATE_INDEX_DDL.match(statement)
    if match:
        schema = match[2].rsplit('.', 1)[0] + '.' if '.' in match[2] else ''
        return _schema_object_exists(conn, "index", match[2], schema + match[1])
    match = re.fullmatch(r'ALTER\s+TABLE\s+(\w+)\s+ALTER\s+COLUMN\s+(\w+)\s+(.*)', statement, re.I | re.S)
    if match:
        relation, column, action = match.groups()
        row = conn.execute(text("""SELECT a.attnotnull, format_type(a.atttypid,a.atttypmod) AS type,
            pg_get_expr(d.adbin,d.adrelid) AS default_expr
            FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
            WHERE a.attrelid=to_regclass(:relation) AND a.attname=:column AND NOT a.attisdropped"""),
            {"relation": relation, "column": column}).mappings().first()
        if not row:
            return False
        action = ' '.join(action.split())
        upper = action.upper()
        if upper in ('SET NOT NULL', 'DROP NOT NULL'):
            return row['attnotnull'] == (upper == 'SET NOT NULL')
        if upper == 'DROP DEFAULT':
            return row['default_expr'] is None
        if upper.startswith('SET DEFAULT '):
            # PostgreSQL annotates literal defaults with the column's type.
            current = re.sub(r'::(?:character varying|text|boolean)$', '', row['default_expr'] or '', flags=re.I)
            expected = action[len('SET DEFAULT '):]
            return current == expected if expected.startswith("'") else current.lower() == expected.lower()
        if upper.startswith('TYPE '):
            target = re.split(r'\s+USING\s+', action[5:], flags=re.I)[0]
            target = re.sub(r'^VARCHAR', 'character varying', target, flags=re.I)
            target = re.sub(r'^TIMESTAMPTZ$', 'timestamp with time zone', target, flags=re.I)
            return row['type'].lower() == target.lower()
    match = re.fullmatch(r'ALTER\s+TABLE\s+(\w+)\s+DROP\s+CONSTRAINT\s+IF\s+EXISTS\s+(\w+)', statement, re.I)
    if match:
        return not _schema_object_exists(conn, 'constraint', match[1], match[2])
    match = re.fullmatch(r'CREATE\s+SCHEMA\s+IF\s+NOT\s+EXISTS\s+("?\w+"?)', statement, re.I)
    if match:
        return bool(conn.execute(text('SELECT 1 FROM pg_namespace WHERE nspname=:name'),
                                 {'name': match[1].strip('"')}).scalar())
    match = re.fullmatch(r'CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\w+).*', statement, re.I | re.S)
    if match:
        return bool(conn.execute(text('SELECT to_regclass(:name)'), {'name': match[1]}).scalar())
    match = re.fullmatch(r'ALTER\s+TABLE\s+(\w+)\s+ALTER\s+CONSTRAINT\s+(\w+)\s+DEFERRABLE\s+INITIALLY\s+DEFERRED', statement, re.I)
    if match:
        return bool(conn.execute(text("""SELECT 1 FROM pg_constraint WHERE conrelid=to_regclass(:table)
            AND conname=:name AND condeferrable AND condeferred"""), {'table': match[1], 'name': match[2]}).scalar())
    match = re.match(r'CREATE OR REPLACE VIEW (\w+) AS\b', statement, re.I)
    if match and match[1] in _STARTUP_VIEW_TARGET_HASHES:
        return _startup_view_matches(conn, match[1])
    if statement == 'DROP VIEW IF EXISTS skill_runs_view CASCADE':
        # A view blocks a required legacy column type migration even when its
        # SELECT text matches. Inspect those base column types before skipping.
        types_ready = all(_startup_ddl_satisfied(conn, f'ALTER TABLE {table} ALTER COLUMN {column} TYPE TIMESTAMPTZ')
                          for table in ('review_runs', 'general_runs')
                          for column in ('enqueued_at', 'cancel_requested_at'))
        return types_ready and _startup_view_matches(conn, 'skill_runs_view')
    # Existing conditional DO blocks already consult catalogs before ALTER.
    # Guard the remaining unconditional constraint replacements explicitly.
    if statement.upper().startswith('DO '):
        for (relation, name) in _STARTUP_CONSTRAINT_TARGETS:
            if re.search(r'ALTER\s+TABLE\s+' + relation + r'\s+DROP\s+CONSTRAINT\s+(?:IF\s+EXISTS\s+)?' + name + r'\b', statement, re.I):
                if not _startup_constraint_matches(conn, relation, name):
                    return False
                if relation == 'document_parse_runs':
                    # This historical block also removes two old UNIQUE FKs
                    # and installs graph_status; never skip those upgrades.
                    return (not _schema_object_exists(conn, 'constraint', relation, 'uq_document_parse_runs_distillation_run')
                            and not _schema_object_exists(conn, 'constraint', relation, 'document_parse_runs_distillation_run_id_key')
                            and _schema_object_exists(conn, 'constraint', relation, 'ck_document_parse_runs_graph_status'))
                return True
    match = re.match(r'CREATE OR REPLACE FUNCTION (\w+)\(\).*?AS \$\$(.*?)\$\$', statement, re.I | re.S)
    if match:
        row = conn.execute(text("""SELECT p.prosrc,p.proconfig,p.prosecdef,l.lanname,pg_get_function_result(p.oid) AS result
            FROM pg_proc p JOIN pg_language l ON l.oid=p.prolang
            WHERE p.oid=to_regprocedure(:name)"""), {'name': match[1] + '()'}).mappings().first()
        if row:
            config = None
            if 'SET search_path FROM CURRENT' in statement:
                config = ['search_path=' + conn.execute(text('SHOW search_path')).scalar_one()]
            return (row['prosrc'].strip() == match[2].strip() and row['proconfig'] == config
                    and row['lanname'] == 'plpgsql' and row['result'] == 'trigger' and not row['prosecdef'])
    match = re.match(r'CREATE TRIGGER (\w+) .*? ON (\w+) ', ' '.join(statement.split()), re.I)
    if match:
        row = conn.execute(text("""SELECT pg_get_triggerdef(t.oid),n.nspname,t.tgenabled
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE t.tgrelid=to_regclass(:table) AND t.tgname=:name AND NOT t.tgisinternal"""),
            {'table': match[2], 'name': match[1]}).first()
        if row:
            current = row[0].replace(' ON ' + row[1] + '.', ' ON ')
            return ' '.join(current.split()) == ' '.join(statement.split()) and row[2] == 'O'
    return False


class _StartupMigrationConnection:
    """Own short migration transactions; never retain locks between statements.

    Only explicitly grouped, same-table replacements/backfills use atomic().
    A lock failure aborts this startup pass, so dependent statements cannot run
    after a missing column/constraint. Other errors still fail closed.
    """
    def __init__(self, connection: Any) -> None:
        self._connection = connection
        self._atomic_depth = 0

    def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(statement, TextClause) and not args and not kwargs:
            if _startup_ddl_satisfied(self._connection, statement.text):
                if not self._atomic_depth:
                    self._connection.commit()
                return None
        if isinstance(statement, TextClause):
            trigger = re.match(r'CREATE TRIGGER (\w+) .*? ON (\w+) ', ' '.join(statement.text.split()), re.I)
            if trigger:
                with self.atomic():
                    self._connection.execute(text(f'DROP TRIGGER IF EXISTS {trigger[1]} ON {trigger[2]}'))
                    return self._connection.execute(statement, *args, **kwargs)
        result = self._connection.execute(statement, *args, **kwargs)
        if not self._atomic_depth:
            self._connection.commit()
        return result

    @contextmanager
    def atomic(self):
        self._atomic_depth += 1
        try:
            yield self
            if self._atomic_depth == 1:
                self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise
        finally:
            self._atomic_depth -= 1

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


@contextmanager
def _startup_schema_connection(engine):
    """Serialize all initializers with a session lock surviving small commits."""
    with engine.connect() as raw:
        previous = raw.execute(text('SHOW lock_timeout')).scalar_one()
        raw.execute(text("SELECT set_config('lock_timeout', :timeout, false)"),
                    {'timeout': SCHEMA_DDL_LOCK_TIMEOUT})
        raw.commit()
        acquired = False
        try:
            raw.execute(text('SELECT pg_advisory_lock(:id)'), {'id': SCHEMA_MIGRATION_LOCK_ID})
            raw.commit()
            acquired = True
            yield _StartupMigrationConnection(raw)
        except DBAPIError as exc:
            raw.rollback()
            if getattr(exc.orig, 'sqlstate', None) not in ('55P03', '40P01'):
                raise
            logger.warning('SCHEMA_MIGRATION_DEFERRED lock_timeout=%s statement=%s: %s; retry on next startup',
                           SCHEMA_DDL_LOCK_TIMEOUT, ' '.join((exc.statement or '').split())[:240], exc.orig)
            if not acquired:
                raise
        finally:
            raw.rollback()
            try:
                if acquired:
                    raw.execute(text('SELECT pg_advisory_unlock(:id)'), {'id': SCHEMA_MIGRATION_LOCK_ID})
                raw.execute(text("SELECT set_config('lock_timeout', :timeout, false)"), {'timeout': previous})
                raw.commit()
            except BaseException:
                raw.invalidate()  # Never pool a session holding the migration lock/settings.
                raise


def _ensure_workflow_iteration_table_profile(conn):
    for name, definition in (("profile", "VARCHAR NOT NULL DEFAULT 'encounter_batch_v1'"),
                             ("item_key", "VARCHAR"), ("frozen_input_json", "TEXT"),
                             ("result_json", "TEXT"), ("cost_json", "TEXT NOT NULL DEFAULT '{}'")):
        _ensure_schema_ddl(conn, f"ALTER TABLE workflow_v2_iteration_items ADD COLUMN {name} {definition}",
                           kind="column", relation="workflow_v2_iteration_items", name=name)
    conn.execute(text("ALTER TABLE workflow_v2_iteration_items ALTER COLUMN encounter_id DROP NOT NULL"))
    conn.execute(text("ALTER TABLE workflow_v2_iteration_items ALTER COLUMN version_id DROP NOT NULL"))
    # Remove only the legacy index-bound check; preserve every other constraint.
    rows = conn.execute(text("""SELECT conname FROM pg_constraint WHERE conrelid='workflow_v2_iteration_items'::regclass
        AND contype='c' AND pg_get_constraintdef(oid) LIKE '%item_index%'
        AND pg_get_constraintdef(oid) LIKE '%50%'
        AND pg_get_constraintdef(oid) NOT LIKE '%profile%'""")).fetchall()
    for row in rows:
        name = row[0].replace('"', '""')
        conn.execute(text(f'ALTER TABLE workflow_v2_iteration_items DROP CONSTRAINT "{name}"'))
    # Replace the named profile check when retired profiles remain.
    # NOT VALID enforces future writes without scanning historical runs.
    old = conn.execute(text("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid='workflow_v2_iteration_items'::regclass AND conname='workflow_iteration_profile_check'""")).fetchone()
    # pg_get_constraintdef normalizes to "(item_index < N)"; the parentheses keep
    # the batch bound from matching the packet profile's "< 10000".
    if old and ('ppi_table_review/' in old[0] or 'record_per_object/v1' not in old[0] or 'document_sections/v1' not in old[0] or 'object_scope/v1' not in old[0] or 'per_check_packet/v2' not in old[0] or 'narrative_prepare/v1' not in old[0]
                or f'(item_index < {BATCH_OBJECT_MAX})' not in old[0]
                or "profile)::text = 'user_table_review/v1'::text" not in old[0]):
        conn.execute(text('ALTER TABLE workflow_v2_iteration_items DROP CONSTRAINT workflow_iteration_profile_check'))
    _ensure_schema_ddl(conn, "ALTER TABLE workflow_v2_iteration_items ADD CONSTRAINT workflow_iteration_profile_check"
        f" CHECK ({_WORKFLOW_ITERATION_PROFILE_CHECK}) NOT VALID",
        kind="constraint", relation="workflow_v2_iteration_items", name="workflow_iteration_profile_check")


def _ensure_terminology_storage(conn: Any) -> None:
    """Expand-only S2 startup DDL; retained releases cannot be overwritten."""
    conn.execute(text("""CREATE OR REPLACE FUNCTION terminology_release_immutable()
        RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
          RAISE EXCEPTION 'terminology_release_immutable' USING ERRCODE='55000';
        END $$"""))
    for name, event, level in (
        ("terminology_release_no_mutation", "UPDATE OR DELETE", "ROW"),
        ("terminology_release_no_truncate", "TRUNCATE", "STATEMENT"),
    ):
        conn.execute(text(f"""DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='{name}'
                         AND tgrelid='terminology_releases'::regclass) THEN
            CREATE TRIGGER {name} BEFORE {event} ON terminology_releases
              FOR EACH {level} EXECUTE FUNCTION terminology_release_immutable();
          END IF;
        END $$"""))
    # Import only the reviewed seed. Repeated startup preserves every existing
    # draft and active pointer, including an explicitly selected newer base.
    from app.services.terminology_store import public_seed_record
    values = public_seed_record()
    conn.execute(text("""INSERT INTO terminology_scopes
      (scope_id,kind,draft_json,revision,updated_by,updated_at)
      VALUES ('public','public',CAST(:draft AS jsonb),1,'approved-seed',:now)
      ON CONFLICT(scope_id) DO NOTHING"""), values)
    conn.execute(text("""INSERT INTO terminology_releases
      (release_id,scope_id,schema_version,matcher_version,effective_payload_json,
       content_hash,draft_hash,published_by,published_at)
      VALUES (:release_id,'public',:schema_version,:matcher_version,CAST(:payload AS jsonb),
              :content_hash,:draft_hash,'approved-seed',:now)
      ON CONFLICT(scope_id,draft_hash) DO NOTHING"""), values)
    conn.execute(text("""UPDATE terminology_scopes SET active_release_id=:release_id
      WHERE scope_id='public' AND active_release_id IS NULL"""), values)


# Colleague-owned source rows: only the development loader writes these tables.
mda_medcase_info = Table(
    "mda_medcase_info", metadata,
    Column("id", String(40), primary_key=True), Column("userid", String(40)),
    Column("platform_user_id", UUID), Column("instid", String(40)),
    Column("patient_code", String(50)), Column("patient_name", String(100)),
    Column("visit_type", Integer, nullable=False, server_default="1"),
    Column("visit_number", String(100)), Column("visit_date", Date),
    Column("mc_code", String(40)), Column("note", String(100)),
    Column("created_at", DateTime(timezone=True)), Column("updated_at", DateTime(timezone=True)),
)
mda_medcase_data = Table(
    "mda_medcase_data", metadata,
    Column("id", String(36), primary_key=True), Column("mcid", String(40), nullable=False),
    Column("data_source", String(50), nullable=False), Column("data_type", String(50), nullable=False),
    Column("visit_date", Date), Column("keywords", ARRAY(Text), server_default="{}"),
    Column("data_json", JSONB), Column("data_content", Text, nullable=False),
    Column("reference_source", String(200)), Column("header_content", Text), Column("embedding_content", Text),
    Column("created_at", DateTime(timezone=True)), Column("updated_at", DateTime(timezone=True)),
    Index("idx_mda_medcase_data_mcid", "mcid"),
)
patient_record_snapshot_imports = Table(
    "patient_record_snapshot_imports", metadata,
    Column("operation_id", String, primary_key=True), Column("actor_id", String, nullable=False),
    Column("trigger", String, nullable=False, server_default="his_read"),
    Column("kind", String, nullable=False, server_default="mda_medcase"),
    Column("idempotency_key", String, nullable=False), Column("request_hash", String),
    Column("started_at", String, nullable=False), Column("completed_at", String),
    Column("status", String, nullable=False), Column("error_code", String),
    Column("version_id", String, ForeignKey("encounter_versions.version_id")),
    Column("source_identity_json", JSONB, nullable=False, server_default="{}"),
    Column("lease_token", String), Column("lease_until", Float, nullable=False, server_default="0"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    UniqueConstraint("actor_id", "idempotency_key", name="uq_snapshot_import_idempotency"),
    CheckConstraint("status IN ('started','queued','running','succeeded','failed')", name="ck_snapshot_import_status"),
    CheckConstraint("trigger='his_read' AND kind='mda_medcase' AND attempts>=0", name="ck_snapshot_import_kind"),
    Index("idx_snapshot_import_dispatch", "actor_id", "status", "started_at"),
)


# Same layout as the colleague platform; its FKs to profiles(user_id) are omitted
# because this platform's users.user_id is free text, not a uuid.
mda_medcase_my = Table(
    "mda_medcase_my", metadata,
    Column("id", String(40), primary_key=True), Column("userid", String(40), primary_key=True),
    Column("created_at", DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")),
    Column("updated_at", DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")),
    Column("mc_code", String(40)), Column("platform_user_id", UUID),
    Index("idx_mda_medcase_my_mc_code", "mc_code"), Index("idx_mda_medcase_my_updated_at", "updated_at"),
    Index("idx_mda_medcase_my_userid", "userid"),
    Index("idx_medcase_my_platform_user_case", "platform_user_id", "id"),
)
mda_medcase_result = Table(
    "mda_medcase_result", metadata,
    Column("id", String(40), primary_key=True), Column("mcid", String(100)), Column("agent_id", String(40)),
    # summary=患者综合报告（批量任务汇总节点写入）；item=单项智能体报告（单项运行完成时转存）。
    Column("report_kind", String(20), nullable=False, server_default="summary"),
    Column("title", String(50), nullable=False), Column("content_size", Integer), Column("content", Text),
    # 审核状态：0=草稿（AI 原文），1=已审核（药师发布）。正文仍是 AI 原文，药师改过的存 reviewed_content。
    Column("status", Integer, server_default="0"),
    Column("reviewed_content", Text),
    # 引用来源映射（{id:{source_kind,document_name,page_no,quote,...}}），由报告落库时从
    # 对应 run 的 author_result.refs 写入，供报告页渲染可点击引用；与版式无关。
    Column("sources_json", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # 报告备注：报告页表格行内编辑的自由文本，与 AI 正文/药师审核内容无关。
    Column("remark", Text, nullable=False, server_default=""),
    Column("created_at", DateTime, server_default=text("now()")),
    Column("updated_at", DateTime, server_default=text("now()")),
    Column("created_by", String(40)),
    Column("job_id", String(40), server_default=""), Column("job_item_id", String(40), server_default=""),
    Column("kg", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Index("idx_batch_report_lookup", "job_id", "job_item_id", "mcid", "agent_id"),
    Index("idx_mda_medcase_result_agent", "agent_id"),
    Index("idx_mda_medcase_result_created", text("created_at DESC")),
    Index("idx_mda_medcase_result_created_by", "created_by", text("created_at DESC")),
    Index("idx_mda_medcase_result_mcid", "mcid"),
)
medcase_user_categories = Table(
    "medcase_user_categories", metadata,
    Column("id", UUID, primary_key=True), Column("user_id", Text, nullable=False),
    Column("name", String(100), nullable=False), Column("parent_id", UUID),
    Column("sort_order", Integer, nullable=False, server_default="0"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("user_id", "id", name="medcase_user_categories_user_id_id_key"),
    ForeignKeyConstraint(["user_id", "parent_id"], ["medcase_user_categories.user_id", "medcase_user_categories.id"],
                         ondelete="CASCADE", name="medcase_user_categories_user_id_parent_id_fkey"),
    CheckConstraint("parent_id IS DISTINCT FROM id", name="medcase_user_categories_check"),
    CheckConstraint("length(btrim(name)) > 0", name="medcase_user_categories_name_check"),
    Index("idx_medcase_categories_parent", "user_id", "parent_id"),
)
medcase_user_category_links = Table(
    "medcase_user_category_links", metadata,
    Column("user_id", Text, primary_key=True), Column("category_id", UUID, primary_key=True),
    Column("medcase_id", String(40), ForeignKey("mda_medcase_info.id", ondelete="CASCADE",
                                                name="medcase_user_category_links_medcase_id_fkey"), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    ForeignKeyConstraint(["user_id", "category_id"], ["medcase_user_categories.user_id", "medcase_user_categories.id"],
                         ondelete="CASCADE", name="medcase_user_category_links_user_id_category_id_fkey"),
    Index("idx_medcase_category_case", "user_id", "medcase_id"),
)
# Colleague-platform layout; agent_id holds a skill_id here. type 0 = normal group,
# 100 = temporary single-agent group created by batch jobs. Deletion is soft.
mda_agent_groups = Table(
    "mda_agent_groups", metadata,
    Column("id", String(40), primary_key=True), Column("name", String(255), nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    Column("status", Integer, nullable=False, server_default="1"),
    Column("type", Integer, nullable=False, server_default="0"),
    Column("level", Integer, nullable=False, server_default="1"),
    Column("sort_order", Integer, nullable=False, server_default="0"),
    Column("created_by", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("deleted_at", DateTime(timezone=True)),
    Index("idx_agent_groups_owner", "created_by", text("created_at DESC")),
)
mda_agent_group_members = Table(
    "mda_agent_group_members", metadata,
    Column("group_id", String(40), ForeignKey("mda_agent_groups.id"), primary_key=True),
    Column("agent_id", String, primary_key=True),
    Column("idx", Integer, nullable=False, server_default="0"),
    Column("created_by", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
)
# Batch jobs: medcases x group members. An item's result_id is the skill run it launched;
# a patient's report_id is its summary row in mda_medcase_result (agent_id='all').
batch_jobs = Table(
    "batch_jobs", metadata,
    Column("id", String(40), primary_key=True), Column("job_name", String(255), nullable=False),
    Column("status", String(20), nullable=False, server_default="待处理"),
    Column("group_id", String(40), nullable=False), Column("group_name", String(255), nullable=False),
    Column("patient_ids", JSONB, nullable=False),
    Column("concurrency", Integer, nullable=False),
    Column("total_count", Integer, nullable=False),
    Column("success_count", Integer, nullable=False, server_default="0"),
    Column("failed_count", Integer, nullable=False, server_default="0"),
    Column("skipped_count", Integer, nullable=False, server_default="0"),
    Column("progress", Numeric(5, 2), nullable=False, server_default="0"),
    Column("scheduled_at", DateTime(timezone=True)),
    Column("is_scheduled", Boolean, nullable=False, server_default=text("false")),
    Column("started_at", DateTime(timezone=True)), Column("completed_at", DateTime(timezone=True)),
    Column("error_msg", Text), Column("created_by", String, nullable=False),
    Column("request_id", String(80), nullable=False), Column("request_hash", String(64), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("created_by", "request_id", name="batch_jobs_created_by_request_id_key"),
    CheckConstraint("concurrency BETWEEN 1 AND 10", name="batch_jobs_concurrency_check"),
    Index("idx_batch_jobs_owner", "created_by", text("created_at DESC")),
    Index("idx_batch_jobs_due", "status", "scheduled_at"),
)
batch_job_patients = Table(
    "batch_job_patients", metadata,
    Column("id", String(40), primary_key=True),
    Column("job_id", String(40), ForeignKey("batch_jobs.id"), nullable=False),
    Column("patient_id", String(40), nullable=False), Column("patient_name", Text), Column("patient_code", Text),
    Column("report_id", String(40), nullable=False),
    Column("status", String(20), nullable=False, server_default="待处理"), Column("error_msg", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("completed_at", DateTime(timezone=True)),
    UniqueConstraint("job_id", "patient_id", name="batch_job_patients_job_id_patient_id_key"),
)
batch_job_items = Table(
    "batch_job_items", metadata,
    Column("id", String(40), primary_key=True),
    Column("job_id", String(40), ForeignKey("batch_jobs.id"), nullable=False),
    Column("patient_id", String(40), nullable=False), Column("patient_name", Text), Column("patient_code", Text),
    Column("agent_id", String, nullable=False), Column("agent_name", Text, nullable=False),
    Column("idx", Integer, nullable=False),
    Column("status", String(20), nullable=False, server_default="待处理"),
    Column("result_id", String), Column("retry_count", Integer, nullable=False, server_default="0"),
    Column("started_at", DateTime(timezone=True)), Column("completed_at", DateTime(timezone=True)),
    Column("duration", Integer), Column("error_msg", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("job_id", "patient_id", "agent_id", name="batch_job_items_job_id_patient_id_agent_id_key"),
    Index("idx_batch_items_dispatch", "job_id", "status"),
)
batch_job_summary_nodes = Table(
    "batch_job_summary_nodes", metadata,
    Column("id", String(40), primary_key=True),
    Column("job_id", String(40), ForeignKey("batch_jobs.id"), nullable=False),
    Column("patient_record_id", String(40), ForeignKey("batch_job_patients.id"), nullable=False),
    Column("stage", String(10), nullable=False), Column("level", Integer, nullable=False),
    Column("sequence", Integer, nullable=False), Column("inputs", JSONB, nullable=False), Column("content", Text),
    Column("status", String(20), nullable=False, server_default="待处理"),
    Column("retry_count", Integer, nullable=False, server_default="0"),
    Column("next_retry_at", DateTime(timezone=True)), Column("lease_until", DateTime(timezone=True)),
    Column("execution_token", String(40)),
    Column("started_at", DateTime(timezone=True)), Column("completed_at", DateTime(timezone=True)),
    Column("error_msg", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("patient_record_id", "level", "sequence",
                     name="batch_job_summary_nodes_patient_record_id_level_sequence_key"),
    Index("idx_batch_nodes_dispatch", "job_id", "status", "lease_until"),
)
# 任务中心（协作任务）：任务 → 执行人 → 产物。状态码存英文，中文只在界面展示。
# org_id/assignee_org_id 预留给后续组织模型，本仓库当前没有组织表，一律留空。
org_tasks = Table(
    "org_tasks", metadata,
    Column("id", String(40), primary_key=True), Column("org_id", String(40)),
    Column("title", String(255), nullable=False), Column("content", Text, nullable=False, server_default=""),
    Column("status", String(20), nullable=False, server_default="pending"),
    Column("priority", Integer, nullable=False, server_default="1"),
    Column("creator_id", String(40), nullable=False),
    Column("due_at", DateTime(timezone=True)),
    Column("assignee_total", Integer, nullable=False, server_default="0"),
    Column("assignee_done", Integer, nullable=False, server_default="0"),
    Column("submission_total", Integer, nullable=False, server_default="0"),
    Column("last_activity_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("completed_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("status IN ('pending','in_progress','submitted','completed','cancelled')",
                    name="org_tasks_status_check"),
    Index("idx_org_tasks_creator", "creator_id", text("created_at DESC")),
    Index("idx_org_tasks_open", "status", text("due_at")),
)
org_task_assignees = Table(
    "org_task_assignees", metadata,
    Column("id", String(40), primary_key=True),
    Column("task_id", String(40), ForeignKey("org_tasks.id", ondelete="CASCADE"), nullable=False),
    Column("assignee_id", String(40), nullable=False), Column("assignee_org_id", String(40)),
    Column("status", String(20), nullable=False, server_default="pending"),
    Column("submission_count", Integer, nullable=False, server_default="0"),
    Column("accepted_at", DateTime(timezone=True)), Column("last_submitted_at", DateTime(timezone=True)),
    Column("completed_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("task_id", "assignee_id", name="org_task_assignees_task_id_assignee_id_key"),
    CheckConstraint("status IN ('pending','in_progress','submitted','completed')",
                    name="org_task_assignees_status_check"),
    Index("idx_org_task_assignees_user", "assignee_id", "status"),
)
org_task_submissions = Table(
    "org_task_submissions", metadata,
    Column("id", String(40), primary_key=True),
    Column("task_id", String(40), ForeignKey("org_tasks.id", ondelete="CASCADE"), nullable=False),
    Column("assignee_id", String(40), nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("content", Text, nullable=False, server_default=""),
    Column("attachments", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("review_status", String(20), nullable=False, server_default="pending"),
    Column("review_comment", Text, nullable=False, server_default=""),
    Column("reviewed_by", String(40)), Column("reviewed_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("review_status IN ('pending','approved','rejected')",
                    name="org_task_submissions_review_status_check"),
    Index("idx_org_task_submissions_task", "task_id", text("created_at DESC")),
)
MEDCASE_FUNCTION_DDL = (
    """CREATE OR REPLACE FUNCTION resolve_medcase_platform_user(external_id text)
    RETURNS uuid LANGUAGE sql STABLE SET search_path FROM CURRENT AS $$
        SELECT CASE WHEN count(*)=1 THEN min(u.medcase_platform_user_id::text)::uuid END
        FROM users u WHERE NULLIF(btrim(external_id), '') IS NOT NULL
        AND (u.user_id = btrim(external_id) OR NULLIF(btrim(u.med_ext_id), '') = btrim(external_id))
    $$""",
    """CREATE OR REPLACE FUNCTION sync_medcase_my()
    RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    BEGIN
        IF NEW.userid IS NOT NULL THEN
            INSERT INTO mda_medcase_my(id, userid, platform_user_id, mc_code, created_at, updated_at)
            VALUES(NEW.id, NEW.userid, resolve_medcase_platform_user(NEW.userid), NEW.mc_code,
                COALESCE(NEW.created_at, CURRENT_TIMESTAMP), CURRENT_TIMESTAMP)
            ON CONFLICT(id, userid) DO UPDATE SET mc_code=EXCLUDED.mc_code,
                platform_user_id=COALESCE(mda_medcase_my.platform_user_id, EXCLUDED.platform_user_id),
                updated_at=CURRENT_TIMESTAMP;
        END IF;
        RETURN NEW;
    END $$""",
    """CREATE OR REPLACE FUNCTION delete_medcase_my()
    RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    BEGIN
        DELETE FROM mda_medcase_data WHERE mcid = OLD.id;
        DELETE FROM mda_medcase_my WHERE id = OLD.id;
        RETURN OLD;
    END $$""",
    """CREATE TRIGGER trg_mda_medcase_info_sync
    AFTER INSERT OR UPDATE OF userid, mc_code ON mda_medcase_info
    FOR EACH ROW EXECUTE FUNCTION sync_medcase_my()""",
    """CREATE TRIGGER trg_mda_medcase_info_delete
    AFTER DELETE ON mda_medcase_info
    FOR EACH ROW EXECUTE FUNCTION delete_medcase_my()""",
)

medcase_auto_read_jobs = Table(
    "medcase_auto_read_jobs", metadata,
    Column("job_id", String, primary_key=True),
    Column("submission_id", String, nullable=False),
    Column("actor_id", String, nullable=False),
    Column("ext_user_id", String, nullable=False),
    Column("platform_owner_id", String, nullable=False),
    Column("inst_id", String, nullable=False),
    Column("api_url", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("mc_code", String, nullable=False),
    Column("batch_id", String), Column("remote_task_id", String),
    Column("remote_status", String), Column("source_record_id", String), Column("source_mc_code", String),
    Column("source_identity_verified", Boolean, nullable=False, server_default="false"),
    Column("is_batch", Boolean, nullable=False, server_default="false"),
    Column("interruption_count", Integer, nullable=False, server_default="0"),
    Column("progress_at", Float, nullable=False, server_default="0"),
    Column("progress_signature", Text), Column("manual_confirmation_id", String),
    Column("operation_id", String), Column("version_id", String), Column("encounter_id", String),
    Column("status", String, nullable=False, server_default="submitting"),
    Column("error_code", String),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("next_attempt_at", Float, nullable=False, server_default="0"),
    Column("lease_token", String), Column("lease_until", Float, nullable=False, server_default="0"),
    Column("discovery_page", Integer, nullable=False, server_default="1"),
    Column("created_at", String, nullable=False), Column("updated_at", String, nullable=False),
    UniqueConstraint("submission_id", "mc_code", name="uq_medcase_auto_read_submission"),
    UniqueConstraint("actor_id", "kind", "remote_task_id", name="uq_medcase_auto_read_remote"),
    CheckConstraint("kind IN ('inpatient','discharged','manual')", name="ck_medcase_auto_read_kind"),
    CheckConstraint("status IN ('submitting','submission_unknown','waiting_remote','waiting_source',"
                    "'queued','running','processing','succeeded','needs_manual','failed','import_failed','cancelled')",
                    name="ck_medcase_auto_read_status"),
    Index("idx_medcase_auto_read_dispatch", "status", "next_attempt_at"),
    Index("idx_medcase_auto_read_owner", "actor_id", "kind", "remote_task_id"),
)

user_filex_bindings = Table(
    "user_filex_bindings",
    metadata,
    Column("user_id", String, ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True),
    Column("filex_user_id", BigInteger, nullable=False),
    Column("filex_token_id", BigInteger),
    Column("encrypted_token", Text, nullable=False),
)

# ─── 药库管理（药房基础数据 / 近效期分析）──────────────────────────
pharmacy_rooms = Table(
    "pharmacy_rooms", metadata,
    Column("room_id", String(40), primary_key=True),
    Column("name", String(128), nullable=False),
    Column("manager_user_id", String(40)),
    Column("senior_manager_user_id", String(40)),
    Column("is_active", Boolean, nullable=False, server_default="true"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    UniqueConstraint("name", name="uq_pharmacy_rooms_name"),
)
pharmacy_reports = Table(
    "pharmacy_reports", metadata,
    Column("report_id", String(40), primary_key=True),
    Column("title", String(200), nullable=False),
    Column("created_by", String(40), nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_pharmacy_reports_created", text("created_at DESC")),
)
pharmacy_report_uploads = Table(
    "pharmacy_report_uploads", metadata,
    Column("upload_id", String(40), primary_key=True),
    Column("report_id", String(40),
           ForeignKey("pharmacy_reports.report_id", ondelete="CASCADE"), nullable=False),
    Column("room_id", String(40)),
    Column("kind", String(20), nullable=False),
    Column("file_name", String(255), nullable=False),
    Column("row_count", Integer, nullable=False, server_default="0"),
    Column("created_at", String, nullable=False),
    CheckConstraint("kind IN ('stock','consumption','trace')", name="ck_pharmacy_upload_kind"),
    Index("idx_pharmacy_uploads_report", "report_id"),
)
pharmacy_report_rows = Table(
    "pharmacy_report_rows", metadata,
    Column("row_id", String(40), primary_key=True),
    Column("report_id", String(40),
           ForeignKey("pharmacy_reports.report_id", ondelete="CASCADE"), nullable=False),
    Column("upload_id", String(40),
           ForeignKey("pharmacy_report_uploads.upload_id", ondelete="CASCADE"), nullable=False),
    Column("room_id", String(40)),
    Column("kind", String(20), nullable=False),
    Column("drug_name", String(255), nullable=False, server_default=""),
    Column("spec", String(255), nullable=False, server_default=""),
    Column("unit", String(64), nullable=False, server_default=""),
    Column("qty", Float, nullable=False, server_default="0"),
    Column("expiry_date", String(20)),
    Column("batch_no", String(120)),
    Column("payload", JSONB, nullable=False, server_default="{}"),
    CheckConstraint("kind IN ('stock','consumption','trace')", name="ck_pharmacy_row_kind"),
    Index("idx_pharmacy_rows_report", "report_id", "room_id"),
)

MEDCASE_OWNER_EXPR = ("(CASE WHEN {col} ~* '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$' "
                      "THEN {col}::uuid ELSE md5('yxdp2-eryuan:medcase:v1:' || {col})::uuid END)")
USERS_MEDCASE_OWNER_FUNCTION = (
    """CREATE OR REPLACE FUNCTION set_users_medcase_platform_user()
    RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    BEGIN
        NEW.medcase_platform_user_id := """ + MEDCASE_OWNER_EXPR.format(col="NEW.user_id") + """;
        RETURN NEW;
    END $$"""
)


def _ensure_hospital_schema(conn: Any) -> None:
    for table, name, definition in (
        ("users", "med_ext_id", "VARCHAR(40)"),
        # Plain column kept equal to the derivation by a BEFORE trigger (below), not a
        # GENERATED column: mainline code and fixtures that copy whole users rows
        # (INSERT INTO users SELECT ...) must keep working.
        ("users", "medcase_platform_user_id", "UUID"),
        ("mda_medcase_info", "platform_user_id", "UUID"),
        ("skills", "seq", "INTEGER"),
        ("skills", "tag", "TEXT NOT NULL DEFAULT ''"),
        ("chat_patient_record_bindings", "medcase_id", "VARCHAR(40)"),
    ):
        _ensure_schema_ddl(conn, f"ALTER TABLE {table} ADD COLUMN {name} {definition}",
                           kind="column", relation=table, name=name)
    generated = conn.execute(text("""SELECT attgenerated FROM pg_attribute
        WHERE attrelid = 'users'::regclass AND attname = 'medcase_platform_user_id' AND NOT attisdropped""")).scalar()
    if generated:  # an earlier build of this branch created it as GENERATED; keep values, drop the expression
        conn.execute(text("ALTER TABLE users ALTER COLUMN medcase_platform_user_id DROP EXPRESSION"))
    conn.execute(text(USERS_MEDCASE_OWNER_FUNCTION))
    if not conn.execute(text("""SELECT 1 FROM pg_trigger WHERE tgrelid = 'users'::regclass
            AND tgname = 'trg_users_medcase_platform_user'""")).scalar():
        conn.execute(text("""CREATE TRIGGER trg_users_medcase_platform_user
            BEFORE INSERT OR UPDATE OF user_id, medcase_platform_user_id ON users
            FOR EACH ROW EXECUTE FUNCTION set_users_medcase_platform_user()"""))
    # Derive the new column for rows that exist when it is first added (schema fill, not data migration).
    conn.execute(text(f"""UPDATE users SET medcase_platform_user_id = {MEDCASE_OWNER_EXPR.format(col='user_id')}
        WHERE medcase_platform_user_id IS DISTINCT FROM {MEDCASE_OWNER_EXPR.format(col='user_id')}"""))
    _execute_additive_migration(conn, """CREATE UNIQUE INDEX IF NOT EXISTS uq_users_medcase_platform_user
        ON users (medcase_platform_user_id)""")
    _execute_additive_migration(conn, """CREATE UNIQUE INDEX IF NOT EXISTS uq_users_med_ext_id
        ON users (btrim(med_ext_id)) WHERE NULLIF(btrim(med_ext_id), '') IS NOT NULL""")
    for ddl in MEDCASE_FUNCTION_DDL[:3]:
        conn.execute(text(ddl))
    for name, ddl in zip(("trg_mda_medcase_info_sync", "trg_mda_medcase_info_delete"), MEDCASE_FUNCTION_DDL[3:]):
        exists = conn.execute(text("""SELECT 1 FROM pg_trigger
            WHERE tgrelid = 'mda_medcase_info'::regclass AND tgname = :name"""), {"name": name}).scalar()
        if not exists:
            conn.execute(text(ddl))


def _ensure_patient_record_snapshot_schema(conn: Any) -> None:
    """Forward-only batch 1 migration, under the existing schema advisory lock."""
    for name, definition in (
        ('source_kind', "VARCHAR NOT NULL DEFAULT 'pdf'"),
        ('source_metadata_json', "JSONB NOT NULL DEFAULT '{}'"),
    ):
        _ensure_schema_ddl(conn, f"ALTER TABLE encounter_versions ADD COLUMN {name} {definition}",
                           kind='column', relation='encounter_versions', name=name)
    for table in (mda_medcase_info, mda_medcase_data, patient_record_snapshot_imports):
        table.create(conn, checkfirst=True)
    # Use an installed vector type only; never install extensions in startup.
    vector = conn.execute(text("SELECT n.nspname FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE t.typname='vector' AND t.typtype='b' ORDER BY n.nspname LIMIT 1")).scalar()
    if vector:
        quoted = conn.dialect.identifier_preparer.quote(vector)
        _ensure_schema_ddl(conn, f"ALTER TABLE mda_medcase_data ADD COLUMN embedding {quoted}.vector",
                           kind='column', relation='mda_medcase_data', name='embedding')
    _execute_additive_migration(conn, "CREATE INDEX IF NOT EXISTS idx_mda_medcase_department ON mda_medcase_data ((data_json->>'department')) WHERE data_source='SUMMARY' AND data_type='CASE_INFO'")
    for table in ('document_content_units','encounter_fact_sources'):
        _ensure_schema_ddl(conn, f"ALTER TABLE {table} ALTER COLUMN page_no DROP NOT NULL",
                           kind='nullable', relation=table, name='page_no')
    constraints = [
        ('encounter_versions','ck_encounter_versions_source_kind', "CHECK (source_kind IN ('pdf','mda_medcase'))"),
        ('document_content_units','fk_content_units_parse_run', 'FOREIGN KEY (parse_run_id) REFERENCES document_parse_runs(parse_run_id)'),
        ('document_content_units','ck_document_content_units_location', 'CHECK ('+_snapshot_location_check('source_json',unit=True)+')'),
        ('encounter_fact_sources','ck_encounter_fact_sources_location', 'CHECK ('+_snapshot_location_check('payload_json')+')'),
    ]
    for relation, name, ddl in constraints:
        _ensure_schema_ddl(conn, f"ALTER TABLE {relation} ADD CONSTRAINT {name} {ddl}",
                           kind='constraint', relation=relation, name=name)
        _ensure_schema_ddl(conn, f"ALTER TABLE {relation} VALIDATE CONSTRAINT {name}",
                           kind='validated_constraint', relation=relation, name=name)
    _execute_additive_migration(conn, "CREATE INDEX IF NOT EXISTS idx_content_units_order ON document_content_units(parse_run_id,order_index,unit_id)")


def _defer_schema_lock_conflicts(initializer):
    @wraps(initializer)
    def initialize():
        try:
            initializer()
        except DBAPIError as exc:
            # Conflicts acquiring ownership occur before the context can yield;
            # _startup_schema_connection has already logged the deferral.
            if getattr(exc.orig, 'sqlstate', None) not in ('55P03', '40P01'):
                raise
    return initialize


CHAT_SKILL_RUN_LINKS_DDL = """CREATE TABLE IF NOT EXISTS chat_skill_run_links (
    link_id varchar PRIMARY KEY,
    session_id varchar NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    client_request_id varchar NOT NULL,
    request_hash varchar(64) NOT NULL,
    run_id varchar NOT NULL REFERENCES general_runs(run_id) ON DELETE RESTRICT,
    user_message_id varchar NOT NULL REFERENCES chat_messages(message_id) ON DELETE CASCADE,
    card_message_id varchar NOT NULL REFERENCES chat_messages(message_id) ON DELETE CASCADE,
    requested_skill_id varchar NOT NULL REFERENCES skills(skill_id),
    requested_version_id varchar NOT NULL REFERENCES skill_versions(skill_version_id),
    launch_kind varchar NOT NULL CHECK (launch_kind IN ('general','record_batch','table')),
    created_by varchar NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(session_id,client_request_id), UNIQUE(run_id),
    UNIQUE(user_message_id), UNIQUE(card_message_id)
)"""
CHAT_SKILL_RUN_LINKS_INDEX_DDL = """CREATE INDEX IF NOT EXISTS idx_chat_skill_run_links_session
    ON chat_skill_run_links(session_id,created_at,link_id)"""

chat_skill_run_links = Table(
    'chat_skill_run_links', metadata,
    Column('link_id', String, primary_key=True),
    Column('session_id', String, ForeignKey('chat_sessions.session_id', ondelete='CASCADE'), nullable=False),
    Column('client_request_id', String, nullable=False),
    Column('request_hash', String(64), nullable=False),
    Column('run_id', String, ForeignKey('general_runs.run_id', ondelete='RESTRICT'), nullable=False, unique=True),
    Column('user_message_id', String, ForeignKey('chat_messages.message_id', ondelete='CASCADE'), nullable=False, unique=True),
    Column('card_message_id', String, ForeignKey('chat_messages.message_id', ondelete='CASCADE'), nullable=False, unique=True),
    Column('requested_skill_id', String, ForeignKey('skills.skill_id'), nullable=False),
    Column('requested_version_id', String, ForeignKey('skill_versions.skill_version_id'), nullable=False),
    Column('launch_kind', String, nullable=False),
    Column('created_by', String, nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False, server_default=text('now()')),
    UniqueConstraint('session_id', 'client_request_id'),
    CheckConstraint("launch_kind IN ('general','record_batch','table')"),
    Index('idx_chat_skill_run_links_session', 'session_id', 'created_at', 'link_id'),
)


@_defer_schema_lock_conflicts
def init_pg_tables() -> None:
    """Create/upgrade the same schema using bounded, small transactions."""
    engine = get_engine()

    # Idempotent schema migrations for columns added after initial release
    _migrations = [
        "ALTER TABLE record_narrative_preparations ADD COLUMN IF NOT EXISTS retry_json TEXT NOT NULL DEFAULT '{}'",
        CHAT_SKILL_RUN_LINKS_DDL,
        CHAT_SKILL_RUN_LINKS_INDEX_DDL,
        "CREATE INDEX IF NOT EXISTS idx_chat_sessions_owner_visible_updated ON chat_sessions(user_id,status,updated_at)",
        "ALTER TABLE agent_run_bindings ADD COLUMN IF NOT EXISTS terminal_confirmed_at TIMESTAMPTZ",
        "ALTER TABLE llm_model_registry ADD COLUMN IF NOT EXISTS model_capacity JSONB",
        """UPDATE llm_model_registry SET model_capacity = jsonb_build_object(
           'accepted_input_tokens',191239,'effective_input_tokens',100000,
           'output_tokens',16384,'source','runtime-limits-audit:2026-10-09; L7 56643 pass/113242 fail')
           WHERE model_name = 'qwen3.8-27b' AND model_capacity IS NULL
             AND is_default_chat = true AND status = 'enabled'
             AND EXISTS (SELECT 1 FROM llm_provider p
                         WHERE p.provider_id=llm_model_registry.provider_id AND p.status='enabled')""",
        """INSERT INTO encounter_identity_tasks(version_id,status,result_json,updated_at)
             SELECT version_id,'not_started','{}',now()::text FROM encounter_versions
             WHERE encounter_id IS NULL AND status='active' AND source_kind='pdf'
             ON CONFLICT(version_id) DO NOTHING""",
        """INSERT INTO system_settings(setting_key,setting_value_json,updated_at,updated_by)
             VALUES ('patient_record_identity_config',
               '{"version":"patient_identity_v1","priority":["medical_record_no+admission_count","inpatient_no","manual_no"]}',
               now()::text,'system') ON CONFLICT(setting_key) DO NOTHING""",
        """INSERT INTO system_settings(setting_key,setting_value_json,updated_at,updated_by)
             VALUES ('patient_record_processing_policy',
               '{"ocr":{"mode":"disabled","configured": false},"model":{"mode":"disabled","configured": false}}',
               now()::text,'system') ON CONFLICT(setting_key) DO NOTHING""",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_assistant_finalization_attempt ON assistant_finalization_receipts(run_id,attempt_id)",
        """DO $$ BEGIN
             IF EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_assistant_finalization_kind'
                 AND conrelid = 'assistant_finalization_receipts'::regclass
                 AND pg_get_constraintdef(oid) NOT LIKE '%default_agent_composable_mixed_v2%'
             ) THEN
               ALTER TABLE assistant_finalization_receipts
                 DROP CONSTRAINT ck_assistant_finalization_kind;
               ALTER TABLE assistant_finalization_receipts
                 ADD CONSTRAINT ck_assistant_finalization_kind CHECK (
                   finalization_kind IN (
                     'generic_citation_audit',
                     'default_agent_kb_v2',
                     'default_agent_controlled_excerpt_v1',
                     'default_agent_controlled_protocol_incomplete_v1',
                     'default_agent_composable_evidence_v1',
                     'default_agent_composable_evidence_unavailable_v1',
                     'default_agent_composable_mixed_v1',
                     'default_agent_composable_partial_v1',
                     'default_agent_composable_evidence_v2',
                     'default_agent_composable_evidence_unavailable_v2',
                     'default_agent_composable_mixed_v2',
                     'default_agent_composable_ordinary_v2'
                   )
                 );
             END IF;
           END $$""",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS source_qa_preferences JSONB",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS runtime_kind TEXT NOT NULL DEFAULT 'legacy'",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS runtime_lifecycle_state TEXT NOT NULL DEFAULT 'open'",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS runtime_assigned_at TIMESTAMPTZ",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS controlled_publication_contract_json JSONB",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS controlled_publication_contract_hash TEXT",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS controlled_publication_enrolled_at TIMESTAMPTZ",
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS client_message_id TEXT",
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS runtime_session_id TEXT",
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS runtime_ref_id TEXT",
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS runtime_cursor_epoch BIGINT",
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS runtime_event_seq BIGINT",
        "ALTER TABLE chat_agent_turns ADD COLUMN IF NOT EXISTS dispatch_context_json JSONB NOT NULL DEFAULT '{}'::jsonb",
        """DO $$ BEGIN ALTER TABLE chat_agent_turns DROP CONSTRAINT IF EXISTS ck_chat_agent_turn_runtime_identity; ALTER TABLE chat_agent_turns ADD CONSTRAINT ck_chat_agent_turn_runtime_identity CHECK (state IN ('accepted','provisioning') OR (runtime_session_id IS NOT NULL AND runtime_run_id IS NOT NULL) OR (runtime_session_id IS NOT NULL AND runtime_run_id IS NULL AND COALESCE(dispatch_context_json->'source_qa'->>'version' IN ('source-qa/v1','source-qa/v2') AND dispatch_context_json->'source_qa'->>'allowed_effect' = 'read_text' AND dispatch_context_json->'source_qa'->>'chat_session_id' = chat_session_id AND length(dispatch_context_json->'source_qa'->>'hash') = 64 AND (dispatch_context_json->'source_qa_execution'->>'token') ~ '^[0-9a-f-]{36}$', false))); END $$""",
        """DO $$ BEGIN
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_chat_session_runtime_kind'
                 AND conrelid = 'chat_sessions'::regclass
             ) THEN
               ALTER TABLE chat_sessions ADD CONSTRAINT ck_chat_session_runtime_kind
                 CHECK (runtime_kind IN ('legacy','pi_v1'));
             END IF;
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_chat_session_runtime_lifecycle_state'
                 AND conrelid = 'chat_sessions'::regclass
             ) THEN
               ALTER TABLE chat_sessions ADD CONSTRAINT ck_chat_session_runtime_lifecycle_state
                 CHECK (runtime_lifecycle_state IN ('open','resetting','deleting','lifecycle_failed'));
             END IF;
           END $$""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_messages_client_message
           ON chat_messages(session_id,client_message_id)
           WHERE client_message_id IS NOT NULL""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_messages_runtime_ref
           ON chat_messages(runtime_session_id,runtime_ref_id)
           WHERE runtime_session_id IS NOT NULL AND runtime_ref_id IS NOT NULL""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_messages_runtime_event
           ON chat_messages(runtime_session_id,runtime_cursor_epoch,runtime_event_seq)
           WHERE runtime_session_id IS NOT NULL
             AND runtime_cursor_epoch IS NOT NULL AND runtime_event_seq IS NOT NULL""",
        """DO $$ BEGIN
             IF EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_agent_session_binding_resource_kind'
                 AND conrelid = 'agent_session_bindings'::regclass
                 AND pg_get_constraintdef(oid) NOT LIKE '%chat_session%'
             ) THEN
               ALTER TABLE agent_session_bindings DROP CONSTRAINT ck_agent_session_binding_resource_kind;
             END IF;
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_agent_session_binding_resource_kind'
                 AND conrelid = 'agent_session_bindings'::regclass
             ) THEN
               ALTER TABLE agent_session_bindings ADD CONSTRAINT ck_agent_session_binding_resource_kind
                 CHECK (resource_kind IN ('authoring_draft','effect_probe','chat_session'));
             END IF;
           END $$""",
        """DO $$ BEGIN
             IF EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_agent_session_binding_profile'
                 AND conrelid = 'agent_session_bindings'::regclass
                 AND pg_get_constraintdef(oid) NOT LIKE '%default_agent_v1%'
             ) THEN
               ALTER TABLE agent_session_bindings DROP CONSTRAINT ck_agent_session_binding_profile;
             END IF;
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_agent_session_binding_profile'
                 AND conrelid = 'agent_session_bindings'::regclass
             ) THEN
               ALTER TABLE agent_session_bindings ADD CONSTRAINT ck_agent_session_binding_profile
                 CHECK (runtime_profile IN ('authoring_revision_v1','effect_probe_v1','default_agent_v1'));
             END IF;
           END $$""",
        """DO $$ BEGIN
             IF EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_completion_receipt_kind'
                 AND conrelid = 'completion_receipts'::regclass
                 AND pg_get_constraintdef(oid) NOT LIKE '%default_agent_turn_v1%'
             ) THEN
               ALTER TABLE completion_receipts DROP CONSTRAINT ck_completion_receipt_kind;
             END IF;
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_completion_receipt_kind'
                 AND conrelid = 'completion_receipts'::regclass
             ) THEN
               ALTER TABLE completion_receipts ADD CONSTRAINT ck_completion_receipt_kind
                 CHECK (completion_kind IN ('effect_probe_v1','authoring_revision_v1','default_agent_turn_v1'));
             END IF;
           END $$""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_default_chat_active_session
           ON agent_session_bindings(resource_kind,resource_id,runtime_profile)
           WHERE resource_kind = 'chat_session'
             AND runtime_profile = 'default_agent_v1'
             AND state IN ('provisioning','active')""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_authoring_active_session_per_draft
           ON agent_session_bindings(resource_kind, resource_id, runtime_profile)
           WHERE resource_kind = 'authoring_draft'
             AND runtime_profile = 'authoring_revision_v1'
             AND state IN ('provisioning','active')""",
        # Existing registries predate multimodal task routes.  Keep this
        # migration idempotent so an already-configured vision route survives
        # every startup while older databases gain the new capability.
        """DO $$ BEGIN
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_llm_task_routing_capability'
                 AND conrelid = 'llm_task_routing'::regclass
                 AND pg_get_constraintdef(oid) LIKE '%vision%'
             ) THEN
               ALTER TABLE llm_task_routing
                 DROP CONSTRAINT IF EXISTS ck_llm_task_routing_capability;
               ALTER TABLE llm_task_routing
                 ADD CONSTRAINT ck_llm_task_routing_capability
                 CHECK (capability IN ('chat','reasoning','vision'));
             END IF;
           END $$""",
        """DO $$ BEGIN
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname = 'ck_llm_call_audit_capability'
                 AND conrelid = 'llm_call_audit'::regclass
                 AND pg_get_constraintdef(oid) LIKE '%vision%'
             ) THEN
               ALTER TABLE llm_call_audit
                 DROP CONSTRAINT IF EXISTS ck_llm_call_audit_capability;
               ALTER TABLE llm_call_audit
                 ADD CONSTRAINT ck_llm_call_audit_capability
                 CHECK (capability IN ('chat','reasoning','vision'));
             END IF;
           END $$""",
        """CREATE TABLE IF NOT EXISTS distilled_documents (
          document_id TEXT PRIMARY KEY, title TEXT NOT NULL, owner_user_id TEXT NOT NULL,
          source_authority TEXT NOT NULL, logical_source_key TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(owner_user_id, source_authority, logical_source_key))""",
        """CREATE TABLE IF NOT EXISTS distilled_document_versions (
          version_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES distilled_documents(document_id),
          version_number INTEGER NOT NULL, parent_version_id TEXT, run_id TEXT NOT NULL UNIQUE,
          collection_id TEXT NOT NULL UNIQUE REFERENCES knowledge_item_collections(collection_id),
          source_manifest_id TEXT NOT NULL, source_file_sha256 TEXT NOT NULL, scope_hash TEXT,
          distillation_config_hash TEXT, collection_content_hash TEXT,
          coverage_complete BOOLEAN NOT NULL DEFAULT false, structure_blocker_count INTEGER NOT NULL DEFAULT 0,
          unsupported_table_count INTEGER NOT NULL DEFAULT 0,
          lifecycle_status TEXT NOT NULL DEFAULT 'staged' CHECK(lifecycle_status IN ('staged','in_review','current','superseded','archived','blocked')),
          blocked_reason TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          activated_at TEXT, superseded_at TEXT,
          UNIQUE(document_id, version_number), UNIQUE(document_id, source_manifest_id))""",
        "CREATE INDEX IF NOT EXISTS idx_distilled_document_versions_document ON distilled_document_versions(document_id,lifecycle_status)",
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS coverage_complete BOOLEAN NOT NULL DEFAULT false",
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS structure_blocker_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS unsupported_table_count INTEGER NOT NULL DEFAULT 0",
        """CREATE TABLE IF NOT EXISTS document_parse_runs (
          parse_run_id TEXT PRIMARY KEY,
          distillation_run_id TEXT NOT NULL UNIQUE,
          document_id TEXT NOT NULL REFERENCES distilled_documents(document_id),
          source_file_id TEXT NOT NULL REFERENCES files(file_id),
          source_file_sha256 TEXT NOT NULL,
          parse_strategy TEXT NOT NULL,
          parser_backend TEXT NOT NULL,
          parse_plan_hash TEXT NOT NULL,
          parse_status TEXT NOT NULL CHECK(parse_status IN ('success','partial','failed')),
          document_ir_hash TEXT NOT NULL,
          raw_artifact_hash TEXT,
          table_asset_hash TEXT,
          coverage_state_hash TEXT NOT NULL,
          artifact_paths_json TEXT NOT NULL,
          created_by TEXT NOT NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_document_parse_runs_document ON document_parse_runs(document_id,created_at)",
        "CREATE INDEX IF NOT EXISTS idx_document_parse_runs_source_file ON document_parse_runs(source_file_id,created_at)",
        """CREATE TABLE IF NOT EXISTS document_blocks (
          document_block_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          block_id TEXT NOT NULL,
          source_block_id TEXT,
          page_no INTEGER,
          order_index INTEGER NOT NULL,
          block_kind TEXT NOT NULL,
          role_hint TEXT,
          locator TEXT,
          text_hash TEXT NOT NULL,
          block_hash TEXT NOT NULL,
          source_ref_json TEXT,
          UNIQUE(parse_run_id,block_id))""",
        "CREATE INDEX IF NOT EXISTS idx_document_blocks_parse_page ON document_blocks(parse_run_id,page_no,order_index)",
        """CREATE TABLE IF NOT EXISTS document_tables (
          document_table_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          table_id TEXT NOT NULL,
          page_no INTEGER,
          page_numbers_json TEXT NOT NULL,
          order_index INTEGER NOT NULL,
          bbox_json TEXT,
          caption_json TEXT NOT NULL,
          footnote_json TEXT NOT NULL,
          header_rows_json TEXT NOT NULL DEFAULT '[]',
          structure_status TEXT NOT NULL,
          row_count INTEGER,
          column_count INTEGER,
          matrix_status TEXT,
          slot_map_hash TEXT,
          parser_backend TEXT NOT NULL,
          table_asset_hash TEXT NOT NULL,
          raw_artifact_hash TEXT,
          source_block_ids_json TEXT NOT NULL,
          UNIQUE(parse_run_id,table_id))""",
        "CREATE INDEX IF NOT EXISTS idx_document_tables_parse_page ON document_tables(parse_run_id,page_no,order_index)",
        """CREATE TABLE IF NOT EXISTS document_table_cells (
          document_table_cell_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          table_id TEXT NOT NULL,
          row_id TEXT NOT NULL,
          cell_id TEXT NOT NULL,
          page_no INTEGER,
          row_index INTEGER NOT NULL,
          column_index INTEGER NOT NULL,
          rowspan INTEGER NOT NULL DEFAULT 1,
          colspan INTEGER NOT NULL DEFAULT 1,
          is_header BOOLEAN NOT NULL DEFAULT false,
          header_path_json TEXT NOT NULL DEFAULT '[]',
          text_hash TEXT NOT NULL,
          cell_value_state TEXT,
          bbox_json TEXT,
          locator TEXT,
          UNIQUE(parse_run_id,cell_id))""",
        "CREATE INDEX IF NOT EXISTS idx_document_table_cells_table_row ON document_table_cells(parse_run_id,table_id,row_index,column_index)",
        "ALTER TABLE document_tables ADD COLUMN IF NOT EXISTS header_rows_json TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE document_tables ADD COLUMN IF NOT EXISTS row_count INTEGER",
        "ALTER TABLE document_tables ADD COLUMN IF NOT EXISTS column_count INTEGER",
        "ALTER TABLE document_tables ADD COLUMN IF NOT EXISTS matrix_status TEXT",
        "ALTER TABLE document_tables ADD COLUMN IF NOT EXISTS slot_map_hash TEXT",
        "ALTER TABLE document_table_cells ADD COLUMN IF NOT EXISTS header_path_json TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE document_table_cells ADD COLUMN IF NOT EXISTS cell_value_state TEXT",
        """CREATE TABLE IF NOT EXISTS document_figures (
          document_figure_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          figure_id TEXT NOT NULL,
          page_no INTEGER,
          page_order_index INTEGER,
          bbox_json TEXT,
          bbox_space TEXT,
          crop_transform_json TEXT,
          figure_kind TEXT NOT NULL,
          asset_ref TEXT,
          asset_hash TEXT,
          graph_extraction_status TEXT NOT NULL,
          graph_review_status TEXT NOT NULL,
          graph_hash TEXT,
          qa_eligible BOOLEAN NOT NULL DEFAULT false,
          source_block_id TEXT,
          extractor_receipt_json TEXT,
          UNIQUE(parse_run_id,figure_id))""",
        "ALTER TABLE document_figures ADD COLUMN IF NOT EXISTS bbox_space TEXT",
        "ALTER TABLE document_figures ADD COLUMN IF NOT EXISTS crop_transform_json TEXT",
        "CREATE INDEX IF NOT EXISTS idx_document_figures_parse_page ON document_figures(parse_run_id,page_no,page_order_index)",
        """CREATE TABLE IF NOT EXISTS document_figure_nodes (
          document_figure_node_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          figure_id TEXT NOT NULL,
          node_id TEXT NOT NULL,
          node_kind TEXT NOT NULL,
          text TEXT,
          text_hash TEXT,
          bbox_json TEXT,
          UNIQUE(parse_run_id,node_id))""",
        "CREATE INDEX IF NOT EXISTS idx_document_figure_nodes_figure ON document_figure_nodes(parse_run_id,figure_id)",
        """CREATE TABLE IF NOT EXISTS document_figure_edges (
          document_figure_edge_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          figure_id TEXT NOT NULL,
          edge_id TEXT NOT NULL,
          from_node_id TEXT NOT NULL,
          to_node_id TEXT NOT NULL,
          condition_label TEXT,
          label_hash TEXT,
          source_bbox_json TEXT,
          UNIQUE(parse_run_id,edge_id))""",
        "CREATE INDEX IF NOT EXISTS idx_document_figure_edges_figure ON document_figure_edges(parse_run_id,figure_id)",
        """CREATE TABLE IF NOT EXISTS document_figure_structure_reviews (
          review_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          figure_id TEXT NOT NULL,
          graph_hash TEXT NOT NULL,
          decision TEXT NOT NULL,
          reason TEXT,
          reviewer_user_id TEXT NOT NULL,
          reviewed_at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_document_figure_reviews_exact ON document_figure_structure_reviews(parse_run_id,figure_id,graph_hash,reviewed_at)",
        """CREATE TABLE IF NOT EXISTS document_coverage_units (
          coverage_unit_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id) ON DELETE CASCADE,
          unit_type TEXT NOT NULL,
          source_ref_json TEXT NOT NULL,
          coverage_status TEXT NOT NULL CHECK(coverage_status IN ('pending','extracted','no_eligible_knowledge','excluded_with_reason','needs_human_review','parse_failed')),
          reason TEXT,
          reviewed_by TEXT,
          reviewed_at TEXT,
          candidate_item_ids_json TEXT NOT NULL,
          spot_check_decision_json TEXT,
          value_tier_override TEXT,
          state_hash TEXT NOT NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_document_coverage_units_parse_status ON document_coverage_units(parse_run_id,coverage_status,unit_type)",
        """CREATE TABLE IF NOT EXISTS document_projection_assets (
          projection_asset_id TEXT PRIMARY KEY,
          parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id),
          version_id TEXT REFERENCES distilled_document_versions(version_id),
          collection_id TEXT REFERENCES knowledge_item_collections(collection_id),
          table_id TEXT,
          asset_kind TEXT NOT NULL,
          asset_hash TEXT NOT NULL,
          artifact_path TEXT,
          metadata_json TEXT,
          created_at TEXT NOT NULL,
          UNIQUE(parse_run_id,asset_kind,asset_hash))""",
        "CREATE INDEX IF NOT EXISTS idx_document_projection_assets_version ON document_projection_assets(version_id,asset_kind)",
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS parse_run_id TEXT REFERENCES document_parse_runs(parse_run_id)",
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS coverage_hash TEXT",
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS table_asset_hash TEXT",
        "CREATE INDEX IF NOT EXISTS idx_distilled_document_versions_parse_run ON distilled_document_versions(parse_run_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_distilled_document_one_current ON distilled_document_versions(document_id) WHERE lifecycle_status='current'",
        """CREATE TABLE IF NOT EXISTS distilled_document_version_events (
          event_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES distilled_documents(document_id),
          from_version_id TEXT, to_version_id TEXT, action TEXT NOT NULL CHECK(action IN ('register','activate','supersede','rollback','archive','block','migrate')),
          actor_user_id TEXT NOT NULL, reason TEXT, before_state_hash TEXT, after_state_hash TEXT,
          operation_id TEXT UNIQUE, created_at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_distilled_document_events_document ON distilled_document_version_events(document_id,created_at)",
        # Merge-only lineage columns; NULL for every legacy single-run version.
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS merge_target_result_refs_json TEXT",
        "ALTER TABLE distilled_document_versions ADD COLUMN IF NOT EXISTS merge_hash TEXT",
        """CREATE TABLE IF NOT EXISTS document_target_results (
          target_result_id TEXT PRIMARY KEY,
          document_id TEXT NOT NULL REFERENCES distilled_documents(document_id),
          target_run_id TEXT NOT NULL UNIQUE,
          objective_text TEXT NOT NULL,
          objective_hash TEXT NOT NULL,
          source_run_id TEXT,
          source_document_id TEXT,
          parse_run_id TEXT NOT NULL,
          document_ir_hash TEXT NOT NULL,
          coverage_state_hash TEXT,
          table_asset_hash TEXT,
          scope_hash TEXT NOT NULL,
          decisions_hash TEXT NOT NULL,
          accepted_item_count INTEGER NOT NULL DEFAULT 0,
          result_items_json TEXT NOT NULL,
          result_payload_hash TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'saved',
          stale_reason TEXT,
          revision INTEGER NOT NULL DEFAULT 1,
          saved_by TEXT NOT NULL,
          saved_at TEXT NOT NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          CONSTRAINT ck_document_target_results_status CHECK (status IN ('saved','stale')))""",
        "ALTER TABLE document_target_results ADD COLUMN IF NOT EXISTS source_document_id TEXT",
        "ALTER TABLE document_target_results ALTER COLUMN source_run_id DROP NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_document_target_results_document ON document_target_results(document_id,status)",
        "ALTER TABLE document_distillation_remediation_cases ADD COLUMN IF NOT EXISTS version_id TEXT REFERENCES distilled_document_versions(version_id)",
        "ALTER TABLE document_distillation_remediation_cases ADD COLUMN IF NOT EXISTS triage_action TEXT",
        """DO $$ BEGIN
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_distillation_remediation_triage_action') THEN
               ALTER TABLE document_distillation_remediation_cases ADD CONSTRAINT ck_document_distillation_remediation_triage_action
                 CHECK (triage_action IS NULL OR triage_action IN ('knowledge_repair','retrieval_followup','redistill','no_action'));
             END IF;
           END $$""",
        "CREATE INDEX IF NOT EXISTS idx_document_distillation_remediation_version ON document_distillation_remediation_cases(version_id,status)",
        "ALTER TABLE document_distillation_repair_revisions ADD COLUMN IF NOT EXISTS version_id TEXT REFERENCES distilled_document_versions(version_id)",
        "CREATE INDEX IF NOT EXISTS idx_document_distillation_repair_version ON document_distillation_repair_revisions(version_id,status)",
        """CREATE TABLE IF NOT EXISTS document_distillation_repair_revisions (
           repair_revision_id TEXT PRIMARY KEY,
           case_id TEXT NOT NULL REFERENCES document_distillation_remediation_cases(case_id) ON DELETE CASCADE,
           run_id TEXT NOT NULL, collection_id TEXT NOT NULL REFERENCES knowledge_item_collections(collection_id),
           repair_type TEXT NOT NULL, target_item_id TEXT, target_stable_item_key TEXT,
           target_structure_node_ids_json TEXT, proposal_hash TEXT NOT NULL,
           source_manifest_id_before TEXT, source_manifest_id_after TEXT, replacement_item_id TEXT,
           status TEXT NOT NULL DEFAULT 'draft', proposal_json TEXT NOT NULL, decision_json TEXT,
           created_by TEXT NOT NULL, reviewed_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, activated_at TEXT,
           CONSTRAINT ck_document_distillation_repair_revision_status CHECK
             (status IN ('draft','awaiting_review','staged','approved','activated','rejected','failed'))
        )""",
        "CREATE INDEX IF NOT EXISTS idx_document_distillation_repair_case ON document_distillation_repair_revisions(case_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_document_distillation_repair_collection ON document_distillation_repair_revisions(collection_id, target_stable_item_key)",
        """CREATE TABLE IF NOT EXISTS document_chat_message_feedback (
           feedback_id TEXT PRIMARY KEY,
           chat_session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
           chat_message_id TEXT NOT NULL REFERENCES chat_messages(message_id) ON DELETE CASCADE,
           reported_by TEXT NOT NULL,
           reaction TEXT,
           issue_type TEXT,
           note TEXT,
           remediation_case_id TEXT REFERENCES document_distillation_remediation_cases(case_id),
           status TEXT NOT NULL DEFAULT 'active',
           created_at TEXT NOT NULL,
           updated_at TEXT NOT NULL,
           CONSTRAINT uq_document_chat_message_feedback_reporter UNIQUE(chat_message_id, reported_by),
           CONSTRAINT ck_document_chat_feedback_reaction CHECK(reaction IS NULL OR reaction IN ('up','down')),
           CONSTRAINT ck_document_chat_feedback_status CHECK(status IN ('active','cancelled')),
           CONSTRAINT ck_document_chat_feedback_state CHECK(
             (status='active' AND reaction IN ('up','down')) OR
             (status='cancelled' AND reaction IS NULL)
           ))""",
        "CREATE INDEX IF NOT EXISTS idx_document_chat_feedback_session ON document_chat_message_feedback(chat_session_id,updated_at)",
        """DO $$ BEGIN
             IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_distillation_remediation_status') THEN
               ALTER TABLE document_distillation_remediation_cases DROP CONSTRAINT ck_document_distillation_remediation_status;
             END IF;
             ALTER TABLE document_distillation_remediation_cases ADD CONSTRAINT ck_document_distillation_remediation_status
               CHECK (status IN ('reported','triaged','deferred_for_repair','dismissed','blocked','resolved'));
           EXCEPTION WHEN duplicate_object THEN NULL; END $$""",
        """DO $$ BEGIN
             IF EXISTS (
               SELECT 1 FROM knowledge_items WHERE review_status='approved' AND stale=false AND stable_item_key IS NOT NULL
               GROUP BY collection_id, stable_item_key HAVING COUNT(*) > 1
             ) THEN RAISE EXCEPTION 'duplicate active approved stable_item_key rows'; END IF;
             CREATE UNIQUE INDEX IF NOT EXISTS uq_knowledge_items_active_approved_stable
               ON knowledge_items(collection_id, stable_item_key)
               WHERE stable_item_key IS NOT NULL AND review_status='approved' AND stale=false;
           END $$""",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS warning_text TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS aggregated_findings_json TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS missing_facts_raw_json TEXT",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS is_cross_domain BOOLEAN DEFAULT FALSE",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS source_kind TEXT",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS source_id TEXT",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS source_chunk_id TEXT",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS provenance_json TEXT",
        """CREATE INDEX IF NOT EXISTS idx_evidence_links_source_ref
           ON evidence_links (source_kind, source_id)
           WHERE source_id IS NOT NULL""",
        "ALTER TABLE audit_runs ADD COLUMN IF NOT EXISTS config_version BIGINT",
        "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS model_id VARCHAR REFERENCES llm_model_registry(model_id)",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_llm_model_default_chat
           ON llm_model_registry((true))
           WHERE is_default_chat = true AND status = 'enabled'""",
        """CREATE INDEX IF NOT EXISTS idx_llm_model_active_default
           ON llm_model_registry(is_default_chat, status, provider_id)""",
        """INSERT INTO llm_config_version (singleton, version, updated_at)
           VALUES (true, 1, now())
           ON CONFLICT (singleton) DO NOTHING""",
        "ALTER TABLE llm_config_version ADD COLUMN IF NOT EXISTS audit_readonly BOOLEAN DEFAULT FALSE",
        "ALTER TABLE llm_config_version ADD COLUMN IF NOT EXISTS registry_forced_disabled BOOLEAN DEFAULT FALSE",
        "ALTER TABLE llm_call_audit ADD COLUMN IF NOT EXISTS cached_prompt_tokens INTEGER",
        "ALTER TABLE llm_call_audit ADD COLUMN IF NOT EXISTS generation_params_json JSONB",
        "ALTER TABLE llm_call_audit ADD COLUMN IF NOT EXISTS llm_seed_support VARCHAR",
        """DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_llm_call_audit_source_kind'
                  AND conrelid = 'llm_call_audit'::regclass
                AND (pg_get_constraintdef(oid) NOT LIKE '%patient_record%'
                  OR pg_get_constraintdef(oid) NOT LIKE '%patient_record_identity%'
                  OR pg_get_constraintdef(oid) NOT LIKE '%patient_record_pages%')
            ) THEN
                ALTER TABLE llm_call_audit DROP CONSTRAINT ck_llm_call_audit_source_kind;
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_llm_call_audit_source_kind'
                  AND conrelid = 'llm_call_audit'::regclass
            ) THEN
                ALTER TABLE llm_call_audit
                    ADD CONSTRAINT ck_llm_call_audit_source_kind
                    CHECK (source_kind IN ('review_run','qc_run','chat_session','general_run','admin_test','sandbox','unknown','document_distillation','agent_runtime_run','patient_record','patient_record_identity','patient_record_pages'));
            END IF;
        END $$""",
        "ALTER TABLE review_case_files ADD COLUMN IF NOT EXISTS file_order INTEGER",
        """WITH ranked_case_files AS (
               SELECT
                   case_file_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY case_id
                       ORDER BY created_at ASC, case_file_id ASC
                   ) AS normalized_order
               FROM review_case_files
           )
           UPDATE review_case_files rcf
           SET file_order = ranked_case_files.normalized_order
           FROM ranked_case_files
           WHERE rcf.case_file_id = ranked_case_files.case_file_id
             AND rcf.file_order IS NULL""",
        """CREATE INDEX IF NOT EXISTS idx_review_case_files_case_file
           ON review_case_files (case_id, file_id)""",
        """CREATE INDEX IF NOT EXISTS idx_chart_document_source_file
           ON chart_document (source_file_id)""",
        """CREATE TABLE IF NOT EXISTS review_document_access_log (
           access_id TEXT PRIMARY KEY,
           run_id TEXT NOT NULL,
           user_id TEXT NOT NULL,
           client_ip TEXT NULL,
           user_agent TEXT NULL,
           evidence_id TEXT NULL,
           source_kind TEXT NOT NULL,
           source_id TEXT NOT NULL,
           source_chunk_id TEXT NULL,
           requested_page_no INTEGER NULL,
           access_type TEXT NOT NULL,
           created_at TEXT NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS idx_review_doc_access_run_created
           ON review_document_access_log (run_id, created_at)""",
        """CREATE INDEX IF NOT EXISTS idx_review_doc_access_source_created
           ON review_document_access_log (source_kind, source_id, created_at)""",
        "ALTER TABLE writing_drafts ADD COLUMN IF NOT EXISTS generation INTEGER NOT NULL DEFAULT 0",
        # PR1 migrations
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS execution_profile VARCHAR DEFAULT 'general_flexible'",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS skill_scope VARCHAR DEFAULT 'general'",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS capability_type TEXT",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS skill_kind VARCHAR",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS domain_engine VARCHAR",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS capability_family VARCHAR",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS domain_profile_json TEXT",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS default_launch_contract_json TEXT",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS agent_product_profile_json JSONB",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS publish_restricted BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_clinical_reviewer BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS pack_format VARCHAR DEFAULT 'native_json'",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS skill_md_path TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS evidence_convergence_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS tool_runtime_tools_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS skill_md_file_id VARCHAR REFERENCES files(file_id)",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS skill_config_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS section_schema_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS facts_contract_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS report_template_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS authoring_meta_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS authoring_source VARCHAR NOT NULL DEFAULT 'manual'",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_type VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_source_doc_id VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_doc_ids_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_version VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_compile_hash VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS facts_contract_id VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS catalog_id VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS catalog_version VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS catalog_hash VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS report_template_id VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS preview_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS mapping_coverage_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS packet_shared_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS process_cleared_at VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS last_dryrun_run_id VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS dryrun_approved_at TIMESTAMP",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS reasoning_schema_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS asset_source_mode VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS default_agent_auto_select_enabled BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS asset_doc_id VARCHAR REFERENCES kb_documents(doc_id)",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS version VARCHAR",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS content_hash VARCHAR",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS signed_by VARCHAR",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS signed_at TIMESTAMPTZ",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS stale BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS clinical_dictionaries_json TEXT",
        "ALTER TABLE rule_collections ADD COLUMN IF NOT EXISTS draft_dictionaries_json TEXT",
        "ALTER TABLE rule_assets ADD COLUMN IF NOT EXISTS evidence_grade VARCHAR",
        "ALTER TABLE rule_assets ADD COLUMN IF NOT EXISTS alert_level VARCHAR",
        "ALTER TABLE rule_asset_candidate_rows ADD COLUMN IF NOT EXISTS reviewer_user_id VARCHAR",
        "ALTER TABLE rule_asset_candidate_rows ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS source_authority TEXT",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS source_manifest_id TEXT",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS source_record_id TEXT",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS stable_item_key TEXT",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS identity_quality TEXT",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS reviewer_user_id TEXT",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS review_note TEXT",
        "ALTER TABLE knowledge_items ADD COLUMN IF NOT EXISTS review_decision_json TEXT",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS owner_type TEXT",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS owner_id TEXT",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS paragraph_id TEXT",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS source_type TEXT",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS retrieval_score DOUBLE PRECISION",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS reviewer_user_id TEXT",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS review_note TEXT",
        "ALTER TABLE evidence_capsules ADD COLUMN IF NOT EXISTS review_decision_json TEXT",
        """CREATE INDEX IF NOT EXISTS idx_knowledge_items_stable_identity
           ON knowledge_items (collection_id, stable_item_key)""",
        """CREATE INDEX IF NOT EXISTS idx_knowledge_items_source_record
           ON knowledge_items (source_authority, source_record_id)""",
        """CREATE INDEX IF NOT EXISTS idx_knowledge_items_source_manifest
           ON knowledge_items (source_manifest_id)""",
        """CREATE INDEX IF NOT EXISTS idx_knowledge_items_reviewed_at
           ON knowledge_items (review_status, reviewed_at)""",
        """CREATE INDEX IF NOT EXISTS idx_evidence_capsules_owner
           ON evidence_capsules (owner_type, owner_id)""",
        """CREATE INDEX IF NOT EXISTS idx_evidence_capsules_source_type
           ON evidence_capsules (source_type)""",
        """CREATE INDEX IF NOT EXISTS idx_evidence_capsules_reviewed_at
           ON evidence_capsules (review_status, reviewed_at)""",
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_knowledge_items_identity_quality'
                  AND conrelid = 'knowledge_items'::regclass
            ) AND (
                SELECT COUNT(1)
                FROM knowledge_items
                WHERE identity_quality IS NOT NULL
                  AND identity_quality NOT IN ('source_record_id','degraded_identity')
            ) = 0 THEN
                ALTER TABLE knowledge_items
                    ADD CONSTRAINT ck_knowledge_items_identity_quality
                    CHECK (identity_quality IS NULL OR identity_quality IN ('source_record_id','degraded_identity'));
            END IF;
        END $$""",
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_rule_collections_status'
                  AND conrelid = 'rule_collections'::regclass
            ) AND (
                SELECT COUNT(1)
                FROM rule_collections
                WHERE status NOT IN ('draft','in_review','signed','published','archived','deprecated')
            ) = 0 THEN
                ALTER TABLE rule_collections
                    ADD CONSTRAINT ck_rule_collections_status
                    CHECK (status IN ('draft','in_review','signed','published','archived','deprecated'));
            END IF;
        END $$""",
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_rule_assets_status'
                  AND conrelid = 'rule_assets'::regclass
            ) AND (
                SELECT COUNT(1)
                FROM rule_assets
                WHERE status NOT IN ('draft','pending','published','rejected','deprecated')
            ) = 0 THEN
                ALTER TABLE rule_assets
                    ADD CONSTRAINT ck_rule_assets_status
                    CHECK (status IN ('draft','pending','published','rejected','deprecated'));
            END IF;
        END $$""",
        """CREATE TABLE IF NOT EXISTS skill_packages (
           package_id VARCHAR PRIMARY KEY,
           owner_user_id VARCHAR NOT NULL,
           source_type VARCHAR NOT NULL,
           source_ref TEXT,
           source_repo TEXT,
           source_path TEXT,
           source_branch TEXT,
           source_commit_sha TEXT,
           pack_format VARCHAR,
           bundle_root_path TEXT,
           manifest_json TEXT,
           file_manifest_json TEXT,
           compatibility_status VARCHAR,
           compatibility_report_json TEXT,
           import_status VARCHAR NOT NULL DEFAULT 'detected',
           materialized_skill_id VARCHAR REFERENCES skills(skill_id),
           materialized_version_id VARCHAR,
           created_at VARCHAR NOT NULL,
           updated_at VARCHAR NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS idx_skill_packages_owner_status ON skill_packages (owner_user_id, import_status, updated_at)",
        "CREATE INDEX IF NOT EXISTS idx_skill_packages_materialized_skill ON skill_packages (materialized_skill_id)",
        "CREATE INDEX IF NOT EXISTS idx_skill_packages_source_type ON skill_packages (source_type, updated_at)",
        """CREATE TABLE IF NOT EXISTS skill_asset_exports (
           export_id VARCHAR PRIMARY KEY,
           export_type VARCHAR NOT NULL,
           source_env VARCHAR NOT NULL,
           target_env VARCHAR,
           status VARCHAR NOT NULL DEFAULT 'draft',
           git_repo TEXT,
           git_branch TEXT,
           git_commit_sha TEXT,
           manifest_path TEXT,
           strict BOOLEAN NOT NULL DEFAULT TRUE,
           items_json TEXT NOT NULL,
           result_json TEXT,
           error_text TEXT,
           created_by VARCHAR,
           created_at VARCHAR NOT NULL,
           updated_at VARCHAR NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS idx_skill_asset_exports_status ON skill_asset_exports (status, updated_at)",
        "CREATE INDEX IF NOT EXISTS idx_skill_asset_exports_created_by ON skill_asset_exports (created_by, updated_at)",
        """CREATE TABLE IF NOT EXISTS skill_asset_imports (
           import_id VARCHAR PRIMARY KEY,
           source_export_id VARCHAR,
           source_git_repo TEXT,
           source_git_commit_sha TEXT,
           manifest_path TEXT,
           package_hash TEXT,
           status VARCHAR NOT NULL DEFAULT 'pending',
           result_json TEXT,
           created_by VARCHAR,
           created_at VARCHAR NOT NULL,
           updated_at VARCHAR NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS idx_skill_asset_imports_status ON skill_asset_imports (status, updated_at)",
        "CREATE INDEX IF NOT EXISTS idx_skill_asset_imports_source ON skill_asset_imports (source_export_id, source_git_commit_sha)",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS package_hash TEXT",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS target_environment_key VARCHAR",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS based_on_receipt_id VARCHAR",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS base_desired_state_hash TEXT",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS desired_state_hash TEXT",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS manifest_hash TEXT",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS package_hash TEXT",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS accepted_receipt_id VARCHAR",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS accepted_receipt_kind VARCHAR",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS accepted_receipt_json TEXT",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS is_receipt_head BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR",
        "ALTER TABLE skill_asset_exports ADD COLUMN IF NOT EXISTS row_version INTEGER NOT NULL DEFAULT 1",
        "CREATE INDEX IF NOT EXISTS idx_skill_asset_exports_target ON skill_asset_exports(target_environment_key,updated_at)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_asset_exports_receipt_head ON skill_asset_exports(target_environment_key) WHERE is_receipt_head = TRUE",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_asset_exports_idempotency ON skill_asset_exports(target_environment_key,idempotency_key) WHERE idempotency_key IS NOT NULL",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS release_id VARCHAR",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS target_environment_key VARCHAR",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS base_desired_state_hash TEXT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS desired_state_hash TEXT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS manifest_hash TEXT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS archive_path TEXT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS archive_bytes BIGINT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS expanded_bytes BIGINT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS file_count INTEGER",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS is_current BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS job_generation INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS job_id VARCHAR",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS activation_snapshot_json TEXT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS error_code VARCHAR",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS error_detail TEXT",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR",
        "ALTER TABLE skill_asset_imports ADD COLUMN IF NOT EXISTS row_version INTEGER NOT NULL DEFAULT 1",
        "CREATE INDEX IF NOT EXISTS idx_skill_asset_imports_target ON skill_asset_imports(target_environment_key,updated_at)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_asset_imports_current ON skill_asset_imports(target_environment_key) WHERE is_current = TRUE",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_asset_imports_idempotency ON skill_asset_imports(target_environment_key,idempotency_key) WHERE idempotency_key IS NOT NULL",
        """CREATE TABLE IF NOT EXISTS content_deployment_items (
          import_id VARCHAR NOT NULL REFERENCES skill_asset_imports(import_id) ON DELETE CASCADE,
          asset_type VARCHAR NOT NULL,
          asset_key TEXT NOT NULL,
          family VARCHAR NOT NULL,
          content_hash TEXT NOT NULL,
          required BOOLEAN NOT NULL DEFAULT TRUE,
          status VARCHAR NOT NULL DEFAULT 'uploaded',
          target_refs_json TEXT,
          error_code VARCHAR,
          error_detail TEXT,
          job_generation INTEGER NOT NULL DEFAULT 0,
          job_id VARCHAR,
          lease_until TIMESTAMPTZ,
          attempt_count INTEGER NOT NULL DEFAULT 0,
          proof_refs_json TEXT,
          row_version INTEGER NOT NULL DEFAULT 1,
          created_at VARCHAR NOT NULL,
          updated_at VARCHAR NOT NULL,
          PRIMARY KEY(import_id,asset_type,asset_key)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_content_deployment_items_status ON content_deployment_items(import_id,status,updated_at)",
        "CREATE INDEX IF NOT EXISTS idx_content_deployment_items_job ON content_deployment_items(job_id,job_generation)",
        """CREATE TABLE IF NOT EXISTS content_managed_assets (
          target_environment_key VARCHAR NOT NULL,
          asset_type VARCHAR NOT NULL,
          asset_key TEXT NOT NULL,
          current_content_hash TEXT NOT NULL,
          target_refs_json TEXT NOT NULL,
          managed_release_id VARCHAR NOT NULL,
          managed_desired_state_hash TEXT NOT NULL,
          last_import_id VARCHAR NOT NULL REFERENCES skill_asset_imports(import_id),
          lifecycle_state VARCHAR NOT NULL DEFAULT 'active',
          row_version INTEGER NOT NULL DEFAULT 1,
          created_at VARCHAR NOT NULL,
          updated_at VARCHAR NOT NULL,
          PRIMARY KEY(target_environment_key,asset_type,asset_key)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_content_managed_assets_release ON content_managed_assets(target_environment_key,managed_release_id)",
        "CREATE INDEX IF NOT EXISTS idx_content_managed_assets_lifecycle ON content_managed_assets(target_environment_key,lifecycle_state)",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS package_id VARCHAR REFERENCES skill_packages(package_id)",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS runtime_adapter VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS runtime_bundle_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS authoring_bundle_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS launch_contract_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS entry_shell_policy VARCHAR DEFAULT 'auto'",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS output_object_types_json TEXT",
        "CREATE INDEX IF NOT EXISTS idx_skill_versions_package_id ON skill_versions (package_id)",
        "CREATE INDEX IF NOT EXISTS idx_skill_versions_runtime_adapter ON skill_versions (runtime_adapter)",
        "ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS enabled BOOLEAN DEFAULT TRUE",
        "ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS priority INTEGER DEFAULT 0",
        "ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS binding_role VARCHAR",  # NULL=reference, "sample"
        # Deep Agents runtime: skill_versions
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS runtime_mode VARCHAR DEFAULT 'default'",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS execution_protocol VARCHAR DEFAULT 'code_block_v1'",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS agent_policy_json TEXT",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS runtime_status VARCHAR",
        "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS runtime_error_text TEXT",
        "ALTER TABLE skill_regression_suites ADD COLUMN IF NOT EXISTS is_default BOOLEAN DEFAULT FALSE",
        "UPDATE skill_regression_suites SET is_default = FALSE WHERE is_default IS NULL",
        "ALTER TABLE skill_regression_suites ALTER COLUMN is_default SET DEFAULT FALSE",
        "ALTER TABLE skill_regression_suites ALTER COLUMN is_default SET NOT NULL",
        """UPDATE skill_regression_suites
           SET is_default = FALSE
           WHERE archetype IS NULL
              OR archetype NOT IN ('decision_tree', 'weighted_scoring')""",
        """UPDATE skill_regression_suites
           SET archetype = 'decision_tree'
           WHERE archetype IS NULL
              OR archetype NOT IN ('decision_tree', 'weighted_scoring')""",
        """UPDATE skill_regression_suites
           SET suite_name = LEFT(COALESCE(NULLIF(TRIM(suite_name), ''), '未命名回归集'), 160)
           WHERE suite_name IS DISTINCT FROM LEFT(COALESCE(NULLIF(TRIM(suite_name), ''), '未命名回归集'), 160)""",
        """DO $$
           DECLARE
               renamed_count INTEGER;
           BEGIN
               LOOP
                   WITH duplicated AS (
                       SELECT suite_id
                       FROM (
                           SELECT
                               suite_id,
                               COUNT(*) OVER (
                                   PARTITION BY skill_id, archetype, LOWER(suite_name)
                               ) AS duplicate_count
                           FROM skill_regression_suites
                       ) ranked
                       WHERE duplicate_count > 1
                   )
                   UPDATE skill_regression_suites suites
                   SET suite_name = LEFT(
                       COALESCE(NULLIF(TRIM(suites.suite_name), ''), '未命名回归集'),
                       120
                   ) || ' [' || LEFT(suites.suite_id, 36) || ']'
                   FROM duplicated
                   WHERE suites.suite_id = duplicated.suite_id;
                   GET DIAGNOSTICS renamed_count = ROW_COUNT;
                   EXIT WHEN renamed_count = 0;
               END LOOP;
           END $$""",
        """WITH ranked AS (
               SELECT
                   suite_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY skill_id, archetype
                       ORDER BY updated_at DESC, suite_id ASC
                   ) AS rn
               FROM skill_regression_suites
               WHERE is_default = TRUE
           )
           UPDATE skill_regression_suites suites
           SET is_default = FALSE
           FROM ranked
           WHERE suites.suite_id = ranked.suite_id AND ranked.rn > 1""",
        "ALTER TABLE skill_regression_suites ALTER COLUMN archetype TYPE VARCHAR(40)",
        "ALTER TABLE skill_regression_suites ALTER COLUMN suite_name TYPE VARCHAR(160)",
        """DO $$ BEGIN ALTER TABLE skill_regression_suites DROP CONSTRAINT IF EXISTS ck_skill_regression_suites_archetype; ALTER TABLE skill_regression_suites
           ADD CONSTRAINT ck_skill_regression_suites_archetype
           CHECK (archetype IN ('decision_tree', 'weighted_scoring')); END $$""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_regression_suites_default
           ON skill_regression_suites(skill_id, archetype)
           WHERE is_default = true""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_regression_suites_name_ci
           ON skill_regression_suites(skill_id, archetype, LOWER(suite_name))""",
        """CREATE INDEX IF NOT EXISTS idx_skill_regression_suites_name
           ON skill_regression_suites(skill_id, archetype, suite_name)""",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ",
        # Small persisted list projection. Historical rows remain unknown until
        # scripts/ops/backfill_run_completion.py is explicitly run.
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS completion_state VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS limit_codes TEXT[]",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS completion_summary_json TEXT",
        "CREATE INDEX IF NOT EXISTS idx_general_runs_completion ON general_runs(completion_state,created_at)",
        "CREATE INDEX IF NOT EXISTS idx_general_runs_limit_codes ON general_runs USING gin(limit_codes)",
        # Deep Agents runtime: general_runs
        "ALTER TABLE library_folders ADD COLUMN IF NOT EXISTS lifecycle_status VARCHAR NOT NULL DEFAULT 'active'",
        "ALTER TABLE library_folders ADD COLUMN IF NOT EXISTS lifecycle_history_json TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS archived_from_status VARCHAR",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS lifecycle_history_json TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS runtime_mode VARCHAR DEFAULT 'default'",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS execution_protocol VARCHAR DEFAULT 'code_block_v1'",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS sandbox_session_id VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS bound_files_snapshot_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS caller_is_admin INTEGER DEFAULT 0",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS agent_trace_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_artifacts_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS skill_version_snapshot_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS inputs_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_object_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS author_result_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_file_id VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_file_name VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_file_size_bytes INTEGER",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_file_sha256 VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_file_storage_key VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_file_content_type VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS output_file_storage_backend VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS error_stage VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS warnings_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS workflow_trace_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS file_role_context_snapshot TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS trace_json TEXT",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS trace_version VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review'",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS enqueued_at TIMESTAMPTZ",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS cancel_requested_at TIMESTAMPTZ",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS parent_run_id VARCHAR REFERENCES general_runs(run_id)",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS external_run_id VARCHAR",
        "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS runtime_origin TEXT DEFAULT 'internal'",
        "UPDATE general_runs SET runtime_origin = 'internal' WHERE runtime_origin IS NULL",
        "ALTER TABLE general_runs ALTER COLUMN runtime_origin SET DEFAULT 'internal'",
        "ALTER TABLE general_runs ALTER COLUMN runtime_origin SET NOT NULL",
        "ALTER TABLE external_idempotency_keys ADD COLUMN IF NOT EXISTS first_request_fingerprint_json TEXT",
        "ALTER TABLE external_idempotency_keys ADD COLUMN IF NOT EXISTS replay_warning_json TEXT",
        "ALTER TABLE external_run_artifacts ADD COLUMN IF NOT EXISTS imported_file_id VARCHAR",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_external_artifacts_imported_file_id
           ON external_run_artifacts(imported_file_id)
           WHERE imported_file_id IS NOT NULL""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_general_runs_external_run_id
           ON general_runs(external_run_id)
           WHERE external_run_id IS NOT NULL""",
        "CREATE INDEX IF NOT EXISTS idx_general_runs_parent_run_id ON general_runs (parent_run_id)",
        # Independent cancellation intent must never wait for a general_runs FK/row lock.
        """CREATE TABLE IF NOT EXISTS general_run_cancel_intents (
           run_id VARCHAR NOT NULL,
           attempt_key VARCHAR NOT NULL,
           requested_at TIMESTAMPTZ NOT NULL,
           reason TEXT,
           PRIMARY KEY (run_id, attempt_key)
        )""",
        """CREATE TABLE IF NOT EXISTS general_run_events (
           event_id VARCHAR PRIMARY KEY,
           run_id VARCHAR NOT NULL REFERENCES general_runs(run_id),
           seq INTEGER NOT NULL,
           event_type VARCHAR NOT NULL,
           status VARCHAR NOT NULL,
           label VARCHAR,
           detail TEXT,
           payload_json TEXT,
           created_at VARCHAR NOT NULL
        )""",
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_general_run_events_run_seq
           ON general_run_events (run_id, seq)""",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS engine_profile VARCHAR DEFAULT 'general_flexible'",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS skill_snapshot_json TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review'",
        "ALTER TABLE review_cases ADD COLUMN IF NOT EXISTS case_status VARCHAR DEFAULT 'active'",
        "ALTER TABLE review_cases ADD COLUMN IF NOT EXISTS case_version INTEGER DEFAULT 1",
        "ALTER TABLE review_cases ADD COLUMN IF NOT EXISTS last_structured_at VARCHAR",
        "ALTER TABLE review_cases ADD COLUMN IF NOT EXISTS last_ingest_error_text TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS runner_scope VARCHAR DEFAULT 'case'",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS primary_skill_id VARCHAR",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS result_schema_version VARCHAR",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS case_snapshot_version INTEGER",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS analysis_result_json TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS derived_views_json TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS derived_views_status VARCHAR DEFAULT 'skipped'",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS enqueued_at TIMESTAMPTZ",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS cancel_requested_at TIMESTAMPTZ",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS trace_json TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS trace_version VARCHAR",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS external_run_id VARCHAR",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS runtime_origin TEXT DEFAULT 'internal'",
        "UPDATE review_runs SET runtime_origin = 'internal' WHERE runtime_origin IS NULL",
        "ALTER TABLE review_runs ALTER COLUMN runtime_origin SET DEFAULT 'internal'",
        "ALTER TABLE review_runs ALTER COLUMN runtime_origin SET NOT NULL",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_review_runs_external_run_id
           ON review_runs(external_run_id)
           WHERE external_run_id IS NOT NULL""",
        """CREATE TABLE IF NOT EXISTS review_run_events (
           event_id VARCHAR PRIMARY KEY,
           run_id VARCHAR NOT NULL REFERENCES review_runs(run_id),
           seq INTEGER NOT NULL,
           event_type VARCHAR NOT NULL,
           status VARCHAR NOT NULL,
           label VARCHAR,
           detail TEXT,
           payload_json TEXT,
           created_at VARCHAR NOT NULL
        )""",
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_review_run_events_run_seq
           ON review_run_events (run_id, seq)""",
        # NL Authoring: events / mapping_gaps / alerts / approval_tokens
        """CREATE TABLE IF NOT EXISTS nl_authoring_events (
           event_id VARCHAR PRIMARY KEY,
           event_type VARCHAR NOT NULL,
           skill_version_id VARCHAR REFERENCES skill_versions(skill_version_id),
           payload_json TEXT,
           success BOOLEAN NOT NULL DEFAULT TRUE,
           failure_kind VARCHAR,
           created_at VARCHAR NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS idx_nl_authoring_events_type_created
           ON nl_authoring_events (event_type, created_at)""",
        """CREATE INDEX IF NOT EXISTS idx_nl_authoring_events_version_created
           ON nl_authoring_events (skill_version_id, created_at)""",
        """CREATE TABLE IF NOT EXISTS nl_authoring_alerts (
           alert_id VARCHAR PRIMARY KEY,
           skill_version_id VARCHAR NOT NULL REFERENCES skill_versions(skill_version_id),
           metric_name VARCHAR NOT NULL,
           threshold DOUBLE PRECISION NOT NULL,
           observed_value DOUBLE PRECISION NOT NULL,
           created_at VARCHAR NOT NULL,
           resolved_at VARCHAR,
           resolved_by VARCHAR,
           resolved_action VARCHAR,
           resolve_note TEXT
        )""",
        """CREATE INDEX IF NOT EXISTS idx_nl_authoring_alerts_version_created
           ON nl_authoring_alerts (skill_version_id, created_at)""",
        """CREATE INDEX IF NOT EXISTS idx_nl_authoring_alerts_resolved_at
           ON nl_authoring_alerts (resolved_at)""",
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_nl_authoring_alerts_unresolved_metric
           ON nl_authoring_alerts (skill_version_id, metric_name)
           WHERE resolved_at IS NULL""",
        """CREATE TABLE IF NOT EXISTS skill_publish_approval_tokens (
           token_id VARCHAR PRIMARY KEY,
           skill_id VARCHAR NOT NULL REFERENCES skills(skill_id),
           granted_by VARCHAR NOT NULL,
           granted_at VARCHAR NOT NULL,
           consumed_at VARCHAR,
           expires_at VARCHAR
        )""",
        """CREATE INDEX IF NOT EXISTS idx_skill_publish_tokens_skill
           ON skill_publish_approval_tokens (skill_id, granted_at)""",
        """CREATE INDEX IF NOT EXISTS idx_skill_publish_tokens_consumed
           ON skill_publish_approval_tokens (consumed_at)""",
        # MCP: owner tracking for object ACL
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS owner_im_subject VARCHAR",
        # PR1-RBAC: user_api_tokens index (conditional, table created by metadata.create_all)
        """CREATE INDEX IF NOT EXISTS idx_api_tokens_hash_active
           ON user_api_tokens(token_hash) WHERE revoked_at IS NULL""",
        # PR4-RBAC: data isolation columns
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS owner_user_id VARCHAR",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS visibility_scope VARCHAR DEFAULT 'user'",
        "ALTER TABLE review_cases ADD COLUMN IF NOT EXISTS owner_user_id VARCHAR",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS owner_user_id VARCHAR DEFAULT 'system'",
        "ALTER TABLE skills ADD COLUMN IF NOT EXISTS visibility_scope VARCHAR DEFAULT 'user'",
        "ALTER TABLE skills ALTER COLUMN visibility_scope SET DEFAULT 'user'",
        # PR5: skill_ids dual-stack transition
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS skill_ids_json TEXT",
        # General skill platform v1 PR1: additive schema, keeping legacy writers alive.
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS selected_skills_json TEXT",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS catalog_snapshot_hash VARCHAR",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS skill_id VARCHAR REFERENCES skills(skill_id)",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS capability_type VARCHAR DEFAULT 'chart_qc'",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS status VARCHAR DEFAULT 'pending'",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS sequence_no INTEGER DEFAULT 0",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS error_text TEXT",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS attempt_no INTEGER DEFAULT 1",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS superseded_by VARCHAR REFERENCES qc_run(qc_run_id)",
        # execution_path: only the cheap parts run in init_pg_tables on a
        # large existing qc_run. ADD COLUMN with a constant DEFAULT is O(1)
        # on PostgreSQL 11+, and the CHECK constraint (when added) is added
        # NOT VALID so it doesn't scan the table at startup.
        # The expensive parts — UPDATE qc_run SET execution_path='v1', the
        # ALTER COLUMN SET NOT NULL rewrite, and VALIDATE CONSTRAINT — are
        # left for an explicit batched migration (see scripts/migrations/
        # qc_run_execution_path_backfill.md or operator runbook). Fresh DBs
        # come out of metadata.create_all() already strict (NOT NULL + tight
        # CHECK), so this block guards the loose CHECK behind IF NOT EXISTS
        # to avoid downgrading the constraint on a freshly-init DB.
        "ALTER TABLE qc_run ADD COLUMN IF NOT EXISTS execution_path VARCHAR DEFAULT 'v1'",
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'ck_qc_run_execution_path'
                  AND conrelid = 'qc_run'::regclass
            ) THEN
                ALTER TABLE qc_run
                  ADD CONSTRAINT ck_qc_run_execution_path
                  CHECK (execution_path IS NULL OR execution_path IN ('v1','v2_declarative')) NOT VALID;
            END IF;
        END $$""",
        """DO $$ BEGIN
            ALTER TABLE qc_run DROP CONSTRAINT IF EXISTS qc_run_review_run_id_fkey;
            ALTER TABLE qc_run
              ADD CONSTRAINT qc_run_review_run_id_fkey
              FOREIGN KEY (review_run_id) REFERENCES review_runs(run_id) ON DELETE CASCADE;
        END $$""",
        "ALTER TABLE qc_run DROP CONSTRAINT IF EXISTS uq_qc_run_review_run_id",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS case_skill_run_id VARCHAR REFERENCES qc_run(qc_run_id)",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS capability_type VARCHAR",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS source VARCHAR DEFAULT 'llm'",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS evidence_status VARCHAR DEFAULT 'anchored'",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS parent_finding_id VARCHAR REFERENCES findings(finding_id) ON DELETE SET NULL",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS severity VARCHAR",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS title TEXT",
        "ALTER TABLE findings ADD COLUMN IF NOT EXISTS payload_json TEXT",
        "ALTER TABLE evidence_links ALTER COLUMN finding_id DROP NOT NULL",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS source_subkind VARCHAR",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS provenance_json TEXT",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS chart_document_id VARCHAR REFERENCES chart_document(chart_document_id)",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS chart_section_id VARCHAR REFERENCES chart_section(chart_section_id)",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS kb_chunk_id VARCHAR",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS anchor_owner_kind VARCHAR",
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS anchor_owner_id VARCHAR",
        "ALTER TABLE audit_runs ADD COLUMN IF NOT EXISTS evidence_status_breakdown_json TEXT",
        """CREATE TABLE IF NOT EXISTS artifact_template (
           template_id VARCHAR PRIMARY KEY,
           artifact_kind VARCHAR NOT NULL,
           version INTEGER NOT NULL,
           schema_json TEXT NOT NULL,
           render_config_json TEXT,
           is_current BOOLEAN NOT NULL DEFAULT FALSE,
           created_at VARCHAR NOT NULL,
           updated_at VARCHAR NOT NULL,
           CONSTRAINT uq_artifact_template_kind_version UNIQUE(artifact_kind, version)
        )""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_artifact_template_current
           ON artifact_template(artifact_kind) WHERE is_current = TRUE""",
        """CREATE TABLE IF NOT EXISTS review_artifact (
           artifact_id VARCHAR PRIMARY KEY,
           review_run_id VARCHAR NOT NULL REFERENCES review_runs(run_id),
           case_skill_run_id VARCHAR NOT NULL REFERENCES qc_run(qc_run_id) ON DELETE CASCADE,
           artifact_kind VARCHAR NOT NULL,
           template_id VARCHAR REFERENCES artifact_template(template_id),
           title VARCHAR,
           status VARCHAR NOT NULL DEFAULT 'draft',
           content_json TEXT NOT NULL,
           created_at VARCHAR NOT NULL,
           updated_at VARCHAR NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS idx_review_artifact_review_run ON review_artifact(review_run_id)",
        "CREATE INDEX IF NOT EXISTS idx_review_artifact_case_skill_run ON review_artifact(case_skill_run_id)",
        """CREATE TABLE IF NOT EXISTS artifact_block_evidence (
           block_evidence_id VARCHAR PRIMARY KEY,
           artifact_id VARCHAR NOT NULL REFERENCES review_artifact(artifact_id) ON DELETE CASCADE,
           block_id VARCHAR NOT NULL,
           evidence_id VARCHAR REFERENCES evidence_links(evidence_id),
           created_at VARCHAR NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS idx_artifact_block_evidence_artifact ON artifact_block_evidence(artifact_id)",
        "CREATE INDEX IF NOT EXISTS idx_findings_case_skill_run ON findings(case_skill_run_id)",
        "CREATE INDEX IF NOT EXISTS idx_findings_capability ON findings(capability_type)",
        "CREATE INDEX IF NOT EXISTS idx_findings_evidence_status ON findings(evidence_status)",
        "CREATE INDEX IF NOT EXISTS idx_evidence_links_anchor_owner ON evidence_links(anchor_owner_kind, anchor_owner_id)",
        "CREATE INDEX IF NOT EXISTS idx_evidence_links_chart_section ON evidence_links(chart_section_id)",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_case_skill_run_attempt
           ON qc_run(review_run_id, skill_id, attempt_no)""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_case_skill_run_active
           ON qc_run(review_run_id, skill_id)
           WHERE is_active = TRUE""",
        "ALTER TABLE qc_run ALTER COLUMN capability_type DROP DEFAULT",
        """UPDATE qc_run
           SET capability_type = COALESCE(capability_type, 'chart_qc'),
               status = COALESCE(status, 'pending'),
               sequence_no = COALESCE(sequence_no, 0),
               attempt_no = COALESCE(attempt_no, 1),
               is_active = COALESCE(is_active, TRUE)""",
        """INSERT INTO qc_run(
             qc_run_id, review_run_id, run_type, schema_version, dirty_tree,
             capability_type, status, sequence_no, attempt_no, is_active
           )
           SELECT CONCAT(f.run_id, '::legacy-csr'), f.run_id, 'full', 'v1_pr1', FALSE,
                  COALESCE(s.capability_type, 'legacy_case_review'), 'succeeded', 0, 1, TRUE
           FROM (SELECT DISTINCT run_id FROM findings WHERE case_skill_run_id IS NULL) f
           LEFT JOIN review_runs rr ON rr.run_id = f.run_id
           LEFT JOIN skills s ON s.skill_id = rr.primary_skill_id
           WHERE NOT EXISTS (SELECT 1 FROM qc_run qr WHERE qr.review_run_id = f.run_id)""",
        """UPDATE findings f
           SET case_skill_run_id = COALESCE(f.case_skill_run_id, qr.qc_run_id),
               capability_type = COALESCE(f.capability_type, qr.capability_type, s.capability_type, 'legacy_case_review'),
               source = COALESCE(f.source, 'llm'),
               evidence_status = COALESCE(
                   f.evidence_status,
                   CASE
                     WHEN COALESCE(f.blocked, 0) <> 0 THEN 'blocked'
                     WHEN EXISTS (SELECT 1 FROM evidence_links ev WHERE ev.finding_id = f.finding_id) THEN 'anchored'
                     WHEN f.finding_type IN ('insufficient_info', 'insufficient') THEN 'needs_evidence'
                     ELSE 'needs_evidence'
                   END
               )
           FROM review_runs rr
           LEFT JOIN qc_run qr ON qr.review_run_id = rr.run_id
           LEFT JOIN skills s ON s.skill_id = rr.primary_skill_id
           WHERE rr.run_id = f.run_id
             AND (
               f.case_skill_run_id IS NULL
               OR f.capability_type IS NULL
               OR f.source IS NULL
               OR f.evidence_status IS NULL
             )""",
        """UPDATE findings
           SET payload_json = COALESCE(payload_json, jsonb_build_object('legacy_original_finding_type', finding_type)::text),
               finding_type = 'insufficient_info'
           WHERE evidence_status = 'needs_evidence'
             AND COALESCE(blocked, 0) = 0
             AND finding_type NOT IN ('insufficient_info', 'insufficient')""",
        """UPDATE evidence_links
           SET anchor_owner_kind = COALESCE(anchor_owner_kind, CASE WHEN finding_id IS NOT NULL THEN 'finding' ELSE anchor_owner_kind END),
               anchor_owner_id = COALESCE(anchor_owner_id, finding_id)
           WHERE anchor_owner_kind IS NULL OR anchor_owner_id IS NULL""",
        """UPDATE review_runs rr
           SET selected_skills_json = (
             SELECT jsonb_agg(jsonb_build_object(
               'skill_id', sid,
               'skill_version_id', NULL,
               'version_label', NULL,
               'capability_type', COALESCE((SELECT s.capability_type FROM skills s WHERE s.skill_id = sid), 'legacy_case_review'),
               'sequence_no', idx - 1,
               'attempt_no', 1
             ))::text
             FROM jsonb_array_elements_text(rr.skill_ids_json::jsonb) WITH ORDINALITY AS arr(sid, idx)
           )
           WHERE rr.selected_skills_json IS NULL
             AND rr.skill_ids_json IS NOT NULL
             AND rr.status IN ('success', 'failed', 'blocked', 'cancelled')""",
        """DO $$ BEGIN
            ALTER TABLE review_runs DROP CONSTRAINT IF EXISTS ck_review_runs_status;
            ALTER TABLE review_runs
              ADD CONSTRAINT ck_review_runs_status
              CHECK (status IN ('enqueueing','queued','running','success','failed','cancelled','blocked','partial_failed'));
        END $$""",
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_case_skill_run_status'
                  AND conrelid = 'qc_run'::regclass
            ) THEN
                ALTER TABLE qc_run
                  ADD CONSTRAINT ck_case_skill_run_status
                  CHECK (status IS NULL OR status IN ('pending','running','succeeded','failed','cancelled'));
            END IF;
        END $$""",
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_findings_evidence_status'
                  AND conrelid = 'findings'::regclass
            ) THEN
                ALTER TABLE findings
                  ADD CONSTRAINT ck_findings_evidence_status
                  CHECK (evidence_status IS NULL OR evidence_status IN ('anchored','needs_evidence','observation_unanchored','blocked'));
            END IF;
        END $$""",
        """DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_evidence_anchor_owner'
                  AND conrelid = 'evidence_links'::regclass
            ) THEN
                ALTER TABLE evidence_links
                  ADD CONSTRAINT ck_evidence_anchor_owner
                  CHECK (
                    (anchor_owner_kind IS NULL AND anchor_owner_id IS NULL)
                    OR
                    (anchor_owner_kind IN ('finding','artifact_block') AND anchor_owner_id IS NOT NULL)
                  );
            END IF;
        END $$""",
        "ALTER TABLE qc_run ALTER COLUMN capability_type SET NOT NULL",
        "ALTER TABLE qc_run ALTER COLUMN status SET NOT NULL",
        "ALTER TABLE qc_run ALTER COLUMN sequence_no SET NOT NULL",
        "ALTER TABLE qc_run ALTER COLUMN attempt_no SET NOT NULL",
        "ALTER TABLE qc_run ALTER COLUMN is_active SET NOT NULL",
        "ALTER TABLE findings ALTER COLUMN case_skill_run_id SET NOT NULL",
        "ALTER TABLE findings ALTER COLUMN capability_type SET NOT NULL",
        "ALTER TABLE findings ALTER COLUMN source SET NOT NULL",
        "ALTER TABLE findings ALTER COLUMN evidence_status SET NOT NULL",
        "ALTER TABLE evidence_links ALTER COLUMN anchor_owner_kind SET NOT NULL",
        "ALTER TABLE evidence_links ALTER COLUMN anchor_owner_id SET NOT NULL",
        """CREATE OR REPLACE VIEW case_skill_run AS
           SELECT
             qc_run_id AS case_skill_run_id,
             review_run_id,
             source_file_id,
             run_type,
             schema_version,
             parser_version,
             rulebase_version AS catalog_hash,
             prompt_version,
             model_name,
             git_sha,
             branch,
             dirty_tree,
             skill_id,
             capability_type,
             status,
             sequence_no,
             started_at,
             completed_at,
             error_text,
             attempt_no,
             is_active,
             superseded_by,
             execution_path
           FROM qc_run""",
        # PR-B4: platform context columns on review_runs
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS platform_context_json TEXT",
        # PR-A2b: case_document_sections cache table
        """CREATE TABLE IF NOT EXISTS case_document_sections (
           case_id VARCHAR NOT NULL REFERENCES review_cases(case_id),
           section_schema_hash VARCHAR(64) NOT NULL,
           case_version INTEGER NOT NULL,
           PRIMARY KEY (case_id, section_schema_hash),
           sections_json TEXT NOT NULL,
           scan_summary_json TEXT,
           source_run_id VARCHAR REFERENCES review_runs(run_id),
           section_status VARCHAR NOT NULL DEFAULT 'pending',
           error_text TEXT,
           created_at VARCHAR NOT NULL,
           updated_at VARCHAR NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS idx_case_doc_sections_status
           ON case_document_sections (section_status)""",
        """CREATE INDEX IF NOT EXISTS idx_case_doc_sections_source_run
           ON case_document_sections (source_run_id)""",
        # Chart-QC 0603: one current medical-record map per case.
        # Migrate existing single-key case_document_sections to composite key
        # (safe if table was just created with composite key — the DO block checks first)
        """DO $$ BEGIN
            IF EXISTS (
                SELECT 1
                FROM pg_constraint c
                JOIN pg_class t ON t.oid = c.conrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                WHERE n.nspname = current_schema()
                  AND t.relname = 'case_document_sections'
                  AND c.contype = 'p'
                  AND cardinality(c.conkey) = 1
                  AND EXISTS (
                      SELECT 1
                      FROM pg_attribute a
                      WHERE a.attrelid = c.conrelid
                        AND a.attnum = c.conkey[1]
                        AND a.attname = 'case_id'
                  )
            ) THEN
                -- Old single-column PK exists; drop data and recreate with composite key
                DELETE FROM case_document_sections;
                ALTER TABLE case_document_sections DROP CONSTRAINT case_document_sections_pkey;
                ALTER TABLE case_document_sections ADD PRIMARY KEY (case_id, section_schema_hash);
            END IF;
        END $$""",
        # Replace only the old tool_call_id-only index; preserve the target.
        """DO $$ BEGIN
             IF NOT EXISTS (
               SELECT 1 FROM pg_index i
               WHERE i.indexrelid=to_regclass('idx_chat_messages_tool_result_unique')
                 AND i.indrelid='chat_messages'::regclass AND i.indisunique AND i.indisvalid
                 AND i.indnkeyatts=2 AND i.indnatts=2
                 AND pg_get_indexdef(i.indexrelid,1,true)='session_id'
                 AND pg_get_indexdef(i.indexrelid,2,true)='tool_call_id'
                 AND pg_get_expr(i.indpred,i.indrelid) =
                     '((tool_call_id IS NOT NULL) AND ((message_type)::text = ''tool_result''::text))'
             ) THEN
               DROP INDEX IF EXISTS idx_chat_messages_tool_result_unique;
               CREATE UNIQUE INDEX idx_chat_messages_tool_result_unique
                 ON chat_messages (session_id,tool_call_id)
                 WHERE tool_call_id IS NOT NULL AND message_type='tool_result';
             END IF;
           END $$""",
        # ─── Document IR / unified ingest convergence (D2/D7/D8/D10/D11/D14) ───
        # These run last because they relax constraints created above and add
        # cross-references between kb_documents, document_parse_runs and the new
        # request table. Every statement is idempotent.
        """CREATE TABLE IF NOT EXISTS document_ingest_requests (
          request_id TEXT PRIMARY KEY,
          source_document_id TEXT NOT NULL REFERENCES documents(document_id),
          source_file_id TEXT,
          source_file_sha256 TEXT,
          operation_kind TEXT NOT NULL,
          requested_identity_hash TEXT,
          target_parse_run_id TEXT,
          expected_old_active_parse_run_id TEXT,
          request_status TEXT NOT NULL DEFAULT 'queued',
          last_completed_stage TEXT,
          stage_receipts_json TEXT,
          queue_job_id TEXT,
          lease_owner_token TEXT,
          lease_epoch INTEGER NOT NULL DEFAULT 0,
          lease_expires_at TIMESTAMPTZ,
          failure_stage TEXT,
          failure_code TEXT,
          failure_detail TEXT,
          created_by TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL)""",
        """DO $$ BEGIN
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_ingest_requests_operation') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT ck_document_ingest_requests_operation
                 CHECK (operation_kind IN ('ensure','reparse','projection_repair','migration'));
             END IF;
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_ingest_requests_status') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT ck_document_ingest_requests_status
                 CHECK (request_status IN ('queued','running','success','partial','failed'));
             END IF;
           END $$""",
        "CREATE INDEX IF NOT EXISTS idx_document_ingest_requests_document ON document_ingest_requests(source_document_id,created_at)",
        "CREATE INDEX IF NOT EXISTS idx_document_ingest_requests_status ON document_ingest_requests(request_status,lease_expires_at)",
        # Gate 1: layer-specific request identities and exact expected-old pair.
        # All columns stay nullable so installing schema cannot change v2 flow.
        "ALTER TABLE document_ingest_requests ADD COLUMN IF NOT EXISTS requested_parse_fact_identity_hash TEXT",
        "ALTER TABLE document_ingest_requests ADD COLUMN IF NOT EXISTS requested_annotation_identity_hash TEXT",
        "ALTER TABLE document_ingest_requests ADD COLUMN IF NOT EXISTS requested_projection_identity_hash TEXT",
        "ALTER TABLE document_ingest_requests ADD COLUMN IF NOT EXISTS target_structure_annotation_id TEXT",
        "ALTER TABLE document_ingest_requests ADD COLUMN IF NOT EXISTS target_projection_id TEXT",
        "ALTER TABLE document_ingest_requests ADD COLUMN IF NOT EXISTS structure_repair_id TEXT",
        "ALTER TABLE document_ingest_requests ADD COLUMN IF NOT EXISTS expected_old_active_retrieval_projection_id TEXT",
        # The operation enum existed before structure_repair; IF NOT EXISTS
        # would preserve the stale CHECK and reject every new request.
        """DO $$ BEGIN
             IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_ingest_requests_operation') THEN
               ALTER TABLE document_ingest_requests DROP CONSTRAINT ck_document_ingest_requests_operation;
             END IF;
             ALTER TABLE document_ingest_requests ADD CONSTRAINT ck_document_ingest_requests_operation
               CHECK (operation_kind IN ('ensure','reparse','projection_repair','structure_repair','migration'));
           END $$""",
        """DO $$ BEGIN
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_ingest_requests_repair_target') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT ck_document_ingest_requests_repair_target
                 CHECK (operation_kind <> 'projection_repair' OR target_parse_run_id IS NOT NULL) NOT VALID;
             END IF;
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_ingest_requests_projection_identity_parent') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT ck_document_ingest_requests_projection_identity_parent
                 CHECK (requested_projection_identity_hash IS NULL OR requested_annotation_identity_hash IS NOT NULL) NOT VALID;
             END IF;
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_ingest_requests_annotation_identity_parent') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT ck_document_ingest_requests_annotation_identity_parent
                 CHECK (requested_annotation_identity_hash IS NULL OR requested_parse_fact_identity_hash IS NOT NULL) NOT VALID;
             END IF;
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_ingest_requests_structure_repair_target') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT ck_document_ingest_requests_structure_repair_target
                 CHECK (operation_kind <> 'structure_repair' OR structure_repair_id IS NOT NULL) NOT VALID;
             END IF;
           END $$""",
        # document_parse_runs: canonical ownership columns + constraint relaxation.
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS source_document_id TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS origin_ingest_request_id TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS parse_input_identity_hash TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS parse_fact_identity_hash TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS structure_repair_id TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS base_parse_fact_identity_hash TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS parse_policy_snapshot_json TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS graph_status TEXT DEFAULT 'not_applicable'",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS graph_error_code TEXT",
        "ALTER TABLE document_parse_runs ADD COLUMN IF NOT EXISTS ocr_quality_json JSONB",
        """CREATE TABLE IF NOT EXISTS document_structure_repairs (
          repair_id TEXT PRIMARY KEY,
          source_document_id TEXT NOT NULL REFERENCES documents(document_id),
          source_file_id TEXT NOT NULL REFERENCES files(file_id),
          source_file_sha256 TEXT NOT NULL,
          base_parse_run_id TEXT NOT NULL REFERENCES document_parse_runs(parse_run_id),
          base_document_ir_hash TEXT NOT NULL,
          raw_artifact_hash TEXT NOT NULL,
          source_item_id TEXT NOT NULL,
          source_blocks_json TEXT NOT NULL,
          candidate_hash TEXT NOT NULL,
          repair_kind TEXT NOT NULL CHECK (repair_kind IN ('table','figure_graph','text_supplement','page_text')),
          repair_payload_json TEXT NOT NULL,
          source_span_receipts_json TEXT NOT NULL,
          repair_hash TEXT NOT NULL,
          created_by TEXT NOT NULL,
          created_at TEXT NOT NULL,
          UNIQUE(source_document_id,base_parse_run_id,source_item_id,repair_hash))""",
        "CREATE INDEX IF NOT EXISTS idx_document_structure_repairs_document ON document_structure_repairs(source_document_id,created_at)",
        """DO $$ BEGIN
             IF EXISTS (
               SELECT 1 FROM pg_constraint
                WHERE conname='document_structure_repairs_repair_kind_check'
                  AND conrelid='document_structure_repairs'::regclass
             ) THEN
               ALTER TABLE document_structure_repairs
                 DROP CONSTRAINT document_structure_repairs_repair_kind_check;
             END IF;
             IF EXISTS (
               SELECT 1 FROM pg_constraint
                WHERE conname='ck_document_structure_repairs_kind'
                  AND conrelid='document_structure_repairs'::regclass
                  AND pg_get_constraintdef(oid) NOT LIKE '%page_text%'
             ) THEN
               ALTER TABLE document_structure_repairs DROP CONSTRAINT ck_document_structure_repairs_kind;
             END IF;
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
                WHERE conname='ck_document_structure_repairs_kind'
                  AND conrelid='document_structure_repairs'::regclass
             ) THEN
               ALTER TABLE document_structure_repairs ADD CONSTRAINT ck_document_structure_repairs_kind
                 CHECK (repair_kind IN ('table','figure_graph','text_supplement','page_text')) NOT VALID;
             END IF;
           END $$""",
        """DO $$ BEGIN
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_document_ingest_requests_structure_repair') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT fk_document_ingest_requests_structure_repair
                 FOREIGN KEY (structure_repair_id) REFERENCES document_structure_repairs(repair_id) NOT VALID;
             END IF;
           END $$""",
        "ALTER TABLE document_parse_runs ALTER COLUMN distillation_run_id DROP NOT NULL",
        "ALTER TABLE document_parse_runs ALTER COLUMN document_id DROP NOT NULL",
        "ALTER TABLE document_parse_runs ALTER COLUMN parser_backend DROP NOT NULL",
        "ALTER TABLE document_parse_runs ALTER COLUMN parse_plan_hash DROP NOT NULL",
        "ALTER TABLE document_parse_runs ALTER COLUMN document_ir_hash DROP NOT NULL",
        "ALTER TABLE document_parse_runs ALTER COLUMN coverage_state_hash DROP NOT NULL",
        "ALTER TABLE document_parse_runs ALTER COLUMN artifact_paths_json DROP NOT NULL",
        # parse_strategy stays NOT NULL on purpose: the worker must resolve the
        # OCR policy before it is allowed to create a parse row at all (D2 item 6).
        """DO $$ BEGIN
             IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname='uq_document_parse_runs_distillation_run') THEN
               ALTER TABLE document_parse_runs DROP CONSTRAINT uq_document_parse_runs_distillation_run;
             END IF;
             IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname='document_parse_runs_distillation_run_id_key') THEN
               ALTER TABLE document_parse_runs DROP CONSTRAINT document_parse_runs_distillation_run_id_key;
             END IF;
             IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_parse_runs_status') THEN
               ALTER TABLE document_parse_runs DROP CONSTRAINT ck_document_parse_runs_status;
             END IF;
             ALTER TABLE document_parse_runs ADD CONSTRAINT ck_document_parse_runs_status
               CHECK (parse_status IN ('queued','running','success','partial','failed'));
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_document_parse_runs_graph_status') THEN
               ALTER TABLE document_parse_runs ADD CONSTRAINT ck_document_parse_runs_graph_status
                 CHECK (graph_status IS NULL OR graph_status IN ('not_applicable','pending','verified','failed'));
             END IF;
           END $$""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_document_parse_runs_distillation_run
           ON document_parse_runs(distillation_run_id) WHERE distillation_run_id IS NOT NULL""",
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_document_parse_runs_origin_request
           ON document_parse_runs(origin_ingest_request_id) WHERE origin_ingest_request_id IS NOT NULL""",
        "CREATE INDEX IF NOT EXISTS idx_document_parse_runs_source_document ON document_parse_runs(source_document_id,created_at)",
        "CREATE INDEX IF NOT EXISTS idx_document_parse_runs_identity ON document_parse_runs(parse_input_identity_hash)",
        "CREATE INDEX IF NOT EXISTS idx_document_parse_runs_fact_identity ON document_parse_runs(source_document_id,parse_fact_identity_hash,created_at)",
        # Bidirectional nullable FKs, added after both tables exist.
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_document_ingest_requests_target_parse_run') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT fk_document_ingest_requests_target_parse_run
                 FOREIGN KEY (target_parse_run_id) REFERENCES document_parse_runs(parse_run_id);
             END IF; END $$""",
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_document_parse_runs_origin_request') THEN
               ALTER TABLE document_parse_runs ADD CONSTRAINT fk_document_parse_runs_origin_request
                 FOREIGN KEY (origin_ingest_request_id) REFERENCES document_ingest_requests(request_id);
             END IF; END $$""",
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_document_parse_runs_source_document') THEN
               ALTER TABLE document_parse_runs ADD CONSTRAINT fk_document_parse_runs_source_document
                 FOREIGN KEY (source_document_id) REFERENCES documents(document_id);
             END IF; END $$""",
        # distilled_documents keeps existing as the workbench identity, but D2
        # reverses the ownership: it now *references* the canonical document
        # instead of the parse run depending on it.
        "ALTER TABLE distilled_documents ADD COLUMN IF NOT EXISTS source_document_id TEXT",
        """DO $$ BEGIN
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_distilled_documents_source_document') THEN
               ALTER TABLE distilled_documents ADD CONSTRAINT fk_distilled_documents_source_document
                 FOREIGN KEY (source_document_id) REFERENCES kb_documents(doc_id);
             END IF;
           END $$""",
        "CREATE INDEX IF NOT EXISTS idx_distilled_documents_source_document ON distilled_documents(source_document_id)",
        # kb_chunks: versioned local projection (D7).
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS parse_run_id TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS chunk_kind TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS page_order_index INTEGER",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS unit_index INTEGER",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS source_ref_json TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS text_hash TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS projection_hash TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS projection_status TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS projection_write_token TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS projection_id TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS structure_annotation_id TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS source_unit_id TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS semantic_parent_id TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS child_order_in_parent INTEGER",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS window_index INTEGER",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS window_count INTEGER",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS evidence_text TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS search_text TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS evidence_text_hash TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS search_text_hash TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS section_path_json JSONB",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS structure_source_kind TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS lexical_analyzer_version TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS retrieval_tier TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS lifecycle_identity TEXT",
        "ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS lifecycle_hash TEXT",
        "CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc_run_order ON kb_chunks(doc_id,parse_run_id,chunk_order)",
        "CREATE INDEX IF NOT EXISTS idx_kb_chunks_run_chunk ON kb_chunks(parse_run_id,kb_chunk_id)",
        "CREATE INDEX IF NOT EXISTS idx_kb_chunks_projection_order ON kb_chunks(doc_id,parse_run_id,projection_id,chunk_order)",
        "CREATE INDEX IF NOT EXISTS idx_kb_chunks_projection_parent ON kb_chunks(projection_id,semantic_parent_id,child_order_in_parent)",
        "CREATE INDEX IF NOT EXISTS idx_kb_chunks_tier_lifecycle ON kb_chunks(retrieval_tier,lifecycle_identity,lifecycle_hash)",
        # kb_documents: latest/active pointers + availability (D8).
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS latest_parse_run_id TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS active_parse_run_id TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS active_retrieval_projection_id TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS active_projection_hash TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS last_ingest_stage TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS current_ingest_request_id TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS availability_state TEXT DEFAULT 'processing'",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS ingest_warning_codes_json TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS retrieval_tier TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS lifecycle_identity TEXT",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS lifecycle_hash TEXT",
        """DO $$ BEGIN
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_kb_documents_active_parse_run') THEN
               ALTER TABLE kb_documents ADD CONSTRAINT fk_kb_documents_active_parse_run
                 FOREIGN KEY (active_parse_run_id) REFERENCES document_parse_runs(parse_run_id);
             END IF;
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_kb_documents_latest_parse_run') THEN
               ALTER TABLE kb_documents ADD CONSTRAINT fk_kb_documents_latest_parse_run
                 FOREIGN KEY (latest_parse_run_id) REFERENCES document_parse_runs(parse_run_id);
             END IF;
             IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_kb_documents_current_ingest_request') THEN
               ALTER TABLE kb_documents ADD CONSTRAINT fk_kb_documents_current_ingest_request
                 FOREIGN KEY (current_ingest_request_id) REFERENCES document_ingest_requests(request_id);
             END IF;
           END $$""",
        # Exact v3 scope FKs.  Composite keys prevent a projection or
        # annotation from being attached to a different document/parse run.
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_kb_documents_active_retrieval_projection') THEN
               ALTER TABLE kb_documents ADD CONSTRAINT fk_kb_documents_active_retrieval_projection
                 FOREIGN KEY (active_retrieval_projection_id, doc_id, active_parse_run_id)
                 REFERENCES document_retrieval_projections(projection_id, source_document_id, parse_run_id);
             END IF; END $$""",
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_kb_chunks_projection_scope') THEN
               ALTER TABLE kb_chunks ADD CONSTRAINT fk_kb_chunks_projection_scope
                 FOREIGN KEY (projection_id, doc_id, parse_run_id)
                 REFERENCES document_retrieval_projections(projection_id, source_document_id, parse_run_id);
             END IF; END $$""",
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_kb_chunks_annotation_scope') THEN
               ALTER TABLE kb_chunks ADD CONSTRAINT fk_kb_chunks_annotation_scope
                 FOREIGN KEY (structure_annotation_id, doc_id, parse_run_id)
                 REFERENCES document_structure_annotations(annotation_id, source_document_id, parse_run_id);
             END IF; END $$""",
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_document_ingest_requests_target_annotation_scope') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT fk_document_ingest_requests_target_annotation_scope
                 FOREIGN KEY (target_structure_annotation_id, source_document_id, target_parse_run_id)
                 REFERENCES document_structure_annotations(annotation_id, source_document_id, parse_run_id);
             END IF; END $$""",
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_document_ingest_requests_target_projection_scope') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT fk_document_ingest_requests_target_projection_scope
                 FOREIGN KEY (target_projection_id, source_document_id, target_parse_run_id)
                 REFERENCES document_retrieval_projections(projection_id, source_document_id, parse_run_id);
             END IF; END $$""",
        """DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_document_ingest_requests_expected_projection_scope') THEN
               ALTER TABLE document_ingest_requests ADD CONSTRAINT fk_document_ingest_requests_expected_projection_scope
                 FOREIGN KEY (expected_old_active_retrieval_projection_id, source_document_id, expected_old_active_parse_run_id)
                 REFERENCES document_retrieval_projections(projection_id, source_document_id, parse_run_id);
             END IF; END $$""",
        "CREATE INDEX IF NOT EXISTS idx_document_structure_annotations_document ON document_structure_annotations(source_document_id,parse_run_id,created_at)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_document_structure_annotations_verified_identity ON document_structure_annotations(parse_run_id,annotation_identity_hash) WHERE status='verified'",
        # v2 annotations add non-exhaustive semantic groups nested within a
        # numbered section. Existing databases retain the original check
        # constraint, so replace it explicitly and idempotently.
        """DO $$ BEGIN
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname='ck_document_structure_nodes_kind'
                 AND conrelid='document_structure_nodes'::regclass
                 AND pg_get_constraintdef(oid) LIKE '%semantic_group%'
             ) THEN
               IF EXISTS (
                 SELECT 1 FROM pg_constraint
                 WHERE conname='ck_document_structure_nodes_kind'
                   AND conrelid='document_structure_nodes'::regclass
               ) THEN
                 ALTER TABLE document_structure_nodes
                   DROP CONSTRAINT ck_document_structure_nodes_kind;
               END IF;
               ALTER TABLE document_structure_nodes
                 ADD CONSTRAINT ck_document_structure_nodes_kind
                 CHECK (node_kind IN ('section','semantic_group','list_group'));
             END IF;
           END $$""",
        # The first vNext draft compared page-local order indexes even when a
        # node crossed pages.  Existing databases can therefore retain an old
        # constraint that rejects a valid span such as page 1/order 2 through
        # page 10/order 1.  Give the corrected lexicographic constraint a new
        # name so the migration is both detectable and idempotent.
        """DO $$ BEGIN
             IF EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname='ck_document_structure_nodes_range'
                 AND conrelid='document_structure_nodes'::regclass
             ) THEN
               ALTER TABLE document_structure_nodes
                 DROP CONSTRAINT ck_document_structure_nodes_range;
             END IF;
             IF NOT EXISTS (
               SELECT 1 FROM pg_constraint
               WHERE conname='ck_document_structure_nodes_range_v2'
                 AND conrelid='document_structure_nodes'::regclass
             ) THEN
               ALTER TABLE document_structure_nodes
                 ADD CONSTRAINT ck_document_structure_nodes_range_v2 CHECK (
                   end_page_number > start_page_number OR
                   (end_page_number = start_page_number AND
                    end_page_order_index >= start_page_order_index)
                 );
             END IF;
           END $$""",
        "CREATE INDEX IF NOT EXISTS idx_document_structure_nodes_annotation ON document_structure_nodes(annotation_id,start_page_order_index)",
        "CREATE INDEX IF NOT EXISTS idx_document_structure_nodes_parent ON document_structure_nodes(annotation_id,parent_node_id)",
        "CREATE INDEX IF NOT EXISTS idx_document_retrieval_projections_identity_status ON document_retrieval_projections(source_document_id,parse_run_id,projection_identity_hash,status)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_document_retrieval_projections_one_active ON document_retrieval_projections(source_document_id) WHERE status='active'",
        # State-machine and immutable-artifact guards from D15.  These triggers
        # are additive: no v2 row references the new tables yet.
        """CREATE OR REPLACE FUNCTION enforce_document_structure_annotation_transition()
           RETURNS trigger AS $$
           BEGIN
             IF OLD.status = 'verified' THEN
               IF NEW.status <> 'verified'
                  OR NEW.annotation_identity_hash IS DISTINCT FROM OLD.annotation_identity_hash
                  OR NEW.annotation_hash IS DISTINCT FROM OLD.annotation_hash
                  OR NEW.document_ir_hash IS DISTINCT FROM OLD.document_ir_hash
                  OR NEW.artifact_path IS DISTINCT FROM OLD.artifact_path
                  OR NEW.verified_at IS DISTINCT FROM OLD.verified_at THEN
                 RAISE EXCEPTION 'annotation_verified_immutable';
               END IF;
             ELSIF OLD.status = 'failed' AND NEW IS DISTINCT FROM OLD THEN
               RAISE EXCEPTION 'annotation_failed_terminal';
             ELSIF OLD.status = 'staged' AND NEW.status NOT IN ('staged','verified','failed') THEN
               RAISE EXCEPTION 'annotation_invalid_transition';
             END IF;
             IF NEW.status = 'verified' AND (NEW.annotation_hash IS NULL OR NEW.artifact_path IS NULL OR NEW.verified_at IS NULL) THEN
               RAISE EXCEPTION 'annotation_verification_incomplete';
             END IF;
             RETURN NEW;
           END;
           $$ LANGUAGE plpgsql""",
        """CREATE TRIGGER trg_document_structure_annotation_transition
           BEFORE UPDATE ON document_structure_annotations
           FOR EACH ROW EXECUTE FUNCTION enforce_document_structure_annotation_transition()""",
        """CREATE OR REPLACE FUNCTION enforce_document_retrieval_projection_transition()
           RETURNS trigger AS $$
           BEGIN
             IF OLD.status IN ('verified','active','superseded') THEN
               IF NEW.projection_identity_hash IS DISTINCT FROM OLD.projection_identity_hash
                  OR NEW.projection_hash IS DISTINCT FROM OLD.projection_hash
                  OR NEW.structure_annotation_id IS DISTINCT FROM OLD.structure_annotation_id
                  OR NEW.write_token IS DISTINCT FROM OLD.write_token
                  OR NEW.chunk_count IS DISTINCT FROM OLD.chunk_count
                  OR NEW.parent_count IS DISTINCT FROM OLD.parent_count
                  OR NEW.stats_json IS DISTINCT FROM OLD.stats_json
                  OR NEW.artifact_path IS DISTINCT FROM OLD.artifact_path
                  OR NEW.verified_at IS DISTINCT FROM OLD.verified_at THEN
                 RAISE EXCEPTION 'projection_verified_immutable';
               END IF;
             END IF;
             IF OLD.status = 'staged' AND NEW.status NOT IN ('staged','verified','failed')
                OR OLD.status = 'verified' AND NEW.status NOT IN ('verified','active','failed')
                OR OLD.status = 'active' AND NEW.status NOT IN ('active','superseded')
                OR OLD.status = 'superseded' AND (
                     NEW.status NOT IN ('superseded','active')
                     OR NEW.status = 'active' AND
                        current_setting(
                          'yxdp2.allow_projection_rollback_reactivation', true
                        ) IS DISTINCT FROM 'on'
                   )
                OR OLD.status = 'failed' AND NEW IS DISTINCT FROM OLD THEN
               RAISE EXCEPTION 'projection_invalid_transition';
             END IF;
             IF NEW.status IN ('verified','active','superseded')
                AND (NEW.projection_hash IS NULL OR NEW.artifact_path IS NULL OR NEW.verified_at IS NULL) THEN
               RAISE EXCEPTION 'projection_verification_incomplete';
             END IF;
             RETURN NEW;
           END;
           $$ LANGUAGE plpgsql""",
        """CREATE TRIGGER trg_document_retrieval_projection_transition
           BEFORE UPDATE ON document_retrieval_projections
           FOR EACH ROW EXECUTE FUNCTION enforce_document_retrieval_projection_transition()""",
        """CREATE OR REPLACE FUNCTION enforce_kb_document_active_projection()
           RETURNS trigger AS $$
           BEGIN
             IF NEW.active_retrieval_projection_id IS NULL THEN
               RETURN NEW;
             END IF;
             IF NOT EXISTS (
               SELECT 1 FROM document_retrieval_projections p
                WHERE p.projection_id = NEW.active_retrieval_projection_id
                  AND p.source_document_id = NEW.doc_id
                  AND p.parse_run_id = NEW.active_parse_run_id
                  AND p.status IN ('verified','active')
             ) THEN
               RAISE EXCEPTION 'active_projection_scope_or_status_invalid';
             END IF;
             RETURN NEW;
           END;
           $$ LANGUAGE plpgsql""",
        """CREATE TRIGGER trg_kb_document_active_projection
           BEFORE INSERT OR UPDATE OF active_retrieval_projection_id, active_parse_run_id
           ON kb_documents FOR EACH ROW EXECUTE FUNCTION enforce_kb_document_active_projection()""",
        "CREATE INDEX IF NOT EXISTS idx_kb_documents_active_parse_run ON kb_documents(active_parse_run_id)",
        "CREATE INDEX IF NOT EXISTS idx_kb_documents_active_retrieval_projection ON kb_documents(active_retrieval_projection_id)",
        "CREATE INDEX IF NOT EXISTS idx_kb_documents_retrieval_lifecycle ON kb_documents(retrieval_tier,lifecycle_identity)",
        "CREATE INDEX IF NOT EXISTS idx_kb_documents_availability ON kb_documents(availability_state)",
        """UPDATE kb_documents
              SET availability_state = CASE
                    WHEN index_status = 'success' THEN 'ready'
                    WHEN index_status = 'failed' THEN 'failed'
                    ELSE 'processing' END
            WHERE availability_state IS NULL""",
        # Tri-Graph: version the graph projection with the same run + token (D14).
        "ALTER TABLE trigraph_entities ADD COLUMN IF NOT EXISTS parse_run_id TEXT",
        "ALTER TABLE trigraph_entities ADD COLUMN IF NOT EXISTS projection_id TEXT",
        "ALTER TABLE trigraph_entities ADD COLUMN IF NOT EXISTS projection_write_token TEXT",
        "ALTER TABLE trigraph_edges ADD COLUMN IF NOT EXISTS parse_run_id TEXT",
        "ALTER TABLE trigraph_edges ADD COLUMN IF NOT EXISTS projection_id TEXT",
        "ALTER TABLE trigraph_edges ADD COLUMN IF NOT EXISTS projection_write_token TEXT",
        "CREATE INDEX IF NOT EXISTS idx_tg_entities_doc_run ON trigraph_entities(doc_id,parse_run_id)",
        "CREATE INDEX IF NOT EXISTS idx_tg_edges_doc_run ON trigraph_edges(doc_id,parse_run_id)",
        "CREATE INDEX IF NOT EXISTS idx_tg_entities_projection ON trigraph_entities(doc_id,parse_run_id,projection_id)",
        "CREATE INDEX IF NOT EXISTS idx_tg_edges_projection ON trigraph_edges(doc_id,parse_run_id,projection_id)",
        # Evidence version anchor (D11).
        "ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS source_parse_run_id VARCHAR",
        "ALTER TABLE qc_evidence ADD COLUMN IF NOT EXISTS source_parse_run_id VARCHAR",
        """CREATE INDEX IF NOT EXISTS idx_evidence_links_parse_run
           ON evidence_links(source_parse_run_id) WHERE source_parse_run_id IS NOT NULL""",
        """CREATE INDEX IF NOT EXISTS idx_qc_evidence_parse_run
           ON qc_evidence(source_parse_run_id) WHERE source_parse_run_id IS NOT NULL""",
    ]
    with _startup_schema_connection(engine) as conn:
        # SQLAlchemy's checkfirst skips existing tables. Autocommit gives each
        # CREATE TABLE/index/FK its own transaction, still under our session lock.
        raw = conn._connection
        raw.execution_options(isolation_level="AUTOCOMMIT")
        metadata.create_all(raw)
        _ensure_hospital_schema(conn)
        conn.execute(
            text(
                """CREATE OR REPLACE FUNCTION text_supplement_append_only()
          RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'text_supplement_append_only' USING ERRCODE='55000';
          END $$"""
            )
        )
        for ledger_table in ("text_supplement_drafts", "text_supplement_events", "text_supplement_page_images"):
            conn.execute(
                text(
                    f"CREATE TRIGGER text_supplement_append_only BEFORE DELETE OR UPDATE ON {ledger_table} FOR EACH ROW EXECUTE FUNCTION text_supplement_append_only()"
                )
            )

        raw.commit()
        raw.execution_options(isolation_level="READ COMMITTED")
        # create_all skips indexes on existing tables; repair under the same
        # startup owner, catalog checks, short transactions and lock deferral.
        _execute_additive_migration(conn, "CREATE INDEX IF NOT EXISTS idx_authoring_form_owner_state_updated ON authoring_form_drafts(owner_user_id,state,updated_at)")
        _execute_additive_migration(conn, """CREATE INDEX IF NOT EXISTS idx_authoring_bridge_pending_jobs
            ON authoring_form_drafts(updated_at)
            WHERE generation_json #>> '{bridge_generation_job,status}' IN ('queued', 'running')""")
        _ensure_schema_ddl(conn, "ALTER TABLE authoring_form_drafts ADD COLUMN assist_json JSONB",
                           kind="column", relation="authoring_form_drafts", name="assist_json")
        _ensure_terminology_storage(conn)
        _ensure_patient_record_sourceqa_schema(conn)
        _ensure_patient_record_run_schema(conn)
        _ensure_patient_record_snapshot_schema(conn)
        with conn.atomic():
            _ensure_workflow_iteration_table_profile(conn)
        _ensure_schema_ddl(conn, "ALTER TABLE chat_patient_record_bindings ADD COLUMN is_bound BOOLEAN NOT NULL DEFAULT true",
                           kind="column", relation="chat_patient_record_bindings", name="is_bound")
        _ensure_schema_ddl(conn, "ALTER TABLE patient_record_qa_runs ADD COLUMN state_json TEXT NOT NULL DEFAULT '{}'",
                           kind="column", relation="patient_record_qa_runs", name="state_json")
        _ensure_schema_ddl(conn, "ALTER TABLE patient_record_qa_runs ADD COLUMN cancel_requested BOOLEAN NOT NULL DEFAULT false",
                           kind="column", relation="patient_record_qa_runs", name="cancel_requested")
        migrate_document_identity_cards(conn)
        with conn.atomic():
            _ensure_kb_document_identities(conn)

        # Dedup tool_results before creating unique index (prevents startup failure)
        conn.execute(text("""
            DELETE FROM chat_messages WHERE message_id IN (
                SELECT message_id FROM (
                    SELECT message_id, ROW_NUMBER() OVER (
                        PARTITION BY session_id, tool_call_id
                        ORDER BY seq ASC
                    ) AS rn
                    FROM chat_messages
                    WHERE tool_call_id IS NOT NULL AND message_type = 'tool_result'
                ) sub WHERE rn > 1
            )
        """))

        for sql in _migrations:
            conn.execute(text(sql))
        _migrate_document_source_ownership(conn)
        conn.execute(text("ALTER TABLE encounter_versions ADD COLUMN IF NOT EXISTS parse_run_id VARCHAR REFERENCES document_parse_runs(parse_run_id)"))
        conn.execute(text("ALTER TABLE encounter_versions ADD COLUMN IF NOT EXISTS current_fact_generation_id VARCHAR"))
        _ensure_schema_ddl(conn, """ALTER TABLE encounter_versions
            ADD CONSTRAINT fk_version_fact_generation
            FOREIGN KEY(version_id,current_fact_generation_id)
            REFERENCES encounter_fact_generations(version_id,generation_id)""",
            kind="constraint", relation="encounter_versions", name="fk_version_fact_generation")

        for sql in _document_rag_retrieval_schema_migrations(get_settings().pg_schema):
            conn.execute(text(sql))

        # PR1-RBAC: rename role 'reviewer' → 'member' in im_user_bindings
        conn.execute(text(
            "UPDATE im_user_bindings SET role = 'member' WHERE role = 'reviewer'"
        ))

        # PR4-RBAC: backfill owner_user_id for existing review data
        # Existing runs get owner from runtime_options._user_id or default to 'admin'
        conn.execute(text("""
            UPDATE review_runs SET owner_user_id = COALESCE(
                (runtime_options_json::json->>'_user_id'),
                'admin'
            ) WHERE owner_user_id IS NULL
        """))
        conn.execute(text("""
            UPDATE review_cases SET owner_user_id = COALESCE(
                (SELECT rr.owner_user_id FROM review_runs rr WHERE rr.case_id = review_cases.case_id LIMIT 1),
                'admin'
            ) WHERE owner_user_id IS NULL
        """))
        conn.execute(text(
            "UPDATE review_cases SET case_status = 'active' WHERE case_status IS NULL"
        ))
        conn.execute(text(
            "UPDATE review_cases SET case_version = 1 WHERE case_version IS NULL OR case_version < 1"
        ))
        conn.execute(text("""
            UPDATE review_runs rr
            SET case_snapshot_version = COALESCE(
                rr.case_snapshot_version,
                (SELECT rc.case_version FROM review_cases rc WHERE rc.case_id = rr.case_id),
                1
            )
            WHERE rr.case_snapshot_version IS NULL
        """))

        # PR6: source_ref column + GitHub source dedup index
        conn.execute(text("ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS source_ref TEXT"))
        # Normalize historical duplicates before adding unique index to avoid startup failures.
        conn.execute(
            text(
                """
                WITH ranked AS (
                    SELECT listing_id,
                           ROW_NUMBER() OVER (
                               PARTITION BY source_repo, source_path
                               ORDER BY created_at DESC, listing_id DESC
                           ) AS rn
                    FROM skill_market_listings
                    WHERE source_type = 'github'
                      AND source_repo IS NOT NULL
                      AND source_path IS NOT NULL
                )
                UPDATE skill_market_listings AS l
                SET source_path = CONCAT(l.source_path, '#dup-', LEFT(l.listing_id, 8))
                FROM ranked AS r
                WHERE l.listing_id = r.listing_id
                  AND r.rn > 1
                """
            )
        )
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_listings_github_source
            ON skill_market_listings(source_repo, source_path)
            WHERE source_type = 'github' AND source_repo IS NOT NULL AND source_path IS NOT NULL
        """))

        conn.execute(
            text(
                """
                UPDATE skills
                SET execution_profile = 'general_flexible'
                WHERE execution_profile IS NULL
                """
            )
        )
        conn.execute(text("ALTER TABLE skills ALTER COLUMN execution_profile SET DEFAULT 'general_flexible'"))
        conn.execute(text("ALTER TABLE skills ALTER COLUMN execution_profile SET NOT NULL"))
        conn.execute(
            text(
                """
                UPDATE skills
                SET skill_scope = CASE
                    WHEN execution_profile = 'general_flexible' THEN 'general'
                    ELSE 'case'
                END
                WHERE skill_scope IS NULL
                   OR skill_scope NOT IN ('case', 'general')
                """
            )
        )
        conn.execute(text("ALTER TABLE skills ALTER COLUMN skill_scope SET DEFAULT 'general'"))
        conn.execute(text("ALTER TABLE skills ALTER COLUMN skill_scope SET NOT NULL"))
        conn.execute(
            text(
                """
                DO $$ BEGIN
                    -- Replace atomically; the startup catalog guard skips the target definition.
                    -- Retired profiles keep their meaning and may only enter the archive.
                    ALTER TABLE skills DROP CONSTRAINT IF EXISTS ck_skills_execution_profile;
                    ALTER TABLE skills
                        ADD CONSTRAINT ck_skills_execution_profile
                        CHECK (execution_profile = 'general_flexible' OR status = 'archived') NOT VALID;
                END $$;
                """
            )
        )
        conn.execute(
            text(
                """
                DO $$ BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint
                        WHERE conname = 'ck_skills_skill_scope'
                          AND conrelid = 'skills'::regclass
                    ) THEN
                        ALTER TABLE skills
                            ADD CONSTRAINT ck_skills_skill_scope
                            CHECK (skill_scope IN ('case', 'general'));
                    END IF;
                END $$;
                """
            )
        )

        # PR1: dedupe legacy installs before adding unique(user_id, listing_id)
        conn.execute(
            text(
                """
                DELETE FROM skill_installs si
                USING (
                    SELECT ctid
                    FROM (
                        SELECT ctid,
                               ROW_NUMBER() OVER (
                                   PARTITION BY user_id, listing_id
                                   ORDER BY COALESCE(updated_at, installed_at, '') DESC, install_id DESC
                               ) AS rn
                        FROM skill_installs
                    ) ranked
                    WHERE rn > 1
                ) dup
                WHERE si.ctid = dup.ctid
                """
            )
        )

        # PR1: idempotent UNIQUE constraint for skill_installs
        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'uq_installs_user_listing'
                      AND conrelid = 'skill_installs'::regclass
                ) THEN
                    ALTER TABLE skill_installs
                        ADD CONSTRAINT uq_installs_user_listing UNIQUE(user_id, listing_id);
                END IF;
            END $$;
        """))

        # A type conversion requires dropping the old integer default first.
        if not _startup_ddl_satisfied(conn, "ALTER TABLE skill_kb_bindings ALTER COLUMN enabled TYPE BOOLEAN"):
            with conn.atomic():
                conn.execute(text("ALTER TABLE skill_kb_bindings ALTER COLUMN enabled DROP DEFAULT"))
                conn.execute(text("ALTER TABLE skill_kb_bindings ALTER COLUMN enabled TYPE BOOLEAN USING enabled::boolean"))
                conn.execute(text("ALTER TABLE skill_kb_bindings ALTER COLUMN enabled SET DEFAULT TRUE"))
        else:
            conn.execute(text("ALTER TABLE skill_kb_bindings ALTER COLUMN enabled SET DEFAULT TRUE"))

        # PR-K: deduplicate skill_kb_bindings before adding unique index
        conn.execute(
            text(
                """
                WITH ranked AS (
                    SELECT binding_id,
                           ROW_NUMBER() OVER (
                               PARTITION BY skill_id, doc_id
                               ORDER BY enabled DESC, priority DESC, created_at DESC, binding_id DESC
                           ) AS rn
                    FROM skill_kb_bindings
                )
                DELETE FROM skill_kb_bindings
                WHERE binding_id IN (SELECT binding_id FROM ranked WHERE rn > 1)
                """
            )
        )
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_bindings_skill_doc
            ON skill_kb_bindings(skill_id, doc_id)
        """))

        # PR7: migrate trigraph created_at from TEXT to TIMESTAMPTZ
        # (idempotent — USING clause handles both TEXT ISO-8601 and existing TIMESTAMPTZ)
        for tbl in ("trigraph_entities", "trigraph_edges"):
            conn.execute(text(f"""
                DO $$ BEGIN
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = '{tbl}' AND column_name = 'created_at'
                          AND data_type NOT IN ('timestamp with time zone')
                    ) THEN
                        ALTER TABLE {tbl}
                            ALTER COLUMN created_at TYPE TIMESTAMPTZ
                            USING created_at::timestamptz;
                    END IF;
                END $$;
            """))

        # skill_runs_view depends on review/general run time columns, so drop it
        # before widening legacy VARCHAR columns to TIMESTAMPTZ and recreate it
        # later from the canonical definition below. CASCADE removes any dependent
        # NL-authoring views (production_skill_runs_view, v_nl_authoring_*) that
        # would otherwise block the drop; they're recreated immediately after the
        # base view is rebuilt.
        conn.execute(text("DROP VIEW IF EXISTS skill_runs_view CASCADE"))

        for tbl in ("review_runs", "general_runs"):
            for col in ("enqueued_at", "cancel_requested_at"):
                conn.execute(text(f"""
                    DO $$ BEGIN
                        IF EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_name = '{tbl}' AND column_name = '{col}'
                              AND data_type NOT IN ('timestamp with time zone')
                        ) THEN
                            ALTER TABLE {tbl}
                                ALTER COLUMN {col} TYPE TIMESTAMPTZ
                                USING NULLIF({col}, '')::timestamptz;
                        END IF;
                    END $$;
                """))

        # PR7: LinearRAG composite indexes (functional index needs raw DDL)
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_tg_entities_doc_text
            ON trigraph_entities(doc_id, entity_type, lower(entity_text))
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_tg_edges_doc_type_entity
            ON trigraph_edges(doc_id, edge_type, entity_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_tg_edges_doc_type_source
            ON trigraph_edges(doc_id, edge_type, source_id)
        """))

        # PR13: DRUG canonical_name column + index
        conn.execute(text("""
            ALTER TABLE trigraph_entities ADD COLUMN IF NOT EXISTS canonical_name TEXT
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_tg_entities_canonical
            ON trigraph_entities(doc_id, canonical_name) WHERE canonical_name IS NOT NULL
        """))

        # MCP: dedup im_user_bindings before adding UNIQUE constraint
        # Runs every startup; after constraint exists this is a no-op
        # Priority: active > recently updated > recently created > binding_id tie-break
        conn.execute(text("""
            DELETE FROM im_user_bindings
            WHERE binding_id NOT IN (
                SELECT DISTINCT ON (im_platform, im_user_id) binding_id
                FROM im_user_bindings
                ORDER BY im_platform, im_user_id,
                         is_active DESC NULLS LAST,
                         updated_at DESC NULLS LAST,
                         created_at DESC NULLS LAST,
                         binding_id DESC
            )
        """))

        # MCP: im_user_bindings UNIQUE constraint
        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'uq_im_bindings_platform_user'
                      AND conrelid = 'im_user_bindings'::regclass
                ) THEN
                    ALTER TABLE im_user_bindings
                        ADD CONSTRAINT uq_im_bindings_platform_user
                        UNIQUE(im_platform, im_user_id);
                END IF;
            END $$;
        """))

        # NOTE: Library upload unification block (folder dedup + unique indexes)
        # moved after PR1 column migrations below — requires files.folder_id etc.

        # SKILL.md unification: extra_meta_json for author/license
        conn.execute(text("ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS extra_meta_json TEXT"))

        # MCP: mcp_audit_log result_status CHECK constraint
        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'ck_audit_result_status'
                      AND conrelid = 'mcp_audit_log'::regclass
                ) THEN
                    ALTER TABLE mcp_audit_log
                        ADD CONSTRAINT ck_audit_result_status
                        CHECK (result_status IN ('ok', 'forbidden', 'auth_failed', 'error'));
                END IF;
            END $$;
        """))

        # Chat enhancement: tool_call_id + attachment columns
        for col_sql in [
            "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS tool_call_id TEXT",
            "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS attachment_ids_json TEXT",
            "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS attachment_snapshot_json TEXT",
            "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS referenced_ids_json TEXT",
            "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS artifact_json TEXT",
            "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS metrics_json TEXT",
            "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS document_context_json TEXT",
            "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS session_type VARCHAR DEFAULT 'chat'",
            "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS pinned_skill_id VARCHAR",
            "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS pinned_inputs_json TEXT",
            "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS scheduled_task_id VARCHAR",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS uploaded_by VARCHAR DEFAULT 'default'",
            "ALTER TABLE scheduled_tasks ADD COLUMN IF NOT EXISTS last_skip_at VARCHAR",
            "ALTER TABLE scheduled_tasks ADD COLUMN IF NOT EXISTS last_skip_reason VARCHAR",
            "ALTER TABLE scheduled_tasks ADD COLUMN IF NOT EXISTS run_at VARCHAR",
            "ALTER TABLE scheduled_tasks ADD COLUMN IF NOT EXISTS completed_at VARCHAR",
        ]:
            conn.execute(text(col_sql))

        # Pinned skill session: unique index (one active pinned session per user per skill)
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_sessions_user_active_pinned_skill
            ON chat_sessions(user_id, pinned_skill_id)
            WHERE session_type = 'pinned_skill' AND status = 'active'
        """))

        # ── PR1-library: Unified library schema migrations ──────────────
        # files: new columns for unified library
        for col_sql in [
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS storage_backend VARCHAR DEFAULT 'local'",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS storage_key VARCHAR",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS storage_status VARCHAR DEFAULT 'unknown'",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS storage_last_checked_at TEXT",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS storage_missing_detected_at TEXT",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS visibility_scope VARCHAR DEFAULT 'user'",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS owner_user_id VARCHAR",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS folder_id VARCHAR",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS source_channel VARCHAR DEFAULT 'legacy'",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS lifecycle_status VARCHAR DEFAULT 'active'",
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS inline_context TEXT",
        ]:
            conn.execute(text(col_sql))

        # Allow startup maintenance/backfill to run even if a prior boot already
        # installed a stricter write-time storage_key gate.
        conn.execute(text("ALTER TABLE files DROP CONSTRAINT IF EXISTS ck_files_storage_key_required"))
        conn.execute(text("ALTER TABLE files ALTER COLUMN stored_path DROP NOT NULL"))
        conn.execute(text("ALTER TABLE files ALTER COLUMN storage_backend SET DEFAULT 'local'"))
        conn.execute(text("ALTER TABLE files ALTER COLUMN storage_status SET DEFAULT 'unknown'"))
        synced_storage_keys = _sync_local_storage_keys_from_existing_paths(conn)
        if synced_storage_keys:
            logger.info("Synced %s local file rows to verified storage_key values", synced_storage_keys)
        synced_skill_md_file_ids = _sync_skill_md_file_ids_from_existing_paths(conn)
        if synced_skill_md_file_ids:
            logger.info("Synced %s skill_versions rows to storage-backed skill_md_file_id values", synced_skill_md_file_ids)
        conn.execute(text("""
            UPDATE files
            SET storage_backend = CASE
                WHEN COALESCE(source_channel, '') = 'sentinel' THEN 'virtual'
                ELSE 'local'
            END
            WHERE storage_backend IS NULL
              AND (
                storage_key IS NOT NULL
                OR COALESCE(source_channel, '') = 'sentinel'
              )
        """))
        conn.execute(text("UPDATE files SET storage_status = 'unknown' WHERE storage_status IS NULL"))
        conn.execute(text("""
            UPDATE files
            SET lifecycle_status = 'archived',
                owner_user_id = COALESCE(owner_user_id, 'system'),
                visibility_scope = COALESCE(visibility_scope, 'system'),
                storage_backend = 'virtual',
                storage_key = NULL
            WHERE COALESCE(source_channel, '') = 'sentinel'
              AND COALESCE(lifecycle_status, 'active') = 'active'
        """))

        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_files_storage_backend_key
            ON files(storage_backend, storage_key)
            WHERE storage_backend <> 'virtual' AND storage_key IS NOT NULL
        """))

        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'ck_files_storage_backend'
                      AND conrelid = 'files'::regclass
                ) THEN
                    ALTER TABLE files
                        ADD CONSTRAINT ck_files_storage_backend
                        CHECK (storage_backend IN ('local', 'virtual', 's3', 'oss', 'minio'))
                        NOT VALID;
                END IF;
            END $$;
        """))
        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'ck_files_storage_status'
                      AND conrelid = 'files'::regclass
                ) THEN
                    ALTER TABLE files
                        ADD CONSTRAINT ck_files_storage_status
                        CHECK (storage_status IN ('available', 'missing', 'unknown'))
                        NOT VALID;
                END IF;
            END $$;
        """))
        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'ck_files_storage_reference'
                      AND conrelid = 'files'::regclass
                ) THEN
                    ALTER TABLE files
                        ADD CONSTRAINT ck_files_storage_reference
                        CHECK (
                            (storage_backend = 'virtual' AND storage_key IS NULL)
                            OR
                            (storage_backend <> 'virtual' AND (storage_key IS NOT NULL OR stored_path IS NOT NULL))
                        )
                        NOT VALID;
                END IF;
            END $$;
        """))
        conn.execute(text("""
            CREATE OR REPLACE FUNCTION enforce_files_storage_key_write()
            RETURNS trigger AS $$
            BEGIN
                IF COALESCE(NEW.storage_backend, 'local') = 'virtual' THEN
                    IF COALESCE(BTRIM(NEW.storage_key), '') <> '' THEN
                        RAISE EXCEPTION 'virtual files must not set storage_key (file_id=%)', COALESCE(NEW.file_id, '<unknown>');
                    END IF;
                    RETURN NEW;
                END IF;

                IF COALESCE(BTRIM(NEW.storage_key), '') = '' THEN
                    RAISE EXCEPTION 'non-virtual files require storage_key (file_id=%)', COALESCE(NEW.file_id, '<unknown>');
                END IF;

                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
        """))
        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_trigger
                    WHERE tgname = 'trg_files_enforce_storage_key_write'
                      AND tgrelid = 'files'::regclass
                ) THEN
                    CREATE TRIGGER trg_files_enforce_storage_key_write
                    BEFORE INSERT OR UPDATE OF storage_backend, storage_key, stored_path
                    ON files
                    FOR EACH ROW
                    EXECUTE FUNCTION enforce_files_storage_key_write();
                END IF;
            END $$;
        """))

        # File dedup indexes (split by scope) — must run AFTER columns above exist
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_files_dedup_system
            ON files(file_sha256, lifecycle_status)
            WHERE visibility_scope = 'system'
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_files_dedup_user
            ON files(file_sha256, owner_user_id, lifecycle_status)
            WHERE visibility_scope = 'user'
        """))

        # ── Library upload unification: folder dedup + unique indexes ──
        # (Moved here — requires files.folder_id and library_folders columns from above)
        # Normalize system folder owner_user_id to 'system' (was admin user_id)
        conn.execute(text("""
            UPDATE library_folders
            SET owner_user_id = 'system'
            WHERE visibility_scope = 'system'
              AND owner_user_id IS DISTINCT FROM 'system'
              AND deleted_at IS NULL
        """))

        # Preflight: deduplicate existing folders (bottom-up iterative)
        conn.execute(text("""
            DO $$
            DECLARE
                merged_count INT := 1;
            BEGIN
                WHILE merged_count > 0 LOOP
                    -- System scope dedup
                    WITH dupes AS (
                        SELECT folder_id, folder_name, COALESCE(parent_folder_id, '') AS pkey,
                               ROW_NUMBER() OVER (
                                   PARTITION BY COALESCE(parent_folder_id, ''), folder_name
                                   ORDER BY created_at, folder_id
                               ) AS rn
                        FROM library_folders
                        WHERE visibility_scope = 'system' AND deleted_at IS NULL
                    ),
                    keepers AS (
                        SELECT pkey, folder_name, folder_id AS keep_id
                        FROM dupes WHERE rn = 1
                    ),
                    losers AS (
                        SELECT d.folder_id AS lose_id, k.keep_id
                        FROM dupes d
                        JOIN keepers k ON d.pkey = k.pkey AND d.folder_name = k.folder_name
                        WHERE d.rn > 1
                    ),
                    repoint_files AS (
                        UPDATE files SET folder_id = l.keep_id
                        FROM losers l WHERE files.folder_id = l.lose_id
                    ),
                    repoint_children AS (
                        UPDATE library_folders SET parent_folder_id = l.keep_id
                        FROM losers l WHERE library_folders.parent_folder_id = l.lose_id
                    ),
                    soft_delete AS (
                        UPDATE library_folders SET deleted_at = now()::text
                        FROM losers l WHERE library_folders.folder_id = l.lose_id
                        RETURNING 1
                    )
                    SELECT COUNT(*) INTO merged_count FROM soft_delete;

                    -- User scope dedup
                    IF merged_count = 0 THEN
                        WITH dupes AS (
                            SELECT folder_id, folder_name, owner_user_id,
                                   COALESCE(parent_folder_id, '') AS pkey,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY COALESCE(parent_folder_id, ''), folder_name, owner_user_id
                                       ORDER BY created_at, folder_id
                                   ) AS rn
                            FROM library_folders
                            WHERE visibility_scope = 'user' AND deleted_at IS NULL
                        ),
                        keepers AS (
                            SELECT pkey, folder_name, owner_user_id, folder_id AS keep_id
                            FROM dupes WHERE rn = 1
                        ),
                        losers AS (
                            SELECT d.folder_id AS lose_id, k.keep_id
                            FROM dupes d
                            JOIN keepers k ON d.pkey = k.pkey
                                AND d.folder_name = k.folder_name
                                AND d.owner_user_id = k.owner_user_id
                            WHERE d.rn > 1
                        ),
                        repoint_files AS (
                            UPDATE files SET folder_id = l.keep_id
                            FROM losers l WHERE files.folder_id = l.lose_id
                        ),
                        repoint_children AS (
                            UPDATE library_folders SET parent_folder_id = l.keep_id
                            FROM losers l WHERE library_folders.parent_folder_id = l.lose_id
                        ),
                        soft_delete AS (
                            UPDATE library_folders SET deleted_at = now()::text
                            FROM losers l WHERE library_folders.folder_id = l.lose_id
                            RETURNING 1
                        )
                        SELECT COUNT(*) INTO merged_count FROM soft_delete;
                    END IF;
                END LOOP;
            END $$;
        """))

        # Folder unique indexes (split by scope)
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_folders_system
            ON library_folders(COALESCE(parent_folder_id, ''), folder_name)
            WHERE visibility_scope = 'system' AND deleted_at IS NULL
        """))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_folders_user
            ON library_folders(COALESCE(parent_folder_id, ''), folder_name, owner_user_id)
            WHERE visibility_scope = 'user' AND deleted_at IS NULL
        """))

        # kb_documents: new columns for unified library
        for col_sql in [
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS visibility_scope VARCHAR DEFAULT 'user'",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS owner_user_id VARCHAR",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS source_channel VARCHAR DEFAULT 'legacy'",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS parse_sources_json TEXT",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS graph_status VARCHAR DEFAULT 'pending'",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS graph_built_at VARCHAR",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS graph_domain VARCHAR",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS graph_domain_stale BOOLEAN DEFAULT FALSE",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS graph_entity_count INTEGER DEFAULT 0",
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS is_searchable BOOLEAN DEFAULT FALSE",
        ]:
            conn.execute(text(col_sql))

        # PR4-RBAC: backfill kb_documents ownership — existing docs become system-visible
        conn.execute(text("""
            UPDATE kb_documents SET owner_user_id = 'system', visibility_scope = 'system'
            WHERE owner_user_id IS NULL
        """))

        # kb_documents: unique index on source_file_id (partial — only non-NULL)
        # NOTE: If duplicates exist, this will silently skip (IF NOT EXISTS).
        # Run migrate_library_pr1.py first to dedup before this index can be created.
        conn.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_indexes
                    WHERE indexname = 'uq_kb_documents_source_file'
                ) THEN
                    -- Only attempt if no duplicates remain
                    IF (
                        SELECT COUNT(*) FROM (
                            SELECT source_file_id
                            FROM kb_documents
                            WHERE source_file_id IS NOT NULL
                            GROUP BY source_file_id
                            HAVING COUNT(*) > 1
                        ) dupes
                    ) = 0 THEN
                        CREATE UNIQUE INDEX uq_kb_documents_source_file
                        ON kb_documents(source_file_id)
                        WHERE source_file_id IS NOT NULL;
                    END IF;
                END IF;
            END $$;
        """))

        # files: indexes for library queries
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_files_owner_scope
            ON files(visibility_scope, owner_user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_files_lifecycle
            ON files(lifecycle_status)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_files_folder
            ON files(folder_id) WHERE folder_id IS NOT NULL
        """))

        # kb_documents: indexes for library queries
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_kb_docs_owner_scope
            ON kb_documents(visibility_scope, owner_user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_kb_docs_searchable
            ON kb_documents(is_searchable)
        """))

        # ── External skill import: skill_versions new columns ──────────
        for col_sql in [
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS bundle_root_path TEXT",
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_ref VARCHAR",
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS compatibility_status VARCHAR",
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS compatibility_report_json TEXT",
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS origin_listing_id VARCHAR",
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS bundle_status VARCHAR",
            # Phase B: skill version snapshots
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS snapshot_digest VARCHAR",
            "ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS snapshot_path TEXT",
        ]:
            conn.execute(text(col_sql))

        # ── External skill import: skill_market_listings new columns ───
        for col_sql in [
            "ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS compatibility_status VARCHAR",
            "ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS compatibility_report_json TEXT",
            "ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS latest_imported_version_id VARCHAR",
        ]:
            conn.execute(text(col_sql))

        # ── External skill import: unique active install per user+skill ─
        # Dedup: archive extra active installs for same user+skill (keep newest)
        conn.execute(text("""
            UPDATE skill_installs SET status = 'archived'
            WHERE install_id IN (
                SELECT install_id FROM (
                    SELECT install_id,
                           ROW_NUMBER() OVER (
                               PARTITION BY user_id, installed_skill_id
                               ORDER BY installed_at DESC
                           ) AS rn
                    FROM skill_installs
                    WHERE status = 'active'
                ) ranked WHERE rn > 1
            )
        """))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_installs_user_skill
            ON skill_installs (user_id, installed_skill_id)
            WHERE status = 'active'
        """))

        # ── External skill import: backfill origin_listing_id for legacy GitHub imports ─
        conn.execute(text("""
            UPDATE skill_versions sv
            SET origin_listing_id = l.listing_id
            FROM skill_market_listings l
            WHERE l.source_type = 'github'
              AND l.skill_id = sv.skill_id
              AND sv.origin_listing_id IS NULL
              AND sv.skill_version_id = l.version_id
        """))

        # Eval: backfill updated_by for existing skills
        conn.execute(text("UPDATE skills SET updated_by = 'admin' WHERE updated_by IS NULL"))

        # ── KB PDF engine upgrade: new columns + backfill ──────────────
        conn.execute(text("ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS parse_strategy VARCHAR"))
        conn.execute(text("ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS last_parse_error_text TEXT"))
        conn.execute(text("ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS last_index_error_text TEXT"))
        conn.execute(text("ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS status_updated_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS active_job_id VARCHAR"))

        # Backfill parse_strategy for PDF documents in new installs.
        conn.execute(text("""
            UPDATE kb_documents AS d SET parse_strategy = 'force_vlm_ocr'
            FROM files AS f
            WHERE d.parse_strategy IS NULL
              AND d.source_file_id = f.file_id
              AND (
                LOWER(COALESCE(f.original_name, '')) LIKE '%.pdf'
                OR LOWER(COALESCE(f.storage_key, '')) LIKE '%.pdf'
                OR LOWER(COALESCE(f.stored_path, '')) LIKE '%.pdf'
              )
        """))

        # P1-B final convergence: these historical strategies were already
        # vlm_ocr-equivalent aliases. Normalize DB rows before runtime rejects them.
        conn.execute(text("""
            UPDATE kb_documents
            SET parse_strategy = 'vlm_ocr'
            WHERE parse_strategy IN ('adaptive', 'opendataloader')
        """))

        # Backfill status_updated_at from created_at
        conn.execute(text("""
            UPDATE kb_documents SET status_updated_at = created_at::timestamptz
            WHERE status_updated_at IS NULL AND created_at IS NOT NULL
        """))

        # Normalize compound parse_status values
        _migrate_kb_parse_status(conn)

        # system_settings: seed default PDF parse engine from env config.
        # Respects PDF_PARSE_ENGINE_DEFAULT if set; otherwise defaults to
        # force_vlm_ocr so new case-review PDFs are parsed by the configured OCR provider on every page.
        from app.core.config import get_settings as _get_settings
        _seed_engine = _get_settings().pdf_parse_engine_default or "force_vlm_ocr"
        _seed_default_pdf_parse_strategy_setting(conn, default_strategy=_seed_engine)

        # system_settings: seed sandbox desired packages.
        from app.services.sandbox_package_metadata import (
            DEFAULT_PYTHON_PACKAGES, DEFAULT_NPM_PACKAGES, build_manifest_hash,
        )
        _desired = {
            "python": DEFAULT_PYTHON_PACKAGES,
            "npm": DEFAULT_NPM_PACKAGES,
            "manifest_hash": build_manifest_hash(DEFAULT_PYTHON_PACKAGES, DEFAULT_NPM_PACKAGES),
        }
        conn.execute(text(
            "INSERT INTO system_settings (setting_key, setting_value_json, updated_at) "
            "VALUES ('sandbox_desired_packages', :val, NOW()::text) "
            "ON CONFLICT (setting_key) DO NOTHING"
        ), {"val": json.dumps(_desired)})
        _sandbox_desired_updates = _ensure_sandbox_desired_packages_include_defaults(conn)
        if _sandbox_desired_updates:
            logger.info("Updated sandbox_desired_packages with current default runtime packages")
        _pdf_word_policy_updates = _backfill_pdf_convert_to_word_agent_policy(conn)
        if _pdf_word_policy_updates:
            logger.info("Backfilled pdf-convert-to-word agent policy runtime limits")
        conn.execute(text(
            "INSERT INTO system_settings (setting_key, setting_value_json, updated_at, updated_by) "
            "VALUES ('capability_family_registry', :val, NOW()::text, 'system') "
            "ON CONFLICT (setting_key) DO NOTHING"
        ), {"val": json.dumps({
            "version": "1.0",
            "values": [
                "utility",
                "evaluate",
                "analyze",
                "plan",
                "educate",
                "render",
                "consult",
                "automate",
                "research",
                "compliance",
            ],
        })})
        conn.execute(text(
            "INSERT INTO system_settings (setting_key, setting_value_json, updated_at, updated_by) "
            "VALUES ('launch_contract_schema_version', :val, NOW()::text, 'system') "
            "ON CONFLICT (setting_key) DO NOTHING"
        ), {"val": json.dumps({"version": "1.0"})})

        # ── Phase 1: Unified permission — departments + review approval ──
        # users: is_department_head
        conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_department_head BOOLEAN DEFAULT false"
        ))
        conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS access_profile VARCHAR DEFAULT 'standard'"
        ))
        # Defensive backfill for legacy rows that may have been created before the default was applied.
        conn.execute(text(
            "UPDATE users SET access_profile = 'standard' WHERE access_profile IS NULL"
        ))
        # Phase 1 invariant: admin users must remain on the standard workspace profile.
        # TODO(chat-only-phase2): remove or narrow this boot-time repair before allowing
        # any non-standard admin access_profile combinations in later phases.
        conn.execute(text(
            "UPDATE users SET access_profile = 'standard' "
            "WHERE role = 'admin' AND access_profile <> 'standard'"
        ))
        conn.execute(text(
            "ALTER TABLE users ALTER COLUMN access_profile SET DEFAULT 'standard'"
        ))
        conn.execute(text(
            "ALTER TABLE users ALTER COLUMN access_profile SET NOT NULL"
        ))
        # review_cases: department_id snapshot
        conn.execute(text(
            "ALTER TABLE review_cases ADD COLUMN IF NOT EXISTS department_id VARCHAR"
        ))
        # review_runs: department_id + approval fields
        for _col_sql in [
            "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS department_id VARCHAR",
            "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS approval_status VARCHAR DEFAULT 'none'",
            "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS approved_by VARCHAR",
            "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS approved_at VARCHAR",
        ]:
            conn.execute(text(_col_sql))
        # skills: require_approval_before_export
        conn.execute(text(
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS require_approval_before_export BOOLEAN DEFAULT false"
        ))

        # departments: backfill from existing users.department (idempotent)
        conn.execute(text("""
            INSERT INTO departments (department_id, name, is_active, created_at, updated_at)
            SELECT DISTINCT department, department, true, NOW()::text, NOW()::text
            FROM users
            WHERE department IS NOT NULL AND department != ''
            ON CONFLICT (department_id) DO NOTHING
        """))

        # review_cases / review_runs: backfill department_id from owner's current department
        conn.execute(text("""
            UPDATE review_cases rc
            SET department_id = u.department
            FROM users u
            WHERE rc.owner_user_id = u.user_id
              AND rc.department_id IS NULL
              AND u.department IS NOT NULL AND u.department != ''
        """))
        conn.execute(text("""
            UPDATE review_runs rr
            SET department_id = u.department
            FROM users u
            WHERE rr.owner_user_id = u.user_id
              AND rr.department_id IS NULL
              AND u.department IS NOT NULL AND u.department != ''
        """))
        conn.execute(text("""
            UPDATE review_runs
            SET runner_scope = 'case'
            WHERE runner_scope IS NULL
               OR runner_scope NOT IN ('case', 'general')
        """))
        conn.execute(text("ALTER TABLE review_runs ALTER COLUMN runner_scope SET DEFAULT 'case'"))
        conn.execute(text("ALTER TABLE review_runs ALTER COLUMN runner_scope SET NOT NULL"))
        conn.execute(text(
            "UPDATE review_runs SET derived_views_status = 'skipped' WHERE derived_views_status IS NULL"
        ))
        conn.execute(text("ALTER TABLE review_runs ALTER COLUMN derived_views_status SET DEFAULT 'skipped'"))
        conn.execute(
            text(
                """
                DO $$ BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint
                        WHERE conname = 'ck_review_runs_runner_scope'
                          AND conrelid = 'review_runs'::regclass
                    ) THEN
                        ALTER TABLE review_runs
                            ADD CONSTRAINT ck_review_runs_runner_scope
                            CHECK (runner_scope IN ('case', 'general'));
                    END IF;
                END $$;
                """
            )
        )

        # ── Phase 1 Batch B: KB tier + upload approval ──
        # kb_documents: kb_tier (NULL = legacy fallback) + department_id
        conn.execute(text(
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS kb_tier VARCHAR"
        ))
        conn.execute(text(
            "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS department_id VARCHAR"
        ))

        # kb_documents: backfill kb_tier from visibility_scope (idempotent)
        conn.execute(text("""
            UPDATE kb_documents
            SET kb_tier = 'personal'
            WHERE kb_tier IS NULL
              AND visibility_scope = 'user'
              AND owner_user_id NOT IN ('system', 'default', 'legacy_default')
              AND owner_user_id IS NOT NULL
        """))
        conn.execute(text("""
            UPDATE kb_documents
            SET kb_tier = 'system'
            WHERE kb_tier IS NULL
              AND visibility_scope IN ('system', 'shared')
        """))

        # system_settings: seed kb_upload_approval_mode (default: disabled)
        conn.execute(text(
            "INSERT INTO system_settings (setting_key, setting_value_json, updated_at) "
            "VALUES ('kb_upload_approval_mode', '\"disabled\"', NOW()::text) "
            "ON CONFLICT (setting_key) DO NOTHING"
        ))

        # ── Phase 2: department_id on files / library_folders / general_runs ──
        conn.execute(text(
            "ALTER TABLE files ADD COLUMN IF NOT EXISTS department_id VARCHAR"
        ))
        conn.execute(text(
            "ALTER TABLE library_folders ADD COLUMN IF NOT EXISTS department_id VARCHAR"
        ))
        conn.execute(text(
            "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS department_id VARCHAR"
        ))
        # general_runs: add visibility_scope (historically absent; backfill as 'user')
        conn.execute(text(
            "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS visibility_scope VARCHAR DEFAULT 'user'"
        ))

        # Phase 2 backfill: files — owner with department gets department_id snapshot
        # System-owned files (owner_user_id IN ('system','default','legacy_default')) stay NULL (global)
        # NULL-owner files also stay NULL — treated as admin-only, not global
        conn.execute(text("""
            UPDATE files f
            SET department_id = u.department
            FROM users u
            WHERE f.owner_user_id = u.user_id
              AND f.department_id IS NULL
              AND f.owner_user_id NOT IN ('system', 'default', 'legacy_default')
              AND u.department IS NOT NULL AND u.department != ''
        """))

        # Phase 2 backfill: library_folders
        conn.execute(text("""
            UPDATE library_folders lf
            SET department_id = u.department
            FROM users u
            WHERE lf.owner_user_id = u.user_id
              AND lf.department_id IS NULL
              AND lf.owner_user_id NOT IN ('system', 'default', 'legacy_default')
              AND u.department IS NOT NULL AND u.department != ''
        """))

        # Phase 2 backfill: general_runs
        conn.execute(text("""
            UPDATE general_runs gr
            SET department_id = u.department
            FROM users u
            WHERE gr.user_id = u.user_id
              AND gr.department_id IS NULL
              AND gr.user_id NOT IN ('system', 'default')
              AND u.department IS NOT NULL AND u.department != ''
        """))

        # ── Skill lifecycle: archive / department_id ──
        for _col_sql in [
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS department_id VARCHAR",
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS archived_at VARCHAR",
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS archived_by VARCHAR",
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS archived_reason TEXT",
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS replaced_by_skill_id VARCHAR",
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS replaced_at VARCHAR",
            "ALTER TABLE skills ADD COLUMN IF NOT EXISTS replacement_reason TEXT",
        ]:
            conn.execute(text(_col_sql))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_skills_department_status ON skills(department_id, status)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_skills_replaced_by ON skills(replaced_by_skill_id) "
            "WHERE replaced_by_skill_id IS NOT NULL"
        ))

        # skills.department_id backfill: use updated_by -> users.department
        conn.execute(text("""
            UPDATE skills s
            SET department_id = u.department
            FROM users u
            WHERE s.updated_by = u.user_id
              AND s.department_id IS NULL
              AND u.department IS NOT NULL AND u.department != ''
        """))

        # ── Unified Chat Artifacts v1: session_artifacts + artifact_versions ──
        # (see tasks/unified-chat-artifacts-plan-v5.md)
        conn.execute(text(
            "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS default_skill_id VARCHAR"
        ))
        conn.execute(text(
            "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS artifact_ids_json TEXT"
        ))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS session_artifacts (
                artifact_id         VARCHAR PRIMARY KEY,
                session_id          VARCHAR NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
                user_id             VARCHAR NOT NULL,
                source_type         VARCHAR NOT NULL,
                source_message_id   VARCHAR,
                source_run_id       VARCHAR,
                source_artifact_path VARCHAR,
                title               VARCHAR NOT NULL,
                content_type        VARCHAR NOT NULL,
                language            VARCHAR,
                file_extension      VARCHAR,
                size_bytes          INTEGER,
                current_version     INTEGER NOT NULL DEFAULT 1,
                has_user_edits      BOOLEAN NOT NULL DEFAULT FALSE,
                previewable         BOOLEAN NOT NULL DEFAULT TRUE,
                editable            BOOLEAN NOT NULL DEFAULT FALSE,
                backfill_batch_id   VARCHAR,
                created_at          VARCHAR NOT NULL,
                updated_at          VARCHAR NOT NULL
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_session_artifacts_session ON session_artifacts(session_id)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_session_artifacts_source_msg ON session_artifacts(source_message_id)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_session_artifacts_source_run ON session_artifacts(source_run_id)"
        ))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_session_artifacts_ai
            ON session_artifacts(session_id, source_message_id)
            WHERE source_type = 'ai_generated'
        """))
        job_artifact_idx_row = conn.execute(text("""
            SELECT indexdef
            FROM pg_indexes
            WHERE schemaname = current_schema()
              AND indexname = 'uq_session_artifacts_job'
        """)).fetchone()
        job_artifact_idx_def = None
        if job_artifact_idx_row is not None:
            if hasattr(job_artifact_idx_row, "_mapping"):
                job_artifact_idx_def = job_artifact_idx_row._mapping.get("indexdef")
            elif isinstance(job_artifact_idx_row, dict):
                job_artifact_idx_def = job_artifact_idx_row.get("indexdef")
            else:
                job_artifact_idx_def = job_artifact_idx_row[0]
        if not job_artifact_idx_def or "COALESCE(source_artifact_path" not in str(job_artifact_idx_def):
            conn.execute(text("DROP INDEX IF EXISTS uq_session_artifacts_job"))
            conn.execute(text("""
                CREATE UNIQUE INDEX uq_session_artifacts_job
                ON session_artifacts(
                    session_id,
                    source_run_id,
                    COALESCE(source_artifact_path, '__output__')
                )
                WHERE source_type = 'job_run'
            """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS artifact_versions (
                version_id          VARCHAR PRIMARY KEY,
                artifact_id         VARCHAR NOT NULL REFERENCES session_artifacts(artifact_id) ON DELETE CASCADE,
                version_number      INTEGER NOT NULL,
                content_text        TEXT,
                content_ref         VARCHAR,
                edit_source         VARCHAR NOT NULL,
                edited_by_user_id   VARCHAR,
                base_version_number INTEGER,
                created_at          VARCHAR NOT NULL,
                UNIQUE(artifact_id, version_number)
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_artifact_versions_artifact ON artifact_versions(artifact_id)"
        ))
        # Keep the public published-version projection in step with all
        # skill_versions columns added above. PostgreSQL expands SELECT * when
        # creating the view, so recreating it is required after new columns.
        conn.execute(text("""
            CREATE OR REPLACE VIEW visible_skill_versions AS
            SELECT * FROM skill_versions WHERE is_published = 1
        """))
        # The NL views (production_skill_runs_view, v_nl_authoring_*) all
        # depend on skill_runs_view, which itself depends on review_runs columns
        # that may have changed shape. CASCADE removes the entire chain in one
        # call; everything is recreated below from the canonical definition.
        conn.execute(text("DROP VIEW IF EXISTS skill_runs_view CASCADE"))
        conn.execute(text("""
            CREATE OR REPLACE VIEW skill_runs_view AS
            SELECT
                rr.run_id,
                'case'::VARCHAR AS runner_scope,
                rr.primary_skill_id AS skill_id,
                NULL::VARCHAR AS skill_version_id,
                NULL::VARCHAR AS parent_run_id,
                NULL::VARCHAR AS scheduled_task_id,
                rr.case_id,
                rr.status,
                rr.final_outcome,
                NULL::VARCHAR AS runtime_mode,
                NULL::VARCHAR AS execution_protocol,
                rr.error_text,
                rr.warning_text,
                rr.created_at,
                rr.enqueued_at,
                rr.started_at,
                rr.ended_at,
                rr.cancel_requested_at,
                rr.duration_ms,
                rr.owner_user_id,
                NULL::VARCHAR AS user_id,
                rr.visibility_scope,
                rr.department_id,
                rr.trace_json,
                rr.trace_version,
                rr.run_purpose
            FROM review_runs rr
            UNION ALL
            SELECT
                gr.run_id,
                'general'::VARCHAR AS runner_scope,
                gr.skill_id,
                gr.skill_version_id,
                gr.parent_run_id,
                gr.scheduled_task_id,
                NULL::VARCHAR AS case_id,
                gr.status,
                NULL::VARCHAR AS final_outcome,
                gr.runtime_mode,
                gr.execution_protocol,
                gr.error_text,
                NULL::TEXT AS warning_text,
                gr.created_at,
                gr.enqueued_at,
                gr.started_at,
                gr.ended_at,
                gr.cancel_requested_at,
                gr.duration_ms,
                NULL::VARCHAR AS owner_user_id,
                gr.user_id,
                gr.visibility_scope,
                gr.department_id,
                gr.trace_json,
                gr.trace_version,
                gr.run_purpose
            FROM general_runs gr
        """))
        conn.execute(text("""
            CREATE OR REPLACE VIEW production_skill_runs_view AS
            SELECT *
            FROM skill_runs_view
            WHERE run_purpose = 'production_review'
        """))

        from app.retrieval.pg_fts import ensure_pg_schema
        ensure_pg_schema(conn=conn)
        conn.commit()


def _migrate_kb_parse_status(conn: Any) -> None:
    """Normalize compound parse_status values to pure states + parse_sources_json.

    Idempotent: rows already in pure state are skipped.
    """
    import json
    import logging
    from app.core.parse_status_util import decompose_parse_status

    logger = logging.getLogger(__name__)

    rows = conn.execute(text(
        "SELECT doc_id, parse_status, parse_sources_json FROM kb_documents "
        "WHERE parse_status LIKE 'success\\_%' ESCAPE '\\'"
    )).fetchall()

    if not rows:
        return

    migrated = 0
    for row in rows:
        doc_id = row[0]
        old_status = row[1]
        existing_sources = row[2]

        normalized, sources = decompose_parse_status(old_status)

        updates = {"status": normalized, "doc_id": doc_id}
        if existing_sources is None and sources:
            conn.execute(text(
                "UPDATE kb_documents SET parse_status = :status, parse_sources_json = :sources "
                "WHERE doc_id = :doc_id"
            ), {"status": normalized, "sources": json.dumps(sources), "doc_id": doc_id})
        else:
            conn.execute(text(
                "UPDATE kb_documents SET parse_status = :status WHERE doc_id = :doc_id"
            ), {"status": normalized, "doc_id": doc_id})

        migrated += 1

    logger.info("Migrated %d kb_documents parse_status to pure values", migrated)


# ─── Convenience Helpers ─────────────────────────────────────────────

def pg_fetch_all(query: Any, params: Optional[dict] = None) -> list[dict[str, Any]]:
    """Execute a SELECT query and return all rows as dicts."""
    engine = get_engine()
    with engine.connect() as conn:
        result = conn.execute(query, params or {})
        return [dict(row._mapping) for row in result]


def pg_fetch_one(query: Any, params: Optional[dict] = None) -> Optional[dict[str, Any]]:
    """Execute a SELECT query and return a single row as dict."""
    engine = get_engine()
    with engine.connect() as conn:
        result = conn.execute(query, params or {})
        row = result.fetchone()
        return dict(row._mapping) if row else None


def pg_execute(query: Any, params: Optional[dict] = None) -> None:
    """Execute an INSERT/UPDATE/DELETE query."""
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(query, params or {})
