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
PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0603_v1"
REPORT_PATH = ROOT / "tasks" / "chart-qc-0603-publish-2026-06-03.json"

TARGET_SKILL_CODE = "chart_qc_0603"
TARGET_SKILL_NAME = "病历质控0603"
TARGET_PACKAGE_ID = "canonical-chart-qc-0603-package"
PACKAGE_SOURCE_PATH = "chart_platform/method_packages/chart_qc_0603_v1"
DEFAULT_DSN = "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review"
FACTS_CONTRACT_ID = "chart_qc_0603_v1"
CATALOG_ID = "chart_qc_0603_rules_v1"


def _json_load_file(rel_path: str) -> Any:
    return json.loads((PACKAGE_ROOT / rel_path).read_text(encoding="utf-8"))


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


def _fetch_one(conn: Any, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def _fetch_all(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _package_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    source_version = manifest.get("source_version") if isinstance(manifest.get("source_version"), dict) else {}
    package_hash = str(manifest.get("package_hash") or "").strip()
    method_compile_hash = str(source_version.get("method_compile_hash") or package_hash).strip()
    method_version = str(source_version.get("method_version") or "chart-qc-0603-llm-first/v1.0.0").strip()
    return {
        "package_hash": package_hash,
        "method_compile_hash": method_compile_hash,
        "method_version": method_version,
    }


def _ensure_package_row(conn: Any, manifest: dict[str, Any]) -> dict[str, Any]:
    from app.core.database import dumps_json, execute, utc_now_iso

    checksums = _json_load_file("checksums.json")
    file_manifest = checksums.get("files") if isinstance(checksums, dict) else []
    hashes = _package_hashes(manifest)
    compatibility_report = {"status": "compatible", **hashes}
    params = (
        "system",
        "repo_canonical_method_package",
        "chart_qc_case_review",
        PACKAGE_SOURCE_PATH,
        "clinical_method_bundle",
        str(PACKAGE_ROOT),
        dumps_json(manifest),
        dumps_json(file_manifest or []),
        "compatible",
        dumps_json(compatibility_report),
        "materialized",
        utc_now_iso(),
        TARGET_PACKAGE_ID,
    )
    row = _fetch_one(conn, "SELECT package_id FROM skill_packages WHERE package_id = %s", (TARGET_PACKAGE_ID,))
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
    return {"package_id": TARGET_PACKAGE_ID, "action": action, "bundle_root_path": str(PACKAGE_ROOT)}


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
                "chart-qc-0603-publish-script",
                utc_now_iso(),
                existing["skill_id"],
            ),
        )
        return {"action": "updated", "skill_id": existing["skill_id"]}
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
            "updated_by": "chart-qc-0603-publish-script",
            "visibility_scope": "system",
        },
    )
    return {"action": "inserted", "skill_id": skill_id}


def _version_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    hashes = _package_hashes(manifest)
    runtime_bundle = _json_load_file("compiled/runtime_bundle.json")
    authoring_bundle = _json_load_file("compiled/authoring_bundle.json")
    launch_contract = _json_load_file("compiled/launch_contract.json")
    compiled_dsl = _json_load_file("compiled/compiled_dsl.json")
    authoring_meta = _json_load_file("source/authoring_meta.json")
    authoring_meta["materialized_skill_name"] = TARGET_SKILL_NAME
    authoring_meta["materialized_package_id"] = TARGET_PACKAGE_ID
    return {
        "version_label": f"0603-llm-first-{_now_label()}",
        "clinical_intent": str(runtime_bundle.get("clinical_intent") or ""),
        "logic_notes": str(runtime_bundle.get("logic_notes") or ""),
        "runtime_adapter": "clinical_case",
        "runtime_mode": "default",
        "package_id": TARGET_PACKAGE_ID,
        "compiled_dsl": compiled_dsl,
        "validation_result": "ok",
        "validation_messages": ["package_materialized_chart_qc_0603_llm_first"],
        "section_schema": _json_load_file("source/section_schema.json"),
        "facts_contract": _json_load_file("source/facts_contract.json"),
        "report_template": _json_load_file("source/report_template.json"),
        "authoring_meta": authoring_meta,
        "skill_config": _json_load_file("source/skill_config.json"),
        "runtime_bundle": runtime_bundle,
        "authoring_bundle": authoring_bundle,
        "launch_contract": launch_contract,
        "input_schema": _json_load_file("source/input_contract.json"),
        "output_schema": _json_load_file("source/output_contract.json"),
        "output_object_types": ["chart_qc_0603_result"],
        "method_version": hashes["method_version"],
        "method_compile_hash": hashes["method_compile_hash"],
    }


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
        action = "updated_existing"
        execute(
            conn,
            """
            UPDATE skill_versions
               SET clinical_intent = %s,
                   logic_notes = %s,
                   input_schema_json = %s,
                   output_schema_json = %s,
                   skill_config_json = %s,
                   section_schema_json = %s,
                   facts_contract_json = %s,
                   report_template_json = %s,
                   authoring_meta_json = %s,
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
                dumps_json(payload.get("output_schema", {})),
                dumps_json(payload.get("skill_config", {})),
                dumps_json(payload.get("section_schema")),
                dumps_json(payload.get("facts_contract")),
                dumps_json(payload.get("report_template", {})),
                dumps_json(payload.get("authoring_meta", {})),
                dumps_json(payload.get("compiled_dsl", {})),
                payload.get("validation_result"),
                dumps_json(payload.get("validation_messages", [])),
                payload.get("runtime_mode"),
                payload.get("runtime_adapter"),
                dumps_json(payload.get("runtime_bundle", {})),
                dumps_json(payload.get("authoring_bundle", {})),
                dumps_json(payload.get("launch_contract", {})),
                dumps_json(payload.get("output_object_types", [])),
                payload.get("method_version"),
                payload.get("method_compile_hash"),
                TARGET_PACKAGE_ID,
                version_id,
            ),
        )
    else:
        version_id = create_skill_version(conn, skill_id, payload)
        action = "inserted"

    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))
    release_note = "Chart-QC 0603 LLM-first package; review_needed remains separate from issue."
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
               source_type = %s,
               facts_contract_id = %s,
               catalog_id = %s,
               catalog_version = %s,
               catalog_hash = %s,
               report_template_id = %s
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
            FACTS_CONTRACT_ID,
            CATALOG_ID,
            "v1",
            hashes["method_compile_hash"],
            "chart_qc_0603_result_view",
            skill_id,
            version_id,
        ),
    )
    execute(conn, "UPDATE skills SET status = %s, updated_at = %s WHERE skill_id = %s", ("published", utc_now_iso(), skill_id))
    update_skill_package_materialization(
        conn,
        TARGET_PACKAGE_ID,
        materialized_skill_id=skill_id,
        materialized_version_id=version_id,
        bundle_root_path=str(PACKAGE_ROOT),
        import_status="materialized",
    )
    return {"action": action, "skill_version_id": version_id, "method_compile_hash": hashes["method_compile_hash"]}


def _verification(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    version = _fetch_one(
        conn,
        """
        SELECT package_id, runtime_adapter, runtime_mode, is_published,
               method_compile_hash, facts_contract_id, output_object_types_json,
               runtime_status, bundle_status,
               EXISTS (
                   SELECT 1
                     FROM skill_version_external_interfaces ei
                    WHERE ei.skill_version_id = skill_versions.skill_version_id
               ) AS external_interface_materialized
          FROM skill_versions
         WHERE skill_version_id = %s
        """,
        (version_id,),
    )
    return {"skill_id": skill_id, "version_id": version_id, "version": version}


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


def publish(dsn: str) -> dict[str, Any]:
    from app.core.database_pg import init_pg_tables

    init_pg_tables()
    manifest = _json_load_file("skill.pkg.json")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        package = _ensure_package_row(conn, manifest)
        skill = _ensure_skill(conn)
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
        verification = _verification(conn, skill_id=str(skill["skill_id"]), version_id=str(version["skill_version_id"]))
        conn.commit()
    report = {
        "published_at": _now_iso_z(),
        "package": package,
        "skill": skill,
        "version": version,
        "external_interface": external_interface,
        "external_readiness": readiness,
        "verification": verification,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish Chart-QC 0603 skill")
    parser.add_argument("--dsn", default=os.environ.get("PG_DSN") or DEFAULT_DSN)
    args = parser.parse_args()
    if not (PACKAGE_ROOT / "skill.pkg.json").exists():
        raise SystemExit(f"package not built: {PACKAGE_ROOT}")
    result = publish(args.dsn)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
