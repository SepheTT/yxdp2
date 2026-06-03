#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0519_v1"
REPORT_PATH = ROOT / "tasks" / "chart-qc-0519-publish-2026-05-29.json"

TARGET_SKILL_CODE = "chart_qc_0519"
TARGET_SKILL_NAME = "病历质控0519"
TARGET_PACKAGE_ID = "canonical-chart-qc-0519-package"
PACKAGE_SOURCE_PATH = "chart_platform/method_packages/chart_qc_0519_v1"
DEFAULT_DSN = "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review"

EXPECTED_DEFAULT_PASS_IDS = [
    "1.1.3",
    "1.2.1",
    "1.4.1",
    "1.6.1",
    "1.6.2",
    "1.6.3",
    "1.7.2",
    "1.8.1",
    "1.8.2",
    "1.9.1",
    "1.9.3",
    "1.10.1",
    "2.1.1",
    "2.1.3",
    "2.3.1",
    "2.3.2",
    "2.3.3",
    "2.4.1",
    "2.4.3",
    "2.5.1",
    "2.6.2",
    "2.7.1",
    "2.8.1",
    "2.8.2",
    "2.8.3",
    "3.1.3",
]


def _json_load_file(rel_path: str) -> Any:
    return json.loads((PACKAGE_ROOT / rel_path).read_text(encoding="utf-8"))


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _package_files() -> dict[str, bytes]:
    return {
        path.relative_to(PACKAGE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE_ROOT.rglob("*"))
        if path.is_file()
    }


def _now_iso_z() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _now_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def _sort_rule_ids(values: list[str]) -> list[str]:
    def key(value: str) -> list[int]:
        return [int(part) for part in str(value).split(".") if part.isdigit()]

    return sorted(values, key=key)


def _fetch_one(conn: Any, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def _fetch_all(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _default_outcome_ids_from_reasoning_schema(reasoning_schema: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for unit in reasoning_schema.get("reasoning_units") or []:
        for checkpoint in unit.get("checkpoints") or []:
            config = checkpoint.get("default_outcome")
            if isinstance(config, dict) and config.get("enabled") is True:
                ids.append(str(checkpoint.get("id") or checkpoint.get("rule_code") or ""))
    return _sort_rule_ids([item for item in ids if item])


def _default_outcome_for_rule(reasoning_schema: dict[str, Any], rule_code: str) -> dict[str, Any] | None:
    for unit in reasoning_schema.get("reasoning_units") or []:
        for checkpoint in unit.get("checkpoints") or []:
            checkpoint_id = str(checkpoint.get("id") or checkpoint.get("rule_code") or "")
            if checkpoint_id == rule_code and isinstance(checkpoint.get("default_outcome"), dict):
                return checkpoint["default_outcome"]
    return None


def _load_runtime_reasoning_schema() -> dict[str, Any]:
    runtime_bundle = _json_load_file("compiled/runtime_bundle.json")
    reasoning_schema = runtime_bundle.get("reasoning_schema") if isinstance(runtime_bundle, dict) else None
    return reasoning_schema if isinstance(reasoning_schema, dict) else {}


def _validate_default_pass_contract() -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    runtime_schema = _load_runtime_reasoning_schema()
    source_schema = _json_load_file("source/reasoning_schema.json")

    runtime_ids = _default_outcome_ids_from_reasoning_schema(runtime_schema)
    source_ids = _default_outcome_ids_from_reasoning_schema(source_schema)
    if runtime_ids != EXPECTED_DEFAULT_PASS_IDS:
        issues.append(
            {
                "code": "runtime_default_pass_ids_mismatch",
                "expected": EXPECTED_DEFAULT_PASS_IDS,
                "actual": runtime_ids,
            }
        )
    if source_ids != EXPECTED_DEFAULT_PASS_IDS:
        issues.append(
            {
                "code": "source_default_pass_ids_mismatch",
                "expected": EXPECTED_DEFAULT_PASS_IDS,
                "actual": source_ids,
            }
        )

    rule_161 = _default_outcome_for_rule(runtime_schema, "1.6.1") or {}
    if rule_161.get("status") != "pass" or rule_161.get("source") != "rule_table_default":
        issues.append(
            {
                "code": "rule_1_6_1_default_outcome_invalid",
                "expected": {"status": "pass", "source": "rule_table_default"},
                "actual": rule_161,
            }
        )
    return issues


def _validate_package() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from app.services.portable_method_package_contract import validate_portable_package_files

    files = _package_files()
    issues = [issue.to_payload() for issue in validate_portable_package_files(files)]
    manifest = _json_load_file("skill.pkg.json")
    source_skill = manifest.get("source_skill") if isinstance(manifest.get("source_skill"), dict) else {}
    method = manifest.get("method") if isinstance(manifest.get("method"), dict) else {}

    if source_skill.get("skill_name") != TARGET_SKILL_NAME:
        issues.append({"code": "target_skill_name_mismatch", "message": "package source_skill.skill_name mismatch"})
    if source_skill.get("skill_id") != TARGET_PACKAGE_ID:
        issues.append({"code": "target_package_id_mismatch", "message": "package source_skill.skill_id mismatch"})
    if method.get("runtime_adapter") != "clinical_case":
        issues.append({"code": "runtime_adapter_mismatch", "message": "package runtime_adapter must be clinical_case"})
    if method.get("product_id") != "chart_qc_case_review":
        issues.append({"code": "product_id_mismatch", "message": "package product_id must be chart_qc_case_review"})

    issues.extend(_validate_default_pass_contract())
    return manifest, issues


def _package_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    source_version = manifest.get("source_version") if isinstance(manifest.get("source_version"), dict) else {}
    package_hash = str(manifest.get("package_hash") or "").strip()
    method_compile_hash = str(source_version.get("method_compile_hash") or package_hash).strip()
    method_version = str(source_version.get("method_version") or "chart-qc-0519-package-rules/v1.0.0").strip()
    return {
        "package_hash": package_hash,
        "method_compile_hash": method_compile_hash,
        "method_version": method_version,
    }


def _current_skill_state(conn: Any) -> dict[str, Any]:
    skill = _fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, status, capability_type,
               skill_scope, execution_profile
          FROM skills
         WHERE skill_code = %s OR skill_name = %s
         ORDER BY created_at DESC
         LIMIT 1
        """,
        (TARGET_SKILL_CODE, TARGET_SKILL_NAME),
    )
    published = None
    recent_versions: list[dict[str, Any]] = []
    if skill:
        published = _fetch_one(
            conn,
            """
            SELECT skill_version_id, version_label, is_published, package_id,
                   runtime_adapter, runtime_mode, runtime_status, bundle_status,
                   method_compile_hash, snapshot_digest, created_at
              FROM skill_versions
             WHERE skill_id = %s AND is_published = 1
             ORDER BY created_at DESC, skill_version_id DESC
             LIMIT 1
            """,
            (skill["skill_id"],),
        )
        recent_versions = _fetch_all(
            conn,
            """
            SELECT skill_version_id, version_label, is_published, method_compile_hash, created_at
              FROM skill_versions
             WHERE skill_id = %s
             ORDER BY created_at DESC, skill_version_id DESC
             LIMIT 5
            """,
            (skill["skill_id"],),
        )
    package = _fetch_one(
        conn,
        """
        SELECT package_id, source_type, source_ref, source_path, import_status,
               compatibility_status, materialized_skill_id, materialized_version_id,
               bundle_root_path
          FROM skill_packages
         WHERE package_id = %s
        """,
        (TARGET_PACKAGE_ID,),
    )
    return {"skill": skill, "published_version": published, "recent_versions": recent_versions, "package": package}


def _ensure_package_row(conn: Any, manifest: dict[str, Any], validation_issues: list[dict[str, Any]]) -> dict[str, Any]:
    from app.core.database import dumps_json, execute, utc_now_iso

    checksums = _json_load_file("checksums.json")
    file_manifest = checksums.get("files") if isinstance(checksums, dict) else []
    compatibility_status = "compatible" if not validation_issues else "incompatible"
    hashes = _package_hashes(manifest)
    compatibility_report = {
        "portable_package": {
            "schema_version": manifest.get("schema_version"),
            "status": compatibility_status,
            "issues": validation_issues,
        },
        **hashes,
    }
    params = (
        "system",
        "repo_canonical_method_package",
        "chart_qc_case_review",
        PACKAGE_SOURCE_PATH,
        "clinical_method_bundle",
        str(PACKAGE_ROOT),
        dumps_json(manifest),
        dumps_json(file_manifest or []),
        compatibility_status,
        dumps_json(compatibility_report),
        "materialized",
        utc_now_iso(),
        TARGET_PACKAGE_ID,
    )
    row = _fetch_one(
        conn,
        """
        SELECT package_id
          FROM skill_packages
         WHERE package_id = %s
        """,
        (TARGET_PACKAGE_ID,),
    )
    if row:
        execute(
            conn,
            """
            UPDATE skill_packages
               SET owner_user_id = %s,
                   source_type = %s,
                   source_ref = %s,
                   source_path = %s,
                   pack_format = %s,
                   bundle_root_path = %s,
                   manifest_json = %s,
                   file_manifest_json = %s,
                   compatibility_status = %s,
                   compatibility_report_json = %s,
                   import_status = %s,
                   updated_at = %s
             WHERE package_id = %s
            """,
            params,
        )
        action = "updated"
    else:
        execute(
            conn,
            """
            INSERT INTO skill_packages(
              owner_user_id, source_type, source_ref, source_path, pack_format,
              bundle_root_path, manifest_json, file_manifest_json, compatibility_status,
              compatibility_report_json, import_status, updated_at, package_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            params + (utc_now_iso(),),
        )
        action = "inserted"
    return {
        "package_id": TARGET_PACKAGE_ID,
        "action": action,
        "bundle_root_path": str(PACKAGE_ROOT),
        "compatibility_status": compatibility_status,
        "validation_issue_count": len(validation_issues),
    }


def _ensure_skill(conn: Any) -> dict[str, Any]:
    from app.core.database import execute, utc_now_iso
    from app.services.skill_service import create_skill

    existing = _fetch_one(
        conn,
        "SELECT * FROM skills WHERE skill_code = %s OR skill_name = %s ORDER BY created_at DESC LIMIT 1",
        (TARGET_SKILL_CODE, TARGET_SKILL_NAME),
    )
    if existing:
        execute(
            conn,
            """
            UPDATE skills
               SET skill_name = %s,
                   skill_code = %s,
                   skill_category = %s,
                   applicable_review_type = %s,
                   skill_scope = %s,
                   capability_type = %s,
                   execution_profile = %s,
                   skill_kind = %s,
                   domain_engine = %s,
                   capability_family = %s,
                   updated_by = %s,
                   updated_at = %s
             WHERE skill_id = %s
            """,
            (
                TARGET_SKILL_NAME,
                TARGET_SKILL_CODE,
                "record",
                "chart_qc_case_review",
                "case",
                "chart_qc",
                "medical_strict",
                "package",
                "clinical",
                "chart_qc",
                "chart-qc-0519-publish-script",
                utc_now_iso(),
                existing["skill_id"],
            ),
        )
        action = "updated"
        skill_id = existing["skill_id"]
    else:
        skill_id = create_skill(
            conn,
            {
                "skill_name": TARGET_SKILL_NAME,
                "skill_code": TARGET_SKILL_CODE,
                "skill_category": "record",
                "applicable_review_type": "chart_qc_case_review",
                "execution_profile": "medical_strict",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "skill_kind": "package",
                "domain_engine": "clinical",
                "capability_family": "chart_qc",
                "owner_user_id": "system",
                "updated_by": "chart-qc-0519-publish-script",
                "visibility_scope": "system",
            },
        )
        action = "inserted"
    row = _fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, status, capability_type,
               skill_scope, execution_profile
          FROM skills
         WHERE skill_id = %s
        """,
        (skill_id,),
    )
    return {"action": action, **(row or {"skill_id": skill_id})}


def _ensure_reference_kb_bindings(conn: Any, *, target_skill_id: str) -> dict[str, Any]:
    from app.core.database import execute, utc_now_iso

    dependency_payload = _json_load_file("dependencies/kb_dependencies.json")
    titles = [
        str(title).strip()
        for title in dependency_payload.get("reference_kb_titles", [])
        if str(title).strip()
    ]
    if not titles:
        return {
            "target_skill_id": target_skill_id,
            "reference_titles": [],
            "matched_doc_count": 0,
            "copied_count": 0,
            "updated_count": 0,
            "already_matching_count": 0,
            "target_docs": [],
        }
    placeholders = ",".join("%s" for _ in titles)
    docs = _fetch_all(
        conn,
        f"""
        SELECT doc_id, doc_title, visibility_scope, is_searchable
          FROM kb_documents
         WHERE doc_title IN ({placeholders})
         ORDER BY doc_title, doc_id
        """,
        tuple(titles),
    )
    copied = 0
    updated = 0
    existing = 0
    for index, doc in enumerate(docs):
        doc_id = str(doc.get("doc_id") or "")
        if not doc_id:
            continue
        priority = 100 + max(len(docs) - index, 0)
        current = _fetch_one(
            conn,
            """
            SELECT binding_id, binding_scope, enabled, priority, binding_role
              FROM skill_kb_bindings
             WHERE skill_id = %s AND doc_id = %s
            """,
            (target_skill_id, doc_id),
        )
        params = ("specific_skill", True, priority, "reference")
        if current:
            if (
                current.get("binding_scope"),
                bool(current.get("enabled") is not False),
                int(current.get("priority") or 0),
                current.get("binding_role") or "reference",
            ) == params:
                existing += 1
            else:
                execute(
                    conn,
                    """
                    UPDATE skill_kb_bindings
                       SET binding_scope = %s,
                           enabled = %s,
                           priority = %s,
                           binding_role = %s
                     WHERE skill_id = %s AND doc_id = %s
                    """,
                    params + (target_skill_id, doc_id),
                )
                updated += 1
            continue
        execute(
            conn,
            """
            INSERT INTO skill_kb_bindings(
              binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                target_skill_id,
                doc_id,
                *params,
                utc_now_iso(),
            ),
        )
        copied += 1

    bound_docs = _fetch_all(
        conn,
        """
        SELECT skb.doc_id, skb.binding_scope, skb.enabled, skb.priority, skb.binding_role,
               kd.doc_title, kd.visibility_scope, kd.is_searchable
          FROM skill_kb_bindings skb
          LEFT JOIN kb_documents kd ON kd.doc_id = skb.doc_id
         WHERE skb.skill_id = %s
           AND skb.enabled IS TRUE
           AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
         ORDER BY skb.priority DESC, skb.doc_id
        """,
        (target_skill_id,),
    )
    return {
        "target_skill_id": target_skill_id,
        "reference_titles": titles,
        "matched_doc_count": len(docs),
        "copied_count": copied,
        "updated_count": updated,
        "already_matching_count": existing,
        "target_docs": bound_docs,
    }


def _version_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    hashes = _package_hashes(manifest)
    runtime_bundle = _json_load_file("compiled/runtime_bundle.json")
    authoring_bundle = _json_load_file("compiled/authoring_bundle.json")
    launch_contract = _json_load_file("compiled/launch_contract.json")
    reasoning_schema = _json_load_file("source/reasoning_schema.json")
    compiled_dsl = _json_load_file("compiled/compiled_dsl.json")
    authoring_meta = _json_load_file("source/authoring_meta.json")
    authoring_meta["materialized_skill_name"] = TARGET_SKILL_NAME
    authoring_meta["materialized_package_id"] = TARGET_PACKAGE_ID
    return {
        "version_label": f"0519-package-rules-{_now_label()}",
        "clinical_intent": str(runtime_bundle.get("clinical_intent") or ""),
        "logic_notes": str(runtime_bundle.get("logic_notes") or ""),
        "runtime_adapter": "clinical_case",
        "runtime_mode": "default",
        "package_id": TARGET_PACKAGE_ID,
        "reasoning_schema": reasoning_schema,
        "compiled_dsl": compiled_dsl,
        "validation_result": "ok",
        "validation_messages": ["package_materialized_chart_qc_0519_default_pass_26"],
        "section_schema": _json_load_file("source/section_schema.json"),
        "facts_contract": _json_load_file("source/facts_contract.json"),
        "report_template": _json_load_file("source/report_template.json"),
        "authoring_meta": authoring_meta,
        "skill_config": _json_load_file("source/skill_config.json"),
        "runtime_bundle": runtime_bundle,
        "authoring_bundle": authoring_bundle,
        "launch_contract": launch_contract,
        "input_schema": _json_load_file("source/input_contract.json"),
        "output_object_types": ["finding"],
        "method_version": hashes["method_version"],
        "method_compile_hash": hashes["method_compile_hash"],
    }


def _refresh_existing_version_payload(conn: Any, *, version_id: str, payload: dict[str, Any]) -> None:
    from app.core.database import dumps_json, execute

    execute(
        conn,
        """
        UPDATE skill_versions
           SET clinical_intent = %s,
               logic_notes = %s,
               input_schema_json = %s,
               skill_config_json = %s,
               section_schema_json = %s,
               facts_contract_json = %s,
               report_template_json = %s,
               authoring_meta_json = %s,
               reasoning_schema_json = %s,
               compiled_dsl_json = %s,
               validation_result = %s,
               validation_messages_json = %s,
               runtime_mode = %s,
               runtime_adapter = %s,
               runtime_bundle_json = %s,
               authoring_bundle_json = %s,
               launch_contract_json = %s,
               output_object_types_json = %s,
               method_version = %s,
               method_compile_hash = %s,
               package_id = %s
         WHERE skill_version_id = %s
        """,
        (
            payload.get("clinical_intent"),
            payload.get("logic_notes"),
            dumps_json(payload.get("input_schema", {})),
            dumps_json(payload.get("skill_config", {})),
            dumps_json(payload.get("section_schema")) if payload.get("section_schema") is not None else None,
            dumps_json(payload.get("facts_contract")) if payload.get("facts_contract") is not None else None,
            dumps_json(payload.get("report_template")) if payload.get("report_template") is not None else None,
            dumps_json(payload.get("authoring_meta")) if payload.get("authoring_meta") is not None else None,
            dumps_json(payload.get("reasoning_schema")) if payload.get("reasoning_schema") is not None else None,
            dumps_json(payload.get("compiled_dsl", {})),
            str(payload.get("validation_result") or "ok"),
            dumps_json(payload.get("validation_messages", [])),
            str(payload.get("runtime_mode") or "default"),
            str(payload.get("runtime_adapter") or "clinical_case"),
            dumps_json(payload.get("runtime_bundle")) if isinstance(payload.get("runtime_bundle"), dict) else None,
            dumps_json(payload.get("authoring_bundle")) if isinstance(payload.get("authoring_bundle"), dict) else None,
            dumps_json(payload.get("launch_contract")) if payload.get("launch_contract") is not None else None,
            dumps_json(payload.get("output_object_types", [])),
            payload.get("method_version"),
            payload.get("method_compile_hash"),
            TARGET_PACKAGE_ID,
            version_id,
        ),
    )


def _ensure_version(conn: Any, *, skill_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    from app.core.database import dumps_json, execute, utc_now_iso
    from app.services.skill_package_service import update_skill_package_materialization
    from app.services.skill_service import create_skill_version

    hashes = _package_hashes(manifest)
    existing = _fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, is_published, package_id, runtime_adapter,
               runtime_mode, method_compile_hash
          FROM skill_versions
         WHERE skill_id = %s
           AND package_id = %s
           AND method_compile_hash = %s
         ORDER BY is_published DESC, created_at DESC, skill_version_id DESC
         LIMIT 1
        """,
        (skill_id, TARGET_PACKAGE_ID, hashes["method_compile_hash"]),
    )
    payload = _version_payload(manifest)
    if existing:
        version_id = str(existing["skill_version_id"])
        _refresh_existing_version_payload(conn, version_id=version_id, payload=payload)
        action = "updated_existing"
    else:
        version_id = create_skill_version(conn, skill_id, payload)
        action = "inserted"

    release_note = (
        "Chart-QC 0519 package-backed materialization from canonical-chart-qc-0519-package; "
        "blank Excel 检查规则 rows emit pass without LLM."
    )
    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))
    execute(
        conn,
        """
        UPDATE skill_versions
           SET is_published = 1,
               release_note = %s,
               bundle_root_path = %s,
               bundle_status = %s,
               runtime_status = %s,
               compatibility_status = %s,
               compatibility_report_json = %s,
               snapshot_digest = %s,
               snapshot_path = %s,
               source_ref = %s,
               source_type = %s
         WHERE skill_id = %s AND skill_version_id = %s
        """,
        (
            release_note,
            str(PACKAGE_ROOT),
            "ready",
            "ready",
            "compatible",
            dumps_json({"package_hash": hashes["package_hash"], "method_compile_hash": hashes["method_compile_hash"], "status": "compatible"}),
            hashes["package_hash"],
            str(PACKAGE_ROOT),
            TARGET_PACKAGE_ID,
            "repo_canonical_method_package",
            skill_id,
            version_id,
        ),
    )
    execute(
        conn,
        "UPDATE skills SET status = %s, updated_at = %s WHERE skill_id = %s",
        ("published", utc_now_iso(), skill_id),
    )
    update_skill_package_materialization(
        conn,
        TARGET_PACKAGE_ID,
        materialized_skill_id=skill_id,
        materialized_version_id=version_id,
        bundle_root_path=str(PACKAGE_ROOT),
        import_status="materialized",
    )
    row = _fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, is_published, package_id, runtime_adapter,
               runtime_mode, method_compile_hash, bundle_root_path, bundle_status, runtime_status
          FROM skill_versions
         WHERE skill_id = %s AND skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    return {"action": action, **(row or {"skill_version_id": version_id})}


def _materialize_external_interface(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    from app.services.external_interface_profile_materialization_service import (
        materialize_matching_external_interface_profile_for_version,
    )

    return materialize_matching_external_interface_profile_for_version(
        conn,
        skill_id=skill_id,
        skill_version_id=version_id,
        dry_run=False,
    )


def _readiness(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

    return resolve_external_exposure_readiness(
        conn,
        skill_id=skill_id,
        skill_version_id=version_id,
        tenant_id=None,
    )


def _verification(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    from app.core.database import loads_json

    skill = _fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, capability_type, skill_scope,
               execution_profile, status
          FROM skills
         WHERE skill_id = %s
        """,
        (skill_id,),
    )
    version = _fetch_one(
        conn,
        """
        SELECT package_id, runtime_adapter, runtime_mode, is_published,
               method_compile_hash, snapshot_digest, runtime_status, bundle_status,
               runtime_bundle_json
          FROM skill_versions
         WHERE skill_version_id = %s
        """,
        (version_id,),
    )
    package = _fetch_one(
        conn,
        """
        SELECT package_id, bundle_root_path, import_status, materialized_skill_id,
               materialized_version_id
          FROM skill_packages
         WHERE package_id = %s
        """,
        (TARGET_PACKAGE_ID,),
    )
    reference_kb_bindings = _fetch_all(
        conn,
        """
        SELECT skb.doc_id, skb.binding_scope, skb.enabled, skb.priority, skb.binding_role,
               kd.doc_title, kd.visibility_scope, kd.is_searchable
          FROM skill_kb_bindings skb
          LEFT JOIN kb_documents kd ON kd.doc_id = skb.doc_id
         WHERE skb.skill_id = %s
           AND skb.enabled IS TRUE
           AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
         ORDER BY skb.priority DESC, skb.doc_id
        """,
        (skill_id,),
    )
    runtime_bundle = loads_json(version.pop("runtime_bundle_json"), {}) if version else {}
    runtime_schema = runtime_bundle.get("reasoning_schema") if isinstance(runtime_bundle, dict) else {}
    default_ids = _default_outcome_ids_from_reasoning_schema(runtime_schema if isinstance(runtime_schema, dict) else {})
    rule_161 = _default_outcome_for_rule(runtime_schema if isinstance(runtime_schema, dict) else {}, "1.6.1")
    return {
        "skill_row": skill,
        "published_version_row": version,
        "package_row": package,
        "reference_kb_bindings": reference_kb_bindings,
        "default_outcome_ids": default_ids,
        "default_outcome_count": len(default_ids),
        "rule_1_6_1_default_outcome": rule_161,
    }


def _write_report(output: Path, report: dict[str, Any]) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(_json_bytes(report))


def build_or_publish(*, dsn: str, execute: bool, output: Path) -> dict[str, Any]:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        current_before = _current_skill_state(conn)
        manifest, validation_issues = _validate_package()
        hashes = _package_hashes(manifest)
        report: dict[str, Any] = {
            "schema_version": "chart-qc-0519-publish/v1",
            "generated_at": _now_iso_z(),
            "execute": execute,
            "package": {
                "package_id": TARGET_PACKAGE_ID,
                **hashes,
                "validation_issues": validation_issues,
                "expected_default_pass_ids": EXPECTED_DEFAULT_PASS_IDS,
            },
            "before": current_before,
        }
        if validation_issues:
            report["verdict"] = {"status": "fail", "blocking": ["package_validation"]}
            _write_report(output, report)
            return report
        if not execute:
            report["planned"] = {
                "skill_name": TARGET_SKILL_NAME,
                "skill_code": TARGET_SKILL_CODE,
                "package_id": TARGET_PACKAGE_ID,
                "will_publish_method_compile_hash": hashes["method_compile_hash"],
            }
            report["verdict"] = {"status": "dry_run", "blocking": []}
            _write_report(output, report)
            return report

        package_row = _ensure_package_row(conn, manifest, validation_issues)
        skill = _ensure_skill(conn)
        kb_bindings = _ensure_reference_kb_bindings(conn, target_skill_id=str(skill["skill_id"]))
        version = _ensure_version(conn, skill_id=str(skill["skill_id"]), manifest=manifest)
        external_interface = _materialize_external_interface(
            conn,
            skill_id=str(skill["skill_id"]),
            version_id=str(version["skill_version_id"]),
        )
        readiness = _readiness(
            conn,
            skill_id=str(skill["skill_id"]),
            version_id=str(version["skill_version_id"]),
        )
        verification = _verification(
            conn,
            skill_id=str(skill["skill_id"]),
            version_id=str(version["skill_version_id"]),
        )
        current_after = _current_skill_state(conn)
        conn.commit()

        blockers: list[str] = []
        skill_row = verification.get("skill_row") or {}
        version_row = verification.get("published_version_row") or {}
        package_verify = verification.get("package_row") or {}
        rule_161 = verification.get("rule_1_6_1_default_outcome") or {}
        if skill_row.get("capability_type") != "chart_qc":
            blockers.append("skill_capability_type")
        if skill_row.get("skill_scope") != "case":
            blockers.append("skill_scope")
        if skill_row.get("execution_profile") != "medical_strict":
            blockers.append("skill_execution_profile")
        if version_row.get("package_id") != TARGET_PACKAGE_ID:
            blockers.append("version_package_id")
        if version_row.get("runtime_adapter") != "clinical_case":
            blockers.append("version_runtime_adapter")
        if version_row.get("runtime_mode") != "default":
            blockers.append("version_runtime_mode")
        if not bool(version_row.get("is_published")):
            blockers.append("version_is_published")
        if package_verify.get("materialized_skill_id") != skill["skill_id"]:
            blockers.append("package_materialized_skill_id")
        if package_verify.get("materialized_version_id") != version["skill_version_id"]:
            blockers.append("package_materialized_version_id")
        if verification.get("default_outcome_ids") != EXPECTED_DEFAULT_PASS_IDS:
            blockers.append("default_outcome_ids")
        if rule_161.get("status") != "pass" or rule_161.get("source") != "rule_table_default":
            blockers.append("rule_1_6_1_default_outcome")
        if readiness.get("status") != "ready":
            blockers.append("external_readiness")

        report.update(
            {
                "package_row": package_row,
                "skill": skill,
                "kb_bindings": kb_bindings,
                "version": version,
                "external_interface_materialization": external_interface,
                "external_readiness": readiness,
                "verification": verification,
                "after": current_after,
                "verdict": {"status": "pass" if not blockers else "fail", "blocking": blockers},
            }
        )
        _write_report(output, report)
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Create and publish package-backed 病历质控0519 in the target DB.")
    parser.add_argument("--dsn", default=os.getenv("PG_DSN", DEFAULT_DSN))
    parser.add_argument("--execute", action="store_true", help="Mutate the target DB. Omit for dry-run report only.")
    parser.add_argument("--output", default=str(REPORT_PATH))
    args = parser.parse_args()
    report = build_or_publish(dsn=args.dsn, execute=args.execute, output=Path(args.output))
    print(
        json.dumps(
            {
                "status": report["verdict"]["status"],
                "blocking": report["verdict"]["blocking"],
                "execute": report.get("execute"),
                "skill_id": (report.get("skill") or {}).get("skill_id"),
                "skill_version_id": (report.get("version") or {}).get("skill_version_id"),
                "version_action": (report.get("version") or {}).get("action"),
                "default_outcome_count": (report.get("verification") or {}).get("default_outcome_count"),
                "external_readiness": (report.get("external_readiness") or {}).get("status"),
                "report_path": str(args.output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["verdict"]["status"] in {"pass", "dry_run"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
